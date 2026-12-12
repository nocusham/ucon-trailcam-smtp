# Verification and production readiness

Historical technical acceptance covers S1–S5.5. Each row describes the tested setup and its scope. The release roadmap records approval status. [S1–S5.5 acceptance commit](https://github.com/nocusham/ucon-trailcam-smtp/commit/e29b269514fc10cd7880d9269076250daadc5ea4) · [Release roadmap](RELEASE_ROADMAP.md)

## Verification scope

| Evidence | Environment | Verified scope and limit |
| --- | --- | --- |
| S1–S5.1 · owner reports | Ubuntu, CPython 3.14.4 | 484-test regression and disposable installation with maintenance-entry checks. The separate Ubuntu S5.1 package final marker was not supplied. |
| S5.2–S5.4 · owner reports | Reference test environment | Actual update, code rollback with current receipts preserved, three-generation automatic backup rotation, keep-data uninstall and complete purge. Fixtures used synthetic state. |
| S5.5a/b · owner reports | Unprivileged Debian 13 x86-64 Proxmox LXC, CPython 3.13.5 | Confirmed full package check, pinned dependencies including KCP, full regression, installation and disposable maintenance. |
| S5.5c · owner reports | Same disposable LXC | User systemd and system service lifecycle, failure restart and journal. Lingering startup after reboot, graceful stop, integrity and cleanup. Tests ran local probe processes. |
| Phase A · independent audit | Debian 13.7, CPython 3.13.5 and 3.14.4 | 484/484 on both interpreters at `a26bb7f0296b022250a04a2179f9ab6b2fb6ee65`. Separate 3.13.5 builds and disposable install/update/rollback/purge checks passed. Application live behavior, systemd lifecycle and hard interruptions remained outside the audit execution. |
| Phase B · documentation verification | Isolated Debian 13, CPython 3.13.5 | On the Phase B review candidate, 484/484 regression tests passed during package verification. A separate disposable installation also passed, including unit rendering. |
| Phase A · merged corrections | Debian 13 x86-64, CPython 3.13.5 and 3.14.4 | 516/516 tests, `pip check`, development bundle and disposable install on both interpreters. Controlled interruption, recovery, update and rollback passed with synthetic state on 3.13.5. Systemd coverage for this source tree was unit rendering. [Phase A evidence](development/TEST_EVIDENCE.md#phase-a-offline-remediation) |
| Phase C · local operator checks | Isolated Debian 13.7 x86-64, CPython 3.13.5 | 516/516 tests, fresh install, foreground interlock, update, rollback, rotation and interrupted recovery passed. [Local evidence](development/TEST_EVIDENCE.md#phase-c-operator-verification) |
| Phase C · owner-reported target check | Disposable Debian 13 x86-64 Proxmox LXC, CPython 3.13.5, User systemd 257.13 | Fresh install and unit verification passed. A local probe was blocked with either maintenance marker and after a controlled interruption during program replacement. After recovery the probe started again, SQLite and media digests matched, and the temporary unit was removed. [Target evidence](development/TEST_EVIDENCE.md#debian-lxc-user-systemd) |
| Revierwelt · standalone SMTP import | Isolated Linux test LXC, Python 3.13 | Both synthetic JPEGs reached the test device in the portal. The test used plain SMTP on the documented port 5025. The diagnostic send on the forum-reported port 5465 used implicit TLS 1.3 with certificate and hostname verification disabled. [SMTP import evidence](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02) |
| XEGA XG-23 · standalone read probe | Owner's XG-23-T-EU4G with firmware 2447.0.19.24, dedicated UBox account, UBox Android 1.1.372 | Complete SD lists, byte-verified MP4 and companion-JPEG reads, two controlled SD events and successful reconnects at the tested gaps. Automatic still capture, a reliable minimum reconnect interval and continuous event intake remain open. [XG-23 follow-up](development/XG23_UBOX_FOLLOWUP.md) · [Later compatibility checks](development/XG23_UBOX_COMPATIBILITY.md) |
| Phase F · owner-reported DL04 live check | Private Linux test installation, candidate `869f3a33fd2f` | One original JPEG arrived at the TLS test inbox with a matching SHA-256. Restart on the same queue produced zero new SMTP attempts and zero duplicate messages. [S5.6 live evidence](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) |
| Revierwelt · owner-reported DL04 live delivery | Private Linux test installation, candidate `869f3a33fd2f` | One original JPEG reached the Revierwelt portal through the bridge over plain SMTP on port 5025. The accepted receipt matched the portal entry by capture time and JPEG metadata. [Live delivery evidence](development/TEST_EVIDENCE.md#revierwelt-dl04-live-delivery-2026-12-12) |
| Photo email · PR #40 | Python 3.12, `07b146eac623` | 541/541 application tests passed offline. The installed wheel preserved attachment bytes and displayed the configured time zone in a synthetic message. [Regression evidence](development/TEST_EVIDENCE.md#photo-email-regression-2026-12-12) |
| XEGA XG-23 · separate offline suite | Debian 13 x86-64, CPython 3.12.16 and 3.13.5, `519da015361d` | 25/25 synthetic tests passed on each interpreter without network access or the SDK. No live camera or SMTP session was involved. [Offline evidence](development/TEST_EVIDENCE.md#xg-23-offline-suite-2026-12-12) |
| Internal camera interface · step 2 of #41 | Debian 13 x86-64, CPython 3.12.16 and 3.13.5, `8abb62e377bf` | 51/51 tests passed without the SDK, including two simulated readers. The full 592-test application suite passed with the pinned SDK. Real account access and camera sessions remain open. [Offline evidence](development/TEST_EVIDENCE.md#internal-camera-interface-2026-12-12) |

[Detailed verification milestones and source links](development/TEST_EVIDENCE.md)

## Capability status

| Status | Scope |
| --- | --- |
| Implemented and verified offline | Per-camera queue and failure isolation, automatic and historical SMTP resolution by Message-ID, the 10 MiB SMTP message default, TLS modes, alarm handling, retry and pacing, retention, installation, backup, update, interrupted-program recovery, code rollback, rotation, uninstall and unit rendering. [SMTP size policy](RELEASE_ROADMAP.md#default-smtp-message-size) |
| Implemented with representative live evidence | Selected DEATTI DL04 event discovery, matching, SD originals and single-recipient SMTP on historical reference runs and the S5.6 single-original candidate. The December 12 tests cover a TLS inbox and direct Revierwelt portal delivery on their recorded routes. |
| Implemented with open behavior or scope | UBIA event completeness, relay behavior across models and during peer changes, grouped live SMTP and maintenance recovery after physical power loss. [Phase A findings](RELEASE_ROADMAP.md#phase-a-findings) |
| Planned or deferred | [SDK replacement in the service](INTERNAL_CAMERA_LIBRARY.md), XG-23 integration, validation of additional models, the Revierwelt video-to-JPEG fallback and the optional image footer. |
| Superseded | Fixed-path privileged deployment and release switching from the [earlier prototype](https://github.com/nocusham/ucon-trailcam-smtp/tree/c89506433d6aab9b830acf655af2a65190ed335e). The current architecture uses one private installation per user-selected target. |

The evidence for normal maintenance does not imply a recovery guarantee after power loss. Acceptance by an SMTP server also does not establish inbox delivery. A production decision requires completion of the documented live, licensing and release gates.
