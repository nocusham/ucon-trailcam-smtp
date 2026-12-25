"""Exercise the bounded cloud CLI and evaluator on fresh SQLite test queues."""

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from tests.test_cloud_intake import ApiError
from tools.s56_ubia import Reference, evaluate, main as evaluate_cli, read_polls, successful, utc
from ucon_trailcam_smtp import cloud_intake, ucon_auth


BASE = 1796893200  # 2026-12-10T09:00:00Z
UID = 'fixture-camera-uid'
EARLY_POLLS = (180, 300, 420, 540, 780)
FINAL, RESERVE = 1410, 1920


def reference(alias, offset, *, confirmed=True):
    return Reference(alias, BASE + offset, 5, confirmed)


class Scenario:
    def __init__(self, path):
        self.queue = path / 'queue.sqlite3'
        self.log = path / 'polls.log'
        self.config = path / 'test.toml'
        self.config.write_text(f'''[[cameras]]
name = "DL04"
uid = "{UID}"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.invalid"
from = "fixture@example.invalid"
to = "test@example.invalid"
''', encoding='utf-8')
        self.clock = SimpleNamespace(time=lambda: self.now, monotonic=lambda: 0)
        self.discover = AsyncMock(return_value=({}, [{'device_uid': UID}]))
        self.events = []
        self.calls = []
        self.polls = []

    def photo(self, name, taken, visible, *, uid=UID, kind=1):
        self.events.append((BASE + visible, dict(itemid=name, uid=uid, type=kind, et_utc=BASE + taken)))

    def poll(self, offset, *, fail=False, evidence=True, response_delay=0, extra_items=()):
        self.now = BASE + offset

        async def list_events(client, headers, uid, begin, end):
            self.calls.append((uid, begin, end))
            if fail:
                raise ApiError('private fixture error', stage='cloud event list', http_status=503)
            items = [item for visible, item in self.events if visible <= self.now and begin <= item['et_utc'] <= end]
            self.now += response_delay
            return {'items': [*items, *extra_items]}

        api = SimpleNamespace(ApiError=ApiError, discover_devices=self.discover,
                              list_cloud_events=list_events, list_devices=AsyncMock())
        client = httpx.AsyncClient

        def unexpected_request(request):
            raise AssertionError('Offline fixture attempted HTTP')

        def offline_client(**kwargs):
            return client(transport=httpx.MockTransport(unexpected_request), **kwargs)

        args = ['--config', str(self.config), '--queue-db', str(self.queue), '--cycles', '1', '--interval', '30']
        if evidence:
            args.append('--evidence')
        with (patch.dict(sys.modules, {'ucon_trailcam_smtp.cloud_api': api}),
              patch.object(sys, 'argv', ['cloud_intake.py', *args]),
              patch.object(ucon_auth, 'read_credentials', return_value=('fixture-account', 'fixture-secret')),
              patch.object(httpx, 'AsyncClient', new=offline_client), patch.object(cloud_intake, 'time', self.clock),
              redirect_stdout(io.StringIO()) as output):
            code = cloud_intake.main()
        with self.log.open('a', encoding='utf-8') as stream:
            stream.write(output.getvalue())
        records = read_polls(output.getvalue().splitlines())
        self.polls.extend(records)
        return code, records[0] if evidence else None

    def classify(self, *references):
        return evaluate(references, self.polls)


class S56UbiaTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.scenario = Scenario(Path(temp.name))

    def test_scheduled_e1_to_e4_with_early_late_missing_and_repeated_ids(self):
        case = self.scenario
        refs = [reference(f'E{i}', i * 120) for i in range(1, 5)]
        case.photo('early-provider-id', 120, 160)
        case.photo('late-provider-id', 240, 1400)
        case.photo('restart-provider-id', 480, 530)
        case.photo('wrong-camera', 360, 390, uid='other-camera')
        case.photo('video', 360, 390, kind=2)

        code, baseline = case.poll(0)
        self.assertEqual((code, baseline['status'], baseline['request'], case.calls), (0, 'baseline', None, []))
        self.assertEqual(baseline['before'], baseline['after'])
        self.assertEqual(case.discover.await_count, 1)
        for offset in EARLY_POLLS:
            self.assertEqual(case.poll(offset)[0], 0)
        before_final = case.classify(*refs)
        self.assertEqual([row['status'] for row in before_final], ['observed', 'open', 'open', 'observed'])
        self.assertEqual(before_final[2]['reason'], 'no_control_after_deadline')
        code, final = case.poll(FINAL)
        self.assertEqual(code, 0)
        self.assertTrue(successful(final))
        self.assertEqual(final['request'], dict(begin=BASE, end=BASE + FINAL, requested_utc=BASE + FINAL))
        self.assertEqual(final['before']['last_end'], BASE + EARLY_POLLS[-1])
        self.assertEqual(final['after']['last_end'], BASE + FINAL)
        self.assertEqual(final['counts'], dict(new=1, known=2, rejected=0, pending=3))

        early, late, missing, fourth = case.classify(*refs)
        self.assertEqual((early['status'], early['first_observed_utc'], early['observed_in_polls']),
                         ('observed', '2026-12-10T09:03:00Z', 6))
        self.assertTrue(early['deduplicated'])
        self.assertEqual((late['status'], late['first_observed_utc']), ('observed', '2026-12-10T09:23:30Z'))
        self.assertEqual((missing['status'], missing['control_utc']), ('not_observed', '2026-12-10T09:23:30Z'))
        self.assertEqual((fourth['status'], fourth['first_observed_utc']), ('observed', '2026-12-10T09:09:00Z'))
        with closing(sqlite3.connect(case.queue)) as db:
            rows = db.execute('SELECT itemid,count(*) FROM events GROUP BY itemid ORDER BY itemid').fetchall()
        self.assertEqual(rows, [('early-provider-id', 1), ('late-provider-id', 1), ('restart-provider-id', 1)])
        log = case.log.read_text(encoding='utf-8')
        for private in (UID, 'fixture-account', 'fixture-secret', 'early-provider-id', 'late-provider-id'):
            self.assertNotIn(private, log)

        input_path = case.log.with_name('references.json')
        input_path.write_text(json.dumps([dict(alias=r.alias, taken_utc=utc(r.taken), tolerance_seconds=r.tolerance,
                                               confirmation='fixture-independent') for r in refs]), encoding='utf-8')
        with redirect_stdout(io.StringIO()) as output:
            evaluate_cli(['--references', str(input_path), str(case.log)])
        self.assertEqual(json.loads(output.getvalue()), [early, late, missing, fourth])

    def test_failed_control_backoff_and_eligible_reserve(self):
        case = self.scenario
        photo = reference('F1', 480)
        case.poll(0)
        case.poll(EARLY_POLLS[-1])
        code, failed = case.poll(FINAL, fail=True)
        self.assertEqual((code, failed['status'], failed['request']['end']), (1, 'error', BASE + FINAL))
        self.assertEqual(failed['before']['last_end'], failed['after']['last_end'])
        self.assertEqual((failed['after']['failures'], failed['after']['next_due']), (1, BASE + FINAL + 60))
        calls, logins = len(case.calls), case.discover.await_count
        code, deferred = case.poll(FINAL + 30)
        self.assertEqual((code, deferred['status'], deferred['request']), (1, 'deferred', None))
        self.assertEqual((len(case.calls), case.discover.await_count), (calls, logins))
        self.assertEqual(deferred['before'], deferred['after'])
        opened, = case.classify(photo)
        self.assertEqual((opened['status'], opened['reason'], opened['control_statuses']),
                         ('open', 'no_successful_control', ['error', 'deferred']))
        code, reserve = case.poll(RESERVE)
        self.assertEqual(code, 0)
        self.assertEqual(reserve['request']['begin'], BASE)
        self.assertEqual((reserve['after']['failures'], reserve['after']['next_due']), (0, 0))
        self.assertEqual(case.classify(photo)[0]['status'], 'not_observed')

    def test_metadata_rejection_holds_cursor_at_the_control(self):
        case = self.scenario
        case.photo('', 120, FINAL)
        case.poll(0)
        case.poll(EARLY_POLLS[-1])
        code, failed = case.poll(FINAL)
        self.assertEqual((code, failed['status'], failed['counts']['rejected']), (1, 'error', 1))
        self.assertEqual(failed['before']['last_end'], failed['after']['last_end'])
        self.assertEqual(failed['after']['next_due'], BASE + FINAL + 60)
        self.assertEqual(case.classify(reference('F2', 120))[0]['status'], 'open')

    def test_invalid_photo_timestamps_prevent_negative_control_until_clean_poll(self):
        case = self.scenario
        case.photo('valid-photo', 480, FINAL)
        case.poll(0)
        case.poll(EARLY_POLLS[-1])
        code, mixed = case.poll(FINAL, extra_items=(
            dict(uid=UID, type=1, itemid='missing-timestamp'),
            dict(uid=UID, type=1, itemid='string-timestamp', et_utc=str(BASE + 360)),
            dict(uid=UID, type=1, itemid='millisecond-timestamp', et_utc=(BASE + 360) * 1000),
            dict(uid=UID, type=1, itemid='outside-window', et_utc=BASE - 1),
            dict(uid=UID, type=2, itemid='video-without-timestamp'),
            dict(uid='other-camera', type=1, itemid='other-camera-without-timestamp'),
        ))
        self.assertEqual((code, mixed['status'], mixed['counts']),
                         (1, 'error', dict(new=1, known=0, rejected=3, pending=1)))
        self.assertEqual(mixed['before']['last_end'], mixed['after']['last_end'])
        self.assertFalse(successful(mixed))
        refs = (reference('E4', 480), reference('E3', 360))
        self.assertEqual([row['status'] for row in case.classify(*refs)], ['observed', 'open'])

        case.events.clear()
        code, reserve = case.poll(RESERVE)
        self.assertEqual(code, 0)
        self.assertTrue(successful(reserve))
        self.assertEqual([row['status'] for row in case.classify(*refs)], ['observed', 'not_observed'])

    def test_mixed_response_preserves_positive_evidence_after_empty_reserve(self):
        case = self.scenario
        case.photo('valid-provider-id', 480, FINAL)
        case.photo('', 480, FINAL)
        case.poll(0)
        case.poll(EARLY_POLLS[-1])
        code, mixed = case.poll(FINAL)
        self.assertEqual((code, mixed['status'], mixed['counts']['rejected']), (1, 'error', 1))
        self.assertEqual(mixed['before']['last_end'], mixed['after']['last_end'])
        self.assertEqual(mixed['events'], [dict(event_id='Q1', et_utc=BASE + 480, sightings=1, queue_rows=1)])
        self.assertFalse(successful(mixed))
        evidenced, unresolved = case.classify(reference('E4', 480), reference('missing', 360))
        self.assertEqual((evidenced['status'], unresolved['status']), ('observed', 'open'))

        case.events.clear()
        self.assertTrue(successful(case.poll(RESERVE)[1]))
        evidenced, absent = case.classify(reference('E4', 480), reference('missing', 360))
        self.assertEqual((evidenced['status'], absent['status']), ('observed', 'not_observed'))
        self.assertEqual(evidenced['first_observed_utc'], utc(BASE + FINAL))

        # Older logs dropped committed observations whenever the poll failed.
        mixed['events'].clear()
        opened, = case.classify(reference('E4', 480))
        self.assertEqual((opened['status'], opened['reason']), ('open', 'incomplete_observation_evidence'))

    def test_successful_late_poll_without_full_tolerance_band_is_open(self):
        case = self.scenario
        case.poll(0)
        case.poll(1018)  # Two seconds before F3's deadline. Cursor advancement clips the lower tolerance bound.
        code, final = case.poll(FINAL)
        self.assertEqual(code, 0)
        self.assertEqual(final['request']['begin'], BASE + 118)
        self.assertEqual(case.classify(reference('F3', 120))[0]['reason'], 'window_not_covered')

    def test_successful_late_poll_with_reference_outside_window_is_open(self):
        case = self.scenario
        case.poll(0, evidence=False)
        case.poll(1080, evidence=False)  # An earlier invocation supplied no auditable poll evidence.
        code, final = case.poll(FINAL)
        self.assertEqual(code, 0)
        self.assertEqual(final['request']['begin'], BASE + 180)
        self.assertEqual(case.classify(reference('F4', 120))[0]['reason'], 'window_not_covered')

    def test_shared_control_respects_each_deadline(self):
        case = self.scenario
        case.poll(0)
        case.poll(1020)
        first, later = case.classify(reference('F5', 120), reference('F6', 480))
        self.assertEqual((first['status'], later['status'], later['reason']),
                         ('not_observed', 'open', 'no_control_after_deadline'))

    def test_request_before_deadline_remains_early_even_after_slow_reply(self):
        case = self.scenario
        case.poll(0)
        code, poll = case.poll(1018, response_delay=4)
        self.assertEqual(code, 0)
        self.assertEqual((poll['request']['requested_utc'], poll['finished_utc']), (BASE + 1018, BASE + 1022))
        self.assertEqual(case.classify(reference('F11', 120))[0]['reason'], 'no_control_after_deadline')

    def test_unconfirmed_photo_and_ambiguous_ids_remain_open(self):
        case = self.scenario
        case.photo('first-id', 120, 140)
        case.photo('second-id', 121, 140)
        case.photo('unconfirmed-id', 240, 260)
        case.photo('shared-id', 360, 380)
        case.poll(0)
        case.poll(FINAL)
        ambiguous, unconfirmed, shared_a, shared_b = case.classify(
            reference('F7', 120), reference('F8', 240, confirmed=False),
            reference('F9', 360), reference('F10', 363))
        self.assertEqual(ambiguous['reason'], 'ambiguous_match')
        self.assertEqual(len(ambiguous['event_ids']), 2)
        self.assertEqual(unconfirmed['reason'], 'unconfirmed_photo')
        self.assertEqual((shared_a['reason'], shared_b['reason']), ('ambiguous_match', 'ambiguous_match'))

    def test_budget_and_window_margins_for_four_independent_deadlines(self):
        captures = (120, 240, 360, 480)
        start_slack, tolerance = 10, 5
        latest_cursor_before_final = EARLY_POLLS[-1] + start_slack + 65 + 5
        self.assertLessEqual(max(start_slack, latest_cursor_before_final - cloud_intake.OVERLAP),
                             min(captures) - start_slack - tolerance)
        self.assertGreaterEqual(FINAL, max(captures) + start_slack + 900)
        self.assertGreaterEqual(RESERVE, FINAL + start_slack + 30 * 2**4)
        downstream = (2040, 2190, 2320, 2430, 2540, 2620)
        self.assertEqual(1 + len(EARLY_POLLS) + 2 + len(downstream), 14)
        self.assertLessEqual(14, 20)
        self.assertLessEqual(downstream[-1] + start_slack + 60 + 5, 45 * 60)
