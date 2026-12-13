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

    @property
    def can_reconnect(self) -> bool:
        return (self.ready_ms is not None and self.session is not None and self.session.local_closed
                and self.error_reason in (None, Reason.UNCONFIRMED))


class SessionProbe:
    """Share one account between sequential observations, never a live reader."""

    def __init__(self, values: dict[str, str]):
        uid = values.get('DL04_UID', '')
        if not uid.isascii() or not uid.isprintable() or uid != uid.strip() or not 1 <= len(uid) <= 20:
            raise ValueError
        self.uid = uid
        self.relay = str(relay_address(values.get('DL04_RELAY_IPV4', '')))
        self.account = UconAccount(values, reader_factory=self._factory)
        self.previous_end: float | None = None
        self.attempt = Attempt()

    def _factory(self, selected: str, password: str) -> DL04Reader:
        reader = DL04Reader(selected, password, relay=self.relay)
        self.attempt.session = reader.evidence
        return reader

    async def once(self) -> Attempt:
        attempt = self.attempt = Attempt()
        start = None
        try:
            device = select_device(await discover(self.account), uid=self.uid)
            start = monotonic()
            if self.previous_end is not None:
                attempt.idle_ms = round((start - self.previous_end) * 1000)
            with ReadSession(device):
                attempt.ready_ms = round((monotonic() - start) * 1000)
        except CameraError as error:
            attempt.error_stage = error.stage
            attempt.error_reason = error.reason
        if start is not None:
            self.previous_end = monotonic()
            attempt.elapsed_ms = round((self.previous_end - start) * 1000)
        return attempt


async def run(values: dict[str, str], *, live: bool, reconnect_after: int | None) -> int:
    probe = SessionProbe(values)
    if not live:
        print(json.dumps({'preflight': 'ok', 'network': False}))
        return 0

    result = 0
    for index in range(2 if reconnect_after is not None else 1):
        if index and reconnect_after is not None:
            await asyncio.sleep(reconnect_after)
        attempt = await probe.once()
        print(json.dumps({'attempt': index + 1, **asdict(attempt)}), flush=True)
        if not attempt.can_reconnect:
            return 1
        if attempt.error_reason == Reason.UNCONFIRMED:
            result = 2
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--secrets-file', type=Path, required=True,
                        help='Private test file. The default action only validates this file locally.')
    parser.add_argument('--live', action='store_true',
                        help='Pause all other clients for this account first. Login may invalidate app sessions. '
                             'Wake the selected DL04 for a read-only session.')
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
