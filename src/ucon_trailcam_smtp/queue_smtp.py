"""Explicit SMTP batch test for verified originals; no camera or cloud access."""
import argparse
import datetime as dt
import hashlib
import json
import os
import sqlite3
import time
from contextlib import closing
from copy import deepcopy
from email.utils import getaddresses
from pathlib import Path
from zoneinfo import ZoneInfo
from ucon_trailcam_smtp.automatic_receipts import mark_accepted
from ucon_trailcam_smtp.camera_telemetry import latest_camera_observation
from ucon_trailcam_smtp.image_footer import FooterBatch
from ucon_trailcam_smtp.mail_message import mail_heading
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE, camera_subject
from ucon_trailcam_smtp.smtp_transport import SafeSMTPFailure, SMTPSizeLimit, smtp_failure_fields
from ucon_trailcam_smtp.safe_diagnostics import FooterValidationError, error_fields
from ucon_trailcam_smtp.service_download import delivery_hold
from ucon_trailcam_smtp.smtp_retry import retry_due, rollback_unsent, release_unsent, clear_retry, table_exists
from ucon_trailcam_smtp.smtp_size import DEFAULT_MAX_MESSAGE_BYTES, effective_limit, message_bytes, remember_limit
from ucon_trailcam_smtp.smtp_pacing import Pacer, DEFAULT_INTERVAL, validate_interval
from ucon_trailcam_smtp.history_receipts import exclusion, protected, camera_uncertain


class DeliveryError(Exception):
    pass


def ready_rows(db, begin, end, limit, state='downloaded', camera_uid=None, *, for_delivery=False, emit=print):
    if state not in ('downloaded', 'sent'):
        raise DeliveryError('Invalid selection state')
    scope = ' AND camera_uid=?' if camera_uid is not None else ''
    params = (state, begin, end) + ((camera_uid,) if camera_uid is not None else ())
    guard = exclusion(db, 'events') if state=='downloaded' else ''
    if not table_exists(db, 'downloads'):
        eligible = db.execute('SELECT 1 FROM events WHERE state=? '
                              'AND et_utc>=? AND et_utc<?' + scope + guard + ' LIMIT 1', params).fetchone()
        if eligible:
            raise DeliveryError('Missing original receipts')
        return []
    candidates = db.execute('''SELECT e.camera_uid,e.itemid,e.et_utc,e.metadata_json,
                         d.sd_time,d.path,d.sha256,d.size,d.width,d.height
                         FROM events e LEFT JOIN downloads d
                         ON e.camera_uid=d.camera_uid AND e.itemid=d.itemid
                         WHERE e.state=? AND e.et_utc>=? AND e.et_utc<?'''
                      + (' AND e.camera_uid=?' if camera_uid is not None else '')
                      + (exclusion(db,'e') if state=='downloaded' else '')
                      + ' ORDER BY e.et_utc,e.camera_uid,e.itemid', params)
    if not for_delivery:
        return candidates.fetchmany(limit)
    # A held item must not starve later independent images on the camera.
    rows = []
    holds: dict[str, int] = {}
    for row in candidates:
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
            observation=None, timezone=DEFAULT_TIMEZONE, footer=None):
    uid, ident, stamp, raw, sd, path, digest, size, width, height = row
    event = json.loads(raw)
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
        if mode == 'single':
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


def hold_oversize(db, oversize, limit, *, apply, emit):
    if not oversize:
        return
    if apply:
        with db:
            db.execute('BEGIN IMMEDIATE')
            for (uid, ident, stamp, *_), _ in oversize:
                updated = db.execute("UPDATE events SET state='smtp_oversize' WHERE camera_uid=? "
                                     "AND itemid=? AND et_utc=? AND state='downloaded'", (uid, ident, stamp))
                if updated.rowcount != 1:
                    raise DeliveryError('Event changed before SMTP size hold')
    for row, size in oversize:
        emit(f'SMTP size hold: capture_utc={row[2]}; message_bytes={size}; limit_bytes={limit}. Original retained.')


def begin_delivery(db, rows, message_id, route=None):
    uid = rows[0][0]
    if any(row[0] != uid for row in rows):
        raise DeliveryError('Mixed-camera SMTP batch refused')
    with db:
        db.execute('BEGIN IMMEDIATE')
        if camera_uncertain(db, uid):
            raise DeliveryError('Camera has unresolved SMTP outcome')
        db.execute('''CREATE TABLE IF NOT EXISTS deliveries (
            camera_uid TEXT NOT NULL, itemid TEXT NOT NULL,
            message_id TEXT NOT NULL, started_utc INTEGER NOT NULL,
            accepted_utc INTEGER, PRIMARY KEY(camera_uid,itemid))''')
        if route is not None:
            db.execute('''CREATE TABLE IF NOT EXISTS delivery_routes (
                camera_uid TEXT NOT NULL, itemid TEXT NOT NULL,
                route_json TEXT NOT NULL, PRIMARY KEY(camera_uid,itemid))''')
        started = int(time.time())
        for row in rows:
            uid, ident, stamp = row[:3]
            if protected(db,uid,ident):
                raise DeliveryError('Historical receipt blocks automatic delivery')
            if len(row) < 5 or delivery_hold(db, row):
                raise DeliveryError('Original identity or cloud coverage changed before submission')
            cur = db.execute("UPDATE events SET state='uncertain' WHERE camera_uid=? "
                             "AND itemid=? AND et_utc=? AND state='downloaded'", (uid, ident, stamp))
            if cur.rowcount != 1:
                raise DeliveryError('Event state changed before sending')
            db.execute('INSERT INTO deliveries VALUES (?,?,?,?,NULL)',
                       (uid, ident, message_id, started))
            if route is not None:
                db.execute('INSERT INTO delivery_routes VALUES (?,?,?)',
                           (uid, ident, json.dumps(route, ensure_ascii=False)))


def finish_delivery(db, rows):
    with db:
        db.execute('BEGIN IMMEDIATE')
        mark_accepted(db, rows[0][0], ((row[1], row[2]) for row in rows), int(time.time()))


def process(db, rows, *, load_image, build_message, sender, recipient, send=None, emit=print,
            mode='single', route=None, pacer=None, max_message_bytes=DEFAULT_MAX_MESSAGE_BYTES,
            observation=None, timezone=DEFAULT_TIMEZONE, footer_timezone=None):
    if len({row[0] for row in rows}) > 1:
        raise DeliveryError('Mixed-camera SMTP batch refused; select a camera profile')
    if send is not None and rows and (camera_uncertain(db, rows[0][0]) or
            any(protected(db, row[0], row[1]) for row in rows)):
        raise DeliveryError('Unresolved or historical evidence blocks automatic delivery')
    if send is not None and rows and not retry_due(db, rows[0][0], int(time.time())):
        emit('SMTP retry not due; no SMTP connection.')
        return 1
    # Verify the exact bytes attached to the message before any SMTP operation.
    camera_name = route.get('name') if route is not None else None
    if rows:
        observation = latest_camera_observation(db, rows[0][0], observation)
    footer = FooterBatch(footer_timezone)
    prepared = [(row, prepare(row, load_image, build_message, sender, recipient,
                              camera_name=camera_name, observation=observation,
                              timezone=timezone, footer=footer)) for row in rows]
    for row, _ in prepared:
        stamp = dt.datetime.fromtimestamp(row[2], dt.timezone.utc).isoformat()
        emit(f'Original verified: {stamp} | {row[8]}x{row[9]} | {row[7]} bytes')
    limit = effective_limit(db, rows[0][0], route, max_message_bytes) if rows else max_message_bytes
    batches, oversize = message_batches(prepared, mode, camera_name=camera_name, limit=limit,
                                        timezone=timezone)
    hold_oversize(db, oversize, limit, apply=send is not None, emit=emit)
    completed = messages = 0
    emit(f'SMTP plan: mode={mode}, messages={len(batches)}, images={len(prepared)}')
    while batches:
        group, msg = batches.pop(0)
        emit(f'SMTP message: attachments={len(group)}')
        if camera_name is not None:
            emit(f"Subject: {msg['Subject']}")
        if send is None:
            continue
        if pacer is not None and not pacer.reserve():
            emit('SMTP interval not elapsed; remaining originals deferred.')
            break
        # All events belonging to this message transition together.
        message_id, uid = str(msg['Message-ID']), group[0][0]
        begin_delivery(db, group, message_id, footer.route(route, group))
        try:
            send(msg)
        except SMTPSizeLimit as exc:
            with db:
                db.execute('BEGIN IMMEDIATE')
                release_unsent(db, uid, message_id, ((r[1], r[2]) for r in group))
            if not 0 < exc.limit < limit:
                emit('SMTP advertised a size limit inconsistent with local message sizing.')
                return 1
            limit = exc.limit
            remember_limit(db, uid, route, limit)
            pending_ids = {row[1] for batch, _ in batches for row in batch} | {row[1] for row in group}
            batches, oversize = message_batches((item for item in prepared if item[0][1] in pending_ids),
                                                mode, camera_name=camera_name, limit=limit, timezone=timezone)
            hold_oversize(db, oversize, limit, apply=True, emit=emit)
        except SafeSMTPFailure as exc:
            delay = rollback_unsent(db, group, str(msg['Message-ID']), int(time.time()))
            emit(f'SMTP setup failed before submission; {smtp_failure_fields(exc)}; state=downloaded; retry in {delay}s.')
            return 1
        except (Exception, KeyboardInterrupt) as exc:
            emit(f'SMTP outcome uncertain; stage=submission {smtp_failure_fields(exc)}; stopped. Check inbox before manual resolution.')
            return 1
        else:
            try:
                finish_delivery(db, group)
            except (Exception, KeyboardInterrupt) as exc:
                emit(f'SMTP acceptance not committed; stage=receipt_commit {error_fields(exc)}; stopped. Check inbox before manual resolution.')
                return 1
            clear_retry(db, uid)
            completed += len(group)
            messages += 1
            emit(f'SMTP accepted; state=sent: images={len(group)}')
    emit(f'Queue SMTP: verified={len(prepared)}, sent={completed}, messages_sent={messages}; no camera connection.')
    return 0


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
                send = lambda msg: send_message(msg, host, port, security, username, password)
                route = dict(host=host, port=port, security=security, sender=sender,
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
