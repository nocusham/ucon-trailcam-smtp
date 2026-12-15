"""Private, synthetic recordings for offline comparisons in both reader orders."""
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from tools import dl04_acks as acks
from tools import dl04_pcap as pcap
from tools import dl04_record as record
from tools import dl04_series as series
from ucon_trailcam_smtp.camera import _p4p

from .test_dl04_record import HEADER, SECRET, entry, frame, segment

EQUAL = dict.fromkeys(('equal', 'record', 'capture_time', 'native_name', 'size',
                       'dimensions', 'md5', 'sha256', 'bytes'), True)
TARGET = 'b' * 64


def journal(path, rows):
    file = path / pcap.TIMELINE
    file.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    file.chmod(0o600)


class SeriesTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.index = 0

    def capture(self, first='native', *, failure=False, legacy=False, target=TARGET, revision='a' * 40,
                delays=(5, 20), repeats=(1, 3), surplus=False, conflict=False):
        self.index += 1
        path = self.home / str(self.index)
        path.mkdir(mode=0o700)
        record.write_json(path, 'run.private.json', {'program': 'dl04_original', 'format': 1,
                          'revision': revision, 'capture': 'pasta-tap-ipv4'})
        raw = bytearray(HEADER)
        rows = []
        start = (1_800_000_000 + self.index) * 10**9

        def log(ms, **fields):
            stamp = ms * 1_000_000
            rows.append(dict(utc_ns=start + stamp, monotonic_ns=stamp, **fields))

        log(0, event='ready')
        if not legacy:
            log(1, event='pair_plan', reader=first, target=target)
        for i, reader in enumerate((first, 'sdk' if first == 'native' else 'native')):
            offset = 10 + i * 301_000
            auth = 'reuse' if i else 'login'
            detail = {'reader': reader, 'number': i + 1}
            log(offset, event='account', **detail)
            log(offset + 1, event=auth, **detail)
            stamp = start + (offset + 2) * 1_000_000
            for port in (53, 443, 10240):
                for incoming in (False, True):
                    raw.extend(entry(frame(port, incoming), stamp=stamp))
            outgoing = _p4p.encode(0x00241409, segment(payload=b""))
            body = _p4p.encode(_p4p.RELAY_DATA, segment())
            for n in range(1 + repeats[i] + int(surplus)):
                packet = _p4p.encode(_p4p.RELAY_DATA, segment(fragment=1)) if conflict and n else body
                raw.extend(entry(frame(20001, True, packet), stamp=stamp))
            raw.extend(entry(frame(20001, payload=outgoing), stamp=stamp + 50_000))
            udp = {'sent': 1, 'received': 1 + repeats[i], 'sent_bytes': len(outgoing),
                   'received_bytes': len(body) * (1 + repeats[i]), 'possibly_truncated': 0}
            directory = {'agreeing': 4, 'replies': 5, 'reference_rank': 1, 'dns_ms': 2, 'queries_ms': 3,
                         'udp': dict(udp, received=1, received_bytes=len(SECRET), sent_bytes=len(SECRET))}
            closed = 90 + delays[i]
            marks = dict(account=0, devices=3, selected=5, directory_dns=6, directory_queries=8, directory_end=11,
                         relay=12, wake=13, wake_ack=14, binding=15, bound=18, first_media=20,
                         settings=21, settings_reply=26, stop_live=27,
                         list_request=28, list_validated=30, metadata_request=31, metadata_reply=35,
                         data_request=36, last_block=50, verified=80, close=82, logout=83,
                         logout_reply=86, local_closed=closed, end=closed + 1, **{auth: 1})
            m = dict(**detail, at_ms=marks, relay_udp=udp, by_phase={'wake': udp},
                     blocks=1, verified_bytes=600, repeats=0, temporary_io_us=17 if reader == 'sdk' else None)
            attempt = {'measurements': m, 'ready_ms': 789, 'idle_ms': 301000 if i else None,
                       'directory': directory, 'session': {'wakes': 1, 'requests': 5, 'local_closed': True},
                       'error_stage': 'close', 'error_reason': 'unconfirmed', 'private_note': SECRET.decode()}
            if failure:
                attempt.update(error_stage='download', error_reason='timeout')
                m.update(blocks=0, verified_bytes=None)
                del marks['last_block'], marks['verified']
            else:
                log(offset + 36, event='data_request', **detail)
                log(offset + 50, event='last_block', **detail)
            log(offset + 83, event='logout', **detail)
            log(offset + closed, event='local_closed', **detail)
            log(offset + 130, attempt=attempt)
            if not legacy:
                log(offset + 131, event='original_checked', **detail, inventory={'card_stills_equal': True},
                    lists={'equal': True} if i else None, against_card_hd=None if failure else EQUAL,
                    original_ms=None if failure else 49)
            if failure:
                break
        if not legacy and not failure:
            log(offset + 132, event='pair_checked', comparison=EQUAL, both_match_card_hd=True)
        code = 1 if failure else 2
        log(offset + 133, event='finished', exit_code=code)
        journal(path, rows)
        (path / pcap.RAW).write_bytes(raw)
        (path / pcap.RAW).chmod(0o600)
        record.write_json(path, 'result.private.json', {'exit': code, 'recorder_failed': False})
        self.assertEqual(pcap.review(path, save=True)['status'], 'checked')
        return path

    def run_report(self, *paths, expected=0):
        with redirect_stdout(StringIO()) as out, patch('socket.socket', side_effect=AssertionError):
            code = series.main([str(path) for path in paths])
        for private in (SECRET.decode(), TARGET, str(self.home), 'utc_ns', '1800000001', 'monotonic_ns'):
            self.assertNotIn(private, out.getvalue())
        self.assertEqual(code, expected, out.getvalue()[:500])
        return json.loads(out.getvalue())

    def test_feedback_requires_verified_pairs_and_keeps_attempts_separate(self):
        a, b = self.capture(), self.capture('sdk', repeats=(4, 2))
        with redirect_stdout(StringIO()) as out, patch('socket.socket', side_effect=AssertionError):
            self.assertEqual(acks.main([str(a), str(b)]), 0)
        for private in (SECRET.decode(), TARGET, str(self.home), '1800000001', 'utc_ns'):
            self.assertNotIn(private, out.getvalue())
        report = json.loads(out.getvalue())
        for name, repeats in [('sdk', 7), ('native', 3)]:
            row = report[name]
            self.assertEqual(row['counts']['direct_first'], 2)
            self.assertEqual(row['counts']['copies_before'], repeats)
            self.assertEqual(row['repeat_phase'], {'before_data': repeats})
            self.assertEqual(row['us_p50_p90_p99']['first_feedback'], [50] * 3)
        for bad in (a, self.capture(surplus=True), self.capture(conflict=True), self.capture(legacy=True)):
            with self.assertRaises(ValueError):
                acks.summarize([a, bad])

    def test_exact_capture_and_paired_differences_in_both_orders(self):
        a = self.capture()
        b = self.capture('sdk', delays=(11, 16))
        c = self.capture(delays=(5, 24))
        report = self.run_report(a, b, c)
        self.assertEqual(report['eligible'], 3)
        self.assertEqual(report['verified_by_reader'], {'native': 3, 'sdk': 3})
        self.assertEqual([x['reader'] for x in report['runs'][1]['attempts']], ['sdk', 'native'])
        first, second = report['runs'][1]['attempts']
        self.assertEqual((first['auth'], second['auth']), ('login', 'reuse'))
        self.assertEqual(first['metrics']['relay_ms'], 89)
        self.assertEqual(first['metrics']['binding_requests'], 5)
        self.assertEqual(first['metrics']['duplicate_blocks'], 0)
        self.assertEqual(first['metrics']['kcp_repeats'], 1)
        self.assertEqual(second['metrics']['kcp_repeats'], 3)
        self.assertEqual(first['metrics']['other_relay_bytes'], second['metrics']['other_relay_bytes'])
        self.assertIsNone(second['metrics']['temporary_io_us'])
        groups = report['comparison']['by_first']
        self.assertEqual(groups['native']['total_ms']['sdk_minus_native'],
                         {'min': 15, 'median': 17.0, 'max': 19, 'n': 2})
        self.assertEqual(groups['sdk']['total_ms']['sdk_minus_native']['median'], -5)
        balanced = report['comparison']['order_balanced']
        self.assertEqual(balanced['total_ms'], {'sdk_minus_native': 6, 'second_minus_first': 11})
        self.assertEqual(balanced['kcp_repeats'], {'sdk_minus_native': 0, 'second_minus_first': 2})

    def test_failures_preserve_measurements_and_do_not_create_a_second_attempt(self):
        report = self.run_report(self.capture('sdk', failure=True), self.capture(), self.capture(), expected=1)
        self.assertIsNone(report['comparison']['order_balanced'])
        self.assertEqual(report['attempts_by_reader'], {'native': 2, 'sdk': 3})
        self.assertEqual(report['verified_by_reader'], {'native': 2, 'sdk': 2})
        self.assertEqual(report['comparison']['by_first']['native']['relay_ms']['sdk']['n'], 2)
        failed, = report['runs'][0]['attempts']
        self.assertEqual(failed['problem'], 'download/timeout')
        self.assertIsNone(failed['metrics']['transfer_ms'])
        self.assertIsNone(failed['metrics']['verified_bytes'])
        self.assertEqual(failed['metrics']['kcp_repeats'], 1)

    def test_legacy_exit_two_is_observation_only_and_files_are_unchanged(self):
        path = self.capture(legacy=True)
        before = {p: p.read_bytes() for p in path.iterdir()}
        report = self.run_report(path, expected=1)
        run, = report['runs']
        self.assertTrue(run['exact_udp'])
        self.assertIn('no_pair_evidence', run['problems'])
        self.assertIsNone(run['attempts'][0]['metrics']['original_ms'])
        self.assertEqual(run['attempts'][0]['metrics']['kcp_repeats'], 1)
        self.assertEqual(report['eligible'], 0)
        self.assertEqual(before, {p: p.read_bytes() for p in path.iterdir()})

    def test_duplicate_path_and_copy_cannot_inflate_sample_size(self):
        path = self.capture()
        copy = shutil.copytree(path, self.home / 'clone')
        report = self.run_report(path, path, copy, expected=1)
        self.assertEqual(report['eligible'], 1)
        self.assertEqual(report['exclusions'], {'duplicate': 2})
        self.assertIsNone(report['comparison'])

    def test_different_revisions_and_different_targets_are_not_pooled(self):
        path = self.capture()
        for other in (self.capture(revision='c' * 40), self.capture(target='d' * 64)):
            report = self.run_report(path, other, expected=1)
            self.assertTrue(report['mixed_inputs'])
            self.assertIsNone(report['comparison'])

    def test_reject_incomplete_surplus_conflicting_and_overflowed_captures(self):
        partial = self.capture()
        with (partial / pcap.RAW).open('ab') as stream:
            stream.write(b'broken')
        surplus, changed = self.capture(surplus=True), self.capture(conflict=True)
        report = self.run_report(partial, surplus, changed, expected=1)
        self.assertEqual(report['eligible'], 0)
        self.assertIsNone(report['runs'][0]['attempts'][0]['metrics']['kcp_repeats'])
        self.assertIsNone(report['runs'][1]['attempts'][0]['metrics']['other_relay_bytes'])
        self.assertGreater(report['runs'][2]['attempts'][0]['metrics']['kcp_changed'], 0)
        with patch('tools.dl04_repeats.review', side_effect=OverflowError):
            report = self.run_report(self.capture(), expected=1)
        self.assertIsNone(report['runs'][0]['attempts'][0]['metrics']['kcp_repeats'])

    def test_measurement_and_agreement_inconsistencies_block_comparison(self):
        for problem in ('reader', 'auth', 'phase', 'gap', 'account_gap', 'lists', 'camera', 'pair', 'close', 'quorum'):
            with self.subTest(problem=problem):
                path = self.capture()
                rows, _ = pcap.read_events(path)
                second = [r['attempt'] for r in rows if 'attempt' in r][1]
                check = [r for r in rows if r.get('event') == 'original_checked'][1]
                m = second['measurements']
                if problem == 'reader':
                    m['reader'] = SECRET.decode()
                elif problem == 'auth':
                    m['at_ms']['login'] = 1
                elif problem == 'phase':
                    m['by_phase']['wake']['sent'] += 1
                elif problem == 'gap':
                    second['idle_ms'] = 299999
                elif problem == 'account_gap':
                    [r for r in rows if r.get('event') == 'account'][1]['monotonic_ns'] = 0
                elif problem == 'lists':
                    check['lists']['equal'] = False
                elif problem == 'camera':
                    check['against_card_hd']['bytes'] = False
                elif problem == 'pair':
                    rows[-2]['comparison']['md5'] = False
                elif problem == 'close':
                    second['session']['local_closed'] = False
                elif problem == 'quorum':
                    second['directory']['agreeing'] = 2
                journal(path, rows)
                self.assertEqual(self.run_report(path, expected=1)['eligible'], 0)

    def test_unsafe_or_unreadable_files_never_export_their_contents(self):
        path = self.capture()
        (path / pcap.TIMELINE).chmod(0o644)
        report = self.run_report(path, self.home / 'missing', self.capture(), expected=1)
        self.assertEqual(report['exclusions']['unreadable'], 2)
        self.assertEqual(report['eligible'], 1)
