"""Offline KCP feedback timing for private DL04 pairs or one separate service run."""
import argparse
import hashlib
import heapq
import json
import re
import struct
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.h4_transport import kcp_segments

from . import dl04_pcap as pcap
from . import dl04_record as record
from . import dl04_series as series
from .dl04_repeats import relay_packets

_PHASES = ('before_data', 'transfer', 'tail', 'after_logout')
_MARKS = ('data_request', 'last_block', 'logout')
_OUTBOUND = 0x00241409


@dataclass
class _Push:
    first: int
    fingerprint: tuple[int, bytes]
    wire_time: int
    quarter: int | None
    direct: int | None = None
    cumulative: int | None = None
    copies: list[int] = field(default_factory=list)


def _quarter(body: bytes, fragment: int) -> int | None:
    """Only self-contained, correctly shaped type-3 263 blocks have a known position."""
    if fragment or len(body) < 40:
        return None
    kind, channel, size, code = struct.unpack_from('<4I', body)
    media, count, number, offset, length = struct.unpack_from('<10xBxHHII', body, 16)
    if (kind not in (4, 0x1000004) or channel or code != 263 or size != len(body) - 16
            or media != 3 or number >= count or offset != number * 1200 or not 1 <= length <= 1200
            or (number + 1 < count and length != 1200) or len(body) - 40 not in (length, 1200)
            or any(body[40 + length:])):
        return None
    return 4 * number // count


def _window_samples(histogram: Counter[int]) -> list[int] | None:
    """Minimum, median (nearest rank) and maximum advertised slots per segment."""
    if not histogram:
        return None
    needed = (sum(histogram.values()) + 1) // 2
    for slots, count in sorted(histogram.items()):
        needed -= count
        if needed <= 0:
            return [min(histogram), slots, max(histogram)]
    raise ValueError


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
        self.windows: dict[bool, Counter[int]] = {True: Counter(), False: Counter()}
        self.transport: Counter[str] = Counter()
        self.tick_deltas: list[int] = []
        self.routing: Counter[str] = Counter()
        self.routes: dict[tuple[bytes, int], bytes] = {}

    def observe(self, stamp: int, incoming: bool, flow: bytes, datagram: bytes) -> None:
        plain = wire.decode(datagram)
        if not plain:
            raise ValueError
        # A compact alive reply supplies the route for this flow and conversation.
        # Access replies and observed routing are separate from proven remote readiness.
        command = wire.command(plain)
        if incoming and command == 0x00421206:
            self.routing['access_replies'] += 1
        if incoming and command == 0x00421406 and len(plain) == 36:
            key = flow, int.from_bytes(plain[24:28], 'little')
            self.routing['compact_replies'] += 1
            if self.routes.setdefault(key, plain[6:8]) != plain[6:8]:
                self.routing['changed_from_first'] += 1
        if command != (wire.RELAY_DATA if incoming else _OUTBOUND):
            return
        data = plain[16:]
        if not wire.valid_segments(data, int.from_bytes(data[:4], 'little')):
            raise ValueError
        if not incoming:
            expected = self.routes.get((flow, int.from_bytes(data[:4], 'little')))
            route = plain[12:14]
            self.routing['outbound'] += 1
            self.routing['before_compact' if expected is None else
                         'matches_first' if route == expected else 'differs_from_first'] += 1
            if route == bytes(2):
                self.routing['zero_route'] += 1
        kinds = set()
        position = acknowledgements = 0
        for conv, cmd, fragment, window, sn, una, body in kcp_segments(data):
            # The common parser skips the KCP ts field. Read it only in this offline pass.
            wire_time, = struct.unpack_from('<I', data, position + 8)
            position += 24 + len(body)
            self.windows[incoming][window] += 1
            key = flow, conv
            stream = self.streams.get(key)
            if not incoming:
                if cmd == 82:
                    acknowledgements += 1
                    if stream and (seen := stream.pushes.get(sn)) and seen.direct is None:
                        self.transport['first_ack_echo' if seen.wire_time == wire_time else
                                       'first_ack_different_ts'] += 1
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
                stream.pushes[sn] = _Push(stamp, fingerprint, wire_time, _quarter(body, fragment))
                heapq.heappush(stream.pending, (stream.offset(sn), sn))
                kinds.add('new')
            elif push.fingerprint != fingerprint:
                raise ValueError
            else:
                self.repeats += 1
                if self.repeats > 262144:
                    raise OverflowError
                # Compare each copy with the first observed sender clock for the same key.
                delta = (wire_time - push.wire_time) & 0xffffffff
                if 0 < delta < 2**31:
                    self.tick_deltas.append(delta)
                self.transport['ts_same' if not delta else
                               'ts_forward' if delta < 2**31 else 'ts_backward_or_half'] += 1
                push.copies.append(stamp)
                kinds.add('repeat')
        if acknowledgements:
            self.transport['ack_segments'] += acknowledgements
            self.transport['ack_single' if acknowledgements == 1 else 'ack_grouped'] += 1
        if 'repeat' in kinds:
            self.packets['repeat_only' if len(kinds) == 1 else 'mixed_with_repeat'] += 1


def _distribution(values: list[int], divisor: int = 1000) -> list[int] | None:
    """Nearest-rank p50, p90 and p99, converting nanoseconds to microseconds by default."""
    if not values:
        return None
    data = sorted(values)
    return [data[(len(data) * q - 1) // 100] // divisor for q in (50, 90, 99)]


class _Totals:
    def __init__(self) -> None:
        self.counts: Counter[str] = Counter()
        self.phases: Counter[str] = Counter()
        self.routing: Counter[str] = Counter()
        self.transport: Counter[str] = Counter()
        self.windows: dict[bool, Counter[int]] = {True: Counter(), False: Counter()}
        self.blocks = [0] * 4
        self.copies = [0] * 4
        self.runs: list[int] = []
        self.tick_deltas: list[int] = []
        self.delays: dict[str, list[int]] = {k: [] for k in (
            'first_feedback', 'feedback_repeated', 'feedback_once', 'first_repeat', 'repeat_after_feedback')}

    def add(self, attempt: _Attempt) -> None:
        self.counts.update(attempt.packets)
        self.counts.update(unique=attempt.unique, repeats=attempt.repeats)
        self.transport.update(attempt.transport)
        self.routing.update(attempt.routing)
        self.tick_deltas.extend(attempt.tick_deltas)
        for direction, windows in attempt.windows.items():
            self.windows[direction].update(windows)
        for stream in attempt.streams.values():
            # Contiguous repeated keys in sequence space, independent of packet order.
            previous = None
            for number in sorted(stream.offset(n) for n, p in stream.pushes.items() if p.copies):
                if previous is None or number != previous + 1:
                    self.runs.append(0)
                self.runs[-1] += 1
                previous = number
            for push in stream.pushes.values():
                if push.quarter is not None:
                    self.blocks[push.quarter] += 1
                    self.copies[push.quarter] += len(push.copies)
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
                    self.transport['after_una' if push.cumulative is not None and stamp > push.cumulative
                                   else 'without_prior_una'] += 1
                    if first is None:
                        relation = 'unknown'
                    elif stamp > first:
                        relation = 'after'
                        self.delays['repeat_after_feedback'].append(stamp - first)
                    else:
                        relation = 'tie' if stamp == first else 'before'
                    self.counts['copies_' + relation] += 1

    def report(self) -> dict:
        details = {'counts': dict(self.transport), 'routing': dict(self.routing),
                   'forward_ticks_p50_p90_p99': _distribution(self.tick_deltas, 1),
                   'window_min_median_max': {'in': _window_samples(self.windows[True]),
                                             'out': _window_samples(self.windows[False])},
                   'runs': len(self.runs), 'longest_run': max(self.runs, default=0),
                   'singleton_runs': self.runs.count(1), 'file_keys_by_quarter': self.blocks,
                   'file_copies_by_quarter': self.copies}
        return {'counts': dict(self.counts), 'repeat_phase': dict(self.phases), 'transport': details,
                'us_p50_p90_p99': {k: _distribution(v) for k, v in self.delays.items()}}


def service_feedback(directory: Path) -> dict:
    """Keep the one-reader service check separate from every paired comparison."""
    review = record.inspect_capture(directory)
    capture = review['capture']
    if (review['probe_exit'] != 0 or capture['status'] != 'checked'
            or capture['attempts_reconciled'] is not True or not capture['https_both_ways']
            or capture['socket_possible_truncations']
            or any(v for group in capture['captured_minus_socket'].values() for v in group.values())):
        raise ValueError
    with pcap.private_file(directory / 'run.private.json') as file:
        meta = json.load(file)
    if (meta['program'] != 'dl04_service' or meta['format'] != 1
            or meta['capture'] != 'pasta-tap-ipv4' or not re.fullmatch('[a-f0-9]{40}', meta['revision'])):
        raise ValueError
    events, clean = pcap.read_events(directory)
    labels = ['ready', 'account', 'login', 'devices', 'selected', 'events', 'directory_dns',
              'relay', 'list_validated', 'metadata_request', 'data_request', 'last_block',
              'verified', 'close', 'logout', 'local_closed', 'receipt_checked', 'export_checked',
              'end', 'finished']
    observed = [row['event'] for row in events if row.get('event') in labels]
    if not clean or observed not in (labels, [label for label in labels if label != 'receipt_checked']):
        raise ValueError
    stamps = {row['event']: row['utc_ns'] for row in events if 'event' in row}
    metrics, = (row['attempt']['measurements'] for row in events if 'attempt' in row)
    wakes = metrics['by_phase']['wake']['sent']
    blocks, duplicates = metrics['blocks'], metrics['repeats']
    if (metrics['reader'] != 'native' or any(type(n) is not int for n in (wakes, blocks, duplicates))
            or not 1 <= wakes <= 8 or blocks < 1 or duplicates < 0):
        raise ValueError
    attempt = _Attempt(tuple(stamps[name] for name in _MARKS))
    for _, stamp, incoming, flow, data in relay_packets(directory, [stamps['account']]):
        attempt.observe(stamp, incoming, flow, data)
    counters, = review['inbound_kcp']
    if (not attempt.unique or counters['invalid'] or counters['changed']
            or attempt.unique + attempt.repeats != counters['pushes']
            or attempt.repeats != counters['repeats']
            or attempt.packets['repeat_only'] != counters['repeat_only_datagrams']):
        raise ValueError
    totals = _Totals()
    totals.add(attempt)
    return {'receipt_checked': 'receipt_checked' in stamps, 'wakes': wakes, 'blocks': blocks,
            'duplicate_blocks': duplicates, 'kcp': totals.report()}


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
        for attempt, sample in zip(attempts, run['attempts'], strict=True):
            metrics = sample['metrics']
            if (attempt.unique + attempt.repeats != metrics['kcp_pushes']
                    or attempt.repeats != metrics['kcp_repeats']
                    or attempt.packets['repeat_only'] != metrics['kcp_repeat_only_datagrams']):
                raise ValueError
            totals[sample['reader']].add(attempt)
    return {'pairs': len(paths), **{name: total.report() for name, total in totals.items()}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--service', action='store_true', help='Review just one recorded service run.')
    parser.add_argument('captures', nargs='+', type=Path)
    args = parser.parse_args(argv)
    try:
        if args.service:
            path, = args.captures
            report = service_feedback(path)
        else:
            report = summarize(args.captures)
    except series._ERRORS:
        print('Cannot verify recordings, timing marks or KCP observations.')
        return 1
    print(json.dumps(report, separators=(',', ':')))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
