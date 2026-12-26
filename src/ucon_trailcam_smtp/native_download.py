"""One DL04 original from the service's already authorized Ucon device snapshot."""
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from .camera import CameraError, Device, Original, ReadSession, Reason, Stage
from .camera.dl04 import TOLERANCE
from .camera.dl04_discovery import DirectoryEvidence, discover_relays
from .camera.dl04_metrics import Meter
from .camera.dl04_relay import CaptureMode, DL04Reader
from .camera.p4p_relay import RelayEndpoint
from .camera_selection import relay_credentials
from .cloud_image import validate_original
from .queue_download import store_download
from .service_download import known_captures
from .smtp_retry import table_exists


async def read_native(profile, device, stamp: int, others: list[int], claimed: set[int], *,
                      meter: Meter | None = None, directory: DirectoryEvidence | None = None) -> Original:
    uid, password, _ = relay_credentials(device)
    if uid != profile.uid or profile.reader != 'native' or not profile.camera_timezone:
        raise CameraError(Stage.SELECT, Reason.IDENTITY)
    zone = ZoneInfo(profile.camera_timezone)
    directory = directory or DirectoryEvidence()
    targets: tuple[RelayEndpoint, ...] = await discover_relays(uid, directory, meter=meter)
    if meter:
        meter.mark('directory_end')
        meter.check()
    if not targets:
        timeout = directory.dns_timeouts or directory.query_timeouts
        raise CameraError(Stage.OPEN, Reason.TIMEOUT if timeout else Reason.UNAVAILABLE)
    reader = DL04Reader(uid, password, relay=targets[0], alternatives=targets[1:],
                        listing=True, camera_zone=zone)
    if meter:
        meter.start('relay')
        meter.check()
        reader.meter = meter
    original = None
    try:
        with ReadSession(Device(uid, lambda: reader)) as session:
            if reader.capture_mode == CaptureMode.VIDEO:
                print(f'Camera {profile.name}: WARNING capture_mode=video; '
                      'original photo delivery requires picture mode in Ucon.')
            session.list_events(max(0, stamp - TOLERANCE), stamp + TOLERANCE + 1)
            if meter:
                meter.start('list_validated')
                meter.check()
            original = session.dl04_original(stamp, other_captures=others, claimed_seconds=claimed)
            if meter:
                meter.mark('verified')
                meter.data.verified_bytes = original.size
    except CameraError as error:
        # The DL04 logout echo cannot prove remote release. Keep the primary
        # read error, and never turn another close failure into success.
        if (error.stage != Stage.CLOSE or error.reason != Reason.UNCONFIRMED
                or original is None or reader.evidence.local_closed is not True):
            raise
        print('DL04 original verified in memory. Local socket closed. Remote release unconfirmed.')
    if original is None or reader.evidence.local_closed is not True:
        raise CameraError(Stage.CLOSE, Reason.FAILED)
    if meter and meter.guard:
        meter.guard()
    return original


def write_native(original: Original, folder: Path) -> Path:
    """Create only the verified native basename, inside a fresh private directory."""
    dest = folder / original.filename
    if dest.parent != folder or dest.name != original.filename or folder.resolve() != folder:
        raise ValueError('Unsafe original path')
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'wb') as out:
        if out.write(original.data) != original.size:
            raise OSError('Incomplete original write')
        out.flush()
        os.fsync(out.fileno())
    return dest


def receipt(original: Original) -> tuple[str, int, int, int]:
    return original.sha256, original.size, original.width, original.height


def retry_reason(error: CameraError) -> str | None:
    if error.stage == Stage.MATCH and error.reason in (Reason.AMBIGUOUS, Reason.MISSING):
        return error.reason.value
    if error.stage in (Stage.OPEN, Stage.LIST):
        if error.reason == Reason.TIMEOUT:
            return 'relay_timeout' if error.stage == Stage.OPEN else 'list_timeout'
        if error.stage == Stage.OPEN:
            return 'relay_unavailable'
        return 'list_incomplete' if error.reason == Reason.INCOMPLETE else 'list_invalid'
    if error.stage == Stage.DOWNLOAD:
        return {
            Reason.TIMEOUT: 'download_timeout',
            Reason.INCOMPLETE: 'download_incomplete',
            Reason.CHECKSUM: 'download_checksum',
            Reason.IDENTITY: 'download_identity',
            Reason.NOT_ORIGINAL: 'not_original',
        }.get(error.reason, 'download_invalid')
    # A local close or storage fault is not evidence of a failed remote read.
    return None


async def download_pending(db, args, profile, device, ident, stamp, failed, *, meter=None, directory=None):
    """The caller holds the queue lock and has reserved precisely this pending identity."""
    key = profile.queue_key
    stamps = known_captures(db, key, stamp - 4, stamp + 5)
    if stamps.pop(ident) != stamp:
        raise ValueError('Queue selection changed')
    claimed = set()
    if table_exists(db, 'downloads'):
        claimed = {r[0] for r in db.execute('SELECT sd_time FROM downloads WHERE camera_uid=? '
                                           'AND sd_time BETWEEN ? AND ?', (key, stamp - 2, stamp + 2))}
    try:
        original = await read_native(profile, device, stamp, list(stamps.values()), claimed,
                                     meter=meter, directory=directory)
    except CameraError as error:
        if reason := retry_reason(error):
            failed(ident, reason)
        print(f'Camera {profile.name}: native read stopped at {error.stage} ({error.reason}).')
        return 1
    store_download(args.queue_db, key, ident, stamp, original.recording.start_time, args.output_dir,
                   lambda folder: write_native(original, folder), validate_original, expected=receipt(original))
    return 0
