"""Apply with real SQLite backups and mocked dependency installation."""
from contextlib import closing
import json
import multiprocessing
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

from deploy import maintenance
from deploy.recover import recover
from deploy.update_apply import apply, publish
from deploy.state_backup import BackupError
from deploy.program_backup import check_artifact, read_info
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.maintenance_guard import MaintenanceBlocked, require_startable
from ucon_trailcam_smtp.trailcam_service import main as service_main
from tests import test_update_prepare


class UpdateApplyTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_update_prepare.UpdatePreparationTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root,self.group = self.fixture.root,self.fixture.group
        self.queue,self.marker = self.fixture.queue,self.fixture.marker
        self.fixture.run_prepare()
        self.venv = self.root/'.venv'
        (self.venv/'old-runtime').write_text('previous')
        # Match a private installer venv even under an operator umask of 0002.
        (self.venv/'old-runtime').chmod(0o600)
        (self.venv/'pyvenv.cfg').chmod(0o600)
        self.calls = []

    def builder(self,root,work,*,runner):
        self.fixture.assert_locked()
        self.assertEqual(root,self.root)
        self.assertFalse(self.marker.exists())
        self.assertTrue((self.group/'previous-venv/old-runtime').exists())
        self.assertTrue((self.root/maintenance.MARKER).is_file())
        self.venv.mkdir(mode=0o700)
        (self.venv/'bin').mkdir(mode=0o700)
        (self.venv/'bin/python').symlink_to(Path(sys.executable).resolve())
        (self.venv/'pyvenv.cfg').write_text('fixture')
        (self.venv/'new-runtime').write_text('new')
        self.calls.append('build')

    def check(self,argv,*,cwd):
        self.fixture.assert_locked()
        self.assertEqual(Path(argv[-1]),self.group/'apply-state')
        self.assertTrue((Path(argv[-2])/'deploy/config_compatibility.py').exists())
        self.calls.append('check')

    def run_apply(self,**kw):
        args = dict(root=self.root,group=self.group,builder=self.builder,runner=self.check)
        args.update(kw)
        with patch('deploy.update_apply.sys.version_info',(3,14,4)):
            return apply(**args)

    def test_apply_preserves_latest_receipts_and_paths(self):
        with closing(sqlite3.connect(self.queue)) as db, db:
            db.execute('UPDATE deliveries SET accepted_utc=456')
            db.execute('UPDATE delivery_marks SET accepted_utc=456')
            db.execute('UPDATE event_routes SET accepted_utc=456')
        latest = self.queue.read_bytes()
        result = self.run_apply()
        self.assertEqual(result['source_commit'],'b'*40)
        self.assertEqual(self.calls,['check','build','check'])
        self.assertEqual(self.queue.read_bytes(),latest)
        with closing(sqlite3.connect(self.group/'apply-state/state/events.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(),(456,))
        self.assertEqual(json.loads((self.group/'applied.json').read_text()),result)
        self.assertFalse((self.root/maintenance.MARKER).exists())
        self.assertTrue((self.venv/'new-runtime').exists())
        self.assertTrue((self.group/'previous-venv/old-runtime').exists())
        info = read_info(self.marker)[1]
        self.assertEqual(info['directory'],str(self.root))
        check_artifact(self.fixture.current,info)
        for p in (self.fixture.original,self.root/'config/.env',self.root/'config/config.toml'):
            self.assertEqual(p.read_bytes(),self.fixture.before[p])

    def test_failed_final_build_restores_original_program(self):
        def fail(root,work,*,runner):
            self.builder(root,work,runner=runner)
            raise subprocess.CalledProcessError(1,['fixture'])
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_apply(builder=fail)
        self.fixture.unchanged()
        self.assertTrue((self.venv/'old-runtime').exists())
        self.assertTrue((self.group/'failed-venv/new-runtime').exists())
        self.assertFalse((self.group/'applied.json').exists())
        self.assertEqual(json.loads((self.group/'failed.json').read_text())['status'],
                         'previous-program-restored')

    def test_failed_final_check_restores_original_program(self):
        def fail(argv,*,cwd):
            self.check(argv,cwd=cwd)
            if Path(argv[0]) == self.venv/'bin/python':
                raise subprocess.CalledProcessError(1,argv)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_apply(runner=fail)
        self.fixture.unchanged()
        self.assertTrue((self.venv/'old-runtime').exists())

    def test_incompatible_queue_after_prepare_refused_before_switch(self):
        with closing(sqlite3.connect(self.queue)) as db, db:
            db.execute('PRAGMA user_version=1')
        self.fixture.before[self.queue] = self.queue.read_bytes()
        with self.assertRaisesRegex(BackupError, 'schema version'):
            self.run_apply()
        self.fixture.unchanged()
        self.assertEqual(self.calls, [])
        self.assertTrue((self.venv/'old-runtime').is_file())
        self.assertFalse((self.root/maintenance.MARKER).exists())
        self.assertFalse((self.group/'applying.json').exists())

    def test_current_check_failure_before_switch(self):
        def fail(argv,*,cwd):
            self.check(argv,cwd=cwd)
            raise subprocess.CalledProcessError(1,argv)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_apply(runner=fail)
        self.fixture.unchanged()
        self.assertFalse((self.group/'applying.json').exists())

    def test_busy_queue_refused(self):
        with batch_lock(self.queue):
            with self.assertRaises(BackupError):
                self.run_apply()
        self.fixture.unchanged()
        self.assertEqual(self.calls,[])

    def test_tampered_candidate_refused(self):
        (self.group/'candidate/artifacts/current.zip').write_bytes(b'changed')
        with self.assertRaises(BackupError):
            self.run_apply()
        self.fixture.unchanged()

    def test_stale_marker_refused(self):
        info = json.loads(self.marker.read_text())
        info['source_commit']='c'*40
        self.marker.write_text(json.dumps(info))
        with self.assertRaisesRegex(BackupError,'Stale'):
            self.run_apply()
        self.assertEqual(self.calls,[])

    def test_repeated_apply_refused(self):
        self.run_apply()
        with self.assertRaisesRegex(BackupError,'already used'):
            self.run_apply()

    def test_internal_interpreter_refused(self):
        with patch('deploy.update_apply.sys.prefix',str(self.venv)):
            with self.assertRaisesRegex(BackupError,'outside'):
                self.run_apply()
        self.fixture.unchanged()

    def test_failure_after_new_marker_restores_bundle_and_venv(self):
        def fail(path,data):
            publish(path,data)
            if path.name == 'applied.json':
                raise OSError('fixture after marker publication')
        with patch('deploy.update_apply.publish',side_effect=fail):
            with self.assertRaises(OSError):
                self.run_apply()
        self.fixture.unchanged()
        self.assertTrue((self.venv/'old-runtime').exists())
        self.assertFalse((self.group/'applied.json').exists())
        self.assertEqual(json.loads((self.group/'failed.json').read_text())['status'],
                         'previous-program-restored')

    def test_hard_interruption_blocks_worker_and_recovery_preserves_latest_evidence(self):
        with closing(sqlite3.connect(self.queue)) as db, db:
            db.execute('UPDATE deliveries SET accepted_utc=789')
            db.execute('UPDATE delivery_marks SET accepted_utc=789')
            db.execute('UPDATE event_routes SET accepted_utc=789')
        latest = self.queue.read_bytes()

        def interrupted(root, work, *, runner):
            self.builder(root, work, runner=runner)
            os.kill(os.getpid(), signal.SIGKILL)

        child = multiprocessing.get_context('fork').Process(
            target=self.run_apply, kwargs={'builder': interrupted})
        child.start()
        child.join(10)
        if child.is_alive():
            child.kill()
            child.join(5)
        self.assertEqual(child.exitcode, -signal.SIGKILL)
        self.assertTrue((self.root/maintenance.MARKER).is_file())
        self.assertFalse(self.marker.exists())
        config = self.root/'config/config.toml'
        with self.assertRaises(MaintenanceBlocked):
            require_startable(config, self.queue)
        with patch('ucon_trailcam_smtp.ucon_auth.read_credentials', side_effect=AssertionError) as credentials:
            self.assertEqual(service_main(['--config', str(config), '--queue-db', str(self.queue)]), 1)
            credentials.assert_not_called()
        verify_runtime = Mock()
        result = recover(self.root, self.group, runner=verify_runtime)
        self.assertEqual(result['source_commit'], 'a'*40)
        verify_runtime.assert_called_once()
        require_startable(config, self.queue)
        self.assertEqual(self.queue.read_bytes(), latest)
        self.assertTrue((self.venv/'old-runtime').is_file())
        self.assertTrue((self.group/'failed-venv/new-runtime').is_file())

    def test_verification_failure_after_publish_keeps_worker_blocked(self):
        with patch('deploy.update_apply.maintenance.finish', side_effect=OSError('fixture stop')):
            with self.assertRaises(OSError):
                self.run_apply()
        self.assertTrue((self.group/'applied.json').is_file())
        with self.assertRaises(subprocess.CalledProcessError):
            recover(self.root, self.group, runner=Mock(side_effect=subprocess.CalledProcessError(1, [])))
        self.assertTrue((self.root/maintenance.MARKER).is_file())
        recover(self.root, self.group, runner=Mock())
        self.assertFalse((self.root/maintenance.MARKER).exists())
        self.assertFalse((self.group/'applied.json').exists())
