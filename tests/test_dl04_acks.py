"""Synthetic KCP feedback, with no socket or camera access."""
import struct
import unittest

from tools import dl04_acks as acks
from ucon_trailcam_smtp.camera import _p4p as wire

from .test_dl04_record import segment


def feedback(sn, una, command=82, *, clock=0, window=100):
    return struct.pack('<IBBHIIII', 31, command, 0, window, clock, sn, una, 0)


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.trace = acks._Attempt((10000, 20000, 30000))

    def packet(self, us, body, incoming=True, flow=b'x'):
        envelope = wire.encode(wire.RELAY_DATA if incoming else 0x00241409, body)
        self.trace.observe(us * 1000, incoming, flow, envelope)

    def report(self):
        totals = acks._Totals()
        totals.add(self.trace)
        return totals.report()

    def test_direct_and_cumulative_coverage_mixed_copies_and_phase_edges(self):
        self.packet(0, segment(1) + segment(2) + segment(3))
        self.packet(2, feedback(3, 1), False)
        self.packet(4, segment(1) + feedback(3, 0))
        self.packet(5, feedback(1, 4), False)
        self.packet(5, segment(2))
        self.packet(10, segment(3))
        self.packet(20, segment(1))
        self.packet(30, segment(1))
        row = self.report()
        self.assertEqual(row['counts'], {'unique': 3, 'repeats': 5, 'repeated_keys': 3,
                         'mixed_with_repeat': 1, 'repeat_only': 4, 'copies_before': 1, 'copies_after': 3,
                         'copies_tie': 1, 'direct_first': 1, 'cumulative_first': 1, 'both_first': 1})
        self.assertEqual(row['repeat_phase'], {'before_data': 2, 'transfer': 1, 'tail': 1, 'after_logout': 1})
        self.assertEqual(row['us_p50_p90_p99']['first_feedback'], [5, 5, 5])
        self.assertEqual(row['us_p50_p90_p99']['repeat_after_feedback'], [15, 25, 25])

    def test_wrong_flow_conversation_early_ack_and_missing_feedback(self):
        self.packet(0, feedback(1, 2), False)
        self.packet(1, segment())
        self.packet(2, feedback(1, 2), False, b'y')
        self.packet(3, segment(1, b'', conv=555), False)
        self.packet(4, segment())
        row = self.report()
        self.assertEqual(row['counts']['no_feedback'], 1)
        self.assertEqual(row['counts']['copies_unknown'], 1)
        self.assertIsNone(row['us_p50_p90_p99']['first_feedback'])

    def test_una_wrap_and_non_ack_header(self):
        self.packet(0, segment(0) + segment(0xffffffff))
        self.packet(1, feedback(0, 0, 84), False)
        self.packet(3, feedback(0, 1), False)
        row = self.report()
        self.assertEqual(row['counts']['cumulative_first'], 1)
        self.assertEqual(row['counts']['both_first'], 1)
        self.assertEqual(row['us_p50_p90_p99']['feedback_once'], [1, 3, 3])

    def test_sender_timestamp_wrap_ack_grouping_una_and_sequence_runs(self):
        for sn in (0xfffffffe, 0xffffffff, 0, 3):
            self.packet(1, segment(sn, clock=0xfffffff0))
        self.packet(2, feedback(0xfffffffe, 1, clock=0xfffffff0, window=0)
                    + feedback(0xffffffff, 1, window=4), False)
        self.packet(3, feedback(0, 1, clock=0xfffffff0, window=8), False)
        for sn, ts in ((0, 16), (0xffffffff, 0xfffffff0), (0xfffffffe, 0xffffffef), (3, 0), (0, 17)):
            self.packet(4, segment(sn, clock=ts))
        t = self.report()['transport']
        self.assertEqual(t['counts'], {'ack_segments': 3, 'ack_grouped': 1, 'ack_single': 1,
                         'first_ack_echo': 2, 'first_ack_different_ts': 1, 'after_una': 4,
                         'without_prior_una': 1, 'ts_forward': 3, 'ts_same': 1, 'ts_backward_or_half': 1})
        self.assertEqual(t['forward_ticks_p50_p90_p99'], [32, 33, 33])
        self.assertEqual(t['window_min_median_max'], {'in': [100] * 3, 'out': [0, 4, 8]})
        self.assertEqual((t['runs'], t['longest_run'], t['singleton_runs']), (2, 3, 1))

    def test_quarters_only_for_self_contained_consistent_file_headers(self):
        def block(n, kind=3):
            return (struct.pack('<4I', 4, 0, 1224, 263)
                    + struct.pack('<4xI2xBxHHII', 20, kind, 4, n, 1200 * n, 1200) + bytes(1200))
        for n in range(4):
            for _ in range(n + 1):
                self.packet(10, segment(n, block(n)))
        self.packet(10, segment(5, block(2), fragment=1))
        self.packet(10, segment(6, block(1, kind=2)))
        self.packet(10, segment(7, block(4)))
        self.packet(10, segment(8, block(1)[:-1]))
        t = self.report()['transport']
        self.assertEqual(t['file_keys_by_quarter'], [1, 1, 1, 1])
        self.assertEqual(t['file_copies_by_quarter'], [0, 1, 2, 3])

    def test_reject_conflicts_and_malformed_feedback(self):
        self.packet(0, segment())
        with self.assertRaises(ValueError):
            self.packet(1, segment(fragment=1))
        with self.assertRaises(ValueError):
            self.packet(2, feedback(1, 2) + b'?', False)
