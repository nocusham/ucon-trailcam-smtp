"""Private S5.6 acceptance checks using the installed candidate."""
import base64
import hashlib
import importlib.metadata
import importlib.util
import io
import json
import os
import re
import runpy
import signal
import smtplib
import sqlite3
import ssl
import stat
import sys
import tempfile
import time
import tomllib
import zipfile
from contextlib import closing, contextmanager
from email import policy
from email.parser import BytesParser
from pathlib import Path

from ucon_trailcam_smtp.automatic_receipts import list_uncertain
from ucon_trailcam_smtp.camera_smtp import load_profiles
from ucon_trailcam_smtp.cloud_intake import evidence_state, window
from ucon_trailcam_smtp.history_receipts import camera_uncertain, protected
from ucon_trailcam_smtp.local_credentials import read_secret_values
from ucon_trailcam_smtp.mail_message import build_message, load_original
from ucon_trailcam_smtp.media_retention import capture_cutoff, parse_retention
from ucon_trailcam_smtp.queue_download import batch_lock
from ucon_trailcam_smtp.queue_smtp import grouped_message, message_batches, prepare, ready_rows
from ucon_trailcam_smtp.service_download import plan_download
from ucon_trailcam_smtp.smtp_pacing import NANOSECONDS, Pacer, parse_interval
from ucon_trailcam_smtp.smtp_retry import retry_due, table_exists
from ucon_trailcam_smtp.smtp_size import effective_limit, message_bytes


WHEEL = 'dist/ucon_trailcam_smtp-0.0.0.dev0-py3-none-any.whl'
WORKER_SECONDS = 210 + 30
CLOUD = {'B': (0, 45), 'P1': (180, 45), 'P2': (300, 45), 'P3': (420, 45),
         'P4': (540, 45), 'P5': (780, 65), 'C': (1410, 75), 'R': (1920, 75)}
WORKERS = ('D1', 'S1', 'D234', 'G1', 'G2', 'W')
LABELS = ('E1', 'E2', 'E3', 'E4')
MESSAGE_LABELS = ('S1', 'M1', 'M2')


def check(condition, message):
    if not condition:
        raise SystemExit(f'STOPP · {message}')


def private_read(path, max_bytes=1024 * 1024):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as src:
        info = os.fstat(src.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
              and stat.S_IMODE(info.st_mode) in (0o400, 0o600),
              'Datei muss regulär und privat sein')
        data = src.read(max_bytes + 1)
    check(len(data) <= max_bytes, 'Datei überschreitet die Prüfgröße')
    return data


def publish_private(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), 0o400)
            os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def canonical(data):
    return json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode('ascii')


def verify_installation(install, expected):
    venv = install / '.venv'
    check(sys.flags.isolated and Path(sys.prefix).resolve() == venv
          and not venv.is_symlink() and sys.prefix != sys.base_prefix,
          'Kontrolle erfordert den installierten venv-Interpreter mit -I')
    commit, bundle_hash, wheel_hash = (expected[key] for key in ('commit', 'zip', 'wheel'))
    info = json.loads(private_read(install / 'install-info.json', 65536))
    check((info.get('format'), info.get('status'), info.get('directory'),
           info.get('source_commit'), info.get('bundle_sha256'))
          == (1, 'development-only', str(install), commit, bundle_hash),
          'Installationsmarker stimmt nicht mit dem freigegebenen Kandidaten überein')
    blob = private_read(install / 'artifacts/current.zip', 64 * 1024 * 1024)
    check(sha256(blob) == bundle_hash, 'SHA-256 von artifacts/current.zip weicht ab')
    with zipfile.ZipFile(io.BytesIO(blob)) as archive:
        manifest = json.loads(archive.read('manifest.json'))
        wheel = archive.read(WHEEL)
    check(manifest['source_commit'] == commit
          and manifest['files'][WHEEL]['sha256'] == sha256(wheel) == info.get('wheel_sha256') == wheel_hash,
          'Quell-SHA oder Wheel im Bundle weicht ab')
    dist = importlib.metadata.distribution('ucon-trailcam-smtp')
    site = dist.locate_file('').resolve()
    spec = importlib.util.find_spec('ucon_trailcam_smtp')
    check(site.is_relative_to(venv) and site.name == 'site-packages'
          and spec is not None and Path(spec.origin).resolve() == site / 'ucon_trailcam_smtp/__init__.py'
          and dist.version == info.get('project_version') == '0.0.0.dev0',
          'Projektimporte stammen nicht aus der verifizierten Test-venv')
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        modules = [name for name in archive.namelist()
                   if name.startswith('ucon_trailcam_smtp/') and name.endswith('.py')]
        check(all((site / name).resolve() == site / name
                  and (site / name).read_bytes() == archive.read(name) for name in modules)
              and {p.relative_to(site).as_posix() for p in (site / 'ucon_trailcam_smtp').rglob('*.py')}
              == set(modules), 'Installierte Module weichen vom Wheel ab')
    check(all(Path(module.__file__).resolve().is_relative_to(site / 'ucon_trailcam_smtp')
              for name, module in tuple(sys.modules.items())
              if name.startswith('ucon_trailcam_smtp.') and getattr(module, '__file__', None)),
          'Geladenes Modul stammt nicht aus der verifizierten Test-venv')

    entry = venv / 'bin/ucon-trailcam-smtp'
    check([ep.value for ep in dist.entry_points
           if ep.group == 'console_scripts' and ep.name == entry.name]
          == ['ucon_trailcam_smtp.trailcam_service:main'], 'Installierter Einstiegspunkt weicht ab')
    records = [row for row in dist.files if dist.locate_file(row).resolve() == entry]
    check(len(records) == 1 and not entry.is_symlink() and os.access(entry, os.X_OK)
          and records[0].hash is not None and records[0].hash.mode == 'sha256'
          and records[0].hash.value == base64.urlsafe_b64encode(
              hashlib.sha256(entry.read_bytes()).digest()).decode('ascii').rstrip('='),
          'Datei des installierten Einstiegspunkts weicht vom Installations-RECORD ab')
    return site.relative_to(install), len(modules)


def load_config(path):
    data = private_read(path)
    raw = tomllib.loads(data.decode('utf-8'))
    cameras = [p for p in load_profiles(path) if p.enabled]
    check(private_read(path) == data, 'Konfiguration wurde beim Lesen verändert')
    check(len(cameras) == 1, 'Genau ein Profil muss aktiv sein')
    camera, = cameras
    interval = parse_interval(raw.get('smtp_pacing'))
    retention = parse_retention(raw.get('retention'))
    check((camera.mode, camera.limit) in (('single', 1), ('grouped', 3))
          and interval == 30 and camera.security in ('tls', 'starttls'),
          'Profil muss single/1 oder grouped/3 mit TLS und 30 Sekunden Pacing verwenden')
    check(not retention.enabled, 'Für diesen Test die Originale über retention.enabled=false bewahren')
    return data, camera, retention, interval


def route_sha(camera):
    return sha256(canonical({**camera.route(), 'camera_uid': camera.uid,
                             'smtp_account': camera.username, 'password_key': camera.password_env}))


def approval_for(path, keys):
    approval = json.loads(private_read(path))
    check(isinstance(approval, dict) and set(approval) == {'window_id', 'start_utc', 'end_utc', *keys},
          'Ungültiges Freigabeformat')
    check(isinstance(approval['window_id'], str) and approval['window_id'].strip()
          and type(approval['start_utc']) is int and type(approval['end_utc']) is int
          and 0 < approval['start_utc'] < approval['end_utc']
          and approval['end_utc'] - approval['start_utc'] <= 2700, 'Ungültiges Freigabezeitfenster')
    return approval


def inside_window(approval, reserve=0):
    now = time.time()
    check(approval['start_utc'] <= now < approval['end_utc'], 'Freigabezeitfenster ist inaktiv oder abgelaufen')
    check(now + reserve <= approval['end_utc'], f'Restzeit für {reserve} Sekunden reicht nicht')
    return now


def file_identity(path):
    info = path.lstat()
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def secrets_for(path, camera):
    identity = file_identity(path)
    values = read_secret_values(environ={}, path=path)
    check(identity == file_identity(path), 'Private Credential-Datei wurde beim Lesen verändert')
    check(values.get('UCON_ACCOUNT', '').strip() and values.get('UCON_PASSWORD')
          and not camera.password and (not camera.username or values.get(camera.password_env)),
          'Benötigte Zugangsdaten fehlen in der privaten config/.env')
    return identity, values


def smtp_size(camera, secret_values, window_end):
    def ehlo(client):
        check(client.ehlo()[0] == 250, 'SMTP-EHLO fehlgeschlagen')

    def expired(_signal, _frame):
        raise TimeoutError('Zeitfenster für SMTP-Vorprüfung abgelaufen')

    remaining = window_end - time.time()
    check(remaining > 0, 'SMTP-Freigabezeitfenster abgelaufen')
    previous = signal.signal(signal.SIGALRM, expired)
    try:
        signal.setitimer(signal.ITIMER_REAL, remaining)
        context = ssl.create_default_context()
        if camera.security == 'tls':
            smtp = smtplib.SMTP_SSL(camera.host, camera.port, timeout=30, context=context)
        else:
            smtp = smtplib.SMTP(camera.host, camera.port, timeout=30)
        with smtp as client:
            ehlo(client)
            if camera.security == 'starttls':
                client.starttls(context=context)
                ehlo(client)
            if camera.username:
                client.login(camera.username, secret_values[camera.password_env])
            value = client.esmtp_features.get('size', '').strip()
            check(not value or re.fullmatch(r'[0-9]{1,18}', value), 'Ungültige SMTP-SIZE-Ankündigung')
            return (int(value) or None) if value else None
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def verify_probe(path, approval, camera, data, identity):
    check(path.is_file(), 'SMTP-Vorprüfnachweis fehlt')
    proof = json.loads(private_read(path))
    check(isinstance(proof, dict) and proof.get('format') == 1
          and proof.get('tls_verified') is True and 'smtp_size' in proof,
          'SMTP-Vorprüfnachweis ist unvollständig')
    check(proof.get('route_sha256') == route_sha(camera)
          and proof.get('config_sha256') == sha256(data)
          and proof.get('credentials_file_identity') == identity,
          'SMTP-Vorprüfnachweis passt nicht zu Route, Konfiguration oder Credential-Datei')
    check(proof.get('approval_sha256') == sha256(canonical(approval)),
          'SMTP-Vorprüfnachweis gehört zu einem anderen Freigabezeitfenster')
    checked = proof.get('checked_utc')
    check(type(checked) is int and approval['start_utc'] <= checked <= time.time()
          and checked < approval['end_utc'], 'SMTP-Vorprüfnachweis ist zeitlich ungültig')
    size = proof['smtp_size']
    check(size is None or (type(size) is int and 0 < size < 10**18), 'Ungültiges SMTP-SIZE im Nachweis')
    return size


def read_json(path):
    return json.loads(private_read(path))


def write_json(path, value):
    publish_private(path, canonical(value) + b'\n')


def queue_identity(path):
    stat_result = path.lstat()
    check(stat.S_ISREG(stat_result.st_mode) and stat_result.st_uid == os.geteuid()
          and stat.S_IMODE(stat_result.st_mode) == 0o600, 'Queue muss regulär und privat sein')
    return [stat_result.st_dev, stat_result.st_ino]


def table_rows(db, table, columns):
    return db.execute(f'SELECT {columns} FROM {table}').fetchall() if table_exists(db, table) else []


class Acceptance:
    def __init__(self, install, private, expected):
        self.install = install
        self.private = private
        self.expected = expected
        self.queue = install / 'data/events.sqlite3'
        self.secret = install / 'config/.env'
        self.current = install / 'config/config.toml'
        self.cloud_config = private / 'cloud-config.toml'
        self.references = private / 'references.json'
        self.mapping = private / 'zuordnung.json'

    @contextmanager
    def db(self):
        queue_identity(self.queue)
        with batch_lock(self.queue), closing(sqlite3.connect(self.queue.as_uri() + '?mode=ro', uri=True)) as db, db:
            db.execute('BEGIN')
            yield db

    def log(self, slot):
        return self.private / f'{slot}.log'

    def check_budget(self, slot):
        check(not self.log(slot).exists(), 'Aufruf für diesen Slot bereits protokolliert')
        used = sum(self.log(name).exists() for name in (*CLOUD, *WORKERS))
        check(used < 20, 'Cloud-Zyklenbudget ausgeschöpft')

    def cloud_approval(self):
        return approval_for(self.private / 'cloud-release.json', {'config_sha256'})

    def service_approval(self):
        result = approval_for(self.private / 'service-release.json', {'routes'})
        cloud = self.cloud_approval()
        check(result['window_id'] != cloud['window_id'] and result['start_utc'] >= cloud['end_utc'],
              'Servicefenster braucht eine eigene Freigabe nach dem Cloud-Fenster')
        check(isinstance(result['routes'], dict) and set(result['routes']) == {'single', 'grouped'},
              'Beide SMTP-Routenfreigaben fehlen oder sind ungültig')
        return result

    def cloud_init(self):
        check(not self.queue.exists() and not self.cloud_config.exists(), 'Baseline erfordert eine neue Queue')
        data, camera, *_ = load_config(self.current)
        approval = self.cloud_approval()
        check(camera.mode == 'single' and sha256(data) == approval['config_sha256'],
              'Cloud-Freigabe passt nicht zur Einzelkonfiguration')
        identity, _ = secrets_for(self.secret, camera)
        publish_private(self.cloud_config, data)
        write_json(self.private / 'cloud-context.json', {'approval': approval, 'secrets': identity})

    def cloud_context(self):
        data, camera, retention, _ = load_config(self.cloud_config)
        context = read_json(self.private / 'cloud-context.json')
        approval = self.cloud_approval()
        check(approval == context['approval'] and sha256(data) == approval['config_sha256']
              and file_identity(self.secret) == context['secrets'],
              'Cloud-Snapshot, Freigabe oder Credential-Datei weicht ab')
        return camera, retention, approval

    def evaluator(self):
        path = self.private / 's56_ubia.py'
        check(sha256(private_read(path)) == self.expected['evaluator'], 'UBIA-Auswerter gehört nicht zum Prüfstand')
        return runpy.run_path(str(path))

    def bound_poll(self, tool, slot):
        log = private_read(self.log(slot))
        records = tool['read_polls'](log.decode().splitlines())
        check(len(records) == 1, 'Cloud-Log muss genau einen Beleg enthalten')
        return records[0], {
            'slot': slot, 'candidate': self.expected, 'queue': queue_identity(self.queue),
            'config': sha256(private_read(self.cloud_config)), 'log': sha256(log),
        }

    def bind_cloud(self, slot, code):
        camera, _, approval = self.cloud_context()
        poll, binding = self.bound_poll(self.evaluator(), slot)
        status = poll['status']
        offset, limit = CLOUD[slot]
        start = approval['start_utc'] + offset
        check((code == '0' and status in ('ok', 'baseline')
               or code == '1' and status in ('error', 'blocked', 'deferred'))
              and start <= poll['cycle_utc'] <= start + 10
              and poll['cycle_utc'] <= poll['finished_utc'] <= min(start + 10 + limit + 5, approval['end_utc']),
              'Unvollständiger oder zeitlich unpassender Cloud-Lauf')
        with self.db() as db:
            check(evidence_state(db, camera.uid) == poll['after'], 'Cloud-Zustand weicht vom Beleg ab')
        write_json(self.private / f'{slot}.binding.json', binding)
        print(f'{slot} · Beleg gebunden · {status}')

    def polls(self, tool):
        polls = []
        for slot in CLOUD:
            if self.log(slot).is_file():
                poll, binding = self.bound_poll(tool, slot)
                check(read_json(self.private / f'{slot}.binding.json') == binding,
                      'Cloud-Log, Queue oder Kandidat weicht vom gebundenen Beleg ab')
                polls.append(poll)
        check(self.log('B').is_file(), 'Baseline fehlt')
        return polls

    def assess(self, db, camera):
        tool = self.evaluator()
        refs = tool['read_references'](self.references)
        check(tuple(ref.alias for ref in refs) == LABELS and all(ref.confirmed for ref in refs),
              'Je ein unabhängig bestätigtes Foto E1–E4 ist erforderlich')
        polls = self.polls(tool)
        check(polls[0]['status'] in ('baseline', 'ok')
              and polls[0]['before']['start_utc'] <= min(ref.taken - ref.tolerance for ref in refs),
              'Baseline deckt die erste Referenz nicht ab')
        check(polls[-1]['after'] == evidence_state(db, camera.uid),
              'Letzter Cloud-Beleg und Queue-Zustand weichen ab')
        return refs, tool['evaluate'](refs, polls)

    def pre_cloud(self, slot):
        self.check_budget(slot)
        camera, retention, approval = self.cloud_context()
        check(not self.mapping.exists(), 'Fotozuordnung ist abgeschlossen')
        offset, limit = CLOUD[slot]
        target = approval['start_utc'] + offset
        if slot == 'B':
            check(not self.queue.exists(), 'Baseline erfordert eine neue Queue')
        else:
            check(all(not self.log(later).exists() for later in tuple(CLOUD)[tuple(CLOUD).index(slot):]),
                  'Cloud-Slots müssen chronologisch laufen')
            with self.db() as db:
                polls = self.polls(self.evaluator())
                state = evidence_state(db, camera.uid)
                check(state == polls[-1]['after'] and not state['login_blocked']
                      and state['next_due'] <= time.time(), 'Cloud-Zustand, Login-Sperre oder Backoff blockiert')
                if slot in ('C', 'R'):
                    refs, results = self.assess(db, camera)
                    pending = [ref for ref, row in zip(refs, results) if row['status'] == 'open']
                    check(pending and all(row.get('reason') not in ('ambiguous_match',
                                                                    'incomplete_observation_evidence')
                                          for row in results), 'Kein auflösbarer offener Schlussbeleg')
                    now = int(time.time())
                    begin, end = window(db, camera.uid, now, automatic_days=retention.automatic_days)
                    check(all(now >= ref.taken + 900 and begin <= ref.taken - ref.tolerance
                              and ref.taken + ref.tolerance <= end for ref in pending),
                          'Schluss- oder Reservepoll liegt vor der Frist oder deckt die Referenz nicht ab')
        now = inside_window(approval, limit + 5)
        check(target <= now < target + 11, 'Außerhalb des Cloud-Slots')
        print(limit)

    def assign(self, finalize):
        check(not self.mapping.exists(), 'Fotozuordnung ist bereits festgehalten')
        camera, _, _ = self.cloud_context()
        with self.db() as db:
            refs, results = self.assess(db, camera)
            print(json.dumps(results, indent=2))
            if not finalize:
                return
            check(all(row['status'] == 'observed' for row in results), 'Fotozuordnung ist unvollständig oder mehrdeutig')
            rows = db.execute('SELECT rowid, camera_uid, itemid, et_utc, state FROM events ORDER BY et_utc').fetchall()
            check(len(rows) == 4 and len({row[3] for row in rows}) == 4, 'Queue enthält nicht genau vier zeitlich geordnete Fotos')
            utc = self.evaluator()['utc']
            photos = {}
            for ref, result, (rowid, uid, item, stamp, state) in zip(refs, results, rows):
                check(uid == camera.uid and state == 'pending' and result['event_id'] == f'Q{rowid}'
                      and ref.matches(stamp) and result['event_utc'] == utc(stamp),
                      'UBIA-Alias, Aufnahmezeit oder Queue-Foto weicht ab')
                photos[ref.alias] = dict(taken_utc=ref.taken, tolerance_seconds=ref.tolerance,
                                         event_id=result['event_id'], itemid=item, et_utc=stamp)
            write_json(self.mapping, {'queue': queue_identity(self.queue), 'uid': camera.uid,
                                      'refs_sha256': sha256(private_read(self.references)), 'photos': photos})

    def snapshot(self, mode):
        return self.private / f'{mode}-config.toml'

    def probe_path(self, mode):
        return self.private / f'{mode}-nachweis.json'

    def smtp_config(self, mode):
        data, camera, retention, interval = load_config(self.current)
        context = read_json(self.private / 'cloud-context.json')
        approval = self.service_approval()
        check(camera.mode == mode and approval['routes'][mode] == route_sha(camera)
              and camera.uid == read_json(self.mapping)['uid'], 'Aktive Route weicht von der freigegebenen Stufe ab')
        identity, secrets = secrets_for(self.secret, camera)
        check(identity == context['secrets'], 'Credential-Datei weicht vom Cloud-Nachweis ab')
        return data, camera, retention, interval, approval, identity, secrets

    def probe(self, mode):
        check(mode in ('single', 'grouped'), 'Unbekannte SMTP-Stufe')
        phase = 'S1' if mode == 'single' else 'G1'
        check(not self.log(phase).exists(), 'SMTP-Stufe wurde bereits ausgeführt')
        proof = self.probe_path(mode)
        proof.unlink(missing_ok=True)
        data, camera, retention, _, approval, identity, secrets = self.smtp_config(mode)
        inside_window(approval, WORKER_SECONDS)
        with self.db() as db:
            photos, prepared, groups, _ = self.inspect(db, camera, retention, phase, after=False)
            self.inbox(photos, groups)
            self.mime_plan(db, camera, prepared, phase, None)
        started = inside_window(approval, WORKER_SECONDS)
        size = smtp_size(camera, secrets, min(approval['end_utc'], started + 70))
        checked = int(inside_window(approval))
        check(private_read(self.current) == data and file_identity(self.secret) == identity
              and self.service_approval() == approval, 'Konfiguration oder Freigabe während Vorprüfung geändert')
        publish_private(self.snapshot(mode), data)
        write_json(proof, dict(format=1, tls_verified=True, checked_utc=checked, route_sha256=route_sha(camera),
                               approval_sha256=sha256(canonical(approval)), config_sha256=sha256(data),
                               credentials_file_identity=identity, smtp_size=size))
        print(f'TLS und EHLO bestätigt · SIZE={size if size is not None else "kein wirksames Limit"}')

    def inspect(self, db, camera, retention, step, *, after):
        bound = read_json(self.mapping)
        check(bound['queue'] == queue_identity(self.queue) and bound['uid'] == camera.uid
              and bound['refs_sha256'] == sha256(private_read(self.references)), 'Fotozuordnung passt nicht zur Queue')
        photos = bound['photos']
        events = db.execute('SELECT rowid,camera_uid,itemid,et_utc,metadata_json,state FROM events ORDER BY et_utc').fetchall()
        check(len(events) == 4, 'Queue enthält zusätzliche oder fehlende Ereignisse')
        for label, (rowid, uid, item, stamp, _, _) in zip(LABELS, events):
            photo = photos[label]
            check((f'Q{rowid}', uid, item, stamp) == (photo['event_id'], camera.uid, photo['itemid'], photo['et_utc']),
                  'UBIA- und Queue-Zuordnung weichen ab')
        states = tuple(row[-1] for row in events)
        if after:
            print(' · '.join(f'{label}={state}' for label, state in zip(LABELS, states)))
        if camera_uncertain(db, camera.uid):
            labels = {row[2]: label for label, row in zip(LABELS, events)}
            for group in list_uncertain(db, camera.uid):
                print('Annahme ungeklärt · ' + ', '.join(labels.get(item, '?') for item, _ in group.items))
            check(False, 'SMTP-Receipt ungeklärt · Versand gestoppt')
        check(not any(protected(db, row[1], row[2]) for row in events), 'Historische Belege zu einem Testereignis')
        pending, downloaded, sent = 'pending', 'downloaded', 'sent'
        stages = (
            (pending,) * 4, (downloaded, pending, pending, pending), (sent, pending, pending, pending),
            (sent, downloaded, downloaded, downloaded), (sent, sent, sent, downloaded), (sent,) * 4,
        )
        index = WORKERS.index(step)
        allowed = (stages[index],) if not after else (stages[min(index + 1, 5)],)
        if after and step == 'G1':
            allowed = (stages[4], stages[5])
        check(states in allowed, f'Ereigniszustand weicht vom erlaubten Ablauf für {step} ab')

        wanted = {(row[1], row[2]) for row in events if row[-1] != 'pending'}
        downloads = {(uid, item): rest for uid, item, *rest in table_rows(
            db, 'downloads', 'camera_uid,itemid,sd_time,path,sha256,size,width,height')}
        check(set(downloads) == wanted, 'Download-Receipts stimmen nicht mit den Fotos überein')
        delivery_rows = table_rows(db, 'deliveries', 'camera_uid,itemid,message_id,started_utc,accepted_utc')
        route_rows = table_rows(db, 'delivery_routes', 'camera_uid,itemid,route_json')
        deliveries = {(uid, item): tuple(rest) for uid, item, *rest in delivery_rows}
        routes = {(uid, item): json.loads(raw) for uid, item, raw in route_rows}
        sent_keys = {(row[1], row[2]) for row in events if row[-1] == sent}
        check(set(deliveries) == set(routes) == sent_keys, 'SMTP-Receipts stimmen nicht mit der Queue überein')

        frozen_routes = {}
        if sent_keys:
            frozen_routes['single'] = load_config(self.snapshot('single'))[1].route()
        if states[1] == sent:
            frozen_routes['grouped'] = load_config(self.snapshot('grouped'))[1].route()
        prepared, groups, times = [], {}, {}
        for label, (_, uid, item, stamp, raw, state) in zip(LABELS, events):
            key = (uid, item)
            if key not in downloads:
                continue
            row = (uid, item, stamp, raw, *downloads[key])
            source = Path(row[5])
            check(source.resolve() == source and source.is_relative_to(self.install / 'media'),
                  'Original liegt außerhalb des privaten Medienpfads')
            msg = prepare(row, load_original, build_message, camera.sender, camera.recipient, camera_name=camera.name)
            attachment, = msg.iter_attachments()
            photos[label].update(sd_time=row[4], sha256=row[6], filename=attachment.get_filename())
            if state == downloaded:
                prepared.append((row, msg))
                continue
            mid, started, accepted = deliveries[key]
            mode = 'single' if label == 'E1' else 'grouped'
            check(isinstance(mid, str) and mid and type(started) is int and type(accepted) is int
                  and 0 < started <= accepted and routes[key] == frozen_routes[mode],
                  'Unvollständiger SMTP-Annahmebeleg oder abweichende Route')
            check(times.setdefault(mid, (started, accepted)) == (started, accepted),
                  'Abweichende Zeiten innerhalb einer SMTP-Nachricht')
            photos[label].update(message_id=mid, started_utc=started, accepted_utc=accepted)
            groups.setdefault(mid, []).append(label)
        expected = [['E1'], ['E2', 'E3'], ['E4']]
        check(list(groups.values()) == expected[:sum(states[i] == sent for i in (0, 1, 3))],
              'SMTP-Receipts entsprechen nicht der Zuordnung S1, M1, M2')

        now = int(time.time())
        ready = ready_rows(db, capture_cutoff(now, retention.automatic_days), now + 1, 4, camera_uid=camera.uid)
        check([row[1] for row in ready] == [row[0][1] for row in prepared], 'SMTP-Auswahl weicht vom Foto-Nachweis ab')
        for name, labels in zip(MESSAGE_LABELS, groups.values()):
            print(f'{name} · {"+".join(labels)} · SMTP angenommen')
        return photos, prepared, groups, {
            'deliveries': sorted(delivery_rows), 'routes': sorted(route_rows),
            'pacing': table_rows(db, 'smtp_pacing', 'last_attempt_ns'),
        }

    def inbox(self, photos, groups):
        directory = self.private / 'postfach'
        check(directory.is_dir(), 'Privates EML-Verzeichnis fehlt')
        seen = set()
        for path in sorted(directory.glob('*.eml')):
            msg = BytesParser(policy=policy.default).parsebytes(private_read(path, 64 * 1024 * 1024))
            ids = msg.get_all('Message-ID', [])
            mid = str(ids[0]) if len(ids) == 1 else ''
            check(mid in groups and mid not in seen, 'Unbekannte oder doppelte Nachricht im EML-Export')
            actual = [(part.get_content_type(), part.get_filename(), sha256(part.get_payload(decode=True) or b''))
                      for part in msg.iter_attachments()]
            expected = [('image/jpeg', photos[label]['filename'], photos[label]['sha256']) for label in groups[mid]]
            check(actual == expected, 'Dekodierter Anhang stimmt nicht mit dem Original überein')
            for label, (_, _, digest) in zip(groups[mid], actual):
                photos[label]['inbox_sha256'] = digest
            seen.add(mid)
        if len(seen) != len(groups):
            print(f'WARTEN · Postfachbeleg für {len(seen)} von {len(groups)} Nachrichten vorhanden')
            raise SystemExit(3)
        if seen:
            print(f'Postfachnachweis bestätigt · {len(seen)} Nachrichten')

    def mime_plan(self, db, camera, prepared, step, server_size, *, propose=False):
        current = effective_limit(db, camera.uid, camera.route(), camera.max_message_bytes)
        if server_size is not None:
            current = min(current, server_size)
        rows = [row for row, _ in prepared]
        if step == 'G1':
            def size(items):
                return message_bytes(grouped_message(items, camera.name))

            lower = max(size(prepared[:2]), size(prepared[2:]), *(size([item]) for item in prepared))
            triple = size(prepared)
            suggested = min(current, (lower + triple) // 2)
            limit = suggested if propose else current
            check(lower + 1024 <= limit <= triple - 1024, 'Kein 2+1-Plan mit 1024 Byte Abstand')
            if propose:
                print(f'max_message_bytes = {suggested}')
            else:
                check(camera.max_message_bytes <= triple - 1024, 'Lokales SMTP-Limit teilt die Dreiergruppe nicht')
            expected = [rows[:2], rows[2:]]
        else:
            limit, expected = current, [rows] if rows else []
        batches, holds = message_batches(prepared, camera.mode, camera_name=camera.name, limit=limit)
        check(not holds and [batch for batch, _ in batches] == expected, 'MIME-Plan weicht von der freigegebenen Auswahl ab')
        if batches:
            print('MIME-Byte · ' + ', '.join(str(message_bytes(msg)) for _, msg in batches) + f' · Limit {limit}')

    def plan(self):
        _, camera, retention, _ = load_config(self.current)
        check(camera.mode == 'grouped', 'Für den Gruppenplan grouped/3 vorbereiten')
        with self.db() as db:
            photos, prepared, groups, _ = self.inspect(db, camera, retention, 'G1', after=False)
            self.inbox(photos, groups)
            self.mime_plan(db, camera, prepared, 'G1', None, propose=True)

    def previous(self, step):
        dependencies = {'D1': (), 'S1': ('D1',), 'D234': ('S1',), 'G1': ('D234',),
                        'G2': ('G1',), 'W': ('G1', 'G2') if self.log('G2').exists() else ('G1',)}
        for slot in dependencies[step]:
            check(self.log(slot).is_file() and private_read(self.private / f'{slot}.exit', 32) == b'0\n',
                  f'Worker {slot} braucht einen erfolgreichen dokumentierten Exit')

    def pre_worker(self, step):
        self.check_budget(step)
        self.previous(step)
        download = step in ('D1', 'D234')
        mode = 'single' if step == 'S1' else 'grouped'
        seconds = {'D1': 120, 'D234': 180}.get(step, WORKER_SECONDS)
        if download:
            camera, retention, _ = self.cloud_context()
            approval = self.service_approval()
        else:
            data, camera, retention, interval, approval, identity, _ = self.smtp_config(mode)
            check(private_read(self.snapshot(mode)) == data, 'Aktive Konfiguration weicht vom geprüften Snapshot ab')
            size = verify_probe(self.probe_path(mode), approval, camera, data, identity)
        inside_window(approval, seconds)
        with self.db() as db:
            photos, prepared, groups, receipts = self.inspect(db, camera, retention, step, after=False)
            self.inbox(photos, groups)
            if download:
                # The Cloud-only baseline precedes the worker's retry schema.
                if not table_exists(db, 'download_retries'):
                    db.execute('CREATE TEMP VIEW download_retries AS '
                               'SELECT NULL AS camera_uid,NULL AS itemid,NULL AS next_due WHERE 0')
                aliases = ('E1',) if step == 'D1' else LABELS[1:]
                due = plan_download(db, camera.uid, int(time.time()), len(aliases),
                                    automatic_days=retention.automatic_days)
                check(due is not None and due[2] == [photos[label]['itemid'] for label in aliases],
                      'Download-Auswahl oder Retry-Fälligkeit passt nicht zum Plan')
            else:
                check(Pacer(db, interval).due() and retry_due(db, camera.uid, int(time.time())),
                      'Pacing oder Retry noch nicht fällig')
                self.mime_plan(db, camera, prepared, step, size)
                if step == 'W':
                    write_json(self.private / 'restart-before.json', receipts)
        if download:
            self.cloud_context()
        else:
            check(private_read(self.current) == data and file_identity(self.secret) == identity
                  and self.service_approval() == approval, 'Konfiguration oder Freigabe wurde geändert')
        inside_window(approval, seconds)

    def post_worker(self, step):
        mode = 'single' if step == 'S1' else 'grouped'
        config = self.cloud_config if step in ('D1', 'D234') else self.snapshot(mode)
        _, camera, retention, _ = load_config(config)
        with self.db() as db:
            photos, _, groups, receipts = self.inspect(db, camera, retention, step, after=True)
            if step == 'W':
                check(read_json(self.private / 'restart-before.json') == json.loads(canonical(receipts)),
                      'Wiederanlauf hat Receipts oder SMTP-Versuchszähler verändert')
            self.inbox(photos, groups)
            write_json(self.private / 'nachweise.json', photos)
        if step == 'W':
            print('Wiederanlauf bestätigt · Receipts und letzter SMTP-Versuch gleich')


def main(args):
    phase, install_path, private_path, *detail = args
    install = Path(install_path).resolve(strict=True)
    private = Path(private_path).resolve(strict=True)
    info = private.stat()
    check(private.parent == install and info.st_uid == os.geteuid()
          and stat.S_IMODE(info.st_mode) == 0o700 and private.is_dir(), 'Ungeeignetes privates Prüfverzeichnis')
    check(os.environ.get('UCON_SECRETS_FILE') == str(install / 'config/.env')
          and 'PYTHONPATH' not in os.environ and 'PYTHONHOME' not in os.environ,
          'Bereinigte Umgebung und private Credential-Datei erforderlich')
    expected = read_json(private / 'candidate.json')
    for key, length in (('commit', 40), ('zip', 64), ('wheel', 64), ('evaluator', 64)):
        check(re.fullmatch(f'[0-9a-f]{{{length}}}', expected[key]), 'Fehlender oder ungültiger Kandidaten-Pin')
    site, count = verify_installation(install, expected)
    if phase == 'bundle':
        print(f"Kandidat · {expected['commit']} · ZIP {expected['zip']} · Wheel {expected['wheel']}")
        print(f'{count} Python-Module stimmen mit dem Wheel überein · {site}/ucon_trailcam_smtp')
        return
    flow = Acceptance(install, private, expected)
    commands = {
        'cloud-config-hash': lambda: print(sha256(private_read(flow.current))),
        'cloud-init': flow.cloud_init, 'pre-cloud': flow.pre_cloud, 'bind-cloud': flow.bind_cloud,
        'assess': lambda: flow.assign(False), 'match': lambda: flow.assign(True),
        'route': lambda: print(route_sha(load_config(flow.current)[1])), 'probe': flow.probe, 'plan': flow.plan,
        'pre-worker': flow.pre_worker, 'post': flow.post_worker,
    }
    check(phase in commands, 'Unbekannter Prüfschritt')
    commands[phase](*detail)


if __name__ == '__main__':
    try:
        main(sys.argv[1:])
    except BlockingIOError:
        raise SystemExit('STOPP · Queue-Lock belegt')
    except (Exception, KeyboardInterrupt) as exc:
        raise SystemExit(f'STOPP · Prüfung abgebrochen ({type(exc).__name__})') from None


