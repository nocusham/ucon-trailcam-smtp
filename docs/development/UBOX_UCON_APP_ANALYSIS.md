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

The DL04 motion tests on firmware `2167.0.13.46` verified the recording-mode changes and captured identical advanced-settings replies (`961`) for both modes. The login callback is a separate source. Its equivalence to a device-info payload exposed through the project's pinned Python SDK remains open. The expected device values `1` for picture and `0` for video still need a comparison of fresh callback buffers on that firmware. Compare the value in separate sessions and restore the starting mode afterward. [DL04 mode and preview evidence](TEST_EVIDENCE.md#deatti-dl04-recording-mode-and-preview-2026-12-05)

## Questions for a separate operator run

The operator reports that Ucon can request a new login after a script signs in. For [DL04 field checks](DL04_READ_SESSION.md#optional-phone-observation), keep the whole account exclusive. End all scripted access before opening the phone app. Manual comparison with PCAPdroid is optional. Leave recording off during sign-in and accept partial or absent TLS visibility. Treat each app and camera combination separately.

Any further APK analysis requires its own assignment on the operator's separate test machine. Record the app build and architecture locally. Prioritize the following questions for SDK replacement.

- Which app response triggers the expired-login prompt, and does the client discard a token or the entire account context?
- How does the app associate the device-info callback, settings reply 961 and current session? Which event indicates actual remote release?
- Which clock and identifiers connect a motion event, SD listing, native filename, preview and original? How does the UI handle two events in the same second?
- Which device-list or dynamic-info fields represent cached battery and signal observations? Can a read wake the camera?
- What triggers the [occasional SIM recommendation](../INTERNAL_CAMERA_LIBRARY.md#sim-and-battery-observations) in Ucon? Does the display decision use a local rule, a cached value, a cloud response or a camera report? Can the app suppress repeat prompts?

Keep app packages, account data, raw captures and proprietary material private. Share only reviewed behavioral findings and synthetic examples. These are open questions. No new APK inspection was performed for the field guide.

## Source builds

These APK digests are recorded in the supplied app analysis, `analysis.zip`. The follow-up report `UBOX_UCON_APP_FOLLOWUP_PRUEFBERICHT.md` records the selected verification points and compares them with project commit [`5f51adc0fdd2`](https://github.com/nocusham/ucon-trailcam-smtp/commit/5f51adc0fdd257586f22820a19ef41f29701302e).

| App build | Package artifact | SHA-256 |
| --- | --- | --- |
| UBox 1.1.372 (7271) | Base APK | `2c4041e9cb8d6e3fe45153e20a3176a517725be30ad8aa211abf43d15b92ce86` |
| UBox 1.1.372 (7271) | ARM64 split APK | `c29d078d81cde2f381f2c9e37e9bf2dea5e42f4475ef1b706112b28adc0d17e8` |
| Ucon 2.0.13 (200130) | Base APK | `8a2110051bdf9d8b27dbe43f4c745b40848e174dede901c866fdb0b628c20763` |
| Ucon 2.0.13 (200130) | ARM64 split APK | `cee6e51512210c2038612125661d8064ec9dbddd74ac480b239635f7183ab0cc` |
