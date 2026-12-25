"""Checkout-only DL04 readiness probe. No network access without --live."""
import argparse
import asyncio
import json
import logging
from collections.abc import Callable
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
from ucon_trailcam_smtp.camera.dl04_discovery import (
    DirectoryEvidence,
    discover_relays,
    relay_address,
)
from ucon_trailcam_smtp.camera.dl04_metrics import Measurements, Meter
from ucon_trailcam_smtp.camera.dl04_relay import (
    CaptureMode,
    DL04Reader,
    SessionEvidence,
)
from ucon_trailcam_smtp.camera.p4p_relay import RelayEndpoint, normalize_endpoint
from ucon_trailcam_smtp.camera.ucon import UconAccount
from ucon_trailcam_smtp.local_credentials import read_secret_values

from . import dl04_record as record


@dataclass
class Attempt:
    measurements: Measurements | None = None
    battery: int | None = None
    signal: int | None = None
    capture_mode: CaptureMode | None = None
    session: SessionEvidence | None = None
    directory: DirectoryEvidence | None = None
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

    def __init__(self, values: dict[str, str], *, compare_relays: bool = False):
        uid = values.get('DL04_UID', '')
        if not uid.isascii() or not uid.isprintable() or uid != uid.strip() or not 1 <= len(uid) <= 20:
            raise ValueError
        self.uid = uid
        pin = values.get('DL04_RELAY_IPV4')
        self.reference = str(relay_address(pin)) if pin is not None else None
        if compare_relays and self.reference is None:
            raise ValueError
        self.compare_relays = compare_relays
        self._targets: tuple[RelayEndpoint, ...] = ()
        self.account = UconAccount(values, reader_factory=self._factory)
        self.account.observe = self._account_event
        self.number = 0
        self.meter: Meter | None = None
        self.previous_end: float | None = None
        self.attempt = Attempt()

    def _account_event(self, event: str) -> None:
        if self.meter is None:
            record.event(event)
        else:
            self.meter.mark(event)
        record.check()

    def _factory(self, selected: str, password: str) -> DL04Reader:
        if selected != self.uid or not self._targets:
            raise CameraError(Stage.OPEN, Reason.IDENTITY)
        reader = self._reader(selected, password)
        assert self.meter is not None
        reader.meter = self.meter
        self.attempt.session = reader.evidence
        return reader

    def _reader(self, selected: str, password: str) -> DL04Reader:
        return DL04Reader(selected, password, relay=self._targets[0], alternatives=self._targets[1:])

    async def once(self, *, directory_only: bool = False,
                   read: Callable[[ReadSession], None] | None = None, name: str = 'native') -> Attempt:
        self.number += 1
        meter = self.meter = Meter(name, self.number, clock=monotonic, guard=record.check,
                                   notify=lambda label: record.event(label, name, self.number))
        attempt = self.attempt = Attempt(measurements=meter.data)
        start = None
        try:
            meter.mark('account')
            meter.check()
            device = select_device(await discover(self.account), uid=self.uid)
            meter.mark('selected')
            attempt.battery, attempt.signal = self.account.readings(self.uid)
            normalized_targets: tuple[RelayEndpoint, ...] = ()
            if self.reference is None or self.compare_relays or directory_only:
                attempt.directory = DirectoryEvidence()
                meter.check()
                targets = await discover_relays(device.uid, attempt.directory, reference=self.reference, meter=meter)
                meter.mark('directory_end')
                meter.check()
                if not targets:
                    raise CameraError(Stage.OPEN, Reason.UNAVAILABLE)
                if directory_only:
                    return attempt
                normalized_targets = tuple(normalize_endpoint(target) for target in targets)
                if self.compare_relays and normalized_targets[0][0] != self.reference:
                    raise CameraError(Stage.OPEN, Reason.IDENTITY)
            # A reference always constrains delivery, even in comparison mode.
            if self.reference is not None:
                self._targets = (normalized_targets[0],) if self.compare_relays else (
                    normalize_endpoint(self.reference),
                )
            else:
                self._targets = normalized_targets
            meter.mark('relay')
            meter.check()
            start = monotonic()
            if self.previous_end is not None:
                attempt.idle_ms = round((start - self.previous_end) * 1000)
            with ReadSession(device) as session:
                attempt.ready_ms = round((monotonic() - start) * 1000)
                if read is not None:
                    read(session)
        except CameraError as error:
            attempt.error_stage = error.stage
            attempt.error_reason = error.reason
        finally:
            self._targets = ()
            self.meter = None
            if attempt.session is not None:
                attempt.capture_mode = attempt.session.capture_mode
            if start is not None:
                self.previous_end = monotonic()
                attempt.elapsed_ms = round((self.previous_end - start) * 1000)
            meter.mark('end')
            record.attempt(asdict(attempt))
        return attempt


async def run(values: dict[str, str], *, live: bool, reconnect_after: int | None,
              directory_only: bool = False) -> int:
    probe = SessionProbe(values)
    if not live:
        print(json.dumps({'preflight': 'ok', 'network': False}))
        return 0

    result = 0
    for index in range(2 if reconnect_after is not None else 1):
        if index and reconnect_after is not None:
            await asyncio.sleep(reconnect_after)
        attempt = await probe.once(directory_only=directory_only)
        print(json.dumps({'attempt': index + 1, **asdict(attempt)}), flush=True)
        if directory_only:
            return int(attempt.error_reason is not None)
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
    parser.add_argument('--directory-only', action='store_true',
                        help='With --live, authenticate and check directory agreement without a camera wake.')
    args = parser.parse_args(argv)
    if args.reconnect_after is not None and (not args.live or args.reconnect_after <= 0):
        parser.error('--reconnect-after requires --live and a positive number of seconds')
    if args.directory_only and (not args.live or args.reconnect_after is not None):
        parser.error('--directory-only requires --live and excludes --reconnect-after')
    if args.live and not record.isolated():
        return record.launch('dl04_session', argv)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        values = read_secret_values({}, path=args.secrets_file)
        return asyncio.run(run(values, live=args.live, reconnect_after=args.reconnect_after,
                               directory_only=args.directory_only))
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
