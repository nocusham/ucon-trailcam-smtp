"""Offline service retry logging with the real SDK output suppression scope."""
import asyncio
import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ucon_trailcam_smtp.download_retry import RetryPolicy, init_retry
from ucon_trailcam_smtp.h4_traffic import TrafficStats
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
        self.ids = ['PRIVATE-ITEM-1', 'PRIVATE-ITEM-2']
        with self.db:
            self.db.execute('CREATE TABLE events(camera_uid TEXT,itemid TEXT,et_utc INTEGER,state TEXT,metadata_json TEXT,PRIMARY KEY(camera_uid,itemid))')
            self.db.executemany('INSERT INTO events VALUES (?,?,?,?,?)', [
                (self.uid, ident, self.now-60+i, 'pending', json.dumps({'type':1}))
                for i,ident in enumerate(self.ids)])
        init_retry(self.db)
        self.args = SimpleNamespace(batch_limit=None, queue_db=root/'unused.sqlite3',
                                    output_dir=root/'unused-media')
        self.profile = SimpleNamespace(uid=self.uid,name='fixture',download_batch_limit=3,reader='sdk')
        self.devices = [{'device_uid':self.uid,'device_pwd':'PRIVATE-PASSWORD'}]
        self.policy = RetryPolicy()
        self.settings = AlertSettings(enabled=True)
        self.out, self.err = io.StringIO(), io.StringIO()
        self.session = MagicMock()
        self.session.traffic = TrafficStats(lambda: 'fixture')
        self.session.__enter__.return_value = self.session
        self.session.__exit__.return_value = False

    def run_download(self, download=None, listing_timeout=False):
        def listing(*args, **kwargs):
            print('PRIVATE-SDK-STDOUT')
            print('PRIVATE-SDK-STDERR',file=sys.stderr)
            if listing_timeout:
                raise TimeoutError('PRIVATE-ERROR')
            return []
        with (redirect_stdout(self.out), redirect_stderr(self.err),
              patch('ucon_trailcam_smtp.sdk_relay.DiagnosticRelay',return_value=self.session),
              patch('ucon_trailcam_smtp.queue_download.load_rows',return_value=[]),
              patch('ucon_trailcam_smtp.h4_events.list_events_staged',side_effect=listing),
              patch('ucon_trailcam_smtp.queue_download.download_batch',side_effect=download) as batch,
              patch('ucon_trailcam_smtp.trailcam_service.time.time',return_value=self.now)):
            try:
                return asyncio.run(download_one(self.db,self.args,self.profile,self.devices,
                                    self.policy,self.settings))
            finally:
                if listing_timeout:
                    batch.assert_not_called()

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

    def test_missing_and_ambiguous_are_logged_once_after_context(self):
        def batch(*args,on_failure,**kwargs):
            self.assertIsNot(sys.stdout,self.out)
            on_failure(self.ids[0],'missing')
            on_failure(self.ids[1],'ambiguous')
            self.assertEqual(self.reasons(),[])
            return 2
        self.assertEqual(self.run_download(batch),1)
        self.assertEqual(self.reasons(),['missing','ambiguous'])
        self.assertEqual(self.receipts(),[(1,self.now+300,'missing'),(1,self.now+300,'ambiguous')])
        self.assert_private()

    def test_listing_timeout_logs_each_committed_failure_once(self):
        self.assertEqual(self.run_download(listing_timeout=True),1)
        self.assertEqual(self.reasons(),['relay_timeout','relay_timeout'])
        self.assertEqual(self.receipts(),[(1,self.now+300,'relay_timeout')]*2)
        self.assertIn('stage=relay_or_list',self.out.getvalue())
        self.assert_private()

    def test_file_timeout_keeps_prior_failure_and_logs_timeout_once(self):
        def batch(*args,on_failure,**kwargs):
            on_failure(self.ids[0],'missing')
            on_failure(self.ids[1],'download_timeout')
            raise TimeoutError('PRIVATE-ERROR')
        self.assertEqual(self.run_download(batch),1)
        self.assertEqual(self.reasons(),['missing','download_timeout'])
        self.assertEqual(self.receipts(),[(1,self.now+300,'missing'),(1,self.now+300,'download_timeout')])
        self.assertIn('stage=file_transfer',self.out.getvalue())
        self.assert_private()

    def test_unexpected_exception_does_not_hide_prior_committed_failure(self):
        def batch(*args,on_failure,**kwargs):
            on_failure(self.ids[0],'missing')
            raise RuntimeError('PRIVATE-ERROR')
        with self.assertRaises(RuntimeError):
            self.run_download(batch)
        self.assertEqual(self.reasons(),['missing'])
        self.assertEqual(self.receipts(),[(1,self.now+300,'missing'),(0,self.now+300,None)])
        self.assert_private()

    def test_rejected_failure_is_not_logged_as_committed(self):
        def batch(*args,on_failure,**kwargs):
            on_failure(self.ids[0],'missing')
            on_failure(self.ids[0],'missing')
        with self.assertRaises(ValueError):
            self.run_download(batch)
        self.assertEqual(self.reasons(),['missing'])
        self.assertEqual(self.receipts(),[(1,self.now+300,'missing'),(0,self.now+300,None)])
        self.assert_private()

    def test_successful_batch_does_not_log_retry(self):
        def batch(*args,**kwargs):
            return 0
        self.assertEqual(self.run_download(batch),0)
        self.assertEqual(self.reasons(),[])
        self.assertEqual(self.receipts(),[(0,self.now+300,None)]*2)
        self.assert_private()
