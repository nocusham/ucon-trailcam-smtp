# DL04 measurements and automatic capture

[Step 6.1 of #41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) measures the independent reader and the checkout SDK reference. The same test records private packets for later investigation. The installed worker does not start a recorder.

## Prepare once on the test VM

1. Use a clean Linux checkout, a dedicated virtual environment and a regular user. Keep the home directory and system temporary directory outside the checkout and worker paths. Use private storage. Allow at least 544 MiB free in the home filesystem before each run, plus room for earlier recordings and temporary files.
2. Check that the host clock is synchronized and the VM supports unprivileged user and network namespaces and `/dev/net/tun`. On Ubuntu the `passt` package provides [pasta](https://manpages.debian.org/unstable/passt/pasta.1.en.html). Only package installation needs administrative privileges.
3. Use the Python executable from the chosen [field](DL04_READ_SESSION.md#rehearse-without-equipment), [inventory](DL04_SD_INVENTORY.md#1-prepare-an-isolated-comparison) or [original](DL04_ORIGINAL.md#1-prepare-the-checkout) setup. For the inventory guide set `py="$compare_py"`. Install the extra [DNS resolver](../../tools/requirements-capture.txt) only in this test environment.

```bash
sudo apt install --no-install-recommends passt
umask 077
test -c /dev/net/tun && /usr/bin/pasta --version
"$py" -E -s -m pip install -r tools/requirements-capture.txt
"$py" -E -s -m pip check
"$py" -E -s -B -m unittest tests.test_dl04_record
```

Stop on failure. Do not run probes as root or change the host's security policy to bypass a failed namespace check. Local preflight, rehearsal and offline review work without the capture dependencies.

## Check the recorder without a login

```bash
"$py" -E -s -B -m tools.dl04_record --check-dns
```

This tests the actual capture path with a DNS lookup for the account service. It needs no credentials and never wakes the camera. Require exit `0`, `capture.status=checked`, `dns_both_ways=true`, zero malformed or truncated frames and `aligned=true`. No HTTPS, directory or relay traffic is expected. The packet count can include ARP. This test alone leaves the camera path unverified.

## Run one test

Choose one command from its guide. The [controller](../../tools/dl04_record.py) starts capture automatically for **every** `--live` invocation of `tools.dl04_session` (including `--directory-only`), `tools.dl04_field`, `tools.dl04_inventory`, `tools.dl04_original`, [`tools.dl04_service`](DL04_SERVICE.md) and [`tools.dl04_worker`](DL04_SERVICE.md#three-cycle-worker-trial). There is no unrecorded fallback. The minimal session probe starts on invocation. The other five commands ask for `START` before signing in.

For the measurement check, follow the [paired original procedure](DL04_ORIGINAL.md#2-check-the-original-offline) with the same completed field run, unchanged card copy, camera and installed card. Use `--page-check` if the wider interval passed preflight. Leave the SIM and APN unchanged. Keep the camera on in photo mode and the scene clear. No motion, card removal, app use or stopwatch is needed.

- Pause all workers, timers, jobs and scripts for the **whole account**. Close Ucon and UBox on every device. Keep them closed through the final capture report and process exit. Login can invalidate an app session.
- The original comparison defaults to the independent reader first. [Step 7](DL04_SERIES.md) also uses `--first sdk`. The second reader follows after local close and 300 seconds of idle time if the first check passes. Each wake may itself create a photo and consume data and battery. There is no third attempt. A failed comparison must never trigger an automatic rerun.
- Wait for both the probe result and the final capture report. Keep each directory printed by the tool private. The field journal and the capture have separate paths.

The recorder covers this test process in a fresh IPv4 network namespace. The PCAP contains both directions at its virtual Ethernet interface, including DNS, encrypted HTTPS, directory traffic, wake attempts, live media, transfer and logout. Host SSH and other applications stay outside the namespace. The test resolver sends A queries to the namespace DNS forwarder. The controller removes `SSLKEYLOGFILE` for the child. No TLS keys are needed. Traffic on the physical uplink may differ because pasta forwards the connections.

A separate [phone observation](DL04_READ_SESSION.md#optional-phone-observation) still uses app-filtered PCAPdroid with sign-in outside the recording. The older SDK, service and SMTP commands have no automatic recorder. For any other network test arrange [private capture](../INTERNAL_CAMERA_LIBRARY.md#required-private-captures) of just that test first.

## Review offline

Use the **capture directory** printed at startup, even if a later step failed. No network or account access occurs.

```bash
read -r -p 'Private capture directory: ' packets
"$py" -E -s -B -m tools.dl04_record --review "$packets"
```

The [reviewer](../../tools/dl04_pcap.py) reads the intact prefix of a damaged file when possible. Offline review leaves all evidence unchanged. Its exit `0` means the recording passed the checks. The original probe exit is reported separately. A failed or missing completion record stays incomplete.

| Check | Interpretation |
| --- | --- |
| `capture.status` | `checked` requires readable evidence, completion, clock alignment, DNS in both directions, bidirectional HTTPS payload when login was attempted, and no detected packet deficit, truncation or malformed frame. A protocol failure can still have a usable recording. |
| `dropped` | `null` means the recorder supplies no drop counter. Loss remains possible even when every check passes. |
| `attempts_reconciled` | Compare counts and payload bytes in each direction for directory and relay UDP by attempt. Each interval starts at account access and extends to the next attempt or end of capture. A surplus in a later interval cannot compensate for an earlier shortfall. No session or unreliable clocks leave this unset. |
| `captured_minus_socket` | Total PCAP counts and payload bytes minus successful socket calls. A negative value means incomplete evidence. A positive value can include late arrivals, unread datagrams or bytes beyond a receive buffer. Investigate it even on a successful run. |
| `socket_possible_truncations` | A receive filled its entire buffer. Review the packets to determine whether bytes were lost. PCAP truncation is a separate check. |
| `aligned` | Packet order, the outer event window with 10 seconds of startup and shutdown tolerance, and a wall-clock versus monotonic offset change below 100 ms. Treat phase boundaries as approximate. |
| `probe_exit` | For the paired read, expect `2` only with both original checks, list agreement, `both_match_card_hd=true`, local closure and `close/unconfirmed`. A CLI usage error also returns `2`. Remote resource release remains unproven. |

If recording fails, the live command returns `1`. A detected failure blocks new work while allowing bounded cleanup. A full disk, interruption or forced exit can leave partial files and no final JSON. Preserve the directory, inspect it locally and stop. Check dependencies, permissions, free space and the private startup log before considering another run.

### Check repeated traffic

On a checked recording with aligned attempts, `--review` adds [inbound KCP counters](../../tools/dl04_repeats.py) in session order. This extra pass is offline only. A null result means the bounded analysis exceeded 65,536 distinct PUSH keys in one attempt. Repeated transport data can be discarded by KCP before the application sees an image block.

- `pushes` includes all inbound KCP PUSH segments in valid relay data packets. Within an attempt, match the UDP flow, conversation and sequence number. Compare the fragment number and a private in-memory digest of the body to the first observation. `repeats` counts matches, `changed` counts conflicts and `invalid` counts rejected envelopes or KCP batches. Identifiers, digests and payloads stay private.
- `repeated_263` counts repeats shaped like one complete file data response in a single PUSH. This check does not reassemble fragments or validate an original.
- `repeat_only_datagrams` and `repeat_only_udp_bytes` count only packets made entirely of matching repeated PUSH segments. Mixed packets, including those with ACKs, stay out of both totals.
- `after_last_block` and `after_logout_request` count such datagrams by **packet timestamp** relative to the journal marks. These subsets can overlap. A packet may arrive before the reader processes it, so socket phase counts can differ. The recording cannot locate a loss or establish why data recurred.

### Compare host feedback

Use the [offline analyzer](../../tools/dl04_acks.py) on private [series inputs](DL04_SERIES.md) from the same revision and target. In Bash, pass one distinct capture directory per pair. This command makes no network requests and writes no files.

```bash
"$py" -E -s -B -m tools.dl04_acks "${pairs[@]}"
```

The analyzer checks the series again, refuses exclusions or mixed inputs, requires ordered data, last-block and logout marks and cross-checks PUSH and repeat totals. It matches inbound PUSH segments by attempt, both UDP endpoints, KCP conversation and sequence number. Conflicting fragments or payloads stop the analysis. It compares a direct ACK for the sequence with cumulative coverage by the first outstanding sequence (UNA) in any outbound KCP header. An equal UNA does not cover that sequence. A timestamp tie between the two kinds of feedback counts as `both_first`.

- `unique` counts first arrivals. `repeated_keys` counts keys seen more than once. `repeats` counts all later copies. `repeat_only` and `mixed_with_repeat` count **datagrams**. A mixed datagram also contains a new PUSH or control segment.
- `repeat_phase` partitions **copies** by packet timestamp at the three journal marks. Copies exactly at a mark enter the new phase. `copies_before`, `copies_tie`, `copies_after` and `copies_unknown` describe the relation to the first feedback. Absent count keys mean zero.
- Nearest-rank p50, p90 and p99 use microseconds. The feedback rows sample keys with observed feedback. `first_repeat` samples once per repeated key. `repeat_after_feedback` samples every strictly later copy. Missing distributions are null.

The `transport` section adds these [offline comparisons](TEST_EVIDENCE.md#kcp-sender-clocks-and-file-positions).

- `first_ack_echo` compares the first observed direct ACK with the first PUSH sender timestamp for that key. `ack_grouped` counts outbound datagrams containing at least two ACKs. `ack_segments` counts individual ACKs.
- `routing` counts outbound KCP datagrams, including ACK-only datagrams. Compare the outgoing route with the first 36-byte alive reply on the same flow and conversation in this attempt. Count traffic before that reply, matches and differences separately. Zero routes overlap these categories. `changed_from_first` counts later compact replies with a different tag. `access_replies` counts relay access reply envelopes separately. These comparisons do not verify peer receipt. Never join distinct reconnect attempts by conversation alone. See the [app and VM comparison](TEST_EVIDENCE.md#same-image-app-comparison).
- `after_una` counts copies strictly after cumulative coverage. `ts_forward` counts copies whose sender clock advanced from the first observed value by less than half the 32-bit range, allowing wrap. Quantiles of those deltas use raw **ticks**. Equal values and backward or half-range changes stay separate.
- Window summaries show minimum, nearest-rank median and maximum advertised slots per segment in each direction. They cannot establish actual queue occupancy. Runs group adjacent distinct repeated sequence numbers within a flow and conversation in sequence order, independent of arrival time.
- `file_keys_by_quarter` and `file_copies_by_quarter` include only self-contained type-3 response 263 segments with consistent length, offset, count and padding. Position uses the zero-based block number divided by total blocks. These are structural observations. Full image verification is separate.

[Results](TEST_EVIDENCE.md#dl04-kcp-feedback-timing) describe the host capture boundary. Packet time and socket processing can differ. Outbound feedback gives no proof of receipt by the peer. Keep unpaired service runs separate.

## Read the measurements

Each attempt has its own `measurements.reader`, `number` and monotonic `at_ms` offsets. Missing marks and null values indicate unavailable observations. Subtract offsets from the **same attempt**. The first attempt includes a login. The second normally reuses authorization and refreshes the device list. The idle gap stays separate.

| Work | What to compare |
| --- | --- |
| Whole attempt and relay session | `local_closed - account` and `local_closed - relay`. The latter excludes account and directory work. `ready_ms` ends at different points for the two readers. |
| Account | `login` or `reuse`, `devices`, `selected`. Battery and raw signal come from the latest device response without a separate query. |
| Directory | `dns_ms`, `queries_ms`, DNS and query timeouts, rejections and `udp`. Both `first_valid_ms` and `third_agreeing_ms` start with the parallel queries. The latter uses the final winning list. Collection and majority rules stay intact. |
| Setup and inventory | Compare wake, acknowledgement, binding, first media, settings reply, stop request, list request and `list_validated` including the drain. Binding polls are distinct from new wakes. |
| Traffic | `relay_udp` counts UDP payload bytes and datagrams on all relay sockets, including keepalives, rejected input and candidate changes. Sum each `by_phase` column to check the total. `before_stop` and `after_stop` count decoded media frames and payload bytes by processing time. |
| Original | `metadata_request` through `metadata_reply`, `data_request` through `last_block`, then `verified`. Compare blocks, repeats and verified JPEG bytes. SDK `temporary_io_us` times directory creation, file writing, readback and cleanup inside the original read. |
| Cleanup | Check logout timing and reply shape separately from local closure and the first error. |

Decoded data overlaps network traffic. Never add media or JPEG sizes to UDP totals. DNS, HTTPS and directory traffic stay separate. A single fixed-order pair cannot rank the readers. Compare [carrier, SIM prompts and battery observations](../INTERNAL_CAMERA_LIBRARY.md#sim-and-battery-observations) separately.

## Protect the evidence

Each run uses a fresh `~/dl04-packets-*` directory with mode `0700` and files with mode `0600`. The recorder monitors permissions, file identity, growth at response milestones, a 512 MiB size threshold and 32 MiB remaining space. It never rotates away the beginning.

- `traffic.private.pcap` contains raw packets. Relay encoding is reversible. Treat it as sensitive as credentials and photos.
- `run.private.json` identifies the command and revision. `events.private.jsonl` contains phase clocks and attempts. New original pairs include a private target fingerprint, the planned first reader and the checks against the card and the other reader. `ranges.private.json` maps each event to the inclusive one-based packet range until the next event when clocks agree.
- `result.private.json`, `startup.private.log` and `capture-summary.json` support local diagnosis. Keep all files outside Git, releases and shared storage. Share only reviewed aggregate values. Never share raw captures, timelines, file names from the card, private paths, identifiers, addresses, logs, images or keys.
