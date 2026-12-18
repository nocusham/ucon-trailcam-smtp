"""Bounded DL04 delivery trial. Offline preflight by default. Run from a reviewed checkout only."""
import argparse
import asyncio
import fcntl
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from dataclasses import asdict
from importlib.metadata import version
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

from ucon_trailcam_smtp import trailcam_service
from ucon_trailcam_smtp.camera import _p4p
from ucon_trailcam_smtp.history_download import local_original
from ucon_trailcam_smtp.local_credentials import read_secret_values

from . import dl04_delivery as evidence
from . import dl04_pcap as pcap
from . import dl04_record as record
from .dl04_coverage import PHASES
from .dl04_delivery import MIB
from .dl04_field import revision
from .dl04_trial_guard import Mail, interlocks
from .dl04_worker import _REQUESTS


def in_cue(stamp, cue):
    return -2 <= stamp - cue <= 62


class Trial:
    def __init__(self, phase, values, root, profile, alerts, prior=None):
        self.budget = PHASES[phase]
        self.phase, self.values, self.root, self.profile = phase, values, root, profile
        self.uid, self.prior = profile.uid, prior
        self.limits = dict(login=1, devices=self.budget.devices, events=self.budget.cycles,
                           image=len(self.budget.cues), alert=2 if alerts and phase == 'endurance' else 0)
        self.mail = Mail(self)
        self.queries = Counter()
        self.cycle = self.reads = 0
        self.db = self.result = self.failure = None
        self.seen = {}
        self.cues = []
        self.cloud_events_per_cue = []
        self.output = sys.stdout

    def stop(self, stage, *, smtp_failure=None):
        if not self.failure:
            details = dict(cloud_events_per_cue=self.cloud_events_per_cue.copy())
            if smtp_failure is not None:
                details['smtp_failure'] = smtp_failure
            self.failure = dict(stopped=stage, retry=False, **details)
            record.event('stopped', stage=stage, cycle=self.cycle, **details)

    def check(self):
        if self.failure:
            raise ValueError
        try:
            record.check()
        except Exception:
            self.stop('recorder')
            raise

    def credentials(self):
        self.check()
        return self.values['UCON_ACCOUNT'].strip(), self.values['UCON_PASSWORD']

    def client_options(self):
        return {'trust_env': False, 'event_hooks': record.http_hooks(self.request)}

    def request(self, request):
        self.check()
        label = _REQUESTS[request.url.path]
        if (request.url.scheme != 'https' or label in self.current or self.queries[label] >= self.limits[label]
                or label == 'login' and self.cycle != 1):
            self.stop('request_limit')
            raise ValueError
        self.current.add(label)
        self.queries[label] += 1
        record.event(label, cycle=self.cycle)

    def measurements(self):
        return {}  # One fresh meter is attached at each actual selection.

    def allow_download(self):
        self.check()
        return True  # Evaluate the real selection even in a zero-budget restart.

    def begin_cycle(self, cycle):
        self.check()
        if cycle != self.cycle + 1 or cycle > self.budget.cycles:
            raise ValueError
        self.cycle, self.current, self.db = cycle, set(), None
        record.event('worker_begin', cycle=cycle)
        self.check()

    def poll(self, db):
        """One successful intake per cycle. Reject unplanned identities before wake or mail."""
        if self.cycle > 1 and 'events' not in self.current:
            raise ValueError
        self.db = db
        if self.prior:
            if evidence.snapshot(db, self.root, self.uid, 3) != self.prior['state']:
                raise ValueError
            return
        rows = db.execute('SELECT camera_uid,itemid,et_utc,state FROM events ORDER BY et_utc').fetchall()
        # Count distinct queue identities, including late arrivals. Repeated polls
        # can report the same cloud item many times for one movement.
        self.cloud_events_per_cue = [
            sum(uid == self.uid and in_cue(stamp, cue) for uid, _, stamp, _ in rows)
            for cue in self.cues
        ]
        if any(count > 1 for count in self.cloud_events_per_cue):
            self.stop('multiple_cloud_events')
            raise ValueError
        if not len(self.seen) <= len(rows) <= len(self.cues):
            self.stop('unexpected_identity')
            raise ValueError
        for index, (uid, ident, stamp, state) in enumerate(rows):
            if (uid != self.uid or state not in ('pending', 'downloaded', 'sent')
                    or not in_cue(stamp, self.cues[index])):
                self.stop('identity')
                raise ValueError
            if ident not in self.seen:
                if index != len(self.seen) or state != 'pending':
                    raise ValueError
                self.seen[ident] = dict(cue=self.cues[index], visible=int(time.time()), stamp=stamp)
                record.event('queued', cycle=self.cycle, number=index + 1)
            if self.seen[ident]['stamp'] != stamp:
                raise ValueError

    def downloaded(self, db, ident):
        data = self.seen[ident]
        if 'downloaded' in data or not local_original(db, self.uid, ident, data['stamp'], 'downloaded'):
            raise ValueError
        data['downloaded'] = int(time.time())
        record.event('download_checked', cycle=self.cycle, number=self.reads)

    def end_cycle(self, db, cycle, failed):
        self.check()
        if failed or self.db is not db:
            self.stop('cycle')
            raise ValueError
        sent, = db.execute("SELECT COUNT(*) FROM events WHERE state='sent'").fetchone()
        record.event('worker_checked', cycle=cycle, sent=sent, reads=self.reads)
        self.check()
        # Give delayed events the full observation period. Never add a cue
        # to compensate for a movement with no corresponding cloud event.
        cue_due = cycle - 1 in self.budget.cues
        if (cue_due or cycle == self.budget.cycles) and 0 in self.cloud_events_per_cue:
            self.stop('no_cloud_event')
            raise ValueError
        if cue_due:
            if sent != len(self.cues) or not self.queries['events']:
                self.stop('unresolved')
                raise ValueError
            self.cues.append(int(time.time()))
            self.cloud_events_per_cue.append(None)  # No successful poll since this cue yet.
            record.event('motion_cue', cycle=cycle, number=len(self.cues))
            self.check()
            print('One controlled movement now. Do not repeat.', file=self.output, flush=True)
        if cycle == self.budget.cycles:
            expected = 3 if self.prior else len(self.budget.cues)
            if (sent != expected or self.reads != self.limits['image']
                    or self.mail.counts['image'] != self.reads):
                self.stop('incomplete')
                raise ValueError
            state = evidence.snapshot(db, self.root, self.uid, expected)
            if self.prior:
                if self.prior['state'] != state:
                    raise ValueError
            elif len(state['alerts']) != self.mail.counts['alert']:
                raise ValueError
            self.result = state

    async def run(self):
        args = SimpleNamespace(config=self.root / 'config.toml', queue_db=self.root / evidence.QUEUE,
                               output_dir=self.root / 'media', loop=False, cycles=self.budget.cycles, interval=60,
                               download=True, batch_limit=1, send=True,
                               send_alerts=bool(self.limits['alert'] or self.prior and self.prior['alerts']),
                               resume_login=False, cleanup=False)
        record.event('delivery_start', phase=self.phase, port=self.profile.port, alerts=bool(self.limits['alert']))
        try:
            with redirect_stdout(StringIO()), interlocks(self):
                code = await trailcam_service.run(args, monitor=self)
            self.check()
            if code or self.result is None:
                raise ValueError
            record.event('delivery_complete', reads=self.reads, cycles=self.cycle)
            self.check()
            return dict(https=sum(self.queries.values()), image=self.mail.counts['image'],
                        alert=self.mail.counts['alert'])
        except BaseException:
            self.stop('worker')
            raise


@contextmanager
def exclusive():
    path = Path.home() / '.dl04-trial.lock'
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'r+'):
        with pcap.private_file(path):
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield


def preflight(args):
    if (args.phase == 'restart') != bool(args.restart_from):
        raise ValueError
    if (args.send_alerts and args.phase != 'endurance') or (args.send_image and args.phase == 'restart'):
        raise ValueError
    if args.live and (not args.dns_from or args.phase != 'restart' and not args.send_image):
        raise ValueError
    if (not args.secrets_file or not record._private(args.secrets_file.parent)
            or args.secrets_file.resolve() != args.secrets_file):
        raise ValueError
    with pcap.private_file(args.secrets_file):
        pass
    values = read_secret_values({}, path=args.secrets_file)
    _p4p.field(values['DL04_UID'], 20)
    if (not values['UCON_ACCOUNT'].strip() or not values['UCON_PASSWORD']
            or version('p4p-camera-sdk') != '0.1.16' or version('kcp') != '0.1.6'):
        raise ValueError
    prior = evidence.prior(args.restart_from, restart=True) if args.restart_from else None
    if prior and (prior['account'] != evidence.digest(values['UCON_ACCOUNT'].strip().encode())
                  or (args.restart_from / 'restart.used').exists()):
        raise ValueError
    config = evidence.configuration(values, prior['alerts'] if prior else args.send_alerts)
    if prior and prior['config'] != evidence.digest(config):
        raise ValueError
    if args.dns_from:
        evidence.dns_proof(args.dns_from)
        if (args.dns_from / 'probe.used').exists():
            raise ValueError
    with tempfile.TemporaryDirectory(dir=Path.home()) as tmp:
        evidence.profile(Path(tmp), config, new=True)
    return values, config, prior


def ready():
    root = Path(__file__).resolve().parents[1]
    return (record.trial_supported() and Path.cwd() == root and revision() != 'unknown'
            and not subprocess.check_output(['git', 'status', '--porcelain'], timeout=10)
            and shutil.disk_usage(Path.home()).free >= 4096 * MIB)


def execute(args, values, config, prior):
    recorder = record.active()
    if prior and evidence.prior(args.restart_from, restart=True) != prior:
        raise ValueError
    budget = PHASES[args.phase]
    recorder.strict = True
    # Leave room for in-flight traffic, logout and receipt/recorder cleanup.
    recorder.limit = budget.capture_mib * MIB - 256 * 1024
    recorder.deadline = recorder.started + budget.minutes * 60 - 45
    remaining = recorder.deadline - time.monotonic()
    if remaining <= (budget.cycles - 1) * 60 or not recorder.healthy(force=True):
        raise ValueError
    signal.alarm(int(remaining + 45))
    evidence.create(args.dns_from / 'probe.used')
    if prior:
        evidence.create(args.restart_from / 'restart.used')
        root = args.restart_from / 'service'
    else:
        root = record.service_workspace()
    profile = evidence.profile(root, config, new=not prior)
    trial = Trial(args.phase, values, root, profile, args.send_alerts, prior)
    try:
        exchanges = asyncio.run(trial.run())
    except (Exception, KeyboardInterrupt):
        trial.stop('worker')
        print(json.dumps(trial.failure))
        return 1
    proof = dict(phase=args.phase, directory=str(recorder.directory), state=trial.result, exchanges=exchanges,
                 source=str(args.restart_from) if prior else None, observations=trial.seen,
                 config=evidence.digest(config), account=evidence.digest(values['UCON_ACCOUNT'].strip().encode()),
                 alerts=prior['alerts'] if prior else args.send_alerts)
    evidence.create(recorder.directory / evidence.PROOF, json.dumps(proof).encode())
    record.check()
    print(json.dumps(dict(cycles=trial.cycle, reads=trial.reads, exchanges=exchanges,
                          cloud_events_per_cue=trial.cloud_events_per_cue, inbox='unverified')))
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--phase', choices=PHASES)
    mode.add_argument('--review', type=Path)
    parser.add_argument('--inbox', type=Path)
    parser.add_argument('--secrets-file', type=Path)
    parser.add_argument('--dns-from', type=Path)
    parser.add_argument('--restart-from', type=Path)
    parser.add_argument('--send-image', action='store_true')
    parser.add_argument('--send-alerts', action='store_true')
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args(argv)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    stage = 'preflight'
    try:
        if args.review:
            stage = 'inbox_review'
            if (not args.inbox or args.live or args.send_image or args.send_alerts or args.dns_from
                    or args.restart_from or args.secrets_file):
                raise ValueError
            print(json.dumps(evidence.check_inbox(args.review, args.inbox)))
            return 0
        if args.inbox:
            raise ValueError
        if args.live and not record.isolated():
            return record.launch('dl04_endurance', argv)
        if args.live:
            signal.alarm(PHASES[args.phase].minutes * 60)
        values, config, prior = preflight(args)
        supported = ready()
        pairing = values['DL04_TEST_SECURITY'], int(values['DL04_TEST_PORT'])
        port_warning = pairing in (('starttls', 465), ('tls', 587))
        print(json.dumps(dict(phase=args.phase, network=False, environment_ready=supported,
                              smtp_port_warning=port_warning,
                              limits=asdict(PHASES[args.phase]), image=args.send_image, alerts=args.send_alerts)))
        if not args.live:
            return 0
        if not supported:
            raise ValueError
        with exclusive():
            if port_warning:
                print('Unusual SMTP security and port combination. Check provider settings before starting.')
            print('Confirm exclusive account use. Login can displace an app session.')
            if not prior:
                print('One wake per planned motion may use mobile data and take a photo. Test mail enabled.')
            if input('Type START only for the separately approved phase and routes. ').strip() != 'START':
                return 1
            stage = 'trial'
            return execute(args, values, config, prior)
    except (Exception, KeyboardInterrupt):
        print(json.dumps({'stopped': stage, 'retry': False}))
        return 1
    finally:
        logging.disable(previous)


if __name__ == '__main__':
    raise SystemExit(main())
