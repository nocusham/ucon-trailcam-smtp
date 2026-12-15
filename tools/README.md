# Checkout diagnostics

Run these developer tools from the matching repository root in a dedicated test environment. The help commands are safe to inspect without connecting.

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
python -m tools.smtp_probe --help
```

**Before live DL04 tests**, follow the [capture setup and DNS check](../docs/development/DL04_MEASUREMENTS.md). All six `dl04_*` probes with `--live` automatically start an isolated recorder. For other network tests arrange [private capture](../docs/INTERNAL_CAMERA_LIBRARY.md#required-private-captures) separately. Keep successful and failed runs outside the checkout. Never attach raw traffic to an issue or pull request.

Start the [guided DL04 field check](../docs/development/DL04_READ_SESSION.md) with `python -m tools.dl04_field --rehearse` for simulated walks and reconnects. A live run requires an exclusive account window and explicit private file. Only after that process exits may the operator open the app with `--app-after`. That timer, `--app-only`, `--capture` and `--card` are offline on the computer. Power down the camera before card removal. Keep all evidence outside the checkout.

The [DL04 session probe](../docs/development/DL04_READ_SESSION.md) runs only as a checkout module. Its default action validates an explicit private test file locally. Only `--live` can authenticate and wake the camera. Omit the relay override for automatic selection. Use the [diagnostic modes](../docs/development/DL04_READ_SESSION.md#relay-selection) for a directory-only check or comparison with an existing private reference. Treat remote closure as unconfirmed.

The [paired SD check](../docs/development/DL04_SD_INVENTORY.md) reuses the historical field interval or a completed calendar day. Preflight is local. An optional private index pair can select a wider interval that requires pagination. Only `--live` followed by `START` can open the account. The default comparison uses two separate sessions with a five-minute idle gap. Use `--native-only` for a single independent read.

The [DL04 original check](../docs/development/DL04_ORIGINAL.md) compares one PIR photo from the same field run. Preflight checks the private index pair, HD image and preview without credentials. Live access requires an explicit private file, `--live` and `START`. The two readers run sequentially. The SDK writes to a private temporary directory. The tool reports equality without exposing media, names, capture times or digests.

The [recorded service check](../docs/development/DL04_SERVICE.md) runs one native download with disposable state, checks it against the card and never sends mail. Automatic mode also verifies reuse by historical export. Both modes require a separately authorized window for live access. The [worker trial](../docs/development/DL04_SERVICE.md#three-cycle-worker-trial) runs the actual service loop for three cycles in separate state with no SMTP. It permits cloud polling only unless one native read was explicitly selected.

The [offline feedback analysis](../docs/development/DL04_MEASUREMENTS.md#compare-host-feedback) uses `tools.dl04_acks` on complete, comparable original pairs or `--service` on one separate service run. It returns counts and timing percentiles without raw packet contents.

The [DL04 series procedure](../docs/development/DL04_SERIES.md) uses `--first native` or `--first sdk` for a single pair. The separate `tools.dl04_series` command reviews one or more original capture directories offline. It cannot start a pair.

The root wrappers `python probe.py`, `python cloud_probe.py` and `python smtp_probe.py` expose the same arguments and helper imports as their corresponding modules. `tests.test_cli_help` compares their normalized usage and help body. Use module invocation from the checkout root for the `tools` implementations. These tools are outside the installed application wheel.

Cloud and camera diagnostics can authenticate or open a Relay when used beyond help. The SMTP probe can send real mail when explicitly requested. Use separate credentials and state only in an approved test. One-shot and watch cloud diagnostics acquire the shared queue lock before writing their test database. Keep their test queue separate from the service. [Service workflows](../docs/SERVICE.md)
