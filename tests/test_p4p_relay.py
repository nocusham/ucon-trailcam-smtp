"""Offline unit tests for shared P4P endpoint validation, directory parsing and multi-relay wake."""
import json
import unittest
from dataclasses import asdict
from ipaddress import IPv4Address
from unittest.mock import patch

from ucon_trailcam_smtp.camera import CameraError, Device, ReadSession, Reason, Stage
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_relay as relay
from ucon_trailcam_smtp.camera import p4p_relay
from ucon_trailcam_smtp.camera.dl04_metrics import MeasuredSocket, Meter

from .test_dl04_discovery import reply as directory_reply
from .test_dl04_relay import ADDRESS, CONV, PASSWORD, UID, Clock, MemoryRelay, wake_reply

UID_FIELD = wire.field(UID, 20)
PEER_1 = (ADDRESS, 20001)
PEER_2 = ('192.0.2.33', 23456)
PEER_3 = ('192.0.2.44', 34567)
PEER_4 = ('192.0.2.55', 21000)
FOREIGN_IP = ('203.0.113.99', 20001)
FOREIGN_PORT = (ADDRESS, 29999)
ALLOWED_IPS = frozenset((ADDRESS, '192.0.2.33', '192.0.2.44', '192.0.2.55', '203.0.113.99', '192.0.2.66'))


def _global_fixture():
    return patch.object(IPv4Address, 'is_global', property(lambda ip: str(ip) in ALLOWED_IPS))


class EndpointValidationTests(unittest.TestCase):
    def test_normalize_endpoint_and_reader_compatibility(self):
        with _global_fixture():
            self.assertEqual(p4p_relay.normalize_endpoint(ADDRESS), (ADDRESS, 20001))
            self.assertEqual(p4p_relay.normalize_endpoint(PEER_2), PEER_2)
            self.assertEqual(
                p4p_relay.normalize_endpoints(ADDRESS, ((ADDRESS, 23456), PEER_2, PEER_3)),
                (PEER_1, (ADDRESS, 23456), PEER_2, PEER_3),
            )
            reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS, alternatives=(PEER_2,))
            self.assertEqual(reader._peers, (PEER_1, PEER_2))

    def test_reject_invalid_duplicate_and_excess_endpoints(self):
        with _global_fixture():
            for bad in (
                '',
                'relay.invalid',
                '127.0.0.1',
                '10.0.0.1',
                '169.254.1.1',
                '224.0.0.1',
                (ADDRESS, 0),
                (ADDRESS, -1),
                (ADDRESS, 65536),
                (ADDRESS, True),
                (ADDRESS, False),
                (ADDRESS, '20001'),
                (ADDRESS, 20001, 'extra'),
                (12345, 20001),
                12345,
                None,
            ):
                with self.subTest(bad=bad), self.assertRaises(CameraError) as caught:
                    relay.DL04Reader(UID, PASSWORD, relay=bad)
                self.assertEqual((caught.exception.stage, caught.exception.reason), (Stage.OPEN, Reason.INVALID))

            # Mixed str and tuple representing the same (ip, 20001) must fail as duplicates.
            with self.assertRaises(CameraError):
                relay.DL04Reader(UID, PASSWORD, relay=ADDRESS, alternatives=((ADDRESS, 20001),))
            # Same tuple twice must fail.
            with self.assertRaises(CameraError):
                relay.DL04Reader(UID, PASSWORD, relay=PEER_2, alternatives=(PEER_2,))
            # More than 4 endpoints must fail.
            with self.assertRaises(CameraError):
                relay.DL04Reader(
                    UID, PASSWORD, relay=PEER_1,
                    alternatives=(PEER_2, PEER_3, PEER_4, ('192.0.2.66', 20001)),
                )


class DirectorySharedTests(unittest.TestCase):
    def test_shared_directory_parsing_and_strict_majority(self):
        with _global_fixture():
            packet = directory_reply(
                [PEER_1, PEER_2, ('192.0.2.44', 0), PEER_3],
                uid=UID_FIELD,
                flags=(1, 1, 0, 1),
            )
            self.assertEqual(p4p_relay.candidate_endpoints(packet, UID_FIELD), (PEER_1, PEER_2, PEER_3))
            # Port 0 on enabled slot rejects entire packet.
            self.assertEqual(
                p4p_relay.candidate_endpoints(directory_reply([PEER_1, (PEER_2[0], 0)], uid=UID_FIELD), UID_FIELD),
                (),
            )
            # Strict majority rejects 3-vs-3 and 3-vs-2-vs-1 splits.
            other = (PEER_3, PEER_2, PEER_1)
            third = (PEER_2, PEER_1, PEER_3)
            for replies in (
                [(PEER_1, PEER_2)] * 2,
                [(PEER_1, PEER_2)] * 3 + [other] * 3,
                [(PEER_1, PEER_2)] * 3 + [other] * 2 + [third],
            ):
                report = p4p_relay.DirectoryEvidence()
                self.assertEqual(p4p_relay.agree_endpoints(replies, report, reference=PEER_2[0]), ())
                self.assertEqual(report.eligible, 0)
                self.assertIsNone(report.reference_rank)
            report = p4p_relay.DirectoryEvidence()
            selected = p4p_relay.agree_endpoints(
                [(PEER_1, PEER_2), (PEER_1, PEER_2), (PEER_1, PEER_2), other],
                report,
                reference=PEER_2[0],
            )
            self.assertEqual(selected, (PEER_1, PEER_2))
            self.assertTrue(report.reference_seen)
            self.assertEqual(report.reference_rank, 2)
            shown = json.dumps(asdict(report))
            for secret in (PEER_1[0], PEER_2[0], str(PEER_2[1]), UID):
                self.assertNotIn(secret, shown)


class MultiRelayWakeTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.peer = MemoryRelay(self.clock)
        self.udp = self.enterContext(patch.object(relay, 'socket', return_value=self.peer))
        self.enterContext(patch.object(relay, 'monotonic', self.clock))
        self.enterContext(patch.object(relay.secrets, 'token_bytes', return_value=CONV))

    def _run_reader(self, peers, *, expected_stage=Stage.CLOSE, expected_reason=Reason.UNCONFIRMED):
        with _global_fixture():
            reader = relay.DL04Reader(UID, PASSWORD, relay=peers[0], alternatives=peers[1:])
        device = Device(UID, lambda: reader)
        with self.assertRaises(CameraError) as caught, ReadSession(device):
            self.assertEqual(reader.evidence.phase, 'ready')
        self.assertEqual((caught.exception.stage, caught.exception.reason), (expected_stage, expected_reason))
        self.assertTrue(reader.evidence.local_closed)
        self.assertEqual(self.peer.closed, 1)
        return reader

    def test_status_progression_0_to_1_to_2_sends_no_early_credentials(self):
        self.peer.wake_plan[PEER_1] = [(1, 0), (1, 1), (1, 2)]
        reader = self._run_reader((PEER_1,))
        self.assertEqual(reader.evidence.wake_rounds, 3)
        self.assertEqual(reader.evidence.wakes, 3)
        self.assertEqual(reader.evidence.wake_replies, 3)
        self.assertEqual(reader.evidence.relay_rank, 1)
        self.assertEqual(self.peer.contacts, [PEER_1])
        # Verify strictly all 3 wake packets preceded the single 0x00241205 credential request.
        cmds = [wire.command(p) for p in self.peer.sent]
        access_index = cmds.index(0x00241205)
        self.assertEqual(cmds[:access_index], [0x00241201, 0x00241201, 0x00241201])
        self.assertEqual(cmds.count(0x00241205), 1)

    def test_rank_two_and_rank_three_ready_first_receive_exclusive_bind(self):
        # Rank 2 ready first on a custom port.
        self.peer.wake_plan[PEER_1] = [(1, 0), (1, 1)]
        self.peer.wake_plan[PEER_2] = [(1, 1), (1, 2)]
        self.peer.wake_plan[PEER_3] = [None, None]
        reader = self._run_reader((PEER_1, PEER_2, PEER_3))
        self.assertEqual(reader.evidence.relay_rank, 2)
        self.assertEqual(reader.evidence.wake_rounds, 2)
        self.assertEqual(self.peer.contacts, [PEER_2])
        self.assertEqual(len(self.peer.sent_for(0x00241205)), 1)

        # Rank 3 ready first on a custom port.
        self.clock = Clock()
        self.peer = MemoryRelay(self.clock)
        self.udp.return_value = self.peer
        self.peer.wake_plan[PEER_1] = [(1, 1)]
        self.peer.wake_plan[PEER_2] = [(1, 0)]
        self.peer.wake_plan[PEER_3] = [(1, 2)]
        with patch.object(relay, 'monotonic', self.clock):
            reader3 = self._run_reader((PEER_1, PEER_2, PEER_3))
        self.assertEqual(reader3.evidence.relay_rank, 3)
        self.assertEqual(self.peer.contacts, [PEER_3])
        self.assertEqual(len(self.peer.sent_for(0x00241205)), 1)

    def test_zero_count_status_2_is_ignored(self):
        self.peer.wake_plan[PEER_1] = [(0, 2), (1, 2)]
        reader = self._run_reader((PEER_1,))
        self.assertEqual(reader.evidence.wake_zero_count, 1)
        self.assertEqual(reader.evidence.wake_replies, 2)
        self.assertEqual(reader.evidence.wake_rounds, 2)
        self.assertEqual(len(self.peer.sent_for(0x00241205)), 1)

    def test_status_3_aborts_for_dl04_default_without_credentials_or_logout(self):
        self.peer.wake_plan[PEER_1] = [(1, 3)]
        reader = self._run_reader((PEER_1, PEER_2), expected_stage=Stage.OPEN, expected_reason=Reason.UNAVAILABLE)
        self.assertEqual(reader.evidence.phase, 'wake')
        self.assertEqual(reader.evidence.requests, 0)
        self.assertEqual(reader.evidence.close, 'not_bound')
        self.assertIsNone(reader.evidence.relay_rank)
        self.assertFalse(self.peer.contacts)
        self.assertFalse(self.peer.sent_for(0x00241205))
        self.assertFalse(self.peer.sent_for(0x00241207))

    def test_status_3_ignored_when_abort_disabled_ubox_mode(self):
        self.peer.wake_plan[PEER_1] = [(1, 3), (1, 1), (1, 2)]
        meter = Meter(clock=self.clock)
        stats = p4p_relay.WakeEvidence()
        with _global_fixture():
            selected = p4p_relay.wake_multi_relay(
                MeasuredSocket(self.peer, meter),
                UID_FIELD,
                (PEER_1,),
                meter=meter,
                evidence=stats,
                started_at=self.clock.now,
                wake_rounds=20,
                abort_on_status_3=False,
                clock=self.clock,
            )
        self.assertEqual(selected, PEER_1)
        self.assertEqual(self.peer.contacts, [PEER_1])
        self.assertEqual(stats.wake_rounds, 3)
        self.assertEqual(stats.wake_replies, 3)
        self.assertEqual(stats.relay_rank, 1)

    def test_unknown_status_and_all_sendto_errors(self):
        self.peer.wake_plan[PEER_1] = [(1, 4), (1, 255), (1, 2)]
        reader = self._run_reader((PEER_1,))
        self.assertEqual(reader.evidence.wake_rounds, 3)
        self.assertEqual(reader.evidence.wake_replies, 3)

        self.clock = Clock()
        self.peer = MemoryRelay(self.clock)
        self.peer.sendto_fault = True
        self.udp.return_value = self.peer
        with patch.object(relay, 'monotonic', self.clock):
            failed = self._run_reader((PEER_1, PEER_2), expected_stage=Stage.OPEN, expected_reason=Reason.UNAVAILABLE)
        self.assertEqual(failed.evidence.phase, 'wake')
        self.assertEqual(failed.evidence.wakes, 0)
        self.assertEqual(failed.evidence.requests, 0)
        self.assertEqual(failed.evidence.close, 'not_bound')

    def test_unauthorized_sender_ip_or_port_rejected(self):
        self.peer.wake_plan[PEER_1] = [None, (1, 2)]
        self.peer.queue.append((wake_reply(UID_FIELD, count=1, status=2), FOREIGN_IP))
        self.peer.queue.append((wake_reply(UID_FIELD, count=1, status=2), FOREIGN_PORT))
        reader = self._run_reader((PEER_1,))
        self.assertEqual(reader.evidence.ignored_wake_senders, 2)
        self.assertEqual(reader.evidence.wake_replies, 1)
        self.assertEqual(self.peer.contacts, [PEER_1])
        self.assertEqual(reader.evidence.wake_rounds, 2)

    def test_wrong_uid_length_and_command_in_wake_ignored(self):
        self.peer.wake_plan[PEER_1] = [None, (1, 2)]
        self.peer.queue.append((wake_reply(wire.field('other-uid', 20), count=1, status=2), PEER_1))
        self.peer.queue.append((wire.encode(wire.WAKE_REPLY, bytes(20)), PEER_1))
        self.peer.queue.append((wake_reply(UID_FIELD, count=1, status=2, command=0x00421206), PEER_1))
        reader = self._run_reader((PEER_1,))
        self.assertEqual(reader.evidence.wake_replies, 1)
        self.assertEqual(reader.evidence.ignored_wake_senders, 0)
        self.assertEqual(self.peer.contacts, [PEER_1])

    def test_delayed_duplicate_wake_reply_ignored_during_bind(self):
        # Push an extra delayed wake reply after rank 1 sends 0x00241205.
        original_handle = self.peer._handle_packet

        def handle_with_late_wake(plain, peer=None):
            if wire.command(plain) == 0x00241205:
                self.peer.queue.append((wake_reply(UID_FIELD, count=1, status=2), PEER_1))
                self.peer.queue.append((wake_reply(UID_FIELD, count=1, status=2), PEER_2))
            return original_handle(plain, peer=peer)

        self.peer._handle_packet = handle_with_late_wake
        self.peer.wake_plan[PEER_1] = [(1, 2)]
        self.peer.wake_plan[PEER_2] = [None]
        reader = self._run_reader((PEER_1, PEER_2))
        self.assertEqual(reader.evidence.phase, 'ready')
        self.assertEqual(self.peer.contacts, [PEER_1])
        self.assertEqual(reader.evidence.requests, 1)

    def test_bind_timeout_separated_from_wake_timeout_and_redaction(self):
        # Bind timeout (16 s) after successful wake.
        self.peer.wake_plan[PEER_2] = [(1, 2)]
        self.peer.wake_plan[PEER_1] = [None]
        self.peer.respond_alive = False
        reader = self._run_reader((PEER_1, PEER_2), expected_stage=Stage.OPEN, expected_reason=Reason.TIMEOUT)
        self.assertEqual(reader.evidence.phase, 'binding')
        self.assertEqual(reader.evidence.requests, 16)
        self.assertEqual(reader.evidence.relay_rank, 2)
        self.assertEqual(reader.evidence.close, 'not_bound')
        self.assertFalse(self.peer.sent_for(0x00241207))
        self.assertAlmostEqual(self.clock.now, 26.0, delta=0.1)

        # Redaction check across DirectoryEvidence, WakeEvidence, SessionEvidence and Measurements.
        wake_stats = p4p_relay.WakeEvidence(wakes=2, wake_rounds=1, wake_replies=1, relay_rank=2, wake_ack_ms=50)
        dir_stats = p4p_relay.DirectoryEvidence(masters=6, replies=6, candidates=2, agreeing=6, eligible=2)
        shown = json.dumps([asdict(dir_stats), asdict(wake_stats), asdict(reader.evidence), asdict(reader.meter.data)])
        for secret in (UID, PASSWORD, PEER_1[0], PEER_2[0], str(PEER_2[1]), str(PEER_3[1]), '20001'):
            self.assertNotIn(secret, shown)

    def test_wake_multi_relay_rejects_invalid_arguments(self):
        meter = Meter(clock=self.clock)
        with _global_fixture():
            for kwargs in (
                {'uid': b'short'},
                {'peers': ()},
                {'peers': [PEER_1]},
                {'wake_rounds': 0},
                {'wake_rounds': True},
                {'wake_interval_s': 0},
                {'wake_interval_s': float('inf')},
                {'wake_interval_s': True},
                {'abort_on_status_3': 1},
            ):
                params = {'uid': UID_FIELD, 'peers': (PEER_1,), 'meter': meter}
                params.update(kwargs)
                with self.subTest(kwargs=kwargs), self.assertRaises(CameraError) as caught:
                    p4p_relay.wake_multi_relay(MeasuredSocket(self.peer, meter), **params)
                self.assertEqual((caught.exception.stage, caught.exception.reason), (Stage.OPEN, Reason.INVALID))
        self.assertEqual(self.peer.sendto_peers, [])

    def test_dl04_access_reply_never_starts_kcp_without_compact_alive(self):
        # Verify 468-byte 0x00421206 alone never triggers KCP binding even across 16 s.
        self.peer.respond_alive = False
        reader = self._run_reader((PEER_1,), expected_stage=Stage.OPEN, expected_reason=Reason.TIMEOUT)
        self.assertEqual(reader.evidence.phase, 'binding')
        self.assertEqual(reader.evidence.capture_mode, relay.CaptureMode.PHOTO)
        self.assertFalse(self.peer.sent_for(0x00241405))
        self.assertEqual(reader.evidence.requests, 16)
        # Verify fixed slot body[66] = 2 (packet offset 82) remains unchanged.
        request = self.peer.sent_for(0x00241205)[0]
        self.assertEqual(request[82], 2)
