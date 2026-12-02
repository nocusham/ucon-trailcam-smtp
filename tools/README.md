# Checkout diagnostics

Run these developer tools from the matching repository root in a dedicated test environment. The help commands are safe to inspect without connecting.

```sh
python -m tools.probe --help
python -m tools.cloud_probe --help
python -m tools.smtp_probe --help
```

The root wrappers `python probe.py`, `python cloud_probe.py` and `python smtp_probe.py` expose the same arguments and helper imports. `tests.test_cli_help` compares their normalized usage and help body. Use module invocation from the checkout root for the `tools` implementations. These tools are outside the installed application wheel.

Cloud and camera diagnostics can authenticate or open a Relay when used beyond help. The SMTP probe can send real mail when explicitly requested. Use separate credentials and state only in an approved test. One-shot and watch cloud diagnostics acquire the shared queue lock before writing their test database. Keep their test queue separate from the service. [Service workflows](../docs/SERVICE.md)
