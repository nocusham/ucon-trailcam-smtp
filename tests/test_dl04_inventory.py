"""Step 5 operator checks with no real account, device, card or phone."""
import json
import os
import struct
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from ipaddress import IPv4Address
from pathlib import Path
from unittest.mock import patch

import httpx

from tools import dl04_inventory as tool
from tools import dl04_session as probe
from ucon_trailcam_smtp.camera import Recording
from ucon_trailcam_smtp.camera import dl04_relay as relay, dl04_sd as sd
from ucon_trailcam_smtp.camera.ucon import UconAccount

from .test_dl04_relay import ADDRESS, CONV, PASSWORD, UID, Clock
from .test_dl04_sd import PIR, WAKE, ListRelay, T, page, split_list
from .test_dl04_session_probe import PRIVATE


class CompareTests(unittest.TestCase):
    def test_card_differences_count_overlapping_raw_fields_without_values(self):
        card = frozenset({(T, 12, 4, 0), (T + 1, 23, 3, 0)})
        reader = frozenset({(T, 13, 132, 1), (T + 1, 23, 3, 2)})
        self.assertEqual(tool.card_differences(card, reader), {
            'unique_seconds': 2, 'ambiguous_seconds': 0, 'unpaired_card': 0, 'unpaired_reader': 0,
            'length_changed': 1, 'event_changed': 1, 'status_changed': 2,
        })

    def test_card_differences_never_pair_nearby_or_ambiguous_seconds(self):
        shared = (T, 65535, 4, 1)
        card = frozenset({shared, (T, 12, 4, 0), (T + 1, 23, 3, 0)})
        reader = frozenset({shared, (T, 12, 4, 1), (T + 2, 23, 3, 0)})
        self.assertEqual(tool.card_differences(card, reader), {
            'unique_seconds': 0, 'ambiguous_seconds': 1, 'unpaired_card': 2, 'unpaired_reader': 2,
            'length_changed': 0, 'event_changed': 0, 'status_changed': 0,
        })

    def test_compare_raw_flags_status_duration_and_same_second(self):
        a = Recording(T, 65535, 4, 4, 1)
        for b in (Recording(T, 65535, 4, 132, 1), Recording(T, 65535, 4, 4, 0),
                  Recording(T, 1, 4, 4, 1), Recording(T + 1, 65535, 4, 4, 1)):
            different = tool.compare(tool.Snapshot((a,), (a,)), tool.Snapshot((b,), (b,)))
            self.assertFalse(different['equal'])
            self.assertEqual((different['native_only'], different['reference_only']), (1, 1))
            same = tool.compare(tool.Snapshot((a, b), (a, b)), tool.Snapshot((b, a), (b, a)))
            self.assertTrue(same['equal'])
            self.assertTrue(same['order_changed'])

    def test_ambiguity_and_missing_are_preserved(self):
        one = Recording(T, 65535, 4, 4, 1)
        wake = Recording(T + 5, 65535, 3, 3, 1)
        snap = tool.Snapshot((one, wake), (one, wake))
        results = snap.counts(tool.Window(T, T + 10, (T, T, T + 5)))
        self.assertEqual(results['cloud_candidates'], {'ambiguous': 2, 'missing': 1})
        self.assertEqual(results['at_begin'], 1)
        self.assertEqual(results['network_stills'], 1)

    def test_guard_differences_are_not_hidden_by_half_open_filtering(self):
        boundary = Recording(T + 1, 65535, 4, 4, 1)
        a = tool.Snapshot((boundary,), ())
        result = tool.compare(a, tool.Snapshot((), ()))
        self.assertTrue(result['empty_window'])
        self.assertFalse(result['equal'])
        self.assertEqual(result['guard_differences'], 1)
        self.assertEqual(a.counts(tool.Window(T, T + 1))['at_end'], 1)


class InventoryFixture:
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.file = self.home / 'secret'
        self.file.write_text(''.join(f'{k}={v}\n' for k, v in PRIVATE.items()))
        self.file.chmod(0o600)
        self.run_dir = self.home / 'test'
        self.run_dir.mkdir(mode=0o700)
        self.history = {'format': 1, 'mode': 'live', 'status': 'app_pending', 'clock_stable': True,
                        'windows': [{'label': 'baseline', 'start': T, 'end': T + 1},
                                    {'label': 'relay_2', 'start': T + 2, 'end': T + 9}],
                        'photos': [{'alias': 1, 'stamp': T, 'conflict': False}]}
        self.options = ['--secrets-file', str(self.file), '--field-run', str(self.run_dir)]
        self.capture = self.enterContext(patch('tools.dl04_record._ACTIVE'))
        self.clock = Clock()
        self.requests = []
        self.sleeps = []
        self.directories = 0
        self.first = ListRelay(self.clock)
        self.second = ListRelay(self.clock)
        self.enterContext(patch.object(IPv4Address, 'is_global', True))
        self.udp = self.enterContext(patch.object(relay, 'socket', side_effect=[self.first, self.second]))
        self.enterContext(patch.object(relay, 'monotonic', self.clock))
        self.enterContext(patch.object(probe, 'monotonic', self.clock))
        self.enterContext(patch.object(relay.secrets, 'token_bytes', side_effect=[CONV, b'new!']))
        self.enterContext(patch.object(probe, 'UconAccount', self.provider))
        self.enterContext(patch.object(probe, 'discover_relays', self.directory))
        self.enterContext(patch.object(tool.asyncio, 'sleep', self.sleep))
        self.enterContext(patch.object(tool, 'time', return_value=T + 86400 * 400))

    async def directory(self, uid, report, *, reference, meter=None):
        self.assertEqual(uid, UID)
        self.directories += 1
        return (ADDRESS,)

    async def sleep(self, seconds):
        self.assertEqual(self.first.closed, 1)
        self.assertFalse(self.second.contacts)
        self.sleeps.append(seconds)
        self.clock.now += seconds

    def provider(self, values, reader_factory):
        return UconAccount(values, reader_factory=reader_factory, clock=self.clock,
                           transport_factory=lambda: httpx.MockTransport(self.respond))

    def respond(self, request):
        self.requests.append(request.url.path)
        if request.url.path.endswith('login'):
            data = {'Token': 'hidden-token'}
        else:
            assert request.url.path.endswith('device_list')
            data = {'infos': [{'device_uid': UID, 'device_pwd': PASSWORD}]}
        return httpx.Response(200, json={'code': 0, 'data': data})

    def card(self, *rows):
        root = self.home / 'card'
        root.mkdir(exist_ok=True)
        index = struct.pack('<III', 0, len(rows), len(rows))
        for stamp, length, event, status in rows:
            index += struct.pack('<IHHHBB', stamp, 0, length, 60, event, status)
        for suffix in ('db', 'dup'):
            (root / f'ubia_record.{suffix}').write_bytes(index.ljust(512 * 1024, b'\0'))
        return root

    def invoke(self, extra, *, answer='START', expected=2):
        history = self.run_dir / 'timeline.private.json'
        history.write_text(json.dumps(self.history))
        original = history.read_bytes()
        out, err = StringIO(), StringIO()
        with patch('builtins.input', return_value=answer), redirect_stdout(out), redirect_stderr(err):
            code = tool.main(self.options + extra)
        self.assertEqual(code, expected, out.getvalue())
        self.assertEqual(history.read_bytes(), original)
        self.assertEqual(err.getvalue(), '')
        for value in (*PRIVATE.values(), PASSWORD, str(self.home), str(T), 'hidden-token'):
            self.assertNotIn(value, out.getvalue())
        return [json.loads(line) for line in out.getvalue().splitlines() if line.startswith('{')]


class InventoryToolTests(InventoryFixture, unittest.TestCase):
    def test_wide_card_window_exercises_pagination_and_both_real_edges(self):
        rows = [(T - n, 65535, 4, 1) for n in range(256, -1, -1)] + [(T + 11, 65535, 3, 1)]
        root = self.card(*rows)
        options = ['--page-check', '--sd-copy', str(root)]
        result, = self.invoke(options, expected=0)
        self.assertEqual(result['card_stills'], 256)
        self.assertEqual(result['span_seconds'], 266)
        self.assertFalse(self.requests)
        self.first.pages = [page(258, *rows[:255]), page(258, *rows[255:])]
        first, = self.invoke(options + ['--live'])
        counts = first['inventory']
        self.assertTrue(counts['card_stills_equal'])
        self.assertTrue(counts['multiple_pages_required'])
        self.assertEqual(counts['selected'], 256)
        self.assertEqual((counts['before_begin'], counts['at_begin'], counts['at_end']), (1, 1, 1))
        self.assertIn(sd.list_request(T - 255, T + 11), self.first.controls)

    def test_deferred_total_with_stills_other_records_and_an_excluded_edge(self):
        # Invented seconds and lengths. Keep the two edge stills and vary the other types.
        rows = [(T - 263 + n, 20 + n if 130 <= n < 138 else 65535, 4, 1) for n in range(264)]
        rows.append((T + 10, 65535, 3, 1))
        options = ['--page-check', '--sd-copy', str(self.card(*rows))]
        before, = self.invoke(options, expected=0)
        self.assertEqual((before['card_stills'], before['card_records'], before['card_padded']),
                         (256, 264, 265))
        self.first.pages = split_list(rows)
        result, = self.invoke(options + ['--live'])
        stats = result['attempt']['session']['listing']
        self.assertEqual((stats['total'], stats['unique'], stats['pages']), (265, 265, 3))
        self.assertEqual((stats['deferred_pages'], stats['final_rows']), (2, 13))
        self.assertTrue(stats['zero_based_order'])
        report = result['inventory']
        self.assertEqual((report['at_begin'], report['at_end'], report['selected']), (1, 1, 264))
        self.assertTrue(report['card_stills_equal'])
        self.assertTrue(report['card_records_equal'])
        self.assertTrue(report['card_padded_equal'])
        self.assertEqual((report['card_only'], report['reader_only']), (0, 0))
        self.assertNotIn('card_differences', report)

    def test_default_preflight_has_no_network(self):
        report, = self.invoke(['--native-only'], expected=0)
        self.assertFalse(report['network'])
        self.assertEqual(report['span_seconds'], 10)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_card_preflight_reads_only_the_index_pair_and_filters_the_same_window(self):
        root = self.card((T - 1, 65535, 3, 1), PIR, WAKE, (T + 3, 45, 4, 1), (T + 10, 65535, 3, 1))
        (root / 'photo.jpg').touch()
        (root / 'log.txt').touch()
        options = ['--native-only', '--sd-copy', str(root)]
        with patch('os.open', wraps=os.open) as opened:
            result, = self.invoke(options, expected=0)
        files = {str(c.args[0]) for c in opened.call_args_list}
        self.assertFalse(files & {'photo.jpg', 'log.txt'})
        self.assertEqual(result['card_stills'], 2)
        self.assertFalse(self.requests)
        result, = self.invoke(options + ['--live'])
        self.assertTrue(result['inventory']['card_stills_equal'])

    def test_unreliable_index_copies_prevent_login(self):
        root = self.card(PIR, PIR)
        options = ['--live', '--native-only', '--sd-copy', str(root)]
        self.invoke(options, expected=1)
        self.card(PIR)
        (root / 'ubia_record.dup').write_bytes(b'different')
        self.invoke(options, expected=1)
        self.card(PIR)
        (root / 'ubia_record.db-wal').touch()
        self.invoke(options, expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_page_check_requires_enough_history_and_an_excluded_boundary(self):
        options = ['--native-only', '--page-check', '--sd-copy', str(self.card(PIR, WAKE))]
        self.invoke(options, expected=1)
        self.card(*[(T - n, 65535, 4, 1) for n in range(255, -1, -1)])
        self.invoke(options, expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_page_check_rejects_missing_excluded_boundary_even_with_complete_count(self):
        rows = [(T - n, 65535, 4, 1) for n in range(255, -1, -1)]
        root = self.card(*rows, (T + 10, 65535, 3, 1))
        self.first.pages = [page(256, *rows[:128]), page(256, *rows[128:])]
        first, = self.invoke(['--live', '--native-only', '--page-check', '--sd-copy', str(root)], expected=1)
        self.assertEqual(first['inventory']['selected'], 256)
        self.assertFalse(first['inventory']['card_stills_equal'])

    def test_two_field_aliases_in_one_second_remain_ambiguous(self):
        self.history['photos'].append({'alias': 2, 'stamp': T, 'conflict': False})
        result, = self.invoke(['--live', '--native-only'])
        self.assertEqual(result['inventory']['cloud_candidates'], {'ambiguous': 2})

    def test_reference_mismatch_stops_before_wake(self):
        with patch.object(probe, 'discover_relays', return_value=('192.0.2.98',)):
            result, = self.invoke(['--live', '--native-only'], expected=1)
        self.assertEqual(result['attempt']['error_reason'], 'identity_mismatch')
        self.udp.assert_not_called()

    def test_live_requires_explicit_consent(self):
        self.invoke(['--live', '--native-only'], answer='', expected=1)
        self.assertFalse(self.requests)
        self.udp.assert_not_called()

    def test_native_uses_one_historical_window_without_changing_card_or_cloud(self):
        report, = self.invoke(['--live', '--native-only'])
        self.assertEqual(report['inventory']['cloud_candidates'], {'matched': 1})
        self.assertEqual(report['inventory']['selected'], 2)
        self.assertEqual(self.directories, 1)
        self.assertEqual(self.udp.call_count, 1)
        self.assertEqual(self.first.closed, 1)
        self.assertFalse(self.sleeps)

    def test_clock_jump_interruption_and_future_window_fail_before_login(self):
        for key, value in (('clock_stable', False), ('mode', 'rehearsal'), ('status', 'interrupted')):
            with patch.dict(self.history, {key: value}):
                self.invoke(['--live', '--native-only'], expected=1)
        with patch.object(tool, 'time', return_value=T + 15):
            self.invoke(['--live', '--native-only'], expected=1)
        self.assertFalse(self.requests)

    def test_day_uses_camera_zone_including_both_dst_transitions(self):
        for day, hours in [('2026-03-29', 23), ('2026-10-25', 25)]:
            self.options = ['--secrets-file', str(self.file), '--day', day, '--zone', 'Europe/Berlin']
            result, = self.invoke(['--native-only'], expected=0)
            self.assertEqual(result['span_seconds'], hours * 3600)

    def test_incomplete_listing_stops_before_another_session(self):
        self.first.pages = [page(3, PIR, WAKE)]
        result, = self.invoke(['--live', '--native-only'], expected=1)
        self.assertEqual(result['attempt']['error_reason'], 'incomplete')
        self.assertNotIn('inventory', result)
        self.assertEqual(self.first.closed, 1)
