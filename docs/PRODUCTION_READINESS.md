# Production-readiness gates

The original fixed-path privileged deployment prototype is superseded by
the owner-approved simplified Linux architecture. See
[deployment contract](../deploy/README.md). Historical implementation
and evidence remain available at
[c895064](https://github.com/nocusham/ucon-trailcam-smtp/tree/c89506433d6aab9b830acf655af2a65190ed335e).
Last verified complete prototype run: 328/328 at 4cfbabe, 2.271 s;
the later 340-test suite was not executed. S1 removes obsolete
prototype-specific tests, not runtime regression coverage.

## Remaining gates

- S1 passed: owner confirmed 56979da, 253/253 in 2.141 s and package/development bundle success.
- Retention/manual delivery: owner approved deleting expired definitely unsent originals, retaining uncertain originals/status until manual resolution, explicit --resend for known successful deliveries, metadata age from capture, telemetry history per fresh observation. R1 implements shared configurable automatic capture-age boundary across cloud event queries, download and SMTP; owner confirmed 259/259 in 2.136 s at 41b3361. No deletions/schema changes yet. R2–R4 cleanup, telemetry and historical manual delivery pending; review next major step before implementation. No permanent image archival in first release.
- S2–S4: implement and validate simple install, logging, optional systemd
  user/system units, backup, update and uninstall, with user-selected
  paths and no root requirement. Preserve private state; no automatic start.
- S5: disposable installation/update/rollback/uninstall acceptance on
  ordinary Linux and Debian 13 (Python 3.13), including paths, permissions,
  dependency installation/native KCP, systemd lifecycle and user lingering.
- Phase 7c: clarify SDK redistribution/license terms (unresolved; inquiry
  draft, no confirmed response). No SDK or third-party wheels bundled.
  Verify application artifact source/digest; do not design a separate
  package manager or require whole-venv hashes.
- Phase 7d: finish L3, check inbox receipt and queue consistency, then
  approved isolated live candidate validation without concurrent workers
  on the same stream. Test other camera models independently.
- Phase 8: actual target LXC validation, Revierwelt delivery last.

Keep main and active L3 at 163f46b; do not modify the running reference
venv, activate new cameras, create production LXC, merge or publish based
on offline tests alone.

SMTP pacing for automated and manual backlog delivery is an additional owner requirement. Review concrete rate and scope before implementation; current per-cycle batch limits alone are insufficient. R1 verification passed at 41b3361, 259/259 in 2.136 s.

Owner-approved SMTP pacing: 30 seconds globally, no daily cap, oldest eligible images first, manual interval override. Restart persistence and alert/scheduling details pending review. Configurable downloads per camera relay are additionally required; actual device limits unknown, existing transfers sequential. Review design and controlled batch tests before implementation.

D1: approved configurable global/per-camera download limit, default 3, range 1–100 experimental, sequential relay; explicit service CLI override. Three new synthetic tests (262 expected), reference and large-batch camera validation pending. D2 pacing approved with SQLite persistence and shared alert priority; not implemented.

D1 owner verified d855099, 18/18 targeted in 0.035 s, full 262/262 in 2.154 s. D2 implements persisted global SMTP attempts, alarm priority and oldest eligible image selection, one image message per service cycle. Seven new tests (269 expected), reference pending. Default 60-second cycle limits actual throughput; no independent dispatch timer, full historical manual command or live SMTP acceptance test yet. Optional pacing table reviewed in schema contract.

D2 verified at 8db4b0d: 55/55 targeted in 0.150 s, 269/269 full in 2.261 s; expected HTTP and synthetic wheel messages. Next R2 design review: cleanup cadence, independent retention interactions and deduplication protection, orphan files and interruption-safe removal, before any runtime change. Live validation remains pending.

R2 owner-approved decisions recorded; R2a accepted-original cleanup with 24-hour default, startup/hourly in send mode, recoverable verified deletion intent and backup consistency check. Five new tests (274 expected), reference pending. R2b expired unsent and metadata/receipt pruning, R2c incomplete attempts after seven days remain pending. No automatic VACUUM or live state changes.

R2a owner confirmed fe9a6d2, 41/41 targeted in 0.102 s, 274/274 full in 2.193 s. R2b.1 adds expired event state, verified expired-original removal, retry/incident retirement and backup validation. Four tests (278 expected), verification pending. No DDL change; older backup validation does not recognize expired state. R2b.2 metadata/receipt pruning, R2c incomplete attempts and R4 historical delivery pending; no live changes.

R2b.1 verified 124d2fb, 47/47 targeted in 0.089 s and 278/278 full in 2.205 s. R2b.2 terminal metadata and receipt pruning implemented with sent_history marker and backup checks; seven tests (285 expected), reference pending. R4 must respect markers and lost history after pruning; older backup validators reject new state. R2c/R3/R4 and deployment/live validation pending.

R2b.2 owner confirmed b6936e8, 47/47 targeted in 0.099 s, 285/285 full in 2.221 s. R2c registered-attempt cleanup implemented, default seven days since creation and last activity; optional download_attempts table reviewed, six tests (291 expected), pending reference verification. Legacy unregistered files retained. No live changes. R3/R4 and deployment/live validation remain pending.

R2c verified 365414a, 44/44 targeted in 0.109 s, 291/291 full in 2.235 s. R3 fresh observation history implemented, independent 90-day configurable pruning and optional schema table, six tests (297 expected), reference pending. No backfill or live change. R4 and deployment/live validation pending.

R3 verified c1f4199, 52/52 targeted in 0.110 s and 297/297 full in 2.264 s. R4 design approval pending; explicit historical range, preview, resend evidence and manual-only processing isolation require review. Live validation remains pending.

R4 owner approved historical workflow; R4a cloud/local preview implemented under existing queue lock, no fixed date span, no persisted job resume. Seven tests (304 expected), reference pending. Historical downloads/SMTP not yet implemented. No live changes.

R4a verified 58af4b0, 31/31 targeted in 1.208 s, 304/304 full in 2.288 s. R4b private historical download export implemented, no primary queue mutations; six tests (310 expected), reference pending. Export files manually managed; no live historical SD test or SMTP implementation.

R4b verified 0dbc83b, 25/25 targeted in 0.047 s, 310/310 full in 2.283 s. R4c.1 evidence and automatic-selection guards implemented, seven tests (317 expected), reference pending. No actual historical SMTP CLI; R4c.2 retention, backup and send integration pending.

R4c.1 owner verified 4345aea, 87/87 targeted in 0.199 s, 317/317 full in 2.322 s. R4c.2a SMTP CLI implemented; seven tests (324 expected), reference pending. Do not deploy yet: retention reconciliation and explicit historical resolution, live acceptance, S2–S5 remain pending. External exports operator-managed; backup refuses unresolved historical sends.

R4c.2a owner test at 43fb559: 70/70 targeted in 0.168 s; full regression 323/324 passed in 2.344 s, one failure in literal runtime DDL uniqueness (duplicate smtp_retries definition). Corrected by sharing one cooldown helper between automatic rollback and historical setup failure; exact existing DDL and strict schema test unchanged. Added cross-path cooldown regression (325 total expected). Reference retest pending; R4c.2b not started, no live changes.

R4c.2a corrected validation: owner confirmed 31/31 targeted in 0.118 s and 325/325 full in 2.351 s at 94cba38. R4c.2b.1 reconciles known manual success to sent_manual (managed original) or sent_history (no original), applies existing verified deletion intent after the latest historical acceptance for previously unsent originals, and retires historical receipts according to configured periods while preserving required deduplication markers. Previous automatic acceptance remains separate; explicit exports never removed. Unresolved outcomes and incomplete/failed managed cleanup retain evidence. Backup checks recognize sent_manual; older validators do not. No new DDL; ten synthetic tests (335 expected), reference pending, including independent automatic/manual receipt ages and verified backup/refusal for unresolved external exports. Explicit historical status resolution follows separately; do not deploy yet.

R4c.2b.1 reference test reported 68/72 targeted passed, four managed-original cleanup failures. The pasted leading SHA was the earlier 94cba38 checkpoint, but failing tests were introduced in 7bc5fed. Likely fixture cause: pathlib mkdir(mode=0700, parents=True) applies the mode only to the leaf; intermediate directory inherits umask. Reproduced the permissions behavior with umask 0002 (0775 intermediate, 0700 leaf). Corrected the synthetic fixture to create both directories separately with 0700, mirroring queue_download. Runtime safety checks unchanged. Two additional tests verify umask independence and rejection of group-writable directories (337 expected full). Reference retest pending; no live changes.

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
