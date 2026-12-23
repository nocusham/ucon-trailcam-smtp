"""Read Ucon or UBox credentials from a private file, environment or interactive prompts."""
import getpass
from ucon_trailcam_smtp.cloud_providers import DEFAULT_PROVIDER, get_provider
from ucon_trailcam_smtp.local_credentials import read_secret_values


def read_credentials(*, interactive=True, path=None, prompt_stream=None, provider=DEFAULT_PROVIDER):
    spec = get_provider(provider)
    values = read_secret_values(path=path) if path is not None else read_secret_values()
    account = values.get(spec.account_env, '').strip()
    if not account and interactive:
        prompt = f'{spec.display_name} account: '
        if prompt_stream is not None:
            prompt_stream.write(prompt)
            prompt_stream.flush()
            account = input('').strip()
        else:
            account = input(prompt).strip()
    password = values.get(spec.password_env, '')
    if not password and interactive:
        prompt = f'{spec.display_name} password: '
        if prompt_stream is not None:
            password = getpass.getpass(prompt, stream=prompt_stream)
        else:
            password = getpass.getpass(prompt)
    if not account or not password:
        raise ValueError('Account and password are required')
    return account, password
