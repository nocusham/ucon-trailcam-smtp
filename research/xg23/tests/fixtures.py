"""Synthetic messages using the observed XG-23 frame layouts."""

import base64
import hashlib
import struct
from datetime import date
from zoneinfo import ZoneInfo

from .. import ubox_device_protocol as native
from ..ubox_sd_read import Window


DAY = Window.local_day(date(2000, 1, 15), ZoneInfo("Europe/Berlin"))
FIRST = native.Recording(DAY.begin + 12 * 3600, 10, 0x0104)
SECOND = native.Recording(DAY.begin + 15 * 3600, 11, 0x0104)
JPEG_NAME = "20000115_120000_000_010_P.jpg"
MP4_NAME = "20000115_120000_000_010_P.mp4"

# A generated single-color 16-by-8 JPEG. An APP segment makes two file blocks.
SMALL_JPEG = base64.b64decode(
    "/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4n"
    "ICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIy"
    "MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAAIABADASIAAhEBAxEB/8QAFQABAQAAAAAA"
    "AAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAABf/EABQRAQAA"
    "AAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/AIwAUo//2Q=="
)
JPEG = SMALL_JPEG[:2] + b"\xff\xef" + struct.pack(">H", 1102) + bytes(1100) + SMALL_JPEG[2:]
MP4_HEADER = b"\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42"


def frame(command, body, kind=native.CONTROL):
    wire = struct.pack("<4I", kind, 0, len(body), command) + body
    return native.Frame(kind, command, wire)


def info():
    body = bytearray(352)
    body[:5] = b"XEGA\0"
    struct.pack_into("<II", body, 24, 4096, 3072)
    return frame(0x03C1, bytes(16) + body)


def page(total, *records):
    body = bytearray(12)
    body[7] = len(records)
    struct.pack_into("<H", body, 8, total)
    return frame(0x0101, body + b"".join(struct.pack("<IHH", record.start_utc, record.duration_s,
                                                    record.trailing_word) for record in records))


def offer(data=JPEG, name=JPEG_NAME, digest=None):
    body = bytearray(28)
    body[6] = len(name)
    struct.pack_into("<I", body, 8, len(data))
    body[12:28] = digest or hashlib.md5(data, usedforsecurity=False).digest()
    return frame(0x0105, body + name.encode("ascii"))


def block(data, offset, *, epoch=FIRST.start_utc, media_type=2, padded=False):
    body = bytearray(24)
    struct.pack_into("<I", body, 4, epoch)
    body[10] = media_type
    struct.pack_into("<II", body, 16, offset, len(data))
    if padded:
        data = data.ljust(native.FILE_BLOCK_SIZE, b"\0")
    return frame(0x0107, body + data, native.FILE_DATA)


def kcp_segment(command, sequence, next_expected, data=b"", conversation=13):
    return struct.pack("<IBBHIIII", conversation, command, 0, 256, 0, sequence, next_expected, len(data)) + data
