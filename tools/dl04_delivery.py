"""Private test state and offline inbox checks for the DL04 worker trial."""
import hashlib
import json
import os
import sqlite3
from contextlib import closing
from email import policy
from email.parser import BytesParser
from pathlib import Path

from ucon_trailcam_smtp.camera_smtp import load_profiles
from ucon_trailcam_smtp.health_alerts import load_alerts
from ucon_trailcam_smtp.history_download import local_original
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.service_download import exclusive_original
from ucon_trailcam_smtp.smtp_retry import table_exists

from . import dl04_pcap as pcap
from . import dl04_record as record
from .dl04_coverage import smtp_port
from .dl04_field import revision

MIB = 1024**2
PROOF = 'delivery.private.json'
QUEUE = 'queue.sqlite3'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def create(path, data=b''):
    with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), 'wb') as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def configuration(values, alerts):
    """One explicit, authenticated test destination shared by the two gated routes."""
    def value(key):
        text = values['DL04_TEST_' + key]
        if not text or text != text.strip():
            raise ValueError
        return json.dumps(text)

    if not values['DL04_TEST_PASSWORD'] or values['DL04_TEST_SECURITY'] not in ('tls', 'starttls'):
        raise ValueError
    route = f"""host = {value('HOST')}
port = {smtp_port(int(values['DL04_TEST_PORT']))}
security = {value('SECURITY')}
from = {value('FROM')}
to = {value('TO')}
username = {value('USERNAME')}
password_env = "DL04_TEST_PASSWORD"
"""
    return f"""timezone = {value('MAIL_TIMEZONE')}
[retention]
enabled = false
[smtp_pacing]
interval_seconds = 30
[alerts]
enabled = {json.dumps(alerts)}
[alerts.smtp]
{route}
[[cameras]]
name = "trial"
uid = {json.dumps(values['DL04_UID'])}
[cameras.download]
reader = "native"
camera_timezone = "Europe/Berlin"
batch_limit = 1
[[cameras.smtp_routes]]
name = "primary"
mode = "single"
limit = 1
max_message_bytes = {10 * MIB}
{route}""".encode()


def profile(root, config, *, new):
    path = root / 'config.toml'
    if new:
        create(path, config)
    with pcap.private_file(path) as stream:
        if stream.read() != config:
            raise ValueError
    camera, = load_profiles(path)
    load_alerts(path)
    if (not camera.enabled or camera.reader != 'native' or len(camera.selected()) != 1
            or camera.selected()[0].mode != 'single'):
        raise ValueError
    return camera.selected()[0]


def private_run(directory, program):
    if (directory.resolve() != directory or directory.parent != Path.home().resolve()
            or not directory.name.startswith('dl04-packets-') or not record._private(directory)):
        raise ValueError
    with pcap.private_file(directory / 'run.private.json') as file:
        run = json.load(file)
    if (run['program'] != program or run['revision'] == 'unknown' or run['revision'] != revision()
            or run['capture'] != 'pasta-tap-ipv4'):
        raise ValueError
    output = record.inspect_capture(directory)
    report = output['capture']
    if output['probe_exit'] != 0 or report['status'] != 'checked':
        raise ValueError
    return report


def dns_proof(directory):
    report = private_run(directory, 'check_dns')
    rows, clean = pcap.read_events(directory)
    if (not clean or [row.get('event') for row in rows] != ['ready', 'dns_check', 'finished']
            or (directory / pcap.RAW).stat().st_size >= MIB
            or rows[-1]['monotonic_ns'] - rows[0]['monotonic_ns'] >= 60 * 10**9
            or any(t['sent'] or t['received'] for k, t in report['captured'].items() if k != 'dns')):
        raise ValueError


def snapshot(db, root, uid, count):
    """Revalidate originals and protect receipt, route, pacing and retry state across restart."""
    images = {}
    if db.in_transaction:
        raise ValueError
    entries = db.execute('SELECT camera_uid,itemid,et_utc,state FROM events ORDER BY et_utc').fetchall()
    if len(entries) != count:
        raise ValueError
    for camera, ident, stamp, state in entries:
        if camera != uid or state != 'sent':
            raise ValueError
        path, = db.execute('SELECT path FROM downloads WHERE camera_uid=? AND itemid=?', (uid, ident)).fetchone()
        if not Path(path).is_relative_to(root / 'media') or Path(path).resolve() != Path(path):
            raise ValueError
        with pcap.private_file(Path(path)):
            pass
        sd, _, _, details = local_original(db, uid, ident, stamp, state)
        if not exclusive_original(db, uid, ident, stamp, sd):
            raise ValueError
        mid, start, accepted = db.execute('SELECT message_id,started_utc,accepted_utc FROM deliveries '
                                          'WHERE camera_uid=? AND itemid=?', (uid, ident)).fetchone()
        if not mid or mid in images or accepted is None or accepted < start:
            raise ValueError
        images[mid] = dict(item=ident, cloud=stamp, sd=sd, sha256=details[0], started=start, accepted=accepted)
    for table in ('downloads', 'event_routes', 'deliveries', 'delivery_routes', 'delivery_marks', 'download_retries'):
        if db.execute(f'SELECT count(*) FROM {table}').fetchone()[0] != count:
            raise ValueError
    if db.execute('SELECT 1 FROM download_retries WHERE failures<>0 LIMIT 1').fetchone():
        raise ValueError
    if db.execute('SELECT count(*) FROM smtp_pacing WHERE id=1').fetchone() != (1,):
        raise ValueError
    for table in ('download_attempts', 'smtp_retries'):
        if table_exists(db, table) and db.execute(f'SELECT 1 FROM {table} LIMIT 1').fetchone():
            raise ValueError
    alerts = []
    if table_exists(db, 'alert_deliveries'):
        for mid, status in db.execute('SELECT message_id,outcome FROM alert_deliveries ORDER BY rowid'):
            if not mid or mid in images or mid in alerts or status != 'accepted':
                raise ValueError
            alerts.append(mid)
    tables = ('events', 'event_routes', 'smtp_route_bindings', 'downloads', 'deliveries', 'delivery_routes',
              'delivery_marks', 'download_retries', 'smtp_pacing', 'alert_deliveries')
    contents = [db.execute(f'SELECT * FROM {t} ORDER BY rowid').fetchall() for t in tables if table_exists(db, t)]
    return dict(images=images, alerts=alerts, fingerprint=digest(json.dumps(contents).encode()))


def read_proof(directory):
    report = private_run(directory, 'dl04_endurance')
    with pcap.private_file(directory / PROOF) as file:
        proof = json.load(file)
    if (proof['phase'] not in ('pilot', 'endurance', 'restart')
            or proof['exchanges'] != report['exchanges'] or proof['directory'] != str(directory)):
        raise ValueError
    return proof


def prior(directory, *, restart=False):
    proof = read_proof(directory)
    if proof['phase'] == 'restart' or (restart and proof['phase'] != 'endurance'):
        raise ValueError
    root = directory / 'service'
    if not record._private(root) or not record._private(root / 'media'):
        raise ValueError
    if {p.name for p in root.iterdir()} != {'config.toml', QUEUE, QUEUE + '.lock', 'media'}:
        raise ValueError
    for path in root.rglob('*'):
        if path.is_dir() and record._private(path):
            continue
        with pcap.private_file(path):
            pass
    config = root / 'config.toml'
    if digest(config.read_bytes()) != proof['config']:
        raise ValueError
    camera, = load_profiles(config)
    queue = root / QUEUE
    with batch_lock(queue), closing(sqlite3.connect(queue.as_uri() + '?mode=ro', uri=True)) as db:
        state = snapshot(db, root, camera.uid, 1 if proof['phase'] == 'pilot' else 3)
        media = {p for p in (root / 'media').rglob('*') if p.is_file()}
        if state != proof['state'] or media != {Path(row[0]) for row in db.execute('SELECT path FROM downloads')}:
            raise ValueError
    return proof


def check_inbox(directory, inbox):
    """Read only a dedicated private export. Never connect to a mailbox or print headers."""
    proof = read_proof(directory)
    if proof['phase'] == 'restart':
        source = prior(Path(proof['source']), restart=True)
        if source['state'] != proof['state']:
            raise ValueError
    else:
        prior(directory)
    if not record._private(inbox) or inbox.resolve() != inbox:
        raise ValueError
    images, alerts = proof['state']['images'], proof['state']['alerts']
    missing = set(images) | set(alerts)
    for path in inbox.iterdir():
        if path.suffix.lower() != '.eml' or not missing:
            raise ValueError
        with pcap.private_file(path) as file:
            data = file.read(11 * MIB + 1)
        if len(data) > 11 * MIB:
            raise ValueError
        msg = BytesParser(policy=policy.strict).parsebytes(data)
        mid, = msg.get_all('Message-ID', [])
        mid = str(mid)
        if mid not in missing:
            raise ValueError
        missing.remove(mid)
        parts = list(msg.iter_attachments())
        if mid in images:
            image, = parts
            if (image.get_content_type() != 'image/jpeg'
                    or digest(image.get_payload(decode=True)) != images[mid]['sha256']):
                raise ValueError
        elif parts:
            raise ValueError
    if missing:
        raise ValueError
    return dict(matched_images=len(images), matched_alerts=len(alerts), duplicates=0)
