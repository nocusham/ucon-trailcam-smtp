# Debian 13 LXC reference target

The technical acceptance used an unprivileged Debian 13 x86-64 LXC under Proxmox VE with Python 3.13.5 and systemd as PID 1. This is one validated Linux deployment target. The application contract also allows an ordinary Linux VM or host with a private directory and unprivileged user. [Deployment contract](../deploy/README.md#installation-contract)

The target needs Python with `venv` support, system CAs, time zone data and outbound access for approved runtime operations. A compatible native KCP wheel avoids a local build. A build may require Python headers and build tools. The app uses outbound HTTPS, relay traffic and configured SMTP. User systemd also needs an available user manager. A system service uses a named application account. Lingering can start that user's manager without an interactive session. Scope changes to the disposable target and review the unit before enabling it.

## Local-probe evidence

The Debian package gate and actual maintenance passed S5.5a/b. S5.5c separately exercised start, manual restart, automatic failure restart, graceful stop and journal output in User systemd and system service modes using local probes. A separate local User systemd probe started after the disposable LXC reboot with lingering enabled and only a manager-class session. The owner confirmed graceful stop, removal of the test unit, unchanged synthetic installation checks and restoration of the previous lingering setting. [Evidence and commit references](development/TEST_EVIDENCE.md#technical-acceptance-s1-s55)

The development checkout provides `deploy/check-target.sh` for an explicitly disposable Debian 13 LXC. Without a mode it runs package and installation checks. `--maintenance` exercises rollback, rotation and uninstall with the historical fixture commits. `--systemd-user` exercises an actual local probe unit in that user manager. `--systemd-system-prepare` prepares and verifies a probe artifact for separate administrator-controlled testing. Keep the target separate from L3. S5.6 covers live delivery through the camera worker. The standalone Revierwelt probe on a test LXC used local JPEGs. [Release roadmap](RELEASE_ROADMAP.md) · [Revierwelt evidence](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02)

## Phase C operator verification

Phase C passed on the disposable Debian 13 LXC in the intended User systemd mode. The manager enforced both maintenance markers and allowed a new probe process after verified recovery. [Target evidence](development/TEST_EVIDENCE.md#debian-lxc-user-systemd)

Record the exact candidate SHA, bundle SHA-256 and intended systemd mode. Use a disposable installation with synthetic configuration, SQLite state and media.

1. Follow the install guide from artifact verification through `inspect-fresh`. Check the foreground entry point and render the unit for the intended mode. [Deployment guide](../deploy/README.md)
2. Verify backup, code rollback and interrupted recovery on the selected source. Pass `OLD_SHA` and `CANDIDATE_SHA` explicitly to `check-update.sh`. Use the same candidate SHA as the maintenance checkout. `--rollback-rotation` checks retained synthetic receipts. `--recover` tests a controlled interruption with a program exchange in progress. [Update and recovery instructions](../deploy/README.md#update-and-software-rollback)
3. Use a temporary local probe in the intended systemd manager. Keep all three generated startup conditions and substitute the local probe for the worker command. Stop the probe between start attempts. Record `ConditionResult`, `ActiveState`, `MainPID` and the readiness signal with the completed installation, with each interlock marker on its own, after a controlled interruption and after verified recovery. A blocked start leaves the probe inactive with no process. After recovery, verify a new ready signal, check that SQLite and media hashes match, and remove the temporary unit. Remove a synthetic marker only if you created it for this test. Clear an interrupted maintenance operation through `update.sh --recover`. [Startup interlock](../deploy/README.md#interrupted-maintenance-and-recovery)

## Phase G live LXC verification

Between 2026-12-19 and 2026-12-22, a fresh private source installation of [`2a3ecbbbf744`](https://github.com/nocusham/ucon-trailcam-smtp/commit/2a3ecbbbf7441afd36bb692e47be585af28f314f) ran the real SDK-free DL04 worker under User systemd with lingering enabled on an unprivileged Debian 13 x86-64 Proxmox LXC (CPython 3.13.5). The run verified an independent STARTTLS alert test, one STARTTLS delivery with an idle service restart and no duplicate, 74.01 hours of continuous single-route Revierwelt delivery (18/18 sent originals, 0 download failures, 14 accepted originals cleaned up after 24 hours, 300 telemetry observations) and automatic post-reboot worker startup without duplicate deliveries. [Phase G LXC evidence](development/TEST_EVIDENCE.md#phase-g-dl04-lxc-acceptance-2026-12-19-to-2026-12-22) · [Phase G decision](RELEASE_ROADMAP.md#phase-g-publication-and-production-decision)

## DL04 schema 2 reboot verification

The [two-route DL04 run](development/TEST_EVIDENCE.md#dl04-schema-2-live-acceptance) used [`c0873ec95479`](https://github.com/nocusham/ucon-trailcam-smtp/commit/c0873ec954792557364d9f52273708dfc5b2e86b) in a new private directory on an unprivileged Debian 13 x86-64 LXC with CPython 3.13.5. The 48-hour User systemd run ended with 11 original downloads and 22 accepted deliveries. The operator then tested startup after a full LXC reboot with a temporary unit that refused manual starts.

The first test stopped before live access because the test script counted systemd's own `manager` session as a user login. The 22 receipts and SMTP pacing state were unchanged. When checking unattended startup, distinguish the user manager started by lingering from other sessions for the service user.

On the repeated reboot, the boot ID changed and User systemd started the unit automatically. At startup the service user had one `manager` session and no other registered sessions. All five polls advanced during the 315-second test with `NRestarts=0`. No new photos arrived. The receipts, last SMTP attempt and counts at both destinations stayed unchanged. The test ended with the worker inactive and autostart disabled. [Private production scope](RELEASE_ROADMAP.md#dl04-schema-2-production-decision)
