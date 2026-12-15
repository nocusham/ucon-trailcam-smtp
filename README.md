# Ucon Trailcam SMTP

> **Development use.** The S5.6 single-original live check passed for the recorded DL04 candidate. Production activation requires explicit approval. [Release roadmap](docs/RELEASE_ROADMAP.md)

Ucon Trailcam SMTP is an experimental, self-hosted bridge that sends original SD-card photos from Ucon 4G trail cameras by email. It polls the Ucon/UBIA cloud for events, matches photo events to SD-card entries, downloads the original JPEG through a relay, and submits it to the configured SMTP server. SQLite tracks events, retries and delivery receipts. Ucon/UBIA remains required for account authentication, event discovery and relay connectivity.

## Capabilities

- Camera-specific SMTP routing with single-image or grouped delivery. Grouped delivery is implemented and has offline coverage. Live grouped acceptance remains open.
- Photo emails show the running version, camera name, capture time, image details and available battery and signal readings. Use the [time zone setting](docs/CONFIGURATION.md#photo-email-time-zone) to change the default `Europe/Berlin`.
- Persistent retries, camera telemetry and optional alerts, a configurable retention policy, and explicit export or delivery of historical photos.
- Manual operation or a generated User systemd or system service. The development installation supports backup, update, software rollback and uninstall as the installation owner.

The reference camera is **DEATTI DL04**. The historical label **H4** refers to the same test camera. Standalone XEGA XG-23 research verified UBox SD listing, MP4 retrieval and companion-JPEG retrieval. Automatic still capture and SMTP integration remain open for the XG-23. Known limits include cloud event completeness, relay interoperability and provider-specific SMTP behavior. [XG-23 compatibility review](docs/development/XG23_UBOX_COMPATIBILITY.md) · [Architecture and implementation limits](docs/ARCHITECTURE.md)

## Requirements and status

Linux, an unprivileged account and Python 3.12 or later are required. The historical S1–S5.5 acceptance covers Ubuntu with Python 3.14.4 and an unprivileged Debian 13 x86-64 Proxmox LXC with Python 3.13.5. The application can also be installed as a normal user on Linux. Native KCP may need build tools where a compatible wheel is unavailable. [Validation evidence](docs/PRODUCTION_READINESS.md)

**Development status.** The [SDK replacement plan](docs/RELEASE_ROADMAP.md#phase-d-implementation-decision) starts with private DL04 use. The [independent probe](docs/development/DL04_READ_SESSION.md) verified [automatic relay selection and reconnect](docs/development/TEST_EVIDENCE.md#dl04-field-comparison-2026-12-13) after five minutes. In a [live SD comparison](docs/development/TEST_EVIDENCE.md#dl04-paired-sd-inventory-2026-12-13), the independent reader and the [checkout SDK adapter](docs/development/DL04_SD_INVENTORY.md) returned the same 265 records. All 256 selected stills matched the card index. Eight other entries differed only in the status byte.

In [four recorded pairs](docs/development/TEST_EVIDENCE.md#recorded-dl04-reader-order-series), each reader reproduced the [same motion-triggered original](docs/development/TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13) byte for byte in both test orders. The independent reader saw more repeated KCP traffic in each pair. Neither reader delivered duplicate image blocks. Long-term reliability and remote relay release remain open. [Feedback timing](docs/development/TEST_EVIDENCE.md#dl04-kcp-feedback-timing) places all repeat copies after the first observed host feedback.

**DL04 downloads.** The worker and historical export share a [per-camera reader setting](docs/CONFIGURATION.md#dl04-reader-selection). Existing profiles use the pinned SDK. The opt-in native reader handles the observed final-page-only total and requires the camera's time zone. For either reader, a new automatic download normally waits for the next successful cloud poll before mail. See [limits and rollback](docs/SERVICE.md#dl04-downloads-and-rollback) and the [isolated recorded check](docs/development/DL04_SERVICE.md).

Rehearse locally with `python -m tools.dl04_field --rehearse` after [setup](docs/development/DL04_READ_SESSION.md#rehearse-without-equipment). Set up [automatic private capture](docs/development/DL04_MEASUREMENTS.md) before live DL04 tests. Use the account exclusively and finish all scripted access before a phone comparison.

The [step 8 regression](docs/development/TEST_EVIDENCE.md#dl04-service-integration) passed 901 application tests on each of Python 3.12.16, 3.13.5 and 3.14.4. The SDK-free subset passed 272 checks per interpreter. The [separate XG-23 suite](research/xg23/README.md) passed 25 tests each. [Verification scope](docs/PRODUCTION_READINESS.md#verification-scope)

**SMTP status.** A live DL04 test confirmed delivery from the camera through the bridge to the Revierwelt portal over plain SMTP on the documented port 5025. The forum-reported TLS endpoint on port 5465 failed certificate verification. The default limit for a complete SMTP message is **10 MiB (10,485,760 bytes)**. Set `[cameras.smtp].max_message_bytes` or the standalone queue sender's `--max-message-bytes` to override it. A smaller server-advertised `SIZE` also applies. [Revierwelt live test](docs/development/TEST_EVIDENCE.md#revierwelt-dl04-live-delivery-2026-12-12) · [SMTP size policy](docs/RELEASE_ROADMAP.md#default-smtp-message-size)

## Documentation

| Task | Guide |
| --- | --- |
| Build or inspect a disposable development installation, backup, update or uninstall | [Deployment and maintenance](deploy/README.md) |
| Configure cameras, credentials, SMTP, logging and retention | [Configuration](docs/CONFIGURATION.md) · [Credentials](docs/CREDENTIALS.md) |
| Understand the worker, historical delivery, alerts and systemd behavior | [Service](docs/SERVICE.md) · [Alerts](docs/ALERTS.md) · [Debian LXC](docs/LXC.md) |
| Review source boundaries, SQLite state and development tests | [Architecture](docs/ARCHITECTURE.md) · [Repository layout](docs/REPOSITORY_LAYOUT.md) · [Tests](tests/README.md) |
| Follow the staged SDK replacement | [Internal camera library plan](docs/INTERNAL_CAMERA_LIBRARY.md) · [XG-23 offline tests and third-party notices](research/xg23/README.md) |
| Review project progress and evidence | [Release roadmap](docs/RELEASE_ROADMAP.md) · [Readiness](docs/PRODUCTION_READINESS.md) · [Verification evidence](docs/development/TEST_EVIDENCE.md) |

Use private configuration and backup locations and certificate-verified SMTP. An SMTP acceptance receipt records the server accepting a message. Confirmed inbox delivery needs separate evidence. Preserve in-flight receipts when investigating failures. [Credentials and data handling](docs/CREDENTIALS.md) · [Delivery and interruption limits](docs/SERVICE.md)

## License

Project code is available under the [MIT License](LICENSE). The separate [P4P camera SDK](https://github.com/ArtemKiyashko/p4p_camera_sdk) remains a required runtime dependency. Phase D will clarify SDK rights, applicable notices and distribution scope before release. The development bundle contains no third-party wheels. [Release roadmap](docs/RELEASE_ROADMAP.md)
