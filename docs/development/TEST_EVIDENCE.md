# Verification evidence

This index records verification checkpoints and their source commits. Capture dates, counts and limitations belong to the recorded runs. The readiness matrix and roadmap track current decisions. [Readiness matrix](../PRODUCTION_READINESS.md) · [Release roadmap](../RELEASE_ROADMAP.md)

## Step 9 acceptance

The owner [accepted the single-image trial](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#step-9-acceptance) on [`b38f3aff167e`](https://github.com/nocusham/ucon-trailcam-smtp/commit/b38f3aff167e224d6ac80de02eb1dac1513be631) before the SDK was removed. The native reader used the configured camera clock zone and SMTP over immediate TLS. The SDK was installed. The [historical plan](DL04_STEP_9.md) records the limits.

| Phase | Cycles | Original reads | Image submissions | Matching new inbox messages |
| --- | ---: | ---: | ---: | ---: |
| Pilot | 11 | 1 | 1 | 1 |
| Endurance | 121 | 3 | 3 | 3 |
| Restart on the endurance queue | 3 | 0 | 0 | 0 |

All three processes exited successfully and all three private captures passed review. Each Message-ID and the SHA-256 of each decoded JPEG matched the corresponding receipt and original. Restart preserved the three endurance receipts, their identifiers and the last SMTP attempt time. The owner confirmed no extra mail. Alerts and recovery were simulated. This sample cannot establish complete PIR detection, packet loss, carrier billing or remote relay release.

## SDK removal

**Step 10 · 2026-12-18.** The [previous program](https://github.com/nocusham/ucon-trailcam-smtp/commit/a60ed3386e98eb07239f3084b5e2825a57a34fbc) passed 284 tests in the 14 native suites on CPython 3.12.16 without the SDK. Full discovery reported 15 modules that could not load due to the missing SDK. Importing `cloud_api` also failed. In a separate environment with the former dependency, 54 [synthetic comparison tests](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests) passed. The candidate replaces SDK-only checks with [fixed account](../../tests/test_account_requests.py) and [wire vectors](../../tests/test_dl04_vectors.py), native behavior tests and [dependency checks](../../tests/test_dependency_boundaries.py). The suite count changed with the retirement of the adapters.

[Candidate `b090efc1cfb5`](https://github.com/nocusham/ucon-trailcam-smtp/commit/b090efc1cfb5c6ed06718f22f677acdb503daadb) on Debian 13 x86-64, unprivileged user. Each source run used its own fresh virtual environment with inherited packages disabled and no installed application wheel. External socket access was blocked during these runs. The UDP loopback test retained both directions of the synthetic payload trace privately outside the checkout. The research suite remains separate from the wheel.

| CPython | Full application discovery | Separate XG-23 suite | `pip check` | SDK module and distribution |
| --- | ---: | ---: | --- | --- |
| 3.12.16 | 908/908 | 25/25 | Passed | Both absent |
| 3.13.5 | 908/908 | 25/25 | Passed | Both absent |
| 3.14.4 | 908/908 | 25/25 | Passed | Both absent |

[Installation and maintenance commands](../../tests/README.md#installation-and-maintenance) used committed sources, CPython 3.12.16, separate temporary targets and synthetic state. Dependency setup can fetch packages. No Ucon, camera or real SMTP session was used.

| Check | Result |
| --- | --- |
| Wheel and development ZIP | 54 runtime Python files, dependency metadata matching the project and the license. The ZIP manifest verified 12 payload files without dependency wheels. The package check repeated all 908 tests. |
| Clean installation | Verified import locations, 53 submodules, CLI help, dependency checks and SDK absence outside the checkout. [Installed worker and history](../../tests/s56_installed_check.py) performed one direct historical read and one automatic read. A later historical export reused the local file. The decoded attachment matched. Restart kept one acceptance, the same Message-ID and pacing timestamp, with no extra read or mail. |
| Upgrade from `a60ed3386e98` | Prepare refused the old implicit reader and preserved active files. The fixture explicitly set the native reader and camera zone, then passed both checks. Unit tests also cover explicit SDK selection, missing or invalid zones, disabled profiles and offline resolution. |
| Apply, rollback, apply again and rollback again | [Program exchange checks](../../deploy/check_update_fixture.py) verified the SDK only in the old environments. Five accepted deliveries, one uncertain submission created after the first apply and one pending retry survived in the current database. Checks covered identifiers, delivery holds, retry timing, SMTP pacing and media. Rotation retained three sealed groups and protected manual and incomplete backups. No service started. |

The [migration procedure](../../deploy/README.md#dl04-migration) keeps the current queue and originals on a program rollback. Rebuilding the old program can still require the SDK. The [live follow-up](#sdk-free-dl04-live-check) used the merged sources. The [dependency review](DEPENDENCY_REVIEW.md) covers private source builds with separately installed dependencies. A complete native build lock remains open. Release and production use require a separate [decision](https://github.com/nocusham/ucon-trailcam-smtp/issues/36).

## SDK-free DL04 live check

**2026-12-18 · Operator report after [#54](https://github.com/nocusham/ucon-trailcam-smtp/pull/54).** The operator tested the unchanged application sources from [`c965881813bc`](https://github.com/nocusham/ucon-trailcam-smtp/commit/c965881813bc6561963ae7a4135b863bf89ffe6c) in a separate Linux x86-64 checkout on CPython 3.14.4. The worker used KCP 0.1.6. The recorder used dnspython 2.9.2. The camera SDK module and distribution were both absent. Dependency checks, 125 offline tests including five short-trial cases, host and namespace checks and two separate recorded DNS probes passed.

The [standard trial](DL04_TRIAL.md) restarts from three endurance receipts. For this check only, two local test tools allowed a restart from one pilot receipt after a matching mailbox export. The worker used a dedicated queue with alerts disabled and one test destination over immediate TLS.

| Phase | Cycles | Wake sequences | Original reads | Image submissions | New matching emails |
| --- | ---: | ---: | ---: | ---: | ---: |
| Pilot | 11 | 1 | 1 | 1 | 1 |
| Restart on the same queue | 3 | 0 | 0 | 0 | 0 |

One controlled movement produced one cloud event. The operator exported the received message after the pilot. The local check matched its Message-ID to the receipt and the SHA-256 of its decoded JPEG to the downloaded original. The worker reported `unverified` before this separate inbox check.

Restart preserved the receipt, Message-ID and last SMTP attempt time. The operator confirmed one matching email in total and no additional mail after restart. Both worker captures passed review. For the pilot, directory and relay datagram and byte counts matched the socket counters. The restart capture showed no directory, relay or SMTP traffic. Both processes and the final check exited successfully.

This run verifies one automatic delivery and an idle restart. The [four earlier deliveries](#step-9-acceptance) used the native reader with the SDK installed. The short check did not exercise grouped mail, alerts, direct historical retrieval or sustained operation. It cannot establish complete event detection, packet loss, remote relay release or carrier billing. Release and production decisions remain in [#36](https://github.com/nocusham/ucon-trailcam-smtp/issues/36).

## Private source installation

**2026-12-18 · Phase D.** The [local builder](../../deploy/build-local.sh) and [disposable installation check](../../deploy/check-install.sh) ran on Debian 13 x86-64 with CPython 3.12.16, 3.13.5 and 3.14.4. Each run built a project wheel from a committed export, verified the development ZIP with 12 payload files and installed dependencies separately. The SDK was absent. The installer preserved the verified archive and passed fresh-state inspection. The checks also covered paths with spaces, refusal to overwrite a ZIP or dangling symlink, incorrect digests and existing installation targets. The installed service test used synthetic peers. The [SDK-free camera test](#sdk-free-dl04-live-check) used a separate checkout.

## Optional image footer acceptance (2026-12-21)

**[PR #57](https://github.com/nocusham/ucon-trailcam-smtp/pull/57) · [Completed issue #35](https://github.com/nocusham/ucon-trailcam-smtp/issues/35).** Verified on [`5545908932d2`](https://github.com/nocusham/ucon-trailcam-smtp/commit/5545908932d2745305fae413f26780e4693f07ed) (merged to `main` at [`81bfebf81964`](https://github.com/nocusham/ucon-trailcam-smtp/commit/81bfebf81964abef1d187aec80e0dbccf8fa8993)) on Linux x86-64 with CPython 3.12.16 and Pillow 13.0.0. Runtime dependency pins and the SQLite schema remained unchanged.

| Check | Result and scope |
| --- | --- |
| Offline package and tests | `deploy/check-package.sh` passed with 937/937 application tests, wheel and development bundle checks, installed CLI verification and SDK absence. All 25 separate XG-23 tests passed. A 150-test subset passed with system font access and IP sockets blocked. |
| Visual review | The operator approved synthetic light and dark examples at 640 × 480 and 5120 × 2880, including a 64-character alias. The full scene stayed visible, both icons and readings rendered without clipping, and `0%` / signal code `0` remained distinct from `-`. |
| Private TLS inbox | Exactly one message arrived with one JPEG under its original filename. The decoded attachment matched the delivery-copy SHA-256 and the stored original matched its download receipt. Dimensions, byte count, attachment MD5, `BAT`, `SIG` and the separate signal observation time matched the mail body. |
| Revierwelt import | One synthetic JPEG sent to the dedicated test device on port 5025 produced one portal entry. The scaled preview retained all four corner markers, the lower image edge and a legible footer with both icons and readings. |

Both network captures passed offline review after accounting for early network setup, each showing one bidirectional SMTP connection with a recorded end. These checks used synthetic images with no live camera session and left production acceptance unchanged. [Image footer design](../IMAGE_FOOTER.md)

## Phase G DL04 LXC acceptance (2026-12-19 to 2026-12-22)

**[Phase G decision](../RELEASE_ROADMAP.md#phase-g-publication-and-production-decision) · [#36](https://github.com/nocusham/ucon-trailcam-smtp/issues/36).** The operator ran a fresh private source build of [`2a3ecbbbf744`](https://github.com/nocusham/ucon-trailcam-smtp/commit/2a3ecbbbf7441afd36bb692e47be585af28f314f) (merge of [#55](https://github.com/nocusham/ucon-trailcam-smtp/pull/55), Git tree `f24e0820dc18823138ab22dedd49d9c81d9bd75e`) under a dedicated unprivileged account inside an unprivileged Debian 13 (`trixie`) x86-64 Proxmox LXC (glibc 2.41, CPython 3.13.5, `systemd` as PID 1, NTP synchronized, `Europe/Berlin` time zone data). This single-route schema-1 candidate precedes the later image-footer ([#57](https://github.com/nocusham/ucon-trailcam-smtp/pull/57)) and schema-2 named-route ([#62](https://github.com/nocusham/ucon-trailcam-smtp/pull/62)) changes on `main`.

- **Target build and installation (`2026-12-19`):** `deploy/check-package.sh` passed 914/914 application tests, wheel and bundle verification, `SDK_ABSENT=OK`, and OSV checks (`13` package inputs including the `kcp` 0.1.6 manylinux wheel, `0` isolated native build inputs, `1` capture input, `0` OSV findings). `deploy/build-local.sh` built `ucon_trailcam_smtp-0.0.0.dev0-py3-none-any.whl` (SHA-256 `7aa8c02a4d664c43306cd874e3f1d2918265347c61b0485d9759cfc836a31be7`) and the 12-file development ZIP (SHA-256 `5527b6d17c76bf0ed0653beba4210dd2f7286edcd7d347316f37b69e15fd7591`). `install.sh`, `inspect-fresh`, `deploy/config_compatibility.py`, offline alert validation and `systemd-analyze --user verify` passed with `0700`/`0600` private permissions and the SDK absent.
- **Operating profile:** One outdoor DEATTI DL04 confirmed in photo mode, `reader = "native"`, `camera_timezone = "Europe/Berlin"`, top-level `timezone = "Europe/Berlin"`, `mode = "single"`, `limit = 1`, default retention (`enabled = true`, `sent_image_hours = 24`, remaining windows 90 days, `incomplete_days = 7`), User systemd (`--loop --interval 60 --download --send --send-alerts`) with lingering enabled, and an independent certificate-verified STARTTLS alert mailbox.

| Stage | Window and route | Verified outcome |
| --- | --- | --- |
| Alert single test (`2026-12-19`) | Authorized `health_alerts --send-test` over independent STARTTLS route | 1 alert test message accepted by SMTP and confirmed in the private alert inbox. |
| Stage 1 · TLS mailbox and controlled restart (`2026-12-19`) | Installed User systemd service on private STARTTLS route (port 587, `single`, `limit = 1`), followed by `systemctl --user restart`, three idle poll cycles and graceful stop (`Result=success`) | 1 DL04 original (`5120 × 2880`, 251,865 bytes) delivered and confirmed in the private TLS inbox. Restart preserved the delivery receipt and `smtp_pacing` unchanged with 0 new deliveries, 0 `uncertain` rows, 0 health incidents and no duplicate email. |
| Stage 2 · 72-hour Revierwelt run (`2026-12-19` to `2026-12-22`) | Same installation switched to documented plain SMTP route (`smtp.revierwelt.de`, port 5025, `single`, `limit = 1`) with User systemd enabled and lingering active; 74.01 h continuous uptime before reboot | Single worker process ran 74.01 h continuously (`NRestarts=0`). Reached 17/17 `sent` events and verified originals (`1` STARTTLS + `16` Revierwelt), 0 open/uncertain deliveries, 0 download failures (`max_failures=0`), 0 health incidents, 0 unexpected alert emails, 298 telemetry history rows and `PRAGMA quick_check = ok`. Retention removed 14 accepted originals (`5,488,141` bytes) after 24 h and retained 3 recent originals (`14 + 3 = 17`). Operator confirmed all 16 Revierwelt images arrived. |
| Stage 3 · LXC reboot check (`2026-12-22`, 74.20 h total) | Full LXC reboot with lingering enabled and no manual service start; read-only inspection after ~5 minutes of post-reboot polling | User systemd started the worker automatically at boot with a new PID (`NRestarts=0`, active polling). One additional photo delivered just before reboot brought totals to 18/18 `sent` events (`1` STARTTLS + `17` Revierwelt), 14 cleaned up + 4 local (`14 + 4 = 18`), 300 telemetry history rows, 0 open/uncertain deliveries, 0 download failures and 0 duplicate deliveries after reboot. |

This run verifies sustained SDK-free single-route DL04 operation, 24-hour retention cleanup, independent STARTTLS alert delivery, and User systemd restart and reboot recovery for `2a3ecbbbf744` on Debian 13 x86-64. Known boundaries remain: UBIA event completeness (A-005), unconfirmed remote relay release, packet loss and carrier billing, runtime dependency resolution without offline hash locking (A-013), and no recovery guarantee after hard power loss. The test LXC remains a test environment; private production host details stay outside repository documentation.

## CLI camera discovery live smoke test (2026-12-23)

**[PR #64](https://github.com/nocusham/ucon-trailcam-smtp/pull/64) · [Completed issue #60](https://github.com/nocusham/ucon-trailcam-smtp/issues/60).** Verified at [`85d8b77278c1`](https://github.com/nocusham/ucon-trailcam-smtp/commit/85d8b77278c16c767eb06949dbf8812d8c127694). Runtime dependency pins and SQLite schema 2 remained unchanged.

| Check | Environment | Result and scope |
| --- | --- | --- |
| Offline package and regression | Linux x86-64, CPython 3.12.16 | `deploy/check-package.sh` passed with 974/974 application tests, 58-file wheel verification, development bundle verification, isolated imports, installed CLI `--help` checks and SDK absence. Mocked cloud tests covered allowlisting, redaction, error handling, interactive `stderr` prompts, credential guards and schema-2 `--toml` validation. |
| Disposable private source install | Ubuntu 26.04.1 LTS x86-64, CPython 3.14.4 (`httpx` 0.28.1, `kcp` 0.1.6, `ucon-trailcam-smtp` 0.0.0.dev0, SDK absent) | Built and installed with `deploy/build-local.sh`, `install.sh` and `inspect-fresh` without configuring `config.toml` or initializing a queue database. |
| Interactive credential prompt and live discovery | Same disposable installation against a private Ucon DL04 account (all other clients stopped) | `ucon-trailcam-smtp devices --secrets-file "$INSTALL/config/.env"` with an empty `config/.env` prompted for account and hidden password, returned 1 DL04 camera with matching name, matching stable UID and live telemetry (`online=2`, `battery=100%`, `signal=4`, `last_active` in `Europe/Berlin`), plus single-client and privacy reminders. |
| File-backed `--secrets-file` and `--tz UTC` | Same installation after populating mode-`0600` `config/.env` | Returned the same allowlisted camera entry without prompting; `--tz UTC` converted `last_active` from `CET` to `UTC`. |
| Schema-2 `--toml` validation and side-effect check | Same installation | `--toml` wrote reminders only to `stderr` and clean TOML to `stdout`, validated via both `tomllib.loads` and `camera_smtp.load_profiles` (`TOML_OK cameras=1 enabled=[False] routes=[1]`). `$INSTALL/data` remained empty (`0700`, no SQLite database created), and no credentials, `device_pwd`, tokens or raw API payloads appeared in output. |

This smoke test verifies live Ucon account discovery and schema-2 template generation without relay sessions, camera wakes, SMTP or database writes. It covers the Ucon account endpoint only (not UBox) and leaves the approved Phase G production baseline (`2a3ecbbbf744`) and separate multi-route acceptance ([#56](https://github.com/nocusham/ucon-trailcam-smtp/issues/56)) unchanged. [Account camera discovery](../SERVICE.md#account-camera-discovery)

## DL04 capture-mode readback (2026-12-23)

**[Issue #34](https://github.com/nocusham/ucon-trailcam-smtp/issues/34).** Strictly read-only three-way live comparison on the reference DEATTI DL04 (H4) running firmware `2167.0.13.46`, followed by native readback implementation and offline verification. No write command (no IOCTRL `74`) was sent from code; capture mode was toggled manually in Ucon Android between three fresh authenticated read-only sessions with all other account clients stopped. Runtime dependency pins and SQLite schema 2 remained unchanged.

| Run | Ucon mode confirmed before session | Observed UDP/RDT responses | `0x00421206` body offset `397` / packet offset `413` | `961` (368 B) byte `333` | Close and local socket |
| --- | --- | --- | ---: | ---: | --- |
| A | Picture (photo) | `0x00421406` (36 B, `binding`), `0x00421206` (468 B / 452 B body, `media`), `961` (368 B, `settings`, ACKed) | `1` | `0` | 52 B reply (`status_zero=true`), `local_closed=true` |
| B | Video | Same sequence (`0x00421406` in `binding`, `0x00421206` in `media`, `961` in `settings`) | `0` | `0` | 52 B reply (`status_zero=true`), `local_closed=true` |
| C | Picture (restored) | Same sequence (`0x00421406` in `binding`, `0x00421206` in `media`, `961` in `settings`) | `1` | `0` | 52 B reply (`status_zero=true`), `local_closed=true` |

- **Three-way sanitized offline diff (`A == C != B`):** Exactly **one** byte across all observed UDP replies (`0x00421206` 452-byte body, `0x00421406` 20-byte body), RDT control frames (`961` 368-byte body) and 31 non-sensitive cloud `device_list` scalar fields correlated deterministically with capture mode: decoded `0x00421206` body offset `397` (decoded packet offset `413` = 16-byte P4P envelope header + 64-byte login prefix + zero-based byte `333` of the 388-byte `DeviceInfo` buffer, reconciling [the Ucon 2.0.13 APK analysis](UBOX_UCON_APP_ANALYSIS.md#dl04-capture-mode-readback)).
- **Other observed sources:** `0x00421206` also had 14 per-session unstable bytes (`A != C`); `0x00421406` had 8 unstable bytes and 0 mode-correlated bytes; `961` had 1 unstable byte and 0 mode-correlated bytes; no RDT reply to `8474` (`COMPANION`) appeared during `settings` or a 1-second read-only settle window; all 31 inspected cloud scalar fields showed 0 mode-correlated fields (with `dynamic_info.latest_active_utc` varying between runs).
- **Packet ordering and restoration:** In all three live runs, the 468-byte `0x00421206` access reply arrived during `media` (after the 36-byte compact alive reply `0x00421406` completed `_bind()`). Picture mode was restored and verified (`val_C = 1`, matching `val_A = 1`) before closing the diagnostic window, and the temporary Stage-1 comparison probe was removed before opening the PR.
- **Native implementation and offline verification (Linux x86-64, CPython 3.12.16):** [`dl04_relay.py`](../../src/ucon_trailcam_smtp/camera/dl04_relay.py) observes `0x00421206` during `binding`, `media` and `settings`, parses `CaptureMode` (`photo | video | unknown`) fail-closed via `parse_capture_mode()` (latching `unknown` on malformed, unknown or conflicting replies without exposing raw bytes), records it on `SessionEvidence` / `DL04Reader.capture_mode`, exposes it in `tools.dl04_session`, and logs a redacted worker warning in [`native_download.py`](../../src/ucon_trailcam_smtp/native_download.py) when `capture_mode=video` is detected without altering the download flow. `deploy/check-package.sh` passed with 981/981 application tests, wheel/bundle verification and `SDK_ABSENT=OK`, alongside 25/25 separate XG-23 offline tests.

This verification establishes read-only DL04 capture-mode readback on firmware `2167.0.13.46`. Applicability to other firmwares or camera models remains separate, remote relay release remains unconfirmed, and the approved Phase G production baseline (`2a3ecbbbf744`) stays unchanged. [Internal camera library](../INTERNAL_CAMERA_LIBRARY.md#dl04-read-only-session)

## UBox account discovery live smoke test (2026-12-23)

**[Issue #65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) · Phase 1.** Verified at [`223c6695c2fc`](https://github.com/nocusham/ucon-trailcam-smtp/commit/223c6695c2fce73ad11933fe703b7586bfd261e5) against a separate UBox account (XEGA XG-23 and WOLFANG WT08; UBox app closed; zero access to the Ucon DL04 account). Runtime dependency pins and SQLite schema 2 remained unchanged.

| Check | Environment | Result and scope |
| --- | --- | --- |
| Offline package and regression | Linux x86-64, CPython 3.12.16 | `deploy/check-package.sh` passed with 991/991 application tests, 59-file wheel verification, 12-file development bundle verification, isolated imports (58 modules), installed CLI `--help` checks and `SDK_ABSENT=OK`, alongside 25/25 separate XG-23 offline tests. Mocked cloud tests covered explicit Ucon/UBox isolation, exact `svcloc.api_dn` host allowlisting, numeric `online_state`, redaction, interactive `stderr` prompts, credential guards and schema-2 `--toml` validation. |
| Live `svcloc.api_dn` schema finding | Disposable Ubuntu Linux x86-64 VM, CPython 3.14 | An initial run at `0998a4b22c20` confirmed fail-closed rejection (`stage=login category=disallowed_host`) before sending the auth token because live UBox login returned `svcloc.api_dn` with an `https://` prefix (`https://portal-uni-acc.ubiam.com`, `login_node` non-EU). `validate_api_origin()` in `cloud_providers.py` was refined to accept exact `https://<host>` or bare `<host>` against the exact verified portal hosts (`portal-uni.ubianet.com`, `portal-uni-acc.ubiam.com`) while rejecting `http://`, ports, paths, queries, userinfo, IP literals and all other hosts. |
| Disposable private source install | Fresh disposable installation on Ubuntu Linux x86-64, CPython 3.14 | Built and installed cleanly from `223c6695c2fc` via `deploy/build-local.sh`, `install.sh` and `inspect-fresh` without configuring `config.toml` or initializing a queue database. |
| Interactive prompt and `--secrets-file` live discovery | Same fresh disposable installation against the separate UBox account | `ucon-trailcam-smtp devices --provider ubox --secrets-file "$INSTALL/config/.env"` prompted for `UBox account:` and hidden `UBox password:` when `config/.env` was empty, then ran without prompting after populating mode-`0600` `UBOX_ACCOUNT`/`UBOX_PASSWORD` (with `UCON_*` left empty). Both enrolled cameras (XEGA XG-23 and WOLFANG WT08) were listed with stable UIDs and live telemetry (`online=2`, battery percentages with charging indicator, `signal=2`, `last_active` converted accurately between `Europe/Berlin` `CET` and `--tz UTC`), plus UBox single-client and privacy reminders. |
| Schema-2 `--toml` validation and side-effect check | Same fresh disposable installation | `--provider ubox --toml` wrote UBox single-client, privacy, review and `#65 Phase 2 / #32` pending notices strictly to `stderr` and clean TOML to `stdout`, validated via both `tomllib.loads` and `camera_smtp.load_profiles` (`TOML_OK cameras=2 enabled=[False, False] routes=[1, 1]`). `$INSTALL/data` remained empty (`0700`, no SQLite database created), and no credentials, `device_pwd`, tokens, `Token_secret` or raw API payloads appeared in output. |
| Read-only UBox cloud-API follow-up (no camera wake) | Same fresh disposable installation against the separate UBox account | Login returned `token_valid_hours=696` (29 days), `login_node="us"` and `svcloc` hosts separating `api_dn` (`https://portal-uni-acc.ubiam.com`), `evt_dn` (`https://log.ubianet.com`, client logging rather than camera events), `pay` (`https://portal-us.ubianet.com`, confirming UBIA's regional `portal-<region>.ubianet.com` naming pattern) and `pay_sub` (`https://pay.ubianet.com`). On `api_dn`, `POST /api/user/qry/device/list/v2` and `POST /api/v2/user/device_list` returned identical payloads (`HTTP 200`, `code=0`, 37 keys per camera in `data.infos` with `online_state` as string `"2"`; `data.items` contained only 12 summary keys without `dynamic_info`, `device_pwd` or capability fields). Both enrolled cameras (`XEGA XG-23`: `model_num="2447"`, `product_id=901770`, `vendor_id=193`, cloud catalog firmware `2447.0.19.29`; `WOLFANG WT08`: `model_num="2420"`, `product_id=901156`, `vendor_id=10000108`, cloud catalog firmware `2420.0.19.29`; installed firmware still requires P4P readback) shared `ps_name="eu"`, `model_dev_type=1`, `device_type=0`, identical capability bitmasks (`dev_func=3160613`, `dev_func_ex=[2, 0, 32, 0]`), `cfg_app_ui={"app_ctl_detect_pet": "OFF", "app_ctl_detect_package": "OFF"}`, `time_diff=3600`, `is_dst_enabled=False`, `has_cloud_storage=False`, `is_cloud_storage_opened=False` and `is_notice_enabled=True`. Both 24-hour and 7-day `POST /api/user/qry/cloudvideo/list/v2` queries returned `HTTP 200`, `code=0`, `count=0` for both cameras, and embedded `noti` / `reply_get_notification` / `POST /api/user/qry/notification/get` (`refresh_wait_seconds=3600`) were all empty (`items=[]`), confirming no passive cloud event list or notification feed is populated while cloud storage is off; meanwhile `dynamic_info` (battery and `latest_active_utc`) updated passively via `device/list/v2`. |

This smoke test verifies live UBox account discovery and schema-2 template generation without relay sessions, camera wakes, SMTP, database writes or any Ucon account access. Investigating whether additional regional UBIA portal hosts exist remains an explicit follow-up item under [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65), and testing whether a controlled motion trigger passively advances `dynamic_info.latest_active_utc` as a zero-wake SD-read hint joins [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32) alongside UBox worker/`history`/`resolve` support in Phase 2. The approved Phase G DL04 production baseline (`2a3ecbbbf744`) remains unchanged. [Account camera discovery](../SERVICE.md#account-camera-discovery)

## XG-23 and WT08 UBox capture and event-intake verification (2026-12-23)

**[Issue #32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32).** Combined static analysis of UBox Android `1.1.372` (7271) and strictly read-only live verification from fresh disposable source installations (`5dd1598b5963`, `f6209723064f`) on Ubuntu Linux x86-64 / CPython 3.14 against the separate UBox account (XEGA XG-23 and WOLFANG WT08; UBox app closed during live runs; zero access to the Ucon DL04 account). All runtime code under `src/ucon_trailcam_smtp/`, dependency pins and SQLite schema 2 remained untouched (`tools/ubox_probe.py` is checkout-only outside the wheel).

| Stage | Scope and environment | Verified outcome |
| --- | --- | --- |
| Offline package and probe suite | Linux x86-64, CPython 3.12.16 | `deploy/check-package.sh` passed 1,002/1,002 application tests (including mocked UBox multi-relay `0 -> 1 -> 2` wake transitions, unauthorized-sender rejection, zero-count wake rejection, delayed wake duplicates during bind, per-slot directory IPv4 flags/ports, `0x00421206`/`0x03c1` decoding, UID-prefix/`UBox_*` AP-SSID scrubbing and `--check-push-notifications`), 59-file wheel unchanged, 12-file bundle verified, `SDK_ABSENT=OK`. |
| Passive cloud activity watch (zero camera wakes) | `tools.ubox_probe --watch-activity 120 --poll-interval 15`, cloud storage off | Idle run (9 polls over 120 s): `dynamic_info.latest_active_utc` stayed completely static (`delta_s=0`) on both cameras. Controlled PIR motion run: `latest_active_utc` passively advanced on **both** cameras without any camera wake — XG-23 updated `+15 s` after the new 10 s SD clip started (`+5 s` after clip end), and WT08 also advanced within the same poll interval. Subsequent P4P sessions confirmed that own relay wakes also advance `latest_active_utc`, so a future worker must refresh its baseline after each own P4P session and deduplicate against SD recording epochs per `(provider, account, camera)`. |
| Push notification endpoint check (zero camera wakes) | `tools.ubox_probe --check-push-notifications` (`POST /api/user/qry/push/get_notifications`, two consecutive passes) | Both passes returned HTTP `200`, `code=0`, `data={"notifications": []}`, confirming that all three checked cloud event/notification endpoints (`cloudvideo/list/v2`, `notification/get`, `push/get_notifications`) remain empty while cloud storage is off. |
| Static UBox `1.1.372` relay and capability analysis | Five DEX files (`base.apk`) and all three `libUBICAPIs*.so` ARM64 variants | Confirmed in `p4p_client_handle_rlywakeuprsp` (`0x37c30–0x37e7c`) and `p4p_client_send_rlywakeupreq` (`0x35120–0x352c4`): `0x00821052` enables IPv4 slot `i` via `Q[52+i] & 1` with big-endian port at `Q[56+2i]`; UBox wakes all eligible slots every 500 ms (up to 20 ticks) and enters `0x00241205` binding (16 ticks × 1,000 ms to the single ready UDP source) **only** when a 68-byte `0x00421202` reply has `P[16] > 0` and `P[56] == 2` (`0` and `1` keep waking). Confirmed `0x00421206` login `DeviceInfo` layout (`P+84` `model_num`, `P+86` `hw_pkg`, `P+105` `raw_device_type`, `P+168..176` masks, `P+388` `fullFwVer`, `P+392` `fwVer4G`, `P+413` `uconmode`), `0x03c1` = `GET_ADVANCESETTINGS_RESP`, and zero direct callers of `AdvancedSettings.setUConMode` across all five DEX files. [App analysis details](UBOX_UCON_APP_ANALYSIS.md#ubox-11372-relay-wake-login-device-info-and-settings-2026-12-23) |
| XEGA XG-23 live SDK-free P4P readback, reconnect & media | Fresh disposable install (`5dd1598b5963`, `f6209723064f`), `model_num="2447"` | Two consecutive sessions separated by a measured `30.025 s` gap both succeeded with clean logout (`close=reply`, `local_closed=true`). Multi-relay wake (`f6209723064f`) saw 8 rounds of `status=1` across 4 relays, transitioned to `status=2` on `relay_rank=2` at `4,032 ms`, and bound on **1** `0x00241205` request (`309 ms` later, `bound_ms=4341`, 212 B close with all four echoes `true`). Decoded `0x03c1` + `0x00421206`: `device_mode="XG-23-T-EU4G"`, `manufacturer="XEGA"`, `model_num=2447`, `hw_pkg=149`, `raw_device_type=1` (outside Ucon's photo-selector allowlist `{10,12,28,29,39,59,60}`), installed firmware `2447.0.19.24` (`fw_ver_4g=1732313667`), `main_mask=3160613`, `ex_mask_1=2097154`, `uconmode=0` (`video`), `sd_total_mib=29801`, `sd_free_mib=29680`. SD list (`0x0100`/`0x0101`) matched the Stage-1 controlled motion clip (`duration_s=10`, `event_type=4`, `src_event=4`, `src_status=1`, `still_length_65535=false`). Downloading `--medium still` (`media_type=3`) was immediately rejected (`stage=download, reason=invalid`); `--medium jpeg` (`media_type=2`) retrieved the verified 6,609-byte `640 × 360` companion JPEG (`6/6` blocks, `0` duplicates, MD5 verified). |
| WOLFANG WT08 live SDK-free P4P readback, reconnect & media | Fresh disposable install (`f6209723064f`), `model_num="2420"`, operator-supplied third-party cellular IoT SIM (registered on a different cellular network than the XG-23), UBox Android `1.1.375` | Multi-relay wake explained earlier 8 s binding timeouts: WT08 returned `status=1` across all 4 relays for ~10 s before transitioning to `status=2` on `relay_rank=2` (~11.8 s cold 4G wake; different MNO/paging timing is a plausible factor alongside identical 4G modem firmware `1732313667`), after which 1 request bound cleanly (`bound_ms=2414`, `close=reply`). A follow-up 7-day read succeeded on attempt 1 (`wake_rounds=9`, `wake_ack_ms=4032`, `relay_rank=2`, `requests=8`, `bound_ms=11066`, 212 B close with all four echoes `true`). Decoded `0x03c1` + `0x00421206` proved hardware/firmware parity with XG-23: `device_mode="WT08"`, `manufacturer="WOLFANG"`, `model_num=2420`, `hw_pkg=149`, `raw_device_type=1`, installed firmware **`2420.0.19.24`** (`16782104`, `fw_ver_4g=1732313667`), `main_mask=3160613`, `ex_mask_1=2097154`, `uconmode=0` (`video`), `rec_rule=1`, `audio_codec=143`, `audio_candidates=[77, 66]`. Operator confirmed in UBox Android `1.1.375`: firmware `2420.0.19.24`, initially `0.00 GB` free (matching `sd_total_mib=29800`, `sd_free_mib=0`, 7-day SD list `total=0`) and **no picture/still mode selector**. After formatting the card in UBox (`29.2 GB` free in app; `sd_total_mib=29801`, `sd_free_mib=29795` in `0x03c1`) and triggering one controlled motion clip (`duration_s=11`, `event_type=4`, `src_event=4`, `src_status=1`, `still_length_65535=false`), four consecutive SDK-free sessions all woke on `relay_rank=2` with `requests=1` and clean logout: `--medium still` (`media_type=3`) was rejected immediately (`stage=download, reason=invalid`); `--medium jpeg` (`media_type=2`) retrieved the verified 7,323-byte `640 × 360` companion JPEG (`7/7` blocks, `0` duplicates, MD5 verified); a measured `30.031 s` reconnect succeeded (`elapsed_ms=6046`, 212 B close with all echoes `true`); and `--medium mp4` (`media_type=1`) retrieved the complete 655,360-byte MP4 (`brand=mp42`, `547/547` blocks, `0` duplicates, `0` rejected KCP datagrams, MD5 verified, `elapsed_ms=9093`, 212 B close). `$INSTALL/data` remained empty (`0700`). |

- **Issue #32 decision:** Both tested UBox cameras (`XEGA XG-23-T-EU4G` on `2447.0.19.24` and `WOLFANG WT08` on `2420.0.19.24`) share the same UBIA hardware/software platform (`hw_pkg=149`, `raw_device_type=1`, `.0.19.24`, `main_mask=0x00303A25`, `ex_mask_1=0x00200002`, `uconmode=0` = video) and expose **no automatic original-still mode**. Original-still acceptance remains strictly gated on verified motion-triggered JPEGs matching independent SD copies. For XG-23 and WT08 delivery, proceed with the **Revierwelt video-to-JPEG fallback ([#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33))** built on the **multi-provider Ucon/UBox foundation ([#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phases 2–3)**, combining passive `latest_active_utc` change hints (with post-session baseline refresh and SD-epoch deduplication) with the UBox multi-relay `P[56]==2` wake state machine (≥15 s wake budget) and 16 s binding.
- **DL04 follow-up.** The [multi-route test](#dl04-schema-2-live-acceptance) used the previous DL04 reader. [#70](https://github.com/nocusham/ucon-trailcam-smtp/issues/70) subsequently extracted and verified the shared `P[56]==2` multi-relay wake, 16 s binding and per-slot directory-port layer ([verification details](#shared-p4p-multi-relay-wake-and-directory-ports-2026-12-25)).

## Revierwelt video-to-JPEG fallback acceptance (2026-12-25)

**[Issue #33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33).** Zero-dependency video-to-JPEG pipeline (`src/ucon_trailcam_smtp/video_jpeg.py`, `src/ucon_trailcam_smtp/video_delivery.py`), per-camera `[cameras.video_jpeg]` configuration (`camera_smtp.py`) and Schema-v2 `video_derived` queue/footer/SMTP integration (`queue_smtp.py`, `image_footer.py`, `mail_message.py`), verified offline and with live genuine XEGA XG-23 (`2447.0.19.24`) and WOLFANG WT08 (`2420.0.19.24`) clips from the separate UBox account across three fresh disposable Ubuntu Linux installations (`947af8b74458`, `d7a475652e31`, `e0be8dc4abfe`). Zero Ucon/DL04 live access; all `dl04_*` modules, SQLite schema 2 and Python runtime dependency pins (`pyproject.toml`, `requirements.txt`, `deploy/requirements-reference.txt`) remained untouched.

| Stage | Scope and environment | Verified outcome |
| --- | --- | --- |
| Offline package, boundary and regression suite | Linux x86-64, CPython 3.12, system `ffmpeg` 6.1.1, pinned `Pillow` 13.0.0 (`e0be8dc4abfe`) | `deploy/check-package.sh` passed **1,030/1,030** application tests (61 runtime Python files in wheel, 12-file development bundle, 60 silent module imports, installed CLI `--help` checks, `SDK_ABSENT=OK`), alongside **25/25** separate XG-23 offline tests. Offline coverage includes synthetic HEVC/VFR/audio clips, 1–3 panel chronological stacks, relative secondary-peak gating, early-clip departure without ghost blobs, no-motion/wind and > 40% global-disturbance single-frame fallbacks (including 4-frame global exposure ramps), short clips, full-resolution Laplacian sharpness refinement, corrupt/truncated/symlink fail-closed `video_decode` handling, `analysis_error` fallback, optional `[cameras.image_footer]` off/on across 1/2/3 panels and fail-closed render errors, complete serialized MIME quality stepdown and `SMTPSizeLimit` resizing, `smtp_oversize` hold with retained source clip, single-attachment guarantee on `grouped` routes, transient retry/restart deduplication, `uncertain` resolution, strict `[cameras.video_jpeg]` parsing/CLI override precedence and diagnostic redaction. |
| Genuine XG-23 & WT08 MP4 intake and VM timing | Fresh disposable Ubuntu Linux VM (`ffmpeg` `-threads 1 -filter_threads 1`, `nice -n 19`), separate UBox account (UBox app closed) | Retrieved 10 genuine MD5-verified MP4 clips (5 XEGA XG-23 `2447.0.19.24`, 5 WOLFANG WT08 `2420.0.19.24`; 655 KB–1.18 MB each, 10–13 s, 158–191 frames). `ffprobe` confirmed both models record identical VFR HEVC (`2304 × 1296`, ~14.6 fps) with AAC audio. Single-threaded VM processing completed in `1.75–3.37 s` per clip (`decode 0.54–0.71 s`, `analysis 0.68–1.82 s`, `extract 0.53–0.98 s`). |
| Private TLS inbox, deduplication and multi-route handoff | Fresh disposable Ubuntu installations (`947af8b74458`, `d7a475652e31`), STARTTLS route with optional image footer enabled | Delivered 10 genuine clip renderings (2 initial + 8 paired outdoor clips) as exactly 1 email with 1 `image/jpeg` attachment per clip, timestamped sortable filename (`YYYYMMDD_HHMMSS_<alias>_video.jpg`), `X-Ucon-Source-Kind: video-derived`, explicit German `video-derived` body labels, separate signal observation time, intact panels/separators and crisp footer icons/readings. Outdoor 2-panel stacks with footer (`2304 × 2714`, quality `85`) measured `1.40–1.73 MiB` complete serialized MIME (over 4× below the 7 MiB target). Re-running the identical clip on the same queue logged `ingest=known` and sent `0` duplicates. Multi-route ingest (`--route` filtered first, second route afterward) transitioned cleanly from `revierwelt:open,tls_test:accepted` to `revierwelt:accepted,tls_test:accepted` without re-rendering. |
| Revierwelt port 5025 layout comparison and outdoor AI acceptance | Dedicated Revierwelt test device (plain SMTP port 5025, `mode = "single"`, optional footer enabled), PC web and Android app inspection | Both 2-panel (`2304 × 2714`, ~402 KB) and 3-panel (`2304 × 4014`, ~589 KB) stacks imported cleanly with no height/pixel rejection and legible footer icons/readings. On the identical clip, **2 panels** filled mobile width cleanly, framed well in grid thumbnails and triggered Revierwelt AI detection (`70%`), whereas 3 panels shrank frames with side borders, cropped thumbnail edges and missed detection — confirming `max_panels = 2` as default (configurable `1–3`). Across 4 genuine outdoor garden XG-23 clips (three 2-panel stacks `2304 × 2714` at 1.07–1.26 MB and one close-up 1-panel `2304 × 1414` at 482 KB), Revierwelt imported 4/4 and detected the subject in **4/4** images (`76%`, `82%`, `87%`, `91%`), including independent detections on both panels of multi-panel stacks. |
| `[cameras.video_jpeg]` config & 40% short-delta guard verification | Third fresh disposable Ubuntu installation (`e0be8dc4abfe`), offline queue dry-runs using the genuine outdoor clips (zero camera/SMTP traffic, empty `0700` `data/` verified pre-run) | Enforcing `global_change_threshold` (`0.40`) inside `_coherence_score()` eliminated an observed `0.887` 4-frame exposure-transition spike on the close-up WT08 outdoor clip, lowering `max_score` to `0.318` (matching the paired XG-23 clip at `0.313`) and restoring a 2-panel selection (`2304 × 2596`, `1.51 MiB` MIME). Queue dry-runs verified per-camera `[cameras.video_jpeg]` (`max_panels = 1, separator_px = 2` -> `2304 × 1296` / `2304 × 1414` with footer), partial CLI override (`--max-panels 2` keeping `separator_px = 2` -> `2304 × 2594` / `2304 × 2712` with footer), and untouched defaults on a second camera without `[cameras.video_jpeg]` (`2304 × 2596` / `2304 × 2714` with footer). |

This verification completes the core video-to-JPEG fallback, optional `#35` footer integration, per-camera `[cameras.video_jpeg]` configuration and Revierwelt port 5025 acceptance for [#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33). Automatic UBox clip polling and worker integration remain separate in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phases 2–3, and the approved Phase G DL04 production baseline (`2a3ecbbbf744`) remains unchanged. [Video-to-JPEG design and findings](../REVIERWELT_VIDEO_TO_JPEG.md)

## DL04 schema 2 live acceptance

The operator accepted two named SMTP routes ([#56](https://github.com/nocusham/ucon-trailcam-smtp/issues/56), [PR #62](https://github.com/nocusham/ucon-trailcam-smtp/pull/62)) and the first live DL04 image footer ([#35](https://github.com/nocusham/ucon-trailcam-smtp/issues/35), [PR #57](https://github.com/nocusham/ucon-trailcam-smtp/pull/57)) on [`c0873ec95479`](https://github.com/nocusham/ucon-trailcam-smtp/commit/c0873ec954792557364d9f52273708dfc5b2e86b). The pilot and the 48-hour run shared one fresh schema-2 queue. Each photo required one SD download and two independent SMTP receipts.

| Stage | Events | SD originals | Archive accepted | Revierwelt accepted |
| --- | ---: | ---: | ---: | ---: |
| Controlled pilot | 1 | 1 | 1 | 1 |
| New during 48 hours | 10 | 10 | 10 | 10 |
| Total after reboot | 11 | 11 | 11 | 11 |

**Build and installation.** A clean checkout on an unprivileged Debian 13 x86-64 LXC with CPython 3.13.5 passed 958/958 application tests and the SDK absence check. **The package check failed with exit code 1.** OSV reported one finding for `Pillow==13.0.0` ([GHSA-rr9w-vmjp-9cg9](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9)). The hashes for 13 package inputs and one capture input matched the reference list. A focused rerun of 43 tests covering cloud images, footers and routing passed with no attempts to use the network, start subprocesses or import `ImageMath`. Those checks leave the finding open. The operator allowed a test exception before the local build and later made a [separate private production decision](../RELEASE_ROADMAP.md#dl04-schema-2-production-decision). The fresh installation, permissions, offline configuration and User systemd unit passed verification.

**Profile.** One DL04 in photo mode used the native reader, `Europe/Berlin` for both camera and mail time zones, a 60-second polling interval and 30-second global SMTP pacing. Both routes used `mode = "single"` and `limit = 1`. The camera profile disabled the footer by default and enabled it only for Revierwelt. The operator received one test alert through an independent STARTTLS account.

| Check | Observed result |
| --- | --- |
| Archive over certificate-verified STARTTLS on port 587 | All 11 attachment records matched the original JPEG size, dimensions (5120 × 2880) and SHA-256. The pilot byte comparison was local. The operator did not verify the received attachment's MD5. |
| Revierwelt over unencrypted SMTP on port 5025 | All 11 route snapshots recorded a 5120 × 3142 copy, byte count, SHA-256, event battery and raw signal with its observation time. Reconstructing the pilot copy locally reproduced its size and digest. |
| Visual and text review | The pilot showed the full photo above a 262-pixel black strip with a legible alias, battery icon, antenna, readings and capture time. Battery, signal and capture time matched the archive email text. The operator confirmed correct footers on all 11 portal images. |
| Controlled service restart | Three idle polls over 195 seconds left both pilot receipts and the last SMTP attempt unchanged. |
| 48-hour run | `NRestarts=0`. Polling advanced in 2,861 of 2,877 cycles. Two cloud interruptions accounted for 4 failed event-list requests (one HTTP 5xx and three read timeouts) and 12 retry waits. Polling recovered after each interruption. |
| Read-only queue and retention checks | SQLite `quick_check` returned `ok`. For each of seven removed originals, `media_cleanup` recorded removal at least 24 hours after the later of its two SMTP acceptances. The four remaining files matched their recorded hashes. All 22 receipts remained intact. |
| [LXC reboot](../LXC.md#dl04-schema-2-reboot-verification) | User systemd started the worker via lingering. Five polls advanced with no new downloads, submissions or changes to the 22 receipts or SMTP pacing state. |

**Destination reconciliation.** The operator counted 11/11 in the archive and 11/11 in the portal, unchanged after reboot, with no duplicates or unexpected alerts. The queue had no open, uncertain or blocked deliveries. There were no download errors, footer holds or SMTP failures. These counts cover events observed by the worker. They cannot establish cloud event completeness.

**Separate offline check.** On [`ca228911f3cd`](https://github.com/nocusham/ucon-trailcam-smtp/commit/ca228911f3cd0b15ec4a0286f88b62e8927a82b8), 168 tests across 15 focused suites passed with networking disabled. Coverage included partial route failure, uncertain submission, size holds, restarts, retention and backup compatibility. This later commit was outside the DL04 live run.

## Shared P4P multi-relay wake and directory ports (2026-12-25)

**[Issue #70](https://github.com/nocusham/ucon-trailcam-smtp/issues/70).** Extracted the shared SDK-free P4P directory and multi-relay wake module ([`src/ucon_trailcam_smtp/camera/p4p_relay.py`](../../src/ucon_trailcam_smtp/camera/p4p_relay.py)) and integrated it into DL04 discovery, sessions and PCAP classification ([`dl04_discovery.py`](../../src/ucon_trailcam_smtp/camera/dl04_discovery.py), [`dl04_relay.py`](../../src/ucon_trailcam_smtp/camera/dl04_relay.py), [`native_download.py`](../../src/ucon_trailcam_smtp/native_download.py), [`tools/dl04_session.py`](../../tools/dl04_session.py), [`tools/dl04_pcap.py`](../../tools/dl04_pcap.py)), verified offline and with strictly read-only live checks against the DL04 at [`66335cc24916`](https://github.com/nocusham/ucon-trailcam-smtp/commit/66335cc249162e331cea1bb4ab50f2ab0da9b278).

| Stage | Scope and environment | Verified outcome |
| --- | --- | --- |
| Static `UCon 2.0.13` parity | DEX/JNI and all three ARM64 `libUBICAPIs*.so` variants (build 200130) | Confirmed `0x00821052` per-slot IPv4 enable flags (`Q[52+i] & 1`) and big-endian ports (`Q[56+2i]`), 20-round × 500 ms (nominal 10 s) multi-relay wake waiting for 68-byte `0x00421202` with `P[16] > 0` and `P[56] == 2` (`0`/`1` keep waking), separate 16 × 1,000 ms binding timer to the single ready UDP source, and UCon-specific abort on wake status `3` (parameterized via `abort_on_status_3`, default `True` for DL04/Ucon and `False` for future UBox runtime integration under [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65)). |
| Offline package, install & update gates | Linux x86-64, CPython 3.12.16 (`66335cc24916`; `deploy/check-package.sh` run without optional OSV report argument due to active `Pillow==13.0.0` advisory #74) | `check-package.sh` passed **854/854** active tests (`skipped=2`), `SDK_ABSENT=OK`, **62** runtime Python files in wheel, **12**-file development bundle and **61** silent module imports. `check-install.sh` (including `tests/s56_installed_check.py`) and `check-update.sh` exited `0` with `0` leftover `dl04-loopback-*` directories. New [`tests/test_p4p_relay.py`](../../tests/test_p4p_relay.py) and updated DL04/PCAP tests cover per-slot ports, disabled/non-public slots, enabled port `0`, strict-majority quorum, `0 -> 1 -> 2`, rank 2/3 ready first, zero-count rejection, status `3` abort vs. ignore, unauthorized senders, delayed wake duplicates during bind, wake vs. bind timeouts, custom-port PCAP classification and redaction. |
| Disposable install, preflight & DNS check | Fresh disposable installation (`deploy/build-local.sh`, `install.sh`, `inspect-fresh`) on Ubuntu 26.04.1 LTS x86-64, CPython 3.14.4 (`kcp` 0.1.6; separate probe venv with `dnspython` 2.9.2 and `pasta`; SDK absent; mode-`0700` `data/` empty; mode-`0600` credentials file without `DL04_RELAY_IPV4`; all other account clients closed) | Local preflight (`tools.dl04_session` without `--live`) returned `preflight=ok`, `network=false` (exit `0`). `tools.dl04_record --check-dns` passed (`8` packets, `1` sent / `1` received DNS, `capture.status=checked`, `dns_both_ways=true`, `https_both_ways=false`, `truncated=0`, `malformed=0`, `aligned=true`, `finished=true`, `probe_exit=0`, offline `--review` exit `0`). |
| Live `--directory-only` check (no wake) | Same fresh disposable installation (`66335cc24916`), `tools.dl04_session --live --directory-only` | `masters=6`, `replies=6`, `candidates=4`, `agreeing=6`, `rejected=0`, `eligible=4`, `dns_timeouts=0`, `query_timeouts=0`, `elapsed_ms=328` (`dns_ms=17`, `queries_ms=311`, `first_valid_ms=20`, `third_agreeing_ms=173`), directory UDP `6` sent (`360` B) / `6` received (`912` B), `battery=100`, `signal=3`, `session=null`, `relay_udp` `0/0`, `probe_exit=0`. Offline PCAP `--review` passed (`status=checked`, `60` packets, `7/7` DNS, `11/17` HTTPS `2,617`/`9,643` B, `6/6` directory `360`/`912` B, `0/0` relay, `attempts_reconciled=true`, `captured_minus_socket` all `0`, exit `0`). |
| Single read-only live DL04 session | Same fresh disposable installation (`66335cc24916`), `tools.dl04_session --live` (no SD list/download, no SMTP) | Directory: `6/6` masters agreeing on `4` ordered `(ip, port)` candidates (`elapsed_ms=268`, `dns_ms=18`, `queries_ms=250`, `first_valid_ms=23`, `third_agreeing_ms=170`). Wake: `wake_rounds=9`, `wakes=36` (`2,160` B sent), `wake_replies=33` (`2,244` B received), `wake_zero_count=0`, `ignored_wake_senders=0`, `relay_rank=1`, `wake_ack_ms=4029` with zero `0x00241205` credential packets sent during wake. Binding: **`requests=1`** (`124` B sent, `36` B compact `0x00421406` received), `bound_ms=4134` (`105 ms` after `wake_ack_ms`). Media/settings/mode/logout: `first_media_ms=4223` (`74` frames, `75,924` payload B), `capture_mode=photo`, `settings_acked=true`, `session.phase=ready`, `ready_ms=6291`, `kcp_datagrams=102`, `rejected_kcp=0`, `oversized_datagrams=0`, `close=reply`, `reply_bytes=68` (`status_zero=false`, `conversation_echo=true`), `close_ms=14`, `local_closed=true`, `elapsed_ms=6306`, `error_stage=close`, `error_reason=unconfirmed`, `probe_exit=2`. Offline PCAP `--review` passed (`status=checked`, `359` packets, `7/7` DNS, `11/16` HTTPS `2,617`/`9,643` B, `6/6` directory `360`/`912` B, `144` sent `7,952` B / `148` received `136,437` B relay vs. `144`/`145` `7,952`/`136,233` B at the socket, `attempts_reconciled=true`, `truncated=0`, `malformed=0`, `aligned=true`, `finished=true`, exit `0`). `captured_minus_socket.relay` showed `0` sent and `+3` received datagrams (`+204` B = `3 × 68` B), matching the three trailing 68-byte round-9 wake replies filtered out after `connect()` locked onto `relay_rank=1`. `inbound_kcp`: `pushes=164`, `repeats=37`, `changed=0`, `repeated_263=0`, `repeat_only_datagrams=32`, `repeat_only_udp_bytes=42021`, `after_logout_request=0`, `invalid=0`. |

Disposable installation `data/` (`0700`) remained empty throughout, and the disposable workspace plus all three `#70` capture directories were deleted afterward (31 historical capture directories preserved). This change leaves DL04's fixed request slot `body[66] = 2`, compact 36-byte `0x00421406` KCP start, read-only `CaptureMode`, `tools/ubox_probe.py`, SQLite schema 2, runtime dependency pins (`Pillow==13.0.0`, #74) and the approved private DL04 production baseline (`c0873ec95479`) unchanged while providing the shared relay/directory foundation for [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 2.

## Multi-provider worker foundation and SQLite schema 3 (2026-12-26)

**[Issue #65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 2.** Offline verification used Linux x86-64, CPython 3.12.16, FFmpeg 6.1.1 and pinned `Pillow==13.0.0` with no live cloud, P4P or SMTP calls. [Phase 3](#automatic-ubox-clip-intake-and-sqlite-schema-4-2026-12-26) added automatic UBox intake and SDK-free MP4 reads.

| Check | Scope | Verified outcome |
| --- | --- | --- |
| Full unit & integration suite | `unittest discover -s tests -t .` including new [`tests/test_multi_provider.py`](../../tests/test_multi_provider.py) and updated Schema-3 fixtures | **896/896** tests passed (`0` failures, `0` errors, `0` skips) in a disposable venv with `ffmpeg` installed. |
| Schema 3 & backup integrity | `queue_schema.py`, `deploy/schema_compatibility.py`, `deploy/state_backup.py` | `SCHEMA_VERSION = 3` with character-identical 23-table DDL, fail-closed rejection of Schema 1 (`user_version = 0`) and Schema 2 (`user_version = 2`), `CHECK` constraints enforcing canonical `{provider}:{uid}` keys across all 19 camera tables (nullable on `smtp_pacing`) and `cloud_runtime.provider IN ('ucon','ubox')`, plus `check_routes` validation and backup/verify/rehearse round-trip on a mixed `ucon`+`ubox` queue. |
| Config, templates & credentials | `camera_smtp.py`, `config/config.example.toml`, `devices.py`, `deploy/config_compatibility.py` | Mandatory `[[cameras]].provider` (rejected when missing/invalid even on `enabled = false` or offline loads), unique global `name` and unique `(provider, uid)`, clean-top / bottom-reference `config/config.example.toml` with 3 parsed camera blocks (`[True, False, False]`) passing `check_config` with only `UCON_*` + `SMTP_PASSWORD`, provider-selective `config_compatibility` with zero env fallback, and explicit `provider` + schema-3 notes in `devices --toml`. |
| Session, telemetry & failure isolation | `cloud_api.py`, `cloud_intake.py`, `camera_telemetry.py`, `health_alerts.py`, `service_cycle.py`, `trailcam_service.py` | `ProviderSession.api_origin` persisted across `REFRESH_SECONDS = 900` `list_devices` refreshes; disallowed origins and session/provider mismatches fail closed (`disallowed_host`) without leaking tokens; numeric `online_state` (`0..999`, rejecting `bool`) persisted as string; UBox never calls `list_cloud_events`; `20005` login blocks, backoff and `'Ucon'`/`'UBox'` alerts stay isolated per provider; repeatable `--resume-login {ucon,ubox}` unblocks only the named provider. |
| Shared-UID isolation & CLI flows | `history.py`, `history_resolve.py`, `video_delivery.py`, `media_retention.py` | Identical raw UID active simultaneously in `ucon` and `ubox` stays isolated across `events`, `downloads`, hashed `media/` paths, `delivery_marks`, telemetry, alerts, `resolve` and retention; `history` rejects `ubox` before credential/network access and succeeds for `ucon` despite a blocked `ubox` account; `video-jpeg` + `--send` delivers UBox `video_derived` JPEGs without Ucon cursor holds or DL04 relays; FFmpeg diagnostics scrub raw UID, canonical key and camera alias. |
| Offline package, install & update gates | `deploy/check-package.sh` (without optional 2nd OSV report argument due to `Pillow==13.0.0` advisory #74), `deploy/check-install.sh`, `deploy/check-update.sh` (`--rollback-rotation`, `--recover`, `--uninstall`) | All 6 gates exited `0` (executed on a single-filesystem temporary directory): `check-package.sh` passed **896/896** tests and development bundle checks; `check-install.sh` verified a **62**-file runtime wheel, **12**-file development bundle, `SDK_ABSENT=OK`, **61** module imports and the synthetic installed worker/history check (`1/1`); all four `check-update.sh` modes built `OLD` (`53d3b5d8f7a9`) and `NEW` (branch `HEAD`) with `OLD != NEW`, confirmed pre-activation rejection of Schema-2 `d587b1c0448679fdd15f21d6626720aa4bdb65cf` (`Unexpected SQLite schema version`), and passed update, rollback/rotation (`3` sealed groups, `5` accepted + `1` uncertain receipts), interrupted recovery, keep-data uninstall and both purge paths. |

Runtime dependencies (`pyproject.toml`, `deploy/requirements-reference.txt`, `deploy/requirements-build.txt`, `Pillow==13.0.0`, `deploy/dependency_evidence.py`), `deploy/uninstall.py`, `src/ucon_trailcam_smtp/camera/{p4p_relay,dl04_relay,dl04_discovery,_p4p}.py`, and `tools/ubox_probe.py` remain unchanged. No live operation occurred; `c0873ec95479` stays the approved private DL04 production baseline.

## Automatic UBox clip intake and SQLite schema 4 (2026-12-26)

[Issue #65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 3 first passed offline verification on Linux x86-64 with CPython 3.12.16, system FFmpeg 7.1.6 and the unchanged reference pins, including KCP 0.1.6, Pillow 13.0.0 and HTTPX 0.28.1. All device, account and mail peers in this initial check were synthetic.

| Check | Result |
| --- | --- |
| [Schema and backup](../../tests/test_schema_compatibility.py) | The runtime and maintenance contracts match literally across 24 tables. Both reject existing versions 0, 2 and 3. Mixed backup creation, verification and rehearsal passed. Invalid UBox keys, times, flags and counters were rejected. |
| [Read-only reader](../../tests/test_ubox_relay.py) | 10 tests passed. Two in-memory KCP endpoints exercised the status-3 to status-2 relay selection, access vector, binding window, settings and single-use list. Block coverage, late conflicts, identity, MD5, size, unsafe names, MP4 headers and local closure were checked. |
| [Intake and delivery](../../tests/test_ubox_intake.py) | 16 tests passed. Startup, idle, restart and delayed echoes produced zero additional wakes. A synthetic MP4 went through KCP and real FFmpeg after socket closure. The simulated recipient received a video-derived JPEG with battery and signal in the footer in the same cycle. The temporary MP4 was removed. |
| Burst and failure cases | Two videos one SD second apart produced two separate deliveries with a 30-second session gap. The tests cover persistent backoff, alert and recovery, failed refresh, atomic receipt rollback, 900-second telemetry sampling, provider isolation, uncertain SMTP resolution and image cleanup. |
| Package and installation | `bash deploy/check-package.sh "$REF_PY"` passed all **924 tests** and verified the wheel, bundle and SDK-free imports. `bash deploy/check-install.sh "$REF_PY"` passed, including the installed DL04 worker, restart and two synthetic destinations. |
| Maintenance | [All four update modes](../../tests/README.md#installation-and-maintenance) passed from `c8d72fd34dd1` to the documentation revision. The default update rejected the schema-3 candidate `ff188a57c96d` before activation. `--rollback-rotation` preserved five acceptances and one uncertain receipt. `--recover` restored the verified program with current state. `--uninstall` preserved the external backup and symlink target. |
| Repository checks | Relative Markdown targets and anchors, `git diff --check` and a privacy review of the complete change passed. |

The optional package report was omitted under [#74](https://github.com/nocusham/ucon-trailcam-smtp/issues/74). The Pillow pin and dependency checks are unchanged.

### Mixed-provider 3-camera live acceptance (2026-12-26)

The operator matched **12/12 captures** one to one with **12 archive emails and 12 Revierwelt portal images**. SQLite recorded **24/24** routes as `accepted`. The operator confirmed the footers and found no duplicates across restarts. The worker retained zero MP4 files and zero `clip_path` entries.

Three cameras ran concurrently on separate Ucon and UBox accounts in a disposable Ubuntu 26.04.1 LTS x86-64 VM with CPython 3.14.4, FFmpeg 8.0.1, httpx 0.28.1, Pillow 13.0.0 and kcp 0.1.6 (`SDK_ABSENT=OK`). Each camera sent single images (`mode = "single"`) with footers to a STARTTLS archive mailbox and one shared Revierwelt test device over unencrypted SMTP on port 5025. All routes shared a 30 s SMTP interval.

The live run used an isolated local build based on `e4a16dfb37b6` that allowed a shared Revierwelt address and warned at startup. The follow-up adds this support to the worker and keeps telemetry history samples at least 900 s apart per camera for both providers, even across restarts. The [telemetry restart test](../../tests/test_ubox_intake.py) verifies the new Ucon limit offline. The approved private DL04 baseline remains `c0873ec95479`.

| Camera and firmware | Capture mode | Four captures per camera |
| --- | --- | --- |
| DEATTI DL04 · `2167.0.13.46` | Ucon photo | 5120 × 2880 originals, 277,409–308,860 B before the footer |
| XEGA XG-23 · `2447.0.19.24` | UBox 10 s PIR video | 917,504–1,114,112 B, 11.065–11.599 s, 156–170 VFR frames, motion score 0.049601–0.159005, 2,770–3,063 ms total FFmpeg processing per clip |
| WOLFANG WT08 · `2420.0.19.24` | UBox 10 s PIR video | 983,040–1,048,576 B, 10.665–11.398 s, 152–168 VFR frames, motion score 0.050812–0.159929, 2,599–2,816 ms total FFmpeg processing per clip |

All eight UBox clips produced two-panel 2304 × 2596 base JPEGs (1,066,053–1,444,109 B). The 2304 × 2714 attachments with footers measured 600,798–826,239 B at quality 85.

| Check | Live result |
| --- | --- |
| Startup, idle and restart | Four cycles covered eight UBox checks with zero relay sessions. |
| Two-clip burst per UBox camera | Captures were about 79–81 s apart. The gap from session close to the next session was at least 49 s on the XG-23 and 35 s on the WT08. Both exceeded the 30 s minimum. No ambiguity holds occurred. |
| Provider isolation | A locally persisted UBox `20005` block produced zero UBox cloud requests and zero Ucon failures over eight degraded cycles. SMTP delivered all six pre-staged routes, including four UBox routes. `--resume-login ubox` restored normal operation (exit 0). The worker rejected UBox `history` (exit 1). |
| Delayed 4G sleep updates | Three bounded post-download scans returned `downloaded=0`. The final standby-to-sleep `latest_active_utc` updates arrived 81 s after P4P logout on the WT08 and 102 s after logout on the XG-23. No sustained wake loop occurred. [Activity and SD scans](../SERVICE.md#activity-and-sd-scans) |
| SQLite schema 4 and recovery | `quick_check`, `integrity_check` and `foreign_key_check` passed. `create_installation_backup`, `verify_backup`, `check_backup_schema` and `rehearse` all passed with 12 sent events. |

## Reference runs L1-L3

| Historical checkpoint | Recorded evidence |
| --- | --- |
| L1 · 2026-11-27 | Owner stopped after cycle 1,529. Latest cumulative counters report six relay openings and six single-image acceptances. Owner confirmed all six inbox deliveries. Three observed transient cloud failures recovered. End queue held ten sent events. |
| L2 · 2026-11-27 | Separate three-cycle idle restart on the same queue. Three successes, no relay, resend or alarm attempts, and ten sent events retained. This was a normal restart. |
| L3 · 2026-11-28 interim | Initial counters and offline examination of supplied logs record early cloud, relay and telemetry behavior. See the original interim record for its successive windows and counting limitations. |
| L3 · 2026-11-29 interim on `163f46ba2e355654a477a62073441dd61bbecb5a` | Supplied evidence through 2,658 successful cloud cycles. 29 new events, 28 verified originals, 28 SMTP acceptances and one pending original with seven persisted missing retries. No independent inbox or event-completeness verification at this checkpoint. |
| L3 · 2026-12-02 interim | 6,976 consecutive logged cycles, 41 new events and 40 accepted image messages. The same original remained pending after 19 confirmed failures. The supplied inbox excerpts show all 12 new image mails since the November 29 checkpoint and three original-download alarms. [Checkpoint details](#l3-interim-checkpoint-2026-12-02) |
| L3 · 2026-12-04 status before host capture | The minimum period elapsed. The December 2 checkpoint was the latest operating evidence at publication. [Outstanding closure evidence](#l3-closure-evidence-status-2026-12-04) |
| L3 · 2026-12-04 post-minimum capture | 10,158 complete cycles, 50 accepted image messages and one pending original after 28 confirmed failures. The inbox excerpts show 50 image and five download fault mails. [Post-minimum evidence](#l3-post-minimum-evidence-2026-12-04) |

Full historical analyses, test conditions, telemetry windows and findings are preserved in the [pinned service evidence](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/SERVICE.md). These are separate from the new candidate validation gate. The [development history](DEVELOPMENT_HISTORY.md) retains earlier camera communication, experiments and observations.

### L3 interim checkpoint (2026-12-02)

The owner supplied read-only log and SQLite summaries taken at 13:34:56 CET (12:34:56 UTC) and two overlapping inbox excerpts. The reference checkout reported `163f46b`. The process observed at the November 29 checkpoint had been running for 4 days, 20 hours and 21 minutes. The log showed cycles 1 through 6,976 with zero sequence gaps or stop records. [November 29 checkpoint](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/SERVICE.md#l3-interim-checkpoint-2026-11-29)

| Metric | Cumulative at December 2 | Change since November 29 |
| --- | ---: | ---: |
| Logged cycles | 6,976 | +4,318 |
| Successful cloud cycles | 6,946 | +4,288 |
| Failed / deferred cloud cycles | 13 / 17 | +13 / +17 |
| Newly discovered events | 41 | +12 |
| Completed relay sessions | 56 | +24 |
| Verified originals / SMTP-accepted image messages | 40 / 40 | +12 / +12 |
| Confirmed failures for the pending original | 19 | +12 |
| SMTP-accepted alarms / alarm failures | 3 / 0 | +3 / 0 |

SQLite held 50 sent events, including 10 from before L3, and one pending event. The 40 accepted L3 messages each had a committed image receipt. The open receipt count and the sent-without-receipt count were both zero. The log recorded zero SMTP setup failures, uncertain submissions or receipt-commit failures. The two inbox excerpts contained 12 distinct image mails with capture times after the previous checkpoint and three download alarms dated November 30, December 1 and December 2. A full inbox reconciliation since L3 began remains part of closure.

The photo captured November 29 at 06:14:51 UTC remained pending. Its latest retry reason was `missing`, and the camera incident remained open. The first and last confirmed failures span 76.7 hours. The last failure at 10:59:04 UTC on December 2 scheduled the next attempt for 16:59:04 UTC, a six-hour interval. The latest alarm timestamp was 10:57:57 UTC, consistent with the mail visible at 11:58 CET. The cause of the missing original remains open.

The cloud log contained 11 recovery entries. At the snapshot the persistent failure counter was zero and the cursor lag was 55 seconds. The 12:27:01 UTC telemetry snapshot reported battery 100, signal 3, online state 2, charging 0 and low power 0, with timestamp 10:59:17 UTC for the last reported activity. Cumulative data and media occupied approximately 2.6 MiB and 20 MiB, respectively, according to `du -sh`. [L3 closure criteria](../RELEASE_ROADMAP.md#l3-and-s56-evidence)

### L3 closure evidence status (2026-12-04)

This section records the status before the December 4 host capture. The seven-day minimum elapsed at **2026-12-04 16:11:34 UTC (17:11:34 CET)**. At publication, the latest operating evidence was the [December 2 checkpoint](#l3-interim-checkpoint-2026-12-02). The [December 4 host capture](#l3-post-minimum-evidence-2026-12-04) provides the subsequent operating evidence.

| Reference point | Evidence |
| --- | --- |
| Runtime checkout and log start | `163f46ba2e355654a477a62073441dd61bbecb5a`. The recorded log header starts at 2026-11-27 16:11:34 UTC (17:11:34 CET). |
| Process observation | The November 29 observation at 12:22:52 UTC (13:22:52 CET) reported 44 h 11 min 17 s of elapsed process time. That implies a start near 2026-11-27 16:11:35 UTC (17:11:35 CET). The December 2 checkpoint reported the same process, with elapsed time given to the minute. [November 29 evidence](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/SERVICE.md#l3-interim-checkpoint-2026-11-29) |
| Latest operating snapshot | 2026-12-02 12:34:56 UTC (13:34:56 CET). Cycle 6,976 is the last logged cycle number in that checkpoint. The final complete cycle and its time still require the log tail and a timestamp or capture bounds. |
| Intake, delivery and queue | 41 new events, 56 completed relay sessions and 40 verified originals. The 40 accepted image messages each had one committed event receipt. SQLite also held ten pre-L3 sent events and one pending event. The December 2 snapshot recorded zero open receipts and zero sent events without an accepted receipt. |
| Missing original | The photo captured at 2026-11-29 06:14:51 UTC (07:14:51 CET) was pending after 19 confirmed failures. The last confirmed failure was at 2026-12-02 10:59:04 UTC (11:59:04 CET), with the next attempt due at 16:59:04 UTC (17:59:04 CET). The camera incident remained open. The current retry and incident state is pending review. |
| Inbox and telemetry | The December 2 excerpts showed 12 image mails for captures after the November 29 checkpoint and three original-download alarms dated November 30 through December 2. A full inbox reconciliation is pending. Earlier CSV evidence covered 531 samples and 178 distinct observations through November 29. The December 2 SQLite reading was one current telemetry snapshot. |

The closure review needs the process and matching log, a read-only SQLite snapshot, the available telemetry observations, and actual inbox evidence for the L3 interval. Review each source's capture time if the worker is still running. In the log, a cycle header shows a start and the final alarm dispatch line shows that the cycle reached its last stage with cleanup disabled. Compare uptime and the cycle sequence for gaps, duplicates, restarts and stops. Review cloud, relay and SMTP counters alongside SQLite. Count accepted messages by distinct Message-ID and images by event receipt, bounded by the receipt acceptance time. Match inbox headers locally and report image and alarm coverage. Use persisted retry failures and incident timestamps to review the missing original, and count telemetry observations per camera by `observed_utc`. [Phase E criteria](../RELEASE_ROADMAP.md#l3-and-s56-evidence)

### L3 post-minimum evidence (2026-12-04)

The owner supplied a bounded read-only log and SQLite capture on the DEATTI DL04 reference checkout and nine overlapping inbox excerpts. The SQLite cutoff was **2026-12-04 17:41:22.261 UTC (18:41:22.261 CET)**, 1 h 29 min 48.261 s after the seven-day minimum. The log bounds immediately before and after the database snapshot contained the same 2,725,808 bytes. A single worker was observed at both process checks, with the expected database and log open directly or through its log writer. Download, image mail and alerts were enabled, and cleanup was disabled.

| Time evidence | UTC | CET |
| --- | --- | --- |
| Log header start, checkout `163f46ba2e355654a477a62073441dd61bbecb5a` | 2026-11-27 16:11:34 | 2026-11-27 17:11:34 |
| Start reported for the process observed on December 4 | 2026-11-27 16:15:49 | 2026-11-27 17:15:49 |
| Minimum observation end | 2026-12-04 16:11:34 | 2026-12-04 17:11:34 |
| Last complete cycle, 10,158 | 2026-12-04 between 17:39:12.248 and 17:41:22.248 | 2026-12-04 between 18:39:12.248 and 18:41:22.248 |
| SQLite cutoff | 2026-12-04 17:41:22.261 | 2026-12-04 18:41:22.261 |

Cycle starts 1 through 10,158 each had the final alarm summary. Two complete cycles started after the first timed log boundary, which places cycle 10,158 after the minimum. The sequence had zero gaps, repeated numbers, counter decreases or terminal stop or completion records. The reported process start is 4 min 15 s after the log header and 2 min 2 s after the first L3 receipt. It also differs from the start inferred at the November 29 checkpoint. The cause of the timing discrepancy is unresolved. The log supports sequential operation through the cutoff, with the last complete cycle at least 7 days 1 h 23 min after the start reported for the observed process. [November 29 checkpoint](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/SERVICE.md#l3-interim-checkpoint-2026-11-29)

| Metric | December 2 | December 4 | Change |
| --- | ---: | ---: | ---: |
| Logged cycle starts | 6,976 | 10,158 | +3,182 |
| Cloud success / failure / backoff | 6,946 / 13 / 17 | 10,088 / 32 / 38 | +3,142 / +19 / +21 |
| Cloud recoveries | 11 | 29 | +18 |
| New events | 41 | 51 | +10 |
| Relay completions | 56 | 75 | +19 |
| Verified originals / accepted L3 image messages | 40 / 40 | 50 / 50 | +10 / +10 |
| Sent / pending events | 50 / 1 | 60 / 1 | +10 / 0 |
| Confirmed failures for the pending original | 19 | 28 | +9 |
| Accepted / failed alarm sends | 3 / 0 | 5 / 0 | +2 / 0 |

The log recorded 75 relay openings and 75 completions. The cloud cursor reached **17:40:41 UTC (18:40:41 CET)** with about 41 s of lag, a persistent failure count of zero and `next_due=0`. The 50 L3 image messages counted by distinct Message-ID have 50 accepted event receipts with matching download receipts. The acceptance interval begins at the log header and ends at the SQLite cutoff. Committed L3 acceptances range from November 27 at 16:13:47 UTC to December 4 at 14:31:41 UTC. Another ten accepted messages and image receipts predate L3. There were zero open receipts, sent events without accepted receipts, or accepted receipts without a sent event. The log recorded zero SMTP setup failures, uncertain submissions and acceptance commit failures.

The pending photo was captured November 29 at **06:14:51 UTC (07:14:51 CET)**. SQLite records `missing`, 28 confirmed failures and no download or delivery receipt for this event. The first and last confirmed failures were November 29 at 06:15:28 UTC (07:15:28 CET) and December 4 at 17:01:46 UTC (18:01:46 CET), a span of 5 days 10 h 46 min 18 s. The next attempt was due December 4 at 23:01:46 UTC (December 5 at 00:01:46 CET), six hours after the last failure. The camera incident remained open. The last accepted fault notice was stored at 10:58:22 UTC (11:58:22 CET) on December 4. The five visible original-download fault mails span November 30 through December 4, with one each day. The last inbox entry shows 11:58 CET. The supplied views show zero recovery mails. The persisted retry state supports the failure count on this checkout, where the relay context can suppress retry log lines.

The nine supplied inbox views show 50 distinct image mail entries by capture timestamp and attachment preview after removing overlap and excluding older test entries. Capture times in the subjects range from November 27 at 16:12:48 UTC (17:12:48 CET) to December 4 at 14:31:03 UTC (15:31:03 CET). The counts agree with the committed L3 image and alarm totals. The views provide visual evidence of arrival for the entries shown. Message-ID reconciliation, precise receipt times for most messages and mailbox-wide duplicate detection remain unverified.

SQLite's latest per-camera observation was **17:36:41 UTC (18:36:41 CET)** on December 4, with battery 100, signal code 3, online code 2, charging 0 and low power 0. The last reported activity was 17:02:00 UTC (18:02:00 CET). This reference version replaces the observation for each camera in `camera_telemetry`. The separate read-only query at 17:57:01 UTC (18:57:01 CET) found one telemetry row for one camera on the same checkout and confirmed the per-camera primary key. Its newer observation was 17:51:42 UTC (18:51:42 CET), 901 seconds after the observation at the cutoff, with the same reported values and last activity time. The previously reviewed series covered 531 local reads and 178 observations through November 29. These two December 4 snapshots establish one interval. The intervening series and its gaps remain unverified. Battery values are cloud reports. The earlier ambient-temperature data came from a separate sensor. [Runtime telemetry storage](https://github.com/nocusham/ucon-trailcam-smtp/blob/163f46ba2e355654a477a62073441dd61bbecb5a/camera_telemetry.py) · [Earlier telemetry evidence](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/SERVICE.md#l3-interim-checkpoint-2026-11-29)

**Phase E closed on 2026-12-04 by owner approval.** The decision accepts the outstanding original at the capture cutoff, the process-start discrepancy, the limited telemetry coverage and the visual inbox reconciliation. [Phase E decision](../RELEASE_ROADMAP.md#l3-and-s56-evidence)

The owner's shutdown check found no matching L3 worker at **2026-12-04 18:15:43 UTC (19:15:43 CET)**. The owner reported a verified private backup of the L3 log, SQLite database and media with a backup timestamp of **18:29:59 UTC (19:29:59 CET)**. The SQLite copy passed `PRAGMA quick_check` and the file SHA-256 checks passed. The post-shutdown copy held 60 `sent` events, one `pending` event and zero open delivery receipts. The last logged cycle start was 10,192. The detailed cycle and delivery review above covers the earlier cutoff at cycle 10,158.

## Retention and historical delivery R1-R4

| Phase | Decision and retained evidence |
| --- | --- |
| R1 | Apply the shared automatic capture-age limit across discovery, download and SMTP, with a current-time start on new queues. Owner verification reported 259/259 at `41b3361`. |
| R2 | Distinguish accepted, expired definitely-unsent and uncertain events. Retain evidence before deletions, reconcile interrupted unlinks, age metadata and receipts separately, and track known incomplete attempts. The old checkpoints include the permission fixture analysis and its later retests. |
| R3 | Persist fresh, allowlisted camera telemetry independently of image downloads. Keep reported activity and separate photo observations distinct. |
| R4 | Add explicit historical preview, export and SMTP, separate acceptance, and grouped historical resolution. The correction at `27bfacb` recorded 74/74 targeted and 337/337 full under `umask 0002` after the earlier cleanup fixture failures. Final integration at `a5f67f7` recorded 363/363 in both full and package regressions. The separate final package marker at that checkpoint was absent. |

The exact checkpoints, test counts, failures and owner-approved requirements are interleaved in the pinned [deployment record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/deploy/README.md) and [test record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/tests/README.md).

## Technical acceptance S1-S5.5

| Historical phase | Owner-provided evidence |
| --- | --- |
| S1 · `56979da` | Simplified the installation design and removed obsolete privileged prototype paths. 253/253 and package/bundle check at the recorded checkpoint. |
| S2–S4 · `efc7aa3` through `013ab5d` | Fresh private development install, private logging, both unit renderings, backup/updates/rollback/rotation and uninstall. The complete regression at `013ab5d` was 484/484 under `umask 0002`. |
| S5.1 · `6f4a6b7` | Ubuntu/Python 3.14.4 reference regression, 484/484 in 3.848 s, and actual disposable installation with maintenance entry-point checks. Separate final package marker absent. |
| S5.2 · `527398c` | Actual disposable update. Apply retained the latest two synthetic SMTP receipts. |
| S5.3 · `498863f` | Actual code rollback and rotation. Five current synthetic receipts and three verified completed groups retained. Manual and incomplete backup fixtures preserved. |
| S5.4 · `0a6ccfe` | Actual keep-data uninstall and both full purge paths, with external fixtures preserved. |
| S5.5a/b · `debd80d` and `d236c1d` | Full package/installation marker and actual maintenance confirmed on Debian 13 x86-64 with Python 3.13.5 in unprivileged Proxmox LXC. |
| S5.5c.1/c.2 · `3b914b3`, `7c3ee72`, `c86b2d3` | User systemd and system service lifecycle and journal evidence, including automatic failure restart at about 60 seconds and clean removal. Both used local test processes. |
| S5.5c.3 · `40d27ee` and `e29b269` | User-systemd lingering probe auto-started after LXC reboot with a manager-class session and no interactive login. The owner confirmed graceful stop, unit removal, file integrity and restoration of the prior lingering state. |

The exact LXC log timeline and earlier follow-up tests remain in the pinned [LXC record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/LXC.md) and [readiness record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/PRODUCTION_READINESS.md). The application runtime was not started by the systemd probes.

## Phase A offline remediation

On 2026-12-02, the tested source tree `01a59fbd622596d96487ae2931ab967839466961` was verified to match the tree on `main` after merging PR #2 at `c8ac17c374e3f99025fc7742da9851374a01ec8a`. The build logs refer to the local test commit `c04a9a0233fa9c44bcad4d946135816c735480a2`. The verification used Debian 13 x86-64 with synthetic SQLite state and media. [Phase A pull request](https://github.com/nocusham/ucon-trailcam-smtp/pull/2) · [Merge commit](https://github.com/nocusham/ucon-trailcam-smtp/commit/c8ac17c374e3f99025fc7742da9851374a01ec8a)

| Check | Result and scope |
| --- | --- |
| CPython 3.13.5 and 3.14.4 | Each passed 516/516 tests, `pip check`, the development bundle check and disposable installation. Unit templates were rendered. |
| Maintenance on CPython 3.13.5 | Update, rollback, backup rotation and uninstall passed. A `SIGKILL` during program replacement left the startup interlock active. Recovery verified the previous program and preserved current SQLite receipts and media. |
| Compatibility refusal on CPython 3.13.5 | The old program rejected the new `delivery_resolutions` table during rollback preparation. Program, SQLite state and originals retained their hashes. |

The recorded bundle digests belong to the local test commit. Build a new bundle from the exact selected GitHub SHA for any later S5.6 review. The live provider checks, service-manager behavior on the current target and physical power-loss behavior are separate from these results. [Current release conditions](../RELEASE_ROADMAP.md)

## Phase C operator verification

Local operator checks began on 2026-12-02 on isolated Debian 13.7 x86-64 with CPython 3.13.5 and synthetic configuration, SQLite state and media. The candidate was `3a7bcc5cdd19de148ec387a216113bf559564b9c`. Maintenance started from `31ed3d5ade5e602242b3fb68bc0957934c1b7393`. [Candidate source](https://github.com/nocusham/ucon-trailcam-smtp/commit/3a7bcc5cdd19de148ec387a216113bf559564b9c) · [Previous source](https://github.com/nocusham/ucon-trailcam-smtp/commit/31ed3d5ade5e602242b3fb68bc0957934c1b7393)

| Check | Result and scope |
| --- | --- |
| Package and fresh install | `check-package.sh` passed 516/516 tests and `pip check`. `check-install.sh` verified the fresh installation and retained artifact, the CLI and rendering in both systemd modes. |
| Foreground startup interlock | The installed service entry point refused both the active and pending marker, each alone and together. With both markers absent, it passed the interlock and stopped at the disabled camera configuration. Configuration and installation marker hashes matched and the queue directory remained empty. |
| Update, rollback and rotation | `check-update.sh --rollback-rotation` applied the candidate and exercised three code rollbacks. The five latest synthetic SMTP receipts, three sealed backup groups and the protected manual and incomplete groups were present at the end of the run. |
| Interrupted recovery | `check-update.sh --recover` interrupted program exchange with `SIGKILL` after rebuilding the venv. The interlock blocked startup. Recovery verified and restored the previous program, preserved the current SQLite and media hashes, and cleared the interlock. |
| Unit rendering | Both rendered units and the derived local system probe contained the active-marker, pending-marker and completed-installation conditions. `systemd-analyze verify` exited during working-directory setup in the isolated workspace. |

SHA-256 of the bundle built by the package check was `58691a07a6693f5787d30ca79595142d3dd8d734d322559921d46059d1751e9f`. The foreground and unit-condition checks used the separately built and verified install bundle `83b5aec3a71593cc8a6815b57bda3082b09353785045240d2563700217536810`.

### Debian LXC User systemd

The owner reported a passing target run on 2026-12-02 in a disposable Debian 13 x86-64 Proxmox LXC with CPython 3.13.5 and systemd `257.13-1~deb13u1`. The fresh installation and static unit verification passed for candidate `3a7bcc5cdd19de148ec387a216113bf559564b9c`. Both the install and the interrupted update used the target-built candidate bundle with SHA-256 `14fc0f34e1669e17ccd3d22de86c2c774c3aab48865e82bf8a18e0d362e32b8d`. [Target procedure](../LXC.md#phase-c-operator-verification)

The temporary User systemd unit used the three generated startup conditions and a local probe with a readiness file. Each synthetic marker was checked on its own with the completed-installation marker present. The controlled interruption then exercised the actual update path in the same disposable installation.

| Start attempt | `ConditionResult` | `ActiveState` | `MainPID` | Ready |
| --- | --- | --- | --- | --- |
| Completed installation | `yes` | `active` | `1517` | `yes` |
| Pending maintenance marker | `no` | `inactive` | `0` | `no` |
| Active maintenance marker | `no` | `inactive` | `0` | `no` |
| After the controlled interruption | `no` | `inactive` | `0` | `no` |
| After verified `--recover` | `yes` | `active` | `1575` | `yes` |

Recovery reinstated previous program `31ed3d5ade5e602242b3fb68bc0957934c1b7393`. Configuration, SQLite and media hashes matched the pre-interruption values, including the latest synthetic SMTP receipts in SQLite. The operator report confirmed removal of the temporary unit. Phase C passed for the intended User systemd mode. [Release roadmap](../RELEASE_ROADMAP.md)

## Revierwelt SMTP import (2026-12-02)

The supplied test report records a standalone SMTP probe to `smtp.revierwelt.de` from an isolated Linux test LXC with Python 3.13 in a virtual environment. The probe used source commit `56bd4882e27302575db6fdfa8b4eed1073f8190b` and a dedicated Revierwelt test device. Both synthetic 5120 × 2880 JPEGs passed local JPEG validation and SHA-256 checks. The agent environment reported a temporary DNS resolution failure before the test moved to the LXC. [Probe source](https://github.com/nocusham/ucon-trailcam-smtp/blob/56bd4882e27302575db6fdfa8b4eed1073f8190b/tools/smtp_probe.py) · [Revierwelt setup guide](https://wiki.revierwelt.de/index.php/knowledge-base/wildkamera-per-e-mail-mit-revierwelt-verbinden/)

| Port | Transport during the send | JPEG size | SMTP acceptance | Portal import |
| --- | --- | ---: | --- | --- |
| 5025 | Plain SMTP (`none`) | 1,025,236 bytes | Confirmed | Confirmed |
| 5465 | Implicit TLS 1.3 with certificate and hostname verification disabled for that send | 1,021,695 bytes | Confirmed | Confirmed |

Both ports returned `EHLO 250` and advertised `SIZE 10485760` (10 MiB). The 5025 value came from a separate greeting check. The 5465 value came from the connection that sent the JPEG. SMTP `SIZE` refers to the full message. Portal import evidence covers the two tested JPEGs. The report matched the portal entries to the two logged sends and left an earlier entry for the 5025 image unattributed. [SMTP SIZE specification](https://www.rfc-editor.org/rfc/rfc1870)

### Server verification on port 5465

| Preliminary check | Observed result |
| --- | --- |
| Implicit TLS with system CAs | Certificate verification failed with code 18 (`self-signed certificate`). |
| STARTTLS | The client timed out waiting for the SMTP greeting. |
| Implicit TLS with the presented certificate added to local trust | Hostname verification failed with code 62 because the certificate identity differed from `smtp.revierwelt.de`. |

The report observed the same certificate before and during the diagnostic send. The forum-reported port 5465 carried the diagnostic JPEG over TLS with certificate and hostname verification disabled. The later probe on that port failed with verification enabled. The project tracks camera-to-portal acceptance on the documented port 5025. The bridge's TLS transport uses Python's default verification context. [Bridge transport](../../src/ucon_trailcam_smtp/smtp_transport.py) · [Python TLS context](https://docs.python.org/3.13/library/ssl.html#ssl.create_default_context) · [Forum report on port 5465](https://forum.wildundhund.de/posts/5562371/)

## Revierwelt SMTP certificate verification (2026-12-07)

The owner tested implicit TLS on `smtp.revierwelt.de:5465` with Python 3.14.4 and the default trust configuration. Certificate verification failed with code 18 (`self-signed certificate`) before SMTP authentication or submission. A separate certificate capture with SNI received a certificate whose sole DNS SAN, `devextern03`, failed the hostname check for `smtp.revierwelt.de`. The initial probe did not record a fingerprint. SMTP acceptance and portal import were untested in this run. [Full verification report](REVIERWELT_PORT_5465_TEST_REPORT.md)

## Revierwelt DL04 live delivery (2026-12-12)

The operator ran the installed candidate `869f3a33fd2f3ccf6a6a38b815cb6e096cc4e179` with one DL04, a fresh queue and a dedicated Revierwelt test device. The bridge used the documented `smtp.revierwelt.de` port 5025 route with plain SMTP and single-image delivery. [Revierwelt setup guide](https://wiki.revierwelt.de/index.php/knowledge-base/wildkamera-per-e-mail-mit-revierwelt-verbinden/) · [Acceptance issue](https://github.com/nocusham/ucon-trailcam-smtp/issues/30)

| Check | Operator evidence |
| --- | --- |
| Cloud and SD original | The worker discovered one new photo event and verified the SD original. The capture time was 08:50:08 UTC (09:50:08 CET). The JPEG measured 5120 × 2880 pixels and 264,116 bytes. |
| SMTP acceptance | The worker submitted one message with one JPEG. The acceptance receipt recorded 08:51:15 UTC (09:51:15 CET) and state `sent`. The cycle finished with zero failures. |
| Portal import | The operator confirmed the image appeared in the test portal. The supplied screenshot showed a 09:51 CET entry with the matching event timestamp and JPEG metadata. |

The result verifies one DL04 original from capture through the bridge to Revierwelt on port 5025. [Verification scope](../PRODUCTION_READINESS.md)

## XEGA XG-23 and UBox interim results (2026-12-04)

The supplied December 2–4 tests on a dedicated UBox account verified authenticated device selection, complete SD day lists, two byte-verified MP4 downloads in separate relay sessions and one controlled new SD entry observed twice. The bounded cloud lists were empty with cloud storage disabled. The companion JPEG matched an independent SD copy in a reconstructed app transfer. [Interim analysis and SDK comparison](XG23_UBOX_EVIDENCE.md)

## XEGA XG-23 and UBox follow-up (2026-12-04)

All six authenticated relay attempts completed their requested reads. Three sessions returned the same complete 23-entry list, including reconnects after 429.552 and 30.530 seconds. Two independent companion JPEGs passed the device checksum, and one matched the SD reference byte for byte. A separate controlled motion increased the SD list from five to six unique entries, and two complete reads confirmed the same new key. The 21 supplied offline tests passed an independent rerun. Automatic original still capture remains unverified. [Follow-up evidence](XG23_UBOX_FOLLOWUP.md)

## XEGA XG-23 original-photo compatibility review (2026-12-04)

The operator confirmed SD video and motion detection enabled and found no automatic still setting in the menus checked. One elapsed intraday query returned both boundary entries natively and two filtered keys that matched the complete day reference. The second companion JPEG matched an independent SD copy by size and SHA-256. Generic MP4 selection also matched an independent copy byte for byte. All 21 supplied probe tests and four supplemental checks passed offline. The bridge's five matcher tests passed. In a separate synthetic check the ten-second entry was refused as an H4 still candidate and the still control matched. A direct automatic still with an independent SD match remains open. [Compatibility review and reader checks](XG23_UBOX_COMPATIBILITY.md)

## DEATTI DL04 recording mode and preview (2026-12-05)

The owner's December 4–5 test report covers a DEATTI DL04 (H4) with firmware `2167.0.13.46` and Ucon Android `2.0.13` in a separate post-L3 test window. SD video storage was enabled and cloud video storage was disabled. Both app-selected modes remained visible after restarting Ucon and reconnecting. The initial picture mode was confirmed again after the final trial. All test times below are CET. [Capture mode comparison](../UBOX_RESEARCH.md#post-l3-capture-mode-comparison)

The control capture recorded the advanced-settings exchange `960` / `961`. On December 4, both mode changes produced **IOCTRL 74 on channel 0** through the authenticated P4P/KCP relay. The 12-byte body used **zero-based offset 6** with value `0` for video and `1` for picture, with zeroes in the other positions. In both captures, `74` was sent after selecting the mode and before leaving the settings page. The response `75` contained 12 zero bytes. Its formal field semantics remain open. [SDK IOCTRL interface](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/relay.py#L320-L332) · [SDK settings identifiers](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/sdcard.py#L24-L31)

On December 5 the test probe used a fresh authenticated SDK v0.1.16 relay session for each write. Two picture-to-video-to-picture trials returned the expected `75` reply for each write. Ucon confirmed the selected mode in both directions. The `961` payloads compared before and after the app changes were byte-identical at 368 bytes. A separate SDK readback of the mode remains open.

| Mode at the marked motion | Native SD entry | Media checked |
| --- | --- | --- |
| Picture after the first SDK restoration | 10:14:15, activity type 4, length marker 65535 | File type 3 original JPEG, 314,616 bytes. The SD download passed size, JPEG signature and camera-metadata MD5 checks. A local SHA-256 was calculated. |
| Video after the second SDK switch | 10:28:58, activity type 4, length 5 | Playable Ucon card export, 469,995-byte MP4 with 5.132 s of HEVC at 2560 × 1440 and AAC. Both tracks decoded. |
| Preview of the same video event | 10:28:58, uniquely matched in a complete list of 22 entries | File type 2 JPEG, 5,868 bytes, all five blocks received and camera-metadata MD5 matched. The owner visually confirmed the same preview in Ucon. |

The JPEG preview and MP4 refer to the same activity. Independent physical SD copies are still needed to compare the original photo and MP4 byte for byte and to determine whether the preview is stored as a separate file. [Project SD file retrieval](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/src/ucon_trailcam_smtp/h4_download.py)

The supplied mode probe uses an operator-confirmed picture baseline, checks a 368-byte settings response before the video write, and attempts a picture-mode write in a separate session after a handled interruption or completed trial. Ucon supplies the final mode readback. The supplied preview probe selects one specific event by time, activity type and duration and delegates the file transfer to the project SD reader. Offline stubs confirmed the normal write sequence, interruption and unexpected-reply paths, refusal on an invalid settings response and rejection of an ambiguous preview match. The live results are from the operator report.

## S5.6 DL04 live acceptance (2026-12-12)

The operator verified single-original delivery and restart on a private installation of candidate `869f3a33fd2f3ccf6a6a38b815cb6e096cc4e179`. The development ZIP SHA-256 was `d277192bf39a78ce681d88b57a346a3bb7144b7fffa2281e73b897005e2b0f12`. The measured run used a fresh queue after an earlier attempt with two captures. [Candidate PR](https://github.com/nocusham/ucon-trailcam-smtp/pull/27) · [Acceptance issue](https://github.com/nocusham/ucon-trailcam-smtp/issues/29)

| Check | Operator evidence |
| --- | --- |
| DL04 original | The worker retrieved one 5120 × 2880 JPEG of 250,843 bytes for the photo captured at 08:03:29 UTC (09:03:29 CET). |
| TLS delivery | The worker reported one verified image, one sent message and a successful cycle on the implicit TLS route. The operator downloaded the JPEG from the test inbox and its SHA-256 matched the stored download receipt. |
| Restart | A separate worker invocation on the same queue recognized one known cloud event and found zero photos ready for SMTP. The cycle reported zero failures. The query returned the same single Message-ID and the same last SMTP attempt timestamp. The operator confirmed that the inbox still contained one message for the test photo. |

Phase F passed for this DL04, candidate and single-image TLS route. [Revierwelt delivery](#revierwelt-dl04-live-delivery-2026-12-12) has a separate live record. Live grouped delivery and broader UBIA event completeness remain open. Phase G records the publication and production decision. [Verification scope](../PRODUCTION_READINESS.md) · [Release roadmap](../RELEASE_ROADMAP.md)

## Photo email regression (2026-12-12)

[PR #40](https://github.com/nocusham/ucon-trailcam-smtp/pull/40) reports **541/541 application tests** passing on Python 3.12 at [`07b146eac623`](https://github.com/nocusham/ucon-trailcam-smtp/commit/07b146eac623bbc1c4fb3ac808d5ac1c33dd30be). The run covered default and custom time zones, daylight saving transitions, grouped messages and historical delivery. A synthetic MIME check with the installed wheel verified the German text, unchanged attachment bytes and a half-hour time zone in the subject and both body timestamps. [Photo email settings](../CONFIGURATION.md#photo-email-time-zone)

The DL04 live runs above used the earlier candidate `869f3a33fd2f`. The updated email format has offline coverage. Live grouped delivery remains open.

## XG-23 offline suite (2026-12-12)

[PR #42](https://github.com/nocusham/ucon-trailcam-smtp/pull/42) imported the [sanitized reader tests](https://github.com/nocusham/ucon-trailcam-smtp/tree/519da015361d451403d2ce0e26f25603798a2805/research/xg23) at `519da015361d` for step 1 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41). On Debian 13 x86-64 with GCC 14.2.0, **all 25 tests passed** on both CPython 3.12.16 and 3.13.5. Socket creation was blocked and the camera SDK was absent.

The suite adapts the 21 follow-up tests and adds four synthetic checks for packet lengths, buffered frames, intraday filtering and rejection of a companion JPEG during an original transfer. These four checks differ from the [supplemental checks in the December 4 review](XG23_UBOX_COMPATIBILITY.md#standalone-reader-checks). Run this suite separately from the application tests. [Command and coverage](../../archive/research/xg23/README.md#run-from-the-repository-root) · [Sources and privacy](../../archive/research/xg23/README.md#provenance-and-privacy)

The wheel check verified 49 runtime Python files and the development bundle check verified 12 payload files. Both excluded the research code. The tests used synthetic data. Automatic XG-23 still capture, continuous event intake and an SDK-independent DL04 session still require live evidence.

## Internal camera interface (2026-12-12)

Step 2 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) was checked at [`8abb62e377bf`](https://github.com/nocusham/ucon-trailcam-smtp/commit/8abb62e377bff50cc9ff124e0c1a4a6e6b290ac3) on Debian 13.7 x86-64 with GCC 14.2.0. Each run used synthetic fixtures and isolated environments. [Interface and responsibilities](../INTERNAL_CAMERA_LIBRARY.md#read-only-interface) · [Test commands](../../tests/README.md)

| Suite | CPython 3.12.16 | CPython 3.13.5 | Scope |
| --- | ---: | ---: | --- |
| Camera interface | 51/51 | 51/51 | 25 cases per simulated reader and one isolated source import check. Both readers also passed against each wheel. The SDK was absent and Internet sockets were blocked. |
| Application | 592/592 | 592/592 | Includes the 51 interface tests. Reference dependencies including SDK 0.1.16, mocked external services and local UDP loopback. |
| Separate XG-23 suite | 25/25 | 25/25 | No SDK. Socket creation blocked. |

Both wheel checks matched 53 runtime Python files to source. Both development ZIPs passed the 12-file payload and manifest checks. The archives excluded the research code and retained the SDK requirement. Dependency checks passed in both application environments.

The simulations covered UID selection, session cleanup, complete inventories, exclusive photo matching and original integrity. They cannot establish real Ucon login, relay readiness, remote closure or DL04 media equivalence. There was no live account, camera or SMTP session. The [earlier DL04 acceptance](#s56-dl04-live-acceptance-2026-12-12) applies to the SDK candidate.

## Ucon account discovery (2026-12-12)

Step 3 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) was verified at [`abca0c8a2502`](https://github.com/nocusham/ucon-trailcam-smtp/commit/abca0c8a2502de7d24ce7a6fb493907b424a386c) on Debian 13.7 x86-64 with GCC 14.2.0. The [Ucon account provider](../INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) uses HTTPX and the standard library. The tests used synthetic data and temporary directories. [Test instructions](../../tests/README.md#camera-interface-without-the-sdk)

| Suite | CPython 3.12.16 | CPython 3.13.5 | Scope |
| --- | ---: | ---: | --- |
| Camera package without the SDK | 69/69 | 69/69 | 51 interface tests plus 18 Ucon account tests. Internet sockets were blocked. |
| Application with reference dependencies | 611/611 | 611/611 | Includes the 69 tests above and a separate comparison against the SDK-backed service path. External services were mocked. The traffic test used local UDP loopback. |
| Separate XG-23 suite | 25/25 | 25/25 | No SDK. Socket creation blocked. |

The [reference comparison](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_account_reference.py) used a fixed synthetic UUID and two password fixtures, including non-ASCII text and surrounding spaces. Both paths produced matching HTTP methods, URLs, headers and JSON bodies for login and device discovery. Both selected the same configured UID from the second list position.

The [account tests](../../tests/test_ucon_account.py) cover missing and duplicate UIDs, account isolation, stale relay credentials, session expiry, bounded backoff, login blocking, redirects, malformed responses and secret-free diagnostics. The wheel checks matched 54 runtime Python files to source. Both builds passed the account and interface checks without the SDK. Both development ZIPs passed the 12-file payload and manifest checks. The research code remained outside both artifacts. Dependency checks passed.

No live Ucon login, camera connection or SMTP submission took place. Live token lifetime, portal compatibility and DL04 relay readiness still need evidence. The service continues to use SDK 0.1.16.

## DL04 session probe (2026-12-12)

The offline portion of step 4 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) was checked at [`c81ecbca3597`](https://github.com/nocusham/ucon-trailcam-smtp/commit/c81ecbca35971d7b328a28b4e82494698a139987) on Debian 13.7 x86-64. The [reader](../INTERNAL_CAMERA_LIBRARY.md#dl04-read-only-session) and [checkout probe](DL04_READ_SESSION.md) used synthetic inputs. [Test instructions](../../tests/README.md#camera-interface-without-the-sdk)

| Suite | CPython 3.12.16 | CPython 3.13.5 | Scope |
| --- | ---: | ---: | --- |
| Camera interface and account without KCP or SDK | 69/69 | 69/69 | Internet sockets blocked. |
| Camera and checkout probe without the SDK | 99/99 | 99/99 | The 69 above, 22 relay tests and 8 probe tests with KCP 0.1.6. Internet sockets blocked. |
| Application with reference dependencies | 643/643 | 643/643 | Includes the 99 above and two additional relay reference checks. External services mocked. UDP loopback allowed for local traffic tests. |
| Separate XG-23 suite | 25/25 | 25/25 | No SDK. Socket creation blocked. |

Two [in-memory KCP peers](../../tests/test_dl04_relay.py) exercised matching and stale bindings, fragmented and queued RDT frames, acknowledgements, unexpected replies, deadlines and cleanup. An additional regression caught an initial media frame being discarded across datagrams. The corrected reader handles this case while still ignoring replies begun before the read acknowledgement. The [probe tests](../../tests/test_dl04_session_probe.py) checked private preflight, exact UID selection and a fresh socket, conversation and device password after a simulated 300-second idle interval.

The [synthetic comparison](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_relay_reference.py) covered 1,501 datagram lengths from 16 through 1,516 bytes. Wake, Ucon session request, bind, settings read, outbound KCP and logout bytes matched the SDK-backed service path with its DL04 corrections. A separate local UDP check used a simulated relay on loopback with two sessions one second apart on each interpreter. Both reads reached readiness and released their local sockets. Both remote closes remained unconfirmed.

Both wheels matched all 56 runtime Python files and passed 91 SDK-free camera tests outside the checkout. The eight additional probe tests use checkout-only code. Both development ZIPs passed the 12-file payload and manifest checks. The ZIPs and wheels exclude research and checkout tools. A fresh Python 3.12.16 environment passed `deploy/check-package.sh`, including dependency checks, installed imports, CLI help and all 643 application tests.

No live Ucon login, camera wake or SMTP submission occurred. The actual DL04 relay, firmware replies, close correlation, battery cost and reconnect after real idle remain unverified. Keep step 4 open for the [authorized hardware check](DL04_READ_SESSION.md).

## Guided DL04 field checks (2026-12-13)

Step 4 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) continued at [`252372edbb90`](https://github.com/nocusham/ucon-trailcam-smtp/commit/252372edbb90cb2c36d290e38de395cf5d3ea1fa) on Debian 13.7 x86-64. [Test commands](../../tests/README.md#camera-interface-without-the-sdk) · [Operator guide](DL04_READ_SESSION.md)

| Suite | CPython 3.12.16 | CPython 3.13.5 | Scope |
| --- | ---: | ---: | --- |
| Interface and Ucon account | 73/73 | 73/73 | No SDK, KCP or network. |
| Camera and checkout tools | 132/132 | 132/132 | Includes the 73 above. In-memory KCP, synthetic HTTP, no SDK or network. |
| Full application | 676/676 | 676/676 | Includes the 132 above. Reference SDK and local UDP allowed. External access blocked. |
| Camera tests against the built wheel | 95/95 | 95/95 | No SDK. Checkout tools excluded. |
| Separate XG-23 suite | 25/25 | 25/25 | No SDK or sockets. |

The [guided tests](../../archive/tests/test_dl04_field.py) exercise single-login operation, two sessions, overlapping observations, an unknown trigger, multiple same-second events, clock changes, expiry and a separate phone phase. The handoff test ends the online command before entering the offline timer. It checks that the timer neither reads credentials nor constructs the probe and that the request and socket counts stay unchanged. It covers renewed, existing and failed phone sessions with synthetic operator input. The [account tests](../../tests/test_ucon_account.py) cover bounded samples, invalid rows, snapshot revocation and unique device readings.

The [SD fixtures](../../archive/tests/test_dl04_card.py) include generated JPEGs, log markers, opaque duplicates, SQLite and sidecars. Checks cover shutdown confirmation, a read-only mount requirement for the original card, a separate copy, ambiguous matches and time zones. [Capture fixtures](../../archive/tests/test_dl04_capture.py) cover classic PCAP and PCAPNG, both byte orders, clock offsets, ambiguous packet times, payload skipping and malformed captures. The two local UDP loopback sessions on each interpreter again checked readiness, fresh binding after one second and local cleanup.

Both wheels matched the 56 runtime Python files. Both development ZIPs passed the 12-file payload checks. A clean Python 3.12.16 installation passed `deploy/check-package.sh`, including all 676 tests. The worker and SDK pin are unchanged.

The operator reported an invalid app login after a script signed in. No live account was used to reproduce this or determine the reverse behavior. No hardware, real card, phone traffic, APK or SMTP service was used. Keep remote closure, reconnect after real idle and field acceptance open.

## DL04 relay discovery and close correlation (2026-12-13)

Step 4 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) continued at [`d2eff32773a5`](https://github.com/nocusham/ucon-trailcam-smtp/commit/d2eff32773a57428d595eba78339d2e1fafdc2b2) on Debian 13.7 x86-64. [Test commands](../../tests/README.md#camera-interface-without-the-sdk) · [Automatic and comparison modes](DL04_READ_SESSION.md#relay-selection)

| Suite | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Camera and checkout tools without the SDK or network | 153/153 | 153/153 |
| Application including the tests above, with reference dependencies | 698/698 | 698/698 |
| Camera tests against the wheel without the SDK | 110/110 | 110/110 |
| Separate XG-23 suite | 25/25 | 25/25 |

The [synthetic directory tests](../../tests/test_dl04_discovery.py) cover pinned DNS results, UID checks, ordered answers, duplicates, partial failures, conflicting votes and timeouts. [Probe tests](../../tests/test_dl04_session_probe.py) verify fresh discovery after idle, reuse of a single login and a directory-only mode without relay access. [Guided checks](../../archive/tests/test_dl04_field.py) stop before a second wake if the first-choice relay changes during reference comparison.

The [reader tests](../../tests/test_dl04_relay.py) reject wake replies for another UID, allow a peer change only before binding, and distinguish a matching binding pair from a conversation-only echo. The [SDK reference tests](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_relay_reference.py) independently verify public bootstrap pins and query encoding. The new native logout deliberately differs from the SDK layout. The running service retains its existing SDK path.

Separate loopback-only UDP checks on both interpreters accepted an ordered synthetic directory reply after rejecting a wrong UID, then exercised two local relay sessions with a fresh binding. Both wheels matched all 57 runtime Python files. Both development bundles passed their 12-file payload checks. A clean Python 3.12.16 installation passed `deploy/check-package.sh` including all 698 application tests.

These checks used synthetic data. No automated test contacted a real account, vendor server, camera or mail service.

## DL04 field comparison 2026-12-13

The operator ran the [guided check](DL04_READ_SESSION.md) on an authorized DL04 in photo mode at [`a8fddc92f2da`](https://github.com/nocusham/ucon-trailcam-smtp/commit/a8fddc92f2daa625b028b13c75632033810dc577) on Ubuntu 26.04.1 LTS with CPython 3.14.4. All 153 SDK-free checks passed first. The script used one Ucon login. The phone comparison began after the online process exited. The phone session remained active this time. Previous invalidations still warrant exclusive account use.

| Observation | First read | After 300 seconds of idle |
| --- | --- | --- |
| Agreement among valid directory replies | 6 of 6 | 5 of 5 |
| Eligible relays | 4 | 4 |
| First choice matched private reference | Yes | Yes |
| Settings read reached readiness | Yes | Yes |
| Local socket closed | Yes | Yes |
| Camera client count returned from one to zero | Yes | Yes |
| Logout reply length | 124 bytes | 212 bytes |
| Binding comparison by the tested revision | Unavailable | Match |

Both reader windows contained a network-wake photo on the card and no type-1 cloud candidate through the late sample. A read can cause the camera to record. The camera log corroborates both disconnects. Neither the camera log nor the replies establish relay resource release. The reader retains `close/unconfirmed`. Timeout handling has synthetic coverage.

The first walk included a PIR wake and a skipped save. There was no corresponding SD or cloud photo. The second walk produced two PIR photos and two distinct type-1 cloud candidates. Each had a unique same-second match to a PIR entry with an HD path. The shutdown window contained another PIR photo. Cloud sampling had already stopped. These observations distinguish a sensor wake from a saved photo and from cloud visibility. They cannot establish general cloud completeness.

### Independent observations for later steps

- The Ucon UI required live view before enabling TF. The app returned ten list entries. All ten matched the corresponding SD index records on start second, length and both source bytes. Opening the list automatically transferred ten previews and one full-size network-wake image. All eleven transfers passed the advertised MD5 and matched the card bytes in a separate private comparison. This result leaves the independent reader's list and motion-original comparisons open.
- Both index copies matched. The observed linear layout had a 12-byte header and 12-byte records. The first four bytes of each record carry UTC seconds. Folder dates, filename times and logs used camera wall time. Each indexed still had a preview and an HD path in the full private copy. Additional JPEGs remained outside those pairs. The checkout reader intentionally limits the files it reads around the test windows.
- A separate offline review of the official client showed both native logout reply lengths. Both carried a return route and binding pair at the same offsets. The outgoing logout carries the return route just before that pair in the body. The earlier reader put it in a header field. A zero route masked that difference in one observation. The tested script retained no raw replies, so the first script binding comparison stays unknown.

### Offline verification after the field run

[`40c8f7419119`](https://github.com/nocusham/ucon-trailcam-smtp/commit/40c8f7419119bf86b743f4c5092e8f5021854e05) corrects logout routing and checks both reply layouts. The [relay tests](../../tests/test_dl04_relay.py) exercise a nonzero route, mismatched fields, an unrecognized length and timeouts. The [field](../../archive/tests/test_dl04_field.py) and [card](../../archive/tests/test_dl04_card.py) tests cover the optional live-view window, split timestamps, duplicate and conflicting indexes, preview exclusion and skipped saves.

| Synthetic checks | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Camera and checkout tools without the SDK | 164/164 | 164/164 |
| Application including those checks | 709/709 | 709/709 |
| Camera tests against the wheel without the SDK | 113/113 | 113/113 |
| Separate XG-23 suite | 25/25 | 25/25 |

Both interpreters passed local UDP directory and reconnect checks, wheel inspection and ZIP verification. Loopback peers exercised both native reply lengths with a nonzero return route. A fresh Python 3.12.16 environment passed `deploy/check-package.sh` including the application suite. The revised logout still needs a live check. Verify the route and binding comparisons on the next authorized camera visit. The service, SDK pin, queue and SMTP path remain unchanged.

## DL04 SD inventory 2026-12-13

The [step 5 comparison](DL04_SD_INVENTORY.md) at [`a16774f2b70a`](https://github.com/nocusham/ucon-trailcam-smtp/commit/a16774f2b70a181dbfeb6069de95f313dc1633a1) was verified offline. The earlier field run supplied the rationale for fixed historical bounds and independent card evidence. It did not exercise this reader.

| Synthetic checks | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Camera and checkout tools without the SDK | 201/201 | 201/201 |
| Application including those checks and the pinned SDK reference | 757/757 | 757/757 |
| Camera tests against the wheel without the SDK | 135/135 | 135/135 |
| Separate XG-23 suite | 25/25 | 25/25 |

- [Native tests](../../tests/test_dl04_sd.py) exercised fragmented frames, a 255-row page, repeated and missing pages, inconsistent totals, overlapping timestamps, malformed replies, stale data and transport cleanup. A short explicit empty native response succeeded. The pinned SDK missed the corresponding short RDT response in simulation. The paired check withheld a result.
- [Operator tests](../../archive/tests/test_dl04_inventory.py) covered both daylight-saving transitions, private index pairs, ambiguous cloud candidates, failure before login and a card mismatch at the excluded end. The [SDK comparison](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_inventory_reference.py) used two distinct bindings, one mocked account login and a simulated 300-second idle interval. Both paths returned 258 unique synthetic records in different page orders. The same 256 remained after half-open filtering. Differences in raw status and extra trailing rows failed the comparison.
- A separate local UDP check on each interpreter used a one-second gap between synthetic peers. Both paths issued the same five controls and returned the same two records. The final drain acknowledged the trailing settings response. The two peers exercised 124- and 212-byte logout replies with a nonzero return route. Both local sockets closed. Remote release remained unconfirmed.
- Both interpreters passed wheel inspection and development ZIP verification. A fresh CPython 3.12.16 environment passed `deploy/check-package.sh`. The checkout comparison, tests and research stayed outside the distributed wheel and ZIP.

**Follow-up.** The [paired DL04 run](#dl04-paired-sd-inventory-2026-12-13) subsequently checked both time boundaries, pagination and the revised 212-byte logout fields. The [original comparison](#dl04-paired-motion-original-2026-12-13) followed in step 6. Service integration and endurance testing remain open.

## DL04 wide list attempt 2026-12-13

The operator ran [`0e88268c214e`](https://github.com/nocusham/ucon-trailcam-smtp/commit/0e88268c214ea160cb6f195521e78e341948f6dd) on the authorized DL04 using CPython 3.14.4. The 48 focused tests and both local preflights passed. The wider selection contained 256 indexed stills before the exclusive end. The query also includes padding and can contain other types of recording.

- All six directory replies agreed. The first choice matched the private reference. The reader received settings and a KCP acknowledgement for the list batch. It reported no rejected KCP datagrams.
- The native read stopped at `list/invalid` with zero accepted pages and no known total. No SDK session followed. This revision did not distinguish a frame size rejection from a page header or length failure. The evidence cannot establish the cause, a camera limit, an empty result or a difference between the two readers.
- The revised logout received a 212-byte reply with zero status and matching conversation, binding and route. The local socket closed. This establishes reply correlation for that layout. Relay resource release and a live check of the revised 124-byte case remain open.

[`ace75d515940`](https://github.com/nocusham/ucon-trailcam-smtp/commit/ace75d5159404da07fb25a51b0cb8ec719317bc6) adds [bounded rejection diagnostics](DL04_SD_INVENTORY.md#diagnose-a-rejected-native-list) without changing the query, relaxing validation or retaining payloads. On both CPython 3.12.16 and 3.13.5, 206 SDK-free camera and tool checks, 763 application tests including those checks, 140 SDK-free wheel tests and 25 separate XG-23 tests passed. Loopback peers exercised a nonzero channel field and an oversized page, trailing responses, local closure and preservation of the first error. These are synthetic cases. The [follow-up](#dl04-deferred-list-total-2026-12-13) exercised these diagnostics on the same interval.

## DL04 deferred list total 2026-12-13

The operator repeated the wide query on CPython 3.14.4 at [`38b018131b27`](https://github.com/nocusham/ucon-trailcam-smtp/commit/38b018131b2780545d8cf770b8f4f4bd21ff0792) after 54 focused tests. The native reader rejected the first page with `count_exceeds_total`. Its bounded diagnostic drain observed the following three coherent response shapes. The SDK session never opened.

| Response | Body bytes | Rows | Reported total | Byte 6 | Distinct selected still keys found on this page |
| --- | ---: | ---: | ---: | ---: | ---: |
| First | 1,020 | 126 | 0 | 0 | 126 |
| Second | 1,020 | 126 | 0 | 0 | 118 |
| Last | 116 | 13 | 265 | 1 | 12 |

Every apparent timestamp fell in the padded request. The row counts sum to 265. The independent index comparison predicts 256 selected stills, eight other entries and one excluded upper-edge still. The per-page matches agree with that distribution. They cannot establish uniqueness across pages or prove full record equality. The 212-byte logout reply again echoed the route and binding, with zero status. The socket closed locally. Relay resource release remains unconfirmed.

The [pagination change](https://github.com/nocusham/ucon-trailcam-smtp/commit/2db2920d1f2c07c8d83a54e567fabbb994c24288) holds intermediate rows until a validated terminal total covers every distinct key. The checkout SDK adapter supplies the verified final total to copies of the intermediate headers for the staged reader. A regression test reproduces the rejection by the unadapted service. The installed service, SDK dependency and outbound commands remain unchanged.

| Offline check | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Camera and checkout tools without the SDK | 213/213 | 213/213 |
| Application including those checks | 776/776 | 776/776 |
| Camera checks against the wheel without the SDK | 147/147 | 147/147 |
| Separate XG-23 suite | 25/25 | 25/25 |

Synthetic UDP loopback sessions on each interpreter returned 265 unique records and selected 264 after half-open filtering. Separate tests cover missing and malformed terminal pages, repeats, contradictory totals, byte preservation in the adapter and card differences on other recording types. The [paired hardware run](#dl04-paired-sd-inventory-2026-12-13) reused the interval of the earlier diagnostic run.

## DL04 paired SD inventory 2026-12-13

The operator ran the [wide comparison](DL04_SD_INVENTORY.md) at [`120b8b6c6ff6`](https://github.com/nocusham/ucon-trailcam-smtp/commit/120b8b6c6ff635d0a612ae58fe81a88667743ce9) on Ubuntu 26.04.1 with CPython 3.14.4. All 67 focused tests passed. Offline preflight found 256 indexed stills, 264 selected records and 265 records including the time padding. The two sessions used the same historical interval and one authorized DL04. The measured idle interval before the second session was 300.93 seconds.

| Observation | Independent reader | SDK list path with checkout adapter |
| --- | ---: | ---: |
| Agreeing directory replies from six targets | 3 of 3 received | 6 of 6 received |
| Eligible relays / rank of private reference | 4 / 1 | 4 / 1 |
| Wakes | 1 | 1 |
| Rows per page | 126 + 126 + 13 | 126 + 126 + 13 |
| Distinct records / repeats | 265 / 0 | 265 / 0 |
| Selected / included start / excluded end | 264 / 1 / 1 | 264 / 1 / 1 |
| Motion stills / network stills | 140 / 116 | 140 / 116 |
| Matched cloud candidates / same-second groups | 2 / 0 | 2 / 0 |
| Selected keys only in index / only in reader | 8 / 8 | 8 / 8 |

**List comparison passed.** Both readers observed two full pages with a deferred total and a final total of 265. Byte 5 followed zero-based order in this sample. Its use as a cursor remains unproven. The SDK adapter verified final coverage and supplied the total in copies of the intermediate headers. The record bytes were unchanged. The installed service still rejects this layout. Both readers agreed on the full ordered list, the half-open selection and both guard regions. The only record outside the selection was the still exactly at the exclusive end.

**Card comparison.** Every selected still key and the excluded end still matched the private index. Each earlier cloud candidate had one exclusive motion-still match. There were no same-second groups in this sample. Ambiguous cases remain covered by [synthetic tests](../../archive/tests/test_dl04_inventory.py). No file was requested and no image bytes were compared.

Full index equality failed for both the selected and padded sets. The eight unmatched index entries fall outside the established still format. The private card inventory also contained eight MP4 files. Four of the eight index entries had corresponding MP4 name components in the available log by time of day, milliseconds, length and event marker. This supports a video interpretation for that subset. The run retained only totals, so the differing fields were unknown at that point. The [paired original run](#dl04-paired-motion-original-2026-12-13) later isolated the status byte using the same wide interval.

**Session closure.** Both sessions received 212-byte logout replies with zero status and matching conversation, binding and route. Both sockets closed locally. Exit `2` with `comparison.equal=true` reflects unconfirmed relay resource release. A live check of the revised 124-byte case remains open. The operator heard a click on each wake. Its cause and any associated recording are unknown.

**Offline follow-up.** [`84433af7fbb6`](https://github.com/nocusham/ucon-trailcam-smtp/commit/84433af7fbb6623e0477ff09762aa1c5d2ee9c6f) adds [aggregate field counts](DL04_SD_INVENTORY.md#4-interpret-the-result) for future checks. The counters were absent from the hardware revision. A [synthetic pair](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_inventory_reference.py) reproduces agreement between readers with eight differing keys per side using invented field values. Additional tests cover overlapping differences, adjacent seconds and ambiguity even when one key already matches exactly. These checks leave acceptance and network behavior unchanged.

| Offline check | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Focused list tests | 70/70 | 70/70 |
| Camera and checkout tools without the SDK | 215/215 | 215/215 |
| Application including the checks above | 779/779 | 779/779 |
| Camera tests against the wheel without the SDK | 147/147 | 147/147 |
| Separate XG-23 suite | 25/25 | 25/25 |

Local UDP loopback with two synthetic peers, wheel inspection and development ZIP verification passed on both interpreters. A fresh CPython 3.12.16 environment passed `deploy/check-package.sh`. Original-file retrieval remains a separate step.

## DL04 motion original offline 2026-12-13

The [step 6 comparison](DL04_ORIGINAL.md) at [`8eb822767a1b`](https://github.com/nocusham/ucon-trailcam-smtp/commit/8eb822767a1bacf572b16461ef48b06395c3aec1) reuses the historical field interval and an independent card copy. It requires a unique motion still and compares exact bytes, file length, camera basename, recording identity, UTC second, decoded dimensions, camera MD5 and local SHA-256. The reference runs the service's download function without overrides.

### Prior observations used for the checks

Offline review of the [earlier Ucon session](#independent-observations-for-later-steps) found 11 filename matches to camera-local time, indexed milliseconds, length and suffix. All 367 observed file blocks had a count consistent with the metadata size and a zero-based number consistent with the byte offset. Each short last block occupied a 1,200-byte slot padded with zeros. These observations cover ten previews and one network-wake HD photo. They establish the layout used for the checks. The [paired PIR download](#dl04-paired-motion-original-2026-12-13) was a separate hardware run.

### Synthetic verification

| Offline check | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Focused list and original suites | 105/105 | 105/105 |
| Camera and checkout tools without the SDK | 233/233 | 233/233 |
| Application including the checks above | 814/814 | 814/814 |
| Camera tests against the wheel without the SDK | 165/165 | 165/165 |
| Separate XG-23 suite | 25/25 | 25/25 |

- [Native tests](../../tests/test_dl04_original.py) used generated JPEGs, real KCP endpoints in memory, fragmented replies, reordered blocks and repeated blocks. They rejected previews, unsafe and unexpected names, incomplete transfers, invalid counts, offsets or padding, wrong identities, missing checksums, corruption and a contradictory repeat after apparent completion.
- [Paired tests](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_original_reference.py) used a generated private card layout, a single simulated account login, two bindings, independent lists and a simulated five-minute interval. Both download requests matched the current reference. A disagreement with the first card file stopped the second wake. A changed second list stopped the SDK file request. The SDK temporary directory was removed on success and handled failures.
- A separate UDP loopback run used a one-second gap between synthetic peers. Both readers listed 265 records across three pages, selected 264 and reconstructed the same 447-block JPEG. The file bytes, native name, dimensions and SHA-256 matched the generated source. Both peers saw the same seven controls and transport acknowledgements. Local sockets closed and remote release remained unconfirmed.
- Wheel inspection and development ZIP verification passed on both interpreters. A fresh CPython 3.12.16 environment passed `deploy/check-package.sh`. Ruff and mypy checks covered the camera library and checkout tools. The installed download paths and pinned SDK remain unchanged.

## DL04 paired motion original 2026-12-13

**Passed for one previously recorded PIR still.** The operator ran the [original comparison](DL04_ORIGINAL.md) at [`b6ef565581af`](https://github.com/nocusham/ucon-trailcam-smtp/commit/b6ef565581af3b94f6c7da5c8d46f633caf27272) on Ubuntu 26.04.1 with CPython 3.14.4. All 105 focused tests passed on that revision. Offline preflight found two cloud candidates, 256 indexed stills, an exclusive match and a valid HD and preview pair. The operator reported at least one later recording since copying the card. The historical interval remained fixed.

Both downloads matched each other and the independent HD copy byte for byte. Checks passed for the recording key, UTC capture second, native name, byte count, decoded JPEG dimensions, MD5 and SHA-256. The expected camera basename came from the private index and the camera wall-clock zone. Each transfer supplied its own positive size and camera MD5. The second session used the checkout adapter for the deferred **list** total and the unchanged service download function for the **file**.

| Observation | Independent reader | SDK reference |
| --- | ---: | ---: |
| Agreeing directory replies from six targets | 5 of 5 received | 6 of 6 received |
| Eligible relays / rank of private reference | 4 / 1 | 4 / 1 |
| Wake datagrams / binding requests | 1 / 5 | 1 / 5 |
| Distinct list records / selected | 265 / 264 | 265 / 264 |
| Original read through verification | 1,243 ms | 1,625 ms |
| Session through local close | 8,177 ms | 8,302 ms |
| Logout reply length / local close time | 68 bytes / 15 ms | 68 bytes / 15 ms |

**Transfer and timing.** The independent reader received a 60-byte metadata body and all 260 expected blocks, with no repeats and a zero-padded final slot. Both requests were acknowledged. Its relay socket sent 26,380 and received 641,366 UDP payload bytes over the session. It counted 517 accepted KCP datagrams, no rejected ones and no oversized datagrams. The SDK report omits partial traffic counters. These host observations exclude directory and account traffic and cannot establish SIM or battery use. The original read times differ by 382 ms in this pair. The SDK time includes temporary file handling. A single fixed-order pair cannot establish a performance advantage or repeatability.

**Inventory.** Both readers returned 265 distinct records in the same order across three pages of 126, 126 and 13 records. No duplicates or guard differences occurred. The same 140 motion and 116 network stills matched the index. Both previous cloud candidates had exclusive matches. Only the chosen motion still was downloaded in each session.

All eight previously differing entries outside the still set had one index key and one reader key at the same second. No ambiguous seconds or unpaired keys remained. Length and raw event matched in all eight comparisons. The raw status differed in all eight. This accounts for the key differences without evidence of eight missing files. The counters do not reveal the transmitted values, their meaning or the contents of those files. Keep the raw status in the identity check. Full selected and padded index equality both remained false.

**Closure.** The second session started 300.813 seconds after the first context exited. Both sockets closed locally. Each 68-byte logout reply contained the conversation bytes and a nonzero four-byte word at offset 16. The probe reports only whether the word was zero. Its value and meaning are unknown. The reader checks binding and return route only for 124- and 212-byte replies, so the two null fields indicate checks that did not run. Successful reconnect confirms another read was possible after this gap. It cannot establish when the relay released resources. Exit `2` with `comparison.equal=true` and `both_match_card_hd=true` preserves `close/unconfirmed`.

**Offline follow-up.** [Synthetic tests](https://github.com/nocusham/ucon-trailcam-smtp/commit/bffaf79539c8ec7e9139f4dd2bcb001bc6158202) cover the eight status-only differences, a changed PIR status that must block metadata and the second wake, and two 68-byte responses with invented nonzero words. An additional UDP loopback run used a generated 260-block JPEG and 68-byte replies. Both readers reproduced the original and left remote release unconfirmed. The hardware revision and the follow-up have identical runtime and checkout tool code. Wheel and development ZIP verification passed on both interpreters. A fresh CPython 3.12.16 environment passed `deploy/check-package.sh`.

| Offline check after the field run | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Focused list and original suites | 107/107 | 107/107 |
| Camera and checkout tools without the SDK | 233/233 | 233/233 |
| Application including the checks above | 816/816 | 816/816 |
| Camera tests against the wheel without the SDK | 165/165 | 165/165 |
| Separate XG-23 suite | 25/25 | 25/25 |

## DL04 measurements and private capture 2026-12-14

[Step 6.1](../INTERNAL_CAMERA_LIBRARY.md#dl04-measurement-plan) follows the [paired motion original](#dl04-paired-motion-original-2026-12-13). The [measurement code](https://github.com/nocusham/ucon-trailcam-smtp/commit/7442cf0fca1254b9213eb0bcdbd2ae9fdd5b90fd) covers account selection, directory collection, both relay readers and local cleanup. The [review follow-up](https://github.com/nocusham/ucon-trailcam-smtp/commit/ddf1e5571fbd282795202a6f0e2f2f97c54e4281) checks individual attempts and preserves incomplete capture results on later review.

| Check on `ddf1e5571fbd` | CPython 3.12.16 | CPython 3.13.5 |
| --- | ---: | ---: |
| Focused DL04 and SDK reference tests | 228/228 | 228/228 |
| Camera and checkout tools without the SDK | 257/257 | 257/257 |
| Application including the checks above | 842/842 | 842/842 |
| Camera tests against the wheel without the SDK | 167/167 | 167/167 |
| Separate XG-23 suite | 25/25 | 25/25 |

**Controlled traffic.** An additional local UDP check on both interpreters used synthetic peers, three list pages, a generated 260-block image and 68-byte logout replies. Both readers reproduced the test file and closed locally. Each run sent 1,094 datagrams carrying 699,416 payload bytes across the two sessions and both directions. Private send and receive traces matched byte for byte and in order per direction. These are socket payloads. The [recorder tests](../../tests/test_dl04_record.py) separately exercise synthetic Ethernet PCAPs, clock jumps, failed startup, insufficient space, stalled or replaced files, damaged tails, a missing packet hidden by a surplus in the next session and failed offline review. [Paired checks](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_original_reference.py) reconcile all relay phase counters and cover a recorder failure during transfer. An additional in-memory comparison wrote synthetic Ethernet frames alongside real KCP processing. On each interpreter the live checks and offline review both accepted 76 frames, with all 34 sent and 30 received relay datagrams accounted for. The DNS and HTTPS frames in this comparison were synthetic.

**Distribution.** Wheel and development ZIP checks passed on both interpreters. A fresh CPython 3.12.16 environment also passed `deploy/check-package.sh`. Ruff and mypy checks passed over the camera and checkout measurement code. The optional [resolver](../../tools/requirements-capture.txt) and capture commands stay out of the worker dependencies and package.

**VM check.** On Ubuntu 26.04.1 with Python 3.14.4 and Ubuntu's `passt` package, an unprivileged namespace started and wrote a private mode-`0600` PCAP. On `7442cf0fca12` all 50 selected recorder, directory and SDK original tests passed. The [DNS check](DL04_MEASUREMENTS.md#check-the-recorder-without-a-login) returned exit `0` and six frames, including one DNS request and one reply. The capture was readable, aligned and complete through process exit with no detected truncation or malformed frames. The drop count is unknown. No HTTPS, directory or relay traffic occurred. Offline review on `ddf1e5571fbd` confirmed the same six frames and left attempt reconciliation unset for the DNS-only test. Local preflight verified the same historical interval, 256 stills, two cloud candidates and one exclusive target with its private HD and preview references.

### Recorded DL04 original comparison

The owner ran [the paired command](DL04_ORIGINAL.md#4-run-once) on [`ddf1e5571fbd`](https://github.com/nocusham/ucon-trailcam-smtp/commit/ddf1e5571fbd282795202a6f0e2f2f97c54e4281) with automatic capture, the established wide interval and the same independent HD reference. Both transfers matched on all eight checks, including exact bytes. Both readers received 260 distinct blocks, verified 311,713 JPEG bytes and reported zero duplicate blocks at the application layer. The 265 list records agreed in order over three pages. Of 264 selected entries all 256 stills matched the card. The eight other differences were again confined to the raw status.

| Measurement | Independent reader | SDK reference |
| --- | ---: | ---: |
| Account through device selection | 554 ms, fresh login | 623 ms, reuse |
| Directory DNS / parallel query duration | 713 / 263 ms | 4 / 259 ms |
| First valid / third agreeing reply from query start | 23 / 173 ms | 22 / 172 ms |
| Wake datagrams / binding requests | 1 / 5 | 1 / 5 |
| First media from relay start | 4,179 ms | 4,177 ms |
| First media to initial settings reply | 2,273 ms | 1,908 ms |
| List request through validated list | 268 ms | 310 ms |
| Data request to last required block | 842 ms | 887 ms |
| Original read through verification | 1,208 ms | 1,245 ms |
| Temporary file handling within the read | No temporary file | 429 µs |
| Relay attempt through local close | 8,378 ms | 8,088 ms |
| Account access through local close | 9,909 ms | 8,975 ms |
| Sent relay datagrams / UDP bytes | 464 / 22,640 | 542 / 26,556 |
| Received relay datagrams / UDP bytes | 454 / 541,297 | 543 / 655,054 |
| Decoded media before stop, frames / payload bytes | 123 / 43,291 | 108 / 37,389 |
| Decoded media after stop, frames / payload bytes | 6 / 5,221 | 8 / 1,936 |

The two relay starts used separate bindings with 301.153 seconds from the first session exit to the next relay start. All six directory replies agreed each time. The first of four eligible relays matched the private reference both times. The recorded directory DNS times differed by 709 ms. This fixed-order comparison used one fresh login followed by reuse. It cannot establish a reader speed advantage. Clock offsets and separately rounded durations can differ by one millisecond.

**Capture reconciliation.** The private Ethernet recording passed review with 2,113 frames, both DNS and encrypted HTTPS directions, aligned clocks, no malformed or truncated frames and no socket read at its buffer limit. The recorder supplied no drop count. Each attempt reconciled independently. The summed phase counters matched the relay sockets and the recorded traffic. Directory counts were 12 sent and 12 received datagrams carrying 720 and 1,824 UDP payload bytes. Relay counts were 1,006 sent and 997 received datagrams carrying 49,196 and 1,196,351 UDP payload bytes. Every aggregate packet and payload difference was zero.

**Traffic after the file.** Relay payloads in both directions totaled 563,937 and 681,610 bytes. The SDK session carried 117,673 more bytes in this pair. Of that difference, 74,728 bytes fell in the socket phases from the last required block through closure. These phases counted 37,344 bytes on the independent path and 112,072 bytes on the SDK path. They include the final drain, outgoing acknowledgements and logout. Neither session reported a repeated image block to the application.

**Offline follow-up.** [The additional review](https://github.com/nocusham/ucon-trailcam-smtp/commit/76e64c81a2390abcd63fa339e9c5489583bca807) compares repeated inbound KCP PUSH segments within each attempt and flow. Its [synthetic cases](../../tests/test_dl04_record.py) cover changed fragment numbers and payloads, different flows and conversations, mixed ACKs, invalid batches and repeated file responses after the final block. This version passed 230 focused tests, 259 SDK-free tests and 844 application tests on each interpreter. Wheel tests, the separate XG-23 suite and the clean package check passed again. The additional pass runs only during [offline review](DL04_MEASUREMENTS.md#check-repeated-traffic).

**Private capture review.** On the VM, the offline command returned `0` for the same 2,113 frames and preserved the original `probe_exit=2`. It found no malformed relay batches or conflicting PUSH payloads under the same flow, conversation and sequence number.

| Incoming KCP observation | Independent reader | SDK reference |
| --- | ---: | ---: |
| PUSH segments including repeats | 522 | 645 |
| Repeated sequence with matching fragment and payload | 121 | 259 |
| Of those, complete single-PUSH file response shapes (263) | 110 | 194 |
| UDP datagrams made entirely of repeated PUSH segments | 114 | 211 |
| UDP payload bytes in those datagrams | 145,368 | 269,061 |
| Such datagrams captured after the last block mark | 28 | 85 |
| Such datagrams captured after the logout request mark | 0 | 0 |

The difference in incoming datagrams containing only repeated PUSH segments was **123,693 UDP payload bytes**. All other relay traffic combined, including outgoing packets and mixed datagrams, totaled 418,569 and 412,549 bytes respectively. The 6,020-byte difference in the opposite direction yields the observed net difference of 117,673 bytes. This arithmetic explains the volume difference in this pair. It does not identify a cause, a loss rate, a reader advantage or an achievable saving.

The SDK socket consumed 12 datagrams during close, including one logout reply. The capture showed no repeat-only packet arriving after the logout request mark. Socket phases measure when the client handled data. Packets may already be queued. In step 7 retain both observations, check for order effects and compare repeated traffic separately from verified bytes. Keep the existing drain, validation and logout behavior unchanged.

**Closure and limits.** Both local sockets closed. Both 212-byte replies contained the conversation, binding and route echoes and a zero status word. The [previous original pair](#dl04-paired-motion-original-2026-12-13) instead had two 68-byte replies. Neither response layout establishes remote resource release. The command returned `2` with `both_match_card_hd=true`, `capture.status=checked` and `close/unconfirmed`. The two device snapshots reported the same battery and signal readings. There is no independent carrier measurement or evidence about the source of a SIM recommendation in this run.

## DL04 reader order and series review 2026-12-14

The [step 7 checkout changes](https://github.com/nocusham/ucon-trailcam-smtp/commit/725ff1de25066b28e088e91122ab20116d3322f7) support the [bounded comparison](DL04_SERIES.md). The [step 6.1 pair](#recorded-dl04-original-comparison) is a separate historical baseline. The following automated checks use synthetic inputs.

| Offline checks | CPython 3.12.16 | CPython 3.13.5 | CPython 3.14.4 |
| --- | ---: | ---: | ---: |
| Application | 862/862 | 862/862 | 862/862 |
| DL04 and SDK reference tests | 248/248 | 248/248 | 248/248 |
| Camera and checkout tools without the SDK | 267/267 | 267/267 | 267/267 |
| Camera tests from the unpacked wheel without the SDK | 167/167 | 167/167 | 167/167 |
| Separate XG-23 suite | 25/25 | 25/25 | 25/25 |

These suites overlap. The application baseline passed 844 tests on 3.12 and 3.13 before the changes. Development wheels and ZIPs passed inspection on all three interpreters. Clean package checks also passed all 862 tests on each interpreter. Ruff and mypy passed on the changed tools. An extra mypy run checking untyped bodies in imported modules reported the same 14 findings in five unchanged files on the baseline and the test commit.

**Two reader orders.** The [paired tests](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tests/test_sdk_original_reference.py) exercise the independent reader and SDK 0.1.16 against separate in-memory KCP peers. In each order they use one mock login, two device selections, fresh directory checks, a controlled 300-second wait and two locally closed sockets. Tests wrap both readers' actual synthetic datagrams in generated Ethernet frames. The recorder, live review and offline series review agree on the verified JPEG and exact UDP totals. DNS, HTTPS and directory traffic in these recordings is synthetic. The regular UDP loopback test records its payloads privately.

**Failure handling.** A wrong card image, incomplete SDK file, local close error or failed recorder after the first read prevents the second session. A different second list blocks file retrieval and preserves the reader labels. A changed first-choice relay blocks the second wake. [Offline capture tests](../../archive/tests/test_dl04_series.py) cover missing proof, changed KCP data, incomplete and surplus traffic, mixed inputs, duplicate recordings and failed attempts. Synthetic differences in both orders exercise the sign and sample count of each contrast.

**Additional controlled comparison.** On each interpreter, two separate four-pair simulations used the proposed orders, a generated 260-block JPEG and 265 list entries across three pages. Each simulated capture had 1,880 frames. In one series the first and second positions received 121 and 259 extra copies of single-PUSH file datagrams regardless of reader. The order-balanced contrasts recovered 138 extra PUSH segments for the second position and zero for the reader. Assigning the 259 repeats to the SDK in both positions instead gave 138 for the reader and zero for position. Neither application saw duplicate file blocks. These injections check the arithmetic and attribution of a known difference. They cannot establish why traffic repeated on hardware.

**Operator setup.** The operator checked out [`7f85cb186b5a`](https://github.com/nocusham/ucon-trailcam-smtp/commit/7f85cb186b5a76e783a4cc47e4c2a478dfee18d2) in a separate environment running Python 3.14.4. Dependency checks and all 63 selected recording, series and original comparison tests passed. Offline preflight found the same 256 stills, two cloud candidates and one exclusive target with its HD and preview references. Reviewing the old 2,113-frame recording again returned 121 and 259 repeats. The series tool correctly excluded it from new pairs because the comparison evidence was only printed. The new isolated DNS check recorded five frames, including one query and one reply, with aligned clocks and no detected malformed or truncated frames. Drops remain unknown.

### Recorded DL04 reader-order series

**Result.** Four of four [planned pairs](DL04_SERIES.md#bounded-plan) passed offline review. Each reader verified the same 311,713-byte motion original on all four attempts. The independent reader received more repeated KCP PUSH segments and used more relay UDP payload bytes in **every pair**, including both orders. The extra traffic varied from 16,682 to 180,069 bytes per pair. Neither application saw a duplicate file block.

**Conditions.** The operator started each pair separately on `7f85cb186b5a` with automatic private capture and reviewed it before any further access. All four runs used one DL04 in photo mode, the same card and the same wide historical window. The revision and private target matched across runs. Each first reader logged in. After the first verified read and local closure, the tool waited 300 seconds before the second reader reused authorization. Both readers refreshed device selection and directory results and opened separate bindings. The intervals between pairs varied.

In the tables numbered by pair, cells show **first / second** in execution order. The gap runs from session exit to the next relay start, including the second account and directory checks. Session durations exclude the scheduled pause. Each original call includes verification.

| Pair | First reader | PCAP frames | Gap, ms | Original, ms | Relay to local close, ms | Account to local close, ms |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | SDK | 1,989 | 300,968 | 1,403 / 1,284 | 8,027 / 7,904 | 8,923 / 8,586 |
| 2 | Independent | 1,826 | 300,908 | 1,407 / 1,127 | 8,110 / 7,964 | 10,940 / 8,613 |
| 3 | Independent | 2,162 | 300,900 | 1,279 / 1,244 | 7,720 / 7,911 | 8,830 / 8,617 |
| 4 | SDK | 1,820 | 302,581 | 1,154 / 1,186 | 8,085 / 7,791 | 9,768 / 10,144 |

**Read checks.** All lists had 265 entries on three pages with no duplicates. The two readers agreed within each pair. The 264 selected entries included 140 motion and 116 network stills matching the card index. The eight other entries showed status differences against the card. Their meaning remains open. All eight transfers delivered 260 blocks each. Both readers matched the HD card copy and one another on recording identity, capture second, native name, size, dimensions, MD5, SHA-256 and exact bytes.

**Attempts and timeouts.** Each session sent one wake and five binding requests. No session needed a replacement or a second transfer. Wake acknowledgement took 16–35 ms and binding took 4,106–4,124 ms. All first choices matched the private relay reference. The first valid directory reply took 19–23 ms and the third agreeing one took 168–189 ms. Directory queries sent 48 datagrams (2,880 bytes) and received 45 (6,840 bytes). Every received reply agreed. No DNS timeout or rejected reply was reported.

Two independent-reader sessions waited for missing directory replies. In pair 2 the reader went first and collected five replies in 2,002 ms. In pair 4 it went second and collected four in 2,004 ms. All other sessions received six replies in 279–377 ms. The shared discovery code retained the full collection window and majority checks. In pair 4 the independent session finished 294 ms sooner from relay access but took 376 ms longer from account access. The directory wait makes a ranking by total time misleading.

#### Relay traffic and repeated data

All four automatic recordings passed live and offline checks with 7,797 frames in total. Directory and relay UDP packet and byte counts reconciled per attempt and direction. No truncation, malformed frames, invalid relay batches or conflicting PUSH payloads were detected. The recorder supplied no drop count. The relay sockets sent 3,695 datagrams (178,152 bytes) and received 3,636 (4,360,041 bytes). The 4,538,193-byte total excludes directory, DNS, HTTPS and network headers.

| Pair | Repeated PUSH segments | Repeat-only bytes | Other relay bytes | Total relay bytes | Total bytes, second − first |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 99 / 191 | 112,487 / 237,518 | 410,700 / 405,436 | 523,187 / 642,954 | +119,767 |
| 2 | 165 / 32 | 205,296 / 35,150 | 411,888 / 401,965 | 617,184 / 437,115 | −180,069 |
| 3 | 206 / 160 | 258,500 / 199,350 | 401,834 / 405,209 | 660,334 / 604,559 | −55,775 |
| 4 | 87 / 102 | 92,497 / 121,501 | 425,592 / 413,270 | 518,089 / 534,771 | +16,682 |

[Repeat-only bytes](DL04_MEASUREMENTS.md#check-repeated-traffic) count inbound UDP payloads made entirely of repeated PUSH segments. Mixed datagrams and all outbound traffic stay in the remainder. The independent reader had 383,331 more repeat-only bytes and 11,038 fewer other bytes. This accounts for the 372,293-byte net difference. Decoded media and the verified JPEG already contribute to the network totals.

| Totals over four reads per reader | Independent | SDK |
| --- | ---: | ---: |
| Sent relay UDP bytes | 94,360 | 83,792 |
| Received relay UDP bytes | 2,360,883 | 1,999,158 |
| Total relay UDP bytes | 2,455,243 | 2,082,950 |
| Of those, repeat-only bytes | 822,815 | 439,484 |
| Repeated inbound KCP PUSH segments | 664 | 378 |
| Decoded media frames before / after stop | 407 / 23 | 428 / 26 |
| Decoded media bytes before / after stop | 150,453 / 8,881 | 162,302 / 16,150 |

| Pair | All inbound PUSH | Repeats shaped like file responses | Repeat-only datagrams | Of those, captured after last block | Socket bytes from last block through close | Logout reply bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 483 / 569 | 83 / 182 | 88 / 186 | 10 / 71 | 13,512 / 94,032 | 212 / 212 |
| 2 | 552 / 412 | 157 / 25 | 161 / 28 | 94 / 0 | 123,808 / 168 | 68 / 68 |
| 3 | 576 / 540 | 199 / 152 | 202 / 156 | 73 / 56 | 96,512 / 74,232 | 52 / 212 |
| 4 | 490 / 485 | 61 / 85 | 73 / 96 | 20 / 21 | 26,712 / 28,032 | 212 / 212 |

Of 1,042 repeats, 944 had the shape of one complete file data response in a single PUSH. The capture showed 345 of 990 repeat-only datagrams arriving after the last block mark and none after the logout request mark. Socket processing can occur later than packet arrival. The socket column includes both directions, drain and closure. These observations overlap and cannot identify packet loss or achievable savings.

**Closure.** All eight local sockets closed. Five 212-byte logout responses had zero status and matching conversation, binding and route echoes. The two 68-byte responses had a nonzero status word and a conversation echo. The 52-byte response had zero status without a matching conversation echo. The shorter responses did not establish the binding or route. Remote release remains unconfirmed. Every live pair returned `2` with `close/unconfirmed` on both sessions, `both_match_card_hd=true` and a checked capture. The final offline review returned `0` with four eligible pairs, no exclusions and no mixed inputs.

#### Reader and position differences

Each reader column shows the median and range of four observations. The last two columns use [paired differences with equal weight per order](DL04_SERIES.md#interpret-the-results). They are calculated from the individual pairs before rounding. Negative values mean a lower measurement for the SDK or for the second position, respectively. All 17 contrasts from the VM report matched a separate calculation from the individual measurements. Additional rows use the same arithmetic on the reported milestones.

| Measurement | Independent | SDK | SDK − independent | Second − first |
| --- | ---: | ---: | ---: | ---: |
| Account to selection, ms | 441.5 (310–556) | 437 (300–1,029) | +113.5 | −344 |
| Directory DNS, ms | 138 (4–293) | 10.5 (4–277) | −67.75 | −210.25 |
| Directory queries, ms | 1,185 (279–2,004) | 355.5 (339–377) | −806.5 | +21.5 |
| Relay to first media, ms | 4,210.5 (4,202–4,230) | 4,229.5 (4,193–4,252) | +12.75 | −15.75 |
| First media to settings reply, ms | 1,672.5 (1,526–1,778) | 1,818.5 (1,560–1,953) | +125.25 | +41.25 |
| List request to validation, ms | 269 (261–272) | 284 (275–364) | +34 | −19 |
| Metadata, ms | 186 (176–195) | 183 (180–382) | +46.25 | −44.75 |
| Data request to last block, ms | 911 (800–1,031) | 806.5 (755–871) | −103.5 | −56.5 |
| Last block through verification, ms | 189.5 (188–190) | 190 (187–191) | +0.25 | −0.25 |
| Original including verification, ms | 1,281.5 (1,186–1,407) | 1,199 (1,127–1,403) | −57 | −100.5 |
| Local close phase, ms | 16.5 (15–20) | 17.5 (16–19) | +0.5 | +0.5 |
| Relay through local close, ms | 7,847.5 (7,720–8,110) | 7,995.5 (7,911–8,085) | +115.5 | −93 |
| Account through local close, ms | 9,487 (8,586–10,940) | 8,770 (8,613–9,768) | −644.75 | −625.25 |
| Inbound KCP PUSH segments | 560.5 (485–576) | 486.5 (412–540) | −64.25 | −23.75 |
| Repeated PUSH segments | 178 (102–206) | 93 (32–160) | −71.5 | −18 |
| Repeat-only UDP bytes | 221,407 (121,501–258,500) | 102,492 (35,150–199,350) | −95,832.75 | −18,815.25 |
| Other relay UDP bytes | 408,662 (401,834–413,270) | 407,954.5 (401,965–425,592) | +2,759.5 | −6,033.5 |
| Relay UDP bytes, both directions | 630,069 (534,771–660,334) | 520,638 (437,115–604,559) | −93,073.25 | −24,848.75 |
| Socket UDP bytes after last block | 95,272 (28,032–123,808) | 20,112 (168–74,232) | −56,940 | −16,020 |

**Order.** With the independent reader first, the median SDK minus independent difference was −89.5 repeats and −117,922 bytes. With the SDK first it was −53.5 repeats and −68,224.5 bytes. The second session had more traffic in pairs 1 and 4 and less in pairs 2 and 3. A consistent penalty for going second does not explain this series. The [older pair](#recorded-dl04-original-comparison) showed the opposite reader difference on another revision and stays separate.

**Timing.** Fresh account access took 538–1,029 ms against 300–345 ms with reuse. Directory DNS took 16–293 ms first and 4–5 ms second. The SDK original call included 464–557 µs of temporary file handling. The SDK call was shorter in three pairs, while the independent reader had the shorter relay session in three pairs. First media and settings, list validation, transfer and verification contribute differently to those intervals. Use common milestones and avoid adding overlapping durations.

**SIM and battery.** The operator had a daily carrier total covering both test and unrelated traffic. There was no separate test interval, known reporting delay or comparable idle measurement. No part of the total can be attributed to this series or either reader. Battery and signal snapshots were unchanged and may be stale. Host traffic cannot establish billed SIM usage or energy consumption.

**Limits and decision.** One camera, one historical target and two pairs per order give a bounded repeatability check. Login reuse remains tied to position. DNS caching, network conditions, camera state and time can still influence the results. The cause of repeated traffic and long-term reliability remain open. Keep the existing timeouts, acknowledgements, drains and file validation. The service and SDK dependency remain unchanged.

## DL04 KCP feedback timing

The operator used the [offline analyzer](https://github.com/nocusham/ucon-trailcam-smtp/commit/d1bfed4c5977417b26ddf5ba47110e4fcbfa0119) on the [four step 7 pairs](#recorded-dl04-reader-order-series). Revalidation accepted four pairs, excluded none and found no mixed inputs across 7,797 frames. The earlier step 6.1 pair and the single service run below are separate. No new camera access was needed for this comparison.

**All 1,042 repeat PUSH copies arrived after the first observed outbound feedback for their key.** Every first arrival had a direct ACK at or before the first observed cumulative coverage, or a direct ACK alone. No key had only cumulative feedback first or lacked feedback. Equal timestamps do not establish that the signals shared a datagram.

| Host observation across four pairs | Native | Checkout SDK |
| --- | ---: | ---: |
| Distinct PUSH keys | 1,518 | 1,547 |
| Direct ACK and cumulative coverage first seen together | 1,503 | 1,486 |
| Direct ACK first or alone | 15 | 61 |
| Keys with at least one later copy | 636 | 375 |
| All repeat copies | 664 | 378 |
| Before the bulk data request | 41 | 57 |
| From the request until the last required block | 364 | 235 |
| From the last block until the logout request | 259 | 86 |
| At or after logout request | 0 | 0 |
| Datagrams containing only repeats | 645 | 345 |
| Mixed datagrams containing repeats | 3 | 4 |

| Interval in microseconds, p50 / p90 / p99 | Native | Checkout SDK |
| --- | ---: | ---: |
| First PUSH to first host feedback | 328 / 374 / 654 | 510 / 898 / 2,418 |
| Same interval for keys that repeated | 330 / 374 / 881 | 515 / 973 / 2,563 |
| Same interval for keys seen once | 326 / 375 / 654 | 509 / 876 / 2,293 |
| First PUSH to first repeat, once per repeated key | 168,871 / 236,009 / 1,656,075 | 146,165 / 1,437,678 / 1,882,568 |
| First feedback to each later copy | 166,793 / 235,667 / 1,655,823 | 143,478 / 1,437,204 / 1,882,217 |

The native reader had a shorter median interval to first feedback and more repeat copies. Within each reader the median first feedback times were similar for keys that repeated and those seen once. The capture records packets at the host interface. Application processing can lag packet arrival. The trace cannot show whether or when the peer received feedback, identify a cause, measure a loss rate or predict savings. [Counting and timing rules](DL04_MEASUREMENTS.md#compare-host-feedback) distinguish segments from datagrams and first repeats from all later copies. ACK behavior, deadlines and drain times are unchanged.

## DL04 service integration

[Step 8](../INTERNAL_CAMERA_LIBRARY.md#service-integration) added [per-camera reader selection](https://github.com/nocusham/ucon-trailcam-smtp/commit/f5fdcbd807642033615ccbca076973e5716edca5) to both download paths. The [automated test revision](https://github.com/nocusham/ucon-trailcam-smtp/commit/73905c697fe9948daac43a98f6c5a99e2020ce79) adds a repeatable service capture review and type annotations after the operator run. The installed application still requires SDK 0.1.16.

| Offline checks | CPython 3.12.16 | CPython 3.13.5 | CPython 3.14.4 |
| --- | ---: | ---: | ---: |
| Application | 901/901 | 901/901 | 901/901 |
| DL04, native service and SDK tests | 293/293 | 293/293 | 293/293 |
| Camera and checkout tools without the SDK | 272/272 | 272/272 | 272/272 |
| Camera tests from the unpacked wheel without the SDK | 167/167 | 167/167 | 167/167 |
| Native service integration outside the checkout with the installed wheel | 25/25 | 25/25 | 25/25 |
| Separate XG-23 suite | 25/25 | 25/25 | 25/25 |

Suites overlap. On each interpreter a clean environment with the pinned reference and build dependencies from the local cache passed dependency checks and the full source regression again. Wheel inspection found 61 runtime Python files, metadata and license. Each development ZIP passed the 12-file payload and digest checks. The extracted wheel matched the build, installed without dependency wheels and passed import and command help checks outside the checkout. The synthetic UDP loopback test captured the exact payloads at both sockets in private files. Other test traffic used in-memory peers or mocks.

Ruff passed on the camera package, new adapter, changed DL04 tools and focused tests. All changed Python files passed Ruff E9 and F checks. Regular mypy passed on the 17 changed runtime and tool modules with silent import following. The broader comparison against `d908e4229060` found 41 existing mypy diagnostics in 19 files on both trees with `--check-untyped-defs` over `src` and `tools`. Ruff over `src`, `tools` and `tests` reported 279 findings compared with 297 on the base, with no new diagnostics by file and message.

- [Worker and history tests](../../tests/test_native_download.py) use isolated SQLite state and two different generated originals. They cover separate bindings, due-only reservation, off-batch and off-date neighbors, same-second conflicts, clock changes, metadata and transfer failures, directory disagreement, account blocks and SDK rollback. The installed SDK route still rejects the observed deferred total.
- Local closure failure prevents a receipt. A primary read error survives cleanup. The tests interrupt storage after file synchronization, substitute a different valid JPEG and remove a receipt. None authorizes delivery. Existing receipts survive a change of reader.
- Simulated single and grouped mail covers pre-submission failures, durable Message-ID reservation, uncertain acceptance, interrupted acceptance commit, restart, retention and whole-message resolution. Historical delivery remains separate. These checks do not establish inbox delivery.
- [Service probe tests](../../archive/tests/test_dl04_service.py) use generated frames in both directions. A missing recorder prevents access. Faults before login, after device selection and before the image request stop new work while permitting bounded cleanup. The tests exercise automatic receipt reuse and direct historical download independently.

### Recorded service check

On 2026-12-15 the operator used the [recorded service probe](DL04_SERVICE.md) on [`bc7746ed0c32`](https://github.com/nocusham/ucon-trailcam-smtp/commit/bc7746ed0c32a2a696d2fb2e57d8a2e49c929581). The isolated environment passed 57 focused tests. Local preflight and recorded bidirectional DNS checks passed before account access. The automatic run used the same historical PIR still and card as step 7. A single login and one wake datagram led to one native read using the short list. The service received no card-derived expected name. The independent check verified the committed original and the local historical export against the card, including exact bytes. All 260 image blocks arrived without application duplicates. Local closure was confirmed. Remote release remains unconfirmed. No SMTP request was made.

| Private capture review | Result |
| --- | --- |
| Completion | Probe and offline review both returned 0. All 719 frames were readable, phase order and clocks aligned, DNS and HTTPS present in both directions, no detected truncation or malformed frames. Drops unknown. |
| Directory UDP | 6 sent / 6 received, 360 / 912 payload bytes. |
| Relay UDP | 329 sent / 320 received, 17,060 / 378,316 payload bytes, 395,376 total at the host. |
| Reconciliation | Zero differences from socket counts and payload bytes in either direction for both UDP scopes. |
| KCP | 384 inbound PUSH segments, 366 distinct keys, 14 repeated keys, 18 later copies, no conflicting copies. Six repeat-only datagrams carried 5,621 bytes. Three more datagrams mixed repeats with other traffic. |
| Feedback | First direct and cumulative feedback coincided for 361 keys. Direct feedback led or stood alone for five. First feedback p50 / p90 / p99 was 330 / 372 / 413 microseconds. All 18 copies arrived after first feedback and before the bulk data request. |

The operator checked phase order and timing locally using the same offline counting functions later exposed through `tools.dl04_acks --service`. This single shorter-window observation has no paired SDK control. Do not combine it with the step 7 series or infer SIM charges, battery cost or a reduction in repeats. This run exercised the automatic download and a historical export from its receipt. The [later direct historical check](#direct-historical-service-check) used a different PIR original. There was no worker endurance run, deployment or production state change.

### Direct historical service check

On 2026-12-15 the operator checked [sample selection and direct history](DL04_SERVICE.md#choose-a-single-check) at [`a38e0cf7c43e`](https://github.com/nocusham/ucon-trailcam-smtp/commit/a38e0cf7c43edb06111bf4417a38a8808df040bc). After 68 isolated tests, local reference verification and a recorded DNS check, one login and one wake datagram led to the second PIR still. A fresh test database contained no local original. The historical export matched the independently indexed card file byte for byte. It produced no automatic download receipt and sent no mail. The socket closed locally. Remote release is unconfirmed.

| Item | Observed result |
| --- | --- |
| RAW review | 1,130 checked frames, aligned phases, normal exit and offline review, bidirectional DNS and HTTPS, no detected truncation or malformed frames. Drops unknown. |
| Directory UDP | 6 sent / 5 received, 360 / 760 payload bytes. Agreement passed. |
| Relay UDP | 535 sent / 525 received, 25,504 / 636,475 payload bytes, 661,979 total. Both UDP scopes matched socket counters exactly. |
| Image | 450 distinct image blocks, no duplicate image block at the application layer. |
| KCP | 594 inbound PUSH segments, 574 distinct keys, 20 repeat copies across 20 keys. No conflicting copies. Thirteen repeat-only datagrams carried 16,532 bytes. Two more datagrams included repeats. |
| Timing | First feedback p50 / p90 / p99 was 322 / 354 / 433 microseconds. All 20 copies followed cumulative coverage. Eleven arrived before the bulk request, nine during the transfer. All nine file copies belonged to the last quarter. |

The two service checks used different originals and separate bindings. Both differed from the earlier paired series in list size and test procedure. No new controlled wide-window series was needed for these integrity checks. The short-window observations alone cannot attribute the lower copy counts to the list window.

### KCP sender clocks and file positions

The operator used the [offline transport counters](DL04_MEASUREMENTS.md#compare-host-feedback) from [`0a2b2d8a67e8`](https://github.com/nocusham/ucon-trailcam-smtp/commit/0a2b2d8a67e8110d5b1597093e41f8a88e74fe39) on the four [existing pairs](#recorded-dl04-reader-order-series) and the separate automatic service recording. The later historical run used the same analyzer. Each column has a different denominator. Do not pool service runs into the paired series.

| Host observation | Native in four pairs | SDK in four pairs | Automatic check | Historical check |
| --- | ---: | ---: | ---: | ---: |
| First direct ACK echoed first sender timestamp | 1,518 | 1,547 | 366 | 574 |
| ACK segments | 2,171 | 1,925 | 384 | 594 |
| Datagrams with one / multiple ACKs | 1,788 / 119 | 1,507 / 128 | 275 / 35 | 478 / 36 |
| Copies with advancing sender clock | 664 | 378 | 18 | 20 |
| Copies after outgoing cumulative coverage | 664 | 378 | 18 | 20 |
| Forward ticks p50 / p90 / p99 | 175 / 251 / 1,645 | 167 / 1,415 / 1,890 | 328 / 1,358 / 1,358 | 259 / 1,674 / 1,674 |
| Window in, min / median / max | 254 / 256 / 256 | 254 / 256 / 256 | 254 / 256 / 256 | 255 / 256 / 256 |
| Window out, min / median / max | 239 / 255 / 256 | 194 / 255 / 256 | 247 / 255 / 256 | 252 / 255 / 256 |
| Runs / singleton runs / longest run | 31 / 0 / 71 | 33 / 4 / 50 | 3 / 0 / 6 | 3 / 0 / 9 |
| File keys by quarter | 260 / 260 / 260 / 260 | 260 / 260 / 260 / 260 | 65 / 65 / 65 / 65 | 113 / 112 / 113 / 112 |
| File copies by quarter | 185 / 109 / 91 / 238 | 109 / 84 / 48 / 80 | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 9 |

In all four columns the first direct ACK echoed the first observed sender clock for every key. Every repeated PUSH had an advanced sender timestamp and followed observed cumulative coverage at the host. A byte-for-byte capture duplicate cannot explain those copies. No advertised window reached zero. Repeated keys often formed runs. Both readers saw file copies in all four quarters of the paired transfers. A host capture cannot distinguish return-path loss, delayed feedback processing, sender timers or traffic already in flight. These observations do not justify a change to ACK timing, receive windows, drain or logout behavior.

### Private Android capture review

The offline review counted 61 archive entries. Exact file deduplication removed 28 copies. Of the 33 distinct files, 28 had traffic on the expected IPv4 relay port, with 29 flow and KCP conversation groups. Two device groups were present. Incomplete streams elsewhere in the archive and unverified app versions limit comparisons. This is a separate observation set from the VM captures.

Five gap-free conversations from one device group carried original still transfers. Each had one accepted relay access. After matching endpoints, conversation and sequence number, removing identical repeated PUSH bodies and reassembling in order, the review found three conversations with more than one distinct original. Eleven HD requests addressed nine distinct listed recordings. In each case metadata, bulk request and block coverage agreed. The file length, camera MD5 and full JPEG decode passed for all eleven in memory. All six subsequent requests followed completion of the preceding original. The app can reuse a binding in these examples. The native worker still uses a fresh binding per original.

- File type and SD event code are different fields. Ten type-3 transfers used SD event code 3 and one used event code 4. Only the latter passed the current PIR naming and event checks. None had the 260 or 450 blocks of the independent reference pair. Neither an exact target match nor a controlled two-PIR comparison follows from this archive.
- A matching stream-stop request preceded the first SD query by approximately 30–58 ms in each of the five conversations. No newly reassembled media frames of kinds 17 or 19 were observed during the HD request intervals. Traffic could continue around stop and logout. Across the wider archive, logout replies differed in size, status and echo fields. Correlation does not prove remote release.
- The five conversations contained 2,433 distinct self-contained HD block PUSH keys and 1,738 additional copies. All 1,738 advanced the sender timestamp, 1,605 followed the first observed outbound feedback and 1,435 followed cumulative coverage. Median first feedback for HD keys was 6,557 microseconds. App capture placement, workloads, recording types, timing and network conditions differ from the VM. These observations cannot rank the clients or estimate billed data.

Only reviewed aggregates are recorded here. Raw traffic, identifiers, private paths, precise activity times, file names, digests and media remain outside the repository. See the [optional same-image plan](DL04_READ_SESSION.md#optional-same-image-comparison).

### Same-image app comparison

The operator reported three connection actions and two downloaded images in a minute-only SD display. This went beyond the intended single connection and one unambiguous selection. Treat it as an observational comparison. The app-filtered file contained 8,763 frames with no recorded length truncation or clock reversal. Completeness and drop counts cannot be established. Three groups of directory and relay requests were visible. The same conversation value recurred, and two attempts reused a flow. Separating attempts before comparing sequence numbers avoided mistaking a restart for conflicting data.

| Observation | First attempt | Second attempt | Third attempt |
| --- | ---: | ---: | ---: |
| Wake requests / replies | 48 / 47 | 52 / 51 | 44 / 44 |
| Relay access requests / replies | 16 / 0 | 16 / 0 | 1 / 1 |
| Compact alive replies / outgoing binding echoes | 12 / 0 | 12 / 0 | 69 / 69 |
| Outbound KCP datagrams | 372 | 357 | 417 |
| Before first compact reply | 49 | 53 | 0 |
| Zero route | 372 | 357 | 0 |
| Matching first compact reply | 0 | 0 | 417 |
| Distinct inbound PUSH keys / copies | 128 / 1,016 | 128 / 1,017 | 1,289 / 249 |
| Repeat-only UDP payload bytes | 608,486 | 700,702 | 296,341 |
| Relay UDP payload bytes in both directions | 742,227 | 845,284 | 1,824,216 |

The first two attempts already carried media. Every outbound KCP segment was an ACK, including many after the compact reply. Both attempts repeated every one of their 128 observed PUSH keys. No SD request was observed in either. Repeat-only datagrams accounted for 1,309,188 of their combined 1,587,511 relay payload bytes. The entire trace accounted for 3,411,727 relay payload bytes at the phone. Billed SIM usage and the physical wake count remain unknown.

Only the third attempt had an observed relay access reply, outgoing binding echoes and SD list requests. A live-stop request preceded the first list by about 39 ms. Two list requests returned 23 rows in total. Eight previews and three HD stills passed block coverage, length, camera MD5 and JPEG decoding. One extra HD still appeared before the target list. Packet order cannot determine every UI action. The two PIR originals followed in one binding. Each independently passed the reader's identity, name, size and image checks. A private content comparison on the operator's VM matched both to the indexed card originals. The same files had matched the two separate service checks. The final logout reply echoed the binding, which still cannot confirm remote release.

| PIR file metric | First reference | Second reference |
| --- | ---: | ---: |
| Verified image blocks | 260 | 450 |
| App file PUSH copies / distinct repeated keys | 51 / 41 | 85 / 79 |
| Copies after first observed feedback | 48 | 85 |
| App file copies by quarter | 0 / 11 / 20 / 20 | 7 / 15 / 41 / 22 |
| Median first app feedback for file keys, microseconds | 6,732 | 4,746 |
| File copies in corresponding single service check | 0 | 9 |

The [routing comparison](DL04_MEASUREMENTS.md#compare-host-feedback) at [`7b9c9f7fb579`](https://github.com/nocusham/ucon-trailcam-smtp/commit/7b9c9f7fb579b56ed5116a24fc60001fcdcadcfe) also covered the previous archive and six checked VM recordings. One older app attempt showed the combination of no access reply, 16 access requests, compact replies and 252 zero-route KCP datagrams. The other 28 had an access reply and no observed route disagreement after the first compact reply. On the VM all 4,448 outgoing KCP datagrams matched their first compact reply, including 1,941 native and 1,666 SDK datagrams in the paired series and 318 automatic and 523 historical datagrams in the separate service checks. All ten VM attempts had an access reply.

The zero-route pattern seen during app connection attempts was absent from the successful VM transfers. It cannot prove the relay discarded an ACK or explain all repeats. The matched images do not control for network conditions, live media, app previews, list size or observation time. The [Ucon 2.0.13 static review](UBOX_UCON_APP_ANALYSIS.md#dl04-relay-and-photo-selection) identified a path for early ACKs with a zero route. Of the 729 zero-route datagrams in the first two attempts, 102 preceded the first compact reply in their attempt (49 + 53) and 627 followed it. The recorded phone build and API level remain unknown.

### DL04 event list errors

On 2026-12-16, an offline check of [the service at step 8](https://github.com/nocusham/ucon-trailcam-smtp/commit/f5e338e5affec4829d635006115d683689d0adaf) used the [one-camera intake fixture](../../tests/test_cloud_intake.py), a temporary SQLite queue and simulated responses. It exercised [event list parsing](../../src/ucon_trailcam_smtp/cloud_api.py) and [session handling](../../src/ucon_trailcam_smtp/cloud_intake.py) on Python 3.12.16. Device discovery and credentials were simulated. No live request was made.

| Simulated event list response | Failed cycle at second 1120 | Successful response after backoff at second 1240 |
| --- | --- | --- |
| HTTP 200 with integer API code `10004` | Session retained | Same session, one login in total |
| HTTP 401 with the same body | Session cleared | New session, two logins in total |

Both cases used a 60-second polling interval. The baseline at 1000 and a successful poll at 1060 preceded the error. Both failures cleared the ready camera set, held the cursor at 1060 and deferred the poll at 1239. The next simulated success advanced the cursor to 1240. A separate device-list refresh failure with code `10004` cleared the session. A login rejection with code `20005` has its own persistent block.

The simulated success does not establish that a real expired session can recover. Stop a bounded trial on the first failed poll, including `10004`. The [ordinary service cycle](../../src/ucon_trailcam_smtp/service_cycle.py) can still dispatch alarms and previously verified images after a cloud error. The trial must prevent further submissions before those callbacks run. A check at the end of the cycle alone would be too late.

### Step 8 follow-up verification

The [revised source](https://github.com/nocusham/ucon-trailcam-smtp/commit/7b9c9f7fb579b56ed5116a24fc60001fcdcadcfe) includes the [delayed-event safeguards](../SERVICE.md#dl04-downloads-and-rollback), transport counters and [three-cycle trial](DL04_SERVICE.md#three-cycle-worker-trial). A synthetic case on the earlier candidate exposed a second identity after a successful download. The worker now waits at the polling edge before reserving a download, waits for a later successful poll after a new managed download, and rechecks exclusivity before SMTP. The history path includes unselected cloud events when checking local and remote originals. No live misdelivery was observed.

The [worker simulations](../../archive/tests/test_dl04_worker.py) exercised the actual worker loop with a mocked account, isolated SQLite state, synthetic Ethernet frames and an in-memory relay. One deferred original became eligible on the third cycle. A delayed competitor kept it on hold. Another independent event stayed pending without a second wake. A stalled recording initially allowed a second HTTP request. The revised checks require new bidirectional HTTPS payload after each request starts. Simulated one-way capture, interruption during metadata and a failed download stopped subsequent work. The probe allows bounded logout and local closure on an error.

| Overlapping offline suites | CPython 3.12.16 | CPython 3.13.5 | CPython 3.14.4 |
| --- | ---: | ---: | ---: |
| Application | 927/927 | 927/927 | 927/927 |
| DL04, native service and SDK tests | 318/318 | 318/318 | 318/318 |
| SDK-free source checks | 276/276 | 276/276 | 276/276 |
| SDK-free unpacked wheel checks | 167/167 | 167/167 | 167/167 |
| Native service tests outside the checkout with installed wheel | 32/32 | 32/32 | 32/32 |
| Separate XG-23 suite | 25/25 | 25/25 | 25/25 |

Each interpreter also passed the full application suite after clean installation using locally cached reference and build dependencies. Wheel inspection, isolated imports, CLI help and development ZIP verification passed. The loopback test captured raw synthetic UDP payloads in both directions. Focused Ruff checks and regular mypy across 21 changed runtime and tool modules passed. Broader comparison against `d908e4229060` found 41 existing mypy diagnostics in 19 files on both trees and 279 Ruff findings against 297 on the base, with no new diagnostics by file and message. The two hardware service runs preceded the latest per-request HTTP checks. A live worker endurance run, inbox and alarm reconciliation and operator acceptance remain open.

### Recorded cloud-only worker trial

The operator ran the [three-cycle trial](DL04_SERVICE.md#three-cycle-worker-trial) at [`7b9c9f7fb579`](https://github.com/nocusham/ucon-trailcam-smtp/commit/7b9c9f7fb579b56ed5116a24fc60001fcdcadcfe) after passing the isolated tests, preflight and recorded DNS check. Download and both mail paths were disabled. The real worker used one disposable queue and the ordinary polling loop. The initial cycle established the intake baseline. The next two queried events.

| Check | Result |
| --- | --- |
| Journal and termination | One login, one device query, two event queries, four response marks, three ordered cycle completions and exit 0. |
| RAW capture | 93 checked frames, aligned clocks, readable completion and no detected truncation or malformed frames. Drops unknown. |
| DNS and HTTPS | Three DNS requests and responses. The capture included 6,965 outbound and 21,818 inbound encrypted HTTPS payload bytes. Each cloud request passed the new two-way traffic check. |
| Camera and mail | No recorded directory or relay traffic, no wake, no queue events, no download receipts and no SMTP. |

The offline review found two directories with this program and revision. Only one matched the completed run's phase sequence, frame count and HTTPS totals. The other ended with code 1, eleven frames, no logged login or worker cycle and no recorded directory or relay traffic. It failed the recording checks. The reason is unknown. Its totals are excluded. Use a specific recording and verify completion instead of selecting the newest directory or relying on a revision alone.

The successful run verifies automatic RAW capture and cloud polling around the worker on an idle queue. It cannot verify event visibility, automatic receipt creation during a live poll, delivery, alarms or sustained operation. Those remain separate step 9 questions.

## Decisions and original sources

The superseded [privileged deployment prototype](https://github.com/nocusham/ucon-trailcam-smtp/tree/c89506433d6aab9b830acf655af2a65190ed335e) used fixed installation paths and pointer-based activation. Owner review chose a freely located private installation with explicit maintenance and no automatic activation. The previous [repository layout and checkpoint record](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/docs/REPOSITORY_LAYOUT.md) explains the earlier architecture and refactor. See the [original README](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/README.md) and [original changelog](https://github.com/nocusham/ucon-trailcam-smtp/blob/a26bb7f0296b022250a04a2179f9ab6b2fb6ee65/CHANGELOG.md) for exact chronology and measurements.

The review brief [Phase A](PHASE_A_AUDIT_PROMPT.md) is retained for context. A later report at the same audited SHA supplies independent offline evidence summarized in the [readiness matrix](../PRODUCTION_READINESS.md). It is independent of the owner checkpoints listed above.

From any checkout with the documented refactor history, original files remain accessible under the exact baseline. The command below reads the original service record.

```sh
git show a26bb7f0296b022250a04a2179f9ab6b2fb6ee65:docs/SERVICE.md
```
