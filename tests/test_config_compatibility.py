"""Offline runtime parser tests using only artificial credentials."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy.config_compatibility import check_config
from ucon_trailcam_smtp.local_credentials import CredentialError


CONFIG = """[[cameras]]
name = "fixture"
provider = "ucon"
uid = "synthetic"
enabled = true
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.example.invalid"
from = "sender@example.invalid"
to = "recipient@example.invalid"
username = "fixture"
password_env = "SMTP_PASSWORD"
"""

SECRETS = "UCON_ACCOUNT=fixture\nUCON_PASSWORD=synthetic\nSMTP_PASSWORD=synthetic\n"


class ConfigCompatibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.config = root / 'config.toml'
        self.secrets = root / '.env'
        self.config.write_text(CONFIG)
        self.secrets.write_text(SECRETS)
        self.secrets.chmod(0o600)

    def test_valid_configuration(self):
        self.assertEqual(check_config(self.config,self.secrets),
                         {'enabled_cameras':1,'alerts_enabled':False})

    def test_optional_footer_uses_the_same_strict_parser_during_updates(self):
        table = '\n[cameras.image_footer]\n'
        self.config.write_text(CONFIG + table + 'enabled=true\ntimezone="America/New_York"')
        self.assertEqual(check_config(self.config, self.secrets)['enabled_cameras'], 1)
        for options in ('enabled=1', 'enabled="false"', 'enabled=[]', 'quality=95',
                        'timezone=""', 'timezone=7', 'timezone=false', 'timezone="../UTC"',
                        'timezone="localtime"', 'timezone="right/UTC"', 'timezone="Unknown/Zone"'):
            self.config.write_text(CONFIG + table + options)
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'image_footer'):
                check_config(self.config, self.secrets)
        disabled = CONFIG.replace('enabled = true', 'enabled = false\nimage_footer = true')
        self.config.write_text(disabled)
        with self.assertRaisesRegex(ValueError, 'image_footer'):
            check_config(self.config, self.secrets)

    def test_optional_video_jpeg_uses_strict_parser_during_updates(self):
        table = '\n[cameras.video_jpeg]\n'
        self.config.write_text(
            CONFIG + table
            + 'max_panels=3\nseparator_px=2\nmin_score=0.005\nsecondary_min_ratio=0.3\n'
            + 'min_separation_s=3\nwarmup_frames=1\ninitial_quality=80\nmin_quality=40\n'
            + 'quality_step=10\ntarget_mime_bytes=5000000\n'
        )
        self.assertEqual(check_config(self.config, self.secrets)['enabled_cameras'], 1)
        for options in (
            'max_panels=0', 'max_panels=4', 'max_panels=true', 'max_panels="2"',
            'separator_px=1', 'separator_px=5', 'min_score=-0.1', 'min_score=true',
            'secondary_min_ratio=1.5', 'min_separation_s=-1', 'warmup_frames=31',
            'initial_quality=96', 'initial_quality=30', 'min_quality=90',
            'quality_step=0', 'target_mime_bytes=512',
            'ffmpeg_path="/bin/sh"', 'unknown=1',
        ):
            self.config.write_text(CONFIG + table + options)
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'video_jpeg'):
                check_config(self.config, self.secrets)
        disabled = CONFIG.replace('enabled = true', 'enabled = false\nvideo_jpeg = true')
        self.config.write_text(disabled)
        with self.assertRaisesRegex(ValueError, 'video_jpeg'):
            check_config(self.config, self.secrets)

    def test_old_profile_requires_explicit_migration_without_changing_files(self):
        for options in ('', 'reader="sdk"', 'camera_timezone="UTC"', 'reader="native"',
                        'reader="native"\ncamera_timezone="bad/zone"'):
            raw = CONFIG.replace('reader = "native"\ncamera_timezone = "UTC"', options)
            self.config.write_text(raw)
            with self.subTest(options=options), self.assertRaisesRegex(ValueError, 'camera_timezone'):
                check_config(self.config, self.secrets)
            self.assertEqual(self.config.read_text(), raw)
            self.assertEqual(self.secrets.read_text(), SECRETS)

    def test_disabled_cameras_refused(self):
        self.config.write_text(CONFIG.replace('enabled = true','enabled = false'))
        with self.assertRaisesRegex(ValueError,'No enabled cameras'):
            check_config(self.config,self.secrets)

    def test_missing_cloud_secret(self):
        self.secrets.write_text(SECRETS.replace('UCON_PASSWORD=synthetic\n',''))
        with self.assertRaisesRegex(ValueError,'Missing cloud credentials'):
            check_config(self.config,self.secrets)

    def test_no_environment_fallback(self):
        self.secrets.write_text(SECRETS.replace('SMTP_PASSWORD=synthetic\n',''))
        with patch.dict(os.environ, {'SMTP_PASSWORD':'fixture-fallback'}):
            with self.assertRaisesRegex(ValueError,'Missing camera SMTP'):
                check_config(self.config,self.secrets)

    def test_unsafe_secret_mode(self):
        self.secrets.chmod(0o644)
        with self.assertRaises(CredentialError):
            check_config(self.config,self.secrets)

    def test_alert_password_required_only_when_enabled(self):
        self.config.write_text(CONFIG + """
[alerts]
enabled = true
[alerts.smtp]
host = "smtp.example.invalid"
from = "sender@example.invalid"
to = "recipient@example.invalid"
username = "fixture"
password_env = "ALERT_PASSWORD"
""")
        with self.assertRaisesRegex(ValueError,'Missing alert SMTP'):
            check_config(self.config,self.secrets)
        with self.secrets.open('a') as out:
            out.write('ALERT_PASSWORD=synthetic\n')
        self.assertTrue(check_config(self.config,self.secrets)['alerts_enabled'])

    def test_invalid_logging_config_rejected_offline(self):
        self.config.write_text(CONFIG + '\n[logging]\nmax_mib=true\n')
        with self.assertRaisesRegex(ValueError,'Invalid logging configuration'):
            check_config(self.config,self.secrets)


if __name__ == '__main__':
    unittest.main()
