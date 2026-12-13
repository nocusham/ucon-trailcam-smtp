"""Synthetic packet files with no real network data."""
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import dl04_capture as capture
from tools import dl04_field as field


def pcap(stamps, endian='<', nano=False):
    magic = 0xA1B23C4D if nano else 0xA1B2C3D4
    header = struct.pack(endian + 'IHH4I', magic, 2, 4, 0, 0, 65535, 101)
    return header + b''.join(struct.pack(endian + '4I', stamp, 0, 8, 100) + b'private!'
                             for stamp in stamps)


def pcapng(stamps, endian='<'):
    def block(kind, data):
        length = len(data) + 12
        return struct.pack(endian + 'II', kind, length) + data + struct.pack(endian + 'I', length)

    header = block(0x0A0D0D0A, struct.pack(endian + 'IHHq', 0x1A2B3C4D, 1, 0, -1))
    options = struct.pack(endian + 'HHB3xHHq4x', 9, 1, 9, 14, 8, 50)
    interface = block(1, struct.pack(endian + 'HHI', 101, 0, 65535) + options)
    packets = []
    for stamp in stamps:
        high, low = divmod((stamp - 50) * 10**9, 2**32)
        packets.append(block(6, struct.pack(endian + '5I', 0, high, low, 8, 100) + b'private!'))
    return header + interface + b''.join(packets)


class CaptureTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.home / 'private.pcap'
        self.data = {'format': 1, 'mode': 'app_only', 'status': 'network_finished',
                     'app': {'name': 'ucon'}, 'clock_stable': True, 'windows': [
                         {'label': 'app_start', 'start': 100, 'end': 105},
                         {'label': 'app_action', 'start': 110, 'end': 130},
                         {'label': 'app_stop', 'start': 135, 'end': 140}]}
        self.stamps = [200, 210, 220, 237]

    def test_phone_clock_offset_and_uncertain_boundary(self):
        for endian in ('<', '>'):
            for raw in (pcap(self.stamps, endian), pcap(self.stamps, endian, True), pcapng(self.stamps, endian)):
                self.file.write_bytes(raw)
                result = capture.summarize(self.file, self.data)
                self.assertEqual(result['packets'], 4)
                self.assertEqual(result['reported_bytes'], 400)
                self.assertEqual(result['offset_uncertainty_s'], 4)
                self.assertEqual(result['inside_for_all_offsets'], 1)
                self.assertEqual(result['possibly_inside'], 1)
                self.assertEqual(result['outside'], 2)
                self.assertEqual(self.file.read_bytes(), raw)

    def test_only_headers_are_read(self):
        self.file.write_bytes(pcap(self.stamps))
        read = capture._read

        def headers(stream, n):
            value = read(stream, n)
            self.assertNotIn(b'private!', value)
            return value

        with patch.object(capture, '_read', headers):
            summary = capture.review_capture(self.home, self.data, self.file)
        self.assertNotIn('private', json.dumps(summary))
        self.assertNotIn('stamp', json.dumps(summary))

    def test_capture_larger_than_manual_window_or_clock_jump_keeps_alignment_open(self):
        self.file.write_bytes(pcap([100, 150]))
        self.assertEqual(capture.summarize(self.file, self.data)['alignment'], 'unresolved')
        self.file.write_bytes(pcap(self.stamps))
        self.data['clock_stable'] = False
        self.assertEqual(capture.summarize(self.file, self.data)['alignment'], 'unresolved')

    def test_corrupt_or_unusable_capture_produces_no_report(self):
        for raw in (b'', bytes(32), pcap([]), pcap([11])[:-1], pcapng([123])[:-1],
                    pcapng([123])[:-4] + bytes(4)):
            self.file.write_bytes(raw)
            with self.assertRaises(ValueError):
                capture.review_capture(self.home, self.data, self.file)
        self.assertFalse(list(self.home.glob('capture-*')))

    def test_offline_review_uses_no_credentials(self):
        self.file.write_bytes(pcapng(self.stamps))
        (self.home / 'timeline.private.json').write_text(json.dumps(self.data))
        with (patch('builtins.input', return_value=str(self.file)), patch('builtins.print'),
              patch.object(field, 'read_secret_values', side_effect=AssertionError)):
            self.assertEqual(field.main(['--capture', str(self.home)]), 0)
        output, = self.home.glob('capture-*/capture-summary.json')
        self.assertEqual(json.loads(output.read_text())['reported_bytes'], 400)
