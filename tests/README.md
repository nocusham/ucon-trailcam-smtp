# Development tests

Run from a separate repository checkout with a dedicated environment. The tests use synthetic credentials, temporary locations and mocks. Review any verification script for side effects before use, especially when invoking an optional systemd local-probe mode.

Follow the [private capture procedure](../docs/INTERNAL_CAMERA_LIBRARY.md#required-private-captures) for live tests that exchange network packets. The [UDP loopback test](test_h4_traffic.py) writes synthetic send/receive socket payloads inside a private, self-cleaning `dl04-loopback-*` temporary directory outside the checkout and removes it on teardown. Purely in-memory tests generate no network packets.

## Verification workflow

1. **Fast developer check** (core active suite in an existing dev environment):

```sh
python -m pip install -r requirements.txt
python -B -m unittest discover -s tests -t .
python -m pip check
```

2. **PR and package gate** (fresh isolated venv, wheel check, 12-file development bundle, `SDK_ABSENT=OK`, silent installed imports, and full active regression suite):

```sh
bash deploy/check-package.sh "$REF_PY"
```

| What to verify | Where |
| --- | --- |
| Runtime, receipt transitions, retry and retention | The active `tests/test_*.py` suite. Network boundaries use stubs or mock transports, and the socket traffic test uses a self-cleaning UDP loopback. |
| Optional image footer | [Synthetic JPEGs and clocks](test_image_footer.py), [MIME and receipts](test_footer_delivery.py), [worker and historical retries](test_native_download.py), [configuration](test_config_templates.py) and [update compatibility](test_config_compatibility.py). |
| Revierwelt video-to-JPEG fallback | [Motion scoring, VFR decoding, stacking and explicit HEVC + AAC test](test_video_jpeg.py), [Schema-4 delivery, footer, MIME stepdown and CLI](test_video_delivery.py), [update compatibility](test_config_compatibility.py) and [CLI help](test_cli_help.py). |
| Multi-provider foundation (Schema 4) | [Schema-4 DDL/CHECK/backup, explicit `provider`, provider-selective credentials, `config.example.toml`, `ProviderSession.api_origin`, failure isolation, identical raw UIDs, `history`, `resolve`, `video-jpeg`, retention and FFmpeg scrubbing](test_multi_provider.py). |
| UBox automatic clips | [In-memory KCP, request vectors and MP4 checks](test_ubox_relay.py) and [activity, FFmpeg, footer, delivery, failure isolation and retention](test_ubox_intake.py). Install system FFmpeg to run the video cases. |
| Internal camera interface and Ucon account | [Reader and account tests](#camera-interface-without-the-sdk) and [fixed request vectors](test_account_requests.py) check account requests, device selection and response handling. |
| DL04 session, discovery, shared P4P relay and checkout probe | [Shared P4P relay tests](test_p4p_relay.py), [in-memory KCP peers](test_dl04_relay.py), [relay directory tests](test_dl04_discovery.py), [probe tests](test_dl04_session_probe.py) and [fixed synthetic vectors](test_dl04_vectors.py) check endpoint validation, per-slot directory ports, multi-relay wake, datagrams, binding and SD request bytes. |
| DL04 SD inventories and motion originals | [Native KCP and page tests](test_dl04_sd.py) and [original block tests](test_dl04_original.py) cover pagination, deferred totals, native transfers and fail-closed validation. |
| DL04 service downloads | [Application tests](test_native_download.py) exercise two different synthetic originals, isolated SQLite state, verified file writes, both CLI paths, simulated mail, restart and refusal of unmigrated profiles. |
| DL04 recording and timing | [Synthetic PCAP, isolation and failure tests](test_dl04_record.py) require no recorder installation. [Live verification](../docs/development/DL04_MEASUREMENTS.md) is separate. |
| UBox read-only probe and camera discovery | [UBox probe tests](test_ubox_probe.py) and [multi-provider device discovery tests](test_devices.py). |
| Source layout, archive isolation and dependency boundaries | [Package layout](test_package_layout.py), [runtime and archive boundaries](test_runtime_boundaries.py), [dependency and packaging boundaries](test_dependency_boundaries.py), [release bundle](test_release_bundle.py) and [CLI help](test_cli_help.py). |
| Packaging and disposable maintenance | The development scripts in [deployment](../deploy/README.md) (including [installed smoke check](s56_installed_check.py) run by `deploy/check-install.sh`). |
| Archived milestone probes and XG-23 prototype | Completed DL04 step 4–9 probes, S5.6 UBIA evaluator, Phase A runtime audit and the standalone [XG-23 offline suite](../archive/research/xg23/README.md) live under [archive/](../archive/README.md) outside mandatory test runs. |
| Disposable Proxmox LXC and systemd probes | [Debian LXC](../docs/LXC.md). |

The tests cover rendered units and mocked SMTP. The test count alone does not establish live delivery, inbox acceptance, shared-queue behavior under arbitrary writers or crash recovery. See the [readiness matrix](../docs/PRODUCTION_READINESS.md) and the [historical test evidence](../docs/development/TEST_EVIDENCE.md) for version-specific results and archived milestone suites.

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
python -B -m unittest -v tests.test_camera_interface tests.test_ucon_account tests.test_account_requests \
  tests.test_p4p_relay tests.test_dl04_discovery tests.test_dl04_relay tests.test_dl04_vectors tests.test_dl04_sd \
  tests.test_dl04_original tests.test_native_download tests.test_dl04_session_probe tests.test_dl04_record
```

The [simulations](test_camera_interface.py) use single and repeated pages, whole and split transfers, and injected failures. The [account tests](test_ucon_account.py) use HTTPX mock transports, synthetic credentials and a controlled clock. These two suites also run without KCP. The DL04 tests use native KCP 0.1.6 with in-memory datagrams. Use Linux with a time zone database for SD mount checks and ambiguous local times. The [relay directory tests](test_dl04_discovery.py) supply simulated DNS records and connected UDP replies. All twelve suites run without a real account, camera, archived modules or SMTP access. The [live procedure](../docs/development/DL04_READ_SESSION.md) is a separate operator action.

## Installation and maintenance

Use a clean checkout with at least two schema-4 commits, a non-root Linux user and an absolute `REF_PY` pointing to a supported interpreter outside any installation. The scripts use private temporary directories, create disposable installations and can download dependencies. By default `deploy/check-update.sh` picks the first schema-4 commit as `OLD`, `HEAD` as `NEW`, and runs a negative compatibility check against the final schema-3 commit `ff188a57c96d9b6477bb99e0635e910342df2ada`. No live camera, provider or mail account is needed.

```sh
set -eu
umask 077
test -x "$REF_PY"
OLD=$(git log --reverse -S 'SCHEMA_VERSION = 4' --format=%H -- src/ucon_trailcam_smtp/queue_schema.py | head -n 1)
NEW=$(git rev-parse HEAD)
test "$OLD" != "$NEW"
test -z "$(git status --porcelain)"
bash deploy/check-package.sh "$REF_PY"
bash deploy/check-install.sh "$REF_PY"
bash deploy/check-update.sh "$REF_PY"
bash deploy/check-update.sh "$REF_PY" --rollback-rotation
bash deploy/check-update.sh "$REF_PY" --recover
bash deploy/check-update.sh "$REF_PY" --uninstall
```

The disposable installation script runs the [local source builder](../deploy/build-local.sh), checks the digest and private ZIP permissions and exercises overwrite refusal. The [installed check](s56_installed_check.py) runs outside the checkout with synthetic cloud, reader and SMTP boundaries. It verifies one managed read, two independent deliveries across worker restarts, unchanged archive bytes and the checksum of a separate labelled copy. The [maintenance fixture](../deploy/check_update_fixture.py) checks rejection of an incompatible schema-3 program, canonical schema-4 keys and UBox scan state, current receipts, uncertainty, pacing and retained originals through two updates and two program rollbacks. See [step 10 evidence](../docs/development/TEST_EVIDENCE.md#sdk-removal) and the [operator migration](../deploy/README.md#dl04-migration).
