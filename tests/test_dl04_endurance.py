"""Real worker, private temporary queues, synthetic Ethernet, HTTP, KCP and SMTP. No live access."""
import json
import smtplib
import socket
import sqlite3
import struct
import time
from contextlib import closing, redirect_stdout
from datetime import datetime
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx

from tools import dl04_delivery as evidence
from tools import dl04_endurance as tool
from tools import dl04_pcap as pcap
from tools import dl04_record as record
from tools import dl04_trial_guard as guard
from ucon_trailcam_smtp import health_alerts, mail_message, queue_smtp, smtp_transport

from . import dl04_namespace
from .test_dl04_original import T, OriginalRelay, data_frames, jpeg, metadata, response
from .test_dl04_record import HEADER, SECRET, entry, frame, pair
from .test_dl04_relay import CONV, UID
from .test_dl04_sd import page
from .test_dl04_service import ServiceFixture
from .test_dl04_session_probe import PRIVATE


def smtp_frame(incoming=False, *, syn=False, port=2465, payload=SECRET, client=49152):
    raw = bytearray(frame(443, incoming, b'' if syn else payload))
    struct.pack_into('!H', raw, 34 if incoming else 36, port)
    struct.pack_into('!H', raw, 36 if incoming else 34, client)
    raw[47] = 2 if syn else 24
    return entry(bytes(raw))


class Client(smtplib.SMTP):
    """Use the standard library's MIME serialization. Stop before any socket call."""
    def __init__(self, case):
        self.case = case
        self.esmtp_features = {}
        self.does_esmtp = False

    def __exit__(self, *exc):
        pass

    def login(self, user, password):
        self.case.assertEqual((user, password), ('fixture', 'mail-secret'))

    def ehlo_or_helo_if_needed(self):
        pass

    def sendmail(self, sender, recipients, data, *args):
        self.case.messages.append(data)
        self.case.append(smtp_frame())
        if self.case.fault != 'lost_reply':
            self.case.append(smtp_frame(True))
        if self.case.fault == 'uncertain':
            raise TimeoutError
        return {}


class DeliveryTests(ServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(Path, 'home', return_value=self.home))
        self.enterContext(patch.object(Path, 'cwd', return_value=record._ROOT))
        self.enterContext(patch.object(tool, 'subprocess')).check_output.return_value = b''
        self.enterContext(patch.object(tool, 'shutil')).disk_usage.return_value.free = 4096 * tool.MIB
        self.enterContext(patch.object(record, '_dependencies', return_value=True))
        self.enterContext(patch.object(record.TrialIdentity, 'current', return_value=record.TrialIdentity(0, 12, 22)))
        self.uid_map = self.home / 'uid_map'
        self.uid_map.write_text('         0       1200          1\n')
        self.enterContext(patch.object(record, '_UID_MAP', self.uid_map))
        self.enterContext(patch.object(evidence, 'revision', return_value='d' * 40))
        self.enterContext(patch.object(tool, 'revision', return_value='d' * 40))
        self.enterContext(patch.object(tool.signal, 'alarm'))
        self.close_wait = self.enterContext(patch.object(guard.time, 'sleep'))
        self.enterContext(patch.object(mail_message, 'send_message', smtp_transport.transmit))
        self.enterContext(patch.object(smtplib, 'SMTP_SSL', self.connect))
        self.enterContext(patch('socket.getfqdn', return_value='fixture.invalid'))
        self.enterContext(patch('builtins.input', return_value='START'))
        self.connections = self.elapsed = 0
        self.messages = []
        self.fault = None
        self.enterContext(patch('time.time', lambda: T + self.elapsed))
        self.enterContext(patch('time.monotonic', lambda: 100 + self.elapsed))
        wall, mono = time.time_ns, time.monotonic_ns
        self.enterContext(patch('time.time_ns', lambda: wall() + self.elapsed * 10**9))
        self.enterContext(patch('time.monotonic_ns', lambda: mono() + self.elapsed * 10**9))
        self.file.write_text(dl04_namespace.fixture())
        self.inbox = self.home / 'inbox'
        self.inbox.mkdir(mode=0o700)
        self.make_events((2,))

    def make_events(self, minutes):
        self.events = []
        peers = []
        for i, minute in enumerate(minutes):
            stamp = T + 60 * minute + 20
            name = datetime.fromtimestamp(stamp, ZoneInfo('Europe/Berlin')).strftime('%Y%m%d_%H%M%S_000_65535_PH.jpg')
            self.events.append(dict(itemid=f'item-{i}', type=1, uid=UID, et_utc=stamp))
            peer = OriginalRelay(self.clock)
            peer.pages = [page(1, (stamp, 65535, 4, 1))]
            photo = jpeg((480, 240), ('green', 'blue', 'red')[i])
            peer.meta = [response(261, metadata(photo, name))]
            peer.files = data_frames(photo, stamp=stamp)
            send, recv = peer.send, peer.recv

            def outgoing(data, send=send):
                self.append(entry(frame(20001, False, data)))
                return send(data)

            def incoming(size, recv=recv):
                data = recv(size)
                self.append(entry(frame(20001, True, data)))
                return data

            peer.send, peer.recv = outgoing, incoming
            peers.append(peer)
        self.first = peers[0]
        self.udp.side_effect = peers
        self.enterContext(patch('ucon_trailcam_smtp.camera.dl04_relay.secrets.token_bytes', return_value=CONV))

    def capture_dir(self, name, program):
        directory = self.home / ('dl04-packets-' + name)
        directory.mkdir(mode=0o700)
        record.write_json(directory, 'run.private.json', dict(program=program, revision=tool.revision(),
                                                             capture='pasta-tap-ipv4', format=1))
        self.raw = directory / pcap.RAW
        evidence.create(self.raw, HEADER)
        self.recorder = record.Recorder(directory)
        if program == 'dl04_endurance':
            self.recorder.trial_launcher = record.TrialIdentity(1200, 11, 21)
        self.enterContext(patch.object(record, '_ACTIVE', self.recorder))
        self.addCleanup(self.recorder.logfile.close)
        self.recorder.log(event='ready')
        return directory

    def complete(self, code=0):
        self.recorder.log(event='finished', exit_code=code)
        self.recorder.logfile.close()
        directory = self.recorder.directory
        record.write_json(directory, 'result.private.json', {'exit': code, 'recorder_failed': self.recorder.failed})
        return record.inspect_capture(directory, code)['capture']

    async def resolve(self, uid, report, *, meter):
        result = await super().resolve(uid, report, meter=meter)
        self.append(pair(10240))
        report.udp.send(len(SECRET))
        report.udp.receive(len(SECRET), 512)
        return result

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        if self.elapsed == 120 and self.fault == 'after_cue':
            raise KeyboardInterrupt
        self.elapsed += 60
        if ((self.elapsed == 240 and self.fault == 'competitor')
                or (self.elapsed == 300 and self.fault == 'after_acceptance')):
            self.events.append(dict(self.events[0], itemid='late', et_utc=T + 141))
        if self.elapsed == 240 and self.fault == 'limit':
            self.recorder.limit = self.raw.stat().st_size
        if self.elapsed == 240 and self.fault == 'drift':
            self.recorder.offset += 0.2
        if self.elapsed == 240 and self.fault == 'timeout':
            self.recorder.deadline = time.monotonic()

    def http(self, request):
        if request.url.path.endswith('login'):
            self.append(pair(53))
        if self.elapsed == 240 and self.fault in (401, 10004):
            self.append(pair(443))
            self.requests.append(request.url.path)
            return httpx.Response(401 if self.fault == 401 else 200, json={'code': 10004})
        return super().http(request)

    def connect(self, host, port, **kwargs):
        self.connections += 1
        self.assertEqual((host, port), ('test.invalid', 2465))
        self.append(smtp_frame(syn=True) + smtp_frame())
        if self.fault == 'setup':
            raise OSError
        if self.fault != 'one_way':
            self.append(smtp_frame(True))
        return Client(self)

    def invoke(self, args, expected):
        with redirect_stdout(StringIO()) as out:
            code = tool.main(args)
        result = out.getvalue()
        self.assertEqual(code, expected, result)
        for value in (str(self.home), UID, 'item-0', 'mail-secret', 'a@example.invalid', 'b@example.invalid',
                      PRIVATE['UCON_ACCOUNT'], PRIVATE['UCON_PASSWORD']):
            self.assertNotIn(value, result)
        return result

    def start(self, phase='pilot', *, expected=0, source=None, alerts=False):
        dns = self.capture_dir(phase + '-dns', 'check_dns')
        record.event('dns_check')
        self.append(pair(53))
        self.complete()
        directory = self.capture_dir(phase, 'dl04_endurance')
        args = ['--phase', phase, '--secrets-file', str(self.file), '--dns-from', str(dns), '--live']
        args += ['--restart-from', str(source)] if source else ['--send-image']
        if alerts:
            args.append('--send-alerts')
        self.output = self.invoke(args, expected)
        self.outcome = json.loads(self.output.splitlines()[-1])
        self.review = self.complete(expected)
        if not expected:
            self.assertEqual(self.review['status'], 'checked', self.review)
        return directory

    def state(self):
        with closing(sqlite3.connect(self.recorder.directory / 'service' / evidence.QUEUE)) as db:
            return db.execute('SELECT state FROM events ORDER BY et_utc').fetchall()

    def inbox_check(self, directory, expected=0):
        return self.invoke(['--review', str(directory), '--inbox', str(self.inbox)], expected)

    def test_pilot_and_offline_private_inbox(self):
        path = self.start()
        self.assertEqual(self.outcome['cloud_events_per_cue'], [1])
        self.assertIn('"environment_ready": true', self.output)
        self.assertTrue((self.home / 'dl04-packets-pilot-dns' / 'probe.used').is_file())
        self.assertEqual(self.state(), [('sent',)])
        self.assertEqual(self.review['exchanges'], dict(https=12, image=1, alert=0))
        self.assertEqual((self.connections, self.directories, len(self.sleeps)), (1, 1, 10))
        self.assertNotIn(b'mail-secret', (path / 'service/config.toml').read_bytes())
        self.inbox_check(path, 1)
        file = self.inbox / 'first.eml'
        evidence.create(file, self.messages[0])
        self.assertIn('"matched_images": 1', self.inbox_check(path))
        duplicate = self.inbox / 'second.eml'
        evidence.create(duplicate, self.messages[0])
        self.inbox_check(path, 1)
        duplicate.unlink()
        file.write_bytes(self.messages[0].replace(b'/9j/', b'xxxx'))
        self.inbox_check(path, 1)

    def test_wrong_mapping_stops_before_confirmation_or_dns_consumption(self):
        self.uid_map.write_text('0 1201 1\n')
        with patch('builtins.input') as prompt:
            path = self.start(expected=1)
        prompt.assert_not_called()
        self.assertIn('"environment_ready": false', self.output)
        self.assertIn('"stopped": "preflight"', self.output)
        self.assertFalse((self.home / 'dl04-packets-pilot-dns' / 'probe.used').exists())
        self.assertFalse((path / 'service').exists())
        self.assertFalse(self.requests or self.udp.called or self.connections)

    def test_mapped_child_still_requires_dependencies_clean_revision_and_space(self):
        self.capture_dir('pilot', 'dl04_endurance')
        self.assertTrue(tool.ready())
        for target, name, value in ((record, '_dependencies', False), (Path, 'cwd', self.home),
                                    (tool, 'revision', 'unknown'), (tool.subprocess, 'check_output', b'M file')):
            with self.subTest(name=name), patch.object(target, name, return_value=value):
                self.assertFalse(tool.ready())
        tool.shutil.disk_usage.return_value.free -= 1
        self.assertFalse(tool.ready())

    def test_namespace_check_runs_only_the_recorded_offline_preflight(self):
        directory = self.home / 'rehearsal'
        directory.mkdir(mode=0o700)

        def pasta(command, **kwargs):
            for flag in ('--no-tcp', '--no-udp', '--no-icmp', '--no-dhcp'):
                self.assertIn(flag, command)
            self.assertEqual(command[command.index('-D') + 1], 'none')
            self.assertNotIn('--dns-forward', command)
            self.assertNotIn('--live', command)
            path, net, program, *args = command[command.index('--worker') + 1:]
            self.assertEqual(Path(path), directory)
            evidence.create(directory / pcap.RAW, HEADER)
            with redirect_stdout(StringIO()) as out:
                self.assertEqual(record._worker(directory, int(net), program, args), 0)
            return SimpleNamespace(stdout=out.getvalue())

        resolver = SimpleNamespace(Resolver=lambda **kw: SimpleNamespace())
        identities = [record.TrialIdentity(1200, 11, 21), record.TrialIdentity(0, 12, 22)]
        with (patch.dict('sys.modules', {'dns.resolver': resolver}), patch.object(record, '_ACTIVE', None),
              patch.object(record.os, 'umask'), patch.object(record.TrialIdentity, 'current', side_effect=identities),
              patch.object(dl04_namespace.subprocess, 'run', side_effect=pasta), patch('builtins.input') as prompt):
            self.assertTrue(dl04_namespace.check_child(directory))
        prompt.assert_not_called()
        self.assertFalse(self.requests or self.udp.called or self.connections)

    def test_full_endurance_and_same_queue_restart_under_a_new_recording(self):
        self.make_events((15, 45, 90))
        path = self.start('endurance', alerts=True)
        self.assertEqual(self.outcome['cloud_events_per_cue'], [1, 1, 1])
        self.assertEqual(self.review['exchanges'], dict(https=130, image=3, alert=0))
        self.assertEqual(len(self.review['captured_by_read']), 3)
        self.assertTrue(all(row['relay']['received'] for row in self.review['captured_by_read']))
        self.assertEqual((self.directories, self.connections, len(self.sleeps)), (3, 3, 120))
        self.assertEqual(len(record.inspect_capture(path)['inbound_kcp']), 3)
        for i, data in enumerate(self.messages):
            evidence.create(self.inbox / f'{i}.eml', data)
        self.inbox_check(path)
        self.elapsed += 60
        second = self.start('restart', source=path)
        self.assertEqual(self.outcome['cloud_events_per_cue'], [])
        self.assertEqual(self.review['exchanges'], dict(https=5, image=0, alert=0))
        self.assertEqual((self.directories, self.udp.call_count, self.connections), (3, 3, 3))
        self.assertEqual(evidence.read_proof(second)['state'], evidence.prior(path)['state'])
        self.inbox_check(second)
        self.assertTrue((path / 'restart.used').is_file())
        self.invoke(['--phase', 'restart', '--restart-from', str(path), '--secrets-file', str(self.file)], 1)

    def test_private_preflight_and_explicit_gates(self):
        args = ['--phase', 'pilot', '--secrets-file', str(self.file)]
        self.assertIn('"network": false', self.invoke(args, 0))
        for flags in (['--live'], ['--send-alerts'], ['--restart-from', str(self.home)]):
            self.invoke(args + flags, 1)
        self.file.write_text(self.file.read_text().replace('DL04_TEST_PASSWORD=', 'MISSING='))
        with patch.dict('os.environ', {'DL04_TEST_PASSWORD': 'must-never-be-used'}):
            self.invoke(args, 1)
        self.assertFalse(self.requests or self.connections)

    def test_port_warning_is_offline_and_leaves_the_route_unchanged(self):
        config = self.file.read_text()
        for mode, port, warning in (('starttls', 465, True), ('tls', 587, True), ('tls', 465, False),
                                    ('starttls', 587, False), ('tls', 2465, False)):
            with self.subTest(mode=mode, port=port):
                values = config.replace('SECURITY=tls', 'SECURITY=' + mode).replace('PORT=2465', f'PORT={port}')
                self.file.write_text(values)
                result = self.invoke(['--phase', 'pilot', '--secrets-file', str(self.file)], 0)
                self.assertIs(json.loads(result)['smtp_port_warning'], warning)
                self.assertEqual(self.file.read_text(), values)
        self.assertFalse(self.requests or self.connections or self.udp.called)

    def check_multiple(self, count):
        self.start(expected=1)
        self.assertEqual(self.outcome['stopped'], 'multiple_cloud_events')
        self.assertEqual(self.outcome['cloud_events_per_cue'], [count])
        self.assertFalse(self.outcome['retry'])
        self.assertEqual(self.review['status'], 'incomplete')
        self.assertEqual(self.output.count('One controlled movement'), 1)

    def test_two_events_for_one_movement_stop_before_wake(self):
        self.events.append(dict(self.events[0], itemid='second', et_utc=T + 150))
        self.check_multiple(2)
        self.assertEqual(self.state(), [('pending',)] * 2)
        self.assertFalse(self.udp.called or self.directories or self.connections)

    def test_three_distinct_events_in_one_second_stop_before_wake(self):
        self.events.extend(dict(self.events[0], itemid=i) for i in ('second', 'third'))
        self.check_multiple(3)
        self.assertEqual(self.state(), [('pending',)] * 3)
        self.assertFalse(self.udp.called or self.directories or self.connections)

    def test_late_competitor_blocks_mail_and_second_read(self):
        self.fault = 'competitor'
        self.check_multiple(2)
        self.assertEqual((self.connections, self.directories, len(self.sleeps)), (0, 1, 4))
        self.assertEqual(self.state(), [('downloaded',), ('pending',)])

    def test_late_competitor_preserves_acceptance_and_blocks_another_read(self):
        self.fault = 'after_acceptance'
        self.check_multiple(2)
        self.assertEqual((self.connections, self.directories, len(self.messages)), (1, 1, 1))
        self.assertEqual(self.state(), [('sent',), ('pending',)])

    def failed_poll(self, fault):
        self.fault = fault
        with (patch.object(tool.trailcam_service, 'due_notices') as alerts,
              patch.object(queue_smtp, 'begin_delivery') as reserve):
            self.start(expected=1)
        self.assertEqual(alerts.call_count, 4)
        reserve.assert_not_called()
        self.assertIn('cloud', self.output)
        self.assertEqual(self.state(), [('downloaded',)])
        self.assertEqual((self.connections, self.directories, len(self.sleeps)), (0, 1, 4))
        self.assertEqual(self.requests.count('/api/v3/login'), 1)

    def test_api_10004_holds_delivery(self):
        self.failed_poll(10004)

    def test_http_401_holds_delivery(self):
        self.failed_poll(401)

    def test_unknown_smtp_outcome(self):
        self.fault = 'uncertain'
        directory = self.start(expected=1)
        self.assertEqual(self.outcome['smtp_failure'], dict(stage='submission', category='timeout'))
        self.assertEqual(self.state(), [('uncertain',)])
        self.assertEqual((self.connections, len(self.messages)), (1, 1))
        with self.assertRaises(ValueError):
            evidence.prior(directory, restart=True)
        with closing(sqlite3.connect(directory / 'service' / evidence.QUEUE)) as db:
            self.assertEqual(db.execute('SELECT accepted_utc FROM deliveries').fetchall(), [(None,)])

    def test_failed_acceptance_commit_preserves_entire_message(self):
        with patch.object(queue_smtp, 'mark_accepted', side_effect=sqlite3.OperationalError):
            self.start(expected=1)
        self.assertEqual(self.state(), [('uncertain',)])
        self.close_wait.assert_not_called()
        self.assertEqual((self.connections, len(self.messages)), (1, 1))

    def test_definite_setup_failure_has_no_automatic_retry(self):
        self.fault = 'setup'
        self.start(expected=1)
        self.assertEqual(self.outcome['smtp_failure'], dict(stage='connect', category='os_error'))
        self.assertEqual(self.state(), [('downloaded',)])
        self.assertEqual((self.connections, len(self.messages)), (1, 0))

    def test_starttls_greeting_failure_preserves_diagnostics_without_response_text(self):
        self.file.write_text(self.file.read_text().replace('SECURITY=tls', 'SECURITY=starttls')
                             .replace('PORT=2465', 'PORT=465'))
        with patch.object(socket, 'create_connection') as connect:
            sock = connect.return_value
            sock.makefile.return_value.readline.side_effect = TimeoutError('mail-secret')
            path = self.start(expected=1)
        connect.assert_called_once()
        sock.makefile.return_value.readline.assert_called_once()
        sock.sendall.assert_not_called()
        sock.close.assert_called_once()
        self.assertTrue(json.loads(self.output.splitlines()[0])['smtp_port_warning'])
        self.assertEqual(self.outcome['stopped'], 'smtp')
        diagnostic = dict(stage='connect', category='smtp_disconnect')
        self.assertEqual(self.outcome['smtp_failure'], diagnostic)
        self.assertEqual(self.outcome['cloud_events_per_cue'], [1])
        rows, clean = pcap.read_events(path)
        self.assertTrue(clean)
        self.assertEqual([r['smtp_failure'] for r in rows if r.get('event') == 'stopped'], [diagnostic])
        self.assertNotIn('mail-secret', json.dumps(rows))
        self.assertEqual(self.state(), [('downloaded',)])
        self.assertFalse(self.messages)

    def test_smtp_diagnostic_rejects_unrecognized_fields(self):
        error = smtp_transport.SafeSMTPFailure('mail-secret', stage='mail-secret', kind='mail-secret')
        self.assertEqual(guard.smtp_failure(error, submitting=False), dict(stage='unknown', category='unknown'))
        self.assertEqual(guard.smtp_failure(smtp_transport.SMTPSizeLimit(100), submitting=False),
                         dict(stage='ehlo', category='size_limit'))

    def test_authentication_response_is_never_printed_or_recorded(self):
        with patch.object(Client, 'login', side_effect=smtplib.SMTPAuthenticationError(535, b'mail-secret')):
            path = self.start(expected=1)
        self.assertEqual(self.outcome['smtp_failure'], dict(stage='auth', category='smtp_auth'))
        self.assertNotIn(b'mail-secret', (path / pcap.TIMELINE).read_bytes())
        self.assertEqual(self.state(), [('downloaded',)])
        self.assertFalse(self.messages)

    def test_one_way_setup_blocks_submission(self):
        self.fault = 'one_way'
        self.start(expected=1)
        self.assertEqual(self.outcome['stopped'], 'smtp_capture')
        self.assertNotIn('smtp_failure', self.outcome)
        self.assertEqual((self.connections, len(self.messages)), (1, 0))
        self.assertEqual(self.review['status'], 'incomplete')

    def test_missing_post_submission_traffic_keeps_accepted_receipt_and_stops(self):
        self.fault = 'lost_reply'
        self.start(expected=1)
        self.assertEqual(self.state(), [('sent',)])
        self.assertEqual((len(self.sleeps), len(self.messages)), (4, 1))
        self.assertIn('smtp_capture', self.output)
        self.assertEqual(self.review['status'], 'incomplete')
        self.close_wait.assert_not_called()

    def test_smtp_close_after_receipt_is_separate_from_submission(self):
        def delayed_reply(seconds):
            self.assertEqual(self.state(), [('sent',)])
            self.append(smtp_frame(True, payload=bytes(24)) + smtp_frame(payload=b''))

        self.close_wait.side_effect = delayed_reply
        path = self.start()
        self.close_wait.assert_called_once_with(0.5)
        self.assertEqual((self.connections, len(self.messages)), (1, 1))
        self.assertEqual(self.review['exchanges']['image'], 1)
        self.assertEqual(record.inspect_capture(path)['capture']['status'], 'checked')
        rows, _ = pcap.read_events(path)
        tail, = [r for r in rows if r.get('event') == 'smtp_close']
        prior = rows[rows.index(tail) - 1]
        self.assertEqual((prior['event'], prior['kind'], prior['end']), ('exchange', 'image', tail['begin']))
        # Older recordings have no close window. Never infer one or expand a boundary.
        for change in (None, dict(end=tail['end'] - 1), dict(begin=tail['begin'] - 1),
                       dict(monotonic_ns=prior['monotonic_ns'] + 3 * 10**9)):
            changed = rows.copy()
            i = changed.index(tail)
            changed[i:i + 1] = [dict(tail, **change)] if change else []
            with self.subTest(change=change), patch.object(pcap, 'read_events', return_value=(changed, True)):
                self.assertEqual(pcap.review(path)['status'], 'incomplete')

        # Moving the only inbound submission packet into the close interval must fail.
        prior['end'] -= len(smtp_frame(True))
        tail['begin'] = prior['end']
        with patch.object(pcap, 'read_events', return_value=(rows, True)):
            self.assertEqual(pcap.review(path)['status'], 'incomplete')

    def check_rejected_close(self, packet):
        self.close_wait.side_effect = lambda _: self.append(packet)
        self.start(expected=1)
        self.assertEqual(self.state(), [('sent',)])
        self.assertEqual(self.outcome['stopped'], 'smtp_capture')
        self.assertEqual((self.connections, len(self.messages)), (1, 1))
        self.assertEqual(self.review['status'], 'incomplete')

    def test_close_rejects_another_flow(self):
        self.check_rejected_close(smtp_frame(True, client=49153))

    def test_close_rejects_outbound_data(self):
        self.check_rejected_close(smtp_frame())

    def test_close_rejects_new_syn(self):
        self.check_rejected_close(smtp_frame(syn=True))

    def test_slow_close_stops_without_losing_receipt(self):
        def delayed_reply(seconds):
            self.elapsed += 3
            self.append(smtp_frame(True))

        self.close_wait.side_effect = delayed_reply
        self.start(expected=1)
        self.assertEqual(self.state(), [('sent',)])
        self.assertEqual(self.outcome['stopped'], 'smtp_capture')
        self.assertEqual(self.connections, 1)

    def test_close_checks_same_flow_again_at_offline_review(self):
        self.close_wait.side_effect = lambda _: self.append(smtp_frame(True))
        path = self.start()
        rows, _ = pcap.read_events(path)
        tail, = [r for r in rows if r.get('event') == 'smtp_close']
        with self.raw.open('r+b') as out:
            out.seek(tail['begin'] + 16 + 36)
            out.write(struct.pack('!H', 49153))
        self.assertEqual(record.inspect_capture(path)['capture']['status'], 'incomplete')

    def test_one_smtp_address_even_if_dns_returns_more(self):
        connect = self.connect
        results = []

        def verify(host, port, **kwargs):
            results.extend(socket.getaddrinfo(host, port))
            return connect(host, port, **kwargs)

        with (patch.object(socket, 'getaddrinfo', return_value=['first', 'second']),
              patch.object(smtplib, 'SMTP_SSL', verify)):
            self.start()
        self.assertEqual(results, ['first'])

    def test_alert_priority_shared_pacing_and_one_recovery(self):
        self.make_events((15, 45, 90))
        poll = tool.Trial.poll

        def incident(trial, db):
            poll(trial, db)
            # Only in memory. The image is eligible on this cycle. The next
            # successful API poll records the real worker's recovery decision.
            if trial.cycle == 18:
                now = int(time.time())
                for when in (now - 1800, now):
                    health_alerts.observe(db, 'api', 'ucon', healthy=False, now=when)

        self.close_wait.side_effect = lambda _: self.append(smtp_frame(True))
        with patch.object(tool.Trial, 'poll', incident):
            path = self.start('endurance', alerts=True)
        self.assertEqual(self.review['exchanges'], dict(https=130, image=3, alert=2))
        rows, _ = pcap.read_events(path)
        self.assertEqual(sum(r.get('event') == 'smtp_close' for r in rows), 5)
        starts = [(r['event'], r['cycle']) for r in rows if r.get('event', '').endswith('_connect')]
        self.assertEqual(starts[:3], [('alert_connect', 18), ('alert_connect', 19), ('image_connect', 20)])
        for i, data in enumerate(self.messages):
            evidence.create(self.inbox / f'{i}.eml', data)
        self.assertIn('"matched_alerts": 2', self.inbox_check(path))

    def test_unrelated_or_changed_state_cannot_restart(self):
        pilot = self.start()
        with self.assertRaises(ValueError):
            evidence.prior(pilot, restart=True)
        with self.assertRaises(ValueError):
            evidence.prior(self.home)
        with closing(sqlite3.connect(pilot / 'service' / evidence.QUEUE)) as db, db:
            db.execute('UPDATE smtp_pacing SET last_attempt_ns=last_attempt_ns+1')
        with self.assertRaises(ValueError):
            evidence.prior(pilot)

    def test_new_identity_on_restart_is_stopped_before_any_attempt(self):
        self.make_events((15, 45, 90))
        path = self.start('endurance')
        self.elapsed += 60
        self.events.append(dict(self.events[0], itemid='new', et_utc=T + self.elapsed - 1))
        self.start('restart', expected=1, source=path)
        self.assertEqual((self.udp.call_count, self.connections, self.directories), (3, 3, 3))

    def test_concurrent_trial_refused(self):
        with tool.exclusive(), self.assertRaises(BlockingIOError), tool.exclusive():
            self.fail('unexpected second lock')

    def test_empty_run_is_incomplete_and_never_uses_relay(self):
        self.events.clear()
        self.start(expected=1)
        self.assertEqual(self.outcome['stopped'], 'no_cloud_event')
        self.assertEqual(self.outcome['cloud_events_per_cue'], [0])
        self.assertEqual(self.review['status'], 'incomplete')
        self.assertEqual(self.output.count('One controlled movement'), 1)
        self.assertEqual(len(self.sleeps), 10)
        self.assertEqual((self.connections, self.directories), (0, 0))

    def test_missing_event_stops_endurance_before_the_next_cue(self):
        self.events.clear()
        self.start('endurance', expected=1)
        self.assertEqual(self.outcome['stopped'], 'no_cloud_event')
        self.assertEqual(self.outcome['cloud_events_per_cue'], [0])
        self.assertEqual(self.output.count('One controlled movement'), 1)
        self.assertFalse(self.udp.called or self.directories or self.connections)

    def test_event_first_seen_several_polls_late_is_counted_once(self):
        event = self.events.pop()
        original = self.http

        def delayed(request):
            if self.elapsed == 300 and not self.events:
                self.events.append(event)
            return original(request)

        with patch.object(self, 'http', delayed):
            self.start()
        self.assertEqual(self.outcome['cloud_events_per_cue'], [1])
        self.assertEqual((self.directories, self.connections), (1, 1))

    def test_interruption_before_first_post_cue_poll_is_not_a_zero_observation(self):
        self.fault = 'after_cue'
        self.start(expected=1)
        self.assertEqual(self.outcome['cloud_events_per_cue'], [None])
        self.assertFalse(self.udp.called or self.directories or self.connections)

    def test_unplanned_type_cannot_be_silently_discarded(self):
        self.events[0]['type'] = 2
        self.start(expected=1)
        self.assertIn('unexpected_identity', self.output)
        self.assertEqual((self.connections, self.directories), (0, 0))

    def test_pcap_limit_at_poll_boundary(self):
        self.fault = 'limit'
        self.start(expected=1)
        self.assertEqual((self.connections, len(self.requests)), (0, 5))

    def test_deadline_prevents_next_request_or_mail(self):
        self.fault = 'timeout'
        self.start(expected=1)
        self.assertEqual((self.connections, len(self.requests)), (0, 5))

    def test_clock_drift_prevents_next_request_or_mail(self):
        self.fault = 'drift'
        self.start(expected=1)
        self.assertEqual((self.connections, len(self.requests)), (0, 5))

    def test_interruption_during_read_keeps_partial_recording_and_closes(self):
        previous = tool.Trial.downloaded
        with patch.object(tool.Trial, 'downloaded', autospec=True, side_effect=previous) as receipts:
            log = record.Recorder.log

            def failing(recorder, **fields):
                log(recorder, **fields)
                if fields.get('event') == 'metadata_reply':
                    recorder.failed = True

            with patch.object(record.Recorder, 'log', failing):
                self.start(expected=1)
        receipts.assert_not_called()
        self.assertEqual((self.first.closed, self.connections), (1, 0))
        self.assertNotIn(262, self.first.operations)
        self.assertGreater(self.review['packets'], 0)
        self.assertEqual(self.review['status'], 'incomplete')
