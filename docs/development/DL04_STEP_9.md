# DEATTI DL04 delivery acceptance plan

**Historical plan for [step 9](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#proposed-step-9-checks), proposed on 2026-12-16.** The owner [accepted the recorded runs](https://github.com/nocusham/ucon-trailcam-smtp/issues/41#step-9-acceptance) on `b38f3aff167e` with the SDK installed. The [results](TEST_EVIDENCE.md#step-9-acceptance) supersede the proposed status below. This plan grants no further live access and does not cover the SDK-free build.

The goal is reliable private operation with the optional native reader. Each uniquely matched event in the approved trial should deliver exactly one verified original to the test inbox. Restarting the worker must leave previously delivered images alone.

[Step 8 implementation](https://github.com/nocusham/ucon-trailcam-smtp/pull/51) · [Ucon review](UBOX_UCON_APP_ANALYSIS.md#dl04-relay-and-photo-selection) · [Documentation PR](https://github.com/nocusham/ucon-trailcam-smtp/pull/52)

## Before any live test

The [three-cycle trial](DL04_SERVICE.md#three-cycle-worker-trial) uses a fresh queue with both mail paths disabled. The [idle run](TEST_EVIDENCE.md#recorded-cloud-only-worker-trial) verified cloud polling and capture. It provided no delivery evidence. The two originals compared with the card came from earlier sessions.

Verify the [separate delivery trial](DL04_TRIAL.md) offline first. Keep the existing short trial intact.

| Area | Evidence required |
| --- | --- |
| Isolation | One active worker, one enabled DL04 profile, private configuration, SQLite queue and media, and an exclusive writer lock. Reject production paths and unrelated state. Only the planned restart may reuse endurance state. Disable automatic evidence cleanup and account for independent telemetry pruning. |
| Reader | Keep SDK 0.1.16 installed and selected by default. In the test profile explicitly set `reader = "native"`, `camera_timezone = "Europe/Berlin"` and single-image delivery. Configure the mail time zone separately. Keep ACKs, reader timeouts and session limits unchanged. No automatic fallback. |
| Stopping within a cycle | Check limits, capture health and prior failures before each new request, wake or SMTP connection. A failed poll must block both mail paths in that cycle. Preserve the first failure and allow only bounded cleanup. |
| Recording | Start before DNS or any other network operation. Record complete packets in both directions for the test process alone through logout, error handling and cleanup. Identify DNS, HTTPS, directory traffic, every relay attempt and the actual image and alert SMTP ports. Exclude SSH, TLS keys and plaintext credentials. |
| Load and failure | Simulate startup failure, stalled or one-way recording, clock drift, storage exhaustion, interrupted transfer and process death. Preserve partial captures. Separate multiple bindings under one login. Measure HTTPS check cost as the PCAP grows and test the current 4,096-row journal read limit. |
| Mail and alerts | Simulate acceptance, definite failure before submission, uncertain acceptance and failed database commit. Check the Message-ID reservation before submission and the whole uncertain message across restart. Test alert priority, shared pacing, retries and a single recovery notice separately. |

The [step 8 capture reviewer](https://github.com/nocusham/ucon-trailcam-smtp/blob/f5e338e5affec4829d635006115d683689d0adaf/tools/dl04_pcap.py) has no separate SMTP classification. A general `checked` result cannot verify mail coverage. The [ordinary service cycle](../../src/ucon_trailcam_smtp/service_cycle.py) can dispatch previously verified images after a cloud error. The stricter trial rules must take effect before dispatch.

In the [synthetic event list comparison](TEST_EVIDENCE.md#dl04-event-list-errors), HTTP 200 with API code `10004` kept the session. HTTP 401 cleared it. Both held the cursor. Stop the live trial immediately on either result. Do not retry login in the same run, force expiry or change login behavior.

## Proposed limits

Each column requires separate approval. Counts are upper bounds. Unused allowances expire with each run. Wait for the previous process to exit and review the result before proceeding. Account access, image mail and alert mail each require explicit permission.

| Limit or target | Pilot | Endurance | Restart |
| --- | ---: | ---: | ---: |
| Cycles at a nominal 60-second interval | 11 | 121 | 3 |
| Nominal first to last cycle start | 10 min | 120 min | 2 min |
| Time limit including cleanup | 13 min | 125 min | 5 min |
| Planned movements | 1 | 3 | 0 |
| Logins / device list queries | 1 / 1 | 1 / 9 | 1 / 1 |
| Event list queries | 11 | 121 | 3 |
| Directory lookups / outbound directory datagrams | 1 / 6 | 3 / 18 | 0 / 0 |
| Wake sequences / outbound wake datagrams | 1 / 8 | 3 / 24 | 0 / 0 |
| Bindings / complete lists / original requests | 1 / 1 / 1 | 3 / 3 / 3 | 0 / 0 / 0 |
| Single-image SMTP attempts if approved | 1 | 3 | 0 |
| Alert SMTP attempts if approved separately | 0 | 2 | 0 |
| Host PCAP size stop threshold | 32 MiB | 128 MiB | 8 MiB |

**Pilot.** Wait for the baseline and at least one successful event query. Plan one movement around minute 2, then observe for about eight more minutes. Inbox verification requires advance approval for single-image mail.

**Endurance.** Start with a new test queue. Plan one movement around minutes 15, 45 and 90. Leave roughly 30 minutes after the last movement. Suspend further movement while an identity is unresolved. Never induce faults on the live account.

**Restart.** Use only the completed endurance run's queue, media and configuration. Start a new RAW recording. Evaluate due downloads and mail, block any unexpected attempt before network access and fail the check. Disabling mail entirely would leave duplicate prevention untested.

The first cycle may establish a baseline without an event query. A 15-minute overlap cannot guarantee cloud completeness. A wake can create a photo. Count those photos separately. Stop on an unexpected new cloud identity and review the match before any further read or submission.

## Interpret each movement

The operator controls the movement. The camera may capture no photo, one photo or several. Record each movement, any observed app notifications, distinct cloud events, wake photos, verified originals and inbox deliveries separately. Repeated polls of the same cloud item count once. A notification alone cannot establish the number of originals.

| Distinct cloud items in the movement window | Single-image trial decision |
| --- | --- |
| Zero | Allow for delayed visibility through the observation period. Before the next cue or at the end of the phase, record an inconclusive observation. Leave the delivery path untested for that movement. |
| One | Apply all identity, SD matching and integrity checks. Require exactly one matching message for an accepted event. |
| Two or more | Record the count and stop. Preserve previous receipts. Do not select the first image, wake again or send another message. Multiple camera events alone do not establish duplicate delivery. |

These are observations within a bounded trial. Neither a missing event nor a burst authorizes extra movement, reads or mail. Report any independently observed but unmatched photos as unresolved. Keep the delivery targets below open until a separately approved run supplies enough unambiguous evidence.

## Private test VM

1. Prepare a fresh private checkout at the reviewed revision. Agree separately on repository and package downloads. Preserve previous installations, data and captures. Without account or camera access, verify revision, clean checkout, dependencies, tests, clock, time zone, space, permissions and effective limits.
2. Use an unprivileged user, synchronized clock, isolated IPv4 network namespace and working recorder. Require directories with mode `0700`, files with mode `0600` and `umask 077`. Read secrets only from the designated private file. Never inherit production recipients. Keep test tools outside the installed worker and historical CLI.
3. Before each phase, allow at most **one separately agreed DNS probe** with its own recording, a 60-second limit and a 1 MiB stop threshold. No login, wake or SMTP. Require both directions, clock alignment, readable completion and no detected truncation or malformed frames. This establishes only the DNS path.
4. Confirm exclusive use of the whole account before each worker start. Close Ucon and UBox on all devices. Pause all other workers, timers, jobs and scripts, including other cameras. Login can displace an app session. Keep the DL04 in photo mode with the same card, SIM and APN. Leave the card in place and the apps closed throughout the run.

**Storage.** Keep at least 4 GiB free after setup. Allow six recordings of 512 MiB each, four originals and four decoded verification copies of 16 MiB each, four image messages of 10 MiB each, 256 MiB for databases, journals and other evidence, plus a 32 MiB reserve. This totals 3,528 MiB and leaves 568 MiB of headroom. Account separately for existing or additional partial captures. Never overwrite the start of a recording.

**Traffic.** The smaller stop thresholds above refer to the growing PCAP including packet and file headers in both directions. Reserve time and space for cleanup before reaching a limit. In-flight packets and cleanup can cross a threshold. Host measurements cannot enforce a limit on billed SIM usage.

**Mail.** Use a dedicated test mailbox with certificate-verified TLS in single-image mode. Agree privately on sender, recipient, port and credentials. Allow one connection attempt per image, including a connection for size negotiation. Keep at least 30 seconds between SMTP attempt starts on the same queue. Only with separate permission during endurance, allow one genuinely due alert and its recovery notice to the agreed test destination. With no incident expect zero alerts and record live alert delivery as untested.

## Evidence and stop rules

Keep one private row per event. Distinguish planned motion, observed capture, wake photo, cloud report, queue entry and SD original. Record first visibility, download, SMTP acceptance and inbox arrival separately. The queue alone cannot detect an omitted cloud event.

1. **Identity.** Require the cloud cursor to pass the event second plus four seconds. For each binding require one complete list and at most one PIR original within ±2 seconds, with event code 4, status 1, length 65535 and file type 3. Reject a second row at the same SD second, competing identities and repeated local times. Filename milliseconds cannot establish uniqueness.
2. **Original.** Check block coverage, length, camera MD5, JPEG decoding, SHA-256, positive local closure and a durable download receipt. Reject previews. Record the logout echo, local closure, camera disconnect and relay release separately. Unconfirmed remote release alone does not justify a second read.
3. **Delivery.** After a new managed download require a successful poll beyond the saved attempt time. Recheck all known competitors before submission. Verify the reservation and Message-ID, SMTP receipt and inbox arrival independently. Match each received message by Message-ID and compare the SHA-256 of the decoded attachment with the verified original.
4. **Capture.** Review each exact recording directory offline with matching tools. Separate attempts and phases before comparing traffic. Explain every discrepancy in directional UDP counters per attempt. Reconcile outgoing SMTP connections with the journal. `dropped = null` means unknown. A successful process exit alone cannot establish complete coverage.

**Stop immediately** on competing access, unexpected events, exhausted limits, capture gaps, login or cycle failure, ambiguous matches, integrity errors, missing local closure or uncertain submission. Allow only bounded cleanup. Retain the first error and partial recording. After an SSH interruption, establish process status before any action. Never retry automatically. An unclear image submission leaves the entire message `uncertain`. Require reliable evidence before any manual resolution or resend.

## Acceptance criteria

| Phase | Measurable target |
| --- | --- |
| Pilot | One unambiguous event in the observed movement window, one verified original, one accepted image message and one inbox arrival with a matching attachment |
| Endurance | One unambiguous event in each of three observed movement windows, three verified originals, three acceptances and three matching inbox arrivals. Zero unexplained gaps or extra deliveries |
| Restart | Zero new downloads, wakes or SMTP attempts. Unchanged receipts, Message-IDs and last SMTP attempt time. Zero inbox duplicates |
| Entire series | Reviewable complete recordings, respected limits, no pending or uncertain deliveries and alert decisions consistent with observed conditions |

An idle run, missing mail authorization or SMTP acceptance alone cannot establish delivery. Report missing arrivals, delays and unresolved discrepancies. Credit only simulation for alert cases that never occurred. The results apply to the tested DL04 and single-image route.

**The owner decides.** Present the report first, then obtain the owner's explicit acceptance decision and record it in #41. Merge, SDK removal, release and production activation remain separate decisions.

Keep paths, accounts, addresses, device and session identifiers, exact activity times, Message-IDs, PCAPs, logs, databases, card data, images, actual filenames and media digests private. Share only reviewed aggregates, exit status or the first sanitized error.
