"""Explicit SMTP batch test for verified originals; no camera or cloud access."""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing
from copy import deepcopy
from email.utils import getaddresses
from io import BytesIO
from pathlib import Path
from zoneinfo import ZoneInfo
from PIL import Image
from PIL.ExifTags import Base
from ucon_trailcam_smtp.automatic_receipts import mark_accepted
from ucon_trailcam_smtp.camera_telemetry import latest_camera_observation
from ucon_trailcam_smtp.image_footer import FooterBatch
from ucon_trailcam_smtp.mail_message import mail_heading
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE, camera_subject
from ucon_trailcam_smtp.smtp_transport import SafeSMTPFailure, SMTPSizeLimit, smtp_failure_fields
from ucon_trailcam_smtp.safe_diagnostics import (
    FooterOrientationError, FooterRenderError, FooterValidationError,
    VideoDecodeError, VideoOversizeError, VideoValidationError, error_fields,
)
from ucon_trailcam_smtp.service_download import delivery_hold
from ucon_trailcam_smtp.smtp_retry import retry_due, rollback_unsent, release_unsent
from ucon_trailcam_smtp.smtp_size import DEFAULT_MAX_MESSAGE_BYTES, effective_limit, message_bytes, remember_limit
from ucon_trailcam_smtp.smtp_pacing import Pacer, DEFAULT_INTERVAL, validate_interval
from ucon_trailcam_smtp.history_receipts import protected, camera_uncertain, snapshot
from ucon_trailcam_smtp import route_state, queue_schema
from ucon_trailcam_smtp.video_jpeg import (
    CLASSIFICATIONS, DEFAULT_TARGET_MIME_BYTES, FALLBACK_REASONS, MAX_CLIP_BYTES,
    VideoJpegConfig, prepare_video_message, verify_mp4_file,
)


class DeliveryError(Exception):
    pass


_SHA256_RE = re.compile(r'^[0-9a-f]{64}$')


def is_video_derived_event(event):
    return (isinstance(event, dict)
            and event.get('source_kind') == 'video_derived'
            and type(event.get('type')) is int and event.get('type') == 4
            and isinstance(event.get('video_derived'), dict))


def is_video_derived_row(row):
    try:
        return is_video_derived_event(json.loads(row[3]))
    except (TypeError, ValueError, IndexError):
        return False


def _validate_video_metadata(vd):
    if not isinstance(vd, dict):
        raise DeliveryError('Missing video-derived metadata')
    clip_sha = vd.get('clip_sha256')
    clip_bytes = vd.get('clip_bytes')
    classification = vd.get('classification')
    fallback_reason = vd.get('fallback_reason')
    panel_count = vd.get('panel_count')
    decoded_frames = vd.get('decoded_frames')
    selected = vd.get('selected_indices')
    if (not isinstance(clip_sha, str) or not _SHA256_RE.fullmatch(clip_sha)
            or type(clip_bytes) is not int or not 0 < clip_bytes <= MAX_CLIP_BYTES
            or classification not in CLASSIFICATIONS
            or (fallback_reason is not None and fallback_reason not in FALLBACK_REASONS)
            or type(panel_count) is not int or not 1 <= panel_count <= 3
            or type(decoded_frames) is not int or decoded_frames < 1
            or not isinstance(selected, list) or len(selected) != panel_count
            or any(type(idx) is not int or idx < 0 for idx in selected)):
        raise DeliveryError('Invalid video-derived metadata')
    clip_path = vd.get('clip_path')
    if clip_path is not None:
        if not isinstance(clip_path, str) or not clip_path:
            raise DeliveryError('Invalid source video clip path')
        try:
            _, actual_bytes, actual_sha = verify_mp4_file(clip_path)
        except VideoDecodeError:
            raise DeliveryError('Missing or modified source video clip') from None
        if actual_bytes != clip_bytes or actual_sha != clip_sha:
            raise DeliveryError('Source video clip failed integrity check')


def _video_config(vd):
    kwargs = {}
    for key in ('initial_quality', 'min_quality', 'quality_step', 'target_mime_bytes', 'separator_px'):
        if key in vd and vd[key] is not None:
            kwargs[key] = vd[key]
    if 'target_mime_bytes' not in kwargs:
        kwargs['target_mime_bytes'] = DEFAULT_TARGET_MIME_BYTES
    return VideoJpegConfig(**kwargs)


def _route_snapshot(footer, video_receipts, route, rows):
    snap = footer.route(route, rows)
    if any(row[1] in video_receipts for row in rows):
        entries = [video_receipts[row[1]] for row in rows]
        snap = {**snap, 'source_kind': 'video_derived', 'video_derived': entries}
        if footer.timezone is None:
            snap['attachments'] = [
                {k: entry[k] for k in ('itemid', 'sha256', 'size', 'width', 'height')}
                for entry in entries
            ]
    return snap


def ready_rows(db, begin, end, limit, state='downloaded', camera_uid=None, *, route_name=None,
               for_delivery=False, emit=print):
    if state not in ('downloaded', 'sent'):
        raise DeliveryError('Invalid selection state')
    target = 'open' if state == 'downloaded' else 'accepted'
    candidates = db.execute("""
        SELECT DISTINCT e.camera_uid,e.itemid,e.et_utc,e.metadata_json,
            d.sd_time,d.path,d.sha256,d.size,d.width,d.height
        FROM events e JOIN event_routes r USING(camera_uid,itemid)
        LEFT JOIN downloads d USING(camera_uid,itemid)
        LEFT JOIN media_cleanup c USING(camera_uid,itemid)
        WHERE r.state=? AND e.et_utc>=? AND e.et_utc<? AND c.itemid IS NULL
          AND (? IS NULL OR e.camera_uid=?) AND (? IS NULL OR r.route_name=?)
          AND (?=0 OR r.prepare_due_utc<=?) AND (d.itemid IS NOT NULL OR e.state='downloaded')
        ORDER BY e.et_utc,e.camera_uid,e.itemid""",
        (target, begin, end, camera_uid, camera_uid, route_name, route_name, int(for_delivery), int(time.time())))
    if not for_delivery:
        return candidates.fetchmany(limit)
    # A held item must not starve later independent images on the camera.
    rows = []
    holds: dict[str, int] = {}
    for row in candidates:
        if route_name and protected(db, row[0], row[1], route_state.receipt_target(db, row[0], route_name)):
            continue
        reason = delivery_hold(db, row)
        if reason:
            holds[reason] = holds.get(reason, 0) + 1
            continue
        rows.append(row)
        if len(rows) == limit:
            break
    for reason, count in holds.items():
        emit(f'Originals deferred before SMTP: reason={reason}, count={count}.')
    return rows


def prepare(row, load_image, build_message, sender, recipient, *, camera_name=None,
            observation=None, timezone=DEFAULT_TIMEZONE, footer=None,
            video_receipts=None, max_message_bytes=DEFAULT_MAX_MESSAGE_BYTES):
    uid, ident, stamp, raw, sd, path, digest, size, width, height = row
    event = json.loads(raw)
    if is_video_derived_event(event):
        if (event.get('itemid') != ident or type(event.get('et_utc')) is not int
                or event['et_utc'] != stamp or type(sd) is not int or abs(sd - stamp) > 2 or not path):
            raise DeliveryError('Missing or inconsistent video-derived receipt or event metadata')
        vd = event['video_derived']
        _validate_video_metadata(vd)
        image = load_image(Path(path))
        data, ext, w, h, filename = image
        if (ext != 'jpg' or (hashlib.sha256(data).hexdigest(), len(data), w, h)
                != (digest, size, width, height)):
            raise DeliveryError('Video-derived base JPEG failed receipt verification')
        with_footer = footer is not None and footer.timezone is not None
        try:
            with Image.open(BytesIO(data), formats=('JPEG',)) as source:
                if source.getexif().get(Base.Orientation, 1) != 1:
                    raise FooterOrientationError if with_footer else VideoValidationError(
                        'Unexpected video-derived JPEG orientation')
                converted = source if source.mode == 'RGB' else source.convert('RGB')
                scene = converted.copy()
                if converted is not source:
                    converted.close()
        except (FooterRenderError, VideoValidationError):
            raise
        except Exception:
            raise FooterRenderError if with_footer else VideoValidationError(
                'Unable to decode video-derived base JPEG') from None
        try:
            vd_cfg = _video_config(vd)
            msg, rendered, quality, wire_bytes, line = prepare_video_message(
                scene, vd,
                sender=sender, recipient=recipient, filename=filename,
                event=event, camera_name=camera_name, observation=observation,
                timezone=timezone, footer_timezone=footer.timezone if with_footer else None,
                config=vd_cfg, smtp_limit_bytes=max_message_bytes,
                message_builder=build_message,
            )
        finally:
            scene.close()
        rendered_data, _, sent_w, sent_h, _ = rendered
        rendered_sha = hashlib.sha256(rendered_data).hexdigest()
        if with_footer and line is not None:
            footer.receipts[ident] = {
                'itemid': ident, 'text': line.text, 'width': sent_w, 'height': sent_h,
                'signal': line.signal,
                'signal_observed_utc': observation.observed_utc if line.signal is not None else None,
                'size': len(rendered_data), 'sha256': rendered_sha,
            }
        if video_receipts is not None:
            video_receipts[ident] = {
                'itemid': ident,
                'source_kind': 'video_derived',
                'clip_sha256': vd['clip_sha256'],
                'classification': vd['classification'],
                'fallback_reason': vd.get('fallback_reason'),
                'selected_indices': list(vd['selected_indices']),
                'panel_count': vd['panel_count'],
                'decoded_frames': vd['decoded_frames'],
                'quality': quality,
                'width': sent_w,
                'height': sent_h,
                'size': len(rendered_data),
                'sha256': rendered_sha,
                'mime_bytes': wire_bytes,
            }
        return msg

    if (not isinstance(event, dict) or event.get('itemid') != ident
            or type(event.get('et_utc')) is not int or event['et_utc'] != stamp
            or type(event.get('type')) is not int or event['type'] != 1
            or type(sd) is not int or abs(sd - stamp) > 2 or not path):
        raise DeliveryError('Missing or inconsistent original receipt or event metadata')
    image = load_image(Path(path))
    data, ext, w, h, filename = image
    if (ext != 'jpg' or (hashlib.sha256(data).hexdigest(), len(data), w, h)
            != (digest, size, width, height)):
        raise DeliveryError('Original failed receipt verification')
    with_footer = footer is not None and footer.timezone is not None
    if with_footer:
        image, text = footer.render(image, camera_name, event, observation)
        source = {'footer_text': text}
    else:
        source = {'sd_original': True}
    msg = build_message(sender, recipient, image, event, camera_name=camera_name,
                        observation=observation, timezone=timezone, **source)
    attachments = list(msg.iter_attachments())
    if (len(attachments) != 1 or attachments[0].get_content_type() != 'image/jpeg'
            or attachments[0].get_filename() != filename
            or attachments[0].get_payload(decode=True) != image[0]):
        if with_footer:
            raise FooterValidationError
        raise DeliveryError('MIME attachment differs from verified original')
    when = dt.datetime.fromtimestamp(stamp, dt.timezone.utc).isoformat()
    subject = (camera_subject(camera_name, [stamp], timezone=timezone) if camera_name is not None
               else f'Ucon Wildkamera - {filename} - {when}')
    msg.replace_header('Subject', subject)
    return msg


def validate_destination(mode, host, recipient):
    if mode == 'grouped' and (host.lower().rstrip('.') == 'smtp.revierwelt.de' or any(
            addr.lower().endswith('@revierwelt.de') for _, addr in getaddresses([recipient]))):
        raise DeliveryError('Revierwelt requires SMTP_MODE=single')


def grouped_message(prepared, camera_name, *, timezone=DEFAULT_TIMEZONE):
    msg = deepcopy(prepared[0][1])
    heading = mail_heading()
    sections = [heading]
    for i, (_, individual) in enumerate(prepared, 1):
        attachment, = individual.iter_attachments()
        body = individual.get_body(preferencelist=('plain',))
        if body is None:
            raise DeliveryError('Missing plain-text event metadata')
        details = body.get_content().removeprefix(heading + '\n\n').rstrip('\n')
        sections.append(f'Bild {i}\n{details}')
        if i > 1:
            msg.attach(attachment)
    msg.get_body(preferencelist=('plain',)).set_content('\n\n'.join(sections), cte='quoted-printable')
    rows = [row for row, _ in prepared]
    subject = (camera_subject(camera_name, [row[2] for row in rows], grouped=True, timezone=timezone)
               if camera_name is not None else f'Ucon Wildkamera - {len(rows)} Originalbilder')
    msg.replace_header('Subject', subject)
    if len(list(msg.iter_attachments())) != len(rows):
        raise DeliveryError('Unexpected grouped attachment count')
    return msg


def message_batches(prepared, mode, *, camera_name=None, limit=DEFAULT_MAX_MESSAGE_BYTES,
                    timezone=DEFAULT_TIMEZONE):
    """Split chronologically by serialized MIME size and report individual holds."""
    if mode not in ('single', 'grouped'):
        raise DeliveryError('Invalid SMTP mode')
    batches, oversize = [], []
    group, message = [], None
    for item in prepared:
        row, individual = item
        if mode == 'single' or is_video_derived_row(row):
            if group:
                batches.append(([r for r, _ in group], message))
                group, message = [], None
            size = message_bytes(individual)
            if size > limit:
                oversize.append((row, size))
            else:
                batches.append(([row], individual))
            continue
        candidate = grouped_message(group + [item], camera_name, timezone=timezone)
        size = message_bytes(candidate)
        if size <= limit:
            group.append(item)
            message = candidate
            continue
        if group:
            batches.append(([r for r, _ in group], message))
            group, message = [], None
            candidate = grouped_message([item], camera_name, timezone=timezone)
            size = message_bytes(candidate)
        if size > limit:
            oversize.append((row, size))
        else:
            group, message = [item], candidate
    if group:
        batches.append(([r for r, _ in group], message))
    return batches, oversize


def hold_oversize(db, oversize, limit, *, name, apply, emit):
    if not oversize:
        return
    if apply:
        with db:
            db.execute('BEGIN IMMEDIATE')
            for row, _ in oversize:
                if delivery_hold(db, row):
                    raise DeliveryError('Identity changed before size hold')
                route_state.change_state(db, row[0], row[1], name, 'open', 'smtp_oversize')
    for row, size in oversize:
        retained = 'Original retained.'
        if is_video_derived_row(row):
            metadata = json.loads(row[3])['video_derived']
            retained = 'Clip retained.' if metadata.get('clip_path') else 'Base JPEG retained.'
        emit(f'SMTP size hold: capture_utc={row[2]}; message_bytes={size}; limit_bytes={limit}. {retained}')


def begin_delivery(db, rows, message_id, route, *, pacer=None):
    uid = rows[0][0]
    name = route['route_name']
    if not message_id or any(row[0] != uid for row in rows):
        raise DeliveryError('Mixed-camera SMTP batch refused')
    saved = snapshot(route, [(r[1], r[2]) for r in rows])
    with db:
        db.execute('BEGIN IMMEDIATE')
        if route_state.receipt_target(db, uid, name) != route['recipient'].lower():
            raise DeliveryError('SMTP destination changed')
        if pacer is not None and not pacer.reserve_in_transaction(uid, name):
            return False
        started = int(time.time())
        if db.execute('SELECT 1 FROM deliveries WHERE camera_uid=? AND route_name=? AND message_id=?',
                      (uid, name, message_id)).fetchone():
            raise DeliveryError('Duplicate automatic message ID')
        for row in rows:
            uid, ident, stamp = row[:3]
            if protected(db, uid, ident, route['recipient']):
                raise DeliveryError('Historical receipt or uncertain outcome blocks automatic delivery')
            actual = db.execute("""SELECT e.et_utc,e.metadata_json,d.sd_time,d.path,d.sha256,d.size,d.width,d.height
                FROM events e JOIN downloads d USING(camera_uid,itemid)
                WHERE camera_uid=? AND itemid=?""", (uid, ident)).fetchone()
            if actual != tuple(row[2:]) or delivery_hold(db, row):
                raise DeliveryError('Original identity or cloud coverage changed before submission')
        for row in rows:
            ident = row[1]
            route_state.change_state(db, uid, ident, name, 'open', 'uncertain')
            db.execute('INSERT INTO deliveries VALUES (?,?,?,?,?,NULL)', (uid, name, ident, message_id, started))
            db.execute('INSERT INTO delivery_routes VALUES (?,?,?,?)', (uid, name, ident, saved))
    return True


def finish_delivery(db, rows, name, message_id):
    with db:
        db.execute('BEGIN IMMEDIATE')
        mark_accepted(db, rows[0][0], name, message_id, ((r[1], r[2]) for r in rows), int(time.time()))


def process(db, rows, *, load_image, build_message, sender, recipient, send=None, emit=print,
            mode='single', route=None, pacer=None, max_message_bytes=DEFAULT_MAX_MESSAGE_BYTES,
            observation=None, timezone=DEFAULT_TIMEZONE, footer_timezone=None):
    if len({row[0] for row in rows}) > 1:
        raise DeliveryError('Mixed-camera SMTP batch refused; select a camera profile')
    name = route['route_name'] if route else None
    if send is not None and rows:
        if not name or recipient != route['recipient']:
            raise DeliveryError('Select a named camera route')
        try:
            blocked = any(protected(db, row[0], row[1], recipient) for row in rows)
        except ValueError as exc:
            raise DeliveryError('Inconsistent automatic delivery evidence') from exc
        if blocked:
            raise DeliveryError('Unresolved or historical evidence blocks automatic delivery')
        if not retry_due(db, rows[0][0], name, int(time.time())):
            emit('SMTP retry not due; no SMTP connection.')
            return 1
    # Verify the exact bytes attached to the message before any SMTP operation.
    camera_name = route.get('name') if route is not None else None
    if rows:
        observation = latest_camera_observation(db, rows[0][0], observation)
    limit = effective_limit(db, rows[0][0], route, max_message_bytes) if rows else max_message_bytes
    footer = FooterBatch(footer_timezone)
    video_receipts = {}
    prepared = []
    oversize_pre = []
    failed = False
    for row in rows:
        try:
            msg = prepare(row, load_image, build_message, sender, recipient, camera_name=camera_name,
                          observation=observation, timezone=timezone, footer=footer,
                          video_receipts=video_receipts, max_message_bytes=limit)
        except VideoOversizeError as exc:
            reported = exc.last_wire_bytes if type(exc.last_wire_bytes) is int else limit + 1
            oversize_pre.append((row, reported))
            continue
        except FooterRenderError as exc:
            failed = True
            emit(f'Footer preparation failed; {error_fields(exc)}')
            if send is not None:
                with db:
                    db.execute("UPDATE event_routes SET prepare_due_utc=? WHERE camera_uid=? AND itemid=? "
                               "AND route_name=? AND state='open'", (int(time.time()) + 300, *row[:2], name))
            continue
        prepared.append((row, msg))
    for row, _ in prepared:
        stamp = dt.datetime.fromtimestamp(row[2], dt.timezone.utc).isoformat()
        vr = video_receipts.get(row[1])
        if vr is not None:
            emit(f"Video-derived verified: {stamp} | {vr['width']}x{vr['height']} | {vr['size']} bytes "
                 f"| panels={vr['panel_count']} | quality={vr['quality']} "
                 f"| classification={vr['classification'].replace(' ', '_')}")
        else:
            emit(f'Original verified: {stamp} | {row[8]}x{row[9]} | {row[7]} bytes')
    batches, oversize = message_batches(prepared, mode, camera_name=camera_name, limit=limit,
                                        timezone=timezone)
    hold_oversize(db, oversize_pre + oversize, limit, name=name, apply=send is not None, emit=emit)
    completed = messages = 0
    emit(f'SMTP plan: mode={mode}, messages={len(batches)}, images={len(prepared)}')
    while batches:
        group, msg = batches.pop(0)
        emit(f'SMTP message: attachments={len(group)}')
        if camera_name is not None:
            emit(f"Subject: {msg['Subject']}")
        if send is None:
            continue
        message_id, uid = str(msg['Message-ID']), group[0][0]
        if not begin_delivery(db, group, message_id, _route_snapshot(footer, video_receipts, route, group),
                              pacer=pacer):
            emit('SMTP interval not elapsed; remaining originals deferred.')
            break
        try:
            send(msg)
        except SMTPSizeLimit as exc:
            with db:
                db.execute('BEGIN IMMEDIATE')
                release_unsent(db, uid, name, message_id, ((r[1], r[2]) for r in group))
            if not 0 < exc.limit < limit:
                emit('SMTP advertised a size limit inconsistent with local message sizing.')
                return 1
            limit = exc.limit
            remember_limit(db, uid, route, limit)
            pending_ids = {row[1] for batch, _ in batches for row in batch} | {row[1] for row in group}
            new_prepared = []
            new_oversize = []
            for item_row, item_msg in prepared:
                if item_row[1] not in pending_ids:
                    continue
                if item_row[1] in video_receipts and message_bytes(item_msg) > limit:
                    try:
                        resized = prepare(
                            item_row, load_image, build_message, sender, recipient,
                            camera_name=camera_name, observation=observation, timezone=timezone,
                            footer=footer, video_receipts=video_receipts, max_message_bytes=limit,
                        )
                    except VideoOversizeError as over:
                        video_receipts.pop(item_row[1], None)
                        reported = over.last_wire_bytes if type(over.last_wire_bytes) is int else limit + 1
                        new_oversize.append((item_row, reported))
                        continue
                    except FooterRenderError as ferr:
                        video_receipts.pop(item_row[1], None)
                        failed = True
                        emit(f'Footer preparation failed; {error_fields(ferr)}')
                        with db:
                            db.execute("UPDATE event_routes SET prepare_due_utc=? WHERE camera_uid=? AND itemid=? "
                                       "AND route_name=? AND state='open'", (int(time.time()) + 300, *item_row[:2], name))
                        continue
                    vr = video_receipts[item_row[1]]
                    emit(f"Video-derived resized: quality={vr['quality']} | mime_bytes={vr['mime_bytes']} "
                         f"| limit_bytes={limit}")
                    new_prepared.append((item_row, resized))
                else:
                    new_prepared.append((item_row, item_msg))
            prepared = new_prepared
            batches, batch_oversize = message_batches(prepared, mode, camera_name=camera_name,
                                                      limit=limit, timezone=timezone)
            hold_oversize(db, new_oversize + batch_oversize, limit, name=name, apply=True, emit=emit)
        except SafeSMTPFailure as exc:
            delay = rollback_unsent(db, group, message_id, name, int(time.time()))
            emit(f'SMTP setup failed before submission; {smtp_failure_fields(exc)}; route=open; retry in {delay}s.')
            return 1
        except Exception as exc:
            emit(f'SMTP outcome uncertain; stage=submission {smtp_failure_fields(exc)}; stopped. Check inbox before manual resolution.')
            return 1
        else:
            try:
                finish_delivery(db, group, name, message_id)
            except sqlite3.Error:
                emit('SMTP acceptance not committed; database failure.')
                raise
            except Exception as exc:
                emit(f'SMTP acceptance not committed; stage=receipt_commit {error_fields(exc)}; stopped. Check inbox before manual resolution.')
                return 1
            completed += len(group)
            messages += 1
            emit(f'SMTP accepted; route=accepted: images={len(group)}')
        if pacer is not None:
            if batches:
                emit('One attempt per route this round; remaining originals deferred.')
            # One attempt per destination and round, even if SMTP took longer than the interval.
            break
    emit(f'Queue SMTP: verified={len(prepared)}, sent={completed}, messages_sent={messages}; no camera connection.')
    return int(failed)


def main():
    from ucon_trailcam_smtp.queue_download import batch_lock
    from ucon_trailcam_smtp.mail_message import load_original, build_message, send_message
    from ucon_trailcam_smtp.smtp_settings import read_smtp_settings

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--queue-db', required=True, type=Path)
    parser.add_argument('--day', required=True, type=dt.date.fromisoformat)
    parser.add_argument('--tz', default='Europe/Berlin')
    parser.add_argument('--limit', type=int, default=3)
    parser.add_argument('--mode', choices=('single', 'grouped'),
                        default=os.environ.get('SMTP_MODE', 'single'),
                        help='Single email per image (default) or grouped attachments')
    parser.add_argument('--preview-sent', action='store_true', help='Read-only MIME plan for previously sent originals')
    parser.add_argument('--send', action='store_true', help='Actually send verified originals')
    parser.add_argument('--smtp-interval', type=int, default=DEFAULT_INTERVAL,
                        help='Manual minimum interval between attempts, seconds (1–3600)')
    parser.add_argument('--max-message-bytes', type=int, default=DEFAULT_MAX_MESSAGE_BYTES,
                        help=('Maximum serialized SMTP message size '
                              f'(default %(default)d bytes, {DEFAULT_MAX_MESSAGE_BYTES / (1024 * 1024):g} MiB)'))
    args = parser.parse_args()
    if args.mode not in ('single', 'grouped'):
        parser.error('SMTP_MODE must be single or grouped')
    if args.preview_sent and args.send:
        parser.error('--preview-sent cannot be combined with --send')
    if not 1 <= args.limit <= 10:
        parser.error('--limit must be 1–10')
    if args.max_message_bytes <= 0:
        parser.error('--max-message-bytes must be positive')
    try:
        validate_interval(args.smtp_interval)
        tz = ZoneInfo(args.tz)
        begin = int(dt.datetime.combine(args.day, dt.time.min, tzinfo=tz).timestamp())
        end = int(dt.datetime.combine(args.day + dt.timedelta(days=1), dt.time.min, tzinfo=tz).timestamp())
        with batch_lock(args.queue_db), closing(sqlite3.connect(args.queue_db, timeout=10)) as db:
            queue_schema.validate(db)
            cameras = db.execute('SELECT DISTINCT camera_uid FROM events LIMIT 2').fetchall()
            if len(cameras) > 1:
                raise DeliveryError('Multiple cameras require camera_smtp.py with explicit profiles')
            uncertain = bool(cameras and camera_uncertain(db, cameras[0][0]))
            rows = ready_rows(db, begin, end, args.limit, 'sent' if args.preview_sent else 'downloaded',
                              for_delivery=args.send)
            print(f'Queue SMTP: ready={len(rows)}, uncertain={uncertain}, limit={args.limit}')
            if uncertain and not args.preview_sent:
                print('Uncertain delivery requires manual review; not resending or starting another batch.')
                return 1
            if not rows:
                print('No eligible originals in selected interval; no SMTP connection.')
                return 0
            sender = 'sender@example.invalid'
            recipient = 'recipient@example.invalid'
            send = None
            route = None
            if args.send:
                sender, recipient, host, port, security, username, password = read_smtp_settings()
                validate_destination(args.mode, host, recipient)
                targets = db.execute('SELECT route_name,recipient_key FROM smtp_route_bindings '
                                     'WHERE camera_uid=?', cameras[0]).fetchall()
                if len(targets) != 1 or targets[0][1] != recipient.lower():
                    raise DeliveryError('Use camera_smtp.py to select a configured route')
                send = lambda msg: send_message(msg, host, port, security, username, password)
                route = dict(route_name=targets[0][0], host=host, port=port, security=security, sender=sender,
                             recipient=recipient, mode=args.mode)
            else:
                print('Validation only: no SMTP connection or delivery state change.')
            return process(db, rows, load_image=load_original, build_message=build_message,
                           sender=sender, recipient=recipient, send=send, mode=args.mode, route=route,
                           pacer=Pacer(db, args.smtp_interval) if args.send else None,
                           max_message_bytes=args.max_message_bytes)
    except (Exception, KeyboardInterrupt) as exc:
        print(f'Queue SMTP stopped; {error_fields(exc)}. Check queue state.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
