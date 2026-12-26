"""Read-only UBox traffic between two real KCP endpoints on a synthetic UDP link."""
import hashlib
import json
import struct
import unittest
from dataclasses import asdict, replace
from ipaddress import IPv4Address
from unittest.mock import patch

from ucon_trailcam_smtp.camera import CameraError, Reason, Recording, Stage
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_sd, p4p_relay, ubox_relay as relay
from .test_dl04_relay import Clock, CONV, access_body, frame
from .test_dl04_sd import ListRelay, page

UID, PASSWORD = 'synthetic-camera', 'synthetic-pass'
FIRST, SECOND = ('192.0.2.1', 20001), ('198.51.100.2', 22002)
STAMP = 1767225600
ROW = Recording(STAMP, 12, 4, 4, 1)
DATA = struct.pack('>I4s4sI', 16, b'ftyp', b'isom', 0) + bytes(1210)


def offer(data=DATA, *, name=b'example.mp4', size=None, flag=0, digest=None):
    return struct.pack('<6xBBI16s', len(name), flag, len(data) if size is None else size,
                       digest or hashlib.md5(data, usedforsecurity=False).digest()) + name


def chunk(offset, data, *, stamp=STAMP, medium=1, size=None):
    return struct.pack('<4xI2xB5xII', stamp, medium, offset, len(data) if size is None else size) + data


def reply(code, body, kind=4):
    return struct.pack('<4I', kind, 0, len(body), code) + body


class ClipRelay(ListRelay):
    def __init__(self, clock):
        super().__init__(clock)
        self.wake_plan = {FIRST: [(1, 3)], SECOND: [(1, 2)]}
        self.access_reply = access_body(0)
        self.pages = [page(4, ROW.key, (STAMP, 8, 4, 1), (STAMP - 1, 4, 4, 1), (STAMP + 1, 65535, 4, 1))]
        self.offer = offer()
        self.blocks = [reply(263, chunk(1200, DATA[1200:]), 0x1000004),
                       reply(263, chunk(0, DATA[:1200])),
                       reply(263, chunk(0, DATA[:1200]))]

    def respond(self, messages):
        if messages is self.after:
            code, = struct.unpack_from('<I', self.controls[-1], 12)
            if code == 260:
                messages = [reply(261, self.offer)]
            elif code == 262:
                messages = self.blocks
        super().respond(messages)


class UBoxReaderTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.peer = ClipRelay(self.clock)
        self.socket = self.enterContext(patch.object(relay, 'socket', return_value=self.peer))
        self.enterContext(patch.object(relay, 'monotonic', self.clock))
        self.enterContext(patch.object(relay.secrets, 'token_bytes', return_value=CONV))
        self.enterContext(patch.object(IPv4Address, 'is_global', True))
        self.reader = relay.UBoxReader(UID, PASSWORD, relay=FIRST, alternatives=(SECOND,))
        self.socket.assert_not_called()
        self.addCleanup(self.reader.close)

    def test_multi_relay_access_listing_clip_and_logout(self):
        with patch.object(p4p_relay, 'wake_multi_relay', wraps=p4p_relay.wake_multi_relay) as wake:
            self.reader.open()
        self.assertEqual(wake.call_args.kwargs['wake_rounds'], 30)
        self.assertIs(wake.call_args.kwargs['abort_on_status_3'], False)
        self.assertEqual(self.peer.contacts, [SECOND])
        self.assertEqual([peer for peer, _ in self.peer.sendto_peers], [FIRST, SECOND])
        self.assertEqual(self.reader.capture_mode, relay.CaptureMode.VIDEO)
        request, = self.peer.sent_for(0x00241205)
        expected = struct.pack('>B11x4sH6x20s16s6xB5x4s16s4s4x', 1, IPv4Address('192.0.2.7').packed,
                               40000, UID.encode(), PASSWORD.encode(), 0, CONV, b'admin', bytes([9, 0, 0, 1]))
        self.assertEqual(request[16:], expected + struct.pack('<I4x', 0x9C2D))
        pages = self.reader.pages(STAMP, STAMP + 10)
        self.assertEqual(len(pages[0].records), 4)
        self.assertEqual(self.reader.inventory, (ROW,))
        with self.assertRaises(CameraError):
            self.reader.pages(STAMP, STAMP + 10)
        for bad in (replace(ROW, length=65535), replace(ROW, length=0), replace(ROW, length=8),
                    replace(ROW, start_time=STAMP - 1), replace(ROW, src_status=True)):
            with self.subTest(row=bad), self.assertRaises(CameraError):
                self.reader.clip(bad)
        result = self.reader.clip(ROW)
        with self.assertRaises(CameraError):
            self.reader.clip(ROW)
        self.assertEqual(self.peer.controls[:4], [dl04_sd.SETTINGS, dl04_sd.STOP_LIVE,
                                                  dl04_sd.list_request(STAMP, STAMP + 10), dl04_sd.SETTINGS])
        self.assertEqual(self.peer.controls[4:], [
            struct.pack('<4I5xB2xIHBB', 3, 0, 16, 260, 1, *ROW.key),
            struct.pack('<4I4xIBB1202xIII', 3, 0, 1224, 262, STAMP, 0, 1, 2, 0, len(DATA))])
        self.assertEqual(result.data, DATA)
        self.assertEqual(result.md5_hex, hashlib.md5(DATA, usedforsecurity=False).hexdigest())
        self.assertEqual(result.sha256_hex, hashlib.sha256(DATA).hexdigest())
        self.assertEqual(result.brand, 'isom')
        self.reader.close()
        self.reader.close()
        self.assertEqual(self.peer.closed, 1)
        self.assertTrue(self.reader.evidence.close_reply)
        self.assertTrue(self.reader.evidence.local_closed)
        self.assertEqual(self.reader.evidence.duplicates, 1)
        self.assertEqual(self.reader._password, b'')
        for sensitive in (UID, PASSWORD, SECOND[0], result.filename, result.sha256_hex):
            self.assertNotIn(sensitive, json.dumps(asdict(self.reader.evidence)))

    def test_thirty_wake_rounds_without_lock_or_access(self):
        self.peer.respond_wake = False
        self.peer.wake_plan = {SECOND: [(0, 2)]}
        with self.assertRaises(CameraError) as error:
            self.reader.open()
        self.assertEqual(error.exception.reason, Reason.TIMEOUT)
        self.assertEqual(self.reader.evidence.wake_rounds, 30)
        self.assertEqual(self.peer.contacts, [])
        self.assertEqual(self.peer.sent_for(0x00241205), [])
        self.reader.close()
        self.assertEqual(self.peer.closed, 1)

    def test_binding_waits_sixteen_seconds_and_rejects_stale_conversation(self):
        self.peer.respond_alive = False
        start = self.clock()
        with self.assertRaises(CameraError) as error:
            self.reader.open()
        self.assertEqual(error.exception.reason, Reason.TIMEOUT)
        self.assertAlmostEqual(self.clock() - start, 16, places=2)
        self.assertEqual(self.reader.evidence.requests, 16)
        self.assertFalse(self.peer.controls)

    def test_missing_preview_and_close_reply_are_bounded(self):
        self.peer.before = []
        self.peer.logout = None
        start = self.clock()
        self.reader.open()
        self.assertGreaterEqual(self.clock() - start, 1.6)
        start = self.clock()
        self.reader.close()
        self.assertAlmostEqual(self.clock() - start, 1.5)
        self.assertTrue(self.reader.evidence.local_closed)
        self.assertFalse(self.reader.evidence.close_reply)

    def test_wrong_settings_size_and_logout_failure_still_close_locally(self):
        self.peer.initial = [frame(4, 961, 367)]
        with self.assertRaises(CameraError) as error:
            self.reader.open()
        self.assertEqual(error.exception.reason, Reason.INVALID)
        self.peer.fault = 0x00241207
        with self.assertRaises(OSError):
            self.reader.close()
        self.assertEqual(self.reader._password, b'')
        self.assertEqual(self.peer.closed, 1)
        self.assertTrue(self.reader.evidence.local_closed)

    def test_corrupt_late_duplicate_invalidates_complete_transfer(self):
        self.peer.blocks[-1] = reply(263, chunk(0, bytes(1200)))
        self.reader.open()
        self.reader.pages(STAMP, STAMP + 10)
        with self.assertRaises(CameraError) as error:
            self.reader.clip(ROW)
        self.assertEqual((error.exception.stage, error.exception.reason), (Stage.DOWNLOAD, Reason.INVALID))

    def test_incomplete_transfer_times_out(self):
        self.peer.blocks = self.peer.blocks[:1]
        self.reader.open()
        self.reader.pages(STAMP, STAMP + 10)
        start = self.clock()
        with self.assertRaises(CameraError) as error:
            self.reader.clip(ROW)
        self.assertEqual(error.exception.reason, Reason.INCOMPLETE)
        self.assertAlmostEqual(self.clock() - start, 45, places=2)


class ClipValidationTests(unittest.TestCase):
    def test_offer_rejections(self):
        for body in (b'', offer(name=b''), offer(name=b'../clip'), offer(name=b'a/b'),
                     offer(name=b'a\\b'), offer(name=b'bad\x00'), offer(name=b'\xff'), offer()[:-1],
                     offer(size=0), offer(size=relay.MAX_CLIP_BYTES + 1), offer(flag=1), offer(digest=bytes(16))):
            with self.subTest(size=len(body)), self.assertRaises(CameraError):
                relay.parse_clip_offer(body)
        self.assertEqual(relay.parse_clip_offer(offer(size=relay.MAX_CLIP_BYTES)).size, 32 * 1024 * 1024)

    def test_block_identity_offset_and_size(self):
        transfer = relay.ClipTransfer(ROW, relay.parse_clip_offer(offer()))
        for body, reason in ((b'', Reason.INVALID), (chunk(0, DATA[:1200], stamp=STAMP + 1), Reason.IDENTITY),
                             (chunk(0, DATA[:1200], medium=0), Reason.IDENTITY), (chunk(1, DATA[:1200]), Reason.INVALID),
                             (chunk(2400, b''), Reason.INVALID), (chunk(0, b'x', size=1200), Reason.INVALID),
                             (chunk(1200, DATA[1200:], size=1200), Reason.INVALID)):
            with self.subTest(reason=reason), self.assertRaises(CameraError) as error:
                transfer.add(body)
            self.assertEqual(error.exception.reason, reason)
        self.assertEqual(transfer.blocks, {})

    def test_md5_then_ftyp_and_box_size(self):
        for data, reason in ((DATA[:16], Reason.CHECKSUM), (b'bad', Reason.INVALID), (bytes(16), Reason.INVALID),
                             (b'\0\0\0\x0fftyp' + bytes(8), Reason.INVALID),
                             (b'\0\0\0\x11ftyp' + bytes(8), Reason.INVALID)):
            meta = offer(data, digest=b'x' * 16) if reason == Reason.CHECKSUM else offer(data)
            transfer = relay.ClipTransfer(ROW, relay.parse_clip_offer(meta))
            transfer.add(chunk(0, data))
            with self.subTest(reason=reason), self.assertRaises(CameraError) as error:
                transfer.finish()
            self.assertEqual(error.exception.reason, reason)
