"""Verify synthetic delivery copies at the MIME, routing and SQLite boundaries."""
import hashlib
import json
import tempfile
import unittest
from tests.route_fixtures import camera
from contextlib import closing, redirect_stdout
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from io import StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from tests.test_image_footer import original
from ucon_trailcam_smtp import automatic_receipts, camera_smtp
from ucon_trailcam_smtp.camera_smtp import load_profiles, route_batch
from ucon_trailcam_smtp.camera_telemetry import CameraObservation, record_history
from ucon_trailcam_smtp.cloud_image import validate_original
from ucon_trailcam_smtp.download_retry import init_retry
from ucon_trailcam_smtp.event_queue import ingest_events, open_queue
from ucon_trailcam_smtp.image_footer import FooterLine, delivery_copy
from ucon_trailcam_smtp.mail_message import build_message, load_original
from ucon_trailcam_smtp.queue_download import digest_file, record_download
from ucon_trailcam_smtp.service_download import plan_download
from ucon_trailcam_smtp.smtp_size import effective_limit, message_bytes
from ucon_trailcam_smtp.smtp_transport import SMTPSizeLimit


CAMERA = """[[cameras]]
name = "Wald_1"
provider = "ucon"
uid = "first"
[cameras.download]
reader = "native"
camera_timezone = "Europe/Berlin"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.example.invalid"
from = "sender@example.invalid"
to = "recipient@example.invalid"
"""


class FooterDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = self.root / 'queue.sqlite3'
        self.config = self.root / 'config.toml'
        self.config.write_text('timezone = "UTC"\n' + CAMERA + '[cameras.image_footer]\nenabled = true\n'
                               + CAMERA.replace('Wald_1', 'Wald_2').replace('first', 'second')
                               + '[cameras.image_footer]\nenabled = false\n')
        self.first, self.second = (p.routes[0] for p in load_profiles(self.config))
        self.db = self.enterContext(closing(open_queue(self.queue)))
        init_retry(self.db)
        self.sent = Mock()
        self.log = []

    def add(self, ident, stamp, battery=None, *, uid='first', size=(640, 480), orientation=1):
        key = f'ucon:{uid}'
        event = dict(uid=uid, itemid=ident, et_utc=stamp, battery=battery, type=1)
        ingest_events(self.queue, key, [event], routes=[self.first if uid == "first" else self.second])
        path = self.root / f'{ident}.jpg'
        path.write_bytes(original(size, orientation=orientation)[0])
        details = digest_file(path, validate_original)
        record_download(self.queue, key, ident, stamp, stamp - 1, path, details)
        return path

    def route(self, *profiles, send=True, build=build_message, observations=None):
        return route_batch(self.db, [camera(p) for p in profiles or [self.first]], 1, 1000, send_enabled=send,
                           load_image=load_original, build_message=build, send_message=self.sent,
                           environ={}, emit=self.log.append, observations=observations)

    def states(self):
        return dict(self.db.execute('SELECT itemid,state FROM events'))

    def receipt(self, ident):
        raw, = self.db.execute('SELECT route_json FROM delivery_routes WHERE itemid=?', (ident,)).fetchone()
        return json.loads(raw)

    def test_manual_sender_routes_one_copy_and_one_byte_identical_original(self):
        a = self.add('a', 100, 87)
        b = self.add('b', 200, uid='second', orientation=6)
        record_history(self.db, ['ucon:first'], [{'device_uid': 'first', 'dynamic_info': {'signal': 3}}], 900)
        record_history(self.db, ['ucon:second'], [{'device_uid': 'second', 'dynamic_info': {'signal': 4}}], 950)
        before = (a.read_bytes(), b.read_bytes())
        args = ['camera_smtp.py', '--config', str(self.config), '--queue-db', str(self.queue),
                '--day', '1970-01-01', '--tz', 'UTC', '--send', '--camera', 'Wald_1']
        with (patch('sys.argv', args), redirect_stdout(StringIO()),
              patch.object(camera_smtp, 'read_secret_values', return_value={}),
              patch('ucon_trailcam_smtp.mail_message.send_message', self.sent),
              patch('ucon_trailcam_smtp.smtp_pacing.time.time_ns', return_value=10**12) as clock):
            self.assertEqual(camera_smtp.main(), 0)
            args[-1] = "Wald_2"
            clock.return_value += 60 * 10**9
            self.assertEqual(camera_smtp.main(), 0)
        self.assertEqual(self.sent.call_count, 2)
        for path, call in zip((a, b), self.sent.call_args_list, strict=True):
            wire = call.args[0].as_bytes(policy=policy.SMTP)
            msg = BytesParser(policy=policy.default).parsebytes(wire)
            body = msg.get_body().get_content()
            attachment, = msg.iter_attachments()
            self.assertEqual((attachment.get_content_type(), attachment.get_filename()),
                             ('image/jpeg', path.name))
            data = attachment.get_payload(decode=True)
            _, w, h = validate_original(data)
            self.assertIn(f'Bild: {w} × {h} Pixel', body)
            self.assertIn('Dateigröße: ' + f'{len(data):,}'.replace(',', '.') + ' Bytes', body)
            self.assertIn('MD5 des Anhangs: ' + hashlib.md5(data, usedforsecurity=False).hexdigest(), body)
            if path == a:
                self.assertIn('Bildquelle: Kopie des SD-Originals mit Fußzeile', body)
                self.assertIn('Fußzeile: Wald_1 | BAT 87% | SIG 3 | 01.01.1970 01:01:40 MEZ', body)
                self.assertIn('Empfang: UBIA-Signalwert 3 · Stand 01.01.1970, 00:15:00 UTC', body)
                self.assertIn('Aufnahme (UBIA): 01.01.1970, 00:01:40 UTC', body)
                self.assertEqual((w, h), (640, 512))
                self.assertNotEqual(data, before[0])
                receipt = self.receipt('a')['image_footer']
                self.assertEqual(receipt['timezone'], 'Europe/Berlin')
                self.assertEqual(receipt['attachments'][0]['signal_observed_utc'], 900)
                self.assertEqual(receipt['attachments'][0]['sha256'], hashlib.sha256(data).hexdigest())
            else:
                self.assertNotIn('Fußzeile', body)
                self.assertIn('Empfang: UBIA-Signalwert 4', body)
                self.assertEqual(hashlib.sha256(data).digest(), hashlib.sha256(before[1]).digest())
                self.assertLessEqual(self.second.route().items(), self.receipt('b').items())
        self.assertEqual((a.read_bytes(), b.read_bytes()), before)

    def test_latest_observation_wins_without_reusing_an_older_code_or_another_camera(self):
        self.add('a', 100, 15)
        self.add('b', 200, uid='second')
        profile = replace(self.second, image_footer=self.first.image_footer)
        record_history(self.db, ['ucon:first'], [{'device_uid': 'first', 'dynamic_info': {'signal': 5}}], 600)
        record_history(self.db, ['ucon:second'], [{'device_uid': 'second', 'dynamic_info': {}}], 800)
        current = {'ucon:first': CameraObservation('Cloud name', 2, 700),
                   'ucon:second': CameraObservation('Other', 4, 750)}
        self.assertEqual(self.route(self.first, profile, observations=current), 0)
        self.assertEqual(self.sent.call_count, 2)
        a, b = [call.args[0].get_body().get_content() for call in self.sent.call_args_list]
        self.assertIn('Fußzeile: Wald_1 | BAT 15% | SIG 2 | ', a)
        self.assertIn('Empfang: UBIA-Signalwert 2 · Stand 01.01.1970, 00:11:40 UTC', a)
        self.assertIn('Fußzeile: Wald_2 | BAT - | SIG - | ', b)
        self.assertIn('Empfang: unbekannt', b)
        for ident, code, observed in (('a', 2, 700), ('b', None, None)):
            entry, = self.receipt(ident)['image_footer']['attachments']
            self.assertEqual((entry['signal'], entry['signal_observed_utc']), (code, observed))

    def test_group_uses_each_event_and_one_resolvable_route_snapshot(self):
        paths = [self.add('a', 100, 0), self.add('b', 200, '98')]
        record_history(self.db, ['ucon:first'], [{'device_uid': 'first', 'dynamic_info': {'battery': 99, 'signal': 0}}], 900)
        profile = replace(self.first, mode='grouped')
        before = self.db.serialize()
        self.assertEqual(self.route(profile, send=False), 0)
        self.assertEqual(self.db.serialize(), before)
        self.sent.assert_not_called()
        self.sent.side_effect = TimeoutError
        self.assertEqual(self.route(profile), 1)
        msg = self.sent.call_args.args[0]
        body = msg.get_body().get_content()
        lines = [FooterLine('Wald_1', 0, 0, '01.01.1970 01:01:40 MEZ'),
                 FooterLine('Wald_1', None, 0, '01.01.1970 01:03:20 MEZ')]
        expected = ['Wald_1 | BAT 0% | SIG 0 | 01.01.1970 01:01:40 MEZ',
                    'Wald_1 | BAT - | SIG 0 | 01.01.1970 01:03:20 MEZ']
        self.assertEqual([line.removeprefix('Fußzeile: ') for line in body.splitlines()
                          if line.startswith('Fußzeile: ')], expected)
        self.assertIn('Akku bei Aufnahme: -', body)
        self.assertEqual(self.receipt('a'), self.receipt('b'))
        evidence = self.receipt('a')['image_footer']['attachments']
        for part, path, line, entry in zip(msg.iter_attachments(), paths, lines, evidence, strict=True):
            data = part.get_payload(decode=True)
            self.assertEqual(data, delivery_copy(load_original(path), line)[0])
            self.assertEqual(part.get_filename(), path.name)
            self.assertEqual(entry, dict(itemid=path.stem, text=line.text, size=len(data),
                                         signal=0, signal_observed_utc=900,
                                         width=640, height=512, sha256=hashlib.sha256(data).hexdigest()))
        self.assertEqual(self.route(profile), 1)
        group, = automatic_receipts.list_uncertain(self.db, 'ucon:first')
        self.assertEqual(automatic_receipts.resolve_uncertain(
            self.db, group, 'accepted', group.started_utc, 'synthetic'), 2)
        self.assertEqual(self.route(profile), 0)
        self.sent.assert_called_once()

    def test_size_hold_after_encoding_and_later_photo_remains_eligible(self):
        a = self.add('a', 100, 100, size=(1280, 720))
        self.add('b', 200, 80)
        raw = a.read_bytes()
        # The unlabelled message would fit, even with full transfer encoding.
        original_message = build_message(self.first.sender, self.first.recipient, load_original(a),
                                         dict(itemid='a', type=1, battery=100, et_utc=100),
                                         camera_name=self.first.name, sd_original=True)
        limit = message_bytes(original_message) + 1024
        profile = replace(self.first, mode='grouped', max_message_bytes=limit)
        self.assertEqual(self.route(profile), 0)
        self.assertEqual(self.states(), {'a': 'smtp_oversize', 'b': 'sent'})
        self.assertEqual(a.read_bytes(), raw)
        self.sent.assert_called_once()
        self.assertLessEqual(message_bytes(self.sent.call_args.args[0]), limit)
        item, = self.receipt('b')['image_footer']['attachments']
        self.assertEqual(item['itemid'], 'b')
        self.assertEqual(self.route(profile), 0)
        self.sent.assert_called_once()

    def test_smaller_advertised_limit_resplits_the_rendered_group(self):
        self.add('a', 100, 90)
        self.add('b', 200, 70)
        profile = replace(self.first, mode='grouped')
        self.sent.side_effect = [SMTPSizeLimit(32000), None, None]
        self.assertEqual(self.route(profile), 0)
        sizes = [message_bytes(call.args[0]) for call in self.sent.call_args_list]
        self.assertEqual(len(sizes), 3)
        self.assertGreater(sizes[0], 32000)
        self.assertLessEqual(max(sizes[1:]), 32000)
        self.assertEqual(effective_limit(self.db, 'ucon:first', profile.route(), 40000), 32000)
        self.assertEqual(self.states(), {'a': 'sent', 'b': 'sent'})
        for ident in ('a', 'b'):
            entry, = self.receipt(ident)['image_footer']['attachments']
            self.assertEqual(entry['itemid'], ident)

    def test_receipt_mismatch_precedes_rendering(self):
        path = self.add('a', 100)
        path.write_bytes(original(background='black')[0])
        with patch('ucon_trailcam_smtp.image_footer.delivery_copy') as render:
            self.assertEqual(self.route(), 1)
            render.assert_not_called()
        self.sent.assert_not_called()
        self.assertEqual(self.states(), {'a': 'downloaded'})

    def test_substituted_mime_copy_and_nonstandard_orientation_never_send(self):
        path = self.add('a', 100)
        self.add('b', 200, uid='second', orientation=6)

        def substitute(sender, recipient, image, *args, **kwargs):
            return build_message(sender, recipient, load_original(path), *args, **kwargs)

        self.assertEqual(self.route(build=substitute), 1)
        self.assertIn('category=footer_validation', '\n'.join(self.log))
        self.assertEqual(self.route(replace(self.second, image_footer=self.first.image_footer)), 1)
        self.assertIn('category=footer_orientation', '\n'.join(self.log))
        self.sent.assert_not_called()
        self.assertEqual(self.states(), {'a': 'downloaded', 'b': 'downloaded'})
        self.assertIsNone(self.db.execute('SELECT 1 FROM deliveries').fetchone())
        self.assertIsNone(plan_download(self.db, 'ucon:first', 500, 3))
