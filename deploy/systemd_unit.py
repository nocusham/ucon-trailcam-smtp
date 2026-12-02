"""Render a systemd unit from a completed, private development installation.

This command only prints a unit. It never invokes systemctl, starts a worker,
creates a service account, copies credentials or installs a unit.
"""
import argparse
import json
import os
from pathlib import Path
import pwd
import re
import stat
import sys

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from deploy.maintenance import MARKER, PENDING


def safe_path(value):
    path = Path(value).expanduser().absolute()
    text = str(path)
    # Support spaces and printable Unicode, but avoid unit syntax,
    # percent specifiers and environment expansion in all directives.
    if (not all(ch.isprintable() for ch in text)
            or any(ch in text for ch in ('%', '$', '"', "'", '\\'))
            or text != text.strip() or any(part != part.strip() for part in path.parts)
            or path.resolve(strict=True) != path):
        raise ValueError('Unsupported or noncanonical installation path')
    return path


def private(path, uid, *, directory=False, modes=(0o600,)):
    info = path.lstat()
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if (not kind(info.st_mode) or info.st_uid != uid
            or stat.S_IMODE(info.st_mode) not in modes
            or (not directory and info.st_nlink != 1)):
        raise ValueError('Unsafe installation layout')
    return info


def installation(directory, uid):
    root = safe_path(directory)
    private(root, uid, directory=True, modes=(0o700,))
    for name in ('config', 'data', 'media', 'logs', 'backups', '.venv'):
        private(root/name, uid, directory=True, modes=(0o700,))
    marker = root/'install-info.json'
    info = private(marker, uid)
    if info.st_size > 65536:
        raise ValueError('Invalid installation marker')
    data = json.loads(marker.read_text(encoding='utf-8'))
    if (not isinstance(data,dict) or data.get('format') != 1
            or data.get('status') != 'development-only'
            or data.get('directory') != str(root)
            or not re.fullmatch(r'[0-9a-f]{40}',str(data.get('source_commit','')))):
        raise ValueError('Installation marker mismatch')
    private(root/'config/config.toml',uid)
    private(root/'config/.env',uid,modes=(0o400,0o600))
    py = root/'.venv/bin/python'
    # venv Python is often a symlink to the system interpreter.
    if not py.is_file() or not os.access(py,os.X_OK):
        raise ValueError('Missing installation interpreter')
    if not (root/'.venv/pyvenv.cfg').is_file():
        raise ValueError('Missing virtual environment')
    return root


def quote(text):
    # safe_path has already refused expansion/escape characters.
    return '"' + str(text) + '"'


def render(directory, mode, *, user=None, download=False, send=False, send_alerts=False,
           interval=60):
    if mode not in ('user','system'):
        raise ValueError('Unknown unit mode')
    if type(interval) is not int or not 10 <= interval <= 900:
        raise ValueError('Interval must be 10–900 seconds')
    if mode == 'user':
        if user is not None:
            raise ValueError('User units use the current account')
        uid = os.geteuid()
        account_line = ''
        target = 'default.target'
        ordering = ''
    else:
        if not isinstance(user,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*',user):
            raise ValueError('Explicit non-root system account required')
        uid = pwd.getpwnam(user).pw_uid
        account_line = f'User={user}\n'
        target = 'multi-user.target'
        ordering = 'Wants=network-online.target\nAfter=network-online.target\n'
    if uid == 0:
        raise ValueError('Root runtime forbidden')
    root = installation(directory,uid)
    args = [quote(root/'.venv/bin/python'), '-I', '-u', '-m', 'ucon_trailcam_smtp.trailcam_service',
            '--config',quote(root/'config/config.toml'), '--queue-db',quote(root/'data/events.sqlite3'),
            '--output-dir',quote(root/'media'), '--loop','--interval',str(interval)]
    for enabled,flag in ((download,'--download'),(send,'--send'),(send_alerts,'--send-alerts')):
        if enabled:
            args.append(flag)
    return (
        '# Development template; review before installing. No automatic activation.\n'
        '[Unit]\nDescription=Ucon trail camera SMTP bridge\n'
        + ordering +
        f'ConditionPathExists=!{root/MARKER}\n'
        f'ConditionPathExists=!{root/PENDING}\n'
        f'ConditionPathExists={root/"install-info.json"}\n'
        'StartLimitIntervalSec=600\nStartLimitBurst=3\n'
        '\n[Service]\nType=simple\n' + account_line +
        f'WorkingDirectory={root}\n'
        f'Environment={quote("UCON_SECRETS_FILE="+str(root/"config/.env"))}\n'
        'UMask=0077\nNoNewPrivileges=true\n'
        'ExecStart=' + ' '.join(args) + '\n'
        'Restart=on-failure\nRestartSec=60s\n'
        'KillSignal=SIGINT\nSuccessExitStatus=130 SIGINT\nTimeoutStopSec=90s\n'
        'StandardOutput=journal\nStandardError=journal\n'
        '\n[Install]\nWantedBy=' + target + '\n'
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,allow_abbrev=False)
    parser.add_argument('--directory',required=True,type=Path)
    parser.add_argument('--mode',required=True,choices=('user','system'))
    parser.add_argument('--user',help='Existing non-root account for system mode')
    parser.add_argument('--interval',type=int,default=60)
    parser.add_argument('--download',action='store_true')
    parser.add_argument('--send',action='store_true')
    parser.add_argument('--send-alerts',action='store_true')
    args = parser.parse_args(argv)
    try:
        output = render(args.directory,args.mode,user=args.user,download=args.download,
                        send=args.send,send_alerts=args.send_alerts,interval=args.interval)
    except (OSError,ValueError,KeyError,TypeError) as exc:
        print(f'Unit generation failed ({type(exc).__name__}).',file=sys.stderr)
        return 1
    print(output,end='')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
