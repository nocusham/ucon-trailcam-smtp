"""Read the isolated Ethernet PCAP without exporting frames, addresses or timestamps."""
import bisect
import json
import os
import stat
import struct
from collections.abc import Iterator
from pathlib import Path
from typing import BinaryIO

from ucon_trailcam_smtp.camera import _p4p as wire

from .dl04_evidence import write_json

RAW = 'traffic.private.pcap'
TIMELINE = 'events.private.jsonl'
LIMIT = 512 * 1024**2
_MAGIC = {
    b'\xd4\xc3\xb2\xa1': ('<', 10**6), b'\xa1\xb2\xc3\xd4': ('>', 10**6),
    b'\x4d\x3c\xb2\xa1': ('<', 10**9), b'\xa1\xb2\x3c\x4d': ('>', 10**9),
}
_PORTS = {53: 'dns', 443: 'https', 10240: 'directory', 20001: 'relay'}


def private_file(path: Path) -> BinaryIO:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    info = os.fstat(fd)
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600 or info.st_nlink != 1):
        os.close(fd)
        raise ValueError
    return os.fdopen(fd, 'rb')


def header(stream: BinaryIO) -> tuple[str, int, int]:
    fmt = _MAGIC.get(stream.read(4))
    if not fmt:
        raise ValueError
    endian, scale = fmt
    major, minor, _, _, snap, link = struct.unpack(endian + 'HH4I', stream.read(20))
    if (major, minor, link) != (2, 4, 1) or not 1518 <= snap <= 2**32 - 1:
        raise ValueError
    return endian, scale, snap


def packets(stream: BinaryIO, *, begin=24, end=None) -> Iterator[tuple[int, bytes, int]]:
    """Yield the intact prefix even when the last write was interrupted."""
    endian, scale, snap = header(stream)
    if not 24 <= begin <= (LIMIT if end is None else end) <= LIMIT:
        raise ValueError
    if begin != 24:
        stream.seek(begin)
    while end is None or stream.tell() < end:
        row = stream.read(16)
        if not row and end is None:
            break
        sec, part, stored, original = struct.unpack(endian + '4I', row)
        if part >= scale or not 0 < stored <= min(snap, original, 131072) or stream.tell() + stored > LIMIT:
            raise ValueError
        data = stream.read(stored)
        if len(data) != stored or (end is not None and stream.tell() > end):
            raise ValueError
        yield sec * 10**9 + part * (10**9 // scale), data, original


def classify(frame: bytes, smtp_port=None) -> tuple[str, str, int] | None:
    """Return scope, direction and transport payload length for supported IPv4 packets."""
    if len(frame) < 14:
        raise ValueError
    if frame[12:14] != b'\x08\x00':
        return None  # e.g. ARP
    ip = frame[14:]
    if len(ip) < 20 or ip[0] >> 4 != 4:
        raise ValueError
    start, end = 4 * (ip[0] & 15), int.from_bytes(ip[2:4], 'big')
    if start < 20 or end > len(ip) or end < start or int.from_bytes(ip[6:8], 'big') & 0x3fff:
        raise ValueError  # unaccounted fragments
    if ip[9] not in (6, 17):
        return None
    data = ip[start:end]
    if len(data) < (20 if ip[9] == 6 else 8):
        raise ValueError
    src, dst = struct.unpack_from('!HH', data)
    if ip[9] == 17:
        if int.from_bytes(data[4:6], 'big') != len(data):
            raise ValueError
        offset = 8
    else:
        offset = 4 * (data[12] >> 4)
        if not 20 <= offset <= len(data):
            raise ValueError
    ports = (53, 443, smtp_port) if ip[9] == 6 else (53, 10240, 20001)
    if (src in ports) == (dst in ports):
        if ip[9] == 17 and src not in ports and dst not in ports:
            plain = wire.decode(data[offset:])
            if plain is not None:
                tag = wire.command(plain) >> 16
                if tag == 0x0024:
                    return 'relay', 'sent', len(data) - offset
                if tag == 0x0042:
                    return 'relay', 'received', len(data) - offset
        return None
    port = src if src in ports else dst
    scope = 'smtp' if ip[9] == 6 and port == smtp_port else _PORTS[port]
    return scope, 'received' if src in ports else 'sent', len(data) - offset


def read_events(directory: Path) -> tuple[list[dict], bool]:
    rows: list[dict] = []
    with private_file(directory / TIMELINE) as file:
        for _ in range(4096):
            row = file.readline(65537)
            if not row:
                return rows, True
            if len(row) > 65536 or not row.endswith(b'\n'):
                break
            try:
                item = json.loads(row)
            except ValueError:
                break
            if (not isinstance(item, dict) or type(item.get('utc_ns')) is not int
                    or type(item.get('monotonic_ns')) is not int
                    or ('event' in item) == ('attempt' in item)):
                break
            rows.append(item)
        else:
            return rows, not file.read(1)
    return rows, False


def _counts(scopes) -> dict:
    return {scope: {'sent': 0, 'received': 0, 'sent_bytes': 0, 'received_bytes': 0}
            for scope in scopes}


def review(directory: Path, *, save: bool = False, recorder_ok: bool = True) -> dict:
    """Compare socket totals with the captured traffic. Never declare zero packet loss."""
    events, clean = read_events(directory)
    marks = [row for row in events if 'event' in row]
    times = [row['utc_ns'] for row in marks]
    drift = [row['utc_ns'] - row['monotonic_ns'] for row in marks]
    aligned = bool(times and times == sorted(times) and max(drift) - min(drift) < 100_000_000)
    from .dl04_coverage import Coverage
    coverage = Coverage(marks)
    counts = _counts([*_PORTS.values(), 'smtp'] if coverage.strict else _PORTS.values())
    # Keep late responses with the preceding attempt. One worker account
    # session may contain several separate native reads.
    starts = [row['utc_ns'] for row in marks if row['event'] == ('read_start' if coverage.strict else 'account')]
    per_attempt = [_counts(('directory', 'relay')) for _ in starts]
    spans: dict[int, list[int]] = {}
    total = truncated = malformed = 0
    last = 0
    with private_file(directory / RAW) as stream:
        try:
            for stamp, data, original in packets(stream):
                total += 1
                if stamp < last or not times or not times[0] - 10**10 <= stamp <= times[-1] + 10**10:
                    aligned = False
                last = stamp
                index = bisect.bisect_right(times, stamp) - 1
                spans.setdefault(index, [total, total])[1] = total
                if len(data) != original:
                    truncated += 1
                    continue
                try:
                    info = classify(data, coverage.port)
                    if coverage.strict:
                        coverage.observe(stream.tell(), data, info)
                except (ValueError, struct.error):
                    malformed += 1
                    continue
                if info:
                    scope, direction, size = info
                    counts[scope][direction] += 1
                    counts[scope][direction + '_bytes'] += size
                    number = bisect.bisect_right(starts, stamp)
                    if number and scope in per_attempt[number - 1]:
                        sample = per_attempt[number - 1][scope]
                        sample[direction] += 1
                        sample[direction + '_bytes'] += size
        except (ValueError, struct.error):
            clean = False
    expected = _counts(('directory', 'relay'))
    socket_truncated = 0
    attempts = [row['attempt'] for row in events if 'attempt' in row]
    reconciled = len(attempts) == len(starts)
    for index, attempt in enumerate(attempts):
        reconciled &= attempt['measurements']['number'] == index + 1
        for scope, udp in (('directory', (attempt.get('directory') or {}).get('udp')),
                           ('relay', attempt['measurements']['relay_udp'])):
            if udp:
                socket_truncated += udp['possibly_truncated']
                for key in expected[scope]:
                    expected[scope][key] += udp[key]
                    if (index >= len(per_attempt) or per_attempt[index][scope][key] < udp[key]
                            or (coverage.strict and per_attempt[index][scope][key] != udp[key])):
                        reconciled = False
    difference = {scope: {key: counts[scope][key] - value for key, value in values.items()}
                  for scope, values in expected.items()}
    deficits = any(v < 0 for group in difference.values() for v in group.values())
    finished = bool(marks and marks[-1]['event'] == 'finished')
    dns_seen = bool(counts['dns']['sent'] and counts['dns']['received'])
    login = any(row['event'] == 'login' for row in marks)
    tls_seen = bool(counts['https']['sent_bytes'] and counts['https']['received_bytes'])
    ok = (recorder_ok and clean and finished and aligned and reconciled and dns_seen and (tls_seen or not login)
          and not (truncated or malformed or deficits))
    if coverage.strict:
        ok = (ok and coverage.complete() and not socket_truncated
              and not any(v for group in difference.values() for v in group.values()))
    report = {'status': 'checked' if ok else 'incomplete', 'packets': total, 'dropped': None,
              'truncated': truncated, 'malformed': malformed, 'aligned': aligned, 'finished': finished,
              'attempts_reconciled': reconciled if aligned and starts else None,
              'readable': clean, 'dns_both_ways': dns_seen, 'https_both_ways': tls_seen,
              'socket_possible_truncations': socket_truncated, 'captured': counts,
              'captured_minus_socket': difference}
    if coverage.strict:
        report['exchanges'] = coverage.totals()
        report['captured_by_read'] = per_attempt
    if save:
        write_json(directory, 'ranges.private.json', {
            'aligned': aligned,
            'events': [dict(row, packet_range=spans.get(i) if aligned else None)
                       for i, row in enumerate(marks)],
            'before_start': spans.get(-1) if aligned else None,
        })
        write_json(directory, 'capture-summary.json', report)
    return report
