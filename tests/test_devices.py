"""Offline tests for `ucon-trailcam-smtp devices`: discovery, redaction and TOML."""
import io
import json
import os
import re
import sqlite3
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx

from ucon_trailcam_smtp import devices as devices_mod
from ucon_trailcam_smtp import trailcam_service
from ucon_trailcam_smtp.camera import ucon_protocol as protocol
from ucon_trailcam_smtp.camera_smtp import load_profiles


SECRET_ACCOUNT = 'private-account@example.invalid'
SECRET_PASSWORD = 'PrivateUconPassword!987'
SECRET_UBOX_ACCOUNT = 'private-ubox@example.invalid'
SECRET_UBOX_PASSWORD = 'PrivateUboxPassword!654'
SECRET_TOKEN = 'SECRET-AUTH-TOKEN-XYZ999'
SECRET_TOKEN_SECRET = 'SECRET-TOKEN-SECRET-ABC321'
SECRET_UUID = 'secret-session-uuid-1234'
SECRET_DEVICE_PWD = 'SECRET-RELAY-PWD-555'
SECRET_HEADER_VALUE = 'SECRET-HEADER-VALUE-777'
SECRET_EXTRA = 'TOP-SECRET-EXTRA-FIELD-42'


def mock_ucon_transport(replies, seen=None):
    """Build an offline httpx.MockTransport returning scripted Ucon/UBox JSON replies."""
    queue = list(replies)

    def handler(request):
        if seen is not None:
            seen.append(request)
        if not queue:
            raise AssertionError(f'Unexpected extra HTTP request: {request.url.path}')
        reply = queue.pop(0)
        if isinstance(reply, Exception):
            raise reply
        status, body, headers = reply
        if isinstance(body, bytes):
            return httpx.Response(status, content=body, headers=headers)
        return httpx.Response(status, json=body, headers=headers)

    return httpx.MockTransport(handler)


def login_ok():
    return (
        200,
        {
            'code': 0,
            'data': {
                'Token': SECRET_TOKEN,
                'token': SECRET_TOKEN,
                'uuid': SECRET_UUID,
                'extra_login_secret': SECRET_EXTRA,
            },
        },
        {'X-Secret-Echo': SECRET_HEADER_VALUE},
    )


def ubox_login_ok(api_dn='https://portal-uni-acc.ubiam.com'):
    data = {
        'Token': SECRET_TOKEN,
        'Token_secret': SECRET_TOKEN_SECRET,
        'uuid': SECRET_UUID,
        'login_node': 'us',
        'extra_login_secret': SECRET_EXTRA,
    }
    if api_dn is not None:
        data['svcloc'] = {'api_dn': api_dn}
    return (
        200,
        {'code': 0, 'data': data},
        {'X-Secret-Echo': SECRET_HEADER_VALUE},
    )


def devices_ok(infos):
    return (
        200,
        {
            'code': 0,
            'data': {
                'infos': infos,
                'extra_list_secret': SECRET_EXTRA,
            },
        },
        {'X-Secret-Echo': SECRET_HEADER_VALUE},
    )


class DevicesCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.default_env = self.root / 'missing-default.env'
        isolated = patch(
            'ucon_trailcam_smtp.local_credentials._default_secret_path',
            return_value=self.default_env,
        )
        isolated.start()
        self.addCleanup(isolated.stop)

    def write_secrets(self, name='.env', content=None, mode=0o600):
        path = self.root / name
        if content is None:
            content = f'UCON_ACCOUNT={SECRET_ACCOUNT}\nUCON_PASSWORD={SECRET_PASSWORD}\n'
        path.write_text(content, encoding='utf-8')
        path.chmod(mode)
        return path

    def write_ubox_secrets(self, name='ubox.env', mode=0o600):
        return self.write_secrets(
            name=name,
            content=f'UBOX_ACCOUNT={SECRET_UBOX_ACCOUNT}\nUBOX_PASSWORD={SECRET_UBOX_PASSWORD}\n',
            mode=mode,
        )

    def run_cli(self, argv, *, transport=None, env=None, now=1797960000, interactive=False):
        args = devices_mod.build_parser().parse_args(argv)
        out, err = io.StringIO(), io.StringIO()

        async def discover(account, password):
            return await devices_mod.fetch_devices(
                account, password, provider=args.provider, transport=transport,
            )

        env_map = {} if env is None else env
        with patch.dict(os.environ, env_map, clear=True):
            code = devices_mod.asyncio.run(
                devices_mod.run(
                    args,
                    out=out,
                    err=err,
                    now=now,
                    discover=discover if transport is not None else None,
                    interactive=interactive,
                )
            )
        return code, out.getvalue(), err.getvalue()

    def assert_no_secrets(self, *streams):
        combined = '\n'.join(streams)
        for forbidden in (
            SECRET_ACCOUNT,
            SECRET_PASSWORD,
            SECRET_UBOX_ACCOUNT,
            SECRET_UBOX_PASSWORD,
            SECRET_TOKEN,
            SECRET_TOKEN_SECRET,
            SECRET_UUID,
            SECRET_DEVICE_PWD,
            SECRET_HEADER_VALUE,
            SECRET_EXTRA,
        ):
            self.assertNotIn(forbidden, combined)

    def test_standard_output_single_and_multiple_cameras_and_tz(self):
        # 1797951000 = 2026-12-22 14:50:00 UTC -> 15:50:00 CET (Europe/Berlin)
        # 1784118005 = 2026-07-15 12:20:05 UTC -> 14:20:05 CEST (Europe/Berlin)
        seen = []
        infos = [
            {
                'device_uid': 'SYNTHETICUID0001',
                'device_name': 'Kirrung Nord',
                'device_pwd': SECRET_DEVICE_PWD,
                'secret_extra': SECRET_EXTRA,
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUID0001',
                    'online_state': '2',
                    'battery': 95,
                    'signal': 3,
                    'is_battery_charging': True,
                    'is_low_power': False,
                    'latest_active_utc': 1797951000,
                    'extra_nested': SECRET_EXTRA,
                },
            },
            {
                'device_uid': 'SYNTHETICUID0002',
                'device_name': '   ',
                'device_pwd': SECRET_DEVICE_PWD,
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUID0002',
                    'online_state': '0',
                    'battery': 15,
                    'signal': 0,
                    'is_battery_charging': False,
                    'is_low_power': True,
                    'latest_active_utc': 1784118005,
                },
            },
        ]
        secrets = self.write_secrets()
        transport = mock_ucon_transport([login_ok(), devices_ok(infos)], seen=seen)
        code, stdout, stderr = self.run_cli(
            ['--secrets-file', str(secrets)],
            transport=transport,
            now=1797960000,
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')
        self.assert_no_secrets(stdout, stderr)
        # Exactly 2 cloud REST requests: login and device discovery; no relay or events.
        self.assertEqual([req.url.path for req in seen], [protocol.LOGIN, protocol.DEVICES])
        self.assertIn('Ucon account cameras (2 found; tz=Europe/Berlin):', stdout)
        self.assertIn('NAME', stdout)
        self.assertIn('UID', stdout)
        self.assertIn('ONLINE', stdout)
        self.assertIn('BATTERY', stdout)
        self.assertIn('SIGNAL', stdout)
        self.assertIn('LAST_ACTIVE', stdout)
        self.assertIn('Kirrung Nord', stdout)
        self.assertIn('SYNTHETICUID0001', stdout)
        self.assertIn('95% (charging)', stdout)
        self.assertIn('2026-12-22 15:50:00 CET', stdout)
        self.assertIn('(unnamed)', stdout)
        self.assertIn('SYNTHETICUID0002', stdout)
        self.assertIn('15% (low_power)', stdout)
        self.assertIn('2026-07-15 14:20:05 CEST', stdout)
        self.assertIn('strictly one active client', stdout)
        self.assertIn('Keep this output private', stdout)

        # Explicit --tz UTC changes display formatting.
        transport_utc = mock_ucon_transport([login_ok(), devices_ok(infos[:1])])
        code_utc, out_utc, err_utc = self.run_cli(
            ['--secrets-file', str(secrets), '--tz', 'UTC'],
            transport=transport_utc,
            now=1797960000,
        )
        self.assertEqual(code_utc, 0)
        self.assertEqual(err_utc, '')
        self.assertIn('tz=UTC', out_utc)
        self.assertIn('2026-12-22 14:50:00 UTC', out_utc)

    def test_empty_device_list_standard_and_toml(self):
        secrets = self.write_secrets()
        code, stdout, stderr = self.run_cli(
            ['--secrets-file', str(secrets)],
            transport=mock_ucon_transport([login_ok(), devices_ok([])]),
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')
        self.assertIn('0 found', stdout)
        self.assertIn('No cameras found', stdout)
        self.assertIn('strictly one active client', stdout)

        code_t, out_t, err_t = self.run_cli(
            ['--secrets-file', str(secrets), '--toml'],
            transport=mock_ucon_transport([login_ok(), devices_ok([])]),
        )
        self.assertEqual(code_t, 0)
        self.assertEqual(out_t, '')
        self.assertIn('No cameras found', err_t)
        self.assertIn('strictly one active client', err_t)
        self.assertIn('Keep this output private', err_t)

    def test_invalid_or_mismatched_dynamic_info_and_control_char_sanitization(self):
        secrets = self.write_secrets()
        infos = [
            {
                'device_uid': 'SYNTHETICUID0010',
                'device_name': '\x1b[31mWald\x1b[0m\r\n\tNord\x00\x1b]0;title\x07\u202e',
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUID0010',
                    'online_state': 'private',
                    'battery': True,
                    'signal': -1,
                    'is_battery_charging': 'yes',
                    'is_low_power': 1,
                    'latest_active_utc': 1797969999,  # > now
                },
            },
            {
                'device_uid': 'SYNTHETICUID0011',
                'device_name': None,
                'dynamic_info': {
                    # Mismatched device_uid must be ignored via camera_telemetry.device_info.
                    'device_uid': 'OTHERUID',
                    'online_state': '1',
                    'battery': 88,
                    'signal': 4,
                    'is_battery_charging': True,
                    'is_low_power': True,
                    'latest_active_utc': 1797951000,
                },
            },
            {
                'device_uid': 'SYNTHETICUID0012',
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUID0012',
                    'online_state': '1234',  # > 3 digits
                    'battery': 101,
                    'signal': 256,
                    'is_battery_charging': True,
                    'is_low_power': True,
                    'latest_active_utc': 0,
                },
            },
        ]
        code, stdout, stderr = self.run_cli(
            ['--secrets-file', str(secrets)],
            transport=mock_ucon_transport([login_ok(), devices_ok(infos)]),
            now=1797960000,
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')
        self.assertNotIn('\x1b', stdout)
        self.assertNotIn('\x00', stdout)
        self.assertNotIn('\u202e', stdout)
        self.assertIn('Wald Nord', stdout)
        # First row: all invalid dynamic_info fields become '-'.
        row0 = next(line for line in stdout.splitlines() if 'SYNTHETICUID0010' in line)
        self.assertEqual(row0.split()[-4:], ['-', '-', '-', '-'])
        # Second row: mismatched dynamic_info ignored -> all '-' and '(unnamed)'.
        row1 = next(line for line in stdout.splitlines() if 'SYNTHETICUID0011' in line)
        self.assertIn('(unnamed)', row1)
        self.assertEqual(row1.split()[-4:], ['-', '-', '-', '-'])
        # Third row: invalid battery/signal/online/time, valid charging+low_power flags.
        row2 = next(line for line in stdout.splitlines() if 'SYNTHETICUID0012' in line)
        self.assertIn('- (charging, low_power)', row2)

    def test_toml_output_parses_with_tomllib_and_load_profiles_edge_cases(self):
        secrets = self.write_secrets()
        long_name = 'A' * 70
        infos = [
            {'device_uid': 'UID-01', 'device_name': 'Südhang / Fütterung Östlich (Straße)'},
            {'device_uid': 'UID-02', 'device_name': ''},
            {'device_uid': 'UID-03', 'device_name': 'camera-2'},  # collides with unnamed camera-2
            {'device_uid': 'UID-04', 'device_name': '🦌🌲📷'},  # non-ASCII symbols only -> camera-4
            {'device_uid': 'UID-05', 'device_name': long_name},
            {'device_uid': 'UID-06', 'device_name': long_name},  # duplicate >64 chars
            {'device_uid': 'UID-07', 'device_name': 'Café Nord'},
            {'device_uid': 'UID-08', 'device_name': 'Cafe Nord'},  # duplicate after folding
            {'device_uid': 'UID-09', 'device_name': 'Evil\n[[cameras]]\nname = "injected"'},
            {'device_uid': 'UID"\\10', 'device_name': 'Quoted UID', 'device_pwd': SECRET_DEVICE_PWD},
        ]
        code, stdout, stderr = self.run_cli(
            ['--secrets-file', str(secrets), '--toml'],
            transport=mock_ucon_transport([login_ok(), devices_ok(infos)]),
        )
        self.assertEqual(code, 0)
        self.assert_no_secrets(stdout, stderr)
        # Notices must be on stderr, never stdout.
        self.assertIn('strictly one active client', stderr)
        self.assertIn('Keep this output private', stderr)
        self.assertIn('enabled = true', stderr)
        self.assertNotIn('Reminder:', stdout)
        self.assertNotIn('Keep this output private', stdout)

        parsed = tomllib.loads(stdout)
        cameras = parsed['cameras']
        self.assertEqual(len(cameras), len(infos))
        aliases = [cam['name'] for cam in cameras]
        self.assertEqual(len(aliases), len(set(aliases)))
        for alias in aliases:
            self.assertRegex(alias, r'^[A-Za-z0-9_-]{1,64}$')
        self.assertEqual(aliases[0], 'suedhang-fuetterung-oestlich-strasse')
        self.assertEqual(aliases[1], 'camera-2')
        self.assertEqual(aliases[2], 'camera-2-2')
        self.assertEqual(aliases[3], 'camera-4')
        self.assertEqual(len(aliases[4]), 64)
        self.assertEqual(len(aliases[5]), 64)
        self.assertTrue(aliases[5].endswith('-2'))
        self.assertEqual(aliases[6], 'cafe-nord')
        self.assertEqual(aliases[7], 'cafe-nord-2')
        self.assertEqual([cam['uid'] for cam in cameras], [item['device_uid'] for item in infos])
        for cam in cameras:
            self.assertIs(cam['enabled'], False)
            self.assertEqual(cam['download'], {'reader': 'native', 'camera_timezone': 'Europe/Berlin'})
            self.assertEqual(cam['image_footer'], {'enabled': False})
            self.assertEqual(len(cam['smtp_routes']), 1)
            route = cam['smtp_routes'][0]
            self.assertEqual(route['name'], 'archiv')
            self.assertIs(route['enabled'], True)
            self.assertEqual(route['host'], 'smtp.example.invalid')
            self.assertEqual(route['port'], 587)
            self.assertEqual(route['security'], 'starttls')
            self.assertEqual(route['mode'], 'single')
            self.assertEqual(route['limit'], 1)
            self.assertEqual(route['password_env'], 'SMTP_PASSWORD')
        self.assertIn('# [[cameras.smtp_routes]]', stdout)
        self.assertIn('# name = "revierwelt"', stdout)

        # Must load cleanly through camera_smtp.load_profiles both disabled and enabled!
        cfg_path = self.root / 'generated.toml'
        cfg_path.write_text(stdout, encoding='utf-8')
        profiles = load_profiles(cfg_path)
        self.assertEqual(len(profiles), len(infos))
        self.assertTrue(all(not profile.enabled for profile in profiles))

        enabled_path = self.root / 'generated_enabled.toml'
        enabled_path.write_text(stdout.replace('enabled = false\n\n[cameras.download]',
                                               'enabled = true\n\n[cameras.download]'),
                                encoding='utf-8')
        enabled_profiles = load_profiles(enabled_path)
        self.assertTrue(all(profile.enabled for profile in enabled_profiles))

    def test_secrets_file_modes_env_and_installed_layout(self):
        # Mode 0400 works even when _default_secret_path() is None (installed .venv).
        secrets_ro = self.write_secrets('readonly.env', mode=0o400)
        with patch('ucon_trailcam_smtp.local_credentials._default_secret_path', return_value=None):
            code, stdout, stderr = self.run_cli(
                ['--secrets-file', str(secrets_ro)],
                transport=mock_ucon_transport([login_ok(), devices_ok([])]),
            )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')
        self.assertIn('0 found', stdout)

        # UCON_SECRETS_FILE env var works without --secrets-file.
        secrets_env = self.write_secrets('from_env.env', mode=0o600)
        code, stdout, stderr = self.run_cli(
            [],
            transport=mock_ucon_transport([login_ok(), devices_ok([])]),
            env={'UCON_SECRETS_FILE': str(secrets_env)},
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')

        # Process environment variables work when no file is set.
        code, stdout, stderr = self.run_cli(
            [],
            transport=mock_ucon_transport([login_ok(), devices_ok([])]),
            env={'UCON_ACCOUNT': SECRET_ACCOUNT, 'UCON_PASSWORD': SECRET_PASSWORD},
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')

    def test_invalid_secrets_files_fail_closed_without_prompt_or_network(self):
        # Missing explicit --secrets-file
        missing = self.root / 'does-not-exist.env'
        with patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', side_effect=AssertionError('unexpected prompt')):
            code, stdout, stderr = self.run_cli(
                ['--secrets-file', str(missing)],
                transport=mock_ucon_transport([]),
                interactive=True,
            )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertIn('does not exist', stderr)
        self.assertNotIn(str(missing), stderr)

        # Wrong file permissions (0644)
        bad_mode = self.write_secrets('bad_mode.env', mode=0o644)
        with patch('builtins.input', side_effect=AssertionError('unexpected prompt')):
            code, stdout, stderr = self.run_cli(
                ['--secrets-file', str(bad_mode)],
                transport=mock_ucon_transport([]),
                interactive=True,
            )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertIn('mode 400 or 600', stderr)
        self.assert_no_secrets(stdout, stderr)

        # Symlinked secrets file
        real_file = self.write_secrets('real.env', mode=0o600)
        link = self.root / 'link.env'
        link.symlink_to(real_file)
        code, stdout, stderr = self.run_cli(
            ['--secrets-file', str(link)],
            transport=mock_ucon_transport([]),
            interactive=True,
        )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertIn('Cannot safely open credential file', stderr)

        # Malformed entry containing secret must never leak secret
        bad_entry = self.write_secrets('bad_entry.env', content=f'export UCON_PASSWORD={SECRET_PASSWORD}\n')
        code, stdout, stderr = self.run_cli(
            ['--secrets-file', str(bad_entry)],
            transport=mock_ucon_transport([]),
            interactive=True,
        )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertIn('Invalid or duplicate credential file entry', stderr)
        self.assert_no_secrets(stdout, stderr)

    def test_missing_credentials_interactive_prompts_to_stderr_and_noninteractive_fails(self):
        # Non-interactive fails cleanly without prompting or network calls.
        with patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', side_effect=AssertionError('unexpected prompt')):
            code, stdout, stderr = self.run_cli([], transport=mock_ucon_transport([]), interactive=False)
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertIn('UCON_ACCOUNT and UCON_PASSWORD are required', stderr)

        # Interactive prompt writes prompts to stderr so --toml stdout stays pure TOML!
        infos = [{'device_uid': 'SYNTHETICUID0099', 'device_name': 'Prompted Cam'}]
        with patch('builtins.input', return_value=f'  {SECRET_ACCOUNT}  ') as mock_input, \
             patch('getpass.getpass', return_value=SECRET_PASSWORD) as mock_getpass:
            code, stdout, stderr = self.run_cli(
                ['--toml'],
                transport=mock_ucon_transport([login_ok(), devices_ok(infos)]),
                interactive=True,
            )
        self.assertEqual(code, 0)
        mock_input.assert_called_once_with('')
        self.assertEqual(mock_getpass.call_args.args, ('Ucon password: ',))
        self.assertIsNotNone(mock_getpass.call_args.kwargs['stream'])
        self.assertIn('Ucon account: ', stderr)
        self.assert_no_secrets(stdout, stderr)
        parsed = tomllib.loads(stdout)
        self.assertEqual(parsed['cameras'][0]['uid'], 'SYNTHETICUID0099')

        # Partial environment only prompts for password.
        with patch('builtins.input', side_effect=AssertionError('unexpected account prompt')), \
             patch('getpass.getpass', return_value=SECRET_PASSWORD) as mock_getpass:
            code, stdout, stderr = self.run_cli(
                [],
                transport=mock_ucon_transport([login_ok(), devices_ok([])]),
                env={'UCON_ACCOUNT': SECRET_ACCOUNT},
                interactive=True,
            )
        self.assertEqual(code, 0)
        mock_getpass.assert_called_once()

        # EOF during interactive prompt exits cleanly with code 1.
        with patch('builtins.input', side_effect=EOFError):
            code, stdout, stderr = self.run_cli([], transport=mock_ucon_transport([]), interactive=True)
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertIn('cancelled while reading credentials', stderr)

        # Empty password during interactive prompt exits with code 1.
        with patch('builtins.input', return_value=SECRET_ACCOUNT), \
             patch('getpass.getpass', return_value=''):
            code, stdout, stderr = self.run_cli([], transport=mock_ucon_transport([]), interactive=True)
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assert_no_secrets(stdout, stderr)

    def test_api_errors_and_redaction(self):
        secrets = self.write_secrets()
        cases = (
            ('http_401', [(401, {'msg': SECRET_EXTRA}, {'X-Secret': SECRET_HEADER_VALUE})], 'http_status=401'),
            ('http_500', [login_ok(), (500, {'msg': SECRET_EXTRA}, {'X-Secret': SECRET_HEADER_VALUE})], 'http_status=500'),
            ('api_20005', [(200, {'code': 20005, 'msg': SECRET_EXTRA}, {'X-Secret': SECRET_HEADER_VALUE})], 'api_code=20005'),
            ('invalid_json', [(200, b'not-json ' + SECRET_EXTRA.encode(), {})], 'category=invalid_json'),
            ('transport_exc', [httpx.ConnectError(f'connect failed with {SECRET_TOKEN} {SECRET_PASSWORD}')], 'category=connect_error'),
        )
        for label, replies, expected in cases:
            with self.subTest(label=label):
                code, stdout, stderr = self.run_cli(
                    ['--secrets-file', str(secrets)],
                    transport=mock_ucon_transport(replies),
                )
                self.assertEqual(code, 1)
                self.assertEqual(stdout, '')
                self.assertIn(expected, stderr)
                self.assert_no_secrets(stdout, stderr)

    def test_invalid_or_duplicate_uids_fail_closed(self):
        secrets = self.write_secrets()
        bad_payloads = (
            ('not_a_list', {'bad': SECRET_EXTRA}),
            ('entry_not_dict', ['not-a-dict']),
            ('missing_uid', [{'device_name': 'Cam A'}]),
            ('empty_uid', [{'device_uid': ''}]),
            ('whitespace_uid', [{'device_uid': ' UID1 '}]),
            ('control_char_uid', [{'device_uid': 'UID\nINJECT'}]),
            ('ansi_uid', [{'device_uid': 'UID\x1b[31m1'}]),
            ('duplicate_uid', [
                {'device_uid': 'DUP-UID', 'device_name': 'Cam 1'},
                {'device_uid': 'DUP-UID', 'device_name': 'Cam 2'},
            ]),
        )
        for label, infos in bad_payloads:
            for extra_args in ([], ['--toml']):
                with self.subTest(label=label, extra_args=extra_args):
                    code, stdout, stderr = self.run_cli(
                        ['--secrets-file', str(secrets), *extra_args],
                        transport=mock_ucon_transport([login_ok(), devices_ok(infos)]),
                    )
                    self.assertEqual(code, 1)
                    self.assertEqual(stdout, '')
                    self.assertIn('Devices stopped:', stderr)
                    self.assert_no_secrets(stdout, stderr)
                    if label == 'duplicate_uid':
                        self.assertIn('duplicate device UIDs', stderr)
                        self.assertNotIn('DUP-UID', stderr)

    def test_invalid_tz_rejected_before_credentials_or_network(self):
        from contextlib import redirect_stderr

        for bad_tz in ('', 'Unknown/Zone', 'localtime', 'posix/UTC', 'right/Europe/Berlin'):
            with self.subTest(bad_tz=bad_tz):
                buf = io.StringIO()
                with patch('ucon_trailcam_smtp.devices.load_ucon_credentials',
                           side_effect=AssertionError('credentials must not be read')), \
                     redirect_stderr(buf):
                    with self.assertRaises(SystemExit) as caught:
                        devices_mod.main(['--tz', bad_tz])
                self.assertEqual(caught.exception.code, 2)
                self.assertIn('--tz must be a valid IANA time zone name', buf.getvalue())

    def test_redirects_not_followed_and_unexpected_errors_redacted(self):
        secrets = self.write_secrets()
        seen = []
        redirect_reply = (302, b'', {'Location': f'https://redirect.example.invalid/?token={SECRET_TOKEN}'})
        code, stdout, stderr = self.run_cli(
            ['--secrets-file', str(secrets)],
            transport=mock_ucon_transport([redirect_reply], seen=seen),
        )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertEqual(len(seen), 1)
        self.assertIn('http_status=302', stderr)
        self.assertNotIn('redirect.example.invalid', stderr)
        self.assert_no_secrets(stdout, stderr)

        # Unexpected exception must never leak its raw text.
        args = devices_mod.build_parser().parse_args(['--secrets-file', str(secrets)])
        out, err = io.StringIO(), io.StringIO()

        async def boom(account, password):
            raise RuntimeError(f'leaked {SECRET_ACCOUNT} {SECRET_PASSWORD} {SECRET_TOKEN}')

        with patch.dict(os.environ, {}, clear=True):
            code = devices_mod.asyncio.run(
                devices_mod.run(args, out=out, err=err, discover=boom, interactive=False)
            )
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('category=unexpected', err.getvalue())
        self.assert_no_secrets(out.getvalue(), err.getvalue())

    def test_keyboard_interrupt_returns_130(self):
        from unittest.mock import AsyncMock

        with patch('ucon_trailcam_smtp.devices.run', new=AsyncMock(side_effect=KeyboardInterrupt)):
            self.assertEqual(devices_mod.main([]), 130)

    def test_no_files_databases_relay_or_smtp_during_run(self):
        import smtplib
        import socket

        real_socket = socket.socket

        def guard_socket(family=socket.AF_INET, *args, **kwargs):
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError('No network/relay UDP or TCP socket may be opened')
            return real_socket(family, *args, **kwargs)

        work = self.root / 'empty-cwd'
        work.mkdir()
        secrets = self.write_secrets()
        infos = [{'device_uid': 'SYNTHETICUID0050', 'device_name': 'Clean Run', 'device_pwd': SECRET_DEVICE_PWD}]
        previous_cwd = os.getcwd()
        try:
            os.chdir(work)
            with patch.object(sqlite3, 'connect', side_effect=AssertionError('SQLite must not be opened')), \
                 patch.object(smtplib, 'SMTP', side_effect=AssertionError('SMTP must not be used')), \
                 patch.object(smtplib, 'SMTP_SSL', side_effect=AssertionError('SMTP_SSL must not be used')), \
                 patch.object(socket, 'create_connection', side_effect=AssertionError('No TCP connection allowed')), \
                 patch.object(socket, 'socket', side_effect=guard_socket):
                code, stdout, stderr = self.run_cli(
                    ['--secrets-file', str(secrets)],
                    transport=mock_ucon_transport([login_ok(), devices_ok(infos)]),
                )
        finally:
            os.chdir(previous_cwd)
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')
        self.assertEqual(list(work.iterdir()), [])
        self.assertIn('SYNTHETICUID0050', stdout)

    def test_trailcam_service_dispatches_devices_subcommand(self):
        with patch('ucon_trailcam_smtp.devices.main', return_value=0) as mock_main:
            result = trailcam_service.main(['devices', '--toml', '--tz', 'UTC'])
        self.assertEqual(result, 0)
        mock_main.assert_called_once_with(['--toml', '--tz', 'UTC'])

        # End-to-end dispatch through trailcam_service.main with mocked cloud discovery.
        from contextlib import redirect_stdout, redirect_stderr
        from unittest.mock import AsyncMock

        secrets = self.write_secrets()
        out, err = io.StringIO(), io.StringIO()
        infos = [{'device_uid': 'SYNTHETICUID0077', 'device_name': 'Dispatch Cam'}]
        with patch.dict(os.environ, {}, clear=True), \
             patch('ucon_trailcam_smtp.devices.fetch_devices', new=AsyncMock(return_value=infos)), \
             redirect_stdout(out), redirect_stderr(err):
            code = trailcam_service.main(['devices', '--secrets-file', str(secrets), '--toml'])
        self.assertEqual(code, 0)
        self.assertIn('SYNTHETICUID0077', out.getvalue())
        self.assertIn('strictly one active client', err.getvalue())
        self.assert_no_secrets(out.getvalue(), err.getvalue())

    def test_ubox_discovery_numeric_online_state_control_chars_and_tz(self):
        seen = []
        infos = [
            {
                'device_uid': 'SYNTHETICUBOX001',
                'device_name': '\x1b[32mXG-23\r\nWest\x00\x1b[0m',
                'device_pwd': SECRET_DEVICE_PWD,
                'secret_extra': SECRET_EXTRA,
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUBOX001',
                    'online_state': 2,  # numeric UBox online_state
                    'battery': 98,
                    'signal': 2,
                    'is_battery_charging': False,
                    'is_low_power': False,
                    'latest_active_utc': 1797951000,
                    'extra_nested': SECRET_EXTRA,
                },
            },
            {
                'device_uid': 'SYNTHETICUBOX002',
                'device_name': '   ',
                'device_pwd': SECRET_DEVICE_PWD,
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUBOX002',
                    'online_state': 0,
                    'battery': 42,
                    'signal': 4,
                    'is_battery_charging': True,
                    'is_low_power': False,
                    'latest_active_utc': 1784118005,
                },
            },
            {
                'device_uid': 'SYNTHETICUBOX003',
                'device_name': 'Invalid State Cam',
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUBOX003',
                    'online_state': True,  # bool must never be treated as int 1
                    'battery': 101,
                    'signal': -5,
                    'latest_active_utc': 1797969999,
                },
            },
            {
                'device_uid': 'SYNTHETICUBOX004',
                'device_name': 'Out Of Range Online',
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUBOX004',
                    'online_state': 1000,
                },
            },
            {
                'device_uid': 'SYNTHETICUBOX005',
                'device_name': 'Negative Online',
                'dynamic_info': {
                    'device_uid': 'SYNTHETICUBOX005',
                    'online_state': -1,
                },
            },
        ]
        secrets = self.write_ubox_secrets()
        transport = mock_ucon_transport([ubox_login_ok(), devices_ok(infos)], seen=seen)
        code, stdout, stderr = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(secrets)],
            transport=transport,
            now=1797960000,
        )
        self.assertEqual(code, 0)
        self.assertEqual(stderr, '')
        self.assert_no_secrets(stdout, stderr)
        self.assertEqual(
            [str(req.url) for req in seen],
            [
                'https://portal-uni.ubianet.com/api/pub/account/login/v3',
                'https://portal-uni-acc.ubiam.com/api/user/qry/device/list/v2',
            ],
        )
        self.assertIn('app=ubox', seen[0].headers['X-UbiaAPI-CallContext'])
        self.assertIn('os=android', seen[0].headers['X-UbiaAPI-CallContext'])
        self.assertEqual(seen[1].headers['X-Ubia-Auth-UserToken'], SECRET_TOKEN)
        self.assertIn('UBox account cameras (5 found; tz=Europe/Berlin):', stdout)
        self.assertIn('close the UBox app', stdout)
        self.assertIn('strictly one active client per UBox account', stdout)
        self.assertIn('Keep this output private', stdout)
        self.assertNotIn('\x1b', stdout)
        self.assertNotIn('\x00', stdout)
        row0 = next(line for line in stdout.splitlines() if 'SYNTHETICUBOX001' in line)
        self.assertIn('XG-23 West', row0)
        self.assertIn('  2  ', row0)
        self.assertIn('98%', row0)
        self.assertIn('2026-12-22 15:50:00 CET', row0)
        row1 = next(line for line in stdout.splitlines() if 'SYNTHETICUBOX002' in line)
        self.assertIn('(unnamed)', row1)
        self.assertIn('  0  ', row1)
        self.assertIn('42% (charging)', row1)
        for uid in ('SYNTHETICUBOX003', 'SYNTHETICUBOX004', 'SYNTHETICUBOX005'):
            row = next(line for line in stdout.splitlines() if uid in line)
            self.assertEqual(row.split()[-4:], ['-', '-', '-', '-'])

        # Explicit --tz UTC works for UBox too (also verify bare hostname api_dn).
        code_utc, out_utc, err_utc = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(secrets), '--tz', 'UTC'],
            transport=mock_ucon_transport([ubox_login_ok(api_dn='portal-uni-acc.ubiam.com'), devices_ok(infos[:1])]),
            now=1797960000,
        )
        self.assertEqual(code_utc, 0)
        self.assertEqual(err_utc, '')
        self.assertIn('UBox account cameras (1 found; tz=UTC):', out_utc)
        self.assertIn('2026-12-22 14:50:00 UTC', out_utc)

    def test_ubox_disallowed_svcloc_hosts_rejected_before_second_request(self):
        secrets = self.write_ubox_secrets()
        bad_hosts = (
            'evil.example',
            'https://evil.example',
            'portal-other.ubiam.com',
            'https://portal-other.ubiam.com',
            'm1.ubianet.com',
            'http://portal-uni-acc.ubiam.com',
            'HTTPS://portal-uni-acc.ubiam.com',
            'https://https://portal-uni-acc.ubiam.com',
            'https://',
            'portal-uni-acc.ubiam.com:8443',
            'https://portal-uni-acc.ubiam.com:8443',
            'portal-uni-acc.ubiam.com/x',
            'https://portal-uni-acc.ubiam.com/',
            'https://portal-uni-acc.ubiam.com/x',
            'a@portal-uni-acc.ubiam.com',
            'https://a@portal-uni-acc.ubiam.com',
            '127.0.0.1',
            'https://127.0.0.1',
            '',
            '   ',
            'https://portal-uni-acc.ubiam.com\r\nX-Inject: 1',
        )
        for bad_host in bad_hosts:
            for extra in ([], ['--toml']):
                with self.subTest(bad_host=bad_host, extra=extra):
                    seen = []
                    code, stdout, stderr = self.run_cli(
                        ['--provider', 'ubox', '--secrets-file', str(secrets), *extra],
                        transport=mock_ucon_transport([ubox_login_ok(api_dn=bad_host)], seen=seen),
                    )
                    self.assertEqual(code, 1)
                    self.assertEqual(stdout, '')
                    self.assertEqual(len(seen), 1)
                    self.assertIn('stage=login category=disallowed_host', stderr)
                    if bad_host.strip():
                        self.assertNotIn(bad_host, stderr)
                        self.assertNotIn(bad_host, stdout)
                    self.assert_no_secrets(stdout, stderr)

    def test_cross_provider_credentials_never_leak_or_fallback(self):
        # Only UCON_* present -> --provider ubox must fail without any HTTP request.
        ucon_only = self.write_secrets('ucon_only.env')
        seen = []
        code, stdout, stderr = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(ucon_only)],
            transport=mock_ucon_transport([], seen=seen),
            env={'UCON_ACCOUNT': SECRET_ACCOUNT, 'UCON_PASSWORD': SECRET_PASSWORD},
        )
        self.assertEqual(code, 1)
        self.assertEqual(stdout, '')
        self.assertEqual(seen, [])
        self.assertIn('UBOX_ACCOUNT and UBOX_PASSWORD are required', stderr)
        self.assert_no_secrets(stdout, stderr)

        # Only UBOX_* present -> --provider ucon (and default) must fail without any HTTP request.
        ubox_only = self.write_ubox_secrets('ubox_only.env')
        for argv in ([], ['--provider', 'ucon']):
            seen = []
            code, stdout, stderr = self.run_cli(
                [*argv, '--secrets-file', str(ubox_only)],
                transport=mock_ucon_transport([], seen=seen),
                env={'UBOX_ACCOUNT': SECRET_UBOX_ACCOUNT, 'UBOX_PASSWORD': SECRET_UBOX_PASSWORD},
            )
            self.assertEqual(code, 1)
            self.assertEqual(stdout, '')
            self.assertEqual(seen, [])
            self.assertIn('UCON_ACCOUNT and UCON_PASSWORD are required', stderr)
            self.assert_no_secrets(stdout, stderr)

        # Combined file: each provider sends ONLY its own credentials to its own portal.
        both = self.write_secrets(
            'both.env',
            content=(
                f'UCON_ACCOUNT={SECRET_ACCOUNT}\nUCON_PASSWORD={SECRET_PASSWORD}\n'
                f'UBOX_ACCOUNT={SECRET_UBOX_ACCOUNT}\nUBOX_PASSWORD={SECRET_UBOX_PASSWORD}\n'
            ),
        )
        seen_ubox = []
        code_ubox, _, _ = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(both)],
            transport=mock_ucon_transport([ubox_login_ok(), devices_ok([])], seen=seen_ubox),
        )
        self.assertEqual(code_ubox, 0)
        self.assertEqual(str(seen_ubox[0].url), 'https://portal-uni.ubianet.com/api/pub/account/login/v3')
        ubox_login_payload = json.loads(seen_ubox[0].content)
        self.assertEqual(ubox_login_payload['account'], SECRET_UBOX_ACCOUNT)
        self.assertEqual(ubox_login_payload['password'], protocol.encode_password(SECRET_UBOX_PASSWORD))
        self.assertNotIn(SECRET_ACCOUNT, seen_ubox[0].content.decode('utf-8'))

        seen_ucon = []
        code_ucon, _, _ = self.run_cli(
            ['--provider', 'ucon', '--secrets-file', str(both)],
            transport=mock_ucon_transport([login_ok(), devices_ok([])], seen=seen_ucon),
        )
        self.assertEqual(code_ucon, 0)
        self.assertEqual(str(seen_ucon[0].url), 'https://portal-uni-acc.ubiam.com/api/v3/login')
        ucon_login_payload = json.loads(seen_ucon[0].content)
        self.assertEqual(ucon_login_payload['account'], SECRET_ACCOUNT)
        self.assertEqual(ucon_login_payload['password'], protocol.encode_password(SECRET_PASSWORD))
        self.assertNotIn(SECRET_UBOX_ACCOUNT, seen_ucon[0].content.decode('utf-8'))

    def test_ubox_toml_output_loads_with_tomllib_and_load_profiles(self):
        secrets = self.write_ubox_secrets()
        infos = [
            {'device_uid': 'UBOX-UID-XG23', 'device_name': 'XEGA Wald', 'device_pwd': SECRET_DEVICE_PWD},
            {'device_uid': 'UBOX-UID-WT08', 'device_name': 'WOLFANG Süd', 'device_pwd': SECRET_DEVICE_PWD},
        ]
        code, stdout, stderr = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(secrets), '--toml'],
            transport=mock_ucon_transport([ubox_login_ok(), devices_ok(infos)]),
        )
        self.assertEqual(code, 0)
        self.assert_no_secrets(stdout, stderr)
        self.assertIn('close the UBox app', stderr)
        self.assertIn('Keep this output private', stderr)
        self.assertIn('#65 Phase 3', stderr)
        self.assertIn('# UBox device name: XEGA Wald', stdout)
        self.assertIn('# Keep enabled = false until automatic clip download lands in #65 Phase 3', stdout)
        self.assertNotIn('Reminder:', stdout)

        parsed = tomllib.loads(stdout)
        self.assertEqual([c['provider'] for c in parsed['cameras']], ['ubox', 'ubox'])
        self.assertEqual([c['uid'] for c in parsed['cameras']], ['UBOX-UID-XG23', 'UBOX-UID-WT08'])
        self.assertEqual([c['enabled'] for c in parsed['cameras']], [False, False])

        cfg_path = self.root / 'ubox_generated.toml'
        cfg_path.write_text(stdout, encoding='utf-8')
        profiles = load_profiles(cfg_path)
        self.assertEqual(len(profiles), 2)
        self.assertEqual([p.provider for p in profiles], ['ubox', 'ubox'])
        self.assertTrue(all(not profile.enabled for profile in profiles))

        # Empty UBox list emits empty stdout and UBox notice on stderr.
        code_e, out_e, err_e = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(secrets), '--toml'],
            transport=mock_ucon_transport([ubox_login_ok(), devices_ok([])]),
        )
        self.assertEqual(code_e, 0)
        self.assertEqual(out_e, '')
        self.assertIn('No cameras found in this UBox account.', err_e)
        self.assertIn('close the UBox app', err_e)

    def test_ubox_errors_redirects_prompts_secrets_and_no_side_effects(self):
        secrets = self.write_ubox_secrets()
        cases = (
            ('http_401', [(401, {'msg': SECRET_EXTRA}, {'X-Secret': SECRET_HEADER_VALUE})], 'http_status=401'),
            ('http_500', [ubox_login_ok(), (500, {'msg': SECRET_EXTRA}, {'X-Secret': SECRET_HEADER_VALUE})], 'http_status=500'),
            ('http_302', [(302, b'', {'Location': f'https://evil.example/?tok={SECRET_TOKEN}'})], 'http_status=302'),
            ('api_20005', [(200, {'code': 20005, 'msg': SECRET_EXTRA}, {'X-Secret': SECRET_HEADER_VALUE})], 'api_code=20005'),
            ('invalid_json', [(200, b'not-json ' + SECRET_EXTRA.encode(), {})], 'category=invalid_json'),
            ('transport_exc', [httpx.ConnectError(f'failed {SECRET_UBOX_PASSWORD} {SECRET_TOKEN_SECRET}')], 'category=connect_error'),
        )
        for label, replies, expected in cases:
            with self.subTest(label=label):
                seen = []
                code, stdout, stderr = self.run_cli(
                    ['--provider', 'ubox', '--secrets-file', str(secrets)],
                    transport=mock_ucon_transport(replies, seen=seen),
                )
                self.assertEqual(code, 1)
                self.assertEqual(stdout, '')
                self.assertIn(expected, stderr)
                if label == 'http_302':
                    self.assertEqual(len(seen), 1)
                    self.assertNotIn('evil.example', stderr)
                self.assert_no_secrets(stdout, stderr)

        # Unexpected exception must never leak secrets.
        args = devices_mod.build_parser().parse_args(['--provider', 'ubox', '--secrets-file', str(secrets)])
        out, err = io.StringIO(), io.StringIO()

        async def boom(account, password):
            raise RuntimeError(f'boom {SECRET_UBOX_ACCOUNT} {SECRET_UBOX_PASSWORD} {SECRET_TOKEN_SECRET}')

        with patch.dict(os.environ, {}, clear=True):
            code = devices_mod.asyncio.run(
                devices_mod.run(args, out=out, err=err, discover=boom, interactive=False)
            )
        self.assertEqual(code, 1)
        self.assertEqual(out.getvalue(), '')
        self.assertIn('category=unexpected', err.getvalue())
        self.assert_no_secrets(out.getvalue(), err.getvalue())

        # Mode 0400 works; 0644, symlink and missing fail closed without prompts or HTTP.
        ro = self.write_ubox_secrets('ubox_ro.env', mode=0o400)
        code_ro, out_ro, err_ro = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(ro)],
            transport=mock_ucon_transport([ubox_login_ok(), devices_ok([])]),
        )
        self.assertEqual(code_ro, 0)
        self.assertEqual(err_ro, '')
        self.assertIn('UBox account cameras (0 found', out_ro)

        bad_mode = self.write_ubox_secrets('ubox_bad.env', mode=0o644)
        code_bm, out_bm, err_bm = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(bad_mode)],
            transport=mock_ucon_transport([]),
            interactive=True,
        )
        self.assertEqual(code_bm, 1)
        self.assertEqual(out_bm, '')
        self.assertIn('mode 400 or 600', err_bm)

        link = self.root / 'ubox_link.env'
        link.symlink_to(ro)
        code_ln, _, err_ln = self.run_cli(
            ['--provider', 'ubox', '--secrets-file', str(link)],
            transport=mock_ucon_transport([]),
            interactive=True,
        )
        self.assertEqual(code_ln, 1)
        self.assertIn('Cannot safely open credential file', err_ln)

        # Interactive UBox prompts write to stderr and leave --toml stdout pure.
        infos = [{'device_uid': 'UBOX-PROMPT-01', 'device_name': 'Prompted UBox'}]
        with patch('builtins.input', return_value=f' {SECRET_UBOX_ACCOUNT} ') as mock_input, \
             patch('getpass.getpass', return_value=SECRET_UBOX_PASSWORD) as mock_getpass:
            code_i, out_i, err_i = self.run_cli(
                ['--provider', 'ubox', '--toml'],
                transport=mock_ucon_transport([ubox_login_ok(), devices_ok(infos)]),
                interactive=True,
            )
        self.assertEqual(code_i, 0)
        mock_input.assert_called_once_with('')
        self.assertEqual(mock_getpass.call_args.args, ('UBox password: ',))
        self.assertIn('UBox account: ', err_i)
        self.assert_no_secrets(out_i, err_i)
        self.assertEqual(tomllib.loads(out_i)['cameras'][0]['uid'], 'UBOX-PROMPT-01')

        # No files, SQLite DBs, network sockets or SMTP during UBox run.
        import smtplib
        import socket
        real_socket = socket.socket

        def guard_socket(family=socket.AF_INET, *args, **kwargs):
            if family in (socket.AF_INET, socket.AF_INET6):
                raise AssertionError('No network/relay UDP or TCP socket may be opened')
            return real_socket(family, *args, **kwargs)

        work = self.root / 'empty-ubox-cwd'
        work.mkdir()
        previous_cwd = os.getcwd()
        try:
            os.chdir(work)
            with patch.object(sqlite3, 'connect', side_effect=AssertionError('SQLite must not be opened')), \
                 patch.object(smtplib, 'SMTP', side_effect=AssertionError('SMTP must not be used')), \
                 patch.object(smtplib, 'SMTP_SSL', side_effect=AssertionError('SMTP_SSL must not be used')), \
                 patch.object(socket, 'create_connection', side_effect=AssertionError('No TCP connection allowed')), \
                 patch.object(socket, 'socket', side_effect=guard_socket):
                code_c, out_c, err_c = self.run_cli(
                    ['--provider', 'ubox', '--secrets-file', str(secrets)],
                    transport=mock_ucon_transport([ubox_login_ok(), devices_ok(infos)]),
                )
        finally:
            os.chdir(previous_cwd)
        self.assertEqual(code_c, 0)
        self.assertEqual(err_c, '')
        self.assertEqual(list(work.iterdir()), [])
        self.assertIn('UBOX-PROMPT-01', out_c)

        # Invalid --provider rejected by argparse before credentials or network.
        from contextlib import redirect_stderr
        buf = io.StringIO()
        with redirect_stderr(buf):
            with self.assertRaises(SystemExit) as caught:
                devices_mod.main(['--provider', 'invalid'])
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('--provider', buf.getvalue())

        # Dispatch through trailcam_service.main with --provider ubox.
        from contextlib import redirect_stdout
        from unittest.mock import AsyncMock
        out_s, err_s = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {}, clear=True), \
             patch('ucon_trailcam_smtp.devices.fetch_devices', new=AsyncMock(return_value=infos)) as mock_fetch, \
             redirect_stdout(out_s), redirect_stderr(err_s):
            code_s = trailcam_service.main(['devices', '--provider', 'ubox', '--secrets-file', str(secrets), '--toml'])
        self.assertEqual(code_s, 0)
        mock_fetch.assert_awaited_once_with(SECRET_UBOX_ACCOUNT, SECRET_UBOX_PASSWORD, provider='ubox')
        self.assertIn('UBOX-PROMPT-01', out_s.getvalue())
        self.assertIn('#65 Phase 3', err_s.getvalue())
        self.assert_no_secrets(out_s.getvalue(), err_s.getvalue())


if __name__ == '__main__':
    unittest.main()
