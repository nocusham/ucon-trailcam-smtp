# Debian 13 LXC reference environment

The LXC is the owner's intended target, not a requirement for this
application. The same installation contract applies to Linux VMs,
bare-metal systems and ordinary unprivileged users. See
[deployment architecture](../deploy/README.md).

Target: unprivileged Debian 13 LXC under Proxmox VE, standard bridged
network, DNS and outbound HTTPS, HTTP snapshot downloads, UDP relay
traffic and SMTP. No Docker, nesting, privileged container, public
inbound service or device passthrough required. Suggested starting
allocation: 1–2 vCPU, 1 GiB RAM, 8–16 GiB storage; adjust for original media.

The administrator may provision OS dependencies (python3, python3-venv,
ca-certificates, tzdata, and build tools/python3-dev if native KCP requires
them) and optionally a service account. Application installation is
performed as the chosen non-root account into its selected directory,
default ~/ucon-trailcam-smtp. No fixed /opt, /etc or /var application
directories. A system unit is optional; user systemd or manual operation
are also supported by the implemented development architecture.

Debian 13 Python 3.13 and native dependency installation passed S5.5a at debd80d. Do not silently change pinned dependencies to bypass a build
failure. Use a new queue and media directory, not the active reference
state. Proxmox backup can supplement the private application backup.

**Production remains deferred.** S5.1–S5.4 reference acceptance has been reported. Prepare a separate disposable test LXC only; production activation requires later explicit approval. See readiness gates in PRODUCTION_READINESS.md.

## S5.5a target acceptance

Suggested test resources: 2 vCPU, 2 GiB RAM, 16 GiB root disk; Debian 13 amd64, unprivileged, normal networking, no extra nesting/device access, no production bind mounts or credentials. The extra disk/RAM is for temporary repeated wheel and venv builds, not a runtime minimum. Use the Proxmox console as root INSIDE the new container (not on the host) to provision OS dependencies:

```sh
apt update
apt install -y ca-certificates git python3 python3-venv tzdata dbus-user-session
adduser trailcam-test
```

Use the new account, clone the trusted repository (with your existing authorized Git access if required), fetch refactor/repository-layout and select the reviewed S5.5a commit. Run `bash deploy/check-target.sh`. Do not clone or transfer the live installation, queue or secrets. If a native dependency cannot build, retain the error and workspace; review before adding build-essential/python3-dev or changing anything. Do not use sudo pip or change pins. No daemon is contacted by package/installation tests; systemd lifecycle and lingering are later gates. No unit is installed or activated. Network access is for dependencies/Git only. The LXC is disposable and may be removed after testing, not promoted with synthetic state to production.

S5.4 reference acceptance at 0a6ccfe (owner-reported final success marker): actual keep-data uninstall, both complete purge paths, fresh reinstall, protected external fixtures and no service start. S5.1–S5.4 disposable lifecycle acceptance on reference host complete, except separate S5.1 package final marker not supplied. S5.5a adds deploy/check-target.sh requiring non-root Debian 13 x86_64 LXC with Python 3.13 and systemd PID 1; runs existing cache-free package and real disposable install checks using /usr/bin/python3, prints target metadata, no dependency pin changes or service activation. Test LXC only; no production container or live data. Owner must provision the disposable target and execute checks; not yet validated. S5.5b real maintenance lifecycle on target and S5.5c isolated systemd verification/lifecycle including user manager and lingering remain separate gates.

S5.5a initial target attempt at 750dbb0 (owner-provided): Debian GNU/Linux 13, Python 3.13.5 x86_64, LXC and systemd PID 1 checks passed, host kernel 7.0.12-1-pve. Metadata collection stopped at systemd --version (command not found for ordinary account); likely executable search path, not missing init. Use systemctl --version for client version metadata without contacting the daemon. Package and install checks not reached; reference retest pending. No runtime, dependency or OS changes.

S5.5a owner-reported final success at debd80d: Debian 13 Python 3.13 LXC package and installation checks passed; no service started. The strict platform checks, cache-free pinned dependency installation (including KCP), 484-test source regression and actual isolated installation checks completed. Exact timing and native wheel-versus-source build route not provided. S5.5b adds --maintenance to deploy/check-target.sh: same platform guards, then existing real disposable --rollback-rotation and --uninstall scenarios with /usr/bin/python3, including their update checks, in separate mktemp workspaces. No new application code, pin changes, service starts or actual camera/cloud/SMTP activity. Target maintenance acceptance pending; systemd verification/lifecycle and lingering, SDK license clarification and isolated live validation remain open.

## S5.5b target maintenance acceptance

As the same non-root test account in the disposable Debian LXC, select the reviewed refactor commit and run:

```sh
bash deploy/check-target.sh --maintenance
```

This repeats the already verified real update/rollback/rotation and both uninstall scenarios on Debian 13 Python 3.13. The two scenarios use independent disposable workspaces; no live credentials, queues or images, no systemd changes. Both must succeed before the final S5.5b marker. On failure preserve the printed workspace for analysis. Do not bypass errors or change dependency pins. Actual systemd verification and lifecycle are a separate next step.

S5.5b owner-reported final success at d236c1d: Debian 13 Python 3.13 LXC maintenance checks passed, all prior real update/rollback/rotation/uninstall scenarios passed; no service started. S5.5c.1 adds --systemd-user target mode, reusing actual disposable install, verifies original generated user/system definitions and a local probe derivative with only ExecStart replaced. No actual camera worker, cloud, SMTP or real credentials. Runtime-only unique user unit, no enable/lingering changes; checks actual private venv/package, cwd, explicit secrets path, umask, NoNewPrivileges, unprivileged uid, manual restart, failure-triggered restart at real 60s delay, SIGINT stop and inactive success, cleanup on exit. User journal evidence independently verified or explicitly pending admin journal query (volatile/no user journal possible). Original production unit is not activated. User manager must already be accessible; administrator may provision user@UID.service inside disposable LXC, no lingering needed yet. No runtime or dependency changes; target execution pending. S5.5c.2 system service and S5.5c.3 lingering/reboot remain open.

## S5.5c.1 user-systemd lifecycle (local probe)

As the test account, ensure `XDG_RUNTIME_DIR=/run/user/$(id -u)` and a reachable user manager (`systemctl --user show-environment >/dev/null`). If using su from the container console, an administrator may start `user@UID.service` inside the disposable LXC, then set the runtime directory and bus address in the test account shell. Do not enable lingering yet. Run `bash deploy/check-target.sh --systemd-user`. This verifies the generated definitions and starts a unique runtime-only probe unit with exactly the generated service settings except ExecStart. It deliberately exits 42 once, allowing the actual 60-second automatic restart delay, and checks graceful SIGINT stop. The probe makes no network calls and uses no camera credentials. Unit cleanup runs on exit; no permanent unit installation or enablement. On failure retain the printed workspace; if cleanup failed stop the exact named probe before deleting the workspace. If the user journal is unavailable, run the exact printed journalctl query as root inside the LXC and verify the printed PID-specific events before marking journal acceptance complete. System manager lifecycle, lingering and reboot remain separate gates.

S5.5c.1 owner-reported final user systemd lifecycle success at 3b914b3; initial su session lacked user bus, administrator started user@1000.service and bus socket became available. Generated unit verification, actual start/manual restart/automatic failure restart/SIGINT stop and runtime unit cleanup passed. User journal evidence not separately supplied; still pending confirmation. S5.5c.2 adds non-root --systemd-system-prepare mode to retain a disposable installed workspace and derive a probe unit from actual generated system definition (only ExecStart replaced). Probe explicitly checks uid equals workspace owner, non-root. Administrator reviews/compares a known unit and performs temporary system-manager lifecycle separately; no root execution of checkout Python, no camera worker or enablement, no linger changes. Target execution pending; 484 existing tests unchanged.

## S5.5c.2 system-manager lifecycle (local probe)

Run `bash deploy/check-target.sh --systemd-system-prepare` as trailcam-test inside the disposable Debian LXC. This retains a private mktemp workspace on success; note its exact path. It contains the real installed venv, original generated system.service and system-probe.service (only ExecStart changed to local probe). No service starts in this step.

As administrator inside the test LXC only, construct a root-owned temporary unit with the exact reviewed service directives and probe ExecStart, compare it byte-for-byte against the prepared system-probe.service, then install only that unique unit under /run/systemd/system. Do not run scripts from the user-owned checkout as root. Verify with systemd-analyze, daemon-reload, check FragmentPath, start/restart, wait for probe-ready PID, create probe-fail as trailcam-test, verify NRestarts and a new PID after the actual 60-second delay, stop and verify SIGINT/Result=success. Verify S55C READY/FAIL/STOP in journalctl, then remove only the runtime unit and reload. No enablement. Confirm the installation state remains inert; remove the private workspace as the test account only after the service is stopped and its unit removed. Never delete a workspace used by an active service. User journal acceptance remains separate; report whether the earlier test printed the verified or pending journal marker.

S5.5c.1 / S5.5c.2 journal evidence (owner-provided, 2026-11-30, Debian 13 test LXC): S5.5c.1 user lifecycle completion at 3b914b3 now supplemented by all six journal records for ucon-s55c-ucon-install-check-NnQhmoRS.service under user@1000.service: READY 11731, STOP 11731, READY 11739, FAIL 11739, READY 11984, STOP 11984. S5.5c.1 fully accepted. S5.5c.2 preparation at 7c3ee72 reported successful, retained workspace /tmp/ucon-install-check.mmDemZdI; all six journal records for ucon-s55c-system-mmDemZdI.service: READY 12196, STOP 12196, READY 12207, FAIL 12207, READY 12454, STOP 12454. Both sequences were selected by journal UID 1000 in the same boot. Monotonic journal FAIL-to-next-READY intervals: user (10771665108332 - 10771605030116) us = 60.078216 s; system (10772036857634 - 10771976792159) us = 60.065475 s, consistent with RestartSec=60s. These are journal event intervals, not exact manager scheduling latency. System service lifecycle and journal demonstrated; final system acceptance marker, unchanged-installation checks and temporary system-unit cleanup still require confirmation. No camera worker started by the probes. Retain test workspace until closure; lingering/reboot test not yet authorized/executed. No runtime or dependency changes.

S5.5c.2 final acceptance confirmed by owner: MainPID=0, LoadState=not-found, runtime unit absent, original config/.env/install-info SHA-256 checks OK, data/media/logs empty; Linger=no, State=online. Combined with previous six journal records and restart interval 60.065475 s, the system service lifecycle and cleanup are fully accepted. S5.5c.1 also fully accepted including journal. S5.5c.3 next: prepare a fresh installed local-only probe in a persistent private home workspace (not /tmp, do not relocate a venv), enable only a unique generated user-probe unit, explicitly enable linger for the disposable test account, record pre-reboot boot ID, restart only the disposable LXC, inspect from root before any test-account login, require different boot ID, empty logind Sessions, Linger=yes, active user manager, matching fresh probe PID and current-boot journal READY. Stop/disable and remove only the test unit, restore Linger=no and verify unchanged config/empty data/media/logs before cleanup. No real camera service or credentials. No code or dependency changes; S5.5c.3 pending.

## S5.5c.3 lingering and reboot (local probe only)

Prepare a fresh disposable installation as trailcam-test using `TMPDIR` pointing to a new private directory under the test account's home and `bash deploy/check-target.sh --systemd-system-prepare`. The existing preparation mode retains the workspace; use its original generated `user.service` as the basis for a persistent user probe, replacing only ExecStart with the local `systemd_probe.py` invocation at the actual installation path. Do not move the venv or use /tmp for the reboot test. Verify the derived definition, select a unique unit name, and refuse existing unit names or files. The administrator enables lingering explicitly for the test account; enable the reviewed user unit without starting the camera application. Record boot ID, reboot only the disposable LXC, then use root console before logging in as the test account to verify new PID 1 start time and user-manager invocation ID (boot ID may also change), no interactive logind sessions for test account (manager-class sessions are allowed), active user manager and probe, matching PID/readiness and current-boot journal evidence. Use the existing user bus as the test account via runuser for manager queries, check sessions before and after. Cleanup: stop/disable/remove only the named probe, reload, restore original Linger=no, verify state and remove dedicated test workspaces as their owner after no service uses them. No production data, credentials, camera/cloud/SMTP calls or live L3 changes.

S5.5c.3 owner-provided automatic startup evidence (2026-11-30): persistent installed probe prepared at 1266308, lingering enabled, LXC reboot changed boot ID from b1bf62af-e4fe-491b-a01b-e5a88e9a018e to 24001cda-ac97-4720-850d-a9e5d0c264ef; PID 1 start time and user-manager InvocationID changed. Initial no-session assertion was too strict: logind State=lingering, Linger=yes, Sessions=c1, and c1 has Class=manager (not an interactive login). Corrected acceptance permits only manager-class sessions, checks them before and after user-manager queries. User manager active, probe enabled and active, Result=success, MainPID=182 matches readiness file, current-boot journal S55C READY 182 at 07:17:57 CET; automatic startup without interactive user login verified. Final stop/disable/unit removal, restoring Linger=no, state integrity and workspace cleanup still pending. No actual camera worker, no runtime or dependency changes. S5.6 live acceptance remains separate from local probe lifecycle.
