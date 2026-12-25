"""The application, tests, checkout tools and build inputs must work without the retired SDK."""
import ast
from pathlib import Path
import re
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]


class DependencyTests(unittest.TestCase):
    def test_no_sdk_imports_or_runtime_version_guards(self):
        files = list(ROOT.glob('*.py'))
        for directory in ('src', 'tools', 'tests', 'deploy'):
            files.extend((ROOT / directory).rglob('*.py'))
        for path in files:
            tree = ast.parse(path.read_bytes(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom):
                    names = [node.module or '']
                elif isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                    names = [str(node.args[0].value)]
                else:
                    continue
                for name in names:
                    self.assertNotRegex(name, r'(?i)^p4p[-_]camera[-_]sdk(?:\.|$)', str(path))

    def test_native_requirements_match_package_and_reference(self):
        def requirements(path):
            return {line for line in (ROOT / path).read_text().splitlines()
                    if line and not line.startswith(('#', '-c '))}

        project = tomllib.loads((ROOT / 'pyproject.toml').read_text())
        direct = requirements('requirements.txt')
        reference = requirements('deploy/requirements-reference.txt')
        self.assertEqual(set(project['project']['dependencies']), direct)
        self.assertLessEqual(direct, reference)
        self.assertIn('kcp==0.1.6', direct)
        for pin in reference | requirements('deploy/requirements-build.txt'):
            self.assertNotEqual(re.sub(r'[-_.]+', '-', pin.split('==')[0].lower()), 'p4p-camera-sdk')

    def test_packaging_scope_excludes_archive_and_sdk_is_absent(self):
        from importlib import metadata

        project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))
        find = project['tool']['setuptools']['packages']['find']
        self.assertEqual(find['where'], ['src'])
        self.assertEqual(find['include'], ['ucon_trailcam_smtp*'])
        installed = {
            re.sub(r'[-_.]+', '-', (dist.metadata['Name'] or '').lower())
            for dist in metadata.distributions()
        }
        for name in installed:
            self.assertNotEqual(name, 'p4p-camera-sdk')
