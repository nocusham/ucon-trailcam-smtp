# Compare one DL04 motion original

> **Historical paired procedure.** These SDK comparisons and their commands belong to the [earlier checkout](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc). The [current tools](../../tools/README.md) perform one native read and retain offline analysis of existing pairs. This record grants no authorization for another live test.

[Step 6 of #41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) compares the same existing still through the independent reader and the installed service's SDK download function. Both results must match the HD file in the private card copy. [Offline tests](TEST_EVIDENCE.md#dl04-motion-original-offline-2026-12-13) passed. The [paired hardware run](TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) verified one motion-triggered original.

Use the same authorized DL04, installed card, [completed field run](DL04_READ_SESSION.md) and unchanged private copy used for the [SD-list comparison](DL04_SD_INVENTORY.md). No new PIR walk, phone session, card removal or manual timestamp is needed. The stored timeline omits the camera UID. The operator must confirm the camera and card before the live run.

**Before live access**, follow the [recorder setup and DNS check](DL04_MEASUREMENTS.md#prepare-once-on-the-test-vm) using `$py` from step 1. Every `--live` run automatically records a private PCAP, including failed attempts. Keep it outside the checkout.

## 1. Prepare the checkout

Use Bash in a clean checkout on Linux as a regular user. Keep the test environment outside the worker installation. Python 3.12 or later and the pinned dependencies are required. The step 5 comparison environment is also suitable if it passes the checks. Installation may need a compiler and Python headers for KCP.

```bash
umask 077
trial=$(mktemp -d "$HOME/dl04-original.XXXXXXXX")
python3 -m venv "$trial/venv"
py="$trial/venv/bin/python"
"$py" -E -s -m pip install -r requirements.txt
"$py" -E -s -m pip check
git rev-parse HEAD
"$py" -E -s -B -m unittest tests.test_dl04_sd tests.test_dl04_inventory \
  tests.test_sdk_inventory_reference tests.test_dl04_original tests.test_sdk_original_reference
```

Stop on a failed check. Retain the revision and the test summary. Do not copy any account file, media, log, capture or private index into the checkout.

## 2. Check the original offline

The camera can stay off. Supply the original field directory containing `timeline.private.json` and the root of the complete card copy. Use the camera wall-clock zone at capture. The observed DL04 used `Europe/Berlin` even on a UTC host.

```bash
read -r -p 'Completed field directory: ' field_dir
read -r -p 'Private card copy directory: ' card_dir
check=(--field-run "$field_dir" --sd-copy "$card_dir" --zone Europe/Berlin)
"$py" -E -s -B -m tools.dl04_original "${check[@]}"
```

Expect `preflight=ok`, `network=false`, `exclusive_motion_match=true` and `card_hd_and_preview_checked=true`. Without a secrets file, `account_file_checked=false` is expected. No account or camera request takes place.

- The tool requires a stable, completed field run with a successful late sample. It freezes the earliest cloud photo in a single motion window. It checks every other cloud identity, including those at the same second. The selected PIR record must be exclusive within the two-second tolerance, with no second recording at that SD second. A conflict stops the run. There is no automatic switch to a different candidate.
- The two private indexes must agree. Their UTC second and millisecond fields supply the expected local date, time and file names. A repeated local name during a daylight-saving transition is ambiguous. The tool requires one matching `HDPic` original and one matching `SNAPS` preview. Both must decode as JPEGs. Both HD dimensions must exceed those of the preview.
- A stop at `field` or `card_and_motion` calls for checking the private copy, zone, field completion and the same camera. Do not relax the checks or provide a substitute file. A stop at `sdk` requires the step 5 reference environment with SDK 0.1.16.

For an existing successful wide step 5 run, append the following option **once** and repeat preflight. It keeps the same target and uses the wider list to collect [aggregate differences for other recordings](DL04_SD_INVENTORY.md#4-interpret-the-result) without an extra wake.

```bash
check+=(--page-check)
"$py" -E -s -B -m tools.dl04_original "${check[@]}"
```

The wider option requires at least 256 indexed stills and an excluded upper-edge still. Choose one interval before going live. Both sessions use that interval.

## 3. Prepare one exclusive account window

1. Confirm the same DL04 in photo mode with the original card installed. Insert the card only when the camera is fully off. Power on, leave the scene clear and check that the host clock is synchronized.
2. Close Ucon and UBox on every device. Pause all workers, timers, jobs and scripts for the entire account. A login can invalidate other sessions. Keep them paused through both reads and the idle interval.
3. Use the same [private test file](DL04_READ_SESSION.md#prepare-a-private-test) as in step 5 with mode `0600` or `0400`. Automatic relay selection needs no IP address. If an address is present, the first directory choice must match it on both attempts. Enter only the local file path at the prompt.

```bash
read -r -p 'Private file path: ' probe_file
"$py" -E -s -B -m tools.dl04_original "${check[@]}" --secrets-file "$probe_file"
```

Expect `account_file_checked=true` and `network=false`. This checks local configuration only. Keep the system temporary directory outside the checkout, field run and card copy.

## 4. Run once

The default is `--first native`. For [step 7](DL04_SERIES.md) select the agreed order at both preflight and live access. Use `--first sdk` for the reverse order. Run exactly one pair with one command.

```bash
"$py" -E -s -B -m tools.dl04_original "${check[@]}" --secrets-file "$probe_file" --live
result=$?
printf 'Exit code %s\n' "$result"
```

Type `START` only when ready. An empty line cancels before login. Each wake may create a recording and use battery and mobile data. An audible click does not establish a PIR capture.

1. The first reader opens a fresh binding, checks the complete list against the indexed stills and requests the chosen type-3 original. An invalid or incomplete read, card mismatch or failed local close stops the run before the second wake.
2. Wait for 300 seconds without opening any app. The tool prints progress. It reuses the account, repeats exact device selection and checks the relay directory again.
3. The second reader opens a new binding. Both list sets must agree before it requests the same original. In either position the independent reader uses memory and the SDK-backed function writes inside a private temporary directory. The tool reads it back and removes the directory on normal exit and handled failures. A forced kill can leave temporary data behind. Keep it private.
4. Wait for process exit. The tool leaves workers paused. Use only one account client at a time. No settings, queue, SMTP or service changes occur.

## 5. Review the summary

Require the [capture checks](DL04_MEASUREMENTS.md#review-offline) to pass as well as the comparison. Look for `capture.status=checked` and `attempts_reconciled=true`. Compare [common timing milestones and traffic](DL04_MEASUREMENTS.md#read-the-measurements) on both attempts. Keep the PCAP private even after the SDK removes the temporary file.

| Output | Meaning |
| --- | --- |
| `inventory` and `lists` | The same [interpretation as step 5](DL04_SD_INVENTORY.md#4-interpret-the-result) applies. Check `card_stills_equal` and `lists.equal`. Other index key differences remain visible and separate from the original check. |
| `download` | Native ACKs, metadata length, expected blocks, accepted blocks, identical repeats and final padding. `rejected_at` identifies a structural check on failure. An ACK alone cannot verify a file. |
| `original_ms` | Time from the original read call through verification, including temporary file handling on the SDK path. One pair cannot establish comparative performance. |
| `against_card_hd` | Each result must match the private HD file, its expected camera name and its indexed recording. No original size or hash is supplied to fill missing metadata. |
| `comparison` | Direct comparison of both verified transfers on recording identity, UTC capture second, native name, byte count, dimensions, camera MD5, SHA-256 and exact bytes. |
| `both_match_card_hd` | Requires agreement between both paths and the independently read HD file. |
| `close`, `reply_bytes`, `status_zero` | Both 68-byte replies in the paired run contained a nonzero word. Its meaning is unknown. A conversation byte match alone cannot confirm remote release. The reader leaves the route and binding checks unset for this length. |

Successful preflight exits `0`. For a live pass require both `against_card_hd.equal` values, `comparison.equal` and `both_match_card_hd` to be true. Exit `2` with this result preserves unconfirmed relay resource release. A usage error can also exit `2` without any result. Exit `1` means cancellation, failure or a difference. Stop and review the first failure. Never retry automatically or accept a preview.

Share only reviewed aggregate JSON, the exit code, test counts and Git revision. Keep timestamps, paths, digests, images, identifiers, packet data and credentials private.
