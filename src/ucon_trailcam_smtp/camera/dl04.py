"""DL04 still selection and independent checks on the offered transfer."""
import hashlib
import re
from collections.abc import Iterable

from ucon_trailcam_smtp.event_match import match_events

from .contracts import CameraError, Original, Reason, Recording, Stage, Transfer

TOLERANCE = 2
ORIGINAL_FILE_TYPE = 3


def match_photo(begin: int, end: int, records: tuple[Recording, ...], capture_utc: int,
                other_captures: Iterable[int]) -> Recording:
    stamps = [capture_utc, *other_captures]
    if any(type(t) is not int or t < 0 for t in stamps):
        raise CameraError(Stage.MATCH, Reason.INVALID)
    # A narrower window might hide another candidate for the selected photo.
    if begin > max(0, capture_utc - TOLERANCE) or end <= capture_utc + TOLERANCE:
        raise CameraError(Stage.MATCH, Reason.INCOMPLETE)
    _, status, sd_time = match_events(stamps, records, tolerance=TOLERANCE)[0]
    if status != 'matched':
        raise CameraError(Stage.MATCH, Reason(status))
    record, = (r for r in records if r.start_time == sd_time
               and r.event_type == 4 and r.length == 65535)
    return record


def verify_original(record: Recording, transfer: Transfer) -> Original:
    from ucon_trailcam_smtp.cloud_image import (
        MAX_ORIGINAL_BYTES,
        ImageError,
        validate_original,
    )

    if transfer.recording != record or not transfer.recording.valid():
        raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
    if type(transfer.file_type) is not int or transfer.file_type != ORIGINAL_FILE_TYPE:
        raise CameraError(Stage.DOWNLOAD, Reason.NOT_ORIGINAL)
    name = transfer.filename
    if (not isinstance(name, str) or len(name) > 128 or '..' in name
            or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*\.(?i:jpg|jpeg)', name)):
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    if type(transfer.size) is not int or not 0 < transfer.size <= MAX_ORIGINAL_BYTES:
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    checksum = transfer.md5
    if not isinstance(checksum, bytes) or len(checksum) != 16 or not any(checksum):
        raise CameraError(Stage.DOWNLOAD, Reason.CHECKSUM)

    received = bytearray()
    for chunk in transfer.chunks:
        if not isinstance(chunk, bytes) or not chunk or len(received) + len(chunk) > transfer.size:
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        received.extend(chunk)
    if len(received) != transfer.size:
        raise CameraError(Stage.DOWNLOAD, Reason.INCOMPLETE)
    data = bytes(received)
    if hashlib.md5(data).digest() != checksum:
        raise CameraError(Stage.DOWNLOAD, Reason.CHECKSUM)
    if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    try:
        _, width, height = validate_original(data)
    except ImageError:
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID) from None
    return Original(record, name, data, checksum.hex(), hashlib.sha256(data).hexdigest(),
                    width, height)
