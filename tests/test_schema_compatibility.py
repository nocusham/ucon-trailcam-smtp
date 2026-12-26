"""Use real runtime startup DDL and synthetic optional-table catalog entries."""
import ast
from pathlib import Path
import sqlite3
import tempfile
import unittest

from deploy.schema_compatibility import DDL, REQUIRED, check_schema, check_backup_schema
from deploy.state_backup import BackupError, check_routes, create_backup, rehearse, verify_backup
from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.camera_telemetry import init_telemetry
from ucon_trailcam_smtp.download_retry import init_retry


class SchemaCompatibilityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = open_queue(self.root / 'fixture.sqlite3')
        self.addCleanup(self.db.close)
        init_intake(self.db, ['ucon:fixture', 'ubox:fixture'], 100)
        init_telemetry(self.db)
        init_retry(self.db)

    def test_contract_matches_all_literal_runtime_ddl(self):
        package = Path(__file__).resolve().parents[1] / 'src/ucon_trailcam_smtp'
        definitions = {}
        for path in sorted(package.glob('*.py')):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                    continue
                sql = node.value
                if sql.startswith('CREATE TABLE IF NOT EXISTS '):
                    name = sql.split()[5]
                    self.assertNotIn(name, definitions)
                    definitions[name] = sql
        self.assertEqual(definitions, DDL)

    def test_verified_backup_schema(self):
        config = self.root / 'config'
        state = self.root / 'state'
        destination = self.root / 'backup'
        config.mkdir(mode=0o700)
        state.mkdir(mode=0o700)
        (state / 'media').mkdir(mode=0o700)
        (config / 'config.toml').write_text('# fixture\n')
        (config / '.env').write_text('FIXTURE=synthetic\n')
        for name in ('config.toml', '.env'):
            (config / name).chmod(0o600)
        (state / 'events.sqlite3').write_bytes(self.db.serialize())
        (state / 'events.sqlite3').chmod(0o600)
        (state / 'events.sqlite3.lock').touch(mode=0o600)
        create_backup(config, state, destination)
        self.assertEqual(check_backup_schema(destination),
                         {'schema_contract': 4, 'tables': 24})
        verify_backup(destination)
        rehearse(destination, self.root / 'rehearsal')
        (destination / 'config/config.toml').write_text('# changed\n')
        with self.assertRaisesRegex(BackupError, 'digest mismatch'):
            check_backup_schema(destination)

    def test_actual_startup_schema(self):
        before = self.db.serialize()
        self.assertEqual(check_schema(self.db), {'schema_contract': 4, 'tables': 24})
        self.assertEqual(self.db.serialize(), before)

    def test_every_table_is_required(self):
        self.assertEqual(REQUIRED, set(DDL))
        self.assertEqual(check_schema(self.db)['tables'], 24)

    def test_legacy_versions_are_rejected_by_both_readers(self):
        from ucon_trailcam_smtp.queue_schema import validate
        for version in (0, 2, 3):
            with self.subTest(version=version):
                self.db.execute(f'PRAGMA user_version={version}')
                with self.assertRaisesRegex(ValueError, 'schema version'):
                    validate(self.db)
                with self.assertRaisesRegex(BackupError, 'schema version'):
                    check_schema(self.db)

    def test_ubox_constraints_and_backup_validation(self):
        db = self.db
        for assignment in ("camera_uid='ucon:fixture'", "camera_uid='ubox:'", 'more_clips=2'):
            with self.subTest(assignment=assignment), self.assertRaises(sqlite3.IntegrityError), db:
                db.execute('UPDATE ubox_intake SET ' + assignment)
        for assignment in ("camera_uid='ubox: bad'", 'start_utc=0', 'last_scan_utc=-1',
                           "last_scan_utc='bad'", 'failures=-1', 'failures=1.5', 'next_due=-1',
                           "next_due='bad'"):
            with self.subTest(assignment=assignment), self.assertRaisesRegex(BackupError, 'UBox intake'), db:
                db.execute('UPDATE ubox_intake SET ' + assignment)
                check_routes(db)

    def test_missing_required_table(self):
        self.db.execute('DROP TABLE camera_telemetry')
        with self.assertRaisesRegex(BackupError, 'missing queue tables'):
            check_schema(self.db)

    def test_unknown_table(self):
        self.db.execute('CREATE TABLE unknown(x)')
        with self.assertRaisesRegex(BackupError, 'queue tables'):
            check_schema(self.db)

    def test_changed_column(self):
        self.db.execute('ALTER TABLE events ADD COLUMN unexpected TEXT')
        with self.assertRaisesRegex(BackupError, 'schema differs'):
            check_schema(self.db)

    def test_unexpected_index_view_and_trigger(self):
        for create, drop in (
            ('CREATE INDEX extra ON events(state)', 'DROP INDEX extra'),
            ('CREATE VIEW extra AS SELECT * FROM events', 'DROP VIEW extra'),
            ('CREATE TRIGGER extra AFTER INSERT ON events BEGIN SELECT 1; END',
             'DROP TRIGGER extra'),
        ):
            with self.subTest(create=create):
                self.db.execute(create)
                with self.assertRaisesRegex(BackupError, 'schema differs'):
                    check_schema(self.db)
                self.db.execute(drop)

    def test_version_and_application_id(self):
        for pragma in ('user_version', 'application_id'):
            self.db.execute(f'PRAGMA {pragma}=1')
            with self.assertRaisesRegex(BackupError, 'version or application ID'):
                check_schema(self.db)
            self.db.execute(f'PRAGMA {pragma}={4 if pragma == "user_version" else 0}')


if __name__ == '__main__':
    unittest.main()
