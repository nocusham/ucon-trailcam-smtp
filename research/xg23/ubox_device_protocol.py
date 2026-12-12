"""Offline decoding of XG-23 RDT frames observed in the test captures."""

import hashlib
import struct
from dataclasses import dataclass
from typing import Iterable, Iterator


RDT_HEADER_SIZE = 32
RDT_PREFIX_SIZE = 16
SD_LIST_HEADER_SIZE = 12
CONTROL = 0x04
FILE_DATA = 0x01000004
VIDEO = 0x11
OTHER_MEDIA = 0x13
FILE_BLOCK_SIZE = 1200


class ProtocolError(ValueError):
    """The input differs from the verified XG-23 protocol shape."""


@dataclass(frozen=True)
class Frame:
    kind: int
    command: int
    wire: bytes

    @property
    def body(self) -> bytes:
        return self.wire[RDT_HEADER_SIZE:]


@dataclass(frozen=True)
class DeviceInfo:
    manufacturer: str
    sd_total_mib: int
    sd_free_mib: int
    audio_output_candidate: int
    audio_input_candidate: int


@dataclass(frozen=True)
class Recording:
    start_utc: int
    duration_s: int
    trailing_word: int


@dataclass(frozen=True)
class FileOffer:
    size: int
    md5_digest: bytes
    reported_name: str


def rdt_frames(stream: bytes) -> Iterator[Frame]:
    """Read complete frames from one contiguous, already reassembled KCP stream."""
    cursor = 0
    while cursor < len(stream):
        if len(stream) - cursor < RDT_PREFIX_SIZE:
            raise ProtocolError("Incomplete RDT header")
        kind, _, length, command = struct.unpack_from("<4I", stream, cursor)
        if kind not in (CONTROL, FILE_DATA, VIDEO, OTHER_MEDIA):
            raise ProtocolError("Unobserved RDT frame type")
        frame_size = length + RDT_PREFIX_SIZE
        if frame_size > len(stream) - cursor:
            raise ProtocolError("Invalid or incomplete RDT frame length")
        end = cursor + frame_size
        yield Frame(kind, command, stream[cursor:end])
        cursor = end


def decode_device_info(frame: Frame) -> DeviceInfo:
    body = frame.body
    if frame.kind != CONTROL or frame.command != 0x03C1 or len(body) != 352:
        raise ProtocolError("Expected the 352-byte device information response")
    if not body.startswith(b"XEGA\x00"):
        raise ProtocolError("Unexpected device information manufacturer")
    total, free = struct.unpack_from("<II", body, 24)
    if free > total:
        raise ProtocolError("Free SD space exceeds total SD space")
    return DeviceInfo("XEGA", total, free, body[42], body[43])


def decode_recording_page(frame: Frame) -> tuple[int, tuple[Recording, ...]]:
    body = frame.wire[RDT_PREFIX_SIZE:]
    if frame.kind != CONTROL or frame.command != 0x0101 or len(body) < SD_LIST_HEADER_SIZE:
        raise ProtocolError("Expected a complete TF list response")
    count = body[7]
    total = struct.unpack_from("<H", body, 8)[0]
    if count > total or len(body) != SD_LIST_HEADER_SIZE + count * 8:
        raise ProtocolError("Inconsistent TF list page size")
    records = tuple(Recording(*fields) for fields in struct.iter_unpack("<IHH", body[SD_LIST_HEADER_SIZE:]))
    return total, records


def collect_recordings(frames: Iterable[Frame], *, progress=None) -> tuple[Recording, ...]:
    """Collect unique entries until the camera's advertised total is reached."""
    expected = None
    recordings = {}
    seen = pages = 0
    for frame in frames:
        total, page = decode_recording_page(frame)
        if expected is not None and total != expected:
            raise ProtocolError("Changed TF list total")
        expected = total
        for recording in page:
            recordings[recording] = None
        seen += len(page)
        pages += 1
        if progress is not None:
            progress.update(expected_records=expected, unique_records=len(recordings),
                            list_pages=pages, duplicate_records=seen - len(recordings))
        if len(recordings) > expected:
            raise ProtocolError("TF list exceeds the advertised total")
        if len(recordings) == expected:
            return tuple(recordings)
    raise ProtocolError("Incomplete TF list")


def decode_recordings(frame: Frame) -> tuple[Recording, ...]:
    """Decode an SD list whose entries arrived in one frame."""
    return collect_recordings((frame,))


def decode_file_offer(frame: Frame) -> FileOffer:
    """Return size, checksum and the displayed name from a file metadata response."""
    wire = frame.wire
    if frame.kind != CONTROL or frame.command != 0x0105 or len(wire) < 44:
        raise ProtocolError("Expected a complete file metadata response")
    name_length, checksum_flag = wire[22:24]
    if not name_length or name_length > len(wire) - 44 or checksum_flag != 0:
        raise ProtocolError("Unobserved file metadata format")
    size = struct.unpack_from("<I", wire, 24)[0]
    digest = wire[28:44]
    name = wire[44:44 + name_length]
    if not size or not any(digest) or not all(32 <= byte <= 126 for byte in name):
        raise ProtocolError("Invalid size, checksum or filename in metadata")
    return FileOffer(size, digest, name.decode("ascii"))


class FileTransfer:
    """Track coverage for the selected recording and medium."""

    def __init__(self, offer: FileOffer, start_utc: int, media_type: int):
        if offer.size <= 0 or len(offer.md5_digest) != 16:
            raise ProtocolError("Invalid file length or checksum")
        self.offer = offer
        self.start_utc = start_utc
        self.media_type = media_type
        self.blocks = {}
        self.expected_blocks = (offer.size + FILE_BLOCK_SIZE - 1) // FILE_BLOCK_SIZE
        self.duplicate_blocks = 0

    @property
    def complete(self):
        return len(self.blocks) == self.expected_blocks

    def add(self, frame: Frame):
        wire = frame.wire
        if frame.kind != FILE_DATA or frame.command != 0x0107 or len(wire) < 40:
            raise ProtocolError("Expected a complete file data response")
        timestamp = struct.unpack_from("<I", wire, 20)[0]
        if timestamp != self.start_utc or wire[26] != self.media_type:
            raise ProtocolError("File block belongs to another recording or media type")
        offset, size = struct.unpack_from("<II", wire, 32)
        if (offset >= self.offer.size or offset % FILE_BLOCK_SIZE
                or size != min(FILE_BLOCK_SIZE, self.offer.size - offset)
                or len(wire) - 40 not in (size, FILE_BLOCK_SIZE)):
            raise ProtocolError("Invalid file block bounds")
        data = wire[40:40 + size]
        previous = self.blocks.get(offset)
        if previous is not None:
            if previous != data:
                raise ProtocolError("Conflicting copies of a file block")
            self.duplicate_blocks += 1
        self.blocks[offset] = data

    def verified_bytes(self):
        if not self.complete:
            raise ProtocolError("Incomplete file")
        result = b"".join(self.blocks[offset] for offset in range(0, self.offer.size, FILE_BLOCK_SIZE))
        if hashlib.md5(result, usedforsecurity=False).digest() != self.offer.md5_digest:
            raise ProtocolError("File checksum mismatch")
        return result
