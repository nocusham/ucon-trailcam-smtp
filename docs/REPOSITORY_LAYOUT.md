# Repository layout

| Path | Purpose |
| --- | --- |
| `src/ucon_trailcam_smtp/` | Installable runtime namespace and console entry point `ucon-trailcam-smtp`. [Runtime architecture](ARCHITECTURE.md) |
| `tools/` and diagnostic root wrappers | Checkout-only camera, cloud and SMTP diagnostics. [Tool entry points](../tools/README.md) |
| `deploy/`, `install.sh`, `update.sh`, `uninstall.sh` | Build, package, offline maintenance and unit rendering. These commands use the matching source checkout. [Deployment](../deploy/README.md) |
| `tests/` | Isolated unittest coverage for runtime, packaging, guards and maintenance. [Test entry points](../tests/README.md) |
| `archive/` | Completed milestone probes, historical tests, and archived [XG-23 offline tests](../archive/research/xg23/README.md) with preserved third-party notices. Excluded from runtime imports, packaging, and mandatory tests. [Archive index](../archive/README.md) |
| `config/` | Public configuration and credentials templates. Local runtime configuration belongs in the installation or private checkout. [Reference](CONFIGURATION.md) |
| `docs/` | Current design, operation, planning and release evidence. |
| `docs/development/` | Historical development and acceptance evidence, plus internal assignments. [Evidence index](development/TEST_EVIDENCE.md) |

## Entry points and package boundaries

`pyproject.toml` uses a `src` layout. The runtime package does not import checkout diagnostics, tests, deployment modules or `archive/`. Active checkout tools and tests also never import `archive/`. The installed `ucon-trailcam-smtp` entry point (and `trailcam_service.py` wrapper) exposes the worker alongside the `devices` (`--provider ucon|ubox`), `history`, `resolve` and `video-jpeg` subcommands. Nine root-level Python wrappers use `_checkout.py` to bootstrap `src`. The `probe.py` wrapper exposes the recorded DL04 readiness probe. The previous SDK commands and helpers are available only in the [historical checkout](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc).

The wheel ships the runtime, metadata, entry point and project license, and excludes `archive/`. The development ZIP adds public templates, selected deployment helpers, the reference requirements and an integrity manifest, also excluding `archive/`. The installation and maintenance scripts run from the matching trusted checkout. [Bundle contents and build workflow](../deploy/README.md#development-bundle)

## Documentation ownership

Use technical English for public current docs. German owner assignments and review reports can retain their language. Report captured evidence with its date, commit, platform and source. Keep an authoritative copy of status in the [roadmap](RELEASE_ROADMAP.md) and historical measurements in the [evidence index](development/TEST_EVIDENCE.md). Operational commands belong in the service or deployment guide, with historical commands retained alongside their original investigation.
