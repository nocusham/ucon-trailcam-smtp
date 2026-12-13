"""Exercise the pinned service list implementation in its own synthetic sessions."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from tools import dl04_reference as sdk
from ucon_trailcam_smtp import h4_receive
from ucon_trailcam_smtp.camera import dl04_sd as sd
from ucon_trailcam_smtp.sdk_sdcard import build_list_event, parse_event_record

from .test_dl04_inventory import InventoryFixture
from .test_dl04_sd import PIR, WAKE, T, page


class SDKInventoryChecks(InventoryFixture, unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(h4_receive, 'time', SimpleNamespace(monotonic=self.clock)))
        self.enterContext(patch.object(sdk, 'monotonic', self.clock))

    def test_native_codec_matches_sdk_for_flagged_record_and_query(self):
        first, last = sd.query_bounds(T, T + 10)
        self.assertEqual(sd.list_request(T, T + 10)[16:], build_list_event(first, last))
        payload = page(1, (T, 65535, 132, 7))[16:]
        parsed = parse_event_record(payload[12:])
        native, = sd.decode_page(payload).records
        for key in ('start_time', 'length', 'src_event', 'src_status', 'event_type'):
            self.assertEqual(getattr(native, key), getattr(parsed, key))

    def test_separate_sdk_and_native_sessions_same_window_different_page_order(self):
        self.second.pages = [page(2, WAKE), page(2, WAKE), page(2, PIR)]
        first, second, result = self.invoke(['--live'])
        self.assertTrue(result['comparison']['equal'])
        self.assertTrue(result['comparison']['order_changed'])
        self.assertEqual(first['inventory'], second['inventory'])
        self.assertEqual(second['attempt']['session']['listing'],
                         {'pages': 3, 'total': 2, 'unique': 2, 'duplicates': 1})
        self.assertEqual(self.first.controls, self.second.controls)
        for peer in (self.first, self.second):
            self.assertEqual(peer.server.get_outbound_packets(), 0)
        self.assertEqual(self.directories, 2)
        self.assertEqual(self.requests, ['/api/v3/login', '/api/v2/user/device_list', '/api/v2/user/device_list'])
        self.assertEqual(sum(self.sleeps), 300)
        self.assertEqual((self.first.closed, self.second.closed), (1, 1))
        self.assertNotEqual(self.first.sent_for(0x00241205)[0][88:92], self.second.sent_for(0x00241205)[0][88:92])

    def test_wide_card_window_exercises_pagination_and_both_real_edges(self):
        rows = [(T - n, 65535, 4, 1) for n in range(256, -1, -1)] + [(T + 11, 65535, 3, 1)]
        root = self.card(*rows)
        options = ['--page-check', '--sd-copy', str(root)]
        result, = self.invoke(options, expected=0)
        self.assertEqual(result['card_stills'], 256)
        self.assertEqual(result['span_seconds'], 266)
        self.assertFalse(self.requests)
        self.first.pages = [page(258, *rows[:255]), page(258, *rows[255:])]
        self.second.pages = [page(258, *rows[128:]), page(258, *rows[:128])]
        first, second, result = self.invoke(options + ['--live'])
        self.assertTrue(result['comparison']['equal'])
        self.assertTrue(result['comparison']['order_changed'])
        self.assertEqual(first['inventory'], second['inventory'])
        counts = first['inventory']
        self.assertTrue(counts['card_stills_equal'])
        self.assertTrue(counts['multiple_pages_required'])
        self.assertEqual(counts['selected'], 256)
        self.assertEqual((counts['before_begin'], counts['at_begin'], counts['at_end']), (1, 1, 1))
        self.assertEqual(self.first.controls, self.second.controls)
        self.assertIn(sd.list_request(T - 255, T + 11), self.first.controls)

    def test_different_source_status_fails_despite_equal_counts(self):
        self.second.pages = [page(2, PIR, (T + 2, 65535, 3, 0))]
        _, _, result = self.invoke(['--live'], expected=1)
        self.assertFalse(result['comparison']['equal'])
        self.assertEqual(result['comparison']['native_only'], 1)
        self.assertEqual(result['comparison']['reference_only'], 1)

    def test_missing_reference_page_never_becomes_a_match(self):
        self.second.pages = [page(3, PIR, WAKE)]
        _, second = self.invoke(['--live'], expected=1)
        self.assertEqual(second['attempt']['error_reason'], 'incomplete')
        self.assertEqual(self.second.closed, 1)
        self.assertNotIn('inventory', second)

    def test_index_mismatch_stops_before_second_wake(self):
        first, = self.invoke(['--live', '--sd-copy', str(self.card(PIR))], expected=1)
        self.assertFalse(first['inventory']['card_stills_equal'])
        self.assertFalse(self.sleeps)
        self.assertFalse(self.second.contacts)

    def test_sdk_short_empty_rdt_reply_does_not_prove_equality(self):
        self.first.pages = self.second.pages = [page(0)]
        first, second = self.invoke(['--live'], expected=1)
        self.assertEqual(first['inventory']['selected'], 0)
        self.assertEqual(second['attempt']['error_reason'], 'timeout')
        self.assertNotIn('inventory', second)

    def test_contradiction_after_sdk_completion_in_same_message(self):
        self.second.pages = [page(2, PIR, WAKE) + page(3, WAKE)]
        _, second = self.invoke(['--live'], expected=1)
        self.assertEqual(second['attempt']['error_reason'], 'incomplete')
        self.assertNotIn('inventory', second)

    def test_trailing_sdk_page_with_another_identity_is_rejected(self):
        self.second.tail = [page(2, (T, 65535, 4, 2))]
        _, second = self.invoke(['--live'], expected=1)
        self.assertEqual(second['attempt']['error_reason'], 'invalid')
        self.assertNotIn('inventory', second)

    def test_rejected_header_is_diagnosed_without_retry_or_reference_access(self):
        invalid = bytearray(page(2, PIR))
        invalid[16:20] = b'priv'
        self.first.pages = [bytes(invalid)]
        self.first.tail = [page(2, WAKE)]
        result, = self.invoke(['--live', '--sd-copy', str(self.card(PIR))], expected=1)
        self.assertEqual(result['attempt']['error_reason'], 'invalid')
        self.assertNotIn('inventory', result)
        session = result['attempt']['session']
        self.assertTrue(session['list_acked'])
        self.assertTrue(session['local_closed'])
        self.assertEqual(session['listing']['pages'], 0)
        rejection = session['listing']['rejection']
        self.assertEqual(rejection['check'], 'nonzero_channel')
        self.assertNotIn('priv', repr(rejection))
        first, second = rejection['samples']
        self.assertEqual(first['nonzero_offsets'], [0, 1, 2, 3, 6])
        self.assertEqual(first['slots_in_range'], 1)
        self.assertTrue(second['channel_zero'])
        self.assertEqual((first['distinct_card_matches'], second['distinct_card_matches']), (1, 0))
        self.assertFalse(self.sleeps)
        self.assertFalse(self.second.contacts)
        self.assertEqual(self.directories, 1)

    def test_stops_after_first_failure(self):
        self.first.pages = []
        first, = self.invoke(['--live'], expected=1)
        self.assertEqual(first['attempt']['error_reason'], 'timeout')
        self.assertFalse(self.sleeps)
        self.assertFalse(self.second.contacts)

    def test_sdk_pin_checked_before_any_login(self):
        with patch.object(sdk, 'version', return_value='0.1.15'):
            self.invoke(['--live'], expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()
