"""Offline tests for the temporary read-only DL04 capture-mode probe (Issue #34)."""
import json
import stat
import struct
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import httpx

from tools import dl04_mode_probe as probe
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_relay as relay
from ucon_trailcam_smtp.camera import dl04_sd

from .test_dl04_relay import ADDRESS, CONV, PASSWORD, UID, Clock, MemoryRelay, frame

PRIVATE = {
    'UCON_ACCOUNT': 'probe@example.invalid',
    'UCON_PASSWORD': 'private-login',
    'DL04_UID': UID,
    'DL04_RELAY_IPV4': ADDRESS,
}


class ModeRelay(MemoryRelay):
    """In-memory relay serving custom 0x00421206 access reply and companion RDT frames."""

    def __init__(self, clock, *, access_body: bytes, settings_body: bytes, companion_reply: bytes | None = None):
        super().__init__(clock)
        self.access_body = access_body
        self.after = [struct.pack('<4I', 4, 0, len(settings_body), 961) + settings_body]
        if companion_reply is not None:
            self.after.append(struct.pack('<4I', 4, 0, len(companion_reply), 8475) + companion_reply)

    def send(self, packet):
        plain = wire.decode(packet)
        kind = wire.command(plain)
        if kind == 0x00241205:
            self.sent.append(plain)
            conv = plain[88:92]
            self.queue.append(wire.encode(0x00421206, self.access_body))
            self.queue.append(wire.encode(0x00421406, bytes(8) + b'late' + bytes(8)))
            body = bytes(4) + b'peer' + conv + bytes(8)
            self.queue.append(wire.encode(0x00421406, body, tag=b'TG', route=b'RT'))
            return len(packet)
        if kind == 0x00241409:
            self.sent.append(plain)
            self.server.receive(plain[16:])
            while request := self.server.get_received():
                self.controls.append(request)
            if self.controls and self.after:
                pending, self.after = self.after, []
                self.respond(pending)
            return len(packet)
        return super().send(packet)


class ModeProbeTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.secrets = self.root / 'private.env'
        self._write_secrets(PRIVATE)
        self.enterContext(patch.object(IPv4Address, 'is_global', True))

    def _write_secrets(self, values):
        self.secrets.write_text(''.join(f'{k}={v}\n' for k, v in values.items()), encoding='utf-8')
        self.secrets.chmod(0o600)

    def _invoke(self, expected, *args):
        out, err = StringIO(), StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = probe.main(list(args))
        self.assertEqual(err.getvalue(), '')
        text = out.getvalue()
        self.assertEqual(code, expected, text)
        for secret in (*PRIVATE.values(), PASSWORD, 'hidden-token', 'MySecretCam', '10.9.8.7', str(self.secrets)):
            self.assertNotIn(secret, text)
        return json.loads(text)

    def test_preflight_validates_private_paths_and_performs_no_network_io(self):
        out_path = self.root / 'snap_a.json'
        with patch.object(relay, 'socket') as udp:
            result = self._invoke(0, 'capture', '--secrets-file', str(self.secrets),
                                  '--output', str(out_path), '--label', 'photo')
        self.assertEqual(result, {'preflight': 'ok', 'network': False, 'label': 'photo'})
        self.assertFalse(out_path.exists())
        udp.assert_not_called()

        # Refuse output inside repository checkout.
        inside = probe._ROOT / 'accidental_snap.json'
        res = self._invoke(1, 'capture', '--secrets-file', str(self.secrets), '--output', str(inside))
        self.assertEqual(res['error'], 'output_inside_checkout')

        # Refuse existing output path.
        out_path.write_text('{}', encoding='utf-8')
        res = self._invoke(1, 'capture', '--secrets-file', str(self.secrets), '--output', str(out_path))
        self.assertEqual(res['error'], 'output_exists')

    def test_three_way_capture_and_sanitized_offline_diff(self):
        clock = Clock()

        def make_access(mode_val: int, nonce: int) -> bytes:
            buf = bytearray(452)
            buf[0:12] = b'fixture-dl04'  # Static sensitive-like bytes (must stay out of diff)
            buf[20] = nonce              # Per-session varying byte (must only increment unstable count)
            buf[333] = mode_val          # Stable capture-mode candidate
            return bytes(buf)

        settings_identical = bytes(368)
        companion_a = bytes([1, 0, 0, 9])
        companion_b = bytes([1, 0, 1, 9])

        peers = [
            ModeRelay(clock, access_body=make_access(1, 0x11), settings_body=settings_identical, companion_reply=companion_a),
            ModeRelay(clock, access_body=make_access(0, 0x22), settings_body=settings_identical, companion_reply=companion_b),
            ModeRelay(clock, access_body=make_access(1, 0x33), settings_body=settings_identical, companion_reply=companion_a),
        ]
        cloud_rows = [
            {'device_uid': UID, 'device_pwd': PASSWORD, 'device_name': 'MySecretCam', 'ip_addr': '10.9.8.7',
             'user_id': 99999, 'device_type': 29, 'dynamic_info': {'device_uid': UID, 'battery': 100, 'signal': 4, 'online_state': '2', 'latest_active_utc': 1700000001}},
            {'device_uid': UID, 'device_pwd': PASSWORD, 'device_name': 'MySecretCam', 'ip_addr': '10.9.8.7',
             'user_id': 99999, 'device_type': 29, 'dynamic_info': {'device_uid': UID, 'battery': 100, 'signal': 3, 'online_state': '2', 'latest_active_utc': 1700000101}},
            {'device_uid': UID, 'device_pwd': PASSWORD, 'device_name': 'MySecretCam', 'ip_addr': '10.9.8.7',
             'user_id': 99999, 'device_type': 29, 'dynamic_info': {'device_uid': UID, 'battery': 100, 'signal': 4, 'online_state': '2', 'latest_active_utc': 1700000201}},
        ]
        run_idx = {'i': 0}

        def respond(request):
            data = {'Token': 'hidden-token'} if request.url.path.endswith('login') else {'infos': [cloud_rows[run_idx['i']]]}
            return httpx.Response(200, json={'code': 0, 'data': data})

        real_account_cls = probe._ObservingUconAccount

        def account_factory(values):
            return real_account_cls(
                values, transport_factory=lambda: httpx.MockTransport(respond))

        snaps = [self.root / f'snap_{tag}.json' for tag in ('a', 'b', 'c')]
        labels = ('photo', 'video', 'photo_restored')

        with (patch.object(relay, 'socket', side_effect=peers),
              patch.object(relay, 'monotonic', clock),
              patch.object(relay.secrets, 'token_bytes', side_effect=[CONV, b'2222', b'3333']),
              patch.object(probe, '_ObservingUconAccount', side_effect=account_factory)):
            for idx, (snap, label) in enumerate(zip(snaps, labels)):
                run_idx['i'] = idx
                summary = self._invoke(
                    0, 'capture', '--secrets-file', str(self.secrets),
                    '--output', str(snap), '--label', label, '--live', '--settle-seconds', '0.1',
                )
                self.assertEqual(summary['label'], label)
                self.assertEqual(stat.S_IMODE(snap.stat().st_mode), 0o600)
                # Confirm strictly read-only: only 960 + 8474 were sent, never IOCTRL 74.
                sent_controls = b''.join(peers[idx].controls)
                self.assertIn(dl04_sd.SETTINGS, sent_controls)
                self.assertIn(dl04_sd.COMPANION, sent_controls)
                for raw_ctrl in peers[idx].controls:
                    pos = 0
                    while pos + 16 <= len(raw_ctrl):
                        _, _, sz, code = struct.unpack_from('<4I', raw_ctrl, pos)
                        self.assertNotEqual(code, 74)
                        pos += 16 + sz

        # Run strictly offline 3-way diff.
        diff = self._invoke(0, 'diff', *(str(s) for s in snaps))
        self.assertEqual(diff['labels'], ['photo', 'video', 'photo_restored'])
        candidates = diff['stable_mode_candidates']
        self.assertIn({
            'source': 'udp:0x00421206:body=452',
            'code': '0x00421206',
            'size': 452,
            'offset': 333,
            'packet_offset': 349,
            'val_A': 1,
            'val_B': 0,
            'val_C': 1,
        }, candidates)
        self.assertIn({
            'source': 'rdt:kind=4:ch=0:code=8475:size=4',
            'code': 8475,
            'size': 4,
            'offset': 2,
            'val_A': 0,
            'val_B': 1,
            'val_C': 0,
        }, candidates)
        # Varying nonce byte in 0x00421206 is only counted, never dumped as candidate.
        self.assertEqual(diff['unstable_byte_counts'].get('udp:0x00421206:body=452'), 1)
        # Byte 333 check explicitly includes both 0x00421206 body and 961 body.
        by_src = {(r['source'], r['offset_basis']): r for r in diff['byte_333_check']}
        self.assertTrue(by_src[('udp:0x00421206:body=452', 'body')]['stable_mode_match'])
        self.assertFalse(by_src[('rdt:kind=4:ch=0:code=961:size=368', 'body')]['stable_mode_match'])
        # Cloud diff reports signal (4, 3, 4) as stable candidate and latest_active_utc as unstable name only.
        self.assertEqual(diff['cloud_stable_candidates'], [{'field': 'dynamic_info.signal', 'val_A': 4, 'val_B': 3, 'val_C': 4}])
        self.assertEqual(diff['cloud_unstable_fields'], ['dynamic_info.latest_active_utc'])

        # Diff must refuse non-private snapshot files.
        snaps[0].chmod(0o644)
        err_report = self._invoke(1, 'diff', *(str(s) for s in snaps))
        self.assertEqual(err_report['error'], 'snapshot_permissions')

    def test_config_and_single_camera_selection(self):
        bare_env = self.root / 'bare.env'
        bare_env.write_text('UCON_ACCOUNT=probe@example.invalid\nUCON_PASSWORD=private-login\n', encoding='utf-8')
        bare_env.chmod(0o600)
        out_path = self.root / 'snap_cfg.json'
        # Missing UID selection without --config or --single-camera fails closed.
        res = self._invoke(1, 'capture', '--secrets-file', str(bare_env), '--output', str(out_path))
        self.assertEqual(res['error'], 'missing_uid_selection')

        # Works with --config TOML.
        cfg = self.root / 'config.toml'
        cfg.write_text(f'[[cameras]]\nname = "DL04"\nuid = "{UID}"\nenabled = true\n', encoding='utf-8')
        res = self._invoke(0, 'capture', '--secrets-file', str(bare_env),
                           '--config', str(cfg), '--output', str(out_path))
        self.assertEqual(res['preflight'], 'ok')

        # Works with --single-camera preflight.
        res = self._invoke(0, 'capture', '--secrets-file', str(bare_env),
                           '--single-camera', '--output', str(out_path))
        self.assertEqual(res['preflight'], 'ok')


if __name__ == '__main__':
    unittest.main()
