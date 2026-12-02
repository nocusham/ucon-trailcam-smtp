"""Synthetic code artifact snapshots; no pip, runtime activation or network."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
import zipfile

from deploy.program_backup import inspect_fresh, save_program, verify_program
from deploy.release_bundle import PAYLOAD, WHEEL, MANIFEST, fingerprint, write_entry
from deploy.state_backup import BackupError


class ProgramBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()/'installation with spaces'
        self.root.mkdir(mode=0o700)
        for name in ('config','data','media','logs','backups','artifacts','.venv'):
            (self.root/name).mkdir(mode=0o700)
        (self.root/'.venv/bin').mkdir(mode=0o700)
        (self.root/'.venv/bin/python').symlink_to(Path(sys.executable).resolve())
        (self.root/'.venv/pyvenv.cfg').write_text('fixture')
        self.bundle = self.root/'artifacts/current.zip'
        payload = {name:b'public fixture' for name in PAYLOAD}
        manifest = {'format':1,'status':'development-only','source_commit':'a'*40,
                    'files':{name:fingerprint(value) for name,value in payload.items()}}
        with zipfile.ZipFile(self.bundle,'w') as archive:
            for name,value in payload.items():
                write_entry(archive,name,value)
            write_entry(archive,MANIFEST,json.dumps(manifest).encode())
        self.bundle.chmod(0o600)
        self.info = {'format':1,'status':'development-only','source_commit':'a'*40,
                     'bundle_sha256':hashlib.sha256(self.bundle.read_bytes()).hexdigest(),
                     'wheel_sha256':manifest['files'][WHEEL]['sha256'],
                     'project_version':'0.0.0.dev0','directory':str(self.root)}
        self.marker = self.root/'install-info.json'
        for path,value in ((self.marker,json.dumps(self.info)),
                           (self.root/'config/config.toml','fixture'),
                           (self.root/'config/.env','PRIVATE-SECRET')):
            path.write_text(value)
            path.chmod(0o600)
        self.state = self.root/'data/events.sqlite3'
        self.state.write_bytes(b'latest state')
        self.destination = self.root/'backups/program-fixture'

    def save(self,**kw):
        return save_program(self.root,self.destination,**kw)

    def test_fresh_inspection_distinguishes_complete_state_and_remnants(self):
        with self.assertRaisesRegex(BackupError, 'contains state'):
            inspect_fresh(self.root)
        self.state.unlink()
        self.assertEqual(inspect_fresh(self.root), self.info)
        lock = self.state.with_suffix('.sqlite3.lock')
        lock.touch(mode=0o600)
        with self.assertRaisesRegex(BackupError, 'contains state'):
            inspect_fresh(self.root)
        lock.unlink()
        self.marker.unlink()
        with self.assertRaises(FileNotFoundError):
            inspect_fresh(self.root)

    def test_program_only_snapshot_and_independent_verification(self):
        original = self.bundle.read_bytes()
        self.assertEqual(self.save(),self.info)
        self.assertEqual({p.name for p in self.destination.iterdir()},
                         {'bundle.zip','install-info.json'})
        self.assertEqual((self.destination/'bundle.zip').read_bytes(),original)
        self.assertEqual((self.destination/'install-info.json').read_bytes(),self.marker.read_bytes())
        for path in self.destination.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
        self.assertEqual(self.state.read_bytes(),b'latest state')
        self.bundle.unlink()
        self.assertEqual(verify_program(self.destination),self.info)

    def test_existing_destination_refused(self):
        self.destination.mkdir(mode=0o700)
        sentinel = self.destination/'keep'
        sentinel.write_text('manual')
        with self.assertRaises(BackupError):
            self.save()
        self.assertEqual(sentinel.read_text(),'manual')

    def test_changed_bundle_rejected_before_destination(self):
        self.bundle.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError,'SHA-256 mismatch'):
            self.save()
        self.assertFalse(self.destination.exists())

    def test_wrong_wheel_digest_rejected(self):
        self.info['wheel_sha256'] = 'b'*64
        self.marker.write_text(json.dumps(self.info))
        with self.assertRaisesRegex(BackupError,'wheel SHA-256 mismatch'):
            self.save()
        self.assertFalse(self.destination.exists())

    def test_legacy_explicit_original_bundle(self):
        external = self.root.parent/'original.zip'
        self.bundle.rename(external)
        (self.root/'artifacts').rmdir()
        with self.assertRaises(FileNotFoundError):
            self.save()
        self.assertEqual(self.save(bundle=external),self.info)
        self.assertEqual(verify_program(self.destination),self.info)

    def test_unsafe_artifact_and_destination_refused(self):
        self.bundle.chmod(0o644)
        with self.assertRaises(ValueError):
            self.save()
        self.bundle.chmod(0o600)
        with self.assertRaises(BackupError):
            save_program(self.root,self.root/'data/backup')
        self.assertFalse((self.root/'data/backup').exists())

    def test_saved_artifact_tampering_and_extra_file_refused(self):
        self.save()
        artifact = self.destination/'bundle.zip'
        original = artifact.read_bytes()
        artifact.write_bytes(b'changed')
        with self.assertRaisesRegex(BackupError,'bundle SHA-256 mismatch'):
            verify_program(self.destination)
        artifact.write_bytes(original)
        (self.destination/'extra').touch()
        with self.assertRaisesRegex(BackupError,'layout'):
            verify_program(self.destination)
