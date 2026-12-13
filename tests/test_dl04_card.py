"""Read-only inventory of synthetic JPEG, log, SQLite and opaque card fixtures."""
import io
import json
import os
import sqlite3
import struct
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from PIL import Image

from tools import dl04_card as card
from tools import dl04_field as field

T = 1767225600


class CardTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.source = self.home / 'card'
        self.root = self.home / 'run'
        self.source.mkdir()
        self.root.mkdir(mode=0o700)
        self.data = {'format': 1, 'mode': 'live', 'status': 'network_finished',
                     'clock_stable': True, 'windows': [{'label': 'motion_1', 'start': T, 'end': T + 30}],
                     'photos': [{'alias': 1, 'stamp': T + 10, 'conflict': False}]}
        (self.root / 'timeline.private.json').write_text(json.dumps(self.data))
        image = io.BytesIO()
        Image.new('RGB', (32, 16)).save(image, 'JPEG')
        self.image = image.getvalue()
        self.photo = self.source / '20260101_000010_000_65535_PH.jpg'
        self.photo.write_bytes(self.image)

    def inspect(self):
        return card.review(self.source, self.root, self.data, copy=True)

    def test_jpeg_and_log_markers_and_binary_twins_are_private(self):
        payload = b'fixture' + struct.pack('<I', T + 10)
        for suffix in ('.db', '.dup'):
            (self.source / ('test' + suffix)).write_bytes(payload)
        (self.source / 'camera.log').write_text('2026-01-01 00:00:10 PIR very-private-line\nexpired\nrelay\n')
        before = {p: p.read_bytes() for p in self.source.iterdir()}
        summary = self.inspect()
        self.assertEqual(summary['files_by_kind'], {'database': 2, 'jpeg': 1, 'log': 1})
        self.assertEqual(summary['identical_database_groups'], 1)
        self.assertEqual(summary['databases_with_epoch_candidates'], 2)
        self.assertEqual(summary['log_marker_counts'], {'motion_1_pir': 1, 'unknown_time_relay': 1})
        self.assertEqual(summary['provisional_comparison'], {'time_candidate': 1})
        inventory, = self.root.glob('review-*/inventory.private.json')
        files = json.loads(inventory.read_text())['files']
        image, = [f for f in files if f['kind'] == 'jpeg']
        self.assertEqual((image['width'], image['height']), (32, 16))
        self.assertEqual(image['candidate_aliases'], [1])
        for private in (self.photo.name, image['md5'], image['sha256'], 'camera.log', 'very-private-line'):
            self.assertNotIn(private, json.dumps(summary))
        self.assertNotIn('very-private-line', inventory.read_text())
        self.assertEqual(before, {p: p.read_bytes() for p in self.source.iterdir()})
        self.assertEqual(inventory.stat().st_mode & 0o777, 0o600)

    def test_older_photos_do_not_consume_the_test_budget_or_hide_log_and_index(self):
        (self.source / '20250101_000010.jpg').write_bytes(self.image)
        (self.source / 'camera.log').write_bytes(b'PIR')
        (self.source / 'small.db').write_bytes(b'data')
        with patch.object(card, '_BUDGET', len(self.image) + 7):
            summary = self.inspect()
        self.assertEqual(summary['files_by_kind'], {'database': 1, 'jpeg': 1, 'log': 1})
        self.assertEqual(summary['skipped'], {'outside_time_range': 1})

    def test_sqlite_inspection_is_memory_only_and_skips_unmerged_sidecars(self):
        file = self.source / 'small.db'
        with closing(sqlite3.connect(file)) as db:
            db.execute('create table private_name(secret)')
            db.execute("insert into private_name values ('private-content')")
            db.commit()
        raw = file.read_bytes()
        (self.source / 'unmerged.sqlite').write_bytes(raw)
        (self.source / 'unmerged.sqlite-wal').write_bytes(b'wal')
        summary = self.inspect()
        self.assertEqual(summary['sqlite_headers'], 2)
        inventory, = self.root.glob('review-*/inventory.private.json')
        records = {f['path']: f for f in json.loads(inventory.read_text())['files']}
        if hasattr(sqlite3.Connection, 'deserialize'):
            self.assertEqual(records['small.db']['tables'], 1)
        self.assertNotIn('tables', records['unmerged.sqlite'])
        self.assertNotIn('private_name', inventory.read_text())
        self.assertNotIn('private-content', inventory.read_text())
        self.assertEqual(file.read_bytes(), raw)

    def test_multiple_candidates_in_either_direction_stay_ambiguous(self):
        self.data['photos'].append({'alias': 2, 'stamp': T + 10, 'conflict': False})
        self.assertEqual(self.inspect()['provisional_comparison'], {'ambiguous': 1})
        self.data['photos'].pop()
        (self.source / '20260101_000011_500.jpg').write_bytes(self.image)
        self.assertEqual(self.inspect()['provisional_comparison'], {'ambiguous': 2})
        self.assertEqual(len(list(self.root.glob('review-*'))), 2)

    def test_unrecognized_times_corrupt_images_and_clock_jump_are_unresolved(self):
        (self.source / 'unknown.jpeg').write_bytes(self.image)
        (self.source / '20260101_000015.jpg').write_bytes(b'bad')
        self.data['clock_stable'] = False
        self.assertEqual(self.inspect()['provisional_comparison'], {'unresolved': 3})

    def test_dst_fold_and_gap_do_not_fabricate_unique_matches(self):
        zone = ZoneInfo('Europe/Berlin')
        self.assertEqual(len(card._times('20261025_023000', zone)), 2)
        self.assertEqual(card._times('20260329_023000', zone), [])
        self.assertEqual(card._times('20260230_023000', zone), [])

    def test_read_only_mount_required_for_card_and_output_must_be_separate(self):
        with self.assertRaises(ValueError):
            card.review(self.source, self.root, self.data, copy=False)
        with self.assertRaises(ValueError):
            card.review(self.home, self.root, self.data, copy=True)
        self.assertFalse(list(self.root.glob('review-*')))

    def test_symlinks_special_files_and_size_limits(self):
        other = self.home / 'outside.db'
        other.write_bytes(b'secret')
        (self.source / 'link.db').symlink_to(other)
        os.mkfifo(self.source / 'pipe.db')
        with patch.object(card, '_LIMIT', 5):
            result = self.inspect()
        self.assertEqual(result['files_by_kind'], {})
        self.assertEqual(result['skipped'], {'nonregular': 2, 'size_limit': 1})

    def test_offline_review_defers_card_access_until_off_confirmation(self):
        with (patch('builtins.input', side_effect=['', 'off', str(self.source), 'copy', '']),
              patch('builtins.print'), patch.object(field, 'read_secret_values', side_effect=AssertionError)):
            self.assertEqual(field.main(['--card', str(self.root)]), 0)
            self.assertFalse(list(self.root.glob('review-*')))
            self.assertEqual(field.main(['--card', str(self.root)]), 0)
        self.assertTrue(list(self.root.glob('review-*/card-summary.json')))
