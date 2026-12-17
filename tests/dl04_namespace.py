"""Opt-in pasta preflight with synthetic inputs and no forwarded traffic."""
import json
import os
import subprocess
import tempfile
from pathlib import Path

from tools import dl04_delivery as evidence
from tools import dl04_endurance as trial
from tools import dl04_pcap as pcap
from tools import dl04_record as record

from .test_dl04_session_probe import PRIVATE


def fixture():
    values = dict(PRIVATE, DL04_TEST_HOST='test.invalid', DL04_TEST_PORT='2465',
                  DL04_TEST_SECURITY='tls', DL04_TEST_USERNAME='fixture',
                  DL04_TEST_PASSWORD='mail-secret', DL04_TEST_FROM='a@example.invalid',
                  DL04_TEST_TO='b@example.invalid', DL04_TEST_MAIL_TIMEZONE='UTC')
    return ''.join(f'{k}={v}\n' for k, v in values.items())


def check_child(directory):
    config = directory / 'fixture.env'
    evidence.create(config, fixture().encode())
    # Keep the actual worker invocation. Disable forwarding and address configuration
    # for this check, which never passes --live or reads an operator's secrets.
    command = record._command(directory, 'dl04_endurance', ['--phase', 'pilot', '--secrets-file', str(config)])
    child = command[command.index('--') + 1:]
    offline = ['/usr/bin/pasta', '-f', '-q', '-4', '--no-map-gw', '--no-tcp', '--no-udp', '--no-icmp',
               '--no-dhcp', '-D', 'none', '--pcap', str(directory / pcap.RAW), '--', *child]
    outcome = subprocess.run(offline, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env={k: v for k, v in os.environ.items() if k != 'SSLKEYLOGFILE'},
                             umask=0o077, timeout=30, check=True)
    report = json.loads(outcome.stdout)
    with pcap.private_file(directory / 'result.private.json') as file:
        result = json.load(file)
    rows, clean = pcap.read_events(directory)
    return (report['environment_ready'] is True and report['network'] is False
            and report['image'] is False and report['alerts'] is False
            and result == {'exit': 0, 'recorder_failed': False}
            and clean and [row.get('event') for row in rows] == ['ready', 'finished'])


def main():
    host = isolated = False
    try:
        host = trial.ready()
        if host:
            with tempfile.TemporaryDirectory(dir=Path.home().resolve()) as tmp:
                isolated = check_child(Path(tmp))
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        isolated = False
    print(json.dumps({'host_ready': host, 'isolated_ready': isolated}))
    return 0 if host and isolated else 1


if __name__ == '__main__':
    raise SystemExit(main())
