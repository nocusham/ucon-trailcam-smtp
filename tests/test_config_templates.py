"""Validate public templates without opening any private configuration."""
from pathlib import Path
import tempfile
import tomllib
import unittest

from ucon_trailcam_smtp.camera_smtp import load_profiles, DeliveryError
from ucon_trailcam_smtp.local_logging import parse_logging
from ucon_trailcam_smtp.health_alerts import parse_alerts
from ucon_trailcam_smtp.download_retry import parse_retry
from ucon_trailcam_smtp.media_retention import parse_retention
from ucon_trailcam_smtp.local_credentials import read_secret_values


ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / 'config'


class ConfigTemplateTests(unittest.TestCase):
    def test_public_configuration_parses_with_safe_defaults(self):
        path = CONFIG / 'config.example.toml'
        profiles = load_profiles(path)
        self.assertEqual(len(profiles), 3)
        self.assertEqual([p.enabled for p in profiles], [True, False, False])
        self.assertEqual([p.provider for p in profiles], ['ucon', 'ucon', 'ubox'])
        self.assertEqual([p.name for p in profiles], ['ucon-camera-1', 'ucon-camera-2', 'ubox-camera-1'])
        profile = profiles[0]
        self.assertEqual(profile.uid, 'REPLACE_WITH_CAMERA_UID')
        self.assertEqual(profile.queue_key, 'ucon:REPLACE_WITH_CAMERA_UID')
        self.assertEqual(profile.routes[0].host, 'smtp.example.invalid')
        self.assertEqual(profile.routes[0].security, 'starttls')
        self.assertEqual(profile.routes[0].mode, 'single')
        self.assertEqual(profile.download_batch_limit, 3)
        self.assertEqual((profile.reader, profile.camera_timezone), ('native', 'Europe/Berlin'))
        self.assertEqual(profile.timezone, 'Europe/Berlin')
        self.assertFalse(profile.image_footer.enabled)
        self.assertIsNone(profile.routes[0].footer_timezone)
        self.assertEqual([r.route_name for r in profiles[1].routes], ['archiv', 'revierwelt'])
        self.assertTrue(profiles[1].inactivity_warning)
        self.assertEqual([r.route_name for r in profiles[2].routes], ['archiv', 'revierwelt'])
        self.assertNotEqual(profiles[1].routes[1].recipient, profiles[2].routes[1].recipient)
        # Ensure top config section contains no prose comments between keys/blocks.
        text = path.read_text(encoding='utf-8')
        divider = '# Reference: Configuration Options'
        self.assertIn(divider, text)
        top, _ = text.split(divider, 1)
        comment_lines = [line.strip() for line in top.splitlines() if line.strip().startswith('#')]
        self.assertEqual(len(comment_lines), 4)  # 3 single-line block titles + 1 divider rule
        with path.open('rb') as source:
            raw = tomllib.load(source)
        self.assertEqual(raw['cameras'][0]['image_footer'], {'enabled': False})
        self.assertEqual(len(raw['cameras'][2]['video_jpeg']), 10)
        self.assertFalse(parse_alerts(raw['alerts']).enabled)
        self.assertTrue(parse_retention(raw['retention']).enabled)
        self.assertEqual(parse_retention(raw['retention']).image_seconds, 86400)
        self.assertEqual(parse_retention(raw['retention']).incomplete_days, 7)
        self.assertEqual(parse_retention(raw['retention']).telemetry_days, 90)
        self.assertEqual(parse_retry(raw['download_retry']), parse_retry(None))
        from ucon_trailcam_smtp.smtp_pacing import parse_interval
        self.assertEqual(parse_interval(raw['smtp_pacing']), 30)
        self.assertEqual(parse_logging(raw['logging']), parse_logging(None))

    def test_footer_opt_in_and_timezone_precedence(self):
        base = (
            'timezone = "Europe/Berlin"\n'
            '[[cameras]]\nname = "one"\nprovider = "ucon"\nuid = "fixture"\n'
            '[cameras.download]\nreader = "native"\ncamera_timezone = "Asia/Tokyo"\n'
            '[[cameras.smtp_routes]]\nname = "archiv"\nhost = "smtp.example.invalid"\n'
            'from = "sender@example.invalid"\nto = "recipient@example.invalid"\n'
        )
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.toml'
            path.write_text(base)
            self.assertIsNone(load_profiles(path)[0].routes[0].footer_timezone)
            for options, expected in (('', None), ('timezone = "UTC"', None),
                                      ('enabled = true', 'Asia/Tokyo'),
                                      ('enabled = true\ntimezone = "UTC"', 'UTC')):
                with self.subTest(options=options):
                    path.write_text(base + '\n[cameras.image_footer]\n' + options)
                    profile, = load_profiles(path)
                    self.assertEqual(profile.routes[0].footer_timezone, expected)
                    self.assertEqual((profile.timezone, profile.camera_timezone),
                                     ('Europe/Berlin', 'Asia/Tokyo'))
            # Legacy preview has no camera clock. Use the configured service zone.
            legacy = base.replace('reader = "native"\ncamera_timezone = "Asia/Tokyo"', '')
            legacy = legacy.replace('timezone = "Europe/Berlin"', 'timezone = "America/New_York"')
            path.write_text(legacy + '\n[cameras.image_footer]\nenabled = true\n')
            self.assertEqual(load_profiles(path, offline=True)[0].routes[0].footer_timezone, 'America/New_York')

    def test_photo_email_timezone_defaults_and_validates_iana_name(self):
        template = (CONFIG / 'config.example.toml').read_text(encoding='utf-8')
        setting = 'timezone = "Europe/Berlin"\n'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.toml'
            for entry, expected in (('', 'Europe/Berlin'),
                                    ('timezone = "America/New_York"\n', 'America/New_York'),
                                    ('timezone = "UTC"\n', 'UTC')):
                with self.subTest(entry=entry):
                    path.write_text(template.replace(setting, entry, 1), encoding='utf-8')
                    self.assertEqual(load_profiles(path)[0].timezone, expected)
            for value in ('""', '"Unknown/Zone"', '"../UTC"', '0', 'true'):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, 'valid IANA name'):
                    path.write_text(template.replace(setting, f'timezone = {value}\n', 1), encoding='utf-8')
                    load_profiles(path)

    def test_shared_profile_parser_validates_logging_and_unknown_sections(self):
        entry = ('[[cameras]]\nname = "one"\nprovider = "ucon"\nuid = "fixture"\n'
                 '[cameras.download]\nreader = "native"\ncamera_timezone = "UTC"\n[[cameras.smtp_routes]]\nname = "primary"\nhost = "smtp.example.invalid"\n'
                 'from = "sender@example.invalid"\nto = "recipient@example.invalid"\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.toml'
            for prefix in ('', '[logging]\n', '[logging]\nmax_mib=1\nbackups=0\nretention_days=2\n'):
                with self.subTest(prefix=prefix):
                    path.write_text(prefix + entry)
                    self.assertEqual(load_profiles(path)[0].name, 'one')
            for prefix in ('logging=true\n', '[logging]\nbackups=true\n',
                           '[logging]\nunknown=2\n', '[logging]\nmax_mib=101\n'):
                with self.subTest(prefix=prefix):
                    path.write_text(prefix + entry)
                    with self.assertRaisesRegex(ValueError, 'Invalid logging configuration'):
                        load_profiles(path)
            path.write_text('[unknown]\nvalue=1\n' + entry)
            with self.assertRaisesRegex(DeliveryError, 'Unknown top-level configuration option'):
                load_profiles(path)
            path.write_text('[logging]\n')
            with self.assertRaisesRegex(DeliveryError, 'Expected a nonempty'):
                load_profiles(path)

    def test_global_and_per_camera_download_limits(self):
        entry = (
            '[[cameras]]\nname = "one"\nprovider = "ucon"\nuid = "fixture1"\n'
            '[cameras.download]\nreader = "native"\ncamera_timezone = "UTC"\n[[cameras.smtp_routes]]\nname = "primary"\nhost = "smtp.example.invalid"\n'
            'from = "sender@example.invalid"\nto = "recipient@example.invalid"\n'
        )
        second = entry.replace('"one"', '"two"').replace('"fixture1"', '"fixture2"')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.toml'
            path.write_text(entry + second)
            self.assertEqual([p.download_batch_limit for p in load_profiles(path)], [3, 3])
            path.write_text('[download]\nbatch_limit = 12\n' + entry +
                            second.replace('[cameras.download]', '[cameras.download]\nbatch_limit = 100'))
            profiles = load_profiles(path)
            self.assertEqual([p.download_batch_limit for p in profiles], [12, 100])
            self.assertEqual([p.routes[0].limit for p in profiles], [3, 3])
            for suffix in ('[cameras.download]\nbatch_limit = 101\n',
                           '[cameras.download]\nbatch_limit = true\n',
                           '[cameras.download]\nunknown = 2\n'):
                path.write_text(entry.replace('[cameras.download]\n', suffix))
                with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                    load_profiles(path)

    def test_public_credentials_are_empty_and_parse_as_literals(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / '.env'
            path.write_bytes((CONFIG / '.env.example').read_bytes())
            path.chmod(0o600)
            self.assertEqual(read_secret_values({}, path=path), {
                'UCON_ACCOUNT': '', 'UCON_PASSWORD': '',
                'UBOX_ACCOUNT': '', 'UBOX_PASSWORD': '',
                'SMTP_PASSWORD': '',
            })

    def test_templates_exist_only_in_config_directory(self):
        for name in ('config.example.toml', '.env.example'):
            with self.subTest(name=name):
                self.assertTrue((CONFIG / name).is_file())
                self.assertFalse((ROOT / name).exists())


if __name__ == '__main__':
    unittest.main()
