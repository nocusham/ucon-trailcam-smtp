# Runtime architecture

Start with the [service guide](SERVICE.md) for entry points and the [configuration reference](CONFIGURATION.md) for defaults. The [repository layout](REPOSITORY_LAYOUT.md) maps application modules to the checkout and installed wheel.

## From event to delivery receipt

1. `trailcam_service` runs a sequential cycle. `cloud_api` and `cloud_intake` authenticate to UBIA, resolve configured camera UIDs, poll bounded event windows and persist cursors and backoff.
2. `event_queue` inserts photo events by `(camera_uid, itemid)`. A replay preserves existing state. An existing ID with a different capture timestamp aborts the item batch. The program advances the cursor after the event transaction succeeds. Ordinary poll windows recheck the preceding 15 minutes within the current intake horizon and advance the cursor by at most one hour at a time. A newly initialized cursor starts at current time, subject to the automatic age limit.
3. `service_download` and `download_retry` select due originals after the camera cursor has passed the four-second margin for competing identities. The [native DL04 route](INTERNAL_CAMERA_LIBRARY.md#service-integration) uses `native_download` and `camera.ReadSession`. It requires complete lists and an exclusive match within two seconds. `queue_download` registers the private attempt, synchronizes the file and directories, then commits the receipt and state change together.
4. `camera_smtp` resolves each camera's route. For managed downloads with an attempt timestamp, the cloud cursor must advance beyond that timestamp. Selection skips held originals before applying the limit. The reservation transaction checks the original's SD second against known cloud identities again. `queue_smtp` rechecks the original against its receipt and verifies the MIME attachment bytes. `smtp_transport` handles SMTP and certificate-verified TLS/STARTTLS. SMTP submission is preceded by a durable uncertain state and Message-ID.
5. `media_retention` prunes eligible originals and metadata. It journals a verified deletion intent before unlink and can reconcile a missing file after an interrupted unlink. `download_attempts` handles registered abandoned attempts. Delivery receipts, event metadata, images and telemetry have separate age rules.

The worker uses UTC epoch seconds for persistent event and retry timestamps. `smtp_pacing` stores the most recent attempt in epoch nanoseconds. The loop and relay timing use monotonic deadlines for work in progress. Historical date ranges use local calendar dates in `--tz`, then the application internally uses a half-open UTC interval. Photo emails from configured cameras format timestamps using the configured time zone. Clock regressions can defer persisted work and an intake cursor refuses to move backwards. [Photo email time zone](CONFIGURATION.md#photo-email-time-zone)

The [internal camera interface](INTERNAL_CAMERA_LIBRARY.md#read-only-interface) includes an [SDK-independent Ucon account provider](INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) and a [read-only DL04 reader](INTERNAL_CAMERA_LIBRARY.md#dl04-read-only-session). The [checkout probe](development/DL04_READ_SESSION.md) uses the independent account provider. The service keeps `cloud_api` for authorized intake. Both account paths share [Ucon request construction](../src/ucon_trailcam_smtp/camera/ucon_protocol.py). The native reader reuses the authorized UID and relay credentials without a second login or a dependency on checkout tools. The application retains cloud event intake, queue state, retries, media storage, retention, SMTP and delivery receipts.

### Optional delivery copies

After receipt verification, automatic and historical senders share the same preparation path in `queue_smtp`. When the [image footer](IMAGE_FOOTER.md) is enabled, `image_footer` constructs and validates one expanded JPEG per event in memory. The mail body, attachment check and MIME size calculation use this copy. The final message grouping determines which footer records are written to the private `route_json` snapshot. The route key for the server size limit stays unchanged. Original receipts, the schema, retention and whole-message resolution keep their existing roles.

## Queue state and tables

| Event state | Meaning and next step |
| --- | --- |
| `pending` | A photo is known and has no committed original. A due, eligible event can be matched, downloaded and committed as `downloaded`. |
| `downloaded` | A verified original and receipt exist. Eligible automatic submission first changes the message group to `uncertain`. |
| `uncertain` | The automatic message has a reservation with no committed acceptance. A known pre-submission setup failure returns the group to `downloaded` with cooldown. Ambiguous attempts stay reserved. |
| `smtp_oversize` | The verified original could not fit in a single SMTP message on its route. Its bytes and receipt are retained. Historical export and an explicitly requested historical send can still use it. |
| `sent` | SMTP acceptance was committed. After file cleanup and receipt expiry, an eligible record may become `sent_history` or be removed according to the age rules. |
| `expired` | Automatic age policy retired a definitely unsent event. An eligible event may still be selected through the explicit historical path. |
| `sent_manual` | A known historical acceptance has been reconciled to an event with a managed original receipt. |
| `sent_history` | A known accepted event is represented by a compact success marker. Detailed or original receipts may have been retired. |

`unknown_history` describes a cloud-only item in a historical preview or export. The program stores historical attempts in `historical_deliveries`, independently of the primary automatic receipt. Historical acceptance can later be reconciled by retention. Operator resolution covers a complete Message-ID group and retains the decision in `delivery_resolutions`. See the [service guide](SERVICE.md#historical-delivery-and-resolution).

| Data | SQLite tables |
| --- | --- |
| Identity and progress | `events`, `cloud_runtime`, `cloud_cursors` |
| Device state and incidents | `camera_telemetry`, `camera_telemetry_history`, `health_incidents` |
| Retry and original evidence | `download_retries`, `download_attempts`, `downloads`, `media_cleanup` |
| Route and delivery evidence | `deliveries`, `delivery_routes`, `historical_deliveries`, `delivery_resolutions`, `smtp_retries`, `smtp_pacing`, `smtp_size_limits` |

Some tables are initialized on first use. [Schema compatibility](../deploy/schema_compatibility.py) enumerates the required and optional catalog for verified maintenance. The advisory lock coordinates writers on the same queue, including the service, installed backup and legacy cloud diagnostics. Use detached test queues for [diagnostics](../tools/README.md).

## Failures and review limits

- Cloud and SMTP setup retry scheduling are persisted. An account-wide cloud failure skips relay work. A camera-specific cloud failure defers that camera's relay until a successful check. Already verified local originals can still be considered for SMTP.
- The intake overlap recovers a stubbed seven-minute visibility delay. The provider's pagination, truncation and late-visibility contract remain open. The cursor records successful polling progress. Completeness requires separate provider evidence.
- A lost SMTP acknowledgment or a process/receipt failure can leave an attempt uncertain. Resolve the whole Message-ID against available evidence before retrying. SMTP acceptance remains external to SQLite.
- Original JPEG transfer, verification and attachment accept up to 16 MiB. The route and server limits apply to the full serialized MIME message. Grouping splits messages at the effective limit. Individual size holds are excluded from automatic sending and age-based deletion of unsent originals. [SMTP defaults and overrides](CONFIGURATION.md#camera-smtp)
- The original file and its directory entries are synchronized before the SQLite receipt commits. A file or storage fault can still leave an inconsistent original. The offline reconciliation command preserves the receipt history and any remaining bytes.
- The DL04 reader uses a fresh connected UDP socket for each wake candidate. The [S5.6 live check](development/TEST_EVIDENCE.md#s56-dl04-live-acceptance-2026-12-12) verified retrieval of one DL04 original through the SDK relay on candidate `869f3a33fd2f`. Changes of peer within a session and interoperability across models remain unverified.
- [Credential loading](CREDENTIALS.md), [alerting](ALERTS.md) and [local logging](SERVICE.md#logs-and-local-state) document current privacy and monitoring boundaries. The [internal camera library plan](INTERNAL_CAMERA_LIBRARY.md) keeps the XG-23 research code outside the runtime.
