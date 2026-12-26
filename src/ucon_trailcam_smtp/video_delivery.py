"""Standalone rendering/calibration and Schema-v4 queue delivery for video-derived JPEGs."""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import sqlite3
import sys
import tempfile
import tomllib
from contextlib import closing
from pathlib import Path

from ucon_trailcam_smtp import route_state
from ucon_trailcam_smtp.camera_smtp import (
    VideoJpegSettings,
    load_profiles,
    named_zone,
    route_batch,
    warn_plaintext,
    warn_shared_revierwelt,
)
from ucon_trailcam_smtp.camera_telemetry import CameraObservation, init_telemetry, record_history
from ucon_trailcam_smtp.cloud_image import MAX_ORIGINAL_BYTES, validate_original
from ucon_trailcam_smtp.download_retry import init_retry
from ucon_trailcam_smtp.event_metadata import valid_event_timestamp
from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.image_footer import encode_scene_jpeg
from ucon_trailcam_smtp.local_credentials import read_secret_values
from ucon_trailcam_smtp.mail_message import build_message, load_original, send_message
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE
from ucon_trailcam_smtp.queue_download import batch_lock, store_download
from ucon_trailcam_smtp.queue_smtp import DeliveryError
from ucon_trailcam_smtp.safe_diagnostics import error_fields
from ucon_trailcam_smtp.smtp_pacing import Pacer, parse_interval, validate_interval
from ucon_trailcam_smtp.smtp_size import DEFAULT_MAX_MESSAGE_BYTES
from ucon_trailcam_smtp.video_jpeg import (
    DEFAULT_TARGET_MIME_BYTES,
    VideoJpegConfig,
    prepare_video_message,
    render_clip_scene,
    verify_mp4_file,
    video_attachment_filename,
)

_CLIP_ID_RE = re.compile(r'^[A-Za-z0-9._:-]{1,128}$')
_SAFE_DELIVERY_GUIDANCE = frozenset((
    'Unknown or ambiguous configured camera',
    'Unknown or disabled SMTP route',
    'Selected camera has no enabled SMTP routes',
    'Invalid --clip-id format',
    'Clip ID already exists with conflicting timestamp or clip hash',
))


def _save_private_new(data: bytes, destination: Path) -> None:
    if os.path.lexists(destination):
        raise ValueError('Output path already exists')
    if not destination.parent.is_dir():
        raise ValueError('Output parent directory does not exist')
    partial: Path | None = None
    try:
        fd, raw_name = tempfile.mkstemp(prefix='.video-jpeg-', suffix='.part', dir=destination.parent)
        partial = Path(raw_name)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.link(partial, destination)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def _encode_base_jpeg(scene, filename: str) -> tuple[bytes, int, int]:
    """Store a near-lossless intermediate JPEG in downloads/ to avoid double-lossy compression."""
    for quality in (95, 90, 85):
        data, _, width, height, _ = encode_scene_jpeg(scene, None, quality=quality, filename=filename)
        if len(data) <= MAX_ORIGINAL_BYTES:
            return data, width, height
    raise DeliveryError('Base video-derived JPEG exceeds storage limit')


def _config_from_args(args, base: VideoJpegSettings | None = None) -> VideoJpegConfig:
    settings = base if base is not None else VideoJpegSettings()
    return settings.to_config(
        warmup_frames=args.warmup_frames,
        min_score=args.min_score,
        secondary_min_ratio=args.secondary_ratio,
        min_separation_s=args.min_separation,
        max_panels=args.max_panels,
        separator_px=args.separator_px,
        initial_quality=args.quality,
        min_quality=args.min_quality,
        quality_step=args.quality_step,
        target_mime_bytes=args.target_mime_bytes,
        ffmpeg_path=args.ffmpeg,
        nice_adjustment=None if args.no_nice else 19,
    )


def _run_standalone(args, cfg: VideoJpegConfig, *, emit) -> int:
    scrub = (args.camera,) if args.camera else ()
    scene, diagnostics = render_clip_scene(args.clip, config=cfg, scrub_tokens=scrub)
    try:
        filename = video_attachment_filename(
            args.capture_utc,
            timezone=args.tz,
            fallback_name=diagnostics.source_name,
            camera_name=args.camera,
        )
        event = None
        if args.capture_utc is not None:
            event = {
                'itemid': f'preview-{args.capture_utc}',
                'et_utc': args.capture_utc,
                'type': 4,
                'battery': args.battery,
                'source_kind': 'video_derived',
            }
        observation = None
        if args.signal is not None:
            obs_utc = args.signal_observed_utc if args.signal_observed_utc is not None else args.capture_utc
            observation = CameraObservation(None, args.signal, obs_utc)
        footer_tz = args.tz if args.footer else None
        _, image, quality, mime_bytes, line = prepare_video_message(
            scene,
            diagnostics.to_metadata_dict(),
            sender='sender@example.invalid',
            recipient='recipient@example.invalid',
            filename=filename,
            event=event,
            camera_name=args.camera,
            observation=observation,
            timezone=args.tz,
            footer_timezone=footer_tz,
            config=cfg,
            smtp_limit_bytes=args.max_message_bytes,
        )
    finally:
        scene.close()
    jpeg_bytes, _, width, height, _ = image
    if args.output is not None:
        _save_private_new(jpeg_bytes, args.output)
    if args.json:
        payload = {
            **diagnostics.to_metadata_dict(quality=quality, jpeg_bytes=len(jpeg_bytes)),
            'attachment_filename': filename,
            'output_width': width,
            'output_height': height,
            'mime_bytes': mime_bytes,
            'footer_enabled': line is not None,
            'footer_text': line.text if line is not None else None,
            'saved': args.output is not None,
        }
        emit(json.dumps(payload, indent=2))
    else:
        emit(diagnostics.format_log_line(
            mime_bytes=mime_bytes, delivery_status='rendered', quality=quality,
        ))
    return 0


def _run_queue_mode(args, *, emit) -> int:
    configured = load_profiles(args.config, offline=not args.send)
    matches = [p for p in configured if p.name == args.camera]
    if len(matches) != 1:
        raise DeliveryError('Unknown or ambiguous configured camera')
    profile = matches[0]
    camera_key = profile.queue_key
    cfg = _config_from_args(args, profile.video_jpeg)
    all_routes = profile.selected()
    selected_routes = profile.selected(args.route)
    if not all_routes or not selected_routes:
        raise DeliveryError('Selected camera has no enabled SMTP routes')
    warn_plaintext([profile], emit=emit)
    warn_shared_revierwelt(configured, camera=profile.name, emit=emit)
    with args.config.open('rb') as source:
        interval = parse_interval(tomllib.load(source).get('smtp_pacing'))
    if args.smtp_interval is not None:
        interval = validate_interval(args.smtp_interval)

    resolved_clip, clip_bytes, clip_sha256 = verify_mp4_file(args.clip)
    clip_id = args.clip_id or f'video-{args.capture_utc}-{clip_sha256[:16]}'
    if not _CLIP_ID_RE.fullmatch(clip_id):
        raise DeliveryError('Invalid --clip-id format')
    environ = (
        read_secret_values(path=args.secrets_file)
        if args.send else {}
    )

    with batch_lock(args.queue_db, create=True), closing(open_queue(args.queue_db)) as db:
        route_state.check_bindings(db, configured)
        init_telemetry(db)
        init_retry(db)
        if args.signal is not None:
            obs_utc = args.signal_observed_utc if args.signal_observed_utc is not None else args.capture_utc
            record_history(
                db, [camera_key],
                [{'device_uid': profile.uid, 'dynamic_info': {'signal': args.signal}}],
                obs_utc,
            )

        existing = db.execute(
            'SELECT et_utc, metadata_json FROM events WHERE camera_uid=? AND itemid=?',
            (camera_key, clip_id),
        ).fetchone()
        has_download = bool(db.execute(
            'SELECT 1 FROM downloads WHERE camera_uid=? AND itemid=?',
            (camera_key, clip_id),
        ).fetchone())

        diagnostics = None
        if existing is not None:
            prev_stamp, prev_raw = existing
            prev_meta = json.loads(prev_raw)
            prev_sha = (prev_meta.get('video_derived') or {}).get('clip_sha256')
            if prev_stamp != args.capture_utc or prev_sha != clip_sha256:
                raise DeliveryError('Clip ID already exists with conflicting timestamp or clip hash')
            ingest_status = 'known'
        else:
            ingest_status = 'added'

        if existing is None or not has_download:
            scene, diagnostics = render_clip_scene(
                resolved_clip, config=cfg, scrub_tokens=(profile.uid, camera_key, profile.name),
            )
            try:
                base_name = video_attachment_filename(
                    args.capture_utc,
                    timezone=profile.camera_timezone or profile.timezone,
                    fallback_name=diagnostics.source_name,
                    camera_name=profile.name,
                )
                base_bytes, base_w, base_h = _encode_base_jpeg(scene, base_name)
            finally:
                scene.close()
            base_sha = hashlib.sha256(base_bytes).hexdigest()
            expected = (base_sha, len(base_bytes), base_w, base_h)
            if existing is None:
                event_meta = {
                    'uid': profile.uid,
                    'itemid': clip_id,
                    'et_utc': args.capture_utc,
                    'type': 4,
                    'battery': args.battery,
                    'source_kind': 'video_derived',
                    'video_derived': {
                        **diagnostics.to_metadata_dict(
                            quality=cfg.initial_quality, jpeg_bytes=len(base_bytes),
                        ),
                        'clip_path': str(resolved_clip),
                        'initial_quality': cfg.initial_quality,
                        'min_quality': cfg.min_quality,
                        'quality_step': cfg.quality_step,
                        'target_mime_bytes': cfg.target_mime_bytes,
                    },
                }
                raw_json = json.dumps(event_meta, ensure_ascii=False, allow_nan=False)
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    route_state.create_event(
                        db, camera_key, clip_id, args.capture_utc, raw_json,
                        [(r.route_name, r.recipient) for r in all_routes],
                    )

            def write_base(attempt: Path) -> Path:
                dest = attempt / base_name
                _save_private_new(base_bytes, dest)
                return dest

            store_download(
                args.queue_db, camera_key, clip_id,
                args.capture_utc, args.capture_utc, args.output_dir,
                write_base, validate_original, expected=expected,
            )

        if not args.send:
            emit('Validation only; no SMTP or delivery state change.')
        rc = route_batch(
            db, [profile], args.capture_utc, args.capture_utc + 1,
            route_name=args.route,
            wait=True,
            send_enabled=args.send,
            load_image=load_original,
            build_message=build_message,
            send_message=send_message,
            environ=environ,
            emit=emit,
            pacer=Pacer(db, interval) if args.send else None,
        )
        route_states = dict(db.execute(
            'SELECT route_name, state FROM event_routes WHERE camera_uid=? AND itemid=?',
            (camera_key, clip_id),
        ).fetchall())
        status_summary = ','.join(f'{k}:{v}' for k, v in sorted(route_states.items())) or 'none'
        if diagnostics is not None:
            emit(f'ingest={ingest_status} ' + diagnostics.format_log_line(delivery_status=status_summary))
        else:
            emit(f'ingest={ingest_status} source={clip_sha256[:12]} delivery_status={status_summary}')
        return rc


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
    )
    parser.add_argument('--clip', required=True, type=Path, help='Verified local MP4 clip path')
    parser.add_argument('--output', type=Path, help='Standalone mode: new mode-0600 JPEG output path')
    parser.add_argument('--json', action='store_true', help='Standalone mode: print sanitized JSON diagnostics')

    parser.add_argument('--config', type=Path, help='Queue mode: path to config.toml')
    parser.add_argument('--queue-db', type=Path, help='Queue mode: path to Schema-v4 SQLite queue')
    parser.add_argument('--output-dir', type=Path, help='Queue mode: private media root for base JPEGs')
    parser.add_argument('--camera', help='Configured camera alias (required in queue mode and with --footer)')
    parser.add_argument('--route', help='Queue mode: restrict to one enabled SMTP route')
    parser.add_argument('--clip-id', help='Queue mode: stable clip identity (default: deterministic hash ID)')
    parser.add_argument('--capture-utc', type=int, metavar='EPOCH',
                        help='Clip capture time as UTC Unix seconds')
    parser.add_argument('--battery', type=int, help='Optional event battery percentage (0-100)')
    parser.add_argument('--signal', type=int, help='Optional raw UBIA signal code (0-255)')
    parser.add_argument('--signal-observed-utc', type=int, metavar='EPOCH',
                        help='Optional observation UTC epoch for --signal (defaults to --capture-utc)')
    parser.add_argument('--secrets-file', type=Path,
                        help='Queue mode: private KEY=value file (mode 400 or 600)')
    parser.add_argument('--send', action='store_true', help='Queue mode: actually send via configured SMTP')
    parser.add_argument('--smtp-interval', type=int, help='Queue mode: manual interval override (1-3600s)')

    parser.add_argument('--footer', action='store_true', help='Standalone mode: preview optional image footer')
    parser.add_argument('--tz', default=DEFAULT_TIMEZONE, help='IANA timezone for standalone footer preview')
    parser.add_argument(
        '--max-panels', type=int, choices=(1, 2, 3), default=None,
        help='Maximum stacked panels per clip, 1-3 (default: camera config or 2)',
    )
    parser.add_argument(
        '--separator-px', type=int, choices=(2, 3, 4), default=None,
        help='Black separator height between stacked panels, 2-4 px (default: camera config or 4)',
    )
    parser.add_argument(
        '--min-score', type=float, default=None,
        help='Motion coherence threshold, 0.0-1.0 (default: camera config or 0.003)',
    )
    parser.add_argument(
        '--secondary-ratio', type=float, default=None,
        help='Minimum secondary-peak score ratio, 0.0-1.0 (default: camera config or 0.25)',
    )
    parser.add_argument(
        '--min-separation', type=float, default=None,
        help='Minimum timestamp gap between panels in seconds (default: camera config or 2.0)',
    )
    parser.add_argument(
        '--warmup-frames', type=int, default=None,
        help='Initial frames skipped for motion scoring (default: camera config or 2)',
    )
    parser.add_argument(
        '--quality', type=int, default=None,
        help='Starting JPEG quality, 1-95 (default: camera config or 85)',
    )
    parser.add_argument(
        '--min-quality', type=int, default=None,
        help='Minimum JPEG quality during MIME stepdown (default: camera config or 35)',
    )
    parser.add_argument(
        '--quality-step', type=int, default=None,
        help='JPEG quality stepdown increment (default: camera config or 8)',
    )
    parser.add_argument('--max-message-bytes', type=int, default=DEFAULT_MAX_MESSAGE_BYTES)
    parser.add_argument(
        '--target-mime-bytes', type=int, default=None,
        help=f'Target serialized MIME size in bytes (default: camera config or {DEFAULT_TARGET_MIME_BYTES})',
    )
    parser.add_argument('--ffmpeg', default='ffmpeg', help='Path or name of ffmpeg executable')
    parser.add_argument('--no-nice', action='store_true', help='Do not invoke ffmpeg via nice -n 19')
    return parser


def _validate_args(parser: argparse.ArgumentParser, args) -> bool:
    if not named_zone(args.tz):
        parser.error('--tz must be a valid IANA time zone name')
    if args.battery is not None and not 0 <= args.battery <= 100:
        parser.error('--battery must be between 0 and 100')
    if args.signal is not None and not 0 <= args.signal <= 255:
        parser.error('--signal must be between 0 and 255')
    if args.signal_observed_utc is not None and not valid_event_timestamp(args.signal_observed_utc):
        parser.error('--signal-observed-utc must be a valid UTC epoch second')
    if args.capture_utc is not None and not valid_event_timestamp(args.capture_utc):
        parser.error('--capture-utc must be a valid UTC epoch second')
    if args.max_message_bytes <= 0:
        parser.error('--max-message-bytes must be positive')

    queue_opts = (args.config, args.queue_db, args.output_dir)
    queue_mode = any(opt is not None for opt in queue_opts)
    if queue_mode:
        if not all(opt is not None for opt in queue_opts):
            parser.error('Queue mode requires --config, --queue-db, and --output-dir together')
        if not args.camera or args.capture_utc is None:
            parser.error('Queue mode requires --camera and --capture-utc')
        if args.output is not None or args.footer or args.json:
            parser.error('--output, --footer, and --json apply only to standalone mode')
        return True

    if args.send or args.route or args.clip_id or args.secrets_file or args.smtp_interval is not None:
        parser.error('--send, --route, --clip-id, --secrets-file, and --smtp-interval require queue mode')
    if args.footer and (not args.camera or args.capture_utc is None):
        parser.error('--footer requires --camera and --capture-utc')
    if args.output is not None:
        if os.path.lexists(args.output):
            parser.error('--output path must not already exist')
        if not args.output.parent.is_dir():
            parser.error('--output parent directory must exist')
    return False


def main(argv: list[str] | None = None, *, emit=print) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    queue_mode = _validate_args(parser, args)
    logging.disable(logging.CRITICAL)
    try:
        if queue_mode:
            return _run_queue_mode(args, emit=emit)
        cfg = _config_from_args(args)
        return _run_standalone(args, cfg, emit=emit)
    except KeyboardInterrupt:
        return 130
    except DeliveryError as exc:
        detail = str(exc) if str(exc) in _SAFE_DELIVERY_GUIDANCE else error_fields(exc)
        emit(f'Video-JPEG stopped; {detail}. Source clip retained.')
        return 1
    except Exception as exc:
        emit(f'Video-JPEG stopped; {error_fields(exc)}. Source clip retained.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
