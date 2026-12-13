"""Offline Ucon account tests. All credentials, identifiers and replies are synthetic."""
import asyncio
import json
import logging
import traceback
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import Mock, patch

import httpx

from ucon_trailcam_smtp.camera import (
    CameraError,
    ReadSession,
    Reason,
    Stage,
    discover,
    select_device,
)
from ucon_trailcam_smtp.camera.ucon import UconAccount

ORIGIN = 'https://portal-uni-acc.ubiam.com'
LOGIN = '/api/v3/login'
DEVICES = '/api/v2/user/device_list'
EVENTS = '/api/user/qry/cloudvideo/list/v2'
TOKEN = 'X-Ubia-Auth-Usertoken'
CONTEXT = 'X-Ubiaapi-Callcontext'
ACCOUNT = 'fixture@example.invalid'
PASSWORD = ' synthetic Ü trail 3 '
ENCODED = 'Dvr5y0_qtym3apQY-9bBELIYpcQ,'
VALUES = {'UCON_ACCOUNT': f'  {ACCOUNT} ', 'UCON_PASSWORD': PASSWORD,
          'UBOX_ACCOUNT': 'other@example.invalid', 'UBOX_PASSWORD': 'box-secret'}
AUTH = {'Token': 'fixture-token', 'uuid': 'fixture-server'}
CAMERA = {'device_uid': 'fixture-camera', 'device_pwd': 'fixture-relay', 'device_name': 'fixture-name'}
OTHER = dict(CAMERA, device_uid='other-camera', device_pwd='other-relay')


def success(data):
    return httpx.Response(200, json={'code': 0, 'data': data})


def listing(*devices):
    return success({'infos': list(devices)})


def rejection():
    return httpx.Response(200, json={'code': 20005, 'message': 'sensitive-reply'})


class UconAccountTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 1000
        self.requests = []
        self.replies = []
        self.reader = Mock()
        self.reader.open.return_value = CAMERA['device_uid']
        self.reader.close.return_value = True
        self.factory = Mock(return_value=self.reader)
        self.account = self.provider()

    def provider(self, values=VALUES, *, factory=True):
        return UconAccount(values, reader_factory=self.factory if factory else None,
                           transport_factory=lambda: httpx.MockTransport(self.respond),
                           clock=lambda: self.now)

    def respond(self, request):
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def assert_paths(self, *paths):
        self.assertEqual([str(r.url) for r in self.requests], [ORIGIN + p for p in paths])
        self.assertTrue(all(r.method == 'POST' for r in self.requests))
        self.assertEqual(self.replies, [])

    async def failure(self, reason, account=None):
        with self.assertRaises(CameraError) as caught:
            await discover(account or self.account)
        self.assertEqual((caught.exception.stage, caught.exception.reason), (Stage.ACCOUNT, reason))
        return caught.exception

    async def test_login_context_encoding_and_authenticated_discovery(self):
        self.replies = [success(AUTH), listing(OTHER, CAMERA)]
        with patch('ucon_trailcam_smtp.camera.ucon.uuid4', return_value='fixture-local'):
            devices = await discover(self.account)
        self.assert_paths(LOGIN, DEVICES)
        login, query = self.requests
        for request, uuid in ((login, 'fixture-local'), (query, 'fixture-server')):
            self.assertEqual(request.headers['Content-Type'], 'application/json; charset=utf-8')
            self.assertEqual(request.headers['User-Agent'], 'ucon/2.0.10')
            self.assertEqual(request.headers[CONTEXT],
                             f'source=app&app=ucon&ver=2.0.10&uuid={uuid}&lang=en')
            self.assertEqual(request.extensions['timeout']['read'], 30)
        self.assertNotIn(TOKEN, login.headers)
        self.assertEqual(json.loads(login.content), {
            'app': 'ucon', 'app_version': '2.0.10', 'device_type': 1, 'lang': 'en',
            'brand': 'Linux', 'account': ACCOUNT, 'password': ENCODED,
        })
        self.assertEqual(query.headers[TOKEN], AUTH['Token'])
        self.assertEqual(json.loads(query.content), {})
        self.factory.assert_not_called()
        device = select_device(devices, uid=CAMERA['device_uid'])
        self.assertEqual(device.name, CAMERA['device_name'])
        with ReadSession(device):
            self.factory.assert_called_once_with(CAMERA['device_uid'], CAMERA['device_pwd'])
        self.reader.close.assert_called_once_with()

    async def test_sampling_needs_an_existing_unique_device_and_bounded_interval(self):
        uid = CAMERA['device_uid']
        with self.assertRaises(CameraError) as caught:
            await self.account.photo_sample(uid, 10, 20)
        self.assertEqual(caught.exception.reason, Reason.MISSING)
        self.assert_paths()
        self.replies = [success(AUTH), listing(CAMERA, CAMERA), listing(CAMERA)]
        await discover(self.account)
        with self.assertRaises(CameraError) as caught:
            await self.account.photo_sample(uid, 10, 20)
        self.assertEqual(caught.exception.reason, Reason.AMBIGUOUS)
        await discover(self.account)
        for key, begin, end, reason in (
                ('absent', 10, 20, Reason.MISSING), (uid, 10, 10, Reason.INVALID),
                (uid, True, 30, Reason.INVALID), (uid, 1, 3602, Reason.INVALID)):
            with self.assertRaises(CameraError) as caught:
                await self.account.photo_sample(key, begin, end)
            self.assertEqual(caught.exception.reason, reason)
        self.assert_paths(LOGIN, DEVICES, DEVICES)

    async def test_expired_sample_revokes_device_snapshot_and_cannot_trigger_login(self):
        device = dict(CAMERA, dynamic_info={'battery': 77, 'signal': 14})
        uid = device['device_uid']
        self.replies = [success(AUTH), listing(device), httpx.Response(403)]
        old, = await discover(self.account)
        self.assertEqual(self.account.readings(uid), (77, 14))
        for delay, reason in ((0, Reason.EXPIRED), (0, Reason.BACKOFF), (120, Reason.MISSING)):
            self.now += delay
            with self.assertRaises(CameraError) as caught:
                await self.account.photo_sample(uid, 1, 3601)
            self.assertEqual(caught.exception.reason, reason)
        self.assertEqual(self.account.readings(uid), (None, None))
        with self.assertRaises(CameraError) as caught:
            old.new_reader()
        self.assertEqual(caught.exception.reason, Reason.EXPIRED)
        self.assert_paths(LOGIN, DEVICES, EVENTS)

    async def test_sample_uses_original_token_and_rejects_malformed_results(self):
        uid = CAMERA['device_uid']
        photo = {'device_uid': uid, 'type': 1, 'itemid': 'private-item', 'et_utc': 20}
        self.replies = [success(AUTH), listing(CAMERA),
                        success({'items': [photo, dict(photo, et_utc=21), None]}), success({})]
        await discover(self.account)
        sample = await self.account.photo_sample(uid, 10, 20)
        self.assertEqual(sample.photos, (('private-item', 20),))
        self.assertNotIn('private-item', repr(sample))
        self.assertEqual(sample.rejected, 2)
        self.assertEqual(self.requests[-1].headers[TOKEN], AUTH['Token'])
        self.assertEqual(json.loads(self.requests[-1].content), {'device_uids': [uid], 'begin': 10, 'end': 20})
        with self.assertRaises(CameraError) as caught:
            await self.account.photo_sample(uid, 10, 20)
        self.assertEqual(caught.exception.reason, Reason.INVALID)
        self.assertEqual(self.account.retry_after, 120)
        self.assert_paths(LOGIN, DEVICES, EVENTS, EVENTS)

    async def test_readings_never_cross_device_or_snapshot_boundaries(self):
        uid = CAMERA['device_uid']
        good = dict(CAMERA, dynamic_info={'battery': 0, 'signal': 0})
        wrong = dict(CAMERA, dynamic_info={'device_uid': 'another', 'battery': 10, 'signal': 12})
        bad = dict(CAMERA, dynamic_info={'battery': True, 'signal': 256})
        self.replies = [success(AUTH), listing(good), listing(good, good), listing(wrong), listing(bad)]
        for expected in [(0, 0)] + [(None, None)] * 3:
            await discover(self.account)
            self.assertEqual(self.account.readings(uid), expected)
        self.assert_paths(LOGIN, DEVICES, DEVICES, DEVICES, DEVICES)

    async def test_only_ucon_keys_are_accepted(self):
        for missing in ('UCON_ACCOUNT', 'UCON_PASSWORD'):
            for value in (None, '', 1):
                values = dict(VALUES)
                if value is None:
                    del values[missing]
                else:
                    values[missing] = value
                with self.subTest(key=missing, value=value), self.assertRaises(CameraError) as caught:
                    self.provider(values)
                self.assertEqual(caught.exception.reason, Reason.MISSING)
        self.assert_paths()

    async def test_lowercase_token_local_uuid_and_no_cookie_or_origin_switch(self):
        login = success({'token': 'lowercase', 'svcloc': {'api_dn': 'other.invalid'}})
        login.headers['Set-Cookie'] = 'session=private-cookie'
        self.replies = [login, listing(CAMERA), listing(OTHER)]
        with patch('ucon_trailcam_smtp.camera.ucon.uuid4', return_value='local'):
            await discover(self.account)
            devices = await discover(self.account)
        self.assert_paths(LOGIN, DEVICES, DEVICES)
        for request in self.requests[1:]:
            self.assertEqual(request.headers[TOKEN], 'lowercase')
            self.assertIn('uuid=local&lang=en', request.headers[CONTEXT])
            self.assertNotIn('Cookie', request.headers)
        self.assertEqual([d.uid for d in devices], [OTHER['device_uid']])

    async def test_selection_rejects_missing_name_and_duplicate_uids(self):
        duplicate = dict(CAMERA, device_pwd='second-secret')
        self.replies = [success(AUTH), listing(), listing(CAMERA, duplicate)]
        empty = await discover(self.account)
        devices = await discover(self.account)
        self.assertEqual(empty, ())
        self.assertEqual(len(devices), 2)
        for snapshot, uid, reason in ((empty, CAMERA['device_uid'], Reason.MISSING),
                                      (devices, CAMERA['device_name'], Reason.MISSING),
                                      (devices, CAMERA['device_uid'], Reason.AMBIGUOUS)):
            with self.assertRaises(CameraError) as caught:
                select_device(snapshot, uid=uid)
            self.assertEqual(caught.exception.reason, reason)
        for device in devices:
            with self.assertRaises(CameraError) as caught, ReadSession(device):
                self.fail('Duplicate UID opened a session')
            self.assertEqual(caught.exception.reason, Reason.AMBIGUOUS)
        self.factory.assert_not_called()

    async def test_missing_relay_password_never_borrows_another_secret(self):
        self.replies = [success(AUTH), listing(OTHER, {'device_uid': 'no-password'})]
        devices = await discover(self.account)
        device = select_device(devices, uid='no-password')
        with self.assertRaises(CameraError) as caught, ReadSession(device):
            self.fail('Unexpected reader')
        self.assertEqual((caught.exception.stage, caught.exception.reason), (Stage.OPEN, Reason.MISSING))
        self.factory.assert_not_called()

    async def test_no_default_relay_or_sdk_fallback(self):
        self.replies = [success(AUTH), listing(CAMERA)]
        devices = await discover(self.provider(factory=False))
        with self.assertRaises(CameraError) as caught, ReadSession(devices[0]):
            self.fail('Unexpected reader')
        self.assertEqual(caught.exception.reason, Reason.UNAVAILABLE)
        self.assert_paths(LOGIN, DEVICES)

    async def test_new_snapshot_revokes_old_factory_even_for_same_uid(self):
        self.replies = [success(AUTH), listing(CAMERA), listing(dict(CAMERA, device_pwd='changed'))]
        old, = await discover(self.account)
        current, = await discover(self.account)
        with self.assertRaises(CameraError) as caught:
            old.new_reader()
        self.assertEqual(caught.exception.reason, Reason.EXPIRED)
        current.new_reader()
        self.factory.assert_called_once_with(CAMERA['device_uid'], 'changed')

    async def test_expiry_waits_then_logs_in_once_with_fresh_context(self):
        for status in (401, 403):
            account = self.provider()
            self.requests.clear()
            self.replies = [success(AUTH), listing(CAMERA), httpx.Response(status)]
            old, = await discover(account)
            await self.failure(Reason.EXPIRED, account)
            with self.assertRaises(CameraError) as caught:
                old.new_reader()
            self.assertEqual(caught.exception.reason, Reason.EXPIRED)
            self.now += 119
            await self.failure(Reason.BACKOFF, account)
            self.assertEqual(account.retry_after, 1)
            self.assert_paths(LOGIN, DEVICES, DEVICES)
            self.now += 1
            self.replies = [success({'Token': 'renewed', 'uuid': 'renewed-uuid'}), listing(CAMERA)]
            await discover(account)
            self.assert_paths(LOGIN, DEVICES, DEVICES, LOGIN, DEVICES)
            self.assertNotIn(TOKEN, self.requests[-2].headers)
            self.assertNotEqual(self.requests[0].headers[CONTEXT], self.requests[-2].headers[CONTEXT])
            self.assertEqual(self.requests[-1].headers[TOKEN], 'renewed')
            self.assertIn('uuid=renewed-uuid&', self.requests[-1].headers[CONTEXT])
            self.assertEqual(account.retry_after, 0)
        self.factory.assert_not_called()

    async def test_transient_backoff_is_bounded_and_resets_after_success(self):
        self.replies = [success(AUTH)]
        for delay in (120, 240, 480, 900, 900):
            self.replies.append(httpx.Response(503))
            await self.failure(Reason.FAILED)
            self.assertEqual(self.account.retry_after, delay)
            self.now += delay - 1
            await self.failure(Reason.BACKOFF)
            self.now += 1
        self.replies = [listing(CAMERA), httpx.Response(503)]
        await discover(self.account)
        self.assertEqual(self.account.retry_after, 0)
        await self.failure(Reason.FAILED)
        self.assertEqual(self.account.retry_after, 120)
        self.assert_paths(LOGIN, *([DEVICES] * 7))

    async def test_login_rejection_stays_blocked_and_is_account_local(self):
        self.replies = [rejection()]
        await self.failure(Reason.LOGIN_BLOCKED)
        self.assertIsNone(self.account.retry_after)
        self.now += 86400
        await self.failure(Reason.LOGIN_BLOCKED)
        self.assert_paths(LOGIN)
        other = self.provider(dict(VALUES, UCON_ACCOUNT='independent@example.invalid'))
        self.replies = [success(AUTH), listing(CAMERA)]
        await discover(other)
        await self.failure(Reason.LOGIN_BLOCKED)
        self.assert_paths(LOGIN, LOGIN, DEVICES)

    async def test_same_api_code_during_discovery_does_not_block_login(self):
        self.replies = [success(AUTH), rejection(), listing(CAMERA)]
        await self.failure(Reason.FAILED)
        self.now += 120
        await discover(self.account)
        self.assert_paths(LOGIN, DEVICES, DEVICES)

    async def test_interleaved_accounts_do_not_share_tokens_or_relay_access(self):
        other = self.provider(dict(VALUES, UCON_ACCOUNT='independent@example.invalid'))
        self.replies = [success(AUTH), listing(CAMERA),
                        success({'Token': 'independent-token'}), listing(OTHER),
                        httpx.Response(401), listing(OTHER)]
        await discover(self.account)
        independent, = await discover(other)
        await self.failure(Reason.EXPIRED)
        independent.new_reader()
        self.factory.assert_called_once_with(OTHER['device_uid'], OTHER['device_pwd'])
        await discover(other)
        self.assert_paths(LOGIN, DEVICES, LOGIN, DEVICES, DEVICES, DEVICES)
        self.assertEqual([r.headers.get(TOKEN) for r in self.requests],
                         [None, AUTH['Token'], None, 'independent-token', AUTH['Token'], 'independent-token'])

    async def test_concurrent_call_cannot_bypass_login_block(self):
        self.replies = [rejection()]
        await asyncio.gather(self.failure(Reason.LOGIN_BLOCKED), self.failure(Reason.LOGIN_BLOCKED))
        self.assert_paths(LOGIN)

    async def test_redirects_never_receive_credentials_or_tokens(self):
        for on_login in (True, False):
            self.requests.clear()
            self.replies = [] if on_login else [success(AUTH)]
            self.replies.append(httpx.Response(307, headers={'Location': 'https://other.invalid/'}))
            await self.failure(Reason.FAILED, self.provider())
            self.assert_paths(*([LOGIN] if on_login else [LOGIN, DEVICES]))

    async def test_invalid_login_data_stops_before_device_list(self):
        invalid = [{}, {'token': 1}, {'Token': ' '}, {'Token': 'bad\r\nheader'},
                   dict(AUTH, token='different'), dict(AUTH, uuid='bad&app=ubox')]
        for data in invalid:
            self.requests.clear()
            self.replies = [success(data)]
            await self.failure(Reason.INVALID, self.provider())
            self.assert_paths(LOGIN)

    async def test_malformed_responses_never_count_as_empty_success(self):
        for response in (httpx.Response(200, content=b'invalid'), httpx.Response(200, json=[]),
                         httpx.Response(200, json={'code': False, 'data': {'infos': []}}),
                         success(None), success({}), success({'infos': {}}), listing(None),
                         listing(CAMERA, {}), listing({'device_uid': ' '})):
            self.requests.clear()
            self.replies = [success(AUTH), response]
            await self.failure(Reason.INVALID, self.provider())
            self.assert_paths(LOGIN, DEVICES)

    async def test_timeouts_and_transport_errors_enter_backoff(self):
        for error, reason in ((httpx.ConnectTimeout, Reason.TIMEOUT), (httpx.ReadTimeout, Reason.TIMEOUT),
                              (TimeoutError, Reason.TIMEOUT), (httpx.ConnectError, Reason.FAILED)):
            account = self.provider()
            self.requests.clear()
            self.replies = [error('sensitive-reply')]
            await self.failure(reason, account)
            await self.failure(Reason.BACKOFF, account)
            self.assert_paths(LOGIN)

    async def test_logs_errors_and_representations_omit_private_data(self):
        # CLI entry points disable library diagnostics. Exercise the enabled case in isolation.
        self.addCleanup(logging.disable, logging.root.manager.disable)
        logging.disable(logging.NOTSET)
        output = StringIO()
        self.replies = [success(AUTH), listing(CAMERA), httpx.ReadTimeout('sensitive-reply'), rejection()]
        with (redirect_stdout(output), redirect_stderr(output), self.assertLogs('httpx', 'INFO') as logs,
              self.assertNoLogs('ucon_trailcam_smtp.camera', 'DEBUG')):
            devices = await discover(self.account)
            shown = repr((self.account, devices, devices[0].new_reader))
            for reason, provider in ((Reason.TIMEOUT, self.account), (Reason.LOGIN_BLOCKED, self.provider())):
                error = await self.failure(reason, provider)
                shown += repr(error) + ''.join(traceback.format_exception(error))
        shown += output.getvalue() + ''.join(logs.output)
        for private in (ACCOUNT, PASSWORD, ENCODED, *AUTH.values(), *CAMERA.values(),
                        'sensitive-reply', VALUES['UBOX_ACCOUNT'], VALUES['UBOX_PASSWORD']):
            self.assertNotIn(private, shown)
