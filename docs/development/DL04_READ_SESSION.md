# Guided DL04 read-only field check

Use this [checkout guide](../../archive/tools/dl04_field.py) for step 4 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41). The [first field comparison](TEST_EVIDENCE.md#dl04-field-comparison-2026-12-13) verified two reads and a fresh session after idle. The camera recorded both disconnects. The revised logout has offline coverage and relay resource release remains unconfirmed. The installed worker requires an explicit [native DL04 profile](../CONFIGURATION.md#dl04-reader-selection). For a service read use the [separate recorded check](DL04_SERVICE.md).

**Give the account to one client at a time.** The operator has seen the official app ask for a new login after a script signed in. Treat the whole account as exclusive, including its other cameras. The reverse direction and the server's precise invalidation rules are unverified. The guide cannot stop clients on other machines.

**Before any live command**, complete the [recorder setup and DNS check](DL04_MEASUREMENTS.md#prepare-once-on-the-test-vm) using `$py` from the rehearsal. Both commands with `--live` automatically record a private PCAP, including a directory-only check. The phone needs its own separate capture.

1. Rehearse locally. Prepare the owner account and camera UID. Relay selection is automatic.
2. Pause every job using that account. Keep all phone apps closed through the last Ucon query and exit of the online process.
3. Optionally switch to the phone. A **separate offline timer** records the operator's actions. Sign in on the phone with recording off.
4. Close the app and stop recording. Switch the camera off before removing the card. Review the card and optional capture offline.
5. Restore the camera and resume the usual worker only after the comparison is over. Its next login may end the phone session.

## Rehearse without equipment

Use the repository root on Linux with Python 3.12 or later. Building KCP may require a C compiler and Python headers. Keep this shell open for the test.

```sh
umask 077
probe_dir=$(mktemp -d)
python3 -m venv "$probe_dir"
py="$probe_dir/bin/python"
"$py" -m pip install -c deploy/requirements-reference.txt httpx kcp Pillow
"$py" -m tools.dl04_field --rehearse
```

Press Enter through the prompts. Stay at the computer. The rehearsal simulates time, two events in the same second and two sessions. It needs no credentials, camera or network. Its private directory is separate from the live run. Type `q` at a choice prompt to stop.

## Prepare a private test

Use an authorized DEATTI DL04 already in photo mode with its card installed, a private scene and an isolated checkout. Check the computer clock. Record the firmware and app versions privately if already known. Avoid opening the app to check them during the online run. Allow about 20 minutes plus time for the optional phone comparison and card copy. [Earlier DL04 observations](DEVELOPMENT_HISTORY.md#h4-field-observations-2026-11-25) suggest that waking the camera can generate a recording and use battery and mobile data.

Create a separate [private credential file](../CREDENTIALS.md) outside the checkout, owned by the test user with mode `0600` or `0400`. Use one literal `KEY=value` per line. This probe uses only the explicitly selected file. There is no shell expansion, implicit file lookup or fallback to environment credentials.

| Key | Source |
| --- | --- |
| `UCON_ACCOUNT`, `UCON_PASSWORD` | Owner's Ucon login. |
| `DL04_UID` | Exact UID of the authorized DL04 in the existing camera profile. |

These three values are sufficient. Leave the `DL04_RELAY_IPV4` key out for automatic operation. Relay selection needs no phone or manual address lookup. An empty override is a configuration error. The local check validates the file and value formats. It does not verify the account or the network.

Validate the private file without logging in. Save the commit next to your private notes.

```sh
git rev-parse HEAD
probe_file="$HOME/.config/ucon-dl04/session.env"
"$py" -m tools.dl04_session --secrets-file "$probe_file"
```

### Relay selection

Automatic selection runs after the exact device has been found on the owner account. It repeats after idle. The [directory client](../../src/ucon_trailcam_smtp/camera/dl04_discovery.py) checks published server names against reviewed addresses, queries the service with the selected UID, and requires at least three matching replies and a strict majority of valid replies. A missing agreement stops the attempt before any relay receives a wake. Keep the network trusted. The directory uses UDP and lacks cryptographic server authentication. P4P encoding is reversible.

For a separate diagnostic window, the following optional command signs in and queries the directory **without waking the camera**. It returns counts and any reference rank. Skip this command during a normal field run to avoid a second login.

```sh
"$py" -m tools.dl04_session --secrets-file "$probe_file" --live --directory-only
```

If an operator already has a current, independently verified reference, two diagnostic modes are available.

- A private `DL04_RELAY_IPV4` entry alone selects that one public IPv4 address and skips automatic discovery for camera sessions.
- With that entry, append `--compare-relays` to the guided live command below. The probe checks the automatic first choice against the private reference before **each** session. On disagreement or missing evidence it stops before sending a wake for that attempt. On agreement only the reference can receive the camera request. Keep the same file for both attempts.

If selection fails, retain the counts. Do not copy a candidate into the file to bypass a mismatch. A directory can change between observations. Never publish private addresses or capture files.

## Run the guided check

Pause the normal worker, service timers, scheduled jobs and other scripts on the account. Close Ucon and UBox on all devices. Leave them closed even if a notification is missing. Plan for a gap in routine processing. The test makes no queue or mail changes. Only the operator can verify that the account is free.

```sh
"$py" -m tools.dl04_field --live --secrets-file "$probe_file" --reconnect-after 300
printf 'Field exit code %s\n' "$?"
```

Keep both printed paths private. Use `dl04-field-*` for phone and card review and `dl04-packets-*` for [offline packet review](DL04_MEASUREMENTS.md#review-offline). The default idle interval is 300 seconds. Use a different positive interval only for a planned comparison.

1. **Start.** Type `START` once the account is free. The guide signs in once, selects the exact camera, records available battery and signal readings, and samples the preceding two minutes of cloud activity.
2. **Walk.** Press Enter before leaving the computer. Walk through the detection zone at a normal pace. Return and press Enter even if you have no idea whether the camera fired. Stay clear for the automatic 30-second allowance. The computer records the whole interval. No stopwatch, timestamp, trigger count or notification is required.
3. **Decide whether to repeat.** The guide shows distinct type-1 photo candidates so far. Enter continues, `again` starts another window and `skip` omits a walk. Up to three walks are supported. Zero results leave capture open. Multiple events, including several in the same second, are valid observations.
4. **Read and reconnect.** Stay clear and press Enter. The guide opens a read-only session, closes the local socket, waits and tries one fresh session. Each session refreshes the device list with the existing login. A failure to reach readiness or release the local socket stops further camera attempts. Each wake has its own window, including 30 seconds after the attempt.
5. **Leave the phone alone.** Press Enter for a final cloud sample at least 15 minutes after the last walk window, or type `now` for an earlier sample. Time spent in the sessions counts. No walk means no 15-minute wait. Cloud errors, clock jumps or a query span exceeding one hour can limit the evidence. An expired login stops further account requests. Respect the [account cooldown and login block](../INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery). Starting another process loses those in-memory controls.
6. **Choose the next phase.** Enter goes to [shutdown](#shut-down-and-review-the-card). Type `app` for a separate Ucon comparison. In that case leave the camera **on**, wait for the command to exit, then use the exact `--app-after` command it prints. The script makes no further account calls. Process exit does not confirm server logout.

After a ready read and local closure, **exit 2 is expected** because remote release remains unconfirmed. Exit 1 indicates failure or interruption. A command-line usage error can also produce exit 2, without a session result. Require `capture.status=checked` and check the private field summary before drawing conclusions. A pending phone comparison is recorded as `app_pending` in the online report. Its own report lives under `app/`. If you decide to skip it, use the printed `--card` command.

## Optional phone observation

Keep the worker and every other account client paused. Use your own enrolled camera and authorized test phone. The computer only timestamps prompts in this phase. It reads no credentials and makes no requests to Ucon, UBox or the camera. Replace the example path with the private directory printed by the live check.

```sh
run="$HOME/dl04-field-REPLACE_WITH_RUN_DIRECTORY"
"$py" -m tools.dl04_field --app-after "$run"
```

1. **With PCAPdroid off**, type `READY` after the live process has exited. Open Ucon. If asked, sign in once on the phone. Type `active` for an existing session, `renewed` after sign-in, or `failed` to stop before recording. This separate time window covers app launch and possible reauthentication. Keep prompts, credentials, codes and screenshots private.
2. Select only this app in PCAPdroid. Choose **one** observation. Prefer `list` to open the SD playback list once. Alternatives are `view` for a single live view or `walk` for motion with live view closed. Leave the account, device enrollment and camera settings unchanged.
3. Press Enter **before and after** starting a fresh recording, performing the action and stopping the capture. For Ucon `list`, mark camera selection and the wait for live view separately. Press Enter when TF/SD becomes available, before opening it. Use `skip` if it is already available. Open the list once and let automatic playback and previews load. Avoid manual file selection or saving. The app can transfer a full image automatically. If TF/SD remains unavailable or a new login is requested, stop recording, close the app and enter `q`. Keep sign-in outside the recording.
4. Report only the observed outcome and whether TLS visibility was partial, absent or unknown. Enter means unknown. Encrypted traffic is usable for timing and volume. No key, certificate or decryption step is required. Keep the capture private even when encrypted.
5. Continue to shutdown. There is no return to the online script. Never run another login just to check the phone result.

A standalone observation uses `"$py" -m tools.dl04_field --app-only ubox` or `--app-only ucon` in its **own** exclusive window. Use an already enrolled device and its own account. Keep UBox observations separate from DL04 acceptance. No re-enrollment or APK inspection is required. [Additional Android analysis](UBOX_UCON_APP_ANALYSIS.md#questions-for-a-separate-operator-run) is a separate operator task.

### Optional same-image comparison

Plan this separately from any VM worker or service check. Use only a previously authorized phone and camera. Agree on the time, data and wake budget first. A phone session can automatically download previews or a different original, start live media or send multiple wake packets. Host traffic cannot enforce a SIM limit.

- Identify a known motion still locally using the independent card index and camera zone. Check how many recordings share the displayed minute. If the app shows only minutes and the choice is ambiguous, stop without choosing a file.
- Use an existing signed-in session. Arm Ucon-only private RAW capture with full packets in both directions **before opening Ucon**. Disable TLS interception, key logging and remote capture output. If sign-in is required, stop before entering credentials. Keep login outside the test.
- Open the camera once, switch to the SD list, select the known calendar day once if available and request at most the agreed HD original. Stop if the date or exact row cannot be selected, capture fails, the time budget expires or the app asks to change settings. No retries, changes to SIM settings or additional sessions.
- Return to the camera overview, close Ucon, allow cleanup traffic to finish, then stop capture. Preserve partial traces privately. Separate automatic transfers from the operator's selection wherever possible. Compare sequence, integrity and the independent reference before calling a transfer a match.
- [Earlier Android evidence](TEST_EVIDENCE.md#private-android-capture-review) already includes repeated and distinct HD requests in a single binding. The [same-image comparison](TEST_EVIDENCE.md#same-image-app-comparison) has since checked two PIR originals. Any further comparison should address a specific remaining question.

### Review a capture offline

For an attached Ucon comparison use the private phone directory below. For a standalone comparison use the directory printed by `--app-only` directly. Enter the local capture path only when prompted.

```sh
"$py" -m tools.dl04_field --capture "$run/app"
```

The [reader](../../archive/tools/dl04_capture.py) uses timing and original packet lengths from classic PCAP or PCAPNG enhanced packet blocks up to 512 MiB. It skips payloads. It bounds possible constant clock offsets using the full outer recording window and the first and last packet times. The report separates packets inside the action for every allowed offset, possible overlaps and outside traffic. A clock discrepancy on the host or an impossible span leaves alignment unresolved. Drift on the phone, unrelated traffic and silent gaps can limit interpretation. These totals cannot identify protocol commands or establish SIM billing.

## Shut down and review the card

1. Close the phone app and stop recording. Leave the card in the camera. Switch the camera **OFF**, wait for shutdown, then type `OFF`. Approaching the camera may itself produce another capture. Enter defers review. Never remove the card from a powered camera.
2. Remove the card. Use a read-only mount. Decline repair and format prompts. Preserve the **whole directory tree** in a private copy if possible, including images, logs, small databases, duplicates, indexes and sidecars. Keep the run directory and the card copy separate and outside the checkout.
3. Enter the source directory. Use `CARD` for a read-only mount or `COPY` only for a separate copy. The tool checks the read-only mount flag for `CARD`. Keep the source unchanged throughout the scan.
4. Enter the camera's wall-clock zone for filenames and logs. Use `Europe/Berlin` for the tested setup even on a UTC host. Enter alone tries UTC. Repeat offline with another zone if needed. A repeated hour can have two candidates. A nonexistent local time remains unresolved. Numeric SD index timestamps always use UTC seconds.
5. Safely unmount and eject. Reinsert the card only while the camera is off. Restore power and resume normal operation after the test. The guide never restarts a worker or performs another login.

To defer or repeat the review, copy the private run directory intact with owner-only permissions (directory mode `0700`). Use the top-level run directory, including `app/` when present. A partial run with recorded windows requires confirmation that the online process has stopped. A delayed shutdown confirmation records only the operator's review window.

```sh
"$py" -m tools.dl04_field --card "$run"
```

The [card reader](../../archive/tools/dl04_card.py) checks JPEG headers and dimensions and records hashes locally. It combines the six-digit date folder with the six-digit filename time under the observed preview and HD folders. A PIR preview and its HD file count as two files. Only the HD path of this pair enters the provisional cloud comparison. Unknown naming schemes retain the generic timestamp check.

The `sd_index` summary counts the observed linear layout once when the primary and duplicate agree. A missing twin, conflicting copies, sidecars, an unexpected size, a wrapped header or inconsistent records leave that comparison open. Other database checks cover duplicates, SQLite headers and possible 32-bit epoch values for up to 128 distinct cloud timestamps. Where supported, the reader counts tables using an in-memory copy of standalone SQLite files. Sidecars disable that schema check.

The scan is bounded to 50,000 file entries, 16 MiB per file and 512 MiB of selected content. Recognized JPEG names far outside the observation windows and cloud candidates are skipped when the host clock is stable. Check skipped counts. Preserve unrecognized material for future investigation. No remote SD query, original download or database modification occurs.

## Interpret and share the results

Keep the entire run directory private. Review only aggregate fields from `summary.json`, `app/summary.json`, `review-*/card-summary.json` or `capture-*/capture-summary.json` before sharing a short result. Never publish private timelines, inventories, credentials, identifiers, relay addresses, captures, paths, filenames, hashes, log lines, databases or real images.

| Observation | What it can tell us |
| --- | --- |
| Cloud windows and first sightings | Overlapping queries reuse one login. Raw event IDs stay in memory. Different IDs at the same second remain distinct. Conflicting timestamps and overlapping windows stay separate. A late observation cannot prove the absence of a photo. |
| `directory.masters`, `replies`, `agreeing`, `eligible` | Reviewed DNS matches, valid responses, size of the largest group agreeing on the ordered list, and usable candidates. `reference_rank` starts at 1. `relay_rank` in the session records which candidate acknowledged the wake. |
| Battery and raw signal | Snapshots from the device list. Their freshness and units need field validation. |
| Wake, binding, first media, readiness and close timings | Which stage took time or failed. UDP payload byte counts are host observations. An oversized datagram can be truncated. Accepted and rejected KCP counts help distinguish traffic from usable responses. |
| Logout reply, status and conversation bytes | For 124- and 212-byte replies, `binding_echo` checks both binding words and `route_echo` checks the return route. For a [68-byte reply](TEST_EVIDENCE.md#dl04-paired-motion-original-2026-12-13), both checks stay unset. `conversation_echo` records only a byte occurrence. An echo cannot prove remote release. |
| JPEG, cloud and index candidates | Filename time uses a provisional ±2 s comparison. Multiple candidates in either direction remain ambiguous. Previews and network wakes with recognized filenames are excluded from PIR matching. Counts and names alone cannot prove original identity. |
| Camera log | Compare the specific `pir_wake`, `skipped_save`, `clients_1` and `clients_0` counts within each window. Generic keyword totals can include configuration entries. Counts alone give no event order. A PIR wake can end before a picture is saved. |
| Phone timing | A separate observation of the official client, possibly after a new login. Keep login, action and shutdown windows separate from the Python relay sessions. |

For step 4 record the commit, Python version, firmware if known, chosen idle interval, both read outcomes, local cleanup and remote reply or timeout. Resolve remote release separately. See the [session design and limits](../INTERNAL_CAMERA_LIBRARY.md#dl04-read-only-session).

## Minimal session probe

For a separate relay-only check, use the same preflight and account isolation. Choose one procedure per window. This command omits motion, cloud event samples, phone and card guidance. Omit `--reconnect-after 300` for one read.

```sh
"$py" -m tools.dl04_session --secrets-file "$probe_file" --live --reconnect-after 300
printf 'Probe exit code %s\n' "$?"
```

Each live attempt prints one JSON line. Record the commit, Python version, chosen interval, exit code and aggregate fields below. Do not share the private file, raw messages, account or camera identifiers, addresses, media or packet logs.

| Field | Interpretation |
| --- | --- |
| `session.phase` | Last stage reached. A missing session means the failure preceded reader construction. Only `ready` means the settings read succeeded. |
| `wakes`, `requests`, `settings_acked` inside `session` | Wake and binding request counts and transport acknowledgement of the read. An acknowledgement alone cannot establish readiness. |
| `ready_ms`, `elapsed_ms` | Time from session start to readiness and through local cleanup, excluding account discovery. Missing readiness remains visible after a timeout. |
| `idle_ms` | Measured gap from previous context exit to the next session start, including the requested wait and device refresh. It does not measure camera sleep. |
| `session.local_closed` | The local socket was released. |
| `session.close`, `reply_bytes`, `status_zero` | Logout outcome, reply length and whether the four bytes at offset 16 were zero for a recognized length. The meaning of a nonzero word on the 68-byte layout is unknown. Review the binding and route comparisons where present. Remote release remains unconfirmed. |
| `error_stage`, `error_reason` | Primary failure or `close` / `unconfirmed`. A failed read remains the primary failure if cleanup also fails. |

Exit **0** indicates successful local preflight. The current reader reports exit **2** after readiness and local cleanup because remote release is unconfirmed. Exit **1** indicates a failed check. Invalid command-line usage produces help text and exit 2 without a JSON attempt.
