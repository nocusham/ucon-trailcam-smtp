"""Step 6 against two isolated KCP peers, the pinned SDK and a synthetic card."""
import hashlib
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

from tools import dl04_original as tool
from tools import dl04_pcap as pcap
from tools import dl04_record as record
from tools import dl04_reference as sdk
from tools import dl04_series as series
from ucon_trailcam_smtp import h4_receive
from ucon_trailcam_smtp.camera import dl04_original as native
from ucon_trailcam_smtp.h4_download import bulk_request
from ucon_trailcam_smtp.sdk_sdcard import build_download_sd_file

from .test_dl04_inventory import InventoryFixture
from .test_dl04_original import (
    HD,
    NAME,
    PREVIEW,
    RECORD,
    ROW,
    STAMP,
    OriginalRelay,
    data_frames,
    jpeg,
    metadata,
    response,
)
from .test_dl04_record import HEADER, SECRET, entry, frame
from .test_dl04_relay import CONV, PASSWORD
from .test_dl04_sd import T, page, split_list
from .test_dl04_session_probe import PRIVATE


class OriginalFixture(InventoryFixture):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(h4_receive, 'time', SimpleNamespace(monotonic=self.clock)))
        self.enterContext(patch.object(sdk, 'monotonic', self.clock))
        self.first, self.second = OriginalRelay(self.clock), OriginalRelay(self.clock)
        self.udp.side_effect = [self.first, self.second]
        self.history.update(late_sample=True,
                            windows=[{'label': 'baseline', 'start': T, 'end': T + 5},
                                     {'label': 'motion_1', 'start': T + 10, 'end': T + 30},
                                     {'label': 'relay_2', 'start': T + 40, 'end': T + 50}],
                            photos=[{'alias': 1, 'stamp': STAMP, 'conflict': False}])
        self.root = self.card(ROW)
        self.options += ['--zone', 'UTC', '--sd-copy', str(self.root)]
        self.hd = self.root / 'HDPic/260101/000020_000_65535_PH.jpg'
        self.preview = self.root / 'SNAPS/260101/000020_000_65535_P.jpg'
        for path, data in ((self.hd, HD), (self.preview, PREVIEW)):
            path.parent.mkdir(parents=True)
            path.write_bytes(data)
        self.temp = self.home / 'scratch'
        self.temp.mkdir()
        self.enterContext(patch.object(tempfile, 'tempdir', str(self.temp)))


class PairedOriginalTests(OriginalFixture, unittest.TestCase):
    def invoke_photo(self, *, live=True, answer='START', expected=2):
        history = self.run_dir / 'timeline.private.json'
        history.write_text(json.dumps(self.history))
        original = history.read_bytes()
        out, err = StringIO(), StringIO()
        with patch('builtins.input', return_value=answer) as prompt, redirect_stdout(out), redirect_stderr(err):
            code = tool.main(self.options + (['--live'] if live else []))
        self.assertEqual(err.getvalue(), '')
        self.assertEqual(history.read_bytes(), original)
        self.assertFalse(list(self.temp.iterdir()))
        for secret in (*PRIVATE.values(), PASSWORD, str(STAMP), NAME, str(self.home),
                       hashlib.md5(HD).hexdigest(), hashlib.sha256(HD).hexdigest()):
            self.assertNotIn(secret, out.getvalue())
        self.assertEqual(code, expected, out.getvalue())
        if not live:
            prompt.assert_not_called()
        return [json.loads(line) for line in out.getvalue().splitlines() if line.startswith('{')]

    def test_request_layout_matches_sdk_and_current_bulk_request(self):
        self.assertEqual(native.metadata_request(RECORD)[16:], build_download_sd_file(3, *ROW))
        transfer = native.OriginalBlocks(RECORD, metadata(), native.DownloadEvidence())
        self.assertEqual(transfer.request()[16:], bulk_request(3, STAMP, len(HD)))

    def test_default_preflight_and_cancel_have_no_online_access(self):
        preflight, = self.invoke_photo(live=False, expected=0)
        self.assertFalse(preflight['network'])
        self.assertTrue(preflight['card_hd_and_preview_checked'])
        self.invoke_photo(answer='', expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_sdk_first_preflight_and_cancel_do_not_start_a_pair(self):
        self.options.extend(['--first', 'sdk'])
        preflight, = self.invoke_photo(live=False, expected=0)
        self.assertEqual(preflight['first'], 'sdk')
        self.invoke_photo(answer='', expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()
        self.capture.log.assert_not_called()

    def test_sdk_first_uses_fresh_login_and_two_checked_sessions(self):
        self.options.extend(['--first', 'sdk'])
        _, sdk_report, native_report, result = self.invoke_photo()
        self.assertEqual(self.requests, ['/api/v3/login'] + ['/api/v2/user/device_list'] * 2)
        self.assertEqual(self.directories, 2)
        self.assertEqual(sum(self.sleeps), 300)
        self.assertEqual(self.first.operations, [960, 8474, 0, 256, 960, 260, 262])
        self.assertEqual(self.first.controls, self.second.controls)
        self.assertEqual((self.first.closed, self.second.closed), (1, 1))
        for number, name, auth, report in ((1, 'sdk', 'login', sdk_report), (2, 'native', 'reuse', native_report)):
            stats = report['attempt']['measurements']
            self.assertEqual((stats['number'], stats['reader'], report['reader']), (number, name, name))
            self.assertIn(auth, stats['at_ms'])
            self.assertTrue(report['against_card_hd']['equal'])
            self.assertEqual('download' in report, name == 'native')
        self.assertTrue(native_report['lists']['equal'])
        self.assertTrue(result['both_match_card_hd'])
        rows = [c.kwargs for c in self.capture.log.call_args_list]
        plan, = [r for r in rows if r.get('event') == 'pair_plan']
        self.assertEqual(plan['reader'], 'sdk')
        self.assertNotIn(hashlib.sha256(HD).hexdigest(), str(rows))
        self.assertEqual([r['reader'] for r in rows if r.get('event') == 'original_checked'], ['sdk', 'native'])
        self.assertTrue(rows[-1]['both_match_card_hd'])

    def test_sdk_first_mismatched_card_stops_before_idle_and_native_access(self):
        self.options.extend(['--first', 'sdk'])
        self.hd.write_bytes(jpeg((480, 240), 'blue'))
        _, first = self.invoke_photo(expected=1)
        self.assertFalse(first['against_card_hd']['bytes'])
        self.assertFalse(self.sleeps or self.second.contacts)
        self.assertEqual(self.directories, 1)

    def test_sdk_first_partial_file_does_not_start_native_session(self):
        self.options.extend(['--first', 'sdk'])
        self.first.files.pop()
        _, first = self.invoke_photo(expected=1)
        self.assertEqual(first['attempt']['error_stage'], 'download')
        self.assertTrue(first['attempt']['session']['local_closed'])
        self.assertFalse(self.sleeps or self.second.contacts)

    def test_sdk_first_failed_local_close_stops_before_wait(self):
        self.options.extend(['--first', 'sdk'])
        with patch.object(self.first, 'close', side_effect=OSError('private transport detail')):
            _, first = self.invoke_photo(expected=1)
        self.assertTrue(first['against_card_hd']['equal'])
        self.assertFalse(first['attempt']['session']['local_closed'])
        self.assertFalse(self.sleeps or self.second.contacts)

    def test_sdk_first_failed_recorder_after_close_stops_before_wait(self):
        def fail(**fields):
            if fields.get('event') == 'original_checked':
                self.capture.healthy.return_value = False

        self.capture.log.side_effect = fail
        self.options.extend(['--first', 'sdk'])
        _, first, stop = self.invoke_photo(expected=1)
        self.assertEqual(stop['stopped'], 'live')
        self.assertTrue(first['attempt']['session']['local_closed'])
        self.assertFalse(self.sleeps or self.second.contacts)

    def test_sdk_first_list_mismatch_keeps_native_only_label_and_blocks_second_transfer(self):
        self.options.extend(['--first', 'sdk'])
        self.second.pages = [page(2, ROW, (STAMP + 10, 9, 3, 0))]
        _, _, second = self.invoke_photo(expected=1)
        self.assertFalse(second['lists']['equal'])
        self.assertEqual((second['lists']['native_only'], second['lists']['reference_only']), (1, 0))
        self.assertNotIn(260, self.second.operations)

    def test_sdk_first_rechecks_reference_before_native_wake(self):
        self.options.extend(['--first', 'sdk'])
        with patch('tools.dl04_session.discover_relays', side_effect=[(PRIVATE['DL04_RELAY_IPV4'],), ('192.0.2.88',)]):
            _, _, second = self.invoke_photo(expected=1)
        self.assertEqual(second['attempt']['error_reason'], 'identity_mismatch')
        self.assertFalse(self.second.contacts)

    def recorded_pair(self, first):
        # Feed the actual two KCP peers' datagrams into synthetic Ethernet frames.
        # Use the same controlled clock for the journal and the PCAP.
        self.options.extend(['--first', first])
        folder = self.home / 'recorded'
        folder.mkdir(mode=0o700)
        raw = folder / pcap.RAW
        raw.write_bytes(HEADER)
        raw.chmod(0o600)
        record.write_json(folder, 'run.private.json', {'program': 'dl04_original', 'format': 1,
                          'capture': 'pasta-tap-ipv4', 'revision': 'a' * 40})
        writer = record.Recorder(folder)
        self.addCleanup(writer.logfile.close)
        self.enterContext(patch.object(record, '_ACTIVE', writer))
        self.enterContext(patch.object(tool, 'monotonic', self.clock))

        def now():
            return round(self.clock() * 10**9)

        self.enterContext(patch.object(record, 'time', SimpleNamespace(
            time_ns=now, monotonic_ns=now, monotonic=self.clock)))

        def packet(port, incoming, data=SECRET):
            with raw.open('ab') as stream:
                stream.write(entry(frame(port, incoming, data), stamp=now()))

        def observe(peer):
            send, recv = peer.send, peer.recv

            def transmit(data):
                packet(20001, False, data)
                return send(data)

            def receive(limit):
                data = recv(limit)
                packet(20001, True, data)
                return data

            peer.send, peer.recv = transmit, receive

        for peer in self.first, self.second:
            observe(peer)
        respond = self.respond

        def https(request):
            for port in (53, 443):
                packet(port, False)
                packet(port, True)
            return respond(request)

        self.respond = https

        async def directory(uid, report, *, reference, meter):
            meter.mark('directory_dns')
            report.dns_ms = report.queries_ms = 0
            meter.mark('directory_queries')
            report.agreeing = report.replies = 3
            report.reference_rank = 1
            for _ in range(3):
                packet(10240, False)
                report.udp.send(len(SECRET))
                packet(10240, True)
                report.udp.receive(len(SECRET), 153)
            return await self.directory(uid, report, reference=reference, meter=meter)

        writer.log(event='ready')
        with patch('tools.dl04_session.discover_relays', directory):
            self.invoke_photo()
        writer.log(event='finished', exit_code=2)
        self.assertFalse(writer.failed)
        record.write_json(folder, 'result.private.json', {'exit': 2, 'recorder_failed': writer.failed})
        with redirect_stdout(StringIO()):
            self.assertEqual(record._report(folder, 0), 2)
        report = series.summarize([folder])
        self.assertEqual(report['eligible'], 1, report)
        run, = report['runs']
        self.assertEqual(run['first'], first)
        self.assertTrue(run['exact_udp'])
        for attempt in run['attempts']:
            self.assertEqual(attempt['metrics']['verified_bytes'], len(HD))
            self.assertGreater(attempt['metrics']['kcp_pushes'], 0)
        for private in (NAME, str(STAMP), str(self.home), *PRIVATE.values(), hashlib.sha256(HD).hexdigest()):
            self.assertNotIn(private, json.dumps(report))

    def test_native_first_recording_end_to_end(self):
        self.recorded_pair('native')

    def test_sdk_first_recording_end_to_end(self):
        self.recorded_pair('sdk')

    def test_offline_preflight_needs_no_secrets_but_live_requires_an_explicit_file(self):
        del self.options[:2]
        with patch.object(tool, 'read_secret_values', side_effect=AssertionError):
            preflight, = self.invoke_photo(live=False, expected=0)
            self.assertFalse(preflight['account_file_checked'])
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                tool.main(self.options + ['--live'])
        self.assertFalse(self.requests)

    def test_refuse_temporary_download_inside_the_card_copy_before_login(self):
        with patch.object(tool, 'gettempdir', return_value=str(self.root)):
            _, stop = self.invoke_photo(expected=1)
        self.assertEqual(stop['stopped'], 'temporary_directory')
        self.assertFalse(self.requests)

    def test_real_sdk_download_and_independent_transfer_match_card_without_persistent_copy(self):
        # Two motion candidates, with the earliest one listed second in the cloud sample.
        self.history['photos'].insert(0, {'alias': 2, 'stamp': STAMP + 5, 'conflict': False})
        rows = [ROW, (STAMP + 5, 65535, 4, 1)]
        self.card(*rows)
        for peer in (self.first, self.second):
            peer.pages = [page(2, *rows)]
        with patch.object(sdk, 'download_photo', wraps=sdk.download_photo) as service:
            pre, first, second, result = self.invoke_photo()
        self.assertEqual(pre['cloud_samples'], 2)
        service.assert_called_once()
        self.assertEqual(service.call_args.args[1:3], (RECORD, 3))
        options = dict(service.call_args.kwargs)
        self.assertIsNotNone(options.pop('output_io'))
        self.assertEqual(options, {'preserve_filename': True, 'require_native_filename': True})
        self.assertFalse(service.call_args.args[3].parent.exists())
        self.assertEqual(first['reader'], 'native')
        self.assertEqual(second['reader'], 'sdk')
        self.assertEqual(self.first.controls, self.second.controls)
        self.assertEqual(self.first.operations, [960, 8474, 0, 256, 960, 260, 262])
        self.assertEqual(self.requests, ['/api/v3/login', '/api/v2/user/device_list', '/api/v2/user/device_list'])
        self.assertEqual(sum(self.sleeps), 300)
        self.assertEqual(self.directories, 2)
        self.assertEqual([self.first.closed, self.second.closed], [1, 1])
        for report in first, second:
            self.assertTrue(all(report['against_card_hd'].values()))
        self.assertTrue(result['both_match_card_hd'])
        self.assertTrue(all(result['comparison'].values()))
        self.assertEqual(result['relay_release'], 'unconfirmed')
        self.assertEqual((self.hd.read_bytes(), self.preview.read_bytes()), (HD, PREVIEW))

    def test_deferred_list_and_aggregate_non_still_diagnostics_share_the_two_sessions(self):
        rows = [(T - n, 65535, 3, 1) for n in range(255, 0, -1)]
        # The observed counters identify the differing field, not its values or meaning.
        other = [(T + n, 8 + n, 3, 0) for n in range(1, 9)]
        edge = (T + 60, 65535, 3, 1)
        self.card(*rows, *other, ROW, edge)
        rows += [(t, length, event, 7) for t, length, event, _ in other] + [ROW, edge]
        self.options.append('--page-check')
        for peer in (self.first, self.second):
            peer.pages = split_list(rows)
        _, first, second, result = self.invoke_photo()
        self.assertTrue(result['comparison']['equal'] and result['both_match_card_hd'])
        self.assertTrue(second['lists']['equal'])
        counts = first['inventory']
        self.assertEqual(counts, second['inventory'])
        self.assertTrue(counts['card_stills_equal'])
        self.assertFalse(counts['card_records_equal'])
        self.assertFalse(counts['card_padded_equal'])
        self.assertEqual((counts['selected'], counts['card_only'], counts['reader_only']), (264, 8, 8))
        self.assertEqual(counts['card_differences'], {
            'unique_seconds': 8, 'ambiguous_seconds': 0, 'unpaired_card': 0, 'unpaired_reader': 0,
            'length_changed': 0, 'event_changed': 0, 'status_changed': 8,
        })
        self.assertTrue(second['attempt']['session']['listing']['total_adapter'])
        self.assertEqual(self.first.controls, self.second.controls)

    def test_common_milestones_and_reconciled_socket_counts(self):
        for peer in self.first, self.second:
            peer.stop_reply = [self.first.before[0] + self.first.before[1]]
            peer.files.insert(0, peer.files[0])
        _, first, second, _ = self.invoke_photo()
        for number, (report, peer) in enumerate(((first, self.first), (second, self.second)), 1):
            attempt = report['attempt']
            stats = attempt['measurements']
            self.assertEqual(stats['number'], number)
            self.assertEqual(stats['reader'], report['reader'])
            self.assertEqual(stats['verified_bytes'], len(HD))
            self.assertEqual(stats['blocks'], (len(HD) + 1199) // 1200)
            self.assertEqual(stats['repeats'], 1)
            self.assertEqual(stats['before_stop'], {'frames': 1, 'payload_bytes': 24})
            self.assertEqual(stats['after_stop'], stats['before_stop'])
            marks = stats['at_ms']
            keys = ('account', 'login' if number == 1 else 'reuse', 'devices', 'selected',
                    'directory_end', 'relay', 'wake', 'wake_ack', 'binding', 'bound', 'first_media',
                    'settings', 'settings_reply', 'stop_live', 'list_request', 'list_validated',
                    'metadata_request', 'metadata_reply', 'data_request', 'last_block', 'verified',
                    'close', 'logout', 'logout_reply', 'local_closed', 'end')
            times = [marks[name] for name in keys]
            self.assertEqual(times, sorted(times))
            self.assertLess(marks['end'], 300_000)
            total = stats['relay_udp']
            self.assertEqual(total['sent'], len(peer.sent))
            self.assertEqual(total['sent_bytes'], sum(map(len, peer.sent)))
            self.assertEqual(total['sent_bytes'], attempt['session']['udp_sent_bytes'])
            self.assertEqual(total['received_bytes'], attempt['session']['udp_received_bytes'])
            for key, value in total.items():
                self.assertEqual(value, sum(phase[key] for phase in stats['by_phase'].values()))
        self.assertIsNone(first['attempt']['measurements']['temporary_io_us'])
        self.assertIsNotNone(second['attempt']['measurements']['temporary_io_us'])

    def test_capture_failure_after_transfer_stops_before_next_login(self):
        def monitor(**fields):
            if fields.get('event') == 'last_block':
                self.capture.healthy.return_value = False

        self.capture.log.side_effect = monitor
        _, first = self.invoke_photo(expected=1)
        self.assertEqual(first['attempt']['error_reason'], 'failed')
        self.assertTrue(first['attempt']['session']['local_closed'])
        self.assertEqual(len(self.first.sent_for(0x00241207)), 1)
        self.assertFalse(self.second.contacts)
        self.assertFalse(self.sleeps)

    def test_motion_status_change_stops_before_metadata_and_second_wake(self):
        self.first.pages = [page(1, (STAMP, 65535, 4, 0))]
        _, first = self.invoke_photo(expected=1)
        self.assertFalse(first['inventory']['card_stills_equal'])
        self.assertEqual(first['inventory']['card_differences']['status_changed'], 1)
        self.assertEqual(first['attempt']['error_reason'], 'identity_mismatch')
        self.assertNotIn(260, self.first.operations)
        self.assertFalse(self.second.contacts)

    def test_verified_originals_with_68_byte_replies_keep_remote_release_unconfirmed(self):
        # Even a coincidental match at the longer layouts' offsets is insufficient.
        for peer, conversation in ((self.first, CONV), (self.second, b'new!')):
            peer.logout = b'\x05' + bytes(41) + b'RTpeer' + conversation
        _, first, second, result = self.invoke_photo(expected=2)
        self.assertEqual(sum(self.sleeps), 300)
        for report in first, second:
            attempt = report['attempt']
            session = attempt['session']
            self.assertEqual((session['close'], session['reply_bytes']), ('reply', 68))
            self.assertIs(session['status_zero'], False)
            self.assertTrue(session['conversation_echo'])
            self.assertIsNone(session['binding_echo'])
            self.assertIsNone(session['route_echo'])
            self.assertTrue(session['local_closed'])
            self.assertEqual((attempt['error_stage'], attempt['error_reason']), ('close', 'unconfirmed'))
            self.assertTrue(report['against_card_hd']['equal'])
        self.assertTrue(result['comparison']['equal'] and result['both_match_card_hd'])
        self.assertEqual(result['relay_release'], 'unconfirmed')

    def test_ambiguous_second_prevents_login(self):
        self.history['photos'].append({'alias': 2, 'stamp': STAMP, 'conflict': False})
        self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_uncertain_sampling_stops_before_login(self):
        self.history['late_sample'] = False
        self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_wrong_camera_zone_missing_card_files_and_multiple_paths_refuse_preflight(self):
        self.options.extend(['--zone', 'Europe/Berlin'])
        self.invoke_photo(expected=1)
        del self.options[-2:]
        copy = self.root / 'mirror' / self.hd.relative_to(self.root)
        copy.parent.mkdir(parents=True)
        copy.write_bytes(HD)
        self.invoke_photo(expected=1)
        copy.unlink()
        self.hd.unlink()
        self.invoke_photo(expected=1)
        self.hd.symlink_to(self.preview)
        self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_corrupt_card_image_and_preview_in_hd_path_refuse_login(self):
        for data in (HD[:-10], PREVIEW, b'\xff\xd8broken\xff\xd9'):
            self.hd.write_bytes(data)
            self.invoke_photo(expected=1)
        self.assertFalse(self.requests)

    def test_first_valid_but_different_jpeg_stops_before_second_wake(self):
        self.hd.write_bytes(jpeg((480, 240), 'blue'))
        _, first = self.invoke_photo(expected=1)
        self.assertFalse(first['against_card_hd']['bytes'])
        self.assertFalse(first['against_card_hd']['sha256'])
        self.assertTrue(first['against_card_hd']['dimensions'])
        self.assertFalse(self.second.contacts)
        self.assertFalse(self.sleeps)

    def test_incomplete_native_transfer_stops_before_reference(self):
        self.first.files.pop()
        _, first = self.invoke_photo(expected=1)
        self.assertEqual(first['attempt']['error_reason'], 'incomplete')
        self.assertFalse(self.second.contacts)
        self.assertFalse(self.sleeps)

    def test_second_list_disagrees_before_reference_transfer(self):
        self.second.pages = [page(2, ROW, (STAMP + 10, 9, 3, 0))]
        _, _, second = self.invoke_photo(expected=1)
        self.assertFalse(second['lists']['equal'])
        self.assertNotIn(260, self.second.operations)

    def test_reference_metadata_name_disagrees_before_bulk(self):
        self.second.meta = [response(261, metadata(name=NAME.replace('PH', 'NH')))]
        _, _, second = self.invoke_photo(expected=1)
        self.assertEqual(second['attempt']['error_reason'], 'identity_mismatch')
        self.assertNotIn(262, self.second.operations)

    def test_reference_partial_download_cleans_up_and_stops(self):
        self.second.files.pop()
        _, _, report = self.invoke_photo(expected=1)
        self.assertEqual(report['attempt']['error_stage'], 'download')
        self.assertTrue(report['attempt']['session']['local_closed'])
        self.assertEqual(self.udp.call_count, 2)

    def test_reference_preview_never_establishes_equality(self):
        self.second.files = data_frames(file_type=2)
        _, _, second = self.invoke_photo(expected=1)
        self.assertEqual(second['attempt']['error_reason'], 'not_original')
        self.assertTrue(second['attempt']['session']['local_closed'])

    def test_sdk_data_mismatch_stops_without_a_third_session(self):
        other = jpeg((480, 240), 'red')
        self.second.meta = [response(261, metadata(other))]
        self.second.files = data_frames(other)
        _, _, second, result = self.invoke_photo(expected=1)
        self.assertFalse(result['both_match_card_hd'])
        self.assertFalse(result['comparison']['bytes'])
        self.assertFalse(second['against_card_hd']['bytes'])
        self.assertEqual(self.udp.call_count, 2)
