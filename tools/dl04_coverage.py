"""Verify bounded TCP exchanges inside a private capture. Keep flow keys in memory only."""
from collections import Counter
from dataclasses import dataclass

from . import dl04_pcap as pcap


@dataclass(frozen=True)
class Budget:
    cycles: int
    minutes: int
    capture_mib: int
    devices: int
    cues: tuple[int, ...]


PHASES = {'pilot': Budget(11, 13, 32, 1, (2,)),
          'endurance': Budget(121, 125, 128, 9, (15, 45, 90)),
          'restart': Budget(3, 5, 8, 1, ())}

# Allow for the receipt commit and scheduling around the short post-send observation.
SMTP_CLOSE_LIMIT_NS = 2 * 10**9


def smtp_port(value):
    if type(value) is not int or not 1 <= value <= 65535 or value in (53, 443):
        raise ValueError
    return value


def _tcp(frame, direction):
    tcp = 14 + (frame[14] & 15) * 4
    src = frame[26:30] + frame[tcp:tcp + 2]
    dst = frame[30:34] + frame[tcp + 2:tcp + 4]
    flow = (src, dst) if direction == 'sent' else (dst, src)
    return flow, frame[tcp + 13]


def _unclassified_transport(frame):
    return frame[12:14] == b'\x08\x00' and frame[23] in (6, 17)


class Exchange:
    """Require both directions on one flow, separately before and after SMTP submission."""

    def __init__(self, kind, begin, end, split=None):
        if kind not in ('https', 'image', 'alert', 'setup') or not 24 <= begin < end <= pcap.LIMIT:
            raise ValueError
        self.mail = kind != 'https'
        if (kind in ('image', 'alert')) != (split is not None) or (split is not None and not begin < split < end):
            raise ValueError
        self.kind, self.begin, self.end, self.split = kind, begin, end, split
        self.close_end = end
        self.flow = None
        self.payload = set()
        self.connects = 0

    def observe(self, offset, frame, info):
        scope, direction, size = info
        if scope != ('smtp' if self.mail else 'https'):
            return
        flow, flags = _tcp(frame, direction)
        if self.mail and direction == 'sent' and flags & 2:
            self.connects += 1
        elif not size:
            return
        if self.flow is not None and flow != self.flow:
            raise ValueError
        self.flow = flow
        if size:
            self.payload.add((direction, self.split is not None and offset > self.split))

    def complete(self):
        return len(self.payload) == (4 if self.split is not None else 2) and self.connects == int(self.mail)

    def permits_close(self, frame, info):
        # A late reply cannot supply missing submission evidence or start a new connection.
        _, direction, size = info
        flow, flags = _tcp(frame, direction)
        return (self.split is not None and self.complete() and flow == self.flow and not flags & 2
                and (direction == 'received' or not size))


def verify(path, begin, end, *, port=None, kind='https', split=None):
    """Read the global header and just this exchange, independent of the preceding PCAP size."""
    exchange = Exchange(kind, begin, end, split)
    with pcap.private_file(path) as stream:
        for _, frame, original in pcap.packets(stream, begin=begin, end=end):
            if len(frame) != original:
                raise ValueError
            info = pcap.classify(frame, port)
            if info:
                exchange.observe(stream.tell(), frame, info)
    if not exchange.complete():
        raise ValueError
    return exchange


def verify_close(path, exchange, end, port):
    """Recheck only bytes added after the independently verified SMTP exchange."""
    with pcap.private_file(path) as stream:
        for _, frame, original in pcap.packets(stream, begin=exchange.end, end=end):
            if len(frame) != original:
                raise ValueError
            info = pcap.classify(frame, port)
            if not info and _unclassified_transport(frame):
                raise ValueError
            if info and info[0] == 'smtp' and not exchange.permits_close(frame, info):
                raise ValueError


class Coverage:
    """Replay the recorded ranges against actual frames in a single offline pass."""

    def __init__(self, marks):
        starts = [m for m in marks if m['event'] == 'delivery_start']
        self.strict = bool(starts)
        self.port = None
        self.index = 0
        self.ranges = []
        self.close_boundaries = set()
        self.valid = False
        if not self.strict:
            return
        try:
            start, = starts
            self.port = smtp_port(start['port'])
            pending = None
            previous = 24
            for index, mark in enumerate(marks):
                label = mark['event']
                if label in ('login', 'devices', 'events', 'image_connect', 'alert_connect'):
                    if pending:
                        return
                    pending = label.split('_')[0] if label.endswith('_connect') else 'https'
                elif label == 'exchange':
                    if mark['kind'] != pending or mark['begin'] < previous:
                        return
                    self.ranges.append(Exchange(pending, mark['begin'], mark['end'], mark.get('split')))
                    previous = mark['end']
                    pending = None
                elif label == 'smtp_close':
                    if not self.ranges or not self.ranges[-1].mail or marks[index - 1]['event'] != 'exchange':
                        return
                    elapsed = mark['monotonic_ns'] - marks[index - 1]['monotonic_ns']
                    if (not 0 <= elapsed <= SMTP_CLOSE_LIMIT_NS or mark['begin'] != previous
                            or type(mark['end']) is not int or not previous < mark['end'] <= pcap.LIMIT):
                        return
                    self.close_boundaries.update((previous, mark['end']))
                    previous = mark['end']
                    self.ranges[-1].close_end = previous
            self.valid = not pending and self.sequence(start, marks)
        except (KeyError, ValueError, TypeError):
            pass

    def sequence(self, start, marks):
        budget = PHASES[start['phase']]
        cycles = list(range(1, budget.cycles + 1))
        reads = list(range(1, len(budget.cues) + 1))
        labels = Counter(m['event'] for m in marks)
        if (labels['delivery_complete'] != 1 or labels['login'] != 1 or labels['stopped']
                or not 1 <= labels['devices'] <= budget.devices
                or labels['image_connect'] != len(reads)
                or labels['alert_connect'] > (2 if start['phase'] == 'endurance' and start['alerts'] else 0)
                or marks[-1]['monotonic_ns'] - marks[0]['monotonic_ns'] >= budget.minutes * 60 * 10**9):
            return False
        for label in ('worker_begin', 'worker_checked'):
            if [m['cycle'] for m in marks if m['event'] == label] != cycles:
                return False
        polls = [m['cycle'] for m in marks if m['event'] == 'events']
        if polls not in (cycles, cycles[1:]):
            return False
        for label in ('read_start', 'wake', 'bound', 'list_validated', 'data_request',
                      'verified', 'local_closed', 'download_checked'):
            if [m['number'] for m in marks if m['event'] == label] != reads:
                return False
        return True

    def observe(self, offset, data, info):
        self.close_boundaries.discard(offset)
        if not info:
            if _unclassified_transport(data):
                self.valid = False
            return
        while self.index < len(self.ranges) and offset > self.ranges[self.index].close_end:
            self.index += 1
        current = self.ranges[self.index] if self.index < len(self.ranges) else None
        if current and offset > current.end:
            if info[0] == 'smtp' and not current.permits_close(data, info):
                self.valid = False
            return
        if current and current.begin < offset:
            current.observe(offset, data, info)
        if info[0] == 'smtp' and (not current or not current.mail or offset <= current.begin):
            # FIN/ACK may arrive after QUIT. An unjournalled connection or payload must fail.
            tcp = 14 + (data[14] & 15) * 4
            if info[2] or data[tcp + 13] & 2:
                self.valid = False

    def complete(self):
        return self.valid and not self.close_boundaries and all(r.complete() for r in self.ranges)

    def totals(self):
        counts = Counter(r.kind for r in self.ranges if r.complete())
        return {k: counts[k] for k in ('https', 'image', 'alert')}
