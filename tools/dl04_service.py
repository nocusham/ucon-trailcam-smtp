"""One recorded native DL04 service download into fresh private state. No SMTP."""
import argparse
import asyncio
import json
import logging
import os
import time
from contextlib import closing
from dataclasses import asdict
from functools import partial
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import httpx

from ucon_trailcam_smtp.camera.dl04_discovery import DirectoryEvidence
from ucon_trailcam_smtp.camera.dl04_metrics import Meter
from ucon_trailcam_smtp.camera_selection import select_device
from ucon_trailcam_smtp.camera_smtp import load_profiles
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.download_retry import RetryPolicy, init_retry
from ucon_trailcam_smtp.event_queue import ingest_events, open_queue
from ucon_trailcam_smtp.health_alerts import AlertSettings
from ucon_trailcam_smtp.history import collect_preview, local_events
from ucon_trailcam_smtp.history_download import (
    export_history,
    local_original,
    read_original,
)
from ucon_trailcam_smtp.local_credentials import read_secret_values
from ucon_trailcam_smtp.native_download import read_native, receipt
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.service_download import plan_download
from ucon_trailcam_smtp.trailcam_service import download_one

from . import dl04_record as record
from .dl04_field import read_run
from .dl04_original import Target, target


def _profile(root: Path, uid: str, zone: str):
    config = root / 'config.toml'
    with os.fdopen(os.open(config, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'w') as stream:
        stream.write(f'''[[cameras]]
name = "fixture"
uid = {json.dumps(uid)}
[cameras.download]
reader = "native"
camera_timezone = {json.dumps(zone)}
batch_limit = 1
[[cameras.smtp_routes]]
name = "primary"
host = "example.invalid"
from = "a@example.invalid"
to = "b@example.invalid"
''')
    profile, = load_profiles(config)
    return profile


async def _exercise(root: Path, values: dict, selected: Target, zone: str, mode: str, meter: Meter,
                    directory: DirectoryEvidence) -> None:
    from ucon_trailcam_smtp.cloud_api import discover_devices, list_cloud_events

    uid = values['DL04_UID']
    profile = _profile(root, uid, zone)
    queue = root / 'queue.sqlite3'
    args = SimpleNamespace(queue_db=queue, output_dir=root / 'media', batch_limit=1)
    stamp = selected.capture
    begin, end = stamp - 4, stamp + 5

    def guard(request):
        phase = {'/api/v3/login': 'login', '/api/v2/user/device_list': 'devices',
                 '/api/user/qry/cloudvideo/list/v2': 'events'}[request.url.path]
        if phase in meter.data.at_ms:
            raise ValueError
        meter.mark(phase)

    with batch_lock(queue, create=True), closing(open_queue(queue)) as db:
        init_intake(db, [uid], int(time.time()))
        init_retry(db)
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, trust_env=False,
                                     event_hooks=record.http_hooks(guard)) as client:
            record.check()
            headers, devices = await discover_devices(client, values['UCON_ACCOUNT'].strip(), values['UCON_PASSWORD'])
            device = select_device(devices, uid=uid)
            meter.mark('selected')
            _, local, remote = await collect_preview(
                db, uid, begin, end, lambda u, b, e: list_cloud_events(client, headers, u, b, e),
                emit=lambda _: None, include_events=True)
        record.check()
        # A single live cloud identity must corroborate the frozen target before any wake.
        (ident, (observed, raw)), = remote.items()
        if local or observed != stamp:
            raise ValueError
        if mode == 'automatic':
            ingest_events(queue, uid, [dict(json.loads(raw), uid=uid)], routes=profile.selected())
            if await download_one(db, args, profile, devices, RetryPolicy(), AlertSettings(),
                                  meter=meter, directory=directory):
                raise ValueError
            local = local_events(db, uid, begin, end)
            if (local != {ident: (stamp, 'downloaded')} or plan_download(db, uid, int(time.time()), 1)
                    or db.execute('SELECT 1 FROM download_attempts').fetchone()):
                raise ValueError
            card = selected.card
            if local_original(db, uid, ident, stamp, 'downloaded') != (
                    card.recording.start_time, card.filename, card.data, receipt(card)):
                raise ValueError
            meter.mark('receipt_checked')
        # Automatic mode must reuse the receipt. A second binding is never authorized.
        async def refuse(*_):
            raise ValueError
        reader = refuse if mode == 'automatic' else partial(read_native, profile, device,
                                                            meter=meter, directory=directory)
        if await export_history(db, uid, local, remote, root / 'exports', 1,
                                native_read=reader, emit=lambda _: None):
            raise ValueError
        manifest, = (root / 'exports').glob('*/manifest.jsonl')
        row = json.loads(manifest.read_text())
        path = manifest.parent / row['file']
        data, details = read_original(path)
        card = selected.card
        if (row['source'] != ('local' if mode == 'automatic' else 'sd') or row['itemid'] != ident
                or row['camera_uid'] != uid or row['et_utc'] != stamp or row['sd_time'] != card.recording.start_time
                or tuple(row[k] for k in ('sha256', 'size', 'width', 'height')) != details
                or data != card.data or path.name != card.filename or details != receipt(card)
                or local_events(db, uid, begin, end) != local):
            raise ValueError
        meter.mark('export_checked')
        record.check()


async def run(values: dict, selected: Target, zone: str, mode: str) -> None:
    root = record.service_workspace()
    directory = DirectoryEvidence()
    meter = Meter(guard=record.check, notify=lambda label: record.event(label, 'native', 1))
    meter.mark('account')
    try:
        await _exercise(root, values, selected, zone, mode, meter, directory)
    finally:
        meter.mark('end')
        record.attempt({'measurements': asdict(meter.data), 'directory': asdict(directory)})
    at = meter.data.at_ms
    print(json.dumps({'mode': mode, 'verified': True, 'local_closed': 'local_closed' in at,
                      'receipt_checked': 'receipt_checked' in at, 'export_matches_card': True,
                      'remote_release_confirmed': False, 'blocks': meter.data.blocks, 'smtp': False}))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--secrets-file', type=Path, required=True)
    parser.add_argument('--field-run', type=Path, required=True)
    parser.add_argument('--sd-copy', type=Path, required=True)
    parser.add_argument('--zone', required=True)
    parser.add_argument('--mode', choices=('automatic', 'history'), required=True)
    parser.add_argument('--sample', type=int, choices=(1, 2), default=1,
                        help='Select the first or second motion sample in time order. Never retry another.')
    parser.add_argument('--live', action='store_true', help='Record one authorized read after confirmation.')
    args = parser.parse_args(argv)
    if args.live and not record.isolated():
        return record.launch('dl04_service', argv)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    stage = 'preflight'
    try:
        from ucon_trailcam_smtp.camera import _p4p

        values = read_secret_values({}, path=args.secrets_file)
        _p4p.field(values['DL04_UID'], 20)
        if (not values['UCON_ACCOUNT'].strip() or not values['UCON_PASSWORD']
                or version('kcp') != '0.1.6'):
            raise ValueError
        chosen = target(read_run(args.field_run), args.sd_copy, ZoneInfo(args.zone), False, sample=args.sample)
        if any(abs(other - chosen.capture) <= 4 for other in chosen.others):
            raise ValueError
        print(json.dumps({'preflight': 'ok', 'mode': args.mode, 'sample': args.sample,
                          'network': False, 'card_checked': True}))
        if not args.live:
            return 0
        print('Confirm exclusive account use, the same authorized DL04 and card, and one wake workflow.')
        print('Login can invalidate sessions. A wake can create a photo and use data. No SMTP or retry.')
        if input('Type START to proceed, or press Enter to cancel. ').strip() != 'START':
            return 1
        stage = 'recorded_read'
        asyncio.run(run(values, chosen, args.zone, args.mode))
        return 0
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - conceal private device and file details
        print(json.dumps({'stopped': stage, 'retry': False}))
        return 1
    finally:
        logging.disable(previous)


if __name__ == '__main__':
    raise SystemExit(main())
