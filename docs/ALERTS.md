# Health alerts

The worker tracks login and cloud API errors, repeated camera failures and optional inactivity warnings. Camera failures cover DL04 downloads and UBox clip transfers or decoding. `login` and `api` incidents are tracked and announced per provider (`Ucon` or `UBox`), while `camera` and `inactivity` incidents are keyed by canonical `{provider}:{uid}` identity and announced using only the local camera alias. The [configuration reference](CONFIGURATION.md#alarms-and-telemetry) lists thresholds, retry intervals and route requirements. To enable alert mail, both `[alerts].enabled` and the worker flag `--send-alerts` are required.

Most thresholds require failed observations spanning the configured duration. A confirmed login rejection with code `20005` is recorded as a persistent login block for that provider only and can mature as an alert without more login checks or blocking the other provider. Correct credentials before explicitly resuming login with `--resume-login ucon` or `--resume-login ubox`. Alarm dispatch uses the same queue-level pacing record as image sending, and due alarms are considered first. Recovery notices require a previously announced incident and the recovery setting.

UBox keeps pending activity across failures. At least two failures spanning `camera_hours` open a camera incident. A successful scan, including a complete scan with no new clips, clears the active failure state. An idle poll alone cannot establish recovery.

## Camera activity

Device-list refreshes populate battery, signal, online (including validated integer `0–999` values), activity and charging observations if the provider supplies usable values. Inactivity mail requires the per-camera warning setting and fresh, successful cloud-reported activity evidence from a healthy cycle for that camera's provider. The photo-based fallback contributes telemetry observations only. An inactivity notice describes missing recent activity, not a verified offline camera. Telemetry history is subject to its own retention rule. [Retention](CONFIGURATION.md#retention)

## Delivery evidence

Each alarm attempt records its Message-ID before SMTP. Proven setup failures use `retry_minutes`. If SMTP acceptance is unclear, a new scheduled notice can follow after `repeat_hours` while the incident persists. An ambiguous recovery notice stays recorded and is sent only once. An upgrade treats older recorded attempts without an outcome as uncertain. See [settings](CONFIGURATION.md#alarms-and-telemetry).

The checkout command below lists the manual test interface. Calling it with configuration alone validates alert settings without mail. Adding `--send-test` can submit one actual message through an enabled alert route and requires deliberate authorization. It makes no camera or cloud requests.

```sh
python health_alerts.py --help
```
