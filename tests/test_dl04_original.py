"""Independent DL04 transfer tests with real KCP and generated JPEGs. No SDK."""
import hashlib
import json
import struct
import unittest
from dataclasses import asdict, replace
from io import BytesIO
from ipaddress import IPv4Address
from unittest.mock import patch

from PIL import Image

from ucon_trailcam_smtp.camera import (
    CameraError,
    Device,
    ReadSession,
    Reason,
    Recording,
    Stage,
)
from ucon_trailcam_smtp.camera import dl04_original as original
from ucon_trailcam_smtp.camera import dl04_relay as relay
from ucon_trailcam_smtp.camera.dl04 import verify_original

from .test_dl04_relay import ADDRESS, PASSWORD, UID, Clock
from .test_dl04_sd import ListRelay, T, page

STAMP = T + 20
ROW = (STAMP, 65535, 4, 1)
RECORD = Recording(STAMP, 65535, 4, 4, 1)
NAME = '20260101_000020_000_65535_PH.jpg'


def jpeg(size, color='green'):
    buf = BytesIO()
    Image.new('RGB', size, color).save(buf, 'JPEG')
    return buf.getvalue()


HD = jpeg((480, 240))
PREVIEW = jpeg((32, 16))


def metadata(data=HD, name=NAME):
    return struct.pack('<6xHI16s', len(name), len(data), hashlib.md5(data).digest()) + name.encode()


def blocks(data=HD, stamp=STAMP, file_type=3):
    for i, offset in enumerate(range(0, len(data), 1200)):
        chunk = data[offset:offset + 1200]
        yield (struct.pack('<4xI2xBxHHII', stamp, file_type, (len(data) + 1199) // 1200,
                           i, offset, len(chunk)) + chunk.ljust(1200, b'\0'))


def response(code, body, marker=4):
    return struct.pack('<4I', marker, 0, len(body), code) + body


def data_frames(data=HD, **kwargs):
    return [response(263, b, 0x1000004) for b in blocks(data, **kwargs)]


class OriginalRelay(ListRelay):
    def __init__(self, clock, data=HD):
        super().__init__(clock)
        self.pages = [page(1, ROW)]
        self.meta = [response(261, metadata(data))]
        self.files = data_frames(data)

    def respond(self, messages):
        if messages is self.after:
            code = int.from_bytes(self.controls[-1][12:16], 'little')
            if code == 260:
                messages = self.meta
            if code == 262:
                messages = self.files
        super().respond(messages)

    @property
    def operations(self):
        return [int.from_bytes(c[12:16], 'little') for c in self.controls]


class BlockTests(unittest.TestCase):
    def setup_blocks(self, data=HD):
        return original.OriginalBlocks(RECORD, metadata(data), original.DownloadEvidence())

    def test_metadata_keeps_source_flags_and_requests_only_type_three(self):
        request = original.metadata_request(replace(RECORD, src_event=132))
        self.assertEqual(struct.unpack_from('<4I', request), (3, 0, 16, 260))
        self.assertEqual(request[16:], struct.pack('<5xB2xIHBB', 3, STAMP, 65535, 132, 1))
        for bad in (replace(RECORD, src_status=0), replace(RECORD, src_event=3),
                    replace(RECORD, length=10), replace(RECORD, start_time=2**32)):
            with self.assertRaises(CameraError):
                original.metadata_request(bad)

    def test_refuse_missing_size_oversize_missing_md5_and_unsafe_names(self):
        good = metadata()
        for bad in (good[:27], good[:-1], good + b'x', b'\x01' + good[1:],
                    good[:8] + bytes(4) + good[12:], good[:8] + b'\xff' * 4 + good[12:],
                    good[:12] + bytes(16) + good[28:], metadata(name=NAME.replace('PH', 'NH')),
                    metadata(name=NAME.replace('PH', 'P')), metadata(name=NAME.replace('01_', '99_')),
                    good[:28] + b'../' + good[31:], good[:28] + b'\xff' + good[29:]):
            with self.assertRaises(CameraError):
                original.OriginalBlocks(RECORD, bad, original.DownloadEvidence())

    def test_reorder_exact_repeat_short_last_and_multiple_of_chunk(self):
        for size in (1, 1199, 1200, 1201, 2400, 2401):
            data = bytes(n % 251 for n in range(size))
            assembly = self.setup_blocks(data)
            parts = list(blocks(data))
            for part in reversed(parts):
                assembly.add(part)
            assembly.add(parts[-1][:24 + ((size - 1) % 1200) + 1])
            self.assertEqual(b''.join(assembly.transfer().chunks), data)
            self.assertEqual(assembly.evidence.repeats, 1)
            self.assertEqual(assembly.evidence.padded_last, size % 1200 != 0)

    def test_block_counts_and_indices_over_one_byte(self):
        data = bytes(1200 * 256 + 1)
        assembly = self.setup_blocks(data)
        for block in blocks(data):
            assembly.add(block)
        self.assertEqual(assembly.evidence.blocks, 257)
        self.assertEqual(b''.join(assembly.transfer().chunks), data)

    def test_reject_foreign_preview_bad_count_index_offset_length_padding_and_surplus(self):
        first, *_, last = list(blocks())
        for bad in (first[:23], first[:-1], last[:-1], last + b'\0', last[:-1] + b'x',
                    next(blocks(stamp=STAMP + 1)), next(blocks(file_type=2)),
                    *(first[:pos] + bytes([first[pos] ^ 1]) + first[pos + 1:] for pos in (12, 14, 16, 20))):
            with self.assertRaises(CameraError):
                self.setup_blocks().add(bad)

    def test_partial_conflicting_and_corrupt_data_never_produce_a_verified_original(self):
        parts = list(blocks())
        assembly = self.setup_blocks()
        assembly.add(parts[0])
        with self.assertRaises(CameraError) as err:
            assembly.transfer()
        self.assertEqual(err.exception.reason, Reason.INCOMPLETE)
        modified = parts[0][:70] + bytes([parts[0][70] ^ 1]) + parts[0][71:]
        with self.assertRaises(CameraError):
            assembly.add(modified)
        other = self.setup_blocks()
        for part in [modified, *parts[1:]]:
            other.add(part)
        with self.assertRaises(CameraError) as err:
            verify_original(RECORD, other.transfer())
        self.assertEqual(err.exception.reason, Reason.CHECKSUM)


class OriginalTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.peer = OriginalRelay(self.clock)
        self.enterContext(patch.object(relay, 'socket', return_value=self.peer))
        self.enterContext(patch.object(relay, 'monotonic', self.clock))
        with patch.object(IPv4Address, 'is_global', True):
            self.reader = relay.DL04Reader(UID, PASSWORD, relay=ADDRESS, listing=True, expected_original=NAME)
        self.device = Device(UID, lambda: self.reader)

    def attempt(self, reason, *, others=(), stage=Stage.DOWNLOAD):
        result = None
        with self.assertRaises(CameraError) as caught, ReadSession(self.device) as session:
            session.list_events(T, T + 40)
            result = session.dl04_original(STAMP, other_captures=others)
        self.assertEqual((caught.exception.stage, caught.exception.reason), (stage, reason))
        self.assertTrue(self.reader.evidence.local_closed)
        self.assertEqual(self.peer.closed, 1)
        self.assertEqual(self.reader.inventory, ())
        self.assertIsNone(self.reader._expected_original)
        return result

    def test_complete_reordered_fragmented_with_trailing_duplicate_and_transport_acks(self):
        m, = self.peer.meta
        self.peer.meta = [m[:7], m[7:]]
        first, *rest = self.peer.files
        self.peer.files = [*reversed(rest), first[:17], first[17:], first]
        image = self.attempt(Reason.UNCONFIRMED, stage=Stage.CLOSE)
        self.assertEqual((image.data, image.filename, image.recording), (HD, NAME, RECORD))
        self.assertEqual(image.sha256, hashlib.sha256(HD).hexdigest())
        self.assertEqual((image.width, image.height), (480, 240))
        self.assertEqual(self.peer.operations, [960, 8474, 0, 256, 960, 260, 262])
        self.assertEqual(self.peer.server.get_outbound_packets(), 0)
        stats = self.reader.download
        self.assertTrue(stats.metadata_acked and stats.data_acked and stats.padded_last)
        self.assertEqual((stats.blocks, stats.repeats), (len(rest) + 1, 1))
        summary = json.dumps([asdict(stats), asdict(self.reader.evidence)])
        for hidden in (NAME, str(STAMP), image.sha256, image.md5, PASSWORD, UID):
            self.assertNotIn(hidden, summary)

    def test_one_attempt_per_binding_even_after_success(self):
        with self.assertRaises(CameraError) as err, ReadSession(self.device) as session:
            session.list_events(T, T + 40)
            session.dl04_original(STAMP, other_captures=())
            session.dl04_original(STAMP, other_captures=())
        self.assertEqual(err.exception.reason, Reason.CLOSED)
        self.assertEqual(self.peer.operations.count(260), 1)

    def test_same_second_collision_blocks_metadata(self):
        self.peer.pages = [page(2, ROW, (STAMP, 60, 3, 0))]
        self.attempt(Reason.IDENTITY)
        self.assertNotIn(260, self.peer.operations)

    def test_ambiguous_cloud_match_stops_before_metadata(self):
        self.attempt(Reason.AMBIGUOUS, others=(STAMP + 1,), stage=Stage.MATCH)
        self.assertNotIn(260, self.peer.operations)

    def test_unrelated_native_name_stops_before_bulk(self):
        self.peer.meta = [response(261, metadata(name=NAME.replace('000020', '000021')))]
        self.attempt(Reason.IDENTITY)
        self.assertNotIn(262, self.peer.operations)
        self.assertEqual(self.reader.download.rejected_at, 'card_filename')

    def test_zero_size_never_uses_reference_size(self):
        self.peer.meta = [response(261, metadata(b''))]
        self.attempt(Reason.INVALID)
        self.assertNotIn(262, self.peer.operations)
        self.assertEqual(self.reader.download.rejected_at, 'metadata_size')

    def test_unrequested_file_before_bulk_is_rejected(self):
        self.peer.meta = [self.peer.meta[0] + self.peer.files[0]]
        self.attempt(Reason.INVALID)
        self.assertNotIn(262, self.peer.operations)

    def test_stale_metadata_received_in_list_tail_cannot_authorize_download(self):
        self.peer.tail += self.peer.meta
        self.peer.meta = []
        self.attempt(Reason.TIMEOUT)
        self.assertNotIn(262, self.peer.operations)

    def test_data_timeout_sends_one_request_only(self):
        self.peer.files = []
        self.attempt(Reason.TIMEOUT)
        self.assertEqual(self.peer.operations.count(262), 1)

    def test_missing_final_block_is_incomplete(self):
        self.peer.files.pop()
        self.attempt(Reason.INCOMPLETE)

    def test_conflicting_repeat_after_full_coverage_is_rejected(self):
        first = self.peer.files[0]
        self.peer.files.append(first[:48] + bytes([first[48] ^ 1]) + first[49:])
        self.attempt(Reason.INVALID)

    def test_preview_with_matching_jpeg_and_checksum_is_rejected(self):
        self.peer.meta = [response(261, metadata(PREVIEW))]
        self.peer.files = data_frames(PREVIEW, file_type=2)
        self.attempt(Reason.NOT_ORIGINAL)
