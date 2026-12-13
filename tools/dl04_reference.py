"""Checkout-only reference. Run the SDK list and optional original path over a verified DL04 binding."""
import struct
from collections.abc import Iterator
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from kcp.extension import KCP

from ucon_trailcam_smtp.camera import (
    CameraError,
    Reason,
    Recording,
    SDPage,
    Stage,
    Transfer,
)
from ucon_trailcam_smtp.camera import _p4p as wire
from ucon_trailcam_smtp.camera.dl04_metrics import Meter
from ucon_trailcam_smtp.camera.dl04_relay import DL04Reader
from ucon_trailcam_smtp.camera.dl04_sd import DRAIN_SECONDS, ListEvidence, query_bounds
from ucon_trailcam_smtp.h4_download import download_photo, native_photo_filename
from ucon_trailcam_smtp.h4_events import list_events_staged
from ucon_trailcam_smtp.sdk_relay import DiagnosticRelay, relay_compat


def check_version() -> None:
    if version('p4p-camera-sdk') != '0.1.16':
        raise ValueError


@contextmanager
def _temporary_io(meter: Meter) -> Iterator[None]:
    start = meter.clock()
    try:
        yield
    finally:
        us = round((meter.clock() - start) * 1_000_000)
        meter.data.temporary_io_us = (meter.data.temporary_io_us or 0) + us


@contextmanager
def _folder(meter: Meter) -> Iterator[Path]:
    with _temporary_io(meter):
        temp = TemporaryDirectory(prefix='dl04-reference-')
    try:
        yield Path(temp.name)
    finally:
        with _temporary_io(meter):
            temp.cleanup()


class _Reference(DiagnosticRelay):
    """Use the service's RDT and SDK parsers, without SDK discovery or fallback."""
    def __init__(self, meter: Meter | None = None) -> None:
        # The socket is already bound. The SDK needs no credentials at this stage.
        super().__init__('', '')
        self.meter = meter or Meter('sdk', clock=monotonic)
        self._offsets: set[int] = set()
        self.started = monotonic()
        self.pages = ListEvidence()
        self.write_failed = False
        self.rows_seen = 0
        self._pending: list[bytes] = []
        self.photo: Recording | None = None
        self.expected_name: str | None = None
        self.metadata: bytes | None = None
        self.observed_type: int | None = None

    def _clock(self):
        return int((monotonic() - self.started) * 1000)

    def send_avctrl(self, command, **options):
        if command == 2:
            self.meter.start('stop_live')
        return super().send_avctrl(command, **options)

    def send_ioctrl_batch(self, channel, commands):
        commands = tuple(commands)
        if any(code == 256 for code, _ in commands):
            self.meter.start('list_request')
        elif any(code == 262 for code, _ in commands):
            self.meter.start('data_request')
            self.meter.data.blocks = self.meter.data.repeats = 0
        elif any(code == 960 for code, _ in commands):
            self.meter.start('settings')
        return super().send_ioctrl_batch(channel, commands)

    def _observe_block(self, body: bytes) -> None:
        # Count accepted positions only. The service still checks the payload and digest.
        if self.metadata is None:
            return
        size = int.from_bytes(self.metadata[8:12], 'little')
        offset, length = struct.unpack_from('<II', body, 16)
        if (offset >= size or offset % 1200 or length != min(1200, size - offset)
                or len(body) < 24 + length):
            return
        if offset in self._offsets:
            self.meter.data.repeats = (self.meter.data.repeats or 0) + 1
        self._offsets.add(offset)
        self.meter.data.blocks = len(self._offsets)
        if len(self._offsets) == (size + 1199) // 1200:
            self.meter.start('last_block')

    def _drain_frames(self):
        for kind, body in super()._drain_frames():
            if self.write_failed:
                raise CameraError(Stage.LIST, Reason.FAILED)
            if kind == 961 and len(body) != 368:
                raise CameraError(Stage.LIST, Reason.INVALID)
            if kind in (0x10011, 0x10013):
                self.meter.media(len(body))
            if kind == 961 and self.phase == 'settings init':
                self.meter.start('settings_reply')
            if self.photo is not None and kind in (261, 263):
                # Observe what the service receives. Never substitute card or native-reader data.
                if kind == 261:
                    if self.phase != 'photo metadata' or self.metadata is not None or len(body) < 28:
                        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
                    if native_photo_filename(body) != self.expected_name:
                        raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
                    self.metadata = body
                    self.meter.mark('metadata_reply')
                else:
                    if self.phase != 'photo data' or len(body) < 24:
                        raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
                    if int.from_bytes(body[4:8], 'little') != self.photo.start_time:
                        raise CameraError(Stage.DOWNLOAD, Reason.IDENTITY)
                    if body[10] != 3:
                        raise CameraError(Stage.DOWNLOAD, Reason.NOT_ORIGINAL)
                    self.observed_type = body[10]
                    self._observe_block(body)
            if kind != 257:
                yield kind, body
                continue
            for response in self._sdk_pages(body):
                yield kind, response

    def _sdk_pages(self, body: bytes) -> Iterator[bytes]:
        """Adapt only the missing total for the staged SDK reader, never the record bytes."""
        if self.phase != 'SD query' or len(body) < 12 or body[:4] != bytes(4):
            raise CameraError(Stage.LIST, Reason.INVALID)
        tag, flag, count, total = struct.unpack_from('<BBBH', body, 5)
        if len(body) != 12 + count * 8:
            raise CameraError(Stage.LIST, Reason.INVALID)
        stats = self.pages
        if stats.total is not None and total != stats.total:
            raise CameraError(Stage.LIST, Reason.INCOMPLETE)
        stats.pages += 1
        self.rows_seen += count
        if stats.pages > 1024 or (total and not count):
            raise CameraError(Stage.LIST, Reason.INCOMPLETE)
        continuation = count > 0 and total == 0
        if continuation or stats.deferred_pages:
            stats.zero_based_order = stats.zero_based_order is not False and tag == stats.pages - 1
        if continuation:
            if count != 126 or flag or body[4] or any(body[10:12]):
                raise CameraError(Stage.LIST, Reason.INVALID)
            self._pending.append(body)
            stats.deferred_pages += 1
            return
        if count > total:
            raise CameraError(Stage.LIST, Reason.INVALID)
        stats.total = total
        if stats.deferred_pages:
            if (flag != 1 or total <= 126 or not 1 <= count <= 126 or body[4] or any(body[10:12])):
                raise CameraError(Stage.LIST, Reason.INVALID)
            stats.final_rows = count
        if self._pending:
            # The staged reader stops at the first complete total. Require the final
            # page to contribute to that total before passing buffered copies to it.
            keys = {row for part in self._pending for row in struct.iter_unpack('<IHBB', part[12:])}
            if len(keys) >= total:
                raise CameraError(Stage.LIST, Reason.INVALID)
            keys.update(struct.iter_unpack('<IHBB', body[12:]))
            if len(keys) != total:
                raise CameraError(Stage.LIST, Reason.INCOMPLETE if len(keys) < total else Reason.INVALID)
            for part in self._pending:
                yield part[:8] + body[8:10] + part[10:]
            self._pending.clear()
        yield body


class ReferenceReader(DL04Reader):
    """Separate KCP session and SDK list parser, sharing only checked connection setup and cleanup."""
    _reference: _Reference | None = None

    def open(self) -> str:
        check_version()
        alive = self._open_bound()
        stream = self._reference = _Reference(self.meter)
        stream.sock = self._udp
        stream.relay_addr = self._peer
        stream.keepalive = wire.bind(alive)
        stream.kcp = KCP(int.from_bytes(alive[24:28], 'little', signed=True),
                         no_delay=True, update_interval=10, resend_count=0, no_congestion_control=True,
                         send_window_size=128, receive_window_size=256)

        def output(_, data):
            try:
                self._send(wire.encode(0x00241409, bytes(data), route=alive[6:8]))
            except (OSError, CameraError):
                stream.write_failed = True

        stream.kcp.include_outbound_handler(output)
        self._send(stream.keepalive)
        self.evidence.phase = 'media'
        with relay_compat(stream):
            stream.wait_for_live_stream()
        self.evidence.first_media_ms = round((monotonic() - self._start) * 1000)
        self.meter.mark('first_media')
        self.evidence.phase = 'reference_stream'
        return self._uid.rstrip(b'\0').decode('ascii')

    def _list(self, begin: int, end: int) -> tuple[SDPage, ...]:
        stream = self._reference
        if stream is None or self.evidence.phase != 'reference_stream':
            raise CameraError(Stage.LIST, Reason.CLOSED)
        first, last = query_bounds(begin, end)
        self.evidence.phase = 'reference_listing'
        self.evidence.listing = stream.pages
        try:
            with relay_compat(stream):
                events = list_events_staged(stream, first, last, flow='app', wait_live=False)
                # The SDK stops at the first complete total. Check pending and trailing
                # pages and acknowledge the paired settings reply before logout.
                keys = {(e.start_time, e.length, e.src_event, e.src_status) for e in events}
                for kind, body in stream.poll_ioctrl(timeout=DRAIN_SECONDS):
                    if kind == 257 and any(row not in keys for row in struct.iter_unpack('<IHBB', body[12:])):
                        raise CameraError(Stage.LIST, Reason.INVALID)
        except TimeoutError:
            if stream.pages.pages:
                raise CameraError(Stage.LIST, Reason.INCOMPLETE) from None
            raise
        except ValueError:
            raise CameraError(Stage.LIST, Reason.INVALID) from None
        if stream.write_failed or stream.pages.total is None:
            raise CameraError(Stage.LIST, Reason.FAILED)
        rows = tuple(Recording(e.start_time, e.length, e.event_type, e.src_event, e.src_status)
                     for e in events)
        if any(not first <= e.start_time <= last for e in rows):
            raise CameraError(Stage.LIST, Reason.INVALID)
        stream.pages.unique = len(rows)
        stream.pages.duplicates = stream.rows_seen - len(rows)
        self.evidence.phase = 'listed'
        return (SDPage(stream.pages.total, rows),)

    def _original(self, recording: Recording) -> Transfer:
        stream = self._reference
        if stream is None:
            raise CameraError(Stage.DOWNLOAD, Reason.CLOSED)
        stream.photo = recording
        stream.expected_name = self._expected_original
        # The unchanged service writes the verified file exclusively. Give it
        # a private temporary directory and never provide a reference override.
        try:
            with _folder(self.meter) as folder, relay_compat(stream):
                path = download_photo(stream, recording, 3, folder / 'candidate.jpg',
                                      preserve_filename=True, require_native_filename=True,
                                      output_io=_temporary_io(self.meter))
                with _temporary_io(self.meter):
                    name, data = path.name, path.read_bytes()
                if stream.metadata is None or stream.observed_type is None or stream.write_failed:
                    raise CameraError(Stage.DOWNLOAD, Reason.INCOMPLETE)
                # The SDK stops as soon as the last distinct block has arrived.
                for code, body in stream.poll_ioctrl(timeout=DRAIN_SECONDS):
                    if code == 263:
                        offset, length = struct.unpack_from('<II', body, 16)
                        if (offset >= len(data) or offset % 1200 or length != min(1200, len(data) - offset)
                                or body[24:24 + length] != data[offset:offset + length]):
                            raise CameraError(Stage.DOWNLOAD, Reason.INVALID)
                if stream.write_failed:
                    raise CameraError(Stage.DOWNLOAD, Reason.FAILED)
                size = int.from_bytes(stream.metadata[8:12], 'little')
                return Transfer(recording, stream.observed_type, name, size,
                                stream.metadata[12:28], (data,))
        except ValueError:
            raise CameraError(Stage.DOWNLOAD, Reason.INVALID) from None
        finally:
            stream.stage_notes.clear()
            stream.photo = stream.metadata = stream.expected_name = None

    def close(self) -> bool:
        if self._reference is not None:
            self._reference._pending.clear()
            self._reference.kcp = None
            self._reference.sock = None
            self._reference = None
        return super().close()
