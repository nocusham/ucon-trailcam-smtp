"""Full backups of the new install layout; real SQLite, synthetic state only."""
from contextlib import closing
import fcntl
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

from deploy.schema_compatibility import DDL, check_backup_schema
from deploy.state_backup import (BackupError, create_installation_backup,
                                 locked_installation_backup, verify_backup, rehearse)
from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.camera_telemetry import init_telemetry
from ucon_trailcam_smtp.download_retry import init_retry
from ucon_trailcam_smtp.queue_download import batch_lock


class InstallationBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / 'install with spaces'
        self.root.mkdir(mode=0o700)
        for name in ('config','data','media','logs','backups','.venv'):
            (self.root/name).mkdir(mode=0o700)
        (self.root/'.venv/bin').mkdir(mode=0o700)
        (self.root/'.venv/bin/python').symlink_to(Path(sys.executable).resolve())
        (self.root/'.venv/pyvenv.cfg').write_text('fixture')
        for name, contents in (('config/config.toml','# synthetic config'),
                               ('config/.env','FIXTURE=synthetic'),
                               ('install-info.json',json.dumps({
                                   'format':1,'status':'development-only',
                                   'source_commit':'a'*40,'directory':str(self.root)}))):
            path = self.root/name
            path.write_text(contents)
            path.chmod(0o600)
        self.queue = self.root/'data/events.sqlite3'
        self.original = self.root/'media/image.jpg'
        self.original.write_bytes(b'original')
        self.original.chmod(0o600)
        self.destination = self.root/'backups/manual-fixture'
        with closing(open_queue(self.queue)) as db:
            init_intake(db,['fixture'],100)
            init_telemetry(db)
            init_retry(db)
            with db:
                db.execute(DDL['downloads'])
                db.execute(DDL['deliveries'])
                db.execute("INSERT INTO events VALUES (?,?,?,?,?)",
                           ('fixture','photo',100,'{"type":1}','sent'))
                db.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?)',
                           ('fixture','photo',100,str(self.original),
                            hashlib.sha256(b'original').hexdigest(),8,2,2))
                db.execute("INSERT INTO deliveries (camera_uid,itemid,message_id,started_utc,accepted_utc) VALUES (?,?,?,?,?)",
                           ('fixture','photo','fixture-message',120,123))
        self.queue.chmod(0o600)
        with batch_lock(self.queue):
            pass

    def create(self):
        return create_installation_backup(self.root,self.destination)

    def test_split_layout_and_verified_schema(self):
        before = self.queue.read_bytes()
        self.assertEqual(self.create(),{'sent':1})
        manifest = verify_backup(self.destination)
        self.assertEqual(manifest['original_media'],str(self.root/'media'))
        self.assertEqual((self.destination/'state/media/image.jpg').read_bytes(),b'original')
        self.assertEqual(check_backup_schema(self.destination)['schema_contract'],1)
        self.assertEqual(self.queue.read_bytes(),before)
        self.assertNotIn('install-info.json',manifest['files'])
        self.assertEqual((self.destination/'config/.env').stat().st_mode & 0o777,0o600)
        with closing(sqlite3.connect(self.destination/'state/events.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(),(123,))

    def test_existing_backup_and_other_manual_backup_untouched(self):
        other = self.root/'backups/other'
        other.mkdir(mode=0o700)
        (other/'keep').write_text('manual')
        self.create()
        with self.assertRaises(BackupError):
            self.create()
        self.assertEqual((other/'keep').read_text(),'manual')
        self.assertEqual(verify_backup(self.destination)['event_counts'],{'sent':1})

    def test_lock_excludes_backup_and_is_retained_until_exit(self):
        with batch_lock(self.queue):
            with self.assertRaises(BackupError):
                self.create()
        self.assertFalse(self.destination.exists())
        with locked_installation_backup(self.root,self.destination) as counts:
            self.assertEqual(counts,{'sent':1})
            with self.assertRaises(BlockingIOError):
                with batch_lock(self.queue):
                    pass
        with batch_lock(self.queue):
            pass

    def test_schema_mismatch_no_verified_manifest(self):
        with closing(sqlite3.connect(self.queue)) as db, db:
            db.execute('CREATE TABLE unexpected(value)')
        with self.assertRaisesRegex(BackupError,'queue tables'):
            self.create()
        self.assertFalse((self.destination/'manifest.json').exists())

    def test_inert_rehearsal_preserves_latest_source_state(self):
        self.create()
        with closing(sqlite3.connect(self.queue)) as db, db:
            db.execute('UPDATE deliveries SET accepted_utc=456')
        destination = self.root/'backups/rehearsal'
        self.assertEqual(rehearse(self.destination,destination),{'sent':1})
        with closing(sqlite3.connect(self.queue)) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(),(456,))
        with closing(sqlite3.connect(destination/'events.sqlite3.inert')) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(),(123,))
        self.assertFalse((destination/'config').exists())
        self.assertFalse((destination/'events.sqlite3').exists())

    def test_refuses_partial_install_and_overlapping_destination(self):
        with self.assertRaises(BackupError):
            create_installation_backup(self.root,self.root/'media/backup')
        self.assertFalse((self.root/'media/backup').exists())
        (self.root/'install-info.json').unlink()
        with self.assertRaises(FileNotFoundError):
            self.create()
        self.assertFalse(self.destination.exists())

    def test_missing_database_never_initialized_by_backup(self):
        self.queue.unlink()
        with self.assertRaises(FileNotFoundError):
            self.create()
        self.assertFalse(self.queue.exists())
        self.assertFalse(self.destination.exists())

    def test_private_external_destination_supported(self):
        external = self.root.parent/'external'
        external.mkdir(mode=0o700)
        target = external/'manual'
        self.assertEqual(create_installation_backup(self.root,target),{'sent':1})
        self.assertEqual(verify_backup(target)['event_counts'],{'sent':1})
