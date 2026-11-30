"""Conservative post-success rotation of managed update groups.

All writers and maintenance must remain stopped; caller holds queue lock.
Never traverse symlinks, mount points or foreign-owned paths. A changed,
unsealed, incomplete or failed group is retained for manual inspection.
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import uuid
import zipfile

from deploy.install import write_private
from deploy.program_backup import read_info, verify_program
from deploy.state_backup import BackupError, verify_backup
from deploy.systemd_unit import private

KEEP = 3
SEAL = 'rotation.json'
GROUP = re.compile(r'update-[A-Za-z0-9_-]{1,64}')
EXPECTED = frozenset(('state-backup','program-backup','candidate','prepared.json',
                      'apply-state','applying.json','applied.json','previous-venv',
                      'previous-bundle.zip','previous-install-info.json'))


def read_json(path):
    if private(path,os.geteuid()).st_size > 65536:
        raise BackupError('Oversized rotation marker')
    data = json.loads(path.read_text())
    if not isinstance(data,dict):
        raise BackupError('Invalid rotation marker')
    return data


def timestamp(value):
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None or parsed.utcoffset() != dt.timedelta(0):
        raise BackupError('Expected UTC update timestamp')
    return parsed


def mount_paths():
    # Linux mountinfo includes same-device bind mounts, unlike ismount().
    paths = set()
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        fields = line.split()
        paths.add(Path(re.sub(r'\\([0-7]{3})',lambda m: chr(int(m[1],8)),fields[4])))
    return paths


def tree_digest(group):
    """Hash private tree names, types, modes, contents and link text.

    Symlinks in a venv are normal; their targets are never opened.
    Reject hardlinked files, special files, nested mounts and unsafe owners.
    """
    if group.resolve() != group:
        raise BackupError('Noncanonical rotation group')
    root = private(group,os.geteuid(),directory=True,modes=(0o700,))
    mounts = mount_paths()
    digest = hashlib.sha256()

    def walk(folder):
        if folder in mounts:
            raise BackupError('Mount in update group')
        for path in sorted(folder.iterdir()):
            relative = path.relative_to(group).as_posix()
            if relative == SEAL:
                continue
            info = path.lstat()
            mode = stat.S_IMODE(info.st_mode)
            if (info.st_uid != os.geteuid() or info.st_dev != root.st_dev
                    or path in mounts):
                raise BackupError('Unsafe update group entry')
            if stat.S_ISLNK(info.st_mode):
                record = [relative,'link',os.readlink(path)]
            elif stat.S_ISDIR(info.st_mode):
                if mode & 0o022:
                    raise BackupError('Unsafe update directory')
                record = [relative,'directory',mode]
            elif stat.S_ISREG(info.st_mode):
                if info.st_nlink != 1 or mode & 0o022:
                    raise BackupError('Unsafe update file')
                fd = os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(fd,'rb') as stream:
                    opened = os.fstat(stream.fileno())
                    if (opened.st_dev,opened.st_ino) != (info.st_dev,info.st_ino):
                        raise BackupError('Update file changed during rotation')
                    sha = hashlib.file_digest(stream,'sha256').hexdigest()
                record = [relative,'file',mode,info.st_size,sha]
            else:
                raise BackupError('Special file in update group')
            digest.update((json.dumps(record,ensure_ascii=True,separators=(',',':'))+'\n').encode())
            if stat.S_ISDIR(info.st_mode):
                walk(path)
    walk(group)
    return digest.hexdigest()


def completed(root, group, *, sealed):
    if (group.parent != root/'backups' or group.resolve() != group
            or not GROUP.fullmatch(group.name)):
        raise BackupError('Invalid rotation group')
    private(group,os.geteuid(),directory=True,modes=(0o700,))
    if {p.name for p in group.iterdir()} != EXPECTED | ({SEAL} if sealed else set()):
        raise BackupError('Unexpected update group contents')
    prepared, applying, applied = [read_json(group/name) for name in
                                   ('prepared.json','applying.json','applied.json')]
    if (any(type(x.get('format')) is not int or x['format'] != 1
            or x.get('directory') != str(root) for x in (prepared,applying,applied))
            or prepared.get('status') != 'prepared-only'
            or applied.get('status') != 'applied'
            or applying != dict(applied,status='applying')
            or type(prepared.get('media_included')) is not bool
            or applied.get('previous_commit') != prepared.get('previous_commit')
            or applied.get('source_commit') != prepared.get('candidate_commit')
            or applied.get('bundle_sha256') != prepared.get('candidate_sha256')):
        raise BackupError('Update markers disagree')
    when = timestamp(applied['applied_utc'])
    return prepared,applied,when


def seal_group(root,group):
    prepared,applied,_ = completed(root,group,sealed=False)
    digest = tree_digest(group)
    old = verify_program(group/'program-backup')
    if (old['directory'] != str(root)
            or old['source_commit'] != prepared['previous_commit']
            or old['bundle_sha256'] != prepared['previous_sha256']
            or read_info(group/'previous-install-info.json')[1] != old):
        raise BackupError('Previous program differs from backup')
    from deploy.program_backup import check_artifact
    check_artifact(group/'previous-bundle.zip',old)
    for name in ('state-backup','apply-state'):
        saved = verify_backup(group/name,allow_without_media=not prepared['media_included'])
        if (saved['format'] != (1 if prepared['media_included'] else 2)
                or saved['original_media'] != str(root/'media')
                or saved['event_counts'] != (prepared if name == 'state-backup' else applied)['event_counts']):
            raise BackupError('Update state backup differs from markers')
    candidate = group/'candidate'
    private(candidate,os.geteuid(),directory=True,modes=(0o700,))
    if {p.name for p in candidate.iterdir()} != {'.venv','config','data','media','logs','backups','artifacts','install-info.json'}:
        raise BackupError('Unexpected candidate contents')
    for name in ('data','media','logs','backups'):
        path = candidate/name
        private(path,os.geteuid(),directory=True,modes=(0o700,))
        if any(path.iterdir()):
            raise BackupError('Candidate has been used')
    for folder,names in (('artifacts',{'current.zip'}),('config',{'config.toml','.env'})):
        private(candidate/folder,os.geteuid(),directory=True,modes=(0o700,))
        if {p.name for p in (candidate/folder).iterdir()} != names:
            raise BackupError('Unexpected candidate contents')
    _, new = read_info(candidate/'install-info.json')
    if (new['directory'] != str(candidate)
            or new['source_commit'] != applied['source_commit']
            or new['bundle_sha256'] != applied['bundle_sha256']):
        raise BackupError('Candidate marker mismatch')
    check_artifact(candidate/'artifacts/current.zip',new)
    with zipfile.ZipFile(candidate/'artifacts/current.zip') as archive:
        for name,entry in (('config.toml','config/config.example.toml'),('.env','config/.env.example')):
            path = candidate/'config'/name
            private(path,os.geteuid())
            if path.read_bytes() != archive.read(entry):
                raise BackupError('Candidate configuration changed')
    record = {'format':1,'directory':str(root),'group':group.name,
              'applied_utc':applied['applied_utc'],'tree_sha256':digest}
    # A partial write cannot pass later verification. Do not replace a seal.
    write_private(group/SEAL,(json.dumps(record,sort_keys=True)+'\n').encode())


def verified_group(root,group):
    _,applied,when = completed(root,group,sealed=True)
    expected = {'format':1,'directory':str(root),'group':group.name,
                'applied_utc':applied['applied_utc'],'tree_sha256':tree_digest(group)}
    if read_json(group/SEAL) != expected:
        raise BackupError('Update group changed since completion')
    return when,applied


def rotate(root,current):
    """Seal current, then keep it plus two newest other verified groups.

    Unknown groups are not counted toward the limit and are never removed.
    Caller holds queue lock and has stopped other maintenance.
    """
    private(root/'backups',os.geteuid(),directory=True,modes=(0o700,))
    if not shutil.rmtree.avoids_symlink_attacks:
        raise BackupError('Safe recursive removal unavailable')
    seal_group(root,current)
    _,applied = verified_group(root,current)
    _,info = read_info(root/'install-info.json')
    if (info['source_commit'],info['bundle_sha256'],info.get('installed_utc')) != (
            applied['source_commit'],applied['bundle_sha256'],applied['applied_utc']):
        raise BackupError('Current update does not match installation')
    eligible = []
    retained = 0
    for group in sorted((root/'backups').iterdir()):
        if group == current or not GROUP.fullmatch(group.name):
            continue
        try:
            when,_ = verified_group(root,group)
        except (OSError,ValueError,KeyError,TypeError,RecursionError):
            retained += 1
            continue
        eligible.append((when,group))
    eligible.sort(reverse=True)
    removed = 0
    for _,group in eligible[KEEP-1:]:
        # Revalidate immediately before removal; never follow a changed path.
        verified_group(root,group)
        quarantine = group.with_name('.rotation-'+uuid.uuid4().hex)
        if quarantine.exists() or quarantine.is_symlink():
            raise BackupError('Rotation quarantine already exists')
        group.rename(quarantine)
        # Interrupted removals remain under a non-eligible name. No retry.
        shutil.rmtree(quarantine)
        removed += 1
    return removed,retained
