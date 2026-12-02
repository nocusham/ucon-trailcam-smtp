import tempfile
import unittest
from pathlib import Path
from email.message import EmailMessage
from unittest.mock import patch
from PIL import Image
from ucon_trailcam_smtp.cloud_image import ImageError, MAX_IMAGE_BYTES, MAX_ORIGINAL_BYTES
from ucon_trailcam_smtp.mail_message import load_image, load_original, build_message, send_message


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

    def test_original_loader_accepts_sixteen_mib_instead_of_probe_cap(self):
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
            self.assertEqual(len(image[0]), MAX_ORIGINAL_BYTES)
            message = build_message('s@example.invalid', 'r@example.invalid', image)
            self.assertLess(message_bytes(message), DEFAULT_MAX_MESSAGE_BYTES)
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
            send_message(object(), 'example.invalid', 5025, 'none', 'user', 'secret')
            client.starttls.assert_not_called()
            client.login.assert_called_once_with('user', 'secret')
            client.send_message.assert_called_once()

    def test_plain_text_event_fields_and_filename(self):
        event = {'itemid': 'sample', 'et_utc': 123, 'battery': 87, 'type': 4,
                 'ai_result': {'animal': 'Reh'}, 'user_tag': {},
                 'img_url': 'https://example.invalid/secret'}
        image = (b'fixture', 'jpg', 12, 8, 'Original Foto.jpg')
        msg = build_message('sender@example.invalid', 'recipient@example.invalid', image, event)
        body = msg.get_body(preferencelist=('plain',))
        self.assertEqual(body.get_content_type(), 'text/plain')
        text = body.get_content()
        for line in ('itemid: "sample"', 'et_utc: 123', 'battery: 87', 'type: 4',
                     'ai_result: {"animal": "Reh"}', 'user_tag: {}'):
            self.assertIn(line, text)
        self.assertNotIn('secret', text)
        attachment, = msg.iter_attachments()
        self.assertEqual(attachment.get_filename(), 'Original Foto.jpg')
        self.assertEqual(attachment.get_payload(decode=True), b'fixture')
