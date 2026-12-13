"""Per-attempt measurements. No endpoint, packet, filename or credential is retained."""
from collections.abc import Callable
from dataclasses import dataclass, field
from socket import socket
from time import monotonic

from ._p4p import MAX_PACKET


@dataclass
class UDP:
    sent: int = 0
    sent_bytes: int = 0
    received: int = 0
    received_bytes: int = 0
    possibly_truncated: int = 0

    def send(self, size: int) -> None:
        self.sent += 1
        self.sent_bytes += size

    def receive(self, size: int, limit: int) -> None:
        self.received += 1
        self.received_bytes += size
        self.possibly_truncated += int(size == limit)


@dataclass
class Media:
    frames: int = 0
    payload_bytes: int = 0


@dataclass
class Measurements:
    """Offsets share one origin, immediately before discovery of the account devices."""
    reader: str
    number: int
    at_ms: dict[str, int] = field(default_factory=dict)
    relay_udp: UDP = field(default_factory=UDP)
    by_phase: dict[str, UDP] = field(default_factory=dict)
    before_stop: Media = field(default_factory=Media)
    after_stop: Media | None = None
    blocks: int | None = None
    repeats: int | None = None
    verified_bytes: int | None = None
    temporary_io_us: int | None = None


class Meter:
    """Shared by the native reader and the checkout reference for one attempt only."""

    def __init__(self, reader: str = 'native', number: int = 1, *,
                 clock: Callable[[], float] = monotonic,
                 notify: Callable[[str], None] | None = None,
                 guard: Callable[[], None] | None = None):
        self.data = Measurements(reader, number)
        self.clock = clock
        self.origin = clock()
        self.notify = notify
        self.guard = guard
        self.phase = 'setup'
        self.oversized = 0

    def mark(self, event: str) -> None:
        if event in self.data.at_ms:
            return
        self.data.at_ms[event] = round((self.clock() - self.origin) * 1000)
        if self.notify:
            self.notify(event)

    def start(self, phase: str) -> None:
        self.phase = phase
        self.mark(phase)
        if phase == 'stop_live':
            self.data.after_stop = Media()

    def media(self, payload: int) -> None:
        sample = self.data.after_stop or self.data.before_stop
        sample.frames += 1
        sample.payload_bytes += payload

    def check(self) -> None:
        if self.phase != 'close' and self.guard:
            self.guard()

    def counters(self) -> tuple[UDP, UDP]:
        return self.data.relay_udp, self.data.by_phase.setdefault(self.phase, UDP())


class MeasuredSocket:
    """Observe successful I/O exactly once, including SDK keepalives and rejected datagrams."""

    def __init__(self, udp: socket, meter: Meter):
        self.udp = udp
        self.meter = meter

    def settimeout(self, seconds: float) -> None:
        self.udp.settimeout(seconds)

    def connect(self, address: tuple[str, int]) -> None:
        self.udp.connect(address)

    def getsockname(self) -> tuple[str, int]:
        return self.udp.getsockname()

    def close(self) -> None:
        self.udp.close()

    def _sent(self, size: int) -> int:
        for counters in self.meter.counters():
            counters.send(size)
        return size

    def _received(self, packet: bytes, limit: int) -> bytes:
        for counters in self.meter.counters():
            counters.receive(len(packet), limit)
        self.meter.oversized += int(len(packet) > MAX_PACKET)
        return packet

    def send(self, data: bytes) -> int:
        self.meter.check()
        return self._sent(self.udp.send(data))

    def sendto(self, data: bytes, peer: tuple[str, int]) -> int:
        self.meter.check()
        return self._sent(self.udp.sendto(data, peer))

    def recv(self, limit: int) -> bytes:
        self.meter.check()
        return self._received(self.udp.recv(limit), limit)

    def recvfrom(self, limit: int) -> tuple[bytes, tuple[str, int]]:
        self.meter.check()
        packet, peer = self.udp.recvfrom(limit)
        return self._received(packet, limit), peer
