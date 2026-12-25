# DL04 repeatability and reader order

> **Historical paired procedure.** These SDK comparisons and their commands belong to the [earlier checkout](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc). The [current tools](../../tools/README.md) perform one native read and retain offline analysis of existing pairs. This record grants no authorization for another live test.

[Step 7 of #41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) compares two checkout readers on one authorized DL04. The [SDK reference](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tools/dl04_reference.py) uses the deferred-total adapter and the service download function. The readers share login, device selection, checked relay setup and logout. The worker defaults to the SDK and supports [per-camera selection](../CONFIGURATION.md#dl04-reader-selection). No worker, queue, SMTP or camera settings change is part of this test.

## Question and baseline

Does a difference persist when each reader runs first and second? The [recorded step 6.1 pair](TEST_EVIDENCE.md#recorded-dl04-original-comparison) had 121 and 259 repeated inbound KCP PUSH segments. Neither application saw a duplicate photo block. The SDK session carried 117,673 more relay UDP payload bytes. Datagrams containing only repeated PUSH segments accounted for a difference of 123,693 bytes. The rest differed by −6,020 bytes. The independent reader went first, logged in and spent 713 ms on directory DNS. The SDK reused authorization and spent 4 ms on DNS. A single pair cannot identify the cause of the difference.

Keep this baseline separate. Its private journal recorded attempts but the final image and list comparisons were printed only. The new [offline report](../../archive/tools/dl04_series.py) can show its available measurements. It reports missing checks and leaves the original call duration unknown. Never reconstruct a successful comparison from exit code 2 or the file size.

The [four recorded pairs](TEST_EVIDENCE.md#recorded-dl04-reader-order-series) completed this plan on one revision. Each reader verified the same original four times. The independent reader received more repeats in both positions. The cause remains open.

## Bounded plan

Start with pair 1 only. After offline review, agree on time, data and remaining pairs with the operator before any further access. The four-pair order gives each reader two first positions and two second positions. The first and last pairs use the same order to reduce sensitivity to a linear trend across pair numbers.

| Pair | Fresh login | Reused authorization | Condition |
| --- | --- | --- | --- |
| 1 | SDK | Independent | First countercheck |
| 2 | Independent | SDK | Only after separate agreement |
| 3 | Independent | SDK | Only after review |
| 4 | SDK | Independent | Only after review |

- Use one clean revision and environment, unchanged firmware, camera in photo mode, installed card, private copy, completed field run, camera zone and wide interval throughout. Retain the same private relay reference. Confirm the first directory choice before each wake. Keep the existing SIM and APN. Keep the scene clear and avoid motion or other activity. Record any disturbance without precise times.
- Allow roughly 6–10 minutes per pair. Plan at least five minutes of undisturbed idle time before each pair, measured from the preceding local close if applicable. Budget up to two sessions per pair. A wake can create a network photo. The previous pair used about 1.25 MB of host relay UDP payload. This is neither a cap nor a carrier estimate.
- Follow the [private capture setup](DL04_MEASUREMENTS.md#prepare-once-on-the-test-vm) and check DNS capture in the new environment before account access. Check free space before every run. Retain at least 544 MiB plus room for temporary files and earlier captures. A recorder failure stops new work. Keep partial evidence and investigate offline. No unrecorded fallback, loop, replacement pair or automatic retry.
- Follow the [offline preparation](DL04_ORIGINAL.md#2-check-the-original-offline) with the same historical data. Use `--page-check` once in the `check` array. Confirm two cloud candidates, 256 indexed stills, one exclusive PIR match and checked HD and preview references on the established setup. Do not select a different photo. No new walk, phone observation or card removal is needed.

## Run one agreed pair

The first command below is local. Set `first=sdk` for pair 1. For a later approved independent-first pair set `first=native` before preflight. Use the same Bash variables and checkout as the [original procedure](DL04_ORIGINAL.md). Verify the first reader, `page_check=true`, `network=false` and `account_file_checked=true`.

```bash
first=sdk
"$py" -E -s -B -m tools.dl04_original "${check[@]}" --secrets-file "$probe_file" --first "$first"
```

Before live access, confirm the same camera and card, clock synchronization and [exclusive use of the whole account](DL04_ORIGINAL.md#3-prepare-one-exclusive-account-window). Pause all workers, timers, jobs and scripts, including other cameras on this account. Close Ucon and UBox on all devices until the final capture report and process exit. Never share credentials or the private directory printed by the recorder.

The next command starts a new private recorder. Only enter `START` for the one agreed pair. Login may invalidate another session. Both readers can wake the camera. Each gets a new device list, directory lookup, binding, inventory and at most one original. The first reader must match the independent HD copy and close locally before the 300-second wait. The second reader must match the first list before requesting the file. The same safeguards apply in either order.

```bash
"$py" -E -s -B -m tools.dl04_original "${check[@]}" --secrets-file "$probe_file" --first "$first" --live
result=$?
printf 'Probe exit %s\n' "$result"
```

Stop after this command. Check [both comparison and capture](DL04_ORIGINAL.md#5-review-the-summary), even on exit 2. A complete pair requires two verified originals, both HD comparisons, inventory agreement, local closure and only `close/unconfirmed` on both sessions. Remote release is still unknown. Review the first failure without another wake.

## Review offline

Use the directory from that one command. Both reviews are local, read-only and require no account. Preserve the original PCAP, journal, result and live capture summary.

```bash
read -r -p 'Private capture directory: ' packets
"$py" -E -s -B -m tools.dl04_record --review "$packets"
"$py" -E -s -B -m tools.dl04_series "$packets"
```

For the first review check the [capture fields](DL04_MEASUREMENTS.md#review-offline) and [KCP counters](DL04_MEASUREMENTS.md#check-repeated-traffic). Investigate any surplus, possible truncation or changed payload. Unknown drops remain unknown. For the second review require exit 0, one eligible pair, the expected order, fresh login then reuse, and no problems. Confirm the established 265 records, 264 selected, 256 matching stills, eight other status differences and 260 blocks per reader against the [baseline](TEST_EVIDENCE.md#recorded-dl04-original-comparison). Investigate deviations before continuing.

For a series, pass the private capture directories as separate arguments in run order, including failed attempts. Use `--runs-only` to omit the statistical tables. A duplicate or unreadable input is reported by position. A failed first read never implies a failed second read. The second reader may have had no attempt. The report retains available measurements, primary errors, counts per reader and reasons for exclusion. A run can have several problems. Exit 1 signals an excluded input or a mix of revisions or targets. Inspect the remaining results locally.

The report checks the original capture status again, exact direction and attempt totals, socket phase sums, the idle interval from local close to account access and the sequence of both readers. It excludes invalid or conflicting KCP observations, missing required measurements and incomplete verification from paired statistics. `verified_by_reader` counts individual read checks independently of capture quality. `eligible` counts whole pairs. The private journal includes a fingerprint of the camera, reference, window, card index subset, selected photo and cloud candidates. It stays local. A different fingerprint or revision prevents pooling. This check cannot prove the physical card, firmware, network conditions or a clean checkout.

## Interpret the results

- Compare [common milestones](DL04_MEASUREMENTS.md#read-the-measurements). `total_ms` runs from account access to local close. `relay_ms` starts with relay access. Neither includes the scheduled pause. `original_ms` includes the SDK's temporary file work. `tail_ms` includes drain and verification after the last block. Do not add these overlapping times. Missing observations remain null.
- Distinguish attempts, wake datagrams, binding polls, [repeated KCP PUSH segments](DL04_MEASUREMENTS.md#check-repeated-traffic) and duplicate application blocks. `relay_bytes` includes both directions. `other_relay_bytes` subtracts only inbound datagrams consisting entirely of matching repeated PUSH segments. Mixed datagrams remain. `post_block_udp_bytes` counts socket processing from the last block through close. PCAP arrival can precede socket processing. No loss rate or potential saving follows from these counts. Media and verified JPEG bytes overlap network traffic.
- With at least two comparable pairs, read the minimum, median and maximum by first reader. Compute SDK minus independent **within each pair**. For each metric let A be the median difference with the independent reader first and B with the SDK first. With both orders present, `(A + B) / 2` describes the reader difference with equal weight per order. `(A - B) / 2` describes second minus first. Inspect each order and the range as well. These are descriptive contrasts. Login reuse, DNS cache, camera state and time can still interact. Four pairs cannot establish long-term reliability or a causal explanation.
- Keep [carrier and battery observations](../INTERNAL_CAMERA_LIBRARY.md#sim-and-battery-observations) separate. If available, record the carrier reporting interval, delay, unrelated activity and a comparable idle period. Never allocate a joint counter to individual readers. Battery and raw signal snapshots can be stale. Record any naturally occurring SIM prompt only in coarse terms.

Share only reviewed aggregates. Keep all raw evidence, identifiers, private paths, precise times, hashes, carrier details, logs, images and screenshots local.
