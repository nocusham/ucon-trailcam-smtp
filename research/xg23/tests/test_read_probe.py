"""Adapted XG-23 follow-up tests, using synthetic data and fake sessions."""

import io
import json
import os
import struct
import subprocess
import tempfile
import unittest
from contextlib import contextmanager, redirect_stdout
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from zoneinfo import ZoneInfo

from . import fixtures as fx
from .. import ubox_device_protocol as native
from .. import ubox_read as cli
from .. import ubox_sd_read as sd
from .. import ubox_session_probe as relay
from ..ubox_metrics import ProbeError, TransportStats


PROBE_DIR = Path(__file__).resolve().parents[1]


class FixtureStream:
    def __init__(self, pages=(), blocks=(), response=None):
        self.pages = pages
        self.blocks = blocks
        self.response = response if response is not None else fx.offer()
        self.controls = []
        self.kcp = SimpleNamespace(summary=lambda: {})

    def frames(self, timeout):
        if timeout == 22.0:
            yield from self.blocks

    def send(self, command, body):
        self.controls.append((command, body))

    def send_group(self, controls):
        self.controls.extend(controls)

    def require_control(self, command, _reason):
        return fx.info() if command == 0x03C1 else self.response

    def control_frames(self, command, reason, *, timeout):
        assert command == 0x0101 and timeout == 15.0
        yield from self.pages
        raise ProbeError(reason)


class ListingTests(unittest.TestCase):
    def test_complete_and_empty_lists(self):
        self.assertEqual(native.collect_recordings([fx.page(2, fx.FIRST, fx.SECOND)]), (fx.FIRST, fx.SECOND))
        self.assertEqual(native.collect_recordings([fx.page(0)]), ())

    def test_second_page_and_duplicate(self):
        progress = {}
        pages = [fx.page(2, fx.FIRST), fx.page(2, fx.FIRST), fx.page(2, fx.SECOND)]
        self.assertEqual(native.collect_recordings(pages, progress=progress), (fx.FIRST, fx.SECOND))
        self.assertEqual(progress, {"expected_records": 2, "unique_records": 2, "list_pages": 3,
                                    "duplicate_records": 1})

    def test_missing_page_and_changed_count(self):
        with self.assertRaisesRegex(native.ProtocolError, "Incomplete"):
            native.collect_recordings([fx.page(2, fx.FIRST)])
        with self.assertRaisesRegex(native.ProtocolError, "Changed"):
            native.collect_recordings([fx.page(2, fx.FIRST), fx.page(3, fx.SECOND)])

    def test_list_timeout_retains_partial_counts(self):
        output = io.StringIO()
        with redirect_stdout(output), self.assertRaisesRegex(ProbeError, "sd_list_timeout"):
            sd.read_list(FixtureStream(pages=[fx.page(2, fx.FIRST)]), fx.DAY)
        row = json.loads(output.getvalue())
        self.assertEqual((row["expected_records"], row["unique_records"]), (2, 1))
        self.assertFalse(row["complete"])

    def test_exact_and_ambiguous_selection(self):
        self.assertEqual(sd.choose_recording([fx.FIRST, fx.FIRST]), fx.FIRST)
        self.assertEqual(sd.choose_recording([fx.FIRST, fx.SECOND], fx.SECOND.start_utc), fx.SECOND)
        same_second = native.Recording(fx.FIRST.start_utc, 10, 0x0204)
        with self.assertRaisesRegex(ProbeError, "ambiguous"):
            sd.choose_recording([fx.FIRST, same_second], fx.FIRST.start_utc)
        with self.assertRaisesRegex(ProbeError, "not_found"):
            sd.choose_recording([], fx.FIRST.start_utc)

    def test_midnight_and_explicit_utc(self):
        begin = sd.utc_second("2000-01-14T23:00:00Z")
        end = sd.utc_second("2000-01-15T23:00:00+00:00")
        self.assertEqual((fx.DAY.begin, fx.DAY.end), (begin, end))
        self.assertTrue(fx.DAY.contains(begin))
        self.assertTrue(fx.DAY.contains(end - 1))
        self.assertFalse(fx.DAY.contains(begin - 1))
        self.assertFalse(fx.DAY.contains(end))
        for value in ("2000-01-14T23:00:00", "2000-01-14T23:00:00+01:00", "2000-01-14T23:00:00.1Z"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                sd.utc_second(value)
        with self.assertRaises(ValueError):
            sd.Window(end, begin)

    def test_list_boundary_filtered_after_completion(self):
        records = [native.Recording(fx.DAY.begin, 10, 0x0104), native.Recording(fx.DAY.end, 10, 0x0104)]
        output = io.StringIO()
        with redirect_stdout(output):
            selected = sd.read_list(FixtureStream(pages=[fx.page(2, *records)]), fx.DAY)
        row = json.loads(output.getvalue())
        self.assertEqual(selected, (records[0],))
        self.assertEqual((row["unique_records"], row["outside_window"]), (2, 1))

    def test_spring_and_autumn_day_lengths(self):
        zone = ZoneInfo("Europe/Berlin")
        spring = sd.Window.local_day(date(2020, 3, 29), zone)
        autumn = sd.Window.local_day(date(2020, 10, 25), zone)
        self.assertEqual(spring.end - spring.begin, 23 * 3600)
        self.assertEqual(autumn.end - autumn.begin, 25 * 3600)
        repeated_hour = [sd.utc_second(time) for time in ("2020-10-25T00:30:00Z", "2020-10-25T01:30:00Z")]
        self.assertTrue(all(autumn.contains(instant) for instant in repeated_hour))
        self.assertEqual(sd.describe(native.Recording(repeated_hour[0], 10, 260), zone)["recorded_local"],
                         "2020-10-25T02:30:00+02:00")
        self.assertEqual(sd.describe(native.Recording(repeated_hour[1], 10, 260), zone)["recorded_local"],
                         "2020-10-25T02:30:00+01:00")


class TransferTests(unittest.TestCase):
    def test_jpeg_and_device_identity_checks(self):
        first = fx.block(fx.JPEG[:1200], 0)
        last = fx.block(fx.JPEG[1200:], 1200, padded=True)
        stream = FixtureStream(blocks=[last, last, first])
        output = io.StringIO()
        reference = sd.Reference(fx.JPEG_NAME[9:], fx.JPEG)
        with redirect_stdout(output):
            sd.prepare_stream(stream)
            data = sd.read_file(stream, fx.FIRST, "jpeg", fx.DAY.camera_zone, 2000, reference)
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(data, fx.JPEG)
        self.assertEqual((rows[-1]["width"], rows[-1]["height"]), (16, 8))
        self.assertTrue(rows[-1]["reference_sha256_equal"])
        self.assertEqual(rows[-2]["duplicate_blocks"], 1)
        self.assertEqual([command for command, _ in stream.controls], [0x03C0, 0x0104, 0x0106])

    def test_mp4_and_selector_fields(self):
        stream = FixtureStream(blocks=[fx.block(fx.MP4_HEADER, 0, media_type=1)],
                               response=fx.offer(fx.MP4_HEADER, fx.MP4_NAME))
        record = native.Recording(fx.FIRST.start_utc, 10, 0x1234)
        with redirect_stdout(io.StringIO()):
            self.assertEqual(sd.read_file(stream, record, "mp4", None, 2000), fx.MP4_HEADER)
        self.assertEqual(struct.unpack("<5xB2xIHH", stream.controls[0][1]), (1, record.start_utc, 10, 0x1234))
        self.assertEqual(struct.unpack("<4xIBB1202xIII", stream.controls[1][1]),
                         (record.start_utc, 0, 1, 1, 0, len(fx.MP4_HEADER)))

    def test_bad_blocks(self):
        offer = native.decode_file_offer(fx.offer())
        for bad_block in (fx.block(fx.JPEG[:1200], 1), fx.block(fx.JPEG[:1200], 2400),
                          fx.block(fx.JPEG[1200:], 0), fx.block(fx.JPEG[:1200], 0, media_type=1),
                          fx.block(fx.JPEG[:1200], 0, epoch=fx.FIRST.start_utc + 1)):
            with self.assertRaises(native.ProtocolError):
                native.FileTransfer(offer, fx.FIRST.start_utc, 2).add(bad_block)
        transfer = native.FileTransfer(offer, fx.FIRST.start_utc, 2)
        transfer.add(fx.block(fx.JPEG[:1200], 0))
        with self.assertRaisesRegex(native.ProtocolError, "Conflicting"):
            transfer.add(fx.block(bytes(1200), 0))

    def test_checksum_and_incomplete_transfer(self):
        for blocks, digest, error, failure in (
            ([fx.block(fx.JPEG[:1200], 0)], None, ProbeError, "incomplete"),
            ([fx.block(fx.JPEG[:1200], 0), fx.block(fx.JPEG[1200:], 1200)], b"x" * 16,
             native.ProtocolError, "checksum"),
        ):
            stream = FixtureStream(blocks=blocks, response=fx.offer(digest=digest))
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(error, failure):
                sd.read_file(stream, fx.FIRST, "jpeg", fx.DAY.camera_zone, 2000)

    def test_wrong_name_time_and_limits_fail_before_bulk(self):
        reference = sd.Reference("other.jpg", fx.JPEG)
        for response, limit, check, failure in (
            (fx.offer(name=fx.JPEG_NAME.replace("120000", "130000")), 2000, None, "time_disagrees"),
            (fx.offer(name=fx.JPEG_NAME.replace(".jpg", ".mp4")), 2000, None, "name_or_duration"),
            (fx.offer(), 300, None, "exceeds_byte_limit"),
            (fx.offer(), 2000, reference, "differs_from_reference"),
        ):
            stream = FixtureStream(response=response)
            with redirect_stdout(io.StringIO()), self.assertRaisesRegex(ProbeError, failure):
                sd.read_file(stream, fx.FIRST, "jpeg", fx.DAY.camera_zone, limit, check)
            self.assertEqual([command for command, _ in stream.controls], [0x0104])

    def test_existing_destination_and_abort_at_save(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "clip.jpg"
            target.write_bytes(b"existing")
            with self.assertRaisesRegex(ProbeError, "exists"):
                sd.save_verified(fx.JPEG, target)
            self.assertEqual(target.read_bytes(), b"existing")
            target.unlink()
            with patch.object(sd.os, "fsync", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
                sd.save_verified(fx.JPEG, target)
            self.assertEqual(list(Path(directory).iterdir()), [])
            sd.save_verified(fx.JPEG, target)
            self.assertEqual(target.read_bytes(), fx.JPEG)
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_destination_created_during_commit(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "clip.jpg"

            def other_writer(_partial, output):
                output.write_bytes(b"other")
                raise FileExistsError

            with patch.object(os, "link", other_writer), self.assertRaisesRegex(ProbeError, "exists"):
                sd.save_verified(fx.JPEG, target)
            self.assertEqual(list(Path(directory).iterdir()), [target])
            self.assertEqual(target.read_bytes(), b"other")


class EventTests(unittest.TestCase):
    def test_event_repeated_once_and_ambiguous(self):
        baseline = [fx.FIRST]
        after = [fx.FIRST, fx.SECOND]
        status, new, repeated = sd.compare_events(baseline, after, after + [fx.SECOND], fx.DAY)
        self.assertEqual((status, new, repeated), ("verified", {fx.SECOND}, {fx.SECOND}))
        other = native.Recording(fx.SECOND.start_utc - 10, 10, 0x0104)
        self.assertEqual(sd.compare_events(baseline, after, after + [other], fx.DAY)[0], "ambiguous")
        self.assertEqual(sd.compare_events(baseline, baseline, after, fx.DAY)[0], "not_repeated")
        outside = sd.Window(fx.DAY.begin, fx.SECOND.start_utc)
        self.assertEqual(sd.compare_events(baseline, after, after, outside)[0], "outside_test_interval")

    def test_event_cli_requires_three_complete_lists(self):
        def all_rows(records, poll=1):
            with redirect_stdout(io.StringIO()) as output:
                sd.read_list(FixtureStream(pages=[fx.page(len(records), *records)]), fx.DAY, poll)
            return output.getvalue()

        with tempfile.TemporaryDirectory() as directory:
            baseline, followup = Path(directory) / "before", Path(directory) / "after"
            baseline.write_text(all_rows([fx.FIRST]))
            later = all_rows([fx.FIRST, fx.SECOND])
            argv = ["compare-events", "--baseline", str(baseline), "--followup", str(followup),
                    "--trigger-begin-utc", "2000-01-15T13:59:30Z", "--trigger-end-utc", "2000-01-15T14:00:30Z"]
            followup.write_text(later)
            with redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(argv), 1)
            followup.write_text(later + later)
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.main(argv), 1)
            self.assertEqual(json.loads(output.getvalue())["reason"], "snapshot_poll_order_invalid")
            followup.write_text(later + all_rows([fx.FIRST, fx.SECOND], poll=2))
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(cli.main(argv), 0)
            self.assertEqual(json.loads(output.getvalue())["new_count"], 1)


class SessionTests(unittest.TestCase):
    def test_native_kcp_bundles_and_acknowledges_two_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            obj, path = Path(directory) / "ikcp.o", Path(directory) / "kcp.so"
            subprocess.run(["cc", "-pipe", "-O2", "-fPIC", "-c", str(PROBE_DIR / "vendor/kcp/ikcp.c"),
                            "-o", str(obj)], check=True)
            subprocess.run(["cc", "-shared", str(obj), "-o", str(path)], check=True)
            lib = relay.load_kcp(str(path))
            to_peer, to_client = [], []
            conversation = struct.pack("<I", 13)
            with relay.Kcp(lib, conversation, to_peer.append) as client, relay.Kcp(
                lib, conversation, to_client.append
            ) as peer:
                client.update()
                peer.update()
                controls = [relay.ioctrl_request(0x0100, sd.list_request(fx.DAY)),
                            relay.ioctrl_request(0x03C0, bytes(4))]
                client.send_group(controls)
                self.assertEqual(len(to_peer), 1)
                self.assertTrue(peer.accept(to_peer[0]))
                self.assertEqual(list(peer.messages()), controls)
                peer.flush()
                self.assertEqual(len(to_client), 1)
                self.assertTrue(client.accept(to_client[0]))
                self.assertEqual(client.pending(), 0)
                self.assertTrue(all(control["explicit_ack"] for control in client.summary()["sent_controls"]))

    def test_peer_data_and_control_ack_are_separate(self):
        stats = TransportStats()
        data = relay.ioctrl_request(0x03C0, bytes(4))
        stats.sent(fx.kcp_segment(81, 0, 0, data))
        stats.sent(fx.kcp_segment(81, 0, 0, data))
        push = fx.kcp_segment(81, 0, 0, b"peer")
        stats.received(push)
        stats.received(push)
        row = stats.summary(1)
        self.assertEqual((row["accepted_peer_datagrams"], row["unique_peer_data_segments"],
                          row["duplicate_peer_data_segments"]), (2, 1, 1))
        self.assertFalse(row["sent_controls"][0]["explicit_ack"])
        self.assertFalse(row["sent_controls"][0]["cumulative_ack"])
        stats.received(fx.kcp_segment(82, 0, 1))
        control = stats.summary(0)["sent_controls"][0]
        self.assertTrue(control["explicit_ack"])
        self.assertTrue(control["cumulative_ack"])
        self.assertEqual(control["transmissions"], 2)

    def test_close_response_and_association_are_separate(self):
        registration = relay.RelayRegistration(bytes(36), bytes(68) + b"x" * 12)
        udp = SimpleNamespace(send=lambda _: None)
        for length, match, expected in ((52, False, None), (68, False, False), (68, True, True)):
            reply = bytearray(length)
            struct.pack_into("<I", reply, 16, 1)
            if match:
                reply[56:68] = b"x" * 12

            def receive(_stream, _deadline):
                return (relay.LOGOUT_REPLY, reply), None

            with redirect_stdout(io.StringIO()) as output:
                relay.close_relay(udp, registration, receive)
            row = json.loads(output.getvalue())
            self.assertTrue(row["reply_received"])
            self.assertEqual(row["reply_status_raw"], 1)
            self.assertIs(row["session_fields_match"], expected)

    def test_a_single_session_records_gap_from_socket_close(self):
        starts = []

        @contextmanager
        def fake_session(*_):
            starts.append(True)
            yield FixtureStream(pages=[fx.page(1, fx.FIRST)])

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            with redirect_stdout(io.StringIO()) as output:
                cli.read_once(state, "fixture", fake_session, fx.DAY)
                cli.read_once(state, "fixture", fake_session, fx.DAY, min_gap=1)
            rows = [json.loads(line) for line in output.getvalue().splitlines()]
            attempts = [row for row in rows if row["stage"] == "relay_attempt"]
            self.assertEqual(len(starts), 2)
            self.assertIsNone(attempts[0]["elapsed_since_previous_local_end_s"])
            self.assertGreaterEqual(attempts[1]["elapsed_since_previous_local_end_s"], 1)


if __name__ == "__main__":
    unittest.main()
