"""Offline local logging tests; no service network or live state."""
import contextlib
import io
import os
from pathlib import Path
import stat
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from ucon_trailcam_smtp.local_logging import LocalLog, local_logging
from ucon_trailcam_smtp.trailcam_service import main


class LocalLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.root.chmod(0o700)
        self.path = self.root/'service.log'

    def test_mirror_and_fragmented_lines(self):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):
            with local_logging(self.path):
                print('Service cycle',1)
                print('secret stderr',file=sys.stderr)
                with contextlib.redirect_stdout(io.StringIO()):
                    print('secret SDK')
                print('partial',end='')
        data = self.path.read_text()
        self.assertEqual(out.getvalue(),'Service cycle 1\npartial')
        self.assertIn(' INFO Service cycle 1\n',data)
        self.assertIn(' INFO partial\n',data)
        self.assertNotIn('secret',data)
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode),0o600)

    def test_disabled_does_not_redirect_or_create_file(self):
        stdout = sys.stdout
        with local_logging(None):
            self.assertIs(sys.stdout,stdout)
        self.assertEqual(list(self.root.iterdir()),[])

    def test_debug_safe_marker(self):
        with local_logging(self.path,'DEBUG'):
            pass
        self.assertIn(' DEBUG Local file logging enabled;',self.path.read_text())

    def test_rotation_and_maximum_count(self):
        with LocalLog(self.path,max_bytes=100,backups=2) as log:
            for i in range(7):
                log.emit(f'{i}-'+('x'*25))
        for p in [self.path,self.root/'service.log.1',self.root/'service.log.2']:
            self.assertLessEqual(p.stat().st_size,100)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600)
        self.assertIn('6-',self.path.read_text())
        self.assertIn('5-',(self.root/'service.log.1').read_text())
        self.assertIn('4-',(self.root/'service.log.2').read_text())
        self.assertFalse((self.root/'service.log.3').exists())

    def test_expiry_only_known_files(self):
        for name in ('service.log','service.log.1','unrelated.log'):
            path = self.root/name
            path.write_text('fixture')
            path.chmod(0o600)
            os.utime(path,(time.time()-31*86400,)*2)
        with LocalLog(self.path) as log:
            log.emit('new')
        self.assertNotIn('fixture',self.path.read_text())
        self.assertFalse((self.root/'service.log.1').exists())
        self.assertTrue((self.root/'unrelated.log').exists())

    def test_symlink_and_unsafe_permissions_refused(self):
        other = self.root/'other'
        other.write_text('keep')
        self.path.symlink_to(other)
        with self.assertRaises(ValueError):
            with LocalLog(self.path):
                pass
        self.assertEqual(other.read_text(),'keep')
        self.path.unlink()
        self.path.write_text('keep')
        self.path.chmod(0o644)
        with self.assertRaises(ValueError):
            with LocalLog(self.path):
                pass

    def test_lock_prevents_second_writer(self):
        with LocalLog(self.path):
            with self.assertRaises(BlockingIOError):
                with LocalLog(self.path):
                    pass
        with LocalLog(self.path) as log:
            log.emit('after release')

    def test_service_cli_failure_is_sanitized(self):
        out, err = io.StringIO(),io.StringIO()
        async def fail(args):
            print('Service cycle 1')
            raise RuntimeError('PRIVATE-ERROR')
        with (contextlib.redirect_stdout(out),contextlib.redirect_stderr(err),
              patch('ucon_trailcam_smtp.trailcam_service.run',side_effect=fail)):
            self.assertEqual(main(['--config','unused','--queue-db','unused',
                                   '--log-file',str(self.path)]),1)
        self.assertIn('Service stopped;',self.path.read_text())
        self.assertNotIn('PRIVATE-ERROR',self.path.read_text()+out.getvalue()+err.getvalue())

    def test_invalid_log_prevents_service_run(self):
        self.root.chmod(0o755)
        with (contextlib.redirect_stderr(io.StringIO()),
              patch('ucon_trailcam_smtp.trailcam_service.run') as run):
            self.assertEqual(main(['--config','unused','--queue-db','unused',
                                   '--log-file',str(self.path)]),1)
            run.assert_not_called()
