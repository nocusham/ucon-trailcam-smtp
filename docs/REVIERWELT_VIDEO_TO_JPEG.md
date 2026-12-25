# Revierwelt video-to-JPEG fallback

**Status.** Core implementation and offline verification added on the feature branch for [issue #33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33). Live calibration with genuine XEGA XG-23 and WOLFANG WT08 MP4 clips and Revierwelt portal acceptance on port 5025 remain pending. Enable this fallback per camera where automatic still capture is unavailable. The JPEG is a delivery image derived from a recording and is tracked as `video-derived` in mail metadata and delivery receipts. [Release roadmap](RELEASE_ROADMAP.md#revierwelt-video-to-jpeg-fallback) · [Issue #32 findings](UBOX_RESEARCH.md#conclusion)

## Input and target

- The reference input is an MP4 with HEVC (H.265) video at 2304 × 1296, about 14.1 fps and around 10 seconds, typically under 1 MB. Variable frame rate is possible. Ignore the AAC audio track. Confirm the input properties for each camera. [XG-23 reference recording](development/XG23_UBOX_EVIDENCE.md#sd-inventory-event-matching-and-file-integrity)
- The Linux VM retrieves the clips and sends email with limited CPU and no GPU. Revierwelt imports a single JPEG per message at the recipient address assigned to that camera. Each clip must produce **exactly one JPEG in one email**, even if a route is configured with `mode = "grouped"`.
- The owner observed that the portal uses email arrival time as the image time independently of EXIF. The display is full width with zoom and the uploaded image dimensions are retained in the owner's observations. Revierwelt applies its own animal detection. An animal present in multiple panels can appear in multiple detections. Verify the stacked layout and detections during acceptance. [Revierwelt import evidence](development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02)

## Delivery requirements

- Process one ready clip at a time and send promptly after retrieval. Include empty scenes, wind and global disturbances. With credible motion, select one or more frames up to `max_panels` (default `2`, configurable `1–3` for portal acceptance). A secondary panel is added only when it satisfies both the timestamp separation and the relative strength gate (`secondary_min_ratio`, default `0.25` of the primary peak score), avoiding weak wind/twig panels beneath a clear animal frame.
- With no credible motion, a disturbance-only clip or an internal scoring error, send one usable fallback frame. Retain the source clip and fail closed (`video_decode`) if no frame can be decoded or the MP4 is corrupt/truncated.
- Preserve each frame at the source resolution. Stack selections vertically in chronological order with a configurable plain black 2–4 px separator (default `4 px`). Keep the scene free of bounding boxes, labels and overlays.
- **Optional image footer ([#35](https://github.com/nocusham/ucon-trailcam-smtp/issues/35), off by default):** Reuse [`image_footer.py`](../src/ucon_trailcam_smtp/image_footer.py) to append exactly one footer below the complete video-derived JPEG (single-frame fallback or vertical stack) in a single JPEG encoding pass, leaving all panels and separators uncropped. Use the camera alias, clip capture time with #35 timezone rules, proportional battery icon + event percentage, fixed antenna icon + latest raw UBIA signal code (observation time separate in mail body and receipt, no camera re-query, no bar conversion), `-` for missing values and preserved zeroes (`0%` / `0`). Any footer render or validation error fails closed without sending an unlabelled copy.
- **Full MIME size budget:** Start final JPEG encoding at quality `85`. Strictly target **under 7 MiB for the complete serialized MIME message** (including headers, Base64 overhead and optional footer) and stay within the effective SMTP limit (project default **10 MiB**, or any smaller advertised SMTP `SIZE`). Step down JPEG quality (`min_quality = 35`, `quality_step = 8`) and re-measure the complete serialized message at every step, including when a server returns a smaller `SMTPSizeLimit`. If the budget cannot be met, retain the source clip and place the route in `smtp_oversize`.
- **Identification and Schema-v2 reuse:** Send one MIME multipart message with one `image/jpeg` attachment named `YYYYMMDD_HHMMSS_<alias>_video.jpg` (capture time in camera/mail time zone, or `YYYYMMDD_HHMMSS_video.jpg` without alias), `X-Ucon-Source-Kind: video-derived`, explicit German mail-body labeling (`video-derived, kein SD-Originalfoto`), and `video_derived` evidence in `delivery_routes.route_json`. Reuse the existing Schema-v2 queue (`events`, `event_routes`, `downloads`, `deliveries`, `delivery_routes`, `smtp_retries`, `smtp_size_limits`, `smtp_pacing`) with `type = 4` and `source_kind = "video_derived"` so DL04 `type == 1` original-still paths and SQLite schema 2 remain untouched.
- **Sanitized per-clip diagnostics:** Log sanitized source basename (no directory paths, UIDs, UID prefixes or `UBox_*` SSIDs), decoded frame count, duration, VFR indicator, disturbance frame count, maximum score, selected indices, classification (`motion` | `no motion` | `global disturbance`), fallback reason, panel count, dimensions, quality, MIME byte count, decode/analysis/extract/total runtimes and delivery status.

## Implemented processing design (zero new Python dependencies)

The implementation uses Python 3, system `ffmpeg` (`-threads 1 -filter_threads 1`, optional `nice -n 19`), pinned `Pillow==13.0.0`, and the project's existing Schema-v2 SMTP helpers — no `opencv-python-headless` or `numpy`.

1. **Decode once for analysis (`src/ucon_trailcam_smtp/video_jpeg.py`).** Verify the regular non-symlink MP4 container (`ftyp` box and SHA-256) and pipe 320 × 180 grayscale raw video from FFmpeg (`-an`, `-fps_mode passthrough`, automatic fallback to `-vsync 0` on older builds) together with `showinfo` presentation timestamps (`PTS`). Track exact zero-based frame indices and detect variable frame rate.
2. **Whole-clip temporal median background + short-range motion.** Unlike causal streaming MOG2 (which skips warm-up frames and can learn an animal present at frame 0 into the background, creating ghost blobs after departure), offline analysis computes a per-pixel temporal median over up to 21 evenly spaced frames across the full clip. Global disturbance frames (> 40% changed pixels vs. median or adjacent step) are flagged and excluded from a refined median when at least three clean frames remain. Each eligible frame is brightness-drift compensated and scored against both the temporal median and a short-range frame delta (~4 frames) to capture motion even when an animal pauses for most of the clip.
3. **Coherence scoring and adaptive selection.** After Gaussian blur, thresholding and morphological opening (`MinFilter`/`MaxFilter`), fast row-run 8-connected components compute `score = A_max² / (A_sum × frame_area)`. Peaks above `min_score` (default `0.003`) are selected with timestamp-based non-maximum suppression (`min_separation_s = 2.0`), capped at `max_panels`, gated by `secondary_min_ratio` (`0.25` of primary peak), and sorted chronologically. Within ±3 frames of each peak, frames keeping at least half the peak score are checked at full resolution using split-sign Laplacian energy (no clipping across 8-bit edges) to pick the sharpest neighbor without breaking separation.
4. **Single-frame fallback.** For `no motion`, `global disturbance` or an internal scoring error (`analysis_error`), evaluate up to five sharpest clean frames inside the 20–80% duration window at full resolution and pick the sharpest. Very short clips with no frame in the window fall back to the decodable frame closest to the midpoint.
5. **Streaming full-resolution extraction and composition.** Extract only the selected and refinement-candidate frames from the same video stream using FFmpeg `select` into a streamed `P6` PPM pipe (no intermediate lossy files), verify consistent dimensions and exact frame count, and stack the winning full-resolution RGB panels vertically in Pillow with a plain black separator.
6. **Single-pass delivery encoding (`encode_scene_jpeg`).** Encode the stacked scene and optional footer strip together in one JPEG pass per quality step (`subsampling=0` for quality >= 90; standard 4:2:0 below 90 with 4×4 strip block verification alongside full scene checks) and measure the complete serialized MIME message via `message_bytes`.

## CLI usage (`ucon-trailcam-smtp video-jpeg`)

- **Standalone offline render and calibration:**
  ```sh
  ucon-trailcam-smtp video-jpeg --clip path/to/clip.mp4 --output path/to/out.jpg \
    --max-panels 2 --separator-px 4 [--footer --camera alias --capture-utc EPOCH --tz Europe/Berlin]
  ```
- **Schema-v2 queue ingest and configured SMTP delivery:**
  ```sh
  ucon-trailcam-smtp video-jpeg --clip path/to/clip.mp4 \
    --config config/config.toml --queue-db data/events.sqlite3 --output-dir media \
    --camera alias --capture-utc EPOCH [--battery 87] [--signal 2 --signal-observed-utc EPOCH] [--send]
  ```
  Without `--send`, the command validates the complete MIME plan without opening an SMTP connection.

## Calibration and acceptance

1. Assemble 20–30 genuine XG-23 / WT08 clips covering animals in daylight and night/IR, wind, empty scenes and exposure changes. Include motion near the beginning, middle and end. Record score distributions and tune `min_score`, `secondary_min_ratio`, `min_separation_s` and opening size.
2. Measure decode, analysis and extraction times on the target Ubuntu VM and confirm throughput keeps up with incoming clips.
3. Verify in a private TLS test inbox that each clip produces exactly one email with one `video-derived` JPEG, original panel dimensions, chronological order, no overlays, footer readability (when enabled), complete MIME size < 7 MiB and zero duplicate sends across restart.
4. Exercise analysis fallback, footer failure (fail-closed), transient SMTP backoff, oversize hold and uncertain SMTP resolution on an isolated Schema-v2 queue.
5. In a dedicated Revierwelt test device (port 5025), compare `max_panels = 2` vs. `3` in mobile and list views, verify footer icon/value legibility, and check animal detection and any image height/pixel limits.

## Open decisions

- Final `max_panels` (`2` vs. `3`) and tuned thresholds after genuine XG-23/WT08 and Revierwelt layout tests.
- Automatic UBox clip intake and polling integration in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phases 2–3.
- Target animal visibility rate (initial example: 90%) and maximum per-clip runtime budget on the target VM/LXC.
