"""Queue v2 integration with generated JPEGs, synthetic identities and no network."""
from contextlib import closing, redirect_stdout
from dataclasses import replace
from io import BytesIO, StringIO
from itertools import product
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import Mock, patch

from PIL import Image

from deploy.state_backup import BackupError, check_state
from ucon_trailcam_smtp import automatic_receipts, history_receipts, history_send, image_footer, route_state
from ucon_trailcam_smtp.camera_smtp import load_profiles, route_batch, warn_paused, warn_plaintext
from ucon_trailcam_smtp.cloud_image import validate_original
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.event_queue import QueueError, ingest_diagnostic_events, ingest_events, open_queue
from ucon_trailcam_smtp.mail_message import build_message, load_original
from ucon_trailcam_smtp.media_retention import (
    Retention, cleanup, discard_expired_retry, expire_pending, prune_metadata, reconcile_originals,
)
from ucon_trailcam_smtp.queue_download import store_download
from ucon_trailcam_smtp.queue_smtp import DeliveryError
from ucon_trailcam_smtp.service_download import plan_download
from ucon_trailcam_smtp.smtp_pacing import Pacer, NANOSECONDS
from ucon_trailcam_smtp.smtp_size import effective_limit, remember_limit
from ucon_trailcam_smtp.smtp_transport import SafeSMTPFailure
from ucon_trailcam_smtp.trailcam_service import main

DAY = 86400
UID = 'fixture-camera'
KEY = f'ucon:{UID}'
STAMP = 1767225620
BASE = """timezone = "UTC"
[[cameras]]
name = "fixture"
provider = "ucon"
uid = "fixture-camera"
image_footer = { enabled = false, timezone = "Europe/Berlin" }
[cameras.download]
reader = "native"
camera_timezone = "America/New_York"
"""
ARCHIVE = """[[cameras.smtp_routes]]
name = "archiv"
host = "smtp.example.invalid"
security = "tls"
from = "sender@example.invalid"
to = "archive@example.invalid"
mode = "grouped"
limit = 3
"""
PORTAL = """[[cameras.smtp_routes]]
name = "revierwelt"
host = "smtp.revierwelt.de"
port = 5025
security = "none"
from = "cam@revierwelt.de"
to = "fixture@revierwelt.de"
username = "cam@revierwelt.de"
password = "mail"
mode = "single"
image_footer = { enabled = true }
"""


class MultiRouteTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / 'config.toml'
        self.queue = self.root / 'events.sqlite3'
        self.media = self.root / 'media'
        self.profile = self.parse(BASE + ARCHIVE + PORTAL)
        self.archive, self.portal = self.profile.selected()
        self.db = open_queue(self.queue)
        self.addCleanup(lambda: self.db.close())
        self.now = STAMP + 100
        self.enterContext(patch('time.time', lambda: self.now))
        self.enterContext(patch('time.time_ns', lambda: self.now * NANOSECONDS))
        self.mail = Mock()
        self.logs = []

    def parse(self, text):
        self.config.write_text(text)
        return load_profiles(self.config)[0]

    def intake(self, ident='one', stamp=STAMP, profile=None):
        item = dict(uid=UID, itemid=ident, et_utc=stamp, type=1, battery=60)
        return ingest_events(self.queue, KEY, [item], routes=(profile or self.profile).selected())

    def original(self, ident='one', stamp=STAMP, orientation=1):
        self.intake(ident, stamp)
        out = BytesIO()
        exif = Image.Exif()
        exif[274] = orientation
        Image.new('RGB', (640, 480), 'green').save(out, 'JPEG', exif=exif)
        data = out.getvalue()

        def write(folder):
            dest = folder / (ident + '.jpg')
            dest.write_bytes(data)
            return dest

        store_download(self.queue, KEY, ident, stamp, stamp, self.media, write, validate_original,
                       expected=(hashlib.sha256(data).hexdigest(), len(data), 640, 480))
        return data

    def send(self, *routes, **options):
        profile = replace(self.profile, routes=routes or self.profile.routes)
        return route_batch(self.db, [profile], 1, self.now + 1, load_image=load_original,
                           build_message=build_message, send_message=self.mail, send_enabled=True,
                           pacer=Pacer(self.db), emit=self.logs.append, environ={}, **options)

    def state(self):
        return dict(self.db.execute('SELECT itemid,state FROM events'))

    def query(self, sql):
        return self.db.execute(sql).fetchall()

    def restart(self):
        self.db.close()
        self.db = open_queue(self.queue)

    def test_strict_single_syntax_names_and_mailboxes_even_if_disabled(self):
        self.assertEqual(len(self.parse(BASE + ARCHIVE).routes), 1)
        for text in (BASE, BASE + ARCHIVE.replace('[[cameras.smtp_routes]]', '[cameras.smtp]'),
                     BASE + ARCHIVE + '[cameras.smtp]\n', BASE + ARCHIVE + 'enabled=false\n',
                     BASE + ARCHIVE + 'other=true\n', BASE + ARCHIVE.replace('archiv', 'two words'),
                     BASE + ARCHIVE + PORTAL.replace('"revierwelt"', '"archiv"'),
                     BASE + ARCHIVE + ARCHIVE.replace('archiv"', 'new"').replace('archive@', 'ARCHIVE@')
                     + 'enabled=false\n', BASE + PORTAL.replace('"single"', '"grouped"'),
                     BASE + PORTAL.replace('cam@revierwelt.de', 'other@revierwelt.de'),
                     BASE + PORTAL + BASE[BASE.index('[[cameras]]'):].replace('fixture', 'other')
                     + PORTAL.replace('fixture@', 'FIXTURE@') + 'enabled=false\n'):
            with self.subTest(text=text), self.assertRaises((ValueError, DeliveryError)):
                self.parse(text)

    def test_warning_and_footer_inheritance(self):
        self.assertIsNone(self.archive.footer_timezone)
        self.assertEqual(self.portal.footer_timezone, 'Europe/Berlin')
        profile = self.parse(BASE + ARCHIVE + PORTAL.replace('enabled = true', 'enabled = true, timezone = "UTC"'))
        self.assertEqual(profile.routes[1].footer_timezone, 'UTC')
        warn_plaintext([profile], emit=self.logs.append)
        self.intake()
        paused = self.parse(BASE + ARCHIVE + PORTAL + 'enabled = false\n')
        warn_paused(self.db, [paused], 90, self.now, emit=self.logs.append)
        self.assertIn('fixture/revierwelt', self.logs[0])
        self.assertIn('paused=1', self.logs[1])
        self.assertNotIn(UID, str(self.logs))
        self.assertNotIn('@', str(self.logs))

    def test_immutable_replay_and_transport_change(self):
        self.intake(profile=self.parse(BASE + ARCHIVE))
        self.assertEqual(self.intake()[:2], (0, 1))
        self.assertEqual(self.query('SELECT route_name FROM event_routes'), [('archiv',)])
        self.assertIsNone(plan_download(self.db, KEY, self.now, 1, active=['revierwelt']))
        self.assertIsNotNone(plan_download(self.db, KEY, self.now, 1, active=['archiv']))
        route = self.archive.route()
        remember_limit(self.db, KEY, route, 30000)
        changed = replace(self.archive, host='other.example.invalid', security='starttls', port=587,
                          recipient=self.archive.recipient.upper())
        self.assertEqual(effective_limit(self.db, KEY, changed.route(), 50000), 50000)
        remember_limit(self.db, KEY, changed.route(), 40000)
        self.assertEqual(self.query('SELECT route_name,size_limit FROM smtp_size_limits'), [('archiv', 40000)])
        self.assertEqual(self.send(changed), 0)
        with self.assertRaisesRegex(ValueError, 'new route name'):
            self.send(replace(changed, recipient='other@example.invalid'))
        self.mail.assert_not_called()

    def test_diagnostics_stay_detached_and_old_queue_is_unchanged(self):
        with self.assertRaises(QueueError):
            ingest_events(self.queue, KEY, [], routes=[])
        ingest_diagnostic_events(self.queue, KEY, [dict(uid=UID, itemid='one', et_utc=STAMP, type=1)])
        self.assertEqual(self.query('SELECT count(*) FROM diagnostic_events'), [(1,)])
        self.assertIsNone(plan_download(self.db, KEY, self.now, 1))
        with self.assertRaises(QueueError):
            self.intake()
        with self.assertRaises(ValueError):
            init_intake(self.db, [KEY], self.now)
        legacy = self.root / 'old.sqlite3'
        with closing(sqlite3.connect(legacy)) as db:
            db.execute('CREATE TABLE events(camera_uid,itemid)')
        before = legacy.read_bytes()
        with self.assertRaises(ValueError):
            open_queue(legacy)
        self.assertEqual(legacy.read_bytes(), before)

    def test_grouped_and_single_footer_restart_and_alarm_priority(self):
        data = self.original()
        self.original('two', STAMP+10)
        self.assertEqual(self.send(priority_due=lambda: True), 0)
        self.mail.assert_not_called()
        self.assertEqual(self.send(), 0)
        self.assertEqual([a.get_payload(decode=True) for a in self.mail.call_args.args[0].iter_attachments()],
                         [data, data])
        self.restart()
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.mail.call_count, 1)
        for _ in range(3):
            self.now += 30
            self.assertEqual(self.send(), 0)
        self.assertEqual(self.mail.call_count, 3)
        for call in self.mail.call_args_list[1:]:
            part, = call.args[0].iter_attachments()
            self.assertNotEqual(part.get_payload(decode=True), data)
            self.assertEqual(call.args[1], self.portal.host)
        self.assertEqual(self.state(), {'one':'sent', 'two':'sent'})
        self.assertEqual(len(self.query('SELECT * FROM downloads')), 2)
        for path, in self.query('SELECT path FROM downloads'):
            self.assertEqual(Path(path).read_bytes(), data)
        for name, raw in self.query('SELECT route_name,route_json FROM delivery_routes'):
            self.assertNotIn('password', raw)
            self.assertIn('image_footer' if name == 'revierwelt' else 'attachments', json.loads(raw))
        self.assertEqual(check_state(self.queue, self.media, self.media), {'sent': 2})

    def test_safe_failure_rotates_even_after_restart_and_long_pause(self):
        self.original()
        self.mail.side_effect = [SafeSMTPFailure('fixture'), None, None]
        self.assertEqual(self.send(), 1)
        self.assertEqual(self.query('SELECT route_name FROM smtp_retries'), [('archiv',)])
        self.restart()
        self.now += 600
        self.assertTrue(Pacer(self.db).reserve())  # An alarm must leave rotation intact.
        self.now += 30
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.mail.call_args.args[1], self.portal.host)
        self.now += 30
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.state(), {'one':'sent'})
        self.assertFalse(self.query('SELECT * FROM smtp_retries'))

    def test_repeated_footer_failure_and_size_hold_do_not_starve_another_route(self):
        data = self.original(orientation=6)
        broken = replace(self.archive, image_footer=self.portal.image_footer)
        plain = replace(self.portal, image_footer=self.archive.image_footer)
        self.assertEqual(self.send(broken, plain), 1)
        self.assertEqual(self.mail.call_count, 1)
        self.assertEqual(next(self.mail.call_args.args[0].iter_attachments()).get_payload(decode=True), data)
        self.assertEqual(self.query("SELECT prepare_due_utc FROM event_routes WHERE route_name='archiv'"),
                         [(self.now + 300,)])
        self.now += 300
        self.original('two', STAMP+20, orientation=6)
        self.assertEqual(self.send(broken, plain), 1)
        self.assertEqual(self.mail.call_count, 2)
        self.now += 300
        self.assertEqual(self.send(replace(self.archive, max_message_bytes=100), plain), 0)
        self.assertEqual(set(self.state().values()), {'smtp_oversize'})
        self.assertEqual(self.clean(self.now+200*DAY), 0)

    def clean(self, now):
        return cleanup(self.db, self.media, Retention(), now, apply=True, emit=self.logs.append)[0]

    def test_uncertainty_protects_only_its_destination_until_resolution(self):
        self.original()
        self.mail.side_effect = [TimeoutError(), None]
        self.assertEqual(self.send(), 1)
        self.now += 30
        self.assertEqual(self.send(), 1)
        group, = automatic_receipts.list_uncertain(self.db, KEY, 'archiv')
        self.assertEqual(self.query("SELECT state FROM event_routes WHERE route_name='revierwelt'"), [('accepted',)])
        self.assertEqual(check_state(self.queue, self.media, self.media), {'uncertain':1})
        self.assertEqual(self.clean(self.now+200*DAY), 0)
        automatic_receipts.resolve_uncertain(self.db, group, 'not-submitted', self.now, 'fixture', cutoff=STAMP+1)
        self.assertEqual(self.state(), {'one':'partial'})
        self.assertEqual(check_state(self.queue, self.media, self.media), {'partial':1})
        with self.assertRaises(BackupError), self.db:
            self.db.execute("UPDATE delivery_resolutions SET items_json='[]'")
            from deploy.state_backup import check_routes
            check_routes(self.db)
        self.assertEqual(self.clean(self.now + DAY - 1), 0)
        self.assertEqual(self.clean(self.now + DAY), 1)

    def test_partial_and_expired_survive_receipt_retirement_then_prune_in_fk_order(self):
        self.original()
        self.send(route_name='archiv')
        self.original('two', STAMP+10)
        self.assertEqual(expire_pending(self.db, STAMP, apply=True), 0)
        self.assertEqual(self.clean(STAMP+91*DAY), 2)
        expected = {'partial':1, 'expired':1}
        for media in (self.media, None):
            self.assertEqual(check_state(self.queue, media, self.media), expected)
        policy = Retention(metadata_days=150, delivery_receipt_days=7)
        prune_metadata(self.db, self.media, policy, STAMP+91*DAY, apply=True, emit=self.logs.append)
        self.assertFalse(self.query('SELECT * FROM downloads'))
        self.assertEqual(len(self.query('SELECT * FROM event_routes')), 4)
        self.assertEqual(check_state(self.queue, None, self.media), expected)
        prune_metadata(self.db, self.media, policy, STAMP+151*DAY, apply=True, emit=self.logs.append)
        self.assertEqual(self.query('PRAGMA foreign_keys'), [(1,)])
        self.assertFalse(self.query('PRAGMA foreign_key_check'))
        self.assertFalse(self.query('SELECT * FROM event_routes'))
        self.assertEqual(len(self.query('SELECT * FROM smtp_route_bindings')), 2)
        self.assertEqual(check_state(self.queue, None, self.media), {})

    def test_unclear_history_does_not_hide_download_or_clear_other_alarm(self):
        self.intake()
        self.intake('second', STAMP+10)
        record = dict(camera_uid=KEY, itemid='one', et_utc=STAMP, metadata={'type':1},
                      path='/fixture/export.jpg', sha256='a'*64, size=1)
        history_receipts.reserve(self.db, KEY, [record], 'mid', self.now, self.archive.route())
        self.assertEqual(self.state()['one'], 'uncertain')
        self.assertEqual(plan_download(self.db, KEY, self.now, 1, active=['revierwelt'])[2], ['one'])
        with self.db:
            self.db.execute("INSERT INTO health_incidents VALUES ('camera',?,1,2,2,NULL,0,NULL,NULL,NULL)", (KEY,))
            for ident in ('one','second'):
                self.db.execute('INSERT INTO download_retries VALUES (?,?,1,2,2,1,1,1,NULL)', (KEY,ident))
            self.db.execute("UPDATE event_routes SET state='expired' WHERE itemid='second'")
            route_state.refresh(self.db, KEY, 'second')
            discard_expired_retry(self.db, KEY, 'second')
        self.assertEqual(self.query('SELECT scope FROM health_incidents'), [(KEY,)])
        self.assertEqual(expire_pending(self.db, STAMP+1, apply=True), 1)
        self.assertEqual(self.state()['one'], 'uncertain')

    def test_no_repair_after_partial_success_and_backup_rejects_tampering(self):
        self.original()
        self.send(route_name='archiv')
        path = Path(self.query('SELECT path FROM downloads')[0][0])
        path.unlink()
        self.assertEqual(reconcile_originals(self.db, self.media, self.now, apply=True, emit=self.logs.append), 0)
        with self.assertRaises((BackupError, FileNotFoundError)):
            check_state(self.queue, self.media, self.media)
        for query in ("UPDATE events SET plan_json='{}'", "UPDATE delivery_routes SET route_json='{}'",
                      'DELETE FROM delivery_marks', "UPDATE events SET state='sent'",
                      "DELETE FROM event_routes WHERE route_name='revierwelt'"):
            with self.subTest(query=query), self.assertRaises(BackupError):
                with self.db:
                    self.db.execute(query)
                    from deploy.state_backup import check_routes
                    check_routes(self.db)

    def history(self, *args, secrets=None):
        def advance(value):
            self.now += value
        log = StringIO()
        with (redirect_stdout(log), patch('httpx.AsyncClient'),
              patch('ucon_trailcam_smtp.local_credentials.read_secret_values', return_value=secrets or {}),
              patch('ucon_trailcam_smtp.ucon_auth.read_credentials', return_value=('fixture','fixture')) as login,
              patch('ucon_trailcam_smtp.cloud_api.discover_devices', return_value=({}, [{'device_uid':UID}])),
              patch('ucon_trailcam_smtp.cloud_api.list_cloud_events', return_value={'items':[]}),
              patch('ucon_trailcam_smtp.mail_message.send_message', self.mail),
              patch('ucon_trailcam_smtp.native_download.read_native', side_effect=AssertionError('unexpected read')) as native,
              patch('time.time_ns', side_effect=lambda: (advance(31) or self.now*NANOSECONDS))):
            result = main(['history','--config',str(self.config),'--queue-db',str(self.queue),
                           '--camera','fixture','--from','2026-01-01','--to','2026-01-01','--tz','UTC',
                           '--download','--output-dir',str(self.root/'exports'),'--send', *args])
        native.assert_not_awaited()
        self.logs.append(log.getvalue())
        return result, login.call_count

    def test_history_all_or_one_single_export_and_explicit_resend(self):
        self.original()
        # A fresh historical query covers this image while the automatic
        # sender is still waiting for the first poll after download.
        with self.db:
            self.db.execute("INSERT INTO cloud_runtime VALUES ('ucon',0,0)")
            self.db.execute('INSERT INTO cloud_cursors VALUES (?,?,?)', (KEY, STAMP-10, self.now))
            self.db.execute('INSERT INTO download_retries(camera_uid,itemid,last_attempt,next_due) '
                            'VALUES (?,?,?,?)', (KEY, 'one', self.now, self.now+300))
        cursor = self.query('SELECT last_end FROM cloud_cursors')
        self.assertEqual(self.send(), 0)
        self.mail.assert_not_called()
        self.assertIn('next_poll', str(self.logs))
        counts_at_submission = []
        with (patch.object(history_send, 'prepare', wraps=history_send.prepare) as prepare,
              patch.object(image_footer, 'delivery_copy', wraps=image_footer.delivery_copy) as render):
            self.mail.side_effect = lambda *_: counts_at_submission.append((prepare.call_count, render.call_count))
            self.assertEqual(self.history('--allow-unknown-history'), (0,1), self.logs)
            self.mail.side_effect = None
        self.assertEqual(counts_at_submission, [(2, 1), (2, 1)])
        self.assertEqual(self.query('SELECT last_end FROM cloud_cursors'), cursor)
        self.assertEqual(self.logs[-1].count('SMTP is unencrypted'), 1)
        self.assertEqual(self.logs[-1].count('unknown delivery history explicitly allowed'), 1)
        self.assertEqual(self.mail.call_count, 2)
        manifest, = (self.root/'exports').glob('*/manifest.jsonl')
        self.assertEqual(len(manifest.read_text().splitlines()), 1)
        self.assertEqual(self.state(), {'one':'sent_manual'})
        self.assertEqual(self.history('--route','archiv'), (0,1))
        self.assertEqual(self.mail.call_count, 2)
        self.assertEqual(self.history('--route','archiv','--resend'), (0,1))
        self.assertEqual(self.mail.call_count, 3)
        self.assertEqual(self.mail.call_args.args[1], self.archive.host)
        self.assertEqual(check_state(self.queue, self.media, self.media), {'sent_manual':1})

    def test_history_safe_failure_leaves_other_target_eligible_and_credited(self):
        self.original()
        self.mail.side_effect = [SafeSMTPFailure('fixture'), None]
        self.assertEqual(self.history(), (1, 1), self.logs)
        self.assertEqual(self.mail.call_count, 2)
        self.assertEqual(self.query('SELECT route_name FROM smtp_retries'), [('archiv',)])
        self.assertEqual(self.query('SELECT route_name FROM historical_deliveries'), [('revierwelt',)])
        self.assertEqual(self.state(), {'one': 'downloaded'})
        self.assertEqual(self.history('--route', 'archiv'), (1, 0))
        self.now += 600
        self.mail.side_effect = None
        self.assertEqual(self.history(), (0, 1), self.logs)
        self.assertEqual(self.mail.call_count, 3)
        self.assertEqual(self.mail.call_args.args[1], self.archive.host)
        self.assertEqual(self.state(), {'one': 'sent_manual'})

    def test_missing_managed_receipt_cannot_trigger_a_second_download(self):
        self.original()
        self.mail.side_effect = TimeoutError()
        self.assertEqual(self.send(route_name='archiv'), 1)
        with self.db:
            self.db.execute('DELETE FROM downloads')
        self.assertIsNone(plan_download(self.db, KEY, self.now, 1, active=['revierwelt']))
        self.assertEqual(self.history('--route', 'revierwelt'), (1, 1))
        self.assertEqual(self.mail.call_count, 1)
        with self.assertRaises(BackupError):
            check_state(self.queue, None, self.media)

    def test_partial_group_cannot_be_resolved_or_backed_up(self):
        self.original()
        self.original('two', STAMP+10)
        self.mail.side_effect = TimeoutError()
        self.assertEqual(self.send(route_name='archiv'), 1)
        group, = automatic_receipts.list_uncertain(self.db, KEY)
        with self.db:
            for table in ('delivery_routes', 'deliveries'):
                self.db.execute(f"DELETE FROM {table} WHERE itemid='two'")
            self.db.execute("UPDATE event_routes SET state='open' WHERE itemid='two'")
            route_state.refresh(self.db, KEY, 'two')
        with self.assertRaisesRegex(ValueError, 'Incomplete'):
            automatic_receipts.resolve_uncertain(self.db, group, 'accepted', self.now, 'fixture')
        with self.assertRaises(BackupError):
            check_state(self.queue, self.media, self.media)
        self.assertFalse(self.query('SELECT * FROM delivery_resolutions'))
        self.assertEqual(self.state()['one'], 'uncertain')

    def test_history_missing_last_password_or_bad_original_stops_all(self):
        self.original()
        self.config.write_text(BASE + ARCHIVE + ARCHIVE.replace('"archiv"', '"extra"').replace(
            'archive@', 'extra@') + 'username="fixture"\npassword_env="LAST"\n')
        self.assertEqual(self.history('--allow-unknown-history'), (1,0))
        self.assertEqual(self.history('--route','missing'), (1,0))
        Path(self.query('SELECT path FROM downloads')[0][0]).write_bytes(b'damaged')
        self.assertEqual(self.history('--allow-unknown-history', secrets={'LAST':'fixture'}), (1,1))
        self.mail.assert_not_called()

    def test_renamed_history_credits_old_mailbox_and_suppresses_duplicate(self):
        self.original()
        self.parse(BASE + ARCHIVE.replace('"archiv"', '"renamed"') + PORTAL)
        self.assertEqual(self.history('--route', 'renamed'), (0,1), self.logs)
        self.assertEqual(self.state(), {'one':'downloaded'})
        self.assertEqual(self.query("SELECT state FROM event_routes WHERE route_name='archiv'"), [('accepted',)])
        self.assertEqual(self.history('--route', 'renamed'), (0,1))
        self.assertEqual(self.mail.call_count, 1)
        self.now += 30
        self.assertEqual(self.send(), 0)
        self.assertEqual(self.state(), {'one':'sent'})

    def test_aggregate_priorities_across_all_one_to_three_route_combinations(self):
        for count in range(1,4):
            for states in product(('accepted','expired','open','smtp_oversize','uncertain'), repeat=count):
                for downloaded, automatic, hold in product((False, True), repeat=3):
                    if automatic and (not downloaded or 'accepted' not in states):
                        continue
                    if not downloaded and set(states) & {'uncertain','smtp_oversize'}:
                        continue
                    expected = next(value for match, value in (
                        (hold or 'uncertain' in states, 'uncertain'),
                        ('smtp_oversize' in states, 'smtp_oversize'),
                        ('open' in states, 'downloaded' if downloaded else 'pending'),
                        ('expired' in states, 'partial' if 'accepted' in states else 'expired'),
                        (not downloaded, 'sent_history'), (automatic, 'sent'), (True, 'sent_manual')
                    ) if match)
                    self.assertEqual(route_state.aggregate(set(states), downloaded, automatic, hold), expected)
