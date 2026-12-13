"""Exercise the pinned service list implementation in its own synthetic sessions."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools import dl04_reference as sdk
from ucon_trailcam_smtp import h4_receive
from ucon_trailcam_smtp.camera import dl04_sd as sd
from ucon_trailcam_smtp.sdk_sdcard import build_list_event, parse_event_record

from .test_dl04_inventory import InventoryFixture
from .test_dl04_sd import PIR, WAKE, T, page, split_list, split_page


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

    def test_deferred_total_pair_with_stills_other_records_and_an_excluded_edge(self):
        # Invented seconds and lengths. Keep the two edge stills and vary the other types.
        rows = [(T - 263 + n, 20 + n if 130 <= n < 138 else 65535, 4, 1) for n in range(264)]
        rows.append((T + 10, 65535, 3, 1))
        options = ['--page-check', '--sd-copy', str(self.card(*rows))]
        before, = self.invoke(options, expected=0)
        self.assertEqual((before['card_stills'], before['card_records'], before['card_padded']),
                         (256, 264, 265))
        self.first.pages = split_list(rows)
        self.second.pages = split_list(rows)
        first, second, result = self.invoke(options + ['--live'])
        self.assertTrue(result['comparison']['equal'])
        self.assertEqual(first['inventory'], second['inventory'])
        self.assertEqual(self.first.controls, self.second.controls)
        for result in (first, second):
            stats = result['attempt']['session']['listing']
            self.assertEqual((stats['total'], stats['unique'], stats['pages']), (265, 265, 3))
            self.assertEqual((stats['deferred_pages'], stats['final_rows']), (2, 13))
            self.assertTrue(stats['zero_based_order'])
            self.assertEqual(stats.get('total_adapter', False), result is second)
            report = result['inventory']
            self.assertEqual((report['at_begin'], report['at_end'], report['selected']), (1, 1, 264))
            self.assertTrue(report['card_stills_equal'])
            self.assertTrue(report['card_records_equal'])
            self.assertTrue(report['card_padded_equal'])
            self.assertEqual((report['card_only'], report['reader_only']), (0, 0))
            self.assertNotIn('card_differences', report)

    def test_paired_lists_can_agree_despite_eight_other_card_differences(self):
        # Synthetic changes exercise the report. The live summaries did not identify the fields.
        rows = [(T - 263 + n, 65535, 4 if n < 140 else 3, 1) for n in range(264)]
        rows[160:168] = [(t, 25, 3, 0) for t, *_ in rows[160:168]]
        rows.append((T + 10, 65535, 3, 1))
        card = self.card(*rows)
        rows[160:168] = [(t, 26, 3, 1) for t, *_ in rows[160:168]]
        self.first.pages = split_list(rows)
        self.second.pages = split_list(rows)
        first, second, result = self.invoke(['--live', '--page-check', '--sd-copy', str(card)])
        self.assertTrue(result['comparison']['equal'])
        self.assertFalse(result['comparison']['order_changed'])
        counts = first['inventory']
        self.assertEqual(counts, second['inventory'])
        self.assertTrue(counts['card_stills_equal'])
        self.assertEqual((counts['motion_stills'], counts['network_stills']), (140, 116))
        self.assertFalse(counts['card_records_equal'])
        self.assertFalse(counts['card_padded_equal'])
        self.assertEqual((counts['card_only'], counts['reader_only']), (8, 8))
        self.assertEqual(counts['card_differences'], {
            'unique_seconds': 8, 'ambiguous_seconds': 0, 'unpaired_card': 0, 'unpaired_reader': 0,
            'length_changed': 8, 'event_changed': 0, 'status_changed': 8,
        })

    def test_unadapted_staged_reader_rejects_the_first_deferred_page(self):
        rows = [(T, n, 3, 1) for n in range(127)]
        pages = [(257, packet[16:]) for packet in split_list(rows)]
        stream = SimpleNamespace(send_ioctrl_batch=Mock(), send_avctrl=Mock(),
                                 poll_ioctrl=Mock(side_effect=[[(961, bytes(368))], [], [], pages]))
        with self.assertRaisesRegex(ValueError, 'Invalid SD record total'):
            sdk.list_events_staged(stream, T, T + 10, flow='app', wait_live=False)

    def test_reference_buffers_until_final_and_preserves_every_record_byte(self):
        rows = [(T, n, 132, 7) for n in range(252)]
        first, last = (packet[16:] for packet in split_list(rows))
        ref = sdk._Reference()
        ref.phase = 'SD query'
        self.assertEqual(list(ref._sdk_pages(first)), [])
        self.assertIsNone(ref.pages.total)
        adapted, final = ref._sdk_pages(last)
        self.assertEqual(adapted[:8] + adapted[10:], first[:8] + first[10:])
        self.assertEqual(first[8:10], bytes(2))
        self.assertEqual(adapted[8:10], last[8:10])
        self.assertEqual(final, last)
        self.assertFalse(ref._pending)

    def test_reference_timeout_before_final_cannot_match(self):
        self.second.pages = [split_page(0, 0, *[(T, n, 3, 1) for n in range(126)])]
        _, second = self.invoke(['--live'], expected=1)
        self.assertEqual(second['attempt']['error_reason'], 'incomplete')
        self.assertIsNone(second['attempt']['session']['listing']['total'])
        self.assertNotIn('inventory', second)

    def test_reference_refuses_bad_terminal_or_missing_page(self):
        rows = [(T, n, 3, 1) for n in range(126)]
        for bad in (split_page(1, 127, PIR, flag=0), split_page(2, 253, PIR),
                    split_page(1, 127, PIR, WAKE), split_page(1, 126, PIR)):
            ref = sdk._Reference()
            ref.phase = 'SD query'
            self.assertEqual(list(ref._sdk_pages(split_page(0, 0, *rows)[16:])), [])
            with self.assertRaises(sdk.CameraError):
                list(ref._sdk_pages(bad[16:]))

    def test_non_still_status_difference_is_visible_across_both_paths_and_card(self):
        rows = [(T, n, 3, 1) for n in range(127)]
        self.first.pages = split_list(rows)
        self.second.pages = split_list(rows[:-1] + [(T, 126, 3, 0)])
        first, second, result = self.invoke(['--live', '--sd-copy', str(self.card(*rows))], expected=1)
        self.assertTrue(first['inventory']['card_records_equal'])
        self.assertTrue(second['inventory']['card_stills_equal'])
        self.assertFalse(second['inventory']['card_records_equal'])
        self.assertEqual((second['inventory']['card_only'], second['inventory']['reader_only']), (1, 1))
        self.assertFalse(result['comparison']['equal'])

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
