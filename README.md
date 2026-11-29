# ucon-trailcam-smtp

Experimental self-hosted SMTP bridge for Ucon 4G trail cameras, using original SD-card images without modifying camera firmware. The UBIA backend is still required for authentication, event discovery and relay connectivity. Paid cloud storage is not intended; service entitlement and long-term availability are not guaranteed.

**Reference camera: DEATTI DL04.** Manufacturer and model designation confirmed by the owner on both the camera and its retail box on 2026-11-26. Earlier development notes use the label `H4`; its origin and status as a vendor or internal hardware designation are unverified. In this repository it refers to the same reference test camera, not a separately validated model. Existing `h4_*` compatibility module names are retained for now.

**Development status (2026-11-27):** the DEATTI DL04 reference camera's cloud discovery, SD original download and SMTP delivery are live-tested. The reference-server soak run reached 1,529 cycles; six new SMTP acceptances and six relay openings were reported in the latest cumulative counters, all six messages were confirmed received by the owner, and three transient cloud failures recovered automatically. The process restart completed 3/3 cycles without error, relay or resend; the queue remained at ten sent events. Sustained outages, actual SMTP/SD failure recovery and production deployment remain pending. Do not treat this version as an unattended production release.

## Current status

| Component | Status |
| --- | --- |
| Python / SDK | Python 3.14.4 on Ubuntu test server; SDK 0.1.16 pinned |
| Unit tests | 484/484 passed at 013ab5d (3.801 s), umask 0002; final system acceptance and live regression pending |
| Ucon cloud event query | Live confirmed, no client-initiated P4P session |
| Cloud watch | 6/6 successful polls with one login; new event and duplicate detection confirmed |
| Camera selection | Exact UID from enabled local camera profile; live cloud query and relay credential discovery confirmed |
| Cloud camera name | Server API returned the configured app display name; local alias remains independent |
| SD matching | Three same-day cloud events matched DEATTI DL04 PIR stills with zero offset |
| Original download | Three 5120 x 2880 JPEGs in one 10.3 s relay session; all MD5 checks passed |
| SQLite | Persistent event identity, downloaded/sent states and receipts; no duplicate download or send in repeat tests |
| SMTP single | Three separate messages received on private TLS server; received attachment SHA256 exactly matched the SD original |
| SMTP grouped | MIME preview confirmed; real grouped delivery not tested |
| Camera-specific SMTP | Live single-camera preview; distinct two-camera routes tested synthetically |
| Credentials | Private .env loaded successfully without exported credentials; mode 600 confirmed |
| Continuous service / retry | Integrated; normal reference-server soak and restart validated; sustained failure recovery pending |
| Proxmox LXC / systemd | Deferred until application validated |
| Revierwelt | Single-image guard implemented; live delivery deferred |

The DEATTI DL04 works with a personal SIM in the reference tests. Cloud event type 1 is a candidate for DL04 PIR stills (SD event type 4, photo length 65535); do not generalize to other models without validation. Remote deletion is not implemented. Actual SIM billing, extended sleep behavior, event availability latency, pagination, entitlement and long outage recovery remain unverified.

## Installation and local configuration

The owner-approved deployment design uses a single freely chosen installation directory (default `~/ucon-trailcam-smtp`), optional service account, manual or systemd user/system operation and no root requirement for application installation. See [current deployment architecture](deploy/README.md). The simplified install/update/uninstall scripts and systemd unit generator are implemented in the development branch; see the deployment architecture for their current interfaces. The following are source-checkout instructions only. Final disposable lifecycle and target acceptance are still pending.

These source-checkout instructions describe the restructuring branch, not a production release. Select the branch explicitly in a new development checkout; never switch the active L3 checkout. The default main branch still uses its historical root templates.

Linux, Python 3.12+ as required by the pinned SDK; use a private checkout and an unprivileged user. For current development stay on the existing Ubuntu test server. Do not create the production LXC yet.

```sh
git clone https://github.com/nocusham/ucon-trailcam-smtp.git
cd ucon-trailcam-smtp
git switch refactor/repository-layout
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -t . -v
umask 077
test -e .env || cp config/.env.example .env
test -e config.local.toml || cp config/config.example.toml config.local.toml
chmod 600 .env config.local.toml
nano .env
nano config.local.toml
```

For an inactive development checkout, review changes before updating and rerun tests. Never update the active L3 checkout. Do not overwrite existing local configuration. The annotated English template [config.example.toml](config/config.example.toml) explains every field. See [credential setup](docs/CREDENTIALS.md) for literal KEY=value syntax, password sources, file ownership and restart behavior. File values override existing environment variables; never source the .env as shell code. Use a separate password entry for each private SMTP credential as needed. Only the public Revierwelt password "mail" is permitted directly in the profile, restricted to the known server and recipient domain. The test suite must never read the real credential file. Earlier credential assertions were fixed in commit 49f6de4; any exposed password should be rotated.

Each camera profile has an independent UID, enabled flag and SMTP host, port, security, sender, recipient, username, password reference, mode and limit. Names are local aliases, not account device indices. Configured-camera image subjects use `UCON testkamera - 15.01.2026 14:52:05 MEZ` (capture date/time in Europe/Berlin with MEZ/MESZ, not server or delivery time). Grouped subjects also include the number of originals and their capture-time range. Original attachment names and bytes are unchanged. Legacy unconfigured SMTP probes retain their original subjects. No fallback to a global destination. Revierwelt requires a distinct recipient for each camera and one attachment per message. Private destinations may use grouped mode, but never mix images from different cameras. One recipient per camera is currently supported. Use STARTTLS or implicit TLS with certificate verification for private mail. Revierwelt's TLS support is not confirmed.

## Manual diagnostic workflow (historical reference tests)

Examples use the configured alias `testkamera`, replace it locally. All commands below assume an activated virtual environment. Never publish real UIDs, account names, passwords, signed URLs, packet captures, private images or database contents.

### 1. Login and device discovery

```sh
python cloud_probe.py --config config.local.toml --camera testkamera --hours 24
python probe.py --config config.local.toml --camera testkamera
```

These commands authenticate, verify the selected UID, and (first command only) query cloud events. Neither initiates P4P or SMTP. Legacy index-based diagnostics are still available but must not be used for automatic multi-camera routing. The device-list response includes device_name; use the local profile's UID for identity. A dedicated device discovery CLI is planned, not implemented.

### 2. Bounded cloud watch and SQLite queue

```sh
python cloud_probe.py --config config.local.toml --camera testkamera \
  --watch --hours 24 --cycles 6 --interval 60 --overlap 300 \
  --queue-db data/events-watch-test.sqlite3
```

The first poll scans 24 hours, subsequent polls overlap the last successful end by five minutes. HTTP 401/403 resets the cloud session; other API errors use bounded backoff. Cursor is currently in memory only. No image downloads or SMTP. Database keys are camera_uid + itemid. This is a historical test queue: never promote it into a production queue or blindly deliver historical events.

### 3. Match SD events and download originals

Choose a calendar day containing known test events; examples refer to the validated reference test day. The camera may wake and consume mobile data; close the app and do not run concurrent camera clients.

```sh
python probe.py --config config.local.toml --camera testkamera \
  --events --day 2026-11-26 --sd-flow app \
  --match-queue data/events-watch-test.sqlite3
# Create a NEW test copy only; do not overwrite or reset existing batch DB.
sqlite3 data/events-watch-test.sqlite3 ".backup data/events-batch-test.sqlite3"
chmod 600 data/events-batch-test.sqlite3
python probe.py --config config.local.toml --camera testkamera \
  --events --day 2026-11-26 --sd-flow app \
  --download-queue data/events-batch-test.sqlite3 --batch-limit 3 \
  --output-dir media/batch-test
```

Matching is unique within ±2 seconds, excluding SD network-wake type 3. No thumbnail fallback. Each complete original is checked against metadata MD5, fully decoded and saved with a safe native basename where available. SHA256, size and dimensions are committed with the downloaded state. On a repeated run verified already-downloaded files are skipped. The configured UID login/discovery and actual SD transfer are live-confirmed. Legacy app-flow batch transfer itself is live-confirmed.

### 4. Camera-specific SMTP preview and explicit send

```sh
python camera_smtp.py --config config.local.toml \
  --queue-db data/events-batch-test.sqlite3 --day 2026-11-26
```

Without --send: local validation only. The --preview-sent option previews already delivered images and cannot be combined with --send. To test actual delivery of new downloaded images only, add --send and keep the private TLS test recipient. No Revierwelt live test yet. Do not reset sent states. The older queue_smtp.py global sender refuses a multi-camera database.

```sh
sqlite3 -readonly data/events-batch-test.sqlite3 \
  'SELECT state,count(*) FROM events GROUP BY state;'
```

States: pending (awaiting original), downloaded (verified original), uncertain (committed before SMTP), sent (SMTP helper returned successfully). SMTP acceptance is not proof of inbox delivery; on an unclear outcome the affected message is not automatically resent. Grouped messages commit all associated states together. A route receipt records the destination used, not passwords. Prior uncertain delivery blocks that camera; newly uncertain delivery stops the invocation. No automated resolution or retry yet. SMTP image loader limit is 8 MiB; SD downloader limit 16 MiB. No resizing or silent fallback.

## Protocol findings and measured reference results

The compatibility layer tested with the DEATTI DL04 (historical `h4_*` module names) corrects P4P tail permutations, outbound KCP encoding, relay conversation selection, native RDT framing and KCP receive-queue draining, without modifying installed SDK or camera firmware. The app SD flow stops the live stream before photo transfer. The production image source is the SD original, not the cloud snapshot. Cloud preview retrieval is development-only.

| Test | Result |
| --- | --- |
| Cloud snapshot | 640 x 360 JPEG, 5,948 bytes |
| SD listing and matching | 6.9 s, 103,460 estimated server IPv4/UDP bytes |
| Z12 single original | 247,692 bytes, 7.6 s, 537,551 estimated server IPv4/UDP bytes |
| B1 three originals | 763,883 JPEG bytes total, 638/638 blocks, 10.3 s, 1,235,998 estimated server IPv4/UDP bytes |

These are server-side measurements, not SIM billing or independent controlled comparisons. Intermittent initial settings ACK failures are still possible.

## Optional error notification channel

An independent TLS SMTP account and private recipient can be configured in [alerts] / [alerts.smtp]. Defaults: login 15 minutes, API 30 minutes, repeated failed SD-original downloads of known outstanding cloud events 24 hours, repeat reminder 24 hours, alarm SMTP retry 60 minutes and optional recovery notice. Disabled by default. Persistent incident and notification state logic exists; automatic health observation/dispatch is not yet wired into the continuous service. No extra active camera reachability probes. Optional per-camera inactivity detection after seven days without reported activity is implemented in the bounded cloud test, disabled by default; automatic mail dispatch remains pending. The DEATTI DL04 device-list field dynamic_info.latest_active_utc is a plausible UTC Unix timestamp in seconds and updated ten seconds after a new PIR photo in a live test without an app or client P4P session. Periodic status reports without PIR remain unverified. For models without this field, a no-photo-event warning is the planned fallback. The manual alert test was accepted and received on the reference server. Manual configuration check and explicit test:

```sh
python health_alerts.py --config config.local.toml
python health_alerts.py --config config.local.toml --send-test
```

The second command requires enabled=true and a configured private alert destination. No camera/cloud activity or queue updates. See [health alert configuration and semantics](docs/ALERTS.md).

## Retry-aware original download test

Optional [download_retry] in the local TOML sets initial_minutes=5 and max_minutes=360. Use the existing configured SD batch command with the additional --retry-due flag. The SQLite register persists next due time and actual failures per pending photo. A bounded batch with no due originals skips the relay; actual list/transfer timeouts and missing/ambiguous matches are recorded, other exceptions are not yet classified. A confirmed repeated failure of the same outstanding event spanning the camera alarm threshold creates a per-camera incident. No email is sent in this manual test. A different successful photo cannot clear older failed pending originals. Eight new retry-core tests and eleven existing alarm tests passed locally; full CLI/SDK path and server suite still require validation. See [ALERTS.md](docs/ALERTS.md).

## Persistent cloud intake test

The live retry-aware SD batch downloaded one 5120 x 2880 original (256,172 bytes, 214/214 blocks, matching MD5, safe camera basename) in 10.4 seconds, with estimated server IPv4/UDP traffic of 601,949 bytes. Repeating the batch immediately selected zero due items and opened no relay. No confirmed failure in that live run.

New bounded cloud_intake.py test uses an independent new database. It records a per-camera startup cutoff (no historical event import), a persisted overlapping cursor (five minutes) and one-hour forward catch-up steps. Events commit before the cursor, so a replay after interruption is deduplicated. DEATTI DL04 candidate photo type 1 only. One account login reused per invocation. HTTP 401/403 resets the session; other errors get persisted backoff (up to 15 minutes). A confirmed login-stage API code 20005 persists a login block; correct credentials and explicitly use --resume-login with the same database. No credential hashes stored. Legacy probes remain manual and do not enforce this block. Only bounded intake is enabled, no P4P or mail. Current implementation stops the remaining cameras in a cycle after an API error; multi-camera fault isolation, pagination, long-gap completeness and periodic device telemetry are still pending.

```sh
python cloud_intake.py --config config.local.toml --queue-db data/events-intake-test.sqlite3 --cycles 3 --interval 60
```

Use a fresh path for the first run, never an old historical or production queue. Trigger a new PIR after the start, then repeat against the same path to check the persisted cursor. Nine core tests with synthetic API/store and real SQLite passed locally. One additional HTTP mock test checks structured login errors; full SDK/CLI and real cloud test are pending.

## Passive telemetry test

Persistent intake was live-validated (137 tests passed, 5/5 then 2/2 successful cycles, two distinct pending events, unchanged startup cutoff). It now stores allowlisted latest telemetry per enabled camera in camera_telemetry at login and every 15 minutes using the same authenticated cloud session. Per-camera optional inactivity_warning=false and inactivity_days=7 (1–365) precede [cameras.smtp]. Two fresh stale observations prepare a separate inactivity incident. The fallback for cameras lacking the field starts only with current photo queries and resets after observation gaps; model compatibility and API completeness remain unverified. Invalid/missing known activity metadata never means offline. No P4P or mail in this test; automatic dispatch must explicitly gate inactivity on fresh cloud observations. Eight new tests and twenty existing alarm/intake tests passed locally. See [ALERTS.md](docs/ALERTS.md).

## Integrated service (reference-server test)

The first sequential service is implemented in trailcam_service.py; see [SERVICE.md](docs/SERVICE.md) for staged tests and explicit action flags. It reuses the authenticated device response for due SD-original batches, requires the original camera filename, closes relays before SMTP and independently processes existing downloads and due alarms even if cloud login is blocked. Default one cycle; --loop is explicit. The first integrated reference-server test passed: 154 tests, two original photos in one 8.5-second relay, two separate emails received, both events committed as sent. A subsequent ten-cycle run completed without errors, detected one new photo, opened one 9.3-second relay, accepted one new SMTP message and retained three sent events without duplicates. Nine idle cycles opened no relay. Long-duration and actual fault validation remain pending; do not deploy unattended yet.

## Known API errors and recovery plan

| Observation | Implemented now | Planned service behavior |
| --- | --- | --- |
| Login API code 20005 after deliberately wrong password | Structured error; persistent block in bounded intake | Integrate same block into full service; explicit resume after correcting credentials; existing verified files may still be sent |
| HTTP 401/403 during watch | Drop session and authenticate next attempt | Bounded reauthentication |
| Other cloud/network errors | Bounded watch backoff | Persistent cursor, capped backoff and recovery |
| Camera/SD failure | Manual test fails; committed files retained | Per-camera persistent retry policy |
| SMTP outcome uncertain | Retain uncertain, no automatic resend | Explicit safe resolution, distinguish known pre-send failures |

Code 20005 is observed for a wrong password, not a proven exhaustive vendor error mapping. The login-specific retry suspension is implemented in the bounded persistent intake test, not yet in the full service.

## Roadmap

Completed development milestones and remaining validation gates are distinguished below. See the restructuring section and [service evidence](docs/SERVICE.md) for the latest test results.

- [x] DEATTI DL04 original transfer, cloud event intake, matching, persistent file receipt and SMTP test.
- [x] Per-camera SMTP profiles, protected credentials, UID-based cloud and device discovery.
- [x] Isolate credential tests from local .env; 108 tests confirmed.
- [ ] Integrate UID-based real SD transfer and multi-camera processing on the current server.
- [x] Implement optional independent alarm SMTP configuration and persistent incident notification core (11 local tests).
- [x] Validate manual alert SMTP live (test mail received).
- [x] Integrate observation/dispatch and optional inactivity state into the service, without extra active camera checks; live automatic alert delivery remains pending.
- [x] Persistent download retry core with explicit retry-aware SD batch test (core tested locally; live integration pending).
- [x] Persistent intake cursor, startup cutoff, bounded catch-up and login-specific retry block in bounded test (nine core tests).
- [x] Validate normal bounded intake and integrate service processing; freshness/pagination and automatic alert delivery still require live validation.
- [x] Integrate continuous service, retry handling and optional retention; sustained outage, multi-camera isolation and actual deletion tests remain pending.
- [ ] Device discovery helper; do not auto-enable newly discovered cameras.
- [ ] Test wake after extended idle, event reliability, mobile data use, pagination and service entitlement.
- [x] Nominal 24-hour soak run (1,529 cycles), recipient confirmation and three-cycle process restart test on the existing Ubuntu reference server; longer field validation remains open.
- [ ] Restructure the repository for production/test separation and use English consistently throughout the maintained project, including documentation, code, configuration comments, CLI help, logs, tests and deployment files; see [repository layout and language policy](docs/REPOSITORY_LAYOUT.md).
- [ ] Native unprivileged Debian 13 LXC, systemd autostart and actual reboot test.
- [ ] Final Revierwelt delivery test with one original per message.
- [ ] After completion of the existing goals: optional per-camera image footer appended below the complete original image, never overlaid on it; see [planned image footer](docs/IMAGE_FOOTER.md).
- [ ] After first live system: validate WOLFANG WT08-WB (Ucon) and real multi-camera operation.
- [ ] Afterwards investigate Xega XG-23 (UBox), with separate account authentication, provider-scoped failure handling and a validated SD-original transfer. See [UBox research and camera compatibility test plan](docs/UBOX_RESEARCH.md); compatibility is unconfirmed.
- [ ] Discuss small upstream SDK fixes with the maintainer after application validation; clarify licensing before redistribution.

## Documentation

- [Annotated camera configuration](config/config.example.toml)
- [Credential setup](docs/CREDENTIALS.md)
- [Optional health alerts](docs/ALERTS.md)
- [Deferred native Proxmox LXC plan](docs/LXC.md)
- [Planned optional image footer](docs/IMAGE_FOOTER.md)
- [UBox protocol research and additional-camera test plan](docs/UBOX_RESEARCH.md)
- [Full historical development and protocol analysis](docs/DEVELOPMENT_HISTORY.md)
- [Development changelog](CHANGELOG.md)

References: [p4p_camera_sdk](https://github.com/ArtemKiyashko/p4p_camera_sdk) (pinned 0.1.16), [ubox-p4p](https://github.com/mahumadad/ubox-p4p) (related protocol research, not validated as a substitute). Unofficial project; not affiliated with Ucon, UBIA or Revierwelt. No vendor firmware, private captures or personal images bundled.

### SMTP setup retry

A typed SafeSMTPFailure is emitted only for failures before smtplib.send_message is invoked (connection, TLS, authentication). The verified original remains downloaded; the unsubmitted receipt is rolled back atomically with a per-camera cooldown persisted in smtp_retries (5, 10, 20, 40, then 60 minutes maximum). No retry after ambiguous submission; uncertain state still requires manual review. Once SMTP accepts the message, a subsequent QUIT failure does not undo acceptance. Explicit negative replies within send_message are still conservatively treated as uncertain in this implementation. Successful delivery clears the retry cooldown. No new config required; no SMTP-specific alarm category yet. See SERVICE.md. Seven isolated transport/SQLite tests passed locally; two queue integration tests await full server suite.

### Local image retention

Optional [retention] enabled=false, days=30 (1–3650). Age is measured from confirmed SMTP acceptance, not capture time. Preview with media_retention.py --config CONFIG --queue-db DB --output-dir MEDIA (no --apply). Actual removal requires enabled=true plus --apply, or --cleanup on the service (first cycle and hourly thereafter). Only state=sent with accepted receipt and verified hash/size in the managed output directory qualifies; unknown, unsent, uncertain, changed, shared or symlinked files are retained. Event, download and delivery receipts are retained permanently; media_cleanup logs successful file removals. Camera SD cards are not touched. A crash between unlink and audit commit can leave a missing file without a cleanup record, reported as skipped; never reset sent state. Preview of old sent messages may no longer work after removal. 175/175 reference-server tests passed, including synthetic deletion tests; read-only preview found zero eligible originals. Automatic hourly cleanup remains unverified on the server.

Repository packaging and production/test separation are planned for the LXC transition; see [repository layout](docs/REPOSITORY_LAYOUT.md).

The reference-server soak and process restart runs are complete with the existing test database, private SMTP and cleanup disabled. See [final results](docs/SERVICE.md#l1-and-l2-final-results-2026-11-27). All six new L1 messages were confirmed received. L1/L2 used USB power. L3 continues on the separate reference checkout without the supplied solar panel; battery endurance and SIM data consumption are not yet established. Sanitized diagnostics and the restructuring branch have passed automated regression; versioned packaging, live regression and LXC validation remain pending. Resolve SDK licensing before public production distribution.

## Repository restructuring (development branch)

Phases 1 and 2 separate synthetic tests from runtime modules and extract shared mail and cloud REST functions (`mail_message.py`, `cloud_api.py`). Phase 3a extracts the shared relay adapter into `sdk_relay.py`, so the service no longer imports the diagnostic probe. The existing SDK and relay behavior are retained. All three new adapter regression tests passed on the reference server (0.041 s); the full 197-test suite passed on the reference server (0.273 s) at 3c8693b with SDK 0.1.16, covering phases 1, 2 and 3a. Live regression remains pending. Phase 3b isolates credential and SD-card SDK imports in `sdk_credentials.py` and `sdk_sdcard.py`; `sdk_relay.py` and `h4_crypto.py` remain the relay and crypto boundaries. All 200 tests passed on the reference server at c93cbf2 (0.297 s). Phase 3c extracts the shared legacy SMTP settings reader into `smtp_settings.py`, removes the final direct import of a pure diagnostic probe from runtime-capable root modules, and adds four tests (204 expected). The full 204-test suite passed at 7540fd4 (0.324 s), and all nine legacy CLI help checks passed. Phase 4a moves the three pure diagnostic implementations to tools/ and keeps root compatibility launchers; see [manual tools](tools/README.md). All 205 tests passed at 5aadfbf (0.325 s), as did all nine legacy CLI help checks. The initial new-tool help comparison stopped at the first tool because argparse displays the module invocation name and wraps usage differently. A new offline test compares normalized usage and the unchanged help body for all three tools; the corrected test passed at 9f9f8cf in 0.584 s, covering all three tools. Phase 4a is complete with 205 previous passing tests and one additional passing test; the combined 206-test suite has not yet been run in a single invocation. Phase 4b moves the runtime into `src/ucon_trailcam_smtp/` and introduces development-only packaging metadata (`0.0.0.dev0`). Six runtime CLI launchers at the root preserve existing commands; tools and tests import the namespaced package. From a source checkout, the implicit `.env` remains at the repository root. An installed package does not search for an implicit `.env`; use an explicit protected `UCON_SECRETS_FILE` or environment values. The full 211-test suite passed at 9bc9a70 in 2.038 s, along with all nine legacy CLI help checks. Phase 5a moves the two public example templates into config/ and translates their comments without changing active values; see [configuration templates](config/README.md). The three new template tests are included in the successful 214/214 reference-server run at cda3649 (2.033 s). Phase 5b translates the remaining German guides, normalizes headings and clarifies current versus historical status. Phase 5c reviews all 89 Python files for German-language candidates, including runtime, launchers, tests and tools. The detected German text belongs to intentional localized mail, existing aliases or synthetic metadata fixtures; no runtime translation was required. See the [language review](docs/REPOSITORY_LAYOUT.md#phase-5c-source-language-review). Final phase-5 reference-server regression: 214/214 passed at 46799db in 2.041 s. Historical deployment development (superseded by the simplified design described above): Phase 6a completed the reference dependency inventory (Python 3.14.4, Linux x86_64, pip check clean). Phase 6b pins the observed runtime and build-tool versions and adds an isolated local wheel verification procedure; local wheel build, content validation, installed imports/console smoke checks and all 214 source tests passed at 063686e (2.049 s). Phase 6c adds a draft guarded systemd unit, private state and permission contract, and offline syntax checks; 217/217 tests passed at 9d933b5 in 3.767 s, with no ResourceWarnings and successful offline unit syntax verification. Phase 6d.1 introduces tested-in-fixtures release-pointer primitives for atomic code selection and code-only rollback; 225/225 tests passed at c06028a in 2.059 s. Phase 6d.2 adds an unprivileged development staging command, offline installation from a trusted local wheelhouse, a project digest check and eight synthetic staging tests. The package verification script also exercised real versioned installation without activation; 233/233 tests passed at df06366 in 2.046 s, with the final package/staging success message. Phase 6d.3 introduces offline development backup and inert recovery rehearsal with SQLite snapshots, receipt/media checks and a private digest manifest. Initial reference-server run at 0f5386a discovered 245 tests, with five errors in pre-existing staging fixtures and no reported errors in the new backup tests. The corrected staging fixtures passed 20/20 tests under each of umask 002, 022 and 077; 245/245 full tests passed at 1b478fa (3.910 s), no ResourceWarnings. Phase 6e adds a local development-only ZIP with a fixed payload allowlist, commit/digest manifest, verification and isolated staging from the extracted archive. Owner reported 253/253 tests in 2.078 s and the final package, development bundle and versioned staging success message after the 248e49d test instruction (commit not reprinted). Phase 7 begins the [production-readiness review](docs/PRODUCTION_READINESS.md), including an offline structural comparison with the original reference commit. Phase 7a: 257/257 tests passed at 6e468a4 (2.091 s); 147 unchanged normalized definitions, all four reported findings and nine import-inventory differences reviewed. Phase 7b.1 introduces a read-only, synthetic-testable production layout metadata contract for separated administrator/service ownership and disabled activation; nine tests passed in 0.009 s and full 266/266 in 2.094 s at fdc23fe. Phase 7b.2 adds non-root candidate building with copied interpreter, fresh-inode handoff at the original absolute path and a same-owner integration rehearsal. Eleven targeted tests passed in 0.009 s, full 277/277 in 2.103 s and the package/bundle/staging/handoff rehearsal completed at 2f262a8. Phase 7b.3a adds a development-only stop/backup/approval/switch transaction with real synthetic SQLite state and continuous queue/deployment locking; thirteen targeted tests passed in 0.078 s, full 290/290 in 4.431 s at 5282e63 with no ResourceWarnings. Phase 7b.3b.1 adds a fixed-unit administrator-only service control library with digest/loaded-unit checks, activation marker removal, synchronous stop and inactive-state verification; twelve mocked tests passed in 0.007 s, full 302/302 in 2.186 s at 206418f. Phase 7b.3b.2 adds mixed-owner backup into administrator-controlled private storage and a fixed-path update composition; eleven targeted tests passed in 0.054 s, full 313/313 in 4.648 s at cff4b87, no ResourceWarnings. Phase 7b.4a adds a conservative version-1 SQLite schema contract and offline config/credential parser check; fifteen targeted tests passed in 0.055 s, full 328/328 in 2.271 s at 4cfbabe. Phase 7b.4b.1 adds independently approved whole-venv tree digests, candidate readiness and a concrete schema/config/backup gate bound to both release IDs with final pre-switch revalidation. Twelve additional tests (340 expected), reference verification pending. Real systemd and distinct-identity validation remain open. Production recovery and activation remain deferred. Separately, the ongoing L3 reference run at 163f46b reached 977 cycles and 15 new SMTP acceptance entries with no counted failures in the subsequently supplied 2026-11-28 log; all 65 distinct telemetry snapshots reported battery=100; see [L3 evidence](docs/SERVICE.md#l3-interim-results-2026-11-28). See [deployment preparation](deploy/README.md). Local development artifact validation passed; target-platform installation, production artifact authorization and service lifecycle remain pending. From the repository root run `python -m unittest discover -s tests -t . -v`. Existing service and probe CLI commands remain valid in this phase. See [repository layout](docs/REPOSITORY_LAYOUT.md). Do not update a running reference test checkout or deploy this branch as production.

### Deployment simplification (current)

The owner approved the ten decisions recorded in [deploy/README.md](deploy/README.md). The fixed-path root handoff, whole-venv integrity approval, release pointer, privileged update and systemd prototype are removed from the active tree in S1; the final prototype c895064 remains in history and its 340-test suite was not run. Runtime, dependency pins, project wheel/ZIP checks, configuration/schema and full offline backup helpers are retained. Reduced suite: 253/253 passed in 2.141 s at 56979da, with owner-confirmed package/development bundle success. New installer, logging, systemd templates, update and uninstall follow in separate checkpoints. No production deployment, merge, L3 or new camera changes.

Retention requirements (approved, not implemented): configurable 90-day detailed metadata, delivery receipt and automatic SMTP image-age limits, manual older-image delivery, 24-hour post-acceptance image cleanup, 30-day file logs and three update backups. Permanent image archival deferred. Discuss remaining behavioral choices before runtime implementation. See [deployment contract](deploy/README.md#approved-retention-requirements-not-implemented-yet).

Further approved requirements: the automatic 90-day age limit applies to cloud event queries, downloads and SMTP; stop automatic retries for expired events, allow explicit manual camera/date-range delivery, retain configurable 90-day camera telemetry history, and measure receipt retention and 24-hour local image cleanup from confirmed SMTP acceptance. Expired unsent/uncertain deletion, manual resend safeguards and telemetry sampling are not yet decided or implemented.

Retention R1 (development): [retention].automatic_days defaults to 90 (1–3650 integer days), inclusive capture-time bound for automatic cloud intake, download and SMTP. Fresh queues still start at current time, expired backlog is skipped in bounded catch-up, and existing explicit diagnostic commands retain their behavior. Six new tests; owner confirmed 259/259 in 2.136 s at 41b3361. Owner also approved expired definitely unsent image deletion, preserving uncertain originals/status until manual resolution, --resend for known successful deliveries, metadata age from capture time, and telemetry history for each fresh observation. These later cleanup/history/manual features are not implemented in R1; legacy media cleanup settings remain unchanged.

R1 validation: 259/259 passed in 2.136 s at 41b3361. Owner also requires SMTP message pacing for backlogs; design approval pending, runtime unchanged.

SMTP pacing requirements approved: global 30-second minimum interval, no daily cap, oldest eligible images first, explicit manual interval override. Configurable downloads per camera connection also required; actual camera limit unknown. Current downloads are sequential within one relay (service --batch-limit default 3, allowed 1–10). Design review pending; no runtime change.

Download configuration D1: [download].batch_limit defaults to 3, [cameras.download].batch_limit overrides per camera, explicit service --batch-limit overrides both; range 1–100 (experimental), sequential transfer, unchanged bounded one-hour SD window. SMTP image batch limits remain separate. Three additional tests (262 expected), reference validation pending. Larger camera batches not live-validated. SMTP pacing with persistent shared attempt interval and alert priority follows separately.

D1 validation: 18/18 targeted in 0.035 s and 262/262 full in 2.154 s at d855099. D2 adds [smtp_pacing].interval_seconds (default 30, 1–3600), shared persisted per-queue SMTP attempt gate, alarm priority, oldest eligible image message per service cycle, no daily cap. Failed attempts count; deferral is not an error. The default 60-second service cycle normally allows at most 60 individual image messages/hour. Explicit queue/camera diagnostic commands share the gate and support --smtp-interval; historical full-range manual delivery remains pending. Standalone stateless test probes are outside the gate. D2 owner confirmed 55/55 targeted tests (0.150 s) and 269/269 full (2.261 s) at 8db4b0d. Live validation pending.

R2a: owner approved startup/hourly cleanup, longer minimal deduplication evidence when needed, clearly identifiable incomplete downloads after 7 days and manual-only VACUUM. Accepted original cleanup now defaults to 24 hours from SMTP acceptance ([retention].sent_image_hours), enabled in --send service or explicit maintenance; legacy explicit enabled=false/days respected. Verified deletion intent is committed before unlink, recovered after interruption, and incomplete deletion prevents a valid backup. Five new tests (274 expected), reference pending. Expired unsent deletion, metadata/receipt pruning and incomplete attempt cleanup follow separately. No live changes.

R2a verification: 41/41 targeted in 0.102 s and 274/274 full in 2.193 s at fe9a6d2. R2b.1 marks definitely unsent events older than automatic_days expired, verifies and removes downloaded originals via persistent deletion intent, preserves uncertain events and prevents automatic retries for expired events even after a config increase. Retains metadata/cleanup receipts until R2b.2, retires obsolete download retries without false recovery, accepts completed expired cleanup in backup checks. Four synthetic tests (278 expected); verification pending. No DDL change; new expired state is not recognized by old backup checkers. Manual historical recovery is R4.

R2b.1 verified 47/47 targeted in 0.089 s, 278/278 full in 2.205 s at 124d2fb. R2b.2 adds independent [retention].metadata_days and delivery_receipt_days (90 each), compacts terminal reconciled metadata, retires expired detailed receipts atomically, and retains a sent_history known-delivery marker until metadata and automatic eligibility expire. Unresolved states and failed/incomplete file cleanup preserve evidence. No DDL change or automatic VACUUM. Seven tests (285 expected), reference pending. R4 historical delivery must respect sent_history and warn of duplicates after final pruning; increasing automatic age cannot restore deleted history.

R2b.2 verified 47/47 targeted in 0.099 s and 285/285 full in 2.221 s at b6936e8. R2c registers new local download attempts before transfer, clears registration atomically with successful receipt, and removes eligible abandoned registered attempts after [retention].incomplete_days (default 7, integer 1–3650) from creation and last activity. Protect committed/uncertain originals, unknown files, links and recent activity. Existing unregistered attempts are untouched. Startup/hourly and manual preview/apply; optional additive schema table; six tests (291 expected), reference pending.

R2c verified 44/44 targeted in 0.109 s and 291/291 full in 2.235 s at 365414a. R3 adds 90-day configurable fresh cloud telemetry history ([retention].telemetry_days), one observation per configured camera per fresh device response, missing values NULL, no additional cloud requests or backfill. Current alarm snapshot unchanged. Startup/hourly history pruning independent of image cleanup; optional history table; six new tests (297 expected), reference pending.

R3 validation: 52/52 targeted in 0.110 s and 297/297 full in 2.264 s at c1f4199. R4 historical delivery design review pending; no runtime changes.

R4 owner approved common history command, default cloud/local preview, verified local reuse, stopped service/shared lock, explicit unknown-history acknowledgement, no fixed date-range limit, and no persisted job resume. R4a implements only preview: existing service CLI plus history --config --queue-db --camera --from --to [--tz], inclusive local dates, hourly windows, read-only queue merge, state counts, no download or SMTP. Seven tests (304 expected), reference pending. R4b/R4c actions pending.

R4a verified 31/31 targeted (1.208 s), 304/304 full (2.288 s), 58af4b0. R4b adds history --download --output-dir with verified local reuse or bounded sequential H4 downloads, private new export directory and manifest, no automatic queue or SMTP mutation. Exports are operator-owned and not automatically pruned; partial exports may remain after interruption. Six tests (310 expected), reference pending. R4c SMTP pending.

R4b verified 25/25 targeted (0.047 s), 310/310 full (2.283 s), 0dbc83b. R4c.1 adds independent historical delivery evidence and automatic-selection/uncertainty guards; historical preview includes that evidence. Seven synthetic tests (317 expected), reference pending. No historical SMTP CLI yet; receipt lifecycle and backup handling follow R4c.2.

R4c.1 verified 87/87 targeted (0.199 s), 317/317 full (2.322 s), 4345aea. R4c.2a adds explicit historical SMTP CLI (--download --output-dir --send, independent --resend/--allow-unknown-history, optional --smtp-interval), verified export, chronological single/grouped send, shared persistent pacing and conservative failure receipts. Seven tests (324 expected), reference pending. Historical receipt retention/reconciliation and explicit resolution remain pending; no production use yet.

R4c.2a owner test at 43fb559: 70/70 targeted in 0.168 s; full regression 323/324 passed in 2.344 s, one failure in literal runtime DDL uniqueness (duplicate smtp_retries definition). Corrected by sharing one cooldown helper between automatic rollback and historical setup failure; exact existing DDL and strict schema test unchanged. Added cross-path cooldown regression (325 total expected). Reference retest pending; R4c.2b not started, no live changes.

R4c.2a corrected validation: owner confirmed 31/31 targeted in 0.118 s and 325/325 full in 2.351 s at 94cba38. R4c.2b.1 reconciles known manual success to sent_manual (managed original) or sent_history (no original), applies existing verified deletion intent after the latest historical acceptance for previously unsent originals, and retires historical receipts according to configured periods while preserving required deduplication markers. Previous automatic acceptance remains separate; explicit exports never removed. Unresolved outcomes and incomplete/failed managed cleanup retain evidence. Backup checks recognize sent_manual; older validators do not. No new DDL; ten synthetic tests (335 expected), reference pending, including independent automatic/manual receipt ages and verified backup/refusal for unresolved external exports. Explicit historical status resolution follows separately; do not deploy yet.

R4c.2b.1 reference test reported 68/72 targeted passed, four managed-original cleanup failures. The pasted leading SHA was the earlier 94cba38 checkpoint, but failing tests were introduced in 7bc5fed. Likely fixture cause: pathlib mkdir(mode=0700, parents=True) applies the mode only to the leaf; intermediate directory inherits umask. Reproduced the permissions behavior with umask 0002 (0775 intermediate, 0700 leaf). Corrected the synthetic fixture to create both directories separately with 0700, mirroring queue_download. Runtime safety checks unchanged. Two additional tests verify umask independence and rejection of group-writable directories (337 expected full). Reference retest pending; no live changes.

R4c.2b.1 corrected validation (owner-provided step 37a): at 27bfacb, umask 0002, 74/74 targeted tests passed in 0.195 s and 337/337 full regression passed in 2.361 s. No live operations.

R4c.2b.2 step 38a adds offline read-only historical message snapshots and transactional operator resolution of an entire camera/message group. Explicit accepted or proven not-submitted only; compare the inspected group again inside BEGIN IMMEDIATE, reject stale or mixed evidence, record acceptance at confirmation time conservatively, or remove only the selected unresolved reservation. Previous successful receipts, primary event state, retry/cooldown and files remain untouched. No new schema or CLI yet; caller must stop the service and hold the shared queue lock. Not-submitted removes the reservation rather than creating a new audit table; later normal eligibility rules apply, no immediate send. Nine synthetic tests (346 expected full), reference verification pending. Step 38b adds CLI confirmation; step 38c validates integration and backup. Main/L3 unchanged.

R4c.2b.2 step 38a reference validation (owner-provided output): at 75012ed, 9/9 resolution tests in 0.004 s, 83/83 retention and backup tests in 0.197 s, and 346/346 full regression in 2.380 s.

Step 38b exposes the offline resolve subcommand through the existing service entrypoint. Requires config, existing queue and one configured alias (disabled cameras allowed); shared nonblocking queue lock for both inspection and resolution; default SQLite mode=ro, explicit action mode=rw with no initialization. Shows private Message-ID, saved SMTP destination, image count and UTC Unix timestamps, not raw route JSON, credentials or paths. Explicit --message-id and --decision accepted/not-submitted together, plus interactive terminal and exact decision/Message-ID confirmation. No --yes. Automatic uncertainty is separately counted and untouched; no cloud, SMTP, file deletion or retry reset. Eleven synthetic CLI tests (357 total expected), reference execution pending. No live resolution; step 38c integration and backup remain pending. Main/L3 unchanged.

Offline usage (stop service and other writers first; use the intended queue only):

```sh
ucon-trailcam-smtp resolve --config config.local.toml --queue-db data/events.sqlite3 --camera testkamera
ucon-trailcam-smtp resolve --config config.local.toml --queue-db data/events.sqlite3 --camera testkamera --message-id '<example@example.invalid>' --decision accepted
```

The second command is an illustrative placeholder, not a live test. Copy the actual Message-ID from inspection, verify the original saved destination and evidence, then type the exact prompted confirmation. Choose `not-submitted` only when positive evidence proves non-acceptance; absence from an inbox is insufficient. Leave uncertainty unresolved if evidence is inconclusive. Never share unredacted inspection output. The command does not resolve automatic SMTP uncertainty. A lock file may be created even during read-only inspection.

R4c.2b.2 step 38b reference validation (owner-provided output): at d9d14ec, 11/11 CLI tests in 0.028 s, 94/94 historical resolution/retention/backup tests in 0.219 s, 357/357 full regression in 2.403 s.

Step 38c adds six offline integration tests using real startup tables, reviewed optional DDL, managed original fixtures with private permissions, and actual disposable verified backups. Cover confirmed group exclusion from automatic download/SMTP before and after reconciliation/receipt expiry, confirmed-not-submitted eligibility with retained SMTP cooldown, cloud-only replay, refusal of unresolved external history and successful backup after resolution both before and after cleanup, inert rehearsal, and independent original automatic acceptance. Runtime and backup implementations unchanged; expected 363 full tests, reference execution pending. Historical exports remain operator-owned outside automatic cleanup/backup. The automatic age window and known-success marker policy bound duplicate protection; older pruned history may require explicit unknown-history acknowledgement. Automatic SMTP uncertainty still requires separate handling; no live history test or production activation. S2 follows successful regression; SDK licensing, S3–S5 and live validation remain open. Main/L3 unchanged.

R4c.2b.2 step 38c reference validation (owner-provided): a5f67f7, 6/6 integration (0.036 s), 100/100 targeted (0.256 s), 363/363 full (2.457 s), and 363/363 during package verification (2.478 s). Final package/bundle success marker was not supplied; do not infer all package checks from the test counts alone.

L3.2/L3.3: keep the existing SDK stdout/stderr suppression, but buffer the allowlisted retry reason only after record_failure commits, then emit one sanitized line per committed failure after leaving the relay context, including exceptional exits. No network, retry interval, matching tolerance, receipt, schema, configuration, or alarm-policy change. Six offline service tests use the actual relay compatibility context with a mocked session and synthetic SQLite retry rows (missing, ambiguous, listing timeout, transfer timeout, unexpected exception, duplicate rejection, and no-retry success). Expected full suite: 369 tests; reference execution pending. Keep the original L3 process unchanged. S2 begins after this regression.

L3.4 reference verification at 886861e (owner-provided): 6/6 retry logging tests in 0.024 s, 36/36 related in 0.054 s, 369/369 full regression in 2.464 s. L3 stays at 163f46b until at least 2026-12-04.

S2.1 implements a fresh-directory-only development installer from the matching trusted source checkout. Verify the externally trusted ZIP SHA-256, full source commit, exact bundle paths and per-file digests before creating a target. Use a private directory, venv/pip with reference pins, installed-version and import checks, pip check, private templates, completion marker last. Existing paths (even empty directories) refused; failed partial new directory retained for inspection, no automatic deletion or service activation. Eight offline tests with mocked subprocesses (377 expected full); actual disposable install and packaging validation follow in S2.2. SDK licensing, native Debian 13 dependencies, S3–S5 and live validation remain open. No dependency wheel redistribution or production deployment.

S2.1 reference verification at efc7aa3 (owner-provided): 8/8 installer tests in 0.011 s, 16/16 installer/bundle tests in 0.031 s, 377/377 full regression in 2.463 s. S2.2 adds deploy/check-install.sh: export committed source, build and verify the wheel and local bundle, perform a real non-root installation in a private disposable path containing spaces, verify layout/modes/ownership/metadata/templates/imports and pip check/CLI, refuse reinstall without changing config or marker, reject bad digest before target creation, confirm empty state directories. Local digest from the trusted build tests consistency, not third-party provenance. Separate build and installed venvs; dependency downloads only, no camera/cloud/SMTP or service activation. On success remove only the disposable workspace; on failure preserve it for inspection. No runtime or installer changes, 377 unit tests expected unchanged. Actual S2.2 reference execution pending; SDK license and target Debian 13 validation still open.

S2.2 reference installation verified at 8787eb4 (owner-provided final success marker): 44 runtime files in wheel, 12 bundle payloads, 43 installed module imports, exact pinned runtime dependencies including SDK 0.1.16 and cached native KCP 0.1.6 cp314 Linux x86_64, pip check, private layout and empty credentials, path containing spaces, protected reinstall, rejected bad digest, empty state. S2 complete on reference environment; cache-free and Debian 13/native build validation pending.

S3.1: optional --log-file /absolute/private/logs/service.log mirrors existing sanitized service stdout with UTC timestamps and INFO level; --log-level DEBUG adds only a safe startup marker, not SDK/library diagnostics. Without the flag console behavior is unchanged; systemd journal mode is separate. 5 MiB per file, five numbered rotated files, remove recognized files whose mtime is at least 30 days old at startup and hourly on writes; file-age retention, not per-record retention. Private existing owner directory 0700, log/lock files 0600, reject symlinks/hardlinks/nonregular files, separate nonblocking log writer lock. No arbitrary stderr replay. Nine offline tests (386 expected full), reference execution pending. No automatic service start or live changes; S3.2 systemd templates follow.

S3.1 reference verification at 55b181b (owner-provided): 9/9 local logging tests in 0.005 s, 32/32 related in 1.244 s, 386/386 full regression in 2.472 s.

S3.2 adds deploy/systemd_unit.py, a stdout-only unit generator from the matching trusted source checkout, requiring a completed private installation owned by the selected non-root account. User and system modes use the same absolute config, queue and media paths, explicit UCON_SECRETS_FILE, unbuffered isolated venv Python, journal only, umask 0077, no-new-privileges, bounded restart-on-failure, SIGINT stop with 90-second timeout. Default unit is discovery-only when explicitly started; download/image SMTP/alert SMTP flags opt in separately. No daemon calls, unit copying, account creation, enabling or starting. Supports ordinary absolute canonical paths with spaces, refuses unit syntax/expansion characters and symlink paths. Eight offline tests (394 expected on non-root reference); actual systemd verification and lifecycle tests pending. File-log limit configurability remains pending. No L3 changes.

S3.2 reference verification at 61aca02 (owner-provided): 8/8 systemd tests in 0.007 s, 33/33 related in 0.039 s, 394/394 full regression in 2.488 s.

S3.3 adds optional [logging] max_mib=5 (1–100), backups=5 (0–20), retention_days=30 (1–3650), integer only; absent section or keys keep defaults. Validate on service startup (including console/journal mode) and offline config check, before service operations; local file logging still explicitly opt-in. Changes apply at restart; under the existing writer lock validate all canonical service.log and service.log.1–20 paths before pruning expired or excess archives. Other names untouched, unsafe files fail closed. Zero archives removes the current file on rotation. Already oversized older archives are not truncated; new writes respect the new size limit, older archives age out or rotate out. Journal retention unchanged. Six additional logging tests and one offline config test (401 expected full); reference execution pending. No live changes.

S3.3 reference verification at a50daef (owner-provided): 5/5 template tests in 0.003 s, 51/51 related in 0.051 s, 402/402 full in 2.492 s. Both fixture and shared parser issues resolved in reference regression. S3.4 extends the disposable installation check to parse the installed public config via the installed package, verify log defaults, exercise installed local logging with synthetic records outside the installation, check CLI options and render both journal-only systemd units from the actual completed installation. No daemon contact or service activation; verify that installed state remains empty. Repeat full package check and disposable installation on reference. No runtime changes, 402 tests expected unchanged. systemd-analyze verify and real manager lifecycle remain later acceptance gates.

S3.4 owner-provided install acceptance at c269559: 44 installed module imports, pip check, private layout/empty credentials, protected reinstall, rejected digest, installed public config and synthetic logging, both actual-path journal units, no state or daemon contact, final S3.4 success marker. Separate check-package.sh final success marker not supplied; do not claim repeated full package validation. S4.1a adapts the existing full-media backup and lock to a completed installation's separate config/data/media directories, validates reviewed SQLite schema before publishing the existing format-1 manifest, and preserves the legacy API and inert rehearsal. Stop all writers before use. Backups use explicit fresh destination, direct child of backups or separate private external directory; no automatic deletion, source DB initialization, venv/log/installation marker copy, activation or restore. Historical exports outside managed media remain excluded; unresolved historical SMTP still refuses verified backup. Eight additional synthetic tests (410 expected), reference retest pending. Optional media omission and automatic update backup rotation follow separately.

S4.1a owner-provided reference verification at 7011f1c: 8/8 installation backup tests in 0.044 s, 40/40 related in 0.196 s, 410/410 full regression in 2.516 s. S4.1b adds explicit --without-media for installed backups. Full backup format 1 remains default; partial format 2 with media_included=false contains config, secrets and standalone database only. Verify referenced source originals and receipt consistency under the existing queue lock at creation; subsequent partial verification explicitly opts in with --allow-without-media, checks saved inventory and database consistency without consulting live media, and does not establish recoverability. Full verification, default schema check and inert recovery rehearsal refuse partial backups; schema check may explicitly opt in. Historical uncertain SMTP still blocks backup. Eight new tests (418 expected); reference execution pending. No backup rotation, update, restore or active L3 changes.

S4.1b reference verification at b23d865 (owner-provided): 16/16 installation backup tests in 0.084 s, 48/48 related in 0.238 s, 418/418 full regression in 2.564 s. S4.2a retains the exact verified source ZIP at artifacts/current.zip for new installs before publishing install-info; 0700 directory and 0600 artifact. Separate deploy.program_backup save/verify snapshots contain only original install-info and project bundle, validate commit, outer digest, bundle contents and wheel digest, reject existing targets. Older installations may explicitly supply the exact original ZIP matching recorded digest; missing artifact blocks snapshot. No venv relocation, dependency wheelhouse, state restore, automatic activation or backup rotation. Stop writers and concurrent maintenance before use. Seven additional offline tests (425 expected); disposable install check extended. Reference execution pending; code rollback remains dependent on availability of pinned dependencies and supported interpreter.

S4.2a owner-provided regression at 842a90d: 7/7 program backup tests in 0.014 s, 65/65 related in 0.245 s, 425/425 full in 2.586 s. S4.2b.1 implements prepare-only update.sh / deploy.update_prepare: verify current retained artifact and independently trusted new bundle, require different commit, fresh private update-NAME group under backups, hold queue lock across verified state and program backups, fresh isolated candidate installation and candidate config/schema check on backup copies using verified candidate helpers. Full media default, explicit --without-media supported. Publish prepared.json last; failure may leave a group without completion marker. Current program/config/DB/media not replaced; no activation, rollback, rotation or automatic cleanup. Allow nested state/program backup destinations in a direct private update group. Eight new offline tests (433 expected) using mocked pip/check subprocesses; real candidate preparation and apply are pending. Do not start candidate. All writers and other maintenance must be stopped; lock only excludes cooperating queue writers. No migration; apply must recheck live current state before activation.

S4.2b.1 owner-provided regression at f0bf1f9: 8/8 preparation (0.060 s), 73/73 related (0.306 s), 433/433 full (2.636 s). S4.2b.2 explicit update.sh --apply uses prepared group, verifies both program artifacts and old backups, refuses stale/used groups and an interpreter inside target, creates fresh state backup under queue lock, checks current config/schema using candidate then final venv, builds at final .venv path via shared installer helper, retains previous venv/marker/bundle in group, publishes applied.json. On caught failure after switch begins restore previous program paths only, retain failed venv, never restore DB/config/media. Interrupted process/power loss not transactionally recoverable; inspect applying.json and program paths before any start. No automatic restart, rotation, explicit post-success rollback or live activation. Ten new tests (443 expected), real pip/apply validation pending.

S4.2b.2 reference verification at e1e5780 (owner-provided): 10/10 apply tests in 0.167 s, 83/83 related in 0.470 s, 443/443 full in 2.803 s. S4.2c.1 adds explicit update.sh --rollback using the immediately preceding successful update group: check applied/prepared markers, current commit/digest and exact installed_utc, verify prior program artifact, prepare and apply in a fresh update-NAME group with current state backups and candidate compatibility checks. Rebuild older code at final path, never restore saved state or run relocated venv. Full media default, optional --without-media. Refuse stale, failed, incomplete or tampered source; all writers and other maintenance stopped. Nine additional offline tests (452 expected); reference execution pending. No automatic restart, deletion, rotation or crash recovery. Pinned dependency availability and real pip rollback validation pending.

S4.2c.1 reference verification at f5c6db3 (owner-provided): 9/9 rollback (0.266 s), 92/92 related (0.732 s), 452/452 full (3.063 s). S4.2c.2 adds conservative automatic post-success backup rotation under existing queue lock: retain current group plus two newest other verified sealed groups by UTC completion timestamp; explicit current protection even if host clock changes. Seal successful groups with tree digest covering contents, paths, modes and symlink text; check state/program backups, candidate layout and marker agreement before sealing. Only exact unchanged sealed groups eligible; legacy/unsealed, prepared, failed, modified, manual or unknown groups retained outside limit. Reject foreign owner, hardlinks, special files and mounts (Linux mountinfo); symlink-safe recursive deletion after quarantine rename, no automatic retry of quarantine. Rotation errors warn without reverting applied program. Nine additional offline tests (461 expected); reference execution pending. Full tree hashing costs I/O; no fixed absolute storage bound because protected groups remain. No live L3 or systemd changes.

S4.2c.2 reference verification at 8d5cae3 (owner-provided): 9/9 rotation tests in 0.550 s, 101/101 related in 1.407 s, 461/461 full in 3.744 s. S4.3 adds uninstall.sh / deploy.uninstall: explicit directory, preview default, --execute removes only dedicated private .venv under existing queue lock (empty never-started data allowed), archive original install marker and retain exact verified bundle, config, secrets, DB/lock, media, logs, backups and other root files. Validate owner/layout/digests, refuse root/internal interpreter, mounts, hardlinks, unsafe permissions, stale markers; symlinks unlinked without following. Archive active marker and quarantine venv before safe deletion, record completion only after removal; interrupted removal requires manual inspection, no auto retry. No data purge, unit deletion, account removal, reinstall-in-place or service manager calls. Operator stops/disables units and all writers/maintenance first; lock is cooperative only. Twelve new offline tests (473 expected); reference execution pending. Real disposable update/rollback/rotation/uninstall and target gates remain S5.

S4.3 reference attempt at 063076d (owner-provided): 1/12 passed, 6 failures and 5 errors in 0.023 s, common early queue file permission rejection. Synthetic queue created by ProgramBackupTests lacked explicit 0600; correct uninstall fixture and preserve runtime permission guard, add regression for group-writable DB. Owner additionally requested full cleanup. Add --purge (preview), --purge --execute --confirm-directory EXACT_CANONICAL_ABSOLUTE_PATH removes entire dedicated installation including all local backups, credentials, DB, logs and artifacts, after validation and cooperative queue lock. Supports complete installation and completed keep-data uninstall, refuses incomplete markers, home/ancestor, checkout/cwd/interpreter inside target, unsafe tree, mounts, hardlinks, foreign owner. Move root into fresh sibling quarantine before symlink-safe deletion, no automatic retry. No external unit, account, journal, external backup or export deletion; operator stops/disables/removes exact units separately. Existing default keeps all state. 11 new tests (484 total expected), reference retest pending. No L3 changes.

S4.3a owner-provided reference verification at 013ab5d under umask 0002: 23/23 uninstall tests in 0.063 s, 124/124 related in 1.472 s, 484/484 full regression in 3.801 s. S4 implementation and automated regression complete; no production authorization. S5.1 hardens disposable package check (non-root, explicit isolated pip/no-cache, scrub target/prefix/venv environment, preserve temporary workspace only on failure) and extends actual installation check with isolated maintenance wrapper help smoke tests outside source/installation, unchanged config/marker/artifact and expected empty state except verified program backup. No runtime/schema or new unit tests; 484 expected. Refresh stale current-status documentation. Run both checks on committed export; cache-free package check may need network/build dependencies, while check-install may use cached dependencies. No service start or live data. S5.2 onward real update/rollback/rotation/uninstall, systemd and Debian 13 acceptance, SDK licensing and isolated live validation pending.

S5.1 reference verification at 6f4a6b7 (owner-provided): 484/484 tests in 3.848 s; actual disposable installation with 44 imports, pip check, private layout, reinstall/digest refusal, logging, rendered units, retained program artifact and final S5.1 maintenance entry-point success. Separate package final marker not supplied. S5.2 adds deploy/check-update.sh and synthetic fixture helper: build two actual committed bundles (842a90d -> 6f4a6b7), fresh private install in temporary directory, seed real SQLite and synthetic JPEG, prepare actual candidate, record a second simulated acceptance in SQLite only, apply at original path, verify byte-identical live state/config/media, old and new program artifacts, independent snapshots with one vs two receipts, installed pip/CLI and rotation seal. No service activation or cloud/SMTP calls. Both revisions have the same application version; this checks deployment mechanics, not runtime feature differences or schema migration. No unit-test count change; real acceptance pending. Cached dependencies may be used; failure preserves disposable workspace, success removes it. L3 remains untouched.
