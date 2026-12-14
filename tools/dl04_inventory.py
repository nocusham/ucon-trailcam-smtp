"""Step 5. Compare complete, fixed DL04 inventories without downloading any files."""
import argparse
import asyncio
import json
import logging
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from time import time
from zoneinfo import ZoneInfo

from ucon_trailcam_smtp.camera import ReadSession, Recording
from ucon_trailcam_smtp.camera.dl04 import TOLERANCE
from ucon_trailcam_smtp.camera.dl04_relay import DL04Reader
from ucon_trailcam_smtp.camera.dl04_sd import RecordKeys, query_bounds
from ucon_trailcam_smtp.event_match import match_events
from ucon_trailcam_smtp.local_credentials import read_secret_values

from . import dl04_record as record
from .dl04_card import index_records
from .dl04_field import read_run
from .dl04_session import Attempt, SessionProbe


@dataclass(frozen=True, repr=False)
class Window:
    begin: int
    end: int
    samples: tuple[int, ...] = ()
    card: RecordKeys | None = None
    edge: RecordKeys = frozenset()
    card_records: RecordKeys | None = None
    card_padded: RecordKeys | None = None


def field_window(history: dict) -> Window:
    if (history['mode'] != 'live' or history['status'] not in ('app_pending', 'network_finished')
            or history['clock_stable'] is not True):
        raise ValueError
    baseline, = [w for w in history['windows'] if w['label'] == 'baseline']
    last, = [w for w in history['windows'] if w['label'] == 'relay_2']
    if type(last['end']) is not int:
        raise ValueError
    begin, end = baseline['start'], last['end'] + 1
    photos = history['photos']
    if (end - begin > 3600 or len(photos) > 1024
            or any(p['conflict'] is not False or type(p['stamp']) is not int or p['stamp'] < 0
                   for p in photos)
            or len({p['alias'] for p in photos}) != len(photos)):
        raise ValueError
    samples = tuple(p['stamp'] for p in photos)
    if query_bounds(begin, end)[1] >= time():
        raise ValueError
    return Window(begin, end, samples)


def window(args) -> Window:
    if args.field_run:
        return field_window(read_run(args.field_run))
    day = date.fromisoformat(args.day)
    zone = ZoneInfo(args.zone)
    start = datetime(day.year, day.month, day.day, tzinfo=zone)
    finish = start + timedelta(days=1)
    begin, end = int(start.timestamp()), int(finish.timestamp())
    # Freeze a historical interval before either wake. Both padded requests must be in the past.
    if query_bounds(begin, end)[1] >= time():
        raise ValueError
    return Window(begin, end)


def card_window(span: Window, source: Path, page_check: bool) -> Window:
    return indexed_window(span, index_records(source), page_check)


def indexed_window(span: Window, records: list[tuple[int, int, int, int]], page_check: bool) -> Window:
    rows = [r for r in records if r[1] == 65535 and r[2] in (3, 4) and r[3] == 1]
    begin, end = span.begin, span.end
    if page_check:
        # The response count is one byte. Force at least two pages using only
        # known stills and put a real, excluded still exactly at the upper edge.
        earlier = [r[0] for r in rows if r[0] < end]
        later = [r[0] for r in rows if r[0] >= end]
        if len(earlier) < 256 or not later or earlier[-256] > begin:
            raise ValueError
        begin, end = earlier[-256], later[0]
        if query_bounds(begin, end)[1] >= time():
            raise ValueError
    selected = [r for r in rows if begin <= r[0] < end]
    boundary = [r for r in rows if page_check and r[0] == end]
    first, last = query_bounds(begin, end)
    padded = [r for r in records if first <= r[0] <= last]
    if len(set(padded)) != len(padded):
        raise ValueError
    return Window(begin, end, span.samples, frozenset(selected), frozenset(boundary),
                  frozenset(r for r in padded if begin <= r[0] < end), frozenset(padded))


def card_differences(card: RecordKeys, reader: RecordKeys) -> dict[str, int]:
    """Describe selected key differences without exposing times or inferring identity."""
    # Count the full sets first. An exact match can otherwise hide another
    # candidate in the same second and make the remaining pair look unique.
    card_counts = Counter(key[0] for key in card)
    reader_counts = Counter(key[0] for key in reader)
    missing, extra = card - reader, reader - card
    left = {key[0]: key for key in missing}
    right = {key[0]: key for key in extra}
    common = left.keys() & right.keys()
    unique = {t for t in common if card_counts[t] == reader_counts[t] == 1}
    return {
        'unique_seconds': len(unique),
        'ambiguous_seconds': len(common - unique),
        'unpaired_card': len(missing) - len(unique),
        'unpaired_reader': len(extra) - len(unique),
        'length_changed': sum(left[t][1] != right[t][1] for t in unique),
        'event_changed': sum(left[t][2] != right[t][2] for t in unique),
        'status_changed': sum(left[t][3] != right[t][3] for t in unique),
    }


@dataclass(frozen=True, repr=False)
class Snapshot:
    all_rows: tuple[Recording, ...]
    selected: tuple[Recording, ...]

    def card_agrees(self, span: Window) -> bool | None:
        if span.card is None:
            return None
        actual = {r.key for r in self.selected if r.length == 65535 and r.event_type in (3, 4)}
        if span.edge:
            at_end = {r.key for r in self.all_rows if r.start_time == span.end
                      and r.length == 65535 and r.event_type in (3, 4)}
            if at_end != span.edge:
                return False
        return actual == span.card

    def counts(self, span: Window) -> dict:
        matches = match_events(span.samples, self.all_rows, tolerance=TOLERANCE)
        comparisons: dict = {}
        if span.card_records is not None and span.card_padded is not None:
            # The index-to-list mapping for non-still entries is still under study.
            # Report it independently of the established still identity check.
            keys = frozenset(r.key for r in self.selected)
            comparisons = {'card_records_equal': keys == span.card_records,
                           'card_padded_equal': {r.key for r in self.all_rows} == span.card_padded,
                           'card_only': len(span.card_records - keys),
                           'reader_only': len(keys - span.card_records)}
            if keys != span.card_records:
                comparisons['card_differences'] = card_differences(span.card_records, keys)
        return {
            'selected': len(self.selected),
            **comparisons,
            'multiple_pages_required': len(self.all_rows) > 255,
            'card_stills_equal': self.card_agrees(span),
            'before_begin': sum(r.start_time < span.begin for r in self.all_rows),
            'at_begin': sum(r.start_time == span.begin for r in self.all_rows),
            'at_end': sum(r.start_time == span.end for r in self.all_rows),
            'after_end': sum(r.start_time > span.end for r in self.all_rows),
            'same_second_groups': sum(n > 1 for n in Counter(r.start_time for r in self.selected).values()),
            'motion_stills': sum(r.event_type == 4 and r.length == 65535 for r in self.selected),
            'network_stills': sum(r.event_type == 3 and r.length == 65535 for r in self.selected),
            'cloud_candidates': dict(Counter(status for t, status, _ in matches
                                             if span.begin <= t < span.end)),
        }


def compare(native: Snapshot, reference: Snapshot) -> dict:
    """Compare every field, including the unmasked event and status bytes."""
    left, right = set(native.selected), set(reference.selected)
    raw_left, raw_right = set(native.all_rows), set(reference.all_rows)
    equal = left == right and raw_left == raw_right
    return {'equal': equal, 'empty_window': not left and not right,
            'native_only': len(left - right), 'reference_only': len(right - left),
            'guard_differences': len((raw_left - left) ^ (raw_right - right)),
            'order_changed': equal and native.all_rows != reference.all_rows}


def attempt_report(name: str, attempt: Attempt) -> dict:
    details = asdict(attempt)
    report: dict = {'reader': name, 'attempt': details}
    listing = details['session'] and details['session']['listing']
    if listing:
        if listing['rejection'] is None:
            listing.pop('rejection')
        if not listing['deferred_pages']:
            for key in ('deferred_pages', 'zero_based_order', 'final_rows'):
                listing.pop(key)
        elif name == 'sdk':
            listing['total_adapter'] = True
    if name == 'sdk' and details['session']:
        # The SDK owns the KCP loop. Both paths use the same measured UDP socket.
        for key in ('list_acked', 'settings_acked', 'kcp_datagrams', 'rejected_kcp'):
            details['session'].pop(key, None)
    return report


class InventoryProbe(SessionProbe):
    expected_original: str | None = None

    def __init__(self, values: dict[str, str], span: Window):
        # A supplied reference always constrains delivery. Refresh the directory in both sessions.
        super().__init__(values, compare_relays='DL04_RELAY_IPV4' in values)
        self.span = span
        self.reader_type: type[DL04Reader] = DL04Reader
        self.current: DL04Reader | None = None

    def _reader(self, selected: str, password: str) -> DL04Reader:
        self.current = self.reader_type(selected, password, relay=self._targets[0],
                                        alternatives=self._targets[1:], listing=True,
                                        expected_original=self.expected_original,
                                        diagnostic_keys=self.span.card if self.reader_type is DL04Reader else None)
        return self.current

    async def inventory(self, name: str, reader_type: type[DL04Reader]) -> Snapshot | None:
        snapshot = None
        self.reader_type = reader_type

        def read(session: ReadSession) -> None:
            nonlocal snapshot
            assert self.current is not None
            rows = session.list_events(self.span.begin, self.span.end)
            self.current.meter.start('list_validated')
            snapshot = Snapshot(self.current.inventory, rows)

        try:
            attempt = await self.once(read=read, name=name)
        finally:
            self.current = None
        report = attempt_report(name, attempt)
        if not attempt.can_reconnect or snapshot is None:
            print(json.dumps(report), flush=True)
            return None
        report['inventory'] = snapshot.counts(self.span)
        print(json.dumps(report), flush=True)
        return snapshot


async def wait_for_reference(idle: int) -> None:
    print('2. Local socket closed. Keep all other account clients paused.', flush=True)
    while idle > 0:
        print(f'Waiting {idle} s before a fresh reference session.', flush=True)
        delay = min(idle, 60)
        await asyncio.sleep(delay)
        idle -= delay


async def run(probe: InventoryProbe, reference: type[DL04Reader] | None, idle: int) -> int:
    print('1. Reading the fixed interval with the independent reader.', flush=True)
    native = await probe.inventory('native', DL04Reader)
    if native is None:
        print('Stopped before the reference session. No automatic retry.')
        return 1
    if native.card_agrees(probe.span) is False:
        print('Card stills differ. Check the historical window and camera before another session.')
        return 1
    if reference is None:
        print('Native inventory complete. No SDK comparison requested. Relay release unconfirmed.')
        return 2
    await wait_for_reference(idle)
    print('3. Reading the same interval with the SDK list path.', flush=True)
    other = await probe.inventory('sdk', reference)
    if other is None:
        print('Reference incomplete. No comparison. No automatic retry.')
        return 1
    result = compare(native, other)
    print(json.dumps({'comparison': result, 'relay_release': 'unconfirmed'}))
    return 2 if result['equal'] else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--secrets-file', type=Path, required=True)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--field-run', type=Path, help='Completed step 4 run for this same camera.')
    source.add_argument('--day', help='Completed local calendar day, YYYY-MM-DD. Requires --zone.')
    parser.add_argument('--zone', help='Camera time zone, e.g. Europe/Berlin.')
    parser.add_argument('--sd-copy', type=Path, help='Optional unchanged private card copy for this interval.')
    parser.add_argument('--page-check', action='store_true',
                        help='Use the SD copy to widen the field window to at least 256 stills and both edges.')
    parser.add_argument('--native-only', action='store_true', help='One read without the SDK.')
    parser.add_argument('--live', action='store_true', help='Ask for confirmation before online access.')
    args = parser.parse_args(argv)
    if bool(args.day) != bool(args.zone):
        parser.error('Use --zone only and always with --day.')
    if args.page_check and not (args.sd_copy and args.field_run):
        parser.error('--page-check requires --sd-copy and --field-run.')
    if args.live and not record.isolated():
        return record.launch('dl04_inventory', argv)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        span = window(args)
        if args.sd_copy:
            try:
                span = card_window(span, args.sd_copy, args.page_check)
            except (ValueError, OSError):
                print('Check the SD index pair and the requested window. No network access.')
                if args.page_check:
                    print('The wider check needs 256 unique stills through the field run and one later still.')
                return 1
        probe = InventoryProbe(read_secret_values({}, path=args.secrets_file), span)
        reference = None
        if not args.native_only:
            try:
                from .dl04_reference import ReferenceReader, check_version
                check_version()
                reference = ReferenceReader
            except (ImportError, ValueError):
                print('Reference environment requires the pinned SDK 0.1.16. No network access.')
                return 1
        if not args.live:
            print(json.dumps({'preflight': 'ok', 'network': False, 'reference': bool(reference),
                              'span_seconds': span.end - span.begin, 'page_check': args.page_check,
                              'card_stills': len(span.card) if span.card is not None else None,
                              'card_records': len(span.card_records) if span.card_records is not None else None,
                              'card_padded': len(span.card_padded) if span.card_padded is not None else None}))
            return 0
        print('Use your authorized DL04 only. Confirm the same camera and card as the chosen window.')
        if args.page_check:
            print('Using a wider historical interval with real stills at both boundaries.')
        print('Leave the card installed. Keep the scene clear. A wake can create a photo and use data.')
        print('Close Ucon and UBox. Pause all workers, timers and scripts for the entire account.')
        print('Keep them paused until exit. A login can invalidate another device.')
        print('Two read-only sessions, 300 s apart.' if reference else 'One read-only session.')
        print('No file download, settings change or mail. Only summaries are printed.')
        if input('Type START to proceed, or press Enter to cancel. ').strip() != 'START':
            print('Cancelled before login.')
            return 1
        return asyncio.run(run(probe, reference, 300))
    except (KeyboardInterrupt, EOFError):
        print('Stopped. No automatic retry.')
    except Exception:  # noqa: BLE001 - never emit private configuration, SDK errors or paths
        print('Check stopped. Verify the private file, completed window and installed dependencies.')
    finally:
        logging.disable(previous)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
