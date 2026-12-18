import hashlib
import json
import os
import stat
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from io import BytesIO
from ucon_trailcam_smtp.queue_download import batch_lock, store_download


def validate(data):
    with Image.open(BytesIO(data)) as im:
        im.verify()
    with Image.open(BytesIO(data)) as im:
        im.load()
        return im.format.lower().replace('jpeg', 'jpg'), *im.size


class StorageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root / 'events.sqlite3'
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('CREATE TABLE events(camera_uid TEXT,itemid TEXT,et_utc INTEGER,state TEXT,metadata_json TEXT)')
            db.executemany('INSERT INTO events VALUES (?,?,?,?,?)', [
                ('own', 'a', 100, 'pending', json.dumps({'type': 1})),
                ('own', 'b', 200, 'pending', json.dumps({'type': 1})),
                ('own', 'c', 300, 'pending', json.dumps({'type': 2})),
                ('other', 'a', 100, 'pending', json.dumps({'type': 1}))])
        buf = BytesIO()
        Image.new('RGB', (12, 8)).save(buf, 'JPEG')
        self.original = buf.getvalue()
        self.expected = (hashlib.sha256(self.original).hexdigest(), len(self.original), 12, 8)

    def store(self, ident='a', stamp=100, data=None):
        def write(folder):
            dest = folder / 'original.jpg'
            dest.write_bytes(self.original if data is None else data)
            return dest
        return store_download(self.db, 'own', ident, stamp, stamp, self.root / 'media',
                              write, validate, expected=self.expected)

    def states(self):
        with closing(sqlite3.connect(self.db)) as db:
            return [r[0] for r in db.execute("SELECT state FROM events WHERE camera_uid='own' ORDER BY et_utc")]

    def test_repeat_commit_refused_and_first_receipt_preserved(self):
        self.assertEqual(self.store(), self.expected)
        with self.assertRaisesRegex(ValueError, 'Queue entry changed'):
            self.store()
        with closing(sqlite3.connect(self.db)) as db:
            path, = db.execute('SELECT path FROM downloads').fetchall()
            self.assertEqual(Path(path[0]).read_bytes(), self.original)
        self.assertEqual(self.states(), ['downloaded', 'pending', 'pending'])

    def test_new_managed_directories_private_with_group_umask(self):
        old = os.umask(0o002)
        try:
            self.assertEqual(self.store(), self.expected)
        finally:
            os.umask(old)
        with closing(sqlite3.connect(self.db)) as db:
            path, = db.execute('SELECT path FROM downloads').fetchone()
        for directory in Path(path).parents[:3]:
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)

    def test_bad_second_file_keeps_first_and_leaves_attempt(self):
        self.store()
        buf = BytesIO()
        Image.new('RGB', (20, 10)).save(buf, 'JPEG')
        with self.assertRaisesRegex(ValueError, 'Stored bytes differ'):
            self.store('b', 200, buf.getvalue())
        self.assertEqual(self.states(), ['downloaded', 'pending', 'pending'])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute('SELECT itemid FROM download_attempts').fetchall(), [('b',)])
        self.store('b', 200)
        with closing(sqlite3.connect(self.db)) as db:
            paths = [Path(p) for p, in db.execute('SELECT path FROM downloads')]
            self.assertEqual(len(set(paths)), 2)
            self.assertTrue(all(path.name == 'original.jpg' for path in paths))

    def test_exclusive_batch_lock(self):
        with batch_lock(self.db):
            with self.assertRaises(BlockingIOError):
                with batch_lock(self.db):
                    pass
        with batch_lock(self.db):
            pass

    def test_invalid_image_never_committed(self):
        with self.assertRaises(OSError):
            self.store(data=b'not a photo')
        self.assertEqual(self.states(), ['pending'] * 3)
        with closing(sqlite3.connect(self.db)) as db:
            attempt, = db.execute('SELECT path FROM download_attempts').fetchone()
            self.assertTrue(Path(attempt).is_dir())

    def test_interrupted_directory_sync_keeps_registered_attempt_without_receipt(self):
        with patch('ucon_trailcam_smtp.queue_download.sync_directories',
                   side_effect=OSError('fixture interrupted before durable directory entry')):
            with self.assertRaises(OSError):
                self.store()
        self.assertEqual(self.states(), ['pending'] * 3)
        with closing(sqlite3.connect(self.db)) as db:
            attempt, = db.execute('SELECT path FROM download_attempts').fetchone()
            self.assertTrue((Path(attempt) / 'original.jpg').is_file())
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='downloads'").fetchone())
        self.assertEqual(self.store(), self.expected)
        self.assertEqual(self.states(), ['downloaded', 'pending', 'pending'])
