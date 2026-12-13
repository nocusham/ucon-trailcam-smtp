"""One read-only DL04 readiness check with relay selection before binding."""
import secrets
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from socket import AF_INET, SOCK_DGRAM, socket
from time import monotonic

from kcp.extension import KCP

from ..h4_compat import matches_requested_conv
from . import _p4p as wire
from .contracts import CameraError, Reason, Recording, SDPage, Stage, Transfer
from .dl04_discovery import relay_address

_MAX_FRAME = 2 * 1024 * 1024
_READ_SETTINGS = struct.pack('<4I4x', 3, 0, 4, 960)


@dataclass
class SessionEvidence:
    """Only coarse milestones and counters. No device or session identifiers."""
    phase: str = 'initial'
    wakes: int = 0
    relay_rank: int | None = None
    requests: int = 0
    udp_sent_bytes: int = 0
    udp_received_bytes: int = 0
    oversized_datagrams: int = 0
    kcp_datagrams: int = 0
    rejected_kcp: int = 0
    wake_ack_ms: int | None = None
    bound_ms: int | None = None
    first_media_ms: int | None = None
    settings_acked: bool = False
    close: str = 'not_bound'
    reply_bytes: int | None = None
    status_zero: bool | None = None
    close_ms: int | None = None
    conversation_echo: bool | None = None
    binding_echo: bool | None = None
    route_echo: bool | None = None
    local_closed: bool = False


def _frames(buffer: bytearray, message: bytearray) -> Iterator[tuple[int, int, int]]:
    """Drain complete RDT headers, retaining only an unfinished frame across messages."""
    buffer.extend(message)
    while len(buffer) >= 16:
        kind, _, size, code = struct.unpack_from('<4I', buffer)
        if size + 16 > _MAX_FRAME:
            raise CameraError(Stage.OPEN, Reason.INVALID)
        if len(buffer) < size + 16:
            return
        del buffer[:size + 16]
        yield kind, code, size


class DL04Reader:
    """Single-use Reader. Construction performs no I/O. Use through ReadSession."""

    def __init__(self, uid: str, password: str, *, relay: str, alternatives: tuple[str, ...] = ()):
        if len(alternatives) > 3 or len({relay, *alternatives}) != 1 + len(alternatives):
            raise CameraError(Stage.OPEN, Reason.INVALID)
        self._peer = (str(relay_address(relay)), 20001)
        self._alternatives = tuple((str(relay_address(ip)), 20001) for ip in alternatives)
        self._uid = wire.field(uid, 20)
        self._password = wire.field(password, 16)
        self._udp: socket | None = None
        self._alive: bytes | None = None
        self._used = False
        self._start = 0.0
        self.evidence = SessionEvidence()

    def _send(self, packet: bytes) -> None:
        assert self._udp is not None
        self._udp.settimeout(0.1)
        if self._udp.send(packet) != len(packet):
            raise CameraError(Stage.OPEN, Reason.FAILED)
        self.evidence.udp_sent_bytes += len(packet)

    def _receive(self, deadline: float, *, poll_until: float | None = None) -> bytes | None:
        assert self._udp is not None
        remaining = (deadline if poll_until is None else min(deadline, poll_until)) - monotonic()
        if remaining <= 0:
            return None
        self._udp.settimeout(remaining)
        try:
            packet = self._udp.recv(wire.MAX_PACKET + 1)
        except TimeoutError:
            return None
        self.evidence.udp_received_bytes += len(packet)
        if len(packet) > wire.MAX_PACKET:
            self.evidence.oversized_datagrams += 1
        return wire.decode(packet) if monotonic() < deadline else None

    def _wake(self) -> None:
        self.evidence.phase = 'wake'
        wake = wire.wake(self._uid)
        deadline = monotonic() + 4
        peers = (self._peer, *self._alternatives)
        for rank, peer in enumerate(peers, 1):
            if monotonic() >= deadline:
                break
            if self._udp is not None:
                self._udp.close()
                self._udp = None
            # A fresh connected socket also discards queued replies from earlier peers.
            self._udp = socket(AF_INET, SOCK_DGRAM)
            self._udp.settimeout(1)
            try:
                self._udp.connect(peer)
                for _ in range(8 // len(peers)):
                    if monotonic() >= deadline:
                        break
                    self._send(wake)
                    self.evidence.wakes += 1
                    until = min(deadline, monotonic() + 0.5)
                    while monotonic() < until:
                        reply = self._receive(deadline, poll_until=until)
                        if (reply and len(reply) == 68 and wire.command(reply) == wire.WAKE_REPLY
                                and reply[36:56] == self._uid):
                            self.evidence.wake_ack_ms = round((monotonic() - self._start) * 1000)
                            self.evidence.relay_rank = rank
                            return
            except OSError:
                if rank == len(peers):
                    raise
        raise TimeoutError

    def _bind(self, conv: bytes) -> bytes:
        assert self._udp is not None
        self.evidence.phase = 'binding'
        request = wire.request(self._uid, self._password, conv, self._udp.getsockname())
        deadline = monotonic() + 8
        while monotonic() < deadline:
            self._send(request)
            self.evidence.requests += 1
            until = min(deadline, monotonic() + 1)
            while monotonic() < until:
                reply = self._receive(deadline, poll_until=until)
                if reply and matches_requested_conv(reply, conv):
                    self.evidence.bound_ms = round((monotonic() - self._start) * 1000)
                    return reply
        raise TimeoutError

    def _read_settings(self, alive: bytes) -> None:
        keepalive = wire.bind(alive)
        self._send(keepalive)
        started = monotonic()
        next_bind = started + 1
        conv = int.from_bytes(alive[24:28], 'little')
        kcp = KCP(int.from_bytes(alive[24:28], 'little', signed=True),
                  no_delay=True, update_interval=10, resend_count=0, no_congestion_control=True,
                  send_window_size=128, receive_window_size=256)
        # Native KCP callbacks cannot propagate Python socket exceptions.
        outgoing: list[bytes] = []
        kcp.include_outbound_handler(lambda _, data: outgoing.append(data))

        def flush() -> None:
            kcp.flush()
            for data in outgoing:
                self._send(wire.encode(0x00241409, data, route=alive[6:8]))
            outgoing.clear()

        self.evidence.phase = 'media'
        buffer = bytearray()
        requested = False
        predates_ack = False
        deadline = started + 20
        while (now := monotonic()) < deadline:
            if now >= next_bind:
                self._send(keepalive)
                next_bind = now + 1
            kcp.update(int((now - started) * 1000))
            flush()
            reply = self._receive(deadline, poll_until=now + 0.02)
            if not reply or wire.command(reply) != wire.RELAY_DATA:
                continue
            if not wire.valid_segments(reply[16:], conv):
                self.evidence.rejected_kcp += 1
                continue
            kcp.receive(reply[16:])
            self.evidence.kcp_datagrams += 1
            flush()  # Acknowledge even the datagram that completes readiness.
            if requested and kcp.get_outbound_packets() == 0:
                self.evidence.settings_acked = True
            media = False
            while message := kcp.get_received():
                for kind, code, size in _frames(buffer, message):
                    eligible = self.evidence.settings_acked and not predates_ack
                    predates_ack = False
                    if kind == 0x11 and size > 16:
                        media = True
                    if eligible and kind == 4 and code == 961:
                        if size != 368:
                            raise CameraError(Stage.OPEN, Reason.INVALID)
                        if monotonic() >= deadline:
                            raise TimeoutError
                        self.evidence.phase = 'ready'
                        return
            if not self.evidence.settings_acked:
                # Ignore older replies even if the remaining bytes arrive after the ACK.
                predates_ack = bool(buffer)
            if media and not requested:
                self.evidence.first_media_ms = round((monotonic() - self._start) * 1000)
                if monotonic() >= deadline:
                    raise TimeoutError
                self.evidence.phase = 'settings'
                kcp.enqueue(_READ_SETTINGS)
                flush()
                requested = True
                deadline = monotonic() + 15
        raise TimeoutError

    def open(self) -> str:
        if self._used:
            raise CameraError(Stage.OPEN, Reason.CLOSED)
        self._used = True
        self._start = monotonic()
        self._wake()
        self._alive = self._bind(secrets.token_bytes(4))
        self._read_settings(self._alive)
        return self._uid.rstrip(b'\0').decode('ascii')

    def pages(self, begin: int, end: int) -> tuple[SDPage, ...]:
        raise CameraError(Stage.LIST, Reason.UNAVAILABLE)

    def original(self, recording: Recording) -> Transfer:
        raise CameraError(Stage.DOWNLOAD, Reason.UNAVAILABLE)

    def _logout(self, alive: bytes) -> None:
        self.evidence.close = 'send_error'
        self._send(wire.logout(alive))
        self.evidence.close = 'receive_error'
        deadline = monotonic() + 1.5
        while monotonic() < deadline:
            reply = self._receive(deadline)
            if reply and wire.command(reply) == wire.CLOSE_REPLY:
                self.evidence.reply_bytes = len(reply)
                # Record only a comparison, never the identifier or raw reply.
                self.evidence.conversation_echo = alive[24:28] in reply[16:]
                if len(reply) in (124, 212):
                    self.evidence.route_echo = reply[58:60] == alive[12:14]
                    self.evidence.binding_echo = reply[60:68] == alive[20:28]
                if len(reply) in (52, 68, 124, 212):
                    self.evidence.status_zero = reply[16:20] == bytes(4)
                self.evidence.close = 'reply'
                return
        self.evidence.close = 'timeout'

    def close(self) -> bool:
        self._used = True
        self._password = b''
        if self._udp is not None:
            closing = monotonic()
            try:
                if self._alive is not None:
                    self._logout(self._alive)
            finally:
                udp, self._udp, self._alive = self._udp, None, None
                udp.close()
                self.evidence.local_closed = True
                self.evidence.close_ms = round((monotonic() - closing) * 1000)
        # A correlated reply by itself does not establish server-side release.
        return False
