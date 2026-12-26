# Configuration reference

The installed development bundle creates private `config/config.toml` and `config/.env`. Source checkout examples commonly use `config.local.toml` and a root `.env`. The service requires an explicit `--config` path. See the [public templates](../config/README.md) and [credential file rules](CREDENTIALS.md).

The tables list parser defaults. The public TOML may explicitly repeat a default or provide a placeholder. The shared parser rejects unknown keys and requires at least one camera table. The service and offline installed-config check require at least one enabled camera.

## Photo email time zone

Set `timezone` at the top level, before the first table in the configuration file. It accepts an IANA time zone such as `America/New_York` or `UTC` and defaults to `Europe/Berlin`. The setting applies to capture times in photo email subjects and bodies and to the signal observation time in the body. The time zone database supplies the applicable daylight saving rules.

```toml
timezone = "Europe/Berlin"
```

## Camera profiles

| Table and key | Type | Default or requirement | Values and effect |
| --- | --- | --- | --- |
| `[[cameras]].name` | String | Required | Globally unique local alias, 1–64 ASCII letters, digits, `_` or `-`. Used for CLI selection and subjects. |
| `[[cameras]].provider` | String | Required | Explicit cloud provider: `"ucon"` or `"ubox"`. No implicit default; missing or unknown values are rejected fail-closed even on `enabled = false` blocks. |
| `[[cameras]].uid` | String | Required | Stable account device UID. `(provider, uid)` must be unique — the same raw UID under `ucon` and `ubox` is allowed with distinct `name` aliases and isolated via canonical `{provider}:{uid}` queue keys. Use `ucon-trailcam-smtp devices` (or `--provider ubox`, plus `--toml`) to discover account UIDs and generate disabled starter blocks. Array indices are legacy diagnostic selectors. |
| `[[cameras]].enabled` | Boolean | `true` | Includes the camera in configured service and configured selection. Historical resolution can inspect disabled profiles. |
| `[[cameras]].inactivity_warning` | Boolean | `false` | Allows inactivity monitoring for this camera. Mail requires current cloud-reported activity evidence. [Alarm rules](ALERTS.md#camera-activity) |
| `[[cameras]].inactivity_days` | Integer | `7` | 1–365 days since activity. |
| `[download].batch_limit` | Integer | `3` | 1–100 remote originals per historical export. |
| `[cameras.download].batch_limit` | Integer | Value of `[download].batch_limit` | Optional per-camera override, same range. |
| `[cameras.download].reader` | String | Required for every enabled camera | Set to `"native"` for Ucon DL04 photos and UBox video clips. |
| `[cameras.download].camera_timezone` | String | Required for the native reader | Verified IANA zone of the camera clock. Used for DL04 SD filename checks and UBox JPEG naming. |

Stop the worker and close the app for the selected account. Run `ucon-trailcam-smtp devices --secrets-file "$INSTALL/config/.env" --toml` with `--provider ucon` or `--provider ubox` to generate disabled schema-4 templates. Review each alias, clock zone and SMTP route before enabling a camera. For UBox, also check `[cameras.video_jpeg]` and make system `ffmpeg` available to the worker. Use a fresh queue. [Account camera discovery](SERVICE.md#account-camera-discovery) · [Automatic UBox clips](SERVICE.md#automatic-ubox-clips)

The public template [`config/config.example.toml`](../config/config.example.toml) keeps clean, uncommented TOML blocks at the top — compact global sections plus three camera examples (enabled single-route `ucon-camera-1`, disabled dual-route `ucon-camera-2`, and disabled dual-route `ubox-camera-1` with `[cameras.video_jpeg]` defaults) — followed by a separated `# Reference: Configuration Options` appendix at the bottom of the file so automated checks parse every example block without inline prose.

### DL04 reader selection

Review each enabled camera before updating. Put the following keys inside its `[[cameras]]` entry, before the next camera. Edit an existing download table in place. This example assumes that the DL04 clock follows Berlin local time.

```toml
[cameras.download]
reader = "native"
camera_timezone = "Europe/Berlin"
```

Confirm the clock zone independently. Use a named zone such as `Europe/Berlin` or `UTC`. Host-specific keys (`localtime`, `posixrules`) and the alternate `posix/` and `right/` trees are rejected. The top-level `timezone` formats mail and the history command's `--tz` selects dates. Neither supplies the SD filename zone. The SD list has UTC seconds only. A repeated local time during a clock change, a competing match or a filename with a different local second stops the read. [Identity checks](INTERNAL_CAMERA_LIBRARY.md#service-integration)

| Existing setting | Migration behavior |
| --- | --- |
| Enabled, explicit `native` and valid camera zone | Keep the profile. Verify the clock and photo mode before use. |
| Enabled, `sdk` or missing `reader`, even with a zone | The old program used the SDK. Review the model and set both keys explicitly. |
| `native` with missing zone, or any supplied invalid zone | Correct the IANA name. Check that the host provides zone data. |
| Disabled with an omitted reader or `sdk` | Can stay disabled. Set both keys before enabling. Supplied settings still undergo validation. |
| Unknown reader or options | Correct the configuration. Global `[download]` accepts only `batch_limit`. |

The worker (including poll-only and mail-only runs), cloud intake, configured cloud probe, camera SMTP submission and `history` (including preview) check all enabled profiles before network access. The update compatibility check uses the same parser. Offline `resolve` and a local `camera_smtp.py` preview can inspect legacy profiles with the old reader or no reader. Profile-independent tools such as `queue_smtp.py` have no reader setting. No command rewrites the private configuration to migrate it. [Offline preflight and program rollback](../deploy/README.md#dl04-migration)

The worker reserves at most one due original or clip per camera per cycle. Its `--batch-limit` option remains accepted for existing command lines. For `history --download` the remote limit comes from `--batch-limit`, then `[cameras.download].batch_limit`, then `[download].batch_limit`, then 3. Larger selections stop before the first wake. Revalidated local copies cost no relay sessions. Plan one possible wake workflow per missing file. The SMTP limit and the [cloud and delivery checks](SERVICE.md#dl04-downloads-and-rollback) apply independently.

### Image footer

Set the camera default in `[cameras.image_footer]` or use `image_footer = { enabled = false }` directly under `[[cameras]]`. Each route inherits missing fields separately. Inside a route, use `image_footer = { enabled = true }` to label only that delivery copy. Omit the option at both levels to keep original bytes everywhere. Exports always contain originals.

| Key | Type | Default | Effect |
| --- | --- | --- | --- |
| `enabled` | Boolean | `false` | Append a black strip below each photo on an in-memory JPEG delivery copy. |
| `timezone` | String | Camera clock zone, then global `timezone` | Optional named IANA zone for the footer only. The global default is `Europe/Berlin`. |

The footer time zone comes from the route, then the camera footer, then `camera_timezone`, then global `timezone`. It affects neither SD matching nor the mail subject or body.

The footer shows the local alias, a battery icon with the event charge, an antenna with the latest raw UBIA signal code for that camera, and the capture date, time and zone. Either reading can be `-` when unavailable. The signal observation can be earlier or later than the photo. Check the mail body for its time.

The service validates these settings even when disabled. Unknown keys and invalid values stop loading. [Geometry, delivery evidence and errors](IMAGE_FOOTER.md)

### Video-to-JPEG fallback

Set the UBox app to [motion-triggered PIR video](SERVICE.md#ubox-recording-mode). We recommend 10 s clips for two panels and weak 4G signals. Leave full-time recording off.

The UBox worker and manual `video-jpeg` command use the same optional `[cameras.video_jpeg]` settings. Omit the table to keep the defaults. The DL04 photo reader ignores these options. The worker uses the SD timestamp for capture time, the current device snapshot for battery and a dated signal observation for the optional footer.

| Key | Type | Default | Values and effect |
| --- | --- | --- | --- |
| `max_panels` | Integer | `2` | `1–3` full-resolution motion frames stacked vertically (`2` recommended for Revierwelt). |
| `separator_px` | Integer | `4` | `2–4` px plain black separator between stacked panels. |
| `min_score` | Number | `0.003` | `0.0–1.0` blob-coherence threshold for motion selection. |
| `secondary_min_ratio` | Number | `0.25` | `0.0–1.0` minimum score ratio relative to the primary peak for additional panels. |
| `min_separation_s` | Number | `2.0` | `0.0–60.0` minimum timestamp gap in seconds between selected panels. |
| `warmup_frames` | Integer | `2` | `0–30` initial frames skipped during motion scoring. |
| `initial_quality` | Integer | `85` | `1–95` starting JPEG quality for final delivery encoding. |
| `min_quality` | Integer | `35` | `1` through `initial_quality`, lowest JPEG quality during MIME-budget stepdown. |
| `quality_step` | Integer | `8` | `1–30` JPEG quality stepdown increment. |
| `target_mime_bytes` | Integer | `7340032` | Integer `> 1024`; target serialized MIME size in bytes (default 7 MiB). |

The shared parser validates `[cameras.video_jpeg]` even on disabled cameras and rejects unknown keys (including executable paths) or invalid types. Explicit CLI flags on `ucon-trailcam-smtp video-jpeg` override camera values for that run. [Video-to-JPEG design and acceptance](REVIERWELT_VIDEO_TO_JPEG.md)

## Camera SMTP

Use one `[[cameras.smtp_routes]]` block per destination, even for one mailbox. Each camera needs at least one route and each enabled camera needs an enabled route. Single-table and mixed forms are rejected. There is no implicit route. The first block below works by itself.

```toml
timezone = "Europe/Berlin"

[[cameras]]
name = "Waldkamera"
provider = "ucon"
uid = "REPLACE_WITH_CAMERA_UID"
image_footer = { enabled = false }

[cameras.download]
reader = "native"
camera_timezone = "Europe/Berlin"

[[cameras.smtp_routes]]
name = "archiv"
enabled = true
host = "smtp.example.invalid"
port = 465
security = "tls"
from = "camera@example.invalid"
to = "archive@example.invalid"
username = "camera@example.invalid"
password_env = "SMTP_ARCHIVE_PASSWORD"
mode = "grouped"
limit = 3
max_message_bytes = 10485760

[[cameras.smtp_routes]]
name = "revierwelt"
enabled = true
host = "smtp.revierwelt.de"
port = 5025
security = "none"
from = "cam@revierwelt.de"
to = "REPLACE_WITH_DEVICE@revierwelt.de"
username = "cam@revierwelt.de"
password = "mail"
mode = "single"
limit = 1
image_footer = { enabled = true }
```

Replace the placeholders in private files. Put `SMTP_ARCHIVE_PASSWORD` in the private credential file. The second route uses the published account and sends unencrypted mail. Each message goes to one address. The worker compares the entire ASCII address without regard to case and preserves dots and plus tags. Strings must be free of surrounding whitespace and control characters.

Use a distinct `@revierwelt.de` address per camera for separate portal devices. Cameras may share an address to put their images under the same Revierwelt device. When two or more active cameras share it, the startup warning lists only their camera and route names. Enable the [image footer](#image-footer) to distinguish the cameras by alias. Delivery receipts remain separate for each camera.

| Key | Type | Default or requirement | Values and effect |
| --- | --- | --- | --- |
| `name` | String | Required | Unique within the camera, matching `[A-Za-z0-9_-]{1,64}`. |
| `enabled` | Boolean | `true` | Include this route in new plans and allow dispatch. |
| `image_footer` | Table | Inherit per field | See [image footer](#image-footer). |
| `host` | String | Required | Host name or IP without URL scheme, using ASCII letters, digits, dots, colons or hyphens. |
| `security` | String | `"starttls"` | `"starttls"`, `"tls"` or explicit `"none"`. Private SMTP credentials require certificate-verified TLS. `none` is available for unauthenticated relays and the published Revierwelt account and matching recipient route. |
| `port` | Integer | 587 for STARTTLS, 465 for TLS, 25 for `none` | 1–65535. |
| `from`, `to` | String | Required | One bare address per field. Recipients must be unique within each camera, even for disabled routes or cameras. Different cameras may share a recipient. |
| `username` | String | Empty | When set, requires exactly one password source. Leave all three authentication fields empty or absent for unauthenticated SMTP. |
| `password_env` | String | Empty | Credential key matching `[A-Za-z_][A-Za-z0-9_]*`. Resolved through the [credential loader](CREDENTIALS.md). |
| `password` | String | Empty | Literal exception for the documented public Revierwelt credential only, restricted to its SMTP host and recipient domain. |
| `mode` | String | `"single"` | `"single"` sends one image. `"grouped"` groups images for one camera. Revierwelt always requires `mode = "single"`. |
| `limit` | Integer | `3` | 1–10 eligible originals per SMTP selection. In grouped mode this caps images per message. Paced single-image dispatch sends at most one per call. |
| `max_message_bytes` | Integer | `10485760` (10 MiB) | Positive per-route limit for the full serialized SMTP message, including headers, body and Base64-encoded attachments. A lower SMTP `SIZE` advertisement takes precedence. The original JPEG file limit is 16 MiB. |

### Changing a route

The first intake of a photo freezes the active names and recipients. A new route applies to new events. Use `history --send --route NAME` for selected older photos. A new name for the same mailbox honors earlier acceptances and unresolved attempts.

| Change | Effect on queued work |
| --- | --- |
| Disable a route or camera | Open assignments pause and the age clock continues. Startup reports paused counts, earliest expiry and protected outcomes. |
| Remove or rename a route | Assignments under the previous name pause. Restore that name and recipient before expiry to resume. Expired work stays expired. |
| Change host, port or security | The next submission uses the validated transport. Existing snapshots and cooldowns survive. The old server limit no longer applies. |
| Change the mailbox | Use a new name. Reassigning a bound name fails before network access, including after its old events are pruned. A case-only edit keeps the binding. |

The standalone checkout sender uses the same default and accepts its own `--max-message-bytes` override. The historical export manifest describes the original bytes. A footer-enabled delivery route also records the attachment checksums and footer contents. Treat these records as private. [Size holds and sending](SERVICE.md#delivery-and-retry)

An enabled unencrypted camera route produces a warning at worker startup. A standalone JPEG probe confirmed SMTP acceptance and Revierwelt portal import over plain SMTP on the documented port 5025. The forum-reported port 5465 was investigated as a TLS diagnostic. The December 7 probe on that port failed certificate verification before authentication. Both ports advertised a 10 MiB limit for the full SMTP message during the test. [Revierwelt instructions](https://wiki.revierwelt.de/index.php/knowledge-base/wildkamera-per-e-mail-mit-revierwelt-verbinden/) · [SMTP import evidence](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02)

## Alarms and telemetry

| Table and key | Type | Default or requirement | Values and effect |
| --- | --- | --- | --- |
| `[alerts].enabled` | Boolean | `false` | Enables an independent alert route. The worker also needs `--send-alerts` to send. |
| `[alerts].login_minutes` | Integer | `15` | 1–10,080 minutes. Login incident threshold. |
| `[alerts].api_minutes` | Integer | `30` | 1–10,080 minutes. Cloud API incident threshold. |
| `[alerts].camera_hours` | Integer | `24` | 1–720 hours. Repeated original-download failure threshold. |
| `[alerts].repeat_hours` | Integer | `24` | 1–720 hours between notices for an unresolved incident. |
| `[alerts].retry_minutes` | Integer | `60` | 1–10,080 minutes before another attempt. |
| `[alerts].recovery` | Boolean | `true` | Allows a recovery notice for an already announced incident. |
| `[alerts.smtp].host`, `from`, `to` | String | Required when alert SMTP is configured | One bare address for each mail field, plus a host name or IP. Revierwelt is excluded. |
| `[alerts.smtp].security` | String | `"starttls"` | `"starttls"` or `"tls"`. |
| `[alerts.smtp].port` | Integer | 587 for STARTTLS, 465 for TLS | 1–65535. |
| `[alerts.smtp].username`, `password_env` | String | Empty | Set both for authentication. `password_env` is a credential key. |

The `[alerts.smtp]` table may be omitted while alerts are disabled. If provided, it is validated even with `enabled = false`.

Ucon normally refreshes the device list every 900 seconds. UBox checks on each eligible cycle and after the final clip in a burst. Fresh observations update the current `camera_telemetry` snapshot. For both Ucon and UBox, the worker stores at most one `camera_telemetry_history` sample per camera every 900 seconds, even across restarts. There is no standalone `[telemetry]` section. See [alert behavior](ALERTS.md) and `retention.telemetry_days` below.

## Retry, pacing and local logging

| Table and key | Type | Default | Values and effect |
| --- | --- | --- | --- |
| `[download_retry].initial_minutes` | Integer | `5` | 1 through `max_minutes`. Initial DL04 delay. For UBox, multiply this interval by two for the first failure and double again on each subsequent failure up to the cap. |
| `[download_retry].max_minutes` | Integer | `360` | `initial_minutes` through 1,440. Caps exponential download backoff. |
| `[smtp_pacing].interval_seconds` | Integer | `30` | 1–3,600 seconds, minimum between attempts in the same queue. It persists across restarts. |
| `[logging].max_mib` | Integer | `5` | 1–100 MiB for new or actively written local log files. |
| `[logging].backups` | Integer | `5` | 0–20 numbered archives. Zero retains no rotated archive. |
| `[logging].retention_days` | Integer | `30` | 1–3,650 days since last modification of a known file. |

Historical sending and the configured manual camera sender accept a per-invocation `--smtp-interval` that overrides TOML pacing. The legacy queue sender has its own `--smtp-interval` argument with a 30-second default. The continuous worker's `--interval` sets the poll cycle, not SMTP pacing. Real attempts can occur later than the pacing interval after cycle timing or retry gates. Local log settings apply to `--log-file`, independently of systemd journal retention.

## Retention

| Key in `[retention]` | Type | Default | Values and effect |
| --- | --- | --- | --- |
| `enabled` | Boolean | `true` | Allows managed image/event/attempt cleanup. The worker also needs `--send` or `--cleanup` for these tasks. `--cleanup` with `enabled = false` is an error. |
| `automatic_days` | Integer | `90` | 1–3,650 days from capture for automatic intake, download, SMTP and expiry selection. |
| `sent_image_hours` | Integer | Unset | 1–87,600 hours from applicable SMTP acceptance to eligibility for image cleanup. Incompatible with explicitly setting `days`. |
| `days` | Integer | `1` | Legacy fallback, 1–3,650 days since acceptance when `sent_image_hours` is absent. The template supplies `sent_image_hours = 24`. |
| `metadata_days` | Integer | `90` | 1–3,650 days since capture, subject to evidence and cleanup guards. |
| `delivery_receipt_days` | Integer | `90` | 1–3,650 days since acceptance for detailed receipts, subject to evidence guards. |
| `incomplete_days` | Integer | `7` | 1–3,650 days for registered incomplete attempts. File activity and protected receipts also matter. |
| `telemetry_days` | Integer | `90` | 1–3,650 days since observation. The worker prunes telemetry at startup and hourly independently of image cleanup and `retention.enabled`. |

A writing cleanup expires individual open routes strictly after `automatic_days` from capture, including paused routes and images without downloads. Unresolved attempts and size holds remain protected. Cleanup waits for all planned routes to finish or expire and for the image interval after the **latest** acceptance, including historical resends. A mixed result stays `partial`.

The standalone media cleanup tool previews by default and uses `--apply` for changes. The automatic age cutoff still affects processing even if managed image cleanup is disabled. Uncertain deliveries protect their evidence. Definitely unsent events can expire, including local originals eligible for age-based deletion. Manual exports are separate from managed retention. The [architecture](ARCHITECTURE.md#queue-state-and-tables) describes the state transitions.
