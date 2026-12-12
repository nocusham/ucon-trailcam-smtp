# XEGA XG-23 and UBox follow-up evidence

The December 4, 2026 follow-up verified independent downloads of two SD companion JPEGs, successful relay reconnects at measured gaps and a second controlled motion event. The operator tested the same XEGA XG-23-T-EU4G on firmware `2447.0.19.24`, UBox Android `1.1.372` and the dedicated UBox account. The follow-up live records cover 07:40:45–08:14:24 UTC (08:40:45–09:14:24 CET). The initial session series ran with the app closed. Historical and follow-up evidence describe this unit, firmware and account configuration. [Interim evidence and SDK comparison](XG23_UBOX_EVIDENCE.md)

## Relay readiness and reconnects

Three separate sessions used the same read procedure for the local calendar day of December 2. Each session authenticated, reached a matching camera-ready reply and verified the 352-byte device-info payload. Each returned the same 23 unique SD keys in a complete one-page list. All read controls were acknowledged and no KCP segments were pending at completion. Device info reported 29,801 MiB total SD space and 29,743 MiB free.

| Session | Previous local socket close to relay start | Relay attempt duration | Close reply |
| --- | ---: | ---: | --- |
| Initial read after idle | Unmeasured | 8.062 s | 52 bytes, raw status `0`, comparable fields unavailable |
| Longer reconnect | 429.552 s | 8.253 s | 68 bytes, raw status `1`, compared fields differed |
| Shorter reconnect | 30.530 s | 8.081 s | 52 bytes, raw status `0`, comparable fields unavailable |

These intervals include authentication and operator delay. The shorter reconnect followed the raw status-one reply and completed the same read. This series demonstrates a repeatable read procedure at the tested intervals. A reliable minimum interval and session-correlated close confirmation remain open. The earlier failed immediate repeat had an unmeasured socket gap. The historical 429-second interval was between the account logins of the two successful MP4 runs. [Interim relay evidence](XG23_UBOX_EVIDENCE.md#relay-readiness-and-device-controls)

All six authenticated relay attempts in the follow-up completed their requested reads. The probe sent 368 wake datagrams in 92 rounds and observed six matching ready replies. It received four close replies and recorded two close timeouts after completed reads. A separate command with a missing reference file stopped in local preflight. The stage log distinguishes requests sent, matching replies, registration, accepted KCP traffic, device-info readiness, complete lists and session closure.

## SD selection and file integrity

| Live evidence | Result | Integrity comparison |
| --- | --- | --- |
| Independent reference JPEG, December 4 | From the complete December 2 day list, the probe selected the reference recording and saved its 640 × 360 JPEG, 13,443 bytes in 12 blocks. | The offer name and size matched the independent card copy. The device MD5, parsed format, dimensions, complete bytes and independent SHA-256 agreed. |
| Generic JPEG selection, December 4 | Explicit UTC bounds covering the full local day returned five entries. The exact start of 06:28:47 UTC (07:28:47 CET) selected one recording. The probe saved its 640 × 360 JPEG, 12,648 bytes in 11 blocks, at the requested destination. | Device MD5 and media checks passed. The card comparison was pending at this checkpoint. The [later comparison](XG23_UBOX_COMPATIBILITY.md#capture-mode-and-photo-acceptance) matched the second JPEG to an independent SD copy by size and SHA-256. |
| Historical reference MP4, XG23-29–30 | Two separate v2 sessions retrieved the same 720,896-byte MP4. | Both matched the device MD5 and the independent card copy's SHA-256. [Interim file evidence](XG23_UBOX_EVIDENCE.md#sd-inventory-event-matching-and-file-integrity) |

The follow-up also rechecked four JPEG transfers from the earlier app capture offline. All matched their native SD entries and reported MD5. The 13,443-byte reference had an independent card comparison.

The follow-up interface accepts a day with an IANA time zone or explicit UTC bounds, with an inclusive start and an exclusive end. It selects a unique native entry by its exact UTC start second and supports JPEG and MP4 at a caller-selected local destination. The probe checks the offer's media identity, size limit and MD5, then checks block offsets and complete coverage and validates the resulting file before publication. An independent reference adds full-byte and SHA-256 comparison. Final publication uses an atomic hard link in the destination directory and requires a new target path.

Live use of the follow-up covered local-day and explicit day-aligned UTC bounds, exact-start selection and JPEG output. At this checkpoint, generic MP4 selection had offline coverage and a historical live transfer baseline.

The subsequent compatibility review verified [one intraday query](XG23_UBOX_COMPATIBILITY.md#intraday-list-and-relay-evidence) against the full day after client filtering. It also verified [generic MP4 selection](XG23_UBOX_COMPATIBILITY.md#generic-mp4-selection-and-sd-copy-comparison) against an independent card copy. The MP4 transfer completed before the close reply timed out. Camera-generated multi-page lists and other filename layouts remain open.

## Event identity, clock and source

The earlier controlled motion at 06:28:47 UTC on December 4 increased the full day list from three to four. The follow-up took a new complete five-entry baseline before a separate passage. Two complete reads then returned the same six unique entries, including one new key at 08:13:42 UTC (09:13:42 CET) within the operator's marked interval. The comparator counted the new key once. It uses UTC start second, duration and both raw entry bytes.

| Independent observation for the later passage | Result |
| --- | --- |
| Native SD list | The new entry had a ten-second duration field and raw entry bytes `4` and `1`, consistent with the earlier reads. Their event type and status meanings remain open. |
| App TF list | The operator saw 09:13 CET at minute precision. App event label, displayed duration and notification delivery remain unrecorded. |
| Local card inventory | The operator found a co-named 10,913-byte JPEG under `snaps` and 983,040-byte MP4 under `video`. Their filenames give a common start of 08:13:42.263 UTC (09:13:42.263 CET) and duration field of ten seconds. At this checkpoint the pair's dimensions and bytes had yet to be checked. The [later MP4 comparison](XG23_UBOX_COMPATIBILITY.md#generic-mp4-selection-and-sd-copy-comparison) verified the clip. The 10,913-byte JPEG is a separate file from the 12,648-byte companion above. |

The tested automatic motion produced a clip with a companion JPEG. The independently verified reference companion is 640 × 360. The app showed SD video enabled and cloud video storage disabled. An automatic still mode remains unverified for this setup. The earlier manual live snapshot is a separate app operation.

The cloud finding comes from the earlier empty cloud lists for the dedicated account with cloud video storage disabled. The follow-up used SD lists for event detection. Cloud event payloads, push and entitlement behavior remain open. [Earlier cloud evidence](XG23_UBOX_EVIDENCE.md#account-cloud-api-and-telemetry)

## Offline verification and provenance

The supplied ZIP's CRC checks and all 16 SHA-256 manifest entries verified. The 21 supplied offline tests were independently rerun in a separate directory with socket operations blocked. They cover complete and partial lists, multiple pages, changed totals, duplicate and ambiguous entries, UTC and daylight-saving boundaries, invalid blocks, checksum failures and interrupted or conflicting destination writes. Two in-process native KCP endpoints tested control acknowledgements. Simulated responses tested close diagnostics and elapsed-gap recording. Live outcomes are from the supplied operator report.

The follow-up extends the independent v2 probe. Its package includes the MIT-licensed codec extract from `mahumadad/ubox-p4p` and KCP from `skywind3000/kcp` 1.7.1 with their notices. The other pinned sources are reference material. The historical comparison with SDK v0.1.16 continues to inform capability mapping. Phase D still requires a decision on rights for the bridge's SDK dependency. [Source provenance](XG23_UBOX_EVIDENCE.md#implementation-provenance-and-project-decision) · [SDK license request](https://github.com/ArtemKiyashko/p4p_camera_sdk/issues/1)

## Project implications

The evidence supports continuing the standalone SD reader for the tested XG-23. The two controlled motion tests support SD event correlation, and the downloads support access to recorded clips and their companion JPEGs. Continuous intake still requires evidence on polling cost, close and reconnect behavior, token renewal, and completeness over the intended range and page sizes.

The later [UBox and Ucon menu checks](XG23_UBOX_COMPATIBILITY.md#ucon-enrollment-and-capture-settings) found no automatic still option on the tested setup. If one becomes available, a controlled motion test can verify the resulting image against the card and associate it with the event. An approved event source and separate service acceptance remain integration criteria. [UBox research plan](../UBOX_RESEARCH.md#xega-xg-23-ubox--standalone-validation) · [Release roadmap](../RELEASE_ROADMAP.md)
