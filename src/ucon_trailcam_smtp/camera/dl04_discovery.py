"""Read the DL04 relay directory for one device already selected on the owner account."""
import asyncio
import hashlib
from collections import Counter
from dataclasses import dataclass, field
from ipaddress import IPv4Address
from socket import AF_INET, SOCK_DGRAM, socket
from time import monotonic

from . import _p4p as wire
from .contracts import CameraError, Reason, Stage
from .dl04_metrics import UDP, Meter

# SHA-256 of each public bootstrap A record (four network-order bytes), m1 through m6.
# Source: mahumadad/ubox-p4p at 6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8,
# docs/ENDPOINTS.md section 6.1. The reference test checks the SDK independently.
# Pins constrain DNS changes. They cannot authenticate the contents of UDP packets.
_MASTER_PINS = (
    '040fc1cb9e9920c293847d8847dd8df20e4f9ca75fed46b4152d15be47967a0c',
    '8f6e958004c55f4845af0faa7da82a0c33d95739293184090d878acab0a27f06',
    '6e9f139eab9302e45554ae944a8f8628654527a0a88cbcbb6b284268109e381d',
    'b7792aa1ef3b80cf32d33d788136d22e4a2c4c63a00a11923f9425e79c9923ea',
    'a8357160e8b417c19d4bf82f38f7534acf7be7ac8ad0d1396b062e433eac8ce0',
    '58a0c95252c88b057e4d3d5ff5d4063ce36be63e1f9011953648520d59a9291b',
)
_QUORUM = 3
_PORT = 10240
_REPLY_SIZE = 152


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


def relay_address(value: str) -> IPv4Address:
    """Only public unicast IPv4 destinations can participate in a DL04 session."""
    try:
        ip = IPv4Address(value)
    except ValueError:
        raise CameraError(Stage.OPEN, Reason.INVALID) from None
    if not ip.is_global or ip.is_multicast or ip.is_reserved:
        raise CameraError(Stage.OPEN, Reason.INVALID)
    return ip


def candidates(packet: bytes, uid: bytes) -> tuple[str, ...]:
    """The known directory layout has four network-order address slots."""
    if len(packet) != _REPLY_SIZE:
        return ()
    plain = packet if packet.startswith(wire.MAGIC) else wire.decode(packet)
    if (plain is None or int.from_bytes(plain[4:6], 'little') != _REPLY_SIZE - 16
            or wire.command(plain) != wire.DIRECTORY_REPLY or plain[20:40] != uid):
        return ()
    addresses: dict[str, None] = {}
    for offset in range(72, 88, 4):
        slot = plain[offset:offset + 4]
        if slot == bytes(4):
            continue
        try:
            address = relay_address(str(IPv4Address(slot)))
        except CameraError:
            return ()
        addresses[str(address)] = None
    return tuple(addresses)


async def _resolve(index: int, pin: str, report: DirectoryEvidence) -> str | None:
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


async def _query(master: str, request: bytes, uid: bytes, report: DirectoryEvidence) -> tuple[str, ...]:
    """One connected ephemeral socket and one UID-only datagram per distinct server."""
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(2):
            with socket(AF_INET, SOCK_DGRAM) as sock:
                sock.setblocking(False)
                await loop.sock_connect(sock, (master, _PORT))
                await loop.sock_sendall(sock, request)
                report.udp.send(len(request))
                # Ignore unrelated datagrams, but bound even a constantly readable socket.
                for _ in range(4):
                    packet = await loop.sock_recv(sock, _REPLY_SIZE + 1)
                    report.udp.receive(len(packet), _REPLY_SIZE + 1)
                    if addresses := candidates(packet, uid):
                        return addresses
                    report.rejected += 1
    except TimeoutError:
        report.query_timeouts += 1
    except OSError:
        pass
    return ()


async def discover_relays(uid: str, report: DirectoryEvidence, *, reference: str | None = None,
                          meter: Meter | None = None) -> tuple[str, ...]:
    """Return fresh, corroborated candidates. No token, password, wake or static fallback."""
    started = monotonic()
    try:
        request = wire.directory_query(uid)
        field = wire.field(uid, 20)
        if meter:
            meter.mark('directory_dns')
            meter.check()
        addresses = await asyncio.gather(*(_resolve(i, pin, report) for i, pin in enumerate(_MASTER_PINS, 1)))
        report.dns_ms = round((monotonic() - started) * 1000)
        masters = dict.fromkeys(ip for ip in addresses if ip)
        report.masters = len(masters)
        if len(masters) < _QUORUM:
            return ()
        if meter:
            meter.mark('directory_queries')
        sent = monotonic()

        async def timed(master: str) -> tuple[tuple[str, ...], int]:
            if meter:
                meter.check()
            row = await _query(master, request, field, report)
            return row, round((monotonic() - sent) * 1000)

        # Keep collecting all votes. Only the final majority determines which times count.
        observations = await asyncio.gather(*(timed(master) for master in masters))
        report.queries_ms = round((monotonic() - sent) * 1000)
        report.first_valid_ms = min((ms for row, ms in observations if row), default=None)
        selected = agree([row for row, _ in observations], report, reference=reference)
        if selected:
            times = sorted(ms for row, ms in observations if row == selected)
            report.third_agreeing_ms = times[_QUORUM - 1]
        return selected
    finally:
        report.elapsed_ms = round((monotonic() - started) * 1000)


def agree(replies: list[tuple[str, ...]], report: DirectoryEvidence, *,
          reference: str | None = None) -> tuple[str, ...]:
    """Require one ordered list from at least three distinct peers and a strict majority."""
    votes = Counter(row for row in replies if row)
    report.replies = sum(votes.values())
    if not votes:
        return ()
    report.candidates = len({ip for row in votes for ip in row})
    if reference is not None:
        report.reference_seen = any(reference in row for row in votes)
    selected, report.agreeing = votes.most_common(1)[0]
    if report.agreeing < _QUORUM or 2 * report.agreeing <= report.replies:
        return ()
    report.eligible = len(selected)
    if reference in selected:
        report.reference_rank = selected.index(reference) + 1
    return selected
