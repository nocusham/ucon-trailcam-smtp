"""Sequential multi-provider service, explicit opt-in for each network action."""
import argparse
import asyncio
import logging
import time
import tomllib
from contextlib import ExitStack, closing
from pathlib import Path

from ucon_trailcam_smtp.camera_telemetry import (
    camera_observation,
    fresh_scopes,
    init_telemetry,
    prune_history,
    record_snapshot,
)
from ucon_trailcam_smtp.cloud_intake import Intake, init_intake, resume_login
from ucon_trailcam_smtp.cloud_providers import PROVIDERS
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
from ucon_trailcam_smtp.service_cycle import run_provider_cycle
from ucon_trailcam_smtp.service_download import (
    MAX_BATCH_LIMIT,
    plan_download,
)
from ucon_trailcam_smtp.smtp_pacing import Pacer, parse_interval


async def download_one(db, args, profile, devices, policy, settings, *, automatic_days=90,
                       meter=None, directory=None):
    from ucon_trailcam_smtp.camera_selection import relay_credentials, select_device

    if profile.provider != 'ucon':
        raise ValueError('The DL04 reader requires a Ucon camera')
    now = int(time.time())
    key = profile.queue_key
    raw_uid = profile.uid
    active = [r.route_name for r in profile.selected()]
    threshold = settings.threshold('camera')
    sync_download_health(db, key, now, threshold, active=active)
    # One binding and one reservation per camera and cycle, even with a larger export limit.
    plan = plan_download(db, key, now, 1, automatic_days=automatic_days, active=active)
    if plan is None:
        print(f'Camera {profile.name}: no due originals; no relay.')
        return 0
    begin, _, ids = plan
    device = select_device(devices, uid=raw_uid)
    relay_credentials(device)  # Reject missing credentials before reserving a retry.
    started = time.monotonic()
    reserve(db, key, ids, int(time.time()), policy, active=active)
    # Buffer only allowlisted reasons after a successful database commit.
    retry_reasons = []
    def failed(ident, reason):
        record_failure(db, key, ident, int(time.time()), reason, policy)
        retry_reasons.append(allowed(reason, FAILURE_REASONS))
    print(f'Camera {profile.name}: due={len(ids)}, reader={profile.reader}.')
    try:
        from ucon_trailcam_smtp.native_download import download_pending

        ident, = ids
        return await download_pending(db, args, profile, device, ident, begin, failed,
                                      meter=meter, directory=directory)
    finally:
        # The relay context has exited, even on timeout or another exception.
        # Never replay identifiers or exception text.
        for reason in retry_reasons:
            print(f'Camera {profile.name}: original retry scheduled; reason={reason}.')
        sync_download_health(db, key, int(time.time()), threshold, active=active)
        print(f'Camera {profile.name}: relay finished; elapsed={time.monotonic()-started:.1f}s.')


async def run(args, *, monitor=None):
    """Run the worker. An optional in-process observer can bound a recorded trial."""
    require_startable(args.config, args.queue_db)
    import httpx

    from ucon_trailcam_smtp.camera_smtp import (
        load_profiles,
        route_batch,
        warn_paused,
        warn_plaintext,
        warn_shared_revierwelt,
    )
    from ucon_trailcam_smtp.cloud_api import (
        ApiError,
        list_cloud_events,
        list_devices,
        open_session,
    )
    from ucon_trailcam_smtp.event_queue import ingest_events, open_queue
    from ucon_trailcam_smtp.mail_message import (
        build_message,
        load_original,
        send_message,
    )
    from ucon_trailcam_smtp.queue_download import batch_lock
    from ucon_trailcam_smtp.ucon_auth import read_credentials
    configured = load_profiles(args.config)
    profiles = [p for p in configured if p.enabled]
    if not profiles:
        raise ValueError('No enabled cameras')
    warn_plaintext(profiles)
    warn_shared_revierwelt(profiles)
    settings = load_alerts(args.config)
    with args.config.open('rb') as source:
        raw = tomllib.load(source)
        policy = parse_retry(raw.get('download_retry'))
        retention = parse_retention(raw.get('retention'))
        smtp_interval = parse_interval(raw.get('smtp_pacing'))
    if args.cleanup and not retention.enabled:
        raise ValueError('--cleanup conflicts with legacy retention.enabled=false')
    cleanup_enabled = retention.enabled and (args.send or args.cleanup)
    active_providers = tuple(prov for prov in PROVIDERS if any(p.provider == prov for p in profiles))
    by_provider = {prov: [p for p in profiles if p.provider == prov] for prov in active_providers}
    with batch_lock(args.queue_db, create=True), ExitStack() as stack:
        require_startable(args.config, args.queue_db)
        db = stack.enter_context(closing(open_queue(args.queue_db)))
        from ucon_trailcam_smtp.route_state import check_bindings
        check_bindings(db, configured)
        warn_paused(db, configured, retention.automatic_days, int(time.time()))
        routes = {p.queue_key: p.selected() for p in profiles}
        init_intake(db, [p.queue_key for p in profiles], int(time.time()))
        init_telemetry(db)
        init_retry(db)
        for prov in dict.fromkeys(args.resume_login or ()):
            resume_login(db, prov)
        cameras = {p.queue_key: p.name for p in profiles}
        observations = {}

        def make_on_devices(prov):
            group = by_provider[prov]
            group_keys = {p.queue_key for p in group}
            def on_devices(devices, now, covered):
                selected = {device['device_uid']: device for device in devices}
                for stale_key in group_keys:
                    observations.pop(stale_key, None)
                for p in group:
                    device = selected.get(p.uid)
                    if device is None:
                        continue
                    observations[p.queue_key] = camera_observation(device, now)
                    photo = None
                    if prov == 'ucon':
                        photo, = db.execute("SELECT MAX(et_utc) FROM events WHERE camera_uid=? AND et_utc<=? "
                                            "AND json_extract(metadata_json,'$.type')=1", (p.queue_key, now)).fetchone()
                    else:
                        from ucon_trailcam_smtp.ubox_download import sync_ubox_activity
                        sync_ubox_activity(db, p.queue_key, device, now)
                    status = record_snapshot(db, p.queue_key, device, now, enabled=p.inactivity_warning,
                                             days=p.inactivity_days, photo_utc=photo,
                                             coverage_end=now if p.queue_key in covered else None)
                    print(f'Camera {p.name}: cloud telemetry saved; inactivity={status}')
            return on_devices

        pacer = Pacer(db, smtp_interval)
        priority_pending = False
        scopes = set()
        def priority_due():
            return args.send_alerts and bool(due_notices(
                db, settings, int(time.time()), cameras, inactivity_scopes=scopes))
        def deliver(selected):
            if priority_pending and args.send:
                print('Image SMTP deferred; due alarm has priority.')
                return 0
            now = int(time.time())
            return route_batch(db, selected, capture_cutoff(now, retention.automatic_days), now + 1,
                               send_enabled=args.send,
                               load_image=load_original, build_message=build_message, send_message=send_message,
                               pacer=pacer if args.send else None, observations=observations, priority_due=priority_due)
        def alarms(statuses):
            nonlocal priority_pending, scopes
            priority_pending = False
            now = int(time.time())
            # Photo fallback remains observation-only until completeness is verified.
            capable = {key for key, in db.execute("SELECT camera_uid FROM camera_telemetry WHERE source='cloud_activity'")}
            enabled = {p.queue_key for p in profiles if p.inactivity_warning} & capable
            healthy_ready = set()
            for prov, status in statuses.items():
                if status in ('ok', 'partial'):
                    healthy_ready.update(intakes[prov].ready_uids)
            scopes = fresh_scopes(db, enabled & healthy_ready, now)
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
            intakes = {}
            for prov in active_providers:
                async def discover(p=prov):
                    if monitor is not None and p == 'ucon':
                        account, password = monitor.credentials()
                    else:
                        account, password = read_credentials(interactive=False, provider=p)
                    return await open_session(client, account, password, provider=p)

                async def refresh(session, p=prov):
                    return await list_devices(client, session.headers, provider=p, origin=session.api_origin)

                intakes[prov] = Intake(
                    db, [p.queue_key for p in by_provider[prov]],
                    provider=prov,
                    discover=discover,
                    query=(lambda h, u, b, e: list_cloud_events(client, h, u, b, e)) if prov == 'ucon' else None,
                    store=(lambda k, items: ingest_events(args.queue_db, k, items, routes=routes[k])) if prov == 'ucon' else None,
                    api_error=ApiError, interval=args.interval,
                    refresh_devices=refresh, on_devices=make_on_devices(prov),
                    automatic_days=retention.automatic_days,
                )

            async def download(profile, devices):
                if profile.provider == 'ubox':
                    from ucon_trailcam_smtp.ubox_download import download_ubox_one
                    return await download_ubox_one(
                        db, args, profile, devices, policy, settings, automatic_days=retention.automatic_days,
                        refresh_devices=intakes['ubox'].refresh_now)
                return await download_one(db, args, profile, devices, policy, settings,
                                          automatic_days=retention.automatic_days, **measurements)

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
                        _, _, skipped = cleanup(
                            db, args.output_dir, retention, now, apply=True,
                            active={key: [r.route_name for r in dest] for key, dest in routes.items()})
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
                failed += await run_provider_cycle(
                    profiles,
                    clouds={prov: (lambda p=prov: intakes[p].cycle(int(time.time()))) for prov in active_providers},
                    devices=lambda prov: intakes[prov].session[1],
                    relay_keys=lambda prov: intakes[prov].ready_uids,
                    download=download,
                    deliver=deliver, alerts=alarms, download_enabled=download_enabled,
                )
                if monitor is not None:
                    monitor.end_cycle(db, cycle, failed)
                if args.loop or cycle < args.cycles:
                    await asyncio.sleep(max(1, args.interval - (time.monotonic() - started)))
            print(f'Service complete: cycles={cycle}, failed={failed}')
            return int(bool(failed))


def main(argv=None):
    import sys
    argv = sys.argv[1:] if argv is None else list(argv)
    if argv and argv[0] == 'devices':
        from ucon_trailcam_smtp.devices import main as devices_main
        return devices_main(argv[1:])
    if argv and argv[0] == 'history':
        from ucon_trailcam_smtp.history import main as history_main
        return history_main(argv[1:])
    if argv and argv[0] == 'resolve':
        from ucon_trailcam_smtp.history_resolve import main as resolve_main
        return resolve_main(argv[1:])
    if argv and argv[0] == 'video-jpeg':
        from ucon_trailcam_smtp.video_delivery import main as video_main
        return video_main(argv[1:])
    parser = argparse.ArgumentParser(description=__doc__,
                                     epilog='Use devices --help to list account cameras; history --help for historical events; resolve --help for offline SMTP resolution; video-jpeg --help for video-to-JPEG fallback.')
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--queue-db', required=True, type=Path)
    parser.add_argument('--output-dir', type=Path, default=Path('media/service'))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--cycles', type=int, default=1)
    mode.add_argument('--loop', action='store_true')
    parser.add_argument('--interval', type=int, default=60)
    parser.add_argument('--batch-limit', type=int, default=None,
                        help='Compatibility option (1–100). Read at most one item per camera per cycle.')
    parser.add_argument('--download', action='store_true', help='Read DL04 originals or render UBox SD clips as JPEGs.')
    parser.add_argument('--send', action='store_true')
    parser.add_argument('--send-alerts', action='store_true')
    parser.add_argument('--resume-login', action='append', choices=PROVIDERS, default=None,
                        metavar='{ucon,ubox}',
                        help='Explicitly release persisted login block for ucon or ubox')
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
