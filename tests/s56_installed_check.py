"""*Only* for the offline acceptance of a fresh, verified disposable installation."""
import datetime as dt
import hashlib
import json
import os
import random
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import nullcontext
from email import policy
from pathlib import Path
from types import SimpleNamespace


B = 1796893200
S = B + 3600
UID = 'synthetic-dl04'
LABELS = ('E1', 'E2', 'E3', 'E4')
INSTALL = Path(sys.prefix).resolve().parent
FIXTURE = INSTALL / '.s56-fixture'
CONFIG = INSTALL / 'config/config.toml'
SECRET = INSTALL / 'config/.env'
QUEUE = INSTALL / 'data/events.sqlite3'
SITE = Path(__import__('ucon_trailcam_smtp').__file__).resolve().parents[1]
SINGLE = '''[retention]
enabled = false
[smtp_pacing]
interval_seconds = 30
[[cameras]]
name = "dl04"
uid = "synthetic-dl04"
[cameras.smtp]
host = "test.example.invalid"
port = 465
security = "tls"
from = "a@example.invalid"
to = "b@example.invalid"
username = "synthetic-smtp"
password_env = "TEST_SMTP_PASSWORD"
mode = "single"
limit = 1
'''
GROUP = SINGLE.replace('"single"', '"grouped"').replace('limit = 1', 'limit = 3')
_HOOK_ACTIVE = False


def install_offline_hook():
    global _HOOK_ACTIVE
    if _HOOK_ACTIVE or os.environ.get('UCON_SECRETS_FILE') != str(SECRET) or not FIXTURE.is_dir():
        return
    _HOOK_ACTIVE = True

    def blocked(*_a, **_kw):
        raise AssertionError('Network forbidden in S5.6 fixture')

    socket.socket.connect = socket.socket.connect_ex = socket.create_connection = socket.getaddrinfo = blocked
    socket.socket.sendto = blocked
    assert not {'PYTHONPATH', 'PYTHONHOME', 'UCON_PASSWORD', 'TEST_SMTP_PASSWORD'} & os.environ.keys()
    from ucon_trailcam_smtp import cloud_api, h4_download, h4_events, sdk_relay

    for module in (cloud_api, h4_download, h4_events, sdk_relay):
        assert Path(module.__file__).resolve().is_relative_to(INSTALL / '.venv')
    clock = FIXTURE / 'clock'
    time.time = lambda: int(clock.read_text())
    time.time_ns = lambda: time.time() * 1_000_000_000
    settings = json.loads((FIXTURE / 'scenario.json').read_text())

    def record(event):
        with (FIXTURE / 'trace').open('a') as stream:
            stream.write(event + '\n')

    worker = sys.argv[0] == str(INSTALL / '.venv/bin/ucon-trailcam-smtp')
    if worker:
        record('resolver' if 'resolve' in sys.argv else 'worker')
    elif '--evidence' in sys.argv:
        assert sys.flags.isolated
        record('cloud')
    elif Path(sys.argv[0]).name == 's56-kontrolle.py':
        assert sys.flags.isolated

    async def discover(_client, account, password):
        assert (account, password) == ('synthetic-account', 'synthetic-ubia-key')
        return {}, [{'device_uid': UID, 'device_pwd': 'synthetic-relay'}]

    async def events(_client, _headers, uid, begin, end):
        record('ubia-request')
        now = time.time() - B
        entries = [('E1', 120, 180, 4000), ('E2', 240, 300, 4000), ('E3', 360, 1920, 4000),
                   ('E4', 480, 1410, 1410)]
        items = [dict(uid=uid, itemid=label, type=1, et_utc=B + taken)
                 for label, taken, first, last in entries
                 if first <= now <= last and begin <= B + taken <= end and label != settings['missing']]
        if now == B + 1410 and begin <= B + 480 <= end:
            items.append(dict(uid=uid, itemid='missing-timestamp', type=1))
        return {'items': items}

    cloud_api.discover_devices = discover
    cloud_api.list_cloud_events = events

    class Relay:
        def __init__(self, uid, password):
            assert (uid, password) == (UID, 'synthetic-relay')
            self.stage_notes = []

        def __enter__(self):
            record('relay')
            return self

        def __exit__(self, *_):
            return False

    def list_sd(_session, begin, end, *, flow):
        assert flow == 'app'
        return [SimpleNamespace(start_time=B + i * 120, event_type=4, length=65535)
                for i in range(1, 5) if begin <= B + i * 120 <= end]

    def download(_session, event, _channel, path, *, preserve_filename, require_native_filename):
        assert preserve_filename and require_native_filename
        which = (event.start_time - B) // 120
        shutil.copyfile(FIXTURE / f'E{which}.jpg', path)
        record(f'download-E{which}')
        return path

    sdk_relay.DiagnosticRelay, sdk_relay.relay_compat = Relay, nullcontext
    h4_events.list_events_staged, h4_download.download_photo = list_sd, download

    class SMTP:
        def __init__(self, host, port, *, timeout, context=None):
            assert (host, port, timeout) == ('test.example.invalid', 465, 30)
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
            self.esmtp_features = {'size': '100000'}
            record('smtp-connect' if worker else 'smtp-probe')

        def ehlo(self):
            return 250, b'synthetic EHLO'

        def ehlo_or_helo_if_needed(self):
            return self.ehlo()

        def login(self, username, secret):
            assert (username, secret) == ('synthetic-smtp', 'synthetic-smtp-key')

        def send_message(self, message):
            assert worker
            count = len(list(message.iter_attachments()))
            record(f'data-{count}')
            if settings['uncertain'] and count == 2:
                raise TimeoutError('synthetic response lost')
            number = len(list(FIXTURE.glob('wire-*.eml'))) + 1
            (FIXTURE / f'wire-{number}.eml').write_bytes(message.as_bytes(policy=policy.SMTP))
            clock.write_text(str(time.time() + settings['duration']))
            return {}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    smtplib.SMTP_SSL = SMTP


def put_json(path, data):
    path.write_text(json.dumps(data))
    path.chmod(0o600)


class InstalledFlow(unittest.TestCase):
    def setUp(self):
        from PIL import Image

        QUEUE.unlink(missing_ok=True)
        (FIXTURE / 'trace').write_text('')
        for path in FIXTURE.glob('wire-*.eml'):
            path.unlink()
        self.time(B)
        self.scenario()
        self.private = Path(tempfile.mkdtemp(prefix='s56-fixture-', dir=INSTALL))
        self.addCleanup(shutil.rmtree, self.private)
        (self.private / 'postfach').mkdir()
        for name in ('candidate.json', 's56-kontrolle.py', 's56_ablauf.sh', 's56_ubia.py'):
            shutil.copyfile(INPUTS / name, self.private / name)
        SECRET.write_text('UCON_ACCOUNT=synthetic-account\nUCON_PASSWORD=synthetic-ubia-key\n'
                          'TEST_SMTP_PASSWORD=synthetic-smtp-key\n')
        CONFIG.write_text(SINGLE)
        refs = []
        for i, label in enumerate(LABELS, 1):
            data = random.Random(4200 + i).randbytes(128 * 96 * 3)
            Image.frombytes('RGB', (128, 96), data).save(FIXTURE / f'{label}.jpg', 'JPEG', quality=85)
            refs.append(dict(alias=label, tolerance_seconds=5, confirmation='independent-fixture',
                             taken_utc=dt.datetime.fromtimestamp(B + i * 120, dt.UTC).strftime('%Y-%m-%dT%H:%M:%SZ')))
        put_json(self.private / 'references.json', refs)
        put_json(self.private / 'cloud-release.json', dict(window_id='cloud', start_utc=B, end_utc=B + 2100,
                 config_sha256=hashlib.sha256(CONFIG.read_bytes()).hexdigest()))
        self.run_shell('s56_control', 'cloud-init')

    def run_shell(self, *args, status=0, contains=''):
        env = dict(os.environ, PYTHONPATH='/nonexistent/fixture-poison', PYTHONHOME='/nonexistent/fixture-python',
                   UCON_SECRETS_FILE='/nonexistent/fixture-credentials', UCON_PASSWORD='wrong',
                   TEST_SMTP_PASSWORD='wrong')
        shell = '''umask 077
INSTALL="$1"
PRIV="$2"
CAMERA=dl04
source "$PRIV/s56_ablauf.sh"
shift 2
"$@"
'''
        result = subprocess.run(['bash', '-c', shell, 'fixture', str(INSTALL), str(self.private), *args],
                                env=env, capture_output=True, text=True, timeout=30)
        out = result.stdout + result.stderr
        self.assertEqual(result.returncode, status, out)
        self.assertIn(contains, out)
        return result.stdout.strip()

    def counts(self):
        return (FIXTURE / 'trace').read_text().splitlines()

    def stopped(self, *args, status=1, contains=''):
        before = self.counts()
        self.run_shell(*args, status=status, contains=contains)
        self.assertEqual(self.counts(), before)

    def time(self, timestamp):
        (FIXTURE / 'clock').write_text(str(timestamp))

    def scenario(self, *, duration=1, uncertain=False, missing=None):
        put_json(FIXTURE / 'scenario.json', dict(duration=duration, uncertain=uncertain, missing=missing))

    def cloud(self, *, complete=True):
        for slot, offset in zip(('B', 'P1', 'P2', 'P3', 'P4', 'P5'), (0, 180, 300, 420, 540, 780)):
            self.time(B + offset)
            self.run_shell('s56_cloud', slot, contains='Beleg gebunden')
        self.time(B + 1410)
        self.run_shell('s56_cloud', 'C', status=1, contains='C · Beleg gebunden · error')
        taking = json.loads(self.run_shell('s56_control', 'assess'))
        self.assertEqual([row['status'] for row in taking], ['observed', 'observed', 'open', 'observed'])
        self.time(B + 1440)
        self.stopped('s56_cloud', 'R', contains='Backoff')
        self.time(B + 1920)
        self.run_shell('s56_cloud', 'R', contains='R · Beleg gebunden · ok')
        if complete:
            self.run_shell('s56_control', 'match')
            bound = json.loads((self.private / 'zuordnung.json').read_text())['photos']
            self.assertEqual([bound[label]['itemid'] for label in LABELS], list(LABELS))
        else:
            self.assertEqual(json.loads(self.run_shell('s56_control', 'assess'))[2]['status'], 'not_observed')
            self.stopped('s56_control', 'match', contains='unvollständig')

    def export_eml(self):
        for path in FIXTURE.glob('wire-*.eml'):
            target = self.private / 'postfach' / path.name
            shutil.copyfile(path, target)
            target.chmod(0o600)

    def worker_setup(self):
        current = self.run_shell('s56_control', 'route')
        CONFIG.write_text(GROUP)
        grouped = self.run_shell('s56_control', 'route')
        CONFIG.write_text(SINGLE)
        put_json(self.private / 'service-release.json', dict(window_id='service', start_utc=S, end_utc=S+2700,
                 routes=dict(single=current, grouped=grouped)))
        self.time(S)
        self.run_shell('s56_worker', 'D1', contains='E1=downloaded')
        self.time(S + 150)
        self.run_shell('s56_probe', 'single', contains='TLS und EHLO bestätigt')
        self.time(S + 240)
        self.run_shell('s56_worker', 'S1', status=3, contains='S1 · E1 · SMTP angenommen')
        self.time(S + 630)
        self.stopped('s56_worker', 'D234', status=3, contains='WARTEN')
        self.export_eml()
        self.run_shell('s56_control', 'post', 'S1', contains='Postfachnachweis bestätigt')
        self.run_shell('s56_worker', 'D234', contains='E4=downloaded')
        CONFIG.write_text(GROUP)
        result = self.run_shell('s56_control', 'plan')
        limit = re.search(r'max_message_bytes = (\d+)', result)[1]
        CONFIG.write_text(GROUP + f'max_message_bytes = {limit}\n')
        self.time(S + 960)
        self.run_shell('s56_probe', 'grouped', contains='TLS und EHLO bestätigt')

    def complete(self, slow):
        self.cloud()
        self.worker_setup()
        self.time(S + 2700 - 239)
        self.stopped('s56_worker', 'G1', contains='Restzeit für 240 Sekunden')
        self.time(S + 1080)
        self.scenario(duration=31 if slow else 1)
        self.run_shell('s56_worker', 'G1', status=3, contains='E4=sent' if slow else 'E4=downloaded')
        if not slow:
            self.time(S + 1500)
            self.stopped('s56_worker', 'G2', status=3, contains='WARTEN')
        self.export_eml()
        self.run_shell('s56_control', 'post', 'G1')
        if not slow:
            self.time(S + 1109)
            self.stopped('s56_worker', 'G2', contains='Pacing')
            self.time(S + 1500)
            self.run_shell('s56_worker', 'G2', status=3, contains='M2 · E4 · SMTP angenommen')
            self.export_eml()
            self.run_shell('s56_control', 'post', 'G2')
        else:
            self.stopped('s56_worker', 'G2', contains='Ereigniszustand')
        self.time(S + 1980)
        self.run_shell('s56_worker', 'W', contains='Wiederanlauf bestätigt')
        trace = self.counts()
        self.assertEqual(trace.count('cloud') + trace.count('worker'), 13 if slow else 14)
        self.assertEqual((trace.count('smtp-probe'), trace.count('smtp-connect')), (2, 3))
        self.assertEqual([line for line in trace if line.startswith('data-')], ['data-1', 'data-2', 'data-1'])
        self.assertEqual([line for line in trace if line.startswith('download-')], [f'download-{label}' for label in LABELS])
        photos = json.loads((self.private / 'nachweise.json').read_text())
        self.assertTrue(all(row['sha256'] == row['inbox_sha256'] for row in photos.values()))
        self.assertEqual(photos['E2']['message_id'], photos['E3']['message_id'])
        self.assertEqual(len({row['message_id'] for row in photos.values()}), 3)
        print(f'Nachweis · {"langsam" if slow else "schnell"} · {13 if slow else 14} Cloud-Zyklen · 5 SMTP-Verbindungen')

    def test_fast_delivery(self):
        self.complete(False)

    def test_slow_delivery(self):
        self.complete(True)

    def test_uncertain_receipt(self):
        self.cloud()
        self.worker_setup()
        self.scenario(uncertain=True)
        self.time(S + 1080)
        self.run_shell('s56_worker', 'G1', status=1, contains='SMTP-Receipt ungeklärt')
        self.time(S + 1500)
        self.stopped('s56_worker', 'G2', contains='erfolgreichen dokumentierten Exit')
        self.stopped('s56_control', 'post', 'G1', contains='Annahme ungeklärt · E2, E3')
        self.run_shell('s56_resolve', contains='automatic unresolved events=2')
        self.assertEqual(self.counts().count('smtp-connect'), 2)

    def test_missing_photo_after_reserve(self):
        self.scenario(missing='E3')
        self.cloud(complete=False)

    def test_installed_candidate_and_tampered_log(self):
        self.run_shell('s56_control', 'bundle', contains='Python-Module stimmen')
        self.run_shell('s56_exec', str(INSTALL / '.venv/bin/python'), '-I', '-m',
                       'ucon_trailcam_smtp.cloud_intake', '--help', contains='--evidence')
        marker, artifact = INSTALL / 'install-info.json', INSTALL / 'artifacts/current.zip'
        original = marker.read_bytes()
        changed = json.loads(original)
        changed['source_commit'] = '0' * 40
        marker.write_text(json.dumps(changed))
        try:
            self.stopped('s56_cloud', 'B', contains='Installationsmarker')
        finally:
            marker.write_bytes(original)
        original_zip = artifact.read_bytes()
        artifact.write_bytes(original_zip + b'altered')
        try:
            self.stopped('s56_cloud', 'B', contains='SHA-256 von artifacts/current.zip')
        finally:
            artifact.write_bytes(original_zip)
        self.run_shell('s56_cloud', 'B')
        with (self.private / 'B.log').open('a') as log:
            log.write('altered\n')
        self.time(B + 180)
        self.stopped('s56_cloud', 'P1', contains='gebundenen Beleg')


if __name__ == '__main__':
    INPUTS = Path(sys.argv.pop(1)).resolve(strict=True)
    if sys.prefix == sys.base_prefix or not (INSTALL / 'artifacts/current.zip').is_file() or any((INSTALL / 'data').iterdir()):
        raise SystemExit('A fresh disposable S5.6 installation is required')
    os.umask(0o077)
    FIXTURE.mkdir()
    hook, path_file = SITE / 's56_joint_fixture.py', SITE / 's56-joint-fixture.pth'
    check_path = Path(__file__).resolve()
    try:
        shutil.copyfile(check_path, hook)
        path_file.write_text('import s56_joint_fixture; s56_joint_fixture.install_offline_hook()\n')
        unittest.main(verbosity=2)
    finally:
        path_file.unlink(missing_ok=True)
        hook.unlink(missing_ok=True)
