"""DL04 list-only controls and page accounting. No SDK or media requests."""
import struct
from dataclasses import dataclass, field
from typing import Never

from .contracts import CameraError, Reason, Recording, SDPage, Stage

_MAX_TIME = 0xffffffff
_ROW = struct.Struct('<IHBB')
_MAX_PAGE_BYTES = 12 + 255 * _ROW.size

_FULL_COUNT = 126
_MAX_SAMPLES = 8
RecordKeys = frozenset[tuple[int, int, int, int]]

# Allow trailing replies to the paired settings read to be acknowledged before logout.
DRAIN_SECONDS = 0.15

# The live-view stop affects only this stream. No playback start or file request.
STOP_LIVE = struct.pack('<4I4B12x', 1, 0, 16, 0, 2, 0, 0, 1)
SETTINGS = struct.pack('<4I4x', 3, 0, 4, 960)
COMPANION = struct.pack('<4I4x', 3, 0, 4, 8474)


def query_bounds(begin: int, end: int) -> tuple[int, int]:
    """Pad both paths like the service, then filter [begin, end) after coverage."""
    if type(begin) is not int or type(end) is not int or not 0 <= begin < end <= _MAX_TIME:
        raise CameraError(Stage.LIST, Reason.INVALID)
    return max(0, begin - 6), min(_MAX_TIME, end + 6)


def list_request(begin: int, end: int) -> bytes:
    first, last = query_bounds(begin, end)
    return struct.pack('<4I6xBxII4x', 3, 0, 20, 256, 60, first, last)


def _continues(body: bytes) -> bool:
    # Only the observed full 1,020-byte reply can defer the total. Byte 5
    # varies between pages. It is not a proven cursor.
    return (len(body) == 12 + _FULL_COUNT * _ROW.size and body[:5] == bytes(5)
            and body[6:12] == bytes((0, _FULL_COUNT, 0, 0, 0, 0)))


def _header_error(body: bytes) -> str | None:
    if len(body) < 12:
        return 'short_header'
    if len(body) > _MAX_PAGE_BYTES:
        return 'page_size_limit'
    if body[:4] != bytes(4):
        return 'nonzero_channel'
    count, total = struct.unpack_from('<BH', body, 7)
    if count > total and not _continues(body):
        return 'count_exceeds_total'
    if len(body) != 12 + count * _ROW.size:
        return 'count_size_mismatch'
    return None


@dataclass
class Rejection:
    """Bounded structural observations. Never include bytes, times or individual rows."""
    check: str
    samples: list[dict] = field(default_factory=list)

    @property
    def full(self) -> bool:
        return len(self.samples) >= _MAX_SAMPLES

    def observe(self, body: bytes, first: int, last: int, known: RecordKeys | None = None) -> None:
        if self.full:
            return
        shape: dict = {'body_bytes': len(body), 'header_error': _header_error(body)}
        self.samples.append(shape)
        if len(body) < 12:
            return
        count, total = struct.unpack_from('<BH', body, 7)
        slots, remainder = divmod(len(body) - 12, _ROW.size)
        shape.update(channel_zero=body[:4] == bytes(4), count=count, total=total,
                     slots=slots, remainder_bytes=remainder,
                     nonzero_offsets=[i for i in (0, 1, 2, 3, 4, 5, 6, 10, 11) if body[i]],
                     flag6_is_one=body[6] == 1)
        # Test the assumed layout for diagnostics only. Do not recover or accept a row.
        if slots <= 4096:
            section = body[12:12 + slots * _ROW.size]
            shape['slots_in_range'] = sum(first <= r[0] <= last for r in _ROW.iter_unpack(section))
            if known is not None:
                shape['distinct_card_matches'] = len(known.intersection(_ROW.iter_unpack(section)))
            after = 12 + count * _ROW.size
            if len(body) > after:
                shape['surplus_zero'] = not any(body[after:])


@dataclass
class ListEvidence:
    pages: int = 0
    total: int | None = None
    unique: int = 0
    duplicates: int = 0
    rejection: Rejection | None = None
    deferred_pages: int = 0
    zero_based_order: bool | None = None
    final_rows: int | None = None


@dataclass(frozen=True, repr=False)
class WirePage:
    """An intermediate response has no usable total until the final frame arrives."""
    total: int | None
    records: tuple[Recording, ...]


def decode_page(body: bytes) -> WirePage:
    if _header_error(body):
        raise CameraError(Stage.LIST, Reason.INVALID)
    total = None if _continues(body) else struct.unpack_from('<H', body, 8)[0]
    rows = tuple(Recording(stamp, length, event & 0x7f, event, status)
                 for stamp, length, event, status in _ROW.iter_unpack(body[12:]))
    return WirePage(total, rows)


class Inventory:
    """One response stream. Preserve raw identity even when timestamps coincide."""

    def __init__(self, begin: int, end: int, evidence: ListEvidence, *,
                 diagnostic_keys: RecordKeys | None = None):
        self.first, self.last = query_bounds(begin, end)
        self.evidence = evidence
        self._diagnostic_keys = diagnostic_keys
        self._seen: set[tuple[int, int, int, int]] = set()
        self._pages: list[tuple[Recording, ...]] = []

    def observe_rejected(self, body: bytes) -> None:
        assert self.evidence.rejection is not None
        self.evidence.rejection.observe(body, self.first, self.last, self._diagnostic_keys)

    def _reject(self, body: bytes, check: str, reason: Reason = Reason.INVALID) -> Never:
        self.evidence.rejection = Rejection(check)
        self.observe_rejected(body)
        raise CameraError(Stage.LIST, reason)

    def add(self, body: bytes) -> None:
        stats = self.evidence
        if stats.rejection is not None:
            raise CameraError(Stage.LIST, Reason.INVALID)
        try:
            page = decode_page(body)
        except CameraError:
            self._reject(body, _header_error(body) or 'page_decode')
        if stats.total is not None and stats.total != page.total:
            self._reject(body, 'changed_total', Reason.INCOMPLETE)
        if page.total is None:
            stats.deferred_pages += 1
        elif stats.deferred_pages:
            if (body[4] or body[6] != 1 or body[10:12] != bytes(2)
                    or not 1 <= len(page.records) <= _FULL_COUNT or page.total <= _FULL_COUNT):
                self._reject(body, 'invalid_final_page')
            if stats.total is None and stats.unique >= page.total:
                self._reject(body, 'no_new_final_records')
            stats.final_rows = len(page.records)
        if stats.deferred_pages:
            stats.zero_based_order = stats.zero_based_order is not False and body[5] == stats.pages
        stats.total = page.total
        stats.pages += 1
        if stats.pages > 1024:
            self._reject(body, 'page_limit', Reason.INCOMPLETE)
        if page.total and not page.records:
            self._reject(body, 'empty_nonzero_total', Reason.INCOMPLETE)
        fresh = []
        for record in page.records:
            if not self.first <= record.start_time <= self.last:
                self._reject(body, 'outside_padded_window')
            if record.key in self._seen:
                stats.duplicates += 1
                continue
            self._seen.add(record.key)
            fresh.append(record)
        stats.unique = len(self._seen)
        if stats.unique > (page.total if page.total is not None else 0xffff):
            self._reject(body, 'excess_distinct_records')
        if stats.deferred_pages and page.total is not None and stats.unique != page.total:
            self._reject(body, 'missing_records_at_end', Reason.INCOMPLETE)
        if fresh or not self._pages:
            self._pages.append(tuple(fresh))

    @property
    def complete(self) -> bool:
        return self.evidence.rejection is None and self.evidence.total == self.evidence.unique

    def finish(self) -> tuple[SDPage, ...]:
        if not self.complete:
            reason = Reason.INCOMPLETE if self._pages else Reason.TIMEOUT
            raise CameraError(Stage.LIST, reason)
        total = self.evidence.total
        assert total is not None
        return tuple(SDPage(total, records) for records in self._pages)
