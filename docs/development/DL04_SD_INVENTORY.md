# Compare DL04 SD lists

> **Historical paired procedure.** These SDK comparisons and their commands belong to the [earlier checkout](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc). The [current tools](../../tools/README.md) perform one native read and retain offline analysis of existing pairs. This record grants no authorization for another live test.

The [step 5 tool](../../archive/tools/dl04_inventory.py) compares a fixed historical interval in two separate sessions with the same authorized DL04. Reuse an existing [field run](DL04_READ_SESSION.md) and its private card copy. No new walk, phone recording, stopwatch or card removal is needed.

**Status** · The [paired DL04 run](TEST_EVIDENCE.md#dl04-paired-sd-inventory-2026-12-13) confirmed the same 265 records in order with a [total on the final page](TEST_EVIDENCE.md#dl04-deferred-list-total-2026-12-13). Both readers selected 264 entries. All 256 selected stills matched the index. The [paired original run](TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) found eight distinct seconds with exactly one other entry on each side. Only the raw status differed. Its meaning remains open. The default SDK 0.1.16 route runs without the checkout adapter.

**Before live access**, follow the [recorder setup and DNS check](DL04_MEASUREMENTS.md#prepare-once-on-the-test-vm) using `$compare_py` from step 1. Every `--live` run automatically records a private PCAP, including failed attempts. Keep it outside the checkout.

## 1. Prepare an isolated comparison

Use Bash in a clean checkout on Linux as a regular user. Keep this environment separate from the worker and the SDK-free field environment. Use Python 3.12 or later with a compiler and Python headers for KCP if needed. Installation needs access to a package source.

```bash
umask 077
compare_dir=$(mktemp -d "$HOME/dl04-compare.XXXXXXXX")
python3 -m venv "$compare_dir/venv"
compare_py="$compare_dir/venv/bin/python"
"$compare_py" -E -s -m pip install -r requirements.txt
"$compare_py" -E -s -m pip check
"$compare_py" -E -s -B -m unittest tests.test_dl04_sd tests.test_dl04_inventory tests.test_sdk_inventory_reference
git rev-parse HEAD
```

Stop on a failed check. Keep the revision with the test notes. The [private file](DL04_READ_SESSION.md#prepare-a-private-test) must contain `UCON_ACCOUNT`, `UCON_PASSWORD` and `DL04_UID` for the same camera. Use mode `0600` or `0400` outside the checkout. Automatic relay selection needs no IP address. If `DL04_RELAY_IPV4` is present, the first directory choice must match it on **each** attempt. A mismatch stops the probe before that wake.

## 2. Check the historical window offline

Supply absolute paths when prompted. Never paste passwords or tokens into the shell. The field directory is the original run containing `timeline.private.json`. The SD directory is a separate, unchanged copy taken after the run. Confirm which camera and card produced these files. The timeline intentionally omits the camera UID.

```bash
read -r -p 'Private file path: ' probe_file
read -r -p 'Completed field directory: ' field_dir
read -r -p 'Private card copy directory: ' card_dir
check=(--secrets-file "$probe_file" --field-run "$field_dir" --sd-copy "$card_dir")
"$compare_py" -E -s -B -m tools.dl04_inventory "${check[@]}"
```

Expect `preflight` to be `ok`, `network` to be `false` and `reference` to be `true`. Inspect `span_seconds` and the index counts. `card_stills` covers selected photos, `card_records` includes other selected recording types, and `card_padded` includes the guard interval on both sides. The timeline must come from a completed live run with a stable clock, a baseline and a second relay window. The short interval covers the first baseline second through the last second of that relay window. A later phone session and shutdown are separate observations.

The optional `--sd-copy` reads only a matching `ubia_record.db` and `ubia_record.dup` pair in one directory. Keep both in the original layout. Unknown layouts, differing copies, sidecars and duplicate record identities in the padded range stop the check. The observed linear index supplies UTC seconds, native length, raw event and status. The still check uses length 65535, event 3 or 4 and status 1. The tool also reports agreement across all indexed types separately. The tool opens no photos or logs. An indexed still alone cannot establish that the JPEG exists.

### Optional pagination and boundary check

With enough existing photos, try this **offline** before choosing the live interval.

```bash
"$compare_py" -E -s -B -m tools.dl04_inventory "${check[@]}" --page-check
```

This moves the start to the 256th most recent indexed still through the end of the field window. The first later still becomes the **excluded** end. The padded response must contain both edge records. At least 256 stills must remain after filtering. One page can carry at most 255 entries. This tests pagination and both edges in one pair of sessions. Calendar span limits on the camera are unknown. A truncated long interval cannot pass the comparison against the card if any expected still is missing.

If the wider preflight succeeds and you want to test pagination, append the option once in this shell.

```bash
check+=(--page-check)
```

Otherwise keep the original short interval. Choose **one** interval for the live run. A shorter interval can demonstrate live pagination only if the camera actually splits it across pages.

### Other inputs

- If no private card copy is available, omit `--sd-copy` and `--page-check`. The comparison then measures agreement between readers only.
- For a completed local calendar day, replace `--field-run "$field_dir"` with `--day YYYY-MM-DD --zone Europe/Berlin` using the actual date and camera zone. This accounts for both daylight-saving transitions. It uses no cloud samples. The padded interval must already have ended.
- For one independent read in the [SDK-free environment](DL04_READ_SESSION.md#rehearse-without-equipment), add `--native-only` to preflight and live commands. This omits the SDK session and cannot establish agreement.

## 3. Run the chosen comparison once

1. Confirm the same DL04 in photo mode with its card installed and the host clock synchronized. If needed, insert the card only while the camera is fully off. Power on and leave the scene clear. A wake can create a photo and use battery and mobile data. Both queries end before either wake.
2. Pause **every** worker, job and script using this account, including jobs for other cameras. Close Ucon and UBox on all devices. A login can invalidate other sessions. Leave the phone alone until the command exits.
3. Run the command below. Check the prompt and type `START` only when ready. Press Enter to cancel before login.

```bash
"$compare_py" -E -s -B -m tools.dl04_inventory "${check[@]}" --live
result=$?
printf 'Exit code %s\n' "$result"
```

4. The independent reader opens first. If it succeeds, closes locally and agrees with any supplied still reference, the tool waits 300 seconds. No action is required. The same account session selects the camera again and checks the relay directory afresh. A fresh socket and conversation carry the SDK list request. There is no automatic login retry or third session.
5. Wait for process exit before resuming account clients. The tool leaves the worker paused. It never requests playback, a file, a setting change or email. The camera can stream unsolicited data. The reader discards decoded media. The automatic recording may still contain recoverable media and credentials.

## 4. Interpret the result

Review the [measurements and capture](DL04_MEASUREMENTS.md#review-offline). Require `capture.status=checked` and `attempts_reconciled=true` alongside the reader results.

| Observation | Meaning |
| --- | --- |
| `listing.pages`, `total`, `unique`, `duplicates` | Response frames, advertised total, distinct records and repeated rows before time filtering. Repeated pages alone cannot establish pagination. `multiple_pages_required` identifies totals above the single-page limit. |
| `deferred_pages`, `final_rows`, `zero_based_order` | On the observed layout, the first two pages carried 126 rows each with total zero. The last 13 rows carried the total of 265. The order check compares byte 5 to a zero-based index and does not determine completeness. |
| `total_adapter` | The checkout SDK reference buffered intermediate pages and used the final total in copies of their headers. This preserves all record bytes. Only the [native service route](../CONFIGURATION.md#dl04-reader-selection) handles this observed shape without the adapter. |
| `card_records_equal`, `card_padded_equal` | Compare all record identities to the card for the selection and padded request. `card_only` and `reader_only` count selected differences. Investigate these separately even when both readers agree. Only the established still check gates the second session. |
| `card_differences` | Appears when selected keys differ. `unique_seconds` counts seconds with differing keys and exactly one entry on each side in the full selection. For these seconds only, `length_changed`, `event_changed` and `status_changed` count differences in the raw fields. Several fields can differ together. |
| `ambiguous_seconds`, `unpaired_card`, `unpaired_reader` | The first counts shared seconds with differences on both sides and more than one candidate on either side. The other two count all differences left unpaired, including ambiguous entries and entries without a counterpart in that second. No nearest-time matching is applied. |
| `selected`, `at_begin`, `at_end` | The first second is included. The end second is excluded. The latter count comes from the padded response. For the wider check expect both edge counts to be positive and `card_stills_equal` to be true. |
| `motion_stills`, `network_stills`, `cloud_candidates` | Type 4 and type 3 stills are separate. A cloud candidate needs one exclusive motion still within two seconds. Missing and ambiguous candidates remain explicit. Coverage depends on the earlier field samples. |
| `comparison.equal` | Both the selected and padded sets match on start second, length, decoded type and both raw bytes. Differences inside and outside the window are counted separately. `order_changed` alone is acceptable. A matching empty selection provides no positive photo evidence. |
| `close`, `reply_bytes`, `status_zero`, `route_echo`, `binding_echo`, `local_closed` | Compare logout correlation separately for each session. The reader checks route and binding for 124- and 212-byte replies. These fields remain unset for a 68-byte reply. Even matching echoes and successful local closure leave remote resource release unconfirmed. |

Read the results separately. `comparison.equal=true` establishes agreement between readers. `card_stills_equal=true` checks the selected still keys and any required upper edge against the index. A false `card_records_equal` or `card_padded_equal` indicates a difference from the index in the corresponding set. Equal counts of differing keys alone cannot tell whether records are missing. Field counters describe the two representations without establishing that they refer to the same file.

Exit `0` indicates successful preflight. Exit `2` after a completed read preserves the unresolved remote close. For paired acceptance require two usable results and `comparison.equal=true`. Argument errors can also return `2` with usage text. Exit `1` indicates cancellation, failed checks, a difference between readers or an incomplete attempt. Stop and review the first failure before considering another run. A timeout is never a confirmed empty list. The pinned SDK can miss a short empty RDT response.

### Diagnose a rejected native list

If the native result contains `listing.rejection`, stop and inspect `check`. A transport ACK can coexist with a rejected response. Zero accepted pages with an unknown total cannot establish an empty card. The probe never retries the request or opens the SDK session after a native failure.

- A frame size limit can stop reassembly before any page reaches the parser. The check distinguishes a declared list frame from other traffic. No raw prefix is reported.
- A rejected page can show `short_header`, `page_size_limit`, `nonzero_channel`, `count_exceeds_total` or `count_size_mismatch`. The report also distinguishes inconsistent totals, coverage limits and timestamps outside the padded request.
- `samples` contains at most eight structural summaries starting at the rejected page. The reader can observe trailing responses for up to 150 ms within the original deadline. Each sample describes lengths and counts under the current layout assumption. `nonzero_offsets` lists positions of nonzero header fields outside the count and total. `flag6_is_one` checks the value observed on a prior single-page response.
- `slots` counts whole eight-byte positions after the assumed header. For up to 4,096 positions, `slots_in_range` counts plausible timestamps. With a card copy, `distinct_card_matches` counts unique keys in that individual sample that match selected indexed stills. The same key can recur across samples. These measurements cannot authorize acceptance, establish list completeness or trigger retrieval.

Keep exact times, paths, identifiers, private indexes and any captures local. Share only the reviewed aggregate output, the code revision and platform. Use the [separate original check](DL04_ORIGINAL.md) for one motion-triggered original. No list result establishes byte identity.
