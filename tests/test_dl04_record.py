"""Synthetic Ethernet frames and isolated command tests. No external traffic or account."""
import json
import os
import socket
import stat
import struct
import tempfile
import time
import unittest
from contextlib import nullcontext, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools import dl04_coverage as coverage
from tools import dl04_pcap as pcap
from tools import dl04_record as record
from tools import dl04_repeats as repeats
from ucon_trailcam_smtp.camera import CameraError, _p4p

HEADER = struct.pack('<IHHIIII', 0xa1b2c3d4, 2, 4, 0, 0, 65535, 1)
SECRET = b'private-test-data'


def frame(port, incoming=False, payload=SECRET):
    src, dst = (port, 49152) if incoming else (49152, port)
    if port == 443:
        packet = struct.pack('!HH8xB7x', src, dst, 0x50)
    else:
        packet = struct.pack('!HHHH', src, dst, 8 + len(payload), 0)
    ip = struct.pack('!BBH4xBB10x', 0x45, 0, 20 + len(packet) + len(payload), 64, 6 if port == 443 else 17)
    return bytes(12) + b'\x08\x00' + ip + packet + payload


def entry(data, extra=0, stamp=None):
    sec, ns = divmod(stamp if stamp is not None else time.time_ns(), 10**9)
    return struct.pack('<IIII', sec, ns // 1000, len(data), len(data) + extra) + data


def pair(port):
    return entry(frame(port)) + entry(frame(port, True))


def segment(sequence=1, payload=SECRET, *, clock=0, conv=31, fragment=0):
    kind = 81 if payload else 82
    return struct.pack('<IBBHIIII', conv, kind, fragment, 100, clock, sequence, 0, len(payload)) + payload


class RecorderTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.raw = self.home / pcap.RAW
        self.raw.write_bytes(HEADER)
        self.raw.chmod(0o600)
        self.enterContext(patch.object(record.shutil, 'disk_usage', return_value=SimpleNamespace(free=2**31)))

    def start(self):
        recorder = record.Recorder(self.home)
        self.addCleanup(recorder.logfile.close)
        recorder.log(event='ready')
        return recorder

    def append(self, data):
        with self.raw.open('ab') as stream:
            stream.write(data)

    def test_round_trip_payload_order_ranges_and_no_shared_secrets(self):
        recorder = self.start()
        recorder.log(event='account', number=1)
        self.append(pair(53))
        recorder.confirm_dns()
        recorder.log(event='login')
        self.append(pair(443) + pair(10240))
        recorder.log(event='wake', reader='native', number=1)
        self.append(pair(20001))
        count = dict.fromkeys(('sent', 'received'), 1)
        count.update(sent_bytes=len(SECRET), received_bytes=len(SECRET), possibly_truncated=0)
        recorder.log(attempt={'directory': {'udp': count}, 'measurements': {'number': 1, 'relay_udp': count}})
        recorder.log(event='finished')
        record.write_json(self.home, 'result.private.json', {'exit': 2, 'recorder_failed': False})
        result = pcap.review(self.home, save=True)
        self.assertEqual(result['status'], 'checked')
        self.assertEqual(result['packets'], 8)
        self.assertIsNone(result['dropped'])
        self.assertEqual(set(result['captured_minus_socket']['relay'].values()), {0})
        index = json.loads((self.home / 'ranges.private.json').read_text())
        self.assertEqual(index['events'][3]['packet_range'], [7, 8])
        with self.raw.open('rb') as stream:
            data = [packet for _, packet, _ in pcap.packets(stream)]
        self.assertEqual(data, [frame(p, incoming) for p in (53, 443, 10240, 20001)
                                for incoming in (False, True)])
        self.assertTrue(all(stat.S_IMODE(path.stat().st_mode) == 0o600 for path in self.home.iterdir()))
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(record.main(['--review', str(self.home)]), 0)
        for value in (SECRET.decode(), str(self.home), 'utc_ns', 'monotonic_ns'):
            self.assertNotIn(value, output.getvalue())

    def test_header_link_type_and_short_writes(self):
        for data in (b'', HEADER[:13], HEADER[:-4] + bytes(4), HEADER + b'\0', HEADER + entry(SECRET)[:-1]):
            with self.subTest(length=len(data)), self.assertRaises((ValueError, struct.error)):
                list(pcap.packets(BytesIO(data)))

    def test_https_reads_only_new_records_even_after_a_large_prefix(self):
        begin = 120 * 1024**2
        data = pair(443)
        with self.raw.open('r+b') as out:
            out.seek(begin)
            out.write(data)
        with pcap.private_file(self.raw) as file:
            stream = Mock(wraps=file)
            with patch.object(pcap, 'private_file', return_value=nullcontext(stream)):
                coverage.verify(self.raw, begin, begin + len(data))
            stream.seek.assert_called_once_with(begin)
            self.assertEqual(sum(call.args[0] for call in stream.read.call_args_list), 24 + len(data))

    def test_two_directions_on_different_tcp_flows_are_insufficient(self):
        other = bytearray(frame(443, True))
        struct.pack_into('!H', other, 36, 49153)
        self.append(entry(frame(443)) + entry(bytes(other)))
        with self.assertRaises(ValueError):
            coverage.verify(self.raw, 24, self.raw.stat().st_size)

    def test_timeline_limit_includes_exactly_4096_complete_rows(self):
        path = self.home / pcap.TIMELINE
        row = b'{"event":"test","utc_ns":1,"monotonic_ns":1}\n'
        path.write_bytes(row * 4096)
        path.chmod(0o600)
        rows, clean = pcap.read_events(self.home)
        self.assertEqual((len(rows), clean), (4096, True))
        with path.open('ab') as out:
            out.write(row)
        rows, clean = pcap.read_events(self.home)
        self.assertEqual((len(rows), clean), (4096, False))

    def test_abrupt_exit_keeps_the_prefix_but_cannot_certify_it(self):
        recorder = self.start()
        recorder.log(event='delivery_start', port=587, phase='endurance')
        self.append(pair(53))
        recorder.logfile.close()
        result = record.inspect_capture(self.home)
        self.assertEqual(result['capture']['status'], 'incomplete')
        self.assertIsNone(result['probe_exit'])
        self.assertEqual(result['capture']['packets'], 2)

    def test_offline_review_counts_transport_repeats_without_identifiers(self):
        body = struct.pack('<4I', 0x1000004, 0, 1224, 263) + SECRET.ljust(1224, b'\0')
        recorder = self.start()
        self.append(pair(53))
        for number in (1, 2):
            recorder.log(event='account', number=number)
            for tick in range(3):
                if tick == 1:
                    recorder.log(event='last_block')
                if tick == 2:
                    recorder.log(event='logout')
                data = _p4p.encode(_p4p.RELAY_DATA, segment(payload=body, clock=tick))
                self.append(entry(frame(20001, True, data)))
            udp = {'sent': 0, 'received': 3, 'sent_bytes': 0, 'received_bytes': 3840, 'possibly_truncated': 0}
            recorder.log(attempt={'measurements': {'number': number, 'relay_udp': udp}})
        recorder.log(event='finished')
        record.write_json(self.home, 'result.private.json', {'exit': 2, 'recorder_failed': False})
        with redirect_stdout(StringIO()) as live:
            self.assertEqual(record._report(self.home, 0), 2)
        self.assertNotIn('inbound_kcp', live.getvalue())
        with redirect_stdout(StringIO()) as offline:
            self.assertEqual(record.main(['--review', str(self.home)]), 0)
        self.assertNotIn(SECRET.decode(), offline.getvalue())
        self.assertEqual(json.loads(offline.getvalue())['inbound_kcp'], [{
            'pushes': 3, 'repeats': 2, 'changed': 0, 'repeated_263': 2, 'invalid': 0,
            'repeat_only_datagrams': 2, 'repeat_only_udp_bytes': 2560, 'after_last_block': 2,
            'after_logout_request': 1,
        }] * 2)

    def test_repeats_separate_flows_conversations_and_mixed_packets(self):
        sample = repeats._Attempt()
        for flow, data in ((b'a', segment()), (b'b', segment()), (b'a', segment(conv=32)),
                           (b'a', segment(fragment=1)), (b'a', segment(payload=b'different')),
                           (b'a', segment() + segment(payload=b'')), (b'a', segment() + segment(2)),
                           (b'a', segment() + b'broken'), (b'a', segment() + segment(conv=45))):
            sample.observe(0, flow, _p4p.encode(_p4p.RELAY_DATA, data))
        result = sample.counts
        self.assertEqual((result.pushes, result.repeats, result.changed, result.invalid), (8, 2, 2, 2))
        self.assertEqual((result.repeated_263, result.repeat_only_udp_bytes), (0, 0))
        self.assertIsNone(result.after_last_block)
        self.assertIsNone(result.after_logout_request)

    def test_truncated_packets_and_damaged_final_write_preserve_prefix(self):
        recorder = self.start()
        self.append(pair(53) + entry(frame(20001), extra=1) + entry(frame(10240))[:-2])
        recorder.log(event='finished')
        before = self.raw.read_bytes()
        result = pcap.review(self.home)
        self.assertFalse(result['readable'])
        self.assertEqual((result['status'], result['packets'], result['truncated']), ('incomplete', 3, 1))
        self.assertEqual(self.raw.read_bytes(), before)

    def test_missing_direction_and_stalled_capture_block_login(self):
        recorder = self.start()
        self.append(entry(frame(53)))
        with patch.object(record.time, 'monotonic', side_effect=[1, 1, 3]), self.assertRaises(OSError):
            recorder.confirm_dns()
        self.assertTrue(recorder.failed)

    def test_missing_socket_packets_prevent_complete_result(self):
        recorder = self.start()
        recorder.log(event='account', number=1)
        self.append(pair(53))
        recorder.log(attempt={'measurements': {'number': 1, 'relay_udp': {
            'sent': 1, 'sent_bytes': 3, 'received': 0, 'received_bytes': 0, 'possibly_truncated': 0,
        }}})
        recorder.log(event='finished')
        summary = pcap.review(self.home)
        self.assertEqual(summary['status'], 'incomplete')
        self.assertEqual(summary['captured_minus_socket']['relay']['sent_bytes'], -3)

    def test_equal_totals_cannot_mask_missing_traffic_in_first_attempt(self):
        recorder = self.start()
        self.append(pair(53))
        count = {'sent': 1, 'received': 1, 'sent_bytes': len(SECRET), 'received_bytes': len(SECRET), 'possibly_truncated': 0}
        for number in (1, 2):
            recorder.log(event='account', number=number)
            if number == 2:
                self.append(pair(20001) * 2)
            recorder.log(attempt={'measurements': {'number': number, 'relay_udp': count}})
        recorder.log(event='finished')
        result = pcap.review(self.home)
        self.assertEqual(set(result['captured_minus_socket']['relay'].values()), {0})
        self.assertFalse(result['attempts_reconciled'])
        self.assertEqual(result['status'], 'incomplete')

    def test_offline_review_cannot_upgrade_an_aborted_run(self):
        recorder = self.start()
        self.append(pair(53))
        recorder.log(event='finished')
        path = self.home / 'capture-summary.json'
        with redirect_stdout(StringIO()):
            self.assertEqual(record._report(self.home, 0), 1)  # missing child result
            self.assertEqual(json.loads(path.read_text())['packets'], 2)
            for failed, status in ((True, 0), (False, 9)):
                record.write_json(self.home, 'result.private.json', {'exit': 2, 'recorder_failed': failed})
                self.assertEqual(record._report(self.home, status), 1)
                before = path.read_bytes()
                self.assertEqual(record.main(['--review', str(self.home)]), 1)
                self.assertEqual(path.read_bytes(), before)
            path.unlink()
            self.assertEqual(record.main(['--review', str(self.home)]), 1)
            self.assertFalse(path.exists())

    def test_corrupt_json_line_keeps_readable_prefix(self):
        recorder = self.start()
        self.append(pair(53))
        recorder.log(event='finished')
        recorder.logfile.write(b'{invalid}\n')
        result = pcap.review(self.home)
        self.assertFalse(result['readable'])
        self.assertEqual((result['status'], result['packets']), ('incomplete', 2))

    def test_removing_a_whole_packet_after_exit_invalidates_review(self):
        recorder = self.start()
        self.append(pair(53))
        end = self.raw.stat().st_size
        self.append(entry(frame(53, True)))
        recorder.log(event='finished')
        record.write_json(self.home, 'result.private.json', {'exit': 0, 'recorder_failed': False})
        with redirect_stdout(StringIO()):
            self.assertEqual(record._report(self.home, 0), 0)
            os.truncate(self.raw, end)
            self.assertEqual(record.main(['--review', str(self.home)]), 1)

    def test_unfinished_or_incomplete_timeline_is_not_clean(self):
        recorder = self.start()
        self.append(pair(53))
        self.assertFalse(pcap.review(self.home)['finished'])
        recorder.log(event='finished')
        recorder.logfile.write(b'{"event":')
        self.assertEqual(pcap.review(self.home)['status'], 'incomplete')

    def test_clock_jump_keeps_packet_totals_without_false_phase_alignment(self):
        recorder = self.start()
        self.append(pair(53))
        with patch.object(record.time, 'time_ns', return_value=time.time_ns() + 2_000_000_000):
            recorder.log(event='finished')
        result = pcap.review(self.home, save=True)
        self.assertFalse(result['aligned'])
        self.assertEqual(result['packets'], 2)
        index = json.loads((self.home / 'ranges.private.json').read_text())
        self.assertTrue(all(row['packet_range'] is None for row in index['events']))

    def test_setup_refuses_original_network_and_unsafe_file(self):
        with self.assertRaises(ValueError):
            record._wait_ready(self.home, record._NS.stat().st_ino)
        self.raw.chmod(0o644)
        with self.assertRaises(ValueError):
            record.Recorder(self.home)
        self.raw.chmod(0o600)
        other = self.home / 'other'
        self.raw.rename(other)
        self.raw.symlink_to(other)
        with self.assertRaises(OSError):
            record.Recorder(self.home)
        self.assertEqual(other.read_bytes(), HEADER)

    def test_recorder_timeout_before_first_request(self):
        self.raw.unlink()
        with patch.object(record.time, 'monotonic', side_effect=[0, 6]), self.assertRaises(TimeoutError):
            record._wait_ready(self.home, -1)

    def test_insufficient_space_and_regression_are_sticky(self):
        recorder = self.start()
        with patch.object(record.shutil, 'disk_usage', return_value=SimpleNamespace(free=1)):
            self.assertFalse(recorder.healthy(force=True))
        self.assertFalse(recorder.healthy(force=True))
        with patch.object(record, '_ACTIVE', recorder), self.assertRaises(CameraError):
            record.check()

    def test_disappearing_or_replaced_raw_file_fails_check(self):
        recorder = self.start()
        self.raw.rename(self.home / 'previous')
        self.raw.write_bytes(HEADER)
        self.raw.chmod(0o600)
        self.assertFalse(recorder.healthy(force=True))

    def test_no_progress_between_distinct_replies(self):
        recorder = self.start()
        recorder.log(event='wake_ack')
        recorder.log(event='bound')
        self.assertTrue(recorder.failed)

    def test_journal_disk_error_never_masks_primary_failure(self):
        recorder = self.start()
        with patch.object(recorder, 'logfile') as broken:
            broken.write.side_effect = OSError('private-error')
            recorder.log(event='close')
        self.assertTrue(recorder.failed)

    def test_dns_uses_forwarder_without_falling_back_to_host_resolver(self):
        recorder = self.start()
        resolver = Mock()
        resolver.resolve.return_value = [SimpleNamespace(address='192.0.2.1')]

        def numeric(host, port, family, kind, proto, flags):
            self.assertTrue(flags & socket.AI_NUMERICHOST)
            if host == 'example.invalid':
                raise socket.gaierror
            return [(family, kind, proto, '', (host, port))]

        with patch.object(socket, 'getaddrinfo', numeric):
            resolve = record._lookup(resolver, recorder)
        self.append(pair(53))
        rows = resolve(b'example.invalid', 443, type=socket.SOCK_STREAM)
        self.assertEqual(rows[0][-1], ('192.0.2.1', 443))
        self.assertTrue(recorder.dns_seen)
        resolver.resolve.assert_called_once_with('example.invalid', 'A', search=False)
        resolver.resolve.side_effect = ValueError('private')
        with self.assertRaises(socket.gaierror):
            resolve('example.invalid', 443)

    def test_namespace_invocation_is_scoped_and_preserves_args(self):
        command = record._command(self.home, 'dl04_session', ['--live', '--directory-only'])
        self.assertEqual(command[0], '/usr/bin/pasta')
        self.assertEqual(command[command.index('--pcap') + 1], str(self.raw))
        for flag in ('-t', '-u', '-T', '-U'):
            self.assertEqual(command[command.index(flag) + 1], 'none')
        self.assertEqual(command[-3:], ['dl04_session', '--live', '--directory-only'])

    def test_trial_controller_rejects_host_root_before_launch(self):
        with (patch.object(record, '_dependencies', return_value=True),
              patch.object(record.os, 'geteuid', return_value=0) as uid,
              patch.object(record.subprocess, 'run') as command, redirect_stdout(StringIO())):
            self.assertFalse(record.trial_supported())
            self.assertEqual(record.launch('dl04_endurance', ['--live']), 1)
            command.assert_not_called()
            uid.return_value = 1200
            self.assertTrue(record.trial_supported())

    def test_trial_launcher_identity_round_trips_without_changing_cli_arguments(self):
        args = ['--phase', 'pilot', '--live']
        with (patch.object(record.os, 'geteuid', return_value=1200),
              patch.object(record, '_NS') as net, patch.object(record, '_USER_NS') as user):
            user.stat.return_value.st_ino = 11
            net.stat.return_value.st_ino = 21
            command = record._command(self.home, 'dl04_endurance', args)
        directory, parent_ns, program, *internal = command[command.index('--worker') + 1:]
        seen = []

        def trial(argv):
            seen.append((record.active().trial_launcher, argv))
            return 0

        resolver = SimpleNamespace(Resolver=lambda **kw: SimpleNamespace())
        with (patch.dict('sys.modules', {'dns.resolver': resolver}), patch.object(record, 'importlib') as modules,
              patch.object(record.signal, 'alarm'), patch.object(record.os, 'umask')):
            modules.import_module.return_value.main = trial
            self.assertEqual(record._worker(Path(directory), int(parent_ns), program, internal), 0)
            modules.import_module.assert_called_once_with('tools.dl04_endurance')
        self.assertEqual(seen, [(record.TrialIdentity(1200, 11, 21), args)])
        self.assertFalse(record.isolated())

    def test_trial_child_requires_the_launchers_single_uid_mapping(self):
        launcher = record.TrialIdentity(1200, 11, 21)
        mapping = self.home / 'uid_map'
        with (patch.object(record, '_UID_MAP', mapping), patch.object(record.TrialIdentity, 'current') as current):
            current.return_value = record.TrialIdentity(0, 12, 22)
            self.assertFalse(launcher.matches_child())  # Missing map.
            for data in (b'', b'\xff', b'0 0 4294967295', b'0 0 1', b'0 1201 1', b'1 1200 1',
                         b'0 1200 2', b'0 1200 1\n1 1500 1', b'0 1200 1 extra'):
                with self.subTest(data=data):
                    mapping.write_bytes(data)
                    self.assertFalse(launcher.matches_child())
            mapping.write_text('0 0 1\n')
            self.assertFalse(record.TrialIdentity(0, 11, 21).matches_child())
            mapping.write_text('0 1200 1\n')
            self.assertTrue(launcher.matches_child())
            for child in ((0, 11, 22), (0, 12, 21), (1201, 11, 22)):
                with self.subTest(child=child):
                    current.return_value = record.TrialIdentity(*child)
                    self.assertFalse(launcher.matches_child())
            current.return_value = record.TrialIdentity(1200, 11, 22)
            self.assertTrue(launcher.matches_child())
            current.return_value = record.TrialIdentity(1200, 12, 22)
            self.assertFalse(launcher.matches_child())
            mapping.write_text('1200 1200 1\n')
            self.assertTrue(launcher.matches_child())

    def test_trial_requires_launcher_and_healthy_private_recorder(self):
        recorder = self.start()
        with (patch.object(record, '_ACTIVE', recorder), patch.object(record, '_dependencies', return_value=True),
              patch.object(record.TrialIdentity, 'current', return_value=record.TrialIdentity(1200, 11, 22))):
            self.assertFalse(record.trial_supported())
            recorder.trial_launcher = record.TrialIdentity(1200, 11, 21)
            self.assertTrue(record.trial_supported())
            self.raw.chmod(0o644)
            self.assertFalse(record.trial_supported())

    def test_absent_dependency_or_no_space_never_runs_child(self):
        with (patch.object(record.os, 'access', return_value=False), redirect_stdout(StringIO()),
              patch.object(record.subprocess, 'run') as command):
            self.assertEqual(record.launch('check_dns', []), 1)
            command.assert_not_called()

    def test_live_commands_always_go_through_capture_before_private_inputs(self):
        from tools import (
            dl04_field,
            dl04_inventory,
            dl04_original,
            dl04_service,
            dl04_session,
        )
        base = ['--live', '--secrets-file', 'absent']
        for module, extra in ((dl04_session, []), (dl04_session, ['--directory-only']),
                              (dl04_service, ['--field-run', 'absent', '--sd-copy', 'absent', '--zone', 'UTC',
                                              '--mode', 'automatic']),
                              (dl04_field, []), (dl04_inventory, ['--field-run', 'absent']),
                              (dl04_original, ['--field-run', 'absent', '--sd-copy', 'absent', '--zone', 'UTC']),
                              (dl04_original, ['--field-run', 'absent', '--sd-copy', 'absent', '--zone', 'UTC',
                                               '--page-check', '--first', 'sdk'])):
            with self.subTest(module=module), patch.object(record, 'launch', return_value=7) as launch:
                self.assertEqual(module.main(base + extra), 7)
                launch.assert_called_once_with(module.__name__.split('.')[-1], base + extra)

    def test_controller_preserves_probe_exit_and_marks_failed_recording(self):
        def simulate(command, *, env, umask, **kwargs):
            self.assertNotIn('SSLKEYLOGFILE', env)
            self.assertEqual(umask, 0o077)
            directory = Path(command[command.index('--worker') + 1])
            raw = directory / pcap.RAW
            raw.write_bytes(HEADER)
            raw.chmod(0o600)
            recorder = record.Recorder(directory)
            recorder.log(event='ready')
            with raw.open('ab') as file:
                file.write(pair(53))
            recorder.log(event='finished')
            recorder.logfile.close()
            record.write_json(directory, 'result.private.json', {'exit': 2, 'recorder_failed': self.fail_capture})
            return SimpleNamespace(returncode=0)

        self.fail_capture = False
        with (patch.object(record, '_supported', return_value=True),
              patch.object(record.subprocess, 'run', side_effect=simulate),
              patch('tools.dl04_field.revision', return_value='a' * 40),
              patch.object(Path, 'home', return_value=self.home), patch.dict(os.environ, SSLKEYLOGFILE='key'),
              redirect_stdout(StringIO())):
            self.assertEqual(record.launch('dl04_session', ['--live']), 2)
            self.fail_capture = True
            self.assertEqual(record.launch('dl04_session', ['--live']), 1)
        self.assertEqual(len(list(self.home.glob('dl04-packets-*'))), 2)
