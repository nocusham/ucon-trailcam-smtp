"""Build and validate original-image SMTP messages; no CLI or credentials."""
import hashlib
import tomllib
from email.message import EmailMessage
from email.utils import formatdate, make_msgid
from functools import cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from ucon_trailcam_smtp.camera_telemetry import observed_signal
from ucon_trailcam_smtp.cloud_image import (
    ImageError, MAX_IMAGE_BYTES, MAX_ORIGINAL_BYTES, validate_image, validate_original,
)
from ucon_trailcam_smtp.event_metadata import event_battery, valid_event_timestamp
from ucon_trailcam_smtp.mail_subject import DEFAULT_TIMEZONE, capture_time
from ucon_trailcam_smtp.smtp_transport import transmit

PROJECT = 'ucon-trailcam-smtp'
MIME_SUBTYPE = {'jpg': 'jpeg', 'png': 'png', 'webp': 'webp', 'gif': 'gif',
                'bmp': 'bmp', 'tiff': 'tiff'}


@cache
def mail_heading():
    source_root = Path(__file__).resolve().parents[1]
    if source_root.name == 'src':
        try:
            with (source_root.parent / 'pyproject.toml').open('rb') as source:
                project = tomllib.load(source).get('project', {})
            if project.get('name') == PROJECT and project.get('version'):
                return f'{PROJECT} - {project["version"]}'
        except (OSError, tomllib.TOMLDecodeError):
            pass
    try:
        return f'{PROJECT} - {version(PROJECT)}'
    except PackageNotFoundError:
        return f'{PROJECT} - unbekannt'


def load_image(path, *, validate=validate_image, max_bytes=MAX_IMAGE_BYTES):
    with path.open('rb') as source:
        data = source.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ImageError('Image size limit exceeded')
    ext, width, height = validate(data)
    return data, ext, width, height, path.name


def load_original(path):
    return load_image(path, validate=validate_original, max_bytes=MAX_ORIGINAL_BYTES)


def one_line(value):
    return ' '.join(value.split()) if isinstance(value, str) else ''


def readable_time(stamp, timezone):
    if not valid_event_timestamp(stamp):
        return 'unbekannt'
    return capture_time(stamp, timezone=timezone).replace(' ', ', ', 1)


def tag_text(value):
    if isinstance(value, dict):
        fields = []
        for key, entry in value.items():
            label, text = one_line(key), tag_text(entry)
            if label and text:
                fields.append(f'{label}: {text}')
        return ', '.join(fields)
    if isinstance(value, list):
        return ', '.join(filter(None, map(tag_text, value)))
    if type(value) is bool:
        return 'ja' if value else 'nein'
    if type(value) in (int, float):
        return str(value)
    return one_line(value)


def photo_details(image, event, camera_name, observation, sd_original, timezone, footer_text=None, *,
                  video_derived=None):
    data, _, width, height, filename = image
    is_video = isinstance(video_derived, dict)
    size = f'{len(data):,}'.replace(',', '.') + ' Bytes'
    if len(data) >= 1024:
        kib = f'{(len(data) + 512) // 1024:,}'.replace(',', '.')
        size += f' ({kib} KiB)'
    lines = []
    if event is not None:
        ubia_name = one_line(observation.device_name) if observation else ''
        if camera_name and not ubia_name:
            lines.append(f'Kameraprofil: {one_line(camera_name)}')
        else:
            lines.append(f'Kamera (UBIA): {ubia_name or "unbekannt"}')
        lines.append(f'Aufnahme (UBIA): {readable_time(event.get("et_utc"), timezone)}')
        kind = event.get('type')
        if type(kind) is int:
            if is_video:
                lines.append('Ereignis: Videoaufnahme (video-derived JPEG)')
            else:
                lines.append('Ereignis: Foto' if kind == 1 else f'Ereignis: Typ {kind}')
    lines.extend((f'Bild: {width} × {height} Pixel', f'Dateigröße: {size}',
                  f'Dateiname: {one_line(filename)}'))
    if is_video:
        if footer_text is not None:
            lines.extend(('Bildquelle: Video-Ableitung mit Fußzeile (video-derived, kein SD-Originalfoto)',
                          f'Fußzeile: {footer_text}'))
        else:
            lines.append('Bildquelle: Video-Ableitung (video-derived, kein SD-Originalfoto)')
        classification = one_line(str(video_derived.get('classification', 'unbekannt'))) or 'unbekannt'
        panels = video_derived.get('panel_count')
        frames = video_derived.get('selected_indices')
        frames_text = (', '.join(str(x) for x in frames)
                       if isinstance(frames, (list, tuple)) else str(frames if frames is not None else '-'))
        decoded = video_derived.get('decoded_frames', '-')
        quality = video_derived.get('quality', '-')
        lines.append(f'Video-Auswahl: {classification} · Panels: {panels} · Frames: {frames_text} von {decoded} · JPEG-Qualität: {quality}')
        fallback = video_derived.get('fallback_reason')
        if isinstance(fallback, str) and fallback:
            lines.append(f'Fallback-Grund: {one_line(fallback)}')
    elif footer_text is not None:
        lines.extend(('Bildquelle: Kopie des SD-Originals mit Fußzeile', f'Fußzeile: {footer_text}'))
    elif sd_original:
        lines.append('Bildquelle: SD-Original')
    if event is not None:
        battery = event_battery(event)
        missing = '-' if footer_text is not None else 'unbekannt'
        charge = f'{battery} %' if battery is not None else missing
        reception = 'unbekannt'
        signal = observed_signal(observation)
        if signal is not None:
            observed = readable_time(observation.observed_utc, timezone)
            reception = f'UBIA-Signalwert {signal} · Stand {observed}'
        ident = one_line(event.get('itemid')) or 'unbekannt'
        id_label = 'Clip-ID' if is_video else 'UBIA-Bild-ID'
        lines.extend(('', f'Akku bei Aufnahme: {charge}', f'Empfang: {reception}',
                      '', f'{id_label}: {ident}'))
    lines.append(f'MD5 des Anhangs: {hashlib.md5(data, usedforsecurity=False).hexdigest()}')
    if event is not None:
        for key, label in (('ai_result', 'KI-Ergebnis'), ('user_tag', 'Markierungen')):
            value = tag_text(event.get(key))
            if value:
                lines.append(f'{label}: {value}')
    return '\n'.join(lines)


def build_message(sender, recipient, image, event=None, *, camera_name=None,
                  observation=None, sd_original=False, timezone=DEFAULT_TIMEZONE, footer_text=None,
                  video_derived=None):
    data, ext, _, _, filename = image
    msg = EmailMessage()
    msg['From'] = sender
    msg['To'] = recipient
    msg['Subject'] = 'Ucon Wildkamera - SMTP-Test'
    msg['Date'] = formatdate(usegmt=True)
    msg['Message-ID'] = make_msgid()
    if isinstance(video_derived, dict):
        msg['X-Ucon-Source-Kind'] = 'video-derived'
    details = photo_details(image, event, camera_name, observation, sd_original, timezone,
                            footer_text, video_derived=video_derived)
    msg.set_content(f'{mail_heading()}\n\n{details}', cte='quoted-printable')
    msg.add_attachment(data, maintype='image', subtype=MIME_SUBTYPE[ext],
                       filename=filename)
    return msg


def send_message(msg, host, port, security, username=None, password=None):
    return transmit(msg, host, port, security, username, password)
