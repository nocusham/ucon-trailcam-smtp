"""Single queue contract. Initialize only a newly created file."""
from contextlib import closing
import sqlite3

SCHEMA_VERSION = 4
DDL = {
    'alert_deliveries': """CREATE TABLE IF NOT EXISTS alert_deliveries (
            category TEXT NOT NULL, scope TEXT NOT NULL, first_failure INTEGER NOT NULL,
            started_utc INTEGER NOT NULL, recovered_utc INTEGER, message_id TEXT NOT NULL,
            outcome TEXT NOT NULL, PRIMARY KEY(category,scope,first_failure,started_utc,message_id))""",
    'camera_telemetry': """CREATE TABLE IF NOT EXISTS camera_telemetry (
            camera_uid TEXT PRIMARY KEY CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), observed_utc INTEGER NOT NULL,
            latest_active_utc INTEGER, activity_field_seen INTEGER NOT NULL,
            battery INTEGER, signal INTEGER, online_state TEXT,
            charging INTEGER, low_power INTEGER, fallback_since INTEGER,
            source TEXT NOT NULL, activity_utc INTEGER, status TEXT NOT NULL)""",
    'camera_telemetry_history': """CREATE TABLE IF NOT EXISTS camera_telemetry_history (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), observed_utc INTEGER NOT NULL,
            latest_active_utc INTEGER, battery INTEGER, signal INTEGER,
            online_state TEXT, charging INTEGER, low_power INTEGER,
            PRIMARY KEY(camera_uid,observed_utc))""",
    'cloud_cursors': """CREATE TABLE IF NOT EXISTS cloud_cursors (
            camera_uid TEXT PRIMARY KEY CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), start_utc INTEGER NOT NULL, last_end INTEGER NOT NULL)""",
    'cloud_runtime': """CREATE TABLE IF NOT EXISTS cloud_runtime (
            provider TEXT PRIMARY KEY CHECK(provider IN ('ucon','ubox')),
            failures INTEGER NOT NULL, next_due INTEGER NOT NULL)""",
    'deliveries': """CREATE TABLE IF NOT EXISTS deliveries (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), route_name TEXT NOT NULL, itemid TEXT NOT NULL,
            message_id TEXT NOT NULL, started_utc INTEGER NOT NULL,
            accepted_utc INTEGER, PRIMARY KEY(camera_uid,itemid,route_name),
            FOREIGN KEY(camera_uid,itemid,route_name) REFERENCES event_routes(camera_uid,itemid,route_name))""",
    'delivery_marks': """CREATE TABLE IF NOT EXISTS delivery_marks (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL, recipient_key TEXT NOT NULL,
            et_utc INTEGER NOT NULL, accepted_utc INTEGER NOT NULL CHECK(accepted_utc>0),
            PRIMARY KEY(camera_uid,itemid,recipient_key))""",
    'delivery_resolutions': """CREATE TABLE IF NOT EXISTS delivery_resolutions (
            kind TEXT NOT NULL, camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), route_name TEXT NOT NULL, message_id TEXT NOT NULL,
            started_utc INTEGER NOT NULL, resolved_utc INTEGER NOT NULL,
            decision TEXT NOT NULL, route_json TEXT, items_json TEXT NOT NULL, evidence TEXT,
            PRIMARY KEY(kind,camera_uid,route_name,message_id))""",
    'delivery_routes': """CREATE TABLE IF NOT EXISTS delivery_routes (
                camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), route_name TEXT NOT NULL, itemid TEXT NOT NULL,
                route_json TEXT NOT NULL, PRIMARY KEY(camera_uid,itemid,route_name),
            FOREIGN KEY(camera_uid,itemid,route_name) REFERENCES event_routes(camera_uid,itemid,route_name))""",
    'diagnostic_events': """CREATE TABLE IF NOT EXISTS diagnostic_events (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL, et_utc INTEGER NOT NULL,
            metadata_json TEXT NOT NULL, PRIMARY KEY(camera_uid,itemid))""",
    'download_attempts': """CREATE TABLE IF NOT EXISTS download_attempts (
            path TEXT PRIMARY KEY, camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL,
            created_utc INTEGER NOT NULL)""",
    'download_retries': """CREATE TABLE IF NOT EXISTS download_retries (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL,
            last_attempt INTEGER NOT NULL, next_due INTEGER NOT NULL,
            failures INTEGER NOT NULL DEFAULT 0, first_failure INTEGER,
            last_failure INTEGER, failed_attempt INTEGER, reason TEXT,
            PRIMARY KEY(camera_uid,itemid))""",
    'downloads': """CREATE TABLE IF NOT EXISTS downloads (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL, sd_time INTEGER NOT NULL,
            path TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL,
            width INTEGER NOT NULL, height INTEGER NOT NULL,
            PRIMARY KEY(camera_uid,itemid), UNIQUE(camera_uid,sd_time))""",
    'event_routes': """CREATE TABLE IF NOT EXISTS event_routes (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL, route_name TEXT NOT NULL,
            state TEXT NOT NULL CHECK(state IN ('open','accepted','expired','uncertain','smtp_oversize')),
            accepted_utc INTEGER, prepare_due_utc INTEGER NOT NULL DEFAULT 0,
            CHECK ((state='accepted' AND accepted_utc IS NOT NULL AND accepted_utc>0)
                OR (state<>'accepted' AND accepted_utc IS NULL)),
            PRIMARY KEY(camera_uid,itemid,route_name),
            FOREIGN KEY(camera_uid,itemid) REFERENCES events(camera_uid,itemid),
            FOREIGN KEY(camera_uid,route_name) REFERENCES smtp_route_bindings(camera_uid,route_name))""",
    'events': """CREATE TABLE IF NOT EXISTS events (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL, et_utc INTEGER NOT NULL,
            metadata_json TEXT NOT NULL, state TEXT NOT NULL, plan_json TEXT NOT NULL,
            PRIMARY KEY(camera_uid,itemid))""",
    'health_incidents': """CREATE TABLE IF NOT EXISTS health_incidents (
            category TEXT NOT NULL, scope TEXT NOT NULL, first_failure INTEGER NOT NULL,
            last_failure INTEGER NOT NULL, failures INTEGER NOT NULL, code INTEGER,
            blocked INTEGER NOT NULL, recovered_at INTEGER, last_attempt INTEGER,
            last_notice INTEGER, PRIMARY KEY(category,scope))""",
    'historical_deliveries': """CREATE TABLE IF NOT EXISTS historical_deliveries (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), route_name TEXT NOT NULL, itemid TEXT NOT NULL, message_id TEXT NOT NULL,
            et_utc INTEGER NOT NULL, started_utc INTEGER NOT NULL, accepted_utc INTEGER,
            metadata_json TEXT NOT NULL, path TEXT NOT NULL, sha256 TEXT NOT NULL,
            size INTEGER NOT NULL, route_json TEXT NOT NULL,
            PRIMARY KEY(camera_uid,itemid,route_name,message_id))""",
    'media_cleanup': """CREATE TABLE IF NOT EXISTS media_cleanup (
                camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'),itemid TEXT NOT NULL,removed_utc INTEGER NOT NULL,
                size INTEGER NOT NULL,PRIMARY KEY(camera_uid,itemid))""",
    'original_repairs': """CREATE TABLE IF NOT EXISTS original_repairs (
            path TEXT PRIMARY KEY, camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), itemid TEXT NOT NULL,
            sha256 TEXT NOT NULL, size INTEGER NOT NULL, reason TEXT NOT NULL, repaired_utc INTEGER NOT NULL)""",
    'smtp_pacing': """CREATE TABLE IF NOT EXISTS smtp_pacing (
            id INTEGER PRIMARY KEY CHECK(id=1), last_attempt_ns INTEGER NOT NULL,
            camera_uid TEXT CHECK(camera_uid IS NULL OR camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'),
            route_name TEXT)""",
    'smtp_retries': """CREATE TABLE IF NOT EXISTS smtp_retries (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), route_name TEXT NOT NULL, failures INTEGER NOT NULL,
            last_failure INTEGER NOT NULL, next_due INTEGER NOT NULL,
            PRIMARY KEY(camera_uid,route_name))""",
    'smtp_route_bindings': """CREATE TABLE IF NOT EXISTS smtp_route_bindings (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), route_name TEXT NOT NULL, recipient_key TEXT NOT NULL,
            PRIMARY KEY(camera_uid,route_name))""",
    'smtp_size_limits': """CREATE TABLE IF NOT EXISTS smtp_size_limits (
            camera_uid TEXT NOT NULL CHECK(camera_uid GLOB 'ucon:?*' OR camera_uid GLOB 'ubox:?*'), route_name TEXT NOT NULL, route_key TEXT NOT NULL,
            size_limit INTEGER NOT NULL, observed_utc INTEGER NOT NULL,
            PRIMARY KEY(camera_uid,route_name))""",
    'ubox_intake': """CREATE TABLE IF NOT EXISTS ubox_intake (
            camera_uid TEXT PRIMARY KEY CHECK(camera_uid GLOB 'ubox:?*'),
            start_utc INTEGER NOT NULL, last_scan_utc INTEGER NOT NULL,
            baseline_active_utc INTEGER, pending_active_utc INTEGER,
            last_session_utc INTEGER, more_clips INTEGER NOT NULL DEFAULT 0 CHECK(more_clips IN (0,1)),
            failures INTEGER NOT NULL DEFAULT 0, first_failure INTEGER,
            last_failure INTEGER, next_due INTEGER NOT NULL DEFAULT 0, reason TEXT)""",
}
REQUIRED = frozenset(DDL)


def schema_rows(db):
    return set(db.execute('SELECT type,name,tbl_name,sql FROM sqlite_master'))


def expected_rows(tables):
    # Only execute the trusted literal definitions above, never SQL from
    # a backup or a candidate release.
    with closing(sqlite3.connect(':memory:')) as db:
        for name in sorted(tables):
            db.execute(DDL[name])
        return schema_rows(db)


def check_schema(db):
    """Check all tables and autoindexes without executing untrusted SQL."""
    if (db.execute('PRAGMA user_version').fetchone() != (SCHEMA_VERSION,)
            or db.execute('PRAGMA application_id').fetchone() != (0,)):
        raise ValueError('Unexpected SQLite schema version or application ID')
    rows = schema_rows(db)
    tables = {name for kind, name, _, _ in rows if kind == 'table'}
    if tables != REQUIRED:
        raise ValueError('Unexpected or missing queue tables')
    if rows != expected_rows(tables):
        raise ValueError('Queue schema differs from reviewed contract')
    return {'schema_contract': SCHEMA_VERSION, 'tables': len(tables)}


def initialize(db):
    if schema_rows(db) or db.execute('PRAGMA user_version').fetchone() != (0,):
        raise ValueError('Refusing to overwrite an existing queue')
    db.execute('PRAGMA foreign_keys=ON')
    with db:
        db.execute('BEGIN IMMEDIATE')
        for sql in DDL.values():
            db.execute(sql)
        db.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
        check_schema(db)


def validate(db):
    db.execute('PRAGMA foreign_keys=ON')
    check_schema(db)
    return db
