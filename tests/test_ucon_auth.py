import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from ucon_trailcam_smtp.ucon_auth import read_credentials


class CredentialTests(unittest.TestCase):
    def setUp(self):
        # Never inspect the installation's actual .env, even when the tests
        # run in a configured checkout. Keep the real credential parser active.
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env_path = Path(tmp.name) / '.env'
        isolated = patch('ucon_trailcam_smtp.local_credentials._default_secret_path', return_value=self.env_path)
        isolated.start()
        self.addCleanup(isolated.stop)

    def assert_credentials(self, expected):
        # Do not let unittest print the actual credentials on a regression.
        self.assertTrue(read_credentials() == expected, 'Unexpected credential source or value')

    def test_environment_skips_prompts(self):
        with patch.dict('os.environ', {'UCON_ACCOUNT': 'example@example.invalid',
                                       'UCON_PASSWORD': ' synthetic secret '}, clear=True), \
             patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', side_effect=AssertionError('unexpected prompt')):
            self.assert_credentials(('example@example.invalid', ' synthetic secret '))

    def test_interactive_fallback(self):
        with patch.dict('os.environ', {}, clear=True), \
             patch('builtins.input', return_value=' example@example.invalid '), \
             patch('getpass.getpass', return_value='synthetic'):
            self.assert_credentials(('example@example.invalid', 'synthetic'))

    def test_partial_environment(self):
        with patch.dict('os.environ', {'UCON_ACCOUNT': 'example@example.invalid'}, clear=True), \
             patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', return_value='synthetic'):
            self.assert_credentials(('example@example.invalid', 'synthetic'))

    def test_missing_password_rejected(self):
        with patch.dict('os.environ', {'UCON_ACCOUNT': 'example@example.invalid'}, clear=True), \
             patch('getpass.getpass', return_value=''):
            with self.assertRaises(ValueError):
                read_credentials()

    def test_isolated_default_file_precedes_environment(self):
        self.env_path.write_text('UCON_ACCOUNT=file@example.invalid\nUCON_PASSWORD=fixture-only\n', encoding='utf-8')
        self.env_path.chmod(0o600)
        with patch.dict('os.environ', {'UCON_ACCOUNT': 'env@example.invalid',
                                       'UCON_PASSWORD': 'env-fixture'}, clear=True), \
             patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', side_effect=AssertionError('unexpected prompt')):
            self.assert_credentials(('file@example.invalid', 'fixture-only'))

    def test_explicit_path_and_prompt_stream(self):
        import io
        explicit = self.env_path.with_name('explicit.env')
        explicit.write_text('UCON_ACCOUNT=explicit@example.invalid\n', encoding='utf-8')
        explicit.chmod(0o600)
        stream = io.StringIO()
        with patch.dict('os.environ', {}, clear=True), \
             patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', return_value='prompted-secret') as mock_getpass:
            creds = read_credentials(path=explicit, prompt_stream=stream)
        self.assertTrue(creds == ('explicit@example.invalid', 'prompted-secret'))
        self.assertEqual(mock_getpass.call_args.kwargs['stream'], stream)

        stream = io.StringIO()
        with patch.dict('os.environ', {}, clear=True), \
             patch('builtins.input', return_value='typed@example.invalid') as mock_input, \
             patch('getpass.getpass', return_value='typed-secret'):
            creds = read_credentials(prompt_stream=stream)
        self.assertTrue(creds == ('typed@example.invalid', 'typed-secret'))
        mock_input.assert_called_once_with('')
        self.assertEqual(stream.getvalue(), 'Ucon account: ')

    def test_ubox_credentials_are_isolated_from_ucon_and_use_ubox_prompts(self):
        import io
        # Ucon credentials must never satisfy provider='ubox'.
        with patch.dict('os.environ', {'UCON_ACCOUNT': 'ucon@example.invalid',
                                       'UCON_PASSWORD': 'ucon-secret'}, clear=True), \
             patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', side_effect=AssertionError('unexpected prompt')):
            with self.assertRaises(ValueError):
                read_credentials(interactive=False, provider='ubox')

        # UBox credentials must never satisfy provider='ucon'.
        with patch.dict('os.environ', {'UBOX_ACCOUNT': 'ubox@example.invalid',
                                       'UBOX_PASSWORD': 'ubox-secret'}, clear=True), \
             patch('builtins.input', side_effect=AssertionError('unexpected prompt')), \
             patch('getpass.getpass', side_effect=AssertionError('unexpected prompt')):
            with self.assertRaises(ValueError):
                read_credentials(interactive=False, provider='ucon')
            creds = read_credentials(interactive=False, provider='ubox')
        self.assertTrue(creds == ('ubox@example.invalid', 'ubox-secret'))

        # Interactive UBox prompts write UBox-specific labels to prompt_stream.
        stream = io.StringIO()
        with patch.dict('os.environ', {}, clear=True), \
             patch('builtins.input', return_value=' ubox-user@example.invalid ') as mock_input, \
             patch('getpass.getpass', return_value='ubox-typed-secret') as mock_getpass:
            creds = read_credentials(prompt_stream=stream, provider='ubox')
        self.assertTrue(creds == ('ubox-user@example.invalid', 'ubox-typed-secret'))
        mock_input.assert_called_once_with('')
        self.assertEqual(stream.getvalue(), 'UBox account: ')
        self.assertEqual(mock_getpass.call_args.args, ('UBox password: ',))
        self.assertEqual(mock_getpass.call_args.kwargs['stream'], stream)

        with self.assertRaises(ValueError):
            read_credentials(interactive=False, provider='unknown')
