# Revierwelt video-to-JPEG fallback

**Status.** Core implementation, offline verification, per-camera `[cameras.video_jpeg]` configuration, and live operator acceptance with genuine XEGA XG-23 (`2447.0.19.24`) and WOLFANG WT08 (`2420.0.19.24`) MP4 clips (private TLS inbox and dedicated Revierwelt port 5025 test device) completed on 2026-12-25 for [issue #33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33). Phase 2 of [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) added Schema-v3 `{provider}:{uid}` queue integration so clips ingested for either `ucon` or `ubox` cameras are deliverable via `ucon-trailcam-smtp --send`, resolvable via `resolve` and cleaned up by `media_retention`. Automatic UBox clip polling and UBox P4P MP4 reading remain tracked in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 3. Enable this fallback per camera where automatic still capture is unavailable. The JPEG is a delivery image derived from a recording and is tracked as `video-derived` in mail metadata and delivery receipts. [Release roadmap](RELEASE_ROADMAP.md#revierwelt-video-to-jpeg-fallback) · [Issue #32 findings](UBOX_RESEARCH.md#conclusion) · [Acceptance evidence](development/TEST_EVIDENCE.md#revierwelt-video-to-jpeg-fallback-acceptance-2026-12-25)

## Input and target

- The reference input is an MP4 with HEVC (H.265) video at 2304 × 1296, variable frame rate (~14.6 fps, 10–13 seconds, typically 0.6–1.2 MB) and an AAC audio track that is ignored. Confirmed on genuine clips from both XEGA XG-23 (`2447.0.19.24`) and WOLFANG WT08 (`2420.0.19.24`). [XG-23 reference recording](development/XG23_UBOX_EVIDENCE.md#sd-inventory-event-matching-and-file-integrity)
- The Linux VM retrieves the clips and sends email with limited CPU and no GPU. Revierwelt imports a single JPEG per message at the recipient address assigned to that camera. Each clip must produce **exactly one JPEG in one email**, even if a route is configured with `mode = "grouped"`.
- The owner observed that the portal uses email arrival time as the image time independently of EXIF. The display is full width with zoom and the uploaded image dimensions are retained in the owner's observations. Revierwelt applies its own animal/person detection; in live outdoor 2-panel acceptance, a moving subject present in both panels was detected independently in both panels. [Revierwelt import evidence](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02) · [Video-to-JPEG acceptance](development/TEST_EVIDENCE.md#revierwelt-video-to-jpeg-fallback-acceptance-2026-12-25)

## Delivery requirements

- Process one ready clip at a time and send promptly after retrieval. Include empty scenes, wind and global disturbances. With credible motion, select one or more frames up to `max_panels` (default `2`, configurable `1–3` per camera via `[cameras.video_jpeg]` or `--max-panels`). A secondary panel is added only when it satisfies both the timestamp separation and the relative strength gate (`secondary_min_ratio`, default `0.25` of the primary peak score), avoiding weak wind/twig panels beneath a clear subject frame.
- With no credible motion, a disturbance-only clip or an internal scoring error, send one usable fallback frame. Retain the source clip and fail closed (`video_decode`) if no frame can be decoded or the MP4 is corrupt/truncated.
- Preserve each frame at the source resolution. Stack selections vertically in chronological order with a configurable plain black 2–4 px separator (default `4 px`). Keep the scene free of bounding boxes, labels and overlays.
- **Optional image footer ([#35](https://github.com/nocusham/ucon-trailcam-smtp/issues/35), off by default):** Reuse [`image_footer.py`](../src/ucon_trailcam_smtp/image_footer.py) to append exactly one footer below the complete video-derived JPEG (single-frame fallback or vertical stack) in a single JPEG encoding pass, leaving all panels and separators uncropped. Use the camera alias, clip capture time with #35 timezone rules, proportional battery icon + event percentage, fixed antenna icon + latest raw UBIA signal code (observation time separate in mail body and receipt, no camera re-query, no bar conversion), `-` for missing values and preserved zeroes (`0%` / `0`). Any footer render or validation error fails closed without sending an unlabelled copy.
- **Full MIME size budget:** Start final JPEG encoding at quality `85`. Strictly target **under 7 MiB for the complete serialized MIME message** (including headers, Base64 overhead and optional footer) and stay within the effective SMTP limit (project default **10 MiB**, or any smaller advertised SMTP `SIZE`). Step down JPEG quality (`min_quality = 35`, `quality_step = 8`) and re-measure the complete serialized message at every step, including when a server returns a smaller `SMTPSizeLimit`. If the budget cannot be met, retain the source clip and place the route in `smtp_oversize`.
- **Identification and Schema-v3 reuse:** Send one MIME multipart message with one `image/jpeg` attachment named `YYYYMMDD_HHMMSS_<alias>_video.jpg` (capture time in camera/mail time zone, or `YYYYMMDD_HHMMSS_video.jpg` without alias), `X-Ucon-Source-Kind: video-derived`, explicit German mail-body labeling (`video-derived, kein SD-Originalfoto`), and `video_derived` evidence in `delivery_routes.route_json`. Reuse the Schema-v3 queue (`events`, `event_routes`, `downloads`, `deliveries`, `delivery_routes`, `smtp_retries`, `smtp_size_limits`, `smtp_pacing`) with canonical `{provider}:{uid}` `camera_uid` keys, `type = 4` and `source_kind = "video_derived"`. `video_derived` events check `exclusive_original` but are not held by Ucon `cloud_cursors` or `download_retries`, so `ucon-trailcam-smtp --send`, `resolve` and `media_retention` work identically for `ucon` and `ubox` cameras while keeping DL04 `type == 1` original-still paths isolated.
- **Sanitized per-clip diagnostics:** Log sanitized source basename (no directory paths, UIDs, UID prefixes, canonical `{provider}:{uid}` keys, camera aliases in FFmpeg error diagnostics or `UBox_*` SSIDs), decoded frame count, duration, VFR indicator, disturbance frame count, maximum score, selected indices, classification (`motion` | `no motion` | `global disturbance`), fallback reason, panel count, dimensions, quality, MIME byte count, decode/analysis/extract/total runtimes and delivery status.

## Implemented processing design (zero new Python dependencies)

The implementation uses Python 3, system `ffmpeg` (`-threads 1 -filter_threads 1`, optional `nice -n 19`), pinned `Pillow==13.0.0`, and the project's existing Schema-v3 SMTP helpers — no `opencv-python-headless` or `numpy`.

1. **Decode once for analysis (`src/ucon_trailcam_smtp/video_jpeg.py`).** Verify the regular non-symlink MP4 container (`ftyp` box and SHA-256) and pipe 320 × 180 grayscale raw video from FFmpeg (`-an`, `-fps_mode passthrough`, automatic fallback to `-vsync 0` on older builds) together with `showinfo` presentation timestamps (`PTS`). Track exact zero-based frame indices and detect variable frame rate.
2. **Whole-clip temporal median background + short-range motion.** Unlike causal streaming MOG2 (which skips warm-up frames and can learn an animal present at frame 0 into the background, creating ghost blobs after departure), offline analysis computes a per-pixel temporal median over up to 21 evenly spaced frames across the full clip. Global disturbance frames (> 40% changed pixels vs. median or adjacent step) are flagged and excluded from a refined median when at least three clean frames remain. Each eligible frame is brightness-drift compensated and scored against both the temporal median and a short-range frame delta (~4 frames) to capture motion even when a subject pauses for most of the clip; both branches enforce the same > 40% global-change cap so a multi-frame exposure ramp cannot outscore localized motion.
3. **Coherence scoring and adaptive selection.** After Gaussian blur, thresholding and morphological opening (`MinFilter`/`MaxFilter`), fast row-run 8-connected components compute `score = A_max² / (A_sum × frame_area)`. Peaks above `min_score` (default `0.003`) are selected with timestamp-based non-maximum suppression (`min_separation_s = 2.0`), capped at `max_panels`, gated by `secondary_min_ratio` (`0.25` of primary peak), and sorted chronologically. Within ±3 frames of each peak, frames keeping at least half the peak score are checked at full resolution using split-sign Laplacian energy (no clipping across 8-bit edges) to pick the sharpest neighbor without breaking separation.
4. **Single-frame fallback.** For `no motion`, `global disturbance` or an internal scoring error (`analysis_error`), evaluate up to five sharpest clean frames inside the 20–80% duration window at full resolution and pick the sharpest. Very short clips with no frame in the window fall back to the decodable frame closest to the midpoint.
5. **Streaming full-resolution extraction and composition.** Extract only the selected and refinement-candidate frames from the same video stream using FFmpeg `select` into a streamed `P6` PPM pipe (no intermediate lossy files), verify consistent dimensions and exact frame count, and stack the winning full-resolution RGB panels vertically in Pillow with a plain black separator.
6. **Single-pass delivery encoding (`encode_scene_jpeg`).** Encode the stacked scene and optional footer strip together in one JPEG pass per quality step (`subsampling=0` for quality >= 90; standard 4:2:0 below 90 with 4×4 strip block verification alongside full scene checks) and measure the complete serialized MIME message via `message_bytes`.

## Per-camera configuration and CLI usage (`ucon-trailcam-smtp video-jpeg`)

Configure per-camera defaults in optional `[cameras.video_jpeg]` inside `[[cameras]]` (unused for DL04 original photos; see [Configuration](CONFIGURATION.md#video-to-jpeg-fallback)):

```toml
[cameras.video_jpeg]
max_panels = 2          # 1-3 frames stacked vertically (2 recommended for Revierwelt)
separator_px = 4        # 2-4 px plain black separator
```

Explicit CLI options override `[cameras.video_jpeg]` for a single invocation:

- **Standalone offline render and calibration:**
  ```sh
  ucon-trailcam-smtp video-jpeg --clip path/to/clip.mp4 --output path/to/out.jpg \
    --max-panels 2 --separator-px 4 [--footer --camera alias --capture-utc EPOCH --tz Europe/Berlin]
  ```
- **Schema-v3 queue ingest and configured SMTP delivery:**
  ```sh
  ucon-trailcam-smtp video-jpeg --clip path/to/clip.mp4 \
    --config config/config.toml --queue-db data/events.sqlite3 --output-dir media \
    --camera alias --capture-utc EPOCH [--battery 87] [--signal 2 --signal-observed-utc EPOCH] [--send]
  ```
  Without `--send`, the command validates the complete MIME plan without opening an SMTP connection; queued clips for either `ucon` or `ubox` cameras can subsequently be dispatched by `ucon-trailcam-smtp --send`.

## Calibration and acceptance findings (2026-12-25)

Live verification used genuine HEVC `2304 × 1296` VFR clips from both XEGA XG-23 (`2447.0.19.24`) and WOLFANG WT08 (`2420.0.19.24`) on the separate UBox account (zero Ucon/DL04 access) across fresh disposable Ubuntu Linux installations:

- **Panel count (`max_panels = 2` default, configurable `1–3`):** Both 2-panel (`2304 × 2714` with footer) and 3-panel (`2304 × 4014` with footer) JPEGs imported cleanly on Revierwelt port 5025 without height or pixel rejection, and footer icons and values remained legible in both PC and Android views. On the same test clip, 2 panels filled mobile screen width cleanly, framed both panels in square grid previews and triggered Revierwelt AI detection (`70%`), whereas 3 panels added wide side borders, clipped thumbnail edges and missed detection. Across four outdoor garden scenes (2-panel stacks plus one close-up 1-panel scene), Revierwelt AI detected the subject in 4/4 imports (`76%–91%`), including independent detections in both panels.
- **Runtime and MIME headroom:** On the target Ubuntu VM (`-threads 1`, `nice -n 19`), complete decode + analysis + extraction took `1.75–3.37 s` per 11–13 s clip. Outdoor 2-panel JPEGs with footer at quality `85` produced `1.40–1.73 MiB` complete serialized MIME messages (well under the 7 MiB target and 10 MiB SMTP default).
- **Short-delta global-change guard:** A close-up WT08 outdoor clip exposed a 4-frame global exposure transition (`score_short = 0.887`) that had suppressed a second panel via `secondary_min_ratio`. Enforcing `global_change_threshold` (`0.40`) on both scoring branches lowered `max_score` to `0.318` (matching the paired XG-23 clip at `0.313`) and restored the second panel. [Full sanitized evidence](development/TEST_EVIDENCE.md#revierwelt-video-to-jpeg-fallback-acceptance-2026-12-25)

## Follow-up scope

- Automatic UBox clip intake, polling and SDK-free P4P MP4 retrieval in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 3 (reusing `video_jpeg.py`, `[cameras.video_jpeg]` and the Schema-v3 `video_derived` queue contract directly).
- Optional further threshold calibration once extended night/IR wildlife clips are collected in production testing.
