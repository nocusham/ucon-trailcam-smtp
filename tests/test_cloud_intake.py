import sqlite3
import tempfile
import unittest
from tests.route_fixtures import initialize, ingest, seed
from ucon_trailcam_smtp.event_queue import open_queue
from pathlib import Path

from ucon_trailcam_smtp.cloud_intake import Intake, init_intake, login_blocked, resume_login, window
from ucon_trailcam_smtp.health_alerts import AlertSettings, due_notices


class ApiError(Exception):
    def __init__(self, message, *, stage=None, api_code=None, http_status=None, diagnostic_kind=None):
        super().__init__(message)
        self.stage, self.api_code, self.http_status = stage, api_code, http_status
        self.diagnostic_kind = diagnostic_kind


class IntakeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'intake.db'
        self.db = open_queue(self.path)
        self.addCleanup(lambda: self.db.close())
        init_intake(self.db, ['ucon:a'], 1000)
        self.logins = 0
        self.calls = []
        self.login_error = None
        self.api_error = None
        self.items = []
        self.worker = self.make_worker()

    def make_worker(self):
        async def discover():
            self.logins += 1
            if self.login_error:
                raise self.login_error
            return {}, [{'device_uid': 'a'}]

        async def query(headers, uid, begin, end):
            self.calls.append((uid, begin, end))
            if self.api_error:
                raise self.api_error
            return {'items': self.items}

        def store(uid, items):
            return ingest(self.path, uid, items)

        return Intake(self.db, ['ucon:a'], discover=discover, query=query, store=store, api_error=ApiError, emit=lambda _: None)

    def restart(self):
        self.db.close()
        self.db = sqlite3.connect(self.path)
        init_intake(self.db, ['ucon:a'], 9999)
        self.worker = self.make_worker()

    async def test_fresh_baseline_and_photo_filter(self):
        self.items = [{'uid': uid, 'et_utc': t, 'itemid': ident, 'type': kind} for uid, t, ident, kind in
                      [('a', 999, 'old', 1), ('a', 1001, 'photo', 1), ('a', 1001, 'video', 2),
                       ('b', 1001, 'other', 1), ('a', 1100, 'future', 1)]]
        self.assertEqual(await self.worker.cycle(1060), 'ok')
        self.assertEqual(self.db.execute('SELECT itemid FROM events').fetchall(), [('photo',)])
        self.assertEqual(self.calls, [('a', 1000, 1060)])

    async def test_no_zero_width_api_window(self):
        self.assertEqual(await self.worker.cycle(1000), 'ok')
        self.assertEqual(self.calls, [])
        self.assertEqual(await self.worker.cycle(1060), 'ok')
        self.assertEqual(self.calls, [('a', 1000, 1060)])

    async def test_missing_camera_keeps_healthy_cursor_and_recovers_on_refresh(self):
        init_intake(self.db, ['ucon:b'], 1000)
        self.worker.uids = ('ucon:b', 'ucon:a')
        async def refresh(_):
            return [{'device_uid':'a'}, {'device_uid':'b'}]
        self.worker.refresh_devices = refresh
        self.assertEqual(await self.worker.cycle(1060), 'partial')
        self.assertEqual(self.worker.ready_uids, {'ucon:a'})
        self.assertEqual(self.calls, [('a', 1000, 1060)])
        self.assertEqual(dict(self.db.execute('SELECT camera_uid,last_end FROM cloud_cursors')),
                         {'ucon:a':1060,'ucon:b':1000})
        self.assertEqual(await self.worker.cycle(1960), 'ok')
        self.assertEqual(self.worker.ready_uids, {'ucon:a','ucon:b'})

    async def test_per_camera_api_failure_and_account_authentication_failure(self):
        init_intake(self.db, ['ucon:b'], 1000)
        self.worker.uids = ('ucon:a', 'ucon:b')
        self.worker.session = ({}, [{'device_uid':'a'}, {'device_uid':'b'}])
        query = self.worker.query
        status = 503
        async def selective(headers, uid, begin, end):
            if uid == 'b':
                raise ApiError('fixture', stage='cloud event list', http_status=status)
            return await query(headers, uid, begin, end)
        self.worker.query = selective
        self.assertEqual(await self.worker.cycle(1060), 'partial')
        self.assertEqual(self.worker.ready_uids, {'ucon:a'})
        status = 401
        self.assertEqual(await self.worker.cycle(1120), 'error')
        self.assertFalse(self.worker.ready_uids)
        self.assertIsNone(self.worker.session)

    async def test_restart_overlap_and_bounded_catchup(self):
        await self.worker.cycle(1600)
        self.restart()
        await self.worker.cycle(10000)
        self.assertEqual(self.calls[-1], ('a', 1000, 5200))
        await self.worker.cycle(10060)
        self.assertEqual(self.calls[-1], ('a', 4300, 8800))
        self.assertEqual(self.logins, 2)

    async def test_recent_recheck_recovers_late_items_and_deduplicates_after_restart(self):
        for now in range(1060, 1420, 60):
            self.assertEqual(await self.worker.cycle(now), 'ok')
        self.items = [{'uid':'a','et_utc':1001,'itemid':'late','type':1}]
        self.assertEqual(await self.worker.cycle(1420), 'ok')
        self.assertEqual(self.db.execute('SELECT itemid FROM events').fetchall(), [('late',)])
        self.restart()
        self.assertEqual(await self.worker.cycle(1480), 'ok')
        self.assertEqual(self.db.execute('SELECT itemid FROM events').fetchall(), [('late',)])

    async def test_expired_backlog_skipped_without_advancing_failed_cursor(self):
        now = 1000 + 100 * 86400
        cutoff = now - 90 * 86400
        self.api_error = ApiError('failure', stage='cloud event list', http_status=503)
        self.assertEqual(await self.worker.cycle(now), 'error')
        self.assertEqual(self.calls[-1], ('a', cutoff, cutoff + 3600))
        self.assertEqual(self.db.execute('SELECT last_end FROM cloud_cursors').fetchone(), (1000,))
        self.api_error = None
        self.assertEqual(await self.worker.cycle(now + 120), 'ok')
        self.assertEqual(self.calls[-1], ('a', cutoff + 120, cutoff + 3720))
        self.assertEqual(self.db.execute('SELECT last_end FROM cloud_cursors').fetchone(), (cutoff + 3720,))

    async def test_configured_age_and_no_expired_overlap(self):
        self.worker.automatic_days = 1
        now = 1000 + 2 * 86400
        cutoff = now - 86400
        with self.db:
            self.db.execute('UPDATE cloud_cursors SET last_end=?', (cutoff + 10,))
        await self.worker.cycle(now)
        self.assertEqual(self.calls[-1], ('a', cutoff, cutoff + 3610))

    async def test_api_failure_preserves_cursor_and_cooldown(self):
        await self.worker.cycle(1060)
        self.api_error = ApiError('failure', stage='cloud event list', http_status=503)
        self.assertEqual(await self.worker.cycle(1120), 'error')
        self.restart()
        self.api_error = None
        self.assertEqual(await self.worker.cycle(1239), 'deferred')
        self.assertEqual(await self.worker.cycle(1240), 'ok')
        self.assertEqual(self.calls[-1], ('a', 1000, 1240))

    async def test_safe_failure_and_recovery_diagnostics(self):
        lines = []
        self.worker.emit = lines.append
        await self.worker.cycle(1060)
        self.api_error = ApiError('private token', stage='cloud event list', http_status=503)
        self.assertEqual(await self.worker.cycle(1120), 'error')
        self.assertIn('stage=cloud_event_list category=http_status http_status=503 failures=1 retry_in=120s', lines[-1])
        self.assertNotIn('private', lines[-1])
        self.assertEqual(await self.worker.cycle(1180), 'deferred')
        self.api_error = None
        self.assertEqual(await self.worker.cycle(1240), 'ok')
        self.assertIn('Cloud recovered; provider=ucon previous_failures=1', lines[-1])
        self.assertEqual(self.db.execute('SELECT failures,next_due FROM cloud_runtime').fetchone(), (0, 0))

    async def test_blocked_diagnostics_do_not_suggest_automatic_retry(self):
        lines = []
        self.worker.emit = lines.append
        self.login_error = ApiError('secret password', stage='login', api_code=20005)
        self.assertEqual(await self.worker.cycle(1000), 'blocked')
        self.assertIn('stage=login category=api_code api_code=20005', lines[-1])
        self.assertIn('manual_resume_required', lines[-1])
        self.assertNotIn('retry_in=', lines[-1])
        self.assertNotIn('secret', lines[-1])

    async def test_wrong_password_block_persists_and_alarm_matures(self):
        self.login_error = ApiError('rejected', stage='login', api_code=20005)
        self.assertEqual(await self.worker.cycle(1000), 'blocked')
        self.restart()
        self.assertEqual(await self.worker.cycle(1900), 'blocked')
        self.assertEqual(self.logins, 1)
        self.assertEqual(len(due_notices(self.db, AlertSettings(enabled=True), 1900, {})), 1)
        self.assertTrue(login_blocked(self.db, 'ucon'))
        resume_login(self.db, 'ucon')
        self.login_error = None
        self.assertEqual(await self.worker.cycle(1901), 'ok')
        self.assertFalse(login_blocked(self.db, 'ucon'))
        self.assertEqual(self.logins, 2)
        self.assertEqual(due_notices(self.db, AlertSettings(enabled=True), 1901, {}), [])

    async def test_session_reused_then_expired(self):
        await self.worker.cycle(1000)
        await self.worker.cycle(1060)
        self.assertEqual(self.logins, 1)
        self.api_error = ApiError('expired', stage='cloud event list', http_status=401)
        await self.worker.cycle(1120)
        self.api_error = None
        await self.worker.cycle(1240)
        self.assertEqual(self.logins, 2)

    async def test_api_10004_and_http_401_hold_cursor_with_different_session_outcomes(self):
        self.assertEqual(await self.worker.cycle(1060), 'ok')
        session = self.worker.session
        self.assertIsNotNone(session)
        self.api_error = ApiError('provider', stage='cloud event list', api_code=10004)
        self.assertEqual(await self.worker.cycle(1120), 'error')
        self.assertIs(self.worker.session, session)
        self.assertEqual(self.db.execute('SELECT last_end FROM cloud_cursors').fetchone(), (1060,))
        self.api_error = ApiError('expired', stage='cloud event list', http_status=401)
        self.assertEqual(await self.worker.cycle(1240), 'error')
        self.assertIsNone(self.worker.session)
        self.assertEqual(self.logins, 1)
        self.assertEqual(self.db.execute('SELECT last_end FROM cloud_cursors').fetchone(), (1060,))

    async def test_code_20005_outside_login_does_not_block(self):
        self.api_error = ApiError('error', stage='cloud event list', api_code=20005)
        self.assertEqual(await self.worker.cycle(1001), 'error')
        self.assertFalse(login_blocked(self.db, 'ucon'))

    def test_existing_historical_queue_refused(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        with db:
            initialize(db)
            seed(db, 'ucon:a', 'history', 123)
        with self.assertRaisesRegex(ValueError, 'historical'):
            init_intake(db, ['ucon:a'], 1000)

    def test_clock_rollback_rejected(self):
        with self.assertRaisesRegex(ValueError, 'Clock moved'):
            window(self.db, 'ucon:a', 999)

    async def test_refresh_only_every_15_minutes_and_no_stale_callback(self):
        snapshots = []
        refreshes = []

        async def refresh(headers):
            refreshes.append(headers)
            return [{'device_uid': 'a'}]

        self.worker.refresh_devices = refresh
        self.worker.on_devices = lambda devices, now, covered: snapshots.append((now, covered))
        await self.worker.cycle(1000)
        await self.worker.cycle(1060)
        self.assertEqual(snapshots, [(1000, set())])
        self.api_error = ApiError('failed', stage='cloud event list', http_status=503)
        await self.worker.cycle(1900)
        self.assertEqual(snapshots, [(1000, set())])
        self.api_error = None
        await self.worker.cycle(2020)
        self.assertEqual(snapshots, [(1000, set()), (2020, {'ucon:a'})])
        self.assertEqual(len(refreshes), 2)
        self.assertEqual(self.logins, 1)


    async def test_history_only_fresh_responses_even_if_event_list_fails(self):
        async def refresh(headers):
            return [{'device_uid': 'a', 'dynamic_info': {'battery': 90}}]

        self.worker.refresh_devices = refresh
        await self.worker.cycle(1000)
        await self.worker.cycle(1060)
        self.api_error = ApiError('failed', stage='cloud event list', http_status=503)
        self.assertEqual(await self.worker.cycle(1900), 'error')
        self.assertEqual(await self.worker.cycle(1960), 'deferred')
        self.api_error = None
        self.assertEqual(await self.worker.cycle(2020), 'ok')
        history = 'SELECT observed_utc,battery FROM camera_telemetry_history ORDER BY observed_utc'
        self.assertEqual(self.db.execute(history).fetchall(), [(1000, None), (1900, 90)])
        # Ucon next refreshes 900 seconds after the successful retry.
        self.assertEqual(await self.worker.cycle(2920), 'ok')
        self.assertEqual(self.db.execute(history).fetchall(), [(1000, None), (1900, 90), (2920, 90)])
