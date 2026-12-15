"""Sequential Ucon service, explicit opt-in for each network action."""
import argparse
import asyncio
import logging
import time
import tomllib
from contextlib import ExitStack, closing
from functools import partial
from importlib.metadata import version
from pathlib import Path

from ucon_trailcam_smtp.camera_telemetry import (
    camera_observation,
    fresh_scopes,
    init_telemetry,
    prune_history,
    record_snapshot,
)
from ucon_trailcam_smtp.cloud_intake import Intake, init_intake, resume_login
from ucon_trailcam_smtp.download_attempts import cleanup_attempts
from ucon_trailcam_smtp.download_retry import (
    FAILURE_REASONS,
    init_retry,
    parse_retry,
    record_failure,
    reserve,
    sync_download_health,
)
from ucon_trailcam_smtp.health_alerts import (
    dispatch_due,
    due_notices,
    load_alerts,
    smtp_sender,
)
from ucon_trailcam_smtp.maintenance_guard import MaintenanceBlocked, require_startable
from ucon_trailcam_smtp.media_retention import (
    capture_cutoff,
    cleanup,
    parse_retention,
    prune_metadata,
)
from ucon_trailcam_smtp.safe_diagnostics import allowed, error_fields
from ucon_trailcam_smtp.service_cycle import run_cycle
from ucon_trailcam_smtp.service_download import (
    MAX_BATCH_LIMIT,
    effective_batch_limit,
    plan_download,
)
from ucon_trailcam_smtp.smtp_pacing import Pacer, parse_interval


async def download_one(db, args, profile, devices, policy, settings, *, automatic_days=90,
                       meter=None, directory=None):
    from ucon_trailcam_smtp.camera_selection import relay_credentials, select_device

    now = int(time.time())
    uid = profile.uid
    threshold = settings.threshold('camera')
    sync_download_health(db, uid, now, threshold)
    limit = effective_batch_limit(profile, args.batch_limit)
    if profile.reader == 'native':
        limit = 1  # One original per binding. Leave the other events due and unreserved.
    elif profile.reader != 'sdk':
        raise ValueError('Unknown download reader')
    plan = plan_download(db, uid, now, limit, automatic_days=automatic_days)
    if plan is None:
        print(f'Camera {profile.name}: no due originals; no relay.')
        return 0
    begin, _, ids = plan
    device = select_device(devices, uid=uid)
    _, password, _ = relay_credentials(device)
    started = time.monotonic()
    reserve(db, uid, ids, int(time.time()), policy)
    # relay_compat suppresses both SDK streams, including callback prints.
    # Buffer only allowlisted reasons after a successful database commit.
    retry_reasons = []
    def failed(ident, reason):
        record_failure(db, uid, ident, int(time.time()), reason, policy)
        retry_reasons.append(allowed(reason, FAILURE_REASONS))
    print(f'Camera {profile.name}: due={len(ids)}, reader={profile.reader}.')
    try:
        if profile.reader == 'native':
            from ucon_trailcam_smtp.native_download import download_pending

            ident, = ids
            return await download_pending(db, args, profile, device, ident, begin, failed,
                                          meter=meter, directory=directory)
        return _sdk_download(args, profile, password, plan, limit, failed)
    finally:
        # The relay context has exited, even on timeout or another exception.
        # Never replay raw SDK output, identifiers or exception text.
        for reason in retry_reasons:
            print(f'Camera {profile.name}: original retry scheduled; reason={reason}.')
        sync_download_health(db, uid, int(time.time()), threshold)
        print(f'Camera {profile.name}: relay finished; elapsed={time.monotonic()-started:.1f}s.')


def _sdk_download(args, profile, password, plan, limit, failed):
    from ucon_trailcam_smtp.cloud_image import validate_original
    from ucon_trailcam_smtp.h4_download import download_photo
    from ucon_trailcam_smtp.h4_events import list_events_staged
    from ucon_trailcam_smtp.queue_download import download_batch, load_rows
    from ucon_trailcam_smtp.sdk_relay import DiagnosticRelay, relay_compat

    begin, end, ids = plan
    uid = profile.uid
    rows = load_rows(args.queue_db, uid, begin, end)
    session = DiagnosticRelay(uid, password)
    session.started = time.monotonic()
    listing = True
    try:
        with relay_compat(session), session:
            events = list_events_staged(session, begin - 6, end + 6, flow='app')
            listing = False
            missing = download_batch(session, args.queue_db, uid, rows, begin, end,
                                     events, args.output_dir, limit,
                                     partial(download_photo, require_native_filename=True),
                                     validate_original, retry_ids=ids, on_failure=failed)
        return int(bool(missing))
    except TimeoutError:
        if listing:
            for ident in ids:
                failed(ident, 'relay_timeout')
        print(f'Camera {profile.name}: confirmed remote timeout; stage={"relay_or_list" if listing else "file_transfer"}; retry scheduled.')
        return 1


async def run(args, *, monitor=None):
    """Run the worker. An optional in-process observer can bound a recorded trial."""
    require_startable(args.config, args.queue_db)
    import httpx

    from ucon_trailcam_smtp.camera_smtp import (
        load_profiles,
        route_batch,
        warn_plaintext,
    )
    from ucon_trailcam_smtp.cloud_api import (
        ApiError,
        discover_devices,
        list_cloud_events,
        list_devices,
    )
    from ucon_trailcam_smtp.event_queue import ingest_events, open_queue
    from ucon_trailcam_smtp.mail_message import (
        build_message,
        load_original,
        send_message,
    )
    from ucon_trailcam_smtp.queue_download import batch_lock
    from ucon_trailcam_smtp.ucon_auth import read_credentials
    if version('p4p-camera-sdk') != '0.1.16':
        raise ValueError('Pinned SDK required')
    profiles = [p for p in load_profiles(args.config) if p.enabled]
    if not profiles:
        raise ValueError('No enabled cameras')
    warn_plaintext(profiles)
    settings = load_alerts(args.config)
    with args.config.open('rb') as source:
        raw = tomllib.load(source)
        policy = parse_retry(raw.get('download_retry'))
        retention = parse_retention(raw.get('retention'))
        smtp_interval = parse_interval(raw.get('smtp_pacing'))
    if args.cleanup and not retention.enabled:
        raise ValueError('--cleanup conflicts with legacy retention.enabled=false')
    cleanup_enabled = retention.enabled and (args.send or args.cleanup)
    with batch_lock(args.queue_db, create=True), ExitStack() as stack:
        require_startable(args.config, args.queue_db)
        db = stack.enter_context(closing(open_queue(args.queue_db)))
        init_intake(db, [p.uid for p in profiles], int(time.time()))
        init_telemetry(db)
        init_retry(db)
        if args.resume_login:
            resume_login(db)
        cameras = {p.uid: p.name for p in profiles}
        observations = {}
        def on_devices(devices, now, covered):
            selected = {device['device_uid']: device for device in devices}
            observations.clear()
            observations.update((uid, camera_observation(device, now)) for uid, device in selected.items())
            for p in profiles:
                device = selected.get(p.uid)
                if device is None:
                    continue
                photo, = db.execute("SELECT MAX(et_utc) FROM events WHERE camera_uid=? AND et_utc<=? "
                                    "AND json_extract(metadata_json,'$.type')=1", (p.uid, now)).fetchone()
                status = record_snapshot(db, p.uid, device, now, enabled=p.inactivity_warning,
                                         days=p.inactivity_days, photo_utc=photo,
                                         coverage_end=now if p.uid in covered else None)
                print(f'Camera {p.name}: cloud telemetry saved; inactivity={status}')
        pacer = Pacer(db, smtp_interval)
        priority_pending = False
        def deliver(selected):
            if priority_pending and args.send:
                print('Image SMTP deferred; due alarm has priority.')
                return 0
            now = int(time.time())
            return route_batch(db, selected, capture_cutoff(now, retention.automatic_days), now + 1,
                               send_enabled=args.send,
                               load_image=load_original, build_message=build_message, send_message=send_message,
                               pacer=pacer if args.send else None, observations=observations)
        def alarms(status):
            nonlocal priority_pending
            priority_pending = False
            now = int(time.time())
            # Photo fallback remains observation-only until completeness is verified.
            capable = {uid for uid, in db.execute("SELECT camera_uid FROM camera_telemetry WHERE source='cloud_activity'")}
            enabled = {p.uid for p in profiles if p.inactivity_warning} & capable
            scopes = fresh_scopes(db, enabled & intake.ready_uids, now) if status in ('ok','partial') else set()
            if not args.send_alerts:
                count = len(due_notices(db, settings, now, cameras, inactivity_scopes=scopes))
                print(f'Alarm preview: due={count}; no alarm SMTP.')
                return 0
            priority_pending = bool(due_notices(db, settings, now, cameras, inactivity_scopes=scopes))
            accepted, failed = dispatch_due(db, settings, now, cameras,
                                            lambda msg: smtp_sender(settings)(msg), inactivity_scopes=scopes,
                                            pacer=pacer)
            priority_pending = bool(due_notices(db, settings, int(time.time()), cameras,
                                                inactivity_scopes=scopes))
            print(f'Alarms: accepted={accepted}, failed={failed}')
            return int(bool(failed))
        client_options = monitor.client_options() if monitor is not None else {}
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, **client_options) as client:
            async def discover():
                account, password = (read_credentials(interactive=False) if monitor is None
                                     else monitor.credentials())
                return await discover_devices(client, account, password)
            intake = Intake(db, list(cameras), discover=discover,
                            query=lambda h,u,b,e: list_cloud_events(client,h,u,b,e),
                            store=lambda u,items: ingest_events(args.queue_db,u,items),
                            api_error=ApiError, interval=args.interval,
                            refresh_devices=lambda h: list_devices(client,h), on_devices=on_devices,
                            automatic_days=retention.automatic_days)
            measurements = monitor.measurements() if monitor is not None else {}
            cycle = failed = 0
            next_cleanup = 0
            next_history_cleanup = 0
            while args.loop or cycle < args.cycles:
                cycle += 1
                started = time.monotonic()
                if monitor is not None:
                    monitor.begin_cycle(cycle)
                print(f'Service cycle {cycle}')
                if time.monotonic() >= next_history_cleanup:
                    prune_history(db, int(time.time()), retention.telemetry_days, apply=True)
                    next_history_cleanup = time.monotonic() + 3600
                if cleanup_enabled and time.monotonic() >= next_cleanup:
                    try:
                        now = int(time.time())
                        _, _, skipped = cleanup(db, args.output_dir, retention, now, apply=True)
                        failed += int(bool(skipped))
                        prune_metadata(db, args.output_dir, retention, now, apply=True)
                        _, skipped = cleanup_attempts(db, args.output_dir, now, retention.incomplete_days,
                                                      apply=True)
                        failed += int(bool(skipped))
                    except (OSError, ValueError) as exc:
                        print(f'Retention stopped; stage=retention {error_fields(exc)}.')
                        failed += 1
                    next_cleanup = time.monotonic() + 3600
                download_enabled = args.download and (monitor is None or monitor.allow_download())
                failed += await run_cycle(profiles, cloud=lambda: intake.cycle(int(time.time())),
                                          devices=lambda: intake.session[1],
                                          relay_uids=lambda: intake.ready_uids,
                                          download=lambda p,d: download_one(db,args,p,d,policy,settings,
                                                                          automatic_days=retention.automatic_days,
                                                                          **measurements),
                                          deliver=deliver, alerts=alarms, download_enabled=download_enabled)
                if monitor is not None:
                    monitor.end_cycle(db, cycle, failed)
                if args.loop or cycle < args.cycles:
                    await asyncio.sleep(max(1, args.interval - (time.monotonic() - started)))
            print(f'Service complete: cycles={cycle}, failed={failed}')
            return int(bool(failed))


def main(argv=None):
    import sys
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == 'history':
        from ucon_trailcam_smtp.history import main as history_main
        return history_main(argv[1:])
    if argv and argv[0] == 'resolve':
        from ucon_trailcam_smtp.history_resolve import main as resolve_main
        return resolve_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__,
                                     epilog='Use history --help for historical events; resolve --help for offline SMTP resolution.')
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--queue-db', required=True, type=Path)
    parser.add_argument('--output-dir', type=Path, default=Path('media/service'))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--cycles', type=int, default=1)
    mode.add_argument('--loop', action='store_true')
    parser.add_argument('--interval', type=int, default=60)
    parser.add_argument('--batch-limit', type=int, default=None,
                        help='Override SDK download batch (1–100). Native reads one original per camera per cycle.')
    parser.add_argument('--download', action='store_true')
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--send-alerts', action='store_true')
    parser.add_argument('--resume-login', action='store_true')
    parser.add_argument('--cleanup', action='store_true', help='Explicit local image cleanup even without --send (legacy disable respected)')
    parser.add_argument('--log-file', type=Path, help='Opt-in private local service.log; omit for journal/console only')
    parser.add_argument('--log-level', choices=('INFO', 'DEBUG'), default='INFO',
                        help='Local log verbosity; DEBUG adds safe operational diagnostics only')
    args = parser.parse_args(argv)
    if not 1 <= args.cycles <= 1000 or not 10 <= args.interval <= 900 or (args.batch_limit is not None and not 1 <= args.batch_limit <= MAX_BATCH_LIMIT):
        parser.error('cycles 1–1000; interval 10–900 seconds; batch-limit 1–100')
    if args.log_level == 'DEBUG' and args.log_file is None:
        parser.error('--log-level DEBUG requires --log-file')
    from ucon_trailcam_smtp.local_logging import local_logging, parse_logging
    logging.disable(logging.CRITICAL)
    try:
        with args.config.open('rb') as source:
            log_settings = parse_logging(tomllib.load(source).get('logging'))
    except (OSError, ValueError):
        print('Service stopped; invalid or unreadable configuration.', file=sys.stderr)
        return 1
    try:
        with local_logging(args.log_file, args.log_level, settings=log_settings):
            try:
                return asyncio.run(run(args))
            except KeyboardInterrupt:
                return 130
            except MaintenanceBlocked:
                print('Service start blocked by interrupted maintenance. Verify the previous program with --recover.',
                      file=sys.stderr)
                return 1
            except Exception as exc:
                print(f'Service stopped; {error_fields(exc)}.')
                return 1
    except (OSError, ValueError):
        print('Service stopped; local file logging failed.', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
