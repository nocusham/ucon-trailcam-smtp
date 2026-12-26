# Runtime architecture

Start with the [service guide](SERVICE.md) for entry points and the [configuration reference](CONFIGURATION.md) for defaults. The [repository layout](REPOSITORY_LAYOUT.md) maps application modules to the checkout and installed wheel.

## From event to delivery receipt

1. `service_cycle.run_provider_cycle` polls enabled providers independently. Each `ProviderSession` pins the validated origin for device-list requests. Ucon polls bounded cloud event windows and refreshes devices every 900 seconds. UBox polls devices every eligible cycle without querying Ucon events. Both providers check SQLite before adding a history sample, keeping samples at least 900 seconds apart per camera across restarts.
2. `event_queue` inserts photo events by canonical `(camera_uid, itemid)`, where `camera_uid` is `{provider}:{raw_uid}` (built and validated by `cloud_providers.camera_key` / `split_camera_key`), keeping identical raw UIDs across `ucon` and `ubox` isolated. A replay preserves existing state. An existing ID with a different capture timestamp aborts the item batch. The program advances the cursor after the event transaction succeeds. Ordinary poll windows recheck the preceding 15 minutes within the current intake horizon and advance the cursor by at most one hour at a time. A newly initialized cursor starts at current time, subject to the automatic age limit.
3. `service_download` and `download_retry` select due originals for `ucon` cameras after the camera cursor has passed the four-second margin for competing identities. The [native DL04 route](INTERNAL_CAMERA_LIBRARY.md#service-integration) uses `native_download` and `camera.ReadSession`. It requires complete lists and an exclusive match within two seconds. `queue_download` registers the private attempt, synchronizes the file and directories, then commits the receipt and state change together.
4. `ubox_download` records a baseline and pending activity in `ubox_intake`. The [UBox reader](../src/ucon_trailcam_smtp/camera/ubox_relay.py) uses the pinned directory quorum and per-slot endpoints. It wakes for up to 30 half-second rounds and locks the socket only on a positive status-2 reply. A status-3 reply from one candidate leaves the others eligible. Binding requires a matching conversation within 16 seconds. One settings read, a complete inventory and at most one video transfer precede logout.
5. The reader validates the 32 MiB limit, file identity, 1,200-byte block coverage, duplicates, MD5 and MP4 header. It closes the socket before FFmpeg runs. The worker chooses the longest valid video at each SD second, skips known receipts and events, and commits the JPEG receipt, event and route plan together. Automatic `ubox-sd-<second>` identities check the exact SD second, allowing adjacent recordings without relaxing DL04 matching.
6. `camera_smtp` selects eligible routes on each camera using `queue_key`. For managed Ucon downloads with an attempt timestamp, the cloud cursor must advance beyond that timestamp. Video-derived JPEGs do not depend on a Ucon cursor. Selection skips held originals before applying the limit. The reservation transaction checks the original's SD second against known cloud identities again. `queue_smtp` rechecks the original against its receipt and verifies the MIME attachment bytes. `smtp_transport` handles SMTP and certificate-verified TLS/STARTTLS. SMTP submission is preceded by a durable uncertain state and Message-ID.
7. `media_retention` prunes eligible JPEGs and metadata across both providers. It journals a verified deletion intent before unlink and can reconcile a missing file after an interrupted unlink. `download_attempts` handles registered abandoned attempts. Delivery receipts, event metadata, images and telemetry have separate age rules.

The worker uses UTC epoch seconds for persistent event and retry timestamps. `smtp_pacing` stores the most recent attempt in epoch nanoseconds. The loop and relay timing use monotonic deadlines for work in progress. Historical date ranges use local calendar dates in `--tz`, then the application internally uses a half-open UTC interval. Photo emails from configured cameras format timestamps using the configured time zone. Clock regressions can defer persisted work and an intake cursor refuses to move backwards. [Photo email time zone](CONFIGURATION.md#photo-email-time-zone)

The [internal camera interface](INTERNAL_CAMERA_LIBRARY.md#read-only-interface) includes an [SDK-independent Ucon account provider](INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) and a [read-only DL04 reader](INTERNAL_CAMERA_LIBRARY.md#dl04-read-only-session). The [checkout probe](development/DL04_READ_SESSION.md) uses the independent account provider. The service keeps `cloud_api` for authorized intake across explicit provider specifications in `cloud_providers.py` (`ucon` and `ubox`, no cross-portal fallback). Both readers reuse their provider's validated device list without a second login or runtime imports from checkout probes. [Automatic UBox clips](SERVICE.md#automatic-ubox-clips)

### Optional delivery copies

After receipt verification, automatic and historical senders share the same preparation path in `queue_smtp`. When the [image footer](IMAGE_FOOTER.md) is enabled, `image_footer` constructs and validates a separate expanded JPEG in memory for each requesting destination. The mail body, attachment check and MIME size calculation use this copy. The final message grouping determines which footer records are written to the private `route_json` snapshot. For DL04 photos, an archive route can attach the original bytes while another route receives the labelled copy. UBox routes receive JPEGs derived from the video.

## Queue state and tables

SQLite schema 4 (`user_version = 4`) creates all 24 tables and their indexes together. `queue_schema.py` and `deploy/schema_compatibility.py` use identical literal DDL. Runtime and maintenance reject existing schema 1, 2 and 3 queues (versions 0, 2 and 3) before mutation or activation. There is no migration tool. The 20 camera-scoped tables use canonical `{provider}:{uid}` keys. Only `ubox:` keys are valid in `ubox_intake`. `cloud_runtime` keeps separate rows for Ucon and UBox.

Intake saves a nonempty `events.plan_json` and one `event_routes` row per enabled destination in the same transaction. The plan maps the saved name to the lowercase mailbox. Its keys must exactly match the rows and permanent `smtp_route_bindings`. Replays keep the plan. Profile-free diagnostics use `diagnostic_events` in a separate queue. They cannot create download or SMTP work.

`events.state` is a projection. The first matching row below wins. A broken plan or contradictory evidence blocks processing. The presence of a download refers to the receipt, even between file cleanup and receipt retirement.

| Priority | Saved route evidence | Event state |
| --- | --- | --- |
| 1 | Any `uncertain` route or unresolved historical attempt | `uncertain` |
| 2 | Any `smtp_oversize` route | `smtp_oversize` |
| 3 | Any `open` route, no download | `pending` |
| 4 | Any `open` route with a download | `downloaded` |
| 5 | Both `accepted` and `expired` | `partial` |
| 6 | All expired | `expired` |
| 7 | All accepted, no download | `sent_history` |
| 8 | All accepted with a download and an automatic acceptance | `sent` |
| 9 | All accepted with a download and historical successes only | `sent_manual` |

An unresolved historical send on A can coexist with an open route B that still needs a download. Selection, retries and camera incidents use the same test for an outstanding original on an eligible route. Delivery checks all nearby camera identities and rechecks the saved original at reservation. Before SMTP, one transaction stores the shared attempt clock, the last image destination, the Message-ID, the complete group and its private snapshot. The reservation protects the whole group through a crash. Each acceptance updates its receipt, mailbox mark, any matching plan entry and the projection atomically.

| Scope | Tables and keys |
| --- | --- |
| Camera and item | `events`, `downloads`, `download_retries`, `media_cleanup` and detached `diagnostic_events` use `(camera_uid, itemid)` with canonical `{provider}:{uid}` keys. `downloads` also enforces a unique SD second per canonical key. `download_attempts` and `original_repairs` retain path evidence. |
| Camera, item and named route | `event_routes`, `deliveries` and `delivery_routes`. `historical_deliveries` additionally keys by Message-ID and can exist outside automatic intake. |
| Mailbox evidence | `delivery_marks` stores capture and latest acceptance per canonical key, item and recipient key. `unknown_history` means no known evidence for the selected mailbox. An explicit historical acceptance also credits an old name for the same mailbox. |
| Camera and named route | `smtp_route_bindings`, `smtp_retries` and `smtp_size_limits`. A new measurement replaces the previous row. The cached limit applies only to a matching host, port, security mode, sender and recipient for up to 24 hours. |
| Message and queue | `delivery_resolutions` identifies sender kind, camera, route and Message-ID. `smtp_pacing` has one row shared by images and alarms (nullable canonical `camera_uid`). |
| Intake and health | `cloud_runtime` (per provider `'ucon'` / `'ubox'`), `cloud_cursors` (Ucon), `ubox_intake` (baseline, pending activity, scan progress, burst and retry state), `camera_telemetry`, `camera_telemetry_history`, `health_incidents` (provider scope for `login`/`api`, canonical key for `camera`/`inactivity`) and `alert_deliveries`. |

Cleanup expires only open, definitely unsent assignments beyond the capture window. It waits for every assignment to be accepted or expired, all historical outcomes to be clear and the interval since the last acceptance to pass. Without any success, full expiry is enough. An unresolved attempt or size hold keeps the original. Manual original repair requires open demand and no submission, acceptance, hold or cleanup evidence.

Detailed receipts retire by complete message after their interval and verified cleanup of any managed originals. Minimal marks, plans and expired assignments survive through both the automatic and metadata windows. `partial` and `expired` remain valid without downloads. Final pruning removes route children before their parent event. Bindings survive even when no events remain. Manual exports are outside managed storage. See [retention settings](CONFIGURATION.md#retention) and [resolution](SERVICE.md#historical-delivery-and-resolution).

## Failures and review limits

- Cloud and SMTP setup retry scheduling are persisted per provider and per camera route respectively. A provider-wide cloud failure (including `20005` login block, backoff, HTTP 401 or disallowed host) skips relay work only for that provider and does not block the other provider's polling, telemetry, alerts, camera downloads (Ucon), Ucon `history` or SMTP. A camera-specific cloud failure defers that camera's relay until a successful check. Already verified local originals and `video_derived` JPEGs can still be considered for SMTP.
- The intake overlap recovers a stubbed seven-minute visibility delay. The provider's pagination, truncation and late-visibility contract remain open. The cursor records successful polling progress. Completeness requires separate provider evidence.
- A lost SMTP acknowledgment or a process/receipt failure can leave an attempt uncertain. Resolve the whole Message-ID against available evidence before retrying. SMTP acceptance remains external to SQLite.
- Original JPEG transfer, verification and attachment accept up to 16 MiB. The route and server limits apply to the full serialized MIME message. Grouping splits messages at the effective limit. Individual size holds are excluded from automatic sending and age-based deletion of unsent originals. [SMTP defaults and overrides](CONFIGURATION.md#camera-smtp)
- The original file and its directory entries are synchronized before the SQLite receipt commits. A file or storage fault can still leave an inconsistent original. The offline reconciliation command preserves the receipt history and any remaining bytes.
- Both native paths wake candidate relays on one socket and connect it to the selected sender before transmitting access credentials. The [S5.6 live check](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) verified retrieval of one DL04 original through the SDK relay on candidate `869f3a33fd2f`. Changes of peer within a session and interoperability across models remain unverified.
- [Credential loading](CREDENTIALS.md), [alerting](ALERTS.md) and [local logging](SERVICE.md#logs-and-local-state) document current privacy and monitoring boundaries. The [internal camera library plan](INTERNAL_CAMERA_LIBRARY.md) keeps the XG-23 research code outside the runtime.
