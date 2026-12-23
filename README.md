# Ucon Trailcam SMTP

> **Private DL04 baseline approved · `main` continues development.** Private DL04 single-route operation from local source builds on Linux x86-64 is approved for [`2a3ecbbbf744`](https://github.com/nocusham/ucon-trailcam-smtp/commit/2a3ecbbbf7441afd36bb692e47be585af28f314f) under [Phase G](docs/RELEASE_ROADMAP.md#phase-g-publication-and-production-decision). Newer changes on `main` (schema-2 named routes, live image-footer operation and the live-smoke-tested `devices` setup command) remain outside that single-route baseline approval. [Migration boundary](deploy/README.md#dl04-migration) · [Release roadmap](docs/RELEASE_ROADMAP.md)

Ucon Trailcam SMTP is an experimental, self-hosted bridge that sends original SD-card photos from Ucon 4G trail cameras by email. It polls the Ucon/UBIA cloud for events, matches photo events to SD-card entries, downloads the original JPEG through a relay, and submits it to the configured SMTP server. SQLite tracks events, retries and delivery receipts. Ucon/UBIA remains required for account authentication, event discovery and relay connectivity.

## Capabilities

- One verified download per photo with [named SMTP routes](docs/CONFIGURATION.md#camera-smtp), independent single-image or grouped delivery and optional per-route footers. Start with a new schema-2 queue. Grouped delivery is implemented and has offline coverage. Live grouped acceptance remains open.
- Account camera and UID discovery for initial setup via [`ucon-trailcam-smtp devices`](docs/SERVICE.md#account-camera-discovery) (including `--provider {ucon,ubox}` from [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65) Phase 1 and `--toml` schema-2 templates with `enabled = false`) without requiring `config.toml`, a queue database, relay sessions or SMTP. Verified offline and with operator live smoke tests against both a [Ucon DL04 account](docs/development/TEST_EVIDENCE.md#cli-camera-discovery-live-smoke-test-2026-12-23) and a separate [UBox account](docs/development/TEST_EVIDENCE.md#ubox-account-discovery-live-smoke-test-2026-12-23) (XEGA XG-23 + WOLFANG WT08; UBox worker support follows in #65 Phase 2 / #32).
- An optional [image footer](docs/IMAGE_FOOTER.md) adds the camera alias, event battery, latest observed signal code and capture time below the full photo on email copies. It is off by default. Local originals stay unchanged.
- Photo emails show the running version, camera name, capture time, image details and available battery and signal readings. Use the [time zone setting](docs/CONFIGURATION.md#photo-email-time-zone) to change the default `Europe/Berlin`.
- Persistent retries, camera telemetry and optional alerts, a configurable retention policy, and explicit export or delivery of historical photos.
- Manual operation or a generated User systemd or system service. The development installation supports backup, update, software rollback and uninstall as the installation owner.

The reference camera is **DEATTI DL04** (Ucon account; the historical label **H4** refers to the same test camera). Standalone XEGA XG-23 research verified UBox SD listing, MP4 retrieval and companion-JPEG retrieval; both the XEGA XG-23 and WOLFANG WT08 are currently enrolled on UBox. Full multi-provider support for **both Ucon and UBox accounts** in the internal SDK-free camera library is tracked in [#65](https://github.com/nocusham/ucon-trailcam-smtp/issues/65), alongside XG-23/WT08 capture and event intake ([#32](https://github.com/nocusham/ucon-trailcam-smtp/issues/32)) and the Revierwelt video-to-JPEG fallback ([#33](https://github.com/nocusham/ucon-trailcam-smtp/issues/33)). Known limits include cloud event completeness, relay interoperability and provider-specific SMTP behavior. [XG-23 compatibility review](docs/development/XG23_UBOX_COMPATIBILITY.md) · [Architecture and implementation limits](docs/ARCHITECTURE.md)

## Requirements and status

**[Private installation from source](deploy/README.md#private-source-installation).** Build the application ZIP locally from a trusted Git checkout. The installer fetches the Python dependencies separately and leaves the worker stopped. The [current scope](docs/RELEASE_ROADMAP.md#private-dl04-source-builds) covers the DL04 on Linux x86-64.

Linux, an unprivileged account and Python 3.12 or later are required. The historical S1–S5.5 acceptance covers Ubuntu with Python 3.14.4 and an unprivileged Debian 13 x86-64 Proxmox LXC with Python 3.13.5. The application can also be installed as a normal user on Linux. Native KCP may need build tools where a compatible wheel is unavailable. [Validation evidence](docs/PRODUCTION_READINESS.md)

**DL04 downloads.** The worker and historical export use the [internal camera library](docs/INTERNAL_CAMERA_LIBRARY.md). An enabled camera requires `reader = "native"` and the IANA zone of its clock in `[cameras.download]`. The previous default and explicit SDK profiles require [manual migration](docs/CONFIGURATION.md#dl04-reader-selection). A new automatic download normally waits for the next successful cloud poll before mail. [Limits and rollback](docs/SERVICE.md#dl04-downloads-and-rollback)

**Verification.** The [Phase G LXC acceptance](docs/development/TEST_EVIDENCE.md#phase-g-dl04-lxc-acceptance-2026-12-19-to-2026-12-22) on `2a3ecbbbf744` verified an independent STARTTLS alert test, one STARTTLS DL04 delivery with idle restart, 74 hours of continuous single-route Revierwelt operation (18/18 accepted originals, 24-hour retention cleanup, 0 download failures) and automatic User systemd recovery after an LXC reboot without duplicates. Earlier checks include the [SDK-free DL04 live check](docs/development/TEST_EVIDENCE.md#sdk-free-dl04-live-check), [step 9 acceptance](docs/development/TEST_EVIDENCE.md#step-9-acceptance) and [installation, migration and rollback checks](docs/development/TEST_EVIDENCE.md#sdk-removal).

Rehearse locally with `python -m tools.dl04_field --rehearse` after [setup](docs/development/DL04_READ_SESSION.md#rehearse-without-equipment). Set up [automatic private capture](docs/development/DL04_MEASUREMENTS.md) before live DL04 tests. Use the account exclusively and finish all scripted access before a phone comparison.

**SMTP status.** Live DL04 runs confirmed delivery from the camera through the bridge to the Revierwelt portal over plain SMTP on the documented port 5025 (including 17 consecutive SDK-free deliveries in Phase G on `2a3ecbbbf744`). The forum-reported TLS endpoint on port 5465 failed certificate verification. The default limit for a complete SMTP message is **10 MiB (10,485,760 bytes)**. Set `max_message_bytes` in `[[cameras.smtp_routes]]` or the standalone queue sender's `--max-message-bytes` to override it. A smaller server-advertised `SIZE` also applies. [Revierwelt live test](docs/development/TEST_EVIDENCE.md#revierwelt-dl04-live-delivery-2026-12-12) · [Phase G LXC evidence](docs/development/TEST_EVIDENCE.md#phase-g-dl04-lxc-acceptance-2026-12-19-to-2026-12-22) · [SMTP size policy](docs/RELEASE_ROADMAP.md#default-smtp-message-size)

## Documentation

| Task | Guide |
| --- | --- |
| Build or inspect a disposable development installation, backup, update or uninstall | [Deployment and maintenance](deploy/README.md) |
| Configure cameras, credentials, SMTP, logging and retention | [Configuration](docs/CONFIGURATION.md) · [Credentials](docs/CREDENTIALS.md) |
| Understand the worker, historical delivery, alerts and systemd behavior | [Service](docs/SERVICE.md) · [Alerts](docs/ALERTS.md) · [Debian LXC](docs/LXC.md) |
| Review source boundaries, SQLite state and development tests | [Architecture](docs/ARCHITECTURE.md) · [Repository layout](docs/REPOSITORY_LAYOUT.md) · [Tests](tests/README.md) |
| Review the completed SDK replacement | [Internal camera library plan](docs/INTERNAL_CAMERA_LIBRARY.md) · [XG-23 offline tests and third-party notices](research/xg23/README.md) |
| Review project progress and evidence | [Release roadmap](docs/RELEASE_ROADMAP.md) · [Readiness](docs/PRODUCTION_READINESS.md) · [Verification evidence](docs/development/TEST_EVIDENCE.md) |

Use private configuration and backup locations and certificate-verified SMTP. An SMTP acceptance receipt records the server accepting a message. Confirmed inbox delivery needs separate evidence. Preserve in-flight receipts when investigating failures. [Credentials and data handling](docs/CREDENTIALS.md) · [Delivery and interruption limits](docs/SERVICE.md)

## License

Project code is available under the [MIT License](LICENSE). The [DL04 wire codec](src/ucon_trailcam_smtp/camera/_p4p.py) retains the upstream MIT notice and disclaimer. KCP 0.1.6 remains a separate dependency. The development ZIP contains no third-party wheels. [Dependency review](docs/development/DEPENDENCY_REVIEW.md) · [Release decisions](docs/RELEASE_ROADMAP.md#phase-d-implementation-decision)
