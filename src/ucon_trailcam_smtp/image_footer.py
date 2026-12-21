"""In-memory JPEG delivery copies and private per-message footer evidence."""
import hashlib
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageFont
from PIL.ExifTags import Base

from ucon_trailcam_smtp.cloud_image import MAX_PIXELS, validate_original
from ucon_trailcam_smtp.event_metadata import event_battery, valid_event_timestamp
from ucon_trailcam_smtp.mail_subject import capture_time
from ucon_trailcam_smtp.safe_diagnostics import (
    FooterOrientationError, FooterRenderError, FooterValidationError,
)


def footer_text(camera_name, event, timezone):
    if not camera_name or not valid_event_timestamp(event.get('et_utc')):
        raise FooterRenderError
    battery = event_battery(event)
    charge = '-' if battery is None else f'{battery}%'
    when = capture_time(event['et_utc'], timezone=timezone)
    return f'{camera_name} | Akku: {charge} | {when}'


def _strip(width, height, text):
    """Fit the entire line, keeping long aliases tall enough on small images."""
    padding = max(4, round(width / 100))
    target = max(12, round(width / 32))
    strip_height = target + 2 * padding
    available = width - 4 * padding
    if available < 4 * len(text) or width * (height + strip_height) > MAX_PIXELS:
        raise FooterRenderError
    # Pillow embeds the typeface. Rasterize at higher resolution for small text.
    size = min(256, max(64, width // 16))
    font = ImageFont.load_default(size=size)
    stroke = round(size / 64)
    left, top, right, bottom = font.getbbox(text, stroke_width=stroke)
    mask = Image.new('L', (right - left, bottom - top))
    ImageDraw.Draw(mask).text((-left, -top), text, font=font, fill=255, stroke_width=stroke)
    if not mask.getbbox():
        raise FooterRenderError
    line_width = min(available, round(mask.width * target / mask.height))
    line_height = max(round(target * 0.72), round(mask.height * line_width / mask.width))
    line = mask.resize((line_width, line_height), Image.Resampling.LANCZOS)
    strip = Image.new('L', (width, strip_height), 0)
    strip.paste(line, ((width - line.width) // 2, (strip.height - line.height) // 2))
    return strip


def _encode(scene, strip):
    # Explicit paste boxes require an exact fit. No text drawing touches the scene.
    width, height = scene.size
    with Image.new('RGB', (width, height + strip.height)) as canvas, BytesIO() as output:
        canvas.paste(scene, (0, 0, width, height))
        canvas.paste(strip, (0, height, width, canvas.height))
        canvas.save(output, 'JPEG', quality=95, subsampling=0)
        return output.getvalue()


def delivery_copy(image, text):
    data, _, width, height, filename = image
    try:
        strip = _strip(width, height, text)
        new_height = height + strip.height
        with Image.open(BytesIO(data), formats=('JPEG',)) as source:
            if source.getexif().get(Base.Orientation, 1) != 1:
                # Rotating pixels or retaining a rotation tag would move the scene or strip.
                raise FooterOrientationError
            if source.size != (width, height):
                raise FooterValidationError
            scene = source if source.mode == 'RGB' else source.convert('RGB')
            try:
                reference = scene.reduce(16)
                encoded = _encode(scene, strip)
            finally:
                scene.close()
    except FooterRenderError:
        raise
    except Exception:
        raise FooterRenderError from None

    def check_canvas(decoded):
        if (decoded.size != (width, new_height) or decoded.mode != 'RGB'
                or decoded.getexif().get(Base.Orientation, 1) != 1):
            raise FooterValidationError
        # Compare all 16x16 scene averages and every strip pixel during the JPEG
        # decode. Allow small compression differences on the 0..255 scale.
        photo = decoded.reduce(16, box=(0, 0, width, height))
        band = decoded.crop((0, height, width, new_height)).convert('L')
        peaks = ImageChops.difference(reference, photo).getextrema()
        if max(high for _, high in peaks) > 24 or ImageChops.difference(strip, band).getextrema()[1] > 32:
            raise FooterValidationError

    try:
        actual = validate_original(encoded, check_decoded=check_canvas)
    except Exception:
        raise FooterValidationError from None
    if actual != ('jpg', width, new_height):
        raise FooterValidationError
    return encoded, 'jpg', width, new_height, filename


class FooterBatch:
    """Keep only small receipts until size splitting determines each message."""

    def __init__(self, timezone):
        self.timezone = timezone
        self.receipts = {}

    def render(self, image, camera_name, event):
        text = footer_text(camera_name, event, self.timezone)
        copy = delivery_copy(image, text)
        data, _, width, height, _ = copy
        self.receipts[event['itemid']] = {
            'itemid': event['itemid'], 'text': text, 'width': width, 'height': height,
            'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
        }
        return copy, text

    def route(self, route, rows):
        if self.timezone is None:
            return route
        # Resolution requires the same route snapshot for every row of a group.
        return {**route, 'image_footer': {
            'timezone': self.timezone, 'attachments': [self.receipts[row[1]] for row in rows],
        }}
