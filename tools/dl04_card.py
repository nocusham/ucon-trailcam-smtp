"""Offline SD inventory. Never execute card data or open a card database for writing."""
import hashlib
import io
import os
import re
import sqlite3
import stat
import struct
import tempfile
from collections import Counter
from contextlib import closing
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from ucon_trailcam_smtp.camera.dl04 import TOLERANCE

from .dl04_evidence import utc, window_for, write_json

_TIME = re.compile(r'(?<!\d)(20\d{2})[-/]?(\d\d)[-/]?(\d\d)[ T_-](\d\d)[:_-]?(\d\d)[:_-]?(\d\d)(?!\d)')
_LIMIT = 16 * 1024 * 1024
_BUDGET = 512 * 1024 * 1024
_MAX_FILES = 50000


def _times(text: str, zone: ZoneInfo) -> list[int]:
    match = _TIME.search(text)
    if not match:
        return []
    try:
        year, month, day, hour, minute, second = map(int, match.groups())
        local = datetime(year, month, day, hour, minute, second)
    except ValueError:
        return []
    # Keep both folds and reject nonexistent local times during a daylight-saving gap.
    stamps = {int(local.replace(tzinfo=zone, fold=fold).timestamp()) for fold in (0, 1)}
    return sorted(t for t in stamps if datetime.fromtimestamp(t, zone).replace(tzinfo=None) == local)


def _kind(path: Path) -> str | None:
    name = path.name.lower()
    if name.endswith(('.jpg', '.jpeg')):
        return 'jpeg'
    if name.endswith(('.db', '.dup', '.idx', '.dat', '.sqlite', '.sqlite3', '.bin')):
        return 'database'
    if name.endswith(('-wal', '-shm', '-journal')):
        return 'sidecar'
    if 'log' in name or name.endswith('.txt'):
        return 'log'
    return None


def _inventory(root: Path, skipped: Counter, data: dict, zone: ZoneInfo):
    device = root.stat().st_dev
    budget = _BUDGET
    visited = 0
    windows = data['windows']
    targets = {p['stamp'] for p in data['photos']}

    def inaccessible(_error):
        skipped['unreadable'] += 1

    for folder, dirs, names, fd in os.fwalk(root, follow_symlinks=False, onerror=inaccessible):
        dirs.sort(reverse=True)
        for name in list(dirs):
            entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if not stat.S_ISDIR(entry.st_mode) or entry.st_dev != device:
                dirs.remove(name)
                skipped['links_or_mounts'] += 1
        # Leave room for test photos and metadata on cards with years of older images.
        for name in sorted(names, reverse=True):
            visited += 1
            if visited > _MAX_FILES:
                skipped['file_limit'] += 1
                return
            path = Path(folder, name)
            kind = _kind(path)
            if not kind:
                skipped['other_files'] += 1
                continue
            if kind == 'jpeg' and windows and data['clock_stable']:
                times = _times(path.stem, zone)
                if times and not any(
                        any(w['start'] - 120 <= t <= w['end'] + 120 for w in windows)
                        or any(t + delta in targets for delta in range(-TOLERANCE, TOLERANCE + 1))
                        for t in times):
                    skipped['outside_time_range'] += 1
                    continue
            try:
                entry = os.stat(name, dir_fd=fd, follow_symlinks=False)
                if not stat.S_ISREG(entry.st_mode) or entry.st_dev != device:
                    skipped['nonregular'] += 1
                    continue
                if entry.st_size > _LIMIT or entry.st_size > budget:
                    skipped['size_limit'] += 1
                    continue
                handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
                with os.fdopen(handle, 'rb') as stream:
                    if not os.path.samestat(entry, os.fstat(handle)):
                        raise OSError
                    payload = stream.read(entry.st_size + 1)
                    if len(payload) != entry.st_size:
                        raise OSError
            except OSError:
                skipped['unreadable'] += 1
                continue
            budget -= len(payload)
            yield path, kind, payload


def _jpeg(payload: bytes) -> dict:
    from PIL import Image

    if not payload.startswith(b'\xff\xd8') or not payload.endswith(b'\xff\xd9'):
        return {'header': 'invalid'}
    try:
        with Image.open(io.BytesIO(payload), formats=['JPEG']) as image:
            width, height = image.size
            image.verify()
    except (OSError, ValueError, Image.DecompressionBombError):
        return {'header': 'invalid'}
    return {'header': 'jpeg', 'width': width, 'height': height,
                'md5': hashlib.md5(payload, usedforsecurity=False).hexdigest()}


def _database(payload: bytes, sidecars: bool, targets: set[int]) -> dict:
    result = {'format': 'unidentified', 'sidecars': sidecars}
    # Search for possible epoch words only. No DL04 record layout is established.
    for endian, tag in (('<', 'little'), ('>', 'big')):
        result[tag + '_epoch_hits'] = sum(struct.pack(endian + 'I', stamp) in payload
                                          for stamp in sorted(targets)[:128])
    if not payload.startswith(b'SQLite format 3\0'):
        return result
    result['format'] = 'sqlite_header'
    if sidecars or not hasattr(sqlite3.Connection, 'deserialize'):
        return result
    try:
        with closing(sqlite3.connect(':memory:')) as db:
            db.deserialize(payload)
            db.execute('PRAGMA trusted_schema=OFF')
            db.execute('PRAGMA query_only=ON')
            db.set_progress_handler(lambda: 1, 100000)
            result['tables'] = db.execute("SELECT COUNT(*) FROM sqlite_schema WHERE type='table'").fetchone()[0]
    except sqlite3.Error:
        result['schema_unavailable'] = True
    return result


def _log(payload: bytes, zone: ZoneInfo, data: dict) -> dict:
    totals: Counter[str] = Counter()
    for line in io.BytesIO(payload):
        text = line[:4096].decode('utf-8', errors='replace')
        markers = set(re.findall(r'(?<![a-z])(?:pir|wake|relay)', text.lower()))
        if not markers:
            continue
        stamps = _times(text, zone)
        group = window_for(stamps[0], data) if len(stamps) == 1 else 'unknown_time'
        for marker in markers:
            totals[f'{group}_{marker}'] += 1
    return dict(totals)


def _compare(images: list[dict], data: dict) -> dict:
    """Compare every neighbor in both directions. Never select an original by time."""
    results: Counter[str] = Counter()
    candidates = []
    for image in images:
        times = image['times']
        choices = [p for p in data['photos'] if any(abs(t - p['stamp']) <= TOLERANCE for t in times)]
        candidates.append(choices)
    uses = Counter(p['alias'] for choices in candidates for p in choices)
    for image, choices in zip(images, candidates):
        if not data['clock_stable'] or len(image['times']) != 1 or image['header'] != 'jpeg':
            status = 'unresolved'
        elif not choices:
            status = 'no_cloud_candidate'
        elif (len(choices) != 1 or uses[choices[0]['alias']] != 1 or choices[0]['conflict']
              or image['window'] == 'overlap'):
            status = 'ambiguous'
        else:
            status = 'time_candidate'
        image['candidate_aliases'] = [p['alias'] for p in choices]
        image['comparison'] = status
        results[status] += 1
    return dict(results)


def review(source: Path, directory: Path, data: dict, *, copy: bool, zone_name: str = 'UTC') -> dict:
    zone = ZoneInfo(zone_name)
    if source.is_symlink() or directory.is_symlink():
        raise ValueError
    root, directory = source.resolve(strict=True), directory.resolve(strict=True)
    info = directory.stat()
    if (not root.is_dir() or root in (Path('/'), Path.home()) or root.is_relative_to(directory)
            or directory.is_relative_to(root) or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError
    if not copy and not os.statvfs(root).f_flag & os.ST_RDONLY:
        raise ValueError

    files, images = [], []
    skipped: Counter[str] = Counter()
    targets = {p['stamp'] for p in data['photos'] if not p['conflict'] and 0 < p['stamp'] < 2**32}
    for path, kind, payload in _inventory(root, skipped, data, zone):
        item = {'path': str(path.relative_to(root)), 'kind': kind, 'bytes': len(payload),
                'sha256': hashlib.sha256(payload).hexdigest()}
        if kind == 'jpeg':
            times = _times(path.stem, zone)
            item.update(_jpeg(payload))
            item.update(times=times, filename_utc=[utc(t) for t in times],
                        window=window_for(times[0], data) if len(times) == 1 else 'unknown_time')
            images.append(item)
        elif kind == 'database':
            sidecars = any(os.path.lexists(path.with_name(path.name + suffix))
                           for suffix in ('-wal', '-shm', '-journal'))
            item.update(_database(payload, sidecars, targets))
        elif kind == 'log':
            item['markers'] = _log(payload, zone, data)
        files.append(item)
    databases = [f for f in files if f['kind'] == 'database']
    duplicate_sets = Counter(db['sha256'] for db in databases if db['bytes'])
    summary = {
        'files_by_kind': dict(Counter(f['kind'] for f in files)), 'skipped': dict(skipped),
        'jpeg_by_window': dict(Counter(i['window'] for i in images if i['header'] == 'jpeg')),
        'provisional_comparison': _compare(images, data),
        'identical_database_groups': sum(n > 1 for n in duplicate_sets.values()),
        'sqlite_headers': sum(db['format'] == 'sqlite_header' for db in databases),
        'databases_with_epoch_candidates': sum(bool(db['little_epoch_hits'] or db['big_epoch_hits'])
                                              for db in databases),
        'log_marker_counts': dict(sum((Counter(f['markers']) for f in files if f['kind'] == 'log'), Counter())),
        'capture_confirmation': 'open',
    }
    output = Path(tempfile.mkdtemp(prefix='review-', dir=directory))
    write_json(output, 'inventory.private.json', {'assumed_zone': zone_name, 'files': files})
    write_json(output, 'card-summary.json', summary)
    return summary
