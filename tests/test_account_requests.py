"""Compare service and provider requests against fixed synthetic login vectors."""
import json
import unittest
from unittest.mock import patch

import httpx

from ucon_trailcam_smtp.camera import discover, select_device
from ucon_trailcam_smtp.camera.ucon import UconAccount
from ucon_trailcam_smtp.cloud_api import authenticate


class AccountReferenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_service_and_internal_account_use_the_same_protocol(self):
        calls = []

        def respond(request):
            calls.append((request.method, request.url, request.headers, json.loads(request.content)))
            if request.url.path == '/api/v3/login':
                data = {'Token': 'synthetic-token', 'uuid': 'synthetic-server'}
            else:
                data = {'infos': [{'device_uid': 'first'}, {'device_uid': 'selected'}]}
            return httpx.Response(200, json={'code': 0, 'data': data})

        for password, encoded in (('synthetic', 'ZR32SVhWdmAAO7TgJFuAfgMKi2Q,'),
                                  (' synthetic Ü trail 3 ', 'Dvr5y0_qtym3apQY-9bBELIYpcQ,')):
            calls.clear()
            account = 'fixture@example.invalid'
            async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                with patch('ucon_trailcam_smtp.cloud_api.uuid4', return_value='synthetic-local'):
                    _, uid = await authenticate(client, account, password, 0, camera_uid='selected')
            provider = UconAccount({'UCON_ACCOUNT': account, 'UCON_PASSWORD': password},
                                   transport_factory=lambda: httpx.MockTransport(respond))
            with patch('ucon_trailcam_smtp.camera.ucon.uuid4', return_value='synthetic-local'):
                device = select_device(await discover(provider), uid='selected')
            self.assertEqual(device.uid, uid)
            self.assertEqual(len(calls), 4)
            self.assertEqual(calls[:2], calls[2:])
            self.assertEqual(str(calls[0][1]), 'https://portal-uni-acc.ubiam.com/api/v3/login')
            self.assertEqual(calls[0][2]['User-Agent'], 'ucon/2.0.10')
            self.assertEqual(calls[0][3]['password'], encoded)
