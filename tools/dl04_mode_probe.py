"""Temporary checkout-only read-only DL04 capture-mode diagnostic probe (Issue #34).

Strictly read-only: never sends IOCTRL 74 or any camera write command.
Captures non-media UDP/RDT observations and safe cloud status fields to a
private 0600 snapshot outside the repository checkout, and performs an offline
three-way sanitized diff (A=photo, B=video, C=photo restored).
"""
import argparse
import asyncio
import json
import logging
import os
import stat
import struct
import tomllib
from dataclasses import asdict
from pathlib import Path

from ucon_trailcam_smtp.camera import (
    CameraError,
    Device,
    ReadSession,
    Reason,
    Stage,
    discover,
    select_device,
)
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera import dl04_relay
from ucon_trailcam_smtp.camera.dl04_discovery import (
    DirectoryEvidence,
    discover_relays,
    relay_address,
)
from ucon_trailcam_smtp.camera.dl04_relay import DL04Reader
from ucon_trailcam_smtp.camera.ucon import UconAccount
from ucon_trailcam_smtp.local_credentials import read_secret_values

_ROOT = Path(__file__).resolve().parents[1]
_SNAPSHOT_FORMAT = 1
_MEDIA_KINDS = frozenset((0x11, 0x13, 0x1000011, 0x1000013))
_OBSERVED_UDP_PHASES = frozenset(('binding', 'media', 'settings', 'settle'))
_MAX_OBSERVED_FRAME_BYTES = 65536
_MAX_OBSERVED_FRAMES = 256
_MAX_OBSERVED_UDP = 128

_SENSITIVE_KEY_TOKENS = frozenset((
    'id', 'uid', 'did', 'pwd', 'pass', 'password', 'token', 'secret', 'key',
    'name', 'nick', 'nickname', 'alias', 'account', 'user', 'username', 'owner',
    'mail', 'email', 'phone', 'mobile', 'ip', 'ipv4', 'ipv6', 'mac', 'addr',
    'address', 'host', 'hostname', 'url', 'uri', 'domain', 'sn', 'serial',
    'imei', 'imsi', 'iccid', 'sim', 'uuid', 'p2p', 'wifi', 'ssid', 'lat',
    'latitude', 'lng', 'lon', 'longitude', 'gps', 'loc', 'location', 'oss',
    'bucket', 'thumb', 'thumbnail', 'license', 'cert', 'auth', 'cookie',
    'session', 'path', 'file', 'filename',
))
_SAFE_STRING_VALUES = frozenset((
    'photo', 'picture', 'video', 'image', 'still', 'true', 'false', 'on', 'off',
))


def _is_sensitive_key(key: str) -> bool:
    tokens = [t for t in key.replace('-', '_').lower().split('_') if t]
    return any(tok in _SENSITIVE_KEY_TOKENS for tok in tokens)


def _safe_scalar(value: object) -> int | bool | str | None:
    if type(value) is bool:
        return value
    if type(value) is int:
        return value if -10**12 <= value <= 10**12 else None
    if isinstance(value, str):
        stripped = value.strip()
        if 1 <= len(stripped) <= 8 and stripped.isascii():
            if stripped.isdigit() or stripped.lower() in _SAFE_STRING_VALUES:
                return stripped
    return None


def extract_safe_cloud_fields(info: dict[str, object]) -> dict[str, int | bool | str]:
    """Keep only allowlisted non-sensitive scalar status fields from a device_list entry."""
    result: dict[str, int | bool | str] = {}
    for key, value in info.items():
        if not isinstance(key, str) or not key.isascii() or _is_sensitive_key(key):
            continue
        if isinstance(value, dict):
            for subkey, subval in value.items():
                if not isinstance(subkey, str) or not subkey.isascii() or _is_sensitive_key(subkey):
                    continue
                scalar = _safe_scalar(subval)
                if scalar is not None:
                    result[f'{key}.{subkey}'] = scalar
        else:
            scalar = _safe_scalar(value)
            if scalar is not None:
                result[key] = scalar
    return result


class _ObservingUconAccount(UconAccount):
    """Capture safe scalar cloud fields from the existing device_list response."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.cloud_fields_by_uid: dict[str, dict[str, int | bool | str]] = {}

    def _devices(self, data: dict[str, object]) -> tuple[Device, ...]:
        devices = super()._devices(data)
        infos = data.get('infos')
        captured: dict[str, dict[str, int | bool | str]] = {}
        if isinstance(infos, list):
            for info in infos:
                if isinstance(info, dict):
                    uid = info.get('device_uid')
                    if isinstance(uid, str) and uid not in captured:
                        captured[uid] = extract_safe_cloud_fields(info)
        self.cloud_fields_by_uid = captured
        return devices


def _drain_observed_frames(buffer: bytearray, message: bytearray) -> list[tuple[int, int, int, int, bytes]]:
    """Drain complete RDT frames, retaining bodies for all non-media frames."""
    buffer.extend(message)
    drained: list[tuple[int, int, int, int, bytes]] = []
    while len(buffer) >= 16:
        kind, channel, size, code = struct.unpack_from('<4I', buffer)
        if size + 16 > 2 * 1024 * 1024:
            raise CameraError(Stage.OPEN, Reason.INVALID)
        if len(buffer) < size + 16:
            break
        if kind in _MEDIA_KINDS or size > _MAX_OBSERVED_FRAME_BYTES:
            body = b''
        else:
            body = bytes(buffer[16:size + 16])
        del buffer[:size + 16]
        drained.append((kind, channel, code, size, body))
    return drained


class _ObservingDL04Reader(DL04Reader):
    """Read-only DL04Reader subclass that records non-media UDP and RDT frames."""

    def __init__(self, uid: str, password: str, *, relay: str, alternatives: tuple[str, ...] = (),
                 send_companion: bool = True, settle_seconds: float = 1.0):
        super().__init__(uid, password, relay=relay, alternatives=alternatives, listing=send_companion)
        self._settle_seconds = settle_seconds
        self.udp_observations: list[dict[str, object]] = []
        self.rdt_observations: list[dict[str, object]] = []
        self.media_counts: dict[str, int] = {'video': 0, 'audio': 0, 'other_media': 0}

    def _receive(self, deadline: float, *, poll_until: float | None = None) -> bytes | None:
        reply = super()._receive(deadline, poll_until=poll_until)
        if reply is not None:
            cmd = wire.command(reply)
            if (cmd != wire.RELAY_DATA and self.evidence.phase in _OBSERVED_UDP_PHASES
                    and len(self.udp_observations) < _MAX_OBSERVED_UDP):
                body = reply[16:]
                self.udp_observations.append({
                    'phase': self.evidence.phase,
                    'command': f'0x{cmd:08x}',
                    'total_bytes': len(reply),
                    'body_bytes': len(body),
                    'body_hex': body.hex(),
                })
        return reply

    def _poll(self, deadline: float) -> list[tuple[int, int, int, bytes]]:
        assert self._kcp is not None and self._alive is not None
        now = dl04_relay.monotonic()
        if now >= self._next_bind:
            self._send(wire.bind(self._alive))
            self._next_bind = now + 1
        self._kcp.update(int((now - self._clock_start) * 1000))
        self._flush()
        reply = self._receive(deadline, poll_until=now + 0.02)
        if not reply or wire.command(reply) != wire.RELAY_DATA:
            return []
        if not wire.valid_segments(reply[16:], int.from_bytes(self._alive[24:28], 'little')):
            self.evidence.rejected_kcp += 1
            return []
        self._kcp.receive(reply[16:])
        self.evidence.kcp_datagrams += 1
        self._flush()
        acked = self._kcp.get_outbound_packets() == 0
        if self.evidence.phase == 'settings' and acked:
            self.evidence.settings_acked = True
        frames: list[tuple[int, int, int, bytes]] = []
        while message := self._kcp.get_received():
            for kind, channel, code, size, body in _drain_observed_frames(self._buffer, message):
                if kind in (0x11, 0x13) and size >= 16:
                    self.meter.media(size - 16)
                if kind in (0x11, 0x1000011):
                    self.media_counts['video'] += 1
                elif kind in (0x13, 0x1000013):
                    self.media_counts['audio'] += 1
                elif kind in _MEDIA_KINDS:
                    self.media_counts['other_media'] += 1
                elif len(self.rdt_observations) < _MAX_OBSERVED_FRAMES:
                    self.rdt_observations.append({
                        'phase': self.evidence.phase,
                        'acked': acked,
                        'kind': kind,
                        'channel': channel,
                        'code': code,
                        'size': size,
                        'truncated': size > _MAX_OBSERVED_FRAME_BYTES,
                        'body_hex': body.hex(),
                    })
                if acked and not self._predates_ack:
                    frames.append((kind, code, size, body))
                self._predates_ack = False
        if not acked:
            self._predates_ack = bool(self._buffer)
        return frames

    def open(self) -> str:
        uid = super().open()
        if self._settle_seconds > 0:
            self.evidence.phase = 'settle'
            self._settle(self._settle_seconds)
            self.evidence.phase = 'ready'
        return uid


def _validate_uid(uid: str) -> str:
    if not isinstance(uid, str) or not uid.isascii() or not uid.isprintable() or uid != uid.strip() or not 1 <= len(uid) <= 20:
        raise ValueError('invalid_uid')
    return uid


def _uid_from_config(config_path: Path) -> str:
    data = tomllib.loads(config_path.read_text(encoding='utf-8'))
    cameras = data.get('cameras')
    if not isinstance(cameras, list) or not cameras:
        raise ValueError('invalid_config')
    enabled = [c for c in cameras if isinstance(c, dict) and c.get('enabled', True) is True]
    selected = enabled if len(enabled) == 1 else (cameras if len(cameras) == 1 else [])
    if len(selected) != 1 or not isinstance(selected[0], dict):
        raise ValueError('ambiguous_config_uid')
    return _validate_uid(selected[0].get('uid', ''))


def _validate_output_path(path: Path) -> Path:
    resolved_parent = path.parent.resolve()
    candidate = resolved_parent / path.name
    if candidate.is_relative_to(_ROOT):
        raise ValueError('output_inside_checkout')
    if path.is_symlink() or path.exists():
        raise ValueError('output_exists')
    if not resolved_parent.is_dir():
        raise ValueError('output_parent_missing')
    if resolved_parent.stat().st_uid != os.geteuid():
        raise ValueError('output_parent_owner')
    return candidate


def _write_private_snapshot(path: Path, payload: dict[str, object]) -> None:
    target = _validate_output_path(path)
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise ValueError('snapshot_permissions')
        raw = (json.dumps(payload, indent=2, sort_keys=True) + '\n').encode('utf-8')
        with os.fdopen(fd, 'wb') as out:
            fd = -1
            if out.write(raw) != len(raw):
                raise OSError('short_write')
            out.flush()
            os.fsync(out.fileno())
    finally:
        if fd != -1:
            os.close(fd)


def _read_private_snapshot(path: Path) -> dict[str, object]:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        with os.fdopen(fd, 'rb') as source:
            info = os.fstat(source.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or (stat.S_IMODE(info.st_mode) & 0o077) != 0):
                raise ValueError('snapshot_permissions')
            data = json.loads(source.read().decode('utf-8'))
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise ValueError('snapshot_unreadable') from None
    if not isinstance(data, dict) or data.get('format') != _SNAPSHOT_FORMAT:
        raise ValueError('snapshot_format')
    return data


def _byte_at(body_hex: str, offset: int) -> int | None:
    raw = bytes.fromhex(body_hex)
    return raw[offset] if len(raw) > offset else None


def _public_capture_summary(snapshot: dict[str, object]) -> dict[str, object]:
    udp_meta = [
        {
            'phase': row['phase'],
            'command': row['command'],
            'total_bytes': row['total_bytes'],
            'body_bytes': row['body_bytes'],
            'byte_333': _byte_at(row['body_hex'], 333),
            'packet_byte_333': _byte_at(row['body_hex'], 317),
        }
        for row in snapshot['udp_replies']
    ]
    rdt_meta = [
        {
            'phase': row['phase'],
            'acked': row['acked'],
            'kind': row['kind'],
            'channel': row['channel'],
            'code': row['code'],
            'size': row['size'],
            'byte_333': _byte_at(row['body_hex'], 333),
        }
        for row in snapshot['rdt_frames']
    ]
    return {
        'label': snapshot['label'],
        'cloud_field_count': len(snapshot['cloud_fields']),
        'media_counts': snapshot['media_counts'],
        'udp_replies': udp_meta,
        'rdt_frames': rdt_meta,
        'session': snapshot['session'],
        'error_stage': snapshot['error_stage'],
        'error_reason': snapshot['error_reason'],
    }


async def run_capture(values: dict[str, str], *, uid: str | None, single_camera: bool,
                      output: Path, label: str, live: bool, send_companion: bool,
                      settle_seconds: float) -> int:
    reference = str(relay_address(values['DL04_RELAY_IPV4'])) if 'DL04_RELAY_IPV4' in values else None
    _validate_output_path(output)
    account = _ObservingUconAccount(values)
    if not live:
        print(json.dumps({'preflight': 'ok', 'network': False, 'label': label}))
        return 0

    reader_holder: dict[str, _ObservingDL04Reader | None] = {'reader': None}
    targets_holder: dict[str, tuple[str, ...]] = {'targets': ()}
    selected_uid = uid

    def factory(cam_uid: str, password: str) -> _ObservingDL04Reader:
        targets = targets_holder['targets']
        if not targets or (selected_uid is not None and cam_uid != selected_uid):
            raise CameraError(Stage.OPEN, Reason.IDENTITY)
        reader = _ObservingDL04Reader(
            cam_uid, password, relay=targets[0], alternatives=targets[1:],
            send_companion=send_companion, settle_seconds=settle_seconds,
        )
        reader_holder['reader'] = reader
        return reader

    account._factory = factory
    error_stage: str | None = None
    error_reason: str | None = None
    cloud_fields: dict[str, int | bool | str] = {}
    directory_summary: dict[str, object] | None = None

    try:
        devices = await discover(account)
        if selected_uid is None:
            if not single_camera or len(devices) != 1:
                raise CameraError(Stage.SELECT, Reason.AMBIGUOUS if len(devices) > 1 else Reason.MISSING)
            selected_uid = _validate_uid(devices[0].uid)
        device = select_device(devices, uid=selected_uid)
        cloud_fields = account.cloud_fields_by_uid.get(selected_uid, {})
        if reference is None:
            directory = DirectoryEvidence()
            targets = await discover_relays(device.uid, directory)
            directory_summary = {
                'masters': directory.masters,
                'replies': directory.replies,
                'agreeing': directory.agreeing,
                'eligible': directory.eligible,
            }
            if not targets:
                raise CameraError(Stage.OPEN, Reason.UNAVAILABLE)
            targets_holder['targets'] = targets
        else:
            targets_holder['targets'] = (reference,)

        with ReadSession(device):
            pass
    except CameraError as error:
        error_stage = str(error.stage)
        error_reason = str(error.reason)

    reader = reader_holder['reader']
    snapshot: dict[str, object] = {
        'format': _SNAPSHOT_FORMAT,
        'label': label,
        'send_companion': send_companion,
        'settle_seconds': settle_seconds,
        'directory': directory_summary,
        'cloud_fields': cloud_fields,
        'media_counts': reader.media_counts if reader is not None else {},
        'udp_replies': reader.udp_observations if reader is not None else [],
        'rdt_frames': reader.rdt_observations if reader is not None else [],
        'session': asdict(reader.evidence) if reader is not None else None,
        'error_stage': error_stage,
        'error_reason': error_reason,
    }
    _write_private_snapshot(output, snapshot)
    print(json.dumps(_public_capture_summary(snapshot), indent=2), flush=True)

    if reader is not None and reader.evidence.phase == 'ready' and reader.evidence.local_closed:
        if error_reason is None:
            return 0
        if error_stage == str(Stage.CLOSE) and error_reason == str(Reason.UNCONFIRMED):
            return 0
    return 1


def _group_payloads(snapshot: dict[str, object]) -> dict[str, dict[str, object]]:
    grouped: dict[str, list[dict[str, object]]] = {}
    for row in snapshot.get('udp_replies', []):
        size = int(row['body_bytes'])
        key = f"udp:{row['command']}:body={size}"
        grouped.setdefault(key, []).append({
            'kind': 'udp',
            'code': row['command'],
            'size': size,
            'bytes': bytes.fromhex(row['body_hex']),
            'is_udp': True,
        })
    for row in snapshot.get('rdt_frames', []):
        if row.get('truncated'):
            continue
        size = int(row['size'])
        key = f"rdt:kind={row['kind']}:ch={row['channel']}:code={row['code']}:size={size}"
        grouped.setdefault(key, []).append({
            'kind': int(row['kind']),
            'channel': int(row['channel']),
            'code': int(row['code']),
            'size': size,
            'bytes': bytes.fromhex(row['body_hex']),
            'is_udp': False,
        })
    result: dict[str, dict[str, object]] = {}
    for key, entries in grouped.items():
        all_identical = all(e['bytes'] == entries[0]['bytes'] for e in entries)
        result[key] = {
            'count': len(entries),
            'all_identical': all_identical,
            'first': entries[0],
            'last': entries[-1],
        }
    return result


def diff_snapshots(snap_a: dict[str, object], snap_b: dict[str, object],
                   snap_c: dict[str, object]) -> dict[str, object]:
    """Compare A (photo), B (video), C (photo restored) and emit only sanitized diffs."""
    groups = [_group_payloads(s) for s in (snap_a, snap_b, snap_c)]
    all_keys = sorted(set().union(*(g.keys() for g in groups)))

    sources_summary: list[dict[str, object]] = []
    stable_mode_candidates: list[dict[str, object]] = []
    byte_333_check: list[dict[str, object]] = []
    unstable_byte_counts: dict[str, int] = {}

    for key in all_keys:
        present = [key in g for g in groups]
        counts = [g[key]['count'] if key in g else 0 for g in groups]
        sizes = [g[key]['last']['size'] if key in g else None for g in groups]
        size_mode_match = (all(present) and sizes[0] == sizes[2] and sizes[0] != sizes[1])
        sources_summary.append({
            'source': key,
            'present': present,
            'counts': counts,
            'sizes': sizes,
            'size_mode_match': size_mode_match,
        })
        if not all(present):
            continue

        slots = ['last']
        if any(not g[key]['all_identical'] for g in groups):
            slots.append('first')

        for slot in slots:
            entries = [g[key][slot] for g in groups]
            slot_sizes = [e['size'] for e in entries]
            if len(set(slot_sizes)) != 1:
                continue
            size = slot_sizes[0]
            blobs = [e['bytes'] for e in entries]
            label_key = key if slot == 'last' else f'{key}:first'
            code = entries[0]['code']
            is_udp = entries[0]['is_udp']
            unstable = 0
            for offset in range(size):
                va, vb, vc = blobs[0][offset], blobs[1][offset], blobs[2][offset]
                if va == vb == vc:
                    continue
                if va == vc and va != vb:
                    item: dict[str, object] = {
                        'source': label_key,
                        'code': code,
                        'size': size,
                        'offset': offset,
                        'val_A': va,
                        'val_B': vb,
                        'val_C': vc,
                    }
                    if is_udp:
                        item['packet_offset'] = offset + 16
                    stable_mode_candidates.append(item)
                else:
                    unstable += 1
            if unstable:
                unstable_byte_counts[label_key] = unstable

            if size > 333:
                va, vb, vc = blobs[0][333], blobs[1][333], blobs[2][333]
                byte_333_check.append({
                    'source': label_key,
                    'code': code,
                    'size': size,
                    'offset': 333,
                    'offset_basis': 'body',
                    'val_A': va,
                    'val_B': vb,
                    'val_C': vc,
                    'stable_mode_match': va == vc and va != vb,
                })
            if is_udp and size > 317:
                va, vb, vc = blobs[0][317], blobs[1][317], blobs[2][317]
                byte_333_check.append({
                    'source': label_key,
                    'code': code,
                    'size': size,
                    'offset': 317,
                    'packet_offset': 333,
                    'offset_basis': 'packet_333',
                    'val_A': va,
                    'val_B': vb,
                    'val_C': vc,
                    'stable_mode_match': va == vc and va != vb,
                })

    cloud_maps = [s.get('cloud_fields', {}) for s in (snap_a, snap_b, snap_c)]
    cloud_keys = sorted(set().union(*(m.keys() for m in cloud_maps if isinstance(m, dict))))
    cloud_stable_candidates: list[dict[str, object]] = []
    cloud_unstable_fields: list[str] = []
    for field in cloud_keys:
        va = cloud_maps[0].get(field) if isinstance(cloud_maps[0], dict) else None
        vb = cloud_maps[1].get(field) if isinstance(cloud_maps[1], dict) else None
        vc = cloud_maps[2].get(field) if isinstance(cloud_maps[2], dict) else None
        if va == vb == vc:
            continue
        if va == vc and va != vb:
            cloud_stable_candidates.append({'field': field, 'val_A': va, 'val_B': vb, 'val_C': vc})
        else:
            cloud_unstable_fields.append(field)

    return {
        'labels': [snap_a.get('label'), snap_b.get('label'), snap_c.get('label')],
        'sources_summary': sources_summary,
        'stable_mode_candidates': stable_mode_candidates,
        'byte_333_check': byte_333_check,
        'unstable_byte_counts': unstable_byte_counts,
        'cloud_stable_candidates': cloud_stable_candidates,
        'cloud_unstable_fields': cloud_unstable_fields,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest='command', required=True)

    cap = sub.add_parser('capture', help='Run one read-only probe and write a private 0600 snapshot.')
    cap.add_argument('--secrets-file', type=Path, required=True,
                     help='Private 0600 credentials file (UCON_ACCOUNT, UCON_PASSWORD, optional DL04_UID).')
    cap.add_argument('--config', type=Path,
                     help='Optional config.toml to read the DL04 UID when DL04_UID is not in --secrets-file.')
    cap.add_argument('--single-camera', action='store_true',
                     help='Allow selecting the sole camera on the account when DL04_UID and --config are absent.')
    cap.add_argument('--output', type=Path, required=True,
                     help='New private 0600 snapshot JSON path outside the repository checkout.')
    cap.add_argument('--label', choices=('photo', 'video', 'photo_restored', 'other'), default='other')
    cap.add_argument('--live', action='store_true',
                     help='Perform live read-only discovery and relay open/close (close all other Ucon clients first).')
    cap.add_argument('--no-companion', action='store_true',
                     help='Send only 960 without companion 8474 during settings.')
    cap.add_argument('--settle-seconds', type=float, default=1.0,
                     help='Read-only settle window after 961 (0.0 to 5.0 seconds, default 1.0).')

    dif = sub.add_parser('diff', help='Offline three-way sanitized diff: SNAP_A (photo) SNAP_B (video) SNAP_C (photo).')
    dif.add_argument('snap_a', type=Path)
    dif.add_argument('snap_b', type=Path)
    dif.add_argument('snap_c', type=Path)

    args = parser.parse_args(argv)
    if args.command == 'diff':
        try:
            report = diff_snapshots(
                _read_private_snapshot(args.snap_a),
                _read_private_snapshot(args.snap_b),
                _read_private_snapshot(args.snap_c),
            )
            print(json.dumps(report, indent=2), flush=True)
            return 0
        except ValueError as err:
            print(json.dumps({'error': str(err)}))
            return 1

    if not 0.0 <= args.settle_seconds <= 5.0:
        parser.error('--settle-seconds must be between 0.0 and 5.0')

    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        values = read_secret_values({}, path=args.secrets_file)
        uid: str | None = None
        if 'DL04_UID' in values:
            uid = _validate_uid(values['DL04_UID'])
        elif args.config is not None:
            uid = _uid_from_config(args.config)
        elif not args.single_camera:
            raise ValueError('missing_uid_selection')
        return asyncio.run(run_capture(
            values,
            uid=uid,
            single_camera=args.single_camera,
            output=args.output,
            label=args.label,
            live=args.live,
            send_companion=not args.no_companion,
            settle_seconds=args.settle_seconds,
        ))
    except (CameraError, ValueError) as err:
        code = str(err) if isinstance(err, ValueError) and str(err).isascii() and ' ' not in str(err) else 'invalid_private_configuration'
        print(json.dumps({'error': code}))
        return 1
    except KeyboardInterrupt:
        print(json.dumps({'error': 'interrupted'}))
        return 1
    except Exception:  # noqa: BLE001 - never emit private exception details
        print(json.dumps({'error': 'probe_failed'}))
        return 1
    finally:
        logging.disable(previous)


if __name__ == '__main__':
    raise SystemExit(main())
