"""Compare synthetic SD lists and measure gaps between simulated sessions."""

import argparse
import fcntl
import json
import os
import time
from pathlib import Path
from zoneinfo import ZoneInfo

from . import ubox_device_protocol as native
from . import ubox_sd_read as sd
from .ubox_metrics import ProbeError, emit, measure, utc_iso


def save_state(file, state):
    file.seek(0)
    file.write(json.dumps(state) + "\n")
    file.truncate()
    file.flush()
    os.fsync(file.fileno())


def previous_session(file, boot_id):
    file.seek(0)
    try:
        saved = json.loads(file.read(4096))
        if saved["boot"] == boot_id and 0 <= saved["monotonic"] <= time.monotonic():
            return saved
    except (ValueError, KeyError, TypeError):
        pass
    return None


def read_once(state_path, boot_id, open_session, window, *, min_gap=0):
    """Use a fixture stream and test-owned state. No system identifiers are read."""
    fd = os.open(state_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+", encoding="ascii") as state:
        # A single local session remains active through the close exchange.
        try:
            fcntl.flock(state, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ProbeError("another_local_session_active") from None
        os.fchmod(state.fileno(), 0o600)
        previous = previous_session(state, boot_id)
        if min_gap and previous is None:
            raise ProbeError("no_measured_previous_relay_end")
        if min_gap:
            wait = max(0, min_gap - (time.monotonic() - previous["monotonic"]))
            with measure("reconnect_wait", minimum_idle_s=min_gap, requested_sleep_s=round(wait, 3)):
                time.sleep(wait)

        save_state(state, {"active": True})
        started = time.monotonic()
        emit("relay_attempt", started_utc=utc_iso(time.time()), requested_minimum_idle_s=min_gap,
             previous_local_end_utc=previous["utc"] if previous else None,
             elapsed_since_previous_local_end_s=round(started - previous["monotonic"], 3) if previous else None)
        try:
            with open_session() as stream:
                sd.prepare_stream(stream)
                return sd.read_list(stream, window)
        finally:
            ended = time.monotonic()
            utc = utc_iso(time.time())
            emit("relay_local_end", ended_utc=utc, elapsed_ms=round(1000 * (ended - started)))
            save_state(state, {"boot": boot_id, "utc": utc, "monotonic": ended})


def complete_snapshots(path):
    snapshots = []
    with path.open(encoding="utf-8") as file:
        for line in file:
            if not line.strip():
                continue
            row = json.loads(line)
            if row["stage"] != "sd_list" or not row["complete"]:
                continue
            zone = ZoneInfo(row["camera_zone"]) if row["camera_zone"] else None
            window = sd.Window(sd.utc_second(row["begin_utc"]), sd.utc_second(row["end_utc"]), zone)
            records = set()
            for entry in row["entries"]:
                epoch = sd.utc_second(entry["recorded_utc"])
                duration, low, high = (entry[key] for key in ("duration_s", "raw_byte_6", "raw_byte_7"))
                if (not window.contains(epoch) or type(duration) is not int or not 0 <= duration <= 65535
                        or any(type(value) is not int or not 0 <= value <= 255 for value in (low, high))):
                    raise ProbeError("snapshot_entry_invalid")
                records.add(native.Recording(epoch, duration, low | high << 8))
            if (len(records) != len(row["entries"])
                    or row["expected_records"] != len(records) + row["outside_window"]
                    or row["unique_records"] != row["expected_records"]):
                raise ProbeError("snapshot_count_invalid")
            snapshots.append((window, records, row["poll"]))
    return snapshots


def compare_logs(options):
    baseline = complete_snapshots(options.baseline)
    followup = complete_snapshots(options.followup)
    if len(baseline) != 1 or len(followup) != 2:
        raise ProbeError("requires_one_baseline_and_two_complete_followup_lists")
    (window, before, baseline_poll), (first_window, first, first_poll), (second_window, second, second_poll) = (
        baseline + followup
    )
    if (baseline_poll, first_poll, second_poll) != (1, 1, 2):
        raise ProbeError("snapshot_poll_order_invalid")
    if window != first_window or window != second_window:
        raise ProbeError("snapshot_windows_differ")
    interval = sd.Window(sd.utc_second(options.trigger_begin_utc), sd.utc_second(options.trigger_end_utc))
    if not window.begin <= interval.begin < interval.end <= window.end:
        raise ProbeError("test_interval_outside_list_window")
    status, new, repeated = sd.compare_events(before, first, second, interval)
    emit("event_comparison", status=status, baseline_count=len(before), followup_counts=[len(first), len(second)],
         new_count=len(new), repeated_count=len(repeated))
    return 0 if status == "verified" else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    compare = commands.add_parser("compare-events", help="Compare three completed lists offline")
    compare.add_argument("--baseline", type=Path, required=True)
    compare.add_argument("--followup", type=Path, required=True)
    compare.add_argument("--trigger-begin-utc", required=True)
    compare.add_argument("--trigger-end-utc", required=True)
    options = parser.parse_args(argv)
    try:
        return compare_logs(options)
    except ProbeError as error:
        emit("error", reason=str(error))
    except native.ProtocolError as error:
        emit("error", reason="unexpected_device_protocol_data", detail=str(error))
    except (ValueError, KeyError, TypeError, AttributeError):
        emit("error", reason="invalid_local_input")
    except OSError:
        emit("error", reason="local_io_error")
    except KeyboardInterrupt:
        emit("error", reason="interrupted")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
