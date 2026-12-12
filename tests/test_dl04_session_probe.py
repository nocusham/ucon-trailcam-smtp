"""Checkout probe exercises real discovery and selection with synthetic transports."""
import json
import logging
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import httpx

from tools import dl04_session as probe
from ucon_trailcam_smtp.camera import dl04_relay as relay
from ucon_trailcam_smtp.camera.ucon import UconAccount

from .test_dl04_relay import ADDRESS, CONV, PASSWORD, UID, Clock, MemoryRelay

PRIVATE = {'UCON_ACCOUNT': 'probe@example.invalid', 'UCON_PASSWORD': 'private-login',
           'DL04_UID': UID, 'DL04_RELAY_IPV4': ADDRESS}


class ProbeTests(unittest.TestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(root) / 'private.env'
        self.write(PRIVATE)
        self.clock = Clock()
        self.peers = [MemoryRelay(self.clock), MemoryRelay(self.clock)]
        self.first, self.second = self.peers
        self.requests = []
        self.sleeps = []
        self.camera = {'device_uid': UID, 'device_pwd': PASSWORD}
        self.devices = [{'device_uid': 'first', 'device_pwd': 'first-password'}, self.camera]
        self.enterContext(patch.object(IPv4Address, 'is_global', True))
        self.udp = self.enterContext(patch.object(relay, 'socket', side_effect=self.peers))
        self.enterContext(patch.object(relay, 'monotonic', self.clock))
        self.enterContext(patch.object(probe, 'monotonic', self.clock))
        self.enterContext(patch.object(relay.secrets, 'token_bytes', side_effect=[CONV, b'new!']))
        self.enterContext(patch.object(probe.asyncio, 'sleep', self.pause))
        self.enterContext(patch.object(probe, 'UconAccount', self.provider))

    def write(self, values):
        self.path.write_text(''.join(f'{k}={v}\n' for k, v in values.items()), encoding='utf-8')
        self.path.chmod(0o600)

    def provider(self, values, reader_factory):
        return UconAccount(values, reader_factory=reader_factory,
                           transport_factory=lambda: httpx.MockTransport(self.respond))

    def respond(self, request):
        self.requests.append(request.url.path)
        self.clock.now += 0.1
        data = {'Token': 'hidden-token'} if request.url.path.endswith('login') else {'infos': self.devices}
        return httpx.Response(200, json={'code': 0, 'data': data})

    async def pause(self, seconds):
        self.assertEqual(self.first.closed, 1)
        self.assertEqual(self.second.contacts, [])
        self.sleeps.append(seconds)
        self.clock.now += seconds
        self.camera['device_pwd'] = 'updated'

    def invoke(self, expected, *args):
        output = StringIO()
        stderr = StringIO()
        previous = logging.root.manager.disable
        with redirect_stdout(output), redirect_stderr(stderr):
            code = probe.main(['--secrets-file', str(self.path), *args])
        self.assertEqual(logging.root.manager.disable, previous)
        self.assertEqual(stderr.getvalue(), '')
        report = output.getvalue()
        self.assertEqual(code, expected, report)
        for secret in (*PRIVATE.values(), PASSWORD, 'first-password', 'hidden-token', str(self.path)):
            self.assertNotIn(secret, report)
        return [json.loads(line) for line in report.splitlines()]

    def test_preflight_has_no_network_or_implicit_secrets(self):
        self.assertEqual(self.invoke(0), [{'preflight': 'ok', 'network': False}])
        self.write({k: v for k, v in PRIVATE.items() if k != 'UCON_PASSWORD'})
        with patch.dict('os.environ', {'UCON_PASSWORD': 'environment-fallback'}):
            self.assertEqual(self.invoke(1, '--live'), [{'error': 'invalid_private_configuration'}])
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_permissions_and_missing_selection_stop_before_login(self):
        self.path.chmod(0o644)
        self.invoke(1, '--live')
        for uid in ('', 'u' * 21, ' space'):
            self.write(dict(PRIVATE, DL04_UID=uid))
            self.invoke(1, '--live')
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_single_session_reports_uncertain_close(self):
        result, = self.invoke(2, '--live')
        self.assertEqual(result['session']['phase'], 'ready')
        self.assertEqual(result['session']['close'], 'reply')
        self.assertTrue(result['session']['local_closed'])
        self.assertIsNone(result['idle_ms'])
        self.assertEqual(result['error_stage'], 'close')
        self.assertEqual(result['error_reason'], 'unconfirmed')
        self.assertEqual(self.udp.call_count, 1)
        self.assertEqual(self.sleeps, [])

    def test_explicit_idle_reconnect_uses_fresh_socket_binding_and_device_list(self):
        self.first.logout = None
        first, second = self.invoke(2, '--live', '--reconnect-after', '300')
        self.assertEqual(first['session']['close'], 'timeout')
        self.assertEqual(second['session']['close'], 'reply')
        self.assertEqual(second['session']['phase'], 'ready')
        self.assertEqual(second['idle_ms'], 300100)
        self.assertEqual(self.sleeps, [300])
        self.assertEqual([p.closed for p in self.peers], [1, 1])
        self.assertEqual(self.requests, ['/api/v3/login'] + ['/api/v2/user/device_list'] * 2)
        for peer, conv, password in ((self.first, CONV, PASSWORD), (self.second, b'new!', 'updated')):
            request, = peer.sent_for(0x00241205)
            self.assertEqual(request[88:92], conv)
            self.assertEqual(request[60:76], password.encode().ljust(16, b'\0'))

    def test_ambiguous_uid_never_reaches_relay(self):
        self.devices.append(self.camera)
        result, = self.invoke(1, '--live', '--reconnect-after', '30')
        self.assertIsNone(result['session'])
        self.assertEqual(result['error_reason'], 'ambiguous')
        self.udp.assert_not_called()
        self.assertFalse(self.sleeps)

    def test_readiness_failure_does_not_schedule_a_second_attempt(self):
        self.first.after = []
        result, = self.invoke(1, '--live', '--reconnect-after', '30')
        self.assertEqual(result['error_reason'], 'timeout')
        self.assertEqual(result['session']['phase'], 'settings')
        self.assertTrue(result['session']['local_closed'])
        self.assertIsNone(result['ready_ms'])
        self.assertEqual(self.udp.call_count, 1)
        self.assertFalse(self.sleeps)

    def test_close_transport_failure_stops_reconnect(self):
        self.first.fault = 0x00241207
        result, = self.invoke(1, '--live', '--reconnect-after', '30')
        self.assertEqual(result['session']['close'], 'send_error')
        self.assertTrue(result['session']['local_closed'])
        self.assertEqual(result['error_reason'], 'failed')
        self.assertFalse(self.sleeps)

    def test_reconnect_requires_positive_interval_and_explicit_live_flag(self):
        for args in (['--reconnect-after', '1'], ['--live', '--reconnect-after', '0'], ['--li']):
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                probe.main(['--secrets-file', str(self.path), *args])
        self.assertFalse(self.requests)
        self.udp.assert_not_called()
