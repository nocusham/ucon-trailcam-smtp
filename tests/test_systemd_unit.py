"""Offline systemd template checks. No daemon, unit installation or service start."""
import contextlib
import io
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from deploy.systemd_unit import render, main


class SystemdUnitTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()/'install with spaces'
        self.root.mkdir(mode=0o700)
        self.uid = os.geteuid()
        # Tests may run as root in a disposable CI container: simulate an
        # ordinary account while preserving actual owner checks in fixtures.
        if self.uid == 0:
            self.skipTest('Run unit generation tests as ordinary user')
        for name in ('config','data','media','logs','backups','.venv'):
            (self.root/name).mkdir(mode=0o700)
        (self.root/'.venv/bin').mkdir(mode=0o700)
        py = self.root/'.venv/bin/python'
        py.write_text('fixture')
        py.chmod(0o700)
        (self.root/'.venv/pyvenv.cfg').write_text('fixture')
        self.marker = self.root/'install-info.json'
        self.marker.write_text(json.dumps({'format':1,'status':'development-only',
                                           'directory':str(self.root),'source_commit':'a'*40}))
        (self.root/'config/config.toml').write_text('fixture')
        (self.root/'config/.env').write_text('PRIVATE-SECRET')
        for path in (self.marker,self.root/'config/config.toml',self.root/'config/.env'):
            path.chmod(0o600)

    def test_user_unit_defaults_are_discovery_only(self):
        unit = render(self.root,'user')
        self.assertIn('WantedBy=default.target',unit)
        self.assertNotIn('User=',unit)
        self.assertIn('WorkingDirectory='+str(self.root)+'\n',unit)
        self.assertIn(f'ConditionPathExists=!{self.root}/.maintenance-in-progress\n', unit)
        self.assertIn(f'ConditionPathExists=!{self.root}/.maintenance-in-progress.pending\n', unit)
        self.assertIn(f'ConditionPathExists={self.marker}\n', unit)
        self.assertIn('ExecStart="'+str(self.root/'.venv/bin/python')+'" -I -u',unit)
        self.assertIn('Environment="UCON_SECRETS_FILE='+str(self.root/'config/.env')+'"',unit)
        self.assertIn('--queue-db "'+str(self.root/'data/events.sqlite3')+'"',unit)
        self.assertIn('StandardOutput=journal',unit)
        self.assertIn('StandardError=journal',unit)
        for forbidden in ('--download','--send','--log-file','EnvironmentFile','PRIVATE-SECRET'):
            self.assertNotIn(forbidden,unit)

    def test_system_unit_explicit_account_and_actions(self):
        with patch('deploy.systemd_unit.pwd.getpwnam',return_value=SimpleNamespace(pw_uid=self.uid)):
            unit = render(self.root,'system',user='camera-user',download=True,send=True,send_alerts=True,interval=120)
        self.assertIn('User=camera-user\n',unit)
        self.assertIn('WantedBy=multi-user.target',unit)
        self.assertIn('After=network-online.target',unit)
        self.assertIn('--interval 120 --download --send --send-alerts',unit)
        self.assertIn('RestartSec=60s',unit)
        self.assertIn('StartLimitBurst=3',unit)
        self.assertIn(f'ConditionPathExists=!{self.root}/.maintenance-in-progress\n', unit)

    def test_root_and_invalid_accounts_rejected(self):
        with patch('deploy.systemd_unit.pwd.getpwnam',return_value=SimpleNamespace(pw_uid=0)):
            with self.assertRaises(ValueError):
                render(self.root,'system',user='root')
        with patch('deploy.systemd_unit.os.geteuid',return_value=0):
            with self.assertRaises(ValueError):
                render(self.root,'user')
        for user in (None,'root\nExecStart=/bin/sh','123'):
            with self.assertRaises(ValueError):
                render(self.root,'system',user=user)
        with self.assertRaises(ValueError):
            render(self.root,'user',user='other')

    def test_invalid_intervals_refused(self):
        for interval in (True,9,901,60.5):
            with self.assertRaises(ValueError):
                render(self.root,'user',interval=interval)

    def test_partial_installation_and_marker_mismatch(self):
        self.marker.unlink()
        with self.assertRaises(FileNotFoundError):
            render(self.root,'user')
        self.marker.write_text(json.dumps({'format':1,'status':'development-only',
                                           'directory':'/different','source_commit':'a'*40}))
        self.marker.chmod(0o600)
        with self.assertRaises(ValueError):
            render(self.root,'user')

    def test_symlink_and_unit_syntax_path_refused(self):
        for name in ('link','unsafe%h','unsafe$HOME','unsafe\nline'):
            path = self.root.parent/name
            path.symlink_to(self.root)
            with self.assertRaises(ValueError):
                render(path,'user')

    def test_unsafe_secrets_rejected_without_reading_values(self):
        secrets = self.root/'config/.env'
        secrets.chmod(0o644)
        with self.assertRaises(ValueError):
            render(self.root,'user')
        secrets.chmod(0o400)
        self.assertNotIn('PRIVATE-SECRET',render(self.root,'user'))

    def test_cli_only_renders_no_state(self):
        out,err = io.StringIO(),io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            self.assertEqual(main(['--directory',str(self.root),'--mode','user']),0)
        self.assertIn('[Service]',out.getvalue())
        self.assertEqual(err.getvalue(),'')
        for name in ('data','media','logs','backups'):
            self.assertEqual(list((self.root/name).iterdir()),[])
