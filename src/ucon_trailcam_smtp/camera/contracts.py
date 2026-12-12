"""Provider contracts for one account and its read-only cameras."""
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol


class Stage(StrEnum):
    ACCOUNT = 'account'
    SELECT = 'select'
    OPEN = 'open'
    LIST = 'list'
    MATCH = 'match'
    DOWNLOAD = 'download'
    CLOSE = 'close'


class Reason(StrEnum):
    LOGIN_BLOCKED = 'login_blocked'
    EXPIRED = 'expired'
    BACKOFF = 'backoff'
    UNAVAILABLE = 'unavailable'
    MISSING = 'missing'
    AMBIGUOUS = 'ambiguous'
    TIMEOUT = 'timeout'
    INCOMPLETE = 'incomplete'
    INVALID = 'invalid'
    IDENTITY = 'identity_mismatch'
    NOT_ORIGINAL = 'not_original'
    CHECKSUM = 'checksum'
    UNCONFIRMED = 'unconfirmed'
    CLOSED = 'closed'
    FAILED = 'failed'


class CameraError(Exception):
    """Stable diagnostics without provider text, identifiers or media."""

    def __init__(self, stage: Stage, reason: Reason):
        self.stage = Stage(stage)
        self.reason = Reason(reason)
        super().__init__(f'Camera stage={self.stage} reason={self.reason}')


@dataclass(frozen=True)
class Recording:
    """UTC epoch seconds, native length, decoded type and both source bytes."""
    start_time: int
    length: int
    event_type: int
    src_event: int
    src_status: int

    @property
    def key(self) -> tuple[int, int, int, int]:
        return self.start_time, self.length, self.src_event, self.src_status

    def valid(self) -> bool:
        # bool and float can compare equal to integer identities.
        return (all(type(n) is int and n >= 0 for n in (*self.key, self.event_type))
                and self.src_event <= 255 and self.src_status <= 255)


@dataclass(frozen=True)
class SDPage:
    """The camera's total covers all unique records before interval filtering."""
    total: int
    records: tuple[Recording, ...]


@dataclass(frozen=True, repr=False)
class Transfer:
    """Observed media identity and camera metadata, followed by ordered bytes."""
    recording: Recording
    file_type: int
    filename: str
    size: int
    md5: bytes
    chunks: Iterable[bytes]


@dataclass(frozen=True, repr=False)
class Original:
    recording: Recording
    filename: str
    data: bytes
    md5: str
    sha256: str
    width: int
    height: int

    @property
    def size(self) -> int:
        return len(self.data)


class Reader(Protocol):
    """One bounded, sequential read session. Providers own transport deadlines."""

    def open(self) -> str:
        """Wait for readiness and return the authenticated camera UID."""
        ...

    def pages(self, begin: int, end: int) -> Iterable[SDPage]:
        """Cover [begin, end) in UTC. Report even a confirmed empty response."""
        ...

    def original(self, recording: Recording) -> Transfer:
        """Check block identity, offsets and coverage before yielding ordered data."""
        ...

    def close(self) -> bool:
        """Release local resources even after a failed open. True confirms remote close."""
        ...


@dataclass(frozen=True, repr=False)
class Device:
    """Bind a resource-free factory to one discovery result. Only open() starts I/O."""
    uid: str
    new_reader: Callable[[], Reader]
    name: str = ''


class Account(Protocol):
    """One provider owns its credentials, tokens and authenticated device data."""

    async def discover(self) -> Sequence[Device]:
        """Authenticate as needed and return one snapshot, preserving duplicate UIDs."""
        ...
