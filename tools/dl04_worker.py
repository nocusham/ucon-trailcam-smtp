"""Record three cycles of the real worker in fresh state. No SMTP or unbounded loop."""
import argparse
import asyncio
import json
import logging
from contextlib import redirect_stdout
from dataclasses import asdict
from importlib.metadata import version
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from ucon_trailcam_smtp import trailcam_service
from ucon_trailcam_smtp.camera import _p4p
from ucon_trailcam_smtp.camera.dl04_discovery import DirectoryEvidence
from ucon_trailcam_smtp.camera.dl04_metrics import Meter
from ucon_trailcam_smtp.history_download import local_original
from ucon_trailcam_smtp.local_credentials import read_secret_values
from ucon_trailcam_smtp.queue_smtp import ready_rows
from ucon_trailcam_smtp.smtp_retry import table_exists

from . import dl04_record as record
from .dl04_service import _profile

_CYCLES = 3
_INTERVAL = 30
_REQUESTS = {'/api/v3/login': 'login', '/api/v2/user/device_list': 'devices',
             '/api/user/qry/cloudvideo/list/v2': 'events'}


class Trial:
    """One account window, one native camera, at most one directory lookup and relay workflow."""

    def __init__(self, values: dict):
        self._account = values['UCON_ACCOUNT'].strip(), values['UCON_PASSWORD']
        self.uid = values['DL04_UID']
        self.meter = Meter(guard=record.check, notify=lambda label: record.event(label, 'native', 1))
        self.directory = DirectoryEvidence()
        self.cycle = 0
        self.requests: set[tuple[int, str]] = set()
        self.boundary: int | None = None
        self.snapshots: list[dict] = []

    def credentials(self):
        record.check()
        return self._account

    def client_options(self):
        return {'trust_env': False, 'event_hooks': {'request': [self.request], 'response': [self.reply]}}

    async def request(self, request):
        label = _REQUESTS[request.url.path]
        key = self.cycle, label
        if self.boundary is not None or key in self.requests or (label == 'login' and self.cycle != 1):
            raise ValueError
        self.requests.add(key)
        record.event(label, 'native', 1, cycle=self.cycle)
        self.boundary = record.request_boundary()

    async def reply(self, response):
        if self.boundary is None:
            raise ValueError
        record.check_https(self.boundary)
        self.boundary = None
        record.event('worker_http_reply', 'native', 1, cycle=self.cycle)
        record.check()

    def measurements(self):
        return {'meter': self.meter, 'directory': self.directory}

    def allow_download(self) -> bool:
        # Keep polling after the first successful download, even if a wake creates another event.
        return 'directory_dns' not in self.meter.data.at_ms and not self.meter.data.relay_udp.sent

    def begin_cycle(self, cycle: int) -> None:
        if cycle != self.cycle + 1 or cycle > _CYCLES:
            raise ValueError
        self.cycle = cycle
        record.event('worker_begin', 'native', 1, cycle=cycle)
        record.check()

    def end_cycle(self, db, cycle: int, failed: int) -> None:
        record.check()
        if failed:
            raise ValueError
        rows = db.execute('SELECT camera_uid,itemid,et_utc,state FROM events').fetchall()
        checked = 0
        for uid, ident, stamp, state in rows:
            if uid != self.uid or state not in ('pending', 'downloaded'):
                raise ValueError
            if state == 'downloaded':
                if local_original(db, uid, ident, stamp, state) is None:
                    raise ValueError
                checked += 1
        if checked != int('verified' in self.meter.data.at_ms) or (checked and
                'local_closed' not in self.meter.data.at_ms):
            raise ValueError
        for table in ('download_attempts', 'deliveries'):
            if table_exists(db, table) and db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
                raise ValueError
        eligible = ready_rows(db, 0, 2**32, 1, camera_uid=self.uid, for_delivery=True, emit=lambda _: None)
        status = {'cycle': cycle, 'events': len(rows), 'receipts': checked, 'eligible': len(eligible)}
        record.event('worker_checked', 'native', 1, **status)
        record.check()
        self.snapshots.append(status)


async def exercise(values: dict, zone: str, download: bool) -> dict:
    root = record.service_workspace()
    trial = Trial(values)
    profile = _profile(root, trial.uid, zone)
    if profile.reader != 'native' or profile.uid != trial.uid:
        raise ValueError
    args = SimpleNamespace(config=root / 'config.toml', queue_db=root / 'queue.sqlite3',
                           output_dir=root / 'media', loop=False, cycles=_CYCLES, interval=_INTERVAL,
                           download=download, batch_limit=1, send=False, send_alerts=False,
                           resume_login=False, cleanup=False)
    trial.meter.mark('account')
    try:
        record.check()
        # The worker may log detailed health and event information. Emit only checked totals.
        with redirect_stdout(StringIO()):
            if await trailcam_service.run(args, monitor=trial) or len(trial.snapshots) != _CYCLES:
                raise ValueError
    finally:
        trial.meter.mark('end')
        record.attempt({'measurements': asdict(trial.meter.data), 'directory': asdict(trial.directory)})
    record.check()
    wake = trial.meter.data.by_phase.get('wake')
    return {'cycles': trial.snapshots, 'wakes': wake.sent if wake else 0, 'smtp': False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--secrets-file', type=Path, required=True)
    parser.add_argument('--zone', required=True)
    parser.add_argument('--download-one', action='store_true', help='Allow one new native original.')
    parser.add_argument('--live', action='store_true', help='Require private recording and confirmation.')
    args = parser.parse_args(argv)
    if args.live and not record.isolated():
        return record.launch('dl04_worker', argv)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    stage = 'preflight'
    try:
        values = read_secret_values({}, path=args.secrets_file)
        _p4p.field(values['DL04_UID'], 20)
        ZoneInfo(args.zone)
        if (not values['UCON_ACCOUNT'].strip() or not values['UCON_PASSWORD']
                or version('p4p-camera-sdk') != '0.1.16'):
            raise ValueError
        print(json.dumps({'preflight': 'ok', 'network': False, 'cycles': _CYCLES, 'interval': _INTERVAL,
                              'download_one': args.download_one, 'smtp': False}))
        if not args.live:
            return 0
        print('Confirm exclusive account access for three cycles. Login may invalidate sessions.')
        if args.download_one:
            print('One wake workflow may use mobile data and trigger a photo. No retry.')
        if input('Type START to proceed, or press Enter to cancel. ').strip() != 'START':
            return 1
        stage = 'worker'
        print(json.dumps(asyncio.run(exercise(values, args.zone, args.download_one))))
        return 0
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - conceal credentials, files and account evidence
        print(json.dumps({'stopped': stage, 'retry': False}))
        return 1
    finally:
        logging.disable(previous)


if __name__ == '__main__':
    raise SystemExit(main())
