"""Offline packet timing and length totals for one private, app-filtered capture.

No network operations, address extraction, TLS processing or packet payload reads.
"""
import os
import stat
import struct
import tempfile
from pathlib import Path

from .dl04_evidence import write_json

_MAGIC = {
    b'\xd4\xc3\xb2\xa1': ('<', 10**6), b'\xa1\xb2\xc3\xd4': ('>', 10**6),
    b'\x4d\x3c\xb2\xa1': ('<', 10**9), b'\xa1\xb2\x3c\x4d': ('>', 10**9),
}
_SECTION = b'\x0a\x0d\x0d\x0a'


def _read(stream, n):
    raw = stream.read(n)
    if len(raw) != n:
        raise ValueError
    return raw


def _pcap(stream, total, endian, scale):
    major, minor, _, _, snap, _ = struct.unpack(endian + 'HH4I', _read(stream, 20))
    if (major, minor) != (2, 4):
        raise ValueError
    while stream.tell() < total:
        sec, part, stored, original = struct.unpack(endian + '4I', _read(stream, 16))
        if (part >= scale or not 0 < stored <= min(original, snap)
                or stream.tell() + stored > total):
            raise ValueError
        stream.seek(stored, os.SEEK_CUR)
        yield sec + part / scale, original


def _interface(stream, end, endian):
    _, _, snap = struct.unpack(endian + 'HHI', _read(stream, 8))
    scale, offset = 10**6, 0
    while stream.tell() < end:
        code, size = struct.unpack(endian + 'HH', _read(stream, 4))
        start = stream.tell()
        next_option = start + ((size + 3) & ~3)
        if next_option > end:
            raise ValueError
        if code == 0:
            break
        if code == 9:
            if size != 1:
                raise ValueError
            unit = _read(stream, 1)[0]
            scale = (2 if unit & 128 else 10) ** (unit & 127)
        if code == 14:
            if size != 8:
                raise ValueError
            offset, = struct.unpack(endian + 'q', _read(stream, 8))
        stream.seek(next_option)
    return snap, scale, offset


def _pcapng(stream, total):
    endian = None
    interfaces: list[tuple[int, int, int]] = []
    stream.seek(0)
    while stream.tell() < total:
        start = stream.tell()
        header = _read(stream, 8)
        if header[:4] == _SECTION:
            marker = _read(stream, 4)
            endian = {b'\x4d\x3c\x2b\x1a': '<', b'\x1a\x2b\x3c\x4d': '>'}.get(marker)
            interfaces.clear()
        if not endian:
            raise ValueError
        kind, length = struct.unpack(endian + 'II', header)
        end = start + length - 4
        if length % 4 or length < 12 or end + 4 > total:
            raise ValueError
        if kind == 0x0A0D0D0A and length < 28:
            raise ValueError
        if kind == 1:
            if length < 20:
                raise ValueError
            interfaces.append(_interface(stream, end, endian))
        if kind in (2, 3):
            raise ValueError('Unsupported packet block')
        if kind == 6:
            if length < 32:
                raise ValueError
            index, high, low, stored, original = struct.unpack(endian + '5I', _read(stream, 20))
            if index >= len(interfaces):
                raise ValueError
            snap, scale, offset = interfaces[index]
            if (not 0 < stored <= original or (snap and stored > snap)
                    or stream.tell() + ((stored + 3) & ~3) > end):
                raise ValueError
            yield offset + ((high << 32) + low) / scale, original
        stream.seek(end)
        if struct.unpack(endian + 'I', _read(stream, 4))[0] != length:
            raise ValueError


def _packets(stream, total):
    stream.seek(0)
    magic = _read(stream, 4)
    if magic in _MAGIC:
        yield from _pcap(stream, total, *_MAGIC[magic])
    elif magic == _SECTION:
        yield from _pcapng(stream, total)
    else:
        raise ValueError


def summarize(path: Path, data: dict) -> dict:
    """Bound clock alignment by the whole start/stop brackets, including human delay."""
    windows = {w['label']: w for w in data['windows']}
    start, action, stop = (windows[k] for k in ('app_start', 'app_action', 'app_stop'))
    handle = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(handle, 'rb', buffering=0) as stream:
        file = os.fstat(handle)
        if not stat.S_ISREG(file.st_mode) or not 24 <= file.st_size <= 512 * 1024**2:
            raise ValueError
        first, last = float('inf'), float('-inf')
        packets = size = 0
        for stamp, length in _packets(stream, file.st_size):
            first, last = min(first, stamp), max(last, stamp)
            packets += 1
            size += length
        if not packets:
            raise ValueError
        result = {'packets': packets, 'reported_bytes': size, 'span_s': round(last - first, 3),
                  'alignment': 'unresolved'}
        # The first packet may be late and the last one early. Do not equate either to a button press.
        low, high = start['start'] - first, stop['end'] + 1 - last
        if not data['clock_stable'] or low > high:
            return result
        definite = possible = inside_bytes = 0
        for stamp, length in _packets(stream, file.st_size):
            if stamp + low >= action['start'] + 1 and stamp + high <= action['end']:
                definite += 1
                inside_bytes += length
            elif stamp + high >= action['start'] and stamp + low <= action['end'] + 1:
                possible += 1
        if os.fstat(handle).st_mtime_ns != file.st_mtime_ns:
            raise ValueError
        result.update(alignment='bounded', offset_uncertainty_s=round(high - low, 3),
                      inside_for_all_offsets=definite, inside_reported_bytes=inside_bytes,
                      possibly_inside=possible, outside=packets - definite - possible)
        return result


def review_capture(directory: Path, data: dict, path: Path) -> dict:
    summary = summarize(path, data)
    output = Path(tempfile.mkdtemp(prefix='capture-', dir=directory))
    write_json(output, 'capture-summary.json', summary)
    return summary
