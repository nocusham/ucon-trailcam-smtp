"""Two real KCP endpoints with an in-memory DL04 relay and a controlled clock."""
import json
import struct
import unittest
from collections import deque
from dataclasses import asdict
from ipaddress import IPv4Address
from unittest.mock import patch


from ucon_trailcam_smtp.camera import CameraError, Device, ReadSession, Reason, Stage
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_relay as relay

UID = 'fixture-dl04'
PASSWORD = 'fixture-relay'
ADDRESS = '192.0.2.19'
CONV = b'\x11\x32\x53\x87'


def frame(kind, code, size):
    return struct.pack('<4I', kind, 0, size, code) + bytes(size)


def access_body(mode=1, *, size=452, sentinel=b''):
    body = bytearray(size)
    if sentinel:
        body[:len(sentinel)] = sentinel
    if mode is not None and size > 397:
        body[397] = mode
    return bytes(body)


def wake_reply(uid, *, count=1, status=2, command=wire.WAKE_REPLY):
    body = bytearray(52)
    body[0] = count
    body[20:40] = uid
    body[40] = status
    return wire.encode(command, bytes(body))


MEDIA = frame(0x11, 0, 40)
SETTINGS = frame(4, 961, 368)


class Clock:
    def __init__(self):
        self.now = 10.0

    def __call__(self):
        return self.now


class MemoryRelay:
    def __init__(self, clock):
        self.clock = clock
        self.queue = deque()
        self.sent = []
        self.sendto_peers = []
        self.last_sendto = None
        self.controls = []
        self.contacts = []
        self.closed = 0
        self.respond_wake = True
        self.wake_plan = {}
        self.respond_alive = True
        self.access_reply = access_body(1)
        self.late_access_reply = None
        self.settings_access_reply = None
        self.extra_access_replies = ()
        self.before = [MEDIA[:9], MEDIA[9:]]
        self.after = [SETTINGS[:15], SETTINGS[15:]]
        self.delayed_old_reply = False
        self.logout = bytes(36)
        self.fault = None
        self.sendto_fault = None
        self.server = None

    def connect(self, address):
        self.contacts.append(address)

    def getsockname(self):
        return '192.0.2.7', 40000

    def settimeout(self, seconds):
        self.timeout = seconds

    def _dequeue(self, size, *, connected=False):
        while self.queue:
            item = self.queue.popleft()
            if isinstance(item, tuple) and len(item) == 2 and isinstance(item[1], tuple):
                packet, sender = item
                if connected and self.contacts and sender != self.contacts[-1]:
                    continue
            else:
                packet = item
                sender = self.contacts[-1] if self.contacts else (self.last_sendto or (ADDRESS, 20001))
            self.clock.now += 0.0001
            return packet[:size], sender
        self.clock.now += self.timeout
        raise TimeoutError

    def recv(self, size):
        return self._dequeue(size, connected=True)[0]

    def recvfrom(self, size):
        return self._dequeue(size, connected=False)

    def close(self):
        self.closed += 1

    def respond(self, messages):
        self.server.update(int(self.clock.now * 1000))
        for message in messages:
            self.server.enqueue(message)
        self.server.flush()

    def _handle_packet(self, plain, peer=None):
        kind = wire.command(plain)
        self.sent.append(plain)
        if kind == self.fault:
            raise OSError('private transport detail')
        if kind == 0x00241201:
            if peer in self.wake_plan:
                if self.wake_plan[peer]:
                    step = self.wake_plan[peer].pop(0)
                    if step is not None:
                        count, status = step
                        self.queue.append((wake_reply(plain[20:40], count=count, status=status), peer))
            elif self.respond_wake:
                target = peer if peer is not None else (self.contacts[-1] if self.contacts else (ADDRESS, 20001))
                self.queue.append((wake_reply(plain[20:40], count=1, status=2), target))
        elif kind == 0x00241205:
            conv = plain[88:92]
            if self.access_reply is not None:
                self.queue.append(wire.encode(0x00421206, self.access_reply))
            for extra in self.extra_access_replies:
                self.queue.append(wire.encode(0x00421206, extra))
            self.queue.append(wire.encode(0x00421406, bytes(8) + b'late' + bytes(8)))
            if self.respond_alive:
                body = bytes(4) + b'peer' + conv + bytes(8)
                self.queue.append(wire.encode(0x00421406, body, tag=b'TG', route=b'RT'))
        elif kind == 0x00241405 and self.server is None:
            from kcp.extension import KCP
            self.server = KCP(int.from_bytes(plain[24:28], 'little', signed=True),
                              no_congestion_control=True)
            self.server.include_outbound_handler(
                lambda _, data: self.queue.append(wire.encode(0x0042140A, data)))
            if self.late_access_reply is not None:
                self.queue.append(wire.encode(0x00421206, self.late_access_reply))
            self.respond(self.before)
            if self.delayed_old_reply:
                # Another datagram already on the way before the client sends 960.
                self.respond([SETTINGS])
        elif kind == 0x00241409:
            self.server.receive(plain[16:])
            while request := self.server.get_received():
                self.controls.append(request)
                if self.settings_access_reply is not None:
                    self.queue.append(wire.encode(0x00421206, self.settings_access_reply))
                    self.settings_access_reply = None
                self.respond(self.after)
        elif kind == 0x00241207 and self.logout is not None:
            self.queue.append(wire.encode(0x00421208, self.logout))

    def send(self, packet):
        self._handle_packet(wire.decode(packet))
        return len(packet)

    def sendto(self, packet, peer):
        if self.sendto_fault is True or (isinstance(self.sendto_fault, set) and peer in self.sendto_fault):
            raise OSError('private sendto detail')
        plain = wire.decode(packet)
        self.sendto_peers.append((peer, plain))
        self.last_sendto = peer
        self._handle_packet(plain, peer=peer)
        return len(packet)

    def sent_for(self, kind):
        return [p for p in self.sent if wire.command(p) == kind]


class DL04RelayTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.peer = MemoryRelay(self.clock)
        self.udp = self.enterContext(patch.object(relay, 'socket', return_value=self.peer))
        self.enterContext(patch.object(relay, 'monotonic', self.clock))
        self.enterContext(patch.object(relay.secrets, 'token_bytes', return_value=CONV))
        with patch.object(IPv4Address, 'is_global', True):
            self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS)
        self.device = Device(UID, lambda: self.reader)

    def attempt(self, stage, reason):
        with self.assertRaises(CameraError) as caught, ReadSession(self.device):
            self.assertEqual(self.reader.evidence.phase, 'ready')
            self.assertEqual(stage, Stage.CLOSE)
        self.assertEqual((caught.exception.stage, caught.exception.reason), (stage, reason))
        self.assertTrue(self.reader.evidence.local_closed)
        self.assertEqual(self.peer.closed, 1)
        return caught.exception

    def test_only_read_settings_after_matching_binding_and_complete_media(self):
        self.udp.assert_not_called()
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertEqual(self.peer.contacts, [(ADDRESS, 20001)])
        self.assertEqual(self.peer.controls, [struct.pack('<4I4x', 3, 0, 4, 960)])
        self.assertEqual(self.peer.server.get_outbound_packets(), 0)
        self.assertTrue(self.reader.evidence.settings_acked)
        self.assertEqual({wire.command(p) for p in self.peer.sent},
                         {0x00241201, 0x00241205, 0x00241405, 0x00241409, 0x00241207})
        request, = self.peer.sent_for(0x00241205)
        self.assertEqual(request[40:60], UID.encode().ljust(20, b'\0'))
        self.assertEqual(request[60:76], PASSWORD.encode().ljust(16, b'\0'))
        self.assertEqual(request[82], 2)
        self.assertEqual(request[88:92], CONV)
        binding, = self.peer.sent_for(0x00241405)
        self.assertEqual(binding[24:28], CONV)
        self.assertEqual(binding[6:8], b'RT')
        self.assertTrue(all(p[12:14] == b'TG' for p in self.peer.sent_for(0x00241409)))
        logout, = self.peer.sent_for(0x00241207)
        self.assertEqual(logout[6:8], bytes(2))
        self.assertEqual(logout[12:14], b'TG')
        self.assertEqual(logout[16:], b'\x01' + bytes(57) + b'RTpeer' + CONV + bytes(16))
        self.assertEqual(self.reader.evidence.reply_bytes, 52)
        self.assertTrue(self.reader.evidence.status_zero)
        self.assertIsNone(self.reader.evidence.route_echo)
        self.assertIsNone(self.reader.evidence.binding_echo)
        self.assertEqual(self.reader.evidence.close, 'reply')

    def test_wake_timeout_never_submits_password(self):
        self.peer.respond_wake = False
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertEqual(self.reader.evidence.wakes, 20)
        self.assertEqual(self.reader.evidence.wake_rounds, 20)
        self.assertEqual(self.reader.evidence.phase, 'wake')
        self.assertEqual(self.reader.evidence.requests, 0)
        self.assertEqual(self.clock.now, 20)
        self.assertTrue(all(wire.command(p) == 0x00241201 for p in self.peer.sent))
        self.assertEqual(self.reader.evidence.close, 'not_bound')

    def test_unrelated_or_short_wake_ack_never_releases_credentials(self):
        self.peer.respond_wake = False
        self.peer.queue.append(wire.encode(0x00421202, bytes(4)))
        self.peer.queue.append(wire.encode(0x00421202, bytes(20) + wire.field('different', 20) + bytes(12)))
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertFalse(self.peer.sent_for(0x00241205))
        self.assertIsNone(self.reader.evidence.relay_rank)

    def test_wrong_conversation_and_large_candidate_cannot_bind(self):
        self.peer.respond_alive = False
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertEqual(self.reader.evidence.requests, 16)
        self.assertEqual(self.reader.evidence.phase, 'binding')
        self.assertFalse(self.peer.sent_for(0x00241405))
        self.assertFalse(self.peer.sent_for(0x00241207))

    def test_incomplete_video_and_control_are_not_media_readiness(self):
        self.peer.before = [SETTINGS, frame(0x13, 0, 240), MEDIA[:-1]]
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertEqual(self.reader.evidence.phase, 'media')
        self.assertEqual(self.peer.controls, [])
        self.assertGreaterEqual(len(self.peer.sent_for(0x00241405)), 2)
        self.assertEqual(len(self.peer.sent_for(0x00241207)), 1)
        self.assertAlmostEqual(self.clock.now, 30, delta=0.1)

    def test_media_spanning_separate_kcp_datagrams_still_arms_read(self):
        frame_data = frame(0x11, 0, 4800)
        self.peer.before = [frame_data[i:i + 1100] for i in range(0, len(frame_data), 1100)]
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertTrue(self.reader.evidence.settings_acked)
        self.assertEqual(len(self.peer.controls), 1)

    def test_receive_at_poll_boundary_still_counts_before_phase_deadline(self):
        receive = self.peer.recv

        def delayed(size):
            if self.peer.queue:
                self.clock.now += self.peer.timeout
            return receive(size)

        self.peer.recv = delayed
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertEqual(self.reader.evidence.phase, 'ready')
        self.assertEqual(self.reader.evidence.close, 'timeout')

    def test_queued_and_partially_buffered_old_responses_cannot_complete_read(self):
        self.peer.before = [MEDIA + SETTINGS + SETTINGS[:10]]
        self.peer.after = [SETTINGS[10:] + frame(4, 521, 368) + SETTINGS[:-1]]
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertEqual(self.reader.evidence.phase, 'settings')
        self.assertAlmostEqual(self.clock.now, 25, delta=0.1)

    def test_unexpected_settings_length_fails_and_attempts_logout(self):
        self.peer.after = [frame(4, 961, 352)]
        self.attempt(Stage.OPEN, Reason.INVALID)
        self.assertEqual(self.reader.evidence.close, 'reply')

    def test_control_in_flight_before_request_ack_does_not_count(self):
        self.peer.delayed_old_reply = True
        self.peer.after = []
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertEqual(self.reader.evidence.phase, 'settings')
        self.assertEqual(len(self.peer.controls), 1)

    def test_unrelated_traffic_does_not_extend_binding_deadline(self):
        self.peer.respond_alive = False
        receive = self.peer.recv

        def noisy(size):
            if not self.peer.queue:
                self.clock.now += 0.01
                return wire.encode(0x00421406, bytes(20))
            return receive(size)

        self.peer.recv = noisy
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertAlmostEqual(self.clock.now, 26, delta=0.1)
        self.assertEqual(self.reader.evidence.phase, 'binding')
        self.assertLessEqual(self.reader.evidence.requests, 16)

    def test_errors_during_bind_and_close_still_release_socket(self):
        self.peer.fault = 0x00241405
        self.peer.logout = None
        self.attempt(Stage.OPEN, Reason.FAILED)
        self.assertEqual(len(self.peer.sent_for(0x00241207)), 1)
        self.assertEqual(self.reader.evidence.close, 'timeout')

    def test_oversized_frame_fails_before_buffering_body(self):
        self.peer.before = [struct.pack('<4I', 0x11, 0, 0xFFFFFFFF, 0)]
        self.attempt(Stage.OPEN, Reason.INVALID)
        self.assertFalse(self.peer.controls)

    def test_login_does_not_make_an_unsolicited_control_sufficient(self):
        self.peer.before = [MEDIA + SETTINGS]
        self.peer.after = []
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertEqual(len(self.peer.controls), 1)

    def test_only_the_acknowledging_peer_gets_a_credential_request(self):
        second = ('192.0.2.33', 20202)
        self.peer.wake_plan[(ADDRESS, 20001)] = [(1, 1)]
        self.peer.wake_plan[second] = [(1, 2)]
        with patch.object(IPv4Address, 'is_global', True):
            self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS, alternatives=(second,))
        with self.assertRaises(CameraError) as caught, ReadSession(self.device):
            self.assertEqual(self.reader.evidence.phase, 'ready')
        self.assertEqual(caught.exception.reason, Reason.UNCONFIRMED)
        self.assertEqual(self.reader.evidence.relay_rank, 2)
        self.assertEqual(self.reader.evidence.wakes, 2)
        self.assertEqual(self.reader.evidence.wake_rounds, 1)
        self.assertEqual(self.peer.contacts, [second])
        self.assertEqual(len(self.peer.sent_for(0x00241205)), 1)
        self.assertEqual(self.peer.closed, 1)
        self.udp.assert_called_once()

    def test_no_peer_change_after_a_credential_request(self):
        with patch.object(IPv4Address, 'is_global', True):
            self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS, alternatives=('192.0.2.33',))
        self.peer.respond_alive = False
        self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.udp.assert_called_once()

    def test_correlated_close_is_evidence_but_still_unconfirmed(self):
        self.peer.logout = bytes(42) + b'RTpeer' + CONV + bytes(144)
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertTrue(self.reader.evidence.binding_echo)
        self.assertTrue(self.reader.evidence.route_echo)
        self.assertTrue(self.reader.evidence.status_zero)
        self.assertEqual(self.reader.evidence.reply_bytes, 212)

    def test_short_native_close_echo_does_not_confirm_release(self):
        self.peer.logout = bytes(42) + b'RTpeer' + CONV + bytes(56)
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertEqual(self.reader.evidence.reply_bytes, 124)
        self.assertTrue(self.reader.evidence.status_zero)
        self.assertTrue(self.reader.evidence.route_echo)
        self.assertTrue(self.reader.evidence.binding_echo)

    def test_short_native_reply_checks_status_and_route_separately(self):
        self.peer.logout = b'\x01' + bytes(41) + b'XXpeer' + CONV + bytes(56)
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertFalse(self.reader.evidence.status_zero)
        self.assertFalse(self.reader.evidence.route_echo)
        self.assertTrue(self.reader.evidence.binding_echo)

    def test_unrecognized_length_with_matching_bytes_is_not_a_known_layout(self):
        self.peer.logout = bytes(42) + b'RTpeer' + CONV + bytes(55)
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertTrue(self.reader.evidence.conversation_echo)
        self.assertIsNone(self.reader.evidence.status_zero)
        self.assertIsNone(self.reader.evidence.binding_echo)
        self.assertIsNone(self.reader.evidence.route_echo)

    def test_conversation_alone_is_insufficient_for_close_correlation(self):
        self.peer.logout = bytes(44) + b'else' + CONV + bytes(144)
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertTrue(self.reader.evidence.conversation_echo)
        self.assertFalse(self.reader.evidence.binding_echo)

    def test_long_close_reply_is_not_proof_of_release(self):
        self.peer.logout = b'\x01' + bytes(51)
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertFalse(self.reader.evidence.status_zero)
        self.assertEqual(self.reader.evidence.reply_bytes, 68)

    def test_unknown_close_reply_shape_does_not_assume_a_status(self):
        self.peer.logout = bytes(12)
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertIsNone(self.reader.evidence.status_zero)
        self.assertEqual(self.reader.evidence.reply_bytes, 28)

    def test_timeout_on_close_retains_readiness_and_stays_bounded(self):
        self.peer.logout = None
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertEqual(self.reader.evidence.close, 'timeout')
        self.assertEqual(self.reader.evidence.phase, 'ready')
        self.assertAlmostEqual(self.clock.now, 11.5, delta=0.1)

    def test_primary_timeout_survives_logout_failure(self):
        self.peer.after = []
        self.peer.fault = 0x00241207
        error = self.attempt(Stage.OPEN, Reason.TIMEOUT)
        self.assertEqual(error.__notes__, ['Camera stage=close reason=failed'])
        self.assertEqual(self.reader.evidence.close, 'send_error')

    def test_transport_output_failure_propagates_outside_kcp_callback(self):
        self.peer.fault = 0x00241409
        error = self.attempt(Stage.OPEN, Reason.FAILED)
        self.assertFalse(self.peer.controls)
        shown = repr((error, self.reader, self.device)) + json.dumps(asdict(self.reader.evidence))
        for secret in (UID, ADDRESS, PASSWORD, 'private transport detail'):
            self.assertNotIn(secret, shown)

    def test_already_closed_reader_cannot_reconnect_or_send_more(self):
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        sent = len(self.peer.sent)
        self.assertFalse(self.reader.close())
        with self.assertRaises(CameraError) as caught:
            self.reader.open()
        self.assertEqual(caught.exception.reason, Reason.CLOSED)
        self.assertEqual(len(self.peer.sent), sent)
        self.assertEqual(self.peer.closed, 1)

    def test_mismatch_and_unavailable_media_operations_never_send_controls(self):
        self.device = Device('another', lambda: self.reader)
        self.attempt(Stage.OPEN, Reason.IDENTITY)
        with self.assertRaises(CameraError) as caught:
            self.reader.pages(1, 2)
        self.assertEqual(caught.exception.reason, Reason.CLOSED)
        with self.assertRaises(CameraError) as caught:
            self.reader.original(None)
        self.assertEqual(caught.exception.reason, Reason.UNAVAILABLE)
        self.assertEqual(len(self.peer.controls), 1)

    def test_packet_length_and_segment_validation(self):
        for packet in (bytes(15), bytes(1517), b'bad envelope' * 3, wire.wake(bytes(20))[:-1]):
            self.assertIsNone(wire.decode(packet))
        ack = struct.pack('<IBBHIIII', 7, 82, 0, 1, 0, 0, 0, 0)
        self.assertTrue(wire.valid_segments(ack + ack, 7))
        for data in (b'', ack + b'x', ack + ack[:-1], ack + b'none' + ack[4:],
                     ack[:4] + b'Q' + ack[5:], ack[:-4] + b'\1\0\0\0x'):
            self.assertFalse(wire.valid_segments(data, 7))

    def test_invalid_peer_and_truncated_identity_rejected_before_io(self):
        for ip in ('', 'relay.invalid', '127.0.0.1', '224.0.0.1', '10.0.0.1', '169.254.1.1'):
            with self.assertRaises(CameraError):
                relay.DL04Reader(UID, PASSWORD, relay=ip)
        with patch.object(IPv4Address, 'is_global', True):
            for uid, password in (('', 'x'), ('ü', 'x'), ('x' * 21, 'x'), (UID, ''),
                                  (UID, 'embedded\0'), (UID, 'a' * 17)):
                with self.assertRaises(CameraError):
                    relay.DL04Reader(uid, password, relay=ADDRESS)
        self.udp.assert_not_called()

    def test_parse_capture_mode_allowlist_and_fail_closed(self):
        photo = wire.decode(wire.encode(wire.ACCESS_REPLY, access_body(1)))
        video = wire.decode(wire.encode(wire.ACCESS_REPLY, access_body(0)))
        self.assertEqual(relay.parse_capture_mode(photo), relay.CaptureMode.PHOTO)
        self.assertEqual(relay.parse_capture_mode(video), relay.CaptureMode.VIDEO)
        for invalid in (
            b'',
            None,
            wire.decode(wire.encode(wire.ACCESS_REPLY, access_body(2))),
            wire.decode(wire.encode(wire.ACCESS_REPLY, access_body(255))),
            wire.decode(wire.encode(wire.ACCESS_REPLY, access_body(1, size=451))),
            wire.decode(wire.encode(wire.ACCESS_REPLY, access_body(1, size=453))),
            wire.decode(wire.encode(0x00421406, access_body(1))),
            b'BAD!' + photo[4:],
            photo[:4] + struct.pack('<H', 400) + photo[6:],
        ):
            with self.subTest(invalid=type(invalid).__name__):
                self.assertEqual(relay.parse_capture_mode(invalid), relay.CaptureMode.UNKNOWN)

    def test_capture_mode_photo_and_video_across_binding_media_and_settings_phases(self):
        cases = (
            ('binding_photo', access_body(1), None, None, relay.CaptureMode.PHOTO),
            ('binding_video', access_body(0), None, None, relay.CaptureMode.VIDEO),
            ('media_photo', None, access_body(1), None, relay.CaptureMode.PHOTO),
            ('media_video', None, access_body(0), None, relay.CaptureMode.VIDEO),
            ('settings_photo', None, None, access_body(1), relay.CaptureMode.PHOTO),
            ('settings_video', None, None, access_body(0), relay.CaptureMode.VIDEO),
        )
        for name, binding_body, late_body, settings_body, expected in cases:
            with self.subTest(case=name):
                self.clock = Clock()
                self.peer = MemoryRelay(self.clock)
                self.peer.access_reply = binding_body
                self.peer.late_access_reply = late_body
                self.peer.settings_access_reply = settings_body
                self.udp.return_value = self.peer
                with patch.object(relay, 'monotonic', self.clock), patch.object(IPv4Address, 'is_global', True):
                    self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS)
                    self.device = Device(UID, lambda: self.reader)
                    self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
                self.assertEqual(self.reader.capture_mode, expected)
                self.assertEqual(self.reader.evidence.capture_mode, expected)

    def test_capture_mode_missing_invalid_conflicting_and_redacted(self):
        sentinel = b'RAW-DEVICE-INFO-SECRET'
        cases = (
            ('missing', None, (), None, relay.CaptureMode.UNKNOWN),
            ('unknown_byte', access_body(2, sentinel=sentinel), (), None, relay.CaptureMode.UNKNOWN),
            ('truncated', access_body(1, size=400, sentinel=sentinel), (), None, relay.CaptureMode.UNKNOWN),
            ('duplicate_match', access_body(1, sentinel=sentinel), (access_body(1),), None, relay.CaptureMode.PHOTO),
            ('conflict_latched', access_body(1, sentinel=sentinel), (access_body(0), access_body(1)),
             None, relay.CaptureMode.UNKNOWN),
            ('invalid_first_latched', access_body(2, sentinel=sentinel), (access_body(1),),
             None, relay.CaptureMode.UNKNOWN),
            ('binding_then_conflicting_media', access_body(1, sentinel=sentinel), (),
             access_body(0), relay.CaptureMode.UNKNOWN),
        )
        for name, first, extras, late, expected in cases:
            with self.subTest(case=name):
                self.clock = Clock()
                self.peer = MemoryRelay(self.clock)
                self.peer.access_reply = first
                self.peer.extra_access_replies = extras
                self.peer.late_access_reply = late
                self.udp.return_value = self.peer
                with patch.object(relay, 'monotonic', self.clock), patch.object(IPv4Address, 'is_global', True):
                    self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS)
                    self.device = Device(UID, lambda: self.reader)
                    error = self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
                self.assertEqual(self.reader.capture_mode, expected)
                self.assertEqual(self.reader.evidence.capture_mode, expected)
                shown = repr((error, self.reader, self.device)) + json.dumps(asdict(self.reader.evidence))
                for secret in (UID, PASSWORD, ADDRESS, sentinel.decode('ascii'), sentinel.hex()):
                    self.assertNotIn(secret, shown)

    def test_capture_mode_ignores_access_reply_during_wake_or_close(self):
        # Unsolicited access reply arriving before _bind() must not be trusted.
        self.peer.queue.append(wire.encode(wire.ACCESS_REPLY, access_body(0)))
        self.peer.access_reply = None
        self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertEqual(self.reader.capture_mode, relay.CaptureMode.UNKNOWN)

        # Access reply arriving during close must not alter an already observed photo mode.
        self.clock = Clock()
        self.peer = MemoryRelay(self.clock)
        self.peer.access_reply = access_body(1)
        original_send = self.peer.send

        def send_with_close_access(packet):
            plain = wire.decode(packet)
            if wire.command(plain) == 0x00241207:
                self.peer.queue.append(wire.encode(wire.ACCESS_REPLY, access_body(0)))
            return original_send(packet)

        self.peer.send = send_with_close_access
        self.udp.return_value = self.peer
        with patch.object(relay, 'monotonic', self.clock), patch.object(IPv4Address, 'is_global', True):
            self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS)
            self.device = Device(UID, lambda: self.reader)
            self.attempt(Stage.CLOSE, Reason.UNCONFIRMED)
        self.assertEqual(self.reader.capture_mode, relay.CaptureMode.PHOTO)
