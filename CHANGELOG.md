# Changelog

## Unreleased

### Added

- A namespaced runtime wheel, a development bundle and an installed `ucon-trailcam-smtp` entry point. Existing checkout wrappers keep their CLI roles.
- Private installation layout, User systemd and system service rendering, verified state and program backups, prepare/apply update, code rollback, managed rotation and both uninstall modes.
- Configurable SMTP pacing, original retries, telemetry, optional alerts, retention and an explicit historical export and delivery workflow.
- Offline resolution of automatic SMTP attempts by Message-ID, an SMTP size-hold state and a startup interlock with a verified recovery command for interrupted program replacement.

### Changed

- Deployment uses a single owner-selected, unprivileged Linux installation. Current configuration and credential paths are documented separately from checkout paths.
- Automatic processing and local retention use distinct evidence and age rules. Historical acceptance has its own delivery receipts.
- Automatic, historical and standalone queue image delivery default to a 10 MiB (10,485,760-byte) limit for the complete serialized SMTP message. Camera routes and the standalone queue sender accept explicit overrides. A smaller advertised SMTP `SIZE` also applies. [SMTP size policy](docs/RELEASE_ROADMAP.md#default-smtp-message-size)

### Fixed

- Synthetic retention fixtures now work under a restrictive or group-writable umask without weakening runtime ownership checks.
- Retry logging reports persisted allowlisted outcomes after the muted SDK relay exits.
- Grouped SMTP splits messages at the route limit. When the serialized message for an individual original exceeds the limit, the queue preserves the original and can proceed with later events.

### Removed

- Fixed-path privileged deployment and pointer-based release switching from the superseded prototype. Historical checkpoints remain available in the [evidence index](docs/development/TEST_EVIDENCE.md).

### Security

- Added file ownership and archive checks, secret-safe diagnostics and conservative handling of unknown image SMTP outcomes.
- Phase A updated Pillow to 13.0.0, narrowed the image decoders used by each entry point and enforced verified TLS for private SMTP credentials. [Phase A findings](docs/RELEASE_ROADMAP.md#phase-a-findings)

### Documentation

- Established phases A–G in the release roadmap and consolidated the configuration, service and deployment references in the approved Phase B documentation. Archived the prior decisions and verification scope.

### Tests

- Owner evidence records S1–S5.5 acceptance. The independent Phase A regression ran 484 tests on Python 3.13.5 and 3.14.4. The scopes and provenance of the results are in [verification and production readiness](docs/PRODUCTION_READINESS.md).
- The Phase A corrections merged in PR #2 passed 516/516 tests on each interpreter, along with package, disposable installation and controlled recovery checks. [Phase A evidence](docs/development/TEST_EVIDENCE.md#phase-a-offline-remediation)
- Phase C verified the startup interlock and recovery in a Debian 13 LXC User systemd manager. The standalone Revierwelt probe confirmed SMTP acceptance and portal import for test JPEGs. Server identity verification on port 5465 remains open. [Phase C evidence](docs/development/TEST_EVIDENCE.md#debian-lxc-user-systemd) · [SMTP import evidence](docs/development/TEST_EVIDENCE.md#revierwelt-smtp-import-2026-12-02)
- Offline SMTP tests cover the exact serialized 10 MiB boundary, route and CLI overrides, a smaller advertised server limit, size holds and grouped and historical sending. [Offline verification](docs/RELEASE_ROADMAP.md#default-smtp-message-size)
