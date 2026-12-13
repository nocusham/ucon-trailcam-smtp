"""Synthetic wire comparison with the service's pinned DL04 reference."""
import hashlib
import unittest
from ipaddress import IPv4Address

from p4p_camera_sdk import p4p_crypto as sdk
from p4p_camera_sdk.relay import (
    MASTERS,
    build_ioctrl_frame,
    parse_queryrsp_relay_candidates,
)

from ucon_trailcam_smtp import h4_crypto
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_discovery as directory
from ucon_trailcam_smtp.camera.dl04_relay import _READ_SETTINGS


class RelayReferenceTests(unittest.TestCase):
    def test_corrected_codec_matches_reference_at_every_supported_length(self):
        sample = bytes(i % 251 for i in range(wire.MAX_PACKET))
        for size in range(16, wire.MAX_PACKET + 1):
            packet = wire.encode(0x00241409, sample[16:size], route=b'RT')
            reference = sdk.wrap_relay_kcp(sample[16:size], b'RT')
            self.assertEqual(packet, h4_crypto.encode(reference))
            self.assertEqual(wire.decode(packet), reference)

    def test_dl04_packets_match_service_without_running_either_network_client(self):
        uid, password, conv = 'synthetic-camera', 'synthetic-pw', b'xyz!'
        local = ('192.0.2.7', 40000)
        encoded_uid = wire.field(uid, 20)
        encoded_password = wire.field(password, 16)
        self.assertEqual(wire.wake(encoded_uid), h4_crypto.encode(
            sdk.build_handshake_plaintext(uid, 0x00241201, 0x101)))
        self.assertEqual(wire.request(encoded_uid, encoded_password, conv, local),
                         h4_crypto.encode(sdk.build_rlystreamreq(uid, password, conv, *local)))
        alive = wire.decode(wire.encode(0x00421406, bytes(8) + conv + bytes(8), tag=b'TG', route=b'RT'))
        binding = sdk.parse_rlystreamrsp(alive)
        self.assertEqual(wire.bind(alive), h4_crypto.encode(sdk.build_relay_bind(binding)))
        # Native DL04 logout includes both binding words at a different offset.
        self.assertNotEqual(wire.logout(alive), h4_crypto.encode(sdk.build_relay_logout(binding)))
        self.assertEqual(wire.decode(wire.logout(alive))[76:84], alive[20:28])
        self.assertEqual(_READ_SETTINGS, build_ioctrl_frame(0, 960, bytes(4)))

    def test_directory_reference_without_dns_or_network(self):
        uid = 'fixture-camera'
        self.assertEqual(wire.directory_query(uid), h4_crypto.encode(
            sdk.build_handshake_plaintext(uid, sdk.MSG_QUERYREQ)))
        self.assertEqual(tuple(hashlib.sha256(IPv4Address(ip).packed).hexdigest()
                               for ip, port in MASTERS if port == 10240), directory._MASTER_PINS)
        body = bytearray(136)
        body[4:24] = wire.field(uid, 20)
        ips = ['192.0.2.1', '192.0.2.2', '192.0.2.3', '192.0.2.4']
        body[56:72] = b''.join(IPv4Address(ip).packed for ip in ips)
        packet = wire.encode(wire.DIRECTORY_REPLY, bytes(body))
        self.assertEqual(parse_queryrsp_relay_candidates(wire.decode(packet)), [(ip, 20001) for ip in ips])
