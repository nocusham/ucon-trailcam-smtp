"""In-memory protocol and native KCP helpers for the offline tests."""

import ctypes
import struct
import time
from dataclasses import dataclass

from . import ubox_device_protocol as device_protocol
from .ubox_metrics import ProbeError, TransportStats, measure
from .vendor.ubox_p4p import codec


MAGIC = b"\x07\x18\x10\x00"
LOGOUT = 0x00241207
LOGOUT_REPLY = 0x00421208
TAIL_ORDER = {2: (1, 0), 4: (2, 3, 0, 1), 8: (7, 4, 3, 2, 1, 6, 5, 0)}
MAX_DATAGRAM_SIZE = 1516
MAX_RDT_FRAME = 2 * 1024 * 1024
OUTPUT_CALLBACK = ctypes.CFUNCTYPE(
    ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p
)


def packet(command, body, first_tag=b"\0\0", second_tag=b"\0\0"):
    return (MAGIC + struct.pack("<H", len(body)) + first_tag + struct.pack("<I", command)
            + second_tag + b"\0\0" + body)


def ioctrl_request(command, body):
    return struct.pack("<4I", 3, 0, len(body), command) + body


def encode_packet(data):
    encoded = codec.encode(data)
    order = TAIL_ORDER.get(len(encoded) % 16)
    if order is None:
        return encoded
    start = len(encoded) - len(order)
    return encoded[:start] + bytes(encoded[start + i] for i in order)


def decode_packet(data):
    if not 16 <= len(data) <= MAX_DATAGRAM_SIZE:
        return None
    order = TAIL_ORDER.get(len(data) % 16)
    if order is not None:
        start = len(data) - len(order)
        restored = bytearray(data)
        for encoded_index, plain_index in enumerate(order):
            restored[start + plain_index] = data[start + encoded_index]
        data = bytes(restored)
    data = codec.decode(data)
    if data[:4] != MAGIC or len(data) != 16 + int.from_bytes(data[4:6], "little"):
        return None
    return int.from_bytes(data[8:12], "little"), data


@dataclass(frozen=True)
class RelayRegistration:
    alive: bytes
    reply: bytes

    def logout(self):
        body = bytearray(84)
        body[0] = 1
        body[56:68] = self.reply[68:80]
        return packet(LOGOUT, body, second_tag=self.alive[6:8])


def load_kcp(path):
    library = ctypes.CDLL(path)
    handle, word, integer, pointer = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_char_p
    signatures = {
        "create": (handle, word, handle), "release": (None, handle),
        "setoutput": (None, handle, OUTPUT_CALLBACK), "setmtu": (integer, handle, integer),
        "wndsize": (integer, handle, integer, integer), "update": (None, handle, word),
        "send": (integer, handle, pointer, integer), "input": (integer, handle, pointer, ctypes.c_long),
        "peeksize": (integer, handle), "recv": (integer, handle, handle, integer),
        "flush": (None, handle), "waitsnd": (integer, handle),
        "nodelay": (integer, handle, integer, integer, integer, integer),
    }
    for name, (result, *arguments) in signatures.items():
        function = getattr(library, f"ikcp_{name}")
        function.argtypes = arguments
        function.restype = result
    return library


class Kcp:
    def __init__(self, library, conversation, send_datagram):
        self.library = library
        self.conversation = conversation
        self.handle = library.ikcp_create(int.from_bytes(conversation, "little"), None)
        if not self.handle:
            raise ProbeError("kcp_allocation_failed")
        self.output_failed = False
        self.stats = TransportStats()

        @OUTPUT_CALLBACK
        def output(ptr, length, _handle, _user):
            try:
                data = ctypes.string_at(ptr, length)
                send_datagram(data)
                self.stats.sent(data)
            except OSError:
                self.output_failed = True
                return -1
            return 0

        self.output = output
        library.ikcp_setoutput(self.handle, self.output)
        library.ikcp_setmtu(self.handle, 1304)
        library.ikcp_wndsize(self.handle, 128, 256)
        library.ikcp_nodelay(self.handle, -1, 20, -1, -1)
        self.clock_origin = time.monotonic()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.library.ikcp_release(self.handle)

    def update(self):
        self.library.ikcp_update(self.handle, int((time.monotonic() - self.clock_origin) * 1000))
        self.check_output()

    def check_output(self):
        if self.output_failed:
            raise ProbeError("kcp_send_failed")

    def send(self, data):
        if self.library.ikcp_send(self.handle, data, len(data)) != len(data):
            raise ProbeError("kcp_queue_failed")

    def flush(self):
        self.library.ikcp_flush(self.handle)
        self.check_output()

    def send_group(self, messages):
        # Clear pending ACKs before queueing two controls that should fit together.
        self.flush()
        for data in messages:
            self.send(data)
        # Send the two short IOCTRL messages in one flush even before cwnd grows.
        self.library.ikcp_nodelay(self.handle, -1, -1, -1, 1)
        try:
            self.flush()
        finally:
            self.library.ikcp_nodelay(self.handle, -1, -1, -1, 0)

    def pending(self):
        return self.library.ikcp_waitsnd(self.handle)

    def accept(self, data):
        cursor = 0
        while cursor + 24 <= len(data):
            if data[cursor:cursor + 4] != self.conversation:
                return False
            command = data[cursor + 4]
            size = int.from_bytes(data[cursor + 20:cursor + 24], "little")
            if command == 81:
                if not 0 < size <= 1280:
                    return False
            elif command not in (82, 83, 84) or size != 0:
                return False
            cursor += 24 + size
        if cursor == 0 or cursor != len(data):
            return False
        accepted = self.library.ikcp_input(self.handle, data, len(data)) == 0
        if accepted:
            self.stats.received(data)
        return accepted

    def summary(self):
        return self.stats.summary(self.pending())

    def messages(self):
        while True:
            length = self.library.ikcp_peeksize(self.handle)
            if length < 0:
                return
            if not 0 < length <= MAX_RDT_FRAME:
                raise ProbeError("kcp_message_size_invalid")
            body = ctypes.create_string_buffer(length)
            if self.library.ikcp_recv(self.handle, body, length) != length:
                raise ProbeError("kcp_message_receive_failed")
            yield body.raw


class RdtStream:
    """Retain partial frames across reads from a synthetic KCP stream."""

    def __init__(self, kcp):
        self.kcp = kcp
        self.buffer = bytearray()

    def pop_frame(self):
        # KCP message boundaries and RDT frame boundaries can differ.
        while True:
            if len(self.buffer) >= device_protocol.RDT_PREFIX_SIZE:
                kind, _, size, command = struct.unpack_from("<4I", self.buffer)
                frame_size = size + device_protocol.RDT_PREFIX_SIZE
                if frame_size > MAX_RDT_FRAME:
                    raise ProbeError("invalid_rdt_frame_size")
                if len(self.buffer) >= frame_size:
                    frame = device_protocol.Frame(kind, command, bytes(self.buffer[:frame_size]))
                    del self.buffer[:frame_size]
                    return frame
            data = next(self.kcp.messages(), None)
            if data is None:
                return None
            self.buffer.extend(data)


def close_relay(udp, registration, receive):
    with measure("relay_close", sent=False, reply_received=False, session_fields_match=None) as details:
        details["outcome"] = "reply_timeout"
        try:
            udp.send(encode_packet(registration.logout()))
            details["sent"] = True
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline:
                message, _ = receive(udp, deadline)
                if message is not None and message[0] == LOGOUT_REPLY and len(message[1]) in (52, 68):
                    reply = message[1]
                    details.update(outcome="reply_received", reply_received=True, reply_bytes=len(reply),
                                   reply_status_raw=struct.unpack_from("<I", reply, 16)[0])
                    expected = registration.reply[68:80]
                    if len(reply) == 68 and any(expected):
                        details["session_fields_match"] = reply[56:68] == expected
                    return
        except OSError:
            details["outcome"] = "socket_receive_error" if details["sent"] else "socket_send_error"
