# Changelog

## Unreleased

### Added

- A namespaced runtime wheel, a development bundle and an installed `ucon-trailcam-smtp` entry point. Existing checkout wrappers keep their CLI roles.
- Private installation layout, User systemd and system service rendering, verified state and program backups, prepare/apply update, code rollback, managed rotation and both uninstall modes.
- Configurable SMTP pacing, original retries, telemetry, optional alerts, retention and an explicit historical export and delivery workflow.

### Changed

- Deployment uses a single owner-selected, unprivileged Linux installation. Current configuration and credential paths are documented separately from checkout paths.
- Automatic processing and local retention use distinct evidence and age rules. Historical acceptance has its own delivery receipts.

### Fixed

- Synthetic retention fixtures now work under a restrictive or group-writable umask without weakening runtime ownership checks.
- Retry logging reports persisted allowlisted outcomes after the muted SDK relay exits.

### Removed

- Fixed-path privileged deployment and pointer-based release switching from the superseded prototype. Historical checkpoints remain available in the [evidence index](docs/development/TEST_EVIDENCE.md).

### Security

- Added file ownership and archive checks, secret-safe diagnostics and conservative handling of unknown image SMTP outcomes.
- Phase A identified unresolved security and recovery concerns, including the Pillow pin. Track their disposition in the [release roadmap](docs/RELEASE_ROADMAP.md).

### Documentation

- Established phases A–G in the release roadmap and consolidated the configuration, service and deployment references in the approved Phase B documentation. Archived the prior decisions and verification scope.

### Tests

- Owner evidence records S1–S5.5 acceptance. The independent Phase A regression ran 484 tests on Python 3.13.5 and 3.14.4. The scopes and provenance of the results are in [verification and production readiness](docs/PRODUCTION_READINESS.md).
