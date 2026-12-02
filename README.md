# Ucon Trailcam SMTP

> **Offline development only.** Live operation requires successful S5.6 validation and explicit production approval. Both are pending. [Release roadmap](docs/RELEASE_ROADMAP.md)

Ucon Trailcam SMTP is an experimental, self-hosted bridge that sends original SD-card photos from Ucon 4G trail cameras by email. It polls the Ucon/UBIA cloud for events, matches photo events to SD-card entries, downloads the original JPEG through a relay, and submits it to the configured SMTP server. SQLite tracks events, retries and delivery receipts. Ucon/UBIA remains required for account authentication, event discovery and relay connectivity.

## Capabilities

- Camera-specific SMTP routing with single-image or grouped delivery. Grouped delivery is implemented and has offline coverage. Live grouped acceptance remains open.
- Persistent retries, camera telemetry and optional alerts, a configurable retention policy, and explicit export or delivery of historical photos.
- Manual operation or a generated User systemd or system service. The development installation supports backup, update, software rollback and uninstall as the installation owner.

The reference camera is **DEATTI DL04**. The historical label **H4** refers to the same test camera. Other model and provider coverage is still [research](docs/UBOX_RESEARCH.md). Known limits include cloud event completeness, relay interoperability and provider-specific SMTP behavior. [Architecture and implementation limits](docs/ARCHITECTURE.md)

## Requirements and status

Linux, an unprivileged account and Python 3.12 or later are required. The historical S1–S5.5 acceptance covers Ubuntu with Python 3.14.4 and an unprivileged Debian 13 x86-64 Proxmox LXC with Python 3.13.5. The application can also be installed as a normal user on Linux. Native KCP may need build tools where a compatible wheel is unavailable. [Validation evidence](docs/PRODUCTION_READINESS.md)

**Development status.** The offline-verified Phase A corrections are on `main`. The Debian 13 regression passed 516 tests on each of Python 3.13.5 and 3.14.4. The historical systemd and lingering lifecycle checks used local probes. Phase C covers the current operator workflow. S5.6 and production approval remain open. [Phase A merge](https://github.com/nocusham/ucon-trailcam-smtp/pull/2) · [Release roadmap and protected reference run](docs/RELEASE_ROADMAP.md)

## Documentation

| Task | Guide |
| --- | --- |
| Build or inspect a disposable development installation, backup, update or uninstall | [Deployment and maintenance](deploy/README.md) |
| Configure cameras, credentials, SMTP, logging and retention | [Configuration](docs/CONFIGURATION.md) · [Credentials](docs/CREDENTIALS.md) |
| Understand the worker, historical delivery, alerts and systemd behavior | [Service](docs/SERVICE.md) · [Alerts](docs/ALERTS.md) · [Debian LXC](docs/LXC.md) |
| Review source boundaries, SQLite state and development tests | [Architecture](docs/ARCHITECTURE.md) · [Repository layout](docs/REPOSITORY_LAYOUT.md) · [Tests](tests/README.md) |
| Review project progress and evidence | [Release roadmap](docs/RELEASE_ROADMAP.md) · [Readiness](docs/PRODUCTION_READINESS.md) · [Verification evidence](docs/development/TEST_EVIDENCE.md) |

Use private configuration and backup locations and certificate-verified SMTP. An SMTP acceptance receipt records the server accepting a message. Confirmed inbox delivery needs separate evidence. Preserve in-flight receipts when investigating failures. [Credentials and data handling](docs/CREDENTIALS.md) · [Delivery and interruption limits](docs/SERVICE.md)

## License

Project code is available under the [MIT License](LICENSE). The separate [P4P camera SDK](https://github.com/ArtemKiyashko/p4p_camera_sdk) remains a required runtime dependency. Phase D will clarify SDK rights, applicable notices and distribution scope before release. The development bundle contains no third-party wheels. [Release roadmap](docs/RELEASE_ROADMAP.md)
