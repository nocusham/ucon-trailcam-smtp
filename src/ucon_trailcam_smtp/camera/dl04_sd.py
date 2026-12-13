"""DL04 list-only controls and page accounting. No SDK or media requests."""
import struct
from dataclasses import dataclass

from .contracts import CameraError, Reason, Recording, SDPage, Stage

_MAX_TIME = 0xffffffff
_ROW = struct.Struct('<IHBB')
_MAX_PAGE_BYTES = 12 + 255 * _ROW.size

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


def decode_page(body: bytes) -> SDPage:
    if not 12 <= len(body) <= _MAX_PAGE_BYTES or body[:4] != bytes(4):
        raise CameraError(Stage.LIST, Reason.INVALID)
    count, total = struct.unpack_from('<BH', body, 7)
    if count > total or len(body) != 12 + count * _ROW.size:
        raise CameraError(Stage.LIST, Reason.INVALID)
    rows = tuple(Recording(stamp, length, event & 0x7f, event, status)
                 for stamp, length, event, status in _ROW.iter_unpack(body[12:]))
    return SDPage(total, rows)


@dataclass
class ListEvidence:
    pages: int = 0
    total: int | None = None
    unique: int = 0
    duplicates: int = 0


class Inventory:
    """One response stream. Preserve raw identity even when timestamps coincide."""

    def __init__(self, begin: int, end: int, evidence: ListEvidence):
        self.first, self.last = query_bounds(begin, end)
        self.evidence = evidence
        self._seen: set[tuple[int, int, int, int]] = set()
        self._pages: list[SDPage] = []

    def add(self, body: bytes) -> None:
        page = decode_page(body)
        stats = self.evidence
        if stats.total is not None and stats.total != page.total:
            raise CameraError(Stage.LIST, Reason.INCOMPLETE)
        stats.total = page.total
        stats.pages += 1
        if stats.pages > 1024 or (page.total and not page.records):
            raise CameraError(Stage.LIST, Reason.INCOMPLETE)
        fresh = []
        for record in page.records:
            if not self.first <= record.start_time <= self.last:
                raise CameraError(Stage.LIST, Reason.INVALID)
            if record.key in self._seen:
                stats.duplicates += 1
                continue
            self._seen.add(record.key)
            fresh.append(record)
        stats.unique = len(self._seen)
        if stats.unique > page.total:
            raise CameraError(Stage.LIST, Reason.INVALID)
        if fresh or not self._pages:
            self._pages.append(SDPage(page.total, tuple(fresh)))

    @property
    def complete(self) -> bool:
        return self.evidence.total == self.evidence.unique

    def finish(self) -> tuple[SDPage, ...]:
        if not self.complete:
            reason = Reason.INCOMPLETE if self._pages else Reason.TIMEOUT
            raise CameraError(Stage.LIST, reason)
        return tuple(self._pages)
