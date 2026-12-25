"""In-memory JPEG delivery copies and private per-message footer evidence."""
import hashlib
from dataclasses import dataclass
from io import BytesIO

from PIL import Image, ImageChops, ImageDraw, ImageFont
from PIL.ExifTags import Base

from ucon_trailcam_smtp.camera_telemetry import observed_signal
from ucon_trailcam_smtp.cloud_image import MAX_PIXELS, validate_original
from ucon_trailcam_smtp.event_metadata import event_battery, valid_event_timestamp
from ucon_trailcam_smtp.mail_subject import capture_time
from ucon_trailcam_smtp.safe_diagnostics import (
    FooterOrientationError, FooterRenderError, FooterValidationError, VideoValidationError,
)


@dataclass(frozen=True)
class FooterLine:
    alias: str
    battery: int | None
    signal: int | None
    when: str

    @property
    def charge(self):
        return '-' if self.battery is None else f'{self.battery}%'

    @property
    def reception(self):
        return '-' if self.signal is None else str(self.signal)

    @property
    def text(self):
        """Accessible equivalents of the two icons for plain mail and receipts."""
        return f'{self.alias} | BAT {self.charge} | SIG {self.reception} | {self.when}'


def footer_line(camera_name, event, timezone, observation=None):
    if not camera_name or not valid_event_timestamp(event.get('et_utc')):
        raise FooterRenderError
    return FooterLine(camera_name, event_battery(event), observed_signal(observation),
                      capture_time(event['et_utc'], timezone=timezone))


def _battery(height, percent):
    """Draw the case and terminal even when the event has no charge reading."""
    w = round(height * 1.5)
    icon = Image.new('L', (w, height))
    draw = ImageDraw.Draw(icon)
    stroke = round(height * .08)
    top = round(height * .15)
    right, bottom = w - 2 * stroke, height - top - 1
    draw.rounded_rectangle((0, top, right, bottom), radius=stroke, outline=255, width=stroke)
    draw.rectangle((right, height // 3, w - 1, 2 * height // 3), fill=255)
    if percent:
        inset = stroke * 2
        fill = max(1, round((right + 1 - 2 * inset) * percent / 100))
        draw.rectangle((inset, top + inset, inset + fill - 1, bottom - inset), fill=255)
    return icon


def _antenna(height):
    """The fixed antenna identifies the raw UBIA code without implying a scale."""
    radius = round(height * .53)
    icon = Image.new('L', (2 * radius + 1, height))
    draw = ImageDraw.Draw(icon)
    y = round(height * .40)
    stroke = round(height * .09)
    for r in (radius, round(height * .32)):
        box = (radius - r, y - r, radius + r, y + r)
        draw.arc(box, -45, 45, fill=255, width=stroke)
        draw.arc(box, 135, 225, fill=255, width=stroke)
    draw.ellipse((radius - stroke, y - stroke, radius + stroke, y + stroke), fill=255)
    draw.line((radius, y, radius, height - 1), fill=255, width=stroke)
    return icon


def _strip(width, height, line):
    """Fit a single baseline. Keep the two icons proportional even for long aliases."""
    padding = max(4, round(width / 100))
    target = max(12, round(width / 32))
    strip_height = target + 2 * padding
    available = width - 4 * padding
    if available < 4 * len(line.text) or width * (height + strip_height) > MAX_PIXELS:
        raise FooterRenderError
    # Pillow embeds the typeface. Rasterize at higher resolution for small text.
    size = min(256, max(64, width // 16))
    font = ImageFont.load_default(size=size)
    stroke = round(size / 64)
    _, top, _, bottom = font.getbbox(line.text, stroke_width=stroke)
    h = bottom - top

    def label(value):
        left, _, right, _ = font.getbbox(value, stroke_width=stroke)
        mask = Image.new('L', (right - left, h))
        ImageDraw.Draw(mask).text((-left, -top), value, font=font, fill=255, stroke_width=stroke)
        if not mask.getbbox():
            raise FooterRenderError
        return mask

    name = label(line.alias)
    details = [label(s) for s in (line.charge, line.reception, line.when)]
    divider = Image.new('L', (round(.80 * h), h))
    ImageDraw.Draw(divider).line((divider.width // 2, 0, divider.width // 2, h - 1), 255, round(.06 * h))
    gap = Image.new('L', (round(.22 * h), h))
    symbols = (divider, gap, _battery(h, line.battery), _antenna(h))

    def symbol_width(divider, gap, battery, antenna):
        return 3 * divider.width + 2 * gap.width + battery.width + antenna.width

    detail_width = sum(part.width for part in details)
    total = name.width + detail_width + symbol_width(*symbols)
    line_height = min(target, max(round(target * .76), round(available * h / total)))
    scale = line_height / h

    def resize(part, new_width):
        return part.resize((new_width, line_height), Image.Resampling.LANCZOS)

    scaled = tuple(resize(p, round(p.width * scale)) for p in symbols)
    # Reserve at least a third of the text area for the readings and date when
    # even proportional compression would give most of the row to a wide alias.
    budget = available - symbol_width(*scaled)
    detail_scale = min(scale, max(budget / (name.width + detail_width), budget / (3 * detail_width)))
    charge, signal, when = (resize(p, int(p.width * detail_scale)) for p in details)
    remaining = budget - charge.width - signal.width - when.width
    name = resize(name, min(round(name.width * scale), remaining))
    divider, gap, battery, antenna = scaled
    parts = (name, divider, battery, gap, charge, divider, antenna, gap, signal, divider, when)
    strip = Image.new('L', (width, strip_height), 0)
    x = (width - sum(p.width for p in parts)) // 2
    for part in parts:
        strip.paste(part, (x, (strip_height - line_height) // 2))
        x += part.width
    return strip


def _encode(scene, strip):
    # Explicit paste boxes require an exact fit. No text drawing touches the scene.
    width, height = scene.size
    with Image.new('RGB', (width, height + strip.height)) as canvas, BytesIO() as output:
        canvas.paste(scene, (0, 0, width, height))
        canvas.paste(strip, (0, height, width, canvas.height))
        canvas.save(output, 'JPEG', quality=95, subsampling=0)
        return output.getvalue()


def delivery_copy(image, line):
    data, _, width, height, filename = image
    try:
        strip = _strip(width, height, line)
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


def encode_scene_jpeg(scene, line=None, *, quality=85, filename='capture.jpg'):
    """Encode an RGB scene with an optional footer in one JPEG pass and verify it."""
    if (type(quality) is not int or not 1 <= quality <= 95
            or not isinstance(scene, Image.Image) or scene.mode != 'RGB'):
        raise FooterRenderError if line is not None else VideoValidationError('Invalid scene image')
    width, height = scene.size
    if width <= 0 or height <= 0:
        raise FooterRenderError if line is not None else VideoValidationError('Invalid scene dimensions')
    save_kwargs = {'quality': quality}
    if quality >= 90:
        save_kwargs['subsampling'] = 0
    if line is None:
        if width * height > MAX_PIXELS:
            raise VideoValidationError('Scene exceeds pixel limit')
        try:
            reference = scene.reduce(16)
            with BytesIO() as output:
                scene.save(output, 'JPEG', **save_kwargs)
                encoded = output.getvalue()
        except Exception:
            raise VideoValidationError('Scene JPEG encoding failed') from None

        def check_scene(decoded):
            if (decoded.size != (width, height) or decoded.mode != 'RGB'
                    or decoded.getexif().get(Base.Orientation, 1) != 1):
                raise VideoValidationError('Decoded scene geometry mismatch')
            photo = decoded.reduce(16)
            peaks = ImageChops.difference(reference, photo).getextrema()
            tolerance = 24 if quality >= 75 else 36
            if max(high for _, high in peaks) > tolerance:
                raise VideoValidationError('Decoded scene differs beyond quality tolerance')

        try:
            actual = validate_original(encoded, check_decoded=check_scene)
        except VideoValidationError:
            raise
        except Exception:
            raise VideoValidationError('Scene JPEG validation failed') from None
        if actual != ('jpg', width, height):
            raise VideoValidationError('Unexpected encoded scene format or dimensions')
        return encoded, 'jpg', width, height, filename

    try:
        strip = _strip(width, height, line)
        new_height = height + strip.height
        reference = scene.reduce(16)
        with Image.new('RGB', (width, new_height)) as canvas, BytesIO() as output:
            canvas.paste(scene, (0, 0, width, height))
            canvas.paste(strip, (0, height, width, new_height))
            canvas.save(output, 'JPEG', **save_kwargs)
            encoded = output.getvalue()
    except FooterRenderError:
        raise
    except Exception:
        raise FooterRenderError from None

    def check_canvas(decoded):
        if (decoded.size != (width, new_height) or decoded.mode != 'RGB'
                or decoded.getexif().get(Base.Orientation, 1) != 1):
            raise FooterValidationError
        photo = decoded.reduce(16, box=(0, 0, width, height))
        band = decoded.crop((0, height, width, new_height)).convert('L')
        scene_limit = 24 if quality >= 75 else 36
        if max(high for _, high in ImageChops.difference(reference, photo).getextrema()) > scene_limit:
            raise FooterValidationError
        if quality >= 90:
            if ImageChops.difference(strip, band).getextrema()[1] > 32:
                raise FooterValidationError
        else:
            strip_limit = 16 if quality >= 75 else 28
            if (band.getextrema() != (0, 255)
                    or ImageChops.difference(strip.reduce(4), band.reduce(4)).getextrema()[1] > strip_limit):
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

    def render(self, image, camera_name, event, observation):
        line = footer_line(camera_name, event, self.timezone, observation)
        copy = delivery_copy(image, line)
        data, _, width, height, _ = copy
        self.receipts[event['itemid']] = {
            'itemid': event['itemid'], 'text': line.text, 'width': width, 'height': height,
            'signal': line.signal,
            'signal_observed_utc': observation.observed_utc if line.signal is not None else None,
            'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
        }
        return copy, line.text

    def route(self, route, rows):
        if self.timezone is None:
            return {**route, 'attachments': [
                dict(itemid=r[1], sha256=r[6], size=r[7], width=r[8], height=r[9]) for r in rows]}
        # Resolution requires the same route snapshot for every row of a group.
        return {**route, 'image_footer': {
            'timezone': self.timezone, 'attachments': [self.receipts[row[1]] for row in rows],
        }}
