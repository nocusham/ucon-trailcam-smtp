# UBox protocol research and additional-camera validation plan

The November 26, 2026 review compared public sources with the DEATTI DL04 implementation. Tests on December 2–4 then verified a standalone XG-23 read path on a separate UBox account. The December 4 follow-up verified independent companion-JPEG retrieval, complete SD reads after measured reconnects and a second controlled motion record. The minimum reliable reconnect interval and automatic still capture remain open. [XG-23 follow-up](development/XG23_UBOX_FOLLOWUP.md) · [Interim evidence and SDK comparison](development/XG23_UBOX_EVIDENCE.md)

The owner reported video capture with no still-photo switch shown for this XG-23. UBox rejected the Ucon account login. The cause of the capture-mode limitation remains open. [XG-23 enrollment result in Ucon](#xega-xg-23-enrollment-in-ucon)

The December 11 Android review documents the device-list calls used by the inspected app screens, the recording-menu conditions, PIR notification handling and the DL04 mode field. Its static findings are tied to specific APK builds. [UBox and Ucon app analysis](development/UBOX_UCON_APP_ANALYSIS.md)

## Scope and evidence

- Reference camera: DEATTI DL04 (Ucon account), historically called H4 in this repository. Existing SD-original, SMTP and bounded continuous service tests succeeded using the internal SDK-free camera library.
- Additional cameras: both the XEGA XG-23 and WOLFANG WT08 are currently enrolled in the separate **UBox account** (the XG-23 underwent an earlier historical Ucon menu check on 2026-12-05). Full multi-provider support for both Ucon and UBox accounts is tracked in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65), alongside camera capture/intake checks in [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32) and the Revierwelt video-to-JPEG fallback in [#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33). [WOLFANG app check](#wolfang-wt08-enrollment-in-ubox)
- External source: [mahumadad/ubox-p4p, pinned revision 6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8](https://github.com/mahumadad/ubox-p4p/tree/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8). GitHub metadata reports last push 2026-07-22; later issue reports were also inspected. This was a static source/documentation review, not a reproduction of its experiments.
- The historical comparison used [p4p-camera-sdk v0.1.16](https://github.com/ArtemKiyashko/p4p_camera_sdk/tree/v0.1.16). The SDK itself attributes its P4P crypto implementation to ubox-p4p. Its [credentials.py](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/credentials.py) and [p4p_crypto.py](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/p4p_crypto.py) were inspected.

Evidence labels below distinguish our tested behavior, external author reports/source code, and hypotheses to test.

## 1. REST cloud API: high reuse potential

The table records the historical source comparison. The XG-23 test confirmed a different login path and an assigned API host. Both its bounded API calls and the app's full-day cloud list were empty for the account with cloud video storage disabled. [Observed XG-23 API](development/XG23_UBOX_EVIDENCE.md#account-cloud-api-and-telemetry)

| Aspect | Current Ucon implementation | Historical UBox reference |
| --- | --- | --- |
| Portal | https://portal-uni-acc.ubiam.com | https://portal.ubianet.com |
| App context | app=ucon, ver=2.0.10 | app=ubox, ver=3.0.0 |
| Login | POST /api/v3/login | Same path/method |
| Device list | POST /api/v2/user/device_list | Same path/method |
| Event list | POST /api/user/qry/cloudvideo/list/v2 | Same path/method |
| Password encoding | HMAC-SHA1 with empty key, Base64 translated +/= to -_, | HMAC-SHA1 with 64 zero bytes, same Base64 mapping; equivalent for HMAC-SHA1 |
| Auth header | X-Ubia-Auth-UserToken (case-insensitive header name) | Same header documented |
| Request context | X-UbiaAPI-CallContext with app, version, UUID and language | Same header; documented UBox context additionally includes os=android |
| Device response | data.infos, device_uid, device_name, device_pwd, dynamic_info | Overlapping fields documented |
| Event request | device_uids array, begin/end UTC epoch seconds | Same shape |
| Event response | data.items, uid, itemid, et_utc, img_url, type, battery etc. | uid, itemid, et_utc, img_url documented; other fields need verification |

Source: [ENDPOINTS.md, lines 9–145](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/ENDPOINTS.md#L9-L145), compared with this project's cloud_probe.py and the former SDK credentials.py.

Caveats: ENDPOINTS.md describes a working server.py but that file is absent from the pinned public tree. Its reported REST behavior is therefore documentation evidence, not an inspected executable implementation. Another historical document lists GET/device_list and Bearer authentication; ENDPOINTS.md explicitly prefers POST and X-Ubia-Auth-UserToken based on the author's experience. Verify with normal authorized UBox account requests rather than treating either description as a current API contract. Do not assume cross-login, token interchangeability, regional portal equivalence or continued availability of these app versions. UBox's photo event type, battery value meaning, capture versus event-end timestamp, retention, pagination, entitlement and latest_active_utc are unverified for the XG-23. The UBox notes label online_state=2 as online; do not import that interpretation as proof of physical reachability.

Phase 1 implementation ([#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65)) introduces an explicit SDK-free provider abstraction (`src/ucon_trailcam_smtp/cloud_providers.py`) with fixed HTTPS login origins (`https://portal-uni-acc.ubiam.com` for `ucon`, `https://portal-uni.ubianet.com` for `ubox`), separate credentials (`UCON_ACCOUNT`/`UCON_PASSWORD` vs. `UBOX_ACCOUNT`/`UBOX_PASSWORD`), no cross-portal fallback, and fail-closed `svcloc.api_dn` validation restricted to exact HTTPS origins or bare hostnames matching the verified portal hosts (`portal-uni.ubianet.com` and `portal-uni-acc.ubiam.com`; live UBox logins return `svcloc.api_dn` with an `https://` prefix). **Open investigation point:** verify whether additional regional UBIA portal hosts exist and how regional `svcloc.api_dn` assignments behave across accounts before considering any expansion of the host allowlist. Per-provider token/UUID lifecycles, cursors and persisted backoff/login incidents follow in Phase 2 of #65. Keep device passwords and account secrets out of logs, and treat account login as separate from camera relay authentication.

## 2. Shared P4P ancestry and practical differences

The external project documents a vendor P4P envelope, master/relay discovery, KCP reliable UDP and an RDT layer. Its video path confirms standard 24-byte KCP segment headers and 32-byte RDT media headers (not a claim that SD file/control frames all use that format). The [internal DL04 codec](../src/ucon_trailcam_smtp/camera/_p4p.py) adapts the upstream MIT-licensed implementation, retains the notice and includes DL04-specific corrections.

| Detail | External source | Our validated path / proposed test |
| --- | --- | --- |
| KCP binding | Python kcp >=0.1.6; reference experiments use 0.1.6 | Same installed version on reference server; pin in production packaging |
| Full-block crypto | Rotation, XOR, byte permutation; same algorithm in vendored SDK | The DL04 codec handles the full block and the DL04 tails. The [offline suite](../research/xg23/README.md#what-the-tests-cover) exercises a separate codec excerpt. |
| Short crypto tails | encode/decode apply XOR only for all remaining bytes | DL04 correction handles power-of-two tails 2/4/8 bytes; test on UBox, not yet assumed universal |
| Outbound relay KCP | wrap_relay_kcp returns plaintext; _relay_one_cycle sends it directly | The DL04 codec encodes the complete envelope before sending |
| Relay binding | Compact alive accepted as stream-response alias; conversation echoed | DL04 verifies the echoed requested conversation and uses validated compact response; keep fail-closed checks |
| Receive handling | Direct stream loop calls get_received once per datagram; relay path uses best-effort manual reassembly with gaps | Our receive path drains all queued KCP messages and buffered application frames; gap skipping is unacceptable for originals |
| Output goal | Live HEVC clips/snapshots; short relay bootstrap observed | Complete SD JPEG with metadata size, MD5, SHA256, safe native filename and receipt |

Sources: [p4p_crypto.py](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/p4p_crypto.py), especially lines 35–85 and 137–192; [p4p_stream.py](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/p4p_stream.py), especially lines 424–454 and 545–584; [KCP_DEMUX.md](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/KCP_DEMUX.md#L13-L64). The [former source tree](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc) contains the historical SDK adapters and H4 overrides.

The external author reports about one GOP (roughly two seconds of video) from the relay and repeated KCP windows without progress. The author proposes that upstream ACKs may not reach or be applied by the camera; the findings document also allows missing upstream fields or bounded bootstrap behavior. A phone test using relay-only transport reportedly succeeded. Our DL04 path achieved complete file transfer under different camera/network/client conditions. The XG-23 read probe has since verified full MP4 transfers and observed intermittent timeouts before valid device info. The cause of the reported external failure remains open. Distinguish wake acknowledgement, binding, camera KCP progress, native control reply and file completion in diagnostics. Avoid persistent live streams, unnecessary wake bursts and gap-tolerant reconstruction for battery-operated original retrieval. Do not hard-code historical server IPs or open inbound ports simply because an older external example uses a VPS. [XG-23 relay evidence](development/XG23_UBOX_EVIDENCE.md#relay-readiness-and-device-controls)

See [README sections 4–6](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/README.md#L167-L253) and [FINDINGS.md relay analysis](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/FINDINGS.md#L304-L337).

## 3. SD-original retrieval is still a separate compatibility gate

External ENDPOINTS.md section 4 describes cloud snapshots but no verified full cloud-video or SD playback implementation. Its IOCTRLS.md lists AVIOCTRL_LISTEVENT among not-yet-wired operations. The public source tree contains no demonstrated equivalent of our verified SD-original file workflow. The open [issue #2](https://github.com/mahumadad/ubox-p4p/issues/2) asks for retrieval of previously recorded footage from a 4G camera SD card. A clip or frame captured from live HEVC is not the original PIR JPEG.

For DL04 we already have staged native SD listing (256/257), timestamp correlation (observed cloud photo type 1 / SD type 4, length 65535), original metadata (260/261), data (262/263), complete block coverage and metadata MD5 checks. These are candidates for a controlled read-only comparison, not a universal UBox command/schema mapping. Never substitute img_url or a live frame silently. If SD list type, metadata checksum, file type or native name differs, stop and investigate against the official app for the owned camera. Do not guess at firmware settings, recording controls or deletion commands. Verify the downloaded file against an independently obtained original from that camera's SD card.

For the tested XG-23, the native path returned complete video files and 640 × 360 companion JPEGs. The [first companion JPEG](development/XG23_UBOX_FOLLOWUP.md#sd-selection-and-file-integrity) matched the independent card copy byte for byte. The [second companion](development/XG23_UBOX_COMPATIBILITY.md#capture-mode-and-photo-acceptance) matched its card copy by size and SHA-256. A motion-triggered original still remains unverified.

Sources: [ENDPOINTS.md, lines 287–310](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/ENDPOINTS.md#L287-L310), [IOCTRLS.md, lines 105–115](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/IOCTRLS.md#L105-L115); local h4_events.py, h4_download.py, event_match.py.

## 4. Relevant open upstream issues

The November 26 review recorded the following external user reports. The dedicated XG-23 tests are reported separately. [XG-23 evidence](development/XG23_UBOX_EVIDENCE.md)

- [#2 Recording Retrieval from SD card](https://github.com/mahumadad/ubox-p4p/issues/2), opened 2026-07-18: no solution in the reviewed issue.
- [#3 Accessing 4G camera, password?](https://github.com/mahumadad/ubox-p4p/issues/3), opened 2026-08-26: uncertainty about device credentials. The December XG-23 test used the owner's device-list record for that camera and authenticated a read session. Applicability to other models remains open.
- [#4 Relay wake acknowledgements but no session on XG-S20-AU4g / RBX](https://github.com/mahumadad/ubox-p4p/issues/4), opened 2026-08-30: another Xega model, XG-S20, firmware 2254.0.19.23, not XG-23. The reporter used a Windows implementation based on the pinned builders, not the unmodified external CLI. Eleven attempts and another reachability probe received wake responses but no binding/session or media; official UBox app live view worked. KCP media delivery was never reached. This is a reason to test pre-session discovery/binding independently and not assume every 4G model is compatible. Our outbound KCP fixes cannot explain a failure that precedes KCP without additional evidence. All three issues were open with no comments when inspected.

## 5. Sleep, hardware and data use

The external research reports an Ingenic T23 platform with Wi-Fi/companion MCU and optional EC618 modem, and distinguishes radio wake from encoder availability. Its local dashboard and some long-stream experiments use on-device SD scripts, LAN tooling and firmware/runtime patches. These are outside our requirements; the exact platforms of the ordered cameras are unknown. A Wi-Fi test result cannot be assumed to hold for an LTE device.

Retain the event-driven approach: passive authenticated cloud polling, no direct session without a due original, short bounded downloads, no continuous live stream, no firmware changes, no on-device scripts. After each model is supported, test after prolonged idle and measure actual SIM usage independently of server UDP estimates. Source: [DEVICE_FIRMWARE.md](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/DEVICE_FIRMWARE.md), [APP_INDEPENDENCE.md](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/docs/APP_INDEPENDENCE.md).

## 6. Recommended architecture for later multi-provider support

Keep one application and reuse the queue, mail routing, retries, telemetry, retention and the optional image footer. The [internal camera library plan](INTERNAL_CAMERA_LIBRARY.md) starts with private DL04 use and has retired `p4p-camera-sdk` completely ([step 10](development/TEST_EVIDENCE.md#sdk-removal)). All ongoing Ucon and UBox provider and camera work builds on this internal SDK-free library. Full multi-provider support for **both Ucon and UBox accounts** across all CLI and service workflows is tracked in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65), while XG-23 and WT08 capture and event-intake criteria remain in [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32).

For multi-provider support ([#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65)), separate account authentication from camera-specific transport. Scope tokens, cloud cursors, login and API incidents and backoff to the provider and account. Avoid assuming that a camera UID is globally unique across providers. Preserve sent and uncertain receipts across any schema migration, document backup and rollback, and test deduplication.

Select validated transports explicitly. Reject unsupported cameras and keep newly discovered cameras disabled. Keep each DL04 session sequential.

## 7. Staged test plan

The owner [closed L3 on December 4, 2026](development/TEST_EVIDENCE.md#l3-post-minimum-evidence-2026-12-04) with the recorded limitations. Preserve the L3 checkout and data. For new tests, use isolated databases and media directories, private recipients and authorized accounts. Keep live installations separate and run only one worker per camera stream. Publish only sanitized metadata and aggregate counters.

The roadmap tracks a Revierwelt video-to-JPEG fallback for the XEGA XG-23 and WOLFANG WT08 if the tested camera cannot be switched to automatic still capture. [Implementation task](RELEASE_ROADMAP.md#revierwelt-video-to-jpeg-fallback)

### WOLFANG WT08 enrollment in UBox

On December 5, 2026, the owner reported successful enrollment of the WOLFANG WT08 in the UBox app. The settings checked in UBox showed no identifiable picture mode. The ordered model was previously recorded as `WT08-WB`. On December 23, 2026, read-only UBox cloud discovery (`ucon-trailcam-smtp devices --provider ubox` and a follow-up cloud metadata inspection with zero camera wakes) verified both the XEGA XG-23 and WOLFANG WT08 in the UBox account: the WT08 reports cloud `model_num="2420"` (`product_id=901156`, `vendor_id=10000108`, cloud catalog firmware `2420.0.19.29`, `ps_name="eu"`), sharing identical `model_dev_type=1`, `device_type=0`, capability bitmasks (`dev_func=3160613`, `dev_func_ex=[2, 0, 32, 0]`), `time_diff=3600`, `is_dst_enabled=False`, `has_cloud_storage=False`, `is_cloud_storage_opened=False` and `is_notice_enabled=True` with the XEGA XG-23 (`model_num="2447"`, cloud catalog firmware `2447.0.19.29`). Seven-day `POST /api/user/qry/cloudvideo/list/v2` queries and `POST /api/user/qry/notification/get` were empty for both cameras while cloud storage remained off. Exact hardware suffix, installed camera firmware (via P4P device info), app version and automatic still capture remain to be recorded. [UBox live smoke evidence](development/TEST_EVIDENCE.md#ubox-account-discovery-live-smoke-test-2026-12-23) · [Earlier model reference](development/DEVELOPMENT_HISTORY.md)

1. Record the exact model label/suffix, installed firmware version (via P4P readback), app version and SIM type. Keep device identifiers private.
2. Verified on 2026-12-23: camera discovered in the UBox account via `devices --provider ubox` (`data.infos`) with live battery, signal and `latest_active_utc` telemetry; keep `enabled = false` until Phase 2 / #32 testing.
3. Check whether a controlled PIR trigger with the app closed and cloud storage off passively advances `dynamic_info.latest_active_utc` (candidate zero-wake cloud activity hint) and whether an automatic still mode exists.
4. For a known event, use one bounded relay test for SD listing and original retrieval, with the internal native reader path as a candidate. Compare native name, capture time, dimensions, device checksum and bytes against an independent SD copy. Use the ordinary app workflow as a reference if the responses differ.
5. Test a batch, idle no-relay behavior, restart deduplication, SMTP routing to a distinct private recipient, and mixed-provider coexistence with DL04 (Ucon). Include a simulated or naturally occurring single-camera failure, ensuring it does not block the other camera. Record actual SIM consumption separately.

### XEGA XG-23 (UBox) · standalone validation

The XEGA XG-23 is currently enrolled in the **UBox account** alongside the WOLFANG WT08. The operator found SD video and motion detection enabled and no automatic still mode in the menus checked. The compatibility review also verified the bridge's photo match rule offline. One intraday read matched the complete day reference after client filtering, and a generic MP4 read matched an independent SD copy. Automatic original still capture remains unverified for this setup. On December 23, 2026, read-only UBox cloud inspection additionally confirmed `token_valid_hours=696`, `svcloc` host separation (`api_dn`, `evt_dn=log.ubianet.com`, regional `pay=portal-us.ubianet.com`), identical responses between `/api/user/qry/device/list/v2` and `/api/v2/user/device_list` (with `data.infos` holding all 37 fields while `data.items` holds only 12 summary keys), empty 7-day `cloudvideo/list/v2` and empty `notification/get` while cloud storage is off. [Original-photo compatibility review](development/XG23_UBOX_COMPATIBILITY.md) · [UBox live smoke evidence](development/TEST_EVIDENCE.md#ubox-account-discovery-live-smoke-test-2026-12-23)

1. Establish whether the tested firmware exposes automatic still capture. If available, associate one controlled capture with its event and compare the retrieved original with the card.
2. Extend the standalone reader evidence if needed for continuous intake. Use the measured reconnects and complete day reads as the baseline for close correlation, intraday query widths, camera-generated page boundaries and token renewal.
3. Use the two controlled motion tests as the SD event baseline and test whether a controlled motion event passively advances `dynamic_info.latest_active_utc` as a zero-wake SD-read hint. Establish read cost, completeness and duplicate handling under the intended cadence before choosing an event source. Cloud event availability depends on separately verified entitlement and responses.
4. Integrate UBox account discovery and native stills (or the video-to-JPEG fallback in [#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33)) on top of the multi-provider foundation in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65). Test per-account backoff, per-camera routing and deduplication, and authorization separation in mixed-provider acceptance. [Follow-up evidence and implications](development/XG23_UBOX_FOLLOWUP.md#project-implications)

### XEGA XG-23 enrollment in Ucon

- [x] **Historical check (2026-12-05): add the XEGA XG-23 in the Ucon app.** On December 5, 2026, the owner temporarily added the camera in Ucon after removing it from UBox and inspected the recording settings. The checked menu still offered no picture/video toggle. The camera has since been returned to the **UBox account** alongside the WT08. [Enrollment and recording settings](development/XG23_UBOX_COMPATIBILITY.md#ucon-enrollment-and-capture-settings)

### Post-L3 capture mode comparison

On the DEATTI DL04 (H4) with firmware `2167.0.13.46`, the owner confirmed both photo/video switches in Ucon and reproduced both writes in historical December 4–5 tests (using IOCTRL `74` with reply `75`). Controlled motion produced a photo in picture mode and a clip with a retrievable JPEG preview in video mode. On 2026-12-23, a strictly read-only three-way live comparison (photo -> video -> photo restored in Ucon, separate fresh sessions) verified native capture-mode readback in the internal camera library (`src/ucon_trailcam_smtp/camera/dl04_relay.py`): decoded 468-byte P4P login access reply `0x00421206` (452-byte body) carries `1` (photo) and `0` (video) at body offset `397` / packet offset `413` (`16`-byte P4P header + `64`-byte login prefix + zero-based `DeviceInfo.uconmode` byte `333`), while `961` (368 bytes) and all 31 inspected cloud `device_list` scalar fields remained mode-invariant. [DL04 recording and preview evidence](development/TEST_EVIDENCE.md#deatti-dl04-recording-mode-and-preview-2026-12-05) · [Native readback evidence](development/TEST_EVIDENCE.md#dl04-capture-mode-readback-2026-12-23)

1. **Native DL04 readback ([#34](https://github.com/nocusham/ucon-trailcam-smtp/issues/34)).** Implemented read-only fail-closed parsing (`photo | video | unknown`) in `DL04Reader`, exposed in `SessionEvidence`, `tools.dl04_session` and a redacted worker warning when `capture_mode=video` is observed (awaiting owner review/closure of #34). [App-side field and evidence](development/UBOX_UCON_APP_ANALYSIS.md#dl04-capture-mode-readback)
2. **Compare physical SD files.** Use the known event timestamps to compare the JPEG and MP4 with independent card copies and check whether the preview has its own file.
3. **Check the XG-23 separately.** The app exposed SD video and motion detection, and the controlled trigger produced a clip with a companion JPEG. Use the UBox account to verify the setting and model support before a bounded, reversible trial. A regular app action, matching read-only capability evidence or firmware-specific vendor confirmation can provide that basis. Require readback and files from a new motion event. An automatic still requires a complete JPEG verified against an independent SD copy. [XG-23 capture evidence](development/XG23_UBOX_COMPATIBILITY.md#capture-mode-and-photo-acceptance)

The verified DL04 behavior applies to persistent motion capture for the tested firmware. The project also records `AVCTRL 9` for live-view HD/SD selection and `AVCTRL 2` in the playback session. [H4 session observations](https://github.com/nocusham/ucon-trailcam-smtp/blob/e7291cf35cb443982de070eb573a2eb354393110/docs/development/DEVELOPMENT_HISTORY.md#L205-L219) · [Phase E and live-test scope](RELEASE_ROADMAP.md#l3-and-s56-evidence)

## 8. Reuse and licensing

The external repository contains an [MIT LICENSE](https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/LICENSE) with an interoperability disclaimer; GitHub metadata classifies it as Other/NOASSERTION. The text grants MIT permissions subject to retaining the notices. The retired `p4p-camera-sdk` explicitly attributed its vendored codec to that project. The [internal DL04 codec](../src/ucon_trailcam_smtp/camera/_p4p.py) and [XG-23 offline suite](../research/xg23/README.md#provenance-and-privacy) record the source revisions and retain the MIT notices for their codec excerpts and KCP sources. Preserve applicable notices and component provenance in future code imports. `p4p-camera-sdk` was retired in step 10 ([#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41), [#54](https://github.com/nocusham/ucon-trailcam-smtp/pull/54)), and Phase D completed on 2026-12-18 for SDK-free private builds; the [upstream SDK license request](https://github.com/ArtemKiyashko/p4p_camera_sdk/issues/1) applies only to historical legacy checkouts. [XG-23 provenance](development/XG23_UBOX_EVIDENCE.md#implementation-provenance-and-project-decision)

Potential upstream feedback after successful model validation: narrowly scoped tests for encoded relay output, tail handling and complete receive-queue draining, with synthetic fixtures and sanitized aggregate observations. Do not present DL04 results as proof of the cause of issue #4; do not post private captures or identifiers. No external issue or pull request created by this review.

## Conclusion

The XG-23 results support a standalone SD reader for the tested firmware. Multi-provider Ucon/UBox account support ([#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65)), automatic still capture and a durable event source ([#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32)), and the Revierwelt video-to-JPEG fallback ([#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33)) are the next compatibility gates for UBox cameras on top of the internal SDK-free camera library. [Release roadmap](RELEASE_ROADMAP.md)
