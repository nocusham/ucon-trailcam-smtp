# Service and delivery operations

The installed entry point is `ucon-trailcam-smtp`. The checkout wrapper is `python trailcam_service.py`. Use the same designated queue and media paths for a worker and its cooperating tools. Run one writer per queue and one active client for the entire Ucon account. The [release roadmap](RELEASE_ROADMAP.md) defines when live validation may proceed.

## Worker interface

The normal worker polls UBIA and writes queue and telemetry state even if download and mail flags are omitted. To inspect arguments without running it, use the help commands. Here `INSTALL` represents a disposable installation.

```sh
INSTALL=/path/to/disposable-installation
"$INSTALL/.venv/bin/ucon-trailcam-smtp" --help
"$INSTALL/.venv/bin/ucon-trailcam-smtp" history --help
"$INSTALL/.venv/bin/ucon-trailcam-smtp" resolve --help
```

| Flag | Behavior |
| --- | --- |
| `--config`, `--queue-db` | Required local paths. Installed convention is `config/config.toml` and `data/events.sqlite3`. |
| `--output-dir` | Managed media root. Manual default `media/service` is relative to the working directory. Rendered units select the installation's `media` directory. |
| `--cycles` or `--loop` | A bounded run defaults to one cycle and allows 1–1,000. `--loop` runs until stopped. |
| `--interval` | Nominal cycle interval in seconds, 10–900, default 60. A slow cycle can extend the actual period. |
| `--download`, `--batch-limit` | Enable DL04 reads of due originals. The worker accepts the legacy limit but always caps reads at one per camera per cycle. |
| `--send` | Enables image SMTP and, if retention is enabled, managed cleanup. Without sending the worker can still build a local SMTP plan. |
| `--send-alerts` | Permits mail through the separately configured [alert route](ALERTS.md). |
| `--cleanup` | Requests managed cleanup even without image sending, subject to retention settings. Telemetry pruning is independently scheduled. |
| `--resume-login` | Clears the persisted login block and cloud retry state. Use after correcting credentials. |
| `--log-file`, `--log-level` | Opt in to private local log mirroring. `DEBUG` requires a log file. |

The unit renderer supports User systemd and a system service. Both use loop mode, explicit paths, an unprivileged runtime account and journal output. [Rendering and maintenance](../deploy/README.md#execution-and-systemd) · [LXC evidence](LXC.md)

## DL04 downloads and rollback

[Confirm the native reader and clock zone for each enabled DL04](CONFIGURATION.md#dl04-reader-selection). Automatic and historical reads use the authorized Ucon device list without an additional login. The history command respects a persisted login block or cloud cooldown. An explicit historical request can contact Ucon even when all originals are local. Pause other account clients, including jobs for other cameras, before starting it.

- **Automatic.** The native path reserves only one due identity for that camera. Other pending rows keep their retry counts. An idle camera needs no relay. Each attempt obtains a fresh directory majority, binding and complete short list. A backlog can take several cycles. The former five-minute pause between paired diagnostic reads has no effect on worker scheduling.
- **Historical.** The exporter revalidates existing files against current or earlier download receipts and writes independent copies and a private manifest. For native reads, narrow the date range or explicitly budget enough sessions with `--batch-limit`. A skipped uncertain item or excess remote work stops this export before relay access. A failure can leave a partial directory. Only a complete export can reach the optional sender. Keep the existing resend and unknown-history safeguards.
- **Failure.** A timeout, incomplete list, missing match, ambiguity or bad original never triggers a preview or a fallback download. Remote release can remain unconfirmed after a verified read and confirmed local closure. This alone does not trigger a retry. The worker needs the durable receipt before sending. Investigate storage failures, interrupted attempts and uncertain local closure before relying on an image file.

**Allow another poll before delivery.** The worker waits until the camera cursor has passed the event second plus four seconds before reserving a download. This covers the farthest possible competing event when each event can be two seconds from the same SD second. No retry or wake is consumed while the window is open.

A newly downloaded original in a managed queue stays `downloaded` until a successful poll advances the cursor beyond its persisted attempt time. A single `--cycles 1 --download --send` call can therefore leave a new original unsent. Continue the normal polling schedule with the same queue. Catch-up or cloud failures can extend the wait. Previews can still show the file. The worker skips held rows before applying the mail limit, so an independent original can proceed.

Before submission, automatic and historical paths recheck the SD second against known events and historical evidence, including excluded neighbors. A competing claim blocks delivery. Inspect it privately and preserve the original and receipts. Historical downloads query up to four additional seconds on each side of the date range, stop at an open current-time boundary and recheck local copies. Neither mode guarantees provider completeness. A later poll can miss older events beyond the 15-minute overlap, the intake start or the retention horizon. Standalone queues without a cloud cursor only have the known-identity check.

**Rollback changes the program.** Stop all workers and scheduled starts, let the current operation finish and follow the [verified update and rollback procedure](../deploy/README.md#dl04-migration). The previous program at `a60ed3386e98` can keep the explicit native configuration. Its own environment needs the old dependencies. Keep the same UID, private media, database, retry state and receipts. Check unresolved groups with `resolve` and reconcile by Message-ID. A program change never authorizes another submission.

The installed worker and history command do not launch packet capture. Use the [recorded service check](development/DL04_SERVICE.md) for one reference photo or the [three-cycle worker trial](development/DL04_SERVICE.md#three-cycle-worker-trial) for a separate, bounded test without SMTP. An endurance run with one worker needs its own approved window, automatic recording and stop conditions.

## Delivery and retry

Original images remain the source for attachments. Messages use per-camera destination and capture time. Grouped mode does not mix cameras. SMTP acceptance is the remote server's acknowledgment, recorded in a delivery receipt. Inbox delivery requires separate confirmation. On proven SMTP setup failure before submission the automatic path returns to `downloaded` and records a per-camera cooldown that starts at five minutes and caps at one hour. An ambiguous outcome or a failure to commit acceptance leaves the automatic group `uncertain`.

The German plain-text body begins with the running version. Each original has its own details, including the UBIA capture time, the UBIA image ID, event battery level, filename, dimensions, file size and MD5 of the attached bytes. The device name comes from the UBIA device list when available. Offline delivery can display the configured profile name and the latest stored signal observation. The UBIA signal code is shown with its observation time. The configured time zone applies to these times in the body and to capture times in the subject. Populated AI results and user tags appear as text. Grouped messages show the version once. [Photo email time zone](CONFIGURATION.md#photo-email-time-zone)

The optional [image footer](CONFIGURATION.md#image-footer) applies per camera, including configured manual sends and historical sends. The body identifies the labelled copy and uses `BAT` and `SIG` as text equivalents of the battery and antenna icons. The battery belongs to each photo event. The antenna uses the same latest device observation as the mail body, even for an older photo. The body gives the observation time separately. The footer can use a different time zone from the subject and body for the same capture.

The managed file and historical export retain the original bytes. A [footer error](IMAGE_FOOTER.md#processing-and-safety) leaves the affected message unsent and preserves the original for review.

The default SMTP limit is **10 MiB (10,485,760 bytes)** for the complete serialized message, including headers, body and Base64-encoded attachments, after any footer rendering. Automatic and historical delivery accept a positive `max_message_bytes` in the camera route. The standalone `python queue_smtp.py` sender accepts `--max-message-bytes`. Original JPEG validation uses a 16 MiB file limit. [Route setting](CONFIGURATION.md#camera-smtp) · [SMTP size policy](RELEASE_ROADMAP.md#default-smtp-message-size)

A smaller server-advertised `SIZE` limits submission. When it forces replanning, the sender remembers it for that camera route for up to 24 hours. Groups split at the effective limit. An individual message above the limit changes the automatic event to `smtp_oversize` and later images remain eligible. The original and its receipt remain available through `history` and full backup. Historical sending checks the current route limit and retains any skipped original in the export. Retention can apply its usual acceptance rules after a verified historical send.

An unresolved automatic or historical attempt blocks subsequent sends for that camera across all queue senders. Use the offline resolver to review the saved Message-ID and route and resolve the complete message. Keep the queue, receipts and originals available for review. A provider acceptance or rejection record for the message can support the decision. Absence from an inbox alone does not prove that SMTP declined a message.

### Grouped delivery verification

Pacing measures the interval between SMTP attempt starts. A camera dispatch can accept both parts of a size-split batch if the first attempt lasts at least that interval. Otherwise the remaining originals stay `downloaded`. A worker cycle can perform several SMTP attempts for the selected camera, and every additional worker cycle can poll UBIA again.

For a two-plus-one attachment test, isolate one enabled profile and verify the three intended originals against their download receipts with all other queue writers stopped. Use `mode = "grouped"` and `limit = 3`. Plan a temporary limit using the complete serialized messages, with room for each single and the first pair and below the size of the triple. Check the actual route's smaller `SIZE` where applicable. A local camera SMTP preview uses the existing queue without polling UBIA. The first authorized worker call must cover both messages. Count connection attempts, including pre-submission size checks that cause replanning, against the SMTP budget separately from worker cycles.

After the call exits, query the queue read-only. Group accepted delivery receipts by Message-ID and match them to the intended events. Match inbox messages by Message-ID. Compare each decoded attachment SHA-256 with its verified original when the footer is disabled. For labelled copies, use the attachment SHA-256 from the private route snapshot and check the local original against its download receipt separately. If both receipt groups are complete, the dispatch is finished. If only the expected final original remains `downloaded` with no delivery evidence, wait until the persisted pacing interval and any retry cooldown are due before a bounded follow-up. Stop on uncertainty, unexpected events or a receipt or attachment mismatch. Use the [local resolver](#historical-delivery-and-resolution) for uncertain groups.

## Historical delivery and resolution

| Command and arguments | Effect |
| --- | --- |
| `history --config PATH --queue-db PATH --camera NAME --from YYYY-MM-DD --to YYYY-MM-DD` | Preview one enabled camera and an inclusive local date range. It can contact UBIA even in preview. The default `--tz` is `Europe/Berlin`. |
| Add `--download --output-dir DIRECTORY` | Export verified originals to a new private directory and manifest. This can use the Relay. Optional `--batch-limit` applies only with download. |
| Add `--send` to the export request | Request real SMTP submission and persist separate historical delivery receipts. The optional `--smtp-interval` override requires sending. |
| Add `--resend` or `--allow-unknown-history` with `--send` | Independently permit an already known acceptance or an event with no known local delivery history. Each can result in a duplicate. |
| `resolve --config PATH --queue-db PATH --camera NAME` | Read automatic and historical uncertain groups by Message-ID. Add `--kind automatic` or `--kind historical` to select a sender. Keeps all work local. |
| Add `--message-id ID --decision accepted` or `--decision not-submitted` | Whole-message decision under the queue lock, after evidence review and exact interactive confirmation. Automatic decisions also record an evidence reference. `accepted` records confirmation time. `not-submitted` requires positive evidence of non-acceptance and makes the automatic originals available for the next eligible attempt. |

An export stops before SMTP when an item cannot be safely matched or verified. Partial local exports may remain. Confirm state and evidence before retrying a send. [State and storage](ARCHITECTURE.md#queue-state-and-tables)

## Logs and local state

The generated units log to the journal. A foreground worker can mirror service stdout to `service.log` in an existing owner-private directory. File rotation and retention use the [local logging settings](CONFIGURATION.md#retry-pacing-and-local-logging). The normal worker uses sanitized diagnostics, and `DEBUG` adds safe operational context without exposing library output. Resolver output and exports may contain message identifiers, destinations and filenames. Keep them private. Journal retention is managed by the host.

Managed cleanup verifies a file and its receipt before removing it. Metadata, receipt expiry and telemetry can follow separate clocks. For isolated maintenance, the checkout command `python media_retention.py --help` exposes the default preview and explicit `--apply`. Back up state and stop cooperating writers before applying maintenance. [Retention options](CONFIGURATION.md#retention) · [Full and partial backups](../deploy/README.md#backups-and-restore)

After local storage interruption, `python media_retention.py --config PATH --queue-db PATH --output-dir PATH --reconcile-originals` previews missing or content-mismatched managed originals. Review before adding `--apply`. The operation preserves remaining bytes and the previous original receipt in `original_repairs` and returns only eligible unsent events to `pending`. Events with SMTP or cleanup evidence stay protected. Incomplete registered download attempts follow the existing attempt retention policy.
