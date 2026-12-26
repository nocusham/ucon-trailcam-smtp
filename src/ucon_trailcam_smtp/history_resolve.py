"""Offline inspection and whole-message resolution of SMTP outcomes."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import time
import tomllib

from ucon_trailcam_smtp.queue_schema import validate
from ucon_trailcam_smtp.media_retention import parse_retention, capture_cutoff

from ucon_trailcam_smtp.camera_smtp import load_profiles
from ucon_trailcam_smtp import automatic_receipts, history_receipts
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.safe_diagnostics import error_fields


def message_id_valid(value):
    # Generated Message-IDs are printable ASCII without whitespace.
    return (isinstance(value,str) and 3<=len(value)<=998
            and value.startswith('<') and value.endswith('>')
            and all(33<=ord(c)<=126 for c in value))


def show(kind, group, emit):
    route = json.loads(group.route_json) if group.route_json is not None else {}
    # Only the saved route, never current credentials or raw receipt JSON.
    host = json.dumps(route.get('host') if isinstance(route.get('host'),str) else None)
    recipient = json.dumps(route.get('recipient') if isinstance(route.get('recipient'),str) else None)
    emit(f'{kind.capitalize()} Message-ID: {json.dumps(group.message_id)}')
    emit(f'  Route: {group.route_name}')
    emit(f'  SMTP host: {host}; recipient: {recipient}')
    emit(f'  Started UTC (Unix seconds): {group.started_utc}; images={len(group.items)}')
    emit('  Capture UTC (Unix seconds): '+', '.join(str(stamp) for _,stamp in group.items))


def run(args, *, emit=print, now=None):
    profiles = load_profiles(args.config, offline=True)
    # Resolution is local maintenance; disabled cameras can still have evidence.
    matches = [p for p in profiles if p.name==args.camera]
    if len(matches)!=1:
        emit('Unknown or ambiguous configured camera.')
        return 1
    uid = matches[0].queue_key
    mode = 'rw' if args.decision else 'ro'
    with batch_lock(args.queue_db), closing(sqlite3.connect(
            args.queue_db.resolve().as_uri()+'?mode='+mode,uri=True)) as db:
        validate(db)
        name = getattr(args, 'route', None)
        automatic, = db.execute("SELECT count(*) FROM event_routes WHERE camera_uid=? "
                                "AND state='uncertain' AND (? IS NULL OR route_name=?)",
                                (uid, name, name)).fetchone()
        groups = [(kind, group) for kind, receipts in (
            ('automatic', automatic_receipts), ('historical', history_receipts))
                  for group in receipts.list_uncertain(db, uid, name)]
        historical = sum(kind == 'historical' for kind, _ in groups)
        automatic_identified = sum(len(group.items) for kind, group in groups if kind == 'automatic')
        emit(f'Camera: {args.camera}; historical unresolved messages={historical}; '
             f'automatic unresolved events={automatic}.')
        if automatic != automatic_identified:
            emit('Some automatic events lack consistent message evidence; inspect the queue before changing it.')
        if not args.decision:
            for kind, group in groups:
                if args.kind is None or args.kind == kind:
                    show(kind, group, emit)
            emit('Inspection only. Keep this output private; it includes message IDs and saved destinations.')
            return 0
        selected = [(kind, group) for kind, group in groups if group.message_id == args.message_id
                    and args.kind in (None, kind)]
        if len(selected)!=1:
            emit('Select one unresolved Message-ID. Use --kind or --route to disambiguate.')
            return 1
        kind, group = selected[0]
        show(kind, group, emit)
        if args.decision=='accepted':
            emit('Confirm only with evidence that the SMTP server accepted this entire message.')
        else:
            emit('Confirm only with positive evidence that SMTP did not accept this entire message.')
            emit('Absence from an inbox is NOT evidence of non-acceptance. A later send may duplicate mail.')
        if not sys.stdin.isatty():
            emit('Resolution requires an interactive terminal. No change made.')
            return 1
        token = args.decision+' '+group.message_id
        emit('Type the following exact confirmation, or cancel:')
        emit(token)
        try:
            answer = input('Confirmation: ')
        except EOFError:
            emit('Cancelled. No change made.')
            return 1
        if answer!=token:
            emit('Cancelled. No change made.')
            return 1
        when = int(time.time()) if now is None else now
        if kind == 'automatic':
            try:
                evidence = input('Evidence reference (no secrets): ').strip()
            except EOFError:
                emit('Cancelled. No change made.')
                return 1
            if not evidence or len(evidence) > 512 or not evidence.isprintable():
                emit('Enter a printable evidence reference of 1–512 characters.')
                return 1
            with args.config.open('rb') as source:
                days = parse_retention(tomllib.load(source).get('retention')).automatic_days
            count = automatic_receipts.resolve_uncertain(db, group, args.decision, when, evidence,
                                                          cutoff=capture_cutoff(when, days))
        else:
            count = history_receipts.resolve_uncertain(db, group, args.decision, when)
        emit(f'{kind.capitalize()} resolution committed: decision={args.decision}; images={count}. '
             'No SMTP or file deletion performed.')
        if history_receipts.camera_uncertain(db, uid):
            emit('Camera still has unresolved delivery evidence.')
        return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False,
        epilog='Stop the service and other queue writers first. Offline operation.')
    parser.add_argument('--config',required=True,type=Path)
    parser.add_argument('--queue-db',required=True,type=Path)
    parser.add_argument('--camera',required=True,help='Configured camera alias (including disabled cameras)')
    parser.add_argument('--route', help='Filter by saved route name, including removed routes')
    parser.add_argument('--message-id',help='Exact Message-ID from inspection; quote it in the shell')
    parser.add_argument('--kind', choices=('automatic', 'historical'), help='Restrict to one sender')
    parser.add_argument('--decision',choices=('accepted','not-submitted'),
                        help='Explicit operator decision; requires interactive confirmation')
    args = parser.parse_args(argv)
    if (args.message_id is None)!=(args.decision is None):
        parser.error('--message-id and --decision must be supplied together')
    if args.message_id is not None and not message_id_valid(args.message_id):
        parser.error('Invalid Message-ID format')
    try:
        return run(args)
    except KeyboardInterrupt:
        print('Resolution interrupted. Inspect the persisted state again before another decision.')
        return 130
    except BlockingIOError:
        print('Queue lock unavailable. Stop the service and all other queue writers.')
        return 1
    except Exception as exc:
        print(f'Resolution stopped; {error_fields(exc)}. Inspect persisted state before retrying.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
