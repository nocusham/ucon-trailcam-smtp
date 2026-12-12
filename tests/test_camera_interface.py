"""The same offline contract for whole and paged camera responses."""
import asyncio
import hashlib
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from ucon_trailcam_smtp.camera import (
    CameraError,
    Device,
    ReadSession,
    Reason,
    Recording,
    SDPage,
    Stage,
    Transfer,
    discover,
    select_device,
)

UID = 'fixture-camera'
PHOTO = Recording(102, 65535, 4, 132, 1)
CLIP = Recording(100, 10, 4, 4, 0)
NAME = 'synthetic-original.JPG'


def jpeg():
    stream = BytesIO()
    Image.new('RGB', (32, 16), 'green').save(stream, 'JPEG')
    return stream.getvalue()


JPEG = jpeg()


class SnapshotReader:
    def __init__(self):
        self.records = (CLIP, PHOTO)
        self.offer = Transfer(PHOTO, 3, NAME, len(JPEG), hashlib.md5(JPEG).digest(), (JPEG,))
        self.calls = []
        self.ready_uid = UID
        self.confirmed = True

    def open(self):
        self.calls.append('open')
        return self.ready_uid

    def pages(self, begin, end):
        self.calls.append(('list', begin, end))
        return (SDPage(len(self.records), self.records),)

    def original(self, recording):
        self.calls.append(('original', recording))
        return self.offer

    def close(self):
        self.calls.append('close')
        return self.confirmed


class PagedReader(SnapshotReader):
    """Repeat the first page, then deliver the rest and split the byte stream."""

    def pages(self, begin, end):
        self.calls.append(('list', begin, end))
        total = len(self.records)
        yield SDPage(total, self.records[:1])
        yield SDPage(total, self.records[:1])
        if total > 1:
            yield SDPage(total, self.records[1:])

    def original(self, recording):
        self.calls.append(('original', recording))
        chunks = (part for chunk in self.offer.chunks
                  for part in (chunk[:17], chunk[17:]) if part)
        return replace(self.offer, chunks=chunks)


class SimulatedAccount:
    def __init__(self, reader):
        self.devices = [Device('other', SnapshotReader, 'same name'),
                        Device(UID, lambda: reader, 'same name')]

    async def discover(self):
        return self.devices


class SnapshotContractTests(unittest.TestCase):
    reader_type = SnapshotReader

    def setUp(self):
        self.reader = self.reader_type()
        self.account = SimulatedAccount(self.reader)
        self.devices = asyncio.run(discover(self.account))
        self.device = select_device(self.devices, uid=UID)

    def read(self, *, others=()):
        with ReadSession(self.device) as session:
            session.list_events(90, 110)
            return session.dl04_original(100, other_captures=others)

    @contextmanager
    def failure(self, stage, reason, *, opened=True):
        self.reader.calls.clear()
        with self.assertRaises(CameraError) as caught:
            yield
        error = caught.exception
        self.assertEqual((error.stage, error.reason), (stage, reason))
        self.assertEqual(str(error), f'Camera stage={stage} reason={reason}')
        if opened:
            self.assertEqual(self.reader.calls[-1], 'close')
            self.assertEqual(self.reader.calls.count('close'), 1)
        else:
            self.assertEqual(self.reader.calls, [])

    def test_uid_selection_and_verified_original(self):
        self.assertIs(self.device, self.devices[1])
        image = self.read()
        self.assertEqual(self.reader.calls, ['open', ('list', 90, 110),
                                            ('original', PHOTO), 'close'])
        self.assertEqual((image.recording, image.filename, image.data), (PHOTO, NAME, JPEG))
        self.assertEqual((image.width, image.height, image.size), (32, 16, len(JPEG)))
        self.assertEqual(image.md5, hashlib.md5(JPEG).hexdigest())
        self.assertEqual(image.sha256, hashlib.sha256(JPEG).hexdigest())
        self.assertNotIn(UID, repr(self.devices))
        self.assertNotIn(NAME, repr((image, self.reader.offer)))

    def test_two_different_photos_share_one_session_and_inventory(self):
        second = replace(PHOTO, start_time=108)
        self.reader.records = (PHOTO, second)
        with ReadSession(self.device) as session:
            session.list_events(90, 112)
            first = session.dl04_original(100, other_captures=(108,))
            self.reader.offer = replace(self.reader.offer, recording=second, filename='next.jpg')
            last = session.dl04_original(108, other_captures=(100,))
        self.assertEqual((first.recording, last.recording), (PHOTO, second))
        self.assertEqual(self.reader.calls, ['open', ('list', 90, 112),
                                            ('original', PHOTO), ('original', second), 'close'])

    def test_invalid_missing_or_duplicate_uid_never_opens(self):
        for uid, devices, reason in (
            ('', self.devices, Reason.INVALID),
            ('same name', self.devices, Reason.MISSING),
            (UID, self.devices[:1], Reason.MISSING),
            (UID, (*self.devices, self.device), Reason.AMBIGUOUS),
        ):
            with self.subTest(reason=reason), self.failure(Stage.SELECT, reason, opened=False):
                select_device(devices, uid=uid)

    def test_discovery_errors_are_safe(self):
        for exc, reason in ((TimeoutError, Reason.TIMEOUT), (ValueError, Reason.FAILED)):
            with (patch.object(self.account, 'discover', side_effect=exc('sensitive fixture')),
                  self.failure(Stage.ACCOUNT, reason, opened=False)):
                asyncio.run(discover(self.account))
        self.account.devices.append(Device(' ', SnapshotReader))
        with self.failure(Stage.ACCOUNT, Reason.INVALID, opened=False):
            asyncio.run(discover(self.account))

    def test_provider_notes_and_exception_chain_stay_private(self):
        error = CameraError(Stage.ACCOUNT, Reason.INVALID)
        error.add_note('sensitive fixture')
        error.__cause__ = ValueError('sensitive fixture')
        with (patch.object(self.account, 'discover', side_effect=error),
              self.assertRaises(CameraError) as failure):
            asyncio.run(discover(self.account))
        self.assertEqual(failure.exception.reason, Reason.INVALID)
        self.assertTrue(failure.exception.__suppress_context__)
        self.assertIsNone(failure.exception.__cause__)
        self.assertFalse(hasattr(failure.exception, '__notes__'))

    def test_readiness_must_confirm_selected_device(self):
        self.reader.ready_uid = 'other'
        with self.failure(Stage.OPEN, Reason.IDENTITY):
            self.read()
        self.assertEqual(self.reader.calls, ['open', 'close'])

    def test_timeout_on_open_listing_or_download(self):
        for method, stage in (('open', Stage.OPEN), ('pages', Stage.LIST),
                              ('original', Stage.DOWNLOAD)):
            with (self.subTest(method=method),
                  patch.object(self.reader, method, side_effect=TimeoutError('sensitive fixture')),
                  self.failure(stage, Reason.TIMEOUT)):
                self.read()

    def test_unique_records_before_half_open_filtering(self):
        first = replace(CLIP, start_time=90, length=0)
        last = replace(PHOTO, start_time=110)
        self.reader.records = (first, CLIP, PHOTO, last)
        with ReadSession(self.device) as session:
            self.assertEqual(session.list_events(90, 110), (first, CLIP, PHOTO))
        self.assertEqual(self.reader.calls[-1], 'close')

    def test_confirmed_empty_list_and_clip_only_are_missing(self):
        for records in ((), (CLIP,), (replace(PHOTO, start_time=103),)):
            self.reader.records = records
            with self.failure(Stage.MATCH, Reason.MISSING):
                self.read()
            self.assertEqual(self.reader.calls, ['open', ('list', 90, 110), 'close'])

    def test_ambiguity_even_with_exact_match_or_other_cloud_claims(self):
        exact = replace(PHOTO, start_time=100)
        for records, others in (
            ((exact, PHOTO), ()),
            ((PHOTO, replace(PHOTO, src_status=2)), ()),
            ((PHOTO,), (104,)),
            ((PHOTO,), (100,)),
        ):
            self.reader.records = records
            with self.failure(Stage.MATCH, Reason.AMBIGUOUS):
                self.read(others=others)
            self.assertEqual(self.reader.calls, ['open', ('list', 90, 110), 'close'])

    def test_no_download_without_full_matching_window(self):
        for bounds in (None, (99, 110), (90, 102)):
            with self.failure(Stage.MATCH, Reason.INCOMPLETE), ReadSession(self.device) as session:
                if bounds:
                    session.list_events(*bounds)
                session.dl04_original(100, other_captures=())
            self.assertNotIn(('original', PHOTO), self.reader.calls)

    def test_incomplete_changing_and_conflicting_list(self):
        partial = SDPage(2, (PHOTO,))
        for pages, reason in (
            ((), Reason.INCOMPLETE),
            ((partial,), Reason.INCOMPLETE),
            ((partial, partial), Reason.INCOMPLETE),
            ((partial, SDPage(1, (PHOTO,))), Reason.INCOMPLETE),
            ((SDPage(1, (PHOTO, CLIP)),), Reason.INVALID),
            ((SDPage(1, (replace(PHOTO, src_status=256),)),), Reason.INVALID),
            ((SDPage(1, (replace(PHOTO, start_time=True),)),), Reason.INVALID),
            ((partial, SDPage(2, (replace(PHOTO, event_type=3),))), Reason.INVALID),
        ):
            with (self.subTest(pages=pages), patch.object(self.reader, 'pages', return_value=pages),
                  self.failure(Stage.LIST, reason)):
                self.read()
            self.assertEqual(self.reader.calls, ['open', 'close'])

    def test_read_all_pages_before_trusting_reported_total(self):
        def unfinished():
            yield SDPage(1, (PHOTO,))
            raise TimeoutError('sensitive fixture')

        with (patch.object(self.reader, 'pages', return_value=unfinished()),
              self.failure(Stage.LIST, Reason.TIMEOUT)):
            self.read()
        self.assertEqual(self.reader.calls, ['open', 'close'])

    def test_failed_refresh_invalidates_previous_window(self):
        with ReadSession(self.device) as session:
            session.list_events(90, 110)
            with self.assertRaises(CameraError) as failure:
                session.list_events(100, 100)
            self.assertEqual(failure.exception.reason, Reason.INVALID)
            with self.assertRaises(CameraError) as failure:
                session.dl04_original(100, other_captures=())
            self.assertEqual(failure.exception.reason, Reason.INCOMPLETE)
        self.assertEqual(self.reader.calls, ['open', ('list', 90, 110), 'close'])

    def test_refuse_preview_despite_matching_bytes_name_and_checksum(self):
        self.reader.offer = replace(self.reader.offer, file_type=2)
        with self.failure(Stage.DOWNLOAD, Reason.NOT_ORIGINAL):
            self.read()

    def test_reject_different_recording_even_with_same_timestamp(self):
        for status in (2, True):
            self.reader.offer = replace(self.reader.offer, recording=replace(PHOTO, src_status=status))
            with self.failure(Stage.DOWNLOAD, Reason.IDENTITY):
                self.read()

    def test_requires_safe_native_filename_and_bounded_size(self):
        for field, value in (('filename', ''), ('filename', '../unsafe.jpg'),
                             ('filename', 'clip.mp4'), ('size', 0), ('size', 16 * 1024**2 + 1)):
            with (self.subTest(field=field, value=value),
                  patch.object(self.reader, 'offer', replace(self.reader.offer, **{field: value})),
                  self.failure(Stage.DOWNLOAD, Reason.INVALID)):
                self.read()

    def test_declared_size_must_match_exactly(self):
        for data, reason in ((JPEG[:-1], Reason.INCOMPLETE), (JPEG + b'x', Reason.INVALID)):
            self.reader.offer = replace(self.reader.offer, chunks=(data,))
            with self.failure(Stage.DOWNLOAD, reason):
                self.read()

    def test_interrupted_transfer_never_returns_partial_bytes(self):
        def interrupted():
            yield JPEG[:40]
            raise TimeoutError('sensitive fixture')

        self.reader.offer = replace(self.reader.offer, chunks=interrupted())
        with self.failure(Stage.DOWNLOAD, Reason.TIMEOUT):
            self.read()

    def test_reject_missing_and_wrong_camera_md5(self):
        for digest in (b'', bytes(16), hashlib.md5(b'wrong').digest()):
            self.reader.offer = replace(self.reader.offer, md5=digest)
            with self.failure(Stage.DOWNLOAD, Reason.CHECKSUM):
                self.read()

    def test_matching_hash_and_jpeg_markers_are_insufficient(self):
        data = b'\xff\xd8invalid\xff\xd9'
        self.reader.offer = replace(self.reader.offer, chunks=(data,), size=len(data),
                                    md5=hashlib.md5(data).digest())
        with self.failure(Stage.DOWNLOAD, Reason.INVALID):
            self.read()

    def test_no_read_after_context_exit(self):
        with ReadSession(self.device) as session:
            session.list_events(90, 110)
        with self.assertRaises(CameraError) as failure:
            session.dl04_original(100, other_captures=())
        self.assertEqual(failure.exception.reason, Reason.CLOSED)
        self.assertEqual(self.reader.calls, ['open', ('list', 90, 110), 'close'])

    def test_unconfirmed_close_is_distinct_from_verified_read(self):
        self.reader.confirmed = False
        with self.failure(Stage.CLOSE, Reason.UNCONFIRMED), ReadSession(self.device) as session:
            session.list_events(90, 110)
            self.assertEqual(session.dl04_original(100, other_captures=()).data, JPEG)

    def test_close_timeout_preserves_primary_failure(self):
        self.reader.records = ()
        with (patch.object(self.reader, 'close', side_effect=TimeoutError('sensitive fixture')) as close,
              self.assertRaises(CameraError) as failure):
            self.read()
        close.assert_called_once_with()
        self.assertEqual(failure.exception.reason, Reason.MISSING)
        self.assertEqual(failure.exception.__notes__, ['Camera stage=close reason=timeout'])

    def test_caller_interruption_still_closes(self):
        with self.assertRaises(KeyboardInterrupt), ReadSession(self.device):
            raise KeyboardInterrupt
        self.assertEqual(self.reader.calls, ['open', 'close'])


class PagedContractTests(SnapshotContractTests):
    reader_type = PagedReader


class CameraImportTests(unittest.TestCase):
    def test_import_with_only_standard_library_and_runtime_source(self):
        src = Path(__file__).resolve().parents[1] / 'src'
        code = ('import sys\n'
                'sys.path.insert(0, sys.argv[1])\n'
                'import ucon_trailcam_smtp.camera\n')
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([sys.executable, '-I', '-S', '-B', '-c', code, str(src)],
                           cwd=tmp, check=True, timeout=10)
