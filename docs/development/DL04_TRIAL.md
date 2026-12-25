# DL04 delivery trial tools

**[Step 9 was accepted](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#step-9-acceptance) for `b38f3aff167e`.** The [historical plan](DL04_STEP_9.md) records the limits. The [step 10 regression checks](TEST_EVIDENCE.md#sdk-removal) used simulated traffic. The separate [SDK-free live check](TEST_EVIDENCE.md#sdk-free-dl04-live-check) used local test tools to restart after one verified pilot email. The commands below still require three endurance receipts for restart. Any further live phase requires new authorization.

## Run the offline checks

Use a private Linux checkout with the project requirements installed. Keep the system temporary directory outside the checkout. The following tests need neither a camera nor a mail account.

```sh
python -B -m unittest tests.test_dl04_endurance tests.test_dl04_record tests.test_dl04_worker \
    tests.test_cloud_intake tests.test_health_alerts tests.test_smtp_pacing
python -B -m tools.dl04_endurance --help
```

[The new tests](../../archive/tests/test_dl04_endurance.py) run the service with an HTTP mock, in-memory KCP peers, generated originals, synthetic Ethernet frames, a simulated clock and a mail client that serializes MIME locally. The endurance fixture uses three different JPEGs. A separate simulation introduces an incident just when an image becomes eligible, checks the alert and recovery on successive cycles and then checks image submission. The real trial never injects an incident. The [alarm tests](../../tests/test_health_alerts.py) also cover retry timing, uncertain delivery, recovery and restart.

The [recorder tests](../../tests/test_dl04_record.py) include a read after a 120 MiB prefix, the exact 4,096-line journal boundary, one additional line, two unrelated TCP flows, missing completion records and storage failure. The [cloud tests](../../tests/test_cloud_intake.py) distinguish API code `10004` from HTTP 401. Both stop this trial immediately.

The delivery tests exercise zero, one, two and three distinct cloud items for one movement. They also cover a second item appearing after download and after SMTP acceptance. The trial preserves an existing receipt in both cases and stops before another read or submission.

## Check the VM namespaces without a DNS probe

After [recorder setup](DL04_MEASUREMENTS.md#prepare-once-on-the-test-vm), run the [optional namespace test](../../archive/tests/dl04_namespace.py) as the regular operator from the clean checkout. Use the same virtual environment as the trial.

```sh
python -EsB -m tests.dl04_namespace
```

Require exit 0 with both `host_ready` and `isolated_ready` true. This exercises the recorder's child command and the offline trial preflight with a temporary synthetic configuration. It disables TCP, UDP, ICMP and DNS forwarding, reads no operator credentials and starts no delivery worker. Its temporary files are removed on exit. A pass establishes local readiness only. Each live trial still requires its own approved DNS capture.

## Prepare a private configuration

Use an absolute path to a separate file outside the checkout. Require mode `0600` on files and `0700` on directories, owned by the operator. Supply literal `KEY=value` entries. Omitted credentials never fall back to environment variables or the checkout's default file.

| Keys | Purpose |
| --- | --- |
| `UCON_ACCOUNT`, `UCON_PASSWORD`, `DL04_UID` | One account and the selected DL04 |
| `DL04_TEST_HOST`, `DL04_TEST_PORT`, `DL04_TEST_SECURITY` | Dedicated authenticated test server with certificate verification. Choose `tls` or `starttls`. TCP 53 and 443 are reserved for capture classification. |
| `DL04_TEST_FROM`, `DL04_TEST_TO` | A single sender and one dedicated test inbox. An approved alarm uses the same destination. |
| `DL04_TEST_USERNAME`, `DL04_TEST_PASSWORD` | Test credentials. The generated profile contains a password reference. |
| `DL04_TEST_MAIL_TIMEZONE` | Mail rendering only. The reader always uses `Europe/Berlin`. |

For a local configuration check, set `TRIAL_SECRETS` to that private path. This command creates and removes a temporary configuration in the operator's home directory. It makes no network requests.

```sh
python -B -m tools.dl04_endurance --phase pilot --secrets-file "$TRIAL_SECRETS"
```

The check reports the phase, limits, mail flags and local environment readiness. A valid configuration can pass with `environment_ready=false`. Live mode requires the capture dependencies, a clean Git checkout at a known revision, an unprivileged user and at least 4 GiB free. Independently verify the reviewed revision, dependency versions, time synchronization, time zone and account exclusivity before each phase.

Check the mail provider's submission settings before entering `START`. The [usual pairings](https://www.rfc-editor.org/rfc/rfc8314.html#section-3.3) are `tls` for immediate TLS on port 465 and `starttls` for an SMTP greeting followed by a TLS upgrade on port 587. The preflight flags the reversed pairs with `smtp_port_warning=true`. Resolve the warning with the provider's documented settings. The check makes no SMTP connection and never changes the route. Other port choices still require independent verification.

The controller refuses host UID 0. Inside the recorded trial, pasta can give the operator UID 0 in a new user namespace. The child accepts this only when its network namespace also changed, its entire UID map consists of one entry mapping that single ID to the launching user, and the private recorder is healthy. A failed check stops the trial before confirmation or consumption of the DNS proof. Preserve the recording. A change of revision requires a fresh, separately approved DNS probe.

## Understand the controls before requesting a live phase

1. Obtain separate approval for VM setup and each recorded DNS probe. Use the [private recording procedure](DL04_MEASUREMENTS.md). A DNS probe has a 60-second limit and a 1 MiB stop threshold. Review its exact directory. A worker requires `--dns-from` pointing to an unused, successfully completed DNS capture from the same revision.
2. Agree on the account window, movement schedule, destination, attempts and applicable limits in the [plan](DL04_STEP_9.md#proposed-limits). The explicit `--live` switch starts the recorder in a new namespace. The child requires interactive confirmation before the worker starts. The user lock supplements the queue's writer lock. It cannot detect an app or another host using the account.
3. Pilot and endurance each require a new directory and `--send-image`. Only endurance accepts the separate `--send-alerts` opt-in. The existing [three-cycle tool](DL04_SERVICE.md#three-cycle-worker-trial) remains available for the distinct mail-disabled test. No phase proceeds automatically to the next.
4. After the baseline, wait for the movement cue. Make one movement within the following minute. A camera timestamp may differ by up to two seconds at either edge of that minute. Record actual movement and any additional wake photo independently. A cue proves only the planned opportunity. A missing event cannot authorize another movement. The next cue requires all prior images to have committed receipts.
5. For the zero-attempt restart, `--restart-from` must select the exact completed endurance directory. Review the previous recording, inbox and process exit first. The tool checks the original private configuration, account, media, receipts and pacing, then consumes a one-use marker. The fresh recording covers the same worker's normal selection decisions. Any unexpected identity or attempted read or submission fails the trial. A failed or interrupted run has no automatic retry.

[The trial controller](../../archive/tools/dl04_endurance.py) calls the real service. [The callback guards](../../archive/tools/dl04_trial_guard.py) apply only inside that isolated child. They withhold both mail paths after a poll or read failure, check reservations and attachments before SMTP and enforce one resolved address per connection attempt. The service uses the same native reader, retry policy and shared pacing as the worker. The generated native profile disables retention. The trial runs independent telemetry pruning in preview mode. No test code enters the installed wheel.

Leave 45 seconds and 256 KiB for in-flight work and cleanup before each worker limit. The hard timer can leave a partial recording. An operator delay consumes the time budget. Capture thresholds measure the host file, including headers. Traffic in flight can cross them. Preserve every partial directory and determine process status before any action after an interruption.

## Review evidence offline

For pilot and endurance, `cloud_events_per_cue` lists the distinct queued cloud items in each issued movement window at the last successful poll. A `null` entry means that the worker has yet to complete a poll for that cue. A restart has no cues. Follow the [movement decisions](DL04_STEP_9.md#interpret-each-movement) for `no_cloud_event` and `multiple_cloud_events`. Both leave the trial incomplete. An identity outside the window or an ambiguous SD match still blocks delivery.

On a transport error, the first stop record and console summary include `smtp_failure.stage` and `smtp_failure.category`. The `connect` stage can include waiting for the server greeting or setting up implicit TLS. The diagnostic omits server text, addresses, headers and credentials. Check the stored delivery state separately. A connection attempt alone cannot establish acceptance.

After the worker commits a mail receipt, the trial waits 0.5 seconds for packets still arriving as the connection closes. If the capture grows, the recorder checks the additional bytes and logs a separate `smtp_close` range. Its boundaries must coincide with packet boundaries and it must immediately follow the verified exchange within two seconds, including the receipt commit. The interval permits incoming SMTP data and payload-free control packets on that same TCP connection. A new SYN, a different SMTP connection or outbound SMTP data fails the check. The trial preserves the receipt and stops.

The offline reviewer checks the close range independently. Late packets cannot supply a missing submission response. Their encrypted content does not establish a particular TLS message. An older recording without a close range keeps its original boundaries. Preserve incomplete recordings and never resend on that basis.

Use the same revision. The following commands take absolute paths to the exact recording directory and a separate private export of the test messages.

```sh
python -B -m tools.dl04_record --review "$CAPTURE"
python -B -m tools.dl04_endurance --review "$CAPTURE" --inbox "$INBOX_EXPORT"
```

- The [capture reviewer](../../tools/dl04_coverage.py) checks each worker cycle and each HTTPS byte range. Each SMTP attempt needs an outbound connection and bidirectional payload on the same flow before and after the submission boundary. The private journal distinguishes image and alarm traffic on the configured port. Encrypted traffic by itself cannot establish an SMTP outcome.
- The socket comparison uses one directory and relay measurement per read under the shared account session. Any unmatched directional packet or byte total, possible truncation or incomplete journal blocks a successful strict review. Investigate excess traffic too. Late datagrams may arrive after local close. Packet loss remains unknown when `dropped` is null.
- The [local verifier](../../archive/tools/dl04_delivery.py) requires exactly the expected messages in a private directory containing only `.eml` files. Include authorized alerts and recovery notices. Use the same complete inbox window extended through restart when checking duplicates. The verifier matches each Message-ID exactly once, verifies the original again and compares the SHA-256 of every decoded image attachment. Missing, unexpected, duplicate and modified messages fail.
- Review the private evidence for each event. Match the cue and independent observation to first cloud visibility, queue entry, SD time, verified download, accepted message and actual inbox arrival. Check provider delivery times separately. An export cannot prove that the operator included every message. Do not equate an accepted message, a successful process or a clean recording with owner acceptance.

If the connection failed before submission, retain the worker's definite failure evidence. If acceptance is unclear or cannot be committed, preserve the entire uncertain message. When submission succeeded and capture failed afterward, retain the acceptance receipt and stop. Never retry based on a missing capture alone. Share only reviewed aggregate results. Keep the trial directories, messages, credentials, timestamps and identifiers private.
