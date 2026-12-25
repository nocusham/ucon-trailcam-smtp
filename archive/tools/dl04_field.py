"""Guide a DL04 field test, or review the card offline without contacting Ucon."""
import argparse
import asyncio
import json
import logging
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from time import monotonic, time

from ucon_trailcam_smtp.camera import CameraError, Reason, discover, select_device
from ucon_trailcam_smtp.local_credentials import read_secret_values

from . import dl04_record as record
from .dl04_evidence import Journal, counts, utc, write_json
from .s56_ubia import OBSERVATION_SECONDS


class Stop(Exception):
    """The operator stopped the test."""


def ask(message: str, *options: str) -> str:
    while True:
        reply = input(message + ' ').strip().lower()
        if reply == 'q':
            raise Stop
        if not options or reply in options:
            return reply
        print('Choose one of the displayed options, or q to stop.')


def revision() -> str:
    try:
        sha = subprocess.check_output(['git', 'rev-parse', 'HEAD'], stderr=subprocess.DEVNULL,
                                      timeout=5, text=True).strip()
    except (OSError, subprocess.SubprocessError):
        return 'unknown'
    return sha if re.fullmatch('[0-9a-f]{40}', sha) else 'unknown'


def command(mode: str, directory: Path) -> str:
    return shlex.join([sys.executable, '-m', 'tools.dl04_field', mode, str(directory)])


def observe_app(journal: Journal, app: str) -> bool:
    """Bracket manual phone actions using only the host clock."""
    print(f'Offline timer for {app}. Use only your own enrolled camera and authorized test phone.')
    print('One client at a time for the whole account. A new login may invalidate the previous one.')
    print('Wait for the live process to exit. Pause all workers, timers and scripts on this account.')
    print('Keep other apps closed. Do not change accounts, enrollment, modes or settings.')
    print('Leave PCAPdroid OFF for sign-in. Never enter credentials here. Type q to stop.')
    ask('Type READY before opening the phone app, once all other clients are stopped.', 'ready')
    start = journal.now()
    print('Open the app now. If the login is invalid, sign in once on the phone with recording OFF.')
    login = ask('Type active if already signed in, renewed after signing in, or failed to stop.',
                'active', 'renewed', 'failed')
    journal.data['app'] = {'name': app, 'login': login}
    journal.window('app_login', start, journal.now())
    if login == 'failed':
        print('Stop here. Close the app. No recording or automatic retry.')
        return False
    print('Select only this app in PCAPdroid. Keep the recording private. TLS visibility is optional.')
    print('Use a fresh recording. No packet file, certificate or key is needed here.')
    print('If asked to sign in again, stop recording, close the app and type q. Do not retry.')
    action = ask('Choose one read-only action. Type list for SD playback list, view for live view, '
                 'or walk for a motion observation with live view closed.', 'list', 'view', 'walk')
    journal.data['app']['action'] = action
    for label, before, during in (
        ('app_start', 'Press Enter BEFORE starting the recording on the phone.',
         'Start PCAPdroid now. Return here and press Enter when recording is active.'),
        ('app_action', 'Press Enter BEFORE the chosen action. Take as long as needed.',
         {'list': 'Open the TF/SD list once. Let automatic playback and previews load. '
                  'Do not select or save a file. Return and press Enter.',
          'view': 'Open live view once, wait for the result, then return and press Enter.',
          'walk': 'Walk through the zone, return and press Enter, even without a notification.'}[action]),
        ('app_stop', 'Press Enter BEFORE closing the app and stopping the capture.',
         'Close the app, stop PCAPdroid and save privately. Return and press Enter.'),
    ):
        if label == 'app_action' and action == 'list' and app == 'ucon':
            step = ask('Press Enter BEFORE selecting the camera for live view. '
                       'Type skip if TF/SD is already available.', '', 'skip')
            if not step:
                start = journal.now()
                ask('Select the camera and wait for live view. Press Enter once TF/SD is enabled, '
                    'before opening it. Type q if unavailable.', '')
                journal.window('app_live', start, journal.now())
        ask(before, '')
        start = journal.now()
        ask(during, '')
        journal.window(label, start, journal.now())
    journal.data['app']['observed'] = ask('Result on phone? Type yes, no, multiple or Enter for unknown.',
                                          'yes', 'no', 'multiple', '') or 'unknown'
    journal.data['app']['tls'] = ask('TLS visibility? Type partial, none or Enter for unknown.',
                                     'partial', 'none', '') or 'unknown'
    print('Capture finished. Optional offline review:', command('--capture', journal.directory))
    return True


class Guide:
    def __init__(self, journal: Journal, probe, idle: int):
        self.log = journal
        self.probe = probe
        self.demo = probe is None
        self.idle = idle
        self.log.data['idle_s'] = idle

    async def wait(self, seconds: int) -> None:
        if self.demo:
            self.log.simulated_seconds += seconds
            return
        finish = monotonic() + seconds
        while (remaining := finish - monotonic()) > 0:
            print(f'Waiting about {round(remaining)} s. No action needed.', flush=True)
            await asyncio.sleep(min(60, remaining))

    def readings(self) -> None:
        if self.probe:
            battery, signal = self.probe.account.readings(self.probe.uid)
            self.log.data['readings'].append({'battery': battery, 'signal': signal})

    async def sample(self, *, final: bool = False) -> None:
        from ucon_trailcam_smtp.camera.ucon import PhotoSample

        if 'cloud_error' in self.log.data:
            return
        begin, end = self.log.data['windows'][0]['start'], self.log.now()
        if not self.log.data['clock_stable'] or not 0 < end - begin <= 3600:
            self.log.data['cloud_error'] = 'clock_or_range'
        else:
            try:
                if self.demo:
                    rows = [(f'fixture-{i}-{j}', w['start'] + 4)
                            for i, w in enumerate(self.log.data['windows'])
                            if w['label'].startswith('motion_') for j in range(2)]
                    sample = PhotoSample(tuple(rows), 0, 0)
                else:
                    sample = await self.probe.account.photo_sample(self.probe.uid, begin, end)
                self.log.observe(sample, begin, end, final=final)
                return
            except CameraError as error:
                self.log.data['cloud_error'] = error.reason.value
                if error.reason in (Reason.EXPIRED, Reason.LOGIN_BLOCKED):
                    raise
        self.log.save()
        print('Cloud evidence is incomplete. No further event requests will be made.')

    async def movements(self) -> None:
        print('2. Keep the scene clear. Leave the app closed. Taking a cloud baseline now.')
        if self.probe:
            select_device(await discover(self.probe.account), uid=self.probe.uid)
            self.readings()
        now = self.log.now()
        self.log.window('baseline', now - 120, now - 1)
        await self.sample()
        print('3. Mark a whole walk, including the time to return. You need no clock or notification.')
        for number in range(1, 4):
            if ask('Press Enter before moving, or type skip to continue without another walk.',
                   '', 'skip') == 'skip':
                break
            start = self.log.now()
            print('Walk through the detection zone at a normal pace. Multiple triggers are fine.')
            ask('Come back and press Enter even if you saw no sign of a photo.', '')
            if self.demo:
                self.log.simulated_seconds += 15
            print('Stay clear for 30 s to allow delayed captures. The camera relay is still idle.')
            await self.wait(30)
            label = f'motion_{number}'
            self.log.window(label, start, self.log.now())
            await self.sample()
            number_seen = counts(self.log.data)[label]
            print(f'Cloud photo candidates for this walk so far: {number_seen}. '
                  'Zero leaves capture open. Each distinct event is retained.')
            if number == 3 or ask('Press Enter to continue, or type again for a separate walk.',
                                  '', 'again') != 'again':
                break
            await self.wait(5)

    async def sessions(self) -> int:
        from ucon_trailcam_smtp.camera.dl04_relay import SessionEvidence

        from .dl04_session import Attempt

        print('4. Stay clear of the camera. A relay wake can cause its own recording.')
        ask('Press Enter to begin the two session checks. Keep the app closed.', '')
        await self.wait(5)
        for index in range(2):
            if index:
                print('5. The first socket is closed. Waiting for the idle reconnect.')
                await self.wait(self.idle)
            start = self.log.now()
            print(f'Opening session {index + 1} of 2.', flush=True)
            if self.demo:
                attempt = Attempt(session=SessionEvidence(phase='ready', wakes=1, local_closed=True, close='timeout'),
                                  ready_ms=8000, error_reason=Reason.UNCONFIRMED)
                self.log.simulated_seconds += 10
            else:
                attempt = await self.probe.once()
                self.readings()
            self.log.session(attempt, start, self.log.now())
            if attempt.directory is not None:
                report = attempt.directory
                print(f'Directory replies agreeing: {report.agreeing}/{report.replies}. '
                      f'Eligible relays: {report.eligible}.')
                if self.probe.compare_relays:
                    print('First choice matches the private reference.' if report.reference_rank == 1
                          else 'No first-choice match. No relay contacted for this attempt.')
            if attempt.session and attempt.session.reply_bytes is not None:
                result = attempt.session
                print(f'Logout reply bytes: {result.reply_bytes}.')
                if result.binding_echo is not None:
                    print(f'Binding pair echoed: {result.binding_echo}. Return route echoed: {result.route_echo}.')
            if not attempt.can_reconnect:
                if attempt.error_reason:
                    print(f'Check stopped at {attempt.error_stage} ({attempt.error_reason}).')
                if attempt.error_reason in (Reason.EXPIRED, Reason.LOGIN_BLOCKED):
                    self.log.data['cloud_error'] = attempt.error_reason.value
                print('Readiness or local cleanup failed. No further camera session will start.')
                return 1
            print('Read succeeded. Local socket closed. Remote release is unconfirmed.')
        return 2

    async def conduct(self) -> int:
        if self.demo:
            print('REHEARSAL ONLY. Simulated observations and waits. Do not operate any hardware.')
        print('1. Use the authorized DL04 in photo mode. Keep the card installed and camera on.')
        print('Use a private scene. Close Ucon and UBox on all devices for this account.')
        print('Pause all account workers, scheduled jobs and scripts, even for other cameras.')
        print('A login may invalidate another device. Do not check the app until this process exits.')
        print('Check the host clock. Keep the camera powered until the OFF step.')
        if not self.demo:
            if self.probe.compare_relays:
                print('Compare automatic selection with the private reference before each wake.')
            elif self.probe.reference is None:
                print('Automatic relay selection. The vendor directory receives the selected camera UID.')
            else:
                print('Use the explicit private relay override. Directory lookup is disabled.')
            print(f'This run reads Ucon events and can wake the camera twice, {self.idle} s apart.')
            print('Data and battery use are possible. Type q at any question to stop.')
            ask('Type START once this is the only client on the account and all checks are complete.', 'start')
        await self.movements()
        motions = [w for w in self.log.data['windows'] if w['label'].startswith('motion_')]
        status = await self.sessions()
        print('6. Relay work has ended. Keep the camera on during the last cloud observation.')
        if 'cloud_error' not in self.log.data:
            if motions:
                delay = motions[-1]['end'] + OBSERVATION_SECONDS - self.log.now()
                if 0 < delay <= OBSERVATION_SECONDS:
                    choice = ask(f'Press Enter for the late check in {delay} s, or type now to finish early.',
                                 '', 'now')
                    remaining = motions[-1]['end'] + OBSERVATION_SECONDS - self.log.now()
                    if not choice and 0 < remaining <= delay:
                        await self.wait(remaining)
            await self.sample(final=True)
        for window, n in counts(self.log.data).items():
            print(f'{window}: {n} distinct cloud photo candidates')
        print('Cloud counts alone do not prove or exclude a PIR capture.')
        if not self.log.data['clock_stable']:
            print('Clock discrepancy detected. Leave all time associations open.')
        self.log.data['network_ended_utc'] = utc(self.log.now())
        self.log.data['status'] = 'network_finished'
        self.log.save()
        return 0 if self.demo else status


def read_run(directory: Path) -> dict:
    file = directory / 'timeline.private.json'
    if (directory.is_symlink() or file.is_symlink() or not file.is_file()
            or directory.stat().st_uid != os.geteuid() or stat.S_IMODE(directory.stat().st_mode) != 0o700
            or directory.resolve().is_relative_to(Path(__file__).resolve().parents[1])):
        raise ValueError
    data = json.loads(file.read_text(encoding='utf-8'))
    if data['format'] != 1:
        raise ValueError
    return data


def card_phase(directory: Path, data: dict) -> None:
    from .dl04_card import review

    if (directory / 'app').exists():
        app = read_run(directory / 'app')
        if app['mode'] != 'app_after' or app['status'] == 'in_progress':
            raise ValueError
        data = {**data, 'clock_stable': data['clock_stable'] and app['clock_stable'],
                'windows': data['windows'] + app['windows']}
    print('7. End all network and phone activity. Leave the card in place and switch the camera OFF.')
    print('Wait until shutdown is complete. Never remove the card from a powered camera.')
    start = int(time())
    if ask('Type OFF after full shutdown, or press Enter to review later.', '', 'off') != 'off':
        print('Resume on this or another offline computer:', command('--card', directory))
        return
    marker = directory / 'shutdown.private.json'
    if not marker.exists():
        write_json(directory, marker.name, {'start': start, 'end': int(time())})
    shutdown = json.loads(marker.read_text(encoding='utf-8'))
    data = {**data, 'windows': [*data['windows'], {'label': 'shutdown', **shutdown}]}
    print('8. Remove the card. Use a read-only mount or a private copy of the complete card.')
    print('Preserve the directory layout, photos, log, databases, duplicates and sidecar files.')
    print('Cancel repair or format prompts. Do not open the original databases in an editor.')
    try:
        location = input('Directory containing the card files (blank to defer): ').strip()
        if not location:
            print('Resume offline:', command('--card', directory))
            return
        mode = ask('Type CARD for a read-only mount or COPY for a separate private copy.', 'card', 'copy')
        print('Use the camera wall-clock zone for SD folders and logs. A UTC computer can differ.')
        zone = input('Camera time zone, e.g. Europe/Berlin (Enter to try UTC): ').strip()
        summary = review(Path(location), directory, data, copy=mode == 'copy', zone_name=zone or 'UTC')
        print(json.dumps(summary, indent=2))
    finally:
        print('9. Safely unmount and eject the card. Reinsert it only while the camera is OFF.')
        print('After reinsertion restore power as appropriate. The probe never restarts the worker.')


def phone_phase(directory: Path, app: str, *, follow_up: bool) -> int:
    journal = Journal(directory, demo=False, revision=revision())
    journal.data['mode'] = 'app_after' if follow_up else 'app_only'
    journal.save()
    try:
        if not observe_app(journal, app):
            return 1
        journal.data['status'] = 'network_finished'
        return 0
    finally:
        if journal.data['status'] == 'in_progress':
            journal.data['status'] = 'interrupted'
        journal.save()
        print('End any recording and close the app. A later worker login may end the phone session.')


def offline(args) -> int:
    directory = args.card or args.capture or args.app_after
    data = read_run(directory)
    if args.capture:
        from .dl04_capture import review_capture

        if data['mode'] not in ('app_only', 'app_after') or data['status'] != 'network_finished':
            raise ValueError
        print('Offline metadata review. Use only the private app-filtered file from this run.')
        path = Path(input('Local PCAP or PCAPNG path: ').strip())
        print(json.dumps(review_capture(directory, data, path), indent=2))
        return 0
    if data['mode'] != 'live':
        raise ValueError
    if data['status'] == 'interrupted' and args.card and data['windows']:
        print('Partial observations only. Confirm the live process has exited and all clients are closed.')
        ask('Type STOPPED to proceed offline.', 'stopped')
    elif data['status'] not in ('network_finished', 'app_pending'):
        raise ValueError
    status = 0
    if args.app_after:
        if data['status'] != 'app_pending' or (directory / 'shutdown.private.json').exists():
            raise ValueError
        phone = directory / 'app'
        phone.mkdir(mode=0o700)
        status = phone_phase(phone, 'ucon', follow_up=True)
    card_phase(directory, data)
    return status


def field(args) -> int:
    if args.card or args.capture or args.app_after:
        return offline(args)

    probe = None
    if args.live:
        from .dl04_session import SessionProbe

        probe = SessionProbe(read_secret_values({}, path=args.secrets_file), compare_relays=args.compare_relays)
    if args.output:
        directory = args.output.resolve()
        if directory.is_relative_to(Path(__file__).resolve().parents[1]):
            raise ValueError
        directory.mkdir(mode=0o700)
    else:
        directory = Path(tempfile.mkdtemp(prefix='dl04-field-', dir=Path.home()))
    print(f'Keep this run directory private: {directory}', flush=True)
    if args.app_only:
        return phone_phase(directory, args.app_only, follow_up=False)
    journal = Journal(directory, demo=args.rehearse, revision=revision())
    try:
        status = asyncio.run(Guide(journal, probe, args.reconnect_after).conduct())
    except BaseException:
        journal.data['status'] = 'interrupted'
        journal.save()
        if args.live and journal.data['windows']:
            print('After exit, review partial observations offline:', command('--card', directory))
        raise
    print('Review summary.json before sharing. Keep all other files private.')
    if args.live:
        print('All account requests have ended. Keep other account clients paused.')
        if ask('Optional Ucon comparison with PCAPdroid? Type app or Enter for card review.',
               '', 'app') == 'app':
            journal.data['status'] = 'app_pending'
            journal.save()
            print('Leave the camera ON. Wait for this process to exit, then start the offline timer:')
            print(command('--app-after', directory))
            print('To skip the phone and proceed to shutdown instead:', command('--card', directory))
        else:
            card_phase(directory, journal.data)
    else:
        print('Rehearsal complete. In a real run, switch OFF before card removal and review offline.')
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--rehearse', action='store_true', help='Walk through simulated observations without hardware.')
    mode.add_argument('--live', action='store_true', help='Use the owner account and two read-only relay sessions.')
    mode.add_argument('--card', type=Path, metavar='RUN', help='Resume offline card review with a completed private run.')
    mode.add_argument('--app-after', type=Path, metavar='RUN', help='Offline Ucon timer after the live process exits.')
    mode.add_argument('--app-only', choices=['ucon', 'ubox'], help='Guide a separate manual PCAPdroid observation.')
    mode.add_argument('--capture', type=Path, metavar='RUN', help='Compare local packet metadata to app windows.')
    parser.add_argument('--secrets-file', type=Path, help='Private DL04 configuration for --live only.')
    parser.add_argument('--compare-relays', action='store_true',
                        help='With --live, require automatic first choice to match the private relay override.')
    parser.add_argument('--output', type=Path, help='New private directory outside the checkout. Default under home.')
    parser.add_argument('--reconnect-after', type=int, default=300, metavar='SECONDS')
    args = parser.parse_args(argv)
    if args.compare_relays and not args.live:
        parser.error('--compare-relays requires --live')
    if (args.live != bool(args.secrets_file) or ((args.card or args.capture or args.app_after) and args.output)
            or args.reconnect_after <= 0):
        parser.error('Use --secrets-file only and always with --live. Choose a positive idle interval.')
    if args.live and not record.isolated():
        return record.launch('dl04_field', argv)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        return field(args)
    except (KeyboardInterrupt, EOFError, Stop):
        print('Stopped. Leave the card installed until the camera is fully off. No automatic retry.')
    except CameraError as error:
        print(f'Check stopped at {error.stage} ({error.reason}). Do not repeat a rejected login.')
    except Exception:  # noqa: BLE001 - never expose local paths or credential errors
        print('Check stopped. Verify the private file, new output directory, card source and permissions.')
    finally:
        logging.disable(previous)
    return 1


if __name__ == '__main__':
    raise SystemExit(main())
