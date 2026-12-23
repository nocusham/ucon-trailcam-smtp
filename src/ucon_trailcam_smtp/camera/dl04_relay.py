"""Single-use DL04 connection for settings, an optional SD list and one opt-in original."""
import secrets
import struct
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from socket import AF_INET, SOCK_DGRAM, socket
from time import monotonic
from zoneinfo import ZoneInfo

from ..h4_compat import matches_requested_conv
from . import _p4p as wire
from . import dl04_original, dl04_sd
from .contracts import CameraError, Reason, Recording, SDPage, Stage, Transfer
from .dl04_discovery import relay_address
from .dl04_metrics import MeasuredSocket, Meter

_MAX_FRAME = 2 * 1024 * 1024
_READ_SETTINGS = dl04_sd.SETTINGS


class CaptureMode(StrEnum):
    """Allowlisted read-only DL04 capture mode from the P4P login access reply."""
    PHOTO = 'photo'
    VIDEO = 'video'
    UNKNOWN = 'unknown'


def parse_capture_mode(plain: bytes) -> CaptureMode:
    """Parse read-only DL04 capture mode from a decoded 468-byte 0x00421206 access reply.

    Fails closed to CaptureMode.UNKNOWN on any unexpected command, length, header,
    or byte value. Never exposes raw packet contents.
    """
    if (not isinstance(plain, (bytes, bytearray))
            or len(plain) != wire.ACCESS_REPLY_SIZE
            or plain[:4] != wire.MAGIC
            or int.from_bytes(plain[4:6], 'little') != wire.ACCESS_REPLY_SIZE - 16
            or wire.command(plain) != wire.ACCESS_REPLY):
        return CaptureMode.UNKNOWN
    value = plain[wire.ACCESS_CAPTURE_MODE_OFFSET]
    if value == 1:
        return CaptureMode.PHOTO
    if value == 0:
        return CaptureMode.VIDEO
    return CaptureMode.UNKNOWN


@dataclass
class SessionEvidence:
    """Only coarse milestones and counters. No device or session identifiers."""
    phase: str = 'initial'
    wakes: int = 0
    relay_rank: int | None = None
    requests: int = 0
    udp_sent_bytes: int = 0
    udp_received_bytes: int = 0
    oversized_datagrams: int = 0
    kcp_datagrams: int = 0
    rejected_kcp: int = 0
    wake_ack_ms: int | None = None
    bound_ms: int | None = None
    first_media_ms: int | None = None
    capture_mode: CaptureMode = CaptureMode.UNKNOWN
    settings_acked: bool = False
    listing: dl04_sd.ListEvidence | None = None
    list_acked: bool = False
    close: str = 'not_bound'
    reply_bytes: int | None = None
    status_zero: bool | None = None
    close_ms: int | None = None
    conversation_echo: bool | None = None
    binding_echo: bool | None = None
    route_echo: bool | None = None
    local_closed: bool = False


def _frames(buffer: bytearray, message: bytearray,
            listing: dl04_sd.ListEvidence | None = None, *,
            downloading: bool = False) -> Iterator[tuple[int, int, int, bytes]]:
    """Drain complete RDT headers, retaining only an unfinished frame across messages."""
    buffer.extend(message)
    while len(buffer) >= 16:
        kind, channel, size, code = struct.unpack_from('<4I', buffer)
        if size + 16 > _MAX_FRAME:
            if listing is not None and listing.rejection is None:
                cause = 'list_frame_size_limit' if (kind, code) == (4, 257) else 'other_frame_size_limit'
                listing.rejection = dl04_sd.Rejection(cause)
            raise CameraError(Stage.OPEN, Reason.INVALID)
        if len(buffer) < size + 16:
            return
        file_frame = downloading and kind in (4, 0x1000004) and code in (261, 263)
        if file_frame and (channel or (kind == 0x1000004 and code != 263)):
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        body = bytes(buffer[16:size + 16]) if file_frame or (kind, code) == (4, 257) else b''
        del buffer[:size + 16]
        yield kind, code, size, body


class DL04Reader:
    """Single-use Reader. Construction performs no I/O. Use through ReadSession."""

    def __init__(self, uid: str, password: str, *, relay: str, alternatives: tuple[str, ...] = (),
                 listing: bool = False, expected_original: str | None = None,
                 camera_zone: ZoneInfo | None = None, diagnostic_keys: dl04_sd.RecordKeys | None = None):
        if camera_zone is not None and (expected_original is not None or not isinstance(camera_zone, ZoneInfo)):
            raise CameraError(Stage.OPEN, Reason.INVALID)
        if len(alternatives) > 3 or len({relay, *alternatives}) != 1 + len(alternatives):
            raise CameraError(Stage.OPEN, Reason.INVALID)
        self._peer = (str(relay_address(relay)), 20001)
        self._alternatives = tuple((str(relay_address(ip)), 20001) for ip in alternatives)
        self._uid = wire.field(uid, 20)
        self._password = wire.field(password, 16)
        self.meter = Meter(clock=monotonic)
        self._udp: MeasuredSocket | None = None
        self._alive: bytes | None = None
        self._used = False
        self._start = 0.0
        self._listing = listing
        self._expected_original = expected_original
        self._camera_zone = camera_zone
        self._selection: tuple[int, int] | None = None
        self.download = dl04_original.DownloadEvidence()
        self._diagnostic_keys = diagnostic_keys
        # Queue-only commands can inspect and export local media without opening a reader.
        from kcp.extension import KCP
        self._protocol = KCP
        self._kcp = None
        self._outgoing: list[bytes] = []
        self._buffer = bytearray()
        self.inventory: tuple[Recording, ...] = ()
        self._predates_ack = False
        self._capture_mode_seen = False
        self._capture_mode_conflict = False
        self._clock_start = self._next_bind = 0.0
        self.evidence = SessionEvidence()

    @property
    def capture_mode(self) -> CaptureMode:
        """Observed read-only capture mode from the login access reply."""
        return self.evidence.capture_mode

    def _observe_access_reply(self, reply: bytes) -> None:
        if (wire.command(reply) != wire.ACCESS_REPLY
                or self.evidence.phase not in ('binding', 'media', 'settings')):
            return
        if self._capture_mode_conflict:
            return
        parsed = parse_capture_mode(reply)
        if not self._capture_mode_seen:
            self._capture_mode_seen = True
            self.evidence.capture_mode = parsed
            if parsed == CaptureMode.UNKNOWN:
                self._capture_mode_conflict = True
        elif parsed != self.evidence.capture_mode:
            self._capture_mode_conflict = True
            self.evidence.capture_mode = CaptureMode.UNKNOWN

    def _send(self, packet: bytes) -> None:
        assert self._udp is not None
        self._udp.settimeout(0.1)
        if self._udp.send(packet) != len(packet):
            raise CameraError(Stage.OPEN, Reason.FAILED)

    def _receive(self, deadline: float, *, poll_until: float | None = None) -> bytes | None:
        assert self._udp is not None
        remaining = (deadline if poll_until is None else min(deadline, poll_until)) - monotonic()
        if remaining <= 0:
            return None
        self._udp.settimeout(remaining)
        try:
            packet = self._udp.recv(wire.MAX_PACKET + 1)
        except TimeoutError:
            return None
        return wire.decode(packet) if monotonic() < deadline else None

    def _wake(self) -> None:
        self.evidence.phase = 'wake'
        self.meter.start('wake')
        wake = wire.wake(self._uid)
        deadline = monotonic() + 4
        peers = (self._peer, *self._alternatives)
        for rank, peer in enumerate(peers, 1):
            if monotonic() >= deadline:
                break
            if self._udp is not None:
                self._udp.close()
                self._udp = None
            # A fresh connected socket also discards queued replies from earlier peers.
            self._udp = MeasuredSocket(socket(AF_INET, SOCK_DGRAM), self.meter)
            self._udp.settimeout(1)
            try:
                self._udp.connect(peer)
                for _ in range(8 // len(peers)):
                    if monotonic() >= deadline:
                        break
                    self._send(wake)
                    self.evidence.wakes += 1
                    until = min(deadline, monotonic() + 0.5)
                    while monotonic() < until:
                        reply = self._receive(deadline, poll_until=until)
                        if (reply and len(reply) == 68 and wire.command(reply) == wire.WAKE_REPLY
                                and reply[36:56] == self._uid):
                            self.evidence.wake_ack_ms = round((monotonic() - self._start) * 1000)
                            self.evidence.relay_rank = rank
                            self.meter.mark('wake_ack')
                            return
            except OSError:
                if rank == len(peers):
                    raise
        raise TimeoutError

    def _bind(self, conv: bytes) -> bytes:
        assert self._udp is not None
        self.evidence.phase = 'binding'
        self.meter.start('binding')
        request = wire.request(self._uid, self._password, conv, self._udp.getsockname())
        deadline = monotonic() + 8
        while monotonic() < deadline:
            self._send(request)
            self.evidence.requests += 1
            until = min(deadline, monotonic() + 1)
            while monotonic() < until:
                reply = self._receive(deadline, poll_until=until)
                if reply is not None:
                    self._observe_access_reply(reply)
                if reply and matches_requested_conv(reply, conv):
                    self.evidence.bound_ms = round((monotonic() - self._start) * 1000)
                    self.meter.start('bound')
                    return reply
        raise TimeoutError

    def _flush(self) -> None:
        assert self._kcp is not None and self._alive is not None
        self._kcp.flush()
        for data in self._outgoing:
            self._send(wire.encode(0x00241409, data, route=self._alive[6:8]))
        self._outgoing.clear()

    def _batch(self, *messages: bytes) -> None:
        assert self._kcp is not None
        self._predates_ack = bool(self._buffer)
        for message in messages:
            self._kcp.enqueue(message)
        self._flush()

    def _poll(self, deadline: float) -> list[tuple[int, int, int, bytes]]:
        """Drive one tick and fully drain queued frames before changing phases."""
        assert self._kcp is not None and self._alive is not None
        now = monotonic()
        if now >= self._next_bind:
            self._send(wire.bind(self._alive))
            self._next_bind = now + 1
        self._kcp.update(int((now - self._clock_start) * 1000))
        self._flush()
        reply = self._receive(deadline, poll_until=now + 0.02)
        if not reply:
            return []
        command = wire.command(reply)
        if command == wire.ACCESS_REPLY:
            self._observe_access_reply(reply)
            return []
        if command != wire.RELAY_DATA:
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
        if self.evidence.phase == 'listing' and acked:
            self.evidence.list_acked = True
        downloading = self.evidence.phase in ('metadata', 'data')
        if self.evidence.phase == 'metadata' and acked:
            self.download.metadata_acked = True
        if self.evidence.phase == 'data' and acked:
            self.download.data_acked = True
        frames = []
        while message := self._kcp.get_received():
            for frame in _frames(self._buffer, message, None if downloading else self.evidence.listing,
                                 downloading=downloading):
                if frame[0] in (0x11, 0x13) and frame[2] >= 16:
                    self.meter.media(frame[2] - 16)
                if acked and not self._predates_ack:
                    frames.append(frame)
                self._predates_ack = False
        if not acked:
            self._predates_ack = bool(self._buffer)
        return frames

    def _read_settings(self, alive: bytes) -> None:
        self._send(wire.bind(alive))
        self._clock_start = monotonic()
        self._next_bind = self._clock_start + 1
        self._kcp = self._protocol(
            int.from_bytes(alive[24:28], 'little', signed=True),
            no_delay=True, update_interval=10, resend_count=0, no_congestion_control=True,
            send_window_size=128, receive_window_size=256)
        # Native callbacks cannot propagate socket exceptions. Flush in Python.
        outgoing = self._outgoing
        self._kcp.include_outbound_handler(lambda _, data: outgoing.append(data))
        self.evidence.phase = 'media'
        deadline = self._clock_start + 20
        while monotonic() < deadline:
            frames = self._poll(deadline)
            if monotonic() >= deadline:
                break
            if self.evidence.phase == 'media':
                if any(kind == 0x11 and size > 16 for kind, _, size, _ in frames):
                    self.evidence.first_media_ms = round((monotonic() - self._start) * 1000)
                    self.meter.mark('first_media')
                    self.meter.start('settings')
                    self.evidence.phase = 'settings'
                    if self._listing:
                        self._batch(_READ_SETTINGS, dl04_sd.COMPANION)
                    else:
                        self._batch(_READ_SETTINGS)
                    deadline = monotonic() + 15
                continue
            for kind, code, size, _ in frames:
                if kind == 4 and code == 961 and self.evidence.settings_acked:
                    if size != 368:
                        raise CameraError(Stage.OPEN, Reason.INVALID)
                    self.evidence.phase = 'ready'
                    self.meter.start('settings_reply')
                    return
        raise TimeoutError

    def _open_bound(self) -> bytes:
        if self._used:
            raise CameraError(Stage.OPEN, Reason.CLOSED)
        self._used = True
        self._start = monotonic()
        self._wake()
        self._alive = self._bind(secrets.token_bytes(4))
        return self._alive

    def open(self) -> str:
        self._read_settings(self._open_bound())
        return self._uid.rstrip(b'\0').decode('ascii')

    def _settle(self, seconds: float) -> None:
        until = monotonic() + seconds
        while monotonic() < until:
            self._poll(until)

    def pages(self, begin: int, end: int) -> tuple[SDPage, ...]:
        self.inventory = ()
        self._selection = None
        pages = self._list(begin, end)
        self._selection = begin, end
        # Preserve the complete pre-filter set only until the connection closes.
        self.inventory = tuple(row for page in pages for row in page.records)
        return pages

    def _list(self, begin: int, end: int) -> tuple[SDPage, ...]:
        if self._kcp is None or self.evidence.phase != 'ready' or self.evidence.listing is not None:
            raise CameraError(Stage.LIST, Reason.CLOSED)
        if not self._listing:
            raise CameraError(Stage.LIST, Reason.UNAVAILABLE)
        # 257 has no proven request ID. Never reuse this binding for a second list.
        request = dl04_sd.list_request(begin, end)
        self.evidence.listing = dl04_sd.ListEvidence()
        inventory = dl04_sd.Inventory(begin, end, self.evidence.listing, diagnostic_keys=self._diagnostic_keys)
        self.evidence.phase = 'preparing_list'
        self._settle(0.4)
        self.meter.start('stop_live')
        self._batch(dl04_sd.STOP_LIVE)
        self._settle(0.03)
        self.evidence.phase = 'listing'
        self.meter.start('list_request')
        self._batch(request, _READ_SETTINGS)
        deadline = monotonic() + 20
        while monotonic() < deadline:
            self._receive_pages(inventory, deadline)
            if inventory.complete:
                if monotonic() >= deadline:
                    raise CameraError(Stage.LIST, Reason.TIMEOUT)
                # A final settings reply or another page can be in a separate datagram.
                # Extend neither the request deadline nor this drain on duplicates.
                until = min(deadline, monotonic() + dl04_sd.DRAIN_SECONDS)
                while monotonic() < until:
                    self._receive_pages(inventory, until)
                self.evidence.phase = 'listed'
                break
        return inventory.finish()

    def _receive_pages(self, inventory: dl04_sd.Inventory, deadline: float) -> None:
        bodies = (body for kind, code, _, body in self._poll(deadline) if (kind, code) == (4, 257))
        for body in bodies:
            try:
                inventory.add(body)
            except CameraError:
                # A rejected first page can be followed by different page layouts.
                # Inspect a bounded tail of the same request without accepting any data.
                rejected = inventory.evidence.rejection
                if rejected is not None:
                    for pending in bodies:
                        inventory.observe_rejected(pending)
                    until = min(deadline, monotonic() + dl04_sd.DRAIN_SECONDS)
                    try:
                        while not rejected.full and monotonic() < until:
                            for kind, code, _, pending in self._poll(until):
                                if (kind, code) == (4, 257):
                                    inventory.observe_rejected(pending)
                    except (CameraError, OSError):
                        pass  # Preserve the primary rejection.
                raise

    def original(self, recording: Recording) -> Transfer:
        if not self._expected_original and self._camera_zone is None:
            raise CameraError(Stage.DOWNLOAD, Reason.UNAVAILABLE)
        if self._selection is None or self.evidence.phase != 'listed':
            raise CameraError(Stage.DOWNLOAD, Reason.CLOSED)
        begin, end = self._selection
        self._selection = None
        # The bulk request distinguishes files by second and file type only.
        if (not isinstance(recording, Recording) or not recording.valid()
                or not begin <= recording.start_time < end
                or [r for r in self.inventory if r.start_time == recording.start_time] != [recording]):
            raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
        if recording.length != 65535 or recording.event_type != 4 or recording.src_status != 1:
            raise CameraError(Stage.DOWNLOAD, Reason.NOT_ORIGINAL)
        self.meter.start('metadata_request')
        self.evidence.phase = 'metadata'
        result = self._original(recording)
        self.evidence.phase = 'transferred'
        return result

    def _original(self, recording: Recording) -> Transfer:
        expected_second = (dl04_original.motion_second(recording, self._camera_zone)
                           if self._camera_zone is not None else None)
        self._batch(dl04_original.metadata_request(recording))
        blocks = None
        deadline = monotonic() + 15
        while blocks is None and monotonic() < deadline:
            for kind, code, _, body in self._poll(deadline):
                if kind not in (4, 0x1000004):
                    continue
                if code == 261 and blocks is None:
                    blocks = dl04_original.OriginalBlocks(recording, body, self.download)
                    self.meter.mark('metadata_reply')
                elif code in (257, 261, 263):
                    raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
        if blocks is None or monotonic() >= deadline:
            raise CameraError(Stage.DOWNLOAD, Reason.TIMEOUT)

        # OriginalBlocks has already required the exact ASCII motion HD pattern.
        # Only the independent card reference can also verify the three subsecond digits.
        if expected_second is not None:
            if blocks.name[:15] != expected_second:
                self.download.reject('capture_second', Reason.IDENTITY)
        elif blocks.name != self._expected_original:
            self.download.reject('card_filename', Reason.IDENTITY)
        self.evidence.phase = 'data'
        self.meter.start('data_request')
        self.meter.data.blocks = self.meter.data.repeats = 0
        self._batch(blocks.request())
        deadline = monotonic() + 45
        drain = None
        while monotonic() < (drain or deadline):
            for kind, code, _, body in self._poll(drain or deadline):
                if kind not in (4, 0x1000004):
                    continue
                if code == 263:
                    blocks.add(body)
                    self.meter.data.blocks = self.download.blocks
                    self.meter.data.repeats = self.download.repeats
                    if blocks.complete:
                        self.meter.start('last_block')
                elif code in (257, 261):
                    raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
            if blocks.complete and drain is None:
                if monotonic() >= deadline:
                    raise CameraError(Stage.DOWNLOAD, Reason.TIMEOUT)
                drain = min(deadline, monotonic() + dl04_sd.DRAIN_SECONDS)
        if not self.download.blocks:
            raise CameraError(Stage.DOWNLOAD, Reason.TIMEOUT)
        return blocks.transfer()

    def _logout(self, alive: bytes) -> None:
        self.meter.mark('logout')
        self.evidence.close = 'send_error'
        self._send(wire.logout(alive))
        self.evidence.close = 'receive_error'
        deadline = monotonic() + 1.5
        while monotonic() < deadline:
            reply = self._receive(deadline)
            if reply and wire.command(reply) == wire.CLOSE_REPLY:
                self.evidence.reply_bytes = len(reply)
                # Record only a comparison, never the identifier or raw reply.
                self.evidence.conversation_echo = alive[24:28] in reply[16:]
                if len(reply) in (124, 212):
                    self.evidence.route_echo = reply[58:60] == alive[12:14]
                    self.evidence.binding_echo = reply[60:68] == alive[20:28]
                if len(reply) in (52, 68, 124, 212):
                    self.evidence.status_zero = reply[16:20] == bytes(4)
                self.evidence.close = 'reply'
                self.meter.mark('logout_reply')
                return
        self.evidence.close = 'timeout'

    def close(self) -> bool:
        self._used = True
        self._password = b''
        self._diagnostic_keys = None
        self._expected_original = None
        self._selection = None
        self.inventory = ()
        self._kcp = None
        self._buffer.clear()
        self._outgoing.clear()
        if self._udp is not None:
            closing = monotonic()
            self.meter.start('close')
            try:
                if self._alive is not None:
                    self._logout(self._alive)
            finally:
                udp, self._udp, self._alive = self._udp, None, None
                self.evidence.udp_sent_bytes = self.meter.data.relay_udp.sent_bytes
                self.evidence.udp_received_bytes = self.meter.data.relay_udp.received_bytes
                self.evidence.oversized_datagrams = self.meter.oversized
                udp.close()
                self.evidence.local_closed = True
                self.meter.mark('local_closed')
                self.evidence.close_ms = round((monotonic() - closing) * 1000)
        # A correlated reply by itself does not establish server-side release.
        return False
