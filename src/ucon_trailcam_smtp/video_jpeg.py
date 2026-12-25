"""SDK-free video-to-JPEG motion frame selection, stacking, and MIME-budget encoding.

Uses system ffmpeg (-threads 1, optional nice) for bounded video decoding and
existing Pillow + stdlib helpers for whole-clip temporal-median background
estimation, short-range frame-delta motion scoring, relative secondary-peak
gating, Laplacian sharpness refinement, vertical panel stacking, and optional
image-footer JPEG encoding within the serialized MIME size budget.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import math
import os
import re
import shutil
import stat
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter, ImageStat

from ucon_trailcam_smtp.cloud_image import MAX_PIXELS
from ucon_trailcam_smtp.event_metadata import valid_event_timestamp
from ucon_trailcam_smtp.image_footer import encode_scene_jpeg, footer_line
from ucon_trailcam_smtp.mail_message import build_message
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE, camera_subject
from ucon_trailcam_smtp.safe_diagnostics import (
    FooterRenderError,
    FooterValidationError,
    VideoDecodeError,
    VideoOversizeError,
    VideoValidationError,
)
from ucon_trailcam_smtp.smtp_size import DEFAULT_MAX_MESSAGE_BYTES, message_bytes

MAX_CLIP_BYTES = 32 * 1024 * 1024
MAX_DECODED_FRAMES = 1800
DEFAULT_TARGET_MIME_BYTES = 7 * 1024 * 1024
CLASSIFICATIONS = ('motion', 'no motion', 'global disturbance')
FALLBACK_REASONS = ('no_motion', 'global_disturbance', 'analysis_error')
_FFMPEG_TIMEOUT_S = 90
_MAX_STDERR_BYTES = 64 * 1024
_AP_SSID_RE = re.compile(r'^(?:ubox|ucon)_', re.IGNORECASE)
_LONG_DIGIT_RE = re.compile(r'\d{14,}')
_SHOWINFO_RE = re.compile(
    r'\bn:\s*(\d+)\b.*?\bpts_time:\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)'
)
_LAPLACIAN_POS = ImageFilter.Kernel(
    (3, 3), (0, 1, 0, 1, -4, 1, 0, 1, 0), scale=4, offset=0,
)
_LAPLACIAN_NEG = ImageFilter.Kernel(
    (3, 3), (0, -1, 0, -1, 4, -1, 0, -1, 0), scale=4, offset=0,
)


def _is_int(value: object) -> bool:
    return type(value) is int


def _is_real(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


@dataclass(frozen=True)
class VideoJpegConfig:
    """Validated parameters for motion analysis, stacking, and JPEG sizing."""

    analysis_width: int = 320
    analysis_height: int = 180
    blur_radius: float = 1.2
    median_samples: int = 21
    short_delta_gap: int = 4
    warmup_frames: int = 2
    foreground_threshold: int = 18
    opening_size: int = 5
    global_change_threshold: float = 0.40
    min_score: float = 0.003
    secondary_min_ratio: float = 0.25
    min_separation_s: float = 2.0
    max_panels: int = 2
    sharpness_window: int = 3
    fallback_start_ratio: float = 0.20
    fallback_end_ratio: float = 0.80
    separator_px: int = 4
    initial_quality: int = 85
    min_quality: int = 35
    quality_step: int = 8
    target_mime_bytes: int = DEFAULT_TARGET_MIME_BYTES
    ffmpeg_path: str = 'ffmpeg'
    nice_adjustment: int | None = 19

    def __post_init__(self) -> None:
        if not (_is_int(self.analysis_width) and 64 <= self.analysis_width <= 640):
            raise ValueError('analysis_width must be an integer in 64..640')
        if not (_is_int(self.analysis_height) and 36 <= self.analysis_height <= 360):
            raise ValueError('analysis_height must be an integer in 36..360')
        if not (_is_real(self.blur_radius) and 0.0 <= self.blur_radius <= 5.0):
            raise ValueError('blur_radius must be in 0..5')
        if not (_is_int(self.median_samples) and 3 <= self.median_samples <= 61):
            raise ValueError('median_samples must be an integer in 3..61')
        if not (_is_int(self.short_delta_gap) and 1 <= self.short_delta_gap <= 30):
            raise ValueError('short_delta_gap must be an integer in 1..30')
        if not (_is_int(self.warmup_frames) and 0 <= self.warmup_frames <= 30):
            raise ValueError('warmup_frames must be an integer in 0..30')
        if not (_is_int(self.foreground_threshold) and 1 <= self.foreground_threshold <= 128):
            raise ValueError('foreground_threshold must be an integer in 1..128')
        if not (_is_int(self.opening_size) and self.opening_size in (3, 5, 7)):
            raise ValueError('opening_size must be 3, 5, or 7')
        if not (_is_real(self.global_change_threshold) and 0.05 <= self.global_change_threshold <= 1.0):
            raise ValueError('global_change_threshold must be in 0.05..1.0')
        if not (_is_real(self.min_score) and 0.0 <= self.min_score <= 1.0):
            raise ValueError('min_score must be in 0.0..1.0')
        if not (_is_real(self.secondary_min_ratio) and 0.0 <= self.secondary_min_ratio <= 1.0):
            raise ValueError('secondary_min_ratio must be in 0.0..1.0')
        if not (_is_real(self.min_separation_s) and 0.0 <= self.min_separation_s <= 60.0):
            raise ValueError('min_separation_s must be in 0.0..60.0')
        if not (_is_int(self.max_panels) and 1 <= self.max_panels <= 3):
            raise ValueError('max_panels must be an integer in 1..3')
        if not (_is_int(self.sharpness_window) and 0 <= self.sharpness_window <= 10):
            raise ValueError('sharpness_window must be an integer in 0..10')
        if not (_is_real(self.fallback_start_ratio) and _is_real(self.fallback_end_ratio)
                and 0.0 <= self.fallback_start_ratio < self.fallback_end_ratio <= 1.0):
            raise ValueError('fallback window ratios must satisfy 0 <= start < end <= 1')
        if not (_is_int(self.separator_px) and 2 <= self.separator_px <= 4):
            raise ValueError('separator_px must be an integer in 2..4')
        if not (_is_int(self.initial_quality) and 1 <= self.initial_quality <= 95):
            raise ValueError('initial_quality must be an integer in 1..95')
        if not (_is_int(self.min_quality) and 1 <= self.min_quality <= self.initial_quality):
            raise ValueError('min_quality must be an integer in 1..initial_quality')
        if not (_is_int(self.quality_step) and 1 <= self.quality_step <= 30):
            raise ValueError('quality_step must be an integer in 1..30')
        if not (_is_int(self.target_mime_bytes) and self.target_mime_bytes > 1024):
            raise ValueError('target_mime_bytes must be an integer > 1024')
        if not isinstance(self.ffmpeg_path, str) or not self.ffmpeg_path.strip():
            raise ValueError('ffmpeg_path must be a non-empty string')
        if self.nice_adjustment is not None and not (
            _is_int(self.nice_adjustment) and 0 <= self.nice_adjustment <= 19
        ):
            raise ValueError('nice_adjustment must be None or an integer in 0..19')


@dataclass(frozen=True)
class ClipDiagnostics:
    """Sanitized per-clip processing evidence safe for logs and queue metadata."""

    source_name: str
    clip_bytes: int
    clip_sha256: str
    decoded_frames: int
    duration_s: float
    variable_frame_rate: bool
    disturbance_frames: int
    max_score: float
    selected_indices: tuple[int, ...]
    selected_pts: tuple[float, ...]
    classification: str
    fallback_reason: str | None
    panel_count: int
    panel_width: int
    panel_height: int
    output_width: int
    output_height: int
    separator_px: int
    quality: int
    jpeg_bytes: int
    decode_ms: int
    analysis_ms: int
    extract_ms: int
    total_ms: int

    def to_metadata_dict(self, *, quality: int | None = None,
                         jpeg_bytes: int | None = None) -> dict[str, object]:
        return {
            'source_name': self.source_name,
            'clip_bytes': self.clip_bytes,
            'clip_sha256': self.clip_sha256,
            'decoded_frames': self.decoded_frames,
            'duration_s': round(self.duration_s, 3),
            'variable_frame_rate': self.variable_frame_rate,
            'disturbance_frames': self.disturbance_frames,
            'max_score': round(self.max_score, 6),
            'selected_indices': list(self.selected_indices),
            'selected_pts': [round(value, 3) for value in self.selected_pts],
            'classification': self.classification,
            'fallback_reason': self.fallback_reason,
            'panel_count': self.panel_count,
            'panel_width': self.panel_width,
            'panel_height': self.panel_height,
            'output_width': self.output_width,
            'output_height': self.output_height,
            'separator_px': self.separator_px,
            'quality': self.quality if quality is None else quality,
            'jpeg_bytes': self.jpeg_bytes if jpeg_bytes is None else jpeg_bytes,
            'decode_ms': self.decode_ms,
            'analysis_ms': self.analysis_ms,
            'extract_ms': self.extract_ms,
            'total_ms': self.total_ms,
        }

    def format_log_line(self, *, mime_bytes: int | None = None,
                        delivery_status: str | None = None,
                        quality: int | None = None) -> str:
        chosen = ','.join(str(idx) for idx in self.selected_indices)
        parts = [
            f'source={self.source_name}',
            f'decoded_frames={self.decoded_frames}',
            f'duration_s={self.duration_s:.3f}',
            f'vfr={str(self.variable_frame_rate).lower()}',
            f'disturbance_frames={self.disturbance_frames}',
            f'max_score={self.max_score:.6f}',
            f'selected_indices=[{chosen}]',
            f'classification={self.classification.replace(" ", "_")}',
            f'fallback_reason={self.fallback_reason or "none"}',
            f'panels={self.panel_count}',
            f'size={self.output_width}x{self.output_height}',
            f'quality={self.quality if quality is None else quality}',
            f'decode_ms={self.decode_ms}',
            f'analysis_ms={self.analysis_ms}',
            f'extract_ms={self.extract_ms}',
            f'total_ms={self.total_ms}',
        ]
        if mime_bytes is not None:
            parts.append(f'mime_bytes={mime_bytes}')
        if delivery_status is not None:
            parts.append(f'delivery_status={delivery_status}')
        return ' '.join(parts)


@dataclass(frozen=True)
class SelectionResult:
    selected_indices: tuple[int, ...]
    candidate_indices: tuple[int, ...]
    peak_windows: tuple[tuple[int, tuple[int, ...]], ...]
    classification: str
    fallback_reason: str | None
    max_score: float
    disturbance_frames: int
    scores: tuple[float, ...]
    pts: tuple[float, ...]
    is_disturbance: tuple[bool, ...]


@dataclass(frozen=True)
class RenderedClip:
    jpeg_bytes: bytes
    width: int
    height: int
    filename: str
    diagnostics: ClipDiagnostics


def _forbidden_tokens(scrub_tokens: tuple[str, ...]) -> tuple[str, ...]:
    tokens: list[str] = []
    for raw in scrub_tokens:
        if not isinstance(raw, str):
            continue
        item = raw.strip()
        if len(item) < 4:
            continue
        low = item.lower()
        candidates = [low]
        if len(low) >= 8 and ('@' not in low and '/' not in low and '\\' not in low):
            candidates.extend((low[:4], low[-4:]))
        for part in candidates:
            if len(part) >= 4 and part not in tokens:
                tokens.append(part)
    return tuple(tokens)


def sanitize_source_name(path: str | Path, scrub_tokens: tuple[str, ...] = ()) -> str:
    """Return a redacted ASCII basename without directory paths, UIDs, or AP SSIDs."""
    raw = Path(path).name
    if not raw:
        return 'clip.mp4'
    stem, ext = os.path.splitext(raw)
    clean_ext = re.sub(r'[^A-Za-z0-9.]', '', ext.lower())
    if not clean_ext.startswith('.') or len(clean_ext) > 8:
        clean_ext = '.mp4'
    low_stem = stem.lower()
    forbidden = _forbidden_tokens(scrub_tokens)
    if (
        _AP_SSID_RE.match(stem)
        or '@' in stem
        or _LONG_DIGIT_RE.search(stem)
        or any(token in low_stem for token in forbidden)
    ):
        return 'clip' + clean_ext
    safe_stem = re.sub(r'[^A-Za-z0-9._-]', '_', stem).strip('._-')
    if not safe_stem:
        return 'clip' + clean_ext
    max_stem = 64 - len(clean_ext)
    return safe_stem[:max_stem].rstrip('._-') + clean_ext or ('clip' + clean_ext)


def video_attachment_filename(
    capture_utc: int | None,
    *,
    timezone: str = DEFAULT_TIMEZONE,
    fallback_name: str = 'clip.mp4',
    camera_name: str | None = None,
) -> str:
    """Build a sortable, redacted JPEG filename containing capture date and time."""
    if valid_event_timestamp(capture_utc):
        from zoneinfo import ZoneInfo

        local = dt.datetime.fromtimestamp(capture_utc, ZoneInfo(timezone))
        stamp = local.strftime('%Y%m%d_%H%M%S')
        if isinstance(camera_name, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', camera_name):
            return f'{stamp}_{camera_name}_video.jpg'
        return f'{stamp}_video.jpg'
    return Path(sanitize_source_name(fallback_name)).with_suffix('.jpg').name


def verify_mp4_file(path: str | Path, *, max_bytes: int = MAX_CLIP_BYTES) -> tuple[Path, int, str]:
    """Safely open a regular non-symlink MP4, verify its ftyp box, and hash it."""
    target = Path(path)
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        raise VideoDecodeError('Unable to open video clip') from None
    digest = hashlib.sha256()
    header = bytearray()
    total = 0
    try:
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= max_bytes:
                raise VideoDecodeError('Video clip is not a bounded regular file')
            while chunk := source.read(65536):
                if len(header) < 16:
                    header.extend(chunk[:16 - len(header)])
                total += len(chunk)
                if total > max_bytes:
                    raise VideoDecodeError('Video clip exceeds size limit')
                digest.update(chunk)
            if total != info.st_size:
                raise VideoDecodeError('Video clip changed while reading')
    except VideoDecodeError:
        raise
    except OSError:
        raise VideoDecodeError('Failed to read video clip') from None
    if len(header) < 16 or header[4:8] != b'ftyp':
        raise VideoDecodeError('Input file is not a valid MP4 container')
    box_size = int.from_bytes(header[:4], 'big')
    if not 16 <= box_size <= total:
        raise VideoDecodeError('MP4 header box length is invalid')
    return target.resolve(), total, digest.hexdigest()


def _ffmpeg_prefix(config: VideoJpegConfig) -> list[str]:
    prefix: list[str] = []
    if config.nice_adjustment is not None and shutil.which('nice'):
        prefix.extend(('nice', '-n', str(config.nice_adjustment)))
    prefix.extend((
        config.ffmpeg_path,
        '-hide_banner',
        '-nostats',
        '-nostdin',
        '-threads', '1',
        '-filter_threads', '1',
    ))
    return prefix


def _needs_vsync_fallback(returncode: int, stderr: bytes) -> bool:
    return returncode != 0 and b'Unrecognized option' in stderr and b'fps_mode' in stderr


def _parse_showinfo_pts(stderr_bytes: bytes, frame_count: int) -> list[float]:
    text = stderr_bytes.decode('latin1', errors='replace')
    parsed: dict[int, float] = {}
    for match in _SHOWINFO_RE.finditer(text):
        idx = int(match.group(1))
        if 0 <= idx < frame_count and idx not in parsed:
            try:
                value = float(match.group(2))
            except ValueError:
                continue
            if value == value and abs(value) < 1e9:
                parsed[idx] = value
    if not parsed:
        return [i / 14.0 for i in range(frame_count)]
    pts: list[float] = []
    last = 0.0
    first_idx = min(parsed)
    for i in range(frame_count):
        if i in parsed:
            value = parsed[i]
            if pts and value < last:
                value = last
            pts.append(value)
            last = value
        elif i < first_idx:
            pts.append(parsed[first_idx])
            last = parsed[first_idx]
        else:
            # Interpolate between surrounding known timestamps when present.
            nxt = next((j for j in range(i + 1, frame_count) if j in parsed), None)
            if nxt is not None:
                prev_idx = i - 1
                step = (parsed[nxt] - last) / (nxt - prev_idx)
                value = last + step if step >= 0 else last
            else:
                value = last + (1.0 / 14.0)
            pts.append(value)
            last = value
    return pts


def _is_vfr(pts: list[float]) -> bool:
    if len(pts) < 3:
        return False
    deltas = [pts[i + 1] - pts[i] for i in range(len(pts) - 1) if pts[i + 1] > pts[i]]
    return len(deltas) >= 2 and (max(deltas) - min(deltas)) > 0.015


def _decode_analysis_frames(
    resolved_path: Path, config: VideoJpegConfig,
) -> tuple[list[Image.Image], list[float], bool, tuple[str, str]]:
    """Decode video stream once to low-res grayscale images plus presentation times."""
    width, height = config.analysis_width, config.analysis_height
    frame_bytes = width * height
    prefix = _ffmpeg_prefix(config)
    vf = f'scale={width}:{height}:flags=bilinear,showinfo'

    def run(fps_mode: tuple[str, str]) -> subprocess.CompletedProcess[bytes]:
        cmd = [
            *prefix,
            '-an',
            '-i', str(resolved_path),
            '-map', '0:v:0',
            *fps_mode,
            '-vf', vf,
            '-f', 'rawvideo',
            '-pix_fmt', 'gray',
            'pipe:1',
        ]
        try:
            return subprocess.run(
                cmd, capture_output=True, timeout=_FFMPEG_TIMEOUT_S, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            raise VideoDecodeError('FFmpeg analysis decode failed') from None

    fps_mode: tuple[str, str] = ('-fps_mode', 'passthrough')
    proc = run(fps_mode)
    if _needs_vsync_fallback(proc.returncode, proc.stderr):
        fps_mode = ('-vsync', '0')
        proc = run(fps_mode)
    if proc.returncode != 0:
        raise VideoDecodeError('FFmpeg rejected or could not fully decode the video clip')
    raw = proc.stdout
    if not raw or len(raw) % frame_bytes != 0:
        raise VideoDecodeError('Decoded grayscale stream is empty or truncated')
    count = len(raw) // frame_bytes
    if count <= 0 or count > MAX_DECODED_FRAMES:
        raise VideoDecodeError('Decoded frame count outside allowed bounds')
    frames = [
        Image.frombytes('L', (width, height), raw[i * frame_bytes:(i + 1) * frame_bytes])
        for i in range(count)
    ]
    pts = _parse_showinfo_pts(proc.stderr, count)
    return frames, pts, _is_vfr(pts), fps_mode


def laplacian_variance(gray_img: Image.Image) -> float:
    """Measure edge sharpness via unclipped split-sign 3x3 Laplacian energy."""
    width, height = gray_img.size
    if width < 3 or height < 3:
        return 0.0
    pos = gray_img.filter(_LAPLACIAN_POS)
    neg = gray_img.filter(_LAPLACIAN_NEG)
    energy = ImageStat.Stat(pos).sum2[0] + ImageStat.Stat(neg).sum2[0]
    return energy / (width * height)


def _blob_stats(mask_img: Image.Image) -> tuple[int, int]:
    """Return (largest_blob_area, total_blob_area) for 8-connected nonzero pixels."""
    bbox = mask_img.getbbox()
    if bbox is None:
        return 0, 0
    x_min, y_min, x_max, y_max = bbox
    cropped = mask_img.crop(bbox)
    width = x_max - x_min
    height = y_max - y_min
    buf = cropped.tobytes()
    parent: list[int] = []
    area: list[int] = []
    prev_runs: list[tuple[int, int, int]] = []

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for y in range(height):
        base = y * width
        row = buf[base:base + width]
        x = row.find(255)
        if x == -1:
            prev_runs = []
            continue
        cur_runs: list[tuple[int, int, int]] = []
        while x != -1:
            end = row.find(0, x + 1)
            if end == -1:
                end = width
            x1 = end - 1
            comp = -1
            for px0, px1, pcomp in prev_runs:
                if px1 < x - 1:
                    continue
                if px0 > x1 + 1:
                    break
                root = find(pcomp)
                if comp == -1:
                    comp = root
                elif comp != root:
                    if area[comp] < area[root]:
                        comp, root = root, comp
                    parent[root] = comp
                    area[comp] += area[root]
            if comp == -1:
                comp = len(parent)
                parent.append(comp)
                area.append(end - x)
            else:
                area[comp] += end - x
            cur_runs.append((x, x1, comp))
            x = row.find(255, end + 1)
        prev_runs = cur_runs

    if not parent:
        return 0, 0
    total = 0
    largest = 0
    for idx, p in enumerate(parent):
        if idx == p:
            a = area[idx]
            total += a
            if a > largest:
                largest = a
    return largest, total


def _even_indices(indices: list[int], limit: int) -> list[int]:
    if len(indices) <= limit:
        return list(indices)
    if limit <= 1:
        return [indices[len(indices) // 2]]
    picked = [indices[round(i * (len(indices) - 1) / (limit - 1))] for i in range(limit)]
    return list(dict.fromkeys(picked))


def _temporal_median(frames: list[Image.Image], indices: list[int], size: tuple[int, int]) -> Image.Image:
    samples = [frames[idx].tobytes() for idx in indices]
    mid = len(samples) // 2
    data = bytes(sorted(px)[mid] for px in zip(*samples))
    return Image.frombytes('L', size, data)


def _shift_image(img: Image.Image, delta: int) -> Image.Image:
    if delta == 0 or abs(delta) > 15:
        return img
    lut = [0 if v - delta < 0 else (255 if v - delta > 255 else v - delta) for v in range(256)]
    return img.point(lut)


def _coherence_score(
    img_a: Image.Image,
    img_b: Image.Image,
    thresh_lut: list[int],
    min_filter: ImageFilter.MinFilter,
    max_filter: ImageFilter.MaxFilter,
    frame_area: int,
    *,
    max_change_ratio: float | None = None,
) -> float:
    mask = ImageChops.difference(img_a, img_b).point(thresh_lut)
    if mask.getbbox() is None:
        return 0.0
    if max_change_ratio is not None and mask.histogram()[255] / frame_area > max_change_ratio:
        return 0.0
    opened = mask.filter(min_filter).filter(max_filter)
    largest, total = _blob_stats(opened)
    if total == 0:
        return 0.0
    if max_change_ratio is not None and total / frame_area > max_change_ratio:
        return 0.0
    return (largest * largest) / (total * frame_area)


def _fallback_indices(
    count: int,
    pts: list[float],
    low_sharp: list[float],
    is_disturbance: list[bool],
    config: VideoJpegConfig,
) -> list[int]:
    if count == 1:
        return [0]
    t0, t1 = pts[0], pts[-1]
    span = t1 - t0
    if span > 0:
        lo = t0 + config.fallback_start_ratio * span
        hi = t0 + config.fallback_end_ratio * span
        mid_t = t0 + 0.5 * span
        window = [i for i in range(count) if lo <= pts[i] <= hi]
    else:
        lo_i = config.fallback_start_ratio * (count - 1)
        hi_i = config.fallback_end_ratio * (count - 1)
        mid_t = (count - 1) / 2.0
        window = [i for i in range(count) if lo_i <= i <= hi_i]
    if not window:
        mid = min(
            range(count),
            key=lambda i: (
                abs((pts[i] if span > 0 else float(i)) - mid_t),
                abs(i - (count - 1) / 2.0),
            ),
        )
        return [mid]
    clean = [i for i in window if not is_disturbance[i]]
    pool = clean or window
    ranked = sorted(pool, key=lambda i: (-low_sharp[i], abs(i - (count - 1) / 2.0), i))
    return sorted(ranked[:5])


def _score_and_select(
    frames: list[Image.Image], pts: list[float], config: VideoJpegConfig,
) -> SelectionResult:
    """Whole-clip temporal-median + short-delta scoring with NMS and fallback."""
    count = len(frames)
    if count == 0:
        raise VideoDecodeError('No frames available for analysis')
    size = frames[0].size
    frame_area = size[0] * size[1]
    blurred = (
        [frame.filter(ImageFilter.GaussianBlur(config.blur_radius)) for frame in frames]
        if config.blur_radius > 0 else list(frames)
    )
    means = [ImageStat.Stat(im).mean[0] for im in blurred]
    low_sharp = [laplacian_variance(im) for im in blurred]

    start_idx = min(config.warmup_frames, count - 1)
    sample_pool = list(range(start_idx, count))
    sample_ids = _even_indices(sample_pool, config.median_samples)
    median = _temporal_median(blurred, sample_ids, size)

    thresh = config.foreground_threshold
    step_disturbed = [False] * count
    is_disturbance = [False] * count
    for i in range(count):
        bg_hist = ImageChops.difference(blurred[i], median).histogram()
        bg_changed = sum(bg_hist[thresh:]) / frame_area
        step_changed = 0.0
        if i > 0:
            step_hist = ImageChops.difference(blurred[i], blurred[i - 1]).histogram()
            step_changed = sum(step_hist[thresh:]) / frame_area
        if step_changed > config.global_change_threshold:
            step_disturbed[i] = True
        is_disturbance[i] = (
            bg_changed > config.global_change_threshold
            or step_disturbed[i]
        )

    if any(is_disturbance[idx] for idx in sample_ids):
        clean_ids = [i for i in range(count) if not is_disturbance[i]]
        if len(clean_ids) >= 3:
            sample_ids = _even_indices(clean_ids, config.median_samples)
            median = _temporal_median(blurred, sample_ids, size)
            for i in range(count):
                bg_hist = ImageChops.difference(blurred[i], median).histogram()
                bg_changed = sum(bg_hist[thresh:]) / frame_area
                is_disturbance[i] = (
                    bg_changed > config.global_change_threshold
                    or step_disturbed[i]
                )

    median_mean = ImageStat.Stat(median).mean[0]
    thresh_lut = [255 if v >= thresh else 0 for v in range(256)]
    min_filter = ImageFilter.MinFilter(config.opening_size)
    max_filter = ImageFilter.MaxFilter(config.opening_size)
    gap = config.short_delta_gap

    scores = [0.0] * count
    for i in range(config.warmup_frames, count):
        if is_disturbance[i]:
            continue
        adj_bg = _shift_image(blurred[i], round(means[i] - median_mean))
        score_bg = _coherence_score(
            adj_bg, median, thresh_lut, min_filter, max_filter, frame_area,
            max_change_ratio=config.global_change_threshold,
        )
        score_short = 0.0
        if i >= gap and not is_disturbance[i - gap]:
            adj_short = _shift_image(blurred[i], round(means[i] - means[i - gap]))
            score_short = _coherence_score(
                adj_short, blurred[i - gap], thresh_lut, min_filter, max_filter, frame_area,
                max_change_ratio=config.global_change_threshold,
            )
        scores[i] = max(score_bg, score_short)

    disturbance_frames = sum(is_disturbance)
    max_score = max(scores) if scores else 0.0
    eligible = [
        i for i in range(config.warmup_frames, count)
        if not is_disturbance[i] and scores[i] >= config.min_score
    ]
    if eligible:
        ordered = sorted(eligible, key=lambda i: (-scores[i], -low_sharp[i], i))
        primary = ordered[0]
        peaks = [primary]
        sec_min = max(config.min_score, config.secondary_min_ratio * scores[primary])
        for idx in ordered[1:]:
            if len(peaks) >= config.max_panels or scores[idx] < sec_min:
                break
            if all(abs(pts[idx] - pts[existing]) >= config.min_separation_s for existing in peaks):
                peaks.append(idx)
        peaks.sort()
        peak_windows: list[tuple[int, tuple[int, ...]]] = []
        cand_set: list[int] = []
        for p in peaks:
            lo = max(0, p - config.sharpness_window)
            hi = min(count, p + config.sharpness_window + 1)
            win_floor = max(config.min_score, 0.5 * scores[p])
            neighbors = [
                c for c in range(lo, hi)
                if c == p or (not is_disturbance[c] and scores[c] >= win_floor)
            ]
            peak_windows.append((p, tuple(neighbors)))
            for c in neighbors:
                if c not in cand_set:
                    cand_set.append(c)
        cand_set.sort()
        return SelectionResult(
            selected_indices=tuple(peaks),
            candidate_indices=tuple(cand_set),
            peak_windows=tuple(peak_windows),
            classification='motion',
            fallback_reason=None,
            max_score=max_score,
            disturbance_frames=disturbance_frames,
            scores=tuple(scores),
            pts=tuple(pts),
            is_disturbance=tuple(is_disturbance),
        )

    if disturbance_frames > 0:
        classification = 'global disturbance'
        fallback_reason = 'global_disturbance'
    else:
        classification = 'no motion'
        fallback_reason = 'no_motion'
    fb_cands = _fallback_indices(count, pts, low_sharp, is_disturbance, config)
    return SelectionResult(
        selected_indices=(fb_cands[0],),
        candidate_indices=tuple(fb_cands),
        peak_windows=(),
        classification=classification,
        fallback_reason=fallback_reason,
        max_score=max_score,
        disturbance_frames=disturbance_frames,
        scores=tuple(scores),
        pts=tuple(pts),
        is_disturbance=tuple(is_disturbance),
    )


def _select_frames(
    frames: list[Image.Image], pts: list[float], config: VideoJpegConfig,
) -> SelectionResult:
    """Select motion peaks or fall back safely to one usable frame on scoring error."""
    try:
        return _score_and_select(frames, pts, config)
    except VideoDecodeError:
        raise
    except Exception:
        count = len(frames)
        if count == 0:
            raise VideoDecodeError('No frames available for fallback selection') from None
        try:
            low_sharp = [laplacian_variance(frame) for frame in frames]
        except Exception:
            low_sharp = [0.0] * count
        fb_cands = _fallback_indices(count, pts, low_sharp, [False] * count, config)
        return SelectionResult(
            selected_indices=(fb_cands[0],),
            candidate_indices=tuple(fb_cands),
            peak_windows=(),
            classification='no motion',
            fallback_reason='analysis_error',
            max_score=0.0,
            disturbance_frames=0,
            scores=tuple(0.0 for _ in range(count)),
            pts=tuple(pts),
            is_disturbance=tuple(False for _ in range(count)),
        )


def _read_ppm_token(stream) -> bytes:
    token = bytearray()
    while True:
        ch = stream.read(1)
        if not ch:
            break
        if ch == b'#':
            stream.readline()
            continue
        if ch in b' \t\r\n':
            if token:
                break
            continue
        token.extend(ch)
    return bytes(token)


def _read_exact(stream, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        piece = stream.read(remaining)
        if not piece:
            raise VideoDecodeError('Truncated full-resolution PPM frame')
        chunks.append(piece)
        remaining -= len(piece)
    return b''.join(chunks)


def _read_ppm_frame(stream) -> Image.Image:
    magic = _read_ppm_token(stream)
    if magic != b'P6':
        raise VideoDecodeError('Unexpected PPM header from FFmpeg')
    width_raw = _read_ppm_token(stream)
    height_raw = _read_ppm_token(stream)
    maxval_raw = _read_ppm_token(stream)
    try:
        width = int(width_raw)
        height = int(height_raw)
        maxval = int(maxval_raw)
    except ValueError:
        raise VideoDecodeError('Invalid PPM dimensions from FFmpeg') from None
    if width <= 0 or height <= 0 or maxval != 255 or width * height > MAX_PIXELS:
        raise VideoDecodeError('Full-resolution frame exceeds pixel limits')
    rgb = _read_exact(stream, width * height * 3)
    return Image.frombytes('RGB', (width, height), rgb)


def _extract_fullres_candidates(
    resolved_path: Path,
    candidate_indices: tuple[int, ...],
    config: VideoJpegConfig,
    *,
    fps_mode: tuple[str, str] = ('-fps_mode', 'passthrough'),
) -> dict[int, tuple[Image.Image, float]]:
    """Extract only requested full-resolution frames as a streamed P6 PPM pipe."""
    if not candidate_indices:
        raise VideoDecodeError('No candidate frame indices requested')
    ordered = tuple(sorted(set(candidate_indices)))
    select_expr = '+'.join(f'eq(n\\,{idx})' for idx in ordered)
    prefix = _ffmpeg_prefix(config)
    cmd = [
        *prefix,
        '-an',
        '-i', str(resolved_path),
        '-map', '0:v:0',
        *fps_mode,
        '-vf', f'select={select_expr}',
        '-f', 'image2pipe',
        '-c:v', 'ppm',
        'pipe:1',
    ]
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
    except OSError:
        raise VideoDecodeError('Unable to invoke FFmpeg for frame extraction') from None

    stderr_buf = bytearray()

    def drain_stderr() -> None:
        assert proc.stderr is not None
        try:
            while chunk := proc.stderr.read(4096):
                if len(stderr_buf) < _MAX_STDERR_BYTES:
                    stderr_buf.extend(chunk[:_MAX_STDERR_BYTES - len(stderr_buf)])
        finally:
            proc.stderr.close()

    reader = threading.Thread(target=drain_stderr, daemon=True)
    reader.start()
    extracted: dict[int, tuple[Image.Image, float]] = {}
    expected_size: tuple[int, int] | None = None
    try:
        assert proc.stdout is not None
        for idx in ordered:
            img = _read_ppm_frame(proc.stdout)
            if expected_size is None:
                expected_size = img.size
            elif img.size != expected_size:
                img.close()
                raise VideoDecodeError('Extracted frame dimensions changed mid-stream')
            sharp = laplacian_variance(img.convert('L'))
            extracted[idx] = (img, sharp)
        trailing = proc.stdout.read(1)
        if trailing:
            raise VideoDecodeError('FFmpeg emitted unexpected extra frame data')
        proc.stdout.close()
        returncode = proc.wait(timeout=_FFMPEG_TIMEOUT_S)
        reader.join(timeout=5)
    except VideoDecodeError:
        proc.kill()
        proc.wait(timeout=5)
        reader.join(timeout=5)
        for img, _ in extracted.values():
            img.close()
        raise
    except Exception:
        proc.kill()
        proc.wait(timeout=5)
        reader.join(timeout=5)
        for img, _ in extracted.values():
            img.close()
        raise VideoDecodeError('FFmpeg full-resolution extraction failed') from None

    if returncode != 0 or len(extracted) != len(ordered):
        for img, _ in extracted.values():
            img.close()
        raise VideoDecodeError('FFmpeg returned incomplete full-resolution frames')
    return extracted


def _refine_with_fullres(
    selection: SelectionResult,
    extracted: dict[int, tuple[Image.Image, float]],
    config: VideoJpegConfig,
) -> tuple[int, ...]:
    if not selection.peak_windows:
        best = max(
            selection.candidate_indices,
            key=lambda idx: (extracted[idx][1], -idx),
        )
        return (best,)

    pts = selection.pts
    scores = selection.scores
    prioritized = sorted(
        selection.peak_windows,
        key=lambda item: (-scores[item[0]], item[0]),
    )
    remaining = {p for p, _ in prioritized}
    chosen: list[int] = []
    for peak, neighbors in prioritized:
        remaining.discard(peak)
        reserved = chosen + list(remaining)
        valid = [
            c for c in neighbors
            if c in extracted
            and all(abs(pts[c] - pts[other]) >= config.min_separation_s for other in reserved)
        ]
        if valid:
            winner = max(valid, key=lambda c: (extracted[c][1], scores[c], -abs(c - peak)))
        else:
            winner = peak
        chosen.append(winner)
    chosen.sort()
    return tuple(chosen)


def compose_panels(panels: list[Image.Image], *, separator_px: int = 4) -> Image.Image:
    """Stack full-resolution RGB panels vertically with a plain black separator."""
    if not panels:
        raise VideoValidationError('At least one panel is required')
    if not (_is_int(separator_px) and 2 <= separator_px <= 4):
        raise ValueError('separator_px must be an integer in 2..4')
    width, height = panels[0].size
    if width <= 0 or height <= 0:
        raise VideoValidationError('Invalid panel dimensions')
    for panel in panels:
        if panel.mode != 'RGB' or panel.size != (width, height):
            raise VideoValidationError('All stacked panels must share mode and dimensions')
    total_height = len(panels) * height + (len(panels) - 1) * separator_px
    if width * total_height > MAX_PIXELS:
        raise VideoValidationError('Stacked canvas exceeds pixel limit')
    canvas = Image.new('RGB', (width, total_height), (0, 0, 0))
    for idx, panel in enumerate(panels):
        y = idx * (height + separator_px)
        canvas.paste(panel, (0, y, width, y + height))
    return canvas


def quality_schedule(initial_quality: int = 85, min_quality: int = 35, step: int = 8) -> tuple[int, ...]:
    """Return descending deduplicated JPEG quality levels ending at min_quality."""
    if not (_is_int(initial_quality) and 1 <= initial_quality <= 95):
        raise ValueError('initial_quality must be an integer in 1..95')
    if not (_is_int(min_quality) and 1 <= min_quality <= initial_quality):
        raise ValueError('min_quality must be an integer in 1..initial_quality')
    if not (_is_int(step) and 1 <= step <= 30):
        raise ValueError('step must be an integer in 1..30')
    levels: list[int] = []
    current = initial_quality
    while current > min_quality:
        levels.append(current)
        current -= step
    levels.append(min_quality)
    return tuple(levels)


def max_allowed_mime_bytes(target_mime_bytes: int, smtp_limit_bytes: int) -> int:
    """Strictly stay under target_mime_bytes and within the effective SMTP limit."""
    return min(target_mime_bytes - 1, smtp_limit_bytes)


def render_clip_scene(
    clip_path: str | Path,
    *,
    config: VideoJpegConfig = VideoJpegConfig(),
    scrub_tokens: tuple[str, ...] = (),
) -> tuple[Image.Image, ClipDiagnostics]:
    """Analyze a verified MP4 and return the uncompressed stacked RGB scene + diagnostics."""
    t_total_start = time.monotonic()
    resolved, clip_bytes, clip_sha256 = verify_mp4_file(clip_path)
    source_name = sanitize_source_name(clip_path, scrub_tokens)

    t_decode_start = time.monotonic()
    frames, pts, is_vfr, fps_mode = _decode_analysis_frames(resolved, config)
    decode_ms = round((time.monotonic() - t_decode_start) * 1000)

    t_analysis_start = time.monotonic()
    selection = _select_frames(frames, pts, config)
    analysis_ms = round((time.monotonic() - t_analysis_start) * 1000)
    for frame in frames:
        frame.close()

    t_extract_start = time.monotonic()
    extracted = _extract_fullres_candidates(
        resolved, selection.candidate_indices, config, fps_mode=fps_mode,
    )
    try:
        chosen = _refine_with_fullres(selection, extracted, config)
        panels = [extracted[idx][0] for idx in chosen]
        panel_w, panel_h = panels[0].size
        scene = compose_panels(panels, separator_px=config.separator_px)
    finally:
        for img, _ in extracted.values():
            img.close()
    extract_ms = round((time.monotonic() - t_extract_start) * 1000)
    total_ms = round((time.monotonic() - t_total_start) * 1000)

    duration_s = (pts[-1] - pts[0]) if len(pts) >= 2 else 0.0
    diagnostics = ClipDiagnostics(
        source_name=source_name,
        clip_bytes=clip_bytes,
        clip_sha256=clip_sha256,
        decoded_frames=len(pts),
        duration_s=duration_s,
        variable_frame_rate=is_vfr,
        disturbance_frames=selection.disturbance_frames,
        max_score=selection.max_score,
        selected_indices=chosen,
        selected_pts=tuple(pts[idx] for idx in chosen),
        classification=selection.classification,
        fallback_reason=selection.fallback_reason,
        panel_count=len(chosen),
        panel_width=panel_w,
        panel_height=panel_h,
        output_width=scene.width,
        output_height=scene.height,
        separator_px=config.separator_px,
        quality=config.initial_quality,
        jpeg_bytes=0,
        decode_ms=decode_ms,
        analysis_ms=analysis_ms,
        extract_ms=extract_ms,
        total_ms=total_ms,
    )
    return scene, diagnostics


def prepare_video_message(
    scene: Image.Image,
    video_metadata: dict[str, object],
    *,
    sender: str,
    recipient: str,
    filename: str,
    event: dict | None = None,
    camera_name: str | None = None,
    observation=None,
    timezone: str = DEFAULT_TIMEZONE,
    footer_timezone: str | None = None,
    config: VideoJpegConfig = VideoJpegConfig(),
    smtp_limit_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
    message_builder=None,
):
    """Encode scene (+ optional footer) and step down JPEG quality to fit MIME budget."""
    builder = build_message if message_builder is None else message_builder
    line = None
    if footer_timezone is not None:
        line = footer_line(camera_name, event or {}, footer_timezone, observation)
    budget = max_allowed_mime_bytes(config.target_mime_bytes, smtp_limit_bytes)
    if budget <= 0:
        raise VideoOversizeError(last_wire_bytes=0, limit_bytes=budget)

    last_wire_bytes = 0
    for quality in quality_schedule(config.initial_quality, config.min_quality, config.quality_step):
        image = encode_scene_jpeg(scene, line, quality=quality, filename=filename)
        vd_info = {
            **video_metadata,
            'quality': quality,
            'jpeg_bytes': len(image[0]),
            'output_width': image[2],
            'output_height': image[3],
        }
        msg = builder(
            sender, recipient, image, event,
            camera_name=camera_name,
            observation=observation,
            timezone=timezone,
            footer_text=line.text if line is not None else None,
            video_derived=vd_info,
        )
        stamp = event.get('et_utc') if isinstance(event, dict) else None
        if camera_name is not None and valid_event_timestamp(stamp):
            subject = camera_subject(camera_name, [stamp], timezone=timezone)
        elif valid_event_timestamp(stamp):
            when = dt.datetime.fromtimestamp(stamp, dt.timezone.utc).isoformat()
            subject = f'Ucon Wildkamera - {filename} - {when}'
        else:
            subject = f'Ucon Wildkamera - {filename}'
        msg.replace_header('Subject', subject)

        attachments = list(msg.iter_attachments())
        if (
            len(attachments) != 1
            or attachments[0].get_content_type() != 'image/jpeg'
            or attachments[0].get_filename() != filename
            or attachments[0].get_payload(decode=True) != image[0]
        ):
            if line is not None:
                raise FooterValidationError
            raise VideoValidationError('MIME attachment differs from video-derived JPEG')
        last_wire_bytes = message_bytes(msg)
        if last_wire_bytes <= budget:
            return msg, image, quality, last_wire_bytes, line

    raise VideoOversizeError(last_wire_bytes=last_wire_bytes, limit_bytes=budget)


def render_clip_to_jpeg(
    clip_path: str | Path,
    *,
    config: VideoJpegConfig = VideoJpegConfig(),
    scrub_tokens: tuple[str, ...] = (),
) -> RenderedClip:
    """Convenience helper returning the initial-quality JPEG bytes and diagnostics."""
    scene, diagnostics = render_clip_scene(clip_path, config=config, scrub_tokens=scrub_tokens)
    try:
        filename = Path(diagnostics.source_name).with_suffix('.jpg').name
        encoded, _, width, height, _ = encode_scene_jpeg(
            scene, None, quality=config.initial_quality, filename=filename,
        )
    finally:
        scene.close()
    updated = ClipDiagnostics(
        source_name=diagnostics.source_name,
        clip_bytes=diagnostics.clip_bytes,
        clip_sha256=diagnostics.clip_sha256,
        decoded_frames=diagnostics.decoded_frames,
        duration_s=diagnostics.duration_s,
        variable_frame_rate=diagnostics.variable_frame_rate,
        disturbance_frames=diagnostics.disturbance_frames,
        max_score=diagnostics.max_score,
        selected_indices=diagnostics.selected_indices,
        selected_pts=diagnostics.selected_pts,
        classification=diagnostics.classification,
        fallback_reason=diagnostics.fallback_reason,
        panel_count=diagnostics.panel_count,
        panel_width=diagnostics.panel_width,
        panel_height=diagnostics.panel_height,
        output_width=width,
        output_height=height,
        separator_px=diagnostics.separator_px,
        quality=config.initial_quality,
        jpeg_bytes=len(encoded),
        decode_ms=diagnostics.decode_ms,
        analysis_ms=diagnostics.analysis_ms,
        extract_ms=diagnostics.extract_ms,
        total_ms=diagnostics.total_ms,
    )
    return RenderedClip(encoded, width, height, filename, updated)
