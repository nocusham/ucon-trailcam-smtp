"""Read Ucon credentials from a private file, environment or interactive prompts."""
import getpass
from ucon_trailcam_smtp.local_credentials import read_secret_values


def read_credentials(*, interactive=True, path=None, prompt_stream=None):
    values = read_secret_values(path=path) if path is not None else read_secret_values()
    account = values.get('UCON_ACCOUNT', '').strip()
    if not account and interactive:
        if prompt_stream is not None:
            prompt_stream.write('Ucon account: ')
            prompt_stream.flush()
            account = input('').strip()
        else:
            account = input('Ucon account: ').strip()
    password = values.get('UCON_PASSWORD', '')
    if not password and interactive:
        if prompt_stream is not None:
            password = getpass.getpass('Ucon password: ', stream=prompt_stream)
        else:
            password = getpass.getpass('Ucon password: ')
    if not account or not password:
        raise ValueError('Account and password are required')
    return account, password
