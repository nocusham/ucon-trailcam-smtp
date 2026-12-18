"""Synthetic pip reports and OSV responses. No public queries or installations."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from deploy import dependency_evidence as evidence


def source(name, version='1.0', digest='a' * 64):
    info = {'url': 'https://example.invalid/package.whl', 'archive_info': {'hashes': {'sha256': digest}}}
    return {'metadata': {'name': name, 'version': version}, 'download_info': info}


def reply(*results):
    return io.BytesIO(json.dumps({'results': results}).encode())


class DependencyEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.urlopen = self.enterContext(patch.object(evidence, 'urlopen'))

    def report(self, name, *entries):
        path = self.home / name
        path.write_text(json.dumps({'install': entries}))
        return path

    def run_check(self, capture, log=''):
        app = self.report('app', source('example-runtime'))
        bundle = self.home / 'bundle'
        bundle.write_bytes(b'local bundle')
        native = self.home / 'build.log'
        native.write_text(log)
        output = self.home / 'review.json'
        result = evidence.main(['--commit', 'a' * 40, '--bundle', str(bundle), '--native-log', str(native),
                                '--capture-report', str(capture), '--output', str(output), str(app)])
        return result, json.loads(output.read_text())

    def test_capture_advisory_fails_check_and_keeps_runtime_separate(self):
        capture = self.report('tools', source('example-recorder'))
        self.urlopen.return_value = reply({}, {'vulns': [{'id': 'example-id'}]})
        status, report = self.run_check(capture)
        self.assertEqual(status, 1)
        self.assertEqual([x['name'] for x in report['packages']], ['example-runtime'])
        self.assertEqual(report['packages'][0]['osv_ids'], [])
        self.assertEqual(report['capture_inputs'][0]['osv_ids'], ['example-id'])
        self.assertEqual(report['native']['isolated_inputs'], [])

    def test_native_build_input_with_paginated_finding(self):
        tools = self.report('tools', source('example-recorder'))
        self.urlopen.side_effect = [reply({}, {'next_page_token': 'n'}, {}, {}),
                                    reply({'vulns': [{'id': 'example-id'}]})]
        log = ('  Successfully installed example-builder-1.0.1 setuptools-84.2.1\n'
               '  Created wheel for kcp: filename=kcp.whl size=1 sha256=' + 'a' * 64)
        with patch.object(evidence.subprocess, 'check_output', return_value='cc 14'):
            status, report = self.run_check(tools, log)
        self.assertEqual(status, 1)
        self.assertEqual(report['native']['isolated_inputs'][0],
                         {'name': 'example-builder', 'version': '1.0.1', 'osv_ids': ['example-id']})
        second = json.loads(self.urlopen.call_args.args[0].data)['queries']
        self.assertEqual(second, [{'package': {'ecosystem': 'PyPI', 'name': 'example-builder'},
                                   'version': '1.0.1', 'page_token': 'n'}])

    def test_complete_clean_report(self):
        tools = self.report('tools', source('example-recorder'))
        self.urlopen.return_value = reply({}, {})
        status, report = self.run_check(tools)
        self.assertEqual(status, 0)
        self.assertEqual(report['capture_inputs'][0]['osv_ids'], [])

    def test_omissions_and_unparseable_build_inputs_rejected(self):
        with self.assertRaises(ValueError):
            self.run_check(self.report('empty'))
        for entries in ([], ['unknown'], ['bad@host-1.0']):
            with self.subTest(entries=entries), self.assertRaises(ValueError):
                evidence.isolated_inputs({'wheels_built': [{}], 'isolated_build_packages': entries})
        with self.assertRaises(ValueError):
            evidence.scan([{'url': 'https://example.invalid/pkg.tar.gz'}], {'wheels_built': []}, [])
        self.urlopen.assert_not_called()

    def test_conflicting_inputs_cannot_hide_behind_name_variants(self):
        a = self.report('a', source('test_name'))
        b = self.report('b', source('Test.Name'))
        self.assertEqual(len(evidence.package_inputs([a, b])), 1)
        for version, digest in [('1.0', 'b' * 64), ('1.1', 'a' * 64), ('1.0', 'missing')]:
            c = self.report('c', source('test-name', version, digest))
            with self.assertRaises(ValueError):
                evidence.package_inputs([a, c])

    def test_incomplete_response_and_pagination_cycle_are_rejected(self):
        query = [{'name': 'test', 'version': '1.0'}]
        self.urlopen.return_value = reply()
        with self.assertRaises(ValueError):
            evidence.advisory_ids(query)
        self.urlopen.side_effect = [reply({'next_page_token': t}) for t in ('a', 'b', 'a')]
        with self.assertRaises(ValueError):
            evidence.advisory_ids(query)
