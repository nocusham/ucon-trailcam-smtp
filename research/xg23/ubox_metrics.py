"""Timing and transport counters for the simulated sessions."""

import json
import struct
import time
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timezone


READ_COMMANDS = {0x03C0, 0x0100, 0x0104, 0x0106}


class ProbeError(Exception):
    pass


def emit(stage, **fields):
    print(json.dumps({"stage": stage, **fields}, sort_keys=True, allow_nan=False), flush=True)


def utc_iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


@contextmanager
def measure(stage, **fields):
    started_utc = utc_iso(time.time())
    started = time.monotonic()
    completed = False
    try:
        yield fields
        completed = True
    finally:
        emit(stage, started_utc=started_utc, elapsed_ms=round(1000 * (time.monotonic() - started)),
             completed=completed, **fields)


def segments(datagram):
    position = 0
    while position + 24 <= len(datagram):
        _, command, _, window, _, sequence, next_expected, size = struct.unpack_from(
            "<IBBHIIII", datagram, position
        )
        end = position + 24 + size
        if end > len(datagram):
            return
        yield command, window, sequence, next_expected, datagram[position + 24:end]
        position = end


class TransportStats:
    """Track only sent read commands and accepted peer segments."""

    def __init__(self):
        self.sent_controls = {}
        self.transmissions = Counter()
        self.explicit_ack = set()
        self.cumulative_ack = set()
        self.received_pushes = Counter()
        self.peer_datagrams = 0
        self.peer_window = None

    def sent(self, datagram):
        for command, _, sequence, _, body in segments(datagram):
            if command != 81 or len(body) < 16:
                continue
            kind, _, size, control = struct.unpack_from("<4I", body)
            if kind == 3 and size == len(body) - 16 and control in READ_COMMANDS:
                self.sent_controls[sequence] = control
                self.transmissions[sequence] += 1

    def received(self, datagram):
        self.peer_datagrams += 1
        for command, window, sequence, next_expected, _ in segments(datagram):
            self.peer_window = window
            if command == 81:
                self.received_pushes[sequence] += 1
            if command == 82 and sequence in self.sent_controls:
                self.explicit_ack.add(sequence)
            for sent in self.sent_controls.keys() - self.cumulative_ack:
                if 0 < (next_expected - sent) % (1 << 32) < (1 << 31):
                    self.cumulative_ack.add(sent)

    def summary(self, pending):
        return {
            "accepted_peer_datagrams": self.peer_datagrams,
            "unique_peer_data_segments": len(self.received_pushes),
            "duplicate_peer_data_segments": sum(self.received_pushes.values()) - len(self.received_pushes),
            "peer_window": self.peer_window,
            "pending_local_segments": pending,
            "sent_controls": [
                {"command": f"0x{command:04x}", "transmissions": self.transmissions[sequence],
                 "explicit_ack": sequence in self.explicit_ack, "cumulative_ack": sequence in self.cumulative_ack}
                for sequence, command in self.sent_controls.items()
            ],
        }
