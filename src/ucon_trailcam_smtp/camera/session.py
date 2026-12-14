"""Checked account discovery and scoped read-only sessions."""
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from types import TracebackType
from typing import Self

from . import dl04
from .contracts import (
    Account,
    CameraError,
    Device,
    Original,
    Reader,
    Reason,
    Recording,
    SDPage,
    Stage,
)


@contextmanager
def _operation(stage: Stage) -> Iterator[None]:
    """Translate provider exceptions without replaying their messages."""
    try:
        yield
    except CameraError as error:
        # Discard any provider exception chain or notes as well as raw text.
        raise CameraError(stage, error.reason) from None
    except TimeoutError:
        raise CameraError(stage, Reason.TIMEOUT) from None
    except Exception:  # noqa: BLE001 - never expose arbitrary provider diagnostics
        raise CameraError(stage, Reason.FAILED) from None


async def discover(account: Account) -> tuple[Device, ...]:
    with _operation(Stage.ACCOUNT):
        devices = tuple(await account.discover())
        if any(not isinstance(d, Device) or not isinstance(d.uid, str) or not d.uid.strip()
               for d in devices):
            raise CameraError(Stage.ACCOUNT, Reason.INVALID)
        return devices


def select_device(devices: Sequence[Device], *, uid: str) -> Device:
    """Require one exact stable UID, even for an account with just one camera."""
    if not isinstance(uid, str) or not uid.strip():
        raise CameraError(Stage.SELECT, Reason.INVALID)
    matches = [device for device in devices if device.uid == uid]
    if not matches:
        raise CameraError(Stage.SELECT, Reason.MISSING)
    if len(matches) != 1:
        raise CameraError(Stage.SELECT, Reason.AMBIGUOUS)
    return matches[0]


def _complete(pages: Iterable[SDPage], begin: int, end: int) -> tuple[Recording, ...]:
    expected = None
    unique: dict[tuple[int, int, int, int], Recording] = {}
    for page in pages:
        if not isinstance(page, SDPage) or type(page.total) is not int or page.total < 0:
            raise CameraError(Stage.LIST, Reason.INVALID)
        if expected is not None and page.total != expected:
            raise CameraError(Stage.LIST, Reason.INCOMPLETE)
        expected = page.total
        for record in page.records:
            if not isinstance(record, Recording) or not record.valid():
                raise CameraError(Stage.LIST, Reason.INVALID)
            if unique.setdefault(record.key, record) != record or len(unique) > expected:
                raise CameraError(Stage.LIST, Reason.INVALID)
    if expected is None or len(unique) != expected:
        raise CameraError(Stage.LIST, Reason.INCOMPLETE)
    return tuple(r for r in unique.values() if begin <= r.start_time < end)


class ReadSession:
    """One reader per context. Only the latest complete inventory can authorize a read."""

    def __init__(self, device: Device):
        self._device = device
        self._reader: Reader | None = None
        self._listing: tuple[int, int, tuple[Recording, ...]] | None = None

    def __enter__(self) -> Self:
        if self._reader is not None:
            raise CameraError(Stage.OPEN, Reason.INVALID)
        with _operation(Stage.OPEN):
            self._reader = self._device.new_reader()
        try:
            with _operation(Stage.OPEN):
                if self._reader.open() != self._device.uid:
                    raise CameraError(Stage.OPEN, Reason.IDENTITY)
        except BaseException as error:
            self._close(error)
            raise
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 traceback: TracebackType | None) -> None:
        self._close(exc)

    def _close(self, primary: BaseException | None) -> None:
        reader, self._reader = self._reader, None
        self._listing = None
        if reader is None:
            return
        try:
            with _operation(Stage.CLOSE):
                if reader.close() is not True:
                    raise CameraError(Stage.CLOSE, Reason.UNCONFIRMED)
        except CameraError as error:
            if primary is None:
                raise
            primary.add_note(str(error))

    def list_events(self, begin: int, end: int) -> tuple[Recording, ...]:
        """Read a complete half-open UTC window. Invalidate any previous result first."""
        self._listing = None
        if self._reader is None:
            raise CameraError(Stage.LIST, Reason.CLOSED)
        if type(begin) is not int or type(end) is not int or not 0 <= begin < end:
            raise CameraError(Stage.LIST, Reason.INVALID)
        with _operation(Stage.LIST):
            records = _complete(self._reader.pages(begin, end), begin, end)
        self._listing = begin, end, records
        return records

    def dl04_original(self, capture_utc: int, *, other_captures: Iterable[int],
                      claimed_seconds: Iterable[int] = ()) -> Original:
        """Include every nearby cloud identity, even if it is not due for download."""
        if self._reader is None:
            raise CameraError(Stage.DOWNLOAD, Reason.CLOSED)
        if self._listing is None:
            raise CameraError(Stage.MATCH, Reason.INCOMPLETE)
        record = dl04.match_photo(*self._listing, capture_utc, other_captures)
        if record.start_time in claimed_seconds:
            raise CameraError(Stage.MATCH, Reason.AMBIGUOUS)
        with _operation(Stage.DOWNLOAD):
            return dl04.verify_original(record, self._reader.original(record))
