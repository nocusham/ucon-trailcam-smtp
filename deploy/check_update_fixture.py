"""S5.2 synthetic state helper. Only use in the disposable check-update workspace."""
from contextlib import closing
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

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


def append(root, db, name, stamp):
    path = root/'media'/f'{name}.jpg'
    assert not path.exists()
    Image.new('RGB',(16,16),(stamp % 255,50,100)).save(path,format='JPEG')
    path.chmod(0o600)
    raw = path.read_bytes()
    with db:
        db.execute('INSERT INTO events VALUES (?,?,?,?,?)',
                   ('fixture',name,stamp,'{"type":1}','sent'))
        db.execute('INSERT INTO downloads VALUES (?,?,?,?,?,?,?,?)',
                   ('fixture',name,stamp,str(path),hashlib.sha256(raw).hexdigest(),
                    len(raw),16,16))
        db.execute('INSERT INTO deliveries (camera_uid,itemid,message_id,started_utc,accepted_utc) VALUES (?,?,?,?,?)',
                   ('fixture',name,f'<{name}@example.invalid>',stamp+10,stamp+20))


def seed(root):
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
    from importlib import metadata
    import ucon_trailcam_smtp as package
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


if __name__ == '__main__':
    action = sys.argv[1]
    root = Path(sys.argv[2]).resolve(strict=True)
    # Only the exact disposable installation produced by check-update.sh.
    assert root.name == 'install with spaces' and root.parent.name.startswith('ucon-update-check.')
    if action == 'seed':
        seed(root)
    elif action == 'later':
        later(root)
    elif action == 'verify':
        verify(root,Path(sys.argv[3]),*sys.argv[4:])
    else:
        raise ValueError('Unknown fixture action')
