"""Offline installer contract; subprocesses are mocked, no dependency installs."""
import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import zipfile

from deploy.install import install, DIRECTORIES
from deploy.release_bundle import PAYLOAD, MANIFEST, WHEEL, fingerprint, write_entry


class InstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.target = self.root/'new install'
        self.bundle = self.root/'fixture.zip'
        self.commit = 'a'*40
        self.payload = {name:b'public fixture\n' for name in PAYLOAD}
        self.manifest = {'format':1,'status':'development-only','source_commit':self.commit,
                         'files':{name:fingerprint(data) for name,data in self.payload.items()}}
        with zipfile.ZipFile(self.bundle,'w') as archive:
            for name,data in self.payload.items():
                write_entry(archive,name,data)
            write_entry(archive,MANIFEST,json.dumps(self.manifest).encode())
        self.digest = hashlib.sha256(self.bundle.read_bytes()).hexdigest()
        self.commands = []
        self.addCleanup(patch.stopall)
        patch('deploy.install.os.geteuid',return_value=1000).start()
        patch('deploy.install.sys.version_info',(3,14,4)).start()

    def runner(self,argv,*,cwd):
        self.commands.append([str(x) for x in argv])
        self.assertFalse((self.target/'install-info.json').exists())
        self.assertNotEqual(cwd,self.target)

    def run_install(self,**kwargs):
        args = dict(bundle=self.bundle,target=self.target,commit=self.commit,
                    digest=self.digest,runner=self.runner)
        args.update(kwargs)
        return install(**args)

    def test_private_layout_and_completion_marker(self):
        before = os.umask(0o002)
        try:
            info = self.run_install()
            current = os.umask(0o002)
            self.assertEqual(current,0o002)
        finally:
            os.umask(before)
        self.assertEqual(stat.S_IMODE(self.target.stat().st_mode),0o700)
        for name in DIRECTORIES:
            self.assertEqual(stat.S_IMODE((self.target/name).stat().st_mode),0o700)
        for name in ('config/config.toml','config/.env','install-info.json'):
            self.assertEqual(stat.S_IMODE((self.target/name).stat().st_mode),0o600)
        self.assertEqual((self.target/'config/.env').read_bytes(),self.payload['config/.env.example'])
        self.assertEqual(json.loads((self.target/'install-info.json').read_text()),info)
        self.assertEqual(info['bundle_sha256'],self.digest)
        self.assertEqual(info['wheel_sha256'],self.manifest['files'][WHEEL]['sha256'])
        self.assertEqual(info['directory'],str(self.target))
        artifact = self.target/'artifacts/current.zip'
        self.assertEqual(artifact.read_bytes(),self.bundle.read_bytes())
        self.assertEqual(stat.S_IMODE(artifact.stat().st_mode),0o600)
        self.assertEqual(len(self.commands),6)
        self.assertIn('venv',self.commands[0])
        self.assertIn('--no-deps',self.commands[2])
        self.assertIn('check',self.commands[3])
        self.assertEqual(self.commands[-1],[str(self.target/'.venv/bin/ucon-trailcam-smtp'),'--help'])
        self.assertEqual(list((self.target/'data').iterdir()),[])

    def test_existing_directory_preserved(self):
        self.target.mkdir()
        sentinel = self.target/'existing'
        sentinel.write_text('keep')
        with self.assertRaises(FileExistsError):
            self.run_install()
        self.assertEqual(sentinel.read_text(),'keep')
        self.assertEqual(self.commands,[])

    def test_dangling_symlink_refused(self):
        self.target.symlink_to(self.root/'absent')
        with self.assertRaises(FileExistsError):
            self.run_install()
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(self.commands,[])

    def test_digest_mismatch_leaves_no_target(self):
        with self.assertRaisesRegex(ValueError,'SHA-256 mismatch'):
            self.run_install(digest='b'*64)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.commands,[])

    def test_wrong_commit_leaves_no_target(self):
        with self.assertRaisesRegex(ValueError,'commit mismatch'):
            self.run_install(commit='b'*40)
        self.assertFalse(self.target.exists())

    def test_manifest_mismatch_even_with_matching_archive_digest(self):
        with zipfile.ZipFile(self.bundle,'w') as archive:
            for name,data in self.payload.items():
                write_entry(archive,name,b'changed' if name==WHEEL else data)
            write_entry(archive,MANIFEST,json.dumps(self.manifest).encode())
        with self.assertRaisesRegex(ValueError,'file digest mismatch'):
            self.run_install(digest=hashlib.sha256(self.bundle.read_bytes()).hexdigest())
        self.assertFalse(self.target.exists())

    def test_root_refused_before_install(self):
        with patch('deploy.install.os.geteuid',return_value=0):
            with self.assertRaisesRegex(ValueError,'non-root'):
                self.run_install()
        self.assertFalse(self.target.exists())

    def test_failed_command_preserves_partial_directory_without_marker(self):
        def fail(argv,*,cwd):
            self.runner(argv,cwd=cwd)
            raise subprocess.CalledProcessError(1,argv)
        with self.assertRaises(subprocess.CalledProcessError):
            self.run_install(runner=fail)
        self.assertTrue((self.target/'config/.env').exists())
        self.assertFalse((self.target/'install-info.json').exists())
        self.assertEqual(len(self.commands),1)
        with self.assertRaises(FileExistsError):
            self.run_install()
