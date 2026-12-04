# Release roadmap

**Status as of 2026-12-04.** This is the decision record for phases A–G. [Production readiness](PRODUCTION_READINESS.md) records the scope and source of verification.

## Baselines and phases

| Phase | Status | Exit criteria |
| --- | --- | --- |
| A · Independent repository audit | Corrections merged and verified offline | Carry the remaining cloud, relay, dependency and SDK checks into phases D and F. Audited SHA `a26bb7f0296b022250a04a2179f9ab6b2fb6ee65`. [Phase A evidence](development/TEST_EVIDENCE.md#phase-a-offline-remediation) |
| B · Documentation consolidation | Completed | Owner approved the documentation changes, the status wording and the historical archive on 2026-11-30. |
| C · Operator documentation | Completed | Local installation, maintenance, recovery and foreground checks passed. On the disposable Debian 13 LXC, User systemd blocked the probe with either maintenance marker and during interrupted maintenance. The probe started again after verified recovery. [Local evidence](development/TEST_EVIDENCE.md#phase-c-operator-verification) · [Target evidence](development/TEST_EVIDENCE.md#debian-lxc-user-systemd) |
| D · SDK and dependencies | Open | Confirm SDK provenance and rights, dependency security status and distribution scope. |
| E · L3 closure | In progress in the latest recorded evidence | Review continuity, counters, retries, telemetry, inbox delivery and missing originals. Confirm closure after the documented minimum and an owner decision. |
| F · S5.6 isolated live candidate | Blocked | Close E, address relevant A findings, freeze the candidate SHA and trusted artifact digest, then validate actual originals, SMTP acceptance, inbox and recovery. |
| G · Release and production decision | Blocked | Resolve release blockers, finish B–F as applicable and obtain explicit owner approval for publication and production activation. |

S1–S5.5 technical acceptance is recorded at `e29b269514fc10cd7880d9269076250daadc5ea4`. PR #1 merged the repository layout to `main` at `31ed3d5ade5e602242b3fb68bc0957934c1b7393`. PR #2 merged the offline-verified Phase A corrections at `c8ac17c374e3f99025fc7742da9851374a01ec8a`. The active L3 reference still uses `163f46ba2e355654a477a62073441dd61bbecb5a`. Candidate validation uses independent state. [Historical acceptance](https://github.com/nocusham/ucon-trailcam-smtp/commit/e29b269514fc10cd7880d9269076250daadc5ea4) · [Layout merge](https://github.com/nocusham/ucon-trailcam-smtp/pull/1) · [Phase A merge](https://github.com/nocusham/ucon-trailcam-smtp/pull/2)

Standalone Revierwelt JPEG import was confirmed on December 2. Certificate-verified TLS on port 5465 and camera-to-Revierwelt acceptance remain open. [SMTP import evidence](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02)

Standalone XEGA XG-23 research verified complete SD lists, MP4 and companion-JPEG retrieval, and controlled SD event detection. The December 4 follow-up also verified successful reads at two measured reconnect gaps. Integration remains deferred pending automatic original-still evidence, a supported event source and separate service acceptance. The DEATTI DL04 is the service reference camera, with H4 as its historical label. The optional image footer remains planned. [XG-23 follow-up](development/XG23_UBOX_FOLLOWUP.md) · [Image footer](IMAGE_FOOTER.md)

## Phase A findings

Phase A recommended **GO for offline work** and **NO-GO for S5.6 on the audited SHA**. The corrected source was verified offline on Debian 13 x86-64 with 516 passing tests on each target interpreter.

| Finding | Current disposition |
| --- | --- |
| A-001 · Pillow | Pins use Pillow 13.0.0. Original-photo paths allow JPEG and diagnostics retain their supported formats. |
| A-002 · Automatic SMTP uncertainty | The offline resolver handles complete automatic and historical Message-ID groups. |
| A-003 · Image size mismatch | Original JPEGs have a 16 MiB file limit and full SMTP messages have a configurable route limit. Individual size holds retain their originals and allow later events to progress. The adopted 10 MiB default is tracked below. [Default change task](#default-smtp-message-size) |
| A-008 · Interrupted maintenance | Controlled interruption and recovery passed on the disposable Debian 13 LXC. Its User systemd manager enforced the interlock. Recovery verified and restored the previous program while preserving the current SQLite and media state. [Target evidence](development/TEST_EVIDENCE.md#debian-lxc-user-systemd) |
| A-009 · SDK terms | Phase D still requires a license decision for the entire SDK before public release or SDK redistribution. |

For `p4p-camera-sdk` 0.1.16, the Git tag and PyPI publishing attestations identify commit `327939db193116269fd06c6c86a25ae4affa44ad`. The wheel metadata has no license expression or license classifier. Its `NOTICE` identifies MIT-licensed prior work. The upstream license clarification is open. Phase D needs terms for dependency use, applicable notices and any planned redistribution. [Source tag](https://github.com/ArtemKiyashko/p4p_camera_sdk/tree/v0.1.16) · [PyPI publishing provenance](https://pypi.org/project/p4p-camera-sdk/#provenance) · [License request](https://github.com/ArtemKiyashko/p4p_camera_sdk/issues/1)

UBIA event completeness (A-005), live relay behavior (A-011) and live mail delivery remain open for S5.6. The dependency check records the Debian builds and their artifact inputs. A complete native build lock and tests on additional targets remain open under A-013. Phase B completed the documentation consolidation in A-016. [Service](SERVICE.md) · [Deployment](../deploy/README.md) · [Offline evidence](development/TEST_EVIDENCE.md#phase-a-offline-remediation)

## Default SMTP message size

**Open implementation task.** On 2026-12-02 the project adopted **10 MiB (10,485,760 bytes)** as the configurable default for complete serialized SMTP image messages. Both tested Revierwelt ports advertised that limit. The current runtime default is 23 MiB. Apply 10 MiB today with an explicit value on the camera route. [Revierwelt test](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02) · [Configuration](CONFIGURATION.md#camera-smtp)

- Change the shared `DEFAULT_MAX_MESSAGE_BYTES` to `10 * 1024 * 1024`. Verify the default in automatic and historical camera delivery and the standalone checkout queue sender. Use explicit `[cameras.smtp].max_message_bytes` or `--max-message-bytes` when supplied. Apply a smaller server `SIZE` when advertised. [Current sizing code](../src/ucon_trailcam_smtp/smtp_size.py)
- Verify messages at the effective size boundary, oversized single images and groups that span more than one message. Check the serialized headers, body and encoded attachments. An automatic size hold preserves the original and keeps later eligible images available for sending. Historical sends apply the same route limit to the export.
- Update the documented runtime default and the example comment when the shared code default changes.

## L3 and S5.6 evidence

L3's minimum observation period ends **2026-12-04 17:11:34 CET (16:11:34 UTC)**. The December 2 checkpoint is interim. Verify actual inbox receipts and queue consistency before treating L3 as closed. Use independent state and avoid a second live worker on the same stream for S5.6. Establish the authorized camera, account, SMTP recipient, test scope and stop/recovery criteria before starting. [December 2 checkpoint](development/TEST_EVIDENCE.md#l3-interim-checkpoint-2026-12-02)

After Phase E closure, document the DL04's persistent photo/video setting request and verify its effect on SD recordings. Use separate XG-23 evidence to decide whether its firmware supports the same control. This comparison is part of the UBox research track. [Post-L3 capture mode comparison](UBOX_RESEARCH.md#post-l3-capture-mode-comparison)
