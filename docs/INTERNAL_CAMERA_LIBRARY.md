# Internal camera library

**Decision · 2026-12-12**

The owner selected option A. Keep the camera library in this repository under the planned package `src/ucon_trailcam_smtp/camera/`. The first goal is reliable private use with the DEATTI DL04. A public release can follow the dependency and release reviews. Consider a prebuilt installation only after stable operation.

[Track the ten steps in #41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41) · [Release decisions](RELEASE_ROADMAP.md) · [XG-23 offline tests](../research/xg23/README.md)

## Scope and fallback

The current service still requires `p4p-camera-sdk==0.1.16`. Keep that path available as the reference until the new path passes acceptance. The independent camera library will still rely on Ucon/UBIA for account access, event discovery and relay connectivity. Keep account handling separate from model-specific camera behavior. The queue, retries, media retention, mail routing and delivery receipts stay in the application.

The [XG-23 follow-up](development/XG23_UBOX_FOLLOWUP.md) supplies a starting point for transport and SD reads. Its device checks expect XEGA responses and its JPEGs accompany videos. The DL04 path must verify its own device response, SD event semantics, original media type and native filename. Keep the [existing matching rules](../src/ucon_trailcam_smtp/event_match.py) for DL04. A missing or ambiguous match must never send a preview.

## Development and acceptance

| Step | Work | Evidence to advance |
| --- | --- | --- |
| 1 | Import the XG-23 offline tests. | **Complete.** [25 synthetic tests](development/TEST_EVIDENCE.md#xg-23-offline-suite-2026-12-12) passed on Python 3.12.16 and 3.13.5 without network access or the SDK. The [import record](../research/xg23/README.md#provenance-and-privacy) covers source verification, notices and excluded private artifacts. |
| 2 | Define the internal camera interface. | The same tests exercise session open/close, complete SD listings, original retrieval and failure reporting using simulated providers. Keep research modules outside the wheel. |
| 3 | Add SDK-independent Ucon account access. | Test login, device selection by stable ID, expiry, backoff and missing or ambiguous devices. Keep Ucon and UBox credentials separate. Verify that errors and logs omit secrets. |
| 4 | Open a read-only DL04 session. | On an authorized test camera, record readiness, timeouts, closure and reconnect after idle. Distinguish successful reads from a confirmed close. |
| 5 | Compare SD inventories. | Use the same fixed window in separate sessions. Reconcile counts, timestamps, types, durations and flags. Test pagination, boundary events and incomplete or changing lists. |
| 6 | Compare the same motion-triggered original. | Match the event and camera filename. Verify complete bytes, size, JPEG dimensions, camera MD5 and SHA-256 across both paths. Retain an independent card copy for comparison where available. |
| 7 | Measure reliability and cost. | Compare repeated reads under similar conditions. Record successes, errors, retries, latency and host traffic. Report SIM usage and battery readings separately when measured. |
| 8 | Integrate the library into the service. | Choose one backend explicitly for automatic and historical downloads. Test rollback, grouped and single messages, restarts, retries and uncertain SMTP outcomes without duplicate submissions. |
| 9 | Run a bounded endurance test. | Agree on the window and stop conditions before starting. Reconcile cloud events, verified originals, delivery receipts, inbox messages and alarms. Investigate gaps and record owner acceptance. |
| 10 | Retire the SDK after acceptance. | Remove imports, runtime version checks, pins and SDK-only diagnostics or adapt them. Verify clean installation, upgrades, rollback and the full suite without the SDK. Update notices, build inputs and the roadmap. |

## Test discipline and release decisions

Use isolated queues and media paths. Run the two implementations sequentially on the same camera. Keep one active worker per stream. Stop on disputed identity, incomplete data or a checksum mismatch. Preserve receipts before returning to the previous backend. An uncertain SMTP submission needs reconciliation before any resend.

Record the commit, platform, camera model, firmware, test scope and aggregate results. Keep credentials, identifiers, private paths, precise activity logs and real media private. The [historical DL04 result](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) is the baseline for the existing backend. Repeat acceptance for the replacement.

The [Phase D review](https://github.com/nocusham/ucon-trailcam-smtp/issues/31) remains open for dependency terms, notices, target artifacts, native build inputs and advisories. Reassess the actual dependency set after removal. [Additional camera support](https://github.com/nocusham/ucon-trailcam-smtp/issues/32), [video-derived images](https://github.com/nocusham/ucon-trailcam-smtp/issues/33) and [mode readback](https://github.com/nocusham/ucon-trailcam-smtp/issues/34) have separate acceptance criteria. Publication and production activation require the owner's [Phase G decision](https://github.com/nocusham/ucon-trailcam-smtp/issues/36).
