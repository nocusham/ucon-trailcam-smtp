"""List, select and verify media from the observed XG-23 SD read path."""

import hashlib
import os
import re
import struct
import tempfile
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

from . import ubox_device_protocol as native
from .ubox_metrics import ProbeError, measure, utc_iso


MEDIA = {"mp4": (1, "mp4"), "jpeg": (2, "jpg")}
OFFER_NAME = re.compile(r"(\d{8})_(\d{6})_(\d{3})_(\d{3})_P\.(jpg|mp4)", re.ASCII)
SOF_MARKERS = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def utc_second(value):
    value = value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value
    instant = datetime.fromisoformat(value)
    if instant.utcoffset() != timedelta(0) or instant.microsecond:
        raise ValueError("Use a UTC timestamp with whole seconds and Z or +00:00")
    return int(instant.timestamp())


@dataclass(frozen=True)
class Window:
    begin: int
    end: int
    camera_zone: Optional[ZoneInfo] = None

    def __post_init__(self):
        if not 0 <= self.begin < self.end <= 0xFFFFFFFF:
            raise ValueError("Expected increasing UTC bounds in the camera's timestamp range")

    @classmethod
    def local_day(cls, day: date, zone: ZoneInfo):
        begin = datetime.combine(day, time.min, zone)
        end = datetime.combine(day + timedelta(days=1), time.min, zone)
        return cls(int(begin.timestamp()), int(end.timestamp()), zone)

    def contains(self, epoch):
        return self.begin <= epoch < self.end

    def fields(self):
        return {"begin_utc": utc_iso(self.begin), "end_utc": utc_iso(self.end),
                "camera_zone": self.camera_zone.key if self.camera_zone else None}


def describe(recording, zone):
    return {
        "recorded_utc": utc_iso(recording.start_utc),
        "recorded_local": datetime.fromtimestamp(recording.start_utc, zone).isoformat() if zone else None,
        "duration_s": recording.duration_s,
        "raw_byte_6": recording.trailing_word & 0xFF,
        "raw_byte_7": recording.trailing_word >> 8,
    }


def list_request(window):
    return struct.pack("<6xHII4x", 60, window.begin, window.end)


def select_request(recording, media_type):
    return struct.pack("<5xB2xIHH", media_type, recording.start_utc, recording.duration_s, recording.trailing_word)


def transfer_request(recording, media_type, size):
    blocks = (size + native.FILE_BLOCK_SIZE - 1) // native.FILE_BLOCK_SIZE
    return struct.pack("<4xIBB1202xIII", recording.start_utc, 0, media_type, blocks, 0, size)


def prepare_stream(stream):
    with measure("initial_receive", preview_seen=False) as details:
        for frame in stream.frames(1.6):
            details["preview_seen"] |= frame.kind == native.VIDEO
    with measure("device_info", valid=False) as details:
        try:
            stream.send(0x03C0, bytes(4))
            frame = stream.require_control(0x03C1, "sd_device_info_timeout")
            info = native.decode_device_info(frame)
            details.update(valid=True, body_bytes=len(frame.body), manufacturer=info.manufacturer,
                           sd_total_mib=info.sd_total_mib, sd_free_mib=info.sd_free_mib)
        finally:
            details["kcp"] = stream.kcp.summary()


def read_list(stream, window, poll=1):
    with measure("sd_list", poll=poll, complete=False, expected_records=None, unique_records=0,
                 list_pages=0, duplicate_records=0, **window.fields()) as details:
        for _ in stream.frames(0.4):
            pass
        stream.send_group(((0x0100, list_request(window)), (0x03C0, bytes(4))))
        pages = stream.control_frames(0x0101, "sd_list_timeout", timeout=15.0)
        records = native.collect_recordings(pages, progress=details)
        selected = tuple(item for item in records if window.contains(item.start_utc))
        details.update(complete=True, outside_window=len(records) - len(selected),
                       entries=[describe(item, window.camera_zone) for item in selected])
    return selected


def choose_recording(records, at=None):
    distinct = {item for item in records if at is None or item.start_utc == at}
    if len(distinct) != 1:
        raise ProbeError("sd_recording_ambiguous" if distinct else "sd_recording_not_found")
    return distinct.pop()


def select_name(offer, recording, extension, camera_zone):
    match = OFFER_NAME.fullmatch(offer.reported_name)
    if match is None or match[5] != extension or int(match[4]) != recording.duration_s:
        raise ProbeError("sd_offer_name_or_duration_unexpected")
    try:
        local = datetime.strptime(match[1] + match[2], "%Y%m%d%H%M%S")
    except ValueError:
        raise ProbeError("sd_offer_time_invalid") from None
    if camera_zone and local != datetime.fromtimestamp(recording.start_utc, camera_zone).replace(tzinfo=None):
        raise ProbeError("sd_offer_time_disagrees_with_recording")
    return local, offer.reported_name[9:]


def image_dimensions(data):
    if not data.startswith(b"\xff\xd8") or not data.endswith(b"\xff\xd9"):
        raise ProbeError("jpeg_markers_invalid")
    cursor = 2
    while cursor < len(data) - 4 and data[cursor] == 0xFF:
        while cursor < len(data) and data[cursor] == 0xFF:
            cursor += 1
        if cursor + 2 >= len(data) or data[cursor] in (0x00, 0xD8, 0xD9, 0xDA):
            break
        marker = data[cursor]
        size = int.from_bytes(data[cursor + 1:cursor + 3], "big")
        if size < 2 or cursor + 1 + size > len(data):
            break
        if marker in SOF_MARKERS and size >= 8:
            height, width = struct.unpack_from(">HH", data, cursor + 4)
            if width and height:
                return width, height
        cursor += 1 + size
    raise ProbeError("jpeg_dimensions_missing_or_invalid")


def verify_format(data, medium):
    if medium == "jpeg":
        width, height = image_dimensions(data)
        return {"format": "jpeg", "width": width, "height": height}
    if len(data) < 16 or data[4:8] != b"ftyp" or not 16 <= int.from_bytes(data[:4], "big") <= len(data):
        raise ProbeError("mp4_file_type_box_invalid")
    return {"format": "mp4"}


@dataclass(frozen=True)
class Reference:
    basename: str
    data: bytes


def read_file(stream, recording, medium, zone, max_bytes, reference=None):
    media_type, extension = MEDIA[medium]
    with measure("file_offer", medium=medium, valid=False) as details:
        stream.send(0x0104, select_request(recording, media_type))
        offer = native.decode_file_offer(stream.require_control(0x0105, "sd_file_offer_timeout"))
        details.update(camera_bytes=offer.size, camera_md5_present=True)
        if offer.size > max_bytes:
            raise ProbeError("sd_offer_exceeds_byte_limit")
        local, basename = select_name(offer, recording, extension, zone)
        details.update(filename_layout_match=True, filename_local_time=local.isoformat(),
                       filename_time_match=True if zone else None)
        if reference is not None:
            details.update(reference_name_match=reference.basename in (basename, offer.reported_name),
                           reference_size_match=len(reference.data) == offer.size,
                           reference_md5_match=hashlib.md5(reference.data, usedforsecurity=False).digest()
                           == offer.md5_digest)
            if not all(details[key] for key in ("reference_name_match", "reference_size_match",
                                                "reference_md5_match")):
                raise ProbeError("sd_offer_differs_from_reference")
        details["valid"] = True

    transfer = native.FileTransfer(offer, recording.start_utc, media_type)
    with measure("file_transfer", expected_blocks=transfer.expected_blocks) as details:
        try:
            stream.send(0x0106, transfer_request(recording, media_type, offer.size))
            for frame in stream.frames(22.0):
                if frame.kind == native.FILE_DATA and frame.command == 0x0107:
                    transfer.add(frame)
                    if transfer.complete:
                        break
            if not transfer.complete:
                raise ProbeError("sd_file_transfer_incomplete")
        finally:
            details.update(received_blocks=len(transfer.blocks), duplicate_blocks=transfer.duplicate_blocks)

    with measure("file_verification") as details:
        data = transfer.verified_bytes()
        details.update(bytes=len(data), camera_md5_match=True, **verify_format(data, medium))
        if reference is not None:
            details.update(reference_bytes_equal=data == reference.data,
                           reference_sha256_equal=hashlib.sha256(data).digest()
                           == hashlib.sha256(reference.data).digest(),
                           reference_format_equal=verify_format(reference.data, medium)
                           == verify_format(data, medium))
            if not all(details[key] for key in ("reference_bytes_equal", "reference_sha256_equal",
                                                "reference_format_equal")):
                raise ProbeError("sd_media_differs_from_reference")
    return data


def check_destination(path: Path):
    if os.path.lexists(path):
        raise ProbeError("output_path_exists")
    if not path.parent.is_dir():
        raise ProbeError("output_parent_missing")


def save_verified(data: bytes, path: Path):
    """Publish a verified file atomically, even if another writer races the check."""
    check_destination(path)
    partial = None
    try:
        with tempfile.NamedTemporaryFile(prefix=".ubox-", suffix=".part", dir=path.parent, delete=False) as file:
            partial = Path(file.name)
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.link(partial, path)
    except FileExistsError:
        raise ProbeError("output_path_exists") from None
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def compare_events(baseline, after_first, after_second, interval):
    baseline, first, second = set(baseline), set(after_first), set(after_second)
    new = (first | second) - baseline
    repeated = (first & second) - baseline
    if not baseline <= first & second:
        status = "baseline_changed"
    elif not new:
        status = "no_new_entry"
    elif len(new) > 1:
        status = "ambiguous"
    elif not repeated:
        status = "not_repeated"
    elif not interval.contains(next(iter(repeated)).start_utc):
        status = "outside_test_interval"
    else:
        status = "verified"
    return status, new, repeated
