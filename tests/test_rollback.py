"""Rollback of a completed synthetic update; real state, mocked pip."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import patch

from deploy.rollback import rollback
from deploy.program_backup import read_info, verify_program, check_artifact
from deploy.state_backup import BackupError, verify_backup
from ucon_trailcam_smtp.queue_download import batch_lock
from tests import test_update_apply


class RollbackTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_update_apply.UpdateApplyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.run_apply()
        self.root,self.source = self.fixture.root,self.fixture.group
        self.queue,self.marker = self.fixture.queue,self.fixture.marker
        self.destination = self.root/'backups/update-rollback'
        self.current = self.root/'artifacts/current.zip'
        self.calls = []
        # A later SMTP acceptance and a subsequent config edit must survive.
        with closing(sqlite3.connect(self.queue)) as db, db:
            db.execute('UPDATE deliveries SET accepted_utc=789')
            db.execute('UPDATE delivery_marks SET accepted_utc=789')
            db.execute('UPDATE event_routes SET accepted_utc=789')
        (self.root/'config/config.toml').write_text('# later configuration')
        self.before = {p:p.read_bytes() for p in (self.queue,self.marker,self.current,
                       self.root/'config/config.toml',self.root/'config/.env',
                       self.fixture.fixture.original)}

    def installer(self,bundle,target,commit,digest):
        self.calls.append('install')
        return self.fixture.fixture.fake_install(bundle,target,commit,digest)

    def builder(self,root,work,*,runner):
        self.fixture.fixture.assert_locked()
        self.assertEqual(root,self.root)
        self.assertFalse(self.marker.exists())
        venv = root/'.venv'
        self.assertTrue((self.destination/'previous-venv/new-runtime').exists())
        (venv/'bin').mkdir(mode=0o700,parents=True)
        (venv/'bin/python').symlink_to(Path(sys.executable).resolve())
        (venv/'pyvenv.cfg').write_text('fixture')
        (venv/'rollback-runtime').write_text('old rebuilt')
        self.calls.append('build')

    def check(self,argv,*,cwd):
        self.fixture.fixture.assert_locked()
        self.assertIn(Path(argv[-1]),(self.destination/'state-backup',
                                     self.destination/'apply-state'))
        self.calls.append('check')

    def run_rollback(self,**kwargs):
        args = dict(root=self.root,source=self.source,destination=self.destination,
                    installer=self.installer,builder=self.builder,runner=self.check)
        args.update(kwargs)
        with patch('deploy.rollback.sys.version_info',(3,14,4)):
            return rollback(**args)

    def unchanged(self):
        for p,raw in self.before.items():
            self.assertEqual(p.read_bytes(),raw,p.name)

    def test_rollback_rebuilds_old_code_but_keeps_latest_state(self):
        result = self.run_rollback()
        self.assertEqual(result['source_commit'],'a'*40)
        self.assertEqual(self.calls,['install','check','check','build','check'])
        for p,raw in self.before.items():
            if p not in (self.marker,self.current):
                self.assertEqual(p.read_bytes(),raw,p.name)
        self.assertTrue((self.root/'.venv/rollback-runtime').exists())
        check_artifact(self.current,read_info(self.marker)[1])
        self.assertEqual(verify_program(self.destination/'program-backup')['source_commit'],'b'*40)
        self.assertEqual(verify_backup(self.destination/'apply-state')['event_counts'],{'sent':1})
        with closing(sqlite3.connect(self.destination/'apply-state/state/events.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(),(789,))
        self.assertTrue((self.source/'applied.json').exists())

    def test_partial_rollback_backup_explicit(self):
        self.run_rollback(include_media=False)
        self.assertEqual(verify_backup(self.destination/'apply-state',
                                      allow_without_media=True)['format'],2)

    def test_old_group_refused_after_successful_rollback(self):
        self.run_rollback()
        other = self.root/'backups/update-again'
        with self.assertRaisesRegex(BackupError,'immediately preceding'):
            self.run_rollback(destination=other)
        self.assertFalse(other.exists())

    def test_same_commit_different_install_generation_refused(self):
        info = json.loads(self.marker.read_text())
        info['installed_utc'] = 'different installation'
        self.marker.write_text(json.dumps(info))
        with self.assertRaisesRegex(BackupError,'immediately preceding'):
            self.run_rollback()
        self.assertFalse(self.destination.exists())

    def test_incomplete_or_failed_source_refused(self):
        marker = self.source/'applied.json'
        raw = marker.read_bytes()
        marker.unlink()
        with self.assertRaises(FileNotFoundError):
            self.run_rollback()
        marker.write_bytes(raw)
        marker.chmod(0o600)
        (self.source/'failed.json').touch(mode=0o600)
        with self.assertRaisesRegex(BackupError,'failed or interrupted'):
            self.run_rollback()
        self.assertFalse(self.destination.exists())
        self.unchanged()

    def test_tampered_original_artifact_refused(self):
        (self.source/'program-backup/bundle.zip').write_bytes(b'changed')
        with self.assertRaises(BackupError):
            self.run_rollback()
        self.assertFalse(self.destination.exists())
        self.unchanged()

    def test_busy_queue_no_program_change(self):
        with batch_lock(self.queue):
            with self.assertRaises(BackupError):
                self.run_rollback()
        self.assertFalse((self.destination/'prepared.json').exists())
        self.unchanged()

    def test_incompatible_current_state_stops_rollback(self):
        def fail(argv,*,cwd):
            self.check(argv,cwd=cwd)
            raise subprocess.CalledProcessError(1,argv)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_rollback(runner=fail)
        self.assertFalse((self.destination/'prepared.json').exists())
        self.unchanged()

    def test_failed_rebuild_restores_newer_program_without_state_restore(self):
        def fail(root,work,*,runner):
            self.builder(root,work,runner=runner)
            raise subprocess.CalledProcessError(1,['fixture'])
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_rollback(builder=fail)
        self.unchanged()
        self.assertTrue((self.root/'.venv/new-runtime').exists())
        self.assertFalse((self.destination/'applied.json').exists())
        self.assertEqual(json.loads((self.destination/'failed.json').read_text())['status'],
                         'previous-program-restored')
