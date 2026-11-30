"""Rotation of completed synthetic updates; no live state or network."""
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from deploy.backup_rotation import rotate, seal_group, verified_group
from deploy.program_backup import read_info
from deploy.state_backup import BackupError
from tests import test_update_apply


class BackupRotationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = test_update_apply.UpdateApplyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.root,self.group = self.fixture.root,self.fixture.group
        self.fixture.run_apply()
        self.backups = self.root/'backups'
        self.current = self.group
        self.assertTrue((self.current/'rotation.json').exists())
        self.raw = self.fixture.queue.read_bytes()

    def older(self,name,day,*,seal=True):
        group = self.backups/name
        shutil.copytree(self.current,group,symlinks=True)
        (group/'rotation.json').unlink()
        for filename in ('applied.json','applying.json'):
            path = group/filename
            data = json.loads(path.read_text())
            data['applied_utc'] = f'2025-01-{day:02d}T00:00:00+00:00'
            path.write_text(json.dumps(data))
        marker = group/'candidate/install-info.json'
        info = json.loads(marker.read_text())
        info['directory'] = str(group/'candidate')
        marker.write_text(json.dumps(info))
        if seal:
            seal_group(self.root,group)
        return group

    def run_rotate(self):
        # Simulate a new successful completion; existing seal is write-once.
        (self.current/'rotation.json').unlink()
        return rotate(self.root,self.current)

    def test_keep_current_and_two_newest_not_directory_names(self):
        oldest = self.older('update-z-old',1)
        middle = self.older('update-a-middle',2)
        newest = self.older('update-b-new',3)
        self.assertEqual(self.run_rotate(),(1,0))
        self.assertFalse(oldest.exists())
        for p in (self.current,middle,newest):
            verified_group(self.root,p)
        self.assertEqual(self.fixture.queue.read_bytes(),self.raw)

    def test_manual_failed_prepared_and_legacy_groups_untouched(self):
        manual = self.backups/'manual-keep'
        manual.mkdir(mode=0o700)
        (manual/'keep').write_text('manual')
        legacy = self.older('update-legacy',1,seal=False)
        failed = self.older('update-failed',2,seal=False)
        (failed/'failed.json').touch(mode=0o600)
        prepared = self.older('update-prepared',3,seal=False)
        (prepared/'applied.json').unlink()
        self.assertEqual(self.run_rotate(),(0,3))
        for p in (manual,legacy,failed,prepared):
            self.assertTrue(p.exists())

    def test_modified_sealed_groups_are_retained(self):
        changed = self.older('update-changed',1)
        (changed/'previous-venv/extra').write_text('operator data')
        other = self.older('update-other',2)
        (other/'program-backup/bundle.zip').write_bytes(b'changed')
        self.older('update-newer',3)
        self.older('update-newest',4)
        self.assertEqual(self.run_rotate(),(0,2))
        self.assertTrue((changed/'previous-venv/extra').exists())
        self.assertTrue(other.exists())

    def test_symlink_group_and_venv_link_never_followed(self):
        oldest = self.older('update-oldest',1,seal=False)
        outside = self.root.parent/'outside'
        outside.mkdir(mode=0o700)
        (outside/'keep').write_text('outside')
        (oldest/'previous-venv/external-link').symlink_to(outside)
        seal_group(self.root,oldest)
        (self.backups/'update-link').symlink_to(outside)
        self.older('update-middle',2)
        self.older('update-newest',3)
        self.assertEqual(self.run_rotate(),(1,1))
        self.assertFalse(oldest.exists())
        self.assertEqual((outside/'keep').read_text(),'outside')
        self.assertTrue((self.backups/'update-link').is_symlink())

    def test_hardlinked_or_mounted_tree_refused(self):
        group = self.older('update-unsafe',1,seal=False)
        file = group/'previous-venv/old-runtime'
        alias = file.with_name('alias')
        alias.hardlink_to(file)
        with self.assertRaisesRegex(BackupError,'Unsafe update file'):
            seal_group(self.root,group)
        alias.unlink()
        with patch('deploy.backup_rotation.mount_paths',return_value={group/'previous-venv'}):
            with self.assertRaises(BackupError):
                seal_group(self.root,group)
        self.assertTrue(group.exists())

    def test_current_generation_mismatch_prevents_removal(self):
        for i in range(1,4):
            self.older(f'update-old-{i}',i)
        info = read_info(self.fixture.marker)[1]
        info['installed_utc']='different'
        self.fixture.marker.write_text(json.dumps(info))
        with self.assertRaisesRegex(BackupError,'does not match'):
            self.run_rotate()
        self.assertEqual(len(list(self.backups.iterdir())),4)

    def test_rotation_failure_does_not_revert_applied_program(self):
        # Apply another fresh fixture while injecting post-commit failure.
        fixture = test_update_apply.UpdateApplyTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        err = io.StringIO()
        with patch('deploy.backup_rotation.rotate',side_effect=OSError('fixture')):
            with redirect_stderr(err):
                result = fixture.run_apply()
        self.assertEqual(result['source_commit'],'b'*40)
        self.assertTrue((fixture.group/'applied.json').exists())
        self.assertTrue((fixture.root/'.venv/new-runtime').exists())
        self.assertIn('rotation incomplete',err.getvalue())

    def test_failed_removal_quarantined_not_retried(self):
        oldest = self.older('update-oldest',1)
        self.older('update-middle',2)
        self.older('update-newest',3)
        with patch('deploy.backup_rotation.shutil.rmtree',side_effect=OSError('fixture')):
            with self.assertRaises(OSError):
                self.run_rotate()
        self.assertFalse(oldest.exists())
        quarantined = list(self.backups.glob('.rotation-*'))
        self.assertEqual(len(quarantined),1)
        self.assertEqual(self.run_rotate(),(0,0))
        self.assertTrue(quarantined[0].exists())

    def test_current_group_protected_even_when_clock_moves_backward(self):
        others = [self.older(f'update-clock-{i}',i,seal=False) for i in range(1,4)]
        for i,group in enumerate(others,1):
            for name in ('applied.json','applying.json'):
                path = group/name
                data = json.loads(path.read_text())
                data['applied_utc'] = f'2099-01-{i:02d}T00:00:00+00:00'
                path.write_text(json.dumps(data))
            seal_group(self.root,group)
        self.assertEqual(self.run_rotate(),(1,0))
        self.assertTrue(self.current.exists())
        self.assertFalse(others[0].exists())
        self.assertTrue(all(p.exists() for p in others[1:]))
