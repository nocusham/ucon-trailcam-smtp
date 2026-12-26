import json
import unittest
from tests.route_fixtures import camera
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock
from PIL import Image
import hashlib

from tests import test_queue_smtp
from ucon_trailcam_smtp.camera_smtp import Destination, load_profiles, route_batch, warn_shared_revierwelt
from ucon_trailcam_smtp.queue_smtp import DeliveryError, process, ready_rows


class CameraRoutingTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_queue_smtp.QueueSMTPTests()
        self.fixture.setUp(split=True)
        self.addCleanup(self.fixture.doCleanups)
        self.db = self.fixture.db
        self.second_path = Path(self.fixture.tmp.name) / 'second.jpg'
        Image.new('RGB', (12, 8), 'red').save(self.second_path, 'JPEG')
        payload = self.second_path.read_bytes()
        self.db.execute("UPDATE downloads SET path=?,sha256=?,size=? WHERE itemid='b'",
                        (str(self.second_path), hashlib.sha256(payload).hexdigest(), len(payload)))
        self.db.commit()
        self.a = Destination('one', 'own', True, 'smtp.one.invalid', 587, 'starttls',
                        's@one.invalid', 'r@example.invalid', 'user1', 'PASS1', 'single', 3, 'primary')
        self.b = Destination('two', 'second', True, 'smtp.two.invalid', 465, 'tls',
                        's@two.invalid', 'r@example.invalid', 'user2', 'PASS2', 'grouped', 3, 'primary')

    def build(self, sender, recipient, image, event, **kwargs):
        msg = self.fixture.build(sender, recipient, image, event, **kwargs)
        msg['From'] = sender
        msg['To'] = recipient
        return msg

    def route(self, profiles, send, **kwargs):
        return route_batch(self.db, [camera(p) for p in profiles], 1, 400, load_image=self.fixture.load,
                           build_message=self.build, send_message=send,
                           emit=lambda _: None, **kwargs)

    def test_scoped_routing_and_receipt(self):
        send = Mock()
        self.assertEqual(self.route([self.b, self.a], send, send_enabled=True,
                                    environ={'PASS1': 'a', 'PASS2': 'b'}), 0)
        self.assertEqual(send.call_count, 2)
        for call, p, secret in zip(send.call_args_list, [self.b, self.a], ['b', 'a']):
            msg, host, port, security, user, password = call.args
            self.assertEqual((host, port, security, user, password),
                             (p.host, p.port, p.security, p.username, secret))
            self.assertEqual(str(msg['From']), p.sender)
            self.assertEqual(str(msg['To']), p.recipient)
            expected_subject = ('UCON two - 1 Originalbild - 01.01.1970 01:03:20 MEZ'
                                if p.uid == 'second' else 'UCON one - 01.01.1970 01:01:40 MEZ')
            self.assertEqual(str(msg['Subject']), expected_subject)
            attachment, = msg.iter_attachments()
            expected = self.second_path if p.uid == 'second' else self.fixture.path
            self.assertEqual(attachment.get_payload(decode=True), expected.read_bytes())
            snapshot, = self.db.execute('SELECT route_json FROM delivery_routes WHERE camera_uid=?', (p.queue_key,)).fetchone()
            self.assertLessEqual(p.route().items(), json.loads(snapshot).items())
            self.assertNotIn('password', snapshot)

    def test_unknown_disabled_and_preview(self):
        send = Mock()
        self.assertEqual(self.route([self.a, replace(self.b, enabled=False)], send), 0)
        send.assert_not_called()
        self.assertEqual(self.fixture.states(), ['downloaded', 'downloaded', 'pending'])
        self.route([self.a], send, send_enabled=True, environ={'PASS1': 'a'})
        self.assertEqual(self.fixture.states(), ['sent', 'downloaded', 'pending'])
        self.route([self.a], send, preview_sent=True)
        self.assertEqual(send.call_count, 1)

    def test_automatic_capture_window_excludes_old_smtp_rows(self):
        from ucon_trailcam_smtp.media_retention import capture_cutoff
        now = 90 * 86400 + 200
        send = Mock()
        self.assertEqual(route_batch(
            self.db, [camera(self.a), camera(self.b)], capture_cutoff(now), now + 1,
            load_image=self.fixture.load, build_message=self.build,
            send_message=send, send_enabled=True, environ={'PASS2':'b'},
            emit=lambda _: None), 0)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(send.call_args.args[1], self.b.host)
        self.assertEqual(self.fixture.states(), ['downloaded', 'sent', 'pending'])

    def test_delivery_uses_toml_message_limits(self):
        held = self.fixture.pad_original('a', 8 * 1024 * 1024)
        self.fixture.pad_original('b', 8 * 1024 * 1024)
        path = Path(self.fixture.tmp.name) / 'profiles.toml'
        path.write_text('''[[cameras]]
name = "one"
provider = "ucon"
uid = "own"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.one.invalid"
from = "s@example.invalid"
to = "r@example.invalid"

[[cameras]]
name = "two"
provider = "ucon"
uid = "second"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.two.invalid"
from = "s@example.invalid"
to = "r@example.invalid"
max_message_bytes = 12582912
''')
        profiles = [p.routes[0] for p in load_profiles(path)]
        self.assertEqual([p.max_message_bytes for p in profiles], [10_485_760, 12_582_912])
        send = Mock()
        self.assertEqual(self.route(profiles, send, send_enabled=True, environ={}), 0)
        send.assert_called_once()
        self.assertEqual(send.call_args.args[1], 'smtp.two.invalid')
        self.assertEqual(self.fixture.states(), ['smtp_oversize', 'sent', 'pending'])
        self.assertTrue(held.is_file())
        self.assertEqual(self.db.execute('SELECT itemid FROM deliveries WHERE accepted_utc IS NOT NULL').fetchall(),
                         [('b',)])

    def test_paced_global_oldest_and_deferral(self):
        from ucon_trailcam_smtp.smtp_pacing import Pacer, NANOSECONDS
        now = 100 * NANOSECONDS
        pacer = Pacer(self.db, clock=lambda: now)
        send = Mock()
        options = dict(send_enabled=True, environ={'PASS1':'a', 'PASS2':'b'}, pacer=pacer)
        self.assertEqual(self.route([self.b, self.a], send, **options), 0)
        self.assertEqual(send.call_args.args[1], self.a.host)
        self.assertEqual(self.fixture.states(), ['sent','downloaded','pending'])
        self.assertEqual(self.route([self.b, self.a], send, **options), 0)
        self.assertEqual(send.call_count, 1)
        now += 30 * NANOSECONDS
        self.assertEqual(self.route([self.b, self.a], send, **options), 0)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(self.fixture.states(), ['sent','sent','pending'])

    def test_missing_password_stops_before_any_send(self):
        send = Mock()
        with self.assertRaises(DeliveryError):
            self.route([self.a, self.b], send, send_enabled=True, environ={'PASS1': 'a'})
        send.assert_not_called()
        self.assertEqual(self.fixture.states(), ['downloaded', 'downloaded', 'pending'])

    def test_uncertain_other_camera_does_not_block(self):
        self.db.execute("UPDATE events SET state='uncertain' WHERE itemid='a'")
        self.db.execute("UPDATE event_routes SET state='uncertain' WHERE itemid='a'")
        self.db.commit()
        send = Mock()
        self.assertEqual(self.route([self.a, self.b], send, send_enabled=True, environ={'PASS2': 'b'}), 1)
        self.assertEqual(send.call_count, 1)
        self.assertEqual(self.fixture.states(), ['uncertain', 'sent', 'pending'])

    def test_mixed_rows_refused_even_single_mode(self):
        with self.assertRaises(DeliveryError):
            process(self.db, ready_rows(self.db, 1, 400, 3), load_image=self.fixture.load,
                    build_message=self.fixture.build, sender=self.a.sender, recipient=self.a.recipient)

    def test_config_validation(self):
        path = Path(self.fixture.tmp.name) / 'profiles.toml'

        def route(name, recipient, mode='single'):
            return f'''[[cameras.smtp_routes]]
name = "{name}"
host = "smtp.example.invalid"
from = "s@example.invalid"
to = "{recipient}"
mode = "{mode}"
'''

        def entry(name, uid, recipient, mode='single'):
            return f'''[[cameras]]
name = "{name}"
provider = "ucon"
uid = "{uid}"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
''' + route('primary', recipient, mode)

        first = entry('one', 'a', 'a@revierwelt.de')
        path.write_text(first + entry('two', 'b', 'r@example.invalid', 'grouped'))
        self.assertEqual([p.routes[0].mode for p in load_profiles(path)], ['single', 'grouped'])
        second = entry('two', 'b', 'A@revierwelt.de')
        path.write_text(first + second)
        logs = []
        warn_shared_revierwelt(load_profiles(path), emit=logs.append)
        self.assertEqual(logs, ['WARNING: Shared Revierwelt recipient configured across cameras: '
                                'one/primary, two/primary. Deliveries will appear under the same Revierwelt device.'])
        duplicate = route('other', 'A@revierwelt.de')
        for enabled in ('true', 'false'):
            path.write_text(first + duplicate + f'enabled = {enabled}\n')
            with self.assertRaisesRegex(DeliveryError, 'Duplicate SMTP recipient'):
                load_profiles(path)
        for bad in (first + entry('two', 'a', 'r@example.invalid'),
                    entry('one', 'a', 'a@revierwelt.de', 'grouped'),
                    entry('one', 'a', 'a@x.invalid,b@x.invalid'),
                    first + 'password = "secret"\n'):
            path.write_text(bad)
            with self.assertRaises(DeliveryError):
                load_profiles(path)

    def test_shared_warning_only_includes_active_revierwelt_routes(self):
        first = camera(replace(self.a, recipient='a@revierwelt.de'))
        other = replace(self.b, route_name='portal', mode='single', recipient='A@REVIERWELT.DE')
        disabled = replace(camera(other), enabled=False)
        paused = camera(self.b, replace(other, enabled=False))
        emit = Mock()
        for profiles in ([first, disabled], [first, paused], [camera(self.a), camera(self.b)]):
            warn_shared_revierwelt(profiles, emit=emit)
        emit.assert_not_called()

    def test_shared_warning_groups_follow_configuration_order(self):
        first = replace(self.a, recipient='b@revierwelt.de')
        second = replace(self.a, route_name='other', recipient='a@revierwelt.de')
        peer = replace(self.b, mode='single', recipient='A@REVIERWELT.DE')
        third = replace(first, name='three', uid='third')
        profiles = [camera(first, second), camera(peer), camera(third)]
        logs = []
        warn_shared_revierwelt(profiles, emit=logs.append)
        self.assertEqual(len(logs), 2)
        self.assertIn('one/primary, three/primary', logs[0])
        self.assertIn('one/other, two/primary', logs[1])
        self.assertNotIn('@', ''.join(logs))
        selected = []
        warn_shared_revierwelt(profiles, camera='two', emit=selected.append)
        self.assertEqual(selected, logs[1:])

    def test_public_revierwelt_password_and_exclusive_source(self):
        path = Path(self.fixture.tmp.name) / 'profiles.toml'
        config = '''[[cameras]]
name = "one"
provider = "ucon"
uid = "own"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.revierwelt.de"
port = 5025
from = "s@example.invalid"
to = "r@revierwelt.de"
username = "cam@revierwelt.de"
password = "mail"
'''
        path.write_text(config)
        p, = load_profiles(path)[0].selected()
        self.assertEqual(p.password, 'mail')
        self.assertNotIn('password', p.route())
        self.assertNotIn('mail\'', repr(p).split('password_env=')[1])
        send = Mock()
        # A previously planned mailbox cannot be repointed to the public relay.
        with self.assertRaisesRegex(ValueError, 'new route name'):
            self.route([p], send, send_enabled=True, environ={})
        self.db.execute("UPDATE smtp_route_bindings SET recipient_key=? WHERE camera_uid='ucon:own'", (p.recipient,))
        self.db.execute("UPDATE events SET plan_json=? WHERE camera_uid='ucon:own'", (json.dumps({'primary':p.recipient}),))
        self.db.commit()
        self.assertEqual(self.route([p], send, send_enabled=True, environ={}), 0)
        self.assertEqual(send.call_args.args[-1], 'mail')
        for bad in (config + 'password_env = "PASS1"\n',
                    config.replace('smtp.revierwelt.de', 'smtp.example.invalid'),
                    config.replace('password = "mail"', 'password = "secret"')):
            path.write_text(bad)
            with self.assertRaises(DeliveryError):
                load_profiles(path)

    def test_explicit_plaintext_profiles_and_startup_warning(self):
        from ucon_trailcam_smtp.camera_smtp import warn_plaintext
        path = Path(self.fixture.tmp.name) / 'profiles.toml'
        config = '''[[cameras]]
name = "fixture"
provider = "ucon"
uid = "own"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.revierwelt.de"
security = "none"
port = 5025
from = "s@example.invalid"
to = "r@revierwelt.de"
'''
        public = config + 'username = "cam@revierwelt.de"\npassword = "mail"\n'
        for value in (config, public):
            path.write_text(value)
            logger = Mock()
            warn_plaintext(load_profiles(path), emit=logger)
            logger.assert_called_once()
            self.assertIn('TLS or STARTTLS', logger.call_args.args[0])
        path.write_text(config + 'username = "private-user"\npassword_env = "PASS"\n')
        with self.assertRaisesRegex(DeliveryError, 'Private SMTP credentials require'):
            load_profiles(path)

    def test_camera_password_loaded_from_file(self):
        path = Path(self.fixture.tmp.name) / '.env'
        path.write_text('PASS1=local-secret\n')
        path.chmod(0o600)
        from unittest.mock import patch
        import os
        send = Mock()
        with patch.dict(os.environ, {'UCON_SECRETS_FILE': str(path)}, clear=True):
            self.assertEqual(self.route([self.a], send, send_enabled=True), 0)
        self.assertEqual(send.call_args.args[-1], 'local-secret')
