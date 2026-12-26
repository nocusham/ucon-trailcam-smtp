import sqlite3
import tempfile
import unittest
from tests.route_fixtures import seed, initialize
from pathlib import Path
from unittest.mock import patch

from ucon_trailcam_smtp.smtp_retry import rollback_unsent, retry_due, clear_retry, record_setup_failure
from ucon_trailcam_smtp.smtp_transport import transmit, SafeSMTPFailure


class TransportTests(unittest.TestCase):
    def test_connection_failure_safe(self):
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP', side_effect=OSError('private')):
            with self.assertRaises(SafeSMTPFailure) as caught:
                transmit(object(), 'example.invalid', 587, 'starttls')
            self.assertNotIn('private', str(caught.exception))

    def test_tls_and_login_failure_safe(self):
        for method in ('starttls', 'login'):
            with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
                client = factory.return_value.__enter__.return_value
                getattr(client, method).side_effect = OSError('private')
                with self.assertRaises(SafeSMTPFailure):
                    transmit(object(), 'example.invalid', 587, 'starttls', 'user', 'secret')
                client.send_message.assert_not_called()

    def test_submission_timeout_not_safe(self):
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
            client = factory.return_value.__enter__.return_value
            client.send_message.side_effect = TimeoutError
            with self.assertRaises(TimeoutError) as caught:
                transmit(object(), 'example.invalid', 587, 'starttls')
            self.assertNotIsInstance(caught.exception, SafeSMTPFailure)

    def test_quit_failure_after_acceptance(self):
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
            factory.return_value.__enter__.return_value.send_message.return_value = {}
            factory.return_value.__exit__.side_effect = OSError('QUIT')
            transmit(object(), 'example.invalid', 587, 'starttls')


class RetryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'queue.db'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(lambda: self.db.close())
        initialize(self.db)
        with self.db:
            for uid, ident, stamp, mid in [('ucon:a','1',100,'msg'), ('ucon:a','2',200,'msg'), ('ucon:b','1',100,'other')]:
                seed(self.db, uid, ident, stamp, 'uncertain', message_id=mid)
                self.db.execute("INSERT INTO downloads VALUES (?,?,?,'image','x',1,1,1)", (uid, ident, stamp))
        self.rows = [('ucon:a','1',100),('ucon:a','2',200)]

    def test_group_rollback_and_restart(self):
        self.assertEqual(rollback_unsent(self.db, self.rows, 'msg', 'primary', 1000), 300)
        self.assertEqual(self.db.execute('SELECT state FROM events ORDER BY camera_uid,itemid').fetchall(), [('downloaded',),('downloaded',),('uncertain',)])
        self.assertEqual(self.db.execute('SELECT camera_uid FROM deliveries').fetchall(), [('ucon:b',)])
        self.assertEqual(self.db.execute('SELECT camera_uid FROM delivery_routes').fetchall(), [('ucon:b',)])
        self.db.close()
        self.db = sqlite3.connect(self.path)
        self.assertFalse(retry_due(self.db, 'ucon:a', 'primary', 1299))
        self.assertTrue(retry_due(self.db, 'ucon:a', 'primary', 1300))
        self.assertTrue(retry_due(self.db, 'ucon:b', 'primary', 1000))

    def test_wrong_receipt_rolls_back_whole_group(self):
        with self.db:
            self.db.execute("UPDATE deliveries SET accepted_utc=500 WHERE camera_uid='ucon:a' AND itemid='2'")
        with self.assertRaises(ValueError):
            rollback_unsent(self.db, self.rows, 'msg', 'primary', 1000)
        self.assertEqual(self.db.execute("SELECT count(*) FROM events WHERE state='uncertain'").fetchone()[0], 3)
        self.assertEqual(self.db.execute('SELECT count(*) FROM deliveries').fetchone()[0], 3)

    def test_backoff_and_clear(self):
        with self.db:
            self.db.execute("INSERT INTO smtp_retries VALUES ('ucon:a','primary',10,100,200)")
        self.assertEqual(rollback_unsent(self.db, self.rows, 'msg', 'primary', 1000), 3600)
        self.assertFalse(retry_due(self.db, 'ucon:a', 'primary', 4599))
        clear_retry(self.db, 'ucon:a', 'primary')
        self.assertTrue(retry_due(self.db, 'ucon:a', 'primary', 1001))

    def test_shared_cooldown_across_historical_and_automatic_failures(self):
        self.assertEqual(record_setup_failure(self.db, 'ucon:a', 'primary', 1000), 300)
        self.assertEqual(rollback_unsent(self.db, self.rows, 'msg', 'primary', 1300), 600)
        self.assertEqual(record_setup_failure(self.db, 'ucon:a', 'primary', 1900), 1200)
        self.assertEqual(self.db.execute('SELECT * FROM smtp_retries').fetchall(),
                         [('ucon:a', 'primary', 3, 1900, 3100)])
        self.assertFalse(retry_due(self.db, 'ucon:a', 'primary', 3099))
        self.assertTrue(retry_due(self.db, 'ucon:a', 'primary', 3100))
        self.assertTrue(retry_due(self.db, 'ucon:b', 'primary', 1000))
        clear_retry(self.db, 'ucon:a', 'primary')
        self.assertTrue(retry_due(self.db, 'ucon:a', 'primary', 1900))
