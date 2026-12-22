# Release roadmap

**Status as of 2026-12-22.** This is the decision record for phases A–G. [Production readiness](PRODUCTION_READINESS.md) records the scope and source of verification.

## Baselines and phases

| Phase | Status | Exit criteria |
| --- | --- | --- |
| A · Independent repository audit | Corrections merged and verified offline | Carry the remaining cloud, relay, dependency and SDK checks into phases D and F. Audited SHA `a26bb7f0296b022250a04a2179f9ab6b2fb6ee65`. [Phase A evidence](development/TEST_EVIDENCE.md#phase-a-offline-remediation) |
| B · Documentation consolidation | Completed | Owner approved the documentation changes, the status wording and the historical archive on 2026-11-30. |
| C · Operator documentation | Completed | Local installation, maintenance, recovery and foreground checks passed. On the disposable Debian 13 LXC, User systemd blocked the probe with either maintenance marker and during interrupted maintenance. The probe started again after verified recovery. [Local evidence](development/TEST_EVIDENCE.md#phase-c-operator-verification) · [Target evidence](development/TEST_EVIDENCE.md#debian-lxc-user-systemd) |
| D · SDK and dependencies | [Completed for private DL04 source builds](#private-dl04-source-builds) on 2026-12-18 | Dependencies install separately. Reassess additional targets, prebuilt downloads, bundled dependencies and legacy SDK use before expanding the scope. |
| E · L3 closure | Completed on 2026-12-04 | The owner approved closure with the documented original-download incident and evidence limitations. [Post-minimum evidence](development/TEST_EVIDENCE.md#l3-post-minimum-evidence-2026-12-04) |
| F · S5.6 isolated live candidate | Single-original live check passed on 2026-12-12 | The operator verified one DL04 original in a TLS test inbox and a restart without duplicate submission on candidate `869f3a33fd2f`. [Live evidence](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) |
| G · Release and production decision | Blocked | Resolve release blockers, finish B–F as applicable and obtain explicit owner approval for publication and production activation. |

S1–S5.5 technical acceptance is recorded at `e29b269514fc10cd7880d9269076250daadc5ea4`. PR #1 merged the repository layout to `main` at `31ed3d5ade5e602242b3fb68bc0957934c1b7393`. PR #2 merged the offline-verified Phase A corrections at `c8ac17c374e3f99025fc7742da9851374a01ec8a`. The L3 evidence refers to checkout `163f46ba2e355654a477a62073441dd61bbecb5a`. Candidate validation uses independent state. [Historical acceptance](https://github.com/nocusham/ucon-trailcam-smtp/commit/e29b269514fc10cd7880d9269076250daadc5ea4) · [Layout merge](https://github.com/nocusham/ucon-trailcam-smtp/pull/1) · [Phase A merge](https://github.com/nocusham/ucon-trailcam-smtp/pull/2)

Revierwelt's setup guide specifies `smtp.revierwelt.de` on port 5025. The December 2 standalone test confirmed JPEG import over plain SMTP on that port. The December 12 DL04 live test confirmed delivery of one original through the bridge to the portal on that route. The forum-reported TLS endpoint on port 5465 failed certificate verification before authentication on December 7. [Revierwelt setup guide](https://wiki.revierwelt.de/index.php/knowledge-base/wildkamera-per-e-mail-mit-revierwelt-verbinden/) · [DL04 live evidence](development/TEST_EVIDENCE.md#revierwelt-dl04-live-delivery-2026-12-12) · [Completed issue #30](https://github.com/nocusham/ucon-trailcam-smtp/issues/30) · [Port 5465 diagnostic report](development/REVIERWELT_PORT_5465_TEST_REPORT.md)

Standalone XEGA XG-23 research verified complete SD lists, MP4 and companion-JPEG retrieval, and controlled SD event detection. The December 4 follow-up also verified successful reads at two measured reconnect gaps. Integration into the original-photo workflow remains deferred pending automatic original-still evidence, a supported event source and separate service acceptance. The DEATTI DL04 is the service reference camera, with H4 as its historical label. The optional image footer completed offline verification and synthetic acceptance (visual review, private TLS inbox and Revierwelt port 5025 import) on 2026-12-21. [XG-23 follow-up](development/XG23_UBOX_FOLLOWUP.md) · [Later compatibility checks](development/XG23_UBOX_COMPATIBILITY.md) · [Image footer](IMAGE_FOOTER.md) · [Completed issue #35](https://github.com/nocusham/ucon-trailcam-smtp/issues/35) · [Footer acceptance evidence](development/TEST_EVIDENCE.md#optional-image-footer-acceptance-2026-12-21)

## Open work

| Work | Tracking |
| --- | --- |
| XG-23 and WT08 still capture and event intake | [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32) |
| Revierwelt video-to-JPEG fallback | [#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33) |
| DL04 capture-mode readback | [#34](https://github.com/nocusham/ucon-trailcam-smtp/issues/34) |
| Release and production decision | [#36](https://github.com/nocusham/ucon-trailcam-smtp/issues/36) |
| Separate live acceptance of multiple SMTP routes per camera | [#56](https://github.com/nocusham/ucon-trailcam-smtp/issues/56) |
| Repository restructuring and German/English user documentation | [#58](https://github.com/nocusham/ucon-trailcam-smtp/issues/58) |
| CLI command to list account cameras and UIDs for setup | [#60](https://github.com/nocusham/ucon-trailcam-smtp/issues/60) |

The repository restructuring item ([#58](https://github.com/nocusham/ucon-trailcam-smtp/issues/58)) separates end-user installation and program documentation (in German and English) from English-only development material and moves obsolete files into a dedicated subfolder.

## Phase D implementation decision

On 2026-12-12 the owner chose **option A**, an [internal camera library](INTERNAL_CAMERA_LIBRARY.md) for private DL04 use first. Step 1 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) added the separate [XG-23 suite](development/TEST_EVIDENCE.md#xg-23-offline-suite-2026-12-12). Step 2 introduced the [read-only interface](INTERNAL_CAMERA_LIBRARY.md#read-only-interface) and [tested it offline](development/TEST_EVIDENCE.md#internal-camera-interface-2026-12-12) with two simulated readers.

Step 3 added [Ucon account discovery and UID selection](INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) without the SDK. The step 4 [DL04 field check](development/TEST_EVIDENCE.md#dl04-field-comparison-2026-12-13) verified login, automatic relay selection, two settings reads, local socket release, camera disconnect and reconnect after five minutes.

Step 5 verified a [paired SD-list read](development/TEST_EVIDENCE.md#dl04-paired-sd-inventory-2026-12-13) over a fixed interval. The independent reader and [checkout SDK adapter](development/DL04_SD_INVENTORY.md) agreed on 265 records across three pages with a [deferred total](development/TEST_EVIDENCE.md#dl04-deferred-list-total-2026-12-13). All 256 selected stills matched the private card index. Eight other keys on each side differed. Keep these differences separate from still matching. The former installed SDK route required a total on every populated page. Both 212-byte logout replies matched the route and binding. Relay resource release remains unconfirmed.

Step 6 verified [one PIR original](development/TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) through both readers. Both transfers matched the independent HD card copy byte for byte. The [wide comparison](development/DL04_ORIGINAL.md) also isolated the eight index differences to the status byte. Preserve that byte in comparisons until its meaning is understood. Both local sockets closed. The two 68-byte logout replies leave remote release unconfirmed.

[Step 6.1](INTERNAL_CAMERA_LIBRARY.md#dl04-measurement-plan) adds [automatic private packet capture](development/DL04_MEASUREMENTS.md) to the four live DL04 checkout probes available at that step and aligns timing and host traffic measurements for both readers. In a [recorded pair](development/TEST_EVIDENCE.md#dl04-measurements-and-private-capture-2026-12-14), directory and relay UDP totals matched the capture in both directions. Both readers reproduced the same original. The [offline review](development/DL04_MEASUREMENTS.md#check-repeated-traffic) found substantial repeated KCP traffic even though neither application saw a duplicate file block.

[Step 7](development/DL04_SERIES.md) compared repeatability, latency, retries and host traffic in [four recorded pairs](development/TEST_EVIDENCE.md#recorded-dl04-reader-order-series), two per order. Both readers reproduced the same HD file on every attempt with no duplicate file blocks. The independent reader had more repeated KCP segments and more relay UDP bytes in each pair. Two directory lookups hit timeouts. Results depend on the timing interval and cannot establish a general speed advantage, SIM usage or battery cost. [Offline tests](development/TEST_EVIDENCE.md#dl04-reader-order-and-series-review-2026-12-14) cover both orders and failed captures.

[Step 8](INTERNAL_CAMERA_LIBRARY.md#service-integration) added explicit per-camera selection for automatic and historical downloads. [Verification](development/TEST_EVIDENCE.md#step-8-follow-up-verification) covers automatic and historical reads of two independent PIR originals, reuse of a local receipt and synthetic tests of rollback, delayed identity conflicts and delivery failures. [KCP feedback analysis](development/TEST_EVIDENCE.md#kcp-sender-clocks-and-file-positions) and the [same-image phone comparison](development/TEST_EVIDENCE.md#same-image-app-comparison) distinguish unsuccessful app connections from repeated data in successful transfers. Transport behavior remains unchanged. The [recorded worker trial](development/TEST_EVIDENCE.md#recorded-cloud-only-worker-trial) covered idle polling. The owner [accepted step 9](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#step-9-acceptance) for single-image delivery and restart with the native reader and the SDK installed.

[Step 10](development/TEST_EVIDENCE.md#sdk-removal) completed [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) in [#54](https://github.com/nocusham/ucon-trailcam-smtp/pull/54). It removed the camera SDK from the runtime, diagnostics, build inputs and tests. The [migration](../deploy/README.md#dl04-migration) requires an explicit native profile and the camera clock zone. KCP 0.1.6 and the notices in the internal codec remain. Offline verification covers clean installs and program rollback with current delivery state. The [SDK-free follow-up](development/TEST_EVIDENCE.md#sdk-free-dl04-live-check) verified one DL04 original in a TLS test inbox. An idle restart on the same queue preserved the receipt and generated no further delivery.

### Private DL04 source builds

On 2026-12-18 the owner selected **option 1** for [#31](https://github.com/nocusham/ucon-trailcam-smtp/issues/31). Phase D is complete for private DL04 use on Linux x86-64. The operator [builds a local ZIP from trusted source](../deploy/README.md#private-source-installation) and installs it using the matching checkout. The installer fetches the pinned Python dependencies separately. The source repository remains public.

The [dependency review](development/DEPENDENCY_REVIEW.md) covers Debian 13 x86-64 on CPython 3.12.16, 3.13.5 and 3.14.4. The project wheel retains the codec notice. The ZIP contains no third-party wheels. Rebuilding an older program that needs the SDK falls outside this decision.

A public release ZIP, bundled dependencies, preinstalled images and other targets need a separate review. Publication and production activation still require explicit decisions under [#36](https://github.com/nocusham/ucon-trailcam-smtp/issues/36).

## Phase A findings

Phase A recommended **GO for offline work** and **NO-GO for S5.6 on the audited SHA**. The corrected source was verified offline on Debian 13 x86-64 with 516 passing tests on each target interpreter.

| Finding | Current disposition |
| --- | --- |
| A-001 · Pillow | Pins use Pillow 13.0.0. Original-photo paths allow JPEG and diagnostics retain their supported formats. |
| A-002 · Automatic SMTP uncertainty | The offline resolver handles complete automatic and historical Message-ID groups. |
| A-003 · Image size mismatch | Original JPEGs have a 16 MiB file limit and full SMTP messages have a configurable 10 MiB default. Individual size holds retain their originals and allow later events to progress. [SMTP size policy](#default-smtp-message-size) |
| A-008 · Interrupted maintenance | Controlled interruption and recovery passed on the disposable Debian 13 LXC. Its User systemd manager enforced the interlock. Recovery verified and restored the previous program while preserving the current SQLite and media state. [Target evidence](development/TEST_EVIDENCE.md#debian-lxc-user-systemd) |
| A-009 · SDK terms | The SDK was removed in step 10. Review the terms separately for any legacy bundle or proposed SDK redistribution. |

For historical builds using `p4p-camera-sdk` 0.1.16, the Git tag and PyPI publishing attestations identify commit `327939db193116269fd06c6c86a25ae4affa44ad`. The wheel metadata has no license expression or license classifier. Its `NOTICE` identifies MIT-licensed prior work. The upstream license clarification is open. The [dependency review](development/DEPENDENCY_REVIEW.md#legacy-dependency) excludes the legacy SDK from private source builds. [Source tag](https://github.com/ArtemKiyashko/p4p_camera_sdk/tree/v0.1.16) · [PyPI publishing provenance](https://pypi.org/project/p4p-camera-sdk/#provenance) · [License request](https://github.com/ArtemKiyashko/p4p_camera_sdk/issues/1)

The S5.6 live check covers one DL04 original through the relay (A-011), delivery to a TLS test inbox and restart. Broader UBIA event completeness (A-005) and live grouped delivery remain open. The dependency check records the Debian builds and their artifact inputs. A complete native build lock and tests on additional targets remain open under A-013. Phase B completed the documentation consolidation in A-016. [Service](SERVICE.md) · [Deployment](../deploy/README.md) · [Offline evidence](development/TEST_EVIDENCE.md#phase-a-offline-remediation)

## Default SMTP message size

**Implemented and verified offline.** The project adopted **10 MiB (10,485,760 bytes)** on 2026-12-02 after both tested Revierwelt ports advertised that limit. Automatic and historical camera delivery and the standalone checkout queue sender now share this default for the full serialized message. An explicit `max_message_bytes` in `[[cameras.smtp_routes]]` or `--max-message-bytes` overrides the default. A lower advertised SMTP `SIZE` also applies. [Revierwelt test](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02) · [Configuration](CONFIGURATION.md#camera-smtp) · [Sizing code](../src/ucon_trailcam_smtp/smtp_size.py)

Synthetic fixtures verified that messages of 10,485,759 and 10,485,760 bytes fit the default and that a 10,485,761-byte message is held. SMTP stubs verified regrouping at a smaller server limit, continued delivery of eligible images after a size hold, and historical checks that retain skipped originals. [Queue sender tests](../tests/test_queue_smtp.py) · [Camera route tests](../tests/test_camera_smtp.py) · [Historical sender tests](../tests/test_history_send.py)

## Revierwelt video-to-JPEG fallback

- [ ] **Implement the video-to-JPEG fallback for cameras limited to video capture.** If the XEGA XG-23 or WOLFANG WT08 cannot be switched to automatic still capture, convert each clip from that camera to one JPEG with motion-selected frames and send it in one message to its Revierwelt address. The work includes a single-frame fallback, size and retry handling, and separate Revierwelt acceptance. [Implementation brief](REVIERWELT_VIDEO_TO_JPEG.md)

## L3 and S5.6 evidence

L3's minimum observation period elapsed on **2026-12-04 at 16:11:34 UTC (17:11:34 CET)**. The post-minimum capture at 17:41:22 UTC (18:41:22 CET) shows 10,158 complete cycles and reconciled SMTP and queue counters. The owner approved Phase E closure on December 4 with the limitations recorded in that evidence. For any repeat of S5.6, use independent state and a single live worker per stream. Before starting, confirm the authorized camera, account, SMTP recipient and test scope. Define when to stop and how to recover. [Post-minimum evidence and closure decision](development/TEST_EVIDENCE.md#l3-post-minimum-evidence-2026-12-04)

On December 12, the operator matched the test inbox JPEG to the DL04 download receipt by SHA-256. A restart on the same queue left the delivery receipt and last SMTP attempt unchanged. The inbox contained one message for the photo. The later [photo email changes](development/TEST_EVIDENCE.md#photo-email-regression-2026-12-12) were verified offline. [S5.6 live evidence](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) · [DL04 short test](development/S56_DL04_UBIA.md)

Separate post-L3 tests verified the DL04 photo/video changes through Ucon and authenticated SDK writes, with motion recordings in both modes. Standalone SDK mode readback and XG-23 compatibility remain open in the UBox research track. [DL04 evidence](development/TEST_EVIDENCE.md#deatti-dl04-recording-mode-and-preview-2026-12-05) · [Post-L3 capture mode comparison](UBOX_RESEARCH.md#post-l3-capture-mode-comparison)
