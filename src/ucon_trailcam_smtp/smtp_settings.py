"""Shared legacy SMTP settings reader for manual SMTP entrypoints."""
import getpass
from ucon_trailcam_smtp.local_credentials import read_secret_values
from ucon_trailcam_smtp.smtp_transport import public_revierwelt_route, require_secure_authentication


def read_smtp_settings():
    values = read_secret_values()
    host = values.get('SMTP_HOST', '').strip()
    sender = values.get('SMTP_FROM', '').strip()
    recipient = values.get('SMTP_TO', '').strip()
    security = values.get('SMTP_SECURITY', 'starttls').lower()
    if security not in ('tls', 'starttls', 'none') or not all((host, sender, recipient)):
        raise ValueError('Set SMTP_HOST, SMTP_FROM, SMTP_TO and SMTP_SECURITY=starttls, tls or none')
    port = int(values.get('SMTP_PORT', {'tls': '465', 'starttls': '587', 'none': '25'}[security]))
    if not 1 <= port <= 65535:
        raise ValueError('Invalid SMTP_PORT')
    username = values.get('SMTP_USERNAME', '').strip()
    password = values.get('SMTP_PASSWORD')
    if security == 'none' and username and not public_revierwelt_route(host, username, [recipient]):
        raise ValueError('Private SMTP credentials require certificate-verified TLS or STARTTLS')
    if username and not password:
        password = getpass.getpass('SMTP password: ')
    if username and not password:
        raise ValueError('SMTP password is required when username is set')
    if password and not username:
        raise ValueError('SMTP_USERNAME is required when password is set')
    require_secure_authentication(security, host, username, password, [recipient])
    if security == 'none':
        print('WARNING: SMTP is unencrypted. Configure certificate-verified TLS or STARTTLS when available.')
    return sender, recipient, host, port, security, username or None, password
