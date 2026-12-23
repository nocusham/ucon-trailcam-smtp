# Checkout diagnostics

Run these developer tools from the matching repository root in a dedicated test environment. The help commands are safe to inspect without connecting. The current probes use the internal reader. A new live run requires separate authorization.

```sh
python -m tools.probe --help
python -m tools.cloud_probe --help
python -m tools.dl04_session --help
python -m tools.dl04_field --help
python -m tools.dl04_inventory --help
python -m tools.dl04_original --help
python -m tools.dl04_record --help
python -m tools.dl04_series --help
python -m tools.dl04_acks --help
python -m tools.dl04_service --help
python -m tools.dl04_worker --help
python -m tools.dl04_endurance --help
python -m tools.ubox_probe --help
python -m tools.smtp_probe --help
```

**Before live DL04 tests**, follow the [capture setup and DNS check](../docs/development/DL04_MEASUREMENTS.md). The live DL04 probes start an isolated recorder. The [delivery trial](../docs/development/DL04_TRIAL.md) has its own approval and stop rules. For other network tests arrange [private capture](../docs/INTERNAL_CAMERA_LIBRARY.md#required-private-captures) separately. Keep successful and failed runs outside the checkout. Never attach raw traffic to an issue or pull request.

Start the [guided DL04 field check](../docs/development/DL04_READ_SESSION.md) with `python -m tools.dl04_field --rehearse` for simulated walks and reconnects. A live run requires an exclusive account window and explicit private file. Only after that process exits may the operator open the app with `--app-after`. That timer, `--app-only`, `--capture` and `--card` are offline on the computer. Power down the camera before card removal. Keep all evidence outside the checkout.

`tools.probe` and `probe.py` now invoke `tools.dl04_session`. The former SDK-specific options have been removed. The [DL04 session probe](../docs/development/DL04_READ_SESSION.md) runs only as a checkout module. Its default action validates an explicit private test file locally. Only `--live` can authenticate and wake the camera. Omit the relay override for automatic selection. Use the [diagnostic modes](../docs/development/DL04_READ_SESSION.md#relay-selection) for a directory-only check or comparison with an existing private reference. Treat remote closure as unconfirmed.

The [inventory check](dl04_inventory.py) uses a completed `--field-run` or a completed `--day` with `--zone`. Preflight reads the explicit private file locally. An optional private `--sd-copy` lets `--page-check` select a wider interval that requires pagination. Only `--live` followed by `START` can open the account. Each run uses one native session. The former `--native-only` flag is accepted for compatibility.

The [original check](dl04_original.py) preflights `--field-run`, `--sd-copy` and `--zone` against the private index pair, HD image and preview without credentials. A live read needs an explicit `--secrets-file`, `--live` and `START`. It checks one native PIR original against the card. The former `--first` option is no longer accepted. Only share reviewed aggregates.

The [recorded service check](../docs/development/DL04_SERVICE.md) runs one native download with disposable state, checks it against the card and never sends mail. Automatic mode also verifies reuse by historical export. Both modes require a separately authorized window for live access. The [worker trial](../docs/development/DL04_SERVICE.md#three-cycle-worker-trial) runs the actual service loop for three cycles in separate state with no SMTP. It permits cloud polling only unless one native read was explicitly selected.

The [offline feedback analysis](../docs/development/DL04_MEASUREMENTS.md#compare-host-feedback) uses `tools.dl04_acks` on complete, comparable original pairs or `--service` on one separate service run. It returns counts and timing percentiles without raw packet contents.

The [paired inventory](../docs/development/DL04_SD_INVENTORY.md), [paired original](../docs/development/DL04_ORIGINAL.md) and [series](../docs/development/DL04_SERIES.md) comparisons used the SDK adapter in [the earlier checkout](https://github.com/nocusham/ucon-trailcam-smtp/tree/a60ed3386e98eb07239f3084b5e2825a57a34fbc). `tools.dl04_series` reviews one or more old paired capture directories offline. It cannot start a pair.

The root wrappers `python probe.py`, `python cloud_probe.py` and `python smtp_probe.py` expose the same arguments and helper imports as their corresponding modules. `tests.test_cli_help` compares their normalized usage and help body. Use module invocation from the checkout root for the `tools` implementations. These tools are outside the installed application wheel.

The [UBox read-only probe](ubox_probe.py) supports `--watch-activity` (passive cloud-only `latest_active_utc` polling), `--check-push-notifications` (opt-in cloud-only check of `push/get_notifications`), and bounded read-only P4P/KCP sessions (quorum directory with per-slot IPv4 flags/ports, multi-relay wake waiting for `0x00421202` byte-56 status `2` with `--wake-rounds`, 16 s binding, `0x00421206` login info, `0x03c1` settings, SD listing and opt-in verified downloads). Without `--live`, it validates the private `--secrets-file` offline only.

Cloud and camera diagnostics can authenticate or open a Relay when used beyond help. The SMTP probe can send real mail when explicitly requested. Use separate credentials and state only in an approved test. One-shot and watch cloud diagnostics acquire the shared queue lock before writing their test database. Keep their test queue separate from the service. [Service workflows](../docs/SERVICE.md)
