"""Recorded service probe with generated card, synthetic PCAP and in-memory KCP endpoints."""
import json
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

import httpx

from tools import dl04_acks as acks
from tools import dl04_pcap as pcap
from tools import dl04_record as record
from tools import dl04_service as tool
from ucon_trailcam_smtp import native_download

from .test_dl04_original import (
    NAME,
    PREVIEW,
    ROW,
    STAMP,
    T,
    data_frames,
    jpeg,
    metadata,
    response,
)
from .test_dl04_record import HEADER, entry, frame, pair
from .test_dl04_relay import ADDRESS, PASSWORD, UID
from .test_dl04_sd import page
from .test_dl04_session_probe import PRIVATE
from .test_sdk_original_reference import OriginalFixture


class ServiceFixture(OriginalFixture):
    def setUp(self):
        super().setUp()
        (self.run_dir / 'timeline.private.json').write_text(json.dumps(self.history))
        self.raw = self.home / pcap.RAW
        self.raw.write_bytes(HEADER)
        self.raw.chmod(0o600)
        self.recorder = record.Recorder(self.home)
        self.addCleanup(self.recorder.logfile.close)
        self.enterContext(patch.object(record, '_ACTIVE', self.recorder))
        self.recorder.log(event='ready')
        self.enterContext(patch('time.time', return_value=T + 600))
        self.smtp = self.enterContext(patch('ucon_trailcam_smtp.mail_message.send_message'))
        self.events = [{'itemid': 'private-item', 'type': 1, 'uid': UID, 'et_utc': STAMP}]
        factory = httpx.AsyncClient
        self.enterContext(patch.object(httpx, 'AsyncClient', side_effect=lambda **kw:
                          factory(transport=httpx.MockTransport(self.http), **kw)))
        self.lookup = self.enterContext(patch.object(native_download, 'discover_relays', self.resolve))
        send, receive = self.first.send, self.first.recv

        def outgoing(data):
            self.append(entry(frame(20001, False, data)))
            return send(data)

        def incoming(size):
            data = receive(size)
            self.append(entry(frame(20001, True, data)))
            return data

        self.first.send, self.first.recv = outgoing, incoming

    def append(self, raw):
        with self.raw.open('ab') as stream:
            stream.write(raw)

    def http(self, request):
        if not self.requests:
            self.append(pair(53))
        self.append(pair(443))
        if request.url.path.endswith('/list/v2'):
            self.requests.append(request.url.path)
            return httpx.Response(200, json={'code': 0, 'data': {'items': self.events}})
        return self.respond(request)

    async def resolve(self, uid, report, *, meter):
        self.directories += 1
        self.assertEqual(uid, UID)
        meter.mark('directory_dns')
        return (ADDRESS,)

    def interrupt(self, phase):
        log = self.recorder.log
        def monitor(**fields):
            log(**fields)
            if fields.get('event') == phase:
                self.recorder.failed = True
        self.recorder.log = monitor


class ServiceProbeTests(ServiceFixture, TestCase):
    def invoke(self, mode='automatic', *, expected=0, confirm='START', live=True):
        args = [*self.options, '--mode', mode]
        with redirect_stdout(StringIO()) as out, patch('builtins.input', return_value=confirm):
            code = tool.main(args + (['--live'] if live else []))
        self.assertEqual(code, expected, out.getvalue())
        for secret in (*PRIVATE.values(), NAME, PASSWORD, 'private-item', str(self.home), str(STAMP)):
            self.assertNotIn(secret, out.getvalue())
        self.smtp.assert_not_called()
        return out.getvalue()

    def verify(self, mode):
        output = self.invoke(mode)
        self.recorder.log(event='finished', exit_code=0)
        report = pcap.review(self.home)
        self.assertEqual(report['status'], 'checked')
        self.assertTrue(report['attempts_reconciled'])
        self.assertFalse(any(report['captured_minus_socket']['relay'].values()))
        self.assertEqual(self.first.closed, 1)
        self.assertEqual(self.first.operations.count(262), 1)
        self.assertEqual((self.udp.call_count, self.directories, len(self.requests)), (1, 1, 3))
        rows, _ = pcap.read_events(self.home)
        marks = [r['event'] for r in rows if 'event' in r]
        ordered = ['ready', 'account', 'login', 'devices', 'selected', 'events', 'directory_dns',
                   'relay', 'list_validated', 'metadata_request', 'data_request', 'last_block',
                   'verified', 'close', 'logout', 'local_closed', 'export_checked', 'end', 'finished']
        self.assertEqual([m for m in marks if m in ordered], ordered)
        self.assertEqual('receipt_checked' in marks, mode == 'automatic')
        self.assertIn('"export_matches_card": true', output)

    def test_one_automatic_receipt_then_local_export(self):
        self.verify('automatic')

    def test_one_direct_history_export(self):
        self.verify('history')

    def test_second_sample_historical_read_uses_its_own_card_reference(self):
        later = STAMP + 6
        photo = jpeg((512, 288), 'blue')
        name = NAME.replace('000020', '000026')
        row = (later, *ROW[1:])
        self.card(ROW, row)
        for file, data in ((self.hd, photo), (self.preview, PREVIEW)):
            file.with_name(file.name.replace('000020', '000026')).write_bytes(data)
        # Input order and alias order are not capture order.
        self.history['photos'].insert(0, {'alias': 2, 'stamp': later, 'conflict': False})
        (self.run_dir / 'timeline.private.json').write_text(json.dumps(self.history))
        self.events[0]['et_utc'] = later
        self.first.pages = [page(1, row)]
        self.first.meta = [response(261, metadata(photo, name))]
        self.first.files = data_frames(photo, stamp=later)
        self.options.extend(['--sample', '2'])
        self.assertIn('"sample": 2', self.invoke(mode='history', live=False))
        self.assertFalse(self.requests)
        self.verify('history')

    def test_absent_second_sample_cannot_start_first(self):
        self.options.extend(['--sample', '2'])
        self.invoke(mode='history', expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_ambiguous_second_sample_cannot_wake(self):
        self.history['photos'].append({'alias': 2, 'stamp': STAMP + 3, 'conflict': False})
        (self.run_dir / 'timeline.private.json').write_text(json.dumps(self.history))
        self.options.extend(['--sample', '2'])
        self.invoke(mode='history', expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_offline_service_feedback_stays_separate_from_pairs(self):
        self.verify('automatic')
        record.write_json(self.home, 'run.private.json', {'program': 'dl04_service', 'format': 1,
                          'revision': 'a' * 40, 'capture': 'pasta-tap-ipv4'})
        record.write_json(self.home, 'result.private.json', {'exit': 0, 'recorder_failed': False})
        record.inspect_capture(self.home, 0)
        path = str(self.home)
        with redirect_stdout(StringIO()) as out:
            self.assertEqual(acks.main(['--service', path]), 0)
        result = json.loads(out.getvalue())
        self.assertTrue(result['receipt_checked'])
        self.assertEqual((result['wakes'], result['duplicate_blocks']), (1, 0))
        self.assertGreater(result['kcp']['counts']['unique'], 0)
        self.assertNotIn(path, out.getvalue())
        with redirect_stdout(StringIO()):
            self.assertEqual(acks.main([path]), 1)
            self.assertEqual(acks.main(['--service', path, path]), 1)
            (self.home / 'capture-summary.json').unlink()
            self.assertEqual(acks.main(['--service', path]), 1)

    def test_preflight_and_cancel_have_no_network_or_state(self):
        self.invoke(live=False)
        self.invoke(expected=1, confirm='')
        self.assertFalse(self.requests)
        self.assertFalse((self.home / 'service').exists())

    def test_no_capture_no_access(self):
        self.recorder.failed = True
        self.invoke(expected=1)
        self.assertFalse(self.requests)
        self.assertFalse((self.home / 'service').exists())

    def test_missing_or_changed_cloud_target_prevents_wake(self):
        self.events.clear()
        self.invoke(expected=1)
        self.assertEqual(len(self.requests), 3)
        self.assertEqual(self.directories, 0)
        self.udp.assert_not_called()

    def test_abort_before_login_and_dns(self):
        self.interrupt('login')
        self.invoke(expected=1)
        self.assertFalse(self.requests)
        self.assertEqual(self.raw.read_bytes(), HEADER)

    def test_stalled_https_capture_stops_before_device_request(self):
        append = self.append
        self.append = lambda _: append(pair(53))  # DNS progress alone cannot prove HTTPS coverage.
        self.invoke(expected=1)
        self.assertEqual(self.requests, ['/api/v3/login'])
        self.assertTrue(self.recorder.failed)
        self.udp.assert_not_called()

    def test_abort_after_device_list_preserves_partial_trace(self):
        self.interrupt('selected')
        self.invoke(expected=1)
        self.assertEqual(len(self.requests), 2)
        self.assertEqual(self.directories, 0)
        self.assertGreater(self.raw.stat().st_size, len(HEADER))

    def test_abort_before_bulk_but_allow_bounded_logout(self):
        self.interrupt('metadata_reply')
        self.invoke(expected=1)
        self.assertNotIn(262, self.first.operations)
        self.assertEqual(self.first.closed, 1)
        self.assertEqual(len(self.first.sent_for(0x00241207)), 1)
