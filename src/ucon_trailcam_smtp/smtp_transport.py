"""Classify SMTP failures conservatively at the send_message boundary."""
import smtplib
import ssl
from email.message import Message
from email.utils import getaddresses

from ucon_trailcam_smtp.safe_diagnostics import SMTP_STAGES, KINDS, allowed, error_fields, error_kind, number_field
from ucon_trailcam_smtp.smtp_size import message_bytes


def public_revierwelt_route(host, username, recipients):
    addresses = getaddresses([str(header) for header in recipients])
    return (host.lower().rstrip('.') == 'smtp.revierwelt.de'
            and username.lower() == 'cam@revierwelt.de'
            and len(addresses) == 1 and addresses[0][1].lower().endswith('@revierwelt.de'))


def require_secure_authentication(security, host, username, password, recipients):
    if security == 'none' and username and not (
            password == 'mail' and public_revierwelt_route(host, username, recipients)):
        raise ValueError('Private SMTP credentials require certificate-verified TLS or STARTTLS')


class SafeSMTPFailure(OSError):
    """Connection/setup failed before send_message was called; no mail submitted."""

    def __init__(self, message, *, stage=None, kind=None, smtp_status=None, os_errno=None):
        super().__init__(message)
        self.diagnostic_stage, self.diagnostic_kind = stage, kind
        self.smtp_status, self.os_errno = smtp_status, os_errno


class SMTPSizeLimit(SafeSMTPFailure):
    """The server advertised a smaller limit before the SMTP envelope."""

    def __init__(self, limit):
        super().__init__('SMTP server advertised a smaller message limit')
        self.limit = limit


def definitely_rejected(exc):
    if isinstance(exc, SafeSMTPFailure):
        return True
    if isinstance(exc, (smtplib.SMTPSenderRefused, smtplib.SMTPDataError)):
        return 400 <= exc.smtp_code <= 599
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        return bool(exc.recipients) and all(400 <= code <= 599 for code, _ in exc.recipients.values())
    return False


def smtp_failure_fields(exc):
    if isinstance(exc, SafeSMTPFailure):
        return (f'stage={allowed(exc.diagnostic_stage, SMTP_STAGES)} '
                f'category={allowed(exc.diagnostic_kind, KINDS)}'
                + number_field('smtp_status', exc.smtp_status, 100, 599)
                + number_field('errno', exc.os_errno, 1, 65535))
    return error_fields(exc)


def transmit(msg, host, port, security, username=None, password=None):
    if security not in ('tls', 'starttls', 'none'):
        raise ValueError('Unsupported SMTP security mode')
    if security == 'none' and username:
        recipients = ([value for header in ('To','Cc','Bcc') for value in msg.get_all(header, [])]
                      if isinstance(msg, Message) else [])
        require_secure_authentication(security, host, username, password, recipients)
    started = accepted = False
    stage = 'tls_context'
    try:
        context = ssl.create_default_context()
        stage = 'connect'
        if security == 'tls':
            connection = smtplib.SMTP_SSL(host, port, timeout=30, context=context)
        else:
            connection = smtplib.SMTP(host, port, timeout=30)
        with connection as client:
            if security == 'starttls':
                stage = 'ehlo'
                client.ehlo()
                stage = 'starttls'
                client.starttls(context=context)
                stage = 'ehlo'
                client.ehlo()
            if username:
                stage = 'auth'
                client.login(username, password)
            if isinstance(msg, Message):
                stage = 'ehlo'
                client.ehlo_or_helo_if_needed()
                size = client.esmtp_features.get('size', '').strip()
                if isinstance(size, str) and size.isascii() and size.isdecimal() and len(size) <= 18:
                    limit = int(size)
                    if limit and message_bytes(msg) > limit:
                        raise SMTPSizeLimit(limit)
            started = True
            refused = client.send_message(msg)
            if refused:
                raise RuntimeError('SMTP recipient refused')
            accepted = True
    except SMTPSizeLimit:
        raise
    except Exception as exc:
        if accepted:
            # DATA acceptance is decisive; a later QUIT failure cannot undo it.
            return
        if not started:
            raise SafeSMTPFailure('SMTP setup failed before message submission',
                                  stage=stage, kind=error_kind(exc),
                                  smtp_status=exc.smtp_code if isinstance(exc, smtplib.SMTPResponseException) else None,
                                  os_errno=exc.errno if isinstance(exc, OSError) else None) from None
        raise
