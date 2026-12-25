# Archived milestone probes and historical tests

This directory preserves completed milestone probes, one-off verification helpers, and historical research tests moved out of the active workspace under [#58](https://github.com/nocusham/ucon-trailcam-smtp/issues/58).

**Strict isolation boundaries:**

- Nothing under `archive/` is imported by the production runtime (`src/ucon_trailcam_smtp/`), active checkout diagnostics (`tools/`), or deployment scripts (`deploy/`).
- Nothing under `archive/` enters the built Python wheel (`pyproject.toml` / `deploy/check_wheel.py`) or the local development release ZIP (`deploy/release_bundle.py`).
- Files under `archive/` are excluded from mandatory regression test discovery (`python -B -m unittest discover -s tests -t .` and `deploy/check-package.sh`).
- All existing third-party license and provenance notices are preserved intact, including those in [archive/research/xg23/README.md](research/xg23/README.md#provenance-and-privacy) and its vendored notice files under `archive/research/xg23/vendor/`.

## Contents

| Path | Historical purpose | Status |
| --- | --- | --- |
| [research/xg23/](research/xg23/README.md) | Early December 2026 standalone XEGA XG-23 offline KCP/SD prototype and 25 synthetic tests (step 1 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41)). | Superseded by `src/ucon_trailcam_smtp/camera/` and `tools/ubox_probe.py`. Preserved with all MIT/provenance notices intact. |
| `tools/s56_ubia.py` and `tests/test_s56_ubia.py` | S5.6 UBIA cloud-poll observation evaluator and its offline tests. | Milestone complete; installed synthetic smoke verification remains active in [`tests/s56_installed_check.py`](../tests/s56_installed_check.py). |
| `deploy/audit_runtime.py` and `tests/test_runtime_audit.py` | Phase A one-off AST diff helper comparing the refactored runtime against legacy prototype commit `163f46ba2e35`. | Milestone complete. |
| `tools/dl04_*.py` and `tests/test_dl04_*.py` (`dl04_fixture.py`, `dl04_namespace.py`) | Completed DL04 steps 4–9 field, SD-card, PCAP-timing, inventory, original comparison, series, service, worker, ACK-feedback, and endurance trial probes plus their unit tests. | Superseded by the native runtime (`src/ucon_trailcam_smtp/camera/`), core DL04 runtime tests in `tests/`, and the active read-only readiness probe in [`tools/dl04_session.py`](../tools/dl04_session.py) / [`tools/dl04_record.py`](../tools/dl04_record.py). |

Historical acceptance evidence and step-by-step reports remain documented under [docs/development/TEST_EVIDENCE.md](../docs/development/TEST_EVIDENCE.md) and [docs/INTERNAL_CAMERA_LIBRARY.md](../docs/INTERNAL_CAMERA_LIBRARY.md).
