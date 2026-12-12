"""Offline migration checks. These tests make no hardware capability claims."""

import io
import unittest
from contextlib import redirect_stdout
from types import SimpleNamespace

from .. import ubox_device_protocol as native
from .. import ubox_sd_read as sd
from .. import ubox_session_probe as relay
from . import fixtures as fx
from .test_read_probe import FixtureStream


class CompatibilityTests(unittest.TestCase):
    def test_packet_round_trip_at_every_supported_length(self):
        sample = bytes(range(256)) * 6
        for size in range(16, relay.MAX_DATAGRAM_SIZE + 1):
            with self.subTest(size=size):
                packet = relay.packet(0, sample[:size - 16])
                self.assertEqual(relay.decode_packet(relay.encode_packet(packet)), (0, packet))
        self.assertIsNone(relay.decode_packet(bytes(15)))
        self.assertIsNone(relay.decode_packet(bytes(relay.MAX_DATAGRAM_SIZE + 1)))

    def test_frame_split_across_messages_with_another_frame_already_queued(self):
        first = fx.page(2, fx.FIRST)
        second = fx.page(2, fx.SECOND)
        chunks = iter([first.wire[:9], first.wire[9:] + second.wire])
        stream = relay.RdtStream(SimpleNamespace(messages=lambda: chunks))
        self.assertEqual(stream.pop_frame(), first)
        self.assertEqual(stream.pop_frame(), second)
        self.assertIsNone(stream.pop_frame())
        self.assertFalse(stream.buffer)

    def test_intraday_list_matches_filtered_day_with_inclusive_camera_end(self):
        middle = native.Recording(fx.FIRST.start_utc + 30, 10, 0x0104)
        day = (native.Recording(fx.DAY.begin, 10, 0x0104), fx.FIRST, middle, fx.SECOND)
        window = sd.Window(fx.FIRST.start_utc, fx.SECOND.start_utc)
        stream = FixtureStream(pages=[fx.page(3, fx.FIRST, middle, fx.SECOND)])
        with redirect_stdout(io.StringIO()):
            selected = sd.read_list(stream, window)
        self.assertEqual(selected, (fx.FIRST, middle))
        self.assertEqual(selected, tuple(row for row in day if window.contains(row.start_utc)))

    def test_original_transfer_rejects_companion_even_at_same_time(self):
        # DL04 originals use type 3. The XG-23 companion is type 2.
        original = 3
        preview, _ = sd.MEDIA["jpeg"]
        offer = native.decode_file_offer(fx.offer())
        transfer = native.FileTransfer(offer, fx.FIRST.start_utc, original)
        with self.assertRaises(native.ProtocolError):
            transfer.add(fx.block(fx.JPEG[:1200], 0, media_type=preview))
        self.assertEqual(transfer.blocks, {})
        transfer.add(fx.block(fx.JPEG[1200:], 1200, media_type=original, padded=True))
        transfer.add(fx.block(fx.JPEG[:1200], 0, media_type=original))
        self.assertEqual(transfer.verified_bytes(), fx.JPEG)
