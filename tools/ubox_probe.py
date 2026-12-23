"""Checkout-only read-only UBox diagnostic for Issue #32 (XG-23 / WT08).

Supports three strictly read-only modes when --live is passed:
1. --watch-activity SECONDS: passive cloud-only polling of device/list/v2
   (zero P4P/UDP traffic, zero camera wakes) to verify whether controlled motion
   advances dynamic_info.latest_active_utc.
2. --check-push-notifications: opt-in cloud-only check of
   POST /api/user/qry/push/get_notifications (two consecutive reads to detect
   any server-side drain behavior; zero P4P/UDP traffic, zero camera wakes).
3. Bounded P4P/KCP/RDT read-only session matching UBox 1.1.372 wake/relay
   semantics (quorum directory with per-slot IPv4 flags/ports, multi-relay wake
   waiting for 0x00421202 byte-56 status == 2, 16 s binding to the single ready
   endpoint, 0x00421206 login info, 0x03c0/0x03c1 advanced settings, optional SD
   listing 0x0100/0x0101, optional verified file download 0x0104..0x0107, and
   optional measured reconnect gap).

Never sends write IOCTRLs, never accesses Ucon credentials or portals, and
redacts accounts, passwords, tokens, UIDs (including 4-char prefixes), camera
names and relay IPs.
"""
import argparse
import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import re
import secrets
import struct
import sys
import tempfile
import time
from collections import Counter
from dataclasses import dataclass
from ipaddress import IPv4Address
from pathlib import Path
from socket import AF_INET, SOCK_DGRAM, socket
from zoneinfo import ZoneInfo

import httpx

from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_discovery, dl04_sd
from ucon_trailcam_smtp.camera.contracts import CameraError, Reason, Recording, Stage
from ucon_trailcam_smtp.camera.dl04_discovery import DirectoryEvidence, relay_address
from ucon_trailcam_smtp.camera.dl04_metrics import Meter
from ucon_trailcam_smtp.camera.dl04_relay import parse_capture_mode
from ucon_trailcam_smtp.camera_smtp import named_zone
from ucon_trailcam_smtp.camera_telemetry import device_info as cloud_device_info
from ucon_trailcam_smtp.camera_telemetry import flag, integer
from ucon_trailcam_smtp.cloud_api import ApiError, _extract_session, list_devices, post_json
from ucon_trailcam_smtp.cloud_providers import DisallowedApiHostError, get_provider, resolve_api_origin
from ucon_trailcam_smtp.devices import _online_state
from ucon_trailcam_smtp.h4_compat import matches_requested_conv
from ucon_trailcam_smtp.local_credentials import CredentialError
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE
from ucon_trailcam_smtp.safe_diagnostics import cloud_fields, error_fields
from ucon_trailcam_smtp.ucon_auth import read_credentials

_MAX_FRAME = 2 * 1024 * 1024
_FILE_BLOCK_SIZE = 1200
_WAKE_INTERVAL_S = 0.5
_WAKE_ROUNDS = 30
_BIND_TIMEOUT_S = 16.0
_BIND_INTERVAL_S = 1.0
_SOF_MARKERS = frozenset((
    0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF,
))
_MEDIA_TYPES = {
    'mp4': (1, 32 * 1024 * 1024),
    'jpeg': (2, 16 * 1024 * 1024),
    'still': (3, 16 * 1024 * 1024),
}
_FW_RE = re.compile(r'\b\d{2,5}\.\d+\.\d+\.\d+(?:[.-][A-Za-z0-9]+)?\b')
_ASCII_RUN_RE = re.compile(rb'[ -~]{3,48}')
_IPV4_RE = re.compile(r'^\d{1,3}(?:\.\d{1,3}){3}$')
_MAC_RE = re.compile(r'^[0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5}$')
_LONG_DIGITS_RE = re.compile(r'\d{10,}')
_AP_SSID_RE = re.compile(r'^(?:ubox|ucon)_', re.IGNORECASE)


@dataclass(frozen=True)
class FileOffer:
    size: int
    md5_digest: bytes
    reported_name: str


def _utc_iso(epoch: int) -> str:
    return dt.datetime.fromtimestamp(epoch, dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def _local_iso(epoch: int, zone: ZoneInfo) -> str:
    return dt.datetime.fromtimestamp(epoch, zone).isoformat()


def _forbidden_tokens(secrets_to_scrub: tuple[str, ...], uid: str = '') -> tuple[str, ...]:
    tokens: list[str] = []
    for item in secrets_to_scrub:
        if isinstance(item, str) and len(item) >= 4:
            low = item.lower()
            if low not in tokens:
                tokens.append(low)
    if isinstance(uid, str) and len(uid) >= 4:
        for part in (uid.lower(), uid[:4].lower(), uid[-4:].lower()):
            if len(part) >= 4 and part not in tokens:
                tokens.append(part)
    return tuple(tokens)


def _is_scrubbed_text(text: str, forbidden: tuple[str, ...]) -> bool:
    low = text.lower()
    if _AP_SSID_RE.match(text):
        return True
    return any(secret in low for secret in forbidden)


def _extract_safe_ascii(raw: bytes, *, secrets_to_scrub: tuple[str, ...] = (),
                        uid: str = '') -> tuple[list[str], list[str]]:
    """Extract only safe firmware version tokens and short non-sensitive ASCII labels."""
    forbidden = _forbidden_tokens(secrets_to_scrub, uid)
    firmwares: list[str] = []
    labels: list[str] = []
    for match in _ASCII_RUN_RE.finditer(raw):
        text = match.group(0).decode('ascii').strip()
        if not text:
            continue
        if _is_scrubbed_text(text, forbidden):
            continue
        for fw in _FW_RE.findall(text):
            if fw not in firmwares:
                firmwares.append(fw)
        if (_IPV4_RE.fullmatch(text) or _MAC_RE.fullmatch(text)
                or _LONG_DIGITS_RE.search(text) or '@' in text or '://' in text):
            continue
        if len(text) <= 40 and text not in labels:
            labels.append(text)
    return firmwares[:8], labels[:12]


def parse_device_info_961(body: bytes, *, secrets_to_scrub: tuple[str, ...] = (),
                          uid: str = '', cloud_model_num: str | None = None) -> dict[str, object]:
    """Parse allowlisted non-sensitive fields from a 0x03C1 (961) advanced-settings reply."""
    forbidden = _forbidden_tokens(secrets_to_scrub, uid)
    firmwares, labels = _extract_safe_ascii(body, secrets_to_scrub=secrets_to_scrub, uid=uid)
    result: dict[str, object] = {
        'body_bytes': len(body),
        'payload_bytes': max(0, len(body) - 16),
        'firmware_versions': firmwares,
        'ascii_labels': labels,
    }
    if len(body) != 368:
        result['unexpected_size'] = True
        return result
    raw_mode = body[:16].split(b'\x00', 1)[0].decode('ascii', errors='ignore').strip()
    if raw_mode and _is_scrubbed_text(raw_mode, forbidden):
        raw_mode = ''
    payload = body[16:]
    raw_mfg = payload[:16].split(b'\x00', 1)[0].decode('ascii', errors='ignore').strip()
    if raw_mfg and _is_scrubbed_text(raw_mfg, forbidden):
        raw_mfg = ''
    sd_total, sd_free = struct.unpack_from('<II', payload, 24)
    ver_u32 = struct.unpack_from('<I', payload, 16)[0]
    ver_suffix = f'{payload[18]}.{payload[17]}.{payload[16]}'
    if isinstance(cloud_model_num, str) and cloud_model_num.isdigit():
        ver_full = f'{cloud_model_num}.{ver_suffix}'
    else:
        ver_full = f'{payload[19]}.{ver_suffix}'
    result.update(
        device_mode=raw_mode or None,
        manufacturer=raw_mfg or None,
        version_raw_u32=ver_u32,
        version_raw_bytes=list(payload[16:24]),
        local_version_suffix=ver_suffix,
        local_version_full=ver_full,
        sd_total_mib=sd_total,
        sd_free_mib=sd_free,
        sd_space_valid=sd_free <= sd_total,
        marker_0x7e=payload[32] == 0x7E,
        motion_sensitivity=payload[36],
        alarm=payload[37],
        rec_rule=payload[38],
        audio_codec=payload[39],
        pir=payload[40],
        audio_candidates=[payload[42], payload[43]],
        local_version_4g_u32=struct.unpack_from('<I', payload, 100)[0],
        pir_alarm=payload[196],
        video_to_sd=payload[197],
        human_det=payload[247],
        mic_mute=payload[256],
    )
    return result


def inspect_access_reply(plain: bytes, *, secrets_to_scrub: tuple[str, ...] = (),
                         uid: str = '') -> dict[str, object]:
    """Extract allowlisted login-status, device-type and capture-mode fields from 0x00421206."""
    firmwares, _ = _extract_safe_ascii(plain, secrets_to_scrub=secrets_to_scrub, uid=uid)
    mode = parse_capture_mode(plain)
    info: dict[str, object] = {
        'reply_bytes': len(plain),
        'login_status': struct.unpack_from('<h', plain, 40)[0] if len(plain) >= 42 else None,
        'capture_mode': str(mode),
        'byte_413': plain[wire.ACCESS_CAPTURE_MODE_OFFSET] if len(plain) == wire.ACCESS_REPLY_SIZE else None,
        'firmware_versions': firmwares,
    }
    if len(plain) == wire.ACCESS_REPLY_SIZE:
        main_mask = struct.unpack_from('<I', plain, 176)[0]
        info['main_mask'] = main_mask
        if main_mask != 255:
            model_num_u16 = struct.unpack_from('<H', plain, 84)[0]
            hw_pkg_u16 = struct.unpack_from('<H', plain, 86)[0]
            full_fw_u32 = struct.unpack_from('<I', plain, 388)[0]
            fw_suffix = f'{plain[390]}.{plain[389]}.{plain[388]}'
            info.update(
                model_num_u16=model_num_u16,
                hw_pkg_u16=hw_pkg_u16,
                raw_device_type=plain[105],
                ex_mask_1=struct.unpack_from('<I', plain, 168)[0],
                ex_mask_2=struct.unpack_from('<I', plain, 172)[0],
                full_fw_ver_u32=full_fw_u32,
                full_fw_ver_decoded=(f'{model_num_u16}.{fw_suffix}' if model_num_u16 else fw_suffix),
                fw_ver_4g_u32=struct.unpack_from('<I', plain, 392)[0],
                vrexttype=plain[411],
                uconmode=plain[413],
                recmode=plain[414],
                recduration=plain[415],
                pic_size=plain[420],
            )
    return info


def ubox_directory_endpoints(packet: bytes, uid: bytes) -> tuple[tuple[str, int], ...]:
    """Parse UBox 0x00821052 directory IPv4 slots using per-slot flags (Q[52+i]) and ports (Q[56+2i])."""
    if len(packet) != dl04_discovery._REPLY_SIZE:
        return ()
    plain = packet if packet.startswith(wire.MAGIC) else wire.decode(packet)
    if (plain is None or int.from_bytes(plain[4:6], 'little') != dl04_discovery._REPLY_SIZE - 16
            or wire.command(plain) != wire.DIRECTORY_REPLY or plain[20:40] != uid):
        return ()
    endpoints: dict[tuple[str, int], None] = {}
    for i in range(4):
        slot = plain[72 + 4 * i:76 + 4 * i]
        if slot == bytes(4):
            continue
        try:
            ip = str(relay_address(str(IPv4Address(slot))))
        except CameraError:
            return ()
        if not (plain[52 + i] & 1):
            continue
        port = struct.unpack_from('>H', plain, 56 + 2 * i)[0]
        if not 1 <= port <= 65535:
            return ()
        endpoints[(ip, port)] = None
    return tuple(endpoints)


def _agree_endpoints(rows: list[tuple[tuple[str, int], ...]],
                     report: DirectoryEvidence) -> tuple[tuple[str, int], ...]:
    valid = [row for row in rows if row]
    report.replies = len(valid)
    if not valid:
        return ()
    counts = Counter(valid)
    ranked = sorted(counts.items(), key=lambda item: (-item[1], valid.index(item[0])))
    selected, top = ranked[0]
    if top < dl04_discovery._QUORUM or (len(ranked) > 1 and ranked[1][1] == top):
        return ()
    report.agreeing = top
    report.candidates = len(selected)
    report.eligible = len(selected)
    return selected


async def _query_ubox_master(master: str, request: bytes, uid: bytes,
                             report: DirectoryEvidence) -> tuple[tuple[str, int], ...]:
    loop = asyncio.get_running_loop()
    try:
        async with asyncio.timeout(2):
            with socket(AF_INET, SOCK_DGRAM) as sock:
                sock.setblocking(False)
                await loop.sock_connect(sock, (master, dl04_discovery._PORT))
                await loop.sock_sendall(sock, request)
                report.udp.send(len(request))
                for _ in range(4):
                    packet = await loop.sock_recv(sock, dl04_discovery._REPLY_SIZE + 1)
                    report.udp.receive(len(packet), dl04_discovery._REPLY_SIZE + 1)
                    if endpoints := ubox_directory_endpoints(packet, uid):
                        return endpoints
                    report.rejected += 1
    except TimeoutError:
        report.query_timeouts += 1
    except OSError:
        pass
    return ()


async def discover_ubox_relays(uid: str, report: DirectoryEvidence) -> tuple[tuple[str, int], ...]:
    """Return quorum-corroborated public-unicast (ip, port) relay endpoints via pinned UBIA masters."""
    started = time.monotonic()
    try:
        request = wire.directory_query(uid)
        uid_field = wire.field(uid, 20)
        addresses = await asyncio.gather(
            *(dl04_discovery._resolve(i, pin, report)
              for i, pin in enumerate(dl04_discovery._MASTER_PINS, 1))
        )
        report.dns_ms = round((time.monotonic() - started) * 1000)
        masters = dict.fromkeys(ip for ip in addresses if ip)
        report.masters = len(masters)
        if len(masters) < dl04_discovery._QUORUM:
            return ()
        sent = time.monotonic()

        async def timed(master: str) -> tuple[tuple[tuple[str, int], ...], int]:
            row = await _query_ubox_master(master, request, uid_field, report)
            return row, round((time.monotonic() - sent) * 1000)

        observations = await asyncio.gather(*(timed(master) for master in masters))
        report.queries_ms = round((time.monotonic() - sent) * 1000)
        report.first_valid_ms = min((ms for row, ms in observations if row), default=None)
        selected = _agree_endpoints([row for row, _ in observations], report)
        if selected:
            times = sorted(ms for row, ms in observations if row == selected)
            report.third_agreeing_ms = times[dl04_discovery._QUORUM - 1]
        return selected
    finally:
        report.elapsed_ms = round((time.monotonic() - started) * 1000)


def ubox_request_packet(uid: bytes, password: bytes, conv: bytes, local: tuple[str, int], *,
                        client_flag: int = 0, device_user: str = 'admin',
                        session_seconds: int = 0x9C2D) -> bytes:
    """Build 0x00241205 P4P access request matching UBox 1.1.372 field layout."""
    if type(client_flag) is not int or not 0 <= client_flag <= 255:
        raise CameraError(Stage.OPEN, Reason.INVALID)
    user_field = wire.field(device_user, 16)
    body = bytearray(108)
    body[0] = 1
    struct.pack_into('>4sH', body, 12, IPv4Address(local[0]).packed, local[1])
    body[24:44] = uid
    body[44:60] = password
    body[66] = client_flag
    body[72:76] = conv
    body[76:92] = user_field
    body[92:96] = b'\x09\x00\x00\x01'
    struct.pack_into('<I', body, 100, session_seconds & 0xFFFFFFFF)
    return wire.encode(0x00241205, bytes(body))


def parse_file_offer(body: bytes, *, max_bytes: int) -> FileOffer:
    """Decode a 0x0105 (261) file metadata reply without assuming DL04-only filenames."""
    if len(body) < 28:
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    name_len, checksum_flag = body[6], body[7]
    if not 1 <= name_len <= len(body) - 28 or checksum_flag != 0:
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    size = struct.unpack_from('<I', body, 8)[0]
    digest = body[12:28]
    raw_name = body[28:28 + name_len]
    if not 0 < size <= max_bytes or not any(digest) or not all(32 <= b <= 126 for b in raw_name):
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    name = raw_name.decode('ascii')
    if '/' in name or '\\' in name or '..' in name:
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    return FileOffer(size, digest, name)


def file_offer_request(recording: Recording, media_type: int) -> bytes:
    return struct.pack('<4I5xB2xIHBB', 3, 0, 16, 260, media_type,
                       recording.start_time, recording.length, recording.src_event, recording.src_status)


def file_data_request(recording: Recording, media_type: int, size: int) -> bytes:
    blocks = (size + _FILE_BLOCK_SIZE - 1) // _FILE_BLOCK_SIZE
    return struct.pack('<4I4xIBB1202xIII', 3, 0, 1224, 262,
                       recording.start_time, 0, media_type, blocks, 0, size)


class FileReassembler:
    """Reassemble and MD5-verify a 0x0107 (263) SD media transfer."""

    def __init__(self, recording: Recording, offer: FileOffer, media_type: int):
        self.recording = recording
        self.offer = offer
        self.media_type = media_type
        self.expected_blocks = (offer.size + _FILE_BLOCK_SIZE - 1) // _FILE_BLOCK_SIZE
        self.blocks: dict[int, bytes] = {}
        self.duplicates = 0

    @property
    def complete(self) -> bool:
        return len(self.blocks) == self.expected_blocks

    def add(self, body: bytes) -> None:
        if len(body) < 24:
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        stamp = struct.unpack_from('<I', body, 4)[0]
        mtype = body[10]
        offset, size = struct.unpack_from('<II', body, 16)
        if stamp != self.recording.start_time or mtype != self.media_type:
            raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
        if (offset >= self.offer.size or offset % _FILE_BLOCK_SIZE != 0
                or size != min(_FILE_BLOCK_SIZE, self.offer.size - offset)):
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        payload = body[24:]
        if len(payload) not in (size, _FILE_BLOCK_SIZE):
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        chunk = payload[:size]
        previous = self.blocks.get(offset)
        if previous is not None:
            if previous != chunk:
                raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
            self.duplicates += 1
            return
        self.blocks[offset] = chunk

    def verified_bytes(self) -> bytes:
        if not self.complete:
            raise CameraError(Stage.DOWNLOAD, Reason.INCOMPLETE)
        data = b''.join(self.blocks[off] for off in range(0, self.offer.size, _FILE_BLOCK_SIZE))
        if hashlib.md5(data, usedforsecurity=False).digest() != self.offer.md5_digest:
            raise CameraError(Stage.DOWNLOAD, Reason.CHECKSUM)
        return data


def verify_media_bytes(data: bytes, medium: str) -> dict[str, object]:
    if medium == 'mp4':
        if len(data) < 16 or data[4:8] != b'ftyp':
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        box_size = int.from_bytes(data[:4], 'big')
        if not 16 <= box_size <= len(data):
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        brand = data[8:12].decode('ascii', errors='replace')
        return {'format': 'mp4', 'brand': brand}
    if not data.startswith(b'\xff\xd8') or not data.endswith(b'\xff\xd9'):
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    cursor = 2
    while cursor < len(data) - 4 and data[cursor] == 0xFF:
        while cursor < len(data) and data[cursor] == 0xFF:
            cursor += 1
        if cursor + 2 >= len(data) or data[cursor] in (0x00, 0xD8, 0xD9, 0xDA):
            break
        marker = data[cursor]
        size = int.from_bytes(data[cursor + 1:cursor + 3], 'big')
        if size < 2 or cursor + 1 + size > len(data):
            break
        if marker in _SOF_MARKERS and size >= 8:
            height, width = struct.unpack_from('>HH', data, cursor + 4)
            if width and height:
                return {'format': 'jpeg', 'width': width, 'height': height}
        cursor += 1 + size
    raise CameraError(Stage.DOWNLOAD, Reason.INVALID)


def save_verified_private(data: bytes, destination: Path) -> None:
    """Atomically publish a new mode-0600 file; refuse overwriting an existing path."""
    if os.path.lexists(destination):
        raise ValueError('Output path already exists')
    if not destination.parent.is_dir():
        raise ValueError('Output parent directory does not exist')
    partial: Path | None = None
    try:
        fd, raw_name = tempfile.mkstemp(prefix='.ubox-probe-', suffix='.part', dir=destination.parent)
        partial = Path(raw_name)
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, 'wb') as out:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        os.link(partial, destination)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)


def _drain_frames(buffer: bytearray, message: bytes) -> list[tuple[int, int, int, bytes]]:
    buffer.extend(message)
    frames: list[tuple[int, int, int, bytes]] = []
    while len(buffer) >= 16:
        kind, channel, size, code = struct.unpack_from('<4I', buffer)
        if size + 16 > _MAX_FRAME:
            raise CameraError(Stage.OPEN, Reason.INVALID)
        if len(buffer) < size + 16:
            break
        keep_body = ((kind, code) in ((4, 961), (4, 257), (4, 261))
                     or (kind in (4, 0x1000004) and code == 263))
        if keep_body and kind == 0x1000004 and (channel or code != 263):
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        body = bytes(buffer[16:16 + size]) if keep_body else b''
        del buffer[:16 + size]
        frames.append((kind, code, size, body))
    return frames


class _ProbeSocket:
    """Metered UDP socket supporting multi-peer wake (sendto/recvfrom) and connected session I/O."""

    def __init__(self, udp, meter: Meter):
        self.udp = udp
        self.meter = meter

    def settimeout(self, seconds: float) -> None:
        self.udp.settimeout(seconds)

    def connect(self, address: tuple[str, int]) -> None:
        self.udp.connect(address)

    def getsockname(self) -> tuple[str, int]:
        return self.udp.getsockname()

    def close(self) -> None:
        self.udp.close()

    def _record_sent(self, size: int) -> int:
        for counters in self.meter.counters():
            counters.send(size)
        return size

    def _record_received(self, packet: bytes, limit: int) -> bytes:
        for counters in self.meter.counters():
            counters.receive(len(packet), limit)
        self.meter.oversized += int(len(packet) > wire.MAX_PACKET)
        return packet

    def sendto(self, packet: bytes, address: tuple[str, int]) -> int:
        return self._record_sent(self.udp.sendto(packet, address))

    def recvfrom(self, limit: int) -> tuple[bytes, tuple[str, int]]:
        packet, sender = self.udp.recvfrom(limit)
        return self._record_received(packet, limit), sender

    def send(self, packet: bytes) -> int:
        return self._record_sent(self.udp.send(packet))

    def recv(self, limit: int) -> bytes:
        return self._record_received(self.udp.recv(limit), limit)


def _normalize_endpoint(endpoint: str | tuple[str, int]) -> tuple[str, int]:
    if isinstance(endpoint, str):
        return (str(relay_address(endpoint)), 20001)
    if (isinstance(endpoint, tuple) and len(endpoint) == 2
            and isinstance(endpoint[0], str) and type(endpoint[1]) is int
            and 1 <= endpoint[1] <= 65535):
        return (str(relay_address(endpoint[0])), endpoint[1])
    raise CameraError(Stage.OPEN, Reason.INVALID)


class UBoxReadOnlySession:
    """Single-use strictly read-only P4P/KCP/RDT session matching UBox 1.1.372 wake semantics."""

    def __init__(self, uid: str, password: str, *,
                 relay: str | tuple[str, int],
                 alternatives: tuple[str | tuple[str, int], ...] = (),
                 client_flag: int = 0,
                 device_user: str = 'admin',
                 cloud_model_num: str | None = None,
                 wake_rounds: int = _WAKE_ROUNDS,
                 bind_timeout_s: float = _BIND_TIMEOUT_S,
                 clock=time.monotonic,
                 socket_factory=None,
                 secrets_to_scrub: tuple[str, ...] = ()):
        self._uid_str = uid
        self._uid = wire.field(uid, 20)
        self._password = wire.field(password, 16)
        self._device_user = device_user or 'admin'
        wire.field(self._device_user, 16)
        self._cloud_model_num = cloud_model_num
        self._peers = tuple(dict.fromkeys(
            _normalize_endpoint(ep) for ep in (relay, *alternatives)
        ))
        if not self._peers or len(self._peers) > 4:
            raise CameraError(Stage.OPEN, Reason.INVALID)
        self._client_flag = client_flag
        self._wake_rounds = wake_rounds
        self._bind_timeout_s = bind_timeout_s
        self._clock = clock
        self._socket_factory = socket_factory or (lambda: socket(AF_INET, SOCK_DGRAM))
        self._scrub = (uid, password, *secrets_to_scrub)
        self.meter = Meter(clock=clock)
        self._udp: _ProbeSocket | None = None
        self._alive: bytes | None = None
        self._kcp = None
        self._outgoing: list[bytes] = []
        self._buffer = bytearray()
        self._clock_start = 0.0
        self._next_bind = 0.0
        self._start = 0.0
        self._used = False
        self.access_reply: dict[str, object] | None = None
        self.device_info: dict[str, object] | None = None
        self.evidence: dict[str, object] = {
            'phase': 'initial',
            'client_flag': client_flag,
            'eligible_relays': len(self._peers),
            'wake_rounds': 0,
            'wakes': 0,
            'wake_replies': 0,
            'wake_status_counts': {},
            'wake_status_trace': [],
            'ignored_wake_senders': 0,
            'first_wake_reply_ms': None,
            'wake_ack_ms': None,
            'relay_rank': None,
            'requests': 0,
            'bind_reply_cmds': {},
            'access_reply_seen': False,
            'alive_seen': False,
            'bound_ms': None,
            'preview_seen': False,
            'first_media_ms': None,
            'kcp_datagrams': 0,
            'rejected_kcp': 0,
            'udp_sent_bytes': 0,
            'udp_received_bytes': 0,
            'close': 'not_bound',
            'reply_bytes': None,
            'status_zero': None,
            'conversation_echo': None,
            'route_echo': None,
            'binding_echo': None,
            'close_ms': None,
            'local_closed': False,
        }

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _send(self, packet: bytes) -> None:
        assert self._udp is not None
        self._udp.settimeout(0.1)
        if self._udp.send(packet) != len(packet):
            raise CameraError(Stage.OPEN, Reason.FAILED)

    def _receive(self, deadline: float, *, poll_until: float | None = None) -> bytes | None:
        assert self._udp is not None
        remaining = (deadline if poll_until is None else min(deadline, poll_until)) - self._clock()
        if remaining <= 0:
            return None
        self._udp.settimeout(remaining)
        try:
            packet = self._udp.recv(wire.MAX_PACKET + 1)
        except TimeoutError:
            return None
        return wire.decode(packet) if self._clock() < deadline else None

    def _observe_access(self, plain: bytes) -> None:
        if wire.command(plain) == wire.ACCESS_REPLY:
            self.evidence['access_reply_seen'] = True
            if self.access_reply is None:
                self.access_reply = inspect_access_reply(
                    plain, secrets_to_scrub=self._scrub, uid=self._uid_str,
                )

    def _wake(self) -> None:
        """Wake all eligible relays per round until one returns 0x00421202 with byte-56 status == 2."""
        self.evidence['phase'] = 'wake'
        self.meter.start('wake')
        wake_pkt = wire.wake(self._uid)
        peer_ranks = {peer: rank for rank, peer in enumerate(self._peers, 1)}
        self._udp = _ProbeSocket(self._socket_factory(), self.meter)
        deadline = self._clock() + (self._wake_rounds * _WAKE_INTERVAL_S)
        status_counts: dict[str, int] = self.evidence['wake_status_counts']  # type: ignore[assignment]
        trace: list[dict[str, int]] = self.evidence['wake_status_trace']  # type: ignore[assignment]

        for _ in range(self._wake_rounds):
            now = self._clock()
            if now >= deadline:
                break
            round_sent = 0
            self._udp.settimeout(0.1)
            for peer in self._peers:
                try:
                    if self._udp.sendto(wake_pkt, peer) == len(wake_pkt):
                        self.evidence['wakes'] = int(self.evidence['wakes']) + 1
                        round_sent += 1
                except OSError:
                    continue
            if round_sent == 0:
                raise CameraError(Stage.OPEN, Reason.UNAVAILABLE)
            self.evidence['wake_rounds'] = int(self.evidence['wake_rounds']) + 1

            until = min(deadline, self._clock() + _WAKE_INTERVAL_S)
            while self._clock() < until:
                remaining = min(deadline, until) - self._clock()
                if remaining <= 0:
                    break
                self._udp.settimeout(remaining)
                try:
                    packet, sender = self._udp.recvfrom(wire.MAX_PACKET + 1)
                except TimeoutError:
                    break
                if self._clock() >= deadline:
                    break
                rank = peer_ranks.get(sender)
                if rank is None:
                    self.evidence['ignored_wake_senders'] = int(self.evidence['ignored_wake_senders']) + 1
                    continue
                reply = wire.decode(packet)
                if (not reply or len(reply) != 68 or wire.command(reply) != wire.WAKE_REPLY
                        or reply[36:56] != self._uid):
                    continue
                ms = round((self._clock() - self._start) * 1000)
                count = reply[16]
                status = reply[56]
                self.evidence['wake_replies'] = int(self.evidence['wake_replies']) + 1
                status_key = str(status) if count > 0 else f'zero_count:{status}'
                status_counts[status_key] = status_counts.get(status_key, 0) + 1
                if len(trace) < 32:
                    trace.append({'rank': rank, 'count': count, 'status': status, 'ms': ms})
                if self.evidence['first_wake_reply_ms'] is None:
                    self.evidence['first_wake_reply_ms'] = ms
                if count > 0 and status == 2:
                    self.evidence['wake_ack_ms'] = ms
                    self.evidence['relay_rank'] = rank
                    # Lock the UDP socket onto the single verified ready relay endpoint.
                    self._udp.connect(sender)
                    return
        raise CameraError(Stage.OPEN, Reason.TIMEOUT)

    def _bind(self, conv: bytes) -> bytes:
        assert self._udp is not None
        self.evidence['phase'] = 'binding'
        self.meter.start('binding')
        req = ubox_request_packet(
            self._uid, self._password, conv, self._udp.getsockname(),
            client_flag=self._client_flag,
            device_user=self._device_user,
            session_seconds=int(self._start),
        )
        reply_cmds: dict[str, int] = self.evidence['bind_reply_cmds']  # type: ignore[assignment]
        deadline = self._clock() + self._bind_timeout_s
        while self._clock() < deadline:
            self._send(req)
            self.evidence['requests'] = int(self.evidence['requests']) + 1
            until = min(deadline, self._clock() + _BIND_INTERVAL_S)
            while self._clock() < until:
                reply = self._receive(deadline, poll_until=until)
                if reply is None:
                    continue
                cmd_key = f'0x{wire.command(reply):08x}'
                reply_cmds[cmd_key] = reply_cmds.get(cmd_key, 0) + 1
                self._observe_access(reply)
                if matches_requested_conv(reply, conv):
                    self.evidence['alive_seen'] = True
                    self.evidence['bound_ms'] = round((self._clock() - self._start) * 1000)
                    return reply
        raise CameraError(Stage.OPEN, Reason.TIMEOUT)

    def _flush(self) -> None:
        assert self._kcp is not None and self._alive is not None
        self._kcp.flush()
        for data in self._outgoing:
            self._send(wire.encode(0x00241409, data, route=self._alive[6:8]))
        self._outgoing.clear()

    def _batch(self, *messages: bytes) -> None:
        assert self._kcp is not None
        for msg in messages:
            self._kcp.enqueue(msg)
        self._flush()

    def _poll(self, deadline: float) -> list[tuple[int, int, int, bytes]]:
        assert self._kcp is not None and self._alive is not None
        now = self._clock()
        if now >= self._next_bind:
            self._send(wire.bind(self._alive))
            self._next_bind = now + 1.0
        self._kcp.update(int((now - self._clock_start) * 1000))
        self._flush()
        reply = self._receive(deadline, poll_until=now + 0.02)
        if not reply:
            return []
        cmd = wire.command(reply)
        if cmd == wire.ACCESS_REPLY:
            self._observe_access(reply)
            return []
        if cmd != wire.RELAY_DATA:
            return []
        if not wire.valid_segments(reply[16:], int.from_bytes(self._alive[24:28], 'little')):
            self.evidence['rejected_kcp'] = int(self.evidence['rejected_kcp']) + 1
            return []
        self._kcp.receive(reply[16:])
        self.evidence['kcp_datagrams'] = int(self.evidence['kcp_datagrams']) + 1
        self._flush()
        frames: list[tuple[int, int, int, bytes]] = []
        while message := self._kcp.get_received():
            frames.extend(_drain_frames(self._buffer, message))
        return frames

    def open(self) -> dict[str, object]:
        if self._used:
            raise CameraError(Stage.OPEN, Reason.CLOSED)
        self._used = True
        self._start = self._clock()
        self._wake()
        self._alive = self._bind(secrets.token_bytes(4))
        self._send(wire.bind(self._alive))
        self._clock_start = self._clock()
        self._next_bind = self._clock_start + 1.0

        from kcp.extension import KCP
        self._kcp = KCP(
            int.from_bytes(self._alive[24:28], 'little', signed=True),
            no_delay=True, update_interval=10, resend_count=0, no_congestion_control=True,
            send_window_size=128, receive_window_size=256,
        )
        outgoing = self._outgoing
        self._kcp.include_outbound_handler(lambda _, data: outgoing.append(data))

        self.evidence['phase'] = 'media'
        media_deadline = self._clock_start + 5.0
        min_wait = self._clock_start + 1.6
        while self._clock() < media_deadline:
            frames = self._poll(media_deadline)
            for kind, _, size, _ in frames:
                if kind == 0x11 and size > 16:
                    self.evidence['preview_seen'] = True
                    if self.evidence['first_media_ms'] is None:
                        self.evidence['first_media_ms'] = round((self._clock() - self._start) * 1000)
            if self.evidence['preview_seen'] or self._clock() >= min_wait:
                break

        self.evidence['phase'] = 'device_info'
        self._batch(dl04_sd.SETTINGS)
        info_deadline = self._clock() + 15.0
        while self._clock() < info_deadline:
            for kind, code, _, body in self._poll(info_deadline):
                if kind == 4 and code == 961:
                    self.device_info = parse_device_info_961(
                        body,
                        secrets_to_scrub=self._scrub,
                        uid=self._uid_str,
                        cloud_model_num=self._cloud_model_num,
                    )
                    self.evidence['phase'] = 'ready'
                    return self.device_info
        raise CameraError(Stage.OPEN, Reason.TIMEOUT)

    def _settle(self, seconds: float) -> None:
        until = self._clock() + seconds
        while self._clock() < until:
            self._poll(until)

    def list_recordings(self, begin: int, end: int) -> tuple[tuple[Recording, ...], dict[str, object]]:
        if self._kcp is None or self.evidence['phase'] != 'ready':
            raise CameraError(Stage.LIST, Reason.CLOSED)
        req = dl04_sd.list_request(begin, end)
        list_ev = dl04_sd.ListEvidence()
        inventory = dl04_sd.Inventory(begin, end, list_ev)
        self.evidence['phase'] = 'preparing_list'
        self._settle(0.4)
        self._batch(dl04_sd.STOP_LIVE)
        self._settle(0.03)
        self.evidence['phase'] = 'listing'
        self._batch(req, dl04_sd.SETTINGS)
        deadline = self._clock() + 20.0
        while self._clock() < deadline:
            for kind, code, _, body in self._poll(deadline):
                if (kind, code) == (4, 257):
                    inventory.add(body)
            if inventory.complete:
                drain_until = min(deadline, self._clock() + dl04_sd.DRAIN_SECONDS)
                while self._clock() < drain_until:
                    for kind, code, _, body in self._poll(drain_until):
                        if (kind, code) == (4, 257):
                            inventory.add(body)
                self.evidence['phase'] = 'listed'
                break
        pages = inventory.finish()
        all_rows = tuple(row for page in pages for row in page.records)
        in_window = tuple(row for row in all_rows if begin <= row.start_time < end)
        return in_window, {
            'pages': list_ev.pages,
            'total': list_ev.total,
            'unique': list_ev.unique,
            'duplicates': list_ev.duplicates,
            'in_window': len(in_window),
            'outside_window': len(all_rows) - len(in_window),
        }

    def download_file(self, recording: Recording, medium: str) -> tuple[bytes, dict[str, object]]:
        if self._kcp is None or self.evidence['phase'] != 'listed':
            raise CameraError(Stage.DOWNLOAD, Reason.CLOSED)
        media_type, max_bytes = _MEDIA_TYPES[medium]
        self.evidence['phase'] = 'file_offer'
        self._batch(file_offer_request(recording, media_type))
        offer: FileOffer | None = None
        offer_deadline = self._clock() + 15.0
        while offer is None and self._clock() < offer_deadline:
            for kind, code, _, body in self._poll(offer_deadline):
                if kind == 4 and code == 261:
                    offer = parse_file_offer(body, max_bytes=max_bytes)
                    break
        if offer is None:
            raise CameraError(Stage.DOWNLOAD, Reason.TIMEOUT)

        self.evidence['phase'] = 'file_data'
        transfer = FileReassembler(recording, offer, media_type)
        self._batch(file_data_request(recording, media_type, offer.size))
        data_deadline = self._clock() + 45.0
        drain: float | None = None
        while self._clock() < (drain or data_deadline):
            for kind, code, _, body in self._poll(drain or data_deadline):
                if kind in (4, 0x1000004) and code == 263:
                    transfer.add(body)
            if transfer.complete and drain is None:
                drain = min(data_deadline, self._clock() + dl04_sd.DRAIN_SECONDS)
        data = transfer.verified_bytes()
        fmt = verify_media_bytes(data, medium)
        self.evidence['phase'] = 'transferred'
        return data, {
            'medium': medium,
            'media_type': media_type,
            'offer_name': offer.reported_name,
            'bytes': len(data),
            'expected_blocks': transfer.expected_blocks,
            'received_blocks': len(transfer.blocks),
            'duplicate_blocks': transfer.duplicates,
            'md5_verified': True,
            'sha256': hashlib.sha256(data).hexdigest(),
            **fmt,
        }

    def _logout(self, alive: bytes) -> None:
        self.evidence['close'] = 'send_error'
        self._send(wire.logout(alive))
        self.evidence['close'] = 'receive_error'
        deadline = self._clock() + 1.5
        while self._clock() < deadline:
            reply = self._receive(deadline)
            if reply and wire.command(reply) == wire.CLOSE_REPLY:
                self.evidence['reply_bytes'] = len(reply)
                self.evidence['conversation_echo'] = alive[24:28] in reply[16:]
                if len(reply) in (124, 212):
                    self.evidence['route_echo'] = reply[58:60] == alive[12:14]
                    self.evidence['binding_echo'] = reply[60:68] == alive[20:28]
                if len(reply) in (52, 68, 124, 212):
                    self.evidence['status_zero'] = reply[16:20] == bytes(4)
                self.evidence['close'] = 'reply'
                return
        self.evidence['close'] = 'timeout'

    def close(self) -> None:
        self._used = True
        self._password = b''
        self._kcp = None
        self._buffer.clear()
        self._outgoing.clear()
        if self._udp is not None:
            closing = self._clock()
            try:
                if self._alive is not None:
                    self._logout(self._alive)
            finally:
                udp, self._udp, self._alive = self._udp, None, None
                self.evidence['udp_sent_bytes'] = self.meter.data.relay_udp.sent_bytes
                self.evidence['udp_received_bytes'] = self.meter.data.relay_udp.received_bytes
                udp.close()
                self.evidence['local_closed'] = True
                self.evidence['close_ms'] = round((self._clock() - closing) * 1000)


def select_ubox_device(devices: list[dict], *, uid: str | None = None,
                       model_num: str | None = None) -> tuple[int, dict]:
    """Select exactly one UBox device by explicit UID or unique cloud model_num."""
    if not isinstance(devices, list):
        raise ValueError('Invalid UBox device list')
    matches = []
    for idx, entry in enumerate(devices):
        if not isinstance(entry, dict) or not isinstance(entry.get('device_uid'), str):
            continue
        if uid is not None and entry['device_uid'] != uid:
            continue
        if model_num is not None and str(entry.get('model_num', '')) != model_num:
            continue
        matches.append((idx, entry))
    if len(matches) != 1:
        raise ValueError('Expected exactly one matching UBox device')
    return matches[0]


def _telemetry_summary(entry: dict, index: int, zone: ZoneInfo, baseline_active: int | None) -> dict[str, object]:
    uid = entry['device_uid']
    info = cloud_device_info(entry, uid) or {}
    latest = integer(info.get('latest_active_utc'), 1, 4102444800)
    delta = (latest - baseline_active) if (latest is not None and baseline_active is not None) else None
    return {
        'index': index,
        'model_num': entry.get('model_num') if isinstance(entry.get('model_num'), str) else None,
        'online_state': _online_state(info.get('online_state')),
        'battery': integer(info.get('battery'), 0, 100),
        'charging': flag(info.get('is_battery_charging')),
        'low_power': flag(info.get('is_low_power')),
        'signal': integer(info.get('signal'), 0, 255),
        'latest_active_utc': latest,
        'latest_active_local': _local_iso(latest, zone) if latest is not None else None,
        'activity_delta_s': delta,
    }


def _summarize_push_notification(item: object, uid_map: dict[str, tuple[int, str | None]],
                                 zone: ZoneInfo) -> dict[str, object]:
    if not isinstance(item, dict):
        return {'type': type(item).__name__}
    ev = item.get('device_event') if isinstance(item.get('device_event'), dict) else {}
    uid = ev.get('device_uid') or ev.get('uid') or item.get('device_uid') or item.get('uid')
    cam_index, model_num = uid_map.get(uid, (None, None)) if isinstance(uid, str) else (None, None)
    ev_utc = integer(ev.get('event_utc_sec'), 1, 4102444800)
    ev_type = ev.get('event_type')
    return {
        'item_keys': sorted(k for k in item.keys() if isinstance(k, str)),
        'device_event_keys': sorted(k for k in ev.keys() if isinstance(k, str)),
        'cam_index': cam_index,
        'model_num': model_num,
        'event_type': ev_type if isinstance(ev_type, (int, str)) and not isinstance(ev_type, bool) else None,
        'event_utc_sec': ev_utc,
        'event_local': _local_iso(ev_utc, zone) if ev_utc is not None else None,
    }


async def check_push_notifications(account: str, password: str, *, zone: ZoneInfo,
                                   transport=None, out=None) -> int:
    """Opt-in read-only probe of POST /api/user/qry/push/get_notifications (two passes, redacted)."""
    out = sys.stdout if out is None else out
    spec = get_provider('ubox')
    client_options = {'transport': transport} if transport is not None else {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, **client_options) as client:
        from uuid import uuid4
        app_uuid = str(uuid4())
        login = await post_json(
            client, spec.login_path, spec.headers(app_uuid),
            spec.login_body(account, wire_password(password)),
            'login', origin=spec.login_origin,
        )
        token, session_uuid = _extract_session(login, app_uuid)
        try:
            api_origin = resolve_api_origin(spec, login)
        except DisallowedApiHostError:
            raise ApiError('login: disallowed API host', stage='login',
                           diagnostic_kind='disallowed_host') from None
        headers = spec.headers(session_uuid, token)
        devices = await list_devices(client, headers, provider='ubox', origin=api_origin)
        uid_map: dict[str, tuple[int, str | None]] = {}
        if isinstance(devices, list):
            for idx, entry in enumerate(devices):
                if isinstance(entry, dict) and isinstance(entry.get('device_uid'), str):
                    mnum = entry.get('model_num')
                    uid_map[entry['device_uid']] = (idx, mnum if isinstance(mnum, str) else None)

        passes = []
        for pass_no in (1, 2):
            resp = await client.post(
                f'{api_origin}/api/user/qry/push/get_notifications',
                headers=headers,
                json={},
            )
            entry_out: dict[str, object] = {
                'pass': pass_no,
                'http_status': resp.status_code,
            }
            try:
                body = resp.json()
            except ValueError:
                entry_out['json_valid'] = False
            else:
                if isinstance(body, dict):
                    entry_out['code'] = body.get('code')
                    data = body.get('data')
                    if isinstance(data, dict):
                        entry_out['data_keys'] = sorted(k for k in data.keys() if isinstance(k, str))
                        raw_items = data.get('items')
                        if not isinstance(raw_items, list):
                            raw_items = data.get('notifications') if isinstance(data.get('notifications'), list) else []
                        entry_out['item_count'] = len(raw_items)
                        entry_out['items'] = [
                            _summarize_push_notification(item, uid_map, zone)
                            for item in raw_items[:20]
                        ]
            passes.append(entry_out)
        out.write(json.dumps({
            'endpoint': '/api/user/qry/push/get_notifications',
            'tz': zone.key,
            'passes': passes,
        }, indent=2) + '\n')
        out.flush()
    return 0


async def watch_activity(account: str, password: str, *, duration_s: int, interval_s: int,
                         zone: ZoneInfo, uid: str | None = None, model_num: str | None = None,
                         transport=None, out=None, sleep=asyncio.sleep, now_fn=time.time) -> int:
    """Poll UBox device/list/v2 passively (zero P4P/UDP) using one login session."""
    out = sys.stdout if out is None else out
    spec = get_provider('ubox')
    client_options = {'transport': transport} if transport is not None else {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, **client_options) as client:
        from uuid import uuid4
        app_uuid = str(uuid4())
        login = await post_json(
            client, spec.login_path, spec.headers(app_uuid),
            spec.login_body(account, wire_password(password)),
            'login', origin=spec.login_origin,
        )
        token, session_uuid = _extract_session(login, app_uuid)
        try:
            api_origin = resolve_api_origin(spec, login)
        except DisallowedApiHostError:
            raise ApiError('login: disallowed API host', stage='login',
                           diagnostic_kind='disallowed_host') from None
        headers = spec.headers(session_uuid, token)

        baselines: dict[int, int | None] = {}
        latest_seen: dict[int, int | None] = {}
        polls = max(1, (duration_s // interval_s) + 1)
        for poll in range(1, polls + 1):
            if poll > 1:
                await sleep(interval_s)
            devices = await list_devices(client, headers, provider='ubox', origin=api_origin)
            if not isinstance(devices, list):
                raise ValueError('Invalid UBox device list')
            selected = []
            for idx, entry in enumerate(devices):
                if not isinstance(entry, dict) or not isinstance(entry.get('device_uid'), str):
                    continue
                if uid is not None and entry['device_uid'] != uid:
                    continue
                if model_num is not None and str(entry.get('model_num', '')) != model_num:
                    continue
                selected.append((idx, entry))
            if not selected:
                raise ValueError('No matching UBox camera found')
            now_epoch = int(now_fn())
            cams = []
            for idx, entry in selected:
                info = cloud_device_info(entry, entry['device_uid']) or {}
                cur_active = integer(info.get('latest_active_utc'), 1, 4102444800)
                if idx not in baselines:
                    baselines[idx] = cur_active
                latest_seen[idx] = cur_active
                cams.append(_telemetry_summary(entry, idx, zone, baselines[idx]))
            out.write(json.dumps({
                'event': 'poll',
                'poll': poll,
                'of': polls,
                'utc': _utc_iso(now_epoch),
                'local': _local_iso(now_epoch, zone),
                'cameras': cams,
            }) + '\n')
            out.flush()
        summary = {}
        for idx, base in baselines.items():
            end_val = latest_seen.get(idx)
            summary[f'cam[{idx}]'] = {
                'baseline_utc': base,
                'final_utc': end_val,
                'advanced': base is not None and end_val is not None and end_val > base,
                'delta_s': (end_val - base) if (base is not None and end_val is not None) else None,
            }
        out.write(json.dumps({'event': 'watch_summary', 'cameras': summary}) + '\n')
        out.flush()
    return 0


def wire_password(password: str) -> str:
    from ucon_trailcam_smtp.camera import ucon_protocol
    return ucon_protocol.encode_password(password)


def _window_bounds(args, zone: ZoneInfo, now_epoch: int) -> tuple[int, int] | None:
    if args.list_day is not None:
        day = dt.date.fromisoformat(args.list_day)
        begin = int(dt.datetime.combine(day, dt.time.min, tzinfo=zone).timestamp())
        end = int(dt.datetime.combine(day + dt.timedelta(days=1), dt.time.min, tzinfo=zone).timestamp())
        return begin, end
    if args.list_hours is not None:
        return max(0, now_epoch - args.list_hours * 3600), now_epoch
    return None


def _summarize_recordings(records: tuple[Recording, ...], zone: ZoneInfo) -> tuple[list[dict], list[dict]]:
    entries = [
        {
            'epoch': r.start_time,
            'recorded_utc': _utc_iso(r.start_time),
            'recorded_local': _local_iso(r.start_time, zone),
            'duration_s': r.length,
            'event_type': r.event_type,
            'src_event': r.src_event,
            'src_status': r.src_status,
        }
        for r in records
    ]
    buckets: Counter[tuple[bool, int, int, int]] = Counter()
    for r in records:
        buckets[(r.length == 65535, r.event_type, r.src_event, r.src_status)] += 1
    type_summary = [
        {
            'still_length_65535': is_still,
            'event_type': ev_type,
            'src_event': src_ev,
            'src_status': src_st,
            'count': count,
        }
        for (is_still, ev_type, src_ev, src_st), count in sorted(buckets.items())
    ]
    return entries, type_summary


def _normalize_relay_override(relay_override) -> tuple[tuple[str, int], ...]:
    if isinstance(relay_override, str):
        return (_normalize_endpoint(relay_override),)
    if (isinstance(relay_override, tuple) and len(relay_override) == 2
            and isinstance(relay_override[0], str) and type(relay_override[1]) is int):
        return (_normalize_endpoint(relay_override),)
    if isinstance(relay_override, (tuple, list)):
        return tuple(_normalize_endpoint(item) for item in relay_override)
    raise CameraError(Stage.OPEN, Reason.INVALID)


async def run_p4p_probe(args, account: str, password: str, *, zone: ZoneInfo,
                        transport=None, relay_override=None,
                        session_factory=UBoxReadOnlySession, out=None,
                        sleep=asyncio.sleep, now_fn=time.time) -> int:
    out = sys.stdout if out is None else out
    spec = get_provider('ubox')
    client_options = {'transport': transport} if transport is not None else {}
    async with httpx.AsyncClient(timeout=30, follow_redirects=False, **client_options) as client:
        from ucon_trailcam_smtp.cloud_api import discover_devices
        _, devices = await discover_devices(client, account, password, provider=spec.name)
    idx, entry = select_ubox_device(devices, uid=args.uid, model_num=args.model_num)
    device_uid = entry['device_uid']
    device_pwd = entry.get('device_pwd')
    if not isinstance(device_pwd, str) or not device_pwd:
        raise ValueError('Selected UBox device is missing device_pwd')
    raw_user = entry.get('device_user')
    device_user = raw_user if isinstance(raw_user, str) and raw_user else 'admin'
    cloud_model_num = entry.get('model_num') if isinstance(entry.get('model_num'), str) else None
    cloud_meta = {
        'index': idx,
        'model_num': cloud_model_num,
        'model_dev_type': entry.get('model_dev_type'),
        'product_id': entry.get('product_id'),
        'vendor_id': entry.get('vendor_id'),
        'ps_name': entry.get('ps_name'),
        'has_cloud_storage': entry.get('has_cloud_storage'),
        'is_cloud_storage_opened': entry.get('is_cloud_storage_opened'),
        'telemetry': _telemetry_summary(entry, idx, zone, None),
    }

    attempts = 2 if args.reconnect_gap is not None else 1
    previous_closed: float | None = None
    scrub = (account, password, device_uid, device_pwd, str(entry.get('device_name', '')))
    for attempt_no in range(1, attempts + 1):
        actual_gap_s: float | None = None
        if attempt_no > 1 and args.reconnect_gap is not None:
            await sleep(args.reconnect_gap)
            if previous_closed is not None:
                actual_gap_s = round(time.monotonic() - previous_closed, 3)

        dir_ev = DirectoryEvidence()
        if relay_override is not None:
            targets = _normalize_relay_override(relay_override)
        else:
            targets = await discover_ubox_relays(device_uid, dir_ev)
            if not targets:
                raise CameraError(Stage.OPEN, Reason.UNAVAILABLE)

        started = time.monotonic()
        report: dict[str, object] = {
            'attempt': attempt_no,
            'actual_gap_s': actual_gap_s,
            'cloud': cloud_meta,
            'directory': {
                'masters': dir_ev.masters,
                'replies': dir_ev.replies,
                'candidates': dir_ev.candidates,
                'agreeing': dir_ev.agreeing,
                'eligible': dir_ev.eligible,
                'distinct_ports': sorted({port for _, port in targets}),
                'elapsed_ms': dir_ev.elapsed_ms,
            },
        }
        error_out: dict[str, str] | None = None
        session = session_factory(
            device_uid, device_pwd,
            relay=targets[0], alternatives=targets[1:],
            client_flag=args.client_flag,
            device_user=device_user,
            cloud_model_num=cloud_model_num,
            wake_rounds=args.wake_rounds,
            secrets_to_scrub=scrub,
        )
        try:
            with session:
                report['device_info'] = session.open()
                report['access_reply'] = session.access_reply
                bounds = _window_bounds(args, zone, int(now_fn()))
                if bounds is not None:
                    begin, end = bounds
                    records, list_stats = session.list_recordings(begin, end)
                    entries, type_summary = _summarize_recordings(records, zone)
                    report['sd_list'] = {
                        'begin_utc': _utc_iso(begin),
                        'end_utc': _utc_iso(end),
                        'tz': zone.key,
                        **list_stats,
                        'type_summary': type_summary,
                        'entries': entries,
                    }
                    if args.download_at is not None and attempt_no == 1:
                        matched = [r for r in records if r.start_time == args.download_at]
                        if len(matched) != 1:
                            raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
                        media_bytes, dl_info = session.download_file(matched[0], args.medium)
                        if args.reference is not None:
                            ref_bytes = args.reference.read_bytes()
                            dl_info['reference_bytes_equal'] = media_bytes == ref_bytes
                            dl_info['reference_sha256_equal'] = (
                                hashlib.sha256(media_bytes).digest() == hashlib.sha256(ref_bytes).digest()
                            )
                        if args.output is not None:
                            save_verified_private(media_bytes, args.output)
                            dl_info['saved'] = True
                        report['download'] = dl_info
        except CameraError as exc:
            if session.access_reply is not None and 'access_reply' not in report:
                report['access_reply'] = session.access_reply
            error_out = {'stage': str(exc.stage), 'reason': str(exc.reason)}
        finally:
            previous_closed = time.monotonic()
            report['elapsed_ms'] = round((previous_closed - started) * 1000)
            report['session'] = session.evidence
            if error_out is not None:
                report['error'] = error_out
        out.write(json.dumps(report, indent=2) + '\n')
        out.flush()
        if error_out is not None:
            return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
        epilog='Close the UBox app before --live runs (strictly one active client per UBox account).',
    )
    parser.add_argument('--secrets-file', type=Path, required=True,
                        help='Private KEY=value file (mode 400 or 600) with UBOX_ACCOUNT and UBOX_PASSWORD')
    parser.add_argument('--live', action='store_true',
                        help='Permit live UBox network requests (without --live, validates inputs offline only)')
    parser.add_argument('--tz', default=DEFAULT_TIMEZONE,
                        help='IANA time zone for display and --list-day bounds (default: Europe/Berlin)')
    selector = parser.add_mutually_exclusive_group()
    selector.add_argument('--model-num', help='Select the unique UBox camera with this cloud model_num (e.g. 2447 or 2420)')
    selector.add_argument('--uid', help='Select the UBox camera with this exact device UID')

    parser.add_argument('--watch-activity', type=int, metavar='SECONDS',
                        help='Cloud-only passive watch duration (15-600s, zero camera wakes)')
    parser.add_argument('--poll-interval', type=int, default=15, metavar='SECONDS',
                        help='Polling interval for --watch-activity (5-60s, default: 15)')
    parser.add_argument('--check-push-notifications', action='store_true',
                        help='Opt-in cloud-only probe of POST /api/user/qry/push/get_notifications (two passes, zero wakes)')

    list_group = parser.add_mutually_exclusive_group()
    list_group.add_argument('--list-day', metavar='YYYY-MM-DD',
                            help='In P4P mode, read the SD list for this local calendar day')
    list_group.add_argument('--list-hours', type=int, metavar='HOURS',
                            help='In P4P mode, read the SD list for the last N hours (1-168)')

    parser.add_argument('--download-at', type=int, metavar='UTC_EPOCH',
                        help='Opt-in read-only download of the unique listed recording starting at this UTC second')
    parser.add_argument('--medium', choices=tuple(_MEDIA_TYPES), default='jpeg',
                        help='Media type for --download-at: mp4 (1), jpeg companion (2), or still (3)')
    parser.add_argument('--output', type=Path,
                        help='New private file path (mode 0600) to save verified --download-at bytes')
    parser.add_argument('--reference', type=Path,
                        help='Optional independent SD card file to compare against --download-at')
    parser.add_argument('--reconnect-gap', type=int, metavar='SECONDS',
                        help='Opt-in second P4P session after this many seconds from local socket closure (5-600)')
    parser.add_argument('--wake-rounds', type=int, default=_WAKE_ROUNDS, metavar='ROUNDS',
                        help='Maximum 500 ms multi-relay wake rounds waiting for status 2 (1-40, default: 30 = 15s)')
    parser.add_argument('--client-flag', type=int, choices=(0, 1, 2), default=0,
                        help='P4P 0x00241205 byte-82 local session slot (default: 0)')
    return parser


def _validate_args(parser: argparse.ArgumentParser, args) -> ZoneInfo:
    if not named_zone(args.tz):
        parser.error('--tz must be a valid IANA time zone name such as Europe/Berlin')
    zone = ZoneInfo(args.tz)
    p4p_opts = (args.list_day, args.list_hours, args.download_at,
                args.output, args.reference, args.reconnect_gap)
    if args.check_push_notifications:
        if args.watch_activity is not None or args.uid is not None or args.model_num is not None or any(v is not None for v in p4p_opts):
            parser.error('--check-push-notifications cannot be combined with watch or P4P options')
        return zone
    if args.watch_activity is not None:
        if not 15 <= args.watch_activity <= 600 or not 5 <= args.poll_interval <= 60:
            parser.error('--watch-activity must be 15-600s and --poll-interval 5-60s')
        if any(v is not None for v in p4p_opts):
            parser.error('--watch-activity cannot be combined with P4P listing/download/reconnect options')
        return zone
    if args.uid is None and args.model_num is None:
        parser.error('Select a camera with --model-num or --uid (or use --watch-activity / --check-push-notifications)')
    if not 1 <= args.wake_rounds <= 40:
        parser.error('--wake-rounds must be between 1 and 40')
    if args.list_day is not None:
        try:
            dt.date.fromisoformat(args.list_day)
        except ValueError:
            parser.error('--list-day must be YYYY-MM-DD')
    if args.list_hours is not None and not 1 <= args.list_hours <= 168:
        parser.error('--list-hours must be between 1 and 168')
    if args.download_at is not None:
        if args.list_day is None and args.list_hours is None:
            parser.error('--download-at requires --list-day or --list-hours')
        if args.download_at <= 0 or args.download_at > 0xFFFFFFFF:
            parser.error('--download-at must be a valid UTC epoch second')
    elif args.output is not None or args.reference is not None:
        parser.error('--output and --reference require --download-at')
    if args.output is not None:
        if os.path.lexists(args.output):
            parser.error('--output path must not already exist')
        if not args.output.parent.is_dir():
            parser.error('--output parent directory must exist')
    if args.reference is not None and not args.reference.is_file():
        parser.error('--reference file must exist')
    if args.reconnect_gap is not None and not 5 <= args.reconnect_gap <= 600:
        parser.error('--reconnect-gap must be between 5 and 600 seconds')
    return zone


def main(argv: list[str] | None = None, *, out=None, err=None) -> int:
    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    parser = build_parser()
    args = parser.parse_args(argv)
    zone = _validate_args(parser, args)
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        try:
            account, password = read_credentials(
                interactive=False, path=args.secrets_file, provider='ubox',
            )
        except CredentialError:
            err.write('UBox probe stopped: invalid or unreadable credential file.\n')
            return 1
        except ValueError:
            err.write('UBox probe stopped: UBOX_ACCOUNT and UBOX_PASSWORD are required in --secrets-file.\n')
            return 1

        if not args.live:
            mode = (
                'push_notifications' if args.check_push_notifications
                else ('watch_activity' if args.watch_activity is not None else 'p4p_readonly')
            )
            out.write(json.dumps({
                'preflight': 'ok',
                'network': False,
                'provider': 'ubox',
                'mode': mode,
                'tz': zone.key,
            }) + '\n')
            return 0

        if args.check_push_notifications:
            return asyncio.run(check_push_notifications(account, password, zone=zone, out=out))
        if args.watch_activity is not None:
            return asyncio.run(watch_activity(
                account, password,
                duration_s=args.watch_activity,
                interval_s=args.poll_interval,
                zone=zone,
                uid=args.uid,
                model_num=args.model_num,
                out=out,
            ))
        return asyncio.run(run_p4p_probe(args, account, password, zone=zone, out=out))
    except ApiError as exc:
        err.write(f'UBox probe stopped: cloud request failed ({cloud_fields(exc)}).\n')
        return 1
    except KeyboardInterrupt:
        return 130
    except Exception as exc:
        err.write(f'UBox probe stopped: {error_fields(exc)}.\n')
        return 1
    finally:
        logging.disable(previous)


if __name__ == '__main__':
    raise SystemExit(main())
