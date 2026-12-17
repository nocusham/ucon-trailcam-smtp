"""Run a DL04 test in a fresh pasta network namespace with a private Ethernet PCAP."""
import argparse
import importlib
import importlib.util
import json
import os
import shutil
import signal
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from unittest.mock import patch

from ucon_trailcam_smtp.camera import CameraError, Reason, Stage

from . import dl04_coverage as coverage
from . import dl04_pcap as pcap
from .dl04_evidence import write_json

_PROGRAMS = ('dl04_session', 'dl04_field', 'dl04_inventory', 'dl04_original', 'dl04_service', 'dl04_worker',
             'dl04_endurance')
_DNS = '169.254.1.1'  # Namespace-only translation to the host's configured resolver.
_NS = Path('/proc/self/ns/net')
_USER_NS = Path('/proc/self/ns/user')
_UID_MAP = Path('/proc/self/uid_map')
_ROOT = Path(__file__).resolve().parents[1]
_RESERVE = 32 * 1024**2
_ACTIVE: 'Recorder | None' = None


def isolated() -> bool:
    return _ACTIVE is not None


def event(label: str, reader: str = 'field', number: int = 0, **details) -> None:
    if _ACTIVE:
        _ACTIVE.log(event=label, reader=reader, number=number, **details)


def attempt(data: dict) -> None:
    if _ACTIVE:
        _ACTIVE.log(attempt=data)


def check() -> None:
    if not _ACTIVE or not _ACTIVE.healthy():
        raise CameraError(Stage.OPEN, Reason.FAILED)


def http_hooks(before, after=None) -> dict:
    """Check each sequential HTTP exchange, including the first one after DNS."""
    boundary = None

    async def request(message):
        nonlocal boundary
        if boundary is not None:
            raise ValueError
        before(message)
        boundary = _request_boundary()

    async def response(message):
        nonlocal boundary
        if boundary is None:
            raise ValueError
        _check_https(boundary)
        boundary = None
        if after is not None:
            after()
        check()

    return {'request': [request], 'response': [response]}


def _request_boundary() -> int:
    """Save the current RAW length before the client hands HTTP traffic to the transport."""
    if _ACTIVE is None or not _ACTIVE.healthy(force=True):
        raise ValueError
    return _ACTIVE.last_size


def _check_https(boundary: int) -> None:
    """Require new bidirectional TLS payload after each request starts."""
    if _ACTIVE is None or not _ACTIVE.healthy(force=True):
        raise ValueError
    end = _ACTIVE.last_size
    try:
        coverage.verify(_ACTIVE.raw, boundary, end)
    except (OSError, ValueError, struct.error):
        _ACTIVE.failed = True
        raise ValueError from None
    if _ACTIVE.strict:
        event('exchange', kind='https', begin=boundary, end=end)


def active() -> 'Recorder':
    check()
    return _ACTIVE


def service_workspace() -> Path:
    """Never use an existing queue, media root or installed service configuration."""
    if _ACTIVE is None or not _ACTIVE.healthy(force=True):
        raise ValueError
    root = _ACTIVE.directory / 'service'
    root.mkdir(mode=0o700)
    if not _private(root):
        raise ValueError
    return root


def _private(directory: Path) -> bool:
    info = directory.lstat()
    return (stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o700 and not directory.resolve().is_relative_to(_ROOT))


@dataclass(frozen=True)
class TrialIdentity:
    """Compare the trial controller and its pasta child across namespaces."""
    uid: int
    user_ns: int
    net_ns: int

    @classmethod
    def current(cls) -> 'TrialIdentity':
        return cls(os.geteuid(), _USER_NS.stat().st_ino, _NS.stat().st_ino)

    def matches_child(self) -> bool:
        try:
            if not 0 < self.uid < 2**32 - 1 or self.user_ns <= 0 or self.net_ns <= 0:
                return False
            child = self.current()
            if child.net_ns == self.net_ns:
                return False
            if child.user_ns == self.user_ns:
                return child.uid == self.uid
            # A rootless pasta child can see UID 0. Require exactly one ID,
            # mapped back to the operator who launched this specific trial.
            rows = _UID_MAP.read_text(encoding='ascii').splitlines()
            return (child.uid in (0, self.uid) and len(rows) == 1
                    and rows[0].split() == [str(child.uid), str(self.uid), '1'])
        except (OSError, UnicodeError):
            return False


class Recorder:
    """Observe the capture writer. A failed check is sticky, even during graceful cleanup."""

    def __init__(self, directory: Path):
        self.directory = directory
        self.trial_launcher: TrialIdentity | None = None
        self.raw = directory / pcap.RAW
        self.failed = False
        self.strict = False
        self.limit = pcap.LIMIT
        self.started = time.monotonic()
        self.offset = time.time() - self.started
        self.deadline = float('inf')
        self.last_size = 0
        self.next_check = 0.0
        self.dns_seen = False
        self.previous_reply = 24  # The global PCAP header alone is never evidence of traffic.
        with pcap.private_file(self.raw) as stream:
            pcap.header(stream)
            self.inode = os.fstat(stream.fileno()).st_ino
        self.logfile = (directory / pcap.TIMELINE).open('xb', buffering=0)
        os.fchmod(self.logfile.fileno(), 0o600)

    def healthy(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        if self.failed or (not force and now < self.next_check):
            return not self.failed
        try:
            info = self.raw.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_ino != self.inode or info.st_nlink != 1
                    or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600
                    or not max(24, self.last_size) <= info.st_size < self.limit
                    or now >= self.deadline
                    or (self.strict and abs(time.time() - now - self.offset) >= 0.1)
                    or not _private(self.directory) or shutil.disk_usage(self.directory).free < _RESERVE):
                self.failed = True
            self.last_size = info.st_size
        except OSError:
            self.failed = True
        self.next_check = now + 0.1
        return not self.failed

    def log(self, **fields) -> None:
        # Never obscure a protocol failure or prevent logout if the journal fills up.
        try:
            line = json.dumps(dict(fields, utc_ns=time.time_ns(), monotonic_ns=time.monotonic_ns()),
                              allow_nan=False).encode() + b'\n'
            if self.logfile.write(line) != len(line):
                self.failed = True
        except (OSError, ValueError):
            self.failed = True
        self.healthy(force=True)
        # Each of these milestones requires a new inbound packet. Detect a stalled
        # writer before the next request, even if the file is still readable.
        if fields.get('event') in ('selected', 'wake_ack', 'bound', 'settings_reply', 'list_validated',
                                    'metadata_reply', 'last_block'):
            if self.last_size <= self.previous_reply:
                self.failed = True
            self.previous_reply = self.last_size

    def confirm_dns(self) -> None:
        """Require observed DNS in both directions before allowing the first TLS connection."""
        if self.dns_seen:
            return
        until = time.monotonic() + 1
        while self.healthy(force=True) and time.monotonic() < until:
            seen = set()
            try:
                with pcap.private_file(self.raw) as stream:
                    for _, data, original in pcap.packets(stream):
                        info = pcap.classify(data)
                        if info and info[0] == 'dns' and original == len(data):
                            seen.add(info[1])
                        if len(seen) == 2:
                            self.dns_seen = True
                            return
            except (ValueError, struct.error):
                pass  # The writer may still be appending the last packet.
            time.sleep(0.01)
        self.failed = True
        raise OSError


def _lookup(resolver, recorder: Recorder):
    # Keep libc's address formatting. Resolve names only via the namespace DNS
    # mapping, even on a VM whose /etc/resolv.conf points to a loopback stub.
    original = socket.getaddrinfo

    def resolve(host, port, family=0, type=0, proto=0, flags=0):
        if isinstance(host, bytes):
            host = host.decode('ascii')
        try:
            return original(host, port, family, type, proto, flags | socket.AI_NUMERICHOST)
        except socket.gaierror:
            if flags & socket.AI_NUMERICHOST or family not in (0, socket.AF_INET):
                raise
        if not recorder.healthy(force=True):
            raise OSError
        try:
            answers = resolver.resolve(host, 'A', search=False)
        except Exception:  # noqa: BLE001 - conceal resolver details
            raise socket.gaierror(socket.EAI_AGAIN, 'DNS lookup failed') from None
        recorder.confirm_dns()
        return [row for item in answers for row in original(
            item.address, port, socket.AF_INET, type, proto, flags | socket.AI_NUMERICHOST)]

    return resolve


def _wait_ready(directory: Path, parent_ns: int) -> Recorder:
    if not _private(directory) or _NS.stat().st_ino == parent_ns:
        raise ValueError
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            if (directory / pcap.RAW).stat().st_size >= 24:
                return Recorder(directory)
        except FileNotFoundError:
            pass
        time.sleep(0.02)
    raise TimeoutError


def _worker(directory: Path, parent_ns: int, program: str, args: list[str]) -> int:
    global _ACTIVE
    from dns.resolver import Resolver

    if program not in (*_PROGRAMS, 'check_dns') or _ACTIVE:
        raise ValueError
    os.umask(0o077)
    recorder = _wait_ready(directory, parent_ns)
    resolver = Resolver(configure=False)
    resolver.nameservers = [_DNS]
    resolver.timeout = 1.0
    resolver.lifetime = 2.0
    _ACTIVE = recorder
    code = 1
    try:
        recorder.log(event='ready')
        check()
        if program == 'dl04_endurance':
            uid, user_ns, *args = args
            recorder.trial_launcher = TrialIdentity(int(uid), int(user_ns), parent_ns)
        with patch.object(socket, 'getaddrinfo', _lookup(resolver, recorder)):
            if program == 'check_dns':
                recorder.limit = 1024**2
                recorder.deadline = recorder.started + 60
                signal.alarm(60)
                event('dns_check')
                check()
                socket.getaddrinfo('portal-uni-acc.ubiam.com.', 443, socket.AF_INET, socket.SOCK_STREAM)
                code = 0
            else:
                code = importlib.import_module('tools.' + program).main(args)
    except (KeyboardInterrupt, Exception):  # noqa: BLE001 - private child errors stay local
        recorder.log(event='interrupted')
    finally:
        if program in ('check_dns', 'dl04_endurance'):
            signal.alarm(0)
        _ACTIVE = None
        recorder.log(event='finished', exit_code=code)
        try:
            os.fsync(recorder.logfile.fileno())
        finally:
            recorder.logfile.close()
        write_json(directory, 'result.private.json', {'exit': code, 'recorder_failed': recorder.failed})
    return code


def _command(directory: Path, program: str, args: list[str]) -> list[str]:
    if program == 'dl04_endurance':
        launcher = TrialIdentity.current()
        parent_ns = launcher.net_ns
        args = [str(launcher.uid), str(launcher.user_ns), *args]
    else:
        parent_ns = _NS.stat().st_ino
    return ['/usr/bin/pasta', '-f', '-q', '-4', '--config-net', '--no-map-gw',
            '-t', 'none', '-u', 'none', '-T', 'none', '-U', 'none',
            '--dns-forward', _DNS, '--pcap', str(directory / pcap.RAW), '--',
            sys.executable, '-E', '-s', '-B', '-m', 'tools.dl04_record',
            '--worker', str(directory), str(parent_ns), program, *args]


def _dependencies() -> bool:
    return (sys.platform == 'linux' and os.access('/usr/bin/pasta', os.X_OK)
            and importlib.util.find_spec('dns') is not None and _NS.exists())


def _supported() -> bool:
    return os.geteuid() != 0 and _dependencies()


def trial_supported() -> bool:
    if _ACTIVE is None:
        return _supported()
    launcher = _ACTIVE.trial_launcher
    return (launcher is not None and launcher.matches_child() and _dependencies()
            and _ACTIVE.healthy(force=True))


def inspect_capture(directory: Path, process_exit: int | None = None) -> dict:
    """Recheck a private capture. Only the live controller can record normal termination."""
    if not _private(directory):
        raise ValueError
    offline = process_exit is None
    code = None
    prior: dict = {}
    healthy = False
    try:
        with pcap.private_file(directory / 'result.private.json') as file:
            result = json.load(file)
        if isinstance(result, dict) and type(result.get('exit')) is int and result['exit'] in (0, 1, 2):
            code = result['exit']
            if offline:
                with pcap.private_file(directory / 'capture-summary.json') as file:
                    prior = json.load(file)
                healthy = isinstance(prior, dict) and prior.get('status') == 'checked'
            else:
                healthy = process_exit in (0, code)
            healthy = healthy and result.get('recorder_failed') is False
    except (OSError, ValueError):
        pass  # Still review any intact prefix. Missing completion evidence is a failure.
    report = pcap.review(directory, save=not offline, recorder_ok=healthy)
    if offline and healthy and any(prior.get(key) != report[key] for key in ('packets', 'captured')):
        report['status'] = 'incomplete'
    output = {'capture': report, 'probe_exit': code}
    if offline and report['status'] == 'checked' and report['attempts_reconciled']:
        from . import dl04_repeats

        try:
            output['inbound_kcp'] = dl04_repeats.review(directory)
        except OverflowError:
            output['inbound_kcp'] = None
    return output


def _report(directory: Path, process_exit: int | None = None) -> int:
    output = inspect_capture(directory, process_exit)
    print(json.dumps(output))
    code = output['probe_exit']
    if output['capture']['status'] != 'checked' or code is None:
        return 1
    return 0 if process_exit is None else code


def launch(program: str, argv: list[str] | None) -> int:
    """The controller never opens a network socket. No fallback to an uncaptured probe."""
    from .dl04_field import revision

    stage = 'dependencies'
    try:
        if not _supported():
            raise ValueError
        stage = 'private_directory'
        home = Path.home().resolve()
        if (home.is_relative_to(_ROOT) or home.stat().st_uid != os.geteuid()
                or shutil.disk_usage(home).free < _RESERVE + pcap.LIMIT):
            raise ValueError
        directory = Path(tempfile.mkdtemp(prefix='dl04-packets-', dir=home))
        if not _private(directory):
            raise ValueError
        print('Keep this capture directory private:', directory, flush=True)
        write_json(directory, 'run.private.json', {
            'program': program, 'revision': revision(), 'format': 1, 'capture': 'pasta-tap-ipv4',
        })
        stage = 'namespace_or_recorder'
        env = {k: v for k, v in os.environ.items() if k != 'SSLKEYLOGFILE'}
        command = _command(directory, program, sys.argv[1:] if argv is None else argv)
        with (directory / 'startup.private.log').open('xb') as log:
            os.fchmod(log.fileno(), 0o600)
            process = subprocess.run(command, env=env, stderr=log, umask=0o077, check=False)
        stage = 'capture_review' if (directory / pcap.TIMELINE).exists() else stage
        return _report(directory, process.returncode)
    except (OSError, ValueError, KeyError, TypeError, ImportError, struct.error, KeyboardInterrupt):
        print(json.dumps({'capture': 'incomplete', 'stopped': stage}))
        return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check-dns', action='store_true', help='Record one DNS lookup. No login or wake.')
    mode.add_argument('--review', type=Path, help='Recheck an existing private run offline.')
    args = parser.parse_args(argv)
    if args.check_dns:
        return launch('check_dns', [])
    try:
        return _report(args.review)
    except (OSError, ValueError, KeyError, TypeError, struct.error):
        print(json.dumps({'capture': 'unreadable'}))
        return 1


if __name__ == '__main__':
    if sys.argv[1:2] == ['--worker']:
        # Import the canonical instance also used by the CLI modules.
        dl04_record = importlib.import_module("tools.dl04_record")
        raise SystemExit(dl04_record._worker(Path(sys.argv[2]), int(sys.argv[3]), sys.argv[4], sys.argv[5:]))
    raise SystemExit(main())
