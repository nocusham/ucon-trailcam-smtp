"""Offline KCP feedback timing for a verified series of private DL04 original pairs."""
import argparse
import hashlib
import heapq
import json
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.h4_transport import kcp_segments

from . import dl04_pcap as pcap
from . import dl04_series as series
from .dl04_repeats import relay_packets

_PHASES = ('before_data', 'transfer', 'tail', 'after_logout')
_MARKS = ('data_request', 'last_block', 'logout')
_OUTBOUND = 0x00241409


@dataclass
class _Push:
    first: int
    fingerprint: tuple[int, bytes]
    direct: int | None = None
    cumulative: int | None = None
    copies: list[int] = field(default_factory=list)


class _Stream:
    """One flow and conversation. Short traces span much less than half the sequence space."""

    def __init__(self, base: int):
        self.base = base
        self.pushes: dict[int, _Push] = {}
        self.pending: list[tuple[int, int]] = []

    def offset(self, sequence: int) -> int:
        return ((sequence - self.base + 2**31) % 2**32) - 2**31

    def feedback(self, stamp: int, command: int, sequence: int, una: int) -> None:
        if command == 82 and (push := self.pushes.get(sequence)) and push.direct is None:
            push.direct = stamp
        # Every outgoing KCP header carries UNA, the first sequence still outstanding.
        while self.pending and self.pending[0][0] < self.offset(una):
            _, sn = heapq.heappop(self.pending)
            self.pushes[sn].cumulative = stamp


class _Attempt:
    def __init__(self, marks: tuple[int, ...]):
        if len(marks) != 3 or marks != tuple(sorted(marks)):
            raise ValueError
        self.marks = marks
        self.streams: dict[tuple[bytes, int], _Stream] = {}
        self.packets: Counter[str] = Counter()
        self.unique = self.repeats = 0

    def observe(self, stamp: int, incoming: bool, flow: bytes, datagram: bytes) -> None:
        plain = wire.decode(datagram)
        if not plain:
            raise ValueError
        if wire.command(plain) != (wire.RELAY_DATA if incoming else _OUTBOUND):
            return
        data = plain[16:]
        if not wire.valid_segments(data, int.from_bytes(data[:4], 'little')):
            raise ValueError
        kinds = set()
        for conv, cmd, fragment, _, sn, una, body in kcp_segments(data):
            key = flow, conv
            stream = self.streams.get(key)
            if not incoming:
                if stream:
                    stream.feedback(stamp, cmd, sn, una)
                continue
            if cmd != 81:
                kinds.add('control')
                continue
            if stream is None:
                stream = self.streams[key] = _Stream(sn)
            fingerprint = fragment, hashlib.sha256(body).digest()
            push = stream.pushes.get(sn)
            if push is None:
                self.unique += 1
                if self.unique > 65536:
                    raise OverflowError
                stream.pushes[sn] = _Push(stamp, fingerprint)
                heapq.heappush(stream.pending, (stream.offset(sn), sn))
                kinds.add('new')
            elif push.fingerprint != fingerprint:
                raise ValueError
            else:
                self.repeats += 1
                if self.repeats > 262144:
                    raise OverflowError
                push.copies.append(stamp)
                kinds.add('repeat')
        if 'repeat' in kinds:
            self.packets['repeat_only' if len(kinds) == 1 else 'mixed_with_repeat'] += 1


def _distribution(values: list[int]) -> list[int] | None:
    """Nearest-rank p50, p90 and p99 in microseconds, including zero-delay observations."""
    if not values:
        return None
    data = sorted(values)
    return [data[(len(data) * q - 1) // 100] // 1000 for q in (50, 90, 99)]


class _Totals:
    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.phases: Counter[str] = Counter()
        self.delays: dict[str, list[int]] = {k: [] for k in (
            'first_feedback', 'feedback_repeated', 'feedback_once', 'first_repeat', 'repeat_after_feedback')}

    def add(self, attempt: _Attempt) -> None:
        self.counts.update(attempt.packets)
        self.counts.update(unique=attempt.unique, repeats=attempt.repeats)
        for stream in attempt.streams.values():
            for push in stream.pushes.values():
                times = [t for t in (push.direct, push.cumulative) if t is not None]
                first = min(times) if times else None
                if first is None:
                    self.counts['no_feedback'] += 1
                else:
                    kind = 'both' if push.direct == push.cumulative else (
                        'direct' if push.direct == first else 'cumulative')
                    self.counts[kind + '_first'] += 1
                    self.delays['first_feedback'].append(first - push.first)
                    group = 'feedback_repeated' if push.copies else 'feedback_once'
                    self.delays[group].append(first - push.first)
                if push.copies:
                    self.counts['repeated_keys'] += 1
                    self.delays['first_repeat'].append(push.copies[0] - push.first)
                for stamp in push.copies:
                    self.phases[_PHASES[bisect_right(attempt.marks, stamp)]] += 1
                    if first is None:
                        relation = 'unknown'
                    elif stamp > first:
                        relation = 'after'
                        self.delays['repeat_after_feedback'].append(stamp - first)
                    else:
                        relation = 'tie' if stamp == first else 'before'
                    self.counts['copies_' + relation] += 1

    def report(self) -> dict:
        return {'counts': dict(self.counts), 'repeat_phase': dict(self.phases),
                'us_p50_p90_p99': {k: _distribution(v) for k, v in self.delays.items()}}


def summarize(paths: list[Path]) -> dict:
    checked = series.summarize(paths)
    if not paths or checked['excluded'] or checked['mixed_inputs']:
        raise ValueError
    totals = {name: _Totals() for name in ('native', 'sdk')}
    for directory, run in zip(paths, checked['runs'], strict=True):
        events, clean = pcap.read_events(directory)
        if not clean:
            raise ValueError
        starts = [e['utc_ns'] for e in events if e.get('event') == 'account']
        attempts = []
        for number in (1, 2):
            rows = [e for e in events if e.get('number') == number and e.get('event') in _MARKS]
            if tuple(e['event'] for e in rows) != _MARKS:
                raise ValueError
            attempts.append(_Attempt(tuple(e['utc_ns'] for e in rows)))
        for index, stamp, incoming, flow, data in relay_packets(directory, starts):
            attempts[index].observe(stamp, incoming, flow, data)
        for attempt, record in zip(attempts, run['attempts'], strict=True):
            metrics = record['metrics']
            if (attempt.unique + attempt.repeats != metrics['kcp_pushes']
                    or attempt.repeats != metrics['kcp_repeats']
                    or attempt.packets['repeat_only'] != metrics['kcp_repeat_only_datagrams']):
                raise ValueError
            totals[record['reader']].add(attempt)
    return {'pairs': len(paths), **{name: total.report() for name, total in totals.items()}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('captures', nargs='+', type=Path)
    try:
        report = summarize(parser.parse_args(argv).captures)
    except series._ERRORS:
        print('Cannot verify series, timing marks or KCP observations.')
        return 1
    print(json.dumps(report, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
