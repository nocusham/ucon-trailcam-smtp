"""Checkout-only DL04 readiness probe. No network access without --live."""
import argparse
import asyncio
import json
import logging
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic

from ucon_trailcam_smtp.camera import (
    CameraError,
    ReadSession,
    Reason,
    Stage,
    discover,
    select_device,
)
from ucon_trailcam_smtp.camera.dl04_relay import (
    DL04Reader,
    SessionEvidence,
    relay_address,
)
from ucon_trailcam_smtp.camera.ucon import UconAccount
from ucon_trailcam_smtp.local_credentials import read_secret_values


@dataclass
class Attempt:
    session: SessionEvidence | None = None
    idle_ms: int | None = None
    ready_ms: int | None = None
    elapsed_ms: int | None = None
    error_stage: Stage | None = None
    error_reason: Reason | None = None


async def run(values: dict[str, str], *, live: bool, reconnect_after: int | None) -> int:
    uid = values.get('DL04_UID', '')
    if not uid.isascii() or not uid.isprintable() or uid != uid.strip() or not 1 <= len(uid) <= 20:
        raise ValueError
    relay = str(relay_address(values.get('DL04_RELAY_IPV4', '')))
    attempts: list[Attempt] = []

    def factory(selected: str, password: str) -> DL04Reader:
        reader = DL04Reader(selected, password, relay=relay)
        attempts[-1].session = reader.evidence
        return reader

    account = UconAccount(values, reader_factory=factory)
    if not live:
        print(json.dumps({'preflight': 'ok', 'network': False}))
        return 0

    previous_end = None
    for _ in range(2 if reconnect_after is not None else 1):
        if previous_end is not None and reconnect_after is not None:
            await asyncio.sleep(reconnect_after)
        attempt = Attempt()
        attempts.append(attempt)
        start = None
        try:
            device = select_device(await discover(account), uid=uid)
            start = monotonic()
            if previous_end is not None:
                attempt.idle_ms = round((start - previous_end) * 1000)
            with ReadSession(device):
                attempt.ready_ms = round((monotonic() - start) * 1000)
        except CameraError as error:
            attempt.error_stage = error.stage
            attempt.error_reason = error.reason
        if start is not None:
            previous_end = monotonic()
            attempt.elapsed_ms = round((previous_end - start) * 1000)
        print(json.dumps({'attempt': len(attempts), **asdict(attempt)}), flush=True)
        if (attempt.ready_ms is None or not attempt.session or not attempt.session.local_closed
                or attempt.error_reason not in (None, Reason.UNCONFIRMED)):
            return 1
    return 2 if any(a.error_reason == Reason.UNCONFIRMED for a in attempts) else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--secrets-file', type=Path, required=True,
                        help='Private test file. The default action only validates this file locally.')
    parser.add_argument('--live', action='store_true',
                        help='Use the owner account and wake the selected DL04 for one read-only session.')
    parser.add_argument('--reconnect-after', type=int, metavar='SECONDS',
                        help='Opt into one more session after local closure and this idle interval.')
    args = parser.parse_args(argv)
    if args.reconnect_after is not None and (not args.live or args.reconnect_after <= 0):
        parser.error('--reconnect-after requires --live and a positive number of seconds')
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        values = read_secret_values({}, path=args.secrets_file)
        return asyncio.run(run(values, live=args.live, reconnect_after=args.reconnect_after))
    except (CameraError, ValueError):
        print(json.dumps({'error': 'invalid_private_configuration'}))
        return 1
    except KeyboardInterrupt:
        print(json.dumps({'error': 'interrupted'}))
        return 1
    except Exception:  # noqa: BLE001 - suppress private exception details at the CLI boundary
        print(json.dumps({'error': 'probe_failed'}))
        return 1
    finally:
        logging.disable(previous)


if __name__ == '__main__':
    raise SystemExit(main())
