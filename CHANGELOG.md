# Changelog

## Unreleased

### Phase G decision

- Recorded the 2026-12-22 [Phase G publication and production decision](docs/RELEASE_ROADMAP.md#phase-g-publication-and-production-decision) for [#36](https://github.com/nocusham/ucon-trailcam-smtp/issues/36): publication stays on option 1 (public source with private local builds, no public release archive), and private single-route DL04 production use on Linux x86-64 is approved for [`2a3ecbbbf744`](https://github.com/nocusham/ucon-trailcam-smtp/commit/2a3ecbbbf7441afd36bb692e47be585af28f314f) after [74-hour Debian 13 LXC acceptance and reboot verification](docs/development/TEST_EVIDENCE.md#phase-g-dl04-lxc-acceptance-2026-12-19-to-2026-12-22). Later `main` features ([#57](https://github.com/nocusham/ucon-trailcam-smtp/pull/57), [#62](https://github.com/nocusham/ucon-trailcam-smtp/pull/62)) remain outside that approval.

### Named SMTP routes

- Added [multiple destinations per camera](docs/CONFIGURATION.md#camera-smtp) with one verified download, optional per-route footers, separate receipts, size holds, retries and fair dispatch. Each worker round gives each due destination at most one attempt.
- Added `--route` to the configured sender, `history --send` and offline `resolve`. Historical submission checks every selected route and shares one export.
- **New queue required.** Only `[[cameras.smtp_routes]]` and SQLite schema 2 are supported. Earlier development queues and programs are rejected without conversion. Retention preserves uncertainty and records mixed successes and expiry as `partial`. [Deployment boundary](deploy/README.md#dl04-migration)

### Dependency review

- Added `deploy/build-local.sh` for private DL04 installations from a trusted Git checkout. It writes a verified local ZIP and prints its SHA-256. Use the existing installer from the matching checkout to install dependencies separately.
- Updated the checkout recorder to dnspython 2.9.2. Install the updated `tools/requirements-capture.txt` in a dedicated test environment before new recordings. Runtime pins are unchanged.
- The optional dependency report now checks the pinned pip input, isolated native build versions and the separately resolved recorder dependency. See `docs/development/DEPENDENCY_REVIEW.md` in the checkout for evidence and hashes.

### Migration required

- The internal DL04 reader now handles automatic and historical originals without `p4p-camera-sdk`. Ucon/UBIA and KCP 0.1.6 remain required. [Set the native reader and camera time zone](docs/CONFIGURATION.md#dl04-reader-selection) before upgrading. Enabled profiles with an explicit or implicit SDK selection stop before network use. [Software rollback](deploy/README.md#dl04-migration) preserves current delivery evidence.
- The inventory and original probes now make one native read. See the [tool guide](tools/README.md) for historical comparison commands and offline recording review.
- Added [SDK-free regression and installation checks](docs/development/TEST_EVIDENCE.md#sdk-removal) after [step 9 acceptance](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#step-9-acceptance) on the previous build.

### Added

- Checkout-only read-only UBox diagnostic tool (`tools/ubox_probe.py`, outside the runtime wheel) supporting passive cloud activity polling (`--watch-activity`), opt-in `POST /api/user/qry/push/get_notifications` checks (`--check-push-notifications`), and SDK-free P4P/KCP readback matching UBox `1.1.372` semantics (quorum directory with per-slot IPv4 flags/ports, multi-relay wake waiting for `0x00421202` `P[16] > 0` and `P[56] == 2` with `--wake-rounds`, 16 s binding, `0x00421206` login `DeviceInfo` & `0x03c1` settings decoding, UID-prefix/`UBox_*` scrubbing, SD listing, opt-in verified downloads and measured reconnects). Completed [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32) static + live UBox verification confirming hardware/firmware parity (`XG-23-T-EU4G` `2447.0.19.24` and `WOLFANG WT08` `2420.0.19.24`, both `hw_pkg=149`, `raw_device_type=1`, `uconmode=0` = video, no automatic still mode in UBox `1.1.375`), passive zero-wake `latest_active_utc` advance on controlled PIR motion, measured 30 s reconnects, live `media_type=3` rejections and MD5-verified companion JPEG / MP4 transfers on both models, and the decision to target [#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33) (Revierwelt video-to-JPEG fallback) on top of [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phases 2–3 ([evidence](docs/development/TEST_EVIDENCE.md#xg-23-and-wt08-ubox-capture-and-event-intake-verification-2026-12-23)).
- Explicit SDK-free Ucon/UBox cloud provider abstraction (`src/ucon_trailcam_smtp/cloud_providers.py`) and `ucon-trailcam-smtp devices --provider {ucon,ubox}` (default `ucon`) with strict provider/credential isolation (`UCON_ACCOUNT`/`UCON_PASSWORD` vs. `UBOX_ACCOUNT`/`UBOX_PASSWORD`, empty placeholders added to `config/.env.example`), fail-closed `svcloc.api_dn` validation restricted to exact verified HTTPS portal hosts (`portal-uni.ubianet.com`, `portal-uni-acc.ubiam.com`; investigating additional regional portal hosts remains an open follow-up), numeric `online_state` support (0–999 integers, booleans rejected), redacted `disallowed_host` diagnostics, and `load_profiles`-compatible `--toml` templates (`enabled = false` with `#65 Phase 2 / #32` worker-pending notice). Verified offline (991/991 application tests + 25/25 XG-23 tests, `deploy/check-package.sh`, `SDK_ABSENT=OK`) and with an [operator live smoke test](docs/development/TEST_EVIDENCE.md#ubox-account-discovery-live-smoke-test-2026-12-23) against a separate UBox account (XEGA XG-23 + WOLFANG WT08, zero Ucon access) ([#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 1).
- Read-only native DL04 capture-mode readback (`CaptureMode`: `photo | video | unknown`) in the internal camera library (`src/ucon_trailcam_smtp/camera/dl04_relay.py`), parsed fail-closed from decoded 468-byte P4P login access replies (`0x00421206`, body offset `397` / packet offset `413` = `16`-byte header + `64`-byte login prefix + zero-based `DeviceInfo.uconmode` byte `333`: `1` = photo, `0` = video) observed across `binding`, `media` and `settings`. Exposed on `SessionEvidence`, `DL04Reader.capture_mode` and `tools.dl04_session`, with a redacted worker warning in `native_download.py` when `capture_mode=video` is detected without altering the download flow. Verified by a strictly read-only three-way live comparison (photo -> video -> photo restored) on DL04 firmware `2167.0.13.46` and 981/981 offline tests ([evidence](docs/development/TEST_EVIDENCE.md#dl04-capture-mode-readback-2026-12-23), [#34](https://github.com/nocusham/ucon-trailcam-smtp/issues/34)).
- A [`ucon-trailcam-smtp devices`](docs/SERVICE.md#account-camera-discovery) subcommand (and `trailcam_service.py devices`) to list Ucon account cameras and stable UIDs during initial setup without requiring `config.toml`, a SQLite queue, relay sessions or SMTP. Supports `--secrets-file`, interactive `stderr` credential prompts, `--tz` (default `Europe/Berlin`) and `--toml` schema-2 `[[cameras]]` templates with sanitized aliases and `enabled = false`. Strictly allowlisted and redacted; verified offline (974/974 tests) and with an [operator live smoke test](docs/development/TEST_EVIDENCE.md#cli-camera-discovery-live-smoke-test-2026-12-23) on Ubuntu 26.04.1 LTS / CPython 3.14.4 ([#60](https://github.com/nocusham/ucon-trailcam-smtp/issues/60), [#64](https://github.com/nocusham/ucon-trailcam-smtp/pull/64)).
- An optional [per-camera image footer](docs/IMAGE_FOOTER.md) for automatic, configured manual and historical mail. Its battery icon shows the photo event's charge. An antenna marks the latest observed UBIA signal code. The footer uses the camera clock zone unless overridden. Private receipts identify the rendered attachments. Existing configurations still send original JPEG bytes.
- [Per-camera DL04 reader configuration](docs/CONFIGURATION.md#dl04-reader-selection) for automatic downloads and historical exports. The native reader verifies one original per binding and uses the same durable download and mail records. [Limits and rollback](docs/SERVICE.md#dl04-downloads-and-rollback)
- An [isolated service check](docs/development/DL04_SERVICE.md) for either indexed motion sample, a [recorded three-cycle worker trial](docs/development/DL04_SERVICE.md#three-cycle-worker-trial) without SMTP, and [offline KCP feedback analysis](docs/development/DL04_MEASUREMENTS.md#compare-host-feedback).
- [Automatic private PCAP recording and comparable measurements](docs/development/DL04_MEASUREMENTS.md) for all six live DL04 checkout probes. Test runs require Linux, `pasta` and a separate test dependency. The installed worker starts no recorder.
- A [DL04 motion-original comparison](docs/development/DL04_ORIGINAL.md) for private testing. The [hardware run](docs/development/TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) verified one PIR original against the independent card copy and the SDK download in a separate session. The wide list narrowed eight other index differences to the status byte.
- A [DL04 SD-list comparison](docs/development/DL04_SD_INVENTORY.md) for private testing. The independent reader and the checkout SDK adapter handled a total reported only on the final page. The [paired DL04 run](docs/development/TEST_EVIDENCE.md#dl04-paired-sd-inventory-2026-12-13) confirmed reader agreement on all three pages and card agreement on all selected stills. The tool now reports aggregate field differences for other keys.
- [Automatic relay selection](docs/development/DL04_READ_SESSION.md#relay-selection) for the DL04 checkout tools. The default configuration needs only the account, password and camera UID. A diagnostic mode compares an existing private reference before each wake. Native logout now carries the complete session binding. [Offline verification](docs/development/TEST_EVIDENCE.md#dl04-relay-discovery-and-close-correlation-2026-12-13)
- A [guided DL04 field check](docs/development/DL04_READ_SESSION.md) with an offline rehearsal, broad motion windows and one Ucon login. The optional phone comparison starts after scripted account access ends. Private offline checks cover SD photos, logs, small databases and PCAPdroid timing. [Verification](docs/development/TEST_EVIDENCE.md#guided-dl04-field-checks-2026-12-13)
- An [opt-in DL04 readiness probe](docs/development/DL04_READ_SESSION.md) for private testing with an SDK-independent relay reader. The [field comparison](docs/development/TEST_EVIDENCE.md#dl04-field-comparison-2026-12-13) verified two reads, camera disconnects and reconnect after idle. Follow-up changes correct logout routing, distinguish two reply layouts and reconcile split SD timestamps, duplicate indexes and preview roles. Relay resource release remains unconfirmed.
- [Ucon account discovery](docs/INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) in the internal camera package, with account-specific authorization, explicit UID selection and [offline request comparisons](docs/development/TEST_EVIDENCE.md#ucon-account-discovery-2026-12-12).
- An [internal read-only camera interface](docs/INTERNAL_CAMERA_LIBRARY.md#read-only-interface) with [offline tests](docs/development/TEST_EVIDENCE.md#internal-camera-interface-2026-12-12) for two simulated readers.
- A namespaced runtime wheel, a development bundle and an installed `ucon-trailcam-smtp` entry point. Existing checkout wrappers keep their CLI roles.
- Private installation layout, User systemd and system service rendering, verified state and program backups, prepare/apply update, code rollback, managed rotation and both uninstall modes.
- Configurable SMTP pacing, original retries, telemetry, optional alerts, retention and an explicit historical export and delivery workflow.
- Offline resolution of automatic SMTP attempts by Message-ID, an SMTP size-hold state and a startup interlock with a verified recovery command for interrupted program replacement.

### Changed

- Automatic downloads [wait for cloud coverage](docs/SERVICE.md#dl04-downloads-and-rollback) before reserving recent originals. New automatic downloads normally need another successful poll before submission. Automatic and historical senders recheck competing photo identities before reserving mail.
- Photo emails now start with the running version and show readable capture times, camera and image details, attachment MD5, event battery level and the last available signal observation. Set the top-level `timezone` to change the default `Europe/Berlin` in the subject and body. [Photo email configuration](docs/CONFIGURATION.md#photo-email-time-zone)
- Deployment uses a single owner-selected, unprivileged Linux installation. Current configuration and credential paths are documented separately from checkout paths.
- Automatic processing and local retention use distinct evidence and age rules. Historical acceptance has its own delivery receipts.
- Automatic, historical and standalone queue image delivery default to a 10 MiB (10,485,760-byte) limit for the complete serialized SMTP message. Camera routes and the standalone queue sender accept explicit overrides. A smaller advertised SMTP `SIZE` also applies. [SMTP size policy](docs/RELEASE_ROADMAP.md#default-smtp-message-size)

### Fixed

- Synthetic retention fixtures now work under a restrictive or group-writable umask without weakening runtime ownership checks.
- Retry logging reports persisted allowlisted outcomes after the read finishes.
- Grouped SMTP splits messages at the route limit. When the serialized message for an individual original exceeds the limit, the queue preserves the original and can proceed with later events.

### Removed

- Fixed-path privileged deployment and pointer-based release switching from the superseded prototype. Historical checkpoints remain available in the [evidence index](docs/development/TEST_EVIDENCE.md).

### Security

- Added file ownership and archive checks, secret-safe diagnostics and conservative handling of unknown image SMTP outcomes.
- Phase A updated Pillow to 13.0.0, narrowed the image decoders used by each entry point and enforced verified TLS for private SMTP credentials. [Phase A findings](docs/RELEASE_ROADMAP.md#phase-a-findings)

### Documentation

- Established phases A–G in the release roadmap and consolidated the configuration, service and deployment references in the approved Phase B documentation. Archived the prior decisions and verification scope.
- Documented the [ten-step plan for an internal camera library](docs/INTERNAL_CAMERA_LIBRARY.md) for private DL04 use.

### Tests

- Owner evidence records S1–S5.5 acceptance. The independent Phase A regression ran 484 tests on Python 3.13.5 and 3.14.4. The scopes and provenance of the results are in [verification and production readiness](docs/PRODUCTION_READINESS.md).
- The Phase A corrections merged in PR #2 passed 516/516 tests on each interpreter, along with package, disposable installation and controlled recovery checks. [Phase A evidence](docs/development/TEST_EVIDENCE.md#phase-a-offline-remediation)
- Phase C verified the startup interlock and recovery in a Debian 13 LXC User systemd manager. The standalone Revierwelt probe confirmed SMTP acceptance and portal import for test JPEGs. The [December 7 test on port 5465](docs/development/TEST_EVIDENCE.md#revierwelt-smtp-certificate-verification-2026-12-07) failed certificate verification before authentication. [Phase C evidence](docs/development/TEST_EVIDENCE.md#debian-lxc-user-systemd) · [SMTP import evidence](docs/development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02)
- Offline SMTP tests cover the exact serialized 10 MiB boundary, route and CLI overrides, a smaller advertised server limit, size holds and grouped and historical sending. [Offline verification](docs/RELEASE_ROADMAP.md#default-smtp-message-size)
- The owner [closed L3](docs/development/TEST_EVIDENCE.md#l3-post-minimum-evidence-2026-12-04) on December 4 with one outstanding original and the recorded evidence limitations.
- On December 12, candidate `869f3a33fd2f` delivered one DL04 original to a [TLS inbox](docs/development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) without a duplicate after restart. A separate DL04 original reached the [Revierwelt portal](docs/development/TEST_EVIDENCE.md#revierwelt-dl04-live-delivery-2026-12-12) over plain SMTP on port 5025.
- The [photo email changes](docs/development/TEST_EVIDENCE.md#photo-email-regression-2026-12-12) passed 541 application tests on Python 3.12. The [separate XG-23 suite](docs/development/TEST_EVIDENCE.md#xg-23-offline-suite-2026-12-12) passed 25 synthetic tests on both Python 3.12.16 and 3.13.5 without the SDK or network access.
