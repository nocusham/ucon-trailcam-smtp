import json
import unittest
from unittest.mock import AsyncMock, patch

import httpx

from ucon_trailcam_smtp.cloud_api import ApiError, authenticate, discover_devices, list_cloud_events, list_devices
from ucon_trailcam_smtp.safe_diagnostics import cloud_fields


class CloudApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_refresh_and_event_query_reuse_session(self):
        calls = []
        devices = [{'device_uid': 'synthetic-a'}, {'device_uid': 'synthetic-b'}]

        def respond(request):
            calls.append(request.url.path)
            self.assertEqual(request.method, 'POST')
            self.assertEqual(request.headers['Content-Type'], 'application/json; charset=utf-8')
            body = json.loads(request.content)
            if request.url.path == '/api/v3/login':
                self.assertNotIn('X-Ubia-Auth-Usertoken', request.headers)
                self.assertEqual(body, {'account': 'test@example.invalid', 'password': 'encoded-fixture',
                                        'app': 'ucon', 'app_version': '2.0.10', 'device_type': 1,
                                        'lang': 'en', 'brand': 'Linux'})
                self.assertIn('uuid=local-fixture&lang=en', request.headers['X-Ubiaapi-Callcontext'])
                return httpx.Response(200, json={'code': 0, 'data': {'Token': 'fixture-token', 'uuid': 'server-fixture'}})
            self.assertEqual(request.headers['X-Ubia-Auth-Usertoken'], 'fixture-token')
            self.assertEqual(request.headers['X-Ubiaapi-Callcontext'],
                             'source=app&app=ucon&ver=2.0.10&uuid=server-fixture&lang=en')
            if request.url.path == '/api/v2/user/device_list':
                self.assertEqual(body, {})
                return httpx.Response(200, json={'code': 0, 'data': {'infos': devices}})
            self.assertEqual(request.url.path, '/api/user/qry/cloudvideo/list/v2')
            self.assertEqual(body, {'device_uids': ['synthetic-b'], 'begin': 100, 'end': 200})
            return httpx.Response(200, json={'code': 0, 'data': {'items': [], 'next': 7}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch('ucon_trailcam_smtp.camera.ucon_protocol.encode_password', return_value='encoded-fixture') as encode, \
                    patch('ucon_trailcam_smtp.cloud_api.uuid4', return_value='local-fixture'):
                headers, found = await discover_devices(client, 'test@example.invalid', 'fixture-password')
                self.assertEqual(found, devices)
                self.assertEqual(await list_devices(client, headers), devices)
                self.assertEqual(await list_cloud_events(client, headers, 'synthetic-b', 100, 200),
                                 {'items': [], 'next': 7})
            encode.assert_called_once_with('fixture-password')
        self.assertEqual(calls, ['/api/v3/login', '/api/v2/user/device_list',
                                 '/api/v2/user/device_list', '/api/user/qry/cloudvideo/list/v2'])

    async def test_login_rejection_stops_before_device_request(self):
        calls = []

        def respond(request):
            calls.append(request.url.path)
            return httpx.Response(200, json={'code': 20005, 'data': {'private': 'fixture-secret'}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch('ucon_trailcam_smtp.camera.ucon_protocol.encode_password', return_value='encoded-fixture'):
                with self.assertRaises(ApiError) as caught:
                    await discover_devices(client, 'test@example.invalid', 'fixture-password')
        self.assertEqual(calls, ['/api/v3/login'])
        self.assertEqual(cloud_fields(caught.exception), 'stage=login category=api_code api_code=20005')
        self.assertNotIn('fixture-secret', str(caught.exception))

    async def test_missing_token_stops_before_device_request(self):
        calls = []

        def respond(request):
            calls.append(request.url.path)
            return httpx.Response(200, json={'code': 0, 'data': {'other': 'fixture-secret'}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch('ucon_trailcam_smtp.camera.ucon_protocol.encode_password', return_value='encoded-fixture'):
                with self.assertRaises(ApiError) as caught:
                    await discover_devices(client, 'test@example.invalid', 'fixture-password')
        self.assertEqual(calls, ['/api/v3/login'])
        self.assertEqual(cloud_fields(caught.exception), 'stage=login category=invalid_schema')

    async def test_invalid_event_array_is_not_an_empty_success(self):
        for data in ({}, {'items': None}, {'items': {'private': 'fixture-secret'}}):
            with self.subTest(data=data):
                async with httpx.AsyncClient(transport=httpx.MockTransport(
                        lambda _: httpx.Response(200, json={'code': 0, 'data': data}))) as client:
                    with self.assertRaises(ApiError) as caught:
                        await list_cloud_events(client, {}, 'synthetic-a', 100, 200)
                self.assertEqual(cloud_fields(caught.exception), 'stage=cloud_event_list category=invalid_schema')
                self.assertNotIn('fixture-secret', str(caught.exception))

    async def test_uid_selection_never_falls_back_to_index(self):
        a, b = {'device_uid': 'synthetic-a'}, {'device_uid': 'synthetic-b'}
        with patch('ucon_trailcam_smtp.cloud_api.discover_devices', new_callable=AsyncMock) as discover:
            discover.return_value = ({'fixture': 'header'}, [b, a])
            self.assertEqual(await authenticate(None, 'account', 'password', 0, camera_uid='synthetic-a'),
                             ({'fixture': 'header'}, 'synthetic-a'))
            for devices in ([b], [a, a], None):
                discover.return_value = ({}, devices)
                with self.assertRaises(ApiError):
                    await authenticate(None, 'account', 'password', 0, camera_uid='synthetic-a')

    async def test_relay_credentials_from_selected_device_only(self):
        a = {'device_uid': 'synthetic-a', 'device_pwd': 'fixture-a', 'device_name': 'a'}
        b = {'device_uid': 'synthetic-b', 'device_pwd': 'fixture-b', 'device_name': 'b'}
        from ucon_trailcam_smtp.camera_selection import SelectionError, relay_credentials, select_device

        self.assertEqual(relay_credentials(select_device([b, a], uid='synthetic-a')),
                         ('synthetic-a', 'fixture-a', 'a'))
        with self.assertRaises(SelectionError):
            relay_credentials(select_device([b, {'device_uid': 'synthetic-a'}], uid='synthetic-a'))

    async def test_boolean_api_code_cannot_authorize_an_empty_success(self):
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda _: httpx.Response(200, json={'code': False, 'data': {'items': []}}))) as client:
            with self.assertRaises(ApiError) as error:
                await list_cloud_events(client, {}, 'fixture', 100, 200)
            self.assertEqual(error.exception.diagnostic_kind, 'invalid_schema')

    async def test_ubox_login_and_device_discovery_with_assigned_allowed_host(self):
        for api_dn in ('https://portal-uni-acc.ubiam.com', 'Portal-Uni-Acc.ubiam.com'):
            with self.subTest(api_dn=api_dn):
                calls = []
                devices = [{'device_uid': 'ubox-a'}, {'device_uid': 'ubox-b'}]

                def respond(request):
                    calls.append((str(request.url), dict(request.headers), json.loads(request.content)))
                    if request.url.path == '/api/pub/account/login/v3':
                        return httpx.Response(200, json={
                            'code': 0,
                            'data': {
                                'Token': 'ubox-token-1',
                                'Token_secret': 'ubox-secret-must-not-leak',
                                'uuid': 'ubox-server-uuid',
                                'login_node': 'us',
                                'svcloc': {'api_dn': api_dn},
                            },
                        })
                    return httpx.Response(200, json={'code': 0, 'data': {'infos': devices, 'items': []}})

                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    with patch('ucon_trailcam_smtp.camera.ucon_protocol.encode_password', return_value='encoded-ubox') as encode, \
                            patch('ucon_trailcam_smtp.cloud_api.uuid4', return_value='ubox-local-uuid'):
                        headers, found = await discover_devices(
                            client, 'ubox@example.invalid', 'ubox-password', provider='ubox',
                        )
                    encode.assert_called_once_with('ubox-password')
                self.assertEqual(found, devices)
                self.assertEqual(len(calls), 2)
                login_url, login_headers, login_body = calls[0]
                self.assertEqual(login_url, 'https://portal-uni.ubianet.com/api/pub/account/login/v3')
                self.assertNotIn('x-ubia-auth-usertoken', {k.lower() for k in login_headers})
                self.assertEqual(login_headers['user-agent'], 'ubox/1.1.372')
                self.assertEqual(
                    login_headers['x-ubiaapi-callcontext'],
                    'source=app&app=ubox&os=android&ver=1.1.372&uuid=ubox-local-uuid&lang=en',
                )
                self.assertEqual(login_body, {
                    'app': 'ubox', 'app_version': '1.1.372', 'lang': 'en',
                    'device_type': 1, 'brand': 'Android',
                    'account': 'ubox@example.invalid', 'password': 'encoded-ubox',
                })
                dev_url, dev_headers, dev_body = calls[1]
                self.assertEqual(dev_url, 'https://portal-uni-acc.ubiam.com/api/user/qry/device/list/v2')
                self.assertEqual(dev_headers['x-ubia-auth-usertoken'], 'ubox-token-1')
                self.assertEqual(
                    dev_headers['x-ubiaapi-callcontext'],
                    'source=app&app=ubox&os=android&ver=1.1.372&uuid=ubox-server-uuid&lang=en',
                )
                self.assertEqual(dev_body, {})
                self.assertEqual(headers['X-Ubia-Auth-UserToken'], 'ubox-token-1')

    async def test_ubox_omitted_svcloc_uses_fixed_login_origin(self):
        urls = []

        def respond(request):
            urls.append(str(request.url))
            if request.url.path == '/api/pub/account/login/v3':
                return httpx.Response(200, json={'code': 0, 'data': {'Token': 'ubox-token', 'uuid': 'u1'}})
            return httpx.Response(200, json={'code': 0, 'data': {'infos': []}})

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            with patch('ucon_trailcam_smtp.camera.ucon_protocol.encode_password', return_value='enc'):
                _, found = await discover_devices(client, 'ubox@example.invalid', 'pw', provider='ubox')
        self.assertEqual(found, [])
        self.assertEqual(urls, [
            'https://portal-uni.ubianet.com/api/pub/account/login/v3',
            'https://portal-uni.ubianet.com/api/user/qry/device/list/v2',
        ])

    async def test_ubox_disallowed_svcloc_host_fails_closed_before_second_request(self):
        bad_svclocs = (
            ('foreign_domain', {'api_dn': 'evil.example'}),
            ('https_foreign_domain', {'api_dn': 'https://evil.example'}),
            ('unverified_ubiam_subdomain', {'api_dn': 'portal-eu.ubiam.com'}),
            ('https_unverified_ubiam_subdomain', {'api_dn': 'https://portal-eu.ubiam.com'}),
            ('directory_subdomain', {'api_dn': 'm1.ubianet.com'}),
            ('suffix_spoof', {'api_dn': 'https://portal-uni-acc.ubiam.com.evil.example'}),
            ('http_scheme', {'api_dn': 'http://portal-uni-acc.ubiam.com'}),
            ('uppercase_scheme', {'api_dn': 'HTTPS://portal-uni-acc.ubiam.com'}),
            ('double_scheme', {'api_dn': 'https://https://portal-uni-acc.ubiam.com'}),
            ('bare_scheme', {'api_dn': 'https://'}),
            ('with_port', {'api_dn': 'portal-uni-acc.ubiam.com:8443'}),
            ('https_with_port', {'api_dn': 'https://portal-uni-acc.ubiam.com:8443'}),
            ('https_with_443', {'api_dn': 'https://portal-uni-acc.ubiam.com:443'}),
            ('with_path', {'api_dn': 'portal-uni-acc.ubiam.com/x'}),
            ('https_with_slash', {'api_dn': 'https://portal-uni-acc.ubiam.com/'}),
            ('https_with_path', {'api_dn': 'https://portal-uni-acc.ubiam.com/x'}),
            ('with_query', {'api_dn': 'https://portal-uni-acc.ubiam.com?x=1'}),
            ('with_fragment', {'api_dn': 'https://portal-uni-acc.ubiam.com#x'}),
            ('with_userinfo', {'api_dn': 'a@portal-uni-acc.ubiam.com'}),
            ('https_with_userinfo', {'api_dn': 'https://a@portal-uni-acc.ubiam.com'}),
            ('ipv4', {'api_dn': '127.0.0.1'}),
            ('https_ipv4', {'api_dn': 'https://127.0.0.1'}),
            ('ipv6', {'api_dn': '[::1]'}),
            ('empty_str', {'api_dn': ''}),
            ('whitespace', {'api_dn': '   '}),
            ('surrounding_space', {'api_dn': ' https://portal-uni-acc.ubiam.com '}),
            ('inner_space', {'api_dn': 'https:// portal-uni-acc.ubiam.com'}),
            ('control_char', {'api_dn': 'https://portal-uni-acc.ubiam.com\r\nX-Inject: 1'}),
            ('none_host', {'api_dn': None}),
            ('int_host', {'api_dn': 443}),
            ('svcloc_not_dict', 'https://portal-uni-acc.ubiam.com'),
            ('svcloc_none', None),
        )
        for label, svcloc in bad_svclocs:
            with self.subTest(label=label):
                calls = []

                def respond(request):
                    calls.append(str(request.url))
                    return httpx.Response(200, json={
                        'code': 0,
                        'data': {'Token': 'secret-ubox-token', 'uuid': 'u1', 'svcloc': svcloc},
                    })

                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    with patch('ucon_trailcam_smtp.camera.ucon_protocol.encode_password', return_value='enc'):
                        with self.assertRaises(ApiError) as caught:
                            await discover_devices(client, 'ubox@example.invalid', 'pw', provider='ubox')
                # Token must never be sent to any second endpoint.
                self.assertEqual(calls, ['https://portal-uni.ubianet.com/api/pub/account/login/v3'])
                self.assertEqual(cloud_fields(caught.exception), 'stage=login category=disallowed_host')
                self.assertNotIn('evil.example', str(caught.exception))
                self.assertNotIn('secret-ubox-token', str(caught.exception))

    async def test_invalid_session_fields_and_disallowed_list_origin_fail_closed(self):
        bad_logins = (
            {'Token': 'token with space', 'uuid': 'u1'},
            {'Token': 'tok\r\nX:1', 'uuid': 'u1'},
            {'Token': 'tok1', 'token': 'tok2', 'uuid': 'u1'},
            {'Token': 'tok1', 'uuid': 'bad&app=evil'},
            {'Token': 'tok1', 'uuid': ''},
        )
        for data in bad_logins:
            with self.subTest(data=data):
                calls = []

                def respond(request):
                    calls.append(request.url.path)
                    return httpx.Response(200, json={'code': 0, 'data': data})

                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    with patch('ucon_trailcam_smtp.camera.ucon_protocol.encode_password', return_value='enc'):
                        with self.assertRaises(ApiError) as caught:
                            await discover_devices(client, 'ubox@example.invalid', 'pw', provider='ubox')
                self.assertEqual(len(calls), 1)
                self.assertEqual(cloud_fields(caught.exception), 'stage=login category=invalid_schema')

        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda _: AssertionError('disallowed origin must not send HTTP'))) as client:
            with self.assertRaises(ApiError) as caught:
                await list_devices(client, {}, provider='ubox', origin='https://evil.example')
        self.assertEqual(cloud_fields(caught.exception), 'stage=device_discovery category=disallowed_host')

        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda _: AssertionError('unsupported provider must not send HTTP'))) as client:
            with self.assertRaises(ValueError):
                await discover_devices(client, 'a', 'b', provider='invalid')
