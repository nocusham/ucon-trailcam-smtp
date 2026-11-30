# Health alerts

The worker records incidents for login, cloud API, repeated failures to download a known original and optional inactivity. The [configuration reference](CONFIGURATION.md#alarms-and-telemetry) lists thresholds, retry intervals and route requirements. To enable alert mail, both `[alerts].enabled` and the worker flag `--send-alerts` are required.

Most thresholds require failed observations spanning the configured duration. A confirmed login rejection with code `20005` is recorded as a persistent login block and can mature as an alert without more login checks. Correct credentials before explicitly resuming login. Alarm dispatch uses the same queue-level pacing record as image sending, and due alarms are considered first. Recovery notices require a previously announced incident and the recovery setting.

## Camera activity

Device-list refreshes populate battery, signal, online, activity and charging observations if the provider supplies usable values. Inactivity mail requires the per-camera warning setting and fresh, successful cloud-reported activity evidence. The photo-based fallback contributes telemetry observations only. An inactivity notice describes missing recent activity, not a verified offline camera. Telemetry history is subject to its own retention rule. [Retention](CONFIGURATION.md#retention)

## Delivery evidence

An alert attempt is persisted for retry throttling. An ambiguous SMTP result can lead to another alert attempt after the cooldown, since alert incidents do not use the image Message-ID resolution workflow. Phase A verified this with synthetic acknowledgments. Use the [release roadmap](RELEASE_ROADMAP.md#phase-a-findings) to track the open semantics decision.

The checkout command below lists the manual test interface. Calling it with configuration alone validates alert settings without mail. Adding `--send-test` can submit one actual message through an enabled alert route and requires deliberate authorization. It makes no camera or cloud requests.

```sh
python health_alerts.py --help
```
