# P4P wire codec excerpt from mahumadad/ubox-p4p at 6f9f87fc31da4eb86531a81b08b3b1ffa4db5fa8.
# See LICENSE in this directory.
import struct
import sys

KEY = b"I believe 1 ^ill win the battle!"

SWAP16 = [11, 9, 8, 15, 13, 10, 12, 14, 2, 1, 5, 0, 6, 4, 7, 3]
INV_SWAP16 = [0] * 16
for _i, _v in enumerate(SWAP16):
    INV_SWAP16[_v] = _i


def _rot32(val, shift, left=True):
    shift &= 0x1f
    if left:
        return ((val << shift) | (val >> (32 - shift))) & 0xffffffff
    return ((val >> shift) | (val << (32 - shift))) & 0xffffffff


def _permute16(block, perm):
    return bytes(block[perm[i]] for i in range(16))


def encode(plaintext: bytes) -> bytes:
    data = bytearray(plaintext)
    pos = 0
    rem = len(data)

    while rem >= 16:
        buf = bytearray(16)
        for i in range(0, 16, 4):
            val = struct.unpack_from('<I', data, pos + i)[0]
            struct.pack_into('<I', buf, i, _rot32(val, i + 1, left=False))
        for j in range(16):
            buf[j] ^= KEY[j]
        buf = bytearray(_permute16(buf, SWAP16))
        for i in range(0, 16, 4):
            val = struct.unpack_from('<I', buf, i)[0]
            struct.pack_into('<I', buf, i, _rot32(val, i + 3, left=False))
        data[pos:pos+16] = buf
        pos += 16
        rem -= 16

    if rem > 0:
        for j in range(rem):
            data[pos + j] ^= KEY[j]

    return bytes(data)


def decode(ciphertext: bytes) -> bytes:
    data = bytearray(ciphertext)
    pos = 0
    rem = len(data)

    while rem >= 16:
        buf = bytearray(16)
        for i in range(0, 16, 4):
            val = struct.unpack_from('<I', data, pos + i)[0]
            struct.pack_into('<I', buf, i, _rot32(val, i + 3, left=True))
        buf = bytearray(_permute16(buf, INV_SWAP16))
        for j in range(16):
            buf[j] ^= KEY[j]
        for i in range(0, 16, 4):
            val = struct.unpack_from('<I', buf, i)[0]
            struct.pack_into('<I', buf, i, _rot32(val, i + 1, left=True))
        data[pos:pos+16] = buf
        pos += 16
        rem -= 16

    if rem > 0:
        for j in range(rem):
            data[pos + j] ^= KEY[j]

    return bytes(data)
