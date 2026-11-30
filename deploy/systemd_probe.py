"""Local-only S5.5 systemd probe, never execute a camera worker."""
import os
from pathlib import Path
import signal
import sys
import time

import ucon_trailcam_smtp as package


def main():
    work, root = (Path(p).resolve(strict=True) for p in sys.argv[1:])
    assert work.name.startswith('ucon-install-check.')
    assert root == work/'install with spaces'
    assert Path.cwd() == root
    assert Path(sys.prefix) == root/'.venv'
    assert Path(package.__file__).resolve().is_relative_to(Path(sys.prefix))
    assert os.geteuid() == work.stat().st_uid != 0
    assert os.environ.get('UCON_SECRETS_FILE') == str(root/'config/.env')
    assert os.umask(0o077) == 0o077
    assert 'NoNewPrivs:\t1' in Path('/proc/self/status').read_text().splitlines()
    pid = os.getpid()

    def record(name, value):
        with (work/name).open('a') as stream:
            stream.write(value+'\n')

    def stop(signum, frame):
        record('probe-stops', f'stopped {pid}')
        print(f'S55C STOP {pid}',flush=True)
        raise SystemExit(0)

    signal.signal(signal.SIGINT,stop)
    pending = work/'probe-ready.pending'
    pending.write_text(str(pid)+'\n')
    print(f'S55C READY {pid}',flush=True)
    pending.replace(work/'probe-ready')
    while True:
        request = work/'probe-fail'
        if request.exists():
            request.unlink()
            record('probe-failures',f'failed {pid}')
            print(f'S55C FAIL {pid}',flush=True)
            return 42
        time.sleep(0.1)


if __name__ == '__main__':
    raise SystemExit(main())
