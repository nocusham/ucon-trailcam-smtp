"""Synthetic SMTP dispatch; no network, sleep or real credentials."""
import hashlib
import json
import sqlite3
import tempfile
import unittest
from tests.route_fixtures import seed, initialize
from pathlib import Path
from unittest.mock import Mock, patch
from PIL import Image
from ucon_trailcam_smtp import history_send
from ucon_trailcam_smtp.camera_smtp import Destination
from ucon_trailcam_smtp.camera_telemetry import record_history
from ucon_trailcam_smtp.history_send import send_export,preflight,eligible
from ucon_trailcam_smtp.history_receipts import camera_uncertain
from ucon_trailcam_smtp.smtp_pacing import Pacer,NANOSECONDS
from ucon_trailcam_smtp.smtp_size import message_bytes
from ucon_trailcam_smtp.smtp_transport import SafeSMTPFailure, SMTPSizeLimit
from ucon_trailcam_smtp.smtp_retry import retry_due


class HistorySendTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        initialize(self.db)
        self.profile=Destination('fixture','a',True,'smtp.example.invalid',587,'starttls',
                            's@example.invalid','r@example.invalid','user','PASS','single',3,'primary')
        self.now=1000
        self.pacer=Pacer(self.db,30,clock=lambda:self.now*NANOSECONDS)
        self.send=Mock()
        self.sleeps=0

    def add(self,ident,stamp,state='pending',*,padding=0):
        folder=self.root/ident
        folder.mkdir()
        path=folder/'original.jpg'
        Image.new('RGB',(12,8)).save(path,'JPEG')
        if padding:
            with path.open('ab') as out:
                out.write(bytes(padding))
        data=path.read_bytes()
        meta=dict(itemid=ident,et_utc=stamp,type=1)
        if state!='unknown_history':
            with self.db:
                seed(self.db, 'ucon:a', ident, stamp, state, json.dumps(meta))
        rec=dict(camera_uid='ucon:a',itemid=ident,et_utc=stamp,prior_state=state,metadata=meta,
                 sd_time=stamp,file=path.relative_to(self.root).as_posix(),
                 sha256=hashlib.sha256(data).hexdigest(),size=len(data),width=12,height=8)
        with (self.root/'manifest.jsonl').open('a') as out:
            out.write(json.dumps(rec)+'\n')
        return path

    def sleep(self,n):
        self.sleeps+=1
        self.now+=n

    def run_send(self,*,emit=lambda _:None,**kw):
        return send_export(self.db,self.profile,self.root,self.pacer,self.send,
                           sleep=self.sleep,now=lambda:self.now,emit=emit,**kw)

    def test_order_and_shared_pacing(self):
        from dataclasses import replace
        self.profile = replace(self.profile, timezone='UTC')
        self.add('b',200)
        self.add('a',100)
        record_history(self.db, ['ucon:a'], [{'device_uid': 'a', 'dynamic_info': {'signal': 0}}], self.now)
        self.assertTrue(self.pacer.reserve())
        self.assertEqual(self.run_send(),0)
        self.assertEqual(self.sleeps,60)
        self.assertEqual(self.send.call_count,2)
        for item, when, call in zip(('a', 'b'), ('00:01:40', '00:03:20'), self.send.call_args_list):
            message = call.args[0]
            body = message.get_body(preferencelist=('plain',)).get_content()
            self.assertEqual(message['Subject'], f'UCON fixture - 01.01.1970 {when} UTC')
            self.assertIn('Kameraprofil: fixture\n', body)
            self.assertIn(f'Aufnahme (UBIA): 01.01.1970, {when} UTC\n', body)
            self.assertIn('Empfang: UBIA-Signalwert 0 · Stand 01.01.1970, 00:16:40 UTC\n', body)
            self.assertIn(f'UBIA-Bild-ID: {item}\n', body)
        self.assertEqual(self.db.execute('SELECT itemid,accepted_utc FROM historical_deliveries ORDER BY accepted_utc').fetchall(),
                         [('a',1030),('b',1060)])
        self.assertEqual(self.db.execute('SELECT count(*) FROM deliveries').fetchone(),(0,))

    def test_unknown_and_known_require_explicit_flags(self):
        self.add('a',100,'unknown_history')
        with self.assertRaises(ValueError):
            self.run_send()
        self.send.assert_not_called()
        self.assertEqual(self.run_send(allow_unknown=True),0)
        self.assertFalse(eligible('sent',allow_unknown=True))
        self.assertFalse(eligible('unknown_history',resend=True))
        self.assertFalse(eligible('uncertain',True,True))

    def test_safe_failure_rolls_back_and_cooldown(self):
        self.add('a',100)
        self.send.side_effect=SafeSMTPFailure('fixture')
        self.assertEqual(self.run_send(),1)
        self.assertFalse(camera_uncertain(self.db,'ucon:a'))
        self.assertEqual(self.db.execute('SELECT count(*) FROM historical_deliveries').fetchone(),(0,))
        self.assertFalse(retry_due(self.db,'ucon:a','primary',self.now))
        self.assertFalse(self.pacer.due())

    def test_uncertain_blocks_later_mail_and_preflight(self):
        self.add('a',100)
        self.add('b',200)
        self.send.side_effect=RuntimeError('fixture')
        self.assertEqual(self.run_send(),1)
        self.send.assert_called_once()
        self.assertTrue(camera_uncertain(self.db,'ucon:a'))
        with self.assertRaises(ValueError):
            preflight(self.db,self.profile,{'PASS':'test'},now=self.now)
        self.assertEqual(self.db.execute('SELECT accepted_utc FROM historical_deliveries').fetchall(),[(None,)])

    def test_changed_export_stops_before_any_attempt(self):
        first = self.add('a',100)
        path=self.add('b',200)
        original = path.read_bytes()
        Image.new('RGB',(14,8)).save(path,'JPEG')
        with self.assertRaises(Exception):
            self.run_send()
        self.send.assert_not_called()
        self.assertTrue(self.pacer.due())

        # A cached message must still match its export after a pacing wait.
        path.write_bytes(original)
        self.assertTrue(self.pacer.reserve())
        sleep = self.sleep

        def change_during_wait(seconds):
            if not self.sleeps:
                first.write_bytes(bytes(first.stat().st_size))
            sleep(seconds)

        with patch.object(self, 'sleep', change_during_wait), self.assertRaisesRegex(ValueError, 'after preflight'):
            self.run_send()
        self.send.assert_not_called()
        self.assertTrue(self.pacer.due())
        self.assertIsNone(self.db.execute('SELECT 1 FROM historical_deliveries').fetchone())

    def test_grouped_uses_one_slot(self):
        from dataclasses import replace
        self.profile=replace(self.profile,mode='grouped')
        self.add('a',100)
        self.add('b',200)
        self.assertEqual(self.run_send(),0)
        self.send.assert_called_once()
        self.assertEqual(len(list(self.send.call_args.args[0].iter_attachments())),2)
        self.assertEqual(self.db.execute('SELECT count(DISTINCT message_id) FROM historical_deliveries').fetchone(),(1,))

        # Replan a rejected pair from the preflight messages without rendering again.
        cap = message_bytes(self.send.call_args.args[0]) - 200
        self.send.reset_mock()
        self.send.side_effect = [SMTPSizeLimit(cap), None, None]
        with patch.object(history_send, 'prepare', wraps=history_send.prepare) as prepare:
            self.assertEqual(self.run_send(resend=True), 0)
            self.assertEqual(prepare.call_count, 2)
        self.assertEqual([len(list(call.args[0].iter_attachments())) for call in self.send.call_args_list],
                         [2, 1, 1])
        self.assertEqual(self.db.execute('SELECT count(accepted_utc) FROM historical_deliveries').fetchone(), (4,))

    def test_historical_size_hold_continues_and_retains_export(self):
        from dataclasses import replace
        self.profile=replace(self.profile,mode='grouped',max_message_bytes=2300)
        held=self.add('a',100,'smtp_oversize',padding=5000)
        self.add('b',200)
        warnings = []
        with (patch.object(history_send, 'MAX_CACHED_PAYLOAD', 0),
              patch.object(history_send, 'prepare', wraps=history_send.prepare) as prepare):
            self.assertEqual(self.run_send(emit=warnings.append), 1)
        self.assertEqual([call.args[0][1] for call in prepare.call_args_list], ['a', 'b', 'b'])
        self.assertEqual(sum('Historical SMTP size hold' in line for line in warnings), 1)
        self.send.assert_called_once()
        self.assertEqual(self.db.execute('SELECT itemid FROM historical_deliveries').fetchall(), [('b',)])
        self.assertGreater(held.stat().st_size, 5000)

    def test_historical_default_limit_holds_export_before_submission(self):
        held = self.add('a', 100, padding=8 * 1024 * 1024)
        original = held.read_bytes()
        self.add('b', 200)
        emit = Mock()
        self.assertEqual(self.run_send(emit=emit), 1)
        self.assertIn('limit_bytes=10485760', emit.call_args_list[0].args[0])
        self.send.assert_called_once()
        self.assertEqual(held.read_bytes(), original)
        self.assertEqual(self.db.execute('SELECT itemid, accepted_utc FROM historical_deliveries').fetchall(),
                         [('b', self.now)])
        self.assertFalse(camera_uncertain(self.db, 'ucon:a'))

    def test_preflight_password_and_original_uncertain(self):
        with self.assertRaises(ValueError):
            preflight(self.db,self.profile,{},now=self.now)
        self.assertEqual(preflight(self.db,self.profile,{'PASS':'test'},now=self.now),'test')
        self.add('a',100,'uncertain')
        with self.assertRaises(ValueError):
            preflight(self.db,self.profile,{'PASS':'test'},now=self.now)
