# Internal camera library

**Decision · 2026-12-12**

The owner selected option A. The [camera package](../src/ucon_trailcam_smtp/camera/) lives in this repository. The first goal is reliable private use with the DEATTI DL04. A public release can follow the dependency and release reviews. Consider a prebuilt installation only after stable operation.

[Track the ten steps in #41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) · [Release decisions](RELEASE_ROADMAP.md) · [XG-23 offline tests](../research/xg23/README.md)

## Scope and fallback

The worker and historical exporter use the same DL04 reader. Ucon/UBIA currently supplies account access, events and relay connectivity. The [shared request builder](../src/ucon_trailcam_smtp/camera/ucon_protocol.py) handles Ucon account requests for both the application and the checkout probes. Extending this SDK-free internal camera package to support **both Ucon and UBox accounts** across all CLI and service workflows is tracked in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) (alongside XG-23/WT08 compatibility in [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32)). Each download reuses the service's authorized device snapshot. The application owns the queue, retries, media retention, mail routing and delivery receipts.

Returning to a version with SDK support requires a [program rollback](../deploy/README.md#dl04-migration). The current codebase has no `p4p-camera-sdk` dependency or fallback.

The [XG-23 follow-up](development/XG23_UBOX_FOLLOWUP.md) supplies a starting point for transport and SD reads. Its device checks expect XEGA responses and its JPEGs accompany videos. The DL04 path must verify its own device response, SD event semantics, original media type and native filename. Keep the [existing matching rules](../src/ucon_trailcam_smtp/event_match.py) for DL04. A missing or ambiguous match must never send a preview.

## Development and acceptance

| Step | Work | Evidence to advance |
| --- | --- | --- |
| 1 | Import the XG-23 offline tests. | **Complete.** [25 synthetic tests](development/TEST_EVIDENCE.md#xg-23-offline-suite-2026-12-12) passed on Python 3.12.16 and 3.13.5 without network access or the SDK. The [import record](../research/xg23/README.md#provenance-and-privacy) covers source verification, notices and excluded private artifacts. |
| 2 | Define the [read-only interface](#read-only-interface). | **Verified offline.** The same tests exercised two simulated readers. The [test and package checks](development/TEST_EVIDENCE.md#internal-camera-interface-2026-12-12) covered the source, wheel and development ZIP. |
| 3 | Add [SDK-independent Ucon account access](#ucon-account-discovery). | **Verified offline.** [Synthetic tests](development/TEST_EVIDENCE.md#ucon-account-discovery-2026-12-12) cover login, UID selection, expiry, backoff, account separation and private diagnostics. The SDK comparison used mocked HTTP responses. |
| 4 | Open a [read-only DL04 session](#dl04-read-only-session). | **Two live reads and reconnect verified.** The [field comparison](development/TEST_EVIDENCE.md#dl04-field-comparison-2026-12-13) confirmed local cleanup and camera disconnects. Timeouts were tested offline. The revised logout matched one 212-byte reply during step 5. Relay resource release remains unconfirmed. [Operator procedure](development/DL04_READ_SESSION.md) |
| 5 | Compare [SD inventories](development/DL04_SD_INVENTORY.md). | **Paired DL04 read verified.** [Both readers](development/TEST_EVIDENCE.md#dl04-paired-sd-inventory-2026-12-13) returned the same 265 records in order, including both boundaries. All 256 selected stills matched the card index. Eight other keys differed only in the status byte during the step 6 check. [Synthetic checks](development/TEST_EVIDENCE.md#dl04-sd-inventory-2026-12-13) cover ambiguity and incomplete lists. |
| 6 | Compare the same [motion-triggered original](development/DL04_ORIGINAL.md). | **Verified for one DL04 PIR original.** The [paired run](development/TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) matched the independent card copy and the SDK-backed download on recording identity, capture second, native name, bytes, size, JPEG dimensions, MD5 and SHA-256. |
| 6.1 | [Align timing, host traffic and private packet capture](#dl04-measurement-plan). | **Verified for one recorded DL04 pair.** [Both readers](development/TEST_EVIDENCE.md#dl04-measurements-and-private-capture-2026-12-14) matched the HD file. Each set of UDP counters reconciled with the capture. Use repeated observations for step 7. |
| 7 | [Measure reliability and cost in both orders](development/DL04_SERIES.md). | **Four recorded pairs verified.** [All eight reads](development/TEST_EVIDENCE.md#recorded-dl04-reader-order-series) matched the same HD file. The independent reader saw more [KCP repeats](development/DL04_MEASUREMENTS.md#check-repeated-traffic) in each pair. Neither application saw duplicate file blocks. Directory timeouts affected total latency. The cause of the repeats, remote release, SIM usage and energy cost remain open. [Synthetic tests](development/TEST_EVIDENCE.md#dl04-reader-order-and-series-review-2026-12-14) also cover failures. |
| 8 | [Integrate automatic and historical downloads](#service-integration). | **Originally opt-in.** [Service checks](development/TEST_EVIDENCE.md#dl04-service-integration) cover both paths, SDK rollback, restarts and simulated SMTP. A recorded automatic download and local historical export matched one PIR original. A [direct historical download](development/TEST_EVIDENCE.md#direct-historical-service-check) matched a second. |
| 8.1 | Investigate relay feedback, reconnects and photo selection. | **Investigation complete.** The [Ucon 2.0.13 review](development/UBOX_UCON_APP_ANALYSIS.md#dl04-relay-and-photo-selection) identifies a possible cause of zero-route ACKs during two failed phone attempts. The [successful VM transfers](development/TEST_EVIDENCE.md#same-image-app-comparison) showed matching routes. The cause of repeated PUSH traffic and remote release remain open. No transport change is indicated. |
| 9 | [Run a bounded endurance test](development/DL04_STEP_9.md). | **[Accepted by the owner](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#step-9-acceptance).** Four verified single-image deliveries and no repeat on restart using the native reader with the SDK installed. [Scope](development/TEST_EVIDENCE.md#step-9-acceptance) |
| 10 | Retire the SDK after acceptance. | **Complete.** [Offline checks](development/TEST_EVIDENCE.md#sdk-removal) covered installation, migration refusal, update, rollback and reapplication. The [SDK-free live check](development/TEST_EVIDENCE.md#sdk-free-dl04-live-check) verified one automatic delivery and restart without a duplicate. |

## Service integration

The [native adapter](../src/ucon_trailcam_smtp/native_download.py) receives the application's existing Ucon device snapshot. The service and history command select exactly one authorized UID. Neither starts the separate account provider for a download. Each remote read requires a fresh directory result with at least three agreeing peers and a strict majority. A failed lookup ends the read. There is no configured relay override or implicit SDK retry.

| Decision | Evidence required |
| --- | --- |
| Select | For cloud second `t`, complete the SD list for `[t − 2, t + 3)` with six seconds of wire padding on each side. Include every known competing cloud identity within four seconds, including rows outside the batch and historical receipts. Expand the historical cloud query at the date boundaries, then export only the requested dates. The cloud may omit events. |
| Match | Require one exclusive PIR still, length 65535, raw event and status 4 and 1, alone at its SD second. Reject seconds owned by a different download. The bulk request cannot distinguish two files sharing that second. |
| Authorize bulk data | Convert the selected **SD second** to the configured camera zone. Reject either occurrence of a repeated local time. Before request `262`, require the exact ASCII form `YYYYMMDD_HHMMSS_mmm_65535_PH.jpg` in reply `261` with that local date and second. The three millisecond digits are checked for syntax only. The live list lacks an independent subsecond value. The [card comparison](development/DL04_ORIGINAL.md) still checks the full expected name including milliseconds. |
| Verify | Check type 3, block identity, offsets, full coverage, length, camera MD5, JPEG decoding, dimensions and SHA-256. A preview is never a substitute. Retain the verified result inside the session until cleanup finishes. |
| Close | Only `close/unconfirmed` with verified bytes and positive local closure evidence permits storage. Preserve the primary read error. A local close failure or unknown local status prevents storage. No observed logout reply proves remote release. |
| Commit | [Register the attempt](../src/ucon_trailcam_smtp/queue_download.py) before creating the private attempt directory. Write exclusively, reopen and check the stored bytes against the original, synchronize the file and directories, then commit the receipt, queue transition and attempt removal in one transaction. An interruption before commit leaves no eligible download receipt. |

The worker reserves one due event per native camera per cycle. Both download paths wait for the cloud cursor to pass the four-second margin. Automatic submission normally waits for another poll beyond the download attempt. Both delivery paths recheck known competing identities before submission. The [exporter](../src/ucon_trailcam_smtp/history_download.py) uses a separate directory and manifest, reuses validated originals and limits new bindings across the whole request. An export alone never satisfies automatic delivery. SMTP reservations, Message-IDs, uncertain group resolution and retention remain independent of the reader. [Operator limits and rollback](SERVICE.md#dl04-downloads-and-rollback) · [Recorded service check](development/DL04_SERVICE.md)

## Read-only interface

The [provider contracts](../src/ucon_trailcam_smtp/camera/contracts.py) use Python protocols and immutable data classes. The [session](../src/ucon_trailcam_smtp/camera/session.py) checks provider results before exposing an inventory or an original. Step 2 supplies simulated providers in [tests](../tests/test_camera_interface.py) only. See [`read_native`](../src/ucon_trailcam_smtp/native_download.py) for handling a verified result when leaving the context raises a close error.

### Account and session

As in [cloud intake](../src/ucon_trailcam_smtp/cloud_intake.py), asynchronous discovery returns one snapshot that callers can reuse across cameras. The provider keeps credentials and tokens private. Each `Device` binds a reader factory to that account and device. Preserve duplicates so selection can reject missing or ambiguous UIDs. Display names and list positions cannot select a camera.

The reader runs sequentially like the [automatic](../src/ucon_trailcam_smtp/trailcam_service.py) and [historical](../src/ucon_trailcam_smtp/history_download.py) download paths. Allocate resources in `open()`, confirm the selected UID at readiness and enforce transport deadlines in the provider. The context calls `close()` even if opening fails. Release local resources in all cases. Return `True` only for confirmed remote closure. An unconfirmed close after a verified read raises a separate close error. If a primary error already exists, it survives with a note about the close failure.

### Ucon account discovery

The [Ucon provider](../src/ucon_trailcam_smtp/camera/ucon.py) implements `Account`. Construct one `UconAccount(values)` per account from the application's [credential mapping](CREDENTIALS.md). It reads only `UCON_ACCOUNT` and `UCON_PASSWORD`. It trims the account name and preserves the literal password. Construction performs no I/O. A call to `await discover(account)` makes real HTTPS requests unless the caller supplies a test transport.

The provider uses the [bridge's Ucon protocol](UBOX_RESEARCH.md#1-rest-cloud-api-high-reuse-potential) with app context 2.0.10. It sends login, device-list and optional photo observation requests to one fixed HTTPS origin. It ignores assigned hosts, disables redirects and keeps tokens and UUIDs local to the account. The [Android app comparison](development/UBOX_UCON_APP_ANALYSIS.md#cloud-calls-and-device-sessions) and [UBox investigation](development/XG23_UBOX_EVIDENCE.md#account-cloud-api-and-telemetry) describe other routes. There is no implicit UBox fallback; adding a separate, explicit UBox provider in this SDK-free package is tracked in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65).

Use `select_device(devices, uid=configured_uid)` on the returned snapshot. A reader factory receives only the selected UID and its relay password. A duplicate UID or missing relay password prevents opening that camera. Starting a new device-list refresh invalidates all older factories, even if the request fails. Without an explicit reader factory, opening a session reports `unavailable`. The [checkout probe](../tools/dl04_session.py) supplies the DL04 reader explicitly.

| Observation | Next call on the same account |
| --- | --- |
| Successful discovery | Reuse the token and UUID and request a fresh device list. |
| Device list or photo sample returns HTTP 401 or 403 | Discard the authorization. Log in again on the first permitted call after cooldown. The server's token lifetime remains unknown. |
| Login returns API code 20005 | Block further requests on this instance. Correct the credentials before creating a replacement. The same code on the device list does not block login. |
| Other request failure | Defer requests for 120, 240, 480 and then 900 seconds on successive failures. A successful discovery resets the delay. |

The provider serializes discovery and bounds login plus device lookup to 30 seconds. It never schedules a retry. `retry_after` reports the remaining seconds on a monotonic clock or `None` when blocked. These checks are in memory. The running service retains its [persistent retry and login controls](../src/ucon_trailcam_smtp/cloud_intake.py).

The [field guide](development/DL04_READ_SESSION.md) uses two optional Ucon observations. `readings(uid)` returns battery and raw signal from the latest unique device snapshot without additional I/O. `await account.photo_sample(uid, begin, end)` uses the existing authorization and a single cloud list request for a discovered UID. The inclusive query span is limited to one hour. The provider returns transient type-1 IDs and capture times, rejected row counts and a count of other types. The guide assigns local aliases and records timing conflicts. This sample has no completeness guarantee. It cannot certify a PIR trigger or change queue state.

Use one active client for the **whole account**. The operator has seen a phone login invalidated after script login. The guide makes one login and stops on expiry. Any optional phone check starts after process exit with a separate offline timer. The operator must keep other clients and scheduled jobs paused until the phone comparison ends.

### DL04 read-only session

The [directory client](../src/ucon_trailcam_smtp/camera/dl04_discovery.py) runs after unique owner-account selection and before each automatic open. It resolves the six published master names, validates public IPv4 answers against the reviewed bootstrap set and sends one UID-only query per distinct matching peer. Each peer has a separate connected UDP socket. The bootstrap pins are SHA-256 values of the public network-order addresses in [the upstream endpoint reference](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/ENDPOINTS.md). A [fixed vector](../tests/test_dl04_vectors.py) checks the reviewed set. A change to that set requires review.

Accept a known 152-byte response with a valid envelope, command and exact padded UID. Read the ordered public unicast slots, omit zero and duplicate entries, and reject responses containing an unsafe target. Require three or more independent peers agreeing on one ordered list and a strict majority of valid responses. The probe has no static relay fallback. These controls limit redirection. UDP still lacks cryptographic authentication and requires a trusted network. No directory peer receives an account token or password.

The [DL04 reader](../src/ucon_trailcam_smtp/camera/dl04_relay.py) opens a fresh connected UDP socket per wake candidate. It uses the selected Ucon UID and device password without truncation. Each attempt proposes a fresh four-byte KCP conversation. The UID returned by `open()` identifies the authenticated account selection. The compact binding echoes the conversation. It provides no independent UID or model attestation.

| Phase | Deadline | Required observation |
| --- | ---: | --- |
| Directory | 2 s per DNS lookup, then 2 s per query | Parallel DNS resolution followed by parallel directory reads. Count one valid reply per distinct peer. The system resolver itself may finish later. |
| Wake | 4 s total | Share at most eight wake requests among up to four candidates. Require a 68-byte wake reply from the connected peer echoing the selected UID. Once a relay acknowledges, send the credential-bearing request only to that peer. |
| Binding | 8 s | [Compact 36-byte alive response](development/DEVELOPMENT_HISTORY.md#download-tests-op-and-compact-relay-binding) with the requested conversation. Do not bind to the larger 468-byte access reply (`0x00421206`) or mismatched conversations. |
| Media | 20 s | A complete unsolicited video frame on the bound KCP conversation. Discard its content. |
| Settings | 15 s | Transport acknowledgement of the single read command `960` and a complete [native reply `961` with 368 body bytes](development/DEVELOPMENT_HISTORY.md#h4-live-validation-and-staged-sd-request-2026-11-25). |
| SD list | 20 s | With listing enabled, require complete coverage before selecting any recording. |
| Original metadata | 15 s | Require a valid `261` response after acknowledgement and verify the full card name or the independent service identity before requesting data. |
| Original data | 45 s | One `262` request, complete `263` coverage and a bounded drain within the same deadline. |
| Logout | 1.5 s | Place the two-byte return route before the eight-byte binding pair in the logout body. For 124- and 212-byte replies compare both fields at fixed offsets. For 68-byte replies leave both checks unset. A nonzero word at offset 16 has no verified interpretation here. Release the local socket even on timeout or failure. |

The reader drains queued KCP data and reassembles frames across messages. It ignores settings replies already buffered before acknowledgement. The settings-only probe issues no SD commands. A separate reader with `listing=True` permits one inventory per binding. The [original probe](development/DL04_ORIGINAL.md) additionally passes `expected_original` for one read of a specific camera basename. All modes exclude recording commands, mode changes, playback starts and deletion.

During `binding`, `media` and `settings`, the reader also observes decoded 468-byte P4P login access replies (`0x00421206`, 452-byte body) without using them for KCP binding. On the tested DL04 firmware (`2167.0.13.46`), [three-way live comparison](development/TEST_EVIDENCE.md#dl04-capture-mode-readback-2026-12-23) confirmed that body offset `397` (decoded packet offset `413` = 16-byte P4P header + 64-byte login prefix + zero-based byte `333` of the 388-byte `DeviceInfo` buffer) reports `1` for photo mode and `0` for video mode (`0x00421206` arrived during `media` in all three live sessions). `parse_capture_mode()` fails closed to `unknown` on any other command, length, header, byte value or conflicting reply and records only the allowlisted `CaptureMode` (`photo`, `video`, `unknown`) on `SessionEvidence` and `DL04Reader.capture_mode`. `tools.dl04_session` exposes the value directly, and [`read_native`](../src/ucon_trailcam_smtp/native_download.py) logs a redacted warning when `capture_mode=video` is observed without altering the download flow.

Keep three observations separate. The host can verify its own socket closure. The camera log can show the client count returning to zero. Echoes can correlate a relay reply with a session. None establishes that the relay released its resources. The reader returns `False` on close, preserving `close/unconfirmed` separately from readiness. A primary read error remains primary. The [XG-23 results](development/XG23_UBOX_FOLLOWUP.md#relay-readiness-and-reconnects) motivate recording reply size and raw status separately.

The [wire codec](../src/ucon_trailcam_smtp/camera/_p4p.py) adapts the [MIT-licensed upstream protocol code](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/p4p_crypto.py) with its notice and disclaimer included. It applies the DL04 tail permutations, Ucon request byte 82 value 2 and full outbound envelope encoding. The [synthetic vectors](../tests/test_dl04_vectors.py) cover all supported lengths, directory requests, wake, handshake, binding and the 468-byte access-reply capture-mode offset. Native `kcp==0.1.6` is now a direct dependency at the existing [reference version](../deploy/requirements-reference.txt). The reader imports no XG-23 research modules.

### SD inventory and DL04 originals

The [independent SD reader](../src/ucon_trailcam_smtp/camera/dl04_sd.py) follows the staged list sequence observed in the DL04 app. It pairs `960` with `8474`, waits for `961` and processes pending traffic for 400 ms. It sends AVCTRL 2 to stop this live stream, waits 30 ms, then pairs list request `256` with `960`. No playback start or file request follows. The list deadline is 20 seconds. A final drain of up to 150 ms acknowledges trailing data and checks for contradictions.

A native `257` response has a 16-byte RDT prefix, a 12-byte body header and exactly eight bytes per entry. The count is one byte and the total is two. The reader accumulates complete responses up to 1,024 pages, including repeats. There is no verified page cursor or request ID. Use one query per fresh binding. Reject an inconsistent total, surplus identities, a nonempty total without rows or an entry outside the padded request. Silence never establishes an empty list.

The [observed multi-page layout](development/TEST_EVIDENCE.md#dl04-deferred-list-total-2026-12-13) uses zero in the total field on full 126-row pages with byte 6 clear. The reader accepts this only for the observed 1,020-byte shape with zero channel and reserved fields. It keeps the total unknown and waits for a nonempty page with byte 6 set to one and a positive total above 126. The last page must add records and bring the distinct count to the declared total. Missing evidence, a conflicting total or a continuation after completion stops the read. The session receives `SDPage` objects with the resolved total only after full coverage. Byte 5 is compared against a zero-based sequence for diagnosis. Its semantics remain provisional.

The historical [step 5 comparison](development/DL04_SD_INVENTORY.md) used a separate [SDK adapter](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tools/dl04_reference.py). It buffered intermediate pages with deferred totals and filled in the final totals before passing copies to the earlier parser. It preserved all record bytes. Both readers used the same six-second padding on either side of the UTC window. The [current inventory probe](../tools/README.md) runs only the native reader.

- Use integer UTC seconds and half-open windows to match [batch planning](../src/ucon_trailcam_smtp/service_download.py). Each `SDPage` carries the total before filtering. The [SD reader](../src/ucon_trailcam_smtp/camera/dl04_sd.py) identifies records by start time, length and the two source bytes. Repeated identical records count once. The provider must check page coverage. The session rejects absent responses, mismatched counts, changing totals and conflicting records. An empty inventory requires an explicit zero total. A new request invalidates the previous inventory.
- Only the latest complete list can supply a [DL04 photo](../src/ucon_trailcam_smtp/camera/dl04.py). Cover the full two-second tolerance on both sides. Pass the timestamps of **all other nearby cloud identities**, including those outside the batch or at the same second. Two cloud events up to four seconds apart can claim the same SD entry. The existing matcher requires one exclusive type-4 entry with length 65535. The interface supports multiple reads. The step 6 provider permits a single original per binding.
- The provider must verify block identity and offsets and report the observed file type. A [type-2 preview](development/TEST_EVIDENCE.md#deatti-dl04-recording-mode-and-preview-2026-12-05) can pass JPEG and MD5 checks. The DL04 reader requires type 3, the same recording, a safe native JPEG basename, an exact positive size up to 16 MiB, a matching camera MD5 and a [full JPEG decode](../src/ucon_trailcam_smtp/cloud_image.py). `Original` carries unchanged bytes, dimensions, MD5 and local SHA-256. The application owns durable file creation and receipts.

### One motion original

The [independent transfer](../src/ucon_trailcam_smtp/camera/dl04_original.py) uses one metadata request `260` with the selected SD second, length and source bytes. The recording must occur alone at its second because the bulk request addresses only the second and file type. A positive size and nonzero MD5 must come from the camera. The currently accepted `261` layout has a 60-byte body with a 32-byte motion HD basename. The probe derives that name independently from the private index and the configured camera time zone. A mismatch stops the read before `262`.

The bulk request asks for the complete file once. The reader retains the 24-byte header of each `263` block, validates the capture second and type, checks the count and zero-based number against the offset and accepts only exact coverage in 1,200-byte slots. The short final slot may be unpadded or filled with zeros. Exact duplicates are counted. A conflicting repeat fails even during the final drain. The session independently verifies the camera digest and decodes the JPEG.

The [paired hardware run](development/TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) verified one 260-block transfer against the physical card and the [historical SDK adapter](https://github.com/nocusham/ucon-trailcam-smtp/blob/a60ed3386e98eb07239f3084b5e2825a57a34fbc/tools/dl04_reference.py). The [current original probe](../tools/dl04_original.py) compares a single native read with the independent card copy.

Use the fixed `CameraError.stage` and `reason` fields for diagnostics. A timeout, an incomplete inventory and a confirmed missing match are distinct outcomes. Cloud polling, queue selection, retry scheduling, retention and SMTP remain application decisions. The [offline checks](../tests/README.md#camera-interface-without-the-sdk) cannot establish wire-level identity, list completeness on a live camera or byte equality with a physical card.

## DL04 measurement plan

**Historical comparisons in steps 6.1 and 7.** The [step 6 pair](development/TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) verified one file. It cannot rank the readers. The following comparison criteria describe paired recordings from the former checkout. Both paths used the same [measured UDP socket](../src/ucon_trailcam_smtp/camera/dl04_metrics.py). Only the native reader provided KCP and ACK counters. It returned from `open()` after settings. The SDK adapter returned after first media and read settings during listing. Comparing `ready_ms` would charge that wait to only one reader.

### Required private captures

Record both directions of every network test, including successful runs, failed attempts, directory-only checks and both readers. Keep the whole exchange so the first anomaly can be studied offline without repeating a wake. The installed worker does not start a recorder.

Follow the [setup and review guide](development/DL04_MEASUREMENTS.md). The live DL04 checkout probes start a [private recorder](../tools/dl04_record.py) inside an isolated Linux test environment. Other network tests require a separately verified recorder. Skip live access if recording is unavailable.

1. **Before access**, create a unique private directory outside the checkout and all worker paths. Use mode `0700` for directories and `0600` for files. Check space, the capture scope and recorder readiness before the first DNS query or login. Capture only the test's own traffic. Exclude SSH and unrelated applications.
2. **During the test**, save full packets in PCAP or PCAPNG from both directions through logout and socket closure. Include test DNS, encrypted HTTPS, directory queries and every relay attempt, including rejected or repeated packets. Keep TLS intact. Never export keys or log plaintext credentials. Record the revision, reader, attempt, phase changes and clock alignment in a private timeline so the operator needs no stopwatch.
3. **On failure**, preserve the original error and partial recording. If the recorder fails, stop new work, perform bounded cleanup and mark coverage incomplete. Never overwrite the start of the run or repeat a test automatically.
4. **After exit**, check readability, time coverage, packet lengths, drops and truncation. Flag unknown coverage explicitly. Link anomalies to packet ranges locally. Protect raw files like credentials because relay encoding is reversible and images may be recoverable. Keep captures and timelines local, out of Git, build artifacts and shared summaries.

Offline preflight and simulations without network traffic have no packets to record. For synthetic UDP loopback tests, retain both directions of the raw test payloads and label the capture layer. A socket trace cannot establish full network capture coverage.

For a separate [phone test](development/DL04_READ_SESSION.md#optional-phone-observation), sign in with recording off. Start an app-filtered PCAPdroid capture before the test action and save it after closing the app. Stop recording before any reauthentication. The phone capture covers a different client and time window.

### Measure the same work

The [checkout comparison](development/DL04_ORIGINAL.md) records [monotonic timing](development/DL04_MEASUREMENTS.md#read-the-measurements) on both paths. Report elapsed time from account access through local close and separately from the first relay attempt through local close. Exclude the scheduled idle gap. Record reader order and distinguish a fresh login from reuse.

| Scope | Observations for both readers |
| --- | --- |
| Account and [relay directory](../src/ucon_trailcam_smtp/camera/dl04_discovery.py) | Time account access and device selection, DNS and parallel directory queries separately. Mark the first valid reply, the third peer agreeing on the final ordered list and the end of collection. Count timeouts and rejected replies. Preserve all checks, including the strict majority. |
| Session setup | Record wake attempts, wake acknowledgement, binding requests, successful binding, first media and initial settings response. Keep polling counts separate from whole-session retries. |
| SD inventory | Mark the existing live-stream stop request, list request and complete validated list including the final drain. Count decoded live frames and bytes before and after the stop request. Preserve the command order and waits. |
| Original | For each file, mark metadata receipt, the last required block and completed verification. Time SDK temporary file handling separately. Report verified JPEG bytes and duplicate blocks. Keep shared session costs separate for a future comparison using both indexed PIR originals. |
| Closure | Record logout timing and reply shape, local closure and any primary failure. Keep remote resource release unconfirmed. |

Count UDP datagrams and payload bytes by phase and direction at the host socket. Cover `send`, `recv`, `sendto` and `recvfrom` on every relay candidate, including keepalives and rejected input. Count each successful operation once, in the phase active at the time. Flag potentially truncated reads. Report directory UDP separately. Exclude DNS and account HTTPS bytes from relay totals. Label any IPv4/UDP header estimate separately. Decoded media and JPEG bytes overlap socket traffic and must never be added to it.

### Check the measurements

1. Use synthetic clocks, known datagrams and local UDP peers for both readers. Reconcile phase totals in each direction. Read the capture back and check the original packet bytes and order. Explain differences between packets observed on the network and data delivered to a socket. Exercise recorder startup failure, disk exhaustion, interrupted writes and a recoverable partial file. Check permissions and confirm that no raw data reaches public output.
2. Cover delayed and missing directory replies, relay changes, repeats, timeouts and failed cleanup. Preserve partial results and mark unavailable measurements as unknown. Check that observation leaves requests, deadlines, validation and error handling unchanged.
3. The [first recorded pair](development/TEST_EVIDENCE.md#dl04-measurements-and-private-capture-2026-12-14) checked the capture and reports against the same fixed interval and private HD reference. Retain the [step 6 safeguards](development/DL04_ORIGINAL.md#4-run-once), including exclusive account use, separate sessions 300 seconds apart, verified bytes and no automatic retry. No extra wake, PIR walk, phone session or card removal is needed for instrumentation. Review incomplete captures, missing counters or unexplained differences before step 7.

### SIM and battery observations

Keep the operator's own SIM and custom APN unchanged. If available, compare carrier totals for the test window with a similar idle window. Record the reporting interval, possible delay and unrelated camera activity. Never split a combined carrier total between readers without independent evidence. Keep battery and signal readings separate from host traffic and carrier totals.

The operator occasionally sees a recommendation to use the supplied SIM. The trigger and source are unknown. If it recurs naturally, note where it appeared (Android notification or in the app), the approximate stage (overview, camera selection, live view, TF list or unknown) and whether it blocked use. No exact time is needed. Leave notifications untouched during scripted access. Open the app only in a [separate account window](development/DL04_READ_SESSION.md#optional-phone-observation). Timing alone cannot distinguish app logic, a cloud response or camera state. Reproducing the message is optional.

Publish only reviewed aggregates. Keep carrier details, APN values, identifiers, times of activity, screenshots, payloads, logs and card data private.

## Test discipline and release decisions

Use isolated queues and media paths. Keep one active worker per stream. Stop on disputed identity, incomplete data or a checksum mismatch. Preserve the current queue, receipts and media across a program rollback. An uncertain SMTP submission needs reconciliation before any resend.

Record the commit, platform, camera model, firmware, test scope and aggregate results. Keep credentials, identifiers, private paths, precise activity logs and real media private. The [historical DL04 result](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) predates the [step 9 acceptance](development/TEST_EVIDENCE.md#step-9-acceptance). The [short follow-up](development/TEST_EVIDENCE.md#sdk-free-dl04-live-check) tested the merged application without the SDK. New live checks require separate authorization.

The [Phase D review](https://github.com/nocusham/ucon-trailcam-smtp/issues/31) records [notices, artifact hashes and advisory results](development/DEPENDENCY_REVIEW.md) for private DL04 use on Debian 13 x86-64. The owner selected [private source builds](RELEASE_ROADMAP.md#private-dl04-source-builds) with separately installed dependencies. [Additional camera support](https://github.com/nocusham/ucon-trailcam-smtp/issues/32), [video-derived images](https://github.com/nocusham/ucon-trailcam-smtp/issues/33) and [mode readback](https://github.com/nocusham/ucon-trailcam-smtp/issues/34) have separate acceptance criteria. Publication and production activation require the owner's [Phase G decision](https://github.com/nocusham/ucon-trailcam-smtp/issues/36).
