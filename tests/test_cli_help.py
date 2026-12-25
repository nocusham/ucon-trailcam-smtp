"""Offline compatibility checks for the manual diagnostic CLI entrypoints."""
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


def normalized_help(text, tool, *, namespace='tools'):
    """Ignore only argparse's generated usage program name and wrapping."""
    usage, separator, body = text.partition('\n\n')
    if not separator:
        raise ValueError('Missing help body')
    usage = ' '.join(usage.split())
    for prefix in (f'usage: python -m {namespace}.{tool}', f'usage: {tool}.py'):
        if usage == prefix or usage.startswith(prefix + ' '):
            return usage[len(prefix):].strip(), body
    raise ValueError(f'Unexpected usage prefix for {tool}')


class ToolHelpTests(unittest.TestCase):
    def test_checkout_queue_smtp_size_default(self):
        result = subprocess.run([sys.executable, 'queue_smtp.py', '--help'], cwd=ROOT,
                                capture_output=True, text=True, check=True, timeout=15)
        self.assertIn('(default 10485760 bytes, 10 MiB)', ' '.join(result.stdout.split()))

    def test_legacy_and_module_help_match(self):
        env = dict(os.environ, COLUMNS='100', PYTHONDONTWRITEBYTECODE='1')
        for tool in ('probe', 'cloud_probe', 'smtp_probe'):
            with self.subTest(tool=tool):
                legacy = subprocess.run(
                    [sys.executable, f'{tool}.py', '--help'], cwd=ROOT,
                    env=env, capture_output=True, text=True, check=True, timeout=15)
                module = subprocess.run(
                    [sys.executable, '-m', f'tools.{tool}', '--help'], cwd=ROOT,
                    env=env, capture_output=True, text=True, check=True, timeout=15)
                self.assertEqual(legacy.stderr, '')
                self.assertEqual(module.stderr, '')
                self.assertEqual(normalized_help(legacy.stdout, tool),
                                 normalized_help(module.stdout, tool))

    def test_service_and_devices_help(self):
        env = dict(os.environ, COLUMNS='100', PYTHONPATH=str(ROOT / 'src'),
                   PYTHONDONTWRITEBYTECODE='1')
        service = subprocess.run(
            [sys.executable, 'trailcam_service.py', '--help'], cwd=ROOT,
            env=env, capture_output=True, text=True, check=True, timeout=15)
        self.assertEqual(service.stderr, '')
        self.assertIn('--config', service.stdout)
        self.assertIn('--queue-db', service.stdout)
        self.assertIn('devices --help', service.stdout)

        legacy = subprocess.run(
            [sys.executable, 'trailcam_service.py', 'devices', '--help'], cwd=ROOT,
            env=env, capture_output=True, text=True, check=True, timeout=15)
        module = subprocess.run(
            [sys.executable, '-m', 'ucon_trailcam_smtp.trailcam_service', 'devices', '--help'], cwd=ROOT,
            env=env, capture_output=True, text=True, check=True, timeout=15)
        direct = subprocess.run(
            [sys.executable, '-m', 'ucon_trailcam_smtp.devices', '--help'], cwd=ROOT,
            env=env, capture_output=True, text=True, check=True, timeout=15)
        for result in (legacy, module, direct):
            self.assertEqual(result.stderr, '')
            self.assertIn('--provider', result.stdout)
            self.assertIn('--secrets-file', result.stdout)
            self.assertIn('--toml', result.stdout)
            self.assertIn('--tz', result.stdout)
        self.assertEqual(legacy.stdout.partition('\n\n')[2], module.stdout.partition('\n\n')[2])
        self.assertEqual(legacy.stdout.partition('\n\n')[2], direct.stdout.partition('\n\n')[2])

        self.assertIn('video-jpeg --help', service.stdout)
        v_legacy = subprocess.run(
            [sys.executable, 'trailcam_service.py', 'video-jpeg', '--help'], cwd=ROOT,
            env=env, capture_output=True, text=True, check=True, timeout=15)
        v_module = subprocess.run(
            [sys.executable, '-m', 'ucon_trailcam_smtp.trailcam_service', 'video-jpeg', '--help'], cwd=ROOT,
            env=env, capture_output=True, text=True, check=True, timeout=15)
        v_direct = subprocess.run(
            [sys.executable, '-m', 'ucon_trailcam_smtp.video_delivery', '--help'], cwd=ROOT,
            env=env, capture_output=True, text=True, check=True, timeout=15)
        for result in (v_legacy, v_module, v_direct):
            self.assertEqual(result.stderr, '')
            self.assertIn('--clip', result.stdout)
            self.assertIn('--max-panels', result.stdout)
            self.assertIn('--separator-px', result.stdout)
            self.assertIn('--target-mime-bytes', result.stdout)
        self.assertEqual(v_legacy.stdout.partition('\n\n')[2], v_module.stdout.partition('\n\n')[2])
        self.assertEqual(v_legacy.stdout.partition('\n\n')[2], v_direct.stdout.partition('\n\n')[2])


if __name__ == '__main__':
    unittest.main()
