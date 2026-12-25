"""Offline integration tests for video-derived MIME delivery, footers, sizing, and CLI."""
from __future__ import annotations

import hashlib
import json
import random
import shutil
import sqlite3
import tempfile
import unittest
from contextlib import closing, redirect_stderr
from dataclasses import replace
from email import policy
from email.parser import BytesParser
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from tests.test_video_jpeg import _base_frame, _encode_mp4, _has_encoder, _with_blob
from ucon_trailcam_smtp import automatic_receipts, route_state, video_delivery
from ucon_trailcam_smtp.camera_smtp import load_profiles, route_batch
from ucon_trailcam_smtp.camera_telemetry import CameraObservation, init_telemetry, record_history
from ucon_trailcam_smtp.cloud_image import validate_original
from ucon_trailcam_smtp.download_retry import init_retry
from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.image_footer import encode_scene_jpeg
from ucon_trailcam_smtp.mail_message import build_message, load_original
from ucon_trailcam_smtp.queue_download import digest_file, record_download
from ucon_trailcam_smtp.safe_diagnostics import FooterRenderError
from ucon_trailcam_smtp.smtp_size import effective_limit, message_bytes
from ucon_trailcam_smtp.smtp_transport import SMTPSizeLimit, SafeSMTPFailure
from ucon_trailcam_smtp.video_jpeg import VideoJpegConfig, compose_panels

CONFIG_TOML = """timezone = "UTC"

[[cameras]]
name = "Cam_Video_1"
uid = "ubox-cam-1"
[cameras.download]
reader = "native"
camera_timezone = "Europe/Berlin"
[cameras.image_footer]
enabled = false
[[cameras.smtp_routes]]
name = "primary"
host = "smtp.example.invalid"
from = "sender@example.invalid"
to = "recipient@example.invalid"
mode = "single"
limit = 3
"""


def _textured_panel(size: tuple[int, int], seed: int) -> Image.Image:
    rng = random.Random(seed)
    width, height = size
    # Coarse random blocks compress poorly enough to exercise quality stepdown reliably.
    small = Image.new('RGB', (max(1, width // 4), max(1, height // 4)))
    small.putdata([(rng.randrange(256), rng.randrange(256), rng.randrange(256))
                   for _ in range(small.width * small.height)])
    img = small.resize(size, Image.Resampling.NEAREST)
    draw = ImageDraw.Draw(img)
    draw.rectangle((0, 0, 23, 15), fill=(255, 0, 0))
    draw.rectangle((width - 24, height - 16, width - 1, height - 1), fill=(0, 0, 255))
    return img


class VideoDeliveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which('ffmpeg'):
            raise unittest.SkipTest('ffmpeg is required for video delivery tests')
        cls.codec = 'libx265' if _has_encoder('libx265') else ('libx264' if _has_encoder('libx264') else 'mpeg4')
        cls.tmp = tempfile.TemporaryDirectory()
        cls.shared = Path(cls.tmp.name)
        base = _base_frame((320, 180))
        frames = [base.copy() for _ in range(60)]
        for i in range(12, 16):
            frames[i] = _with_blob(base, (40, 50, 110, 120), (240, 210, 100))
        for i in range(44, 48):
            frames[i] = _with_blob(base, (200, 50, 270, 120), (130, 230, 240))
        cls.clip = cls.shared / 'sample_clip.mp4'
        _encode_mp4(cls.clip, frames, fps=10, codec=cls.codec)
        cls.clip_bytes = cls.clip.stat().st_size
        cls.clip_sha = hashlib.sha256(cls.clip.read_bytes()).hexdigest()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def setUp(self) -> None:
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.queue = self.root / 'queue.sqlite3'
        self.media = self.root / 'media'
        self.config = self.root / 'config.toml'
        self.config.write_text(CONFIG_TOML, encoding='utf-8')
        self.profile = load_profiles(self.config)[0]
        self.route = self.profile.routes[0]
        self.db = self.enterContext(closing(open_queue(self.queue)))
        init_telemetry(self.db)
        init_retry(self.db)
        self.sent = Mock()
        self.log: list[str] = []

    def _seed_video(
        self,
        ident: str,
        stamp: int,
        *,
        panel_count: int = 2,
        panel_size: tuple[int, int] = (640, 360),
        textured: bool = False,
        battery: int | None = 87,
        clip_path: Path | None = None,
        route=None,
        separator_px: int = 4,
        extra_vd: dict | None = None,
    ) -> Path:
        route = self.route if route is None else route
        if textured:
            panels = [_textured_panel(panel_size, stamp + i) for i in range(panel_count)]
        else:
            panels = [_base_frame(panel_size) for _ in range(panel_count)]
        scene = compose_panels(panels, separator_px=separator_px)
        try:
            data, _, w, h, _ = encode_scene_jpeg(scene, None, quality=95, filename=f'{ident}.jpg')
        finally:
            scene.close()
        jpg_path = self.root / f'{ident}.jpg'
        jpg_path.write_bytes(data)

        src = self.clip if clip_path is None else clip_path
        src_bytes = src.stat().st_size
        src_sha = hashlib.sha256(src.read_bytes()).hexdigest()
        vd = {
            'source_name': 'sample.mp4',
            'clip_bytes': src_bytes,
            'clip_sha256': src_sha,
            'clip_path': str(src),
            'decoded_frames': 60,
            'duration_s': 5.9,
            'variable_frame_rate': False,
            'disturbance_frames': 0,
            'max_score': 0.042,
            'selected_indices': [12 + i * 20 for i in range(panel_count)],
            'selected_pts': [1.2 + i * 2.0 for i in range(panel_count)],
            'classification': 'motion' if panel_count > 1 else 'no motion',
            'fallback_reason': None if panel_count > 1 else 'no_motion',
            'panel_count': panel_count,
            'panel_width': panel_size[0],
            'panel_height': panel_size[1],
            'output_width': w,
            'output_height': h,
            'separator_px': separator_px,
            'initial_quality': 85,
            'min_quality': 35,
            'quality_step': 8,
            'target_mime_bytes': 7 * 1024 * 1024,
        }
        if extra_vd:
            vd.update(extra_vd)
        event = {
            'uid': route.uid,
            'itemid': ident,
            'et_utc': stamp,
            'type': 4,
            'battery': battery,
            'source_kind': 'video_derived',
            'video_derived': vd,
        }
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            route_state.create_event(
                self.db, route.uid, ident, stamp,
                json.dumps(event, ensure_ascii=False),
                [(route.route_name, route.recipient)],
            )
        details = digest_file(jpg_path, validate_original)
        record_download(self.queue, route.uid, ident, stamp, stamp, jpg_path, details)
        return jpg_path

    def _run_route(self, route=None, *, send: bool = True, observations=None) -> int:
        active_route = self.route if route is None else route
        profile = replace(self.profile, routes=(active_route,))
        return route_batch(
            self.db, [profile], 1, 10000,
            send_enabled=send, load_image=load_original,
            build_message=build_message, send_message=self.sent,
            environ={}, emit=self.log.append, observations=observations,
        )

    def _receipt(self, ident: str) -> dict:
        raw, = self.db.execute(
            'SELECT route_json FROM delivery_routes WHERE itemid=?', (ident,),
        ).fetchone()
        return json.loads(raw)

    def test_footer_off_and_on_matrix_1_2_3_panels(self):
        record_history(
            self.db, [self.route.uid],
            [{'device_uid': self.route.uid, 'dynamic_info': {'signal': 0}}],
            900,
        )
        for panels in (1, 2, 3):
            for footer_on in (False, True):
                with self.subTest(panels=panels, footer_on=footer_on):
                    ident = f'clip_{panels}_{int(footer_on)}'
                    stamp = 100 + panels * 100 + int(footer_on) * 10
                    battery = 0 if footer_on else None
                    route = replace(
                        self.route,
                        image_footer=replace(
                            self.route.image_footer, enabled=footer_on,
                            timezone='Europe/Berlin' if footer_on else None,
                        ),
                    )
                    self._seed_video(ident, stamp, panel_count=panels, battery=battery, route=route)
                    self.sent.reset_mock()
                    rc = self._run_route(route)
                    self.assertEqual(rc, 0)
                    self.assertEqual(self.sent.call_count, 1)
                    wire = self.sent.call_args.args[0].as_bytes(policy=policy.SMTP)
                    msg = BytesParser(policy=policy.default).parsebytes(wire)
                    self.assertEqual(msg['X-Ucon-Source-Kind'], 'video-derived')
                    att, = msg.iter_attachments()
                    self.assertEqual(att.get_content_type(), 'image/jpeg')
                    data = att.get_payload(decode=True)
                    _, w, h = validate_original(data)
                    expected_scene_h = panels * 360 + (panels - 1) * 4
                    self.assertEqual(w, 640)
                    body = msg.get_body().get_content()
                    self.assertIn('video-derived, kein SD-Originalfoto', body)
                    self.assertIn('Clip-ID: ' + ident, body)
                    self.assertIn('MD5 des Anhangs: ' + hashlib.md5(data, usedforsecurity=False).hexdigest(), body)
                    receipt = self._receipt(ident)
                    self.assertEqual(receipt['source_kind'], 'video_derived')
                    vr, = receipt['video_derived']
                    self.assertEqual(vr['panel_count'], panels)
                    self.assertEqual(vr['sha256'], hashlib.sha256(data).hexdigest())
                    if footer_on:
                        self.assertGreater(h, expected_scene_h)
                        self.assertIn('BAT 0% | SIG 0 |', body)
                        self.assertIn('Stand 01.01.1970, 00:15:00 UTC', body)
                        fr, = receipt['image_footer']['attachments']
                        self.assertEqual((fr['signal'], fr['signal_observed_utc']), (0, 900))
                        self.assertEqual(fr['sha256'], hashlib.sha256(data).hexdigest())
                        with Image.open(BytesIO(data)) as decoded:
                            # First and last panel top corners stay intact and footer sits below.
                            self.assertGreater(decoded.getpixel((4, 4))[0], 150)
                            self.assertEqual(decoded.crop((0, expected_scene_h, 640, h)).convert('L').getextrema(), (0, 255))
                    else:
                        self.assertEqual(h, expected_scene_h)
                        self.assertNotIn('Fußzeile:', body)
                        self.assertEqual(receipt['attachments'][0]['sha256'], hashlib.sha256(data).hexdigest())

    def test_footer_render_failure_fails_closed(self):
        self._seed_video('fail_footer', 100, battery=50)
        route = replace(self.route, image_footer=replace(self.route.image_footer, enabled=True))
        with patch('ucon_trailcam_smtp.video_jpeg.footer_line', side_effect=FooterRenderError):
            rc = self._run_route(route)
        self.assertEqual(rc, 1)
        self.sent.assert_not_called()
        state, = self.db.execute('SELECT state FROM event_routes WHERE itemid=?', ('fail_footer',)).fetchone()
        self.assertEqual(state, 'open')
        due, = self.db.execute('SELECT prepare_due_utc FROM event_routes WHERE itemid=?', ('fail_footer',)).fetchone()
        self.assertGreater(due, 0)
        self.assertTrue(self.clip.exists())
        self.assertIn('category=footer_render', '\n'.join(self.log))

    def test_mime_budget_quality_stepdown_with_and_without_footer(self):
        from ucon_trailcam_smtp.image_footer import footer_line
        for footer_on in (False, True):
            with self.subTest(footer_on=footer_on):
                ident = f'stepdown_{int(footer_on)}'
                stamp = 100 + int(footer_on) * 50
                jpg_path = self._seed_video(ident, stamp, panel_count=1,
                                            panel_size=(640, 360), textured=True)
                line = (footer_line(self.route.name, {'et_utc': stamp, 'battery': 87}, 'UTC', None)
                        if footer_on else None)
                with Image.open(jpg_path) as base_img:
                    rgb = base_img.convert('RGB')
                    try:
                        q85 = encode_scene_jpeg(rgb, line, quality=85)[0]
                        q35 = encode_scene_jpeg(rgb, line, quality=35)[0]
                    finally:
                        rgb.close()
                tight_limit = int(len(q35) * 4 / 3) + 4096
                self.assertLess(tight_limit, int(len(q85) * 4 / 3))
                route = replace(
                    self.route,
                    max_message_bytes=tight_limit,
                    image_footer=replace(self.route.image_footer, enabled=footer_on,
                                         timezone='UTC' if footer_on else None),
                )
                self.sent.reset_mock()
                self.assertEqual(self._run_route(route), 0)
                sent_msg = self.sent.call_args.args[0]
                self.assertLessEqual(message_bytes(sent_msg), tight_limit)
                self.assertLess(message_bytes(sent_msg), 7 * 1024 * 1024)
                vr, = self._receipt(ident)['video_derived']
                self.assertLess(vr['quality'], 85)
                att, = sent_msg.iter_attachments()
                self.assertEqual(vr['sha256'], hashlib.sha256(att.get_payload(decode=True)).hexdigest())
                self.assertIn(f'JPEG-Qualität: {vr["quality"]}', sent_msg.get_body().get_content())

    def test_server_advertised_size_limit_triggers_resize(self):
        self._seed_video('resize_me', 100, panel_count=1, panel_size=(640, 360), textured=True)
        q85 = encode_scene_jpeg(_textured_panel((640, 360), 100), None, quality=85)[0]
        q35 = encode_scene_jpeg(_textured_panel((640, 360), 100), None, quality=35)[0]
        advertised = int(len(q35) * 4 / 3) + 4096
        self.assertLess(advertised, int(len(q85) * 4 / 3))
        self.sent.side_effect = [SMTPSizeLimit(advertised), None]
        self.assertEqual(self._run_route(), 0)
        self.assertEqual(self.sent.call_count, 2)
        self.assertLessEqual(message_bytes(self.sent.call_args_list[1].args[0]), advertised)
        self.assertEqual(effective_limit(self.db, self.route.uid, self.route.route(), 10_000_000), advertised)
        vr, = self._receipt('resize_me')['video_derived']
        self.assertLess(vr['quality'], 85)

    def test_unreachable_size_budget_holds_clip_and_delivers_next(self):
        self._seed_video('too_big', 100, panel_count=2, panel_size=(640, 360), textured=True)
        self._seed_video('small_ok', 200, panel_count=1, panel_size=(160, 90), textured=False)
        route = replace(self.route, max_message_bytes=10_000)
        self.assertEqual(self._run_route(route), 0)
        states = dict(self.db.execute('SELECT itemid, state FROM events'))
        self.assertEqual(states, {'too_big': 'smtp_oversize', 'small_ok': 'sent'})
        self.assertEqual(self.sent.call_count, 1)
        self.assertIn('Clip retained.', '\n'.join(self.log))
        self.assertTrue(self.clip.exists())

    def test_grouped_route_sends_one_jpeg_per_video_clip(self):
        route = replace(self.route, mode='grouped')
        self._seed_video('v1', 100, panel_count=1, route=route)
        self._seed_video('v2', 200, panel_count=1, route=route)
        self.assertEqual(self._run_route(route), 0)
        self.assertEqual(self.sent.call_count, 2)
        for call in self.sent.call_args_list:
            msg = call.args[0]
            self.assertEqual(len(list(msg.iter_attachments())), 1)
            self.assertEqual(msg['X-Ucon-Source-Kind'], 'video-derived')

    def test_transient_failure_and_uncertain_resolution(self):
        self._seed_video('v_retry', 100, panel_count=1)
        self.sent.side_effect = SafeSMTPFailure('connect failed', stage='connect', kind='connect_error')
        with patch('ucon_trailcam_smtp.queue_smtp.time.time', return_value=1000):
            self.assertEqual(self._run_route(), 1)
        state, = self.db.execute('SELECT state FROM event_routes WHERE itemid=?', ('v_retry',)).fetchone()
        self.assertEqual(state, 'open')
        # Now retry succeeds when due, then simulate ambiguous submission on second clip.
        self.sent.side_effect = None
        self._seed_video('v_uncertain', 200, panel_count=1)
        with patch('ucon_trailcam_smtp.queue_smtp.retry_due', return_value=True):
            self.sent.side_effect = [None, TimeoutError('socket hang')]
            self.assertEqual(self._run_route(), 1)
        self.assertEqual(dict(self.db.execute('SELECT itemid, state FROM event_routes')),
                         {'v_retry': 'accepted', 'v_uncertain': 'uncertain'})
        # Restart blocks resend while uncertain.
        self.assertEqual(self._run_route(), 1)
        self.assertEqual(self.sent.call_count, 3)
        group, = automatic_receipts.list_uncertain(self.db, self.route.uid)
        self.assertEqual(automatic_receipts.resolve_uncertain(
            self.db, group, 'accepted', group.started_utc, 'operator-inbox-check'), 1)
        self.assertEqual(self._run_route(), 0)
        self.assertEqual(self.sent.call_count, 3)

    def test_cli_standalone_and_queue_deduplication(self):
        out_jpg = self.root / 'preview.jpg'
        lines: list[str] = []
        rc = video_delivery.main([
            '--clip', str(self.clip), '--output', str(out_jpg),
            '--max-panels', '2', '--separator-px', '4',
            '--footer', '--camera', 'Cam_Video_1', '--capture-utc', '1700000000',
            '--battery', '0', '--signal', '3', '--tz', 'Europe/Berlin', '--json',
        ], emit=lines.append)
        self.assertEqual(rc, 0)
        self.assertTrue(out_jpg.exists())
        self.assertEqual(out_jpg.stat().st_mode & 0o777, 0o600)
        payload = json.loads('\n'.join(lines))
        self.assertEqual(payload['classification'], 'motion')
        self.assertEqual(payload['attachment_filename'], '20231114_231320_Cam_Video_1_video.jpg')
        self.assertTrue(payload['footer_enabled'])
        self.assertIn('BAT 0% | SIG 3 |', payload['footer_text'])
        self.assertLess(payload['mime_bytes'], 7 * 1024 * 1024)

        # Refuse overwriting existing output.
        with redirect_stderr(StringIO()):
            self.assertRaises(SystemExit, video_delivery.main, [
                '--clip', str(self.clip), '--output', str(out_jpg),
            ])

        # Queue ingest + send + idempotent restart deduplication.
        qdb = self.root / 'cli_queue.sqlite3'
        media = self.root / 'cli_media'
        qlog: list[str] = []
        with patch('ucon_trailcam_smtp.video_delivery.send_message', self.sent):
            rc1 = video_delivery.main([
                '--clip', str(self.clip),
                '--config', str(self.config),
                '--queue-db', str(qdb),
                '--output-dir', str(media),
                '--camera', 'Cam_Video_1',
                '--capture-utc', '1700000100',
                '--battery', '75', '--signal', '2', '--signal-observed-utc', '1700000090',
                '--send',
            ], emit=qlog.append)
            self.assertEqual(rc1, 0)
            self.assertEqual(self.sent.call_count, 1)
            self.assertIn('ingest=added', '\n'.join(qlog))
            sent_msg = self.sent.call_args.args[0]
            att, = sent_msg.iter_attachments()
            self.assertEqual(att.get_filename(), '20231114_231500_Cam_Video_1_video.jpg')
            self.assertIn('Dateiname: 20231114_231500_Cam_Video_1_video.jpg', sent_msg.get_body().get_content())

            qlog2: list[str] = []
            rc2 = video_delivery.main([
                '--clip', str(self.clip),
                '--config', str(self.config),
                '--queue-db', str(qdb),
                '--output-dir', str(media),
                '--camera', 'Cam_Video_1',
                '--capture-utc', '1700000100',
                '--send',
            ], emit=qlog2.append)
            self.assertEqual(rc2, 0)
            self.assertEqual(self.sent.call_count, 1)
            self.assertIn('ingest=known', '\n'.join(qlog2))

            # Conflicting timestamp for same explicit clip-id fails closed.
            with closing(sqlite3.connect(qdb)) as db:
                clip_id, = db.execute('SELECT itemid FROM events').fetchone()
            qlog3: list[str] = []
            rc3 = video_delivery.main([
                '--clip', str(self.clip),
                '--config', str(self.config),
                '--queue-db', str(qdb),
                '--output-dir', str(media),
                '--camera', 'Cam_Video_1',
                '--clip-id', clip_id,
                '--capture-utc', '1700000999',
                '--send',
            ], emit=qlog3.append)
            self.assertEqual(rc3, 1)
            self.assertEqual(self.sent.call_count, 1)
            self.assertIn('Clip ID already exists with conflicting timestamp or clip hash', '\n'.join(qlog3))

    def test_cli_multi_route_ingest_enables_subsequent_second_route_delivery(self):
        multi_cfg = self.root / 'multi.toml'
        multi_cfg.write_text(CONFIG_TOML + """
[[cameras.smtp_routes]]
name = "secondary"
host = "smtp.example.invalid"
from = "sender@example.invalid"
to = "second@example.invalid"
mode = "single"
limit = 1
""", encoding='utf-8')
        qdb = self.root / 'multi_queue.sqlite3'
        media = self.root / 'multi_media'
        with patch('ucon_trailcam_smtp.video_delivery.send_message', self.sent), \
                patch('ucon_trailcam_smtp.smtp_pacing.time.time_ns', return_value=10**12) as clock:
            log1: list[str] = []
            self.assertEqual(video_delivery.main([
                '--clip', str(self.clip), '--config', str(multi_cfg),
                '--queue-db', str(qdb), '--output-dir', str(media),
                '--camera', 'Cam_Video_1', '--route', 'primary',
                '--capture-utc', '1700000200', '--smtp-interval', '1', '--send',
            ], emit=log1.append), 0)
            self.assertEqual(self.sent.call_count, 1)
            self.assertIn('delivery_status=primary:accepted,secondary:open', '\n'.join(log1))

            clock.return_value += 5 * 10**9
            log2: list[str] = []
            self.assertEqual(video_delivery.main([
                '--clip', str(self.clip), '--config', str(multi_cfg),
                '--queue-db', str(qdb), '--output-dir', str(media),
                '--camera', 'Cam_Video_1', '--route', 'secondary',
                '--capture-utc', '1700000200', '--smtp-interval', '1', '--send',
            ], emit=log2.append), 0)
            self.assertEqual(self.sent.call_count, 2)
            self.assertIn('ingest=known', '\n'.join(log2))
            self.assertIn('delivery_status=primary:accepted,secondary:accepted', '\n'.join(log2))

            # Unknown camera prints safe allowlisted guidance.
            err_log: list[str] = []
            self.assertEqual(video_delivery.main([
                '--clip', str(self.clip), '--config', str(multi_cfg),
                '--queue-db', str(qdb), '--output-dir', str(media),
                '--camera', 'missing-cam', '--capture-utc', '1700000200',
            ], emit=err_log.append), 1)
            self.assertIn('Unknown or ambiguous configured camera', '\n'.join(err_log))

    def test_cli_respects_camera_video_jpeg_config_and_cli_override(self):
        cfg_path = self.root / 'video_cfg.toml'
        cfg_path.write_text(
            CONFIG_TOML.replace(
                '[[cameras.smtp_routes]]',
                '[cameras.video_jpeg]\nmax_panels = 1\nseparator_px = 2\n\n[[cameras.smtp_routes]]',
                1,
            ),
            encoding='utf-8',
        )
        profile, = load_profiles(cfg_path, offline=True)
        self.assertEqual(profile.video_jpeg.max_panels, 1)
        self.assertEqual(profile.video_jpeg.separator_px, 2)

        qdb = self.root / 'cfg_queue.sqlite3'
        media = self.root / 'cfg_media'
        # Without --max-panels on CLI, camera config max_panels=1 applies.
        log_cfg: list[str] = []
        self.assertEqual(video_delivery.main([
            '--clip', str(self.clip), '--config', str(cfg_path),
            '--queue-db', str(qdb), '--output-dir', str(media),
            '--camera', 'Cam_Video_1', '--capture-utc', '1700000300',
        ], emit=log_cfg.append), 0)
        joined_cfg = '\n'.join(log_cfg)
        self.assertIn('panels=1', joined_cfg)
        self.assertIn('size=320x180', joined_cfg)

        # Explicit --max-panels 2 overrides camera config while retaining separator_px=2 (180+2+180=362).
        log_cli: list[str] = []
        self.assertEqual(video_delivery.main([
            '--clip', str(self.clip), '--config', str(cfg_path),
            '--queue-db', str(qdb), '--output-dir', str(media),
            '--camera', 'Cam_Video_1', '--capture-utc', '1700000320',
            '--clip-id', 'video-cli-override', '--max-panels', '2',
        ], emit=log_cli.append), 0)
        joined_cli = '\n'.join(log_cli)
        self.assertIn('panels=2', joined_cli)
        self.assertIn('size=320x362', joined_cli)


if __name__ == '__main__':
    unittest.main()
