"""Synthetic backup fixtures; no service, network or private state access."""
from contextlib import closing
import fcntl
import hashlib
from pathlib import Path
import sqlite3
import tempfile
import unittest
from tests.route_fixtures import initialize, seed, ROUTE, snapshot
from unittest.mock import patch

from deploy.state_backup import BackupError, create_backup, verify_backup, rehearse


class StateBackupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root / 'config'
        self.state = self.root / 'state'
        self.media = self.state / 'media'
        self.config.mkdir(mode=0o700)
        self.state.mkdir(mode=0o700)
        self.media.mkdir(mode=0o700)
        (self.config / 'config.toml').write_text('# synthetic config\n')
        (self.config / 'config.toml').chmod(0o600)
        secret = self.config / '.env'
        secret.write_text('SYNTHETIC=fixture\n')
        secret.chmod(0o600)
        self.db = self.state / 'events.sqlite3'
        self.lock = self.state / 'events.sqlite3.lock'
        self.lock.touch(mode=0o600)
        self.original = self.media / 'image.jpg'
        self.original.write_bytes(b'synthetic original')
        self.original.chmod(0o600)
        self.db.touch(mode=0o600)
        with closing(sqlite3.connect(self.db)) as db, db:
            initialize(db)
            seed(db, 'ucon:synthetic', 'a', 100, 'sent', message_id='fixture-message')
            seed(db, 'ucon:synthetic', 'b', 110)
            db.execute("INSERT INTO cloud_runtime VALUES ('ucon',0,0)")
            db.execute("INSERT INTO cloud_cursors VALUES ('ucon:synthetic',100,200)")
            db.execute('INSERT INTO downloads VALUES (?,?,100,?,?,?,1,1)', (
                'ucon:synthetic','a',str(self.original),
                hashlib.sha256(self.original.read_bytes()).hexdigest(),
                self.original.stat().st_size))
        self.backup = self.root / 'backup'
        self.recovery = self.root / 'rehearsal'

    def create(self):
        return create_backup(self.config, self.state, self.backup)

    def test_backup_preserves_receipts_config_and_media(self):
        before = self.db.read_bytes()
        self.assertEqual(self.create(), {'pending':1,'sent':1})
        manifest = verify_backup(self.backup)
        self.assertEqual(manifest['event_counts'], {'pending':1,'sent':1})
        with closing(sqlite3.connect(self.backup / 'state/events.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(), (123,))
        self.assertEqual(self.db.read_bytes(), before)
        self.assertEqual((self.backup / 'config/.env').stat().st_mode & 0o777, 0o600)
        self.assertEqual((self.backup / 'state/media/image.jpg').read_bytes(), self.original.read_bytes())

    def test_backup_accepts_dedicated_mount_and_rejects_nested_mount(self):
        nested = self.media / 'external'
        nested.mkdir(mode=0o700)
        foreign = nested / 'photo.jpg'
        foreign.write_bytes(b'foreign fixture')
        foreign.chmod(0o600)
        with patch('deploy.state_backup.mount_paths', return_value={self.media, nested}):
            with self.assertRaisesRegex(BackupError, 'Nested mount'):
                self.create()
        self.assertFalse(self.backup.exists())
        self.assertEqual(foreign.read_bytes(), b'foreign fixture')
        with patch('deploy.state_backup.mount_paths', return_value={self.media}):
            self.assertEqual(self.create(), {'pending':1,'sent':1})
        self.assertEqual(foreign.read_bytes(), b'foreign fixture')

    def test_wal_committed_rows_are_in_snapshot(self):
        with closing(sqlite3.connect(self.db)) as db:
            db.execute('PRAGMA journal_mode=WAL')
            seed(db, 'ucon:synthetic', 'c', 120)
            db.commit()
            self.assertTrue(Path(str(self.db) + '-wal').exists())
            self.assertEqual(self.create(), {'pending':2,'sent':1})
        self.assertFalse((self.backup / 'state/events.sqlite3-wal').exists())

    def test_locked_queue_refuses_backup(self):
        with self.lock.open('rb') as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BackupError):
                self.create()
        self.assertFalse(self.backup.exists())

    def test_rehearsal_does_not_rewind_current_receipt_or_copy_secrets(self):
        self.create()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE deliveries SET accepted_utc=456')
        self.assertEqual(rehearse(self.backup,self.recovery), {'pending':1,'sent':1})
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(), (456,))
        with closing(sqlite3.connect(self.recovery / 'events.sqlite3.inert')) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchone(), (123,))
            self.assertEqual(db.execute('SELECT path FROM downloads').fetchone(), (str(self.original),))
        self.assertFalse((self.recovery / '.env').exists())
        self.assertFalse((self.recovery / 'config').exists())
        self.assertFalse((self.recovery / 'events.sqlite3').exists())

    def test_tampered_backup_refused_before_rehearsal(self):
        self.create()
        (self.backup / 'state/media/image.jpg').write_bytes(b'changed')
        with self.assertRaises(BackupError):
            rehearse(self.backup,self.recovery)
        self.assertFalse(self.recovery.exists())

    def test_extra_file_and_existing_destination_refused(self):
        self.create()
        with self.assertRaises(BackupError):
            self.create()
        (self.backup / 'extra').write_bytes(b'not in manifest')
        (self.backup / 'extra').chmod(0o600)
        with self.assertRaises(BackupError):
            verify_backup(self.backup)

    def test_missing_or_changed_original_prevents_manifest(self):
        self.original.write_bytes(b'changed')
        with self.assertRaises(BackupError):
            self.create()
        self.assertFalse((self.backup / 'manifest.json').exists())

    def test_symlink_media_refused(self):
        (self.media / 'alias').symlink_to(self.original)
        with self.assertRaises(BackupError):
            self.create()
        self.assertFalse((self.backup / 'manifest.json').exists())

    def test_explicit_cleanup_receipt_allows_absent_sent_original(self):
        self.original.unlink()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                INSERT INTO media_cleanup VALUES ('ucon:synthetic','a',200,18);
            """)
        self.assertEqual(self.create(), {'pending':1,'sent':1})
        self.assertEqual(rehearse(self.backup,self.recovery), {'pending':1,'sent':1})

    def test_pending_media_deletion_refuses_backup(self):
        self.original.unlink()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                INSERT INTO media_cleanup VALUES ('ucon:synthetic','a',0,18);
            """)
        with self.assertRaisesRegex(BackupError, 'Unfinished media deletion'):
            self.create()
        self.assertFalse((self.backup / 'manifest.json').exists())

    def test_expired_unsent_cleaned_original_backup(self):
        self.original.unlink()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                UPDATE events SET state='expired' WHERE itemid='a';
                UPDATE event_routes SET state='expired',accepted_utc=NULL WHERE itemid='a';
                DELETE FROM delivery_marks;
                DELETE FROM deliveries;
                DELETE FROM delivery_routes;
                INSERT INTO media_cleanup VALUES ('ucon:synthetic','a',200,18);
            """)
        self.assertEqual(self.create(), {'expired':1,'pending':1})
        self.assertEqual(verify_backup(self.backup)['event_counts'], {'expired':1,'pending':1})

    def test_retired_delivery_marker_backup(self):
        self.original.unlink()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                UPDATE events SET state='sent_history' WHERE itemid='a';
                DELETE FROM deliveries;
                DELETE FROM delivery_routes;
                DELETE FROM downloads;
            """)
        self.assertEqual(self.create(), {'pending':1,'sent_history':1})
        self.assertEqual(verify_backup(self.backup)['event_counts'], {'pending':1,'sent_history':1})

    def historical_fixture(self, accepted):
        from deploy.schema_compatibility import DDL
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute(DDL['historical_deliveries'])
            db.execute("UPDATE events SET state='sent_manual' WHERE itemid='a'")
            db.execute('DELETE FROM deliveries')
            db.execute('DELETE FROM delivery_routes')
            db.execute('INSERT INTO historical_deliveries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       ('ucon:synthetic','primary','a','fixture-manual',100,120,accepted,
                        '{"itemid":"a","et_utc":100,"type":1}',
                        str(self.root/'external-export.jpg'),'a'*64,18,snapshot(ROUTE, [('a',100)])))

    def test_historical_acceptance_backup_and_external_export_exclusion(self):
        self.historical_fixture(123)
        self.original.unlink()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript("""
                INSERT INTO media_cleanup VALUES ('ucon:synthetic','a',200,18);
            """)
        self.assertEqual(self.create(), {'pending':1,'sent_manual':1})
        self.assertEqual(verify_backup(self.backup)['event_counts'], {'pending':1,'sent_manual':1})
        self.assertFalse((self.backup/'state/media/external-export.jpg').exists())
        with closing(sqlite3.connect(self.backup/'state/events.sqlite3')) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM historical_deliveries').fetchone(), (123,))

    def test_historical_uncertain_backup_refused(self):
        self.historical_fixture(None)
        with self.assertRaisesRegex(BackupError,'Unresolved historical SMTP'):
            self.create()
        self.assertFalse((self.backup/'manifest.json').exists())

    def test_invalid_sd_timestamp_refused_even_without_media(self):
        from deploy.state_backup import check_state
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE downloads SET sd_time=sd_time+3')
        with self.assertRaisesRegex(BackupError, 'Invalid original receipt'):
            check_state(self.db, None, self.media)

    def test_inconsistent_delivery_receipt_refused(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('UPDATE deliveries SET accepted_utc=NULL')
        with self.assertRaises(BackupError):
            self.create()
        self.assertFalse((self.backup / 'manifest.json').exists())

    def test_overlapping_destination_refused(self):
        with self.assertRaises(BackupError):
            create_backup(self.config,self.state,self.state / 'backup')
        self.assertFalse((self.state / 'backup').exists())

    def test_uncertain_receipt_preserved(self):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE events SET state='uncertain' WHERE itemid='a'")
            db.execute("UPDATE event_routes SET state='uncertain',accepted_utc=NULL WHERE itemid='a'")
            db.execute("DELETE FROM delivery_marks")
            db.execute('UPDATE deliveries SET accepted_utc=NULL')
        self.assertEqual(self.create(), {'pending':1,'uncertain':1})
        self.assertEqual(rehearse(self.backup,self.recovery), {'pending':1,'uncertain':1})


if __name__ == '__main__':
    unittest.main()
