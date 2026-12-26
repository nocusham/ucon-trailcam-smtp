"""Bounded persistent cloud intake; deliberately no P4P or SMTP operations."""
import argparse
import asyncio
import datetime as dt
import json
import time
from collections import Counter
import tomllib
from contextlib import closing, ExitStack
from pathlib import Path

from ucon_trailcam_smtp.cloud_providers import (
    DEFAULT_PROVIDER,
    PROVIDERS,
    get_provider,
    split_camera_key,
)
from ucon_trailcam_smtp.queue_schema import DDL
from ucon_trailcam_smtp.event_metadata import valid_event_timestamp
from ucon_trailcam_smtp.health_alerts import init_health, observe
from ucon_trailcam_smtp.safe_diagnostics import cloud_fields, error_fields
from ucon_trailcam_smtp.camera_telemetry import REFRESH_SECONDS, init_telemetry, record_snapshot, record_history, prune_history
from ucon_trailcam_smtp.media_retention import capture_cutoff, parse_retention
from ucon_trailcam_smtp.maintenance_guard import require_startable


MAX_STEP = 3600
# Recheck recent windows for delayed visibility. The provider's completeness
# and pagination contract is still unverified.
OVERLAP = 15 * 60


def init_intake(db, camera_keys, now):
    parsed = [(key, split_camera_key(key)[0]) for key in camera_keys]
    if db.execute('SELECT 1 FROM diagnostic_events LIMIT 1').fetchone():
        raise ValueError('Diagnostic queue cannot be used for managed intake')
    init_health(db)
    active_providers = [p for p in PROVIDERS if any(prov == p for _, prov in parsed)]
    ucon_keys = [key for key, prov in parsed if prov == 'ucon']
    with db:
        db.execute('BEGIN IMMEDIATE')
        db.execute(DDL['cloud_runtime'])
        if db.execute('SELECT 1 FROM cloud_runtime').fetchone() is None:
            if db.execute('SELECT 1 FROM events LIMIT 1').fetchone():
                raise ValueError('Use a new intake database, not a historical test queue')
        db.executemany('INSERT OR IGNORE INTO cloud_runtime VALUES (?,0,0)',
                       [(provider,) for provider in active_providers])
        db.execute(DDL['cloud_cursors'])
        db.executemany('INSERT OR IGNORE INTO cloud_cursors VALUES (?,?,?)',
                       [(key, now, now) for key in ucon_keys])
        db.execute(DDL['ubox_intake'])
        db.executemany('INSERT OR IGNORE INTO ubox_intake (camera_uid,start_utc,last_scan_utc) VALUES (?,?,?)',
                       [(key, now, now) for key, prov in parsed if prov == 'ubox'])


def login_blocked(db, provider=DEFAULT_PROVIDER):
    spec = get_provider(provider)
    return db.execute("SELECT 1 FROM health_incidents WHERE category='login' AND scope=? "
                      "AND blocked=1 AND recovered_at IS NULL", (spec.name,)).fetchone() is not None


def resume_login(db, provider=DEFAULT_PROVIDER):
    """Explicit operator acknowledgement after correcting credentials; no secrets stored."""
    spec = get_provider(provider)
    with db:
        db.execute("UPDATE health_incidents SET blocked=0 WHERE category='login' AND scope=?", (spec.name,))
        db.execute('UPDATE cloud_runtime SET failures=0,next_due=0 WHERE provider=?', (spec.name,))


def window(db, uid, now, *, automatic_days=90):
    start, last = db.execute('SELECT start_utc,last_end FROM cloud_cursors WHERE camera_uid=?', (uid,)).fetchone()
    if now < last:
        raise ValueError('Clock moved behind persisted cloud cursor')
    cutoff = capture_cutoff(now, automatic_days)
    # Skip expired backlog without widening the normal one-hour catch-up.
    # Do not change the cursor until the bounded query/store succeeds.
    return max(start, last - OVERLAP, cutoff), min(now, max(last, cutoff) + MAX_STEP)


def photo_items(items, uid, begin, end, *, include_invalid_timestamps=False):
    """Select photo events for the requested interval and pass malformed candidates to evidence validation."""
    selected = []
    for item in items:
        if (not isinstance(item, dict) or item.get('uid', item.get('device_uid')) != uid
                or type(item.get('type')) is not int or item['type'] != 1):
            continue
        stamp = item.get('et_utc')
        within_window = type(stamp) is int and begin <= stamp <= end
        if within_window or (include_invalid_timestamps and not valid_event_timestamp(stamp)):
            selected.append(item)
    return selected


def evidence_state(db, camera_key):
    provider, _ = split_camera_key(camera_key)
    start, last = db.execute('SELECT start_utc,last_end FROM cloud_cursors WHERE camera_uid=?', (camera_key,)).fetchone()
    failures, due = db.execute('SELECT failures,next_due FROM cloud_runtime WHERE provider=?', (provider,)).fetchone()
    return dict(start_utc=start, last_end=last, failures=failures, next_due=due,
                login_blocked=login_blocked(db, provider))


def evidence_events(db, uid, observed_ids):
    events = []
    for ident, sightings in Counter(observed_ids).items():
        rows = db.execute('SELECT rowid,et_utc FROM events WHERE camera_uid=? AND itemid=?', (uid, ident)).fetchall()
        rowid, stamp = rows[0]
        # Stable within the same test queue. The provider ID can contain device data.
        events.append(dict(event_id=f'Q{rowid}', et_utc=stamp, sightings=sightings, queue_rows=len(rows)))
    return sorted(events, key=lambda event: (event['et_utc'], event['event_id']))


class Intake:
    def __init__(self, db, uids, *, discover, query=None, store=None, api_error,
                 provider=DEFAULT_PROVIDER, interval=60, emit=print,
                 refresh_devices=None, on_devices=None, automatic_days=90,
                 include_invalid_timestamps=False):
        self.provider = get_provider(provider).name
        parsed = tuple(uids)
        for key in parsed:
            if split_camera_key(key)[0] != self.provider:
                raise ValueError('Intake camera keys must match provider')
        if self.provider == 'ucon' and (query is None or store is None):
            raise ValueError('Ucon intake requires query and store callbacks')
        self.db, self.uids = db, parsed
        self.discover, self.query, self.store = discover, query, store
        self.api_error, self.interval, self.emit = api_error, interval, emit
        self.session = None
        self.refresh_devices, self.on_devices = refresh_devices, on_devices
        self.last_refresh = None
        self.ready_uids = set()
        capture_cutoff(0, automatic_days)
        self.automatic_days = automatic_days
        self.include_invalid_timestamps = include_invalid_timestamps

    @property
    def ready_keys(self):
        return self.ready_uids

    def backoff(self, now):
        failures, = self.db.execute('SELECT failures FROM cloud_runtime WHERE provider=?', (self.provider,)).fetchone()
        delay = min(900, self.interval * 2 ** min(failures + 1, 4))
        with self.db:
            self.db.execute('UPDATE cloud_runtime SET failures=?,next_due=? WHERE provider=?',
                            (failures + 1, now + delay, self.provider))
        return failures + 1, delay

    def _selected(self, devices):
        result = {}
        for key in self.uids:
            uid = split_camera_key(key)[1]
            matches = [d for d in devices if isinstance(d, dict) and d.get('device_uid') == uid]
            if len(matches) == 1:
                result[key] = matches[0]
        return result

    def _history(self, selected, now):
        # UBox activity needs every poll. Limit the historical series per
        # camera, even after a restart or an extra post-session observation.
        if self.provider == 'ubox':
            selected = {key: device for key, device in selected.items()
                        if not self.db.execute('SELECT 1 FROM camera_telemetry_history '
                                               'WHERE camera_uid=? AND observed_utc>? LIMIT 1',
                                               (key, now - REFRESH_SECONDS)).fetchone()}
        if selected:
            record_history(self.db, list(selected), list(selected.values()), now)

    async def refresh_now(self):
        """Refresh UBox activity once on the current authenticated session."""
        if self.provider != 'ubox' or self.session is None or self.refresh_devices is None:
            raise ValueError('No active UBox session')
        session_ref, _ = self.session
        devices = await self.refresh_devices(session_ref)
        if not isinstance(devices, list):
            raise self.api_error('Invalid device list', stage='device discovery', diagnostic_kind='invalid_schema')
        selected = self._selected(devices)
        self.session = (session_ref, devices)
        self.ready_uids.intersection_update(selected)
        now = int(time.time())
        self._history(selected, now)
        if self.on_devices is not None:
            self.on_devices(list(selected.values()), now, set())
        return devices

    async def cycle(self, now):
        db = self.db
        self.ready_uids.clear()
        if login_blocked(db, self.provider):
            self.emit(f'{get_provider(self.provider).display_name} login blocked (20005); '
                      f'correct credentials and explicitly resume --resume-login {self.provider}. No cloud requests.')
            return 'blocked'
        prior_failures, due = db.execute('SELECT failures,next_due FROM cloud_runtime WHERE provider=?',
                                         (self.provider,)).fetchone()
        if now < due:
            self.emit(f'{get_provider(self.provider).display_name} cloud retry not due; no cloud requests.')
            return 'deferred'
        fresh_devices = False
        covered = set()
        try:
            if self.session is None:
                self.session = await self.discover()
                fresh_devices = True
                observe(db, 'login', self.provider, healthy=True, now=now)
            session_ref, devices = self.session
            if (not fresh_devices and self.refresh_devices is not None
                    and (self.provider == 'ubox' or self.last_refresh is None
                         or now - self.last_refresh >= REFRESH_SECONDS)):
                devices = await self.refresh_devices(session_ref)
                self.session = (session_ref, devices)
                fresh_devices = True
            if not isinstance(devices, list):
                raise self.api_error('device discovery: invalid list', stage='device discovery', diagnostic_kind='invalid_schema')
            auth_headers = session_ref.headers if hasattr(session_ref, 'headers') else session_ref
            selected = self._selected(devices)
            if fresh_devices:
                self._history(selected, now)
            last_camera_error = None
            for key in self.uids:
                try:
                    if key not in selected:
                        raise self.api_error('Configured camera missing or ambiguous', stage='device discovery',
                                             diagnostic_kind='camera_selection')
                    if self.query is not None:
                        if await self.poll_camera(auth_headers, key, selected[key]['device_uid'], now):
                            covered.add(key)
                except self.api_error as exc:
                    if getattr(exc, 'http_status', None) == 401 or getattr(exc, 'stage', None) == 'login':
                        raise
                    last_camera_error = exc
                    self.emit(f'Camera cloud check failed; {cloud_fields(exc)} cursor retained.')
                    continue
                self.ready_uids.add(key)
            if last_camera_error is not None and not self.ready_uids:
                raise last_camera_error
        except self.api_error as exc:
            self.ready_uids.clear()
            stage = getattr(exc, 'stage', None)
            code = getattr(exc, 'api_code', None)
            if stage == 'login':
                observe(db, 'login', self.provider, healthy=False, now=now, code=code, blocked=code == 20005)
            else:
                if stage == 'device discovery':
                    observe(db, 'login', self.provider, healthy=True, now=now)
                    self.session = None
                observe(db, 'api', self.provider, healthy=False, now=now, code=code)
            if getattr(exc, 'http_status', None) in (401, 403):
                self.session = None
            failures, delay = self.backoff(now)
            blocked = login_blocked(db, self.provider)
            stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat()
            action = 'manual_resume_required' if blocked else f'retry_in={delay}s'
            self.emit(f'Cloud check failed; provider={self.provider} {cloud_fields(exc)} '
                      f'failures={failures} {action} utc={stamp}; cursor retained.')
            return 'blocked' if blocked else 'error'
        if fresh_devices:
            if self.on_devices is not None:
                matched = [device for key, device in selected.items() if key in self.ready_uids]
                self.on_devices(matched, now, covered)
            self.last_refresh = now
        observe(db, 'api', self.provider, healthy=last_camera_error is None, now=now,
                code=getattr(last_camera_error, 'api_code', None))
        with db:
            db.execute('UPDATE cloud_runtime SET failures=0,next_due=0 WHERE provider=?', (self.provider,))
        if prior_failures:
            stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat()
            self.emit(f'Cloud recovered; provider={self.provider} previous_failures={prior_failures} '
                      f'utc={stamp}; retry state cleared.')
        return 'partial' if last_camera_error is not None else 'ok'

    async def poll_camera(self, headers, key, raw_uid, now):
        begin, end = window(self.db, key, now, automatic_days=self.automatic_days)
        if end <= begin:
            self.emit('Cloud intake baseline initialized; no elapsed interval yet.')
            return False
        result = await self.query(headers, raw_uid, begin, end)
        items = photo_items(result['items'], raw_uid, begin, end,
                            include_invalid_timestamps=self.include_invalid_timestamps)
        added, known, rejected, pending = self.store(key, items)
        if rejected:
            raise self.api_error('Cloud photo metadata rejected; cursor retained', stage='cloud event list',
                                 diagnostic_kind='metadata_rejected')
        # Store commits first. An interruption before cursor commit can safely replay.
        with self.db:
            self.db.execute('UPDATE cloud_cursors SET last_end=? WHERE camera_uid=?', (end, key))
        self.emit(f'Cloud intake: new={added}, known={known}, pending={pending}, window={end-begin}s')
        return end == now


async def run(args):
    require_startable(args.config, args.queue_db)
    import httpx
    from ucon_trailcam_smtp.camera_smtp import load_profiles
    from ucon_trailcam_smtp.cloud_api import ApiError, list_cloud_events, list_devices, open_session
    from ucon_trailcam_smtp.event_queue import open_queue, ingest_events
    from ucon_trailcam_smtp.queue_download import batch_lock
    from ucon_trailcam_smtp.ucon_auth import read_credentials
    configured = load_profiles(args.config)
    profiles = [p for p in configured if p.enabled]
    if not profiles:
        raise ValueError('No enabled cameras')
    record_evidence = getattr(args, 'evidence', False)
    if record_evidence and (len(profiles) != 1 or profiles[0].provider != 'ucon'):
        raise ValueError('Evidence requires exactly one enabled Ucon test camera')
    with args.config.open('rb') as source:
        retention = parse_retention(tomllib.load(source).get('retention'))
    active_providers = tuple(prov for prov in PROVIDERS if any(p.provider == prov for p in profiles))
    by_provider = {prov: [p for p in profiles if p.provider == prov] for prov in active_providers}
    with batch_lock(args.queue_db, create=True), ExitStack() as stack:
        require_startable(args.config, args.queue_db)
        db = stack.enter_context(closing(open_queue(args.queue_db)))
        from ucon_trailcam_smtp.route_state import check_bindings
        check_bindings(db, configured)
        routes = {p.queue_key: p.selected() for p in profiles}
        init_intake(db, [p.queue_key for p in profiles], int(time.time()))
        init_telemetry(db)
        for prov in dict.fromkeys(args.resume_login or ()):
            resume_login(db, prov)
        if not record_evidence and all(login_blocked(db, prov) for prov in active_providers):
            print('Login blocked (20005); correct credentials and use --resume-login <provider>. No cloud requests.')
            return 1

        def make_on_devices(prov):
            group = by_provider[prov]
            def on_devices(devices, now, covered):
                selected = {device['device_uid']: device for device in devices}
                for p in group:
                    device = selected.get(p.uid)
                    if device is None:
                        continue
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

        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            evidence = None
            observed_ids = None
            intakes = {}
            for prov in active_providers:
                async def discover(p=prov):
                    account, password = read_credentials(interactive=False, provider=p)
                    return await open_session(client, account, password, provider=p)

                async def refresh(session, p=prov):
                    return await list_devices(client, session.headers, provider=p, origin=session.api_origin)

                if prov == 'ucon':
                    async def query(headers, raw_uid, begin, end):
                        if evidence is not None:
                            evidence['request'] = dict(begin=begin, end=end, requested_utc=int(time.time()))
                        return await list_cloud_events(client, headers, raw_uid, begin, end)

                    def store(key, items):
                        if evidence is None:
                            return ingest_events(args.queue_db, key, items, routes=routes[key])
                        counts = ingest_events(args.queue_db, key, items, routes=routes[key], observed_ids=observed_ids)
                        new, known, rejected, pending = counts
                        evidence['counts'] = dict(new=new, known=known, rejected=rejected, pending=pending)
                        return counts
                else:
                    query = store = None

                intakes[prov] = Intake(
                    db, [p.queue_key for p in by_provider[prov]],
                    provider=prov,
                    discover=discover, query=query, store=store,
                    api_error=ApiError, interval=args.interval,
                    refresh_devices=refresh, on_devices=make_on_devices(prov),
                    automatic_days=retention.automatic_days,
                    include_invalid_timestamps=record_evidence and prov == 'ucon',
                )
            results = []
            next_history_cleanup = 0
            for i in range(args.cycles):
                if time.monotonic() >= next_history_cleanup:
                    prune_history(db, int(time.time()), retention.telemetry_days, apply=True)
                    next_history_cleanup = time.monotonic() + 3600
                now = int(time.time())
                cycle_statuses = []
                for prov in active_providers:
                    if record_evidence and prov == 'ucon':
                        observed_ids = []
                        evidence = dict(cycle_utc=now, before=evidence_state(db, profiles[0].queue_key),
                                        request=None, counts=None, events=[])
                    status = 'error'
                    try:
                        status = await intakes[prov].cycle(now)
                    except Exception as exc:
                        print(f'Cloud intake stopped; provider={prov} {error_fields(exc)}.')
                        status = 'error'
                    finally:
                        if evidence is not None and prov == 'ucon':
                            outcome = 'baseline' if status == 'ok' and evidence['request'] is None else status
                            if evidence['counts'] is not None:
                                evidence['events'] = evidence_events(db, profiles[0].queue_key, observed_ids)
                            evidence.update(status=outcome, finished_utc=int(time.time()),
                                            after=evidence_state(db, profiles[0].queue_key))
                            print('Cloud evidence: ' + json.dumps(evidence), flush=True)
                    cycle_statuses.append(status)
                results.extend(cycle_statuses)
                if all(s == 'blocked' for s in cycle_statuses):
                    break
                if i + 1 < args.cycles:
                    await asyncio.sleep(args.interval)
            expected = args.cycles * len(active_providers)
            print(f'Cloud intake complete: successful={results.count("ok")}/{expected}; no P4P or SMTP.')
            return int(any(s != 'ok' for s in results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', required=True, type=Path)
    parser.add_argument('--queue-db', required=True, type=Path)
    parser.add_argument('--cycles', type=int, default=1)
    parser.add_argument('--interval', type=int, default=60)
    parser.add_argument('--evidence', action='store_true', help='Emit sanitized poll evidence for one test camera')
    parser.add_argument('--resume-login', action='append', choices=PROVIDERS, default=None,
                        metavar='{ucon,ubox}',
                        help='Explicitly release persisted login block for ucon or ubox')
    args = parser.parse_args()
    if not 1 <= args.cycles <= 1000 or not 10 <= args.interval <= 900:
        parser.error('cycles 1–1000; interval 10–900 seconds')
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        print(f'Cloud intake stopped; {error_fields(exc)}.')
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
