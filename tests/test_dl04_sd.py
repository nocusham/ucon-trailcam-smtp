"""Synthetic DL04 RDT list traffic across two in-memory KCP endpoints."""
import struct
import unittest
from ipaddress import IPv4Address
from unittest.mock import patch

from ucon_trailcam_smtp.camera import (
    CameraError,
    Device,
    ReadSession,
    Reason,
    Recording,
    Stage,
)
from ucon_trailcam_smtp.camera import dl04_relay as relay
from ucon_trailcam_smtp.camera import dl04_sd as sd
from ucon_trailcam_smtp.camera.dl04 import match_photo

from .test_dl04_relay import (
    ADDRESS,
    CONV,
    MEDIA,
    PASSWORD,
    SETTINGS,
    UID,
    Clock,
    MemoryRelay,
)

T = 1767225600
PIR = (T, 65535, 4, 1)
WAKE = (T + 2, 65535, 3, 1)


def page(total, *rows):
    body = struct.pack('<6xBBH2x', 60, len(rows), total)
    body += b''.join(struct.pack('<IHBB', *row) for row in rows)
    return struct.pack('<4I', 4, 0, len(body), 257) + body


def split_page(tag, total, *rows, flag=None):
    """Synthetic native header. Change only the two page fields for this layout."""
    packet = bytearray(page(total, *rows))
    packet[21] = tag
    packet[22] = int(total != 0) if flag is None else flag
    return bytes(packet)


def split_list(rows):
    return [split_page(i // 126, len(rows) if i + 126 >= len(rows) else 0, *rows[i:i + 126])
            for i in range(0, len(rows), 126)]


class ListRelay(MemoryRelay):
    def __init__(self, clock):
        super().__init__(clock)
        self.pages = [page(2, PIR), page(2, WAKE)]
        self.initial = [SETTINGS]
        self.tail = [SETTINGS]
        self.stop_reply = []

    def sendto(self, packet, peer):
        assert peer == self.contacts[0]
        return self.send(packet)

    def recvfrom(self, size):
        return self.recv(size), self.contacts[0]

    def respond(self, messages):
        if messages is self.after:
            kind, _, _, code = struct.unpack_from('<4I', self.controls[-1])
            if kind == 1:
                messages = self.stop_reply
            elif code == 256:
                messages = self.pages
            elif code == 960:
                messages = self.initial if len(self.controls) == 1 else self.tail
            elif code == 8474:
                messages = []
            else:
                raise AssertionError('unapproved request')
        super().respond(messages)


class PageTests(unittest.TestCase):
    def test_padding_and_unsigned_limits(self):
        self.assertEqual(sd.query_bounds(0, 1), (0, 7))
        self.assertEqual(sd.query_bounds(0xfffffffe, 0xffffffff), (0xfffffff8, 0xffffffff))
        for a, b in ((False, 1), (-1, 0), (1, 1), (3, 2), (1, 2**32), (1.0, 3)):
            with self.subTest(a=a, b=b), self.assertRaises(CameraError):
                sd.list_request(a, b)

    def test_exact_size_channel_and_count(self):
        good = page(1, PIR)[16:]
        for payload in (b'', good[:11], good[:-1], good + b'x', b'\x01' + good[1:], page(0, PIR)[16:]):
            with self.assertRaises(CameraError) as err:
                sd.decode_page(payload)
            self.assertEqual(err.exception.reason, Reason.INVALID)

    def test_preserve_first_record_and_status_and_mask_event_only_for_matching(self):
        result = sd.decode_page(page(2, (T, 65535, 132, 200), (T, 0, 3, 0))[16:])
        self.assertEqual(result.records, (Recording(T, 65535, 4, 132, 200), Recording(T, 0, 3, 3, 0)))

    def test_first_rejection_distinguishes_header_checks_without_accepting_rows(self):
        valid = page(1, PIR)[16:]
        for payload, cause in (
            (valid[:11], 'short_header'), (valid + b'x', 'count_size_mismatch'),
            (valid[:-1], 'count_size_mismatch'), (b'\1' + valid[1:], 'nonzero_channel'),
            (page(0, PIR)[16:], 'count_exceeds_total'), (bytes(12 + 256 * 8), 'page_size_limit'),
        ):
            with self.subTest(cause=cause):
                evidence = sd.ListEvidence()
                inventory = sd.Inventory(T, T + 10, evidence)
                with self.assertRaises(CameraError):
                    inventory.add(payload)
                self.assertEqual(evidence.rejection.check, cause)
                self.assertEqual(evidence.rejection.samples[0]['body_bytes'], len(payload))
                self.assertEqual((evidence.pages, evidence.total, evidence.unique), (0, None, 0))
                with self.assertRaises(CameraError):
                    inventory.add(valid)
                self.assertFalse(inventory.complete)

    def test_structural_sample_does_not_infer_padded_entries_or_an_extended_count(self):
        rejected = sd.Rejection('count_size_mismatch')
        rejected.observe(page(1, PIR)[16:] + bytes(8), T, T + 5)
        rejected.observe(page(257, PIR)[16:] + struct.pack('<IHBB', *WAKE) * 256, T, T + 5)
        padded, larger = rejected.samples
        self.assertEqual((padded['slots'], padded['slots_in_range'], padded['surplus_zero']), (2, 1, True))
        self.assertEqual((larger['slots'], larger['slots_in_range'], larger['surplus_zero']), (257, 257, False))
        self.assertEqual((larger['count'], larger['total']), (1, 257))
        self.assertNotIn(str(T), repr(rejected))

    def test_deferred_total_never_escapes_in_a_completed_page(self):
        rows = [(T, i, 3, 1) for i in range(265)]
        first, middle, last = split_list(rows)
        stats = sd.ListEvidence()
        inventory = sd.Inventory(T, T + 10, stats)
        self.assertIsNone(sd.decode_page(first[16:]).total)
        for packet in (first, middle):
            inventory.add(packet[16:])
            self.assertIsNone(stats.total)
            self.assertFalse(inventory.complete)
            with self.assertRaises(CameraError) as err:
                inventory.finish()
            self.assertEqual(err.exception.reason, Reason.INCOMPLETE)
        inventory.add(last[16:])
        self.assertTrue(inventory.complete)
        self.assertEqual([p.total for p in inventory.finish()], [265, 265, 265])
        self.assertEqual([r.key for p in inventory.finish() for r in p.records], rows)
        self.assertEqual((stats.pages, stats.deferred_pages, stats.final_rows), (3, 2, 13))
        self.assertTrue(stats.zero_based_order)

    def test_only_observed_full_page_can_defer_total(self):
        rows = [(T, i, 3, 1) for i in range(127)]
        first = split_page(0, 0, *rows[:126])[16:]
        for packet in (split_page(0, 0, *rows[:125]), split_page(0, 0, *rows),
                       split_page(0, 0, *rows[:126], flag=1)):
            with self.assertRaises(CameraError):
                sd.decode_page(packet[16:])
        for index in (0, 4, 10, 11):
            with self.assertRaises(CameraError):
                sd.decode_page(first[:index] + b'\x01' + first[index + 1:])

    def test_deferred_pages_require_a_consistent_final_marker_and_coverage(self):
        rows = [(T, i, 3, 1) for i in range(126)]
        for final, check in (
                (page(0), 'invalid_final_page'), (split_page(1, 126, PIR), 'invalid_final_page'),
                (split_page(1, 127, PIR, flag=0), 'invalid_final_page'),
                (split_page(1, 128, PIR), 'missing_records_at_end'),
                (split_page(1, 127, PIR, WAKE), 'excess_distinct_records')):
            stats = sd.ListEvidence()
            inventory = sd.Inventory(T, T + 10, stats)
            inventory.add(split_page(0, 0, *rows)[16:])
            with self.assertRaises(CameraError):
                inventory.add(final[16:])
            self.assertEqual(stats.rejection.check, check)
            self.assertFalse(inventory.complete)

    def test_terminal_total_cannot_hide_a_repeated_final_page(self):
        rows = [(T, i, 3, 1) for i in range(252)]
        stats = sd.ListEvidence()
        inventory = sd.Inventory(T, T + 10, stats)
        inventory.add(split_page(0, 0, *rows[:126])[16:])
        inventory.add(split_page(1, 0, *rows[126:])[16:])
        with self.assertRaises(CameraError):
            inventory.add(split_page(2, 252, rows[-1])[16:])
        self.assertEqual(stats.rejection.check, 'no_new_final_records')
        self.assertFalse(inventory.complete)

    def test_deferred_duplicates_cannot_inflate_coverage_or_restart_after_a_total(self):
        rows = [(T, i, 3, 1) for i in range(127)]
        first, last = split_list(rows)
        stats = sd.ListEvidence()
        inventory = sd.Inventory(T, T + 10, stats)
        for packet in (first, first, last, last):
            inventory.add(packet[16:])
        self.assertTrue(inventory.complete)
        self.assertEqual((stats.unique, stats.duplicates), (127, 127))
        self.assertFalse(stats.zero_based_order)
        with self.assertRaises(CameraError):
            inventory.add(first[16:])
        self.assertFalse(inventory.complete)

    def test_explicit_empty_is_distinct_from_no_reply(self):
        inventory = sd.Inventory(T, T + 1, sd.ListEvidence())
        with self.assertRaises(CameraError) as caught:
            inventory.finish()
        self.assertEqual(caught.exception.reason, Reason.TIMEOUT)
        inventory.add(page(0)[16:])
        self.assertEqual(inventory.finish()[0].records, ())

    def test_repeated_page_cannot_extend_the_budget(self):
        inventory = sd.Inventory(T, T + 1, sd.ListEvidence())
        for _ in range(1024):
            inventory.add(page(2, PIR)[16:])
        with self.assertRaises(CameraError) as caught:
            inventory.add(page(2, PIR)[16:])
        self.assertEqual(caught.exception.reason, Reason.INCOMPLETE)

    def test_duplicate_identical_seconds_and_flags(self):
        stats = sd.ListEvidence()
        inventory = sd.Inventory(T - 5, T + 6, stats)
        inventory.add(page(3, PIR, PIR)[16:])
        inventory.add(page(3, (T, 65535, 132, 1), (T, 65535, 4, 2))[16:])
        self.assertEqual((stats.pages, stats.duplicates, stats.unique), (2, 1, 3))
        rows = tuple(r for p in inventory.finish() for r in p.records)
        with self.assertRaises(CameraError) as err:
            match_photo(T - 5, T + 6, rows, T, [])
        self.assertEqual(err.exception.reason, Reason.AMBIGUOUS)


class InventoryTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.peer = ListRelay(self.clock)
        self.enterContext(patch.object(relay, 'socket', return_value=self.peer))
        self.enterContext(patch.object(relay, 'monotonic', self.clock))
        self.enterContext(patch.object(relay.secrets, 'token_bytes', return_value=CONV))
        with patch.object(IPv4Address, 'is_global', True):
            self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS, listing=True)
        self.device = Device(UID, lambda: self.reader)

    def run_list(self, error=None):
        rows = None
        with self.assertRaises(CameraError) as err, ReadSession(self.device) as session:
            rows = session.list_events(T, T + 10)
        self.assertEqual((err.exception.stage, err.exception.reason),
                         (Stage.LIST, error) if error else (Stage.CLOSE, Reason.UNCONFIRMED))
        self.assertEqual(self.peer.closed, 1)
        self.assertTrue(self.reader.evidence.local_closed)
        self.assertEqual(self.reader.inventory, ())
        self.assertEqual(len(self.peer.sent_for(0x00241207)), 1)
        return rows

    def test_complete_reordered_overlapping_pages_filter_only_after_coverage(self):
        prior, last = (T - 1, 8, 4, 0), (T + 10, 65535, 4, 1)
        first = page(4, WAKE, last)
        second = page(4, PIR, WAKE, prior)
        self.peer.pages = [first[:13], first[13:] + first + MEDIA + second[:19], second[19:]]
        rows = self.run_list()
        self.assertEqual([r.key for r in rows], [WAKE, PIR])
        self.assertEqual(self.peer.controls, [sd.SETTINGS, sd.COMPANION, sd.STOP_LIVE,
                                              sd.list_request(T, T + 10), sd.SETTINGS])
        self.assertEqual(self.reader.evidence.listing, sd.ListEvidence(3, 4, 4, 3))
        self.assertTrue(self.reader.evidence.list_acked)

    def test_split_list_reassembled_across_message_boundaries(self):
        rows = [(T, n, 3, 1) for n in range(265)]
        first, middle, last = split_list(rows)
        self.peer.pages = [first[:28], first[28:] + middle[:13], middle[13:] + SETTINGS + last]
        self.assertEqual([r.key for r in self.run_list()], rows)
        self.assertEqual(self.reader.evidence.listing.unique, 265)

    def test_missing_final_response_times_out_as_incomplete(self):
        self.peer.pages = [split_page(0, 0, *[(T, n, 3, 1) for n in range(126)])]
        self.run_list(Reason.INCOMPLETE)
        self.assertIsNone(self.reader.evidence.listing.total)
        self.assertEqual(self.reader.evidence.listing.unique, 126)

    def test_one_large_page_crosses_kcp_segments(self):
        rows = [(T, n, 3, 1) for n in range(255)]
        self.peer.pages = [page(255, *rows)]
        self.assertEqual([r.key for r in self.run_list()], rows)

    def test_settings_only_session_sends_no_list(self):
        with patch.object(IPv4Address, 'is_global', True):
            self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS)
        self.run_list(Reason.UNAVAILABLE)
        self.assertEqual(self.peer.controls, [sd.SETTINGS])

    def test_explicit_empty(self):
        self.peer.pages = [page(0)]
        self.assertEqual(self.run_list(), ())

    def test_call_requires_ready_and_allows_only_one_query_per_binding(self):
        with self.assertRaises(CameraError):
            self.reader.pages(T, T + 10)
        with self.assertRaises(CameraError) as err, ReadSession(self.device) as session:
            self.assertEqual(len(session.list_events(T, T + 10)), 2)
            session.list_events(T, T + 10)
        self.assertEqual(err.exception.reason, Reason.CLOSED)
        self.assertEqual(self.peer.controls.count(sd.list_request(T, T + 10)), 1)

    def test_missing_page_and_repeated_rows_do_not_complete(self):
        self.peer.pages = [page(2, PIR), page(2, PIR)]
        self.run_list(Reason.INCOMPLETE)
        self.assertGreaterEqual(len(self.peer.sent_for(0x00241405)), 19)
        self.assertLess(self.clock.now, 32)

    def test_empty_page_with_nonzero_total(self):
        self.peer.pages = [page(2)]
        self.run_list(Reason.INCOMPLETE)

    def test_changed_total_after_complete_page_in_same_message(self):
        self.peer.pages = [page(1, PIR) + page(2, WAKE)]
        self.run_list(Reason.INCOMPLETE)

    def test_excess_unique_entries(self):
        self.peer.pages = [page(1, PIR) + page(1, WAKE)]
        self.run_list(Reason.INVALID)

    def test_trailing_reply_acknowledged_and_duplicate_counted(self):
        self.peer.tail = [SETTINGS, page(2, WAKE)]
        self.run_list()
        self.assertEqual(self.peer.server.get_outbound_packets(), 0)
        self.assertEqual(self.reader.evidence.listing, sd.ListEvidence(3, 2, 2, 1))

    def test_contradiction_in_trailing_datagram(self):
        self.peer.tail = [page(3, PIR)]
        self.run_list(Reason.INCOMPLETE)

    def test_invalid_length(self):
        self.peer.pages = [struct.pack('<4I', 4, 0, 11, 257) + bytes(11)]
        self.run_list(Reason.INVALID)

    def test_rejection_holds_first_error_and_bounds_the_diagnostic_tail(self):
        invalid = page(0, PIR)
        self.peer.pages = [invalid + page(1, PIR)]
        self.peer.tail = [SETTINGS + page(1, WAKE) * 12]
        self.run_list(Reason.INVALID)
        stats = self.reader.evidence.listing
        self.assertEqual((stats.pages, stats.total, stats.unique), (0, None, 0))
        self.assertEqual(stats.rejection.check, 'count_exceeds_total')
        self.assertEqual(len(stats.rejection.samples), 8)
        self.assertIsNone(stats.rejection.samples[1]['header_error'])
        self.assertEqual(self.peer.controls.count(sd.list_request(T, T + 10)), 1)

    def test_outer_frame_limit_is_distinct_from_a_rejected_page(self):
        for kind, code in ((4, 257), (0x11, 0)):
            stats = sd.ListEvidence()
            prefix = bytearray(struct.pack('<4I', kind, 0, 2 ** 31, code))
            with self.assertRaises(CameraError):
                list(relay._frames(bytearray(), prefix, stats))
            cause = 'list_frame_size_limit' if code == 257 else 'other_frame_size_limit'
            self.assertEqual(stats.rejection.check, cause)
            self.assertEqual(stats.rejection.samples, [])

    def test_rejection_drain_failure_does_not_hide_primary_error(self):
        self.peer.pages = [page(0, PIR)]
        self.peer.tail = [struct.pack('<4I', 4, 0, 2 ** 31, 257)]
        self.run_list(Reason.INVALID)
        self.assertEqual(self.reader.evidence.listing.rejection.check, 'count_exceeds_total')

    def test_off_interval_response_cannot_count_as_empty(self):
        self.peer.pages = [page(1, (T - 7, 65535, 4, 1))]
        self.run_list(Reason.INVALID)

    def test_late_partial_old_reply_and_unrelated_frames_do_not_complete_a_list(self):
        stale = page(1, PIR)
        self.peer.initial = [SETTINGS + stale]
        self.peer.stop_reply = [stale[:10]]
        self.peer.pages = [stale[10:] + MEDIA + SETTINGS]
        self.run_list(Reason.TIMEOUT)

    def test_second_settings_reply_is_not_an_empty_list(self):
        self.peer.pages = []
        self.run_list(Reason.TIMEOUT)
        self.assertTrue(self.reader.evidence.list_acked)

    def test_invalid_time_does_not_send_list_or_stop_live(self):
        with self.assertRaises(CameraError) as caught, ReadSession(self.device) as session:
            session.list_events(T, 2**32)
        self.assertEqual(caught.exception.reason, Reason.INVALID)
        self.assertEqual(self.peer.controls, [sd.SETTINGS, sd.COMPANION])
