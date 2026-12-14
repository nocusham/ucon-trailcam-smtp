"""Step 6. Compare one DL04 motion original with a private card copy in two sessions."""
import argparse
import asyncio
import hashlib
import json
import logging
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from tempfile import gettempdir
from time import monotonic
from zoneinfo import ZoneInfo

from ucon_trailcam_smtp.camera import (
    CameraError,
    Original,
    ReadSession,
    Reason,
    Recording,
    Stage,
)
from ucon_trailcam_smtp.camera.dl04 import match_photo
from ucon_trailcam_smtp.camera.dl04_relay import DL04Reader
from ucon_trailcam_smtp.cloud_image import validate_original
from ucon_trailcam_smtp.local_credentials import read_secret_values

from . import dl04_record as record
from .dl04_card import index_entries, indexed_photos
from .dl04_evidence import window_for
from .dl04_field import read_run
from .dl04_inventory import (
    InventoryProbe,
    Snapshot,
    Window,
    attempt_report,
    compare,
    field_window,
    indexed_window,
    wait_for_reference,
)


@dataclass(frozen=True, repr=False)
class Target:
    span: Window
    capture: int
    others: tuple[int, ...]
    card: Original


def dimensions(data: bytes) -> tuple[int, int]:
    if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise ValueError
    _, width, height = validate_original(data)
    return width, height


def target(history: dict, source: Path, zone: ZoneInfo, page_check: bool) -> Target:
    field = field_window(history)
    if history.get('late_sample') is not True or 'cloud_error' in history:
        raise ValueError
    # Freeze the earliest motion-window sample. Never skip to another photo after a failure.
    candidates = [(stamp, i) for i, stamp in enumerate(field.samples)
                  if field.begin <= stamp < field.end and window_for(stamp, history).startswith('motion_')]
    capture, position = min(candidates)
    others = field.samples[:position] + field.samples[position + 1:]
    entries = index_entries(source)
    keys = [(t, length, event, flag) for t, _, length, event, flag in entries]
    span = indexed_window(field, keys, page_check)
    rows = tuple(Recording(t, length, event & 0x7f, event, flag)
                 for t, length, event, flag in keys if field.begin <= t < field.end)
    record = match_photo(field.begin, field.end, rows, capture, others)
    if (record.src_event != 4 or record.src_status != 1
            or window_for(record.start_time, history) != window_for(capture, history)):
        raise ValueError
    entry, = [e for e in entries if e[0] == record.start_time]
    local, ms = datetime.fromtimestamp(record.start_time, zone), entry[1]
    # The wall clock can repeat at the end of daylight saving time.
    if sum(datetime.fromtimestamp(t, zone) == local for t, sub, length, event, flag in entries
           if (sub, length, event, flag) == (ms, 65535, 4, 1)) != 1:
        raise ValueError
    hd, preview = indexed_photos(source, local, ms)
    width, height = dimensions(hd)
    small_width, small_height = dimensions(preview)
    if width <= small_width or height <= small_height:
        raise ValueError
    name = f'{local:%Y%m%d_%H%M%S}_{ms:03d}_65535_PH.jpg'
    card = Original(record, name, hd, hashlib.md5(hd).hexdigest(),
                    hashlib.sha256(hd).hexdigest(), width, height)
    return Target(span, capture, others, card)


def agreement(first: Original, second: Original) -> dict[str, bool]:
    """Report only equality. Actual file names, times and digests stay private."""
    checks = {
        'record': first.recording == second.recording,
        'capture_time': first.recording.start_time == second.recording.start_time,
        'native_name': first.filename == second.filename,
        'size': first.size == second.size,
        'dimensions': (first.width, first.height) == (second.width, second.height),
        'md5': first.md5 == second.md5,
        'sha256': first.sha256 == second.sha256,
        'bytes': first.data == second.data,
    }
    return {'equal': all(checks.values()), **checks}


class OriginalProbe(InventoryProbe):
    def __init__(self, values: dict[str, str], chosen: Target):
        super().__init__(values, chosen.span)
        self.chosen = chosen
        self.expected_original = chosen.card.filename

    async def photo(self, name: str, reader: type[DL04Reader],
                    first: Snapshot | None = None) -> tuple[Snapshot, Original] | None:
        self.reader_type = reader
        snapshot = None
        image = None
        verified_ms = None
        chosen, span = self.chosen, self.span

        def read(session: ReadSession) -> None:
            nonlocal snapshot, image, verified_ms
            assert self.current is not None
            rows = session.list_events(span.begin, span.end)
            self.current.meter.start('list_validated')
            snapshot = Snapshot(self.current.inventory, rows)
            if snapshot.card_agrees(span) is not True or (first and not compare(first, snapshot)['equal']):
                raise CameraError(Stage.LIST, Reason.IDENTITY)
            if match_photo(span.begin, span.end, rows, chosen.capture, chosen.others) != chosen.card.recording:
                raise CameraError(Stage.MATCH, Reason.IDENTITY)
            start = monotonic()
            image = session.dl04_original(chosen.capture, other_captures=chosen.others)
            verified_ms = round((monotonic() - start) * 1000)
            self.current.meter.data.verified_bytes = image.size
            self.current.meter.start('verified')

        try:
            attempt = await self.once(read=read, name=name)
            report = attempt_report(name, attempt)
            if reader is DL04Reader and self.current:
                report['download'] = asdict(self.current.download)
        finally:
            self.current = None
        if snapshot is not None:
            report['inventory'] = snapshot.counts(span)
            if first is not None:
                report['lists'] = compare(first, snapshot)
        if image is not None:
            report['original_ms'] = verified_ms
            report['against_card_hd'] = agreement(chosen.card, image)
        print(json.dumps(report), flush=True)
        if (not attempt.can_reconnect or snapshot is None or image is None
                or (first is None and not report['against_card_hd']['equal'])):
            return None
        return snapshot, image


async def run(probe: OriginalProbe, reference: type[DL04Reader]) -> int:
    print('1. Independent reader. Checking the list, then requesting one PIR original.', flush=True)
    native = await probe.photo('native', DL04Reader)
    if native is None:
        print('Stopped before the SDK session. No retry or substitute photo.')
        return 1
    await wait_for_reference(300)
    print('3. SDK reader. Checking the list and the same original.', flush=True)
    sdk = await probe.photo('sdk', reference, native[0])
    if sdk is None:
        print('Reference or card check failed. No retry or substitute photo.')
        return 1
    result = agreement(native[1], sdk[1])
    both_match = result['equal'] and agreement(probe.chosen.card, sdk[1])['equal']
    print(json.dumps({'comparison': result, 'both_match_card_hd': both_match, 'relay_release': 'unconfirmed'}))
    return 2 if both_match else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--secrets-file', type=Path, help='Private account file. Required for --live.')
    parser.add_argument('--field-run', type=Path, required=True)
    parser.add_argument('--sd-copy', type=Path, required=True)
    parser.add_argument('--zone', required=True, help='Camera wall clock zone, e.g. Europe/Berlin.')
    parser.add_argument('--page-check', action='store_true', help='Reuse the wider step 5 list interval.')
    parser.add_argument('--live', action='store_true', help='Ask for confirmation before login.')
    args = parser.parse_args(argv)
    if args.live and args.secrets_file is None:
        parser.error('--live requires --secrets-file.')
    if args.live and not record.isolated():
        return record.launch('dl04_original', argv)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    stage = 'field'
    try:
        history = read_run(args.field_run)
        stage = 'card_and_motion'
        chosen = target(history, args.sd_copy, ZoneInfo(args.zone), args.page_check)
        stage = 'sdk'
        from .dl04_reference import ReferenceReader, check_version
        check_version()
        stage = 'configuration'
        probe = None
        if args.secrets_file is not None:
            probe = OriginalProbe(read_secret_values({}, path=args.secrets_file), chosen)
        print(json.dumps({'preflight': 'ok', 'network': False, 'page_check': args.page_check,
                          'account_file_checked': probe is not None,
                          'cloud_samples': len(chosen.span.samples), 'card_stills': len(chosen.span.card or ()),
                          'exclusive_motion_match': True, 'card_hd_and_preview_checked': True}))
        if not args.live:
            return 0
        print('Use your authorized DL04 only. Confirm the same camera and card as the field run.')
        print('Keep the card installed, camera on and scene clear. No walk or phone needed.')
        print('Close Ucon and UBox on every device. Pause all account workers, jobs and scripts.')
        print('Keep them paused until exit. A login can invalidate another device.')
        print('Two read-only sessions 300 s apart. Each wake can create a photo and use data.')
        print('The SDK writes a private temporary file. No settings change, queue or mail.')
        if input('Type START to proceed, or press Enter to cancel. ').strip() != 'START':
            print('Cancelled before login.')
            return 1
        stage = 'temporary_directory'
        parent = Path(gettempdir()).resolve()
        if any(parent.is_relative_to(p.resolve())
               for p in (args.sd_copy, args.field_run, Path(__file__).resolve().parents[1])):
            raise ValueError
        assert probe is not None
        stage = 'live'
        return asyncio.run(run(probe, ReferenceReader))
    except (KeyboardInterrupt, EOFError):
        print('Stopped. No automatic retry.')
    except Exception:  # noqa: BLE001 - conceal private paths, identifiers, SDK messages and media
        print(json.dumps({'stopped': stage, 'network_possible': stage == 'live'}))
    finally:
        logging.disable(previous)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
