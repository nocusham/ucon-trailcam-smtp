"""Offline tests for tools.ubox_probe (cloud watch, push check, UBox multi-relay wake/P4P/KCP, redaction)."""
import asyncio
import base64
import hashlib
import io
import json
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
from ucon_trailcam_smtp.camera.contracts import CameraError, Reason, Recording, Stage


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


def _wake_reply_packet(uid_bytes: bytes, *, count: int = 1, status: int = 2) -> bytes:
    body = bytearray(52)
    body[0] = count
    body[20:40] = uid_bytes
    body[40] = status
    return wire.encode(wire.WAKE_REPLY, bytes(body))


def _directory_packet(slots: list[tuple[str, int, int]], uid_bytes: bytes,
                      *, command: int = wire.DIRECTORY_REPLY) -> bytes:
    """Build a 152-byte 0x00821052 reply with (ip, port, flags) entries."""
    body = bytearray(136)
    body[4:24] = uid_bytes
    for i, (ip, port, flags) in enumerate(slots):
        body[36 + i] = flags
        struct.pack_into('>H', body, 40 + 2 * i, port)
        body[56 + 4 * i:60 + 4 * i] = IPv4Address(ip).packed
    return wire.encode(command, bytes(body))


class _FakePeerSocket:
    """In-memory multi-relay P4P + native KCP + RDT responder simulating a UBox camera."""

    def __init__(self, clock, *, uid=SECRET_UID, device_mode=b'WT08-EU4G\x00',
                 manufacturer=b'WOLFANG\x00', version_bytes=(29, 19, 0, 1),
                 firmware=b'2420.0.19.29\x00', capture_byte=0,
                 raw_device_type=13, model_num_u16=2420, hw_pkg_u16=23,
                 recordings=(), media_files=None, close_status=0,
                 wake_script=None, delayed_wake_on_bind=False):
        self.clock = clock
        self.uid_str = uid
        self.uid = wire.field(uid, 20)
        self.device_mode = device_mode
        self.manufacturer = manufacturer
        self.version_bytes = bytes(version_bytes)
        self.firmware = firmware
        self.capture_byte = capture_byte
        self.raw_device_type = raw_device_type
        self.model_num_u16 = model_num_u16
        self.hw_pkg_u16 = hw_pkg_u16
        self.recordings = tuple(recordings)
        self.media_files = media_files or {}
        self.close_status = close_status
        # wake_script: callable(peer, call_index) -> list[tuple[bytes, tuple[str, int]]]
        self.wake_script = wake_script
        self.delayed_wake_on_bind = delayed_wake_on_bind
        self.wake_inbox: list[tuple[bytes, tuple[str, int]]] = []
        self.inbox: list[bytes] = []
        self.closed = False
        self.connected_peer: tuple[str, int] | None = None
        self.wake_targets: list[tuple[str, int]] = []
        self.seen_client_flags: list[int] = []
        self.seen_device_users: list[str] = []
        self.seen_session_seconds: list[int] = []
        self.seen_rdt_commands: list[tuple[int, int]] = []
        self._kcp = None
        self._kcp_out: list[bytes] = []
        self._route = b'RT'
        self._tag = b'TG'
        self._conv = b''
        self._rdt_buf = bytearray()
        self._clock_start = clock()
        self._wake_count_per_peer: dict[tuple[str, int], int] = {}

    def settimeout(self, _value):
        pass

    def connect(self, peer):
        self.connected_peer = peer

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
        hdr = bytearray(16)
        hdr[:len(self.device_mode)] = self.device_mode
        payload = bytearray(352)
        payload[:len(self.manufacturer)] = self.manufacturer
        payload[16:20] = self.version_bytes
        struct.pack_into('<II', payload, 24, 30528, 29000)
        payload[32] = 0x7E
        payload[36] = 2
        payload[37] = 1
        payload[38] = 2
        payload[39] = 1
        payload[40] = 1
        payload[42] = 5
        payload[43] = 7
        payload[64:64 + len(self.firmware)] = self.firmware
        struct.pack_into('<I', payload, 100, 0x00010203)
        payload[196] = 1
        payload[197] = 1
        payload[247] = 0
        payload[256] = 0
        # Embed full UID and UID-prefix AP SSID that MUST be scrubbed.
        secret_bytes = self.uid_str.encode('ascii')
        payload[120:120 + len(secret_bytes)] = secret_bytes
        ap_ssid = f'UBox_{self.uid_str[:4]}'.encode('ascii')
        payload[150:150 + len(ap_ssid)] = ap_ssid
        other_ssid = b'UBox_ABCD'
        payload[170:170 + len(other_ssid)] = other_ssid
        return bytes(hdr) + bytes(payload)

    def _make_access_reply(self):
        body = bytearray(452)
        struct.pack_into('<h', body, 24, 0)  # P+40 login_status = 0
        struct.pack_into('<H', body, 68, self.model_num_u16)  # P+84
        struct.pack_into('<H', body, 70, self.hw_pkg_u16)     # P+86
        body[89] = self.raw_device_type                       # P+105
        struct.pack_into('<I', body, 152, 0x00200002)         # P+168 ex_mask_1
        struct.pack_into('<I', body, 156, 0)                  # P+172 ex_mask_2
        struct.pack_into('<I', body, 160, 0x00303A25)         # P+176 main_mask
        body[372:376] = self.version_bytes                    # P+388 fullFwVer
        struct.pack_into('<I', body, 376, 0x00010203)         # P+392 fwVer4G
        body[395] = 0                                         # P+411 vrexttype
        body[397] = self.capture_byte                         # P+413 uconmode
        body[398] = 2                                         # P+414 recmode
        body[399] = 10                                        # P+415 recduration
        body[404] = 1                                         # P+420 picSize
        body[200:200 + len(self.firmware)] = self.firmware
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

    def sendto(self, data: bytes, peer: tuple[str, int]) -> int:
        plain = wire.decode(data)
        assert plain is not None
        assert wire.command(plain) == 0x00241201
        self.wake_targets.append(peer)
        idx = self._wake_count_per_peer.get(peer, 0) + 1
        self._wake_count_per_peer[peer] = idx
        if self.wake_script is not None:
            for item in self.wake_script(peer, idx, self.uid):
                self.wake_inbox.append(item)
        else:
            self.wake_inbox.append((_wake_reply_packet(self.uid, count=1, status=2), peer))
        return len(data)

    def recvfrom(self, _bufsize: int) -> tuple[bytes, tuple[str, int]]:
        self.clock.step(0.05)
        if self.wake_inbox:
            return self.wake_inbox.pop(0)
        self.clock.step(0.5)
        raise TimeoutError

    def send(self, data: bytes) -> int:
        assert self.connected_peer is not None
        plain = wire.decode(data)
        assert plain is not None
        cmd = wire.command(plain)
        if cmd == 0x00241205:  # access request
            self.seen_client_flags.append(plain[82])
            self.seen_device_users.append(plain[92:108].split(b'\x00', 1)[0].decode('ascii'))
            self.seen_session_seconds.append(struct.unpack_from('<I', plain, 116)[0])
            self._conv = plain[88:92]
            if self.delayed_wake_on_bind:
                self.delayed_wake_on_bind = False
                self.inbox.append(_wake_reply_packet(self.uid, count=1, status=2))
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
        for forbidden in (
            SECRET_ACCOUNT, SECRET_PASSWORD, SECRET_TOKEN, SECRET_UID,
            SECRET_PWD, SECRET_NAME, SECRET_UID[:4], 'UBox_SYNT', 'UBox_ABCD',
        ):
            self.assertNotIn(forbidden, text)

    def test_preflight_without_live_makes_no_network_calls(self):
        for argv, expected_mode in (
            (['--secrets-file', str(self.secrets), '--model-num', '2420'], 'p4p_readonly'),
            (['--secrets-file', str(self.secrets), '--watch-activity', '30'], 'watch_activity'),
            (['--secrets-file', str(self.secrets), '--check-push-notifications'], 'push_notifications'),
        ):
            out, err = io.StringIO(), io.StringIO()
            with patch('httpx.AsyncClient', side_effect=AssertionError('network forbidden in preflight')):
                code = ubox_probe.main(argv, out=out, err=err)
            self.assertEqual(code, 0)
            self.assertEqual(err.getvalue(), '')
            parsed = json.loads(out.getvalue())
            self.assertEqual(parsed['preflight'], 'ok')
            self.assertFalse(parsed['network'])
            self.assertEqual(parsed['mode'], expected_mode)
            self.assert_no_secrets(out.getvalue())

    def test_ubox_directory_endpoints_parses_slot_flags_and_ports_fail_closed(self):
        uid_b = wire.field(SECRET_UID, 20)
        with patch.object(IPv4Address, 'is_global', True):
            pkt = _directory_packet([
                ('198.51.100.1', 20001, 0x01),
                ('198.51.100.2', 20005, 0x03),  # bit 0 set (IPv4) + bit 1 (IPv6)
                ('198.51.100.3', 20001, 0x02),  # bit 0 NOT set -> skipped
                ('198.51.100.4', 20009, 0x01),
            ], uid_b)
            self.assertEqual(
                ubox_probe.ubox_directory_endpoints(pkt, uid_b),
                (('198.51.100.1', 20001), ('198.51.100.2', 20005), ('198.51.100.4', 20009)),
            )
            # Port 0 on enabled IPv4 slot -> reject whole packet.
            bad_port = _directory_packet([('198.51.100.1', 0, 0x01)], uid_b)
            self.assertEqual(ubox_probe.ubox_directory_endpoints(bad_port, uid_b), ())
        # Private IP even in disabled slot -> fail closed.
        bad_ip = _directory_packet([('10.0.0.1', 20001, 0x00)], uid_b)
        self.assertEqual(ubox_probe.ubox_directory_endpoints(bad_ip, uid_b), ())

    def test_wake_state_machine_transitions_0_to_1_to_2_and_handles_late_duplicate(self):
        relay1 = ('198.51.100.1', 20001)
        relay2 = ('198.51.100.2', 20002)
        untrusted = ('198.51.100.99', 20001)

        def script(peer, call_idx, uid_b):
            if peer == relay1:
                if call_idx == 1:
                    return [
                        # Forged ready packet from unauthorized sender MUST be ignored.
                        (_wake_reply_packet(uid_b, count=1, status=2), untrusted),
                        # Zero-count reply MUST NOT trigger binding even with status=2.
                        (_wake_reply_packet(uid_b, count=0, status=2), relay1),
                        (_wake_reply_packet(uid_b, count=1, status=0), relay1),
                    ]
                return [(_wake_reply_packet(uid_b, count=1, status=1), relay1)]
            if peer == relay2:
                if call_idx < 3:
                    return [(_wake_reply_packet(uid_b, count=1, status=call_idx - 1), relay2)]
                # Round 3: relay2 becomes ready (status=2) first!
                return [(_wake_reply_packet(uid_b, count=1, status=2), relay2)]
            return []

        clock = _Clock(500.0)
        sock = _FakePeerSocket(clock, wake_script=script, delayed_wake_on_bind=True)
        with patch.object(IPv4Address, 'is_global', True):
            with ubox_probe.UBoxReadOnlySession(
                SECRET_UID, SECRET_PWD,
                relay=relay1, alternatives=(relay2,),
                cloud_model_num='2420',
                clock=clock, socket_factory=lambda: sock,
            ) as sess:
                info = sess.open()

        self.assertEqual(sock.connected_peer, relay2)
        self.assertEqual(sess.evidence['relay_rank'], 2)
        self.assertEqual(sess.evidence['wake_rounds'], 3)
        self.assertEqual(sess.evidence['ignored_wake_senders'], 1)
        self.assertEqual(sess.evidence['wake_status_counts']['zero_count:2'], 1)
        self.assertGreaterEqual(sess.evidence['wake_status_counts']['0'], 2)
        self.assertGreaterEqual(sess.evidence['wake_status_counts']['1'], 2)
        self.assertEqual(sess.evidence['wake_status_counts']['2'], 1)
        self.assertEqual(sess.evidence['bind_reply_cmds'].get('0x00421202'), 1)
        self.assertTrue(sess.evidence['access_reply_seen'])
        self.assertTrue(sess.evidence['alive_seen'])
        self.assertEqual(sock.seen_session_seconds, [500])
        self.assertEqual(sock.seen_device_users, ['admin'])
        self.assertEqual(info['device_mode'], 'WT08-EU4G')
        self.assertEqual(info['local_version_suffix'], '0.19.29')
        self.assertEqual(info['local_version_full'], '2420.0.19.29')
        self.assertTrue(info['marker_0x7e'])
        self.assertEqual(sess.access_reply['raw_device_type'], 13)
        self.assertEqual(sess.access_reply['model_num_u16'], 2420)
        self.assertEqual(sess.access_reply['full_fw_ver_decoded'], '2420.0.19.29')
        self.assert_no_secrets(json.dumps({'info': info, 'access': sess.access_reply, 'ev': sess.evidence}))

    def test_wake_never_reaches_status_2_fails_in_wake_phase_without_sending_access_request(self):
        relay1 = ('198.51.100.1', 20001)
        relay2 = ('198.51.100.2', 20001)

        def script(peer, call_idx, uid_b):
            return [(_wake_reply_packet(uid_b, count=1, status=1 if call_idx > 1 else 0), peer)]

        clock = _Clock(100.0)
        sock = _FakePeerSocket(clock, wake_script=script)
        with patch.object(IPv4Address, 'is_global', True):
            with ubox_probe.UBoxReadOnlySession(
                SECRET_UID, SECRET_PWD,
                relay=relay1, alternatives=(relay2,),
                wake_rounds=3,
                clock=clock, socket_factory=lambda: sock,
            ) as sess:
                with self.assertRaises(CameraError) as ctx:
                    sess.open()
        self.assertEqual(ctx.exception.stage, Stage.OPEN)
        self.assertEqual(ctx.exception.reason, Reason.TIMEOUT)
        self.assertEqual(sess.evidence['phase'], 'wake')
        self.assertEqual(sess.evidence['wake_rounds'], 3)
        self.assertEqual(sess.evidence['wakes'], 6)
        self.assertEqual(sess.evidence['requests'], 0)
        self.assertIsNone(sock.connected_peer)
        self.assertIsNone(sess.evidence['relay_rank'])
        self.assertEqual(sess.evidence['close'], 'not_bound')
        self.assertTrue(sess.evidence['local_closed'])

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

    def test_check_push_notifications_runs_two_passes_and_redacts(self):
        push_calls = 0

        def handler(request):
            nonlocal push_calls
            if request.url.path == '/api/pub/account/login/v3':
                return httpx.Response(200, json={
                    'code': 0,
                    'data': {
                        'Token': SECRET_TOKEN,
                        'uuid': 'ubox-push-uuid',
                        'svcloc': {'api_dn': 'https://portal-uni-acc.ubiam.com'},
                    },
                })
            if request.url.path == '/api/user/qry/device/list/v2':
                return httpx.Response(200, json={
                    'code': 0,
                    'data': {
                        'infos': [{
                            'device_uid': SECRET_UID,
                            'device_name': SECRET_NAME,
                            'model_num': '2420',
                        }],
                    },
                })
            if request.url.path == '/api/user/qry/push/get_notifications':
                push_calls += 1
                items = [{
                    'title': SECRET_NAME,
                    'device_event': {
                        'device_uid': SECRET_UID,
                        'event_type': 1,
                        'event_utc_sec': 1700000123,
                        'pic_url': 'https://private.example/secret.jpg',
                    },
                }] if push_calls == 1 else []
                return httpx.Response(200, json={
                    'code': 0,
                    'data': {'items': items},
                })
            raise AssertionError(f'Unexpected URL: {request.url}')

        out = io.StringIO()
        code = asyncio.run(ubox_probe.check_push_notifications(
            SECRET_ACCOUNT, SECRET_PASSWORD,
            zone=ZoneInfo('Europe/Berlin'),
            transport=httpx.MockTransport(handler),
            out=out,
        ))
        self.assertEqual(code, 0)
        raw = out.getvalue()
        self.assert_no_secrets(raw)
        self.assertNotIn('private.example', raw)
        parsed = json.loads(raw)
        self.assertEqual(len(parsed['passes']), 2)
        self.assertEqual(parsed['passes'][0]['item_count'], 1)
        self.assertEqual(parsed['passes'][0]['items'][0]['cam_index'], 0)
        self.assertEqual(parsed['passes'][0]['items'][0]['model_num'], '2420')
        self.assertEqual(parsed['passes'][0]['items'][0]['event_type'], 1)
        self.assertEqual(parsed['passes'][1]['item_count'], 0)

    def test_p4p_readonly_session_device_info_list_download_reference_and_reconnect(self):
        rec_epoch = 1797940800  # 2026-12-22 12:00:00 UTC -> 13:00:00 CET
        rec = Recording(rec_epoch, 10, 4, 4, 1)
        peers = []

        def make_session(uid, password, *, relay, alternatives=(), client_flag=0,
                         device_user='admin', cloud_model_num=None, wake_rounds=30,
                         secrets_to_scrub=()):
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
                client_flag=client_flag, device_user=device_user,
                cloud_model_num=cloud_model_num, wake_rounds=wake_rounds,
                clock=clock, socket_factory=lambda: peer,
                secrets_to_scrub=secrets_to_scrub,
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
                        'device_user': 'admin',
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

        decoder = json.JSONDecoder()
        raw = out.getvalue()
        self.assert_no_secrets(raw)
        first, pos = decoder.raw_decode(raw.lstrip())
        second, _ = decoder.raw_decode(raw.lstrip()[pos:].lstrip())

        self.assertEqual(first['attempt'], 1)
        self.assertEqual(first['device_info']['manufacturer'], 'WOLFANG')
        self.assertEqual(first['device_info']['local_version_full'], '2420.0.19.29')
        self.assertEqual(first['device_info']['sd_total_mib'], 30528)
        self.assertEqual(first['device_info']['sd_free_mib'], 29000)
        self.assertIn('2420.0.19.29', first['device_info']['firmware_versions'])
        self.assertEqual(first['access_reply']['capture_mode'], 'video')
        self.assertEqual(first['access_reply']['byte_413'], 0)
        self.assertEqual(first['access_reply']['raw_device_type'], 13)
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

    def test_save_verified_private_refuses_overwrite(self):
        existing = self.root / 'existing.jpg'
        existing.write_bytes(b'old')
        with self.assertRaises(ValueError):
            ubox_probe.save_verified_private(b'new', existing)
        self.assertEqual(existing.read_bytes(), b'old')

    def test_ucon_credentials_cannot_satisfy_ubox_probe(self):
        ucon_only = self.root / 'ucon_only.env'
        ucon_only.write_text('UCON_ACCOUNT=ucon@example.invalid\nUCON_PASSWORD=uconpass\n', encoding='utf-8')
        ucon_only.chmod(0o600)
        out, err = io.StringIO(), io.StringIO()
        code = ubox_probe.main(['--secrets-file', str(ucon_only), '--model-num', '2420'], out=out, err=err)
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('UBOX_ACCOUNT and UBOX_PASSWORD are required', err.getvalue())

    def test_wake_rounds_bounds_enforced(self):
        parser = ubox_probe.build_parser()
        for bad in ('0', '41'):
            args = parser.parse_args(['--secrets-file', str(self.secrets), '--model-num', '2420', '--wake-rounds', bad])
            with self.assertRaises(SystemExit) as ctx:
                ubox_probe._validate_args(parser, args)
            self.assertEqual(ctx.exception.code, 2)
        ok_args = parser.parse_args(['--secrets-file', str(self.secrets), '--model-num', '2420', '--wake-rounds', '30'])
        self.assertEqual(ubox_probe._validate_args(parser, ok_args).key, 'Europe/Berlin')


if __name__ == '__main__':
    unittest.main()
