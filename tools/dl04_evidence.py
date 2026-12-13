"""Private, local DL04 observation windows and an aggregate-only field summary."""
import json
import os
import platform
import tempfile
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, time

from ucon_trailcam_smtp.camera.dl04 import TOLERANCE

from .s56_ubia import OBSERVATION_SECONDS


def write_json(directory: Path, name: str, data: dict) -> None:
    fd, pending = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as out:
            json.dump(data, out, indent=2, allow_nan=False)
            out.write('\n')
            out.flush()
            os.fsync(out.fileno())
        os.replace(pending, directory / name)
    finally:
        Path(pending).unlink(missing_ok=True)


def utc(stamp: int) -> str:
    return datetime.fromtimestamp(stamp, UTC).isoformat()


def window_for(stamp: int, record: dict) -> str:
    if not record['clock_stable']:
        return 'clock_uncertain'
    labels = [w['label'] for w in record['windows']
              if w['start'] - TOLERANCE <= stamp <= w['end'] + TOLERANCE]
    if len(labels) > 1:
        return 'overlap'
    return labels[0] if labels else 'outside'


def counts(record: dict) -> dict:
    by_window = {w['label']: 0 for w in record['windows']}
    for photo in record['photos']:
        group = 'conflict' if photo['conflict'] else window_for(photo['stamp'], record)
        by_window[group] = by_window.get(group, 0) + 1
    return by_window


class Journal:
    """Raw item IDs only live in memory. Never serialize the lookup table."""

    def __init__(self, directory: Path, *, demo: bool, revision: str):
        self.directory = directory
        self.origin = time()
        self.start = monotonic()
        self.simulated_seconds = 0
        self.by_id: dict[str, dict] = {}
        self.data: dict = {
            'format': 1, 'mode': 'rehearsal' if demo else 'live',
            'revision': revision, 'python': platform.python_version(),
            'status': 'in_progress', 'clock_stable': True, 'windows': [], 'photos': [],
            'samples': [], 'sessions': [], 'readings': [], 'late_sample': False,
            'started_utc': utc(int(self.origin)),
        }
        self.save()

    def now(self) -> int:
        wall = time()
        if abs(wall - self.origin - (monotonic() - self.start)) > TOLERANCE:
            self.data['clock_stable'] = False
        return int(wall) + self.simulated_seconds

    def window(self, label: str, start: int, end: int) -> None:
        self.data['windows'].append({'label': label, 'start': start, 'end': end,
                                         'start_utc': utc(start), 'end_utc': utc(end)})
        self.save()

    def observe(self, sample, begin: int, end: int, *, final: bool = False) -> None:
        seen = self.now()
        unique = set()
        for key, stamp in sample.photos:
            if key not in self.by_id:
                photo = {'alias': len(self.by_id) + 1, 'stamp': stamp, 'capture_utc': utc(stamp),
                             'first_seen_utc': utc(seen), 'first_seen_delay_s': seen - stamp,
                             'sightings': 0, 'conflict': False}
                self.by_id[key] = photo
                self.data['photos'].append(photo)
            photo = self.by_id[key]
            if photo['stamp'] != stamp:
                photo['conflict'] = True
            if key not in unique:
                photo['sightings'] += 1
                unique.add(key)
        self.data['samples'].append({'begin_utc': utc(begin), 'end_utc': utc(end),
                                         'read_utc': utc(seen), 'rejected': sample.rejected,
                                         'other_types': sample.other_types, 'distinct': len(unique),
                                         'repeats': len(sample.photos) - len(unique)})
        motions = [w for w in self.data['windows'] if w['label'].startswith('motion_')]
        if final and motions:
            self.data['late_sample'] = (self.data['clock_stable'] and not sample.rejected
                                        and not any(p['conflict'] for p in self.data['photos'])
                                        and begin <= motions[0]['start'] - TOLERANCE
                                        and end >= motions[-1]['end'] + OBSERVATION_SECONDS)
        self.save()

    def session(self, attempt, start: int, stop: int) -> None:
        self.data['sessions'].append(asdict(attempt))
        if attempt.session is None or not attempt.session.wakes:
            self.save()
            return
        # Include the short period after local closure in wake-related observations.
        self.window(f"relay_{len(self.data['sessions'])}", start, stop + 30)

    def save(self) -> None:
        self.data['elapsed_s'] = round(monotonic() - self.start, 1)
        for photo in self.data['photos']:
            photo['window'] = window_for(photo['stamp'], self.data)
        summary = {k: self.data[k] for k in (
            'mode', 'revision', 'python', 'status', 'clock_stable', 'elapsed_s', 'sessions',
            'late_sample', 'readings', 'cloud_error', 'idle_s', 'app') if k in self.data}
        summary['type_1_by_window'] = counts(self.data)
        summary['samples'] = len(self.data['samples'])
        summary['rejected_rows'] = sum(s['rejected'] for s in self.data['samples'])
        summary['pir_confirmation'] = 'open'
        summary['remote_release'] = 'unconfirmed'
        write_json(self.directory, 'timeline.private.json', self.data)
        write_json(self.directory, 'summary.json', summary)
