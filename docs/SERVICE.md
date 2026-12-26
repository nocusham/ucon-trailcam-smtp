# Service and delivery operations

The installed entry point is `ucon-trailcam-smtp`. The checkout wrapper is `python trailcam_service.py`. Use the same designated queue and media paths for a worker and its cooperating tools. Run one writer per queue and one active client per enabled provider account (`ucon` and `ubox`). The [release roadmap](RELEASE_ROADMAP.md) defines when live validation may proceed.

## Worker interface

The normal worker polls enabled UBIA providers (`ucon` and `ubox`) independently and writes queue and telemetry state even if download and mail flags are omitted. A login block, backoff or API failure on one provider does not block the other provider's polling, telemetry, alerts, DL04 photo or UBox clip downloads or SMTP delivery of already verified originals and `video_derived` JPEGs. To inspect arguments without running it, use the help commands. Here `INSTALL` represents a disposable installation.

```sh
INSTALL=/path/to/disposable-installation
"$INSTALL/.venv/bin/ucon-trailcam-smtp" --help
"$INSTALL/.venv/bin/ucon-trailcam-smtp" devices --help
"$INSTALL/.venv/bin/ucon-trailcam-smtp" history --help
"$INSTALL/.venv/bin/ucon-trailcam-smtp" resolve --help
"$INSTALL/.venv/bin/ucon-trailcam-smtp" video-jpeg --help
```

| Flag | Behavior |
| --- | --- |
| `--config`, `--queue-db` | Required local paths. Installed convention is `config/config.toml` and `data/events.sqlite3`. |
| `--output-dir` | Managed media root. Manual default `media/service` is relative to the working directory. Rendered units select the installation's `media` directory. |
| `--cycles` or `--loop` | A bounded run defaults to one cycle and allows 1–1,000. `--loop` runs until stopped. |
| `--interval` | Nominal cycle interval in seconds, 10–900, default 60. A slow cycle can extend the actual period. |
| `--download`, `--batch-limit` | Enable native DL04 photo reads and automatic UBox clip reads. The worker accepts the legacy limit and reads at most one original or clip per camera per cycle. |
| `--send` | Enables image SMTP for verified originals and `video_derived` JPEGs across both providers and, if retention is enabled, managed cleanup. Without sending the worker can still build a local SMTP plan. |
| `--send-alerts` | Permits mail through the separately configured [alert route](ALERTS.md). |
| `--cleanup` | Requests managed cleanup even without image sending, subject to retention settings. Telemetry pruning is independently scheduled. |
| `--resume-login {ucon,ubox}` | Repeatable explicit operator acknowledgement that clears the persisted login block and cloud retry state for only the named provider. Use after correcting credentials. |
| `--log-file`, `--log-level` | Opt in to private local log mirroring. `DEBUG` requires a log file. |

The unit renderer supports User systemd and a system service. Both use loop mode, explicit paths, an unprivileged runtime account and journal output. [Rendering and maintenance](../deploy/README.md#execution-and-systemd) · [LXC evidence](LXC.md)

## Account camera discovery

Use `devices` during initial setup to list the cameras and stable UIDs available under your Ucon or UBox account without needing `config.toml` or a SQLite queue. Stop any running worker and close the matching provider app (Ucon or UBox) first so strictly one client accesses that account.

```sh
"$INSTALL/.venv/bin/ucon-trailcam-smtp" devices --secrets-file "$INSTALL/config/.env"
"$INSTALL/.venv/bin/ucon-trailcam-smtp" devices --secrets-file "$INSTALL/config/.env" --toml
"$INSTALL/.venv/bin/ucon-trailcam-smtp" devices --provider ubox --secrets-file "$INSTALL/config/.env"
"$INSTALL/.venv/bin/ucon-trailcam-smtp" devices --provider ubox --secrets-file "$INSTALL/config/.env" --toml
```

| Option | Behavior |
| --- | --- |
| `--provider {ucon,ubox}` | Explicit cloud account provider (default `ucon`). Never falls back across portals or credentials: `ucon` reads `UCON_ACCOUNT`/`UCON_PASSWORD`, while `ubox` reads `UBOX_ACCOUNT`/`UBOX_PASSWORD`. |
| `--secrets-file PATH` | Private `KEY=value` credential file (`0400` or `0600`). Overrides `UCON_SECRETS_FILE`. Omit to use `UCON_SECRETS_FILE`, process environment, a source-checkout `.env`, or interactive `stderr` prompts (`Ucon account:`/`Ucon password:` or `UBox account:`/`UBox password:`). |
| `--toml` | Write disabled schema-4 `[[cameras]]` templates with the selected provider, sanitized aliases, quoted UIDs and placeholder routes to `stdout`. Reminders go to `stderr`. Check the clock zone, routes and UBox video settings before enabling a profile. |
| `--tz ZONE` | Named IANA time zone for `last_active` timestamps in the table output (default `Europe/Berlin`). |

The command uses the selected provider's [fixed login origin and allowed API hosts](../src/ucon_trailcam_smtp/cloud_providers.py). UBox validates any assigned host before attaching the token. Only an exact allowlisted HTTPS origin or bare hostname is accepted. Redirects, paths, ports, IP literals, user information, queries and fragments are rejected. Discovery never opens a relay, wakes a camera, sends mail or modifies the queue. The private output is limited to the camera name, UID and available status fields. Keep it out of public logs and issues.

## Automatic UBox clips

Use a fresh schema-4 queue, a verified camera clock zone and `reader = "native"`. Install system FFmpeg with a decoder for the camera's video format. Review the [video settings](CONFIGURATION.md#video-to-jpeg-fallback) and enable only the intended routes.

### UBox recording mode

Choose **motion-triggered PIR video** in the UBox app. The worker supports 5 s, 10 s and 20 s clips. We recommend **10 s** for two-panel frame selection and a better chance of completing the transfer within 45 s on a weak 4G signal.

**Leave 24/7 full-time recording (*Vollzeitvideo*) off.** It prevents PIR sleep, drains the battery and increases cellular data use. Its multi-minute segments can exceed the worker's limits. The worker rejects clips over 1,800 decoded frames (about 2 minutes at 15 fps) or 32 MiB and stops a P4P transfer at the 45 s deadline.

### Activity and SD scans

1. The first valid `dynamic_info.latest_active_utc` sets the camera baseline. UBox checks the authenticated device list every eligible cycle. Startup, unchanged activity and restarts without pending work send zero P4P packets. Polling alone can record pending work.
2. With `--download`, new activity or a known backlog can open one read-only session if retry timing and at least one active destination allow it. The scan starts no earlier than intake startup, the age cutoff or 15 minutes before the last scan, whichever is latest. It ends 60 seconds beyond the cycle time. The oldest eligible clip wins. A burst drains one clip per cycle with at least 30 seconds between sessions.
3. The worker closes the relay before running FFmpeg. It removes the private temporary MP4 after processing. With `--send`, the derived JPEG can go out immediately in the same cycle, subject to alarm priority, pacing and route holds. An uncertain destination stays blocked until [resolution](#historical-delivery-and-resolution).
4. After the last clip or an empty list, a best-effort device refresh updates the baseline. The worker treats activity timestamps through 30 s after logout as session echoes. Keeping `SELF_ACTIVITY_GRACE_S` at 30 s lets later motion trigger a prompt check. A clip recorded during that window stays on SD and can be picked up on the next trigger. The overlapping scan covers `[last_scan_utc - 900 s, now + 60 s)`, subject to the intake start and age cutoff. Activity hints cannot guarantee complete coverage.

The [tested XEGA XG-23 and WOLFANG WT08](development/TEST_EVIDENCE.md#mixed-provider-3-camera-live-acceptance-2026-12-26) can send a final 4G `latest_active_utc` update as they go from standby to sleep, about 80–110 s after P4P logout. This falls outside the 30 s window. In the live run it triggered at most one extra, bounded SD check (`downloaded=0`) per download. The cameras then settled without a wake loop.

A failed transfer or decode retains pending work and uses `[download_retry]` backoff. Repeated failures spanning `camera_hours` qualify for a camera alert. `history` remains Ucon-only. Manual [video delivery](REVIERWELT_VIDEO_TO_JPEG.md) and offline `resolve` support both providers.

## DL04 downloads and rollback

[Confirm the native reader and clock zone for each enabled DL04](CONFIGURATION.md#dl04-reader-selection). Automatic and historical reads use the authorized Ucon device list without an additional login. The history command rejects `ubox` cameras fail-closed before reading credentials or opening network connections (`History is supported only for Ucon cameras`) and checks only Ucon's persisted login block and cloud cooldown — a blocked or failing UBox account does not block Ucon `history`. Pause other Ucon account clients, including jobs for other cameras, before starting it.

- **Automatic.** The native path reserves only one due identity for that camera. Other pending rows keep their retry counts. An idle camera needs no relay. Each attempt obtains a fresh directory majority, binding and complete short list. A backlog can take several cycles. The former five-minute pause between paired diagnostic reads has no effect on worker scheduling.
- **Historical.** The exporter revalidates existing files against current or earlier download receipts and writes independent copies and a private manifest. For native reads, narrow the date range or explicitly budget enough sessions with `--batch-limit`. A skipped uncertain item or excess remote work stops this export before relay access. A failure can leave a partial directory. Only a complete export can reach the optional sender. Keep the existing resend and unknown-history safeguards.
- **Failure.** A timeout, incomplete list, missing match, ambiguity or bad original never triggers a preview or a fallback download. Remote release can remain unconfirmed after a verified read and confirmed local closure. This alone does not trigger a retry. The worker needs the durable receipt before sending. Investigate storage failures, interrupted attempts and uncertain local closure before relying on an image file.

**Allow another poll before delivery.** The worker waits until the camera cursor has passed the event second plus four seconds before reserving a download. This covers the farthest possible competing event when each event can be two seconds from the same SD second. No retry or wake is consumed while the window is open.

For automatic delivery, the worker waits until a successful poll advances the cursor beyond the persisted download attempt time. A single `--cycles 1 --download --send` call can therefore leave a new original unsent. Continue the normal polling schedule with the same queue. Catch-up or cloud failures can extend the wait. Previews can still show the file. The worker skips held rows before applying the mail limit, so an independent original can proceed.

Before submission, automatic and historical paths recheck the SD second against known events and historical evidence, including excluded neighbors. A competing claim blocks delivery. Inspect it privately and preserve the original and receipts. Historical downloads query up to four additional seconds on each side of the date range, stop at an open current-time boundary and recheck local copies. Neither mode guarantees provider completeness. A later poll can miss older events beyond the 15-minute overlap, the intake start or the retention horizon. Standalone queues without a cloud cursor only have the known-identity check.

**Use a new queue for schema-4 multi-provider operation.** Preserve previous schema-1, schema-2 and schema-3 installations separately. Only programs supporting the same schema and route syntax can exchange places. Stop all writers and follow the [update and rollback procedure](../deploy/README.md#dl04-migration). Inspect unresolved groups before restart. A program change never authorizes another submission.

The installed worker and history command do not launch packet capture. Use the [recorded service check](development/DL04_SERVICE.md) for one reference photo or the [three-cycle worker trial](development/DL04_SERVICE.md#three-cycle-worker-trial) for a separate, bounded test without SMTP. An endurance run with one worker needs its own approved window, automatic recording and stop conditions.

## Delivery and retry

One worker downloads a verified original once. Each active destination in the saved plan gets its own preparation, receipt and retry schedule. The worker checks due alarms first, then rotates through eligible camera and route pairs in sorted order, starting just after the last attempted pair. The queue retains this position across restarts. An alarm advances only the shared clock.

A proven setup failure before submission reopens that route and starts a cooldown of five minutes, doubling up to an hour. Other routes can use the next available slot. A footer error delays only that image on that route for five minutes without using a slot. An ambiguous result or a failed acceptance commit leaves the entire reserved group `uncertain`. Database errors stop dispatch. Acceptance means the SMTP server acknowledged the message. Confirm inbox delivery separately.

The German plain-text body begins with the running version. Each original has its own details, including the UBIA capture time, the UBIA image ID, event battery level, filename, dimensions, file size and MD5 of the attached bytes. The device name comes from the UBIA device list when available. Offline delivery can display the configured profile name and the latest stored signal observation. The UBIA signal code is shown with its observation time. The configured time zone applies to these times in the body and to capture times in the subject. Populated AI results and user tags appear as text. Grouped messages show the version once. [Photo email time zone](CONFIGURATION.md#photo-email-time-zone)

The optional [image footer](CONFIGURATION.md#image-footer) can be overridden per route, including configured manual sends and historical sends. The body identifies the labelled copy and uses `BAT` and `SIG` as text equivalents of the battery and antenna icons. The battery belongs to each photo event. The antenna uses the same latest device observation as the mail body, even for an older photo. The body gives the observation time separately. The footer can use a different time zone from the subject and body for the same capture.

For DL04 photos, the managed file and historical export retain the original bytes. For automatic UBox clips, the managed file is the base JPEG. A [footer error](IMAGE_FOOTER.md#processing-and-safety) leaves the affected message unsent and preserves that managed file.

The default SMTP limit is **10 MiB (10,485,760 bytes)** for the complete serialized message, including headers, body and Base64-encoded attachments, after any footer rendering. Automatic and historical delivery accept a positive `max_message_bytes` in the camera route. The standalone `python queue_smtp.py` sender accepts `--max-message-bytes`. Original JPEG validation uses a 16 MiB file limit. [Route setting](CONFIGURATION.md#camera-smtp) · [SMTP size policy](RELEASE_ROADMAP.md#default-smtp-message-size)

A smaller server-advertised `SIZE` limits submission. When it forces replanning, the sender remembers it for that camera route for up to 24 hours. Groups split at the effective limit. An individual message above the limit changes that automatic route to `smtp_oversize` and later images remain eligible. The original and its receipt remain available through `history` and full backup. Historical sending checks the current route limit and retains any skipped original in the export. Retention can apply its usual acceptance rules after a verified historical send.

An unresolved automatic or historical attempt blocks that mailbox on the camera, including aliases, while other destinations remain eligible. Use the offline resolver to review the saved Message-ID and route and resolve the complete message. Keep the queue, receipts and originals available for review. A provider acceptance or rejection record for the message can support the decision. Absence from an inbox alone does not prove that SMTP declined a message.

### Grouped delivery verification

A worker round permits **at most one SMTP attempt per due destination**, even if the first attempt lasts longer than the queue-wide interval. A split group therefore takes at least two rounds. Setup failures and server `SIZE` checks that force replanning count as attempts. A later round can poll UBIA again.

1. For a two-plus-one attachment check, isolate the intended route with `mode = "grouped"` and `limit = 3`. With other writers stopped, preview the complete MIME sizes using `camera_smtp.py --camera NAME --route ROUTE` with the config, queue and day. Pick a limit that admits the first pair and each single but excludes the triple. Check the effective server limit too.
2. After the first authorized round, check receipts read-only by camera, route and Message-ID. Expect the pair to share one acceptance and the last assignment to remain `open`. Other routes can give the same event a different aggregate state.
3. After the pacing and cooldown intervals, use a separately budgeted round for the remaining image. Match the two Message-IDs and decoded attachment SHA-256 values to the original receipts or private footer snapshots. Verify the stored originals separately. Stop on uncertainty, identity conflicts or mismatches.

## Historical delivery and resolution

| Command and arguments | Effect |
| --- | --- |
| `history --config PATH --queue-db PATH --camera NAME --from YYYY-MM-DD --to YYYY-MM-DD` | Preview one enabled Ucon camera and an inclusive local date range. Rejects `ubox` cameras before credential or network access. It can contact Ucon even in preview. The default `--tz` is `Europe/Berlin`. |
| Add `--download --output-dir DIRECTORY` | Export verified originals to a new private directory and manifest. This can use the Relay. Optional `--batch-limit` applies only with download. |
| Add `--send` to the export request | Send to all enabled routes or add `--route NAME` to select one. Persist separate historical delivery receipts. The optional `--smtp-interval` override requires sending. |
| Add `--resend` or `--allow-unknown-history` with `--send` | Independently permit an already known acceptance or an event with no known local delivery history. Each can result in a duplicate. |
| `resolve --config PATH --queue-db PATH --camera NAME` | Read uncertain groups by Message-ID for either a `ucon` or `ubox` camera (scoped via canonical `{provider}:{uid}` key). Optional `--route NAME` filters saved names, including disabled or removed routes. Add `--kind automatic` or `--kind historical` to select a sender. Keeps all work local. |
| Add `--message-id ID --decision accepted` or `--decision not-submitted` | Whole-message decision under the queue lock, after evidence review and exact interactive confirmation. Automatic decisions also record an evidence reference. `accepted` records confirmation time. `not-submitted` requires positive evidence of non-acceptance and reopens automatic assignments still within the age window. Older ones expire. A released historical attempt preserves earlier successes. |

Without `--route`, the configured manual camera sender and historical sender consider every enabled destination. A route selection requires `--camera`. The standalone queue sender refuses ambiguous destinations. `resolve` requires one exact group after applying the kind and saved-name filters. Its inspection needs no SMTP password.

Historical sending checks every selected credential before login. Unavailable targets are reported separately and a partial failure returns a nonzero status. With no available target it skips cloud access. It exports the union of eligible photos once, then checks all destinations before the first SMTP connection. Unknown history and resend permissions apply per mailbox. Neither overrides an unresolved attempt.

`history --send` uses its own fresh cloud query to check the competing identity window. It can send a recently downloaded original without waiting for or advancing the worker cursor. After the pacing wait, it rechecks the SD identity, exported byte count and SHA-256 before reserving each message. Preflight keeps prepared messages in a bounded in-memory cache. For larger exports, only eligible groups that did not fit need a second preparation.

An export stops before SMTP when an item cannot be safely matched or verified. Partial local exports may remain. Confirm state and evidence before retrying a send. [State and storage](ARCHITECTURE.md#queue-state-and-tables)

## Logs and local state

The generated units log to the journal. A foreground worker can mirror service stdout to `service.log` in an existing owner-private directory. File rotation and retention use the [local logging settings](CONFIGURATION.md#retry-pacing-and-local-logging). The normal worker uses sanitized diagnostics, and `DEBUG` adds safe operational context without exposing library output. Resolver output and exports may contain message identifiers, destinations and filenames. Keep them private. Journal retention is managed by the host.

Managed cleanup verifies a file and its receipt before removing it. Metadata, receipt expiry and telemetry can follow separate clocks. For isolated maintenance, the checkout command `python media_retention.py --help` exposes the default preview and explicit `--apply`. Back up state and stop cooperating writers before applying maintenance. [Retention options](CONFIGURATION.md#retention) · [Full and partial backups](../deploy/README.md#backups-and-restore)

After local storage interruption, `python media_retention.py --config PATH --queue-db PATH --output-dir PATH --reconcile-originals` previews missing or content-mismatched managed originals. Review before adding `--apply`. The operation preserves remaining bytes and the previous original receipt in `original_repairs` and returns only eligible unsent events to `pending`. Events with SMTP or cleanup evidence stay protected. Incomplete registered download attempts follow the existing attempt retention policy.
