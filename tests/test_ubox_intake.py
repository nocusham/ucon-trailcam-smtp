"""Offline UBox activity, mixed worker and in-memory KCP to real FFmpeg to stub SMTP."""
import hashlib
import io
import json
import shutil
import stat
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import replace
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from ucon_trailcam_smtp import cloud_api, route_state, trailcam_service, ubox_download as intake
from ucon_trailcam_smtp.camera import CameraError, Reason, Recording, Stage, ubox_relay
from ucon_trailcam_smtp.camera_smtp import load_profiles
from ucon_trailcam_smtp.cloud_image import validate_original
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.download_retry import RetryPolicy
from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.health_alerts import AlertSettings, due_notices
from ucon_trailcam_smtp.media_retention import cleanup, parse_retention
from ucon_trailcam_smtp.queue_download import batch_lock, store_download
from ucon_trailcam_smtp.safe_diagnostics import DownloadMigrationError, VideoDecodeError
from ucon_trailcam_smtp.service_download import delivery_hold
from .test_dl04_relay import Clock
from .test_dl04_sd import page
from .test_multi_provider import (
    BASE_NOW as T, DAY, MIXED_CONFIG, SHARED_UID, UBOX_ASSIGNED_ORIGIN, UBOX_KEY, UBOX_ROUTE,
    UCON_KEY, UCON_ORIGIN, _make_jpeg_bytes, _private_file,
)
from .test_ubox_relay import ClipRelay, FIRST, SECOND, chunk, offer, reply
from .test_video_jpeg import _base_frame, _encode_mp4, _fast_codec, _with_blob

CONFIG = MIXED_CONFIG.replace(UBOX_ROUTE, '[cameras.image_footer]\nenabled = true\n' + UBOX_ROUTE)


def device(active):
    return {'device_uid': SHARED_UID, 'device_pwd': 'synthetic-only',
            'dynamic_info': {'latest_active_utc': active, 'battery': 82, 'signal': 5}}


def video(stamp, length=10):
    return Recording(stamp, length, 4, 4, 1)


class ActivityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = self.root / 'queue.sqlite3'
        self.db = self.enterContext(closing(open_queue(self.queue)))
        init_intake(self.db, [UCON_KEY, UBOX_KEY], T)
        self.profile = load_profiles(_private_file(self.root / 'config.toml', CONFIG))[1]

    def test_only_valid_hints_baseline_and_monotonic_pending_survive_restart(self):
        db = self.db
        for stamp in (None, True, 0, '123', 4102444801):
            intake.sync_ubox_activity(db, UBOX_KEY, device(stamp), T)
        mismatch = device(T)
        mismatch['dynamic_info']['device_uid'] = 'another'
        intake.sync_ubox_activity(db, UBOX_KEY, mismatch, T)
        self.assertEqual(db.execute('SELECT baseline_active_utc,pending_active_utc FROM ubox_intake').fetchone(),
                         (None, None))
        for stamp in (T - 10, T - 10, T - 20, T + 5, T + 4):
            intake.sync_ubox_activity(db, UBOX_KEY, device(stamp), T + 10)
        init_intake(db, [UCON_KEY, UBOX_KEY], T + 20)
        self.assertEqual(db.execute('SELECT camera_uid FROM cloud_cursors').fetchall(), [(UCON_KEY,)])
        self.assertEqual(db.execute('SELECT camera_uid,start_utc,last_scan_utc,baseline_active_utc,'
                                    'pending_active_utc FROM ubox_intake').fetchall(),
                         [(UBOX_KEY, T, T, T - 10, T + 5)])

    def test_bounded_order_longest_ties_and_all_four_deduplication_sources(self):
        db = self.db
        records = [video(T+i) for i in reversed(range(9))]
        longest = video(T + 1, 21)
        records.extend([video(T - 1), video(T + 9, 0), video(T + 10, 65535), video(T + 100),
                        longest, replace(longest, src_event=1), replace(longest, src_event=True)])
        with db:
            for uid, ident, stamp in ((UBOX_KEY, 'other', T+2), (UBOX_KEY, f'ubox-sd-{T+3}', T+20),
                                      (UCON_KEY, f'ubox-sd-{T+1}', T+1)):
                db.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?)', (uid, ident, stamp, 'a', 'x', 1, 1, 1))
            db.execute("INSERT INTO events VALUES (?,?,?,'{}','pending','{}')", (UBOX_KEY, f'ubox-sd-{T+4}', T+4))
            db.execute("INSERT INTO delivery_marks VALUES (?,?, 'a@example.invalid',?,?)",
                       (UBOX_KEY, f'ubox-sd-{T+5}', T+5, T+8))
            db.execute('INSERT INTO media_cleanup VALUES (?,?,?,1)', (UBOX_KEY, f'ubox-sd-{T+6}', T+9))
        for rows in (records, reversed(records)):
            self.assertEqual(intake.select_unprocessed_clips(db, UBOX_KEY, rows, start_utc=T, now=T+15),
                             [video(T), longest, video(T+7), video(T+8)])
        self.assertFalse(intake.select_unprocessed_clips(db, UBOX_KEY, records, start_utc=T,
                                                        now=T+2*DAY, automatic_days=1))

    def test_legacy_reader_disallowed_on_active_ubox_only(self):
        before, after = CONFIG.rsplit('reader = "native"', 1)
        config = _private_file(self.root / 'legacy.toml', before + 'reader = "sdk"' + after)
        with self.assertRaises(DownloadMigrationError):
            load_profiles(config)
        self.assertEqual(load_profiles(config, offline=True)[1].reader, 'sdk')

    def test_exact_sd_identity_rejects_another_event_at_the_same_second(self):
        uid, ident = UBOX_KEY, f'ubox-sd-{T}'
        raw = json.dumps({'type': 4, 'source_kind': 'video_derived', 'video_derived': {}})
        with self.db:
            self.db.execute("INSERT INTO events VALUES (?,?,?,?,'pending','{}')", (uid, ident, T, raw))
            self.db.execute("INSERT INTO events VALUES (?, 'conflict',?,?,'pending','{}')", (uid, T, raw))
        self.assertEqual(delivery_hold(self.db, (uid, ident, T, raw, T)), 'ambiguous')

    def test_one_unblocked_destination_is_enough_for_a_due_camera(self):
        route, = self.profile.selected()
        other = replace(route, route_name='other', recipient='other@example.invalid')
        with self.db:
            self.db.execute('UPDATE ubox_intake SET pending_active_utc=?', (T+1,))
            route_state.create_event(self.db, UBOX_KEY, 'held', T, '{}', [(route.route_name, route.recipient)])
            route_state.change_state(self.db, UBOX_KEY, 'held', route.route_name, 'open', 'uncertain')
        self.assertFalse(intake.ubox_due(self.db, UBOX_KEY, T+2, routes=[route]))
        self.assertTrue(intake.ubox_due(self.db, UBOX_KEY, T+2, routes=[route, other]))
        self.assertFalse(intake.ubox_due(self.db, UBOX_KEY, T+2, routes=[]))

    def test_event_and_receipt_roll_back_together_after_local_failure(self):
        payload = _make_jpeg_bytes()

        def write(folder):
            output = folder / 'example.jpg'
            output.write_bytes(payload)
            return output

        with patch('ucon_trailcam_smtp.queue_download.refresh', side_effect=OSError), self.assertRaises(OSError):
            store_download(self.queue, UBOX_KEY, 'test', T, T, self.root / 'media', write, validate_original,
                           expected=(hashlib.sha256(payload).hexdigest(), len(payload), 64, 48),
                           new_event=('{}', [('example', 'owner@example.invalid')]))
        for table in ('events', 'event_routes', 'downloads', 'smtp_route_bindings'):
            self.assertEqual(self.db.execute(f'SELECT count(*) FROM {table}').fetchone(), (0,))
        self.assertEqual(self.db.execute('SELECT count(*) FROM download_attempts').fetchone(), (1,))


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required for video delivery')
class WorkerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / 'fixture.mp4'
            base = _base_frame((320, 180))
            frames = [base.copy() for _ in range(10)]
            frames[4] = _with_blob(base, (50, 50, 110, 110), (240, 210, 100))
            _encode_mp4(source, frames, fps=2, codec=_fast_codec())
            cls.payload = source.read_bytes()

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = _private_file(self.root / 'config.toml', CONFIG)
        self.queue = self.root / 'queue.sqlite3'
        self.media = self.root / 'media'
        self.media.mkdir(mode=0o700)
        self.now = T
        self.active = T - 60
        self.ticks = []
        self.clips = [T + 10]
        self.block_ucon = self.fail_refresh = False
        self.post = None
        self.sent = Mock()
        self.events = AsyncMock(return_value={'items': []})
        self.native = AsyncMock(return_value=0)
        self.refresh = AsyncMock(side_effect=self.list_devices)
        self.directory = AsyncMock(return_value=(FIRST, SECOND))
        self.clock = Clock()
        self.sessions = []
        self.temp_paths = []
        self.render_error = False
        self.enterContext(patch('time.time', side_effect=lambda: self.now))
        self.enterContext(patch('time.time_ns', side_effect=lambda: self.now * 10**9))
        self.enterContext(patch('asyncio.sleep', side_effect=self.advance))
        self.enterContext(patch('httpx.AsyncClient'))
        self.enterContext(patch('ucon_trailcam_smtp.ucon_auth.read_credentials',
                                side_effect=lambda interactive, provider: (provider, 'synthetic')))
        self.enterContext(patch('ucon_trailcam_smtp.camera_smtp.read_secret_values',
                                return_value={'SMTP_PASSWORD': 'synthetic', 'ALERT_SMTP_PASSWORD': 'synthetic'}))
        self.enterContext(patch.object(cloud_api, 'open_session', side_effect=self.open_session))
        self.enterContext(patch.object(cloud_api, 'list_devices', self.refresh))
        self.enterContext(patch.object(cloud_api, 'list_cloud_events', self.events))
        self.enterContext(patch('ucon_trailcam_smtp.native_download.download_pending', self.native))
        self.enterContext(patch('ucon_trailcam_smtp.mail_message.send_message', self.sent))
        self.enterContext(patch.object(intake.p4p_relay, 'discover_relay_endpoints', self.directory))
        self.enterContext(patch.object(ubox_relay, 'socket', side_effect=self.link))
        self.enterContext(patch.object(ubox_relay, 'monotonic', self.clock))
        self.enterContext(patch.object(IPv4Address, 'is_global', True))
        self.encode = intake.render_clip_scene
        self.enterContext(patch.object(intake, 'render_clip_scene', side_effect=self.render))

    async def open_session(self, client, account, password, *, provider):
        if provider == 'ucon' and self.block_ucon:
            raise cloud_api.ApiError('blocked', stage='login', api_code=20005)
        origin = UBOX_ASSIGNED_ORIGIN if provider == 'ubox' else UCON_ORIGIN
        return cloud_api.ProviderSession(provider, {'scope': provider}, origin), [device(self.active)]

    async def list_devices(self, client, headers, *, provider, origin):
        if self.fail_refresh:
            raise cloud_api.ApiError('unavailable', stage='device discovery')
        if provider == 'ubox':
            self.assertEqual((headers, origin), ({'scope': 'ubox'}, UBOX_ASSIGNED_ORIGIN))
        return [device(self.post if self.post is not None else self.active)]

    async def advance(self, seconds):
        self.now, self.active = self.ticks.pop(0)

    def link(self, *args):
        link = ClipRelay(self.clock)
        link.pages = [page(len(self.clips), *(video(t).key for t in self.clips))]
        link.offer = offer(self.payload)
        saved = self.rows("SELECT sd_time FROM downloads WHERE camera_uid LIKE 'ubox:%'")
        stamp = min((stamp for stamp in self.clips if (stamp,) not in saved), default=T)
        link.blocks = [reply(263, chunk(i, self.payload[i:i+1200], stamp=stamp))
                       for i in range(0, len(self.payload), 1200)]
        self.sessions.append(link)
        return link

    def render(self, path, *, config, scrub_tokens):
        self.assertEqual(self.sessions[-1].closed, 1)
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
        self.assertEqual(scrub_tokens, (SHARED_UID, UBOX_KEY, 'ubox_shared'))
        self.temp_paths.append(path)
        if self.render_error:
            raise VideoDecodeError('private detail')
        return self.encode(path, config=config, scrub_tokens=scrub_tokens)

    def worker(self, *cycles, expected=0, send=True):
        self.now, self.active = cycles[0]
        self.ticks = list(cycles[1:])
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            rc = trailcam_service.main([
                '--config', str(self.config), '--queue-db', str(self.queue), '--output-dir', str(self.media),
                '--download', '--cycles', str(len(cycles)), *(['--send'] if send else [])])
        self.assertEqual(rc, expected, output.getvalue())
        self.assertFalse(self.ticks)
        for token in (SHARED_UID, 'private detail', 'synthetic-only', FIRST[0], SECOND[0]):
            self.assertNotIn(token, output.getvalue())
        self.assertTrue(all(not p.parent.exists() for p in self.temp_paths))
        return output.getvalue()

    def rows(self, query):
        with closing(open_queue(self.queue)) as db:
            return db.execute(query).fetchall()

    def test_idle_restart_motion_post_refresh_echo_and_later_motion(self):
        self.worker((T, T-60), (T+10, T-60), (T+20, T-60))
        self.assertEqual(self.refresh.await_count, 2)
        self.worker((T+30, T-60))
        self.directory.assert_not_awaited()
        self.assertEqual(self.sessions, [])
        self.worker((T+40, T-60), (T+50, T+10))
        self.assertEqual((len(self.sessions), len(self.temp_paths), self.sent.call_count), (1, 1, 1))
        self.assertEqual(self.refresh.await_count, 4)
        self.assertEqual(self.rows('SELECT baseline_active_utc,pending_active_utc,last_session_utc FROM ubox_intake'),
                         [(T+50, None, T+50)])
        msg = self.sent.call_args.args[0]
        self.assertEqual(msg['X-Ucon-Source-Kind'], 'video-derived')
        self.assertIn('BAT 82% | SIG 5', msg.get_body().get_content())
        self.assertEqual([a.get_content_type() for a in msg.iter_attachments()], ['image/jpeg'])
        (key, ident, state, raw), = self.rows('SELECT camera_uid,itemid,state,metadata_json FROM events')
        self.assertEqual((key, ident, state), (UBOX_KEY, f'ubox-sd-{T+10}', 'sent'))
        meta = json.loads(raw)
        self.assertEqual((meta['type'], meta['battery'], meta['source_kind']), (4, 82, 'video_derived'))
        self.assertNotIn('clip_path', meta['video_derived'])
        self.assertNotIn(SHARED_UID, raw)
        self.assertNotIn('example.mp4', raw)
        self.worker((T+80, T+80), (T+90, T+80))
        self.assertEqual(self.directory.await_count, 1)
        self.assertEqual(self.sent.call_count, 1)
        self.clips.append(T+81)
        self.worker((T+100, T+81))
        self.assertEqual(self.sent.call_count, 2)
        self.assertEqual(self.rows('SELECT sd_time FROM downloads ORDER BY sd_time'), [(T+10,), (T+81,)])
        self.worker((T+130, T+81))
        self.assertEqual((len(self.sessions), self.sent.call_count), (2, 2))
        self.assertEqual(self.rows("SELECT observed_utc FROM camera_telemetry_history WHERE camera_uid LIKE 'ubox:%'"),
                         [(T,)])

    def test_burst_drains_by_epoch_and_only_refreshes_after_last_clip(self):
        self.clips = [T+11, T+10]
        self.worker((T, T-60), (T+30, T+20), (T+59, T+20))
        self.assertEqual(self.rows('SELECT more_clips,next_due,last_scan_utc FROM ubox_intake'), [(1, T+60, T+10)])
        self.assertEqual(self.rows('SELECT sd_time FROM downloads'), [(T+10,)])
        self.assertEqual(self.refresh.await_count, 2)
        self.worker((T+60, T+20))
        self.assertEqual(self.rows('SELECT more_clips,next_due,last_scan_utc,pending_active_utc FROM ubox_intake'),
                         [(0, 0, T+11, None)])
        self.assertEqual((len(self.sessions), self.sent.call_count, self.refresh.await_count), (2, 2, 3))

    def test_no_new_clips_and_failed_optional_refresh_do_not_loop(self):
        self.clips = []
        self.worker((T, T-60))
        self.fail_refresh = True
        self.worker((T+60, T+30))
        self.worker((T+120, T+60))
        self.assertEqual(len(self.sessions), 1)
        self.assertEqual(self.rows('SELECT last_scan_utc,baseline_active_utc FROM ubox_intake'), [(T+58, T+60)])
        self.sent.assert_not_called()

    def test_ucon_block_and_failed_post_refresh_leave_ubox_delivery_intact(self):
        self.block_ucon = True
        self.worker((T, T-60), expected=1)
        self.fail_refresh = True
        self.worker((T+60, T+10), expected=1)
        self.assertEqual(self.rows('SELECT state FROM events'), [('sent',)])
        self.assertEqual(self.rows('SELECT failures,pending_active_utc FROM ubox_intake'), [(0, None)])
        self.native.assert_not_awaited()
        self.sent.assert_called_once()

    def test_telemetry_waits_900_seconds_even_across_restarts(self):
        self.worker((T, T), (T+60, T), (T+120, T))
        self.worker((T+899, T))
        history = 'SELECT camera_uid,observed_utc FROM camera_telemetry_history ORDER BY camera_uid,observed_utc'
        self.assertEqual(self.rows(history), [(UBOX_KEY, T), (UCON_KEY, T)])
        self.assertEqual(self.rows('SELECT camera_uid,observed_utc FROM camera_telemetry ORDER BY camera_uid'),
                         [(UBOX_KEY, T+899), (UCON_KEY, T+899)])
        self.worker((T+900, T))
        self.assertEqual(self.rows(history), [(UBOX_KEY, T), (UBOX_KEY, T+900),
                                              (UCON_KEY, T), (UCON_KEY, T+900)])
        self.directory.assert_not_awaited()

    def test_timeout_backoff_alert_and_recovery(self):
        self.directory.side_effect = CameraError(Stage.OPEN, Reason.TIMEOUT)
        self.worker((T, T), (T+60, T+10), expected=1)
        self.assertEqual(self.rows('SELECT failures,pending_active_utc,reason,next_due FROM ubox_intake'),
                         [(1, T+10, 'relay_timeout', T+60+RetryPolicy().delay(1))])
        self.worker((T+90, T+10))
        self.directory.assert_awaited_once()
        self.assertFalse(self.rows("SELECT scope FROM health_incidents WHERE category='camera'"))
        self.worker((T+60+DAY, T+10), expected=1)
        with closing(open_queue(self.queue)) as db:
            notices = due_notices(db, AlertSettings(enabled=True), T+60+DAY, {UBOX_KEY: 'example'})
            self.assertEqual([(n.category, n.scope) for n in notices], [('camera', UBOX_KEY)])
        self.directory.side_effect = None
        self.worker((T+60+DAY+RetryPolicy().delay(2), T+10))
        self.assertFalse(self.rows("SELECT scope FROM health_incidents WHERE category='camera'"))
        self.assertEqual(self.rows('SELECT failures,pending_active_utc,reason,next_due FROM ubox_intake'),
                         [(0, None, None, 0)])
        self.sent.assert_called_once()

    def test_decode_failure_preserves_work_and_does_not_block_ucon_or_smtp(self):
        self.worker((T, T))
        self.render_error = True
        self.events.return_value = {'items': [
            {'uid': SHARED_UID, 'type': 1, 'itemid': 'photo', 'et_utc': T+15}]}
        jpeg = _make_jpeg_bytes()
        with closing(open_queue(self.queue)) as db, db:
            route_state.create_event(db, UCON_KEY, 'already', T+5, json.dumps({'type': 1, 'itemid': 'already',
                                     'et_utc': T+5}), [('ucon_archive', 'ucon-archive@example.invalid')])

        def write(folder):
            dest = folder / 'example.jpg'
            dest.write_bytes(jpeg)
            return dest

        store_download(self.queue, UCON_KEY, 'already', T+5, T+5, self.media, write, validate_original,
                       expected=(hashlib.sha256(jpeg).hexdigest(), len(jpeg), 64, 48))
        self.worker((T+60, T+10), expected=1)
        self.native.assert_awaited_once()
        self.sent.assert_called_once()
        self.assertEqual(self.rows("SELECT state FROM events WHERE itemid='already'"), [('sent',)])
        self.assertEqual(self.rows('SELECT failures,pending_active_utc,reason FROM ubox_intake'),
                         [(1, T+10, 'video_decode')])
        self.assertFalse(self.rows("SELECT state FROM events WHERE camera_uid LIKE 'ubox:%'"))
        self.assertEqual(len(self.temp_paths), 1)
        self.render_error = False
        self.worker((T+60+RetryPolicy().delay(1), T+10))
        self.assertEqual(self.sent.call_count, 2)
        self.assertEqual(self.rows("SELECT state FROM events WHERE camera_uid LIKE 'ubox:%'"), [('sent',)])

    def test_uncertain_route_blocks_wakes_resolve_and_retention_use_the_jpeg(self):
        self.sent.side_effect = TimeoutError()
        self.worker((T, T), (T+60, T+10), expected=1)
        self.assertEqual(self.rows('SELECT state FROM events'), [('uncertain',)])
        self.worker((T+95, T+95), expected=1)
        self.assertEqual(self.rows('SELECT pending_active_utc FROM ubox_intake'), [(T+95,)])
        self.assertEqual(len(self.sessions), 1)
        self.sent.assert_called_once()
        (mid,), = self.rows('SELECT message_id FROM deliveries')
        with redirect_stdout(io.StringIO()), patch('sys.stdin.isatty', return_value=True), \
                patch('builtins.input', side_effect=[f'accepted {mid}', 'fixture-confirmed']):
            self.assertEqual(trailcam_service.main([
                'resolve', '--config', str(self.config), '--queue-db', str(self.queue), '--camera', 'ubox_shared',
                '--message-id', mid, '--decision', 'accepted', '--kind', 'automatic']), 0)
        self.assertEqual(self.rows('SELECT state FROM events'), [('sent',)])
        (path,), = self.rows('SELECT path FROM downloads')
        with batch_lock(self.queue), closing(open_queue(self.queue)) as db:
            for age, expected in ((DAY-1, 0), (DAY, 1)):
                removed, _, errors = cleanup(db, self.media, parse_retention({'sent_image_hours': 24}),
                                             self.now + age, apply=True, emit=lambda _: None)
                self.assertEqual((removed, errors), (expected, 0))
                self.assertEqual(Path(path).exists(), not expected)
        self.assertFalse(list(self.media.rglob('*.mp4')))
        self.sent.side_effect = None
        self.worker((T+120+DAY, T+95))
        self.sent.assert_called_once()
        self.assertEqual(len(self.temp_paths), 1)

    def test_post_session_hint_advances_baseline_even_when_clock_is_ahead(self):
        self.worker((T, T))
        self.post = T+102
        self.worker((T+60, T+10))
        self.assertEqual(self.rows('SELECT baseline_active_utc,pending_active_utc FROM ubox_intake'), [(T+102, None)])
        self.worker((T+120, T+102))
        self.directory.assert_awaited_once()

    def test_failure_during_burst_preserves_drain_and_avoids_early_wake(self):
        self.clips = [T+10, T+20]
        self.worker((T, T), (T+60, T+10))
        self.render_error = True
        self.worker((T+90, T+10), expected=1)
        self.assertEqual(self.rows('SELECT more_clips,last_scan_utc,pending_active_utc FROM ubox_intake'),
                         [(1, T+10, T+10)])
        self.worker((T+120, T+120))
        self.assertEqual(len(self.sessions), 2)
        self.render_error = False
        self.worker((T+90+RetryPolicy().delay(1), T+120))
        self.assertEqual(self.rows('SELECT more_clips,failures,last_scan_utc FROM ubox_intake'), [(0, 0, T+20)])
        self.assertEqual(self.sent.call_count, 2)
