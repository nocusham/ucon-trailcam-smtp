"""Record the exact distribution inputs used by a commit's package check."""
import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import platform
import re
import shlex
import subprocess
import sysconfig
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


OSV = 'https://api.osv.dev/v1/querybatch'


def package_inputs(reports):
    packages = {}
    for path in reports:
        report = json.loads(path.read_text(encoding='utf-8'))
        for item in report['install']:
            name, version = item['metadata']['name'], item['metadata']['version']
            source = item['download_info']
            digest = source['archive_info']['hashes']['sha256']
            if urlsplit(source['url']).scheme != 'https' or not re.fullmatch(r'[0-9a-f]{64}', digest):
                raise ValueError(f'Unverified distribution input for {name}')
            key = re.sub(r'[-_.]+', '-', name.lower())
            entry = {'name': name, 'version': version, 'url': source['url'], 'sha256': digest}
            if key in packages and (packages[key]['version'], packages[key]['sha256']) != (version, digest):
                raise ValueError(f'Conflicting distribution inputs for {name}')
            packages[key] = entry
    return list(packages.values())


def advisory_ids(packages):
    pending = [{'package': {'ecosystem': 'PyPI', 'name': p['name']}, 'version': p['version']}
               for p in packages]
    results = [[] for _ in pending]
    seen_tokens = [set() for _ in pending]
    while any(query is not None for query in pending):
        indices = [i for i, query in enumerate(pending) if query is not None]
        body = json.dumps({'queries': [pending[i] for i in indices]}).encode()
        request = Request(OSV, data=body, headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=30) as reply:
            response = json.load(reply)['results']
        if len(response) != len(indices):
            raise ValueError('Incomplete OSV batch')
        for index, result in zip(indices, response):
            results[index].extend(item['id'] for item in result.get('vulns', []))
            token = result.get('next_page_token')
            if token:
                if token in seen_tokens[index]:
                    raise ValueError('OSV repeated its page token')
                seen_tokens[index].add(token)
                pending[index]['page_token'] = token
            else:
                pending[index] = None
    return results


def native_evidence(path):
    log = path.read_text(encoding='utf-8')
    wheels = [{'filename': name, 'sha256': digest} for name, digest in re.findall(
        r'Created wheel for [^:]+: filename=(\S+) size=\d+ sha256=([0-9a-f]{64})', log)]
    if not wheels:
        return {'wheels_built': []}
    build_packages = []
    for line in log.splitlines():
        if line.startswith('  Successfully installed '):
            build_packages.extend(line.split()[2:])
    cc = shlex.split(sysconfig.get_config_var('CC') or 'cc')[0]
    compiler = subprocess.check_output([cc, '--version'], text=True, timeout=10).splitlines()[0]
    return {'wheels_built': wheels, 'compiler': compiler,
            'isolated_build_packages': sorted(set(build_packages))}


def isolated_inputs(native):
    """Read the isolated build versions reported by pip. No artifact digest is implied."""
    if not native['wheels_built']:
        return []
    entries = native.get('isolated_build_packages', [])
    if not entries:
        raise ValueError('Native build has no isolated build package evidence')
    packages = []
    for entry in entries:
        name, _, version = entry.rpartition('-')
        if (not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name)
                or not re.fullmatch(r'[0-9][A-Za-z0-9.+!_]*', version)):
            raise ValueError('Invalid native build package evidence')
        packages.append({'name': name, 'version': version})
    return packages


def scan(packages, native, capture):
    """Include isolated build tools and checkout-only packages in the advisory decision."""
    if not packages:
        raise ValueError('No distribution inputs')
    if not native['wheels_built'] and any(not urlsplit(p['url']).path.endswith('.whl') for p in packages):
        raise ValueError('Missing wheel build evidence for a source distribution')
    isolated = isolated_inputs(native)
    inputs = packages + isolated + capture
    results = advisory_ids(inputs)
    for package, ids in zip(inputs, results, strict=True):
        package['osv_ids'] = sorted(set(ids))
    native['isolated_inputs'] = isolated
    return any(results)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--commit', required=True)
    parser.add_argument('--bundle', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--native-log', required=True, type=Path)
    parser.add_argument('--capture-report', type=Path)
    parser.add_argument('pip_reports', type=Path, nargs='+')
    args = parser.parse_args(argv)
    if not re.fullmatch(r'[0-9a-f]{40}', args.commit):
        parser.error('Expected complete source commit SHA')
    packages = package_inputs(args.pip_reports)
    capture = package_inputs([args.capture_report]) if args.capture_report else []
    if args.capture_report and not capture:
        raise ValueError('Empty capture dependency report')
    native = native_evidence(args.native_log)
    findings = scan(packages, native, capture)
    with args.bundle.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump({'commit': args.commit, 'bundle_sha256': digest,
                   'observed_utc': dt.datetime.now(dt.timezone.utc).isoformat(),
                   'python': platform.python_version(), 'platform': platform.platform(),
                   'libc': platform.libc_ver(), 'native': native,
                   'packages': packages, 'capture_inputs': capture}, stream, indent=2)
        stream.write('\n')
    print(f'Dependency evidence recorded for {len(packages)} package inputs, '
          f"{len(native['isolated_inputs'])} isolated build inputs and {len(capture)} capture inputs.")
    return int(findings)


if __name__ == '__main__':
    raise SystemExit(main())
