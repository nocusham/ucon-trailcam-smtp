"""DL04 relay wire format. The fixed P4P transform is reversible obfuscation."""
# Codec and packet layouts adapted from mahumadad/ubox-p4p, p4p_crypto.py
# https://github.com/mahumadad/ubox-p4p/blob/6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8/p4p_crypto.py
# Includes the project's DL04 tail correction and Ucon request flag.
#
# MIT License
#
# Copyright (c) 2026
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
# ---
#
# DISCLAIMER: This project documents the results of independently reverse
# engineering a network protocol for interoperability with hardware the author
# owns. It is intended for education and research. Use it only against devices
# you own or are authorized to test. No affiliation with, or endorsement by,
# UBox/UBIA. All trademarks belong to their respective owners.

import struct
from ipaddress import IPv4Address

from ..h4_transport import kcp_segments
from .contracts import CameraError, Reason, Stage

MAGIC = b'\x07\x18\x10\x00'
MAX_PACKET = 1516
DIRECTORY_REPLY = 0x00821052
WAKE_REPLY = 0x00421202
ACCESS_REPLY = 0x00421206
ACCESS_REPLY_SIZE = 468
# Decoded 0x00421206 layout: 16-byte P4P header + 64-byte login prefix + 388-byte DeviceInfo buffer.
# Ucon reads DeviceInfo.uconmode at zero-based byte 333 of that buffer (body offset 397, packet offset 413).
ACCESS_CAPTURE_MODE_OFFSET = 413
RELAY_DATA = 0x0042140A
CLOSE_REPLY = 0x00421208
_KEY = int.from_bytes(b'I believe 1 ^ill', 'little')
_ORDER = (11, 9, 8, 15, 13, 10, 12, 14, 2, 1, 5, 0, 6, 4, 7, 3)
_TAILS = {2: (1, 0), 4: (2, 3, 0, 1), 8: (7, 4, 3, 2, 1, 6, 5, 0)}
_WORDS = struct.Struct('<4I')


def _rotate(block: bytes, shift: int, *, left: bool) -> bytes:
    words = []
    for value in _WORDS.unpack(block):
        count = shift if left else 32 - shift
        words.append(((value << count) | (value >> (32 - count))) & 0xFFFFFFFF)
        shift += 4
    return _WORDS.pack(*words)


def _mask(block: bytes) -> bytes:
    value = int.from_bytes(block, 'little') ^ _KEY
    return value.to_bytes(16, 'little')[:len(block)]


def _transform(data: bytes, *, decode: bool) -> bytes:
    result = bytearray()
    end = len(data) - len(data) % 16
    for offset in range(0, end, 16):
        block = data[offset:offset + 16]
        if decode:
            rotated = _rotate(block, 3, left=True)
            plain = _mask(bytes(rotated[i] for i in _ORDER))
            result.extend(_rotate(plain, 1, left=True))
        else:
            masked = _mask(_rotate(block, 1, left=False))
            result.extend(_rotate(bytes(masked[i] for i in _ORDER), 3, left=False))
    # Each permutation is its own inverse, including the DL04 short tails.
    tail = data[end:] if decode else _mask(data[end:])
    if order := _TAILS.get(len(tail)):
        tail = bytes(tail[i] for i in order)
    result.extend(_mask(tail) if decode else tail)
    return bytes(result)


def encode(command: int, body: bytes, *, route: bytes = bytes(2), tag: bytes = bytes(2)) -> bytes:
    header = struct.pack('<4sH2sI2s2x', MAGIC, len(body), tag, command, route)
    return _transform(header + body, decode=False)


def decode(packet: bytes) -> bytes | None:
    if not 16 <= len(packet) <= MAX_PACKET:
        return None
    plain = _transform(packet, decode=True)
    if plain[:4] != MAGIC or int.from_bytes(plain[4:6], 'little') != len(plain) - 16:
        return None
    return plain


def command(plain: bytes) -> int:
    return int.from_bytes(plain[8:12], 'little')


def field(value: str, width: int) -> bytes:
    # Never silently truncate a UID or a device password to fit the relay layout.
    if not value.isascii() or not value.isprintable() or not 1 <= len(value) <= width:
        raise CameraError(Stage.OPEN, Reason.INVALID)
    return value.encode('ascii').ljust(width, b'\0')


def directory_query(uid: str) -> bytes:
    return encode(0x00281051, struct.pack('<4x20s20x', field(uid, 20)))


def wake(uid: bytes) -> bytes:
    return encode(0x00241201, struct.pack('<I20s20x', 0x101, uid))


def request(uid: bytes, password: bytes, conv: bytes, local: tuple[str, int]) -> bytes:
    body = bytearray(108)
    body[0] = 1
    struct.pack_into('>4sH', body, 12, IPv4Address(local[0]).packed, local[1])
    body[24:44] = uid
    body[44:60] = password
    body[66] = 2  # Ucon request byte 82
    body[72:76] = conv
    body[76:81] = b'admin'
    body[92:96] = b'\x09\x00\x00\x01'
    body[100:102] = b'\x2d\x9c'
    return encode(0x00241205, bytes(body))


def bind(alive: bytes) -> bytes:
    return encode(0x00241405, alive[16:], tag=alive[12:14], route=alive[6:8])


def logout(alive: bytes) -> bytes:
    # Unlike bind, logout places the return route just before the binding pair.
    body = struct.pack('<B57x2s8s16x', 1, alive[12:14], alive[20:28])
    return encode(0x00241207, body, route=alive[6:8])


def valid_segments(data: bytes, conversation: int) -> bool:
    # Reject the entire datagram before passing a mixed or partial batch to native KCP.
    consumed = 0
    for conv, kind, _, _, _, _, body in kcp_segments(data):
        if conv != conversation or (kind == 81) != bool(body):
            return False
        consumed += 24 + len(body)
    return consumed > 0 and consumed == len(data)
