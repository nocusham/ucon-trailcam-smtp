"""Offline counts of repeated inbound KCP data in an aligned DL04 test recording."""
import bisect
import hashlib
import struct
from dataclasses import asdict, dataclass
from pathlib import Path

from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.h4_transport import kcp_segments

from . import dl04_pcap as pcap


@dataclass
class Counts:
    pushes: int = 0
    repeats: int = 0
    changed: int = 0
    repeated_263: int = 0
    repeat_only_datagrams: int = 0
    repeat_only_udp_bytes: int = 0
    after_last_block: int | None = None
    after_logout_request: int | None = None
    invalid: int = 0


class _Attempt:
    def __init__(self) -> None:
        self.marks: dict[str, int] = {}
        self.counts = Counts()
        self.seen: dict[tuple[bytes, int, int], tuple[int, bytes]] = {}

    def mark(self, label: str, stamp: int) -> None:
        if label == 'last_block':
            self.counts.after_last_block = 0
        elif label == 'logout':
            self.counts.after_logout_request = 0
        self.marks[label] = stamp

    def observe(self, stamp: int, flow: bytes, datagram: bytes) -> None:
        plain = wire.decode(datagram)
        stats = self.counts
        if not plain:
            stats.invalid += 1
            return
        if wire.command(plain) != wire.RELAY_DATA:
            return
        data = plain[16:]
        if not wire.valid_segments(data, int.from_bytes(data[:4], 'little')):
            stats.invalid += 1
            return
        repeats_only = True
        for conv, cmd, fragment, _, sequence, _, body in kcp_segments(data):
            if cmd != 81:
                repeats_only = False
                continue
            stats.pushes += 1
            key = flow, conv, sequence
            fingerprint = fragment, hashlib.sha256(body).digest()
            if key not in self.seen:
                if len(self.seen) >= 65536:
                    raise OverflowError
                self.seen[key] = fingerprint
                repeats_only = False
            elif self.seen[key] != fingerprint:
                stats.changed += 1
                repeats_only = False
            else:
                stats.repeats += 1
                # A whole, self-contained file response. No fragment reassembly.
                if fragment == 0 and len(body) >= 40:
                    kind, channel, size, code = struct.unpack_from('<4I', body)
                    if kind in (4, 0x1000004) and channel == 0 and size == len(body) - 16 and code == 263:
                        stats.repeated_263 += 1
        if repeats_only:
            stats.repeat_only_datagrams += 1
            stats.repeat_only_udp_bytes += len(datagram)
            if stats.after_last_block is not None and stamp >= self.marks['last_block']:
                stats.after_last_block += 1
            if stats.after_logout_request is not None and stamp >= self.marks['logout']:
                stats.after_logout_request += 1


def review(directory: Path) -> list[dict]:
    """Group by recorded attempt and UDP flow. Only fixed aggregate fields leave memory."""
    events, clean = pcap.read_events(directory)
    if not clean:
        raise ValueError
    starts: list[int] = []
    attempts: list[_Attempt] = []
    for row in events:
        if row.get('event') in ('account', 'read_start'):
            starts.append(row['utc_ns'])
            attempts.append(_Attempt())
        if attempts and 'event' in row:
            attempts[-1].mark(row['event'], row['utc_ns'])
    for index, stamp, incoming, flow, datagram in relay_packets(directory, starts):
        if incoming:
            attempts[index].observe(stamp, flow, datagram)
    return [asdict(attempt.counts) for attempt in attempts]


def relay_packets(directory: Path, starts: list[int]):
    """Pair both directions using the relay endpoint first, then the local endpoint."""
    with pcap.private_file(directory / pcap.RAW) as stream:
        for stamp, frame, _ in pcap.packets(stream):
            info = pcap.classify(frame)
            index = bisect.bisect_right(starts, stamp) - 1
            if index < 0 or not info or info[0] != 'relay':
                continue
            udp = 14 + (frame[14] & 15) * 4
            src = frame[26:30] + frame[udp:udp + 2]
            dst = frame[30:34] + frame[udp + 2:udp + 4]
            incoming = info[1] == 'received'
            yield index, stamp, incoming, src + dst if incoming else dst + src, frame[udp + 8:udp + 8 + info[2]]
