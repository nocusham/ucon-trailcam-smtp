import json
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path

from ucon_trailcam_smtp.camera.dl04_metrics import MeasuredSocket, Meter


class TrafficTests(unittest.TestCase):
    def test_udp_loopback(self):
        # Record exact synthetic socket payloads inside a private self-cleaning directory.
        parent = Path(tempfile.gettempdir()).resolve()
        self.assertFalse(parent.is_relative_to(Path(__file__).resolve().parents[1]))
        directory = Path(self.enterContext(tempfile.TemporaryDirectory(prefix='dl04-loopback-', dir=parent)))
        path = directory / 'udp-payloads.private.jsonl'
        stream = self.enterContext(os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600),
                                             'w', buffering=1))

        def capture(direction, data):
            row = {'direction': direction, 'monotonic_ns': time.monotonic_ns(), 'payload_hex': data.hex()}
            print(json.dumps(row), file=stream)

        meter = Meter()
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as peer:
            peer.bind(('127.0.0.1', 0))
            peer.settimeout(2)
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
                udp.bind(('127.0.0.1', 0))
                client = MeasuredSocket(udp, meter)
                client.settimeout(2)
                request = b'abc'
                sent = client.sendto(request, peer.getsockname())
                capture('client_send', request[:sent])
                data, addr = peer.recvfrom(100)
                capture('peer_receive', data)
                self.assertEqual(data, b'abc')
                meter.start('reply')
                reply = b'hello'
                sent = peer.sendto(reply, addr)
                capture('peer_send', reply[:sent])
                data, _ = client.recvfrom(100)
                capture('client_receive', data)
                self.assertEqual(data, b'hello')
        self.assertEqual([bytes.fromhex(json.loads(row)['payload_hex']) for row in path.read_text().splitlines()],
                         [b'abc', b'abc', b'hello', b'hello'])
        self.assertEqual(meter.data.by_phase['setup'].sent_bytes, 3)
        self.assertEqual(meter.data.by_phase['reply'].received_bytes, 5)
        self.assertEqual(meter.data.by_phase['setup'].sent, 1)
        self.assertEqual(meter.data.by_phase['reply'].received, 1)
