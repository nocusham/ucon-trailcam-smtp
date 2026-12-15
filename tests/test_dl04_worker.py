"""One real worker with generated capture frames, mocked account, and an in-memory relay."""
import json
from contextlib import redirect_stdout
from io import StringIO
from unittest import TestCase
from unittest.mock import patch

from tools import dl04_pcap as pcap
from tools import dl04_worker as worker

from .test_dl04_original import NAME, STAMP, T
from .test_dl04_record import HEADER, entry, frame
from .test_dl04_relay import PASSWORD
from .test_dl04_service import ServiceFixture
from .test_dl04_session_probe import PRIVATE


class WorkerTests(ServiceFixture, TestCase):
    def setUp(self):
        super().setUp()
        self.now = self.enterContext(patch('time.time', return_value=T))
        self.alarms = self.enterContext(patch.object(worker.trailcam_service, 'dispatch_due'))

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now.return_value += 30

    def trial(self, *, download=True, expected=0, confirm='START', live=True):
        args = ['--secrets-file', str(self.file), '--zone', 'UTC']
        if download:
            args.append('--download-one')
        if live:
            args.append('--live')
        with redirect_stdout(StringIO()) as out, patch('builtins.input', return_value=confirm):
            status = worker.main(args)
        result = out.getvalue()
        self.assertEqual(status, expected, result)
        for value in (*PRIVATE.values(), NAME, PASSWORD, 'private-item', str(self.home), str(STAMP)):
            self.assertNotIn(value, result)
        self.smtp.assert_not_called()
        self.alarms.assert_not_called()
        return json.loads([line for line in result.splitlines() if line.startswith('{')][-1])

    def test_offline_preflight_cancel_and_failed_capture(self):
        self.assertFalse(self.trial(live=False)['network'])
        self.trial(expected=1, confirm='')
        self.recorder.failed = True
        self.trial(expected=1)
        self.assertFalse(self.requests)
        self.assertFalse((self.home / 'service').exists())
        self.udp.assert_not_called()

    def test_recorded_worker_receipt_eligible_only_after_later_poll(self):
        result = self.trial()
        self.assertEqual(result['cycles'], [
            {'cycle': 1, 'events': 0, 'receipts': 0, 'eligible': 0},
            {'cycle': 2, 'events': 1, 'receipts': 1, 'eligible': 0},
            {'cycle': 3, 'events': 1, 'receipts': 1, 'eligible': 1}])
        self.assertEqual(result['wakes'], 1)
        self.assertFalse(result['smtp'])
        self.assertEqual(len(self.sleeps), 2)
        self.assertEqual(self.requests, ['/api/v3/login', '/api/v2/user/device_list'] +
                         ['/api/user/qry/cloudvideo/list/v2'] * 2)
        self.assertEqual((self.udp.call_count, self.directories, self.first.closed), (1, 1, 1))
        self.recorder.log(event='finished', exit_code=0)
        review = pcap.review(self.home)
        self.assertTrue(review['attempts_reconciled'])
        self.assertEqual(review['status'], 'checked')
        self.assertFalse(any(review['captured_minus_socket']['relay'].values()))
        rows, _ = pcap.read_events(self.home)
        keys = ['ready', 'account', 'login', 'devices', 'directory_dns', 'relay',
                'verified', 'local_closed', 'end', 'finished']
        self.assertEqual([r['event'] for r in rows if r.get('event') in keys], keys)

    def test_second_due_event_is_left_pending(self):
        self.events.append(dict(self.events[0], itemid='later', et_utc=STAMP + 25))
        state = self.trial()['cycles'][-1]
        self.assertEqual((state['events'], state['receipts'], state['eligible']), (2, 1, 1))
        self.assertEqual(self.udp.call_count, 1)

    def test_delayed_competitor_holds_original_on_followup_poll(self):
        async def late(seconds):
            await self.sleep(seconds)
            if len(self.sleeps) == 2:
                self.events.append(dict(self.events[0], itemid='late', et_utc=STAMP + 2))
        with patch.object(worker.asyncio, 'sleep', late):
            state = self.trial()['cycles'][-1]
        self.assertEqual((state['events'], state['receipts'], state['eligible']), (2, 1, 0))
        self.assertEqual(self.udp.call_count, 1)

    def test_cloud_only_mode_never_uses_relay(self):
        result = self.trial(download=False)
        self.assertEqual((result['wakes'], result['cycles'][-1]['events']), (0, 1))
        self.udp.assert_not_called()

    def test_recorder_loss_before_first_request(self):
        self.interrupt('login')
        self.trial(expected=1)
        self.assertFalse(self.requests or self.sleeps)
        self.assertEqual(self.raw.read_bytes(), HEADER)

    def test_stalled_capture_after_login_stops_device_request(self):
        self.append = lambda _: None
        self.trial(expected=1)
        self.assertEqual(self.requests, ['/api/v3/login'])
        self.assertTrue(self.recorder.failed)
        self.assertFalse(self.sleeps)

    def test_previous_https_does_not_cover_a_one_way_device_request(self):
        append = self.append
        self.append = lambda data: append(entry(frame(443)) if self.requests else data)
        self.trial(expected=1)
        self.assertEqual(len(self.requests), 2)
        self.assertTrue(self.recorder.failed)
        self.assertFalse(self.sleeps)

    def test_capture_loss_during_read_closes_locally_and_stops_polls(self):
        self.interrupt('metadata_reply')
        self.trial(expected=1)
        self.assertEqual(len(self.sleeps), 1)
        self.assertNotIn(262, self.first.operations)
        self.assertEqual((len(self.first.sent_for(0x00241207)), self.first.closed), (1, 1))
        self.assertGreater(self.raw.stat().st_size, len(HEADER))

    def test_one_failed_read_never_enters_next_cycle(self):
        self.first.meta = []
        self.trial(expected=1)
        self.assertEqual((len(self.sleeps), self.udp.call_count, self.first.closed), (1, 1, 1))
        self.assertEqual(len(self.requests), 3)
