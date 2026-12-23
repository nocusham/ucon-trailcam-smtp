# UBox and Ucon Android app analysis

The December 11, 2026 analysis and follow-up examined UBox `1.1.372` (7271), package `cn.ubia.ubox`, and Ucon `2.0.13` (200130), package `cn.ubia.ucon`. The app findings apply to the inspected builds and call paths. The cited camera observations come from earlier project tests. The analysis used selected DEX instructions, JNI exports and native call sites. Its ARM64 function index had partial coverage.

## Cloud calls and device sessions

The app catalog records 198 matching HTTP method and path pairs declared by the common cloud library in each build. The inspected screens use different parts of that library and its legacy counterpart.

| Screen or field | UBox 1.1.372 | Ucon 2.0.13 |
| --- | --- | --- |
| Home device list | `POST /api/v2/user/device_list` via the legacy client | `POST /api/user/qry/device/list/v2` via the shared client |
| Live-view status lookup | `/api/user/get_devices_dynamic_info` | `/api/user/qry/device/dynamic_info` |
| `online_state` in the selected response model | Number in the legacy status model | String in the shared status model |

The bridge uses the legacy device-list path. The earlier XG-23 probe successfully used the shared path with its dedicated UBox account. The declared routes and model types describe the client builds. Cross-account behavior and the meaning of individual status codes still require runtime evidence. [Bridge cloud API](../../src/ucon_trailcam_smtp/cloud_api.py) · [XG-23 account and telemetry evidence](XG23_UBOX_EVIDENCE.md#account-cloud-api-and-telemetry)

Both builds contain P4P device sessions, UDP LAN discovery and KCP initialization. Ucon also uses the `p4p_client_start2` entry point. The inspected live and SD playback paths use device sessions. Cloud recording lists and download addresses use the HTTP API. Ucon also contains RTSP player components. Cold-start operation over LAN alone and firmware support for RTSP, ONVIF and WebRTC remain open.

## Recording policy and automatic still capture

The inspected UBox recording menu controls when the camera records. Its visibility depends on the device type and hardware package. The device's `record_plan` capability selects the policy list, which offers disabled, continuous or event recording and, in one variant, a schedule. The current policy is read from the advanced-settings reply. The follow-up traces this branch in `UBox/base.apk!classes2.dex`, `AdvancedSettingActivity`, method 38628.

Ucon has a separate Picture mode and Video mode selector in `DeviceSettingRecordActivity`. Its visibility branch allows device-type codes `10`, `12`, `28`, `29`, `39`, `59` and `60`. The type comes from the app's device object, which can be populated by the P4P device-info callback. The follow-up identifies the visibility branch in `UCon/base.apk!classes.dex`, `initView`, method 47721. The numeric type for the tested XG-23 is still unknown.

Both apps contain SD event listing and playback calls. Ucon adds a Super HD recording-list path. On the XEGA XG-23-T-EU4G with firmware `2447.0.19.24`, the inspected menus offered no automatic still setting. A controlled motion trial produced a clip with a companion JPEG, and a reference companion matched an independent SD copy. The video-derived JPEG fallback is a development path for this tested configuration. The WOLFANG WT08 still needs its exact variant, firmware and app build recorded. A motion-triggered original JPEG needs an independent SD comparison for each supported camera and firmware. [XG-23 capture and file evidence](XG23_UBOX_COMPATIBILITY.md#capture-mode-and-photo-acceptance) · [WT08 setup](../UBOX_RESEARCH.md#wolfang-wt08-enrollment-in-ubox) · [Video fallback](../REVIERWELT_VIDEO_TO_JPEG.md)

## PIR notifications and SD correlation

Both builds contain the native event notification path through `libUBIENotify.so` and `EventNotify.eventNotifyCB`. The UBox receiver handles `pir` as type `1` and assigns the same type when the type is absent. Its incoming event time has second resolution. The ordinary device-notification branch filters by push settings and may suppress the notification while live view for that device is active. The Android notification ID comes from the phone's clock when the app processes the event. An SD file key and the original event time remain unverified in the resulting Android notification. The follow-up traces these behaviors in `UBox/base.apk!classes2.dex`, `MessageDealReceiver`, methods 10720, 10722 and 10723.

The tested XG-23 produced a new SD record with cloud video storage off. Push delivery during that event was unrecorded. A marked motion test with cloud storage off and live view closed can compare a visible notification against the new SD entry. Confirm the current app enrollment first. The last documented setup moved this camera from UBox to Ucon. A single time match supports further testing of completeness, timing and duplicate handling. [XG-23 event and clock evidence](XG23_UBOX_FOLLOWUP.md#event-identity-clock-and-source) · [Ucon enrollment](XG23_UBOX_COMPATIBILITY.md#ucon-enrollment-and-capture-settings)

## DL04 capture-mode readback

Ucon populates `DeviceInfo.uconmode` from zero-based byte 333 of the P4P login device-info callback buffer. The follow-up identifies the parser in `UCon/base.apk!classes3.dex`, `DeviceConnectManager.DeviceInfoCallbackInterface`, method 24116 at code units 695–699, with a matching read in the relay manager. The initial setting shows Picture mode for value `1` and Video mode for other values. The selection handler also updates the app state immediately when the user changes the mode.

The DL04 motion tests on firmware `2167.0.13.46` verified the recording-mode changes and captured identical advanced-settings replies (`961`) for both modes. The login callback is a separate source. On 2026-12-23, a strictly read-only three-way comparison of fresh native sessions on firmware `2167.0.13.46` confirmed that the decoded 468-byte P4P login access reply (`0x00421206`, 452-byte body) carries a 64-byte prefix before the 388-byte `DeviceInfo` buffer, placing `uconmode` at body offset `397` (decoded packet offset `413` = `16 + 64 + 333`) with values `1` (picture), `0` (video) and `1` (restored picture). [DL04 mode and preview evidence](TEST_EVIDENCE.md#deatti-dl04-recording-mode-and-preview-2026-12-05) · [Native readback evidence](TEST_EVIDENCE.md#dl04-capture-mode-readback-2026-12-23)

## DL04 relay and photo selection

The [step 8.1 review](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#step-8-follow-up-and-step-81-investigation) on 2026-12-16 covered Ucon 2.0.13 (200130). The reported SHA-256 digests of the base APK and ARM64 split match the [source builds](#source-builds). The review traced Java, selected DEX instructions, JNI and the ARM64 library selected on Android API 29 and later. Decompiler errors and a partial native index limit coverage. The older Android path and UBox were outside this follow-up.

The review used static analysis and existing measurements. It involved no app execution or new account or camera access. The build and Android API level used for the [phone recording](TEST_EVIDENCE.md#same-image-app-comparison) remain unverified.

### Early media and return routes

Ucon can initialize KCP before relay access succeeds. A valid incoming PUSH can queue an ACK while the return route is still zero. ACKs and KCP data share the outbound route. The matching large access reply supplies the route on this path. Success also starts outgoing keepalives. An incoming compact reply refreshes liveness without installing that route or immediately echoing the packet. Receiving media alone does not establish readiness for SD commands.

In the first two phone attempts, all 729 outgoing KCP datagrams carried only ACKs and used a zero route. Of these, **627** followed the first compact reply in their respective attempts. Neither attempt showed a large access reply or an SD request. This sequence is consistent with the inspected path. The capture cannot establish packet loss or how the relay handled the ACKs.

Ucon can reuse a conversation number across reconnects. Separate attempts by time and directory or access phases before comparing flows, conversations and sequence numbers. A retry in the app does not establish which attempt produced a delayed callback.

The [optional Python reader](../../src/ucon_trailcam_smtp/camera/dl04_relay.py) waits for a matching compact reply, uses its route and starts KCP after binding. It requires a complete video frame and an acknowledged settings exchange before listing. The [capture comparison](../../tools/dl04_acks.py) measures agreement with the first compact route and counts zero routes separately. A match does not establish how Ucon acquired the route.

All **4,448** measured outgoing KCP datagrams in the ten successful VM sessions matched their reference route. The [1,042 extra PUSH copies in four paired comparisons](TEST_EVIDENCE.md#kcp-sender-clocks-and-file-positions) remain unexplained. The two service checks had 18 and 20 additional copies respectively, outside those pairs. Keep feedback, timeouts and session limits unchanged. Host traffic does not establish billed SIM usage.

### SD selection and cleanup

The app can stop live video without ending the session. A fixed delay before listing is unproven. The normal list path compares the accumulated row count with the current total, which accommodates the [observed final-page total](TEST_EVIDENCE.md#dl04-deferred-list-total-2026-12-13). Count equality alone cannot establish unique coverage.

The app retains seconds even when it displays only minutes. The two motion originals in the same minute occupied different seconds and both matched the independent card copies. A cloud event ID does not resolve a tie between two SD entries in the same second. The general meaning of the SD status byte remains open.

With the timeline disabled, entering playback can automatically select the first row and request a full image if that row is a photo and the file is absent from cache. This could explain the extra HD transfer. The recording cannot establish the timeline setting, cache state or exact trigger. The app can request additional originals in one session.

Keep the [service checks](../INTERNAL_CAMERA_LIBRARY.md#service-integration) in place. Allow one complete list and at most one original per binding. Require an exclusive PIR record with event code 4, status 1 and length 65535. File type 3 identifies an original and cannot establish the motion trigger by itself. Reject previews, verify the entire file and recheck competing identities before submission.

The app can clean up locally after a logout reply or a timeout. Record the echo, local closure and any independent camera observation separately. None establishes remote relay resource release. The service requires positive evidence of local closure before storing an original.

### Account and device observations

One Ucon HTTP path can show an expired-login prompt for application code `10004`. Confirmation clears local session and device state. Other paths can show the same prompt. Its cause on the phone remains unknown. The [offline service comparison](TEST_EVIDENCE.md#dl04-event-list-errors) checks how the worker handles this code and HTTP 401.

Battery and signal can come from the cloud device list, cached state or live media metadata. Measurement age and the physical wake effect of a cloud read are unresolved. The [SIM notice](../INTERNAL_CAMERA_LIBRARY.md#sim-and-battery-observations) has several possible paths involving cloud policy, device information and local checks. A local timer and counter can advance without a visible dialog. The particular prompt remains unidentified. Leave SIM, APN and capture mode unchanged.

The review also confirmed that the app reads capture mode from login device information. The [SDK readback question](#dl04-capture-mode-readback) remains open in [#34](https://github.com/nocusham/ucon-trailcam-smtp/issues/34).

## Questions for a separate operator run

Was the app build or Android API level recorded at the time of the phone comparison? A current version check cannot establish either value retrospectively. If a login or SIM prompt recurs naturally, note which view was open and whether the prompt blocked use. No screenshot or reproduction is required.

For [DL04 field checks](DL04_READ_SESSION.md#optional-phone-observation), keep the whole account exclusive. End all scripted access before opening the phone app. Manual comparison with PCAPdroid is optional. Leave recording off during sign-in and accept partial or absent TLS visibility. Treat each app and camera combination separately.

Keep app packages, account data, raw captures and proprietary material private. Share only reviewed behavioral findings and synthetic examples.

## Source builds

These APK digests are recorded in the supplied app analysis, `analysis.zip`. The follow-up report `UBOX_UCON_APP_FOLLOWUP_PRUEFBERICHT.md` records the selected verification points and compares them with project commit [`5f51adc0fdd2`](https://github.com/nocusham/ucon-trailcam-smtp/commit/5f51adc0fdd257586f22820a19ef41f29701302e).

| App build | Package artifact | SHA-256 |
| --- | --- | --- |
| UBox 1.1.372 (7271) | Base APK | `2c4041e9cb8d6e3fe45153e20a3176a517725be30ad8aa211abf43d15b92ce86` |
| UBox 1.1.372 (7271) | ARM64 split APK | `c29d078d81cde2f381f2c9e37e9bf2dea5e42f4475ef1b706112b28adc0d17e8` |
| Ucon 2.0.13 (200130) | Base APK | `8a2110051bdf9d8b27dbe43f4c745b40848e174dede901c866fdb0b628c20763` |
| Ucon 2.0.13 (200130) | ARM64 split APK | `cee6e51512210c2038612125661d8064ec9dbddd74ac480b239635f7183ab0cc` |
