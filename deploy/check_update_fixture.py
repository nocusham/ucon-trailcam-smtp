"""S5.2 synthetic state helper. Only use in the disposable check-update workspace."""
from contextlib import closing
import hashlib
from importlib import metadata, util
import json
from pathlib import Path
import sqlite3
import sys
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from deploy.schema_compatibility import DDL, check_schema
from deploy.config_compatibility import check_config
from deploy.state_backup import verify_backup
from deploy.program_backup import verify_program, read_info, check_artifact
from deploy.backup_rotation import verified_group
from ucon_trailcam_smtp.event_queue import open_queue
from ucon_trailcam_smtp.cloud_intake import init_intake
from ucon_trailcam_smtp.camera_telemetry import init_telemetry
from ucon_trailcam_smtp.download_retry import init_retry
from ucon_trailcam_smtp.queue_download import batch_lock
from PIL import Image


def check_environment(root):
    """Match both the installed distribution and import path to this exact program."""
    with zipfile.ZipFile(root/'artifacts/current.zip') as archive:
        pins = archive.read('deploy/requirements-reference.txt').decode().splitlines()
    name = 'p4p-camera-sdk'
    expected = [line.split('==')[1] for line in pins if line.startswith(name + '==')]
    try:
        version = metadata.version(name)
    except metadata.PackageNotFoundError:
        version = None
    assert expected == ([] if version is None else [version])
    assert (util.find_spec(name.replace('-', '_')) is not None) == bool(expected)
    print('Runtime matches retained bundle. Camera SDK present:', bool(expected))


def migrate(root):
    cfg = root/'config/config.toml'
    check_environment(root)
    with cfg.open('a') as out:
        out.write('\n[cameras.download]\nreader = "native"\ncamera_timezone = "UTC"\n')
    check_config(cfg, root/'config/.env')
    from ucon_trailcam_smtp.camera_smtp import load_profiles
    profile, = load_profiles(cfg)
    assert (profile.reader, profile.camera_timezone) == ('native', 'UTC')
    print('Explicit native profile verified offline by the previous program.')


def append(root, db, name, stamp, *, uncertain=False):
    uid = 'held' if uncertain else 'fixture'
    path = root/'media'/f'{name}.jpg'
    assert not path.exists()
    Image.new('RGB',(16,16),(stamp % 255,50,100)).save(path,format='JPEG')
    path.chmod(0o600)
    raw = path.read_bytes()
    with db:
        db.execute('INSERT INTO events VALUES (?,?,?,?,?)',
                   (uid, name, stamp, json.dumps({'type': 1, 'itemid': name, 'et_utc': stamp}),
                    'uncertain' if uncertain else 'sent'))
        db.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?)',
                   (uid,name,stamp,str(path),hashlib.sha256(raw).hexdigest(),
                    len(raw),16,16))
        db.execute('INSERT INTO deliveries (camera_uid,itemid,message_id,started_utc,accepted_utc) VALUES (?,?,?,?,?)',
                   (uid,name,f'<{name}@example.invalid>',stamp+10,None if uncertain else stamp+20))


def seed(root):
    check_environment(root)
    cfg = root/'config/config.toml'
    cfg.write_text(cfg.read_text().replace('REPLACE_WITH_CAMERA_UID','fixture'))
    (root/'config/.env').write_text('UCON_ACCOUNT=fixture@example.invalid\nUCON_PASSWORD=synthetic-only\nSMTP_PASSWORD=synthetic-only\n')
    check_config(cfg,root/'config/.env')
    queue = root/'data/events.sqlite3'
    assert not queue.exists()
    with closing(open_queue(queue)) as db:
        init_intake(db,['fixture'],100)
        init_telemetry(db)
        init_retry(db)
        with db:
            db.execute(DDL['downloads'])
            db.execute(DDL['deliveries'])
        append(root,db,'first',100)
        check_schema(db)
    queue.chmod(0o600)
    with batch_lock(queue):
        pass


def later(root):
    queue = root/'data/events.sqlite3'
    with batch_lock(queue), closing(sqlite3.connect(queue)) as db:
        append(root,db,'second',200)


def receipts(path):
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as db:
        assert db.execute('PRAGMA integrity_check').fetchall() == [('ok',)]
        check_schema(db)
        return db.execute('SELECT itemid,accepted_utc FROM deliveries ORDER BY itemid').fetchall()


def verify(root,group,old,new,old_sha,new_sha):
    import ucon_trailcam_smtp as package
    check_environment(root)
    assert Path(sys.prefix) == root/'.venv'
    assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert metadata.version('ucon-trailcam-smtp') == '0.0.0.dev0'
    info = read_info(root/'install-info.json')[1]
    assert (info['source_commit'],info['bundle_sha256'],info['directory']) == (new,new_sha,str(root))
    check_artifact(root/'artifacts/current.zip',info)
    previous = verify_program(group/'program-backup')
    assert (previous['source_commit'],previous['bundle_sha256']) == (old,old_sha)
    assert verify_backup(group/'state-backup')['event_counts'] == {'sent':1}
    assert verify_backup(group/'apply-state')['event_counts'] == {'sent':2}
    assert receipts(group/'state-backup/state/events.sqlite3') == [('first',120)]
    expected = [('first',120),('second',220)]
    assert receipts(group/'apply-state/state/events.sqlite3') == expected
    assert receipts(root/'data/events.sqlite3') == expected
    assert not (group/'failed.json').exists()
    assert (group/'previous-venv').is_dir()
    assert (group/'applied.json').is_file()
    verified_group(root,group)
    assert not any((root/'logs').iterdir())
    assert {p.name for p in (root/'media').iterdir()} == {'first.jpg','second.jpg'}
    assert {p.name for p in (root/'backups').iterdir()} == {group.name}
    print('Verified preparation snapshot: 1 receipt; apply snapshot and current queue: 2 receipts.')
    print('Verified old program backup, new installed bundle and rotation seal.')


def append_next(root, step):
    assert step in (1,2,3)
    queue = root/'data/events.sqlite3'
    with batch_lock(queue), closing(sqlite3.connect(queue)) as db:
        assert db.execute("SELECT count(accepted_utc) FROM deliveries").fetchone() == (step+1,)
        append(root,db,f'rollback-{step}',(step+2)*100)
        if step == 1:
            # New evidence created under the candidate, after the update snapshots.
            # Another camera can still submit while this one is held.
            append(root, db, 'uncertain', 350, uncertain=True)
            with db:
                db.execute(DDL['smtp_pacing'])
                db.execute('INSERT INTO smtp_pacing VALUES (1,?)', (360 * 10**9,))
                db.execute(DDL['delivery_routes'])
                db.execute('INSERT INTO delivery_routes VALUES (?,?,?)',
                           ('held', 'uncertain', '{"host":"test.example.invalid"}'))
                db.execute("INSERT INTO events VALUES ('held','retry',340,?, 'pending')", ('{"type":1}',))
                db.execute("INSERT INTO download_retries VALUES ('held','retry',345,645,1,345,345,345,'missing')")
        check_holds(db)


def check_holds(db):
    from ucon_trailcam_smtp.automatic_receipts import list_uncertain
    from ucon_trailcam_smtp.history_receipts import camera_uncertain
    assert camera_uncertain(db, 'held') and not camera_uncertain(db, 'fixture')
    group, = list_uncertain(db, 'held')
    assert (group.message_id, group.started_utc, group.items) == (
        '<uncertain@example.invalid>', 360, (('uncertain', 350),))
    assert json.loads(group.route_json) == {'host': 'test.example.invalid'}
    assert db.execute('SELECT last_attempt_ns FROM smtp_pacing').fetchall() == [(360 * 10**9,)]
    assert db.execute('SELECT next_due,failures,reason FROM download_retries').fetchall() == [(645, 1, 'missing')]


def expected_receipts(step):
    return sorted([('first',120),('second',220)] +
                  [(f'rollback-{i}',(i+2)*100+20) for i in range(1,step+1)] +
                  ([('uncertain', None)] if step else []))


def verify_rollback(root,group,old,new,old_sha,new_sha,step):
    import ucon_trailcam_smtp as package
    check_environment(root)
    assert step in (1,2,3)
    assert Path(sys.prefix) == root/'.venv'
    assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert metadata.version('ucon-trailcam-smtp') == '0.0.0.dev0'
    info = read_info(root/'install-info.json')[1]
    assert (info['source_commit'],info['bundle_sha256'],info['directory']) == (new,new_sha,str(root))
    check_artifact(root/'artifacts/current.zip',info)
    previous = verify_program(group/'program-backup')
    assert (previous['source_commit'],previous['bundle_sha256']) == (old,old_sha)
    partial = step == 2
    expected = expected_receipts(step)
    for name in ('state-backup','apply-state'):
        backup = group/name
        manifest = verify_backup(backup,allow_without_media=partial)
        assert manifest['format'] == (2 if partial else 1)
        assert manifest['event_counts'] == {'sent':step+2, 'uncertain':1, 'pending':1}
        assert receipts(backup/'state/events.sqlite3') == expected
        assert (backup/'state/media').is_dir() != partial
    assert receipts(root/'data/events.sqlite3') == expected
    with closing(sqlite3.connect((root/'data/events.sqlite3').as_uri()+'?mode=ro', uri=True)) as db:
        check_holds(db)
    assert not (group/'failed.json').exists()
    verified_group(root,group)
    assert not any((root/'logs').iterdir())
    assert {p.name for p in (root/'media').iterdir()} == {name+'.jpg' for name,_ in expected}
    retained = {'manual-S5-3','update-incomplete'} | {f'update-S5-3-{i}' for i in range(1,step+1)}
    if step < 3:
        retained.add('update-S5-2')
    assert {p.name for p in (root/'backups').iterdir()} == retained
    print(f'Exchange {step}: {len(expected)} receipts preserved; {"partial" if partial else "full"} backup verified.')


def verify_rotation(root):
    backups = root/'backups'
    assert {p.name for p in backups.iterdir()} == {
        'manual-S5-3','update-incomplete','update-S5-3-1','update-S5-3-2','update-S5-3-3'}
    for step in (1,2,3):
        verified_group(root,backups/f'update-S5-3-{step}')
    assert verify_backup(backups/'manual-S5-3')['event_counts'] == {'sent':2}
    assert receipts(backups/'manual-S5-3/state/events.sqlite3') == expected_receipts(0)
    assert receipts(root/'data/events.sqlite3') == expected_receipts(3)
    assert (backups/'update-incomplete/keep.txt').read_text() == 'Synthetic incomplete group; must not rotate.\n'
    print('Rotation verified: oldest completed group removed; three verified groups, manual backup and incomplete group retained.')


if __name__ == '__main__':
    action = sys.argv[1]
    root = Path(sys.argv[2]).resolve(strict=True)
    # Only the exact disposable installation produced by check-update.sh.
    assert root.name == 'install with spaces' and root.parent.name.startswith('ucon-update-check.')
    if action == 'seed':
        seed(root)
    elif action == 'migrate':
        migrate(root)
    elif action == 'later':
        later(root)
    elif action == 'verify':
        verify(root,Path(sys.argv[3]),*sys.argv[4:])
    elif action == 'append-next':
        append_next(root,int(sys.argv[3]))
    elif action == 'verify-rollback':
        verify_rollback(root,Path(sys.argv[3]),*sys.argv[4:8],int(sys.argv[8]))
    elif action == 'verify-rotation':
        verify_rotation(root)
    else:
        raise ValueError('Unknown fixture action')
