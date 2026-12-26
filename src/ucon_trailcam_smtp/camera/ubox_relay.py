"""One read-only UBox binding, one SD inventory and at most one verified MP4."""
import hashlib
import secrets
import struct
from dataclasses import dataclass
from ipaddress import IPv4Address
from socket import AF_INET, SOCK_DGRAM, socket
from time import monotonic

from ..h4_compat import matches_requested_conv
from ..video_jpeg import MAX_CLIP_BYTES
from . import _p4p as wire
from . import dl04_sd, p4p_relay
from .contracts import CameraError, Reason, Recording, SDPage, Stage
from .dl04_relay import CaptureMode, _frames, parse_capture_mode

UBOX_WAKE_ROUNDS = 30
_BLOCK = 1200
_VIDEO = 1


@dataclass
class UBoxSessionEvidence(p4p_relay.WakeEvidence):
    """Aggregate counters and milestones only, including after a failed close."""
    phase: str = 'initial'
    requests: int = 0
    kcp_datagrams: int = 0
    rejected_kcp: int = 0
    pages: int = 0
    blocks: int = 0
    duplicates: int = 0
    close_reply: bool = False
    local_closed: bool = False


@dataclass(frozen=True, repr=False)
class ClipOffer:
    size: int
    digest: bytes
    filename: str


@dataclass(frozen=True, repr=False)
class VerifiedClip:
    recording: Recording
    filename: str
    data: bytes
    md5_hex: str
    sha256_hex: str
    brand: str


def ubox_request_packet(uid: bytes, password: bytes, conv: bytes, local: tuple[str, int], *,
                        session_seconds: int = 0x9C2D) -> bytes:
    """UBox 1.1.372 access request. All fixed-width fields are already padded."""
    if ((len(uid), len(password), len(conv)) != (20, 16, 4)
            or type(session_seconds) is not int or not 0 <= session_seconds <= 0xffffffff):
        raise CameraError(Stage.OPEN, Reason.INVALID)
    body = bytearray(108)
    body[0] = 1
    struct.pack_into('>4sH', body, 12, IPv4Address(local[0]).packed, local[1])
    body[24:44] = uid
    body[44:60] = password
    body[66] = 0
    body[72:76] = conv
    body[76:92] = wire.field('admin', 16)
    body[92:96] = b'\x09\x00\x00\x01'
    struct.pack_into('<I', body, 100, session_seconds)
    return wire.encode(0x00241205, bytes(body))


def parse_clip_offer(body: bytes) -> ClipOffer:
    if len(body) < 28 or not 1 <= body[6] <= len(body) - 28 or body[7] != 0:
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    size = int.from_bytes(body[8:12], 'little')
    digest = body[12:28]
    name = body[28:28 + body[6]]
    if (not 0 < size <= MAX_CLIP_BYTES or not any(digest) or not name.strip(b' .')
            or any(c < 32 or c > 126 for c in name) or any(t in name for t in (b'/', b'\\', b'..', b':'))):
        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
    return ClipOffer(size, digest, name.decode('ascii'))


def unique_videos(records, begin, end):
    """Select one full wire identity per SD second, longest first on collisions."""
    by_time = {}
    for row in records:
        if (row.valid() and 0 < row.length < 65535 and begin <= row.start_time < end
                and (row.start_time not in by_time or row.key > by_time[row.start_time].key)):
            by_time[row.start_time] = row
    return tuple(by_time[t] for t in sorted(by_time))


class ClipTransfer:
    """The camera may repeat or reorder full blocks and pad the final block."""

    def __init__(self, recording: Recording, offer: ClipOffer):
        self.recording = recording
        self.offer = offer
        self.count = (offer.size + _BLOCK - 1) // _BLOCK
        self.blocks = {}
        self.duplicates = 0

    @property
    def complete(self) -> bool:
        return len(self.blocks) == self.count

    def add(self, body: bytes) -> None:
        if len(body) < 24:
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        stamp, = struct.unpack_from('<I', body, 4)
        if stamp != self.recording.start_time or body[10] != _VIDEO:
            raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
        offset, size = struct.unpack_from('<II', body, 16)
        if (offset >= self.offer.size or offset % _BLOCK or size != min(_BLOCK, self.offer.size - offset)
                or len(body) - 24 not in (size, _BLOCK)):
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        chunk = body[24:24 + size]
        if offset in self.blocks:
            if self.blocks[offset] != chunk:
                raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
            self.duplicates += 1
        else:
            self.blocks[offset] = chunk

    def finish(self) -> VerifiedClip:
        if not self.complete:
            raise CameraError(Stage.DOWNLOAD, Reason.INCOMPLETE)
        data = b''.join(self.blocks[offset] for offset in range(0, self.offer.size, _BLOCK))
        if hashlib.md5(data, usedforsecurity=False).digest() != self.offer.digest:
            raise CameraError(Stage.DOWNLOAD, Reason.CHECKSUM)
        if (len(data) < 16 or data[4:8] != b'ftyp'
                or not 16 <= int.from_bytes(data[:4], 'big') <= len(data)):
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        return VerifiedClip(self.recording, self.offer.filename, data, self.offer.digest.hex(),
                            hashlib.sha256(data).hexdigest(), data[8:12].decode('ascii', errors='replace'))


class UBoxReader:
    """Construct without network I/O. Always close in a finally block."""

    def __init__(self, uid: str, password: str, *, relay: p4p_relay.RelayEndpoint,
                 alternatives: tuple[p4p_relay.RelayEndpoint, ...] = ()):
        from kcp.extension import KCP
        self._protocol = KCP
        self._peers = p4p_relay.normalize_endpoints(relay, alternatives)
        self._uid = wire.field(uid, 20)
        self._password = wire.field(password, 16)
        self._udp = self._alive = self._kcp = None
        self._outgoing = []
        self._buffer = bytearray()
        self._partial = False
        self._window = None
        self.inventory: tuple[Recording, ...] = ()
        self.evidence = UBoxSessionEvidence()
        self.capture_mode = CaptureMode.UNKNOWN
        self._mode_seen = False

    def _send(self, packet):
        self._udp.settimeout(0.1)
        if self._udp.send(packet) != len(packet):
            raise CameraError(Stage.OPEN, Reason.FAILED)

    def _receive(self, deadline, *, poll_until=None):
        remaining = (deadline if poll_until is None else min(deadline, poll_until)) - monotonic()
        if remaining <= 0:
            return None
        self._udp.settimeout(remaining)
        try:
            packet = self._udp.recv(wire.MAX_PACKET + 1)
        except TimeoutError:
            return None
        return wire.decode(packet) if monotonic() < deadline else None

    def _observe_access(self, reply):
        mode = parse_capture_mode(reply)
        if self._mode_seen and mode != self.capture_mode:
            mode = CaptureMode.UNKNOWN
        self.capture_mode = mode
        self._mode_seen = True

    def _bind(self, conv):
        self.evidence.phase = 'binding'
        request = ubox_request_packet(self._uid, self._password, conv, self._udp.getsockname())
        deadline = monotonic() + p4p_relay.DEFAULT_BIND_TIMEOUT_S
        while monotonic() < deadline:
            self._send(request)
            self.evidence.requests += 1
            until = min(deadline, monotonic() + p4p_relay.DEFAULT_BIND_INTERVAL_S)
            while monotonic() < until:
                reply = self._receive(deadline, poll_until=until)
                if reply and wire.command(reply) == wire.ACCESS_REPLY:
                    self._observe_access(reply)
                if reply and matches_requested_conv(reply, conv):
                    return reply
        raise CameraError(Stage.OPEN, Reason.TIMEOUT)

    def _flush(self):
        self._kcp.flush()
        for data in self._outgoing:
            self._send(wire.encode(0x00241409, data, route=self._alive[6:8]))
        self._outgoing.clear()

    def _batch(self, *messages):
        self._partial = bool(self._buffer)
        for message in messages:
            self._kcp.enqueue(message)
        self._flush()

    def _poll(self, deadline):
        now = monotonic()
        if now >= self._next_bind:
            self._send(wire.bind(self._alive))
            self._next_bind = now + 1
        self._kcp.update(int((now - self._start) * 1000))
        self._flush()
        reply = self._receive(deadline, poll_until=now + 0.02)
        if reply and wire.command(reply) == wire.ACCESS_REPLY:
            self._observe_access(reply)
        if not reply or wire.command(reply) != wire.RELAY_DATA:
            return []
        if not wire.valid_segments(reply[16:], int.from_bytes(self._alive[24:28], 'little')):
            self.evidence.rejected_kcp += 1
            return []
        self._kcp.receive(reply[16:])
        self.evidence.kcp_datagrams += 1
        self._flush()
        acked = self._kcp.get_outbound_packets() == 0
        downloading = self.evidence.phase in ('metadata', 'data')
        frames = []
        while message := self._kcp.get_received():
            for frame in _frames(self._buffer, message, downloading=downloading):
                # Exclude replies that started before the corresponding request.
                if acked and not self._partial:
                    frames.append(frame)
                self._partial = False
        if not acked:
            self._partial = bool(self._buffer)
        return frames

    def open(self) -> None:
        if self.evidence.phase != 'initial':
            raise CameraError(Stage.OPEN, Reason.CLOSED)
        self.evidence.phase = 'wake'
        self._udp = socket(AF_INET, SOCK_DGRAM)
        p4p_relay.wake_multi_relay(
            self._udp, self._uid, self._peers, evidence=self.evidence, clock=monotonic,
            wake_rounds=UBOX_WAKE_ROUNDS, wake_interval_s=0.5, abort_on_status_3=False)
        self._alive = self._bind(secrets.token_bytes(4))
        self._send(wire.bind(self._alive))
        self._start = monotonic()
        self._next_bind = self._start + 1
        self._kcp = self._protocol(int.from_bytes(self._alive[24:28], 'little', signed=True),
                                   no_delay=True, update_interval=10, resend_count=0, no_congestion_control=True,
                                   send_window_size=128, receive_window_size=256)
        # Native callbacks cannot propagate socket errors. Flush from Python.
        outgoing = self._outgoing
        self._kcp.include_outbound_handler(lambda _, data: outgoing.append(data))
        self.evidence.phase = 'media'
        deadline = self._start + 5.0
        while monotonic() < deadline:
            frames = self._poll(deadline)
            if any(k == 0x11 and size > 16 for k, _, size, _ in frames) or monotonic() >= self._start + 1.6:
                break
        self.evidence.phase = 'settings'
        self._batch(dl04_sd.SETTINGS)
        deadline = monotonic() + 15
        while monotonic() < deadline:
            for kind, code, size, _ in self._poll(deadline):
                if (kind, code) == (4, 0x03c1):
                    if size != 368:
                        raise CameraError(Stage.OPEN, Reason.INVALID)
                    self.evidence.phase = 'ready'
                    return
        raise CameraError(Stage.OPEN, Reason.TIMEOUT)

    def _settle(self, seconds):
        deadline = monotonic() + seconds
        while monotonic() < deadline:
            self._poll(deadline)

    def pages(self, begin: int, end: int) -> tuple[SDPage, ...]:
        if self.evidence.phase != 'ready':
            raise CameraError(Stage.LIST, Reason.CLOSED)
        request = dl04_sd.list_request(begin, end)
        inventory = dl04_sd.Inventory(begin, end, dl04_sd.ListEvidence())
        self.evidence.phase = 'preparing_list'
        self._settle(0.4)
        self._batch(dl04_sd.STOP_LIVE)
        self._settle(0.03)
        self.evidence.phase = 'listing'
        self._batch(request, dl04_sd.SETTINGS)
        deadline = monotonic() + 20
        drain = None
        while monotonic() < (drain or deadline):
            for kind, code, _, body in self._poll(drain or deadline):
                if (kind, code) == (4, 0x0101):
                    inventory.add(body)
            if inventory.complete and drain is None:
                drain = min(deadline, monotonic() + dl04_sd.DRAIN_SECONDS)
        pages = inventory.finish()
        self.evidence.pages = inventory.evidence.pages
        self._window = begin, end
        self.inventory = unique_videos((r for page in pages for r in page.records), begin, end)
        self.evidence.phase = 'listed'
        return pages

    def _offer(self, row):
        self.evidence.phase = 'metadata'
        self._batch(struct.pack('<4I5xB2xIHBB', 3, 0, 16, 0x0104, _VIDEO, *row.key))
        deadline = monotonic() + 15
        while monotonic() < deadline:
            offers = [parse_clip_offer(body) for k, code, _, body in self._poll(deadline)
                      if (k, code) == (4, 0x0105)]
            if offers:
                if any(offer != offers[0] for offer in offers):
                    raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
                return offers[0]
        raise CameraError(Stage.DOWNLOAD, Reason.TIMEOUT)

    def clip(self, recording: Recording) -> VerifiedClip:
        if self.evidence.phase != 'listed' or self._window is None:
            raise CameraError(Stage.DOWNLOAD, Reason.CLOSED)
        begin, end = self._window
        if (not recording.valid() or not 0 < recording.length < 65535
                or not begin <= recording.start_time < end
                or [row for row in self.inventory if row.start_time == recording.start_time] != [recording]):
            raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
        offer = self._offer(recording)
        self.evidence.phase = 'data'
        transfer = ClipTransfer(recording, offer)
        self._batch(struct.pack('<4I4xIBB1202xIII', 3, 0, 1224, 0x0106, recording.start_time,
                                0, _VIDEO, transfer.count, 0, offer.size))
        deadline = monotonic() + 45
        drain = None
        while monotonic() < (drain or deadline):
            for kind, code, _, body in self._poll(drain or deadline):
                if (kind, code) == (4, 0x0105) and parse_clip_offer(body) != offer:
                    raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
                if kind in (4, 0x1000004) and code == 0x0107:
                    transfer.add(body)
            if transfer.complete and drain is None:
                drain = min(deadline, monotonic() + dl04_sd.DRAIN_SECONDS)
        self.evidence.blocks = len(transfer.blocks)
        self.evidence.duplicates = transfer.duplicates
        result = transfer.finish()
        self.evidence.phase = 'transferred'
        return result

    def close(self) -> None:
        self._password = b''
        self.inventory = ()
        self._window = self._kcp = None
        self._outgoing.clear()
        self._buffer.clear()
        self.evidence.phase = 'closed'
        if self._udp is None:
            return
        try:
            if self._alive is not None:
                self._send(wire.logout(self._alive))
                deadline = monotonic() + 1.5
                while monotonic() < deadline:
                    reply = self._receive(deadline)
                    if reply and wire.command(reply) == wire.CLOSE_REPLY:
                        self.evidence.close_reply = True
                        break
        finally:
            udp, self._udp, self._alive = self._udp, None, None
            udp.close()
            self.evidence.local_closed = True
