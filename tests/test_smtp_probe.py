import hashlib
import tempfile
import unittest
from pathlib import Path
from email.message import EmailMessage
from unittest.mock import patch
from PIL import Image
from ucon_trailcam_smtp.camera_telemetry import CameraObservation
from ucon_trailcam_smtp.cloud_image import ImageError, MAX_IMAGE_BYTES, MAX_ORIGINAL_BYTES
from ucon_trailcam_smtp.mail_message import load_image, load_original, build_message, mail_heading, send_message


class SmtpProbeTests(unittest.TestCase):
    def test_image_validation_and_attachment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'photo.bin'
            Image.new('RGB', (12, 8)).save(path, 'PNG')
            image = load_image(path)
            msg = build_message('sender@example.invalid', 'recipient@example.invalid', image)
            attachment, = msg.iter_attachments()
            self.assertEqual(attachment.get_content_type(), 'image/png')
            self.assertEqual(attachment.get_filename(), 'photo.bin')
            self.assertEqual(attachment.get_payload(decode=True), path.read_bytes())
            with self.assertRaises(ImageError):
                load_original(path)
            path.write_bytes(b'<html>not an image</html>')
            with self.assertRaises(ImageError):
                load_image(path)

    def test_starttls_before_auth_and_send(self):
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
            client = factory.return_value.__enter__.return_value
            client.send_message.return_value = {}
            send_message(object(), 'example.invalid', 587, 'starttls', 'user', 'secret')
            self.assertEqual([call[0] for call in client.method_calls],
                             ['ehlo', 'starttls', 'ehlo', 'login', 'send_message'])

    def test_original_file_and_smtp_message_limits_are_independent(self):
        from ucon_trailcam_smtp.smtp_size import DEFAULT_MAX_MESSAGE_BYTES, message_bytes
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'photo.jpg'
            Image.new('RGB', (12, 8)).save(path, 'JPEG')
            with path.open('r+b') as out:
                out.truncate(MAX_IMAGE_BYTES)
            self.assertEqual(len(load_image(path)[0]), MAX_IMAGE_BYTES)
            with path.open('r+b') as out:
                out.truncate(MAX_ORIGINAL_BYTES)
            image = load_original(path)
            self.assertEqual(len(image[0]), 16_777_216)
            message = build_message('s@example.invalid', 'r@example.invalid', image)
            self.assertGreater(message_bytes(message), DEFAULT_MAX_MESSAGE_BYTES)
            with self.assertRaises(ImageError):
                load_image(path)
            with path.open('r+b') as out:
                out.truncate(MAX_ORIGINAL_BYTES + 1)
            with self.assertRaises(ImageError):
                load_original(path)

    def test_advertised_size_refused_before_smtp_envelope(self):
        from ucon_trailcam_smtp.smtp_transport import SMTPSizeLimit
        message = EmailMessage()
        message.set_content('Photo fixture')
        message.add_attachment(bytes(80), maintype='image', subtype='jpeg')
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
            client = factory.return_value.__enter__.return_value
            client.esmtp_features = {'size': '100'}
            with self.assertRaises(SMTPSizeLimit) as caught:
                send_message(message, 'example.invalid', 587, 'starttls')
            self.assertEqual(caught.exception.limit, 100)
            client.send_message.assert_not_called()

    def test_no_send_after_tls_failure(self):
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
            client = factory.return_value.__enter__.return_value
            client.starttls.side_effect = OSError('TLS failure')
            with self.assertRaises(OSError):
                send_message(object(), 'example.invalid', 587, 'starttls', 'user', 'secret')
            client.login.assert_not_called()
            client.send_message.assert_not_called()

    def test_implicit_tls_without_auth(self):
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP_SSL') as factory:
            client = factory.return_value.__enter__.return_value
            client.send_message.return_value = {}
            send_message(object(), 'example.invalid', 465, 'tls')
            factory.assert_called_once()
            client.login.assert_not_called()
            client.send_message.assert_called_once()

    def test_plain_smtp_explicit_mode(self):
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
            client = factory.return_value.__enter__.return_value
            client.send_message.return_value = {}
            send_message(object(), 'example.invalid', 25, 'none')
            client.starttls.assert_not_called()
            client.login.assert_not_called()
            client.send_message.assert_called_once()

    def test_plain_auth_is_limited_to_public_revierwelt_route(self):
        message = EmailMessage()
        message['To'] = 'fixture@revierwelt.de'
        message.set_content('Photo fixture')
        with patch('ucon_trailcam_smtp.smtp_transport.smtplib.SMTP') as factory:
            for host, user, password in (
                    ('example.invalid', 'cam@revierwelt.de', 'mail'),
                    ('smtp.revierwelt.de', 'private-user', 'private-fixture'),
                    ('smtp.revierwelt.de', 'cam@revierwelt.de', 'private-fixture')):
                with self.assertRaises(ValueError):
                    send_message(message, host, 5025, 'none', user, password)
            factory.assert_not_called()
            client = factory.return_value.__enter__.return_value
            client.send_message.return_value = {}
            send_message(message, 'smtp.revierwelt.de', 5025, 'none', 'cam@revierwelt.de', 'mail')
            client.starttls.assert_not_called()
            client.login.assert_called_once_with('cam@revierwelt.de', 'mail')
            client.send_message.assert_called_once()

    def test_readable_event_text_and_exact_original(self):
        event = {'itemid': 'sample', 'et_utc': 1_767_225_600, 'battery': 87, 'type': 1,
                 'ai_result': {'animal': 'Reh'}, 'user_tag': ['Waldrand', 'Nacht'],
                 'img_url': 'https://example.invalid/secret'}
        observation = CameraObservation('Wiese Süd', 3, event['et_utc'] + 120)
        data = b'fixture'.ljust(264_116, b'\0')
        image = (data, 'jpg', 5120, 2880, 'Original Foto.jpg')
        msg = build_message('sender@example.invalid', 'recipient@example.invalid', image, event,
                            camera_name='wiese', observation=observation, sd_original=True)
        body = msg.get_body(preferencelist=('plain',))
        self.assertEqual(body.get_content_type(), 'text/plain')
        self.assertEqual(body['Content-Transfer-Encoding'], 'quoted-printable')
        self.assertEqual(body.get_content().splitlines(), [
            mail_heading(), '', 'Kamera (UBIA): Wiese Süd',
            'Aufnahme (UBIA): 01.01.2026, 01:00:00 MEZ', 'Ereignis: Foto',
            'Bild: 5120 × 2880 Pixel', 'Dateigröße: 264.116 Bytes (258 KiB)',
            'Dateiname: Original Foto.jpg', 'Bildquelle: SD-Original', '',
            'Akku bei Aufnahme: 87 %', 'Empfang: UBIA-Signalwert 3 · Stand 01.01.2026, 01:02:00 MEZ',
            '', 'UBIA-Bild-ID: sample', f'MD5 des Anhangs: {hashlib.md5(data, usedforsecurity=False).hexdigest()}',
            'KI-Ergebnis: animal: Reh', 'Markierungen: Waldrand, Nacht',
        ])
        attachment, = msg.iter_attachments()
        self.assertEqual(attachment.get_filename(), 'Original Foto.jpg')
        self.assertEqual(attachment.get_payload(decode=True), data)

    def test_missing_values_use_profile_and_omit_empty_tags(self):
        event = {'itemid': 'sample', 'et_utc': 1_751_328_000, 'battery': True,
                 'type': 4, 'ai_result': {}, 'user_tag': []}
        image = (b'fixture', 'jpg', 12, 8, 'foto.jpg')
        msg = build_message('sender@example.invalid', 'recipient@example.invalid', image, event,
                            camera_name='wiese')
        body = msg.get_body(preferencelist=('plain',)).get_content().splitlines()
        for line in ('Kameraprofil: wiese', 'Aufnahme (UBIA): 01.07.2025, 02:00:00 MESZ',
                     'Ereignis: Typ 4', 'Akku bei Aufnahme: unbekannt', 'Empfang: unbekannt'):
            self.assertIn(line, body)
        self.assertFalse(any(line.startswith(('KI-Ergebnis:', 'Markierungen:', 'Bildquelle:')) for line in body))
