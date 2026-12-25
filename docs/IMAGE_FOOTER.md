# Optional image footer

The footer is disabled by default. Offline verification and operator acceptance with synthetic JPEGs (visual review, private TLS inbox and Revierwelt port 5025 import) completed on 2026-12-21 in [completed issue #35](https://github.com/nocusham/ucon-trailcam-smtp/issues/35). On 2026-12-25, live operator acceptance verified the footer on genuine XG-23/WT08 video-derived JPEGs ([#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33)) and on 11 live DL04 photos delivered to Revierwelt alongside unchanged STARTTLS archive originals ([#56](https://github.com/nocusham/ucon-trailcam-smtp/issues/56)). The [December 2 standalone import](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02) used an ordinary JPEG. [Synthetic acceptance](development/TEST_EVIDENCE.md#optional-image-footer-acceptance-2026-12-21) · [Video-to-JPEG acceptance](development/TEST_EVIDENCE.md#revierwelt-video-to-jpeg-fallback-acceptance-2026-12-25) · [Live DL04 acceptance](development/TEST_EVIDENCE.md#dl04-schema-2-live-acceptance)

## Configuration

Keep the camera default off. Add the inline table to each `[[cameras.smtp_routes]]` block that needs a labelled copy, before the next TOML table.

```toml
image_footer = { enabled = true }
```

To override the clock zone too, use `image_footer = { enabled = true, timezone = "UTC" }`. Each missing option inherits the corresponding camera footer value. The zone falls back to `camera_timezone` and then the global `timezone`. These choices leave SD matching, mail subject and body times and historical date selection unchanged. The worker, configured manual sender and `history --send` use the same per-route settings. The standalone queue sender has no profile and attaches originals. [Complete two-route example](CONFIGURATION.md#camera-smtp)

## Contents

The JPEG uses a battery outline and a radio antenna. The plain-text mail and private receipt use `BAT` and `SIG` in the same positions.

`testkamera | BAT 87% | SIG 3 | 26.11.2026 14:58:21 MEZ`

| Field | Source |
| --- | --- |
| Camera | Configured profile alias, including all 1–64 characters. |
| Battery | The outline fills in proportion to the photo event's integer `battery` from 0 through 100. The exact percentage appears beside it. A missing or invalid value gives an empty outline and `-`. A known empty battery shows `0%`. Device telemetry never supplies this field. |
| Reception | A fixed antenna and the raw integer `signal` from 0 through 255 in the camera's latest observation. A missing or invalid reading shows `-`. The scale is unverified, so the renderer makes no conversion to bars, percentages or dBm. |
| Capture date | Event `et_utc` converted to the effective footer time zone, formatted as `DD.MM.YYYY`. |
| Capture time | The same event timestamp as `HH:MM:SS` with its local zone label. Berlin uses MEZ or MESZ according to the capture instant. |

The signal uses the same camera observation already selected for the mail body from the current device list and stored telemetry. The body gives the observation time separately. It can precede or follow the photo, especially on historical sends. A newer observation with no usable reading leaves a dash even when an older observation contained a value. Photos in the same camera batch share this observation. Each keeps its own battery and capture time.

The renderer works entirely from local data. It makes no cloud or camera request. Version 1 uses one line without GPS, temperature, moon phase, PIR status, vendor logos or custom layouts.

## Image geometry and quality

The scene occupies the original `W × H` pixels at `(0, 0)`. The renderer pastes a separate opaque black strip with white icons and text at `y = H`. The full JPEG measures `W × (H + F)`. Pillow draws both icons with geometric shapes and renders text with its built-in scalable font. Icons retain their proportions as the text fits the available width. No system fonts, emoji support or additional wheel assets are required.

| Original | Footer height F | Attachment |
| --- | --- | --- |
| 640 × 480 | 32 | 640 × 512 |
| 1280 × 720 | 66 | 1280 × 786 |
| 5120 × 2880 | 262 | 5120 × 3142 |

The delivery copy is re-encoded in memory at JPEG quality 95 with 4:4:4 sampling. Decoded pixels can differ slightly due to compression. Source EXIF data is omitted. Only absent or normal EXIF orientation is accepted with a footer. Rotation or mirroring could change the visible geometry or the position of the strip.

## Processing and safety

1. The sender checks the event, original JPEG, SHA-256, byte count and dimensions against the download or export receipt. Without the option it attaches those exact bytes.
2. With the footer enabled it checks the 40,000,000-pixel limit for the expanded canvas before allocation. The sender fully decodes the new JPEG and verifies its dimensions, all 16 × 16 scene block averages and each strip pixel with a tolerance for compression.
3. The sender checks the MIME type, original filename and decoded attachment against the selected bytes. The mail body identifies each delivery copy, gives its footer values in text and lists the attachment dimensions, size and MD5. Each photo uses its own event, including in groups.
4. The [SMTP size policy](CONFIGURATION.md#camera-smtp) applies to the complete serialized message after encoding. A smaller server limit can split a group. Automatic delivery holds the affected assignment in `smtp_oversize` and later photos remain eligible. Historical delivery retains the exported original and reports a skipped image.
5. The private message route snapshot stores the effective footer zone and the ordered list of item IDs, text equivalents, attachment dimensions, byte counts and SHA-256 values under `image_footer`. Each entry includes `signal` and `signal_observed_utc`, both null if the code is unavailable. All rows of a message carry the same snapshot for [resolution](SERVICE.md#historical-delivery-and-resolution). Original download and historical file receipts still describe the stored original. Unlabelled routes store the attachment evidence directly under `attachments`. The renderer writes no second image collection.

| Local category | Action |
| --- | --- |
| `footer_render` | Check the Pillow installation and the available dimensions. The text area needs at least four pixels per character on average. The expanded canvas must fit the pixel limit. |
| `footer_orientation` | Inspect the original's EXIF orientation privately. The sender refuses to rotate or mirror the scene. |
| `footer_validation` | Review the local encoding, decoded content and attachment checks before trying again. |

These failures stop preparation before the affected message is reserved or submitted. The sender never silently substitutes an unlabelled original. The affected automatic assignment stays `open` and waits five minutes for another local attempt. Other destinations can still send the verified original during that round. A failed historical preflight leaves the private export intact. No render failure schedules another camera download.

## Acceptance tests

Run the [offline suites](../tests/README.md) with synthetic data. The suites cover the following cases.

- Disabled and omitted settings, strict configuration checks, two profiles and unchanged source bytes.
- Small and DL04-sized day and night images, edge markers, maximum-length aliases, contrast and clipping, invalid orientation and corrupted copies.
- Event-only battery and proportional fill, fixed antenna, zero and missing readings, camera-specific signal selection and observation times, both clock changes, date boundaries and IANA overrides.
- Worker, configured manual and historical dispatch, grouped and single messages, receipt checks, size holds, smaller advertised limits, cooldown, restart and uncertain-group resolution.

After offline review and explicit operator approval, inspect synthetic examples, verify one footer copy in a private TLS inbox, then check one JPEG import on the Revierwelt test device using port 5025. Check both icons, the raw signal code and its separate observation time in the mail. Compare the decoded attachment with its private delivery-copy SHA-256 and the stored original with its own receipt. Keep all private images, hashes and message details local.
