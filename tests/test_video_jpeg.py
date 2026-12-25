"""Offline tests for the ffmpeg + Pillow video-to-JPEG fallback pipeline."""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import unittest
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFilter

from ucon_trailcam_smtp.image_footer import FooterLine, encode_scene_jpeg
from ucon_trailcam_smtp.safe_diagnostics import (
    FooterRenderError,
    VideoDecodeError,
    VideoValidationError,
    error_kind,
)
from ucon_trailcam_smtp.video_jpeg import (
    VideoJpegConfig,
    compose_panels,
    laplacian_variance,
    quality_schedule,
    render_clip_scene,
    render_clip_to_jpeg,
    sanitize_source_name,
    verify_mp4_file,
)


@lru_cache(maxsize=None)
def _has_encoder(name: str) -> bool:
    if not shutil.which('ffmpeg'):
        return False
    res = subprocess.run(
        ['ffmpeg', '-hide_banner', '-encoders'],
        capture_output=True, text=True, check=False, timeout=10,
    )
    return name in res.stdout


def _fast_codec() -> str:
    for candidate in ('mpeg4', 'libx264', 'libx265'):
        if _has_encoder(candidate):
            return candidate
    raise unittest.SkipTest('No supported ffmpeg video encoder (mpeg4/libx264/libx265) available')


def _encode_mp4(path: Path, frames: list[Image.Image], *, fps: int = 10,
                codec: str = 'mpeg4', with_audio: bool = False) -> None:
    width, height = frames[0].size
    cmd = [
        'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
        '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{width}x{height}', '-r', str(fps),
        '-i', 'pipe:0',
    ]
    if with_audio:
        duration = max(0.5, len(frames) / fps)
        cmd.extend([
            '-f', 'lavfi', '-t', f'{duration:.3f}', '-i', 'anullsrc=r=16000:cl=mono',
            '-c:a', 'aac', '-shortest',
        ])
    cmd.extend(['-c:v', codec])
    if codec in ('libx265', 'libx264'):
        cmd.extend(['-preset', 'ultrafast', '-crf', '18'])
    else:
        cmd.extend(['-q:v', '2'])
    cmd.extend(['-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(path)])
    raw = b''.join(frame.convert('RGB').tobytes() for frame in frames)
    subprocess.run(cmd, input=raw, check=True, timeout=60, capture_output=True)


def _base_frame(size: tuple[int, int] = (320, 180), bg: tuple[int, int, int] = (45, 70, 45)) -> Image.Image:
    img = Image.new('RGB', size, bg)
    draw = ImageDraw.Draw(img)
    # Deterministic background texture and subtle corner markers for geometry checks.
    for x in range(16, size[0], 32):
        draw.line((x, 0, x, size[1] - 1), fill=(52, 78, 52), width=1)
    for y in range(16, size[1], 32):
        draw.line((0, y, size[0] - 1, y), fill=(48, 72, 48), width=1)
    draw.rectangle((0, 0, 15, 11), fill=(200, 30, 30))
    draw.rectangle((size[0] - 16, size[1] - 12, size[0] - 1, size[1] - 1), fill=(30, 60, 220))
    return img


def _with_blob(frame: Image.Image, box: tuple[int, int, int, int],
               color: tuple[int, int, int] = (235, 220, 180)) -> Image.Image:
    out = frame.copy()
    ImageDraw.Draw(out).ellipse(box, fill=color, outline=(255, 255, 255), width=2)
    return out


class VideoJpegTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not shutil.which('ffmpeg'):
            raise unittest.SkipTest('ffmpeg is required for video-to-JPEG tests')
        cls.codec = _fast_codec()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_config_validation_and_quality_schedule(self):
        self.assertEqual(quality_schedule(85, 35, 8), (85, 77, 69, 61, 53, 45, 37, 35))
        self.assertEqual(quality_schedule(80, 80, 8), (80,))
        for kwargs in (
            {'max_panels': 0},
            {'max_panels': 4},
            {'max_panels': True},
            {'separator_px': 1},
            {'separator_px': 5},
            {'secondary_min_ratio': 1.5},
            {'min_quality': 90, 'initial_quality': 85},
            {'fallback_start_ratio': 0.8, 'fallback_end_ratio': 0.2},
            {'opening_size': 4},
            {'nice_adjustment': 20},
            {'nice_adjustment': False},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                VideoJpegConfig(**kwargs)

    def test_motion_two_peaks_chronological_stack_and_separator(self):
        base = _base_frame((320, 180))
        frames = [base.copy() for _ in range(28)]
        # Peak 1 at t=1.5s (left side, warm color)
        for i in range(5, 8):
            frames[i] = _with_blob(base, (40, 55, 110, 125), (240, 210, 120))
        # Peak 2 at t=5.0s (right side, cyan tint)
        for i in range(19, 22):
            frames[i] = _with_blob(base, (200, 55, 275, 130), (140, 230, 240))
        clip = self.root / 'two_peaks.mp4'
        _encode_mp4(clip, frames, fps=4, codec=self.codec)

        cfg = VideoJpegConfig(max_panels=2, separator_px=4, ffmpeg_path='ffmpeg')
        result = render_clip_to_jpeg(clip, config=cfg)
        diag = result.diagnostics
        self.assertEqual(diag.classification, 'motion')
        self.assertIsNone(diag.fallback_reason)
        self.assertEqual(diag.panel_count, 2)
        self.assertEqual((result.width, result.height), (320, 180 * 2 + 4))
        self.assertLess(diag.selected_indices[0], diag.selected_indices[1])
        self.assertGreaterEqual(diag.selected_pts[1] - diag.selected_pts[0], 2.0)

        with Image.open(BytesIO(result.jpeg_bytes)) as img:
            # Verify plain black separator between panels.
            for x in range(0, 320, 20):
                self.assertLess(max(img.getpixel((x, 181))), 15)
            # Top panel has peak 1 on the left; bottom panel has peak 2 on the right.
            self.assertGreater(img.getpixel((75, 90))[0], 180)
            self.assertGreater(img.getpixel((235, 180 + 4 + 90))[2], 180)
            # Corner marker intact on both panels.
            self.assertGreater(img.getpixel((4, 4))[0], 150)
            self.assertGreater(img.getpixel((4, 184 + 4))[0], 150)

    def test_three_peaks_respects_max_panels_two_and_three(self):
        base = _base_frame((320, 180))
        frames = [base.copy() for _ in range(38)]
        for start, box in ((5, (25, 50, 85, 120)), (18, (130, 50, 190, 120)), (31, (230, 50, 290, 120))):
            for i in range(start, start + 3):
                frames[i] = _with_blob(base, box)
        clip = self.root / 'three_peaks.mp4'
        _encode_mp4(clip, frames, fps=4, codec=self.codec)

        res2 = render_clip_to_jpeg(
            clip, config=VideoJpegConfig(analysis_width=160, analysis_height=90, max_panels=2, separator_px=3),
        )
        res3 = render_clip_to_jpeg(
            clip, config=VideoJpegConfig(analysis_width=160, analysis_height=90, max_panels=3, separator_px=3),
        )
        self.assertEqual((res2.diagnostics.panel_count, res2.height), (2, 180 * 2 + 3))
        self.assertEqual((res3.diagnostics.panel_count, res3.height), (3, 180 * 3 + 6))
        self.assertEqual(list(res3.diagnostics.selected_indices), sorted(res3.diagnostics.selected_indices))

    def test_relative_secondary_peak_gate_drops_weak_twig(self):
        base = _base_frame((320, 180))
        frames = [base.copy() for _ in range(32)]
        # Strong animal-sized blob at t=1.5s.
        for i in range(5, 8):
            frames[i] = _with_blob(base, (70, 30, 210, 155), (245, 235, 200))
        # Weak tiny twig-sized blob at t=5.5s (coherent, above min_score=0.003, well below 0.25 * primary).
        for i in range(21, 24):
            frames[i] = _with_blob(base, (250, 80, 270, 100), (220, 220, 200))
        clip = self.root / 'strong_plus_twig.mp4'
        _encode_mp4(clip, frames, fps=4, codec=self.codec)

        strict = render_clip_to_jpeg(
            clip, config=VideoJpegConfig(
                analysis_width=160, analysis_height=90,
                max_panels=2, min_score=0.003, secondary_min_ratio=0.25,
            ),
        )
        self.assertEqual(strict.diagnostics.classification, 'motion')
        self.assertEqual(strict.diagnostics.panel_count, 1)
        self.assertLess(strict.diagnostics.selected_indices[0], 10)

        permissive = render_clip_to_jpeg(
            clip, config=VideoJpegConfig(
                analysis_width=160, analysis_height=90,
                max_panels=2, min_score=0.003, secondary_min_ratio=0.0,
            ),
        )
        self.assertEqual(permissive.diagnostics.panel_count, 2)

    def test_early_clip_animal_departure_has_no_ghost_blob(self):
        base = _base_frame((320, 180))
        frames = [base.copy() for _ in range(24)]
        # Subject already present at frame 0 and exits by frame 4.
        for i in range(0, 4):
            frames[i] = _with_blob(base, (100, 45, 190, 135), (240, 220, 160))
        clip = self.root / 'early_departure.mp4'
        _encode_mp4(clip, frames, fps=4, codec=self.codec)

        res = render_clip_to_jpeg(
            clip, config=VideoJpegConfig(analysis_width=160, analysis_height=90, max_panels=2, warmup_frames=0),
        )
        self.assertEqual(res.diagnostics.classification, 'motion')
        self.assertEqual(res.diagnostics.panel_count, 1)
        self.assertLess(res.diagnostics.selected_indices[0], 5)
        with Image.open(BytesIO(res.jpeg_bytes)) as img:
            self.assertGreater(img.getpixel((145, 90))[0], 180)

    def test_empty_and_wind_speckle_selects_sharpest_fallback_in_window(self):
        base = _base_frame((320, 180))
        blurred = base.filter(ImageFilter.GaussianBlur(3.0))
        sharp = base.copy()
        draw = ImageDraw.Draw(sharp)
        # Fine 1-px grid lines survive analysis blur while still being removed by 5x5 opening,
        # making frame 7 unambiguously sharpest without triggering motion across codecs.
        for x in range(60, 260, 6):
            draw.line((x, 30, x, 150), fill=(110, 145, 110), width=1)
        for y in range(30, 150, 6):
            draw.line((60, y, 260, y), fill=(110, 145, 110), width=1)
        frames = [blurred.copy() for _ in range(15)]
        frames[7] = sharp
        # Add 2x2 speckle at frame 4 that morphological opening removes.
        ImageDraw.Draw(frames[4]).rectangle((120, 80, 121, 81), fill=(255, 255, 255))
        clip = self.root / 'empty_wind.mp4'
        _encode_mp4(clip, frames, fps=3, codec=self.codec)

        res = render_clip_to_jpeg(clip)
        self.assertEqual(res.diagnostics.classification, 'no motion')
        self.assertEqual(res.diagnostics.fallback_reason, 'no_motion')
        self.assertEqual(res.diagnostics.panel_count, 1)
        self.assertGreaterEqual(res.diagnostics.selected_indices[0], 3)
        self.assertLessEqual(res.diagnostics.selected_indices[0], 12)
        self.assertEqual(res.diagnostics.selected_indices[0], 7)

    def test_global_disturbance_returns_single_fallback(self):
        base = _base_frame((320, 180), bg=(40, 50, 40))
        flash = Image.new('RGB', (320, 180), (210, 210, 210))
        frames = [base.copy() for _ in range(12)]
        for i in (5, 6):
            frames[i] = flash.copy()
        clip = self.root / 'disturbance.mp4'
        _encode_mp4(clip, frames, fps=3, codec=self.codec)

        res = render_clip_to_jpeg(clip, config=VideoJpegConfig(analysis_width=160, analysis_height=90))
        self.assertEqual(res.diagnostics.classification, 'global disturbance')
        self.assertEqual(res.diagnostics.fallback_reason, 'global_disturbance')
        self.assertGreater(res.diagnostics.disturbance_frames, 0)
        self.assertEqual(res.diagnostics.panel_count, 1)

    def test_short_clip_and_vfr_timestamps(self):
        base = _base_frame((320, 180))
        short_clip = self.root / 'short.mp4'
        _encode_mp4(short_clip, [base, base], fps=4, codec=self.codec)
        short_res = render_clip_to_jpeg(short_clip)
        self.assertEqual(short_res.diagnostics.panel_count, 1)
        self.assertIn(short_res.diagnostics.selected_indices[0], (0, 1))

        # Construct a VFR MP4 where two motion peaks are only 3 frames apart in index,
        # but separated by > 2.5 seconds in presentation timestamp.
        vfr_dir = self.root / 'vfr_imgs'
        vfr_dir.mkdir(exist_ok=True)
        vfr_frames = [base.copy() for _ in range(8)]
        vfr_frames[2] = _with_blob(base, (40, 50, 110, 120), (240, 200, 100))
        vfr_frames[6] = _with_blob(base, (200, 50, 270, 120), (120, 230, 240))
        durations = [0.2, 0.2, 2.6, 0.2, 0.2, 0.2, 0.2, 0.2]
        concat_lines = []
        for idx, (img, dur) in enumerate(zip(vfr_frames, durations, strict=True)):
            fp = vfr_dir / f'f{idx:02d}.png'
            img.save(fp)
            concat_lines.append(f"file '{fp.as_posix()}'")
            concat_lines.append(f'duration {dur}')
        concat_lines.append(f"file '{(vfr_dir / 'f07.png').as_posix()}'")
        list_file = vfr_dir / 'list.txt'
        list_file.write_text('\n'.join(concat_lines) + '\n', encoding='utf-8')
        vfr_clip = self.root / 'vfr.mp4'
        subprocess.run(
            ['ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
             '-f', 'concat', '-safe', '0', '-i', str(list_file),
             '-fps_mode', 'vfr', '-c:v', self.codec, '-pix_fmt', 'yuv420p', str(vfr_clip)],
            check=True, timeout=60, capture_output=True,
        )
        vfr_res = render_clip_to_jpeg(
            vfr_clip, config=VideoJpegConfig(warmup_frames=0, short_delta_gap=1, min_separation_s=2.0),
        )
        self.assertTrue(vfr_res.diagnostics.variable_frame_rate)
        self.assertEqual(vfr_res.diagnostics.panel_count, 2)
        self.assertGreaterEqual(
            vfr_res.diagnostics.selected_pts[1] - vfr_res.diagnostics.selected_pts[0], 2.0,
        )

    def test_sharpness_refinement_prefers_sharp_neighbor(self):
        base = _base_frame((320, 180))
        sharp_blob = _with_blob(base, (90, 40, 190, 130), (240, 230, 200))
        draw = ImageDraw.Draw(sharp_blob)
        for x in range(100, 180, 4):
            draw.line((x, 55, x, 115), fill=(30, 30, 30), width=1)
        blurred_blob = sharp_blob.filter(ImageFilter.GaussianBlur(4.0))
        frames = [base.copy() for _ in range(16)]
        frames[6] = blurred_blob
        frames[7] = sharp_blob
        frames[8] = blurred_blob
        clip = self.root / 'sharp_neighbor.mp4'
        _encode_mp4(clip, frames, fps=5, codec=self.codec)

        self.assertGreater(laplacian_variance(sharp_blob.convert('L')),
                           laplacian_variance(blurred_blob.convert('L')))
        res = render_clip_to_jpeg(clip, config=VideoJpegConfig(sharpness_window=3))
        self.assertEqual(res.diagnostics.selected_indices, (7,))

    def test_corrupt_truncated_and_missing_clips_fail_closed(self):
        bad = self.root / 'corrupt.mp4'
        bad.write_bytes(b'not an mp4 file at all')
        with self.assertRaises(VideoDecodeError):
            render_clip_to_jpeg(bad)
        self.assertEqual(bad.read_bytes(), b'not an mp4 file at all')
        self.assertEqual(error_kind(VideoDecodeError('secret')), 'video_decode')

        fake_mp4 = self.root / 'truncated.mp4'
        fake_mp4.write_bytes(b'\x00\x00\x00\x18ftypmp42\x00\x00\x00\x00mp42isom\x00\x00')
        with self.assertRaises(VideoDecodeError):
            render_clip_to_jpeg(fake_mp4)
        self.assertTrue(fake_mp4.exists())

        link = self.root / 'link.mp4'
        link.symlink_to(fake_mp4)
        with self.assertRaises(VideoDecodeError):
            verify_mp4_file(link)

    def test_scoring_error_falls_back_to_single_frame(self):
        base = _base_frame((320, 180))
        clip = self.root / 'analysis_err.mp4'
        _encode_mp4(clip, [base] * 8, fps=4, codec=self.codec)

        with patch('ucon_trailcam_smtp.video_jpeg._score_and_select', side_effect=RuntimeError('boom')):
            res = render_clip_to_jpeg(clip)
        self.assertEqual(res.diagnostics.panel_count, 1)
        self.assertEqual(res.diagnostics.fallback_reason, 'analysis_error')
        self.assertEqual(res.diagnostics.classification, 'no motion')

    def test_hevc_with_audio_ignored(self):
        if not _has_encoder('libx265'):
            raise unittest.SkipTest('libx265 encoder is required for HEVC + AAC test')
        base = _base_frame((320, 180))
        frames = [base.copy() for _ in range(16)]
        for i in range(6, 9):
            frames[i] = _with_blob(base, (90, 40, 180, 130))
        clip = self.root / 'with_audio.mp4'
        _encode_mp4(clip, frames, fps=5, codec='libx265', with_audio=True)

        res = render_clip_to_jpeg(clip)
        self.assertEqual(res.diagnostics.classification, 'motion')
        self.assertEqual(res.width, 320)
        self.assertEqual(res.height, 180)

    def test_diagnostic_scrubbing_redacts_secrets_and_paths(self):
        for raw, token in (
            ('/private/home/UBox_ABCDEF123456.mp4', 'SECRETUID99'),
            ('/private/dir/cam_SECRETUID99_clip.mp4', 'SECRETUID99'),
            ('/private/dir/SECR_clip.mp4', 'SECRETUID99'),
            ('/private/dir/user@example.invalid.mp4', 'SECRETUID99'),
            ('/private/dir/202612241234567890.mp4', 'SECRETUID99'),
        ):
            clean = sanitize_source_name(raw, (token,))
            self.assertEqual(clean, 'clip.mp4')
        self.assertEqual(sanitize_source_name('/private/dir/safe_sample.mp4', ('SECRETUID99',)), 'safe_sample.mp4')

    def test_video_attachment_filename_includes_capture_date_time_and_alias(self):
        from ucon_trailcam_smtp.video_jpeg import video_attachment_filename
        # 2023-11-14T22:15:00Z -> 2023-11-14 23:15:00 CET in Europe/Berlin
        self.assertEqual(
            video_attachment_filename(1700000100, timezone='Europe/Berlin', camera_name='Cam_1'),
            '20231114_231500_Cam_1_video.jpg',
        )
        self.assertEqual(
            video_attachment_filename(1700000100, timezone='UTC'),
            '20231114_221500_video.jpg',
        )
        self.assertEqual(
            video_attachment_filename(None, fallback_name='sample.mp4'),
            'sample.jpg',
        )
        # Invalid camera alias falls back to timestamp without leaking unsafe chars.
        self.assertEqual(
            video_attachment_filename(1700000100, timezone='UTC', camera_name='../bad/name'),
            '20231114_221500_video.jpg',
        )

    def test_encode_scene_jpeg_quality_levels_and_errors(self):
        scene = compose_panels([_base_frame((640, 360)), _base_frame((640, 360))], separator_px=4)
        line = FooterLine('Cam_Test', 87, 3, '24.12.2026 18:05:12 MEZ')
        for q in (95, 85, 70, 55, 35):
            data, ext, w, h, _ = encode_scene_jpeg(scene, line, quality=q, filename='out.jpg')
            self.assertEqual((ext, w), ('jpg', 640))
            self.assertGreater(h, scene.height)
            plain, _, pw, ph, _ = encode_scene_jpeg(scene, None, quality=q, filename='out.jpg')
            self.assertEqual((pw, ph), scene.size)
            self.assertTrue(data.startswith(b'\xff\xd8') and plain.startswith(b'\xff\xd8'))
        with self.assertRaises(VideoValidationError):
            encode_scene_jpeg(Image.new('L', (64, 64)), None, quality=85)
        with self.assertRaises(FooterRenderError):
            encode_scene_jpeg(Image.new('RGB', (100, 80)), line, quality=85)

    def test_short_delta_global_ramp_cannot_outscore_localized_motion(self):
        from ucon_trailcam_smtp.video_jpeg import _score_and_select
        size = (320, 180)
        base = Image.new('L', size, 100)
        frames = [base.copy() for _ in range(55)]
        # Genuine localized motion around frame 10..13 (~11% of frame).
        for i in range(10, 14):
            draw = ImageDraw.Draw(frames[i])
            draw.rectangle((40, 40, 120, 120), fill=220)
        # Smooth 4-frame global brightness swing staying within <18 of median (100)
        # and <18 per single step, yet differing by 30 across gap=4 over 100% of pixels.
        ramp = (85, 95, 105, 115, 115, 105, 95, 85)
        for offset, level in enumerate(ramp):
            frames[32 + offset] = Image.new('L', size, level)
        pts = [i / 10.0 for i in range(len(frames))]
        cfg = VideoJpegConfig(max_panels=2)
        sel = _score_and_select(frames, pts, cfg)
        self.assertEqual(sel.classification, 'motion')
        self.assertLessEqual(sel.max_score, cfg.global_change_threshold)
        self.assertEqual(sel.scores[35], 0.0)
        self.assertEqual(len(sel.selected_indices), 1)
        self.assertTrue(9 <= sel.selected_indices[0] <= 14)

    def test_config_rejects_non_finite_floats(self):
        for bad in (float('nan'), float('inf'), float('-inf')):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    VideoJpegConfig(min_score=bad)
                with self.assertRaises(ValueError):
                    VideoJpegConfig(min_separation_s=bad)


if __name__ == '__main__':
    unittest.main()
