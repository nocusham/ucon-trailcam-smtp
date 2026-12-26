# Ucon Trailcam SMTP

> **Private DL04 baseline.** The operator approved [`c0873ec95479`](https://github.com/nocusham/ucon-trailcam-smtp/commit/c0873ec954792557364d9f52273708dfc5b2e86b) for one DL04 with two single-image routes, subject to an [explicit Pillow 13.0.0 exception](docs/RELEASE_ROADMAP.md#dl04-schema-2-production-decision). The package check reported one OSV finding. Later changes on `main` are outside this approval. Keep the approved schema-2 installation separate from the [fresh schema-4 queue](deploy/README.md#dl04-migration) required by the current worker.

Ucon Trailcam SMTP is an experimental, self-hosted bridge for Ucon and UBox trail cameras. It sends verified SD originals from Ucon DL04 cameras and renders JPEGs from UBox video clips. The worker uses separate provider accounts for discovery and relay access. SQLite tracks events, retries and delivery receipts.

## Capabilities

- One verified download per photo with [named SMTP routes](docs/CONFIGURATION.md#camera-smtp), independent single-image or grouped delivery and optional per-route footers. Grouped delivery is implemented and has offline coverage. Live grouped acceptance remains open.
- Account camera and UID discovery for initial setup via [`ucon-trailcam-smtp devices`](docs/SERVICE.md#account-camera-discovery) (including `--provider {ucon,ubox}` from [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 1 and `--toml` schema-4 templates with `enabled = false`) without requiring `config.toml`, a queue database, relay sessions or SMTP. Verified offline and with operator live smoke tests against both a [Ucon DL04 account](docs/development/TEST_EVIDENCE.md#cli-camera-discovery-live-smoke-test-2026-12-23) and a separate [UBox account](docs/development/TEST_EVIDENCE.md#ubox-account-discovery-live-smoke-test-2026-12-23).
- An optional [image footer](docs/IMAGE_FOOTER.md) adds the camera alias, event battery, latest observed signal code and capture time below the full photo on email copies. It is off by default. Local originals stay unchanged.
- FFmpeg and Pillow [Revierwelt video-to-JPEG fallback](docs/REVIERWELT_VIDEO_TO_JPEG.md) via `ucon-trailcam-smtp video-jpeg` and per-camera `[cameras.video_jpeg]` settings (`max_panels = 2` default, `1–3` configurable, optional image footer, Schema-v4 queue reuse and full MIME size-budget stepdown), verified offline and live with genuine XEGA XG-23 and WOLFANG WT08 VFR HEVC clips ([#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33), [acceptance evidence](docs/development/TEST_EVIDENCE.md#revierwelt-video-to-jpeg-fallback-acceptance-2026-12-25)).
- Photo emails show the running version, camera name, capture time, image details and available battery and signal readings. Use the [time zone setting](docs/CONFIGURATION.md#photo-email-time-zone) to change the default `Europe/Berlin`.
- Persistent retries, camera telemetry and optional alerts, a configurable retention policy, and explicit export or delivery of historical photos.
- Manual operation or a generated User systemd or system service. The development installation supports backup, update, software rollback and uninstall as the installation owner.

The reference camera is **DEATTI DL04** (Ucon, historically **H4**), including read-only native capture-mode readback verified in [#34](https://github.com/nocusham/ucon-trailcam-smtp/issues/34). Both **XEGA XG-23** (`2447.0.19.24`) and **WOLFANG WT08** (`2420.0.19.24`) are enrolled on UBox and confirmed video-only (`uconmode=0`, no automatic still mode) in [#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32), with the [video-to-JPEG fallback](docs/REVIERWELT_VIDEO_TO_JPEG.md) verified in [#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33).

The [automatic UBox worker](docs/SERVICE.md#automatic-ubox-clips) passed offline tests and [three-camera live acceptance](docs/development/TEST_EVIDENCE.md#mixed-provider-3-camera-live-acceptance-2026-12-26) for [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65). Four DL04 photos and eight UBox clips produced 12 archive emails and 12 images on one shared Revierwelt device, with no duplicates across restarts. The image footers identified each camera.

Use a fresh schema-4 queue and system FFmpeg for clip processing. Historical export remains Ucon-only. [UBox research](docs/UBOX_RESEARCH.md) · [Architecture and implementation limits](docs/ARCHITECTURE.md)

## Requirements and status

**[Private installation from source](deploy/README.md#private-source-installation).** Build the application ZIP locally from a trusted Git checkout. The installer fetches the Python dependencies separately and leaves the worker stopped. The [current scope](docs/RELEASE_ROADMAP.md#private-dl04-source-builds) covers the DL04 on Linux x86-64.

Linux, an unprivileged account and Python 3.12 or later are required. The historical S1–S5.5 acceptance covers Ubuntu with Python 3.14.4 and an unprivileged Debian 13 x86-64 Proxmox LXC with Python 3.13.5. The application can also be installed as a normal user on Linux. Native KCP may need build tools where a compatible wheel is unavailable. [Validation evidence](docs/PRODUCTION_READINESS.md)

**DL04 downloads.** The worker and historical export use the [internal camera library](docs/INTERNAL_CAMERA_LIBRARY.md). An enabled camera requires `reader = "native"` and the IANA zone of its clock in `[cameras.download]`. The previous default and explicit SDK profiles require [manual migration](docs/CONFIGURATION.md#dl04-reader-selection). A new automatic download normally waits for the next successful cloud poll before mail. [Limits and rollback](docs/SERVICE.md#dl04-downloads-and-rollback)

**Live DL04 verification.** In the [pilot, 48-hour run and LXC reboot test](docs/development/TEST_EVIDENCE.md#dl04-schema-2-live-acceptance), 11 SD downloads produced 11 original photos in the STARTTLS archive and 11 copies with footers in Revierwelt. The operator confirmed both totals with no duplicates. Revierwelt receives the photo and metadata **unencrypted** over SMTP on port 5025.

**Earlier verification.** The [Phase G LXC acceptance](docs/development/TEST_EVIDENCE.md#phase-g-dl04-lxc-acceptance-2026-12-19-to-2026-12-22) on `2a3ecbbbf744` verified an independent STARTTLS alert test, 18 single-route deliveries (one STARTTLS and 17 Revierwelt), 74 hours of continuous operation, 24-hour retention cleanup and automatic User systemd recovery after an LXC reboot without duplicates. Earlier checks include the [SDK-free DL04 live check](docs/development/TEST_EVIDENCE.md#sdk-free-dl04-live-check), [step 9 acceptance](docs/development/TEST_EVIDENCE.md#step-9-acceptance) and [installation, migration and rollback checks](docs/development/TEST_EVIDENCE.md#sdk-removal).

Validate a private DL04 test file locally with `python -m tools.dl04_session --secrets-file <path>` (see [checkout diagnostics](tools/README.md)). Set up [automatic private capture](docs/development/DL04_MEASUREMENTS.md) before live DL04 tests. Use the account exclusively and finish all scripted access before a phone comparison.

**SMTP status.** Live DL04 runs confirmed delivery from the camera through the bridge to the Revierwelt portal over plain SMTP on the documented port 5025 (including 17 consecutive single-route deliveries in Phase G on `2a3ecbbbf744` and 11 footer-labelled deliveries in the DL04 schema-2 run on `c0873ec95479`). The forum-reported TLS endpoint on port 5465 failed certificate verification. The default limit for a complete SMTP message is **10 MiB (10,485,760 bytes)**. Set `max_message_bytes` in `[[cameras.smtp_routes]]` or the standalone queue sender's `--max-message-bytes` to override it. A smaller server-advertised `SIZE` also applies. [Revierwelt live test](docs/development/TEST_EVIDENCE.md#revierwelt-dl04-live-delivery-2026-12-12) · [Phase G LXC evidence](docs/development/TEST_EVIDENCE.md#phase-g-dl04-lxc-acceptance-2026-12-19-to-2026-12-22) · [Schema-2 live evidence](docs/development/TEST_EVIDENCE.md#dl04-schema-2-live-acceptance) · [SMTP size policy](docs/RELEASE_ROADMAP.md#default-smtp-message-size)

## Documentation

| Task | Guide |
| --- | --- |
| Build or inspect a disposable development installation, backup, update or uninstall | [Deployment and maintenance](deploy/README.md) |
| Configure cameras, credentials, SMTP, footers, video fallback, logging and retention | [Configuration](docs/CONFIGURATION.md) · [Credentials](docs/CREDENTIALS.md) · [Image footer](docs/IMAGE_FOOTER.md) · [Video-to-JPEG fallback](docs/REVIERWELT_VIDEO_TO_JPEG.md) |
| Understand the worker, historical delivery, alerts and systemd behavior | [Service](docs/SERVICE.md) · [Alerts](docs/ALERTS.md) · [Debian LXC](docs/LXC.md) |
| Review source boundaries, SQLite state and development tests | [Architecture](docs/ARCHITECTURE.md) · [Repository layout](docs/REPOSITORY_LAYOUT.md) · [Tests](tests/README.md) |
| Review the completed SDK replacement and UBox research | [Internal camera library](docs/INTERNAL_CAMERA_LIBRARY.md) · [UBox research](docs/UBOX_RESEARCH.md) · [Archived milestone probes & XG-23 notices](archive/README.md) · [XG-23 offline tests](archive/research/xg23/README.md) |
| Review project progress and evidence | [Release roadmap](docs/RELEASE_ROADMAP.md) · [Readiness](docs/PRODUCTION_READINESS.md) · [Verification evidence](docs/development/TEST_EVIDENCE.md) |

Use private configuration and backup locations and certificate-verified SMTP. An SMTP acceptance receipt records the server accepting a message. Confirmed inbox delivery needs separate evidence. Preserve in-flight receipts when investigating failures. [Credentials and data handling](docs/CREDENTIALS.md) · [Delivery and interruption limits](docs/SERVICE.md)

## License

Project code is available under the [MIT License](LICENSE). The [DL04 wire codec](src/ucon_trailcam_smtp/camera/_p4p.py) retains the upstream MIT notice and disclaimer. KCP 0.1.6 remains a separate dependency. The development ZIP contains no third-party wheels. [Dependency review](docs/development/DEPENDENCY_REVIEW.md) · [Release decisions](docs/RELEASE_ROADMAP.md#phase-d-implementation-decision)
