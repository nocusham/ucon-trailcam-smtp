"""Shared SDK-free P4P directory and multi-relay wake transport helpers."""
import asyncio
import hashlib
import math
import struct
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from socket import AF_INET, SOCK_DGRAM, socket
from time import monotonic
from typing import Any

from . import _p4p as wire
from .contracts import CameraError, Reason, Stage
from .dl04_metrics import UDP, MeasuredSocket, Meter

RelayEndpoint = tuple[str, int]

DEFAULT_RELAY_PORT = 20001
DIRECTORY_PORT = 10240
DIRECTORY_REPLY_SIZE = 152
DIRECTORY_QUORUM = 3
DEFAULT_WAKE_INTERVAL_S = 0.5
UCON_WAKE_ROUNDS = 20
DEFAULT_BIND_TIMEOUT_S = 16.0
DEFAULT_BIND_INTERVAL_S = 1.0

# SHA-256 of each public bootstrap A record (four network-order bytes), m1 through m6.
# Source: mahumadad/ubox-p4p at 6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8,
# docs/ENDPOINTS.md section 6.1. Synthetic vector tests cover the reviewed set.
# Pins constrain DNS changes. They cannot authenticate the contents of UDP packets.
MASTER_PINS: tuple[str, ...] = (
    '040fc1cb9e9920c293847d8847dd8df20e4f9ca75fed46b4152d15be47967a0c',
    '8f6e958004c55f4845af0faa7da82a0c33d95739293184090d878acab0a27f06',
    '6e9f139eab9302e45554ae944a8f8628654527a0a88cbcbb6b284268109e381d',
    'b7792aa1ef3b80cf32d33d788136d22e4a2c4c63a00a11923f9425e79c9923ea',
    'a8357160e8b417c19d4bf82f38f7534acf7be7ac8ad0d1396b062e433eac8ce0',
    '58a0c95252c88b057e4d3d5ff5d4063ce36be63e1f9011953648520d59a9291b',
)


@dataclass
class DirectoryEvidence:
    """Only share aggregate results. The owner-supplied reference is optional."""
    masters: int = 0
    replies: int = 0
    candidates: int = 0
    agreeing: int = 0
    rejected: int = 0
    eligible: int = 0
    reference_seen: bool | None = None
    reference_rank: int | None = None
    elapsed_ms: int = 0
    dns_ms: int | None = None
    dns_timeouts: int = 0
    queries_ms: int | None = None
    first_valid_ms: int | None = None
    third_agreeing_ms: int | None = None
    query_timeouts: int = 0
    udp: UDP = field(default_factory=UDP)


@dataclass
class WakeEvidence:
    """Aggregate wake counters without endpoints, identifiers or packet bytes."""
    wakes: int = 0
    wake_rounds: int = 0
    wake_replies: int = 0
    wake_zero_count: int = 0
    ignored_wake_senders: int = 0
    relay_rank: int | None = None
    wake_ack_ms: int | None = None


def relay_address(value: str) -> IPv4Address:
    """Only public unicast IPv4 destinations can participate in a P4P relay session."""
    if not isinstance(value, str):
        raise CameraError(Stage.OPEN, Reason.INVALID)
    try:
        ip = IPv4Address(value)
    except ValueError:
        raise CameraError(Stage.OPEN, Reason.INVALID) from None
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise CameraError(Stage.OPEN, Reason.INVALID)
    return ip


def normalize_endpoint(endpoint: str | RelayEndpoint, default_port: int = DEFAULT_RELAY_PORT) -> RelayEndpoint:
    """Validate one public unicast IPv4 relay endpoint and return an (ip, port) pair."""
    if type(default_port) is not int or not 1 <= default_port <= 65535:
        raise CameraError(Stage.OPEN, Reason.INVALID)
    if isinstance(endpoint, str):
        return (str(relay_address(endpoint)), default_port)
    if isinstance(endpoint, tuple) and len(endpoint) == 2:
        host, port = endpoint
        if isinstance(host, str) and type(port) is int and 1 <= port <= 65535:
            return (str(relay_address(host)), port)
    raise CameraError(Stage.OPEN, Reason.INVALID)


def normalize_endpoints(
    relay: str | RelayEndpoint,
    alternatives: tuple[str | RelayEndpoint, ...] = (),
    *,
    default_port: int = DEFAULT_RELAY_PORT,
    max_endpoints: int = 4,
) -> tuple[RelayEndpoint, ...]:
    """Validate 1..max_endpoints distinct public unicast IPv4 (ip, port) relay endpoints."""
    if not isinstance(alternatives, tuple) or type(max_endpoints) is not int or max_endpoints < 1:
        raise CameraError(Stage.OPEN, Reason.INVALID)
    peers = tuple(normalize_endpoint(endpoint, default_port=default_port) for endpoint in (relay, *alternatives))
    if not 1 <= len(peers) <= max_endpoints or len(set(peers)) != len(peers):
        raise CameraError(Stage.OPEN, Reason.INVALID)
    return peers


def candidate_endpoints(packet: bytes, uid: bytes) -> tuple[RelayEndpoint, ...]:
    """Parse 152-byte 0x00821052 directory IPv4 slots with per-slot flags and BE16 ports.

    Per UCon 2.0.13 and UBox 1.1.372 (p4p_local_update_vpgitem):
    - IPv4 address for slot i is at Q[72 + 4*i : 76 + 4*i]
    - IPv4 enable flag is Q[52 + i] & 1
    - BE16 port is at Q[56 + 2*i : 58 + 2*i]
    Any non-empty non-public-unicast IPv4 slot or zero port on an enabled slot
    rejects the entire packet.
    """
    if len(packet) != DIRECTORY_REPLY_SIZE:
        return ()
    plain = packet if packet.startswith(wire.MAGIC) else wire.decode(packet)
    if (plain is None or int.from_bytes(plain[4:6], 'little') != DIRECTORY_REPLY_SIZE - 16
            or wire.command(plain) != wire.DIRECTORY_REPLY or plain[20:40] != uid):
        return ()
    endpoints: dict[RelayEndpoint, None] = {}
    for index in range(4):
        slot = plain[72 + 4 * index:76 + 4 * index]
        if slot == bytes(4):
            continue
        try:
            address = str(relay_address(str(IPv4Address(slot))))
        except CameraError:
            return ()
        if not (plain[52 + index] & 1):
            continue
        port = struct.unpack_from('>H', plain, 56 + 2 * index)[0]
        if not 1 <= port <= 65535:
            return ()
        endpoints[(address, port)] = None
    return tuple(endpoints)


def agree_endpoints(
    replies: list[tuple[RelayEndpoint, ...]],
    report: DirectoryEvidence,
    *,
    reference: str | None = None,
) -> tuple[RelayEndpoint, ...]:
    """Require one ordered endpoint list from at least three distinct peers and a strict majority."""
    votes = Counter(row for row in replies if row)
    report.replies = sum(votes.values())
    if not votes:
        return ()
    report.candidates = len({endpoint for row in votes for endpoint in row})
    if reference is not None:
        report.reference_seen = any(ip == reference for row in votes for ip, _ in row)
    selected, report.agreeing = votes.most_common(1)[0]
    if report.agreeing < DIRECTORY_QUORUM or 2 * report.agreeing <= report.replies:
        return ()
    report.eligible = len(selected)
    if reference is not None:
        for rank, (ip, _) in enumerate(selected, 1):
            if ip == reference:
                report.reference_rank = rank
                break
    return selected


async def resolve_master(index: int, pin: str, report: DirectoryEvidence) -> str | None:
    """Resolve one UBIA directory master and match its A record against its pinned SHA-256."""
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(2):
            rows = await loop.getaddrinfo(f'm{index}.ubianet.com.', None, family=AF_INET, type=SOCK_DGRAM)
    except TimeoutError:
        report.dns_timeouts += 1
        return None
    except OSError:
        return None
    for *_, endpoint in rows:
        try:
            ip = relay_address(str(endpoint[0]))
        except CameraError:
            continue
        if hashlib.sha256(ip.packed).hexdigest() == pin:
            return str(ip)
    return None


async def query_directory_master(
    master: str,
    request: bytes,
    uid: bytes,
    report: DirectoryEvidence,
    *,
    socket_factory: Callable[..., Any] = socket,
) -> tuple[RelayEndpoint, ...]:
    """Send one UID-only directory datagram over a connected ephemeral UDP socket."""
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(2):
            with socket_factory(AF_INET, SOCK_DGRAM) as sock:
                sock.setblocking(False)
                await loop.sock_connect(sock, (master, DIRECTORY_PORT))
                await loop.sock_sendall(sock, request)
                report.udp.send(len(request))
                # Ignore unrelated datagrams, but bound even a constantly readable socket.
                for _ in range(4):
                    packet = await loop.sock_recv(sock, DIRECTORY_REPLY_SIZE + 1)
                    report.udp.receive(len(packet), DIRECTORY_REPLY_SIZE + 1)
                    if endpoints := candidate_endpoints(packet, uid):
                        return endpoints
                    report.rejected += 1
    except TimeoutError:
        report.query_timeouts += 1
    except OSError:
        pass
    return ()


async def discover_relay_endpoints(
    uid: str,
    report: DirectoryEvidence,
    *,
    reference: str | None = None,
    meter: Meter | None = None,
    master_pins: tuple[str, ...] = MASTER_PINS,
    socket_factory: Callable[..., Any] = socket,
    clock: Callable[[], float] = monotonic,
) -> tuple[RelayEndpoint, ...]:
    """Return fresh, corroborated (ip, port) endpoints. No token, password, wake or static fallback."""
    started = clock()
    try:
        request = wire.directory_query(uid)
        field_uid = wire.field(uid, 20)
        if meter:
            meter.mark('directory_dns')
            meter.check()
        addresses = await asyncio.gather(*(resolve_master(i, pin, report) for i, pin in enumerate(master_pins, 1)))
        report.dns_ms = round((clock() - started) * 1000)
        masters = dict.fromkeys(ip for ip in addresses if ip)
        report.masters = len(masters)
        if len(masters) < DIRECTORY_QUORUM:
            return ()
        if meter:
            meter.mark('directory_queries')
        sent = clock()

        async def timed(master: str) -> tuple[tuple[RelayEndpoint, ...], int]:
            if meter:
                meter.check()
            row = await query_directory_master(master, request, field_uid, report, socket_factory=socket_factory)
            return row, round((clock() - sent) * 1000)

        # Keep collecting all votes. Only the final majority determines which times count.
        observations = await asyncio.gather(*(timed(master) for master in masters))
        report.queries_ms = round((clock() - sent) * 1000)
        report.first_valid_ms = min((ms for row, ms in observations if row), default=None)
        selected = agree_endpoints([row for row, _ in observations], report, reference=reference)
        if selected:
            times = sorted(ms for row, ms in observations if row == selected)
            report.third_agreeing_ms = times[DIRECTORY_QUORUM - 1]
        return selected
    finally:
        report.elapsed_ms = round((clock() - started) * 1000)


def wake_multi_relay(
    udp: MeasuredSocket,
    uid: bytes,
    peers: tuple[RelayEndpoint, ...],
    *,
    meter: Meter | None = None,
    evidence: Any | None = None,
    started_at: float | None = None,
    wake_rounds: int = UCON_WAKE_ROUNDS,
    wake_interval_s: float = DEFAULT_WAKE_INTERVAL_S,
    abort_on_status_3: bool = True,
    validate_peers: bool = True,
    clock: Callable[[], float] = monotonic,
) -> RelayEndpoint:
    """Wake all authorized relay endpoints until one returns P[16] > 0 and P[56] == 2.

    Locks the shared UDP socket onto that single validated source endpoint via
    udp.connect(sender) before returning so credential-bearing access requests
    are never broadcast or sent before status 2.
    """
    if (not isinstance(uid, bytes) or len(uid) != 20
            or not isinstance(peers, tuple) or not 1 <= len(peers) <= 4
            or type(wake_rounds) is not int or wake_rounds < 1
            or isinstance(wake_interval_s, bool) or not isinstance(wake_interval_s, (int, float))
            or not math.isfinite(wake_interval_s) or wake_interval_s <= 0
            or not isinstance(abort_on_status_3, bool)
            or not isinstance(validate_peers, bool)):
        raise CameraError(Stage.OPEN, Reason.INVALID)
    if validate_peers:
        normalized = normalize_endpoints(peers[0], peers[1:])
    elif len(set(peers)) != len(peers):
        raise CameraError(Stage.OPEN, Reason.INVALID)
    else:
        normalized = peers
    stats = WakeEvidence() if evidence is None else evidence
    if meter is not None:
        meter.start('wake')
    origin = clock() if started_at is None else started_at
    deadline = clock() + (wake_rounds * wake_interval_s)
    wake_packet = wire.wake(uid)
    peer_ranks = {peer: rank for rank, peer in enumerate(normalized, 1)}

    for _ in range(wake_rounds):
        if clock() >= deadline:
            break
        round_sent = 0
        udp.settimeout(0.1)
        for peer in normalized:
            try:
                if udp.sendto(wake_packet, peer) == len(wake_packet):
                    stats.wakes += 1
                    round_sent += 1
            except OSError:
                continue
        if round_sent == 0:
            raise CameraError(Stage.OPEN, Reason.UNAVAILABLE)
        stats.wake_rounds += 1

        until = min(deadline, clock() + wake_interval_s)
        while clock() < until:
            remaining = min(deadline, until) - clock()
            if remaining <= 0:
                break
            udp.settimeout(remaining)
            try:
                packet, sender = udp.recvfrom(wire.MAX_PACKET + 1)
            except TimeoutError:
                break
            if clock() >= deadline:
                break
            rank = peer_ranks.get(sender)
            if rank is None:
                stats.ignored_wake_senders += 1
                continue
            reply = wire.decode(packet)
            if (not reply or len(reply) != 68 or wire.command(reply) != wire.WAKE_REPLY
                    or reply[36:56] != uid):
                continue
            stats.wake_replies += 1
            count = reply[16]
            status = reply[56]
            if count == 0:
                stats.wake_zero_count += 1
                continue
            if status == 2:
                udp.connect(sender)
                stats.wake_ack_ms = round((clock() - origin) * 1000)
                stats.relay_rank = rank
                if meter is not None:
                    meter.mark('wake_ack')
                return sender
            if status == 3 and abort_on_status_3:
                raise CameraError(Stage.OPEN, Reason.UNAVAILABLE)
    raise CameraError(Stage.OPEN, Reason.TIMEOUT)
