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

from ucon_trailcam_smtp.local_logging import LocalLog, local_logging, parse_logging, LogSettings
from ucon_trailcam_smtp.trailcam_service import main


class LocalLogTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.root.chmod(0o700)
        self.path = self.root/'service.log'
        self.config = self.root/'config.toml'
        self.config.write_text('')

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
        # The shared fixture already contains config.toml; logging must
        # neither create any other file nor modify that configuration.
        self.assertEqual(list(self.root.iterdir()),[self.config])
        self.assertEqual(self.config.read_bytes(),b'')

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
            self.assertEqual(main(['--config',str(self.config),'--queue-db','unused',
                                   '--log-file',str(self.path)]),1)
        self.assertIn('Service stopped;',self.path.read_text())
        self.assertNotIn('PRIVATE-ERROR',self.path.read_text()+out.getvalue()+err.getvalue())

    def test_invalid_log_prevents_service_run(self):
        self.root.chmod(0o755)
        with (contextlib.redirect_stderr(io.StringIO()),
              patch('ucon_trailcam_smtp.trailcam_service.run') as run):
            self.assertEqual(main(['--config',str(self.config),'--queue-db','unused',
                                   '--log-file',str(self.path)]),1)
            run.assert_not_called()

    def test_settings_defaults_and_ranges(self):
        self.assertEqual(parse_logging(None),LogSettings())
        self.assertEqual(parse_logging({}),LogSettings())
        settings = parse_logging({'max_mib':1,'backups':0,'retention_days':3650})
        self.assertEqual((settings.max_bytes,settings.backups,settings.max_age),(1048576,0,3650*86400))
        self.assertEqual(parse_logging({'max_mib':100,'backups':20}).max_bytes,100*1048576)
        for invalid in ([],True,{'extra':1},{'max_mib':0},{'max_mib':101},
                        {'max_mib':True},{'max_mib':1.5},{'backups':-1},
                        {'backups':21},{'backups':'2'},{'retention_days':0},
                        {'retention_days':3651}):
            with self.subTest(invalid=invalid),self.assertRaises(ValueError):
                parse_logging(invalid)

    def test_reduced_archive_count_cleans_only_recognized_files(self):
        for name in ('service.log.1','service.log.5','service.log.20','service.log.21',
                     'service.log.01','other.log'):
            path = self.root/name
            path.write_text('fixture')
            path.chmod(0o600)
        with LocalLog(self.path,backups=1):
            pass
        self.assertTrue((self.root/'service.log.1').exists())
        for name in ('service.log.5','service.log.20'):
            self.assertFalse((self.root/name).exists())
        for name in ('service.log.21','service.log.01','other.log'):
            self.assertTrue((self.root/name).exists())

    def test_reduction_refuses_unsafe_archive_before_deletion(self):
        archive = self.root/'service.log.5'
        archive.write_text('keep')
        archive.chmod(0o600)
        (self.root/'service.log.20').symlink_to(archive)
        with self.assertRaises(ValueError):
            with LocalLog(self.path,backups=1):
                pass
        self.assertEqual(archive.read_text(),'keep')

    def test_zero_backups_rotates_without_archiving(self):
        with LocalLog(self.path,max_bytes=100,backups=0) as log:
            log.emit('first-'+('x'*25))
            log.emit('second-'+('x'*25))
        self.assertIn('second-',self.path.read_text())
        self.assertNotIn('first-',self.path.read_text())
        self.assertFalse((self.root/'service.log.1').exists())

    def test_custom_retention_and_size_from_config(self):
        self.config.write_text('[logging]\nmax_mib=1\nbackups=1\nretention_days=2\n')
        old = self.root/'service.log.1'
        old.write_text('expired')
        old.chmod(0o600)
        os.utime(old,(time.time()-3*86400,)*2)
        self.path.write_bytes(b'x'*1048576)
        self.path.chmod(0o600)
        async def emit(args):
            print('new cycle')
            return 0
        with (contextlib.redirect_stdout(io.StringIO()),
              patch('ucon_trailcam_smtp.trailcam_service.run',side_effect=emit)):
            self.assertEqual(main(['--config',str(self.config),'--queue-db','unused',
                                   '--log-file',str(self.path)]),0)
        self.assertIn('new cycle',self.path.read_text())
        self.assertEqual(old.stat().st_size,1048576)
        self.assertEqual(old.read_bytes()[:1],b'x')

    def test_invalid_config_blocks_even_console_mode(self):
        self.config.write_text('[logging]\nbackups=true\n')
        with (contextlib.redirect_stderr(io.StringIO()) as err,
              patch('ucon_trailcam_smtp.trailcam_service.run') as run):
            self.assertEqual(main(['--config',str(self.config),'--queue-db','unused']),1)
            run.assert_not_called()
        self.assertIn('invalid or unreadable configuration',err.getvalue())
        self.assertFalse(self.path.exists())
