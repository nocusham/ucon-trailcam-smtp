"""Synthetic uninstall tests; no live installations or systemd actions."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from deploy.uninstall import uninstall, main
from deploy.state_backup import BackupError
from deploy.systemd_unit import installation
from ucon_trailcam_smtp.queue_download import batch_lock
from tests import test_program_backup


class UninstallTests(unittest.TestCase):
    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('Run uninstall tests as ordinary user')
        fixture = test_program_backup.ProgramBackupTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root,self.queue,self.marker = fixture.root,fixture.state,fixture.marker
        self.queue.chmod(0o600)
        self.venv = self.root/'.venv'
        (self.venv/'pyvenv.cfg').chmod(0o600)
        self.runtime = self.venv/'runtime'
        self.runtime.write_text('dedicated code')
        self.runtime.chmod(0o600)
        with batch_lock(self.queue):
            pass
        for name in ('media/original.jpg','logs/service.log','backups/manual'):
            (self.root/name).write_text('preserve')
            (self.root/name).chmod(0o600)
        self.before = {p:p.read_bytes() for p in (
            self.queue,self.root/'config/config.toml',self.root/'config/.env',
            self.root/'media/original.jpg',self.root/'logs/service.log',
            self.root/'backups/manual',fixture.bundle,self.marker)}
        self.original_marker = self.marker.read_bytes()

    def unchanged(self):
        for path,raw in self.before.items():
            self.assertEqual(path.read_bytes(),raw,path.name)
        self.assertTrue(self.runtime.exists())

    def test_preview_no_changes(self):
        result = uninstall(self.root)
        self.assertEqual(result['status'],'preview')
        self.assertEqual(result['remove'],['.venv'])
        self.unchanged()
        self.assertFalse((self.root/'uninstalling.json').exists())

    def test_execute_preserves_all_data_and_archives_marker(self):
        result = uninstall(self.root,execute=True)
        self.assertEqual(result['status'],'uninstalled')
        self.assertFalse(self.venv.exists())
        self.assertFalse(self.marker.exists())
        self.assertEqual((self.root/'uninstalled-install-info.json').read_bytes(),self.original_marker)
        self.assertEqual(json.loads((self.root/'uninstalled.json').read_text()),result)
        for p,raw in self.before.items():
            if p != self.marker:
                self.assertEqual(p.read_bytes(),raw,p.name)
        self.assertTrue((self.root/'data/events.sqlite3.lock').exists())
        with self.assertRaises((OSError,ValueError)):
            installation(self.root,os.geteuid())
        with self.assertRaises((OSError,ValueError)):
            uninstall(self.root,execute=True)

    def test_never_started_empty_data_stays_empty(self):
        self.queue.unlink()
        (self.root/'data/events.sqlite3.lock').unlink()
        uninstall(self.root,execute=True)
        self.assertEqual(list((self.root/'data').iterdir()),[])

    def test_busy_queue_refused(self):
        with batch_lock(self.queue):
            with self.assertRaisesRegex(BackupError,'locked'):
                uninstall(self.root,execute=True)
        self.unchanged()

    def test_missing_lock_not_created_for_existing_queue(self):
        lock = self.root/'data/events.sqlite3.lock'
        lock.unlink()
        with self.assertRaises(FileNotFoundError):
            uninstall(self.root,execute=True)
        self.assertFalse(lock.exists())
        self.unchanged()

    def test_symlink_target_and_nested_mount_refused(self):
        link = self.root.parent/'alias'
        link.symlink_to(self.root)
        with self.assertRaises(ValueError):
            uninstall(link,execute=True)
        with patch('deploy.uninstall.mount_paths',return_value={self.venv/'bin'}):
            with self.assertRaisesRegex(BackupError,'Mount'):
                uninstall(self.root,execute=True)
        self.unchanged()

    def test_hardlink_and_unsafe_permissions_refused(self):
        alias = self.runtime.with_name('alias')
        alias.hardlink_to(self.runtime)
        with self.assertRaisesRegex(BackupError,'Unsafe virtual environment file'):
            uninstall(self.root,execute=True)
        alias.unlink()
        self.runtime.chmod(0o666)
        with self.assertRaisesRegex(BackupError,'permissions'):
            uninstall(self.root,execute=True)
        self.unchanged()

    def test_external_symlink_target_is_not_deleted(self):
        outside = self.root.parent/'external'
        outside.mkdir(mode=0o700)
        keep = outside/'keep'
        keep.write_text('outside')
        (self.venv/'external').symlink_to(outside)
        uninstall(self.root,execute=True)
        self.assertEqual(keep.read_text(),'outside')

    def test_tampered_artifact_refused(self):
        path = self.root/'artifacts/current.zip'
        path.write_bytes(b'changed')
        with self.assertRaisesRegex(BackupError,'SHA-256 mismatch'):
            uninstall(self.root,execute=True)
        self.assertTrue(self.runtime.exists())
        self.assertTrue(self.marker.exists())

    def test_root_internal_interpreter_and_existing_marker_refused(self):
        with patch('deploy.uninstall.os.geteuid',return_value=0):
            with self.assertRaisesRegex(BackupError,'non-root'):
                uninstall(self.root,execute=True)
        with patch('deploy.uninstall.sys.prefix',str(self.venv)):
            with self.assertRaisesRegex(BackupError,'outside'):
                uninstall(self.root,execute=True)
        (self.root/'uninstalling.json').touch(mode=0o600)
        with self.assertRaisesRegex(BackupError,'interruption'):
            uninstall(self.root,execute=True)
        self.unchanged()

    def test_interrupted_removal_retains_state_and_no_success_marker(self):
        def fail(path):
            self.assertEqual(path,self.root/'.uninstall-venv')
            with self.assertRaises(BlockingIOError):
                with batch_lock(self.queue):
                    pass
            raise OSError('fixture')
        with patch('deploy.uninstall.shutil.rmtree',side_effect=fail) as mocked:
            mocked.avoids_symlink_attacks = True
            with self.assertRaises(OSError):
                uninstall(self.root,execute=True)
        self.assertFalse(self.marker.exists())
        self.assertFalse((self.root/'uninstalled.json').exists())
        self.assertTrue((self.root/'.uninstall-venv/runtime').exists())
        self.assertTrue((self.root/'uninstalling.json').exists())
        for p,raw in self.before.items():
            if p != self.marker:
                self.assertEqual(p.read_bytes(),raw,p.name)

    def test_cli_preview_no_secret_output(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(main(['--directory',str(self.root)]),0)
        self.assertIn('Preview only',out.getvalue())
        self.assertNotIn('PRIVATE-SECRET',out.getvalue())
        self.unchanged()

    def purge(self,*,execute=True,**kw):
        args = dict(purge=True,execute=execute,
                    confirm_directory=str(self.root) if execute else None)
        args.update(kw)
        return uninstall(self.root,**args)

    def test_group_writable_queue_refused(self):
        self.queue.chmod(0o660)
        with self.assertRaisesRegex(BackupError,'operator-owned regular file'):
            uninstall(self.root,execute=True)
        self.unchanged()

    def test_purge_preview_and_exact_confirmation(self):
        result = self.purge(execute=False)
        self.assertEqual(result['remove'],[str(self.root)])
        self.assertEqual(result['status'],'preview')
        for confirmation in (None,str(self.root.parent),str(self.root)+'/'):
            with self.assertRaisesRegex(BackupError,'confirm-directory'):
                self.purge(confirm_directory=confirmation)
        self.unchanged()

    def test_full_purge_removes_everything_only_inside_target(self):
        outside = self.root.parent/'outside'
        outside.mkdir(mode=0o700)
        keep = outside/'keep'
        keep.write_text('external')
        (self.root/'media/external').symlink_to(outside)
        (self.root/'extra').write_text('also removed')
        (self.root/'extra').chmod(0o600)
        result = self.purge()
        self.assertEqual(result['status'],'purged')
        self.assertFalse(self.root.exists())
        self.assertFalse(Path(result['quarantine']).exists())
        self.assertEqual(keep.read_text(),'external')

    def test_purge_after_completed_keep_data_uninstall(self):
        uninstall(self.root,execute=True)
        self.assertEqual(self.purge(execute=False)['status'],'preview')
        self.purge()
        self.assertFalse(self.root.exists())

    def test_purge_busy_queue_and_missing_lock(self):
        with batch_lock(self.queue):
            with self.assertRaisesRegex(BackupError,'locked'):
                self.purge()
        lock = self.root/'data/events.sqlite3.lock'
        lock.unlink()
        with self.assertRaises(FileNotFoundError):
            self.purge()
        self.unchanged()

    def test_purge_mount_outside_venv_refused(self):
        with patch('deploy.uninstall.mount_paths',return_value={self.root/'media'}):
            with self.assertRaisesRegex(BackupError,'Mount'):
                self.purge()
        self.unchanged()

    def test_purge_hardlink_outside_venv_refused(self):
        alias = self.root.parent/'external-hardlink'
        alias.hardlink_to(self.root/'media/original.jpg')
        with self.assertRaisesRegex(BackupError,'Unsafe virtual environment file'):
            self.purge()
        self.unchanged()
        self.assertEqual(alias.read_text(),'preserve')

    def test_purge_refuses_unsafe_current_directory_and_home(self):
        with patch('deploy.uninstall.Path.cwd',return_value=self.root/'data'):
            with self.assertRaisesRegex(BackupError,'outside'):
                self.purge()
        with patch('deploy.uninstall.Path.home',return_value=self.root):
            with self.assertRaisesRegex(BackupError,'outside'):
                self.purge()
        self.unchanged()

    def test_purge_refuses_incomplete_previous_uninstall(self):
        uninstall(self.root,execute=True)
        (self.root/'uninstalled.json').unlink()
        with self.assertRaises(FileNotFoundError):
            self.purge()
        self.assertTrue(self.queue.exists())

    def test_interrupted_purge_retains_quarantine_and_lock(self):
        quarantine = self.root.with_name('.'+self.root.name+'.uninstall-purge')
        def fail(path):
            self.assertEqual(path,quarantine/'installation')
            with self.assertRaises(BlockingIOError):
                with batch_lock(path/'data/events.sqlite3'):
                    pass
            raise OSError('fixture')
        with patch('deploy.uninstall.shutil.rmtree',side_effect=fail) as mocked:
            mocked.avoids_symlink_attacks = True
            with self.assertRaises(OSError):
                self.purge()
        self.assertFalse(self.root.exists())
        self.assertTrue((quarantine/'installation/data/events.sqlite3').exists())
        self.assertTrue((quarantine/'installation/backups/manual').exists())

    def test_purge_cli_requires_confirmation(self):
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(['--directory',str(self.root),'--purge']),0)
        self.assertIn('WARNING',out.getvalue())
        self.assertEqual(main(['--directory',str(self.root),'--purge','--execute']),1)
        self.unchanged()
