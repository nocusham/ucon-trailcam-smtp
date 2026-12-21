"""Use only synthetic JPEGs. Inspect the decoded attachment and the complete scene."""
from datetime import datetime
from io import BytesIO
import unittest
from unittest.mock import patch

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from ucon_trailcam_smtp.cloud_image import validate_original
from ucon_trailcam_smtp.image_footer import delivery_copy, footer_text
from ucon_trailcam_smtp.safe_diagnostics import (
    FooterOrientationError, FooterRenderError, FooterValidationError,
)


def original(size=(640, 480), background='white', orientation=1):
    width, height = size
    with Image.new('RGB', size, background) as scene, BytesIO() as data:
        draw = ImageDraw.Draw(scene)
        # Asymmetric corner markers and a last-row stripe expose a crop or rotation.
        draw.rectangle((0, 0, 47, 31), 'red')
        draw.rectangle((width - 32, 0, width - 1, 47), 'blue')
        draw.rectangle((0, height - 32, 63, height - 1), 'green')
        draw.rectangle((width - 48, height - 48, width - 1, height - 1), 'yellow')
        draw.line((0, height - 1, width - 1, height - 1), fill=(127, 127, 127))
        exif = Image.Exif()
        exif[274] = orientation
        scene.save(data, 'JPEG', quality=95, subsampling=0, exif=exif)
        return data.getvalue(), 'jpg', width, height, 'capture.jpg'


class FooterTests(unittest.TestCase):
    def test_exact_capture_time_and_zone_across_both_clock_changes(self):
        for utc, zone, expected in (
            ('2026-03-29T00:59:59', 'Europe/Berlin', '29.03.2026 01:59:59 MEZ'),
            ('2026-03-29T01:00:00', 'Europe/Berlin', '29.03.2026 03:00:00 MESZ'),
            ('2026-10-25T00:30:00', 'Europe/Berlin', '25.10.2026 02:30:00 MESZ'),
            ('2026-10-25T01:30:00', 'Europe/Berlin', '25.10.2026 02:30:00 MEZ'),
            ('2026-07-14T21:40:00', 'Asia/Kathmandu', '15.07.2026 03:25:00 +0545'),
            ('2026-01-01T04:30:00', 'America/New_York', '31.12.2025 23:30:00 EST'),
        ):
            event = dict(et_utc=int(datetime.fromisoformat(utc + 'Z').timestamp()), battery=87)
            with self.subTest(utc=utc, zone=zone):
                self.assertEqual(footer_text('Cam_1', event, zone), f'Cam_1 | Akku: 87% | {expected}')

    def test_only_integer_event_battery_and_capture_time(self):
        for value in (0, 1, 100, -1, 101, False, True, 83.0, '83', None, [], {}):
            event = {'et_utc': 1, 'battery': value}
            expected = f'{value}%' if type(value) is int and value in (0, 1, 100) else '-'
            with self.subTest(value=value):
                self.assertEqual(footer_text('Test', event, 'UTC'),
                                 f'Test | Akku: {expected} | 01.01.1970 00:00:01 UTC')
        self.assertIn(' | Akku: - | ', footer_text('Test', {'et_utc': 1}, 'UTC'))
        for stamp in (None, 0, True, '1', 4102444801):
            with self.assertRaises(FooterRenderError):
                footer_text('Test', {'et_utc': stamp}, 'UTC')

    def test_day_night_geometry_readability_and_quality(self):
        for size, background, alias in (
            ((640, 480), 'white', 'testkamera'),
            ((640, 480), 'black', 'W' * 64),
            ((1280, 720), 'gray', 'Wm_01234' * 8),
            ((5120, 2880), 'white', 'W' * 64),
            ((5120, 2880), 'black', 'testkamera'),
        ):
            with self.subTest(size=size, background=background, alias_length=len(alias)):
                width, height = size
                source = original(size, background)
                text = f'{alias} | Akku: 100% | 26.11.2026 14:58:21 MEZ'
                with patch.object(ImageFont, 'truetype', wraps=ImageFont.truetype) as loader:
                    data, ext, w, h, name = delivery_copy(source, text)
                self.assertIsInstance(loader.call_args.args[0], BytesIO)
                self.assertEqual((ext, w, name), ('jpg', width, source[4]))
                self.assertTrue(width * .04 <= h - height <= width * .06)
                self.assertEqual(validate_original(data), ('jpg', width, h))
                with Image.open(BytesIO(source[0])) as before, Image.open(BytesIO(data)) as after:
                    self.assertIsNone(after.getexif().get(274))
                    scene = after.crop((0, 0, w, height))
                    diff = ImageChops.difference(before, scene)
                    self.assertLess(max(ImageStat.Stat(diff).mean), 1.0)
                    self.assertLess(max(peak for _, peak in diff.getextrema()), 18)
                    strip = after.crop((0, height, w, h)).convert('L')
                    self.assertEqual(strip.getextrema(), (0, 255))
                    x0, y0, x1, y1 = strip.point(lambda v: 255 if v > 100 else 0).getbbox()
                    self.assertGreaterEqual(min(x0, w - x1), width // 60)
                    self.assertGreaterEqual(min(y0, h - height - y1), width // 120)
                    self.assertGreaterEqual(y1 - y0, width // 48)
                    self.assertGreater(x1 - x0, width * .65)
                    self.assertAlmostEqual(x0, w - x1, delta=width // 100)

    def test_grayscale_night_image_includes_partial_edge_blocks(self):
        size = (641, 481)
        with Image.linear_gradient('L').resize(size) as scene, BytesIO() as data:
            scene.save(data, 'JPEG')
            src = data.getvalue(), 'jpg', *size, 'night.jpg'
        copy = delivery_copy(src, 'Cam | Akku: - | 26.11.2026 14:58:21 MEZ')
        self.assertEqual(validate_original(copy[0]), ('jpg', 641, 513))
        with Image.open(BytesIO(copy[0])) as jpeg:
            self.assertLess(max(jpeg.getpixel((0, 0))), 5)
            self.assertGreater(min(jpeg.getpixel((640, 480))), 250)

    def test_orientation_conflicts_stop_before_encoding(self):
        for value in (2, 3, 4, 5, 6, 7, 8, 9):
            with self.subTest(value=value), self.assertRaises(FooterOrientationError):
                delivery_copy(original(orientation=value), 'Cam | Akku: - | 26.11.2026 14:58:21 MEZ')

    def test_canvas_limit_and_unreadably_narrow_image_stop_before_allocation(self):
        text = 'Cam | Akku: - | 26.11.2026 14:58:21 MEZ'
        for w, h in ((8000, 5000), (60000, 50), (100, 80)):
            with self.subTest(width=w), patch.object(Image, 'new') as allocate:
                with self.assertRaises(FooterRenderError):
                    delivery_copy((b'', 'jpg', w, h, 'test.jpg'), text)
                allocate.assert_not_called()

    def test_wrong_bytes_dimensions_scene_or_strip_are_rejected_after_encoding(self):
        source = original()
        text = 'Cam | Akku: - | 26.11.2026 14:58:21 MEZ'
        other_scene = delivery_copy(original(background='black'), text)[0]
        other_strip = delivery_copy(source, text.replace('Cam', 'Bar'))[0]
        for invalid in (b'not a JPEG', source[0], original((639, 512))[0], other_scene, other_strip):
            with patch('ucon_trailcam_smtp.image_footer._encode', return_value=invalid):
                with self.assertRaises(FooterValidationError):
                    delivery_copy(source, text)
