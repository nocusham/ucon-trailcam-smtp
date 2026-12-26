"""Offline service retry logging for one native reservation."""
import asyncio
import io
import json
import sqlite3
import tempfile
import unittest
from tests.route_fixtures import initialize, seed_many
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from ucon_trailcam_smtp.download_retry import RetryPolicy, init_retry
from ucon_trailcam_smtp.health_alerts import AlertSettings
from ucon_trailcam_smtp.trailcam_service import download_one


class ServiceRetryLoggingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.now = 200 * 86400
        self.uid = 'PRIVATE-UID'
        self.queue_key = f'ucon:{self.uid}'
        self.ids = ['PRIVATE-ITEM-1', 'PRIVATE-ITEM-2']
        with self.db:
            initialize(self.db)
            seed_many(self.db, [
                (self.queue_key, ident, self.now-60+i, 'pending', json.dumps({'type':1}))
                for i,ident in enumerate(self.ids)])
        init_retry(self.db)
        self.args = SimpleNamespace(batch_limit=None, queue_db=root/'unused.sqlite3',
                                    output_dir=root/'unused-media')
        self.profile = SimpleNamespace(selected=lambda: [SimpleNamespace(route_name='primary')],
                                       provider='ucon', uid=self.uid, queue_key=self.queue_key,
                                       name='fixture', download_batch_limit=3, reader='native')
        self.devices = [{'device_uid':self.uid,'device_pwd':'PRIVATE-PASSWORD'}]
        self.policy = RetryPolicy()
        self.settings = AlertSettings(enabled=True)
        self.out, self.err = io.StringIO(), io.StringIO()

    def run_download(self, download):
        with (redirect_stdout(self.out), redirect_stderr(self.err),
              patch('ucon_trailcam_smtp.native_download.download_pending', side_effect=download),
              patch('ucon_trailcam_smtp.trailcam_service.time.time',return_value=self.now)):
            return asyncio.run(download_one(self.db,self.args,self.profile,self.devices,
                                            self.policy,self.settings))

    def reasons(self):
        prefix = 'Camera fixture: original retry scheduled; reason='
        return [line[len(prefix):-1] for line in self.out.getvalue().splitlines()
                if line.startswith(prefix)]

    def receipts(self):
        return self.db.execute('SELECT failures,next_due,reason FROM download_retries ORDER BY itemid').fetchall()

    def assert_private(self):
        self.assertNotIn('PRIVATE-',self.out.getvalue()+self.err.getvalue())
        self.assertEqual(self.err.getvalue(),'')
        self.assertEqual(self.out.getvalue().count('relay finished;'),1)

    def test_only_one_reserved_failure_logged_after_commit(self):
        def read(db, args, profile, device, ident, stamp, failed, **kwargs):
            self.assertEqual(ident, self.ids[0])
            failed(ident, 'missing')
            self.assertEqual(self.reasons(), [])
            return 1
        self.assertEqual(self.run_download(read), 1)
        self.assertEqual(self.reasons(), ['missing'])
        self.assertEqual(self.receipts(), [(1, self.now + 300, 'missing')])
        self.assert_private()

    def test_rejected_second_failure_is_not_logged(self):
        def read(db, args, profile, device, ident, stamp, failed, **kwargs):
            failed(ident, 'missing')
            failed(ident, 'missing')
        with self.assertRaises(ValueError):
            self.run_download(read)
        self.assertEqual(self.reasons(), ['missing'])
        self.assertEqual(self.receipts(), [(1, self.now + 300, 'missing')])
        self.assert_private()

    def test_unexpected_error_does_not_hide_committed_failure(self):
        def read(db, args, profile, device, ident, stamp, failed, **kwargs):
            failed(ident, 'download_timeout')
            raise RuntimeError('PRIVATE-ERROR')
        with self.assertRaises(RuntimeError):
            self.run_download(read)
        self.assertEqual(self.reasons(), ['download_timeout'])
        self.assert_private()

    def test_successful_read_does_not_log_retry(self):
        self.assertEqual(self.run_download(lambda *a, **k: 0), 0)
        self.assertEqual(self.reasons(), [])
        self.assert_private()
