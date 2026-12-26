"""DL04 service integration with real KCP peers in memory, isolated SQLite and simulated mail."""
import hashlib
import json
import logging
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from io import StringIO
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from ucon_trailcam_smtp import automatic_receipts, history_receipts, trailcam_service
from ucon_trailcam_smtp.camera import CameraError, dl04_relay
from ucon_trailcam_smtp.camera.dl04_original import motion_second
from ucon_trailcam_smtp.camera_smtp import load_profiles
from ucon_trailcam_smtp.cloud_api import ApiError
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.event_queue import ingest_events, open_queue
from ucon_trailcam_smtp.media_retention import cleanup, parse_retention
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.smtp_transport import SafeSMTPFailure

from .test_dl04_original import (
    ADDRESS,
    HD,
    NAME,
    PASSWORD,
    RECORD,
    ROW,
    STAMP,
    UID,
    Clock,
    OriginalRelay,
    data_frames,
    jpeg,
    metadata,
    response,
)
from .test_dl04_sd import T, page, split_list

PKG = 'ucon_trailcam_smtp.'
KEY = f'ucon:{UID}'
SECOND = jpeg((500, 300), 'red')
CONFIG = f'''timezone = "Asia/Tokyo"
[[cameras]]
name = "fixture"
provider = "ucon"
uid = "{UID}"
[[cameras.smtp_routes]]
name = "primary"
host = "example.invalid"
from = "a@example.invalid"
to = "b@example.invalid"
'''


def item(key, stamp):
    return {'uid': UID, 'type': 1, 'itemid': key, 'et_utc': stamp}


class SelectionTests(unittest.TestCase):
    def test_explicit_per_camera_selection_and_disabled_legacy_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.toml'
            second = CONFIG[CONFIG.index('[[cameras]]'):].replace('fixture', 'other')
            active = second + '[cameras.download]\nreader="native"\ncamera_timezone="UTC"\n'
            for legacy in ('', 'reader="sdk"', 'camera_timezone="UTC"', 'reader="sdk"\ncamera_timezone="UTC"'):
                old = CONFIG + '[cameras.download]\n' + legacy + '\n'
                path.write_text(old + active)
                with self.subTest(legacy=legacy), self.assertRaisesRegex(ValueError, 'camera_timezone'):
                    load_profiles(path)
                self.assertEqual(len(load_profiles(path, offline=True)), 2)
                path.write_text(old.replace('[[cameras.smtp_routes]]', 'enabled=false\n[[cameras.smtp_routes]]') + active)
                a, b = load_profiles(path)
                self.assertFalse(a.enabled)
                self.assertEqual((b.reader, b.camera_timezone, b.timezone), ('native', 'UTC', 'Asia/Tokyo'))
            for invalid in ('reader="native"', 'reader="auto"', 'reader=true', 'reader=" sdk"',
                            'reader="native"\ncamera_timezone="Invalid/Zone"', 'camera_timezone=1',
                            'reader="native"\ncamera_timezone=true', 'reader="native"\ncamera_timezone=""',
                            'reader="native"\ncamera_timezone="UTC"\nrelay="invalid"'):
                path.write_text(CONFIG + '[cameras.download]\n' + invalid)
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    load_profiles(path)

    def test_both_folds_refused_and_spring_transition_unambiguous(self):
        from dataclasses import replace
        zone = ZoneInfo('Europe/Berlin')
        for hour in (0, 1):
            t = int(datetime(2026, 10, 25, hour, 15, tzinfo=UTC).timestamp())
            with self.assertRaises(CameraError):
                motion_second(replace(RECORD, start_time=t), zone)
        t = int(datetime(2026, 3, 29, 1, 15, tzinfo=UTC).timestamp())
        self.assertEqual(motion_second(replace(RECORD, start_time=t), zone), '20260329_031500')

    def test_card_identity_cannot_be_overridden_by_service_zone(self):
        with self.assertRaises(CameraError):
            dl04_relay.DL04Reader(UID, PASSWORD, relay=ADDRESS, expected_original=NAME,
                                  camera_zone=ZoneInfo('UTC'))


class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = self.home / 'queue.sqlite3'
        self.config = self.home / 'config.toml'
        self.media = self.home / 'media'
        self.exports = self.home / 'exports'
        self.now = T + 360
        self.clock = Clock()
        self.configure()
        with closing(open_queue(self.queue)) as db:
            init_intake(db, [KEY], T - 60)
        self.devices = [{'device_uid': 'other'}, {'device_uid': UID, 'device_pwd': PASSWORD}]
        self.items = [item('first', STAMP)]
        self.calls = []
        self.peers = []
        self.sent = []
        self.result = None
        self.failure = None
        self.enterContext(patch('time.time', side_effect=lambda: self.now))
        self.enterContext(patch('time.time_ns', side_effect=lambda: self.now * 10**9))
        self.enterContext(patch.object(dl04_relay, 'monotonic', self.clock))
        self.enterContext(patch.object(IPv4Address, 'is_global', True))
        self.enterContext(patch.object(dl04_relay, 'socket', side_effect=lambda *_: self.peers.pop(0)))
        self.lookup = self.enterContext(patch(PKG + 'native_download.discover_relays', return_value=(ADDRESS,)))
        self.enterContext(patch(PKG + 'ucon_auth.read_credentials', return_value=('fixture', 'private')))
        self.enterContext(patch(PKG + 'local_credentials.read_secret_values', return_value={}))
        self.enterContext(patch(PKG + 'camera_smtp.read_secret_values', return_value={}))
        self.enterContext(patch('httpx.AsyncClient'))
        self.enterContext(patch(PKG + 'cloud_api.post_json', side_effect=self.cloud))
        self.enterContext(patch(PKG + 'mail_message.send_message', side_effect=self.submit))
        self.addCleanup(logging.disable, logging.root.manager.disable)

    def configure(self, reader='native', *, mode='single', zone='UTC'):
        self.config.write_text(CONFIG + f'mode="{mode}"\n[cameras.download]\nreader="{reader}"\n'
                               f'camera_timezone="{zone}"\n')

    def peer(self, stamp=STAMP, data=HD, ms='342'):
        peer = OriginalRelay(self.clock)
        peer.pages = [page(1, (stamp, 65535, 4, 1))]
        name = datetime.fromtimestamp(stamp, UTC).strftime('%Y%m%d_%H%M%S')
        peer.meta = [response(261, metadata(data, f'{name}_{ms}_65535_PH.jpg'))]
        peer.files = data_frames(data, stamp=stamp)
        self.peers.append(peer)
        return peer

    async def cloud(self, client, path, headers, body, stage):
        self.calls.append(stage)
        if self.failure:
            raise self.failure
        if stage == 'login':
            return {'Token': 'private'}
        if stage == 'device discovery':
            return {'infos': self.devices}
        return {'items': [x for x in self.items if body['begin'] <= x['et_utc'] < body['end']]}

    def sql(self, query):
        with closing(sqlite3.connect(self.queue)) as db:
            return db.execute(query).fetchall()

    def submit(self, message, *_):
        # A separate connection must already see the whole uncertain message.
        table = 'historical_deliveries' if self.historical else 'deliveries'
        rows = self.sql(f'SELECT message_id,accepted_utc FROM {table} WHERE accepted_utc IS NULL')
        files = [part.get_payload(decode=True) for part in message.iter_attachments()]
        self.sent.append((str(message['Message-ID']), files, rows))
        if self.result:
            raise self.result

    def invoke(self, *extra, history=False, expect=0):
        self.historical = history
        args = ['--config', str(self.config), '--queue-db', str(self.queue), '--download']
        if history:
            args = ['history', *args, '--camera', 'fixture', '--from', '2026-01-01', '--to', '2026-01-01',
                    '--tz', 'UTC', '--output-dir', str(self.exports)]
        else:
            args.extend(['--output-dir', str(self.media)])
        with redirect_stdout(StringIO()) as out, redirect_stderr(out):
            result = trailcam_service.main([*args, *extra])
        self.assertEqual(result, expect, out.getvalue())
        for secret in (UID, PASSWORD, ADDRESS, NAME, 'private-error'):
            self.assertNotIn(secret, out.getvalue())
        return out.getvalue()

    def states(self):
        return dict(self.sql('SELECT itemid,state FROM events'))

    def check_message(self, files):
        self.assertEqual(len(self.sent), 1)
        mid, payloads, rows = self.sent[0]
        self.assertTrue(mid and mid != 'None')
        self.assertEqual(payloads, files)
        self.assertEqual(rows, [(mid, None)] * len(files))

    def test_verified_queue_commit_local_history_and_restart(self):
        self.items[0]['et_utc'] += 2
        peer = self.peer()
        self.assertIn('Remote release unconfirmed', self.invoke())
        self.assertEqual(self.calls, ['login', 'device discovery', 'cloud event list'])
        self.assertEqual(peer.closed, 1)
        self.assertEqual(peer.operations.count(262), 1)
        self.assertEqual(self.states(), {'first': 'downloaded'})
        row, = self.sql('SELECT sd_time,path,sha256,size,width,height FROM downloads')
        dest = Path(row[1])
        self.assertEqual(row, (STAMP, str(dest), hashlib.sha256(HD).hexdigest(), len(HD), 480, 240))
        self.assertEqual((dest.name, dest.stat().st_mode & 0o777), (NAME.replace('_000_', '_342_'), 0o600))
        self.assertEqual(self.sql('SELECT * FROM download_attempts'), [])
        self.invoke(history=True)
        manifest, = self.exports.glob('*/manifest.jsonl')
        record = json.loads(manifest.read_text())
        self.assertEqual(record['source'], 'local')
        self.assertEqual((manifest.parent / record['file']).read_bytes(), HD)
        self.now += 60
        self.invoke('--send')
        self.check_message([HD])
        self.now += 60
        self.invoke('--send')
        self.assertEqual(self.states(), {'first': 'sent'})
        self.assertEqual(len(self.sent), 1)
        self.lookup.assert_awaited_once()

    def test_one_reservation_per_cycle_group_uncertain_and_whole_resolution(self):
        self.configure(mode='grouped')
        self.items.append(item('second', STAMP + 10))
        self.peer()
        self.peer(STAMP + 10, SECOND)
        self.invoke('--batch-limit', '10')
        self.assertEqual(self.states(), {'first': 'downloaded', 'second': 'pending'})
        self.assertEqual(self.sql('SELECT itemid,failures FROM download_retries'), [('first', 0)])
        self.result = TimeoutError('private-error')
        self.invoke('--send')
        self.assertFalse(self.sent)
        self.now += 60
        self.invoke('--send', expect=1)
        self.check_message([HD, SECOND])
        self.assertEqual(set(self.states().values()), {'uncertain'})
        self.now += 60
        self.configure(mode='grouped')
        self.invoke('--send', expect=1)
        self.invoke('--send', history=True, expect=1)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.lookup.await_count, 2)
        with batch_lock(self.queue), closing(open_queue(self.queue)) as db:
            cleanup(db, self.media, parse_retention({}), self.now + 100 * 86400, apply=True, emit=lambda _: None)
            group, = automatic_receipts.list_uncertain(db, KEY)
            self.assertEqual(automatic_receipts.resolve_uncertain(db, group, 'accepted', self.now, 'fixture'), 2)
        self.assertTrue(all(Path(p).is_file() for p, in self.sql('SELECT path FROM downloads')))
        self.invoke('--send')
        self.assertEqual(set(self.states().values()), {'sent'})
        self.assertEqual(len(self.sent), 1)

    def test_history_two_distinct_originals_independent_state_and_uncertain_group(self):
        self.configure(mode='grouped')
        self.items.append(item('second', STAMP + 10))
        self.peer()
        self.peer(STAMP + 10, SECOND)
        self.invoke('--batch-limit', '1', history=True, expect=1)
        self.lookup.assert_not_awaited()
        self.invoke('--send', history=True)  # Neither unknown event authorized yet.
        self.assertFalse(self.sent)
        self.result = TimeoutError('private-error')
        self.invoke('--send', '--allow-unknown-history', history=True, expect=1)
        self.assertEqual(self.states(), {})
        self.check_message([HD, SECOND])
        self.assertEqual(self.lookup.await_count, 2)
        self.configure(mode='grouped')
        self.now += 60
        self.invoke('--send', '--allow-unknown-history', history=True, expect=1)
        self.invoke('--send', expect=1)
        self.assertEqual(set(self.states().values()), {'uncertain'})
        with batch_lock(self.queue), closing(open_queue(self.queue)) as db:
            group, = history_receipts.list_uncertain(db, KEY)
            self.assertEqual(history_receipts.resolve_uncertain(db, group, 'accepted', self.now), 2)
        self.invoke('--send')
        self.invoke('--send', history=True)
        self.assertEqual(len(self.sent), 1)

    def test_footer_failures_and_smtp_retry_reuse_one_original_across_restarts(self):
        self.config.write_text(self.config.read_text() + '[cameras.image_footer]\nenabled=true\n')
        self.devices[1]['dynamic_info'] = {'signal': 3, 'battery': 99}
        self.items[0].update(battery=42, et_utc=STAMP + 2)
        self.peer()
        self.invoke('--send')
        receipt, = self.sql('SELECT path,sha256,size,width,height FROM downloads')
        for target, category in (('ImageFont.load_default', 'footer_render'),
                                 ('validate_original', 'footer_validation')):
            self.now += 300
            with patch(PKG + 'image_footer.' + target, side_effect=ValueError('private-error')):
                self.assertIn('category=' + category, self.invoke('--send', expect=1))
            self.assertFalse(self.sent)
            self.assertEqual(self.states(), {'first': 'downloaded'})
            for table in ('deliveries', 'smtp_retries', 'smtp_pacing'):
                self.assertEqual(self.sql(f'SELECT 1 FROM {table}'), [])
        self.now += 300
        self.result = SafeSMTPFailure('private-error')
        self.invoke('--send', expect=1)
        self.assertEqual(self.states(), {'first': 'downloaded'})
        self.assertEqual(self.sql('SELECT * FROM delivery_routes'), [])
        self.result = None
        self.now += 60
        self.invoke('--send')
        self.assertEqual(len(self.sent), 1)
        self.now += 240
        self.invoke('--send')
        self.now += 60
        self.invoke('--send')
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.sent[0][1], self.sent[1][1])
        self.assertEqual(self.states(), {'first': 'sent'})
        self.assertEqual(self.sql('SELECT path,sha256,size,width,height FROM downloads'), [receipt])
        self.assertEqual(Path(receipt[0]).read_bytes(), HD)
        self.lookup.assert_awaited_once()
        route, = self.sql('SELECT route_json FROM delivery_routes')
        entry, = json.loads(route[0])['image_footer']['attachments']
        self.assertEqual(entry['text'], 'fixture | BAT 42% | SIG 3 | 01.01.2026 00:00:22 UTC')
        self.assertEqual(entry['signal'], 3)
        self.assertGreater(entry['signal_observed_utc'], STAMP + 2)
        self.assertEqual(entry['sha256'], hashlib.sha256(self.sent[-1][1][0]).hexdigest())
        self.assertNotEqual(entry['sha256'], receipt[1])

    def test_historical_group_has_its_own_footer_receipts_and_unmodified_export(self):
        self.configure(mode='grouped')
        self.devices[1]['dynamic_info'] = {'signal': 2, 'battery': 99}
        self.config.write_text(self.config.read_text() +
                               '[cameras.image_footer]\nenabled=true\ntimezone="Europe/Berlin"\n')
        self.items.append(dict(item('second', STAMP + 10), battery=64))
        self.peer()
        self.peer(STAMP + 10, SECOND)
        self.invoke('--send', '--allow-unknown-history', history=True)
        self.assertEqual(len(self.sent), 1)
        manifest, = self.exports.glob('*/manifest.jsonl')
        records = [json.loads(line) for line in manifest.read_text().splitlines()]
        rows = self.sql('SELECT sha256,size,route_json FROM historical_deliveries ORDER BY et_utc')
        self.assertEqual(rows[0][2], rows[1][2])
        evidence = json.loads(rows[0][2])['image_footer']
        self.assertEqual(evidence['timezone'], 'Europe/Berlin')
        labels = ('fixture | BAT - | SIG 2 | 01.01.2026 01:00:20 MEZ',
                  'fixture | BAT 64% | SIG 2 | 01.01.2026 01:00:30 MEZ')
        for data, rec, row, payload, entry, label in zip(
                (HD, SECOND), records, rows, self.sent[0][1], evidence['attachments'], labels, strict=True):
            self.assertEqual((manifest.parent / rec['file']).read_bytes(), data)
            self.assertEqual(row[:2], (hashlib.sha256(data).hexdigest(), len(data)))
            self.assertEqual(entry['text'], label)
            self.assertEqual((entry['signal'], entry['signal_observed_utc']), (2, self.now))
            self.assertEqual(entry['sha256'], hashlib.sha256(payload).hexdigest())
            self.assertNotEqual(payload, data)
        self.assertEqual(self.lookup.await_count, 2)

    def test_historical_size_hold_uses_the_rendered_message_and_preserves_the_export(self):
        self.peer()
        self.invoke()
        self.config.write_text(self.config.read_text().replace(
            '[[cameras.smtp_routes]]', '[[cameras.smtp_routes]]\nmax_message_bytes=8192')
            + '[cameras.image_footer]\nenabled=true\n')
        output = self.invoke('--send', history=True, expect=1)
        self.assertEqual(output.count('Historical SMTP size hold'), 1, output)
        self.assertFalse(self.sent)
        self.assertEqual(self.states(), {'first': 'downloaded'})
        manifest, = self.exports.glob('*/manifest.jsonl')
        self.assertEqual((manifest.parent / json.loads(manifest.read_text())['file']).read_bytes(), HD)
        self.lookup.assert_awaited_once()

    def test_historical_footer_failure_stops_preflight_and_retains_local_export(self):
        self.peer()
        self.invoke()
        self.config.write_text(self.config.read_text() + '[cameras.image_footer]\nenabled=true\n')
        with patch(PKG + 'image_footer._encode', return_value=b'invalid') as encode:
            output = self.invoke('--send', history=True, expect=1)
            self.assertEqual(output.count('category=footer_validation'), 1, output)
            encode.assert_called_once()
        self.assertFalse(self.sent)
        self.assertEqual(self.states(), {'first': 'downloaded'})
        self.assertEqual(self.sql("SELECT 1 FROM historical_deliveries"), [])
        manifest, = self.exports.glob('*/manifest.jsonl')
        self.assertEqual((manifest.parent / json.loads(manifest.read_text())['file']).read_bytes(), HD)
        self.lookup.assert_awaited_once()

    def test_setup_failure_has_cooldown_without_redownload(self):
        self.peer()
        self.invoke('--send')
        self.assertFalse(self.sent)
        self.now += 60
        self.result = SafeSMTPFailure('private-error')
        self.invoke('--send', expect=1)
        self.assertEqual(self.states(), {'first': 'downloaded'})
        self.assertEqual(self.sql('SELECT * FROM deliveries'), [])
        self.now += 60
        self.invoke('--send')
        self.assertEqual(len(self.sent), 1)
        self.now += 240
        self.result = None
        self.invoke('--send')
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(self.states(), {'first': 'sent'})
        self.lookup.assert_awaited_once()

    def test_historical_cloud_neighbor_outside_range_blocks_before_metadata(self):
        self.items = [item('first', T + 2), item('prior', T - 2)]
        peer = self.peer(T)
        self.assertIn('ambiguous', self.invoke(history=True, expect=1))
        self.assertNotIn(260, peer.operations)
        self.assertEqual(self.states(), {})

    def test_neighbor_outside_batch_including_same_second_and_other_state(self):
        ingest_events(self.queue, KEY, [item('other', STAMP)], routes=load_profiles(self.config)[0].selected())
        with closing(open_queue(self.queue)) as db, db:
            db.execute("UPDATE events SET state='expired'")
            db.execute("UPDATE event_routes SET state='expired'")
        peer = self.peer()
        self.invoke(expect=1)
        self.assertNotIn(260, peer.operations)
        self.assertEqual(self.sql('SELECT reason FROM download_retries'), [('ambiguous',)])

    def test_remote_failure_categories_and_cooldown(self):
        def damaged(peer):
            peer.files = data_frames(HD[:100] + bytes([HD[100] ^ 1]) + HD[101:])
        for reason, fault in (
            ('missing', lambda p: setattr(p, 'pages', [page(0)])),
            ('ambiguous', lambda p: setattr(p, 'pages', [page(2, ROW, (STAMP + 1, 65535, 4, 1))])),
            ('list_incomplete', lambda p: setattr(p, 'pages', [page(2, ROW)])),
            ('list_timeout', lambda p: setattr(p, 'pages', [])),
            ('download_timeout', lambda p: setattr(p, 'files', [])),
            ('download_incomplete', lambda p: setattr(p, 'files', p.files[:1])),
            ('download_identity', lambda p: setattr(p, 'pages', [page(2, ROW, (STAMP, 60, 3, 0))])),
            ('not_original', lambda p: setattr(p, 'files', data_frames(file_type=2))),
            ('download_checksum', damaged),
        ):
            with self.subTest(reason=reason):
                peer = self.peer()
                fault(peer)
                self.invoke('--send', expect=1)
                self.assertEqual(self.sql('SELECT reason FROM download_retries'), [(reason,)])
                self.assertEqual(self.states(), {'first': 'pending'})
                self.assertFalse(self.sent)
                self.now += 21601

    def test_wrong_camera_zone_stops_before_bulk_without_using_mail_zone(self):
        self.configure(zone='Europe/Berlin')
        peer = self.peer()
        self.invoke(expect=1)
        self.assertNotIn(262, peer.operations)
        self.assertEqual(self.sql('SELECT reason FROM download_retries'), [('download_identity',)])
        self.invoke()
        self.lookup.assert_awaited_once()

    def test_close_without_local_evidence_and_primary_read_failure(self):
        with patch.object(dl04_relay.DL04Reader, 'close', return_value=False):
            self.peer()
            self.invoke('--send', expect=1)
        self.assertEqual(self.sql('SELECT failures FROM download_retries'), [(0,)])
        self.assertEqual(self.states(), {'first': 'pending'})
        self.now += 301
        peer = self.peer()
        peer.meta = [response(261, metadata(name=NAME.replace('000020', '000021')))]
        peer.fault = 0x00241207
        self.invoke('--send', expect=1)
        self.assertEqual(self.sql('SELECT reason FROM download_retries'), [('download_identity',)])
        self.assertFalse(self.sent)

    def test_close_transport_failure_is_not_an_unconfirmed_logout(self):
        peer = self.peer()
        peer.fault = 0x00241207
        self.invoke('--send', expect=1)
        self.assertEqual(peer.closed, 1)
        self.assertEqual(self.states(), {'first': 'pending'})
        self.assertFalse(self.sent)

    def test_failure_after_file_sync_before_db_commit_leaves_only_registered_attempt(self):
        self.peer()
        with patch(PKG + 'queue_download.record_download', side_effect=sqlite3.OperationalError):
            self.invoke('--send', expect=1)
        self.assertEqual(self.states(), {'first': 'pending'})
        path, = self.sql('SELECT path FROM download_attempts')
        orphan, = Path(path[0]).glob('*.jpg')
        self.assertEqual(orphan.read_bytes(), HD)
        self.invoke('--send')
        self.assertFalse(self.sent)
        self.lookup.assert_awaited_once()
        self.now += 300
        self.peer()
        self.invoke('--send')
        self.assertFalse(self.sent)
        self.now += 60
        self.invoke('--send')
        self.check_message([HD])
        self.assertNotEqual(self.sql('SELECT path FROM downloads'), [path])

    def test_valid_but_substituted_jpeg_never_gets_a_receipt(self):
        from ucon_trailcam_smtp.native_download import write_native
        def tamper(original, folder):
            dest = write_native(original, folder)
            dest.write_bytes(SECOND)
            return dest
        with patch(PKG + 'native_download.write_native', side_effect=tamper):
            self.peer()
            self.invoke('--send', expect=1)
            self.peer()
            self.invoke('--send', history=True, expect=1)
        self.assertEqual(self.states(), {'first': 'pending'})
        self.assertFalse(self.sent)

    def test_no_quorum_no_wake_no_fallback(self):
        self.lookup.return_value = ()
        self.invoke(expect=1)
        self.assertEqual(self.sql('SELECT reason FROM download_retries'), [('relay_unavailable',)])
        self.assertEqual(self.states(), {'first': 'pending'})

    def test_duplicate_device_and_backoff_block_both_paths(self):
        self.devices.append(self.devices[1])
        self.invoke(expect=1)
        self.assertEqual(self.calls, ['login', 'device discovery'])
        self.invoke(history=True, expect=1)
        self.assertEqual(self.calls, ['login', 'device discovery'])
        self.lookup.assert_not_awaited()

    def test_login_block_survives_restart(self):
        self.failure = ApiError('private-error', stage='login', api_code=20005)
        self.invoke(expect=1)
        self.now += 1000
        self.invoke(expect=1)
        self.invoke(history=True, expect=1)
        self.assertEqual(self.calls, ['login'])
        self.lookup.assert_not_awaited()

    def test_missing_receipt_blocks_delivery_and_export_without_replacement(self):
        self.peer()
        self.invoke()
        with closing(open_queue(self.queue)) as db, db:
            db.execute('DELETE FROM downloads')
        self.invoke('--send', expect=1)
        self.invoke(history=True, expect=1)
        self.assertEqual(self.states(), {'first': 'downloaded'})
        self.assertFalse(self.sent)
        self.lookup.assert_awaited_once()

    def test_historical_only_identity_competes_at_four_second_boundary(self):
        prior = item('prior', STAMP - 2)
        rec = {'camera_uid': KEY, 'itemid': 'prior', 'et_utc': STAMP - 2, 'metadata': prior,
                   'path': 'private.jpg', 'sha256': 'a' * 64, 'size': 1}
        with batch_lock(self.queue), closing(open_queue(self.queue)) as db:
            history_receipts.reserve(db, KEY, [rec], 'prior-message', self.now,
                                     load_profiles(self.config)[0].routes[0].route(), allow_unknown=True)
            history_receipts.finish(db, KEY, 'prior-message', self.now, 1, name='primary')
        self.items = [item('first', STAMP + 2)]
        peer = self.peer()
        self.invoke(expect=1)
        self.assertNotIn(260, peer.operations)
        self.assertEqual(self.sql('SELECT reason FROM download_retries'), [('ambiguous',)])

    def test_history_stops_after_first_unverified_original(self):
        self.items.append(item('second', STAMP + 10))
        peer = self.peer()
        peer.files = data_frames(file_type=2)
        self.invoke('--allow-unknown-history', '--send', history=True, expect=1)
        self.lookup.assert_awaited_once()
        self.assertFalse(self.sent)
        self.assertEqual(self.states(), {})

    def test_uncertain_single_when_acceptance_commit_fails(self):
        self.peer()
        self.invoke('--send')
        self.assertFalse(self.sent)
        self.now += 60
        with patch(PKG + 'queue_smtp.finish_delivery', side_effect=sqlite3.OperationalError):
            self.invoke('--send', expect=1)
        self.check_message([HD])
        self.now += 60
        self.invoke('--send', expect=1)
        self.assertEqual(self.states(), {'first': 'uncertain'})
        self.assertEqual(len(self.sent), 1)

    def test_catch_up_boundary_waits_for_entire_competing_window(self):
        edge = T - 60 + 3600
        self.now = T + 7200
        self.items = [item('first', edge - 2), item('next', edge + 2)]
        self.invoke('--send')
        self.assertEqual(self.states(), {'first': 'pending'})
        self.assertFalse(self.sql('SELECT * FROM download_retries'))
        self.lookup.assert_not_awaited()
        peer = self.peer(edge)
        self.invoke('--send', expect=1)
        self.assertNotIn(260, peer.operations)
        self.assertEqual(self.sql('SELECT reason FROM download_retries'), [('ambiguous',)])
        self.assertFalse(self.sent)

    def test_current_day_history_waits_for_competing_window(self):
        self.now = STAMP + 3
        self.assertIn('window is still open', self.invoke(history=True, expect=1))
        self.lookup.assert_not_awaited()

    def test_current_edge_waits_through_four_seconds_before_reserving(self):
        self.now = STAMP + 4
        self.invoke('--send')
        self.lookup.assert_not_awaited()
        self.assertFalse(self.sql('SELECT * FROM download_retries'))
        self.now += 1
        self.peer()
        self.assertIn('next_poll', self.invoke('--send'))
        self.assertFalse(self.sent)
        self.now += 60
        self.invoke('--send')
        self.check_message([HD])
        self.lookup.assert_awaited_once()

    def test_late_competitor_holds_queued_original_across_restart(self):
        self.peer(STAMP + 2)
        self.assertIn('next_poll', self.invoke('--send'))
        self.assertFalse(self.sent)
        self.items.append(item('late', STAMP + 4))
        self.now += 60
        other = self.peer(STAMP + 2)
        self.assertIn('ambiguous', self.invoke('--send', expect=1))
        self.assertNotIn(260, other.operations)
        self.now += 60
        self.assertIn('ambiguous', self.invoke('--send'))
        self.assertEqual(self.states(), {'first': 'downloaded', 'late': 'pending'})
        self.assertFalse(self.sent)
        self.assertFalse(self.sql("SELECT 1 FROM deliveries"))

    def test_first_poll_after_download_must_succeed_before_smtp(self):
        self.peer()
        self.invoke('--send')
        self.now += 60
        self.failure = ApiError('offline', stage='device discovery')
        self.invoke('--send', expect=1)
        self.assertFalse(self.sent)
        self.failure = None
        self.now += 1000
        self.invoke('--send')
        self.check_message([HD])

    def test_new_cloud_only_neighbor_blocks_local_history_even_when_excluded(self):
        self.peer(STAMP + 2)
        self.invoke()
        self.now += 60
        self.items.append(item('late', STAMP + 4))
        self.assertIn('claim', self.invoke('--send', history=True, expect=1))
        self.assertEqual(self.states(), {'first': 'downloaded'})
        self.assertFalse(self.sent)
        self.lookup.assert_awaited_once()

    def test_late_neighbor_outside_sd_tolerance_does_not_hold_delivery(self):
        self.peer()
        self.invoke()
        cursor = self.sql('SELECT last_end FROM cloud_cursors')
        self.assertEqual(cursor, self.sql('SELECT last_attempt FROM download_retries'))
        self.now += 60
        self.items.append(item('near', STAMP + 3))
        self.invoke('--send', history=True)
        self.check_message([HD])
        self.assertEqual(self.sql('SELECT last_end FROM cloud_cursors'), cursor)
        self.lookup.assert_awaited_once()

    def test_migration_before_worker_or_history_network_and_queue_writes(self):
        before = self.queue.read_bytes()
        for options in ('', 'reader="sdk"\ncamera_timezone="UTC"', 'reader="native"',
                        'reader="native"\ncamera_timezone="localtime"',
                        'reader="native"\ncamera_timezone="posixrules"',
                        'reader="native"\ncamera_timezone="posix/UTC"',
                        'reader="native"\ncamera_timezone="right/UTC"',
                        'reader="native"\ncamera_timezone="Invalid/Private"'):
            self.config.write_text(CONFIG + '[cameras.download]\n' + options)
            config = self.config.read_bytes()
            base = ['--config', str(self.config), '--queue-db', str(self.queue)]
            for args in (base, [*base, '--send'], [*base, '--download'],
                         ['history', *base, '--camera', 'fixture', '--from', '2026-01-01', '--to', '2026-01-01']):
                with self.subTest(options=options, args=args), redirect_stdout(StringIO()) as out:
                    self.assertEqual(trailcam_service.main(args), 1)
                    self.assertIn('camera_timezone', out.getvalue())
                    self.assertNotIn('Invalid/Private', out.getvalue())
            self.assertEqual(self.config.read_bytes(), config)
            self.assertEqual(self.queue.read_bytes(), before)
        self.assertFalse(self.calls or self.sent)
        self.lookup.assert_not_called()

    def test_queue_lock_before_login_on_both_paths(self):
        for history in (False, True):
            with batch_lock(self.queue):
                self.invoke(history=history, expect=1)
        self.assertFalse(self.calls)

    def test_worker_warns_on_video_capture_mode_without_breaking_download(self):
        from .test_dl04_relay import access_body

        # Photo mode emits no capture-mode warning.
        self.peer()
        photo_out = self.invoke()
        self.assertNotIn('capture_mode=video', photo_out)
        self.assertEqual(self.states(), {'first': 'downloaded'})

        # Video mode delivered during media phase logs a redacted warning and preserves download behavior.
        self.items.append(item('second', STAMP + 10))
        self.now += 60
        video_peer = self.peer(STAMP + 10, SECOND)
        video_peer.access_reply = None
        video_peer.late_access_reply = access_body(0, sentinel=b'PRIVATE-VIDEO-ACCESS')
        video_out = self.invoke()
        self.assertIn('Camera fixture: WARNING capture_mode=video;', video_out)
        self.assertNotIn('PRIVATE-VIDEO-ACCESS', video_out)
        self.assertEqual(self.states(), {'first': 'downloaded', 'second': 'downloaded'})

        # Missing/unknown access reply emits no warning and preserves download behavior.
        self.items.append(item('third', STAMP + 20))
        self.now += 60
        unknown_peer = self.peer(STAMP + 20, HD)
        unknown_peer.access_reply = None
        unknown_out = self.invoke()
        self.assertNotIn('capture_mode=video', unknown_out)
        self.assertEqual(self.states(), {'first': 'downloaded', 'second': 'downloaded', 'third': 'downloaded'})
