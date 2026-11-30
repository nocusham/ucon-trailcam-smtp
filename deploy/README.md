# Deployment architecture

**Current design, not production-ready instructions.** The owner approved
the simplified Linux deployment architecture after phase 7b.4a
(328/328 tests at 4cfbabe). The elaborate fixed-path privileged deployment
prototype through c895064 is superseded; its final 340-test suite was not
run. See Git history for that prototype. Do not alter the active L3
checkout or venv, create the production LXC or publish a release yet.

**Current release coordination (2026-11-30):** [Release roadmap A–G](../docs/RELEASE_ROADMAP.md). Phase A is a read-only independent audit; technical acceptance is complete, production approval is not granted.

## Installation contract

Linux; Debian 13 is the reference target, not a container requirement.
Python >=3.12, with Debian's Python 3.13 still to be tested; Python 3.14.4
on the Ubuntu reference server is the validated baseline.

One user-selected installation directory, default ~/ucon-trailcam-smtp
for the chosen runtime account:

```text
ucon-trailcam-smtp/
  .venv/
  config/
    config.toml
    .env
  data/
    events.sqlite3
    events.sqlite3.lock
  media/
  logs/                 # manual/file logging only
  backups/
  artifacts/current.zip  # verified original development bundle
  install-info.json
```

Use the existing account without root. A dedicated service account is
optional, provisioned separately by an administrator. If installing as
root for another account, expand the default relative to that account's
home and perform application installation/maintenance as that account.
Do not require a root-owned venv or install into /root for another user.
Root is needed only for OS packages, optional account creation and
system-wide unit installation. Do not run the camera worker as root.
The account must have access to the chosen installation path. Ordinary
permissions (private config/state/backups, .env owner and mode 0400/0600)
suffice. Never source .env or use systemd EnvironmentFile; pass the explicit
UCON_SECRETS_FILE path. No hidden application data under /opt, /etc or /var.
Only external systemd unit files and journal are exceptions.

## Operating modes

- Manual: foreground operation, file logs under logs/service.log;
  INFO by default, optional debug, timestamps, rotation at 5 MB with
  five retained rotated files. Keep existing sanitized messages; never
  log credentials.
- systemd user: unit under ~/.config/systemd/user; journal only.
  Availability and lingering depend on the host.
- systemd system: administrator-installed unit under /etc/systemd/system,
  explicitly selected non-root runtime account; journal only.

All modes share one queue and one worker. Never run them concurrently.
The same runtime and explicit absolute config/queue/media paths apply.
No service is started or enabled automatically by installation.

## Approved retention requirements (implementation in progress)

The owner confirmed these configurable defaults on 2026-11-28:

| Data / behavior | Default |
| --- | --- |
| Detailed event metadata | 90 days from capture time, except unresolved state |
| SMTP delivery receipts / duplicate detection | 90 days after confirmed SMTP acceptance |
| Maximum capture age for automatic cloud event queries, image downloads and SMTP | 90 days |
| Camera telemetry history | 90 days |
| Local file logs | 30 days (also 5 MB / five rotated files) |
| Automatic update backups retained | 3 |
| Local image cleanup after successful SMTP acceptance | 24 hours from confirmed SMTP acceptance |

No permanent image archival option in the first release; defer to a
future release. Automatic cloud event discovery, download and SMTP use
the same configurable capture-age limit; stop automatic delivery/retries
for expired events, without disabling the entire service or other cameras.
Manual older-image delivery must explicitly select a camera and date
range, subject to source availability. Exact CLI syntax, preview and
resend safeguards remain to be reviewed; expired delivery receipts mean
prior delivery cannot always be determined. No camera SD-card deletion.
Journal retention remains the administrator's responsibility.

Owner-approved additional decisions: delete definitely unsent local
originals after the automatic capture-age limit; preserve uncertain
originals and their unresolved state until explicit manual resolution.
Known successful deliveries are not resent unless the operator explicitly
requests --resend. Detailed metadata retention starts at capture time;
retain data necessary to resolve unfinished/uncertain state. Historical
telemetry records each fresh successful device observation (normally
about every 15 minutes), without additional requests or fabricated cached
samples. The latest-state table remains for alarms. Manual delivery
cannot guarantee duplicate detection after receipt expiry; exact preview,
confirmation and CLI details require review before implementation.

Implementation checkpoints:
- R1: shared configurable automatic age boundary. Implemented
  [retention].automatic_days (default 90, 1–3650 integer days) in bounded
  cloud event windows, service download selection and service SMTP selection.
  Inclusive capture cutoff; fresh queue still starts at current time.
  Stale cursor catch-up skips expired backlog, retains the one-hour window
  and commits the cursor only after successful store. No deletion or
  schema change; older downloaded/uncertain state remains for now.
  Explicit existing diagnostic date-range commands retain their old
  behavior; the new manual historical delivery/resend workflow is pending.
  Six additional tests; owner confirmed 259/259 in 2.136 s at 41b3361.
- R2: safe media cleanup after 24 hours from SMTP acceptance, expired
  definitely unsent originals, metadata and receipt pruning with
  unresolved-state protection, retry/health consistency and backup
  compatibility. Review deletion/ordering and independent configurable
  periods before implementing.
- R3: 90-day fresh-observation telemetry history and pruning.
- R4: explicit manual camera/date-range delivery and --resend safeguards.

The legacy enabled/days media-cleanup configuration is unchanged in R1
and remains disabled by default. The approved 24-hour default takes
effect only in R2. No deletion in R1, no automatic migration, no permanent
image archive. The existing uncertainty block remains in effect.
Document decisions before each major implementation; preserve L3.
Update backup rotation must not silently delete manually created backups;
review implementation before S4.

## Simplification implementation checkpoints

| Checkpoint | Scope |
| --- | --- |
| S1 | Remove superseded privileged deployment prototype and fixed units; retain application wheel, dependency pins, local development ZIP, structural audit, configuration/schema and offline backup checks. |
| S2 | Simple install.sh and manual instructions; user-selected directory, conventional venv/pip, project artifact verification, pip check, private templates, install-info. No user management or root Python. |
| S3 | Manual logging with rotation and user/system systemd templates using selected absolute paths; no automatic start. |
| S4 | Backup and update.sh, optional media, code rollback retaining latest state, uninstall.sh preserving data by default. |
| S5 | Local disposable install/update/uninstall and target acceptance, documentation and release gates. |

For updates stop all writers, verify backup, install reviewed application
artifact, run pip check and offline config/schema checks, restart only
on explicit request. Preserve config, queue, receipts and media; never
rewind a database to roll back code. Optional media omission must be
clearly recorded and must not be represented as a complete recovery
backup. Restore procedures must account for absolute media paths and
irreversible SMTP acceptance. The retained state_backup.py is still the
existing same-owner full-media offline backup/rehearsal; its interface
will be adapted in S4. No automatic migration or general-purpose
transaction/security framework.

## Development validation

```sh
python -m unittest discover -s tests -t . -v
bash deploy/check-package.sh /path/to/reference/python
```

The package check exports committed source, builds an isolated venv,
checks exact reference dependency versions and wheel contents, builds and
verifies the development ZIP, installs the extracted project wheel,
checks pip/imports/CLI outside the checkout and runs the regression suite.
No live service, root access, or actual production data. No third-party
wheels are bundled; SDK licensing and native KCP/target dependency
validation remain open. S1 passed: owner confirmed commit 56979da, 253 tests in 2.141 s and final package/development bundle success. Complete R1–R4 before final installer configuration; review the next major step with the owner before implementing.

See ../docs/PRODUCTION_READINESS.md and ../docs/LXC.md for release gates.

## SMTP throughput (D2 verified offline)

The owner requires paced image delivery during backlog processing; no bulk burst of e.g. 90 individual messages. Current per-camera image batch limits and service cycle interval are not a persistent email-rate limit. Owner approved a configurable 30-second minimum interval globally across image SMTP messages, no additional daily cap, oldest eligible ready images first, and the same manual delivery rate by default with an explicit per-invocation override. Provider limits may require lower rates. The owner confirmed persistence of the last SMTP attempt across restart in SQLite, and alert priority with the same global minimum interval. D2 implements the initial service-cycle-based scheduler and shared persisted attempt accounting; historical manual workflow remains pending.

## Camera download batch configuration (D1)

Owner approved a global default of 3, optional per-camera override, integer
range 1–100 (experimental software cap), sequential originals in one relay.
The selected service limit is CLI --batch-limit when explicitly supplied,
otherwise [cameras.download].batch_limit, otherwise [download].batch_limit,
otherwise 3. Existing SMTP limit is independent. The bounded one-hour SD
selection window, due ordering, per-original commits and timeout behavior
remain unchanged. The cap is a maximum, not a promise to retrieve that many
images per relay. No parallel transfers or protocol changes.

D1 implements parsing, service selection and CLI range. Owner confirmed
18/18 targeted tests in 0.035 s, 262/262 full in 2.154 s at d855099.
Actual batches above 3 remain unvalidated on camera hardware; later isolated
5/10/20/50/100 tests require owner approval and must not interrupt L3.
The standalone diagnostic probe's existing limits are unchanged.
SMTP pacing D2: [smtp_pacing].interval_seconds defaults to 30, integer
1–3600, one shared persisted attempt timestamp per queue SQLite database.
Reserve before SMTP or delivery-state transition; failed attempts count,
throttling defers without changing event/incident attempt state. Clock
rollback postpones attempts until elapsed wall time permits. Alarm dispatch
precedes image dispatch, using the same gate; outstanding due alarms
take priority. Image dispatch considers all enabled cameras, oldest
eligible capture first (grouped message ordered by its oldest image);
respect existing camera cooldown and uncertain-delivery blocks.
At most one image message per service cycle. No sleep for SMTP cooldown,
no parallel workers, no daily cap. With the default 60-second cycle,
actual throughput is normally at most 60 single-image messages/hour,
not the theoretical 120/hour. Independent dispatch cadence is not
implemented; long sequential downloads can delay mail.

Existing explicit camera_smtp and queue_smtp diagnostics use the gate
with --smtp-interval override (camera config default or 30 for queue
diagnostic). These bounded invocations can defer remaining messages and
exit; they are not the future full historical delivery command. Direct
standalone SMTP/alert test probes without queue state are diagnostics,
outside the service gate; do not run them concurrently with the service.
Manual R4 workflow must reuse the same queue and gate. New optional
smtp_pacing table is included in reviewed backup schema; no existing
table migration. D2 owner confirmed 55/55 targeted tests in 0.150 s and
269/269 full regression in 2.261 s at 8db4b0d. Expected HTTP and synthetic
wheel messages. No actual SMTP or camera operations in these tests.

## R2 cleanup (owner-approved design)

Owner approved cleanup at startup and hourly, retaining minimal delivery
evidence longer when automatic eligibility would otherwise permit
duplicates, deletion of clearly identified incomplete download files after
7 days, and VACUUM only on manual request. No remote SD deletion. Uncertain
originals and state remain until manual resolution.

R2a implements only accepted-original cleanup, default 24 hours from
confirmed acceptance, configurable [retention].sent_image_hours (integer
1–87600). Existing explicitly configured legacy enabled=false or days
are respected; days and sent_image_hours together are rejected. The new
template does not offer permanent image archival. The normal --send
service runs cleanup before its first cycle's network operations and
hourly thereafter; --cleanup remains an explicit local maintenance
opt-in for non-send runs. Manual media_retention preview is read-only;
--apply is required for removal. Up to 100 successful removals per pass
as before; large backlogs may take longer than an hour.

After verifying the unique managed file against its download receipt,
commit media_cleanup with removed_utc=0 (pending intent), unlink, fsync
the containing directory, then commit positive removed_utc. A pending
intent is eligible even if the interval was increased. Reconcile only
the known missing basename inside the verified existing attempt directory;
an absent file without intent or changed file/unsafe directory is not
silently accepted. Remove empty managed directories only after receipt
commit. The backup checker refuses pending deletion intents rather than
reporting a clean backup. No schema DDL change; existing positive cleanup
receipts are unchanged. This addresses process interruption, not arbitrary
filesystem damage or every power-loss scenario. Five additional tests. Owner confirmed 41/41 targeted in 0.102 s and 274/274 full in 2.193 s at fe9a6d2.

R2b.1 implements expiration of pending events without contradictory
receipts and downloaded events with a verified local original and no
SMTP/route receipt, strictly older than automatic_days. Mark expired
in the same SQLite transaction as deletion intent before unlink for
originals, then finish the existing cleanup receipt. The expired state
is neither sent nor eligible for automatic retries, including after a
later increase of automatic_days. Retain metadata and completed cleanup
receipts for R2b.2. Existing uncertain events remain unchanged. Remove
expired event download retry rows; retire a camera download incident
when its final failed pending event expires, without a false recovery
notice. Pending-only expiration works without a media directory.
Limit pending expiration to 100 per pass, in addition to the existing
100 successful original removals per pass. No DDL change, but the event
state vocabulary now includes expired; older backup checkers reject
that state. Backups accept expired originals only with completed cleanup
receipt and absent file; incomplete intent still blocks verification.
Four new synthetic tests; owner verified 47/47 targeted in 0.089 s and
278/278 full regression in 2.205 s at 124d2fb.

R2b.2 implements independent configurable metadata_days and
delivery_receipt_days (both 90 default, integer 1–3650). Metadata age is
measured from capture, delivery receipt age from confirmed acceptance.
Only terminal events are considered. Sent/expired original receipts
must have completed matching cleanup and the original must be absent
under its expected managed path; missing/failed/unfinished cleanup and
uncertain or unfinished deliveries preserve their data. Compact expired
detailed metadata to itemid, et_utc, type; retain type for event
classification. Retire expired detailed delivery/download/route/cleanup
and event retry receipts together in one SQLite transaction, preserving
a sent_history marker if metadata is still within retention or capture
is still automatically eligible. This is known previous delivery, not
a new sendable state. Delete marker/expired event only after metadata
expiry and strictly outside automatic eligibility. Existing full receipts
can outlive their configured period if safe media cleanup is not yet
complete. No new DDL or automatic VACUUM; logical row deletion does not
guarantee physical erasure of SQLite pages. Up to roughly 1000 metadata
operations per pass, startup/hourly after media cleanup. Preview is
read-only and shows currently eligible database changes, not simulated
file removal. Backup checker recognizes sent_history and rejects
contradictory related receipts. Seven new tests. Owner confirmed 47/47 targeted in 0.099 s and 285/285 full in 2.221 s at b6936e8.

R4 must explicitly handle expired historical events and sent_history
known-success markers, require --resend for known previous sends and
warn of possible duplicates when the marker was already removed.
Increasing automatic_days after final pruning cannot reconstruct
discarded history. Current automatic and legacy delivery selection
never selects expired or sent_history rows.

R2c registers each new attempt directory in an optional download_attempts
SQLite table before transfer. Successful original receipt and removal of
its attempt registration commit atomically. Abandoned registered attempts
are eligible after incomplete_days (default 7, integer 1–3650) from
creation and last file/directory modification. Startup/hourly cleanup and
manual preview/apply share the existing queue lock. Only the expected
private managed directory, empty or containing a single safe JPEG basename,
is eligible. Protect committed originals, uncertain events/receipts,
unknown contents, symlinks, hardlinks and recent activity. Remove at most
100 eligible attempts per pass; missing registered directories may be
reconciled. No recursive deletion, no network access. Preexisting
unregistered attempts and directories created before registration during
a crash are not automatically removed; filenames alone are not proof of
ownership. No migration of existing tables; schema checker accepts the
new optional table, older schema checkers do not. Six new synthetic tests
Owner confirmed 44/44 targeted in 0.109 s and 291/291 full in 2.235 s at 365414a. Historical telemetry and manual resend follow in R3/R4. No automatic VACUUM, no live
changes. Keep L3 running at its original commit.

## R3 telemetry history

Record one allowlisted observation per configured camera and fresh validated device-list response, keyed by camera UID and observation UTC second. Store actual reported battery, signal, online state, charging, low power, and latest activity; missing/invalid values are NULL, not carried forward. Identical values on later fresh responses are retained. Fresh device responses are recorded even if subsequent event listing fails; cached devices, failed discovery and duplicate same-second observations do not generate extra samples. Existing camera_telemetry current snapshot and alarm semantics remain unchanged. No backfill, no extra network requests, no private raw payloads. Optional camera_telemetry_history table and schema checker updated; earlier validators reject it. [retention].telemetry_days defaults to 90 (integer 1–3650); prune by observation age at startup and hourly independently of image deletion, including intake-only runs. Manual retention preview/apply includes history. No VACUUM. Six new tests; owner confirmed 52/52 targeted in 0.110 s and 297/297 full in 2.264 s at c1f4199. R4 historical delivery remains pending.

## R4 historical delivery (owner-approved)

Approved: common history subcommand, default cloud/local preview, verified
local original reuse, stop service and use shared queue lock, explicit
--allow-unknown-history in addition to --resend for known prior delivery,
no fixed calendar range limit, no persisted resumable manual job. A new
invocation is a new request; existing accepted and uncertain evidence
must still be honored. Existing automatic age limit and cursors unchanged.

R4a implements only read-only preview. Existing service CLI is unchanged;
history accepts --config, --queue-db, --camera, --from, --to and --tz
(default Europe/Berlin). Inclusive local calendar dates with DST-aware
UTC conversion; current day is limited to elapsed time. Requires an
existing initialized queue, enabled camera and shared lock, checks
persisted login block and validates account camera selection. Sequential
one-hour cloud windows, no fixed total span, no automatic retry on
failure. Large ranges can make many requests; progress every 24 windows.
Merge by camera UID/itemid, reject timestamp conflicts, report local
state counts and source overlap, never print raw payloads. Any cloud-only
event is conservatively unknown history, not proof of non-delivery.
State counts are not local original integrity checks or confirmed SD
availability. Cloud completeness is unverified; failure aborts without
final combined result. No changes to SQLite, cursors, telemetry, images
or SMTP state (existing lock file may be created if absent).
Owner confirmed 31/31 targeted in 1.208 s and 304/304 full in 2.288 s at 58af4b0; source checkout module invocation requires PYTHONPATH=src.

R4b implements explicit --download --output-dir export; R4c delivery/resend remains pending. Future actions must
isolate manual-only work from automatic delivery, reuse verified local
originals, respect shared persistent SMTP pacing, preserve acceptance
evidence and never bypass uncertain state. No historical job resume
command; re-invocation must still respect receipts to prevent unintended
duplicates. No runtime changes to main or live L3.

R4b: historical download is an explicit private export, not an import into the automatic queue. The operator supplies an output parent; each invocation creates a new owner-controlled history-* directory with per-event hashed subdirectories and a private manifest.jsonl of verified files, event metadata, prior state, SD time and hash/dimensions. Reuse existing originals only after complete JPEG and receipt verification; missing originals with completed cleanup or no expected receipt may be fetched through the existing H4 app flow. Changed or unexpectedly missing receipts stop the request; uncertain events/receipts and missing/ambiguous matches are skipped with nonzero final status. Sequential bounded relay windows use per-camera limit or explicit --batch-limit. Nearby known identities and previously claimed SD times protect against ambiguous assignment. No queue writes, cursor or SMTP changes. Exports are intentional operator-owned copies outside automatic retention; remove them manually when no longer needed. Interruptions may leave partial export files; no persisted resumable job. Owner confirmed 25/25 targeted in 0.047 s and 310/310 full in 2.283 s at 0dbc83b. R4c may reuse verified exported bytes within a single invocation; cross-invocation export import is not implemented.

R4c.1 foundation only: add optional historical_deliveries table, recording independent per-message/event evidence, preserving original acceptance and earlier historical acceptance. Reserve before SMTP, finish only on acceptance, rollback only if proven not submitted. Guard automatic and diagnostic download/SMTP selection and transitions against historical evidence; unresolved manual attempt blocks camera SMTP, protects local originals and incomplete attempts. Historical preview overlays known delivery/uncertainty, including cloud-only past sends. Temporarily protect associated events from metadata/expired-original pruning until R4c.2 integrates historical receipt retention and accepted-original cleanup; no production CLI writes this table yet. Owner confirmed 87/87 targeted in 0.199 s and 317/317 full in 2.322 s at 4345aea. Actual SMTP invocation, shared pacing wait, backup handling of external exports, retention and explicit resolution remain R4c.2; do not activate R4c.1 for manual sends. No primary event state rewritten.

R4c.2a implements explicit history --download --output-dir --send, with --resend and --allow-unknown-history independently required for their respective categories, optional --smtp-interval (1–3600) and existing per-camera single/grouped routing. Preflight blocks unresolved camera outcomes and SMTP cooldown, validates credentials before cloud operations. Export selected eligible images, retain all neighbors for matching, skip unapproved categories, refuse SMTP on any incomplete export; validate every exported original before first attempt and each actual message before dispatch. Oldest capture first; shared persisted gate waits in foreground, one SMTP attempt per message. Reserve historical receipts before transport, commit acceptance, rollback proven setup failure and set camera cooldown, stop on ambiguous result. No job resume, no import of old manifests. Backup verification refuses unresolved historical outcomes since external exports are not backed up; keep the export for manual resolution. Accepted historical receipts and associated primary events remain conservatively protected pending R4c.2b retention reconciliation; no automatic historical receipt expiry yet. Do not use the candidate for production manual sends until retention and explicit resolution have been verified. Seven synthetic tests (324 expected), reference pending. No live network tests.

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

## S2.1 development installation

From the matching trusted source checkout, with a separately built and verified
development bundle and its independently trusted SHA-256:

```sh
PYTHON=/path/to/python3 bash install.sh \
  --bundle /path/to/development.zip \
  --commit FULL_40_CHARACTER_COMMIT \
  --sha256 FULL_64_CHARACTER_SHA256 \
  --directory "$HOME/ucon-trailcam-smtp-install-test"
```

Use a fresh path whose parent exists; the default is
`~/ucon-trailcam-smtp`, so explicitly choose a different test path on
the reference server. Never use sudo or the existing L3 checkout.
The installer is intentionally invoked from trusted source, not executable
code from an unverified ZIP. The digest/manifest verify integrity, not
authenticity. Use trusted package sources; the reference pins are not
hash-locked, and Debian 13/Python 3.13 remains unverified. Python >=3.12
with venv/pip support is required. It may download dependencies; no camera,
SMTP or cloud operation is invoked. No database is created; installation
does not establish valid credentials. Edit config/config.toml and config/.env
privately, never source the latter, and explicitly set UCON_SECRETS_FILE
when later operating the service. Install-info records the artifact, commit,
Python version and path. On failure the new directory may remain without
install-info.json; inspect it and use a different fresh path for retry.
Do not start a partial installation. No automatic start, root/user management,
upgrade, removal, systemd, or backup migration in this step.

S2.1 reference verification at efc7aa3 (owner-provided): 8/8 installer tests in 0.011 s, 16/16 installer/bundle tests in 0.031 s, 377/377 full regression in 2.463 s. S2.2 adds deploy/check-install.sh: export committed source, build and verify the wheel and local bundle, perform a real non-root installation in a private disposable path containing spaces, verify layout/modes/ownership/metadata/templates/imports and pip check/CLI, refuse reinstall without changing config or marker, reject bad digest before target creation, confirm empty state directories. Local digest from the trusted build tests consistency, not third-party provenance. Separate build and installed venvs; dependency downloads only, no camera/cloud/SMTP or service activation. On success remove only the disposable workspace; on failure preserve it for inspection. No runtime or installer changes, 377 unit tests expected unchanged. Actual S2.2 reference execution pending; SDK license and target Debian 13 validation still open.

Run from the detached refactor test checkout, never the live L3 checkout:

```sh
bash deploy/check-install.sh /absolute/path/to/reference/python
```

Expect `S2.2 disposable installation checks passed.` The reference interpreter is only used to create new virtual environments. No live state is copied. Package downloads require trusted sources and availability. The installer is still development-only.

S2.2 reference installation verified at 8787eb4 (owner-provided final success marker): 44 runtime files in wheel, 12 bundle payloads, 43 installed module imports, exact pinned runtime dependencies including SDK 0.1.16 and cached native KCP 0.1.6 cp314 Linux x86_64, pip check, private layout and empty credentials, path containing spaces, protected reinstall, rejected bad digest, empty state. S2 complete on reference environment; cache-free and Debian 13/native build validation pending.

S3.1: optional --log-file /absolute/private/logs/service.log mirrors existing sanitized service stdout with UTC timestamps and INFO level; --log-level DEBUG adds only a safe startup marker, not SDK/library diagnostics. Without the flag console behavior is unchanged; systemd journal mode is separate. 5 MiB per file, five numbered rotated files, remove recognized files whose mtime is at least 30 days old at startup and hourly on writes; file-age retention, not per-record retention. Private existing owner directory 0700, log/lock files 0600, reject symlinks/hardlinks/nonregular files, separate nonblocking log writer lock. No arbitrary stderr replay. Nine offline tests (386 expected full), reference execution pending. No automatic service start or live changes; S3.2 systemd templates follow.

Manual file logging is opt-in on the normal service CLI, e.g. append `--log-file "$INSTALL/logs/service.log"` to an explicitly authorized service invocation. Use an existing private logs directory created by the installer. `--log-level DEBUG` adds a safe startup marker only. No SDK debug or arbitrary stderr in the file. Logs are mirrored to the terminal. File-based retention uses mtime (30 days); continuously appended active files may contain older records. Size limit 5 MiB, five rotated files. No background retention task when service is idle/stopped. Log lock is separate from queue lock and does not replace it. Do not run manual and systemd modes concurrently.

S3.1 reference verification at 55b181b (owner-provided): 9/9 local logging tests in 0.005 s, 32/32 related in 1.244 s, 386/386 full regression in 2.472 s.

S3.2 adds deploy/systemd_unit.py, a stdout-only unit generator from the matching trusted source checkout, requiring a completed private installation owned by the selected non-root account. User and system modes use the same absolute config, queue and media paths, explicit UCON_SECRETS_FILE, unbuffered isolated venv Python, journal only, umask 0077, no-new-privileges, bounded restart-on-failure, SIGINT stop with 90-second timeout. Default unit is discovery-only when explicitly started; download/image SMTP/alert SMTP flags opt in separately. No daemon calls, unit copying, account creation, enabling or starting. Supports ordinary absolute canonical paths with spaces, refuses unit syntax/expansion characters and symlink paths. Eight offline tests (394 expected on non-root reference); actual systemd verification and lifecycle tests pending. File-log limit configurability remains pending. No L3 changes.

## S3.2 rendering systemd units (development only)

Run from the trusted matching source checkout as the installation owner.
The generator prints a unit and never executes systemctl. For example,
for a completed isolated installation at "$INSTALL":

```sh
python3 -m deploy.systemd_unit --directory "$INSTALL" --mode user
python3 -m deploy.systemd_unit --directory "$INSTALL" --mode system --user "$(id -un)"
```

Review the output. To deliberately select original download, image SMTP and
alert SMTP, add --download --send --send-alerts individually. Even without
these flags, starting the service logs into the cloud and updates its queue.
Do not start a second worker for the same camera/account during L3.
Generation requires existing private directories, a completion marker,
and a non-root owner. Ordinary paths with spaces work; paths containing
unit expansion/escape characters, control characters, leading/trailing
component whitespace or symlinks are refused.

After isolated live acceptance only, generate into a new staging file,
review it, and validate with systemd-analyze verify. User units belong in
~/.config/systemd/user/ucon-trailcam-smtp.service, system units in
/etc/systemd/system/ucon-trailcam-smtp.service (admin copies reviewed unit).
Do not overwrite an existing unit; use one mode only. User manager
availability and boot-time lingering require host-specific checks.
Use systemctl --user daemon-reload for user units or administrator
systemctl daemon-reload for system units; start/enable only on explicit
operator decision. Use journalctl --user -u ucon-trailcam-smtp.service
or journalctl -u ucon-trailcam-smtp.service respectively. Journal retention
is managed by the host. No local --log-file in the generated units.
Restart-on-failure is limited to three starts per ten minutes; inspect
persistent failure before reset/start. SIGINT requests existing CLI
interrupt behavior; timeout and forced kill can leave an uncertain SMTP
receipt, which must be resolved manually, not blindly resent.
Actual systemd service lifecycle remains an S5/isolated acceptance gate.

S3.2 reference verification at 61aca02 (owner-provided): 8/8 systemd tests in 0.007 s, 33/33 related in 0.039 s, 394/394 full regression in 2.488 s.

S3.3 adds optional [logging] max_mib=5 (1–100), backups=5 (0–20), retention_days=30 (1–3650), integer only; absent section or keys keep defaults. Validate on service startup (including console/journal mode) and offline config check, before service operations; local file logging still explicitly opt-in. Changes apply at restart; under the existing writer lock validate all canonical service.log and service.log.1–20 paths before pruning expired or excess archives. Other names untouched, unsafe files fail closed. Zero archives removes the current file on rotation. Already oversized older archives are not truncated; new writes respect the new size limit, older archives age out or rotate out. Journal retention unchanged. Six additional logging tests and one offline config test (401 expected full); reference execution pending. No live changes.

S3.3 reference attempt at d6e5c6a: 21/22 targeted tests passed (0.020 s); disabled logging test still expected an empty directory after setUp began creating config.toml. Correct the assertion to require exactly the preexisting fixture config and unchanged contents. Test-only correction; runtime and safety checks unchanged. Related/full regression not reached; 401 tests still expected, reference retest pending.

S3.3 retest at 674ba5f: 22/22 logging/config tests passed (0.018 s); 49/50 related tests passed (0.049 s), public config template rejected by the shared load_profiles top-level allowlist, which did not yet include logging. The TOML template itself contains the required camera list. Accept only the new logging section in the shared parser and validate it with parse_logging; distinguish unknown top-level options from missing cameras. Offline config check now delegates logging validation to the shared parser instead of parsing twice. Service startup still reads logging settings before opening a log. Add public template default assertion and one shared-parser regression (valid/absent/empty/invalid logging, unknown sections and missing cameras). 402 full tests expected; reference retest pending. No change to SMTP routing, logging defaults, SDK or active L3.

S3.3 reference verification at a50daef (owner-provided): 5/5 template tests in 0.003 s, 51/51 related in 0.051 s, 402/402 full in 2.492 s. Both fixture and shared parser issues resolved in reference regression. S3.4 extends the disposable installation check to parse the installed public config via the installed package, verify log defaults, exercise installed local logging with synthetic records outside the installation, check CLI options and render both journal-only systemd units from the actual completed installation. No daemon contact or service activation; verify that installed state remains empty. Repeat full package check and disposable installation on reference. No runtime changes, 402 tests expected unchanged. systemd-analyze verify and real manager lifecycle remain later acceptance gates.

S3.4 owner-provided install acceptance at c269559: 44 installed module imports, pip check, private layout/empty credentials, protected reinstall, rejected digest, installed public config and synthetic logging, both actual-path journal units, no state or daemon contact, final S3.4 success marker. Separate check-package.sh final success marker not supplied; do not claim repeated full package validation. S4.1a adapts the existing full-media backup and lock to a completed installation's separate config/data/media directories, validates reviewed SQLite schema before publishing the existing format-1 manifest, and preserves the legacy API and inert rehearsal. Stop all writers before use. Backups use explicit fresh destination, direct child of backups or separate private external directory; no automatic deletion, source DB initialization, venv/log/installation marker copy, activation or restore. Historical exports outside managed media remain excluded; unresolved historical SMTP still refuses verified backup. Eight additional synthetic tests (410 expected), reference retest pending. Optional media omission and automatic update backup rotation follow separately.

## S4.1a full installation backup (development only)

After stopping all writers in a separate accepted installation, from the trusted matching source checkout:

```sh
python3 -m deploy.state_backup create-installation --directory "$INSTALL" --destination "$INSTALL/backups/manual-YYYYMMDD-HHMMSS"
python3 -m deploy.state_backup verify --backup "$INSTALL/backups/manual-YYYYMMDD-HHMMSS"
```

The queue and existing lock must already exist; a never-started installation is not initialized by backup. The backup includes private config and secrets, a standalone SQLite snapshot including receipts, and managed media. It does not include venv, install-info, logs or external historical exports. The backup format remains compatible with existing verification and inert rehearsal. No automatic deletion or restore. Protect backup copies as credentials. A same-disk backup is not protection against disk loss. On failure a partial destination can remain without a verified manifest. Never activate the rehearsal or overwrite current receipts with an older database.

S4.1a owner-provided reference verification at 7011f1c: 8/8 installation backup tests in 0.044 s, 40/40 related in 0.196 s, 410/410 full regression in 2.516 s. S4.1b adds explicit --without-media for installed backups. Full backup format 1 remains default; partial format 2 with media_included=false contains config, secrets and standalone database only. Verify referenced source originals and receipt consistency under the existing queue lock at creation; subsequent partial verification explicitly opts in with --allow-without-media, checks saved inventory and database consistency without consulting live media, and does not establish recoverability. Full verification, default schema check and inert recovery rehearsal refuse partial backups; schema check may explicitly opt in. Historical uncertain SMTP still blocks backup. Eight new tests (418 expected); reference execution pending. No backup rotation, update, restore or active L3 changes.

### S4.1b partial backup without managed images

Only when deliberately selected for an offline maintenance checkpoint, append `--without-media` to `create-installation`. Verify with `python3 -m deploy.state_backup verify --backup "$BACKUP" --allow-without-media`. The command reports a partial backup, not full recovery. Format 2 has `media_included: false` and no `state/media` directory. Original receipts and absolute paths are preserved in the database; image files are not copied. Source referenced images are checked while the queue lock is held at creation, not during later partial verification. No source files are removed. A partial backup cannot replace missing images or be used for full recovery rehearsal. Both backup types include secrets and need private storage. External historical exports still excluded. Default full verification rejects partial backups. Do not rewind current SMTP acceptance records during rollback.

S4.1b reference verification at b23d865 (owner-provided): 16/16 installation backup tests in 0.084 s, 48/48 related in 0.238 s, 418/418 full regression in 2.564 s. S4.2a retains the exact verified source ZIP at artifacts/current.zip for new installs before publishing install-info; 0700 directory and 0600 artifact. Separate deploy.program_backup save/verify snapshots contain only original install-info and project bundle, validate commit, outer digest, bundle contents and wheel digest, reject existing targets. Older installations may explicitly supply the exact original ZIP matching recorded digest; missing artifact blocks snapshot. No venv relocation, dependency wheelhouse, state restore, automatic activation or backup rotation. Stop writers and concurrent maintenance before use. Seven additional offline tests (425 expected); disposable install check extended. Reference execution pending; code rollback remains dependent on availability of pinned dependencies and supported interpreter.

## S4.2a program artifact snapshot (development only)

New installations retain `artifacts/current.zip`. From the trusted matching source checkout, after stopping writers and other maintenance:

```sh
python3 -m deploy.program_backup save --directory "$INSTALL" --destination "$INSTALL/backups/program-YYYYMMDD-HHMMSS"
python3 -m deploy.program_backup verify --backup "$INSTALL/backups/program-YYYYMMDD-HHMMSS"
```

For pre-S4.2a installs, explicitly add `--bundle /path/to/original.zip` to save; the exact digest in install-info must match. Do not reconstruct or substitute a same-version bundle. Program snapshots are distinct from state backups and contain no local credentials or state. They are not self-contained offline installers: third-party dependencies are not redistributed. Verification establishes artifact consistency, not the integrity of currently installed package files or authenticity of a modified local marker. No restore or update is performed in this step. The update procedure must keep the queue lock throughout maintenance, check current state and never rewind the database. No automatic deletion.

S4.2a owner-provided regression at 842a90d: 7/7 program backup tests in 0.014 s, 65/65 related in 0.245 s, 425/425 full in 2.586 s. S4.2b.1 implements prepare-only update.sh / deploy.update_prepare: verify current retained artifact and independently trusted new bundle, require different commit, fresh private update-NAME group under backups, hold queue lock across verified state and program backups, fresh isolated candidate installation and candidate config/schema check on backup copies using verified candidate helpers. Full media default, explicit --without-media supported. Publish prepared.json last; failure may leave a group without completion marker. Current program/config/DB/media not replaced; no activation, rollback, rotation or automatic cleanup. Allow nested state/program backup destinations in a direct private update group. Eight new offline tests (433 expected) using mocked pip/check subprocesses; real candidate preparation and apply are pending. Do not start candidate. All writers and other maintenance must be stopped; lock only excludes cooperating queue writers. No migration; apply must recheck live current state before activation.

## S4.2b.1 prepare-only update (development only)

From the trusted source checkout, stop every service/writer and other maintenance operation in an isolated accepted installation first. New installs must have artifacts/current.zip. Never run on active L3. For an independently verified different commit and ZIP digest:

```sh
bash update.sh --directory "$INSTALL" --bundle "$NEW_BUNDLE" --commit "$NEW_COMMIT" --sha256 "$NEW_SHA256" --destination "$INSTALL/backups/update-YYYYMMDD-HHMMSS"
```

The group contains state-backup/, program-backup/, candidate/ (fresh installation with a separate venv) and prepared.json only after successful checks. Optional --without-media marks the state backup partial. Candidate config validation uses the saved private config/secrets, not the candidate public placeholders. Exact schema check uses the saved SQLite snapshot, not live DB. Candidate dependencies may be downloaded; no camera/cloud/SMTP or service activation. The candidate is not moved into the live installation. An interrupted or failed group is preserved for inspection; no automatic cleanup or rotation. The prepare marker is not authorization to start a candidate. Apply/rollback must separately validate current state, prevent stale preparation, and account for venv absolute paths. No currently installed program file is replaced in this phase.

S4.2b.1 owner-provided regression at f0bf1f9: 8/8 preparation (0.060 s), 73/73 related (0.306 s), 433/433 full (2.636 s). S4.2b.2 explicit update.sh --apply uses prepared group, verifies both program artifacts and old backups, refuses stale/used groups and an interpreter inside target, creates fresh state backup under queue lock, checks current config/schema using candidate then final venv, builds at final .venv path via shared installer helper, retains previous venv/marker/bundle in group, publishes applied.json. On caught failure after switch begins restore previous program paths only, retain failed venv, never restore DB/config/media. Interrupted process/power loss not transactionally recoverable; inspect applying.json and program paths before any start. No automatic restart, rotation, explicit post-success rollback or live activation. Ten new tests (443 expected), real pip/apply validation pending.

### S4.2b.2 apply prepared update (development only)

Stop ALL writers and concurrent maintenance; use a Python >=3.12 interpreter outside the target installation. From the trusted checkout, after reviewing a prepared group:

```sh
bash update.sh --apply --directory "$INSTALL" --prepared "$INSTALL/backups/update-NAME"
```

The tool takes a new state backup (`apply-state`) and checks current configuration/schema; the old preparation is not a substitute for current state. It builds a new venv at the original path, keeping the old venv temporarily in the group (not runnable there). On caught failure it attempts restoration to the original paths; no state restore. `applied.json` marks success; `applying.json` without success or `failed.json` requires inspection before any restart. A hard kill/power loss or restoration error is not guaranteed recoverable automatically. Keep all writers stopped; never start an incomplete group. No service-manager actions, automatic deletion or rollback to an older accepted release in this phase. Existing absolute unit/CLI paths remain the same. Only disposable acceptance testing authorized until later gates.

S4.2b.2 reference verification at e1e5780 (owner-provided): 10/10 apply tests in 0.167 s, 83/83 related in 0.470 s, 443/443 full in 2.803 s. S4.2c.1 adds explicit update.sh --rollback using the immediately preceding successful update group: check applied/prepared markers, current commit/digest and exact installed_utc, verify prior program artifact, prepare and apply in a fresh update-NAME group with current state backups and candidate compatibility checks. Rebuild older code at final path, never restore saved state or run relocated venv. Full media default, optional --without-media. Refuse stale, failed, incomplete or tampered source; all writers and other maintenance stopped. Nine additional offline tests (452 expected); reference execution pending. No automatic restart, deletion, rotation or crash recovery. Pinned dependency availability and real pip rollback validation pending.

### S4.2c.1 explicit code-only rollback (development only)

After a successfully applied update, stop ALL writers and other maintenance. Use a trusted maintenance interpreter outside the installation. Select the group that produced the current installation (matching commit, bundle digest and installation timestamp):

```sh
bash update.sh --rollback --directory "$INSTALL" --source "$INSTALL/backups/update-PREVIOUS" --destination "$INSTALL/backups/update-rollback-NAME"
```

The command prepares and applies the verified prior program ZIP through the same update path, with fresh state and program backups. Optional --without-media applies to the NEW backups. Current configuration, credentials, DB/receipts and images are retained. The old code must accept the current configuration and exact schema; no downgrade migration. Failed/incomplete source groups cannot be used. The old venv is not executed from a relocated path. A successful rollback is itself a completed update group. If a later failure is caught during apply, the previously running program is restored where possible, not its state. No service start or automatic deletion. Inspect interrupted groups; power loss/hard kill is not automatically recoverable. Actual dependency installation/rollback validation remains pending.

S4.2c.1 reference verification at f5c6db3 (owner-provided): 9/9 rollback (0.266 s), 92/92 related (0.732 s), 452/452 full (3.063 s). S4.2c.2 adds conservative automatic post-success backup rotation under existing queue lock: retain current group plus two newest other verified sealed groups by UTC completion timestamp; explicit current protection even if host clock changes. Seal successful groups with tree digest covering contents, paths, modes and symlink text; check state/program backups, candidate layout and marker agreement before sealing. Only exact unchanged sealed groups eligible; legacy/unsealed, prepared, failed, modified, manual or unknown groups retained outside limit. Reject foreign owner, hardlinks, special files and mounts (Linux mountinfo); symlink-safe recursive deletion after quarantine rename, no automatic retry of quarantine. Rotation errors warn without reverting applied program. Nine additional offline tests (461 expected); reference execution pending. Full tree hashing costs I/O; no fixed absolute storage bound because protected groups remain. No live L3 or systemd changes.

### S4.2c.2 automatic update backup rotation

After successful apply or rollback, under the existing queue lock, the tool seals the completed group with `rotation.json`. Keep this group and the two newest other unchanged sealed groups by UTC completion time. Only verified managed groups count toward the limit. Never delete manual backups, legacy groups without a seal, incomplete/failed groups or modified groups automatically. Keep operator files outside managed update groups. Full tree checks read all regular files (including images and venv), so large backups increase maintenance time. Symlinks are hashed as link text and never followed. A mount, foreign owner, hardlink or special file prevents eligibility. Deletion uses a private `.rotation-*` quarantine name and symlink-safe removal; interrupted deletion is left for manual inspection. Rotation failure emits a warning after successful apply and does not roll back the program. Stop all writers and other maintenance throughout. Retention is not a total disk quota; protected groups may remain indefinitely. No automatic cleanup of existing legacy groups.

S4.2c.2 reference verification at 8d5cae3 (owner-provided): 9/9 rotation tests in 0.550 s, 101/101 related in 1.407 s, 461/461 full in 3.744 s. S4.3 adds uninstall.sh / deploy.uninstall: explicit directory, preview default, --execute removes only dedicated private .venv under existing queue lock (empty never-started data allowed), archive original install marker and retain exact verified bundle, config, secrets, DB/lock, media, logs, backups and other root files. Validate owner/layout/digests, refuse root/internal interpreter, mounts, hardlinks, unsafe permissions, stale markers; symlinks unlinked without following. Archive active marker and quarantine venv before safe deletion, record completion only after removal; interrupted removal requires manual inspection, no auto retry. No data purge, unit deletion, account removal, reinstall-in-place or service manager calls. Operator stops/disables units and all writers/maintenance first; lock is cooperative only. Twelve new offline tests (473 expected); reference execution pending. Real disposable update/rollback/rotation/uninstall and target gates remain S5.

## S4.3 uninstall (development only)

Stop and disable the applicable installed systemd unit, stop every manual writer and other maintenance operation, and use a trusted checkout and Python interpreter outside the target. Review the explicit installation path:

```sh
bash uninstall.sh --directory "$INSTALL"
bash uninstall.sh --directory "$INSTALL" --execute
```

Default is preview, not deletion. Execution removes only the dedicated `.venv`, including any files placed inside it. It archives `install-info.json` as `uninstalled-install-info.json`, retains `artifacts/current.zip`, config, secrets, state/lock, media, logs, backups and unrelated root files. No automatic purge, no root or unit/account/journal removal. Review and remove only the corresponding external unit manually; no systemctl calls. Requires a completed install with verified retained artifact. Empty never-started data stays empty; existing state requires the cooperative queue lock. On interruption inspect `uninstalling.json` and any `.uninstall-venv` quarantine; `uninstalled.json` marks successful removal. Never start an interrupted installation. Fresh installer still refuses existing paths; reinstall-in-place is not implemented. Retained state and artifact are recovery inputs, not automatic restoration instructions. Never overwrite current receipts with an older database. Do not use on active L3.

S4.3 reference attempt at 063076d (owner-provided): 1/12 passed, 6 failures and 5 errors in 0.023 s, common early queue file permission rejection. Synthetic queue created by ProgramBackupTests lacked explicit 0600; correct uninstall fixture and preserve runtime permission guard, add regression for group-writable DB. Owner additionally requested full cleanup. Add --purge (preview), --purge --execute --confirm-directory EXACT_CANONICAL_ABSOLUTE_PATH removes entire dedicated installation including all local backups, credentials, DB, logs and artifacts, after validation and cooperative queue lock. Supports complete installation and completed keep-data uninstall, refuses incomplete markers, home/ancestor, checkout/cwd/interpreter inside target, unsafe tree, mounts, hardlinks, foreign owner. Move root into fresh sibling quarantine before symlink-safe deletion, no automatic retry. No external unit, account, journal, external backup or export deletion; operator stops/disables/removes exact units separately. Existing default keeps all state. 11 new tests (484 total expected), reference retest pending. No L3 changes.

### S4.3a full cleanup (irreversible; development only)

Owner requested a full cleanup option in addition to the keep-data default. Stop all writers, disable any corresponding installed units and stop other maintenance. Run from a trusted checkout outside the target with a maintenance interpreter outside it. Set INSTALL to the exact canonical absolute dedicated installation path (not home, not the source checkout). Make any desired external backup first.

```sh
bash uninstall.sh --directory "$INSTALL" --purge
# Only after reviewing the preview and deciding to permanently remove all local data:
bash uninstall.sh --directory "$INSTALL" --purge --execute --confirm-directory "$INSTALL"
```

Purge removes the ENTIRE directory including credentials, all local manual and automatic backups, database and receipts, images, logs, artifact, markers and unrelated files inside it. Preview is read-only. Full cleanup also accepts a successfully completed keep-data uninstall with verified original artifact and matching records. No data retention in this mode. A private sibling `.<installation-name>.uninstall-purge/installation` is used during deletion; on interruption inspect it manually, no automatic retry. Refuse unsafe permissions, hardlinks, foreign ownership and mount points throughout the tree. Links are removed, not followed. The lock excludes cooperating writers only. No secure erase guarantee. External files, backups, historical exports, systemd unit files, journal and accounts are not touched. For full service cleanup stop/disable the exact installed unit in the applicable user/system manager, review its FragmentPath and manually remove only that known unit file, then daemon-reload in the same manager. Never remove unrelated units or users. Do not use on active L3.

S4.3a owner-provided reference verification at 013ab5d under umask 0002: 23/23 uninstall tests in 0.063 s, 124/124 related in 1.472 s, 484/484 full regression in 3.801 s. S4 implementation and automated regression complete; no production authorization. S5.1 hardens disposable package check (non-root, explicit isolated pip/no-cache, scrub target/prefix/venv environment, preserve temporary workspace only on failure) and extends actual installation check with isolated maintenance wrapper help smoke tests outside source/installation, unchanged config/marker/artifact and expected empty state except verified program backup. No runtime/schema or new unit tests; 484 expected. Refresh stale current-status documentation. Run both checks on committed export; cache-free package check may need network/build dependencies, while check-install may use cached dependencies. No service start or live data. S5.2 onward real update/rollback/rotation/uninstall, systemd and Debian 13 acceptance, SDK licensing and isolated live validation pending.

S5.1 reference verification at 6f4a6b7 (owner-provided): 484/484 tests in 3.848 s; actual disposable installation with 44 imports, pip check, private layout, reinstall/digest refusal, logging, rendered units, retained program artifact and final S5.1 maintenance entry-point success. Separate package final marker not supplied. S5.2 adds deploy/check-update.sh and synthetic fixture helper: build two actual committed bundles (842a90d -> 6f4a6b7), fresh private install in temporary directory, seed real SQLite and synthetic JPEG, prepare actual candidate, record a second simulated acceptance in SQLite only, apply at original path, verify byte-identical live state/config/media, old and new program artifacts, independent snapshots with one vs two receipts, installed pip/CLI and rotation seal. No service activation or cloud/SMTP calls. Both revisions have the same application version; this checks deployment mechanics, not runtime feature differences or schema migration. No unit-test count change; real acceptance pending. Cached dependencies may be used; failure preserves disposable workspace, success removes it. L3 remains untouched.

### S5.2 actual disposable update acceptance

Run `bash deploy/check-update.sh /absolute/path/to/reference/python` from the refactor test checkout as an ordinary user. The script uses two fixed trusted committed exports, creates its own temporary installation and uses synthetic credentials and SQLite/JPEG data only. It does not run any camera worker. A second synthetic acceptance between preparation and apply must survive byte-for-byte. Both state snapshots, the retained program backup, the installed runtime and rotation seal must verify. On failure inspect only the printed temporary workspace. On success the workspace is removed. This verifies real pip/venv update mechanics, not a schema migration or live SMTP operation.

S5.2 reference acceptance reported by owner for 527398c: final actual update success, pip check clean, preparation snapshot one receipt, apply snapshot and live synthetic queue two receipts, old program/new installed bundle and rotation seal verified. S5.3 extends disposable check-update.sh with optional --rollback-rotation: repeat accepted two-commit update, create a verified manual full backup and synthetic incomplete group, execute three real consecutive rollbacks between the same artifacts, append a synthetic receipt before each, verify current config/DB/lock/media byte-identical across each operation, check actual pip/CLI, both state snapshots and program artifacts and seals; middle rollback uses --without-media. Fourth completed group triggers removal of oldest, keep exactly three sealed groups plus unchanged manual backup and incomplete fixture. No new runtime or unit-test changes; actual reference execution pending. No actual camera/cloud/SMTP or service activation. Cached dependencies may be used; all paths disposable; failed workspace retained.

### S5.3 actual rollback and rotation acceptance

Run `bash deploy/check-update.sh /absolute/path/to/reference/python --rollback-rotation` from the test checkout. Repeats S5.2 in a fresh workspace, then performs three actual rollbacks, alternately selecting the original and newer bundle. Each rollback adds a simulated SMTP receipt (SQLite only) before switching code; expected final count five. Second rollback opts into partial backups. Verify all three retained seals and protected manual/incomplete groups; oldest completed update must be removed automatically. The incomplete group is an artificial fixture, not a deliberately interrupted pip operation. No service start. This exercises retention and code switching, not migration or crash recovery. On failure inspect the printed workspace.

S5.3 owner-reported reference acceptance at 498863f: final actual rollback/rotation success marker; oldest completed group removed, three verified groups retained, manual backup manifest and synthetic incomplete sentinel unchanged, five synthetic receipts preserved, no service started. S5.4 adds --uninstall to the disposable lifecycle script, reuses S5.2 (does not repeat S5.3), creates local and external verified backups plus synthetic log and external symlink, verifies both previews and refused missing/wrong purge confirmation leave complete tree unchanged, actual keep-data uninstall preserves hashes of all six state/artifact trees and archives marker, actual purge after uninstall removes root/quarantine, then fresh reinstall at same path and direct purge with synthetic DB. External backup and symlink target verified unchanged through both purges. All files and deletions confined to the disposable workspace; external means outside the installation, still within workspace. No service manager, camera/cloud/SMTP or live state actions. No runtime changes or new unit tests; S5.4 actual execution pending.

### S5.4 actual keep-data uninstall and full purge acceptance

Run `bash deploy/check-update.sh /absolute/path/to/reference/python --uninstall` from the test checkout. Repeats S5.2 only, creates synthetic local log, manual full backup and external full backup inside the disposable workspace but outside the target, then checks both previews and rejected unconfirmed/wrong-path purge. Execute keep-data uninstall and compare complete preserved tree digests; purge the retained installation, reinstall at the now-fresh path, seed synthetic state and test direct purge. Check the external backup and symlink target are unchanged by both purges. No systemd actions; no production data or user files. All target paths are generated within mktemp, never supplied by the operator. On success remove the temporary test workspace including the synthetic external fixtures; on failure preserve it for inspection. This tests filesystem cleanup, not secure erasure or unit deletion.

S5.4 reference acceptance at 0a6ccfe (owner-reported final success marker): actual keep-data uninstall, both complete purge paths, fresh reinstall, protected external fixtures and no service start. S5.1–S5.4 disposable lifecycle acceptance on reference host complete, except separate S5.1 package final marker not supplied. S5.5a adds deploy/check-target.sh requiring non-root Debian 13 x86_64 LXC with Python 3.13 and systemd PID 1; runs existing cache-free package and real disposable install checks using /usr/bin/python3, prints target metadata, no dependency pin changes or service activation. Test LXC only; no production container or live data. Owner must provision the disposable target and execute checks; not yet validated. S5.5b real maintenance lifecycle on target and S5.5c isolated systemd verification/lifecycle including user manager and lingering remain separate gates.

S5.5a owner-reported final success at debd80d: Debian 13 Python 3.13 LXC package and installation checks passed; no service started. The strict platform checks, cache-free pinned dependency installation (including KCP), 484-test source regression and actual isolated installation checks completed. Exact timing and native wheel-versus-source build route not provided. S5.5b adds --maintenance to deploy/check-target.sh: same platform guards, then existing real disposable --rollback-rotation and --uninstall scenarios with /usr/bin/python3, including their update checks, in separate mktemp workspaces. No new application code, pin changes, service starts or actual camera/cloud/SMTP activity. Target maintenance acceptance pending; systemd verification/lifecycle and lingering, SDK license clarification and isolated live validation remain open.

S5.5b owner-reported final success at d236c1d: Debian 13 Python 3.13 LXC maintenance checks passed, all prior real update/rollback/rotation/uninstall scenarios passed; no service started. S5.5c.1 adds --systemd-user target mode, reusing actual disposable install, verifies original generated user/system definitions and a local probe derivative with only ExecStart replaced. No actual camera worker, cloud, SMTP or real credentials. Runtime-only unique user unit, no enable/lingering changes; checks actual private venv/package, cwd, explicit secrets path, umask, NoNewPrivileges, unprivileged uid, manual restart, failure-triggered restart at real 60s delay, SIGINT stop and inactive success, cleanup on exit. User journal evidence independently verified or explicitly pending admin journal query (volatile/no user journal possible). Original production unit is not activated. User manager must already be accessible; administrator may provision user@UID.service inside disposable LXC, no lingering needed yet. No runtime or dependency changes; target execution pending. S5.5c.2 system service and S5.5c.3 lingering/reboot remain open.

S5.5c.1 owner-reported final user systemd lifecycle success at 3b914b3; initial su session lacked user bus, administrator started user@1000.service and bus socket became available. Generated unit verification, actual start/manual restart/automatic failure restart/SIGINT stop and runtime unit cleanup passed. User journal evidence not separately supplied; still pending confirmation. S5.5c.2 adds non-root --systemd-system-prepare mode to retain a disposable installed workspace and derive a probe unit from actual generated system definition (only ExecStart replaced). Probe explicitly checks uid equals workspace owner, non-root. Administrator reviews/compares a known unit and performs temporary system-manager lifecycle separately; no root execution of checkout Python, no camera worker or enablement, no linger changes. Target execution pending; 484 existing tests unchanged.

S5.5c.1 / S5.5c.2 journal evidence (owner-provided, 2026-11-30, Debian 13 test LXC): S5.5c.1 user lifecycle completion at 3b914b3 now supplemented by all six journal records for ucon-s55c-ucon-install-check-NnQhmoRS.service under user@1000.service: READY 11731, STOP 11731, READY 11739, FAIL 11739, READY 11984, STOP 11984. S5.5c.1 fully accepted. S5.5c.2 preparation at 7c3ee72 reported successful, retained workspace /tmp/ucon-install-check.mmDemZdI; all six journal records for ucon-s55c-system-mmDemZdI.service: READY 12196, STOP 12196, READY 12207, FAIL 12207, READY 12454, STOP 12454. Both sequences were selected by journal UID 1000 in the same boot. Monotonic journal FAIL-to-next-READY intervals: user (10771665108332 - 10771605030116) us = 60.078216 s; system (10772036857634 - 10771976792159) us = 60.065475 s, consistent with RestartSec=60s. These are journal event intervals, not exact manager scheduling latency. System service lifecycle and journal demonstrated; final system acceptance marker, unchanged-installation checks and temporary system-unit cleanup still require confirmation. No camera worker started by the probes. Retain test workspace until closure; lingering/reboot test not yet authorized/executed. No runtime or dependency changes.

S5.5c.2 final acceptance confirmed by owner: MainPID=0, LoadState=not-found, runtime unit absent, original config/.env/install-info SHA-256 checks OK, data/media/logs empty; Linger=no, State=online. Combined with previous six journal records and restart interval 60.065475 s, the system service lifecycle and cleanup are fully accepted. S5.5c.1 also fully accepted including journal. S5.5c.3 next: prepare a fresh installed local-only probe in a persistent private home workspace (not /tmp, do not relocate a venv), enable only a unique generated user-probe unit, explicitly enable linger for the disposable test account, record pre-reboot boot ID, restart only the disposable LXC, inspect from root before any test-account login, require different boot ID, empty logind Sessions, Linger=yes, active user manager, matching fresh probe PID and current-boot journal READY. Stop/disable and remove only the test unit, restore Linger=no and verify unchanged config/empty data/media/logs before cleanup. No real camera service or credentials. No code or dependency changes; S5.5c.3 pending.

S5.5c.3 owner-provided automatic startup evidence (2026-11-30): persistent installed probe prepared at 1266308, lingering enabled, LXC reboot changed boot ID from b1bf62af-e4fe-491b-a01b-e5a88e9a018e to 24001cda-ac97-4720-850d-a9e5d0c264ef; PID 1 start time and user-manager InvocationID changed. Initial no-session assertion was too strict: logind State=lingering, Linger=yes, Sessions=c1, and c1 has Class=manager (not an interactive login). Corrected acceptance permits only manager-class sessions, checks them before and after user-manager queries. User manager active, probe enabled and active, Result=success, MainPID=182 matches readiness file, current-boot journal S55C READY 182 at 07:17:57 CET; automatic startup without interactive user login verified. Final stop/disable/unit removal, restoring Linger=no, state integrity and workspace cleanup still pending. No actual camera worker, no runtime or dependency changes. S5.6 live acceptance remains separate from local probe lifecycle.

S5.5c.3 final acceptance (owner-provided, 2026-11-30): enabled test unit symlink removed, graceful S55C STOP 182 confirmed, unit removed and manager reloaded, original config.toml/.env/install-info SHA-256 checks passed, data/media/logs empty, Linger=no restored (State=closing, manager session c1 during shutdown), dedicated persistent probe workspace removed. Final integrity, cleanup and lingering restoration marker received. S5.5 technical target acceptance complete, including both systemd modes and unattended startup after LXC reboot, on Debian 13 Python 3.13.5 x86_64. Earlier independent S5.1 package final marker on Ubuntu was not supplied; full 484-test regression and actual installation were confirmed there, and S5.5a package/installation final marker on Debian was supplied. All actual service lifecycle tests used local probes, not real camera workers. No runtime/dependency changes; no production activation. Remaining gates: finish L3, isolated candidate live validation S5.6, SDK licensing, documentation/release review and explicit production approval. Main/L3 remain unchanged.
