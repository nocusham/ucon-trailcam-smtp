"""DL04 type-3 requests and bounded reassembly for one verified motion still."""
import re
import struct
from dataclasses import dataclass
from datetime import datetime
from typing import Never
from zoneinfo import ZoneInfo

from ..cloud_image import MAX_ORIGINAL_BYTES
from .contracts import CameraError, Reason, Recording, Stage, Transfer
from .dl04 import ORIGINAL_FILE_TYPE

_CHUNK = 1200
_BLOCK = struct.Struct('<4xI2xBxHHII')
_NAME = re.compile(r'\d{8}_\d{6}_\d{3}_65535_PH\.jpg', re.ASCII)


@dataclass
class DownloadEvidence:
    """Only transport milestones and counts. Keep file metadata private."""
    metadata_acked: bool = False
    metadata_bytes: int | None = None
    data_acked: bool = False
    expected_blocks: int | None = None
    blocks: int = 0
    repeats: int = 0
    padded_last: bool | None = None
    rejected_at: str | None = None

    def reject(self, check: str, reason: Reason = Reason.INVALID) -> Never:
        self.rejected_at = check
        raise CameraError(Stage.DOWNLOAD, reason)


def motion_second(record: Recording, zone: ZoneInfo) -> str:
    """The live list has UTC seconds but no milliseconds. Refuse either fold of a repeated local time."""
    local = datetime.fromtimestamp(record.start_time, zone)
    if (record.src_event != 4 or record.src_status != 1
            or local.replace(fold=0).utcoffset() != local.replace(fold=1).utcoffset()):
        raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
    return local.strftime('%Y%m%d_%H%M%S')


def metadata_request(record: Recording) -> bytes:
    if (not record.valid() or record.start_time > 0xffffffff or record.length != 65535
            or record.event_type != 4 or record.src_event & 0x7f != 4 or record.src_status != 1):
        raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
    return struct.pack('<4I5xB2xIHBB', 3, 0, 16, 260, ORIGINAL_FILE_TYPE, *record.key)


class OriginalBlocks:
    """One successful 261 reply authorizes one bulk request. Never infer missing metadata."""

    def __init__(self, record: Recording, body: bytes, evidence: DownloadEvidence):
        self.record = record
        self.evidence = evidence
        evidence.metadata_bytes = len(body)
        if len(body) != 60 or body[:6] != bytes(6) or int.from_bytes(body[6:8], 'little') != 32:
            evidence.reject('metadata_header')
        self.size = int.from_bytes(body[8:12], 'little')
        if not 0 < self.size <= MAX_ORIGINAL_BYTES:
            evidence.reject('metadata_size')
        self.md5 = body[12:28]
        if not any(self.md5):
            evidence.reject('metadata_digest', Reason.CHECKSUM)
        try:
            self.name = body[28:].decode('ascii')
            if not _NAME.fullmatch(self.name):
                evidence.reject('metadata_name', Reason.NOT_ORIGINAL)
            datetime.strptime(self.name[:15], '%Y%m%d_%H%M%S')
        except ValueError:
            evidence.reject('metadata_encoding_or_date')
        self.total = (self.size + _CHUNK - 1) // _CHUNK
        evidence.expected_blocks = self.total
        self._parts: dict[int, bytes] = {}

    def request(self) -> bytes:
        return struct.pack('<4I4xIxB1202xH6xI', 3, 0, 1224, 262, self.record.start_time,
                           ORIGINAL_FILE_TYPE, self.total, self.size)

    def add(self, body: bytes) -> None:
        if len(body) < _BLOCK.size:
            self.evidence.reject('block_header')
        stamp, file_type, count, number, offset, length = _BLOCK.unpack_from(body)
        if stamp != self.record.start_time:
            self.evidence.reject('block_time', Reason.IDENTITY)
        if file_type != ORIGINAL_FILE_TYPE:
            self.evidence.reject('block_type', Reason.NOT_ORIGINAL)
        if count != self.total or number >= count:
            self.evidence.reject('block_number_or_count')
        if offset != number * _CHUNK or length != min(_CHUNK, self.size - offset):
            self.evidence.reject('block_offset_or_length')
        # Observed final frames fill the remainder of the 1200-byte slot with zeros.
        payload = body[_BLOCK.size:]
        if len(payload) not in (length, _CHUNK) or any(payload[length:]):
            self.evidence.reject('block_payload')
        chunk = payload[:length]
        if number in self._parts:
            if self._parts[number] != chunk:
                self.evidence.reject('conflicting_repeat')
            self.evidence.repeats += 1
            return
        if number == self.total - 1:
            self.evidence.padded_last = length < len(payload)
        self._parts[number] = chunk
        self.evidence.blocks += 1

    @property
    def complete(self) -> bool:
        return len(self._parts) == self.total

    def transfer(self) -> Transfer:
        if not self.complete:
            raise CameraError(Stage.DOWNLOAD, Reason.INCOMPLETE)
        return Transfer(self.record, ORIGINAL_FILE_TYPE, self.name, self.size, self.md5,
                        tuple(self._parts[n] for n in range(self.total)))
