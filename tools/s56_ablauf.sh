# Source in Bash with INSTALL and PRIV set as described by the S5.6 runbook.
s56_exec() {
  env -i PATH=/usr/bin:/bin LANG=C.UTF-8 "UCON_SECRETS_FILE=$INSTALL/config/.env" "$@"
}

s56_control() {
  local phase=$1
  shift
  s56_exec "$INSTALL/.venv/bin/python" -I "$PRIV/s56-kontrolle.py" "$phase" "$INSTALL" "$PRIV" "$@"
}

s56_cloud() (
  local slot=$1 limit status=0
  exec 9>"$PRIV/operator.lock"
  flock -n 9 || exit 1
  limit=$(s56_control pre-cloud "$slot") || exit "$?"
  set -o noclobber
  s56_exec timeout --foreground --signal=INT --kill-after=5s "${limit}s" \
    "$INSTALL/.venv/bin/python" -I -m ucon_trailcam_smtp.cloud_intake \
    --config "$PRIV/cloud-config.toml" --queue-db "$INSTALL/data/events.sqlite3" \
    --cycles 1 --interval 30 --evidence >"$PRIV/$slot.log" 2>&1 || status=$?
  s56_control bind-cloud "$slot" "$status" || exit "$?"
  exit "$status"
)

s56_probe() (
  exec 9>"$PRIV/operator.lock"
  flock -n 9 || exit 1
  s56_control probe "$1"
)

s56_worker() (
  local slot=$1 config limit grace status=0 post=0 record=0
  local -a options
  case "$slot" in
    D1) config=cloud-config.toml; limit=110; grace=10; options=(--download --batch-limit 1) ;;
    D234) config=cloud-config.toml; limit=165; grace=15; options=(--download --batch-limit 3) ;;
    S1) config=single-config.toml; limit=210; grace=30; options=(--send) ;;
    G1|G2|W) config=grouped-config.toml; limit=210; grace=30; options=(--send) ;;
    *) exit 2 ;;
  esac
  exec 9>"$PRIV/operator.lock"
  flock -n 9 || exit 1
  s56_control pre-worker "$slot" || exit "$?"
  set -o noclobber
  s56_exec timeout --foreground --signal=INT --kill-after="${grace}s" "${limit}s" \
    "$INSTALL/.venv/bin/ucon-trailcam-smtp" \
    --config "$PRIV/$config" --queue-db "$INSTALL/data/events.sqlite3" \
    --output-dir "$INSTALL/media" --cycles 1 --interval 30 "${options[@]}" \
    >"$PRIV/$slot.log" 2>&1 || status=$?
  printf '%s\n' "$status" >"$PRIV/$slot.exit" || record=$?
  printf 'Worker %s · Exit %s\n' "$slot" "$status"
  s56_control post "$slot" || post=$?
  if (( status != 0 || record != 0 )); then
    printf '%s\n' 'STOPP · Prozessstatus und Receipts privat klären.'
    (( status != 0 )) && exit "$status"
    exit "$record"
  fi
  exit "$post"
)

s56_resolve() (
  local config=cloud-config.toml
  [[ ! -f "$PRIV/single-config.toml" ]] || config=single-config.toml
  [[ ! -f "$PRIV/grouped-config.toml" ]] || config=grouped-config.toml
  exec 9>"$PRIV/operator.lock"
  flock -n 9 || exit 1
  s56_control bundle || exit "$?"
  s56_exec "$INSTALL/.venv/bin/ucon-trailcam-smtp" resolve \
    --config "$PRIV/$config" --queue-db "$INSTALL/data/events.sqlite3" --camera "$CAMERA" --kind automatic "$@"
)
