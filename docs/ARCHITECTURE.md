# Runtime architecture

Start with the [service guide](SERVICE.md) for entry points and the [configuration reference](CONFIGURATION.md) for defaults. The [repository layout](REPOSITORY_LAYOUT.md) maps application modules to the checkout and installed wheel.

## From event to delivery receipt

1. `trailcam_service` runs a sequential cycle. `cloud_api` and `cloud_intake` authenticate to UBIA, resolve configured camera UIDs, poll bounded event windows and persist cursors and backoff.
2. `event_queue` inserts photo events by `(camera_uid, itemid)`. A replay preserves existing state. An existing ID with a different capture timestamp aborts the item batch. The program advances the cursor after the event transaction succeeds. Ordinary poll windows recheck the preceding 15 minutes within the current intake horizon and advance the cursor by at most one hour at a time. A newly initialized cursor starts at current time, subject to the automatic age limit.
3. `service_download` and `download_retry` select due originals after the camera cursor has passed the four-second margin for competing identities. The [native DL04 route](INTERNAL_CAMERA_LIBRARY.md#service-integration) uses `native_download` and `camera.ReadSession`. It requires complete lists and an exclusive match within two seconds. `queue_download` registers the private attempt, synchronizes the file and directories, then commits the receipt and state change together.
4. `camera_smtp` selects eligible routes on each camera. For managed downloads with an attempt timestamp, the cloud cursor must advance beyond that timestamp. Selection skips held originals before applying the limit. The reservation transaction checks the original's SD second against known cloud identities again. `queue_smtp` rechecks the original against its receipt and verifies the MIME attachment bytes. `smtp_transport` handles SMTP and certificate-verified TLS/STARTTLS. SMTP submission is preceded by a durable uncertain state and Message-ID.
5. `media_retention` prunes eligible originals and metadata. It journals a verified deletion intent before unlink and can reconcile a missing file after an interrupted unlink. `download_attempts` handles registered abandoned attempts. Delivery receipts, event metadata, images and telemetry have separate age rules.

The worker uses UTC epoch seconds for persistent event and retry timestamps. `smtp_pacing` stores the most recent attempt in epoch nanoseconds. The loop and relay timing use monotonic deadlines for work in progress. Historical date ranges use local calendar dates in `--tz`, then the application internally uses a half-open UTC interval. Photo emails from configured cameras format timestamps using the configured time zone. Clock regressions can defer persisted work and an intake cursor refuses to move backwards. [Photo email time zone](CONFIGURATION.md#photo-email-time-zone)

The [internal camera interface](INTERNAL_CAMERA_LIBRARY.md#read-only-interface) includes an [SDK-independent Ucon account provider](INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) and a [read-only DL04 reader](INTERNAL_CAMERA_LIBRARY.md#dl04-read-only-session). The [checkout probe](development/DL04_READ_SESSION.md) uses the independent account provider. The service keeps `cloud_api` for authorized intake. Both account paths currently share [Ucon request construction](../src/ucon_trailcam_smtp/camera/ucon_protocol.py); extending the SDK-free architecture to support both Ucon and UBox accounts with per-account isolation is tracked in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65). The native reader reuses the authorized UID and relay credentials without a second login or a dependency on checkout tools. The application retains cloud event intake, queue state, retries, media storage, retention, SMTP and delivery receipts.

### Optional delivery copies

After receipt verification, automatic and historical senders share the same preparation path in `queue_smtp`. When the [image footer](IMAGE_FOOTER.md) is enabled, `image_footer` constructs and validates a separate expanded JPEG in memory for each requesting destination. The mail body, attachment check and MIME size calculation use this copy. The final message grouping determines which footer records are written to the private `route_json` snapshot. The archive can attach the original bytes while another destination receives the labelled copy.

## Queue state and tables

New queues use SQLite `user_version = 2`. All tables and indexes are created together. The runtime and maintenance tools reject any other version or catalog before writing. There is no conversion path for development queues.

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
| Camera and item | `events`, `downloads`, `download_retries`, `media_cleanup` and detached `diagnostic_events` use `(camera_uid, itemid)`. `downloads` also enforces a unique SD second per camera. `download_attempts` and `original_repairs` retain path evidence. |
| Camera, item and named route | `event_routes`, `deliveries` and `delivery_routes`. `historical_deliveries` additionally keys by Message-ID and can exist outside automatic intake. |
| Mailbox evidence | `delivery_marks` stores capture and latest acceptance per camera, item and recipient key. `unknown_history` means no known evidence for the selected mailbox. An explicit historical acceptance also credits an old name for the same mailbox. |
| Camera and named route | `smtp_route_bindings`, `smtp_retries` and `smtp_size_limits`. A new measurement replaces the previous row. The cached limit applies only to a matching host, port, security mode, sender and recipient for up to 24 hours. |
| Message and queue | `delivery_resolutions` identifies sender kind, camera, route and Message-ID. `smtp_pacing` has one row shared by images and alarms. |
| Intake and health | `cloud_runtime`, `cloud_cursors`, `camera_telemetry`, `camera_telemetry_history`, `health_incidents` and `alert_deliveries`. |

Cleanup expires only open, definitely unsent assignments beyond the capture window. It waits for every assignment to be accepted or expired, all historical outcomes to be clear and the interval since the last acceptance to pass. Without any success, full expiry is enough. An unresolved attempt or size hold keeps the original. Manual original repair requires open demand and no submission, acceptance, hold or cleanup evidence.

Detailed receipts retire by complete message after their interval and verified cleanup of any managed originals. Minimal marks, plans and expired assignments survive through both the automatic and metadata windows. `partial` and `expired` remain valid without downloads. Final pruning removes route children before their parent event. Bindings survive even when no events remain. Manual exports are outside managed storage. See [retention settings](CONFIGURATION.md#retention) and [resolution](SERVICE.md#historical-delivery-and-resolution).

## Failures and review limits

- Cloud and SMTP setup retry scheduling are persisted. An account-wide cloud failure skips relay work. A camera-specific cloud failure defers that camera's relay until a successful check. Already verified local originals can still be considered for SMTP.
- The intake overlap recovers a stubbed seven-minute visibility delay. The provider's pagination, truncation and late-visibility contract remain open. The cursor records successful polling progress. Completeness requires separate provider evidence.
- A lost SMTP acknowledgment or a process/receipt failure can leave an attempt uncertain. Resolve the whole Message-ID against available evidence before retrying. SMTP acceptance remains external to SQLite.
- Original JPEG transfer, verification and attachment accept up to 16 MiB. The route and server limits apply to the full serialized MIME message. Grouping splits messages at the effective limit. Individual size holds are excluded from automatic sending and age-based deletion of unsent originals. [SMTP defaults and overrides](CONFIGURATION.md#camera-smtp)
- The original file and its directory entries are synchronized before the SQLite receipt commits. A file or storage fault can still leave an inconsistent original. The offline reconciliation command preserves the receipt history and any remaining bytes.
- The DL04 reader uses a fresh connected UDP socket for each wake candidate. The [S5.6 live check](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) verified retrieval of one DL04 original through the SDK relay on candidate `869f3a33fd2f`. Changes of peer within a session and interoperability across models remain unverified.
- [Credential loading](CREDENTIALS.md), [alerting](ALERTS.md) and [local logging](SERVICE.md#logs-and-local-state) document current privacy and monitoring boundaries. The [internal camera library plan](INTERNAL_CAMERA_LIBRARY.md) keeps the XG-23 research code outside the runtime.
