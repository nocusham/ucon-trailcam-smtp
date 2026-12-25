"""Synthetic directory exchange. No vendor DNS, live UID, packet capture or SDK."""
import asyncio
import hashlib
import unittest
from dataclasses import asdict
from ipaddress import IPv4Address
from unittest.mock import AsyncMock, MagicMock, patch

from ucon_trailcam_smtp.camera import CameraError
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_discovery as directory

UID = 'test-device'
FIELD = wire.field(UID, 20)
MASTERS = tuple(f'198.51.100.{n}' for n in range(1, 7))
RELAYS = tuple(f'192.0.2.{n}' for n in range(1, 5))
ENDPOINTS = tuple((ip, 20001) for ip in RELAYS)


def reply(ips=RELAYS, uid=FIELD, command=wire.DIRECTORY_REPLY, *, flags=None, ports=None):
    body = bytearray(136)
    body[4:24] = uid
    for i, entry in enumerate(ips):
        if isinstance(entry, tuple):
            ip, port = entry
        else:
            ip, port = entry, 20001
        if ports is not None and i < len(ports):
            port = ports[i]
        flag = 1 if flags is None else flags[i]
        body[36 + i] = flag
        body[40 + 2 * i:42 + 2 * i] = port.to_bytes(2, 'big')
        body[56 + i * 4:60 + i * 4] = IPv4Address(ip).packed
    return wire.encode(command, bytes(body))


class DirectoryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.report = directory.DirectoryEvidence()
        self.sock = self.enterContext(patch.object(directory, 'socket', side_effect=lambda *_: MagicMock()))
        self.sockets = []

    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.dns = self.enterContext(patch.object(self.loop, 'getaddrinfo', side_effect=self.addresses))
        self.connect = self.enterContext(patch.object(self.loop, 'sock_connect', side_effect=self.contact))
        self.send = self.enterContext(patch.object(self.loop, 'sock_sendall', new_callable=AsyncMock))
        self.recv = self.enterContext(patch.object(self.loop, 'sock_recv', return_value=reply()))
        pins = tuple(hashlib.sha256(IPv4Address(ip).packed).hexdigest() for ip in MASTERS)
        self.enterContext(patch.object(directory, '_MASTER_PINS', pins))
        # Allow only the test networks here. Other addresses still use the real checks.
        self.enterContext(patch.object(IPv4Address, 'is_global',
                                       property(lambda ip: str(ip) in MASTERS + RELAYS)))

    @staticmethod
    def addresses(name, port, **kwargs):
        index = int(name[1]) - 1
        return [(directory.AF_INET, directory.SOCK_DGRAM, 17, '', (MASTERS[index], 0))]

    def contact(self, sock, address):
        self.sockets.append((sock, address))

    def test_strict_envelope_uid_and_order(self):
        packet = reply()
        plain = wire.decode(packet)
        self.assertEqual(directory.candidates(packet, FIELD), ENDPOINTS)
        self.assertEqual(directory.candidates(plain, FIELD), ENDPOINTS)
        self.assertEqual(directory.candidates(reply([RELAYS[1], RELAYS[1], RELAYS[0]]), FIELD),
                         ((RELAYS[1], 20001), (RELAYS[0], 20001)))
        for bad in (b'', packet[:-1], packet + bytes(1), plain[:4] + bytes(2) + plain[6:],
                    reply(uid=b'x' * 20), reply(command=wire.WAKE_REPLY), reply([]),
                    reply([RELAYS[0], '127.0.0.1']), reply(['10.0.0.1']), reply(['224.1.1.1'])):
            self.assertEqual(directory.candidates(bad, FIELD), ())

    def test_per_slot_flags_ports_dedup_and_fail_closed(self):
        mixed = reply(
            [(RELAYS[0], 20001), (RELAYS[1], 20002), (RELAYS[2], 21000), (RELAYS[3], 23456)],
            flags=(1, 2, 1, 0),
        )
        self.assertEqual(directory.candidate_endpoints(mixed, FIELD),
                         ((RELAYS[0], 20001), (RELAYS[2], 21000)))
        distinct_ports = reply(
            [(RELAYS[0], 20001), (RELAYS[0], 20002), (RELAYS[0], 20001), ('0.0.0.0', 0)],
            flags=(1, 1, 1, 1),
        )
        self.assertEqual(directory.candidate_endpoints(distinct_ports, FIELD),
                         ((RELAYS[0], 20001), (RELAYS[0], 20002)))
        # Disabled slot with port 0 is skipped only when IPv4 is public unicast.
        disabled_zero_port = reply([(RELAYS[0], 20002), (RELAYS[1], 0)], flags=(1, 0))
        self.assertEqual(directory.candidate_endpoints(disabled_zero_port, FIELD), ((RELAYS[0], 20002),))
        # Enabled slot with port 0 rejects the entire packet.
        self.assertEqual(directory.candidate_endpoints(reply([(RELAYS[0], 20001), (RELAYS[1], 0)]), FIELD), ())
        # Non-public IPv4 on a disabled slot still rejects the entire packet.
        for bad_ip in ('127.0.0.1', '10.0.0.1', '169.254.1.1', '224.1.1.1'):
            with self.subTest(bad_ip=bad_ip):
                self.assertEqual(
                    directory.candidate_endpoints(reply([(RELAYS[0], 20001), (bad_ip, 20002)], flags=(1, 0)), FIELD),
                    (),
                )

    async def test_six_connected_queries_one_vote_per_peer_and_no_disclosure(self):
        custom = ((RELAYS[0], 23456), (RELAYS[1], 20002), (RELAYS[2], 21000), (RELAYS[3], 20001))
        self.recv.return_value = reply(custom)
        self.assertEqual(await directory.discover_relays(UID, self.report, reference=RELAYS[0]), custom)
        self.assertEqual([x[1] for x in self.sockets], [(host, 10240) for host in MASTERS])
        self.assertEqual(self.send.await_count, 6)
        for call in self.send.await_args_list:
            packet = wire.decode(call.args[1])
            self.assertEqual(len(packet), 60)
            self.assertEqual(wire.command(packet), 0x00281051)
            self.assertEqual(packet[16:], bytes(4) + FIELD + bytes(20))
        self.assertEqual((self.report.agreeing, self.report.candidates, self.report.reference_rank), (6, 4, 1))
        self.assertTrue(self.report.reference_seen)
        shown = str(asdict(self.report))
        for value in (UID, *MASTERS, *RELAYS, '23456', '20002', '21000', '20001'):
            self.assertNotIn(value, shown)

    async def test_directory_timing_retains_full_wait_and_only_final_majority(self):
        # The earliest reply is a different ordering. The last peer times out.
        self.recv.side_effect = [reply(tuple(reversed(RELAYS))), reply(), reply(), reply(), reply(), TimeoutError()]
        ticks = [1, 1.1, 1.1, 1.2, 1.25, 1.3, 1.35, 1.4, 3.1, 3.1, 3.1]
        with patch.object(directory, 'monotonic', side_effect=ticks):
            self.assertEqual(await directory.discover_relays(UID, self.report), ENDPOINTS)
        stats = self.report
        self.assertEqual((stats.first_valid_ms, stats.third_agreeing_ms, stats.queries_ms), (100, 250, 2000))
        self.assertEqual((stats.dns_ms, stats.query_timeouts, stats.elapsed_ms), (100, 1, 2100))
        self.assertEqual((stats.udp.sent, stats.udp.received), (6, 5))
        self.assertEqual((stats.udp.sent_bytes, stats.udp.received_bytes), (360, 760))

    async def test_directory_no_replies_and_truncated_datagrams(self):
        self.recv.return_value = bytes(153)
        self.assertFalse(await directory.discover_relays(UID, self.report))
        self.assertEqual(self.report.udp.possibly_truncated, 24)
        self.assertIsNone(self.report.third_agreeing_ms)
        self.assertIsNone(self.report.first_valid_ms)

    async def test_unreviewed_dns_changes_never_receive_a_uid(self):
        self.dns.side_effect = lambda *a, **k: self.addresses('m1', None)
        self.assertEqual(await directory.discover_relays(UID, self.report), ())
        self.assertEqual(self.report.masters, 1)
        self.sock.assert_not_called()

    async def test_failed_dns_does_not_use_static_relays(self):
        self.dns.side_effect = OSError('private resolver text')
        self.assertEqual(await directory.discover_relays(UID, self.report), ())
        self.assertEqual(self.report.masters, 0)
        self.sock.assert_not_called()

    async def test_invalid_uid_stops_before_dns(self):
        with self.assertRaises(CameraError):
            await directory.discover_relays('x' * 21, self.report)
        self.dns.assert_not_called()

    async def test_bad_reply_before_current_one_and_context_cleanup(self):
        ctx = MagicMock()
        self.sock.side_effect = None
        self.sock.return_value = ctx
        self.recv.side_effect = [reply(command=0x00828006), reply(uid=bytes(20)), reply()]
        self.assertEqual(await directory._query(MASTERS[0], b'query', FIELD, self.report), ENDPOINTS)
        self.assertEqual(self.report.rejected, 2)
        ctx.__exit__.assert_called_once()

    async def test_noise_and_silence_remain_bounded(self):
        self.recv.return_value = b'bad'
        self.assertEqual(await directory._query(MASTERS[0], b'query', FIELD, self.report), ())
        self.assertEqual(self.recv.await_count, 4)
        self.recv.side_effect = TimeoutError
        self.assertEqual(await directory.discover_relays(UID, self.report), ())
        self.assertEqual(self.report.replies, 0)

    async def test_directory_error_does_not_remove_other_votes(self):
        self.recv.side_effect = [OSError(), TimeoutError(), reply(), reply(), reply(), reply()]
        self.assertEqual(await directory.discover_relays(UID, self.report), ENDPOINTS)
        self.assertEqual(self.report.agreeing, 4)

    def test_no_quorum_or_split_order_cannot_select_a_peer(self):
        other = tuple(reversed(ENDPOINTS))
        alt = ((RELAYS[0], 20002), *ENDPOINTS[1:])
        for replies in (
            [],
            [ENDPOINTS] * 2,
            [ENDPOINTS, other] * 3,
            [ENDPOINTS] * 2 + [other] + [()] * 3,
            [ENDPOINTS] * 3 + [other] * 2 + [alt],
        ):
            report = directory.DirectoryEvidence()
            self.assertEqual(directory.agree(replies, report, reference=RELAYS[0]), ())
            self.assertEqual(report.eligible, 0)
            self.assertIsNone(report.reference_rank)

    def test_reference_cannot_change_the_selected_order(self):
        minority = (('192.0.2.20', 21234),)
        replies = [minority, ENDPOINTS, ENDPOINTS, ENDPOINTS, minority]
        self.assertEqual(directory.agree(replies, self.report, reference=minority[0][0]), ENDPOINTS)
        self.assertEqual(self.report.agreeing, 3)
        self.assertTrue(self.report.reference_seen)
        self.assertIsNone(self.report.reference_rank)
