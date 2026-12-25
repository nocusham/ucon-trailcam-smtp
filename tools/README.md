# Checkout diagnostics

Run these developer tools from the matching repository root in a dedicated test environment. The help commands are safe to inspect without connecting. The current probes use the internal reader. A new live run requires separate authorization.

```sh
python -m tools.probe --help
python -m tools.cloud_probe --help
python -m tools.dl04_session --help
python -m tools.dl04_record --help
python -m tools.ubox_probe --help
python -m tools.smtp_probe --help
```

**Before live DL04 tests**, follow the [capture setup and DNS check](../docs/development/DL04_MEASUREMENTS.md). The live DL04 session probe starts an isolated recorder (`tools.dl04_record`, using [capture requirements](requirements-capture.txt)). For other network tests arrange [private capture](../docs/INTERNAL_CAMERA_LIBRARY.md#required-private-captures) separately. Keep successful and failed runs outside the checkout. Never attach raw traffic to an issue or pull request.

`tools.probe` and `probe.py` invoke `tools.dl04_session`. The former SDK-specific options have been removed. The [DL04 session probe](dl04_session.py) runs only as a checkout module and includes read-only capture-mode readback ([#34](https://github.com/nocusham/ucon-trailcam-smtp/issues/34)). Its default action validates an explicit private test file locally. Only `--live` can authenticate and wake the camera. Omit the relay override for automatic selection. Use the [diagnostic modes](../docs/development/DL04_READ_SESSION.md#relay-selection) for a directory-only check or comparison with an existing private reference. Treat remote closure as unconfirmed.

Completed DL04 step 4–9 milestone probes (`dl04_field`, `dl04_card`, `dl04_capture`, `dl04_inventory`, `dl04_original`, `dl04_series`, `dl04_acks`, `dl04_service`, `dl04_worker`, `dl04_endurance`, `dl04_trial_guard`, `dl04_delivery`) and the S5.6 UBIA evaluator (`s56_ubia`) have been moved to [archive/](../archive/README.md). Earlier SDK-backed paired comparisons remain in [the earlier checkout](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc).

The root wrappers `python probe.py`, `python cloud_probe.py` and `python smtp_probe.py` expose the same arguments and helper imports as their corresponding modules. `tests.test_cli_help` compares their normalized usage and help body. Use module invocation from the checkout root for the `tools` implementations. These tools are outside the installed application wheel.

The [UBox read-only probe](ubox_probe.py) supports `--watch-activity` (passive cloud-only `latest_active_utc` polling), `--check-push-notifications` (opt-in cloud-only check of `push/get_notifications`), and bounded read-only P4P/KCP sessions (quorum directory with per-slot IPv4 flags/ports, multi-relay wake waiting for `0x00421202` byte-56 status `2` with `--wake-rounds`, 16 s binding, `0x00421206` login info, `0x03c1` settings, SD listing and opt-in verified downloads). Without `--live`, it validates the private `--secrets-file` offline only.

Cloud and camera diagnostics can authenticate or open a Relay when used beyond help. The SMTP probe can send real mail when explicitly requested. Use separate credentials and state only in an approved test. One-shot and watch cloud diagnostics acquire the shared queue lock before writing their test database. Keep their test queue separate from the service. [Service workflows](../docs/SERVICE.md)
