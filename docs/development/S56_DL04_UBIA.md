# S5.6 DL04 short test

This test follows one motion-triggered DL04 original to a TLS test inbox and checks for duplicate delivery after restarting the worker with the same queue.

## Prepare the test installation

Install the verified development ZIP on a separate Linux test system and record the source commit and ZIP SHA-256. Use one DL04 in photo mode and a private installation. Configure its approved test SMTP route with `mode = "single"`, `limit = 1`, `security = "tls"`, and `[retention]` with `enabled = false`. Put the Ucon and SMTP credentials in the private `config/.env`. Use one worker for the camera during the test. [Installation](../../deploy/README.md#development-bundle) · [SMTP configuration](../CONFIGURATION.md#camera-smtp) · [Credentials](../CREDENTIALS.md)

Open Bash in the installation directory. The following block creates a fresh queue and media directory for this attempt and initializes the cloud cursor.

```sh
umask 077
install_dir="$PWD"
s56_run=$(mktemp -d "$install_dir/data/s56-XXXXXXXX") &&
s56_db="$s56_run/events.sqlite3"

worker() {
  : "${s56_run:?Create the private test directory first}"
  env -i PATH=/usr/bin:/bin LANG=C.UTF-8 "UCON_SECRETS_FILE=$install_dir/config/.env" \
    timeout --signal=INT --kill-after=30s 5m "$install_dir/.venv/bin/ucon-trailcam-smtp" \
    --config "$install_dir/config/config.toml" --queue-db "$s56_db" \
    --output-dir "$s56_run/media" --interval 30 "$@"
}
sql() {
  "$install_dir/.venv/bin/python" -I -m sqlite3 "$s56_db" "$1"
}
delivery() {
  sql 'SELECT message_id, accepted_utc, (SELECT last_attempt_ns FROM smtp_pacing WHERE id = 1) FROM deliveries;'
}

worker --cycles 1
```

## Deliver one original and restart

1. Trigger a photo after the baseline cycle completes successfully and record its capture time.
2. Run `worker --download --batch-limit 1 --cycles 1`. Inspect the event times and states with `sql "SELECT datetime(et_utc, 'unixepoch'), state FROM events ORDER BY et_utc;"`. If the event has yet to appear, allow time for cloud visibility and repeat one download cycle. Continue when the test photo is the only `downloaded` event. Additional captures may remain `pending`.
3. Run `worker --send --cycles 1`. Check that `delivery` returns one accepted receipt. Run `sql 'SELECT sha256 FROM downloads;'` and compare the value with the SHA-256 of the JPEG saved from the test inbox. Record the `delivery` output.
4. Once the SMTP pacing interval has elapsed, run `worker --send --cycles 1` again with the same queue. Check that `delivery` returns the same receipt and last SMTP attempt timestamp and that the inbox contains one message for the test photo.

Record the candidate, capture time, attachment match and restart outcome. An `ambiguous` download result indicates multiple possible SD matches for the queued photo. Resolve the matching issue before sending. Use the [delivery resolver](../SERVICE.md#historical-delivery-and-resolution) to investigate uncertain SMTP acceptance before a further send attempt.

## Offline verification

`tests/s56_installed_check.py` exercises the single-original sequence with a synthetic JPEG and simulated UBIA, relay and TLS SMTP services in a fresh test installation. `tests.test_grouped_dispatch` covers grouped delivery and message-size splitting. `tests.test_s56_ubia` covers cloud response evaluation, including missing and malformed photo timestamps.

For a separate UBIA observation, `cloud_intake --evidence` records the request window and cursor. A response containing rejected metadata can establish valid positive sightings. A negative finding requires a successful poll after the photo's 15-minute deadline covering the reference time and its tolerance.
