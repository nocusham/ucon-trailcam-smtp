# Development tests

Run from a separate repository checkout with a dedicated environment. The tests use synthetic credentials, temporary locations and mocks. Review any verification script for side effects before use, especially when invoking an optional systemd local-probe mode.

Follow the [private capture procedure](../docs/INTERNAL_CAMERA_LIBRARY.md#required-private-captures) for tests that exchange packets, including UDP loopback. The [loopback test](test_h4_traffic.py) retains the exact synthetic UDP payloads for send and receive as hex in a fresh private `dl04-loopback-*/udp-payloads.private.jsonl` under the system temporary directory. Keep that directory outside the checkout. This socket trace omits network headers. Purely in-memory tests generate no network packets.

```sh
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests -t . -v
python -B -m unittest discover -s research/xg23/tests -t . -v
python -m pip check
```

| What to verify | Where |
| --- | --- |
| Runtime, receipt transitions, retry and retention | The `tests/test_*.py` suite. Network boundaries use stubs or mock transports, and the socket traffic test uses UDP loopback. |
| Optional image footer | [Synthetic JPEGs and clocks](test_image_footer.py), [MIME and receipts](test_footer_delivery.py), [worker and historical retries](test_native_download.py), [configuration](test_config_templates.py) and [update compatibility](test_config_compatibility.py). |
| Revierwelt video-to-JPEG fallback | [Motion scoring, VFR decoding and stacking](test_video_jpeg.py), [Schema-v2 delivery, footer, MIME stepdown and CLI](test_video_delivery.py), [update compatibility](test_config_compatibility.py) and [CLI help](test_cli_help.py). |
| Internal camera interface and Ucon account | [Reader and account tests](#camera-interface-without-the-sdk) and [fixed request vectors](test_account_requests.py) check account requests, device selection and response handling. |
| DL04 session and checkout probe | [In-memory KCP peers](test_dl04_relay.py), [probe tests](test_dl04_session_probe.py) and [fixed synthetic vectors](test_dl04_vectors.py) check datagrams, directory, binding and SD request bytes. |
| DL04 SD inventories | [Native KCP and page tests](test_dl04_sd.py) and [operator checks](test_dl04_inventory.py) cover pagination, deferred totals and incomplete or conflicting input. |
| DL04 motion original | [KCP and block tests](test_dl04_original.py) and the [single-read probe](test_dl04_original_probe.py) exercise native downloads and independent card evidence. |
| DL04 recording and timing | [Synthetic PCAP, isolation and failure tests](test_dl04_record.py) require no recorder installation. [Live verification](../docs/development/DL04_MEASUREMENTS.md) is separate. |
| DL04 repeatability | [Offline series tests](test_dl04_series.py) check historical paired differences, failed reads, duplicate inputs and capture gaps. |
| DL04 service downloads | [Application tests](test_native_download.py) exercise two different synthetic originals, isolated SQLite state, verified file writes, both CLI paths, simulated mail, restart and refusal of unmigrated profiles. [Service probe tests](test_dl04_service.py) exercise both modes and fail the recorder before login, after selection and before bulk transfer. |
| DL04 worker capture | [Three-cycle tests](test_dl04_worker.py) exercise the real worker with a private test queue, mocked HTTP, synthetic PCAP frames and an in-memory relay. Check one login, the one-read cap, a later competitor, deferred delivery, one-way or stalled recording and cleanup after interruption. |
| DL04 delivery trial | [Pilot, endurance and restart tests](test_dl04_endurance.py) exercise separate native reads, guarded SMTP, alert priority, receipt failures and private inbox exports. See the [offline procedure](../docs/development/DL04_TRIAL.md). |
| KCP host feedback | [Offline tests](test_dl04_acks.py) cover direct and cumulative feedback, sequence wrap, ties, missing feedback, conflicts, mixed datagrams, sender clock changes, ACK grouping, repeated runs, windows and file quarters. |
| Source layout and dependency boundaries | `tests.test_package_layout`, `tests.test_runtime_boundaries`, `tests.test_dependency_boundaries` and `tests.test_cli_help`. |
| XG-23 SD reads, KCP and simulated sessions | Run the [separate offline suite](../research/xg23/README.md) with `python3 -B -m unittest discover -s research/xg23/tests -t . -v`. It needs a C compiler and runs without the camera SDK. |
| Packaging and disposable maintenance | The development scripts in [deployment](../deploy/README.md). |
| Guided DL04 checks | [Field tests](test_dl04_field.py) simulate walks, expiry and the handoff to an offline phone timer. [Card tests](test_dl04_card.py) use local photos, logs and databases. [Capture tests](test_dl04_capture.py) generate packet headers and uncertain time windows. |
| Disposable Proxmox LXC and systemd probes | [Debian LXC](../docs/LXC.md). |

The tests cover rendered units and mocked SMTP. The test count alone does not establish live delivery, inbox acceptance, shared-queue behavior under arbitrary writers or crash recovery. See the [readiness matrix](../docs/PRODUCTION_READINESS.md) and the [historical test evidence](../docs/development/TEST_EVIDENCE.md) for version-specific results and removed prototype tests.

## Camera interface without the SDK

Use a fresh virtual environment from the repository root. The [interface](../docs/INTERNAL_CAMERA_LIBRARY.md#read-only-interface) imports with the standard library alone. The [Ucon provider](../docs/INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) uses HTTPX. The transfer tests generate JPEGs with Pillow and reuse the application's image validator.

```sh
python -m pip install -c deploy/requirements-reference.txt Pillow httpx kcp
python -I -B - <<'PY'
from importlib import metadata, util
assert util.find_spec("p4p_camera_sdk") is None
try:
    metadata.version("p4p-camera-sdk")
except metadata.PackageNotFoundError:
    print("SDK_ABSENT=OK")
else:
    raise SystemExit("SDK distribution still installed")
PY
python -B -m unittest -v tests.test_camera_interface tests.test_ucon_account tests.test_dl04_relay tests.test_dl04_session_probe \
  tests.test_dl04_field tests.test_dl04_card tests.test_dl04_capture tests.test_dl04_discovery tests.test_dl04_record \
  tests.test_dl04_sd tests.test_dl04_inventory tests.test_dl04_original tests.test_dl04_series tests.test_dl04_acks
```

The [simulations](test_camera_interface.py) use single and repeated pages, whole and split transfers, and injected failures. The [account tests](test_ucon_account.py) use HTTPX mock transports, synthetic credentials and a controlled clock. These two suites also run without KCP. The DL04 tests use native KCP 0.1.6 with in-memory datagrams. Use Linux with a time zone database for SD mount checks and ambiguous local times. The [relay directory tests](test_dl04_discovery.py) supply simulated DNS records and connected UDP replies. All fourteen suites run without a real account, camera, research modules or SMTP access. The [live procedure](../docs/development/DL04_READ_SESSION.md) is a separate operator action.

## Installation and maintenance

Use a clean checkout with both commits, a non-root Linux user and an absolute `REF_PY` pointing to a supported interpreter outside any installation. The scripts use private temporary directories, create disposable installations and can download dependencies. Choose two different commits supporting schema 2. Keep the SDK-free single-route baseline `4058f55f7609` available for the independent negative check. Protect the private UDP loopback trace as above. No live camera, provider or mail account is needed.

```sh
set -eu
umask 077
test -x "$REF_PY"
OLD=$(git log -1 --format=%H --diff-filter=A -- src/ucon_trailcam_smtp/queue_schema.py)
NEW=$(git rev-parse HEAD)
test "$OLD" != "$NEW"
test -z "$(git status --porcelain)"
bash deploy/check-package.sh "$REF_PY"
bash deploy/check-install.sh "$REF_PY"
bash deploy/check-update.sh "$REF_PY" --rollback-rotation "$OLD" "$NEW"
```

The disposable installation script runs the [local source builder](../deploy/build-local.sh), checks the digest and private ZIP permissions and exercises overwrite refusal. The [installed check](s56_installed_check.py) runs outside the checkout with synthetic cloud, reader and SMTP boundaries. It verifies one managed read, two independent deliveries across worker restarts, unchanged archive bytes and the checksum of a separate labelled copy. The [maintenance fixture](../deploy/check_update_fixture.py) checks rejection of an incompatible single-route program, current receipts, uncertainty, pacing and retained originals through two updates and two program rollbacks. See [step 10 evidence](../docs/development/TEST_EVIDENCE.md#sdk-removal) and the [operator migration](../deploy/README.md#dl04-migration).
