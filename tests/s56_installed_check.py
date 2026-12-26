"""Run the DL04 short test with stubs in a fresh disposable installation."""
import datetime as dt
import hashlib
import json
import os
import shutil
import smtplib
import socket
import sqlite3
import ssl
import subprocess
import sys
import time
import unittest
import zipfile
from contextlib import closing
from email import policy
from email.parser import BytesParser
from pathlib import Path
from types import SimpleNamespace


INSTALL = Path(sys.prefix).resolve().parent
FIXTURE = INSTALL / '.s56-fixture'
CLOCK = FIXTURE / 'clock'
ORIGINAL = FIXTURE / 'original.jpg'
OUTBOX = FIXTURE / 'message.eml'
LABELLED = FIXTURE / 'labelled.eml'
CONNECTIONS = FIXTURE / 'smtp-connections'
READS = FIXTURE / 'native-reads'
SECRET = INSTALL / 'config/.env'
CONFIG = INSTALL / 'config/config.toml'
QUEUE = INSTALL / 'data/events.sqlite3'
WORKER = INSTALL / '.venv/bin/ucon-trailcam-smtp'
UID = 'synthetic-dl04'
BASE = 1796893200
CAPTURED = BASE + 120
SETTINGS = '''[retention]
enabled = false
[[cameras]]
name = "dl04"
provider = "ucon"
uid = "synthetic-dl04"
[cameras.download]
reader = "native"
camera_timezone = "UTC"
[[cameras.smtp_routes]]
name = "primary"
host = "test.example.invalid"
port = 465
security = "tls"
from = "a@example.invalid"
to = "b@example.invalid"
username = "synthetic-smtp"
password_env = "TEST_SMTP_PASSWORD"
mode = "grouped"
limit = 3
[[cameras.smtp_routes]]
name = "secondary"
host = "second.example.invalid"
port = 465
security = "tls"
from = "a@example.invalid"
to = "c@example.invalid"
username = "synthetic-smtp"
password_env = "TEST_SMTP_PASSWORD"
mode = "single"
limit = 1
image_footer = { enabled = true }
'''


def install_offline_hook():
    if os.environ.get('UCON_SECRETS_FILE') != str(SECRET) or not FIXTURE.is_dir():
        return

    def blocked(*_args, **_kwargs):
        raise AssertionError('Network forbidden in S5.6 fixture')

    socket.socket.connect = socket.socket.connect_ex = socket.create_connection = socket.getaddrinfo = blocked
    socket.socket.sendto = blocked
    from ucon_trailcam_smtp import cloud_api, native_download
    from ucon_trailcam_smtp.camera import Recording, SDPage, Transfer
    from ucon_trailcam_smtp.camera.dl04_relay import CaptureMode

    time.time = lambda: int(CLOCK.read_text())
    time.time_ns = lambda: time.time() * 1_000_000_000

    async def open_session(_client, account, password, *, provider='ucon'):
        assert provider == 'ucon'
        assert (account, password) == ('synthetic-account', 'synthetic-ubia-key')
        session = cloud_api.ProviderSession('ucon', {}, 'https://portal-uni-acc.ubiam.com')
        return session, [{'device_uid': UID, 'device_pwd': 'synthetic-relay'}]

    async def discover(_client, account, password, *, provider='ucon'):
        session, devices = await open_session(_client, account, password, provider=provider)
        return session.headers, devices

    async def list_devices(_client, _headers, *, provider='ucon', origin=None):
        assert provider == 'ucon'
        return [{'device_uid': UID, 'device_pwd': 'synthetic-relay'}]

    async def events(_client, _headers, uid, begin, end):
        assert uid == UID
        return {'items': [dict(uid=uid, itemid='photo', type=1, et_utc=CAPTURED)]
                if begin <= CAPTURED <= end else []}

    async def directory(uid, report, *, meter):
        assert uid == UID
        return (('192.0.2.1', 20001),)

    class Reader:
        def __init__(self, uid, password, *, relay, alternatives, listing, camera_zone):
            assert (uid, password) == (UID, 'synthetic-relay')
            assert listing and camera_zone.key == 'UTC'
            assert relay == ('192.0.2.1', 20001) and not alternatives
            self.capture_mode = CaptureMode.PHOTO
            self.evidence = SimpleNamespace(local_closed=False, capture_mode=CaptureMode.PHOTO)

        def open(self):
            with READS.open('a') as stream:
                stream.write('open\n')
            return UID

        def pages(self, begin, end):
            assert (begin, end) == (CAPTURED - 2, CAPTURED + 3)
            yield SDPage(1, (Recording(CAPTURED, 65535, 4, 4, 1),))

        def original(self, recording):
            assert recording.start_time == CAPTURED
            data = ORIGINAL.read_bytes()
            name = dt.datetime.fromtimestamp(CAPTURED, dt.UTC).strftime('%Y%m%d_%H%M%S_000_65535_PH.jpg')
            return Transfer(recording, 3, name, len(data), hashlib.md5(data).digest(), (data,))

        def close(self):
            self.evidence.local_closed = True
            return False

    class SMTP:
        def __init__(self, host, port, *, timeout, context):
            self.recipient, self.output = {
                'test.example.invalid': ('b@example.invalid', OUTBOX),
                'second.example.invalid': ('c@example.invalid', LABELLED),
            }[host]
            assert (port, timeout) == (465, 30)
            assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
            self.esmtp_features = {'size': '100000'}
            with CONNECTIONS.open('a') as stream:
                stream.write(host + '\n')

        def ehlo_or_helo_if_needed(self):
            pass

        def login(self, username, password):
            assert (username, password) == ('synthetic-smtp', 'synthetic-smtp-key')

        def send_message(self, message):
            assert message.get_all('To') == [self.recipient]
            with self.output.open('xb') as stream:
                stream.write(message.as_bytes(policy=policy.SMTP))
            return {}

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    cloud_api.open_session = open_session
    cloud_api.discover_devices, cloud_api.list_devices, cloud_api.list_cloud_events = discover, list_devices, events
    native_download.discover_relays, native_download.DL04Reader = directory, Reader
    smtplib.SMTP_SSL = SMTP


def read_queue(query):
    with closing(sqlite3.connect(QUEUE.as_uri() + '?mode=ro', uri=True)) as db:
        return db.execute(query).fetchall()


def originals():
    return read_queue('''
        SELECT e.et_utc, e.state, d.sha256
        FROM events e JOIN downloads d USING (camera_uid, itemid)
    ''')


def delivery_evidence():
    return read_queue('''
        SELECT message_id, accepted_utc, (SELECT last_attempt_ns FROM smtp_pacing WHERE id=1)
        FROM deliveries ORDER BY route_name
    ''')


class InstalledSmokeTest(unittest.TestCase):
    def worker(self, stamp, *options):
        self.command(stamp, '--output-dir', str(INSTALL / 'media'), '--cycles', '1', '--interval', '30', *options)

    def history(self, stamp, expected_source):
        day = dt.datetime.fromtimestamp(CAPTURED, dt.UTC).date().isoformat()
        parent = FIXTURE / expected_source
        self.command(stamp, 'history', '--camera', 'dl04', '--tz', 'UTC', '--from', day, '--to', day,
                     '--download', '--output-dir', str(parent))
        manifest, = parent.glob('history-*/manifest.jsonl')
        row = json.loads(manifest.read_text())
        self.assertEqual(row['source'], expected_source)
        self.assertEqual((manifest.parent / row['file']).read_bytes(), ORIGINAL.read_bytes())

    def command(self, stamp, *options):
        CLOCK.write_text(str(stamp))
        result = subprocess.run(
            [str(WORKER), *options, '--config', str(CONFIG), '--queue-db', str(QUEUE)],
            cwd=INSTALL, env={'PATH': os.defpath, 'LANG': 'C.UTF-8', 'UCON_SECRETS_FILE': str(SECRET)},
            text=True, capture_output=True, timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_one_original_two_destinations_then_restart(self):
        from PIL import Image

        CONFIG.write_text(SETTINGS)
        SECRET.write_text('UCON_ACCOUNT=synthetic-account\nUCON_PASSWORD=synthetic-ubia-key\n'
                          'TEST_SMTP_PASSWORD=synthetic-smtp-key\n')
        Image.new('RGB', (640, 480), '#205040').save(ORIGINAL, 'JPEG')
        digest = hashlib.sha256(ORIGINAL.read_bytes()).hexdigest()

        self.worker(BASE)
        self.assertEqual(read_queue('PRAGMA user_version'), [(4,)])
        self.assertEqual(read_queue('SELECT camera_uid FROM ubox_intake'), [])
        self.assertEqual(read_queue('SELECT et_utc FROM events'), [])
        self.history(CAPTURED + 5, 'sd')
        self.assertEqual(read_queue('SELECT et_utc FROM events'), [])
        self.worker(CAPTURED + 10, '--download', '--batch-limit', '1', '--send')
        self.assertEqual(originals(), [(CAPTURED, 'downloaded', digest)])
        self.assertFalse(CONNECTIONS.exists())

        self.worker(CAPTURED + 20, '--send')
        message = BytesParser(policy=policy.default).parsebytes(OUTBOX.read_bytes())
        attachment, = message.iter_attachments()
        self.assertEqual(hashlib.sha256(attachment.get_payload(decode=True)).hexdigest(), digest)
        self.assertEqual(originals(), [(CAPTURED, 'downloaded', digest)])
        self.assertEqual(delivery_evidence(), [
            (str(message['Message-ID']), CAPTURED + 20, (CAPTURED + 20) * 1_000_000_000)])
        self.assertFalse(LABELLED.exists())

        self.history(CAPTURED + 30, 'local')
        self.worker(CAPTURED + 60, '--download', '--send')
        second = BytesParser(policy=policy.default).parsebytes(LABELLED.read_bytes())
        labelled, = second.iter_attachments()
        data = labelled.get_payload(decode=True)
        self.assertNotEqual(data, ORIGINAL.read_bytes())
        saved, = read_queue("SELECT route_json FROM delivery_routes WHERE route_name='secondary'")
        receipt, = json.loads(saved[0])['image_footer']['attachments']
        self.assertEqual(receipt['sha256'], hashlib.sha256(data).hexdigest())
        self.assertGreater(receipt['height'], 480)
        self.assertNotEqual(message['Message-ID'], second['Message-ID'])
        sent = delivery_evidence()
        last = (CAPTURED + 60) * 1_000_000_000
        self.assertEqual(sent, [(str(message['Message-ID']), CAPTURED + 20, last),
                                (str(second['Message-ID']), CAPTURED + 60, last)])

        self.worker(CAPTURED + 100, '--download', '--send')
        # One explicit SD history export and one automatic read in total.
        self.assertEqual(READS.read_text().splitlines(), ['open', 'open'])
        self.assertEqual(originals(), [(CAPTURED, 'sent', digest)])
        self.assertEqual(delivery_evidence(), sent)
        self.assertEqual(CONNECTIONS.read_text().splitlines(), ['test.example.invalid', 'second.example.invalid'])


if __name__ == '__main__':
    import ucon_trailcam_smtp

    site = Path(ucon_trailcam_smtp.__file__).resolve().parents[1]
    bundle_path = INSTALL / 'artifacts/current.zip'
    if (sys.prefix == sys.base_prefix or not site.is_relative_to(Path(sys.prefix).resolve())
            or not bundle_path.is_file() or any((INSTALL / 'data').iterdir())):
        raise SystemExit('A fresh disposable S5.6 installation is required')
    with zipfile.ZipFile(bundle_path) as bundle:
        if (CONFIG.read_bytes() != bundle.read('config/config.example.toml')
                or SECRET.read_bytes() != bundle.read('config/.env.example')):
            raise SystemExit('Use an unconfigured test installation')
    os.umask(0o077)
    FIXTURE.mkdir()
    hook = site / 's56_installed_fixture.py'
    path_file = site / 's56-installed-fixture.pth'
    try:
        shutil.copyfile(__file__, hook)
        path_file.write_text('import s56_installed_fixture; s56_installed_fixture.install_offline_hook()\n')
        unittest.main(verbosity=2)
    finally:
        path_file.unlink(missing_ok=True)
        hook.unlink(missing_ok=True)
