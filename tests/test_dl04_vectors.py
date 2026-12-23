"""Fixed synthetic request vectors from the independent comparison at a60ed3386e98."""
import hashlib
import unittest

from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_discovery, dl04_original, dl04_relay, dl04_sd

from .test_dl04_original import RECORD, metadata
from .test_dl04_sd import T, page


class VectorTests(unittest.TestCase):
    def test_corrected_codec_at_every_supported_length(self):
        sample = bytes(i % 251 for i in range(wire.MAX_PACKET))
        digest = hashlib.sha256()
        for size in range(16, wire.MAX_PACKET + 1):
            packet = wire.encode(0x00241409, sample[16:size], route=b'RT')
            digest.update(packet)
            self.assertEqual(wire.decode(packet)[16:], sample[16:size])
        self.assertEqual(digest.hexdigest(), '26cf86b94db4cfcffcaec344e921790083f513c5309c7710ff9e64dfd802cf6e')

    def test_handshake_binding_and_directory(self):
        uid = wire.field('synthetic-camera', 20)
        password = wire.field('synthetic-pw', 16)
        conv = b'xyz!'
        alive = wire.decode(wire.encode(0x00421406, bytes(8) + conv + bytes(8), tag=b'TG', route=b'RT'))
        packets = (
            (wire.wake(uid), 'c4b3bac6e7ec49c69cc36a9a1c4e205d033ca47b1783ce74da5fa494603929aa'),
            (wire.request(uid, password, conv, ('192.0.2.7', 40000)),
             'f9dff17e80883cc5a85c5a91dbfbe5b2daae2a548ee144501ac74f80cf22acd2'),
            (wire.bind(alive), 'd7c923a65b166b09b04fe93b57cda6f812381501e145cf35e347725ce014b039'),
            (wire.directory_query('fixture-camera'),
             '4d6f6fa8382088faca3919c0c41d4efbd1eef50e50143fc0741a7bc1f7c9ba07'),
        )
        for data, expected in packets:
            self.assertEqual(hashlib.sha256(data).hexdigest(), expected)
        self.assertEqual(wire.decode(wire.logout(alive))[76:84], alive[20:28])
        self.assertEqual(hashlib.sha256(''.join(dl04_discovery._MASTER_PINS).encode()).hexdigest(),
                         'ece828ac5ebf5c2916beb89eec74d6fcbea980093ef5e5fc1fa3ca6109ffe227')

    def test_sd_requests_and_flagged_record(self):
        self.assertEqual(dl04_sd.SETTINGS.hex(), '030000000000000004000000c003000000000000')
        self.assertEqual(dl04_sd.list_request(T, T + 10)[16:].hex(), '0000000000003c00fab8556910b9556900000000')
        found, = dl04_sd.decode_page(page(1, (T, 65535, 132, 7))[16:]).records
        self.assertEqual((found.key, found.event_type), ((T, 65535, 132, 7), 4))
        self.assertEqual(dl04_original.metadata_request(RECORD)[16:].hex(), '000000000003000014b95569ffff0401')
        blocks = dl04_original.OriginalBlocks(RECORD, metadata(bytes(12345)), dl04_original.DownloadEvidence())
        self.assertEqual(hashlib.sha256(blocks.request()[16:]).hexdigest(),
                         '81bb816b2e527488843c59adeeb32b319005637abf40fafefc9d56dd5e6c762e')

    def test_access_reply_capture_mode_vectors(self):
        self.assertEqual((wire.ACCESS_REPLY, wire.ACCESS_REPLY_SIZE, wire.ACCESS_CAPTURE_MODE_OFFSET),
                         (0x00421206, 468, 413))
        for raw_byte, expected in (
            (1, dl04_relay.CaptureMode.PHOTO),
            (0, dl04_relay.CaptureMode.VIDEO),
            (2, dl04_relay.CaptureMode.UNKNOWN),
        ):
            body = bytearray(452)
            body[397] = raw_byte  # 64-byte login prefix + DeviceInfo.uconmode byte 333
            packet = wire.encode(wire.ACCESS_REPLY, bytes(body))
            self.assertEqual(len(packet), 468)
            plain = wire.decode(packet)
            self.assertEqual(plain[413], raw_byte)
            self.assertEqual(dl04_relay.parse_capture_mode(plain), expected)
