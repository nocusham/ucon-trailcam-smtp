"""Offline historical message resolution; no transport or filesystem access."""
import sqlite3
import unittest

from ucon_trailcam_smtp.history_receipts import (
    camera_uncertain, finish, list_uncertain, reserve, resolve_uncertain,
)


class HistoryResolutionTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE events(camera_uid,itemid,et_utc,metadata_json,state);
            CREATE TABLE deliveries(camera_uid,itemid,message_id,started_utc,accepted_utc);
        """)

    def reserve(self, uid='a', message='m', ids=('one','two'), now=200, **kwargs):
        records = [dict(camera_uid=uid,itemid=ident,et_utc=100,
                        metadata=dict(itemid=ident,et_utc=100,type=1),
                        path='/fixture/export.jpg',sha256='a'*64,size=123)
                   for ident in ids]
        reserve(self.db,uid,records,message,now,{'recipient':'fixture@example.invalid'},
                allow_unknown=True,**kwargs)

    def rows(self):
        return self.db.execute('SELECT camera_uid,itemid,message_id,accepted_utc '
                               'FROM historical_deliveries ORDER BY camera_uid,itemid,message_id').fetchall()

    def test_list_without_schema_is_read_only(self):
        self.db.execute('PRAGMA query_only=ON')
        self.assertEqual(list_uncertain(self.db,'a'),[])
        self.assertIsNone(self.db.execute("SELECT name FROM sqlite_master "
                                          "WHERE name='historical_deliveries'").fetchone())

    def test_group_listing_and_acceptance_are_camera_scoped(self):
        self.reserve()
        self.reserve(uid='b')
        self.db.execute('PRAGMA query_only=ON')
        group, = list_uncertain(self.db,'a')
        self.assertEqual(group.items,(('one',100),('two',100)))
        self.assertEqual(group.started_utc,200)
        self.db.execute('PRAGMA query_only=OFF')
        self.assertEqual(resolve_uncertain(self.db,group,'accepted',300),2)
        self.assertEqual(self.rows(),[('a','one','m',300),('a','two','m',300),
                                      ('b','one','m',None),('b','two','m',None)])
        self.assertFalse(camera_uncertain(self.db,'a'))
        self.assertTrue(camera_uncertain(self.db,'b'))

    def test_not_submitted_preserves_earlier_success_and_original_receipt(self):
        with self.db:
            self.db.execute("INSERT INTO events VALUES ('a','one',100,'{}','sent')")
            self.db.execute("INSERT INTO deliveries VALUES ('a','one','original',101,102)")
        self.reserve(message='prior',ids=('one',),resend=True)
        finish(self.db,'a','prior',201,1)
        self.reserve(message='retry',resend=True,now=202)
        group, = list_uncertain(self.db,'a')
        self.assertEqual(resolve_uncertain(self.db,group,'not-submitted',300),2)
        self.assertEqual(self.rows(),[('a','one','prior',201)])
        self.assertEqual(self.db.execute('SELECT * FROM deliveries').fetchall(),
                         [('a','one','original',101,102)])
        self.assertEqual(self.db.execute('SELECT state FROM events').fetchall(),[('sent',)])

    def test_acceptance_preserves_automatic_event_and_receipt(self):
        with self.db:
            self.db.execute("INSERT INTO events VALUES ('a','one',100,'{}','sent')")
            self.db.execute("INSERT INTO deliveries VALUES ('a','one','original',101,102)")
        self.reserve(resend=True)
        group, = list_uncertain(self.db,'a')
        resolve_uncertain(self.db,group,'accepted',300)
        self.assertEqual(self.db.execute('SELECT * FROM deliveries').fetchall(),
                         [('a','one','original',101,102)])
        self.assertEqual(self.db.execute('SELECT state FROM events').fetchall(),[('sent',)])

    def test_stale_snapshot_refuses_changed_membership(self):
        self.reserve()
        group, = list_uncertain(self.db,'a')
        with self.db:
            self.db.execute("DELETE FROM historical_deliveries WHERE itemid='two'")
        before = self.rows()
        with self.assertRaisesRegex(ValueError,'changed since inspection'):
            resolve_uncertain(self.db,group,'accepted',300)
        self.assertEqual(self.rows(),before)

    def test_mixed_group_is_refused_without_partial_update(self):
        self.reserve()
        group, = list_uncertain(self.db,'a')
        with self.db:
            self.db.execute("UPDATE historical_deliveries SET accepted_utc=201 WHERE itemid='one'")
        before = self.rows()
        with self.assertRaisesRegex(ValueError,'not consistently unresolved'):
            list_uncertain(self.db,'a')
        with self.assertRaisesRegex(ValueError,'not consistently unresolved'):
            resolve_uncertain(self.db,group,'not-submitted',300)
        self.assertEqual(self.rows(),before)

    def test_invalid_decision_time_and_repeated_resolution_refused(self):
        self.reserve()
        group, = list_uncertain(self.db,'a')
        before = self.rows()
        for decision,now in [('unknown',300),('accepted',199),('accepted',True)]:
            with self.subTest(decision=decision,now=now):
                with self.assertRaises(ValueError):
                    resolve_uncertain(self.db,group,decision,now)
                self.assertEqual(self.rows(),before)
        resolve_uncertain(self.db,group,'accepted',300)
        with self.assertRaises(ValueError):
            resolve_uncertain(self.db,group,'not-submitted',301)
        self.assertEqual(self.rows(),[('a','one','m',300),('a','two','m',300)])

    def test_group_update_failure_rolls_back_all_rows(self):
        self.reserve()
        group, = list_uncertain(self.db,'a')
        with self.db:
            self.db.execute("""CREATE TRIGGER fixture_fail BEFORE UPDATE ON historical_deliveries
                WHEN NEW.itemid='two' BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        before = self.rows()
        with self.assertRaises(sqlite3.IntegrityError):
            resolve_uncertain(self.db,group,'accepted',300)
        self.assertEqual(self.rows(),before)
        self.assertFalse(self.db.in_transaction)

    def test_existing_transaction_not_rolled_back(self):
        self.reserve()
        group, = list_uncertain(self.db,'a')
        self.db.execute("INSERT INTO events VALUES ('b','x',100,'{}','pending')")
        with self.assertRaisesRegex(ValueError,'idle transaction'):
            resolve_uncertain(self.db,group,'accepted',300)
        self.assertTrue(self.db.in_transaction)
        self.assertEqual(self.db.execute('SELECT itemid FROM events').fetchall(),[('x',)])
        self.db.rollback()
