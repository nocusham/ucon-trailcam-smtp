# One recorded DL04 service download

[Step 8 of #41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) checks the [native service adapter](../INTERNAL_CAMERA_LIBRARY.md#service-integration) against the original from a completed [field run](DL04_READ_SESSION.md). The [checkout tool](../../tools/dl04_service.py) uses a fresh queue, profile, media directory and historical export under one private recording directory. It has no SMTP, production queue or retry option. The installed worker and historical CLI do not start a recorder.

## Choose a single check

| Mode | Work in one run |
| --- | --- |
| `automatic` | Ingest the corroborated cloud event into the disposable queue. Run the worker's `download_one`, verify the committed receipt and export the revalidated local original. A second remote read is forbidden. |
| `history` | Use a separate, explicitly authorized run to request one original through the historical exporter with an empty local queue. No automatic download receipt is expected. |

Agree on one mode, time window, wake and data budget first. One login can invalidate other sessions. One wake workflow can send up to eight wake datagrams and may produce a photo. Previous host traffic cannot guarantee a SIM usage cap. Each run uses the automatic relay directory. A diagnostic reference address in a private file never becomes a fallback.

## Prepare and check offline

Use a normal user on Linux, a clean checkout at the reviewed revision and the same authorized DL04, installed card, field journal and independent private card copy as in the [original comparison](DL04_ORIGINAL.md#2-check-the-original-offline). No new motion, card removal or app session is needed. Stop at the first error. Keep private data outside the checkout and all worker paths.

The following Bash commands create a separate environment and install test dependencies from package servers. The tests use simulated peers and mail. They do not need an account.

```bash
umask 077
trial=$(mktemp -d "$HOME/dl04-check.XXXXXXXX")
python3 -m venv "$trial/venv"
py="$trial/venv/bin/python"
"$py" -E -s -m pip install -r requirements.txt -r tools/requirements-capture.txt
"$py" -E -s -m pip check
"$py" -E -s -B -m unittest tests.test_dl04_service tests.test_native_download tests.test_dl04_record
```

Supply paths privately. Use a protected [secrets file](../CREDENTIALS.md) with `UCON_ACCOUNT`, `UCON_PASSWORD` and `DL04_UID`. Pass it only via `--secrets-file`. Provide the zone actually used by the camera when it wrote the still. The following example selects automatic mode. It only checks local inputs.

```bash
read -r -p 'Completed field directory: ' field_dir
read -r -p 'Private card copy directory: ' card_dir
read -r -p 'Private secrets file: ' secrets
read -r -p 'Camera IANA time zone: ' zone
check=(--mode automatic --field-run "$field_dir" --sd-copy "$card_dir"
       --zone "$zone" --secrets-file "$secrets")
"$py" -E -s -B -m tools.dl04_service "${check[@]}"
```

Require exit 0, `preflight=ok`, `network=false` and `card_checked=true`. The reference comes from the field sample, both indexes, HD file and preview. The tool rejects a second cloud identity within four seconds. The native service adapter receives no card-derived filename, milliseconds, digest or bytes.

## Record the authorized run

1. Complete [recorder setup and the recorded DNS check](DL04_MEASUREMENTS.md#prepare-once-on-the-test-vm). Confirm synchronized time, at least 544 MiB free in the home filesystem plus room for test state, and successful bidirectional DNS capture.
2. Close Ucon and UBox on all devices. Pause every other client, worker, timer and job for the entire account, including other cameras. Confirm the same card and photo mode. Keep the scene clear, SIM and APN unchanged.
3. Run only the agreed command once. The recorder starts before access. Enter `START` only if preflight still passes and the account remains exclusive. Keep the directory path private and wait for process exit.

```bash
"$py" -E -s -B -m tools.dl04_service "${check[@]}" --live
```

The test queries the authorized device list and a nine-second cloud interval. It requires exactly one matching photo at the frozen second before directory lookup. The native reader checks the short SD window, selects one PIR still, verifies the original and closes locally. Only then does the test compare the result with the independent reference.

Require exit 0, `verified=true`, `local_closed=true`, `export_matches_card=true` and `smtp=false`. Automatic mode also requires `receipt_checked=true`. Expect `remote_release_confirmed=false`. The comparison tool's exit 2 convention does not apply here. On any failure or lost connection, preserve even a partial capture, stop and investigate offline. Never repeat the command automatically.

## Verify the saved evidence

Keep the entire recording tree private. These commands read it locally without changing it.

```bash
read -r -p 'Private service capture directory: ' packets
"$py" -E -s -B -m tools.dl04_record --review "$packets"
"$py" -E -s -B -m tools.dl04_acks --service "$packets"
```

Require [checked capture and aligned attempts](DL04_MEASUREMENTS.md#review-offline), DNS and HTTPS in both directions, no detected truncation or malformed frames and zero differences from the directory and relay socket counters. Drops remain unknown. The second command checks the ordered service phases and reports only aggregate counts and [KCP timing](DL04_MEASUREMENTS.md#compare-host-feedback). Keep this observation separate from the paired series. Share only reviewed aggregates. The capture, journal, files, manifest, paths, identifiers, hashes and database remain private.

[Recorded result and test limits](TEST_EVIDENCE.md#recorded-service-check)
