# DL04 read-only session check

This [checkout probe](../../tools/dl04_session.py) tests readiness and local release for step 4 of [#41](https://github.com/nocusham/ucon-trailcam-smtp/issues/41). The [offline checks](TEST_EVIDENCE.md#dl04-session-probe-2026-12-12) used synthetic peers. **Hardware acceptance is pending.** The installed worker still uses the SDK.

## Prepare a private test

Use an authorized DEATTI DL04, its Ucon account and an isolated checkout on Linux. Plan a test window with the app closed and no worker or other client using that camera. Record the candidate commit with `git rev-parse HEAD`. A wake can consume mobile data and battery power. [DL04 observations](DEVELOPMENT_HISTORY.md#h4-field-observations-2026-11-25) suggest that waking the camera can itself generate a recording.

Run the commands in the same shell from the checkout root with Python 3.12 or later. Building KCP may require a C compiler and Python headers.

```sh
umask 077
probe_dir=$(mktemp -d)
python3 -m venv "$probe_dir"
"$probe_dir/bin/python" -m pip install -c deploy/requirements-reference.txt httpx kcp
"$probe_dir/bin/python" -m tools.dl04_session --help
```

Create a separate [private credential file](../CREDENTIALS.md) outside the checkout, owned by the test user with mode `0600` or `0400`. Use one literal `KEY=value` per line. This probe uses only the explicitly selected file. There is no shell expansion, implicit file lookup or fallback to environment credentials.

| Key | Source |
| --- | --- |
| `UCON_ACCOUNT`, `UCON_PASSWORD` | Owner's Ucon login. |
| `DL04_UID` | Exact UID of the authorized DL04 in the existing camera profile. |
| `DL04_RELAY_IPV4` | Current trusted relay used by this camera on UDP port 20001, verified locally from the owner's working Ucon or SDK setup. |

The probe pins one public unicast IPv4 address. It has no automatic endpoint discovery or historical server list. The local check validates the address format only. P4P encoding is reversible and the relay request includes the selected device password. Use only a verified current provider endpoint. Leave the live check pending if the endpoint is unknown. Keep credentials, addresses and packet captures private.

## Run the check

First validate the file locally. This command makes no network requests.

```sh
probe_file="$HOME/.config/ucon-dl04/session.env"
"$probe_dir/bin/python" -m tools.dl04_session --secrets-file "$probe_file"
```

For an approved live window, the following command opens a session, releases its socket, waits 300 seconds, refreshes the device list and attempts one fresh session. The interval is an example under operator control. Omit `--reconnect-after 300` for one session. Choose one procedure per window.

```sh
"$probe_dir/bin/python" -m tools.dl04_session --secrets-file "$probe_file" --live --reconnect-after 300
printf 'Probe exit code %s\n' "$?"
```

The optional second session requires readiness and local closure on the first attempt. It can follow an unconfirmed remote close, including a reply timeout. An open failure or transport error stops the check. There are no scheduled session retries. Respect the [account cooldown and login block](../INTERNAL_CAMERA_LIBRARY.md#ucon-account-discovery) before a later run. A new process loses those in-memory controls.

## Read the result

Each live attempt prints one JSON line. Record the commit, Python version, chosen interval, exit code and aggregate fields below. Do not share the private file, raw messages, account or camera identifiers, addresses, media or packet logs.

| Field | Interpretation |
| --- | --- |
| `session.phase` | Last stage reached. A missing session means the failure preceded reader construction. Only `ready` means the settings read succeeded. |
| `wakes`, `requests`, `settings_acked` inside `session` | Wake and binding request counts and transport acknowledgement of the read. An acknowledgement alone cannot establish readiness. |
| `ready_ms`, `elapsed_ms` | Time from session start to readiness and through local cleanup, excluding account discovery. Missing readiness remains visible after a timeout. |
| `idle_ms` | Measured gap from previous context exit to the next session start, including the requested wait and device refresh. It does not measure camera sleep. |
| `session.local_closed` | The local socket was released. |
| `session.close`, `reply_bytes`, `status_zero` | Logout outcome, reply length and whether the raw status was zero for a recognized reply layout. A timeout and a reply are separate observations. Neither proves remote release. |
| `error_stage`, `error_reason` | Primary failure or `close` / `unconfirmed`. A failed read remains the primary failure if cleanup also fails. |

Exit **0** indicates successful local preflight. The current reader reports exit **2** after readiness and local cleanup because remote release is unconfirmed. Exit **1** indicates a failed check. Invalid command-line usage produces help text and exit 2 without a JSON attempt.

Keep step 4 open pending a real first read and a separate read after idle. Record the observed gap, readiness, any timeout, logout result and local release for each attempt. A later successful connection alone cannot prove that the relay confirmed closure of the previous session. Resolve the remote close criterion separately before declaring acceptance. [Session design and limits](../INTERNAL_CAMERA_LIBRARY.md#dl04-read-only-session)
