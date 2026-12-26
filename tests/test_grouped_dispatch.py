"""Verify a size-split camera batch through the bounded worker and SMTP stub."""
import hashlib
import io
import logging
import random
import sqlite3
import tempfile
import unittest
from contextlib import closing, contextmanager, redirect_stdout
from email import policy
from email.parser import BytesParser
from functools import partial
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image

from ucon_trailcam_smtp import trailcam_service
from ucon_trailcam_smtp.camera_smtp import load_profiles, route_batch
from ucon_trailcam_smtp.camera_telemetry import camera_observation
from ucon_trailcam_smtp.cloud_api import ProviderSession
from ucon_trailcam_smtp.cloud_image import validate_original
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.event_queue import ingest_events, open_queue
from ucon_trailcam_smtp.mail_message import build_message, load_original, mail_heading
from ucon_trailcam_smtp.queue_download import digest_file, record_download
from ucon_trailcam_smtp.queue_smtp import grouped_message, message_batches, prepare, ready_rows
from ucon_trailcam_smtp.smtp_pacing import NANOSECONDS, Pacer
from ucon_trailcam_smtp.smtp_retry import table_exists
from ucon_trailcam_smtp.smtp_size import effective_limit, message_bytes


START = 1_796_889_600
TIMEZONE = 'America/New_York'
UID = 'synthetic-dl04'
KEY = f'ucon:{UID}'
DEVICE = {'device_uid': UID, 'device_name': 'Wiese Süd', 'dynamic_info': {'signal': 3}}
ITEMS = ('E2', 'E3', 'E4')
GROUPS = (ITEMS[:2], ITEMS[2:])


class GroupedDispatchTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.addCleanup(logging.disable, logging.root.manager.disable)
        root = Path(scratch.name)
        self.queue = root / 'queue.sqlite3'
        self.config = root / 'config.toml'
        self.media = root / 'media'
        self.media.mkdir()
        self.now = START
        self.first_duration = 0
        self.server_limit = None
        self.attempts = []
        self.wire = []
        self.cycles = 0
        self.serial = count(1)
        self.digests = {}
        self.write_config()
        with closing(open_queue(self.queue)) as db:
            init_intake(db, [KEY], START - 120)
        for index, item in enumerate(ITEMS):
            stamp = START - 90 + index * 10
            ingest_events(self.queue, KEY, [dict(uid=UID, itemid=item, et_utc=stamp, type=1)],
                          routes=load_profiles(self.config)[0].selected())
            original = self.media / f'{item}.jpg'
            pixels = random.Random(4200 + index).randbytes(128 * 96 * 3)
            Image.frombytes('RGB', (128, 96), pixels).save(original, 'JPEG', quality=85)
            details = digest_file(original, validate_original)
            self.digests[item] = details[0]
            record_download(self.queue, KEY, item, stamp, stamp, original, details)

        with closing(self.read_queue()) as db:
            profile, = load_profiles(self.config)[0].selected()
            rows = ready_rows(db, START - 120, START + 1, 4, camera_uid=KEY)
            self.assertEqual(tuple(row[1] for row in rows), ITEMS)
            self.prepared = [(row, prepare(row, load_original, self.build, profile.sender,
                                           profile.recipient, camera_name=profile.name,
                                           timezone=profile.timezone,
                                           observation=camera_observation(DEVICE, START))) for row in rows]
        self.single_sizes = tuple(self.group_size([item]) for item in self.prepared)
        self.pair_size = self.group_size(self.prepared[:2])
        self.triple_size = self.group_size(self.prepared)
        lower = max(self.pair_size, *self.single_sizes)
        self.cap = (lower + self.triple_size) // 2
        self.assertGreater(self.cap - lower, 4096)
        self.assertGreater(self.triple_size - self.cap, 4096)
        self.assertEqual(self.plan(self.cap), GROUPS)

    def write_config(self, limit=None):
        self.config.write_text(f'timezone = "{TIMEZONE}"\n' + '''[retention]
enabled = false
[smtp_pacing]
interval_seconds = 30
[[cameras]]
name = "dl04"
provider = "ucon"
uid = "synthetic-dl04"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.example.invalid"
security = "tls"
from = "sender@example.invalid"
to = "recipient@example.invalid"
mode = "grouped"
limit = 3
''' + (f'max_message_bytes = {limit}\n' if limit is not None else ''), encoding='utf-8')

    def read_queue(self):
        return sqlite3.connect(self.queue.as_uri() + '?mode=ro', uri=True)

    def build(self, sender, recipient, image, event, **kwargs):
        msg = build_message(sender, recipient, image, event, **kwargs)
        serial = next(self.serial)
        msg.replace_header('Date', 'Thu, 10 Dec 2026 08:00:00 GMT')
        msg.replace_header('Message-ID', f'<offline-{serial:04d}@example.invalid>')
        msg.set_boundary(f'===============S56{serial:016d}==')
        return msg

    def group_size(self, items):
        msg = grouped_message(items, 'dl04', timezone=TIMEZONE)
        wire = msg.as_bytes(policy=policy.SMTP)
        self.assertEqual(message_bytes(msg), len(wire))
        return len(wire)

    def plan(self, limit):
        batches, oversize = message_batches(self.prepared, 'grouped', camera_name='dl04', limit=limit,
                                            timezone=TIMEZONE)
        self.assertEqual(oversize, [])
        return tuple(tuple(row[1] for row in rows) for rows, _ in batches)

    def states(self):
        with closing(self.read_queue()) as db:
            return tuple(state for state, in db.execute('SELECT state FROM events ORDER BY et_utc'))

    def receipts(self):
        with closing(self.read_queue()) as db:
            if not table_exists(db, 'deliveries'):
                return []
            return db.execute('SELECT itemid,message_id,started_utc,accepted_utc '
                              'FROM deliveries ORDER BY itemid').fetchall()

    @contextmanager
    def connect(self, host, port, *, timeout, context):
        self.assertEqual((host, port, timeout, context.check_hostname), ('smtp.example.invalid', 465, 30, True))
        self.attempts.append(self.now)
        features = {} if self.server_limit is None else {'size': str(self.server_limit)}
        yield SimpleNamespace(ehlo_or_helo_if_needed=lambda: None, esmtp_features=features,
                              send_message=self.accept)

    def accept(self, msg):
        self.wire.append(msg.as_bytes(policy=policy.SMTP))
        if len(self.wire) == 1:
            self.now += self.first_duration
        return {}

    def worker(self):
        async def list_events(*_):
            self.cycles += 1
            return {'items': []}

        stdout = io.StringIO()
        with (redirect_stdout(stdout),
              patch('time.time', lambda: self.now),
              patch.object(trailcam_service, 'Pacer', partial(Pacer, clock=lambda: self.now * NANOSECONDS)),
              patch('ucon_trailcam_smtp.cloud_api.open_session', return_value=(ProviderSession('ucon', {}, 'https://portal-uni-acc.ubiam.com'), [DEVICE])),
              patch('ucon_trailcam_smtp.cloud_api.list_cloud_events', side_effect=list_events),
              patch('ucon_trailcam_smtp.ucon_auth.read_credentials', return_value=('fixture', 'fixture')),
              patch('ucon_trailcam_smtp.camera_smtp.read_secret_values', return_value={}),
              patch('ucon_trailcam_smtp.mail_message.build_message', self.build),
              patch('httpx.AsyncClient'),
              patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP', side_effect=AssertionError('unexpected SMTP route')),
              patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP_SSL', side_effect=self.connect)):
            code = trailcam_service.main(['--config', str(self.config), '--queue-db', str(self.queue),
                                          '--output-dir', str(self.media), '--cycles', '1', '--send'])
        return code, stdout.getvalue()

    def assert_worker_succeeds(self):
        code, output = self.worker()
        self.assertEqual(code, 0, output)
        return output

    def assert_attachments(self, wire, items):
        sizes = {ITEMS[:2]: self.pair_size, ITEMS[2:]: self.single_sizes[2]}
        message = BytesParser(policy=policy.default).parsebytes(wire)
        self.assertEqual(len(wire), sizes[items])
        self.assertEqual([(part.get_content_type(), part.get_filename(),
                           hashlib.sha256(part.get_payload(decode=True)).hexdigest())
                          for part in message.iter_attachments()],
                         [('image/jpeg', f'{item}.jpg', self.digests[item]) for item in items])
        body = message.get_body(preferencelist=('plain',)).get_content().splitlines()
        self.assertEqual(body[0], mail_heading())
        self.assertEqual(body.count(mail_heading()), 1)
        self.assertEqual(body.count('Kamera (UBIA): Wiese Süd'), len(items))
        capture_times = [f'10.12.2026 02:58:{30 + ITEMS.index(item) * 10:02d} EST' for item in items]
        self.assertEqual([line for line in body if line.startswith('Aufnahme (UBIA): ')],
                         ['Aufnahme (UBIA): ' + when.replace(' ', ', ', 1) for when in capture_times])
        subject_times = ' bis '.join(capture_times) if len(items) > 1 else capture_times[0]
        self.assertTrue(message['Subject'].endswith(subject_times))
        signal_lines = [line for line in body if line.startswith('Empfang: UBIA-Signalwert 3 · Stand ')]
        self.assertEqual(len(signal_lines), len(items))
        self.assertTrue(all(line.endswith(' EST') for line in signal_lines))
        self.assertEqual([line for line in body if line.startswith('UBIA-Bild-ID: ')],
                         [f'UBIA-Bild-ID: {item}' for item in items])
        return str(message['Message-ID'])

    def assert_acceptances(self, groups):
        receipts = {}
        for item, mid, start, accepted in self.receipts():
            self.assertIsNotNone(accepted)
            self.assertGreaterEqual(accepted, start)
            receipts.setdefault(mid, []).append(item)
        self.assertEqual(len(self.wire), len(groups))
        for wire, items in zip(self.wire, groups):
            mid = self.assert_attachments(wire, items)
            self.assertEqual(tuple(receipts.pop(mid)), items)
        self.assertFalse(receipts)

    def test_preview_uses_full_mime_and_leaves_queue_unchanged(self):
        default, = load_profiles(self.config)[0].selected()
        self.assertEqual(default.max_message_bytes, 10_485_760)
        self.assertEqual(self.plan(default.max_message_bytes), (ITEMS,))
        self.write_config(self.cap)
        profile, = load_profiles(self.config)
        before = self.queue.read_bytes()
        log = []
        with closing(self.read_queue()) as db:
            self.assertEqual(route_batch(db, [profile], START - 120, START + 1,
                                         load_image=load_original, build_message=self.build,
                                         send_message=self.connect, emit=log.append), 0)
        self.assertIn('SMTP plan: mode=grouped, messages=2, images=3', log)
        self.assertEqual([line for line in log if line.startswith('SMTP message:')],
                         ['SMTP message: attachments=2', 'SMTP message: attachments=1'])
        self.assertEqual(self.queue.read_bytes(), before)
        self.assertEqual(self.states(), ('downloaded',) * 3)
        self.assertEqual((self.attempts, self.receipts()), ([], []))

    def test_fast_acceptance_leaves_only_last_original_until_pacing_is_due(self):
        self.write_config(self.cap)
        self.first_duration = 1
        self.assertIn('remaining originals deferred', self.assert_worker_succeeds())
        self.assertEqual(self.states(), ('sent', 'sent', 'downloaded'))
        self.assert_acceptances(GROUPS[:1])
        first_receipts = self.receipts()
        self.assertEqual([row[2:] for row in first_receipts], [(START, START + 1)] * 2)
        self.now = START + 29
        self.assertIn('images deferred', self.assert_worker_succeeds())
        self.assertEqual(self.attempts, [START])
        self.assertEqual(self.receipts(), first_receipts)
        self.now = START + 30
        self.assert_worker_succeeds()
        self.now = START + 60
        self.assert_worker_succeeds()
        self.assertEqual(self.states(), ('sent',) * 3)
        self.assertEqual(self.receipts()[:2], first_receipts)
        self.assertEqual(self.receipts()[2][2:], (START + 30, START + 30))
        self.assertEqual((self.attempts, self.cycles), ([START, START + 30], 4))
        self.assert_acceptances(GROUPS)

    def test_slow_acceptance_still_requires_a_second_worker_round(self):
        self.write_config(self.cap)
        self.first_duration = 31
        self.assert_worker_succeeds()
        self.assertEqual(self.cycles, 1)
        self.assertEqual(self.states(), ('sent', 'sent', 'downloaded'))
        self.assert_acceptances(GROUPS[:1])
        self.assert_worker_succeeds()
        self.assertEqual(self.states(), ('sent',) * 3)
        self.assert_acceptances(GROUPS)
        first_receipts = self.receipts()
        self.assertEqual([row[2:] for row in first_receipts],
                         [(START, START + 31)] * 2 + [(START + 31, START + 31)])
        self.now = START + 61
        self.assert_worker_succeeds()
        self.assertEqual(self.receipts(), first_receipts)
        self.assertEqual((self.attempts, self.cycles), ([START, START + 31], 3))
        self.assert_acceptances(GROUPS)

    def test_size_advertisement_defers_without_submission_then_splits(self):
        self.server_limit = self.cap
        self.assertIn('remaining originals deferred', self.assert_worker_succeeds())
        self.assertEqual(self.attempts, [START])
        self.assertEqual((self.wire, self.receipts()), ([], []))
        self.assertEqual(self.states(), ('downloaded',) * 3)
        profile, = load_profiles(self.config)[0].selected()
        with closing(self.read_queue()) as db, patch('time.time', lambda: self.now):
            self.assertEqual(db.execute('SELECT COUNT(*) FROM delivery_routes').fetchone(), (0,))
            self.assertEqual(effective_limit(db, KEY, profile.route(), profile.max_message_bytes), self.cap)
            self.assertEqual(effective_limit(db, KEY, profile.route(), self.cap - 1), self.cap - 1)
            self.assertIsNone(db.execute('SELECT 1 FROM smtp_retries').fetchone())
        self.now = START + 30
        self.assert_worker_succeeds()
        self.assertEqual(self.states(), ('sent', 'sent', 'downloaded'))
        self.now = START + 60
        self.assert_worker_succeeds()
        self.assertEqual(self.states(), ('sent',) * 3)
        self.assertEqual(self.attempts, [START, START + 30, START + 60])
        self.assert_acceptances(GROUPS)

    def test_receipt_write_failure_keeps_message_group_blocked_after_restart(self):
        self.write_config(self.cap)
        self.first_duration = 31
        from ucon_trailcam_smtp.automatic_receipts import mark_accepted

        def fail_commit(*args):
            mark_accepted(*args)
            raise sqlite3.OperationalError('fixture receipt write failed')

        with patch('ucon_trailcam_smtp.queue_smtp.mark_accepted', side_effect=fail_commit):
            code, output = self.worker()
        self.assertEqual(code, 1, output)
        self.assertIn('SMTP acceptance not committed', output)
        self.assertEqual(self.states(), ('uncertain', 'uncertain', 'downloaded'))
        wire, = self.wire
        mid = self.assert_attachments(wire, ITEMS[:2])
        before = self.receipts()
        self.assertEqual(before, [('E2', mid, START, None), ('E3', mid, START, None)])

        inspection = io.StringIO()
        with redirect_stdout(inspection):
            code = trailcam_service.main(['resolve', '--config', str(self.config), '--queue-db', str(self.queue),
                                          '--camera', 'dl04', '--kind', 'automatic'])
        self.assertEqual(code, 0, inspection.getvalue())
        self.assertIn('automatic unresolved events=2', inspection.getvalue())
        self.assertIn(mid, inspection.getvalue())
        self.assertIn('images=2', inspection.getvalue())
        self.assertEqual(self.receipts(), before)
        self.now = START + 31
        code, output = self.worker()
        self.assertEqual(code, 1, output)
        self.assertIn('blocked by uncertain delivery', output)
        self.assertEqual(self.attempts, [START])
        self.assertEqual(self.receipts(), before)
        self.assertEqual(self.states(), ('uncertain', 'uncertain', 'downloaded'))
