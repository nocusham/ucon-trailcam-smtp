# XEGA XG-23 and UBox interim evidence

The December 2–4, 2026 test package documents an independent read path for one **XEGA XG-23-T-EU4G** on firmware `2447.0.19.24`, with a 32 GB microSD card and UBox for Android `1.1.372`. The operator used a dedicated UBox account and camera. Two separate authenticated sessions retrieved the same complete SD-card MP4. A separate motion test found one new SD entry. The current SMTP workflow has a different acceptance criterion, a verified original still JPEG associated with an event. [UBox research plan](../UBOX_RESEARCH.md) · [Bridge architecture](../ARCHITECTURE.md)

The test numbers refer to the supplied chronicle. Live results come from the operator's runs. The documentation review checked the outer archive and four nested archives, verified all 42 manifest entries, and inspected the supplied source and test records offline. The nested archives preserve earlier snapshots. Private captures and original media stayed with the operator.

## Account, cloud API and telemetry

| Operation | Observation | Remaining question |
| --- | --- | --- |
| UBox account login · XG23-03, XG23-23 | The probe sent `POST /api/pub/account/login/v3` to `portal-uni.ubianet.com` with UBox Android context. Certificate-verified TLS 1.3, HTTP 200 and API code `0` were recorded. The result included `Token`, `Token_secret`, `uuid`, `login_node` and `svcloc.api_dn`, assigning `portal-uni-acc.ubiam.com` in this session. The verified read path used the account token. | Token lifetime and renewal, required context fields and regional service-host behavior. |
| Device selection · XG23-03, XG23-11, XG23-23 | The probe used `POST /api/user/qry/device/list/v2` and selected exactly one matching device from `data.infos`. The response also exposed an `items` array. The operator's device record supplied credentials for the separate relay session. The app trace also showed `POST /api/v2/user/device_list`. | Device-list schema across accounts, firmware and app versions. |
| Cloud events · XG23-03, XG23-05a–c, XG23-11 | `POST /api/user/qry/cloudvideo/list/v2` accepted `device_uids` and UTC-epoch `begin` and `end`. The probe got HTTP 200 and API code `0` with empty `data.items`. The app's `POST /api/user/cloud_list` used `device_uid`, UTC bounds in `timestamp` and a page number. It returned an empty full-day `data.list`, zero items and pages, and `service=false`. Both device-list cloud storage flags were false. | Populated event and media responses, entitlement effects, ordering, pagination and event timestamp semantics. |
| Services and notifications · XG23-11 | App HTTP/2 traces showed `POST /api/user/qry/device/device_services` with service entries containing `uid`, `has_trial` and `services`, and `POST /api/user/qry/notification/get` with empty `data.items` and `refresh_wait_seconds`. Some inspected WebSocket connection attempts showed `bad_certificate` TLS alerts. | Push delivery and the WebSocket's purpose and behavior during ordinary app operation. |

The verified requests used UBox Android app context in `X-UbiaAPI-CallContext` and authenticated the account reads with `X-Ubia-Auth-UserToken`. The device record included owner and capability fields and a distinct set of relay credentials. The account adapter can use the assigned API origin and the exact device match as its starting points.

The UTC-offset probe returned empty results in the centered and both hour-shifted windows. The +1 h window was still in the future at request time. The separate app query covered the entire local day, including the actual recording and both offset candidates. The available results leave cloud event timestamp mapping open. The device reported `time_diff=3600` and `is_dst_enabled=false` during the CET tests.

Observed telemetry included raw battery values 98 and 99, signal value `2`, and online-state string `"2"`. `latest_active_utc` reports device activity. Measurement times for battery and signal, value mappings, and the meaning of raw work mode `0` remain open. The owner previously reported that UBox rejected the Ucon login. XG-23 enrollment in Ucon remains untested. The account flow above applies to the dedicated UBox account. [Provider research context](../UBOX_RESEARCH.md#scope-and-evidence)

## SD inventory, event matching and file integrity

| Evidence | Result |
| --- | --- |
| Controlled clip and clock · XG23-05a, XG23-08, XG23-13 | The SD filename and index place the start at `2026-12-02T17:33:49.323Z` (18:33:49.323 CET). The app showed the minute 18:33. The approximate motion time, on-screen clock and file modification time are separate observations. |
| SD inventory · XG23-08 | The card held 45 matching MP4/JPEG basename pairs under `video/` and `snaps/`. The two 524,288-byte index files, `ubia_record.db` and `ubia_record.dup`, matched byte for byte. The observed layout has a 12-byte header and 45 occupied 12-byte records. Start timestamps, milliseconds and integer duration fields matched the basenames. The remaining fields require more samples. |
| Native list completeness · XG23-12, XG23-23–28 | The decoder correction restored the omitted first entry. The December 2 day list increased from 22 to 23, all matching independent SD-index timestamps. The December 3 app trace went from six to seven entries. The tested day queries used local-day bounds converted to UTC. Multi-page lists and arbitrary interval selection still need tests. |
| Reference MP4 · XG23-08, XG23-12–13, XG23-29–30 | The 720,896-byte, 10.533-second file contains 2304 × 1296 HEVC and mono AAC at 16 kHz. The SD copy, app export and reconstructed app transfer matched byte for byte. The transfer covered 601 blocks. Both independent relay downloads matched the camera's MD5 and the independent SD copy's SHA-256. The second successful run also saved the verified file locally. |
| Companion JPEG · XG23-07–08, XG23-12 | The 13,443-byte, 640 × 360 JPEG reconstructed from 12 blocks matched the SD copy byte for byte. A manual live snapshot also appeared in the Android gallery. Independent retrieval of the companion JPEG, independent automatic stills and the reason the app offers video capture on this setup remain open. |
| Controlled new entry · XG23-31–32 | On December 4 the complete day list grew from three to four. Two consecutive complete lists returned the same new key, with a start of `06:28:47Z` (07:28:47 CET) and raw duration of 10 seconds. The probe counted it once. The result covers one controlled motion interval after a session retry. |

The event probe also exercised repeated, empty, ambiguous and out-of-interval results in offline checks. The tested download selects a fixed reference clip and validates it against a known size and hash. A caller-selectable interval, event and destination are still needed for a reusable client.

## Relay readiness and device controls

The verified path uses P4P, reliable KCP over UDP and native RDT frames. Device-info request/reply `0x03c0` / `0x03c1` yielded a valid 352-byte device-data payload with the XEGA label and 29,801 MiB total SD space and 29,746 MiB free. Day-list `0x0100` / `0x0101`, file offer `0x0104` / `0x0105` and file blocks `0x0106` / `0x0107` were identified in app traces. The independent probe verified the day list and complete MP4. File offers carry name, size and MD5, and data carries offsets for completeness checks. The app transfer reassembly depended on handling short P4P tails and repeated KCP segments correctly. In the successful v2 workflow, valid device info, receive-queue processing, paired read requests and renewed binding were present together. Their individual effects remain open. The app retained one conversation through an observed UDP port change. Direct routing and path changes in an independent client remain open. (XG23-12, XG23-16–30.)

| Session result | Evidence and scope |
| --- | --- |
| First successful MP4 and immediate reconnect · XG23-29 | The first session completed the download and received a close reply with raw status zero. The immediate reconnect registered and received KCP traffic, then timed out before valid device info. The raw status-one close reply lacked matching session fields. |
| Second successful MP4 · XG23-30 | The account logins for the two successes were 429 seconds apart. All five read messages were acknowledged by KCP. The run counted 2,078 unique inbound data segments and 1,348 duplicates. Its close reply again carried raw status zero. |
| Event probe recovery · XG23-32 | The first post-trigger registration was followed by zero accepted KCP datagrams and a device-info timeout. A fresh session after the configured 30-second delay returned both complete day lists. The baseline and final sessions timed out waiting for close replies. |

Track registration, valid device info, complete listings and transfers, and close results separately. The observations support one successful delayed recovery. The minimum reliable interval, timeout causes and close-response correlation remain open.

The app showed SD video enabled, cloud video storage disabled, motion detection enabled, medium PIR sensitivity, the person filter off and an all-day schedule. It exposed image orientation, night view, illumination, audio, detection regions, schedule and time synchronization. Device-info fields agreed with both displayed audio levels in one capture. Native read replies for detection regions and schedules were observed, with 304 and 136 bytes respectively. Their field mappings and the effect of the displayed cloud duration on SD recordings remain open. App traces showed pausing and resuming video around the settings screen within the same session. Independent playback and live control, settings writes and firmware operations remain outside the verified read scope. (XG23-04, XG23-14–22.)

## Comparison with p4p-camera-sdk v0.1.16

| Capability | Pinned SDK source | XG-23 prototype |
| --- | --- | --- |
| Select and download SD media | `list_events(begin_epoch, end_epoch)` and `download_video(event, destination)` expose a range and destination. The latter requests video one block at a time. | Complete day lists and a bulk MP4 transfer are verified for the test case. General event selection and an output path are pending. [SDK SD client](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/sdcard_client.py#L56-L190) |
| Recording calendar and SD status | Build and parse functions for the recording calendar and a builder for a separate SD-status request. | Capacity and free space come from device info. Calendar and separate SD status remain unverified. [SDK SD protocol](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/sdcard.py) |
| Event typing | The parser assigns names to recognized Ucon event types, extracts the drive flag and retains raw `src_status`. | The probe identifies and deduplicates new SD entries. Both XG-23 type/status bytes are still raw. [SDK event parser](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/sdcard.py#L86-L115) |
| Live and playback control | `send_avctrl()` assembles controls including playback mode, stream and audio options. The receive path exposes raw video frames. | The probe receives frames. App traces show pause and resume. Independent active AV control is pending. [SDK relay](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/relay.py#L333-L380) |
| JPEGs and account providers | Low-level JPEG file-type definitions and an asynchronous Ucon account client. The ready-made SD download method selects MP4. | Owner UBox login and device selection are verified. The companion JPEG has an offline byte match. A standalone JPEG fetch and a Ucon adapter are pending. [SDK file types](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/sdcard.py#L45-L51) · [SDK account client](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/src/p4p_camera_sdk/credentials.py#L27-L88) |

## Implementation provenance and project decision

| Source | Role in the supplied package |
| --- | --- |
| `mahumadad/ubox-p4p` · MIT | The packaged codec extract credits this source and retains its license. XG-23 transport choices and read behavior were checked against the test captures and live results. [Pinned source](https://github.com/mahumadad/ubox-p4p/tree/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8) |
| `skywind3000/kcp` · MIT | The packaged C implementation, header and license match tag 1.7.1. [Tagged source](https://github.com/skywind3000/kcp/tree/1.7.1) |
| `plangenh/ubox-relay-bridge`, `JEMcats/ubox_camera_api` · MIT | Method and API-shape references. The package records the inspected revisions and licenses. [Relay reference](https://github.com/plangenh/ubox-relay-bridge/tree/5f19bec86b23eb2d6039efc71aa47f34a136e5c1) · [API reference](https://github.com/JEMcats/ubox_camera_api/tree/0ee063a233a625ac07dafe65113029997033b941) |
| This project and `p4p-camera-sdk` | Historical H4 framing and list handling and the pinned SDK API informed comparison. The package records a discarded SDK-import experiment and historical source inspection. The active v2 Python sources use the credited MIT codec and KCP. [H4 listing](../../src/ucon_trailcam_smtp/h4_events.py) · [SDK NOTICE](https://github.com/ArtemKiyashko/p4p_camera_sdk/blob/v0.1.16/NOTICE) |

The evidence supports work on a standalone XG-23 reader, with these priorities.

1. Establish a bounded, repeatable session and recovery procedure, including observable readiness and close outcomes.
2. Verify an independent companion-JPEG download and generalize interval queries, unique event selection and safe destination writes. Establish separately whether the device can produce automatic still JPEGs suitable for the existing SMTP workflow.
3. Repeat controlled event detection and deduplication. Characterize cloud discovery under the observed entitlement, and record event-type and timestamp evidence before proposing a provider integration.

The working bridge remains scoped to verified DL04 originals. Bridge integration would require a supported event source, verified photo originals, per-account and per-camera isolation, and separate acceptance. The XG-23 results are independent hardware research. Phase D still requires a license decision for `p4p-camera-sdk`. The clarification issue was open when reviewed on December 4. [Release roadmap](../RELEASE_ROADMAP.md#phase-a-findings) · [Upstream license request](https://github.com/ArtemKiyashko/p4p_camera_sdk/issues/1)
