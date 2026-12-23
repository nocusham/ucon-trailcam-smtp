"""Offline tests for tools.ubox_probe (cloud watch, P4P/KCP read-only session, redaction)."""
import asyncio
import base64
import hashlib
import io
import json
import os
import struct
import tempfile
import unittest
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx
from kcp.extension import KCP

from tools import ubox_probe
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera.contracts import CameraError, Recording


SECRET_ACCOUNT = 'ubox-private@example.invalid'
SECRET_PASSWORD = 'PrivateUboxPassword!123'
SECRET_TOKEN = 'SECRET-UBOX-TOKEN-999'
SECRET_UID = 'SYNTHETICUBOX0000001'
SECRET_PWD = 'SECRETDEVPWD0001'
SECRET_NAME = 'Private Camera Name'

# Minimal valid 16x8 JPEG (2 blocks when padded with APP segment > 1200 bytes).
_BASE_JPEG = base64.b64decode(
    '/9j/4AAQSkZJRgABAQAAAQABAAD/2wBDAAgGBgcGBQgHBwcJCQgKDBQNDAsLDBkSEw8UHRofHh0aHBwgJC4n'
    'ICIsIxwcKDcpLDAxNDQ0Hyc5PTgyPC4zNDL/2wBDAQkJCQwLDBgNDRgyIRwhMjIyMjIyMjIyMjIyMjIyMjIy'
    'MjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjIyMjL/wAARCAAIABADASIAAhEBAxEB/8QAFQABAQAAAAAA'
    'AAAAAAAAAAAAAAX/xAAUEAEAAAAAAAAAAAAAAAAAAAAA/8QAFAEBAAAAAAAAAAAAAAAAAAAABf/EABQRAQAA'
    'AAAAAAAAAAAAAAAAAAD/2gAMAwEAAhEDEQA/AIwAUo//2Q=='
)
SAMPLE_JPEG = _BASE_JPEG[:2] + b'\xff\xef' + struct.pack('>H', 1302) + (b'\x5a' * 1300) + _BASE_JPEG[2:]
SAMPLE_MP4 = b'\x00\x00\x00\x18ftypisom\x00\x00\x00\x00isommp42' + (b'\x00' * 1500)


class _Clock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def step(self, delta=0.05):
        self.now += delta


class _FakePeerSocket:
    """In-memory P4P + native KCP + RDT responder simulating a UBox camera."""

    def __init__(self, clock, *, uid=SECRET_UID, manufacturer=b'WOLFANG\x00',
                 firmware=b'2420.0.19.29\x00', capture_byte=0,
                 recordings=(), media_files=None, close_status=0):
        self.clock = clock
        self.uid = wire.field(uid, 20)
        self.manufacturer = manufacturer
        self.firmware = firmware
        self.capture_byte = capture_byte
        self.recordings = tuple(recordings)
        self.media_files = media_files or {}
        self.close_status = close_status
        self.inbox: list[bytes] = []
        self.closed = False
        self.seen_client_flags: list[int] = []
        self.seen_rdt_commands: list[int] = []
        self._kcp = None
        self._kcp_out: list[bytes] = []
        self._route = b'RT'
        self._tag = b'TG'
        self._conv = b''
        self._rdt_buf = bytearray()
        self._clock_start = clock()

    def settimeout(self, _value):
        pass

    def connect(self, _peer):
        pass

    def getsockname(self):
        return ('192.0.2.10', 45000)

    def close(self):
        self.closed = True

    def _queue_rdt(self, kind, code, body):
        frame = struct.pack('<4I', kind, 0, len(body), code) + body
        self._kcp.enqueue(frame)
        self._flush_kcp()

    def _flush_kcp(self):
        self._kcp.update(int((self.clock() - self._clock_start) * 1000))
        self._kcp.flush()
        for seg in self._kcp_out:
            self.inbox.append(wire.encode(wire.RELAY_DATA, seg, route=self._route))
        self._kcp_out.clear()

    def _make_961_body(self):
        payload = bytearray(352)
        payload[:len(self.manufacturer)] = self.manufacturer
        struct.pack_into('<II', payload, 24, 30528, 29000)
        payload[42] = 5
        payload[43] = 7
        payload[64:64 + len(self.firmware)] = self.firmware
        # Embed a secret that must be scrubbed from ascii_labels.
        secret_bytes = SECRET_UID.encode('ascii')
        payload[120:120 + len(secret_bytes)] = secret_bytes
        return bytes(16) + bytes(payload)

    def _make_access_reply(self):
        body = bytearray(452)
        body[397] = self.capture_byte
        body[100:100 + len(self.firmware)] = self.firmware
        return wire.encode(wire.ACCESS_REPLY, bytes(body))

    def _handle_rdt_request(self, kind, code, body):
        self.seen_rdt_commands.append((kind, code))
        if (kind, code) == (3, 960):
            self._queue_rdt(4, 961, self._make_961_body())
        elif (kind, code) == (3, 256):
            page_hdr = bytearray(12)
            page_hdr[7] = len(self.recordings)
            struct.pack_into('<H', page_hdr, 8, len(self.recordings))
            rows = b''.join(
                struct.pack('<IHBB', r.start_time, r.length, r.src_event, r.src_status)
                for r in self.recordings
            )
            self._queue_rdt(4, 257, bytes(page_hdr) + rows)
        elif (kind, code) == (3, 260):
            mtype = body[5]
            epoch = struct.unpack_from('<I', body, 8)[0]
            name, data = self.media_files[(epoch, mtype)]
            name_b = name.encode('ascii')
            offer_hdr = bytearray(28)
            offer_hdr[6] = len(name_b)
            struct.pack_into('<I', offer_hdr, 8, len(data))
            offer_hdr[12:28] = hashlib.md5(data, usedforsecurity=False).digest()
            self._queue_rdt(4, 261, bytes(offer_hdr) + name_b)
        elif (kind, code) == (3, 262):
            epoch = struct.unpack_from('<I', body, 4)[0]
            mtype = body[9]
            _, data = self.media_files[(epoch, mtype)]
            for offset in range(0, len(data), 1200):
                chunk = data[offset:offset + 1200]
                blk_hdr = bytearray(24)
                struct.pack_into('<I', blk_hdr, 4, epoch)
                blk_hdr[10] = mtype
                struct.pack_into('<II', blk_hdr, 16, offset, len(chunk))
                padded = chunk.ljust(1200, b'\x00')
                self._queue_rdt(0x1000004, 263, bytes(blk_hdr) + padded)

    def send(self, data: bytes) -> int:
        plain = wire.decode(data)
        assert plain is not None
        cmd = wire.command(plain)
        if cmd == 0x00241201:  # wake
            body = bytearray(52)
            body[20:40] = self.uid
            self.inbox.append(wire.encode(wire.WAKE_REPLY, bytes(body)))
        elif cmd == 0x00241205:  # access request
            self.seen_client_flags.append(plain[82])
            self._conv = plain[88:92]
            alive_body = bytes(4) + b'BIND' + self._conv + bytes(8)
            self.inbox.append(wire.encode(0x00421406, alive_body, tag=self._tag, route=self._route))
            self.inbox.append(self._make_access_reply())
            self._clock_start = self.clock()
            self._kcp = KCP(
                int.from_bytes(self._conv, 'little', signed=True),
                no_delay=True, update_interval=10, resend_count=0, no_congestion_control=True,
                send_window_size=128, receive_window_size=256,
            )
            self._kcp.include_outbound_handler(lambda _, seg: self._kcp_out.append(seg))
            # Queue one initial preview video frame.
            self._queue_rdt(0x11, 0, b'\x00' * 32)
        elif cmd == 0x00241409:  # client KCP data
            self._kcp.receive(plain[16:])
            self._flush_kcp()
            while msg := self._kcp.get_received():
                self._rdt_buf.extend(msg)
                while len(self._rdt_buf) >= 16:
                    kind, _, size, code = struct.unpack_from('<4I', self._rdt_buf)
                    if len(self._rdt_buf) < 16 + size:
                        break
                    body = bytes(self._rdt_buf[16:16 + size])
                    del self._rdt_buf[:16 + size]
                    self._handle_rdt_request(kind, code, body)
        elif cmd == 0x00241207:  # logout
            reply_body = struct.pack('<I', self.close_status) + bytes(32)
            self.inbox.append(wire.encode(wire.CLOSE_REPLY, reply_body))
        return len(data)

    def recv(self, _bufsize: int) -> bytes:
        self.clock.step(0.05)
        if self._kcp is not None:
            self._flush_kcp()
        if self.inbox:
            return self.inbox.pop(0)
        raise TimeoutError


class UBoxProbeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.secrets = self.root / 'ubox.env'
        self.secrets.write_text(
            f'UBOX_ACCOUNT={SECRET_ACCOUNT}\nUBOX_PASSWORD={SECRET_PASSWORD}\n',
            encoding='utf-8',
        )
        self.secrets.chmod(0o600)

    def assert_no_secrets(self, text: str):
        for forbidden in (SECRET_ACCOUNT, SECRET_PASSWORD, SECRET_TOKEN, SECRET_UID, SECRET_PWD, SECRET_NAME):
            self.assertNotIn(forbidden, text)

    def test_preflight_without_live_makes_no_network_calls(self):
        out, err = io.StringIO(), io.StringIO()
        with patch('httpx.AsyncClient', side_effect=AssertionError('network forbidden in preflight')):
            code = ubox_probe.main(
                ['--secrets-file', str(self.secrets), '--model-num', '2420'],
                out=out, err=err,
            )
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), '')
        parsed = json.loads(out.getvalue())
        self.assertEqual(parsed['preflight'], 'ok')
        self.assertFalse(parsed['network'])
        self.assertEqual(parsed['mode'], 'p4p_readonly')
        self.assert_no_secrets(out.getvalue())

    def test_watch_activity_tracks_passive_latest_active_delta_with_one_login(self):
        calls = []
        active_values = [1797950000, 1797950000, 1797950045]

        def handler(request):
            calls.append(str(request.url))
            if request.url.path == '/api/pub/account/login/v3':
                return httpx.Response(200, json={
                    'code': 0,
                    'data': {
                        'Token': SECRET_TOKEN,
                        'uuid': 'ubox-watch-uuid',
                        'svcloc': {'api_dn': 'https://portal-uni-acc.ubiam.com'},
                    },
                })
            cur = active_values.pop(0)
            return httpx.Response(200, json={
                'code': 0,
                'data': {
                    'infos': [
                        {
                            'device_uid': SECRET_UID,
                            'device_name': SECRET_NAME,
                            'device_pwd': SECRET_PWD,
                            'model_num': '2420',
                            'dynamic_info': {
                                'device_uid': SECRET_UID,
                                'online_state': '2',
                                'battery': 75,
                                'signal': 2,
                                'is_battery_charging': False,
                                'is_low_power': False,
                                'latest_active_utc': cur,
                            },
                        },
                    ],
                },
            })

        out = io.StringIO()
        async def noop_sleep(_s):
            pass

        code = asyncio.run(ubox_probe.watch_activity(
            SECRET_ACCOUNT, SECRET_PASSWORD,
            duration_s=30, interval_s=15,
            zone=ZoneInfo('Europe/Berlin'),
            model_num='2420',
            transport=httpx.MockTransport(handler),
            out=out, sleep=noop_sleep, now_fn=lambda: 1797950100,
        ))
        self.assertEqual(code, 0)
        # Exactly 1 login + 3 passive device/list/v2 polls.
        self.assertEqual(calls, [
            'https://portal-uni.ubianet.com/api/pub/account/login/v3',
            'https://portal-uni-acc.ubiam.com/api/user/qry/device/list/v2',
            'https://portal-uni-acc.ubiam.com/api/user/qry/device/list/v2',
            'https://portal-uni-acc.ubiam.com/api/user/qry/device/list/v2',
        ])
        lines = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual(len(lines), 4)
        self.assertEqual(lines[0]['cameras'][0]['activity_delta_s'], 0)
        self.assertEqual(lines[2]['cameras'][0]['activity_delta_s'], 45)
        self.assertTrue(lines[3]['cameras']['cam[0]']['advanced'])
        self.assertEqual(lines[3]['cameras']['cam[0]']['delta_s'], 45)
        self.assert_no_secrets(out.getvalue())

    def test_p4p_readonly_session_device_info_list_download_reference_and_reconnect(self):
        rec_epoch = 1797940800  # 2026-12-22 12:00:00 UTC -> 13:00:00 CET
        rec = Recording(rec_epoch, 10, 4, 4, 1)
        peers = []

        def make_session(uid, password, *, relay, alternatives=(), client_flag=0, secrets_to_scrub=()):
            clock = _Clock()
            peer = _FakePeerSocket(
                clock,
                uid=uid,
                manufacturer=b'WOLFANG\x00',
                firmware=b'2420.0.19.29\x00',
                capture_byte=0,
                recordings=(rec,),
                media_files={
                    (rec_epoch, 2): ('20261222_130000_000_010_P.jpg', SAMPLE_JPEG),
                    (rec_epoch, 1): ('20261222_130000_000_010_P.mp4', SAMPLE_MP4),
                },
            )
            peers.append(peer)
            return ubox_probe.UBoxReadOnlySession(
                uid, password, relay=relay, alternatives=alternatives,
                client_flag=client_flag, clock=clock,
                socket_factory=lambda: peer, secrets_to_scrub=secrets_to_scrub,
            )

        def cloud_handler(request):
            if request.url.path == '/api/pub/account/login/v3':
                return httpx.Response(200, json={
                    'code': 0,
                    'data': {
                        'Token': SECRET_TOKEN,
                        'uuid': 'ubox-p4p-uuid',
                        'svcloc': {'api_dn': 'https://portal-uni-acc.ubiam.com'},
                    },
                })
            return httpx.Response(200, json={
                'code': 0,
                'data': {
                    'infos': [{
                        'device_uid': SECRET_UID,
                        'device_name': SECRET_NAME,
                        'device_pwd': SECRET_PWD,
                        'model_num': '2420',
                        'model_dev_type': 1,
                        'product_id': 901156,
                        'vendor_id': 10000108,
                        'ps_name': 'eu',
                        'has_cloud_storage': False,
                        'is_cloud_storage_opened': False,
                        'dynamic_info': {
                            'device_uid': SECRET_UID,
                            'online_state': '2',
                            'battery': 55,
                            'signal': 2,
                            'latest_active_utc': rec_epoch,
                        },
                    }],
                },
            })

        ref_path = self.root / 'card_copy.jpg'
        ref_path.write_bytes(SAMPLE_JPEG)
        out_path = self.root / 'downloaded.jpg'

        args = ubox_probe.build_parser().parse_args([
            '--secrets-file', str(self.secrets),
            '--live',
            '--model-num', '2420',
            '--list-day', '2026-12-22',
            '--download-at', str(rec_epoch),
            '--medium', 'jpeg',
            '--output', str(out_path),
            '--reference', str(ref_path),
            '--reconnect-gap', '30',
        ])
        out = io.StringIO()
        async def noop_sleep(_s):
            pass

        with patch.object(IPv4Address, 'is_global', True):
            code = asyncio.run(ubox_probe.run_p4p_probe(
                args, SECRET_ACCOUNT, SECRET_PASSWORD,
                zone=ZoneInfo('Europe/Berlin'),
                transport=httpx.MockTransport(cloud_handler),
                relay_override='198.51.100.10',
                session_factory=make_session,
                out=out, sleep=noop_sleep,
            ))
        self.assertEqual(code, 0)
        self.assertEqual(len(peers), 2)
        self.assertEqual(peers[0].seen_client_flags, [0])
        self.assertEqual(peers[1].seen_client_flags, [0])
        # Strictly read-only RDT commands only (no IOCTRL 74 or any write command).
        self.assertEqual(peers[0].seen_rdt_commands, [(3, 960), (1, 0), (3, 256), (3, 960), (3, 260), (3, 262)])
        self.assertEqual(peers[1].seen_rdt_commands, [(3, 960), (1, 0), (3, 256), (3, 960)])
        self.assertTrue(all(p.closed for p in peers))

        # Parse the two JSON reports emitted by the two attempts.
        decoder = json.JSONDecoder()
        raw = out.getvalue()
        self.assert_no_secrets(raw)
        first, pos = decoder.raw_decode(raw.lstrip())
        second, _ = decoder.raw_decode(raw.lstrip()[pos:].lstrip())

        self.assertEqual(first['attempt'], 1)
        self.assertEqual(first['device_info']['manufacturer'], 'WOLFANG')
        self.assertEqual(first['device_info']['sd_total_mib'], 30528)
        self.assertEqual(first['device_info']['sd_free_mib'], 29000)
        self.assertIn('2420.0.19.29', first['device_info']['firmware_versions'])
        self.assertEqual(first['access_reply']['capture_mode'], 'video')
        self.assertEqual(first['access_reply']['byte_413'], 0)
        self.assertEqual(first['sd_list']['in_window'], 1)
        self.assertEqual(first['sd_list']['entries'][0]['duration_s'], 10)
        self.assertEqual(first['download']['width'], 16)
        self.assertEqual(first['download']['height'], 8)
        self.assertTrue(first['download']['md5_verified'])
        self.assertTrue(first['download']['reference_bytes_equal'])
        self.assertTrue(first['download']['reference_sha256_equal'])
        self.assertTrue(first['download']['saved'])
        self.assertEqual(out_path.read_bytes(), SAMPLE_JPEG)
        self.assertEqual(out_path.stat().st_mode & 0o777, 0o600)
        self.assertTrue(first['session']['local_closed'])
        self.assertTrue(first['session']['status_zero'])

        self.assertEqual(second['attempt'], 2)
        self.assertIsNotNone(second['actual_gap_s'])
        self.assertEqual(second['sd_list']['in_window'], 1)
        self.assertTrue(second['session']['local_closed'])

    def test_verify_mp4_and_reject_corrupt_media_and_bad_selectors(self):
        self.assertEqual(ubox_probe.verify_media_bytes(SAMPLE_MP4, 'mp4'), {'format': 'mp4', 'brand': 'isom'})
        with self.assertRaises(CameraError):
            ubox_probe.verify_media_bytes(b'not-an-mp4', 'mp4')
        with self.assertRaises(CameraError):
            ubox_probe.verify_media_bytes(b'not-a-jpeg', 'jpeg')

        devices = [
            {'device_uid': 'U1', 'model_num': '2447'},
            {'device_uid': 'U2', 'model_num': '2420'},
        ]
        self.assertEqual(ubox_probe.select_ubox_device(devices, model_num='2420')[0], 1)
        with self.assertRaises(ValueError):
            ubox_probe.select_ubox_device(devices, model_num='9999')
        with self.assertRaises(ValueError):
            ubox_probe.select_ubox_device([{'device_uid': 'U1', 'model_num': '2420'},
                                           {'device_uid': 'U2', 'model_num': '2420'}], model_num='2420')

    def test_ucon_credentials_cannot_satisfy_ubox_probe(self):
        ucon_only = self.root / 'ucon_only.env'
        ucon_only.write_text('UCON_ACCOUNT=ucon@example.invalid\nUCON_PASSWORD=uconpass\n', encoding='utf-8')
        ucon_only.chmod(0o600)
        out, err = io.StringIO(), io.StringIO()
        code = ubox_probe.main(['--secrets-file', str(ucon_only), '--model-num', '2420'], out=out, err=err)
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('UBOX_ACCOUNT and UBOX_PASSWORD are required', err.getvalue())


if __name__ == '__main__':
    unittest.main()
