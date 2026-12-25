"""One native card comparison using a generated HD image and synthetic KCP peer."""
import hashlib
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import patch

from tools import dl04_original as tool

from .dl04_fixture import OriginalFixture
from .test_dl04_original import HD, NAME, PREVIEW, STAMP, jpeg
from .test_dl04_relay import CONV, PASSWORD
from .test_dl04_sd import page
from .test_dl04_session_probe import PRIVATE


class OriginalProbeTests(OriginalFixture, unittest.TestCase):
    def invoke_photo(self, *, live=True, answer='START', expected=2):
        history = self.run_dir / 'timeline.private.json'
        history.write_text(json.dumps(self.history))
        original = history.read_bytes()
        out, err = StringIO(), StringIO()
        with patch('builtins.input', return_value=answer) as prompt, redirect_stdout(out), redirect_stderr(err):
            code = tool.main(self.options + (['--live'] if live else []))
        self.assertEqual(err.getvalue(), '')
        self.assertEqual(history.read_bytes(), original)
        self.assertFalse(list(self.temp.iterdir()))
        for secret in (*PRIVATE.values(), PASSWORD, str(STAMP), NAME, str(self.home),
                       hashlib.md5(HD).hexdigest(), hashlib.sha256(HD).hexdigest()):
            self.assertNotIn(secret, out.getvalue())
        self.assertEqual(code, expected, out.getvalue())
        if not live:
            prompt.assert_not_called()
        return [json.loads(line) for line in out.getvalue().splitlines() if line.startswith('{')]

    def test_old_pair_option_refused_before_capture_or_login(self):
        with (patch.object(tool.record, 'launch') as launch, self.assertRaises(SystemExit),
              redirect_stderr(StringIO())):
            tool.main(self.options + ['--live', '--first', 'sdk'])
        launch.assert_not_called()
        self.assertFalse(self.requests)

    def test_default_preflight_and_cancel_have_no_online_access(self):
        preflight, = self.invoke_photo(live=False, expected=0)
        self.assertFalse(preflight['network'])
        self.assertTrue(preflight['card_hd_and_preview_checked'])
        self.invoke_photo(answer='', expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_offline_preflight_needs_no_secrets_but_live_requires_an_explicit_file(self):
        del self.options[:2]
        with patch.object(tool, 'read_secret_values', side_effect=AssertionError):
            preflight, = self.invoke_photo(live=False, expected=0)
            self.assertFalse(preflight['account_file_checked'])
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                tool.main(self.options + ['--live'])
        self.assertFalse(self.requests)

    def test_one_verified_read_and_reconciled_socket_counts(self):
        peer = self.first
        peer.stop_reply = [peer.before[0] + peer.before[1]]
        peer.files.insert(0, peer.files[0])
        _, report = self.invoke_photo()
        self.assertTrue(report['against_card_hd']['equal'])
        self.assertEqual(self.requests, ['/api/v3/login', '/api/v2/user/device_list'])
        self.assertEqual(self.directories, 1)
        self.assertEqual(self.udp.call_count, 1)
        self.assertEqual(peer.operations, [960, 8474, 0, 256, 960, 260, 262])
        attempt = report['attempt']
        stats = attempt['measurements']
        self.assertEqual(stats['number'], 1)
        self.assertEqual(stats['reader'], report['reader'])
        self.assertEqual(stats['verified_bytes'], len(HD))
        self.assertEqual(stats['blocks'], (len(HD) + 1199) // 1200)
        self.assertEqual(stats['repeats'], 1)
        self.assertEqual(stats['before_stop'], {'frames': 1, 'payload_bytes': 24})
        self.assertEqual(stats['after_stop'], stats['before_stop'])
        marks = stats['at_ms']
        keys = ('account', 'login', 'devices', 'selected',
                'directory_end', 'relay', 'wake', 'wake_ack', 'binding', 'bound', 'first_media',
                'settings', 'settings_reply', 'stop_live', 'list_request', 'list_validated',
                'metadata_request', 'metadata_reply', 'data_request', 'last_block', 'verified',
                'close', 'logout', 'logout_reply', 'local_closed', 'end')
        times = [marks[name] for name in keys]
        self.assertEqual(times, sorted(times))
        self.assertLess(marks['end'], 300_000)
        total = stats['relay_udp']
        self.assertEqual(total['sent'], len(peer.sent))
        self.assertEqual(total['sent_bytes'], sum(map(len, peer.sent)))
        self.assertEqual(total['sent_bytes'], attempt['session']['udp_sent_bytes'])
        self.assertEqual(total['received_bytes'], attempt['session']['udp_received_bytes'])
        for key, value in total.items():
            self.assertEqual(value, sum(phase[key] for phase in stats['by_phase'].values()))

    def test_capture_failure_after_transfer_stops_without_retry(self):
        def monitor(**fields):
            if fields.get('event') == 'last_block':
                self.capture.healthy.return_value = False

        self.capture.log.side_effect = monitor
        _, first = self.invoke_photo(expected=1)
        self.assertEqual(first['attempt']['error_reason'], 'failed')
        self.assertTrue(first['attempt']['session']['local_closed'])
        self.assertEqual(len(self.first.sent_for(0x00241207)), 1)
        self.assertFalse(self.second.contacts)
        self.assertFalse(self.sleeps)

    def test_motion_status_change_stops_before_metadata_and_second_wake(self):
        self.first.pages = [page(1, (STAMP, 65535, 4, 0))]
        _, first = self.invoke_photo(expected=1)
        self.assertFalse(first['inventory']['card_stills_equal'])
        self.assertEqual(first['inventory']['card_differences']['status_changed'], 1)
        self.assertEqual(first['attempt']['error_reason'], 'identity_mismatch')
        self.assertNotIn(260, self.first.operations)
        self.assertFalse(self.second.contacts)

    def test_68_byte_reply_keeps_remote_release_unconfirmed(self):
        self.first.logout = b'\x05' + bytes(41) + b'RTpeer' + CONV
        _, report = self.invoke_photo()
        attempt = report['attempt']
        session = attempt['session']
        self.assertEqual((session['close'], session['reply_bytes']), ('reply', 68))
        self.assertIs(session['status_zero'], False)
        self.assertTrue(session['conversation_echo'])
        self.assertIsNone(session['binding_echo'])
        self.assertIsNone(session['route_echo'])
        self.assertTrue(session['local_closed'])
        self.assertEqual((attempt['error_stage'], attempt['error_reason']), ('close', 'unconfirmed'))
        self.assertTrue(report['against_card_hd']['equal'])

    def test_ambiguous_second_prevents_login(self):
        self.history['photos'].append({'alias': 2, 'stamp': STAMP, 'conflict': False})
        self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_uncertain_sampling_stops_before_login(self):
        self.history['late_sample'] = False
        self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_wrong_camera_zone_missing_card_files_and_multiple_paths_refuse_preflight(self):
        self.options.extend(['--zone', 'Europe/Berlin'])
        self.invoke_photo(expected=1)
        del self.options[-2:]
        copy = self.root / 'mirror' / self.hd.relative_to(self.root)
        copy.parent.mkdir(parents=True)
        copy.write_bytes(HD)
        self.invoke_photo(expected=1)
        copy.unlink()
        self.hd.unlink()
        self.invoke_photo(expected=1)
        self.hd.symlink_to(self.preview)
        self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_corrupt_card_image_and_preview_in_hd_path_refuse_login(self):
        for data in (HD[:-10], PREVIEW, b'\xff\xd8broken\xff\xd9'):
            self.hd.write_bytes(data)
            self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_first_valid_but_different_jpeg_stops_before_second_wake(self):
        self.hd.write_bytes(jpeg((480, 240), 'blue'))
        _, first = self.invoke_photo(expected=1)
        self.assertFalse(first['against_card_hd']['bytes'])
        self.assertFalse(first['against_card_hd']['sha256'])
        self.assertTrue(first['against_card_hd']['dimensions'])
        self.assertFalse(self.second.contacts)
        self.assertFalse(self.sleeps)

    def test_incomplete_native_transfer_stops_without_retry(self):
        self.first.files.pop()
        _, first = self.invoke_photo(expected=1)
        self.assertEqual(first['attempt']['error_reason'], 'incomplete')
        self.assertFalse(self.second.contacts)
        self.assertFalse(self.sleeps)
