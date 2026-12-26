"""End-to-end offline resolution, automatic guards, retention and verified backups."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from tests.route_fixtures import seed, ROUTE, ADDRESS, snapshot, ingest

from deploy.schema_compatibility import DDL, check_backup_schema
from deploy.state_backup import BackupError, create_backup, verify_backup, rehearse
from ucon_trailcam_smtp.camera_telemetry import init_telemetry
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.download_retry import init_retry
from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.history import local_events
from ucon_trailcam_smtp.history_receipts import (
    camera_uncertain, list_uncertain, reserve, resolve_uncertain, protected,
)
from ucon_trailcam_smtp.media_retention import cleanup, prune_metadata, parse_retention
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.queue_smtp import ready_rows, begin_delivery, DeliveryError
from ucon_trailcam_smtp.service_download import plan_download
from ucon_trailcam_smtp.smtp_retry import record_setup_failure, retry_due

DAY = 86400


class HistoryResolutionIntegrationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.config = self.root/'config'
        self.state = self.root/'state'
        self.media = self.state/'media'
        for path in (self.config,self.state,self.media):
            path.mkdir(mode=0o700)
        for name,contents in (('config.toml','# fixture'),('.env','FIXTURE=synthetic')):
            path = self.config/name
            path.write_text(contents,encoding='utf-8')
            path.chmod(0o600)
        self.queue = self.state/'events.sqlite3'
        self.db = open_queue(self.queue)
        self.addCleanup(self.db.close)
        self.now = 200*DAY
        self.stamp = self.now-20*DAY
        init_intake(self.db,['ucon:a'],self.stamp-1)
        init_telemetry(self.db)
        init_retry(self.db)
        self.export = self.root/'external.jpg'
        self.export.write_bytes(b'external export')
        self.policy = parse_retention({'delivery_receipt_days':7,'metadata_days':7})

    def record(self,ident,stamp):
        return dict(camera_uid='ucon:a',itemid=ident,et_utc=stamp,
                    metadata=dict(itemid=ident,et_utc=stamp,type=1),
                    path=str(self.export),sha256=hashlib.sha256(self.export.read_bytes()).hexdigest(),
                    size=self.export.stat().st_size)

    def add(self,ident,stamp,state):
        rec = self.record(ident,stamp)
        if state is None:
            return rec,None
        with self.db:
            seed(self.db, 'ucon:a', ident, stamp, state, json.dumps(rec['metadata']),
                 message_id='automatic', accepted=stamp+1)
            if state not in ('downloaded','sent'):
                return rec,None
            self.db.execute(DDL['downloads'])
            key = hashlib.sha256(json.dumps(['ucon:a',ident]).encode()).hexdigest()
            path = self.media/key/'attempt-fixture'/'image.jpg'
            path.parent.parent.mkdir(mode=0o700)
            path.parent.mkdir(mode=0o700)
            path.write_bytes(b'original')
            path.chmod(0o600)
            self.db.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?)',
                ('ucon:a',ident,stamp,str(path),hashlib.sha256(b'original').hexdigest(),8,2,2))
            return rec,path

    def reserve(self,*records,resend=False):
        with batch_lock(self.queue):
            reserve(self.db,'ucon:a',records,'<fixture@example.invalid>',self.now-2*DAY,ROUTE,
                    resend=resend,allow_unknown=True)

    def resolve(self,decision):
        with batch_lock(self.queue):
            group, = list_uncertain(self.db,'ucon:a')
            return resolve_uncertain(self.db,group,decision,self.now)

    def clean(self,now):
        with batch_lock(self.queue):
            return cleanup(self.db,self.media,self.policy,now,apply=True,emit=lambda _:None)

    def prune(self,now):
        with batch_lock(self.queue):
            return prune_metadata(self.db,self.media,self.policy,now,apply=True,emit=lambda _:None)

    def states(self):
        return dict(self.db.execute('SELECT itemid,state FROM events'))

    def ready(self):
        return ready_rows(self.db,1,self.now+1,10,camera_uid='ucon:a')

    def test_confirmed_group_blocks_automatic_work_before_and_after_retention(self):
        pending,_ = self.add('pending',self.stamp,'pending')
        downloaded,path = self.add('downloaded',self.stamp+1,'downloaded')
        self.reserve(pending,downloaded)
        self.assertEqual(self.resolve('accepted'),2)
        self.assertFalse(camera_uncertain(self.db,'ucon:a'))
        self.assertIsNone(plan_download(self.db,'ucon:a',self.now,3))
        self.assertEqual(self.ready(),[])
        with self.assertRaisesRegex(DeliveryError,'Historical receipt'):
            begin_delivery(self.db,[('ucon:a','downloaded',self.stamp+1)],'automatic',ROUTE)
        self.assertEqual(self.clean(self.now+DAY-1),(0,0,0))
        self.assertTrue(path.exists())
        self.assertEqual(self.states(),{'pending':'sent_history','downloaded':'sent_manual'})
        self.assertEqual(self.clean(self.now+DAY),(1,8,0))
        self.assertFalse(path.exists())
        self.prune(self.now+7*DAY)
        self.assertEqual(self.states(),{'pending':'sent_history','downloaded':'sent_history'})
        self.assertEqual(self.db.execute('SELECT count(*) FROM historical_deliveries').fetchone(),(0,))
        self.assertIsNone(plan_download(self.db,'ucon:a',self.now+7*DAY,3))
        self.assertEqual(self.ready(),[])
        self.assertEqual(self.export.read_bytes(),b'external export')

    def test_proven_not_submitted_restores_eligibility_but_keeps_cooldown(self):
        pending,_ = self.add('pending',self.stamp,'pending')
        downloaded,path = self.add('downloaded',self.stamp+1,'downloaded')
        self.reserve(pending,downloaded)
        record_setup_failure(self.db,'ucon:a','primary',self.now-1)
        self.assertEqual(self.resolve('not-submitted'),2)
        self.assertEqual(self.states(),{'pending':'pending','downloaded':'downloaded'})
        self.assertIsNone(plan_download(self.db,'ucon:a',self.now,3))
        with self.db:
            self.db.execute('UPDATE cloud_cursors SET last_end=? WHERE camera_uid=?', (self.now, 'ucon:a'))
        self.assertEqual(plan_download(self.db,'ucon:a',self.now,3)[2],['pending'])
        self.assertEqual([row[1] for row in self.ready()],['downloaded'])
        self.assertFalse(retry_due(self.db,'ucon:a','primary',self.now))
        self.assertTrue(retry_due(self.db,'ucon:a','primary',self.now+300))
        self.assertTrue(path.exists() and self.export.exists())

    def test_cloud_only_confirmation_blocks_later_cloud_replay(self):
        rec,_ = self.add('late',self.stamp,None)
        self.reserve(rec)
        self.resolve('accepted')
        self.assertEqual(local_events(self.db,'ucon:a',1,self.now+1),{'late':(self.stamp,'sent_history')})
        photo = dict(rec['metadata'],uid='a')
        self.assertEqual(ingest(self.queue,'ucon:a',[photo]),(1,0,0,0))
        self.assertIsNone(plan_download(self.db,'ucon:a',self.now,3))
        self.clean(self.now)
        self.prune(self.now+7*DAY)
        self.assertEqual(self.states(),{'late':'sent_history'})
        self.assertEqual(ingest(self.queue,'ucon:a',[photo]),(0,1,0,0))
        self.assertIsNone(plan_download(self.db,'ucon:a',self.now+7*DAY,3))

    def test_backup_refused_until_acceptance_then_verified_with_real_schema(self):
        rec,path = self.add('downloaded',self.stamp,'downloaded')
        self.reserve(rec)
        refused = self.root/'refused'
        with self.assertRaisesRegex(BackupError,'Unresolved historical SMTP'):
            create_backup(self.config,self.state,refused)
        self.assertFalse((refused/'manifest.json').exists())
        self.resolve('accepted')
        before = self.root/'before-cleanup'
        self.assertEqual(create_backup(self.config,self.state,before),{'sent_manual':1})
        self.assertEqual(check_backup_schema(before),{'schema_contract':3,'tables':23})
        self.clean(self.now+DAY)
        self.assertFalse(path.exists())
        backup = self.root/'backup'
        self.assertEqual(create_backup(self.config,self.state,backup),{'sent_manual':1})
        manifest = verify_backup(backup)
        self.assertNotIn('state/media/external.jpg',manifest['files'])
        self.assertEqual(check_backup_schema(backup),{'schema_contract':3,'tables':23})
        with closing(sqlite3.connect(backup/'state/events.sqlite3')) as snapshot:
            self.assertEqual(snapshot.execute('SELECT accepted_utc FROM historical_deliveries').fetchone(),
                             (self.now,))
        self.assertEqual(rehearse(backup,self.root/'rehearsal'),{'sent_manual':1})
        self.assertEqual(self.export.read_bytes(),b'external export')

    def test_proven_not_submitted_enables_verified_backup_without_removing_original(self):
        rec,path = self.add('downloaded',self.stamp,'downloaded')
        self.reserve(rec)
        self.resolve('not-submitted')
        backup = self.root/'backup'
        self.assertEqual(create_backup(self.config,self.state,backup),{'downloaded':1})
        self.assertEqual(check_backup_schema(backup),{'schema_contract':3,'tables':23})
        self.assertEqual((backup/'state/media'/path.relative_to(self.media)).read_bytes(),b'original')
        with closing(sqlite3.connect(backup/'state/events.sqlite3')) as snapshot:
            self.assertEqual(snapshot.execute('SELECT count(*) FROM historical_deliveries').fetchone(),(0,))
            self.assertEqual(snapshot.execute('SELECT decision FROM delivery_resolutions').fetchone(),
                             ('not-submitted',))
        self.assertTrue(path.exists() and self.export.exists())

    def test_smtp_size_hold_protects_original_and_allows_verified_backup(self):
        _, path = self.add('large', self.stamp, 'downloaded')
        with self.db:
            self.db.execute("UPDATE event_routes SET state='smtp_oversize' WHERE itemid='large'")
            self.db.execute("UPDATE events SET state='smtp_oversize' WHERE itemid='large'")
        self.clean(self.now + 400 * DAY)
        self.prune(self.now + 400 * DAY)
        self.assertEqual(self.states(), {'large':'smtp_oversize'})
        self.assertEqual(path.read_bytes(), b'original')
        backup = self.root/'backup'
        self.assertEqual(create_backup(self.config,self.state,backup), {'smtp_oversize':1})
        check_backup_schema(backup)

    def test_resolved_resend_keeps_original_automatic_acceptance(self):
        rec,path = self.add('sent',self.stamp,'sent')
        self.reserve(rec,resend=True)
        self.assertEqual(self.clean(self.now),(0,0,0))
        self.assertTrue(path.exists())
        self.resolve('accepted')
        self.assertEqual(self.db.execute('SELECT message_id,accepted_utc FROM deliveries').fetchone(),
                         ('automatic',self.stamp+1))
        self.assertEqual(self.clean(self.now),(0,0,0))
        self.assertEqual(self.clean(self.now+DAY),(1,8,0))
        self.prune(self.now+DAY)
        self.assertTrue(protected(self.db,'ucon:a','sent',ADDRESS))
        self.assertEqual(self.states(),{'sent':'sent_history'})
        self.assertEqual(self.db.execute('SELECT accepted_utc FROM historical_deliveries').fetchone(),
                         (self.now,))
        self.assertEqual(self.ready(),[])
        self.assertTrue(self.export.exists())
