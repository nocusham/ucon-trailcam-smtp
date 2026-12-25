"""End-to-end field guidance on simulated time, synthetic cloud data and in-memory KCP."""
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import httpx

from tools import dl04_evidence as evidence
from tools import dl04_field as field
from tools import dl04_session as probe
from ucon_trailcam_smtp.camera import dl04_relay as relay
from ucon_trailcam_smtp.camera.ucon import PhotoSample, UconAccount

from .test_dl04_relay import CONV, PASSWORD, UID, Clock, MemoryRelay
from .test_dl04_session_probe import PRIVATE

BASE = 1767225600


class FieldTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.run_dir = self.home / 'run'
        self.file = self.home / 'test.env'
        self.file.write_text(''.join(f'{k}={v}\n' for k, v in PRIVATE.items()))
        self.file.chmod(0o600)
        self.capture = self.enterContext(patch('tools.dl04_record._ACTIVE'))
        self.clock = Clock()
        self.clock.now = 0
        self.peers = [MemoryRelay(self.clock), MemoryRelay(self.clock)]
        self.first, self.second = self.peers
        self.requests = []
        self.rows = []
        self.prompts = []
        self.options = ['--live', '--secrets-file', str(self.file), '--output', str(self.run_dir)]
        self.enterContext(patch.object(IPv4Address, 'is_global', True))
        self.udp = self.enterContext(patch.object(relay, 'socket', side_effect=self.peers))
        for module in (relay, field, evidence, probe):
            self.enterContext(patch.object(module, 'monotonic', self.clock))
        self.enterContext(patch.object(evidence, 'time', lambda: BASE + self.clock.now))
        self.enterContext(patch.object(relay.secrets, 'token_bytes', side_effect=[CONV, b'new!']))
        self.enterContext(patch.object(field.asyncio, 'sleep', self.pause))
        self.enterContext(patch.object(probe, 'UconAccount', self.provider))
        self.enterContext(patch.object(field, 'revision', return_value='a' * 40))

    async def pause(self, seconds):
        self.clock.now += seconds

    def provider(self, values, reader_factory):
        return UconAccount(values, reader_factory=reader_factory, clock=self.clock,
                           transport_factory=lambda: httpx.MockTransport(self.respond))

    def respond(self, request):
        path = request.url.path
        self.requests.append(path)
        if path.endswith('login'):
            data = {'Token': 'fixture-token'}
        elif path.endswith('device_list'):
            data = {'infos': [{'device_uid': UID, 'device_pwd': PASSWORD,
                               'dynamic_info': {'battery': 81, 'signal': 14}}]}
        else:
            assert path == '/api/user/qry/cloudvideo/list/v2'
            body = json.loads(request.content)
            assert body['device_uids'] == [UID] and body['begin'] == BASE - 120
            assert request.headers['X-Ubia-Auth-Usertoken'] == 'fixture-token'
            data = {'items': [row for row in self.rows if row['et_utc'] <= body['end']]}
        return httpx.Response(200, json={'code': 0, 'data': data})

    def invoke(self, replies, args=None):
        sequence = iter(replies)

        def answer(prompt):
            self.prompts.append(prompt)
            if 'Come back' in prompt:
                self.clock.now += 75
            return next(sequence)

        out = StringIO()
        with patch('builtins.input', answer), redirect_stdout(out):
            code = field.main(self.options if args is None else args)
        self.output = out.getvalue()
        self.assertEqual(list(sequence), [], (self.prompts, self.output))
        return code

    def read(self, name='summary.json'):
        return json.loads((self.run_dir / name).read_text())

    def test_multiple_events_same_second_and_network_wake_are_kept_separate(self):
        photo = {'uid': UID, 'type': 1, 'itemid': 'private-item-A', 'et_utc': BASE + 50}
        self.rows = [photo, photo, dict(photo, itemid='private-item-B'),
                     dict(photo, itemid='private-wake', et_utc=BASE + 112)]
        self.first.logout = bytes(4) + CONV + bytes(28)
        self.assertEqual(self.invoke(['start'] + [''] * 7), 2, self.output)
        summary = self.read()
        self.assertEqual(summary['status'], 'network_finished')
        self.assertTrue(summary['late_sample'])
        self.assertEqual(summary['type_1_by_window'], {'baseline': 0, 'motion_1': 2, 'relay_1': 1, 'relay_2': 0})
        self.assertEqual(summary['pir_confirmation'], 'open')
        self.assertEqual(summary['readings'], [{'battery': 81, 'signal': 14}] * 3)
        first, second = summary['sessions']
        self.assertTrue(first['session']['conversation_echo'])
        self.assertFalse(second['session']['conversation_echo'])
        self.assertEqual(first['error_reason'], 'unconfirmed')
        self.assertEqual(first['session']['udp_sent_bytes'], sum(map(len, self.first.sent)))
        self.assertGreater(first['session']['udp_received_bytes'], 0)
        self.assertGreater(first['session']['kcp_datagrams'], 0)
        for key in ('wake_ack_ms', 'bound_ms', 'first_media_ms', 'close_ms'):
            self.assertIsNotNone(first['session'][key])
        self.assertGreaterEqual(second['idle_ms'], 300000)
        self.assertEqual(self.requests.count('/api/v3/login'), 1)
        self.assertEqual((self.first.closed, self.second.closed), (1, 1))
        self.assertEqual(self.udp.call_count, 2)
        data = self.read('timeline.private.json')
        self.assertEqual(data['photos'][0]['sightings'], 2)
        self.assertEqual(data['samples'][1]['repeats'], 1)
        self.assertEqual(data['windows'][1]['end'] - data['windows'][1]['start'], 105)
        self.assertNotIn('capture_utc', json.dumps(summary))
        for key in (*PRIVATE.values(), PASSWORD, 'fixture-token', 'private-item', 'private-wake'):
            self.assertNotIn(key, self.output + json.dumps(data) + json.dumps(summary))
        self.assertEqual(self.run_dir.stat().st_mode & 0o777, 0o700)
        self.assertTrue(all(f.stat().st_mode & 0o777 == 0o600 for f in self.run_dir.iterdir()))

    def test_comparison_requires_first_choice_and_cannot_redirect_even_on_reconnect(self):
        self.options.append('--compare-relays')

        async def directory(uid, report, *, reference, meter=None):
            self.assertEqual((uid, reference), (UID, PRIVATE['DL04_RELAY_IPV4']))
            report.replies = report.agreeing = 3
            report.eligible = 2
            report.reference_rank = 1 if self.udp.call_count == 0 else 2
            pair = reference, '192.0.2.88'
            return pair if report.reference_rank == 1 else pair[::-1]

        with patch.object(probe, 'discover_relays', directory):
            self.assertEqual(self.invoke(['start', 'skip', '', '', '']), 1)
        self.assertEqual(self.udp.call_count, 1)
        self.assertEqual(self.requests.count('/api/v3/login'), 1)
        first, second = self.read()['sessions']
        self.assertEqual(first['directory']['reference_rank'], 1)
        self.assertEqual(second['directory']['reference_rank'], 2)
        self.assertIsNone(second['session'])
        self.assertEqual(second['error_reason'], 'identity_mismatch')
        self.assertNotIn('192.0.2.', self.output + json.dumps(self.read('timeline.private.json')))

    def test_comparison_requires_a_reference_and_excludes_all_offline_modes(self):
        self.file.write_text(''.join(f'{k}={v}\n' for k, v in PRIVATE.items() if k != 'DL04_RELAY_IPV4'))
        self.assertEqual(self.invoke([], self.options + ['--compare-relays']), 1)
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            field.main(['--rehearse', '--compare-relays'])
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_unknown_trigger_and_second_pass_without_clock_or_notification(self):
        replies = ['start', '', '', 'again', '', '', '', '', 'now', '', '']
        self.assertEqual(self.invoke(replies), 2, self.output)
        result = self.read()
        self.assertFalse(result['late_sample'])
        self.assertEqual(result['type_1_by_window']['motion_2'], 0)
        self.assertIn('Zero leaves capture open', self.output)
        self.assertEqual(result['pir_confirmation'], 'open')
        self.assertEqual(self.udp.call_count, 2)

    def test_skip_walk_and_failed_wake_preserve_offline_evidence(self):
        self.first.respond_wake = False
        self.assertEqual(self.invoke(['start', 'skip', '', '', '']), 1)
        self.assertEqual(self.udp.call_count, 1)
        self.assertFalse(self.read()['late_sample'])
        self.assertEqual(self.read()['sessions'][0]['error_reason'], 'timeout')
        self.assertNotIn('motion_1', self.read()['type_1_by_window'])

    def test_invalid_or_cross_camera_events_do_not_support_negative_results(self):
        row = {'uid': UID, 'type': 1, 'itemid': 'fixture', 'et_utc': BASE + 10}
        self.rows = [dict(row, uid='other'), dict(row, device_uid='other'), dict(row, itemid=''),
                     dict(row, type=True), dict(row, type=2), row, dict(row, et_utc=BASE + 12)]
        self.assertEqual(self.invoke(['start'] + [''] * 7), 2)
        self.assertEqual(self.read()['type_1_by_window']['conflict'], 1)
        self.assertFalse(self.read()['late_sample'])
        self.assertEqual(self.read()['rejected_rows'], 8)
        self.assertEqual(self.read('timeline.private.json')['samples'][1]['other_types'], 1)

    def test_clock_jump_suppresses_associations_and_multiple_windows_are_ambiguous(self):
        self.run_dir.mkdir()
        log = evidence.Journal(self.run_dir, demo=False, revision='unknown')
        log.window('motion_1', BASE, BASE + 10)
        log.window('relay_1', BASE + 12, BASE + 30)
        log.observe(PhotoSample((('secret', BASE + 11),), 0, 0), BASE, BASE + 30)
        self.assertEqual(self.read()['type_1_by_window']['overlap'], 1)
        with patch.object(evidence, 'time', return_value=BASE - 10):
            log.now()
        log.save()
        self.assertEqual(self.read()['type_1_by_window']['clock_uncertain'], 1)

    def test_stop_before_consent_never_logs_in_or_wakes(self):
        self.assertEqual(self.invoke(['q']), 1)
        self.assertEqual(self.requests, [])
        self.udp.assert_not_called()
        self.assertEqual(self.read()['status'], 'interrupted')

    def test_rehearsal_needs_no_configuration_or_network(self):
        self.assertEqual(self.invoke([''] * 5, ['--rehearse', '--output', str(self.run_dir)]), 0)
        self.assertEqual(self.read()['mode'], 'rehearsal')
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_manual_observation_is_separate_and_has_no_script_login(self):
        args = ['--app-only', 'ubox', '--output', str(self.run_dir)]
        self.assertEqual(self.invoke(['ready', 'active', 'walk'] + [''] * 6 + ['multiple', 'partial'], args), 0)
        self.assertEqual(self.read()['app'], {'name': 'ubox', 'login': 'active', 'action': 'walk',
                                              'observed': 'multiple', 'tls': 'partial'})
        self.assertEqual(self.read()['mode'], 'app_only')
        self.assertFalse(self.requests)
        self.udp.assert_not_called()
        windows = self.read('timeline.private.json')['windows']
        self.assertEqual([w['label'] for w in windows], ['app_login', 'app_start', 'app_action', 'app_stop'])

    def test_handoff_has_no_automatic_phone_step_or_return_to_the_account(self):
        self.assertEqual(self.invoke(['start', 'skip', '', 'app']), 2, self.output)
        self.assertIn('--app-after', self.output)
        self.assertFalse(any('READY' in prompt for prompt in self.prompts))
        self.assertEqual(self.read()['status'], 'app_pending')
        self.assertFalse((self.run_dir / 'app').exists())
        self.assertEqual(self.requests.count('/api/v3/login'), 1)
        requests = self.requests.copy()
        args = ['--app-after', str(self.run_dir)]
        with (patch.object(probe, 'SessionProbe', side_effect=AssertionError),
              patch.object(field, 'read_secret_values', side_effect=AssertionError)):
            self.assertEqual(self.invoke(['ready', 'renewed', 'list'] + [''] * 11, args), 0, self.output)
            self.assertEqual(self.invoke([], args), 1)
        self.assertEqual(self.requests, requests)
        self.assertEqual(self.udp.call_count, 2)
        phone = self.read('app/timeline.private.json')
        self.assertEqual(phone['app']['login'], 'renewed')
        self.assertEqual(phone['mode'], 'app_after')
        self.assertEqual(phone['status'], 'network_finished')
        self.assertEqual([w['label'] for w in phone['windows']],
                         ['app_login', 'app_start', 'app_live', 'app_action', 'app_stop'])
        self.assertNotIn('fixture-token', json.dumps(phone))

    def test_skip_live_window_if_ucon_already_exposes_the_card(self):
        args = ['--app-only', 'ucon', '--output', str(self.run_dir)]
        replies = ['ready', 'active', 'list', '', '', 'skip'] + [''] * 6
        self.assertEqual(self.invoke(replies, args), 0)
        windows = self.read('timeline.private.json')['windows']
        self.assertEqual([w['label'] for w in windows], ['app_login', 'app_start', 'app_action', 'app_stop'])
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_tf_never_enabled_stops_before_list_without_logging_in(self):
        args = ['--app-only', 'ucon', '--output', str(self.run_dir)]
        self.assertEqual(self.invoke(['ready', 'active', 'list', '', '', '', 'q'], args), 1)
        self.assertEqual(self.read()['status'], 'interrupted')
        self.assertNotIn('app_action', [w['label'] for w in self.read('timeline.private.json')['windows']])
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_failed_manual_sign_in_stops_before_capture(self):
        args = ['--app-only', 'ucon', '--output', str(self.run_dir)]
        self.assertEqual(self.invoke(['ready', 'failed'], args), 1)
        self.assertEqual(self.read()['app'], {'name': 'ucon', 'login': 'failed'})
        self.assertEqual(self.read()['status'], 'interrupted')
        self.assertEqual(self.invoke([], ['--capture', str(self.run_dir)]), 1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_phone_modes_cannot_take_credentials_or_select_live_access(self):
        for other in (['--app-only', 'ucon'], ['--app-after', str(self.run_dir)]):
            for args in (self.options + other, other + ['--secrets-file', str(self.file)]):
                with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as caught:
                    field.main(args)
                self.assertEqual(caught.exception.code, 2)
        self.assertFalse(self.run_dir.exists())
        self.assertFalse(self.requests)

    def test_app_and_shutdown_windows_are_available_on_a_later_offline_card_review(self):
        self.assertEqual(self.invoke(['start', 'skip', '', 'app']), 2)
        self.assertEqual(self.invoke(['ready', 'renewed', 'view'] + [''] * 9,
                                     ['--app-after', str(self.run_dir)]), 0)
        with patch('tools.dl04_card.review', return_value={}) as review:
            self.assertEqual(self.invoke(['off', str(self.home), 'copy', ''], ['--card', str(self.run_dir)]), 0)
        labels = [w['label'] for w in review.call_args.args[2]['windows']]
        self.assertEqual(labels, ['baseline', 'relay_1', 'relay_2', 'app_login', 'app_start',
                                  'app_action', 'app_stop', 'shutdown'])
        self.assertEqual(self.requests.count('/api/v3/login'), 1)

    def test_no_handoff_from_an_interrupted_live_process_or_after_shutdown(self):
        self.assertEqual(self.invoke(['q']), 1)
        self.assertEqual(self.invoke([], ['--app-after', str(self.run_dir)]), 1)
        self.run_dir = self.home / 'later'
        self.options[-1] = str(self.run_dir)
        self.assertEqual(self.invoke(['start', 'skip', '', 'app']), 2)
        self.assertEqual(self.invoke(['off', ''], ['--card', str(self.run_dir)]), 0)
        self.assertEqual(self.invoke([], ['--app-after', str(self.run_dir)]), 1)
        self.assertFalse((self.run_dir / 'app').exists())

    def test_expired_cloud_session_stops_before_any_new_login_or_wake(self):
        responder = self.respond

        def expire(request):
            if request.url.path.endswith('list/v2'):
                self.requests.append(request.url.path)
                return httpx.Response(401)
            return responder(request)

        with patch.object(self, 'respond', expire):
            self.assertEqual(self.invoke(['start']), 1)
        self.assertEqual(self.read()['cloud_error'], 'expired')
        self.assertEqual(self.invoke(['stopped', ''], ['--card', str(self.run_dir)]), 0)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.requests.count('/api/v3/login'), 1)
        self.udp.assert_not_called()

    def test_existing_directory_refused_without_touching_a_previous_run(self):
        self.run_dir.mkdir()
        marker = self.run_dir / 'summary.json'
        marker.write_text('previous')
        self.assertEqual(self.invoke([]), 1)
        self.assertEqual(marker.read_text(), 'previous')
        self.assertFalse(self.requests)
