"""Review private DL04 original pairs offline, keeping reader order and failures visible."""
import argparse
import json
import re
import struct
from collections import Counter
from pathlib import Path
from statistics import median

from ucon_trailcam_smtp.camera import Reason, Stage

from . import dl04_pcap as pcap
from . import dl04_record as record

_READERS = ('native', 'sdk')
_ERRORS = (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, struct.error,
           OverflowError, RecursionError)
_INTERVALS = {
    'account_ms': ('account', 'selected'),
    'directory_ms': ('directory_dns', 'directory_end'),
    'wake_ms': ('wake', 'wake_ack'),
    'binding_ms': ('binding', 'bound'),
    'first_media_ms': ('relay', 'first_media'),
    'settings_ms': ('first_media', 'settings_reply'),
    'list_ms': ('list_request', 'list_validated'),
    'metadata_ms': ('metadata_request', 'metadata_reply'),
    'transfer_ms': ('data_request', 'last_block'),
    'tail_ms': ('last_block', 'verified'),
    'logout_ms': ('logout', 'logout_reply'),
    'close_ms': ('close', 'local_closed'),
    'relay_ms': ('relay', 'local_closed'),
    'total_ms': ('account', 'local_closed'),
}
_COMPARE = ('total_ms', 'account_ms', 'dns_ms', 'queries_ms', 'relay_ms', 'list_ms',
            'transfer_ms', 'original_ms', 'tail_ms', 'wakes', 'binding_requests',
            'duplicate_blocks', 'kcp_repeats', 'relay_bytes', 'repeat_only_bytes', 'other_relay_bytes',
            'post_block_udp_bytes')
_UDP = ('sent', 'received', 'sent_bytes', 'received_bytes', 'possibly_truncated')


def _count(value) -> int:
    if type(value) is not int or value < 0:
        raise ValueError
    return value


def _number(value) -> int | None:
    return None if value is None else _count(value)


def _metrics(attempt: dict, check: dict, kcp: dict, exact: bool) -> dict:
    """Only fixed labels and numeric observations. Never replay a private input object."""
    m = attempt['measurements']
    at = m['at_ms']
    udp = m['relay_udp']
    directory = attempt.get('directory') or {}
    session = attempt.get('session') or {}
    result = {}
    for key, (start, end) in _INTERVALS.items():
        a, b = _number(at.get(start)), _number(at.get(end))
        result[key] = _number(b - a) if a is not None and b is not None else None
    for key in ('dns_ms', 'queries_ms', 'first_valid_ms', 'third_agreeing_ms',
                'dns_timeouts', 'query_timeouts', 'rejected', 'agreeing', 'replies', 'reference_rank'):
        result[key] = _number(directory.get(key))
    for prefix, counts in (('directory', directory.get('udp') or {}), ('relay', udp)):
        for field in _UDP[:-1]:
            result[f'{prefix}_{field}'] = _number(counts.get(field))
    for phase in ('before_stop', 'after_stop'):
        for field in ('frames', 'payload_bytes'):
            result[f'{phase}_{field}'] = _number((m.get(phase) or {}).get(field))
    for field in ('pages', 'total', 'duplicates'):
        result[f'list_{field}'] = _number((session.get('listing') or {}).get(field))
    for field in ('selected', 'motion_stills', 'network_stills', 'card_only', 'reader_only'):
        result[field] = _number((check.get('inventory') or {}).get(field))
    differences = (check.get('inventory') or {}).get('card_differences') or {}
    result['status_changed'] = _number(differences.get('status_changed'))
    for field in ('wakes', 'reply_bytes', 'relay_rank'):
        result[field] = _number(session.get(field))
    for field in ('blocks', 'verified_bytes', 'temporary_io_us'):
        result[field] = _number(m.get(field))
    for field in ('pushes', 'repeats', 'repeated_263', 'changed', 'invalid', 'repeat_only_datagrams',
                  'after_last_block', 'after_logout_request'):
        result['kcp_' + field] = _number(kcp.get(field))
    result['original_ms'] = _number(check.get('original_ms'))
    result['binding_requests'] = _number(session.get('requests'))
    result['duplicate_blocks'] = _number(m.get('repeats'))
    result['relay_bytes'] = total = _count(udp['sent_bytes']) + _count(udp['received_bytes'])
    # These are socket processing phases. PCAP arrival times can be earlier.
    result['post_block_udp_bytes'] = (
        sum(_count(counts[key]) for phase, counts in m['by_phase'].items()
            if phase in ('last_block', 'verified', 'close') for key in ('sent_bytes', 'received_bytes'))
        if 'last_block' in at else None)
    result['repeat_only_bytes'] = repeated = _number(kcp.get('repeat_only_udp_bytes'))
    result['other_relay_bytes'] = (
        _count(total - repeated) if exact and repeated is not None else None)
    return result


def _agreed(report: dict | None) -> bool:
    return bool(report and all(report.get(k) is True for k in (
        'equal', 'record', 'capture_time', 'native_name', 'size', 'dimensions', 'md5', 'sha256', 'bytes')))


def _problem(attempt: dict, check: dict, position: int) -> str | None:
    stage, reason = attempt.get('error_stage'), attempt.get('error_reason')
    if (stage, reason) != (Stage.CLOSE, Reason.UNCONFIRMED):
        return f'{Stage(stage)}/{Reason(reason)}' if stage and reason else 'missing_close_result'
    if (attempt.get('session') or {}).get('local_closed') is not True:
        return 'local_close'
    if not check:
        return 'missing_checks'
    if (check.get('inventory') or {}).get('card_stills_equal') is not True:
        return 'card_stills'
    if position == 2 and (check.get('lists') or {}).get('equal') is not True:
        return 'lists'
    if not _agreed(check.get('against_card_hd')):
        return 'card_hd'
    return None


def _comparable(attempt: dict, metrics: dict, position: int) -> bool:
    m = attempt['measurements']
    at = m['at_ms']
    directory = attempt['directory']
    if (('login' in at, 'reuse' in at) != (position == 1, position == 2)
            or (position == 2 and (_number(attempt.get('idle_ms')) or 0) < 300_000)
            or any(metrics[k] is None for k in _COMPARE)
            or any(metrics[k] is None for k in _INTERVALS if k != 'logout_ms')
            or (m['reader'] == 'sdk' and metrics['temporary_io_us'] is None)
            or not metrics['kcp_pushes'] or metrics['kcp_changed'] or metrics['kcp_invalid']
            or not metrics['verified_bytes'] or metrics['blocks'] != (metrics['verified_bytes'] + 1199) // 1200
            or not 3 <= directory['agreeing'] <= directory['replies'] <= 6
            or 2 * directory['agreeing'] <= directory['replies']
            or directory['reference_rank'] not in (None, 1)):
        return False
    if any(_count(m['relay_udp'][key]) != sum(_count(counts[key]) for counts in m['by_phase'].values())
           for key in _UDP):
        return False
    order = ['account', 'login' if position == 1 else 'reuse', 'devices', 'selected',
             'directory_dns', 'directory_queries', 'directory_end', 'relay', 'wake', 'wake_ack',
             'binding', 'bound', 'first_media', 'settings', 'settings_reply', 'stop_live', 'list_request',
             'list_validated', 'metadata_request', 'metadata_reply', 'data_request', 'last_block',
             'verified', 'close', 'logout', 'local_closed', 'end']
    offsets = [_number(at.get(label)) for label in order]
    return None not in offsets and offsets == sorted(v for v in offsets if v is not None)


def _sequence(events: list[dict], first: str) -> bool:
    """Require the actual post-close idle gap, independently of time spent on DNS or login."""
    expected = ['ready', 'pair_plan', 'account', 'login', 'local_closed', 'attempt', 'original_checked',
                'account', 'reuse', 'local_closed', 'attempt', 'original_checked', 'pair_checked', 'finished']
    marks = [e for e in events if e.get('event', 'attempt') in expected]
    if [e.get('event', 'attempt') for e in marks] != expected:
        return False
    for position, offset in ((1, 2), (2, 7)):
        for event in marks[offset:offset + 3]:
            if (event['number'] != position or event['reader'] not in _READERS
                    or (event['reader'] == first) != (position == 1)):
                return False
    return marks[7]['monotonic_ns'] - marks[4]['monotonic_ns'] >= 300 * 10**9


def _read(directory: Path) -> tuple[dict, tuple, tuple]:
    if not record._private(directory):
        raise ValueError
    with pcap.private_file(directory / 'run.private.json') as file:
        run = json.load(file)
    if run['program'] != 'dl04_original' or run['capture'] != 'pasta-tap-ipv4' or run['format'] != 1:
        raise ValueError
    revision = run['revision'] if re.fullmatch('[a-f0-9]{40}', run['revision']) else None
    events, clean = pcap.read_events(directory)
    plans = [row for row in events if row.get('event') == 'pair_plan']
    attempts = [row['attempt'] for row in events if 'attempt' in row]
    starts = [row for row in events if row.get('event') == 'account']
    checks = [row for row in events if row.get('event') == 'original_checked']
    final = [row for row in events if row.get('event') == 'pair_checked']
    if not events or len(plans) > 1 or len(attempts) > 2 or len(checks) > len(attempts):
        raise ValueError
    # A copy of the same recording must never increase the sample size.
    identity = (events[0]['utc_ns'], events[0]['monotonic_ns'])
    target = plans[0]['target'] if plans else None
    if plans and not re.fullmatch('[a-f0-9]{64}', target or ''):
        raise ValueError
    first = (plans or starts or [{}])[0].get('reader')
    if first not in _READERS:
        raise ValueError
    try:
        review = record.inspect_capture(directory)
    except _ERRORS:
        review = {}
    capture = review.get('capture', {})
    code = review.get('probe_exit')
    kcp = review.get('inbound_kcp') or []
    exact = (clean and capture.get('status') == 'checked' and capture['attempts_reconciled'] is True
             and capture['https_both_ways'] and capture['socket_possible_truncations'] == 0
             and all(v == 0 for group in capture['captured_minus_socket'].values() for v in group.values()))
    result: dict = {'revision': revision[:12] if revision else None, 'first': first,
                    'probe_exit': code, 'capture_checked': capture.get('status') == 'checked',
                    'exact_udp': exact, 'packets': capture.get('packets'), 'dropped': capture.get('dropped'),
                    'attempts': []}
    problems = []
    if not exact:
        problems.append('capture')
    if not plans and not checks and not final:
        problems.append('no_pair_evidence')
    if not revision:
        problems.append('unknown_revision')
    for index, attempt in enumerate(attempts):
        position = index + 1
        m = attempt['measurements']
        name = m['reader']
        check = checks[index] if index < len(checks) else {}
        if (name not in _READERS or (name == first) != (position == 1)
                or _number(m['number']) != position or index >= len(starts)
                or any((row['reader'], _number(row['number'])) != (name, position)
                       for row in (starts[index], check) if row)):
            raise ValueError
        metrics = _metrics(attempt, check, kcp[index] if index < len(kcp) else {}, exact)
        auth = [mode for mode in ('login', 'reuse') if mode in m['at_ms']]
        problem = _problem(attempt, check, position)
        session = attempt.get('session') or {}
        result['attempts'].append({
            'reader': name, 'auth': auth[0] if len(auth) == 1 else None,
            'idle_ms': _number(attempt.get('idle_ms')), 'problem': problem,
            'local_closed': session.get('local_closed') is True,
            'logout_reply': {key: session[key] if type(session.get(key)) is bool else None
                             for key in ('status_zero', 'conversation_echo', 'binding_echo', 'route_echo')},
            'snapshot': {key: _number(attempt.get(key)) for key in ('battery', 'signal')},
            'metrics': metrics,
        })
        if problem:
            problems.append(f'{name}/{problem}')
        elif exact and not _comparable(attempt, metrics, position):
            problems.append(f'{name}/measurements')
    if (len(attempts) != 2 or len(final) != 1 or not plans or code != 2 or not _sequence(events, first)
            or events[-1].get('exit_code') != 2 or not _agreed(final[0].get('comparison'))
            or final[0].get('both_match_card_hd') is not True):
        problems.append('pair_unverified')
    elif attempts[0]['measurements']['verified_bytes'] != attempts[1]['measurements']['verified_bytes']:
        problems.append('size_mismatch')
    result['problems'] = problems
    return result, identity, (revision, target)


def _spread(values: list[int]) -> dict:
    return {'n': len(values), 'min': min(values), 'median': median(values), 'max': max(values)}


def _comparison(pairs: list[dict]) -> dict:
    """Stratify paired differences by order. Never weight one order by extra runs."""
    groups: dict = {}
    for first in _READERS:
        rows = [{a['reader']: a['metrics'] for a in pair['attempts']} for pair in pairs if pair['first'] == first]
        if not rows:
            continue
        groups[first] = {}
        for key in _COMPARE:
            native = [row['native'][key] for row in rows]
            sdk = [row['sdk'][key] for row in rows]
            groups[first][key] = {'native': _spread(native), 'sdk': _spread(sdk),
                                  'sdk_minus_native': _spread([b - a for a, b in zip(native, sdk, strict=True)])}
    balanced = {}
    if len(groups) == 2:
        for key in _COMPARE:
            a, b = (groups[first][key]['sdk_minus_native']['median'] for first in _READERS)
            balanced[key] = {'sdk_minus_native': (a + b) / 2, 'second_minus_first': (a - b) / 2}
    return {'by_first': groups, 'order_balanced': balanced or None}


def summarize(directories: list[Path]) -> dict:
    runs: list[dict] = []
    identities = set()
    cohorts = set()
    eligible = []
    for directory in directories:
        try:
            run, identity, cohort = _read(directory)
        except _ERRORS:
            runs.append({'problems': ['unreadable'], 'attempts': []})
            continue
        if identity in identities:
            runs.append({'problems': ['duplicate'], 'attempts': []})
            continue
        identities.add(identity)
        runs.append(run)
        if not run['problems']:
            cohorts.add(cohort)
            eligible.append(run)
    attempts = [a for r in runs for a in r['attempts']]
    return {'runs': runs, 'eligible': len(eligible), 'excluded': len(runs) - len(eligible),
            'attempts_by_reader': dict(Counter(a['reader'] for a in attempts)),
            'verified_by_reader': dict(Counter(a['reader'] for a in attempts if a['problem'] is None)),
            'exclusions': dict(Counter(p for r in runs for p in r['problems'])),
            'mixed_inputs': len(cohorts) > 1,
            'comparison': _comparison(eligible) if len(eligible) > 1 and len(cohorts) == 1 else None}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('captures', nargs='+', type=Path, help='Private original capture directories in run order.')
    parser.add_argument('--runs-only', action='store_true', help='Omit the multi-pair statistics.')
    args = parser.parse_args(argv)
    report = summarize(args.captures)
    if args.runs_only:
        report.pop('comparison')
    print(json.dumps(report, allow_nan=False, separators=(',', ':')))
    return int(bool(report['excluded'] or report['mixed_inputs']))


if __name__ == '__main__':
    raise SystemExit(main())
