# Release roadmap

**Status as of 2026-11-30.** This is the decision record for phases A–G. [Production readiness](PRODUCTION_READINESS.md) records the scope and source of verification.

## Baselines and phases

| Phase | Status | Exit criteria |
| --- | --- | --- |
| A · Independent repository audit | Report delivered, dispositions open | Review the independent report, record dispositions and verify remediation on the candidate. Audited SHA `a26bb7f0296b022250a04a2179f9ab6b2fb6ee65`. |
| B · Documentation consolidation | Completed | Owner approved the documentation changes, the status wording and the historical archive on 2026-11-30. |
| C · Operator documentation | Open | Verify start-to-finish instructions on a disposable installation after B review and applicable fixes. |
| D · SDK and dependencies | Open | Confirm SDK provenance and rights, dependency security status and distribution scope. |
| E · L3 closure | In progress in the latest recorded evidence | Review continuity, counters, retries, telemetry, inbox delivery and missing originals. Confirm closure after the documented minimum and an owner decision. |
| F · S5.6 isolated live candidate | Blocked | Close E, address relevant A findings, freeze the candidate SHA and trusted artifact digest, then validate actual originals, SMTP acceptance, inbox and recovery. |
| G · Release and production decision | Blocked | Resolve release blockers, finish B–F as applicable and obtain explicit owner approval for publication and production activation. |

S1–S5.5 technical acceptance is recorded at [e29b269514fc10cd7880d9269076250daadc5ea4](https://github.com/nocusham/ucon-trailcam-smtp/commit/e29b269514fc10cd7880d9269076250daadc5ea4). The audited follow-up contains documentation only. The [Draft PR #1](https://github.com/nocusham/ucon-trailcam-smtp/pull/1) tracks `refactor/repository-layout`. The active L3 reference uses `main` at `163f46ba2e355654a477a62073441dd61bbecb5a`. Keep its checkout, services, account session and working data out of candidate validation.

Deferred items include Revierwelt live delivery, other camera models and the [optional image footer](IMAGE_FOOTER.md). The DEATTI DL04 is the reference camera, with H4 as its historical label.

## Phase A findings

Phase A recommended **GO for offline work** and **NO-GO for S5.6 on the audited SHA**. These findings remain open pending a reviewed candidate.

| Finding | Decision needed |
| --- | --- |
| A-001 · Pillow 12.3.0 | The pinned decoder version is covered by published advisories in the audited source. Select and verify an updated pin before processing live inputs. Advisory applicability varies by format and runtime path. |
| A-002 · Automatic SMTP uncertainty | Implement and verify a supported way to resolve whole-message automatic reservations before live sending. Affected cameras can stay blocked. The existing resolver covers historical messages. |
| A-003 · Image size mismatch | Reconcile the 16 MiB transfer and 8 MiB SMTP read limits and verify that a large event cannot indefinitely hold up its camera's later mail. |
| A-008 · Interrupted maintenance | Define and verify a startup guard and recovery procedure for interrupted program replacement. Controlled rollback and process-abort recovery have different evidence. |
| A-009 · SDK terms | Phase D still requires a license decision for the entire SDK before public release or SDK redistribution. |

For `p4p-camera-sdk` 0.1.16, the Git tag and PyPI publishing attestations identify commit `327939db193116269fd06c6c86a25ae4affa44ad`. The wheel metadata has no license expression or license classifier. Its `NOTICE` identifies MIT-licensed prior work. The upstream license clarification is open. Phase D needs terms for dependency use, applicable notices and any planned redistribution. [Source tag](https://github.com/ArtemKiyashko/p4p_camera_sdk/tree/v0.1.16) · [PyPI publishing provenance](https://pypi.org/project/p4p-camera-sdk/#provenance) · [License request](https://github.com/ArtemKiyashko/p4p_camera_sdk/issues/1)

P1 work covers multi-camera partial failure, cloud completeness, alert reattempts, file/receipt durability and relay trust boundaries. Prepare the relevant offline checks and live acceptance criteria before S5.6. P2 work covers transport and filesystem boundaries, build verification, diagnostic queue isolation, fresh-install updates and documentation. Phase B addressed the documentation portion of A-016 with the approved consolidation. A-017 remains a backlog/performance check. [Service limits](SERVICE.md) · [Deployment limits](../deploy/README.md#interrupted-maintenance-and-recovery)

## L3 and S5.6 evidence

L3's minimum observation period ends **2026-12-04 17:11:34 CET (16:11:34 UTC)**. The latest recorded checkpoint is interim. Verify actual inbox receipts and queue consistency before treating L3 as closed. Use independent state and avoid a second live worker on the same stream for S5.6. Establish the authorized camera, account, SMTP recipient, test scope and stop/recovery criteria before starting. [L3 checkpoints](development/TEST_EVIDENCE.md#reference-runs-l1-l3)
