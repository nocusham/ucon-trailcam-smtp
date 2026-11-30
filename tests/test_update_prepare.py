"""Offline update preparation, using synthetic bundles and real state backups."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
import zipfile

from deploy.install import install
from deploy.release_bundle import PAYLOAD, WHEEL, MANIFEST, fingerprint, write_entry
from deploy.state_backup import BackupError, verify_backup
from deploy.program_backup import verify_program
from deploy.update_prepare import prepare
from ucon_trailcam_smtp.queue_download import batch_lock
from tests import test_installation_backup


class UpdatePreparationTests(unittest.TestCase):
    def setUp(self):
        if os.geteuid() == 0:
            self.skipTest('Run update preparation tests as ordinary user')
        fixture = test_installation_backup.InstallationBackupTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.root,self.queue = fixture.root,fixture.queue
        self.original = fixture.original
        self.group = self.root/'backups/update-fixture'
        self.marker = self.root/'install-info.json'
        (self.root/'artifacts').mkdir(mode=0o700)
        self.current = self.root/'artifacts/current.zip'
        self.old_sha, wheel = self.bundle(self.current,'a'*40)
        info = json.loads(self.marker.read_text())
        info.update(bundle_sha256=self.old_sha,wheel_sha256=wheel,project_version='0.0.0.dev0')
        self.marker.write_text(json.dumps(info))
        self.new = self.root.parent/'new.zip'
        self.digest,_ = self.bundle(self.new,'b'*40)
        self.before = {p:p.read_bytes() for p in (self.marker,self.current,self.queue,
                      self.original,self.root/'config/config.toml',self.root/'config/.env')}
        self.calls = []

    def bundle(self,path,commit):
        payload = {name:('fixture '+commit).encode() for name in PAYLOAD}
        manifest = {'format':1,'status':'development-only','source_commit':commit,
                    'files':{name:fingerprint(value) for name,value in payload.items()}}
        with zipfile.ZipFile(path,'w') as archive:
            for name,value in payload.items():
                write_entry(archive,name,value)
            write_entry(archive,MANIFEST,json.dumps(manifest).encode())
        path.chmod(0o600)
        return hashlib.sha256(path.read_bytes()).hexdigest(),manifest['files'][WHEEL]['sha256']

    def fake_install(self,bundle,target,commit,digest):
        self.calls.append('install')
        self.assert_locked()
        def mock_runner(argv,*,cwd):
            if 'venv' in argv:
                venv = target/'.venv'
                (venv/'bin').mkdir(mode=0o700,parents=True)
                (venv/'bin/python').symlink_to(Path(sys.executable).resolve())
                (venv/'pyvenv.cfg').write_text('fixture')
        with patch('deploy.install.sys.version_info',(3,14,4)):
            return install(bundle,target,commit,digest,runner=mock_runner)

    def assert_locked(self):
        with self.assertRaises(BlockingIOError):
            with batch_lock(self.queue):
                pass

    def fake_check(self,argv,*,cwd):
        self.calls.append('check')
        self.assert_locked()
        self.assertEqual(Path(argv[0]),self.group/'candidate/.venv/bin/python')
        self.assertEqual(Path(argv[-1]),self.group/'state-backup')
        self.assertTrue((Path(argv[-2])/'deploy/config_compatibility.py').exists())
        self.assertFalse((self.group/'prepared.json').exists())

    def run_prepare(self,**kw):
        args = dict(root=self.root,bundle=self.new,commit='b'*40,digest=self.digest,
                    destination=self.group,installer=self.fake_install,runner=self.fake_check)
        args.update(kw)
        return prepare(**args)

    def unchanged(self):
        for path,raw in self.before.items():
            self.assertEqual(path.read_bytes(),raw,path.name)

    def test_prepare_full_keeps_active_files_and_lock(self):
        result = self.run_prepare()
        self.assertEqual(result['status'],'prepared-only')
        self.assertEqual(result['candidate_commit'],'b'*40)
        self.assertEqual(result['previous_commit'],'a'*40)
        self.assertEqual(json.loads((self.group/'prepared.json').read_text()),result)
        self.assertEqual(self.calls,['install','check'])
        self.assertEqual(verify_backup(self.group/'state-backup')['event_counts'],{'sent':1})
        self.assertEqual(verify_program(self.group/'program-backup')['source_commit'],'a'*40)
        self.unchanged()
        with batch_lock(self.queue):
            pass

    def test_partial_backup_opt_in(self):
        result = self.run_prepare(include_media=False)
        self.assertIs(result['media_included'],False)
        self.assertEqual(verify_backup(self.group/'state-backup',allow_without_media=True)['format'],2)
        self.unchanged()

    def test_bad_candidate_digest_leaves_no_group(self):
        with self.assertRaisesRegex(ValueError,'SHA-256 mismatch'):
            self.run_prepare(digest='0'*64)
        self.assertFalse(self.group.exists())
        self.assertEqual(self.calls,[])
        self.unchanged()

    def test_existing_group_and_same_commit_refused(self):
        with self.assertRaises(BackupError):
            self.run_prepare(commit='a'*40)
        self.group.mkdir(mode=0o700)
        sentinel = self.group/'keep'
        sentinel.write_text('manual')
        with self.assertRaises(BackupError):
            self.run_prepare()
        self.assertEqual(sentinel.read_text(),'manual')
        self.unchanged()

    def test_busy_queue_no_candidate(self):
        with batch_lock(self.queue):
            with self.assertRaises(BackupError):
                self.run_prepare()
        self.assertFalse((self.group/'candidate').exists())
        self.assertFalse((self.group/'prepared.json').exists())
        self.assertEqual(self.calls,[])
        self.unchanged()

    def test_candidate_install_failure_keeps_backups(self):
        def fail(*args):
            self.assert_locked()
            raise subprocess.CalledProcessError(1,['fixture'])
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_prepare(installer=fail)
        self.assertFalse((self.group/'prepared.json').exists())
        verify_backup(self.group/'state-backup')
        verify_program(self.group/'program-backup')
        self.unchanged()

    def test_incompatible_candidate_never_prepared(self):
        def fail(argv,*,cwd):
            self.fake_check(argv,cwd=cwd)
            raise subprocess.CalledProcessError(1,argv)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_prepare(runner=fail)
        self.assertFalse((self.group/'prepared.json').exists())
        self.unchanged()

    def test_invalid_group_path_refused(self):
        target = self.root/'media/update-fixture'
        with self.assertRaises(BackupError):
            self.run_prepare(destination=target)
        self.assertFalse(target.exists())
        self.unchanged()
