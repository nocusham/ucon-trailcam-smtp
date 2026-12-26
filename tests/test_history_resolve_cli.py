"""Offline CLI tests against disposable queues and synthetic configuration."""
from contextlib import closing, redirect_stdout, redirect_stderr
import io
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from tests.route_fixtures import seed, ROUTE
from unittest.mock import patch

from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.history_receipts import reserve
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.queue_smtp import begin_delivery
from ucon_trailcam_smtp.trailcam_service import main


class ResolveCLITests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.queue = self.root/'queue.sqlite3'
        self.config = self.root/'config.toml'
        self.config.write_text("""
[[cameras]]
name = "fixture"
provider = "ucon"
uid = "a"
enabled = false
[[cameras.smtp_routes]]
name = "primary"
host = "current.example.invalid"
from = "sender@example.invalid"
to = "current@example.invalid"
security = "tls"

[[cameras]]
name = "other"
provider = "ucon"
uid = "b"
[[cameras.smtp_routes]]
name = "primary"
host = "other.example.invalid"
from = "sender@example.invalid"
to = "other@example.invalid"
security = "tls"
""",encoding='utf-8')
        self.mid = '<fixture@example.invalid>'
        self.args = ['resolve','--config',str(self.config),'--queue-db',str(self.queue),
                     '--camera','fixture']
        with closing(open_queue(self.queue)) as db:
            for uid in ('ucon:a','ucon:b'):
                records = [dict(camera_uid=uid,itemid=ident,et_utc=100,
                                metadata=dict(itemid=ident,et_utc=100,type=1),
                                path='/fixture/export.jpg',sha256='a'*64,size=123)
                           for ident in ('one','two')]
                reserve(db,uid,records,self.mid,200,
                        {'route_name':'saved','host':'saved.example.invalid','recipient':'saved@example.invalid',
                         'private_fixture':'DO_NOT_PRINT'},allow_unknown=True)

    def call(self,args=None,*,answer=None,tty=True):
        output = io.StringIO()
        with redirect_stdout(output), patch('sys.stdin.isatty',return_value=tty), \
                patch('builtins.input',side_effect=EOFError if answer is None else (
                    answer if isinstance(answer, list) else None),
                      return_value=answer) as prompt:
            code = main(self.args if args is None else args)
        return code,output.getvalue(),prompt.call_count

    def action(self,decision='accepted',message=None):
        return self.args+['--message-id',self.mid if message is None else message,'--decision',decision]

    def rows(self):
        with closing(sqlite3.connect(self.queue)) as db:
            return db.execute('SELECT camera_uid,itemid,accepted_utc FROM historical_deliveries '
                              'ORDER BY camera_uid,itemid').fetchall()

    def test_route_filter_disambiguates_identical_message_ids_even_when_removed(self):
        with closing(open_queue(self.queue)) as db:
            record = dict(camera_uid='ucon:a', itemid='one', et_utc=100,
                          metadata=dict(itemid='one', et_utc=100, type=1),
                          path='/fixture/export.jpg', sha256='a'*64, size=123)
            reserve(db, 'ucon:a', [record], self.mid, 200, ROUTE, allow_unknown=True)
        code, out, calls = self.call(self.args + ['--route', 'saved'])
        self.assertEqual((code, calls), (0, 0))
        self.assertIn('Route: saved', out)
        self.assertNotIn('Route: primary', out)
        self.assertEqual(self.call(self.action())[0], 1)
        self.assertEqual(self.call(self.action()+['--route','saved'], answer='accepted '+self.mid)[0], 0)
        with closing(open_queue(self.queue)) as db:
            self.assertEqual(db.execute("SELECT route_name FROM historical_deliveries "
                                        "WHERE camera_uid='ucon:a' AND accepted_utc IS NULL").fetchall(),
                             [('primary',)])

    def test_listing_is_read_only_and_uses_saved_destination(self):
        before = self.queue.read_bytes()
        with patch('ucon_trailcam_smtp.camera_smtp.read_secret_values',side_effect=AssertionError):
            code,out,calls = self.call()
        self.assertEqual((code,calls),(0,0))
        self.assertIn(self.mid,out)
        self.assertIn('saved@example.invalid',out)
        self.assertNotIn('current@example.invalid',out)
        self.assertNotIn('DO_NOT_PRINT',out)
        self.assertIn('images=2',out)
        self.assertEqual(self.queue.read_bytes(),before)

    def test_explicit_acceptance_is_grouped_and_camera_scoped(self):
        code,out,calls = self.call(self.action(),answer='accepted '+self.mid)
        self.assertEqual((code,calls),(0,1))
        self.assertIn('resolution committed',out)
        rows = self.rows()
        self.assertEqual(rows[0][2],rows[1][2])
        self.assertGreaterEqual(rows[0][2],200)
        self.assertEqual(rows[2:],[('ucon:b','one',None),('ucon:b','two',None)])

    def test_confirmed_not_submitted_does_not_send(self):
        code,out,calls = self.call(self.action('not-submitted'),answer='not-submitted '+self.mid)
        self.assertEqual((code,calls),(0,1))
        self.assertIn('NOT evidence',out)
        self.assertEqual(self.rows(),[('ucon:b','one',None),('ucon:b','two',None)])

    def test_wrong_confirmation_and_eof_leave_state_unchanged(self):
        before = self.rows()
        for answer in ('yes','accepted <wrong>',None):
            with self.subTest(answer=answer):
                self.assertEqual(self.call(self.action(),answer=answer)[0],1)
                self.assertEqual(self.rows(),before)

    def test_noninteractive_resolution_refused(self):
        before = self.rows()
        code,out,calls = self.call(self.action(),answer='accepted '+self.mid,tty=False)
        self.assertEqual((code,calls),(1,0))
        self.assertIn('interactive terminal',out)
        self.assertEqual(self.rows(),before)

    def test_lock_conflict_blocks_inspection_and_resolution(self):
        before = self.rows()
        with batch_lock(self.queue):
            for args in (self.args,self.action()):
                code,out,calls = self.call(args)
                self.assertEqual((code,calls),(1,0))
                self.assertIn('Queue lock unavailable',out)
        self.assertEqual(self.rows(),before)

    def test_missing_database_not_created(self):
        missing = self.root/'missing.sqlite3'
        args = self.args.copy()
        args[args.index('--queue-db')+1] = str(missing)
        self.assertEqual(self.call(args)[0],1)
        self.assertFalse(missing.exists())
        self.assertFalse(Path(str(missing)+'.lock').exists())

    def test_unknown_message_or_camera_never_prompts(self):
        before = self.rows()
        for args in (self.action(message='<missing@example.invalid>'),
                     self.args[:-1]+['missing']):
            code,_,calls = self.call(args)
            self.assertEqual((code,calls),(1,0))
        self.assertEqual(self.rows(),before)

    def test_automatic_uncertainty_remains_separate(self):
        with closing(sqlite3.connect(self.queue)) as db, db:
            seed(db, 'ucon:a', 'automatic', 100, 'uncertain')
        code,out,_ = self.call(self.action(),answer='accepted '+self.mid)
        self.assertEqual(code,0)
        self.assertIn('still has unresolved',out)
        with closing(sqlite3.connect(self.queue)) as db:
            self.assertEqual(db.execute("SELECT state FROM events WHERE itemid='automatic'").fetchone(),
                             ('uncertain',))

    def automatic_group(self):
        rows = [('ucon:a', 'three', 101), ('ucon:a', 'four', 102)]
        mid = '<original@example.invalid>'
        with closing(sqlite3.connect(self.queue)) as db:
            with db:
                db.execute("DELETE FROM historical_deliveries WHERE camera_uid='ucon:a'")
                for row, sd in zip(rows, (99, 104), strict=True):
                    seed(db, *row, 'downloaded', '{}')
                    db.execute("INSERT INTO downloads VALUES (?,?,?,'x','x',1,1,1)", (*row[:2], sd))
            # The two original seconds must each be exclusive to their own capture.
            verified = [(*row, '{}', sd, 'x', 'x', 1, 1, 1) for row, sd in zip(rows, (99, 104), strict=True)]
            begin_delivery(db, verified, mid, dict(ROUTE, host='original.example.invalid'))
        return mid

    def test_automatic_acceptance_after_reopen_keeps_evidence_and_other_camera(self):
        mid = self.automatic_group()
        code, output, _ = self.call()
        self.assertEqual(code, 0)
        self.assertIn('Automatic Message-ID', output)
        self.assertIn('original.example.invalid', output)
        args = self.action('accepted', mid) + ['--kind', 'automatic']
        self.assertEqual(self.call(args, answer=['accepted '+mid, 'SMTP log reference'])[0], 0)
        self.assertEqual(self.call(args, answer='accepted '+mid)[0], 1)
        with closing(sqlite3.connect(self.queue)) as db:
            states = [state for state, in db.execute('SELECT state FROM events')]
            self.assertEqual(states, ['sent', 'sent'])
            accepted = db.execute('SELECT DISTINCT accepted_utc FROM deliveries').fetchall()
            self.assertEqual(len(accepted), 1)
            self.assertGreater(accepted[0][0], 0)
            kind, evidence, items = db.execute('SELECT kind,evidence,items_json FROM delivery_resolutions').fetchone()
            self.assertEqual((kind, evidence, json.loads(items)),
                             ('automatic', 'SMTP log reference', [['four', 102], ['three', 101]]))
        self.assertEqual(self.rows(), [('ucon:b','one',None),('ucon:b','two',None)])

    def test_automatic_nonacceptance_requires_reference_and_preserves_audit_record(self):
        mid = self.automatic_group()
        args = self.action('not-submitted', mid)
        self.assertEqual(self.call(args, answer=['not-submitted '+mid, ''])[0], 1)
        self.assertEqual(self.call(args, answer=['not-submitted '+mid, 'Fixture relay rejection'])[0], 0)
        with closing(sqlite3.connect(self.queue)) as db:
            self.assertEqual(db.execute('SELECT DISTINCT state FROM events').fetchall(), [('expired',)])
            self.assertEqual(db.execute('SELECT count(*) FROM deliveries').fetchone(), (0,))
            self.assertEqual(db.execute('SELECT message_id,decision FROM delivery_resolutions').fetchone(),
                             (mid, 'not-submitted'))

    def test_no_resolution_when_an_automatic_group_may_be_incomplete(self):
        mid = self.automatic_group()
        with closing(sqlite3.connect(self.queue)) as db, db:
            db.execute("DELETE FROM deliveries WHERE itemid='four'")
        self.assertEqual(self.call(self.action('accepted', mid),
                                   answer=['accepted '+mid, 'Fixture evidence'])[0], 1)
        with closing(sqlite3.connect(self.queue)) as db:
            self.assertEqual(db.execute('SELECT DISTINCT state FROM events').fetchall(), [('uncertain',)])
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchall(), [(None,)])

    def test_parser_rejects_partial_or_invalid_actions(self):
        before = self.rows()
        for extra in (['--decision','accepted'],['--message-id',self.mid],
                      ['--decision','accepted','--message-id','bad'],
                      ['--decision','accepted','--message-id',self.mid,'--yes']):
            with self.subTest(extra=extra), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as exc:
                    main(self.args+extra)
                self.assertEqual(exc.exception.code,2)
        self.assertEqual(self.rows(),before)

    def test_help_is_offline(self):
        output = io.StringIO()
        with redirect_stdout(output):
            with self.assertRaises(SystemExit) as exc:
                main(['resolve','--help'])
        self.assertEqual(exc.exception.code,0)
        self.assertIn('--decision',output.getvalue())
        self.assertIn('--message-id',output.getvalue())
