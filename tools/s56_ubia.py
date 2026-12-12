"""Evaluate one DL04 test queue's cloud evidence against independent photo references."""

import argparse
import datetime as dt
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path


OBSERVATION_SECONDS = 15 * 60
EVIDENCE_PREFIX = 'Cloud evidence: '
UTC_FORMAT = '%Y-%m-%dT%H:%M:%SZ'


def utc(stamp):
    return dt.datetime.fromtimestamp(stamp, dt.UTC).strftime(UTC_FORMAT)


@dataclass(frozen=True)
class Reference:
    alias: str
    taken: int | None
    tolerance: int
    confirmed: bool

    def matches(self, stamp):
        return self.taken is not None and abs(stamp - self.taken) <= self.tolerance


def read_references(path):
    references = []
    aliases = set()
    for entry in json.loads(path.read_text(encoding='utf-8')):
        alias = entry['alias']
        tolerance = entry['tolerance_seconds']
        confirmation = entry['confirmation']
        taken = entry['taken_utc']
        if (not isinstance(alias, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', alias) or alias in aliases
                or type(tolerance) is not int or tolerance < 0
                or (confirmation is not None
                    and (not isinstance(confirmation, str) or not confirmation.strip() or taken is None))):
            raise ValueError('Invalid photo reference')
        if taken is not None:
            taken = int(dt.datetime.strptime(taken, UTC_FORMAT).replace(tzinfo=dt.UTC).timestamp())
        aliases.add(alias)
        references.append(Reference(alias, taken, tolerance, confirmation is not None))
    if not references:
        raise ValueError('No photo references')
    return references


def read_polls(lines):
    return [json.loads(line[len(EVIDENCE_PREFIX):]) for line in lines if line.startswith(EVIDENCE_PREFIX)]


def recorded_sightings(poll):
    """Positive evidence is available as soon as the event ingest commits."""
    request, counts = poll['request'], poll['counts']
    if request is None or counts is None:
        return False
    begin, end = request['begin'], request['end']
    return (poll['before']['start_utc'] <= begin < end <= poll['cycle_utc']
            <= request['requested_utc'] <= poll['finished_utc']
            and sum(event['sightings'] for event in poll['events']) == counts['new'] + counts['known']
            and all(begin <= event['et_utc'] <= end and event['queue_rows'] == 1 for event in poll['events']))


def successful(poll):
    if poll['status'] != 'ok' or not recorded_sightings(poll):
        return False
    request, counts = poll['request'], poll['counts']
    before, after = poll['before'], poll['after']
    return (before['start_utc'] == after['start_utc'] and request['end'] == after['last_end']
            and before['last_end'] <= request['end'] and before['next_due'] <= poll['cycle_utc']
            and not before['login_blocked'] and not after['login_blocked']
            and after['failures'] == after['next_due'] == counts['rejected'] == 0)


def evaluate(references, polls):
    for previous, current in zip(polls, polls[1:]):
        if previous['finished_utc'] > current['cycle_utc'] or previous['after'] != current['before']:
            raise ValueError('Poll evidence must be consecutive and from one queue')

    good = [poll for poll in polls if successful(poll)]
    seen = defaultdict(list)
    incomplete = []
    for poll in polls:
        if not recorded_sightings(poll):
            counts = poll['counts']
            if poll['request'] is not None and counts is not None and counts['new'] + counts['known']:
                incomplete.append(poll['request'])
            continue
        for event in poll['events']:
            sightings = seen[event['event_id']]
            if sightings and sightings[0][0] != event['et_utc']:
                raise ValueError('Event alias refers to different capture times')
            sightings.append((event['et_utc'], poll))

    results = []
    for photo in references:
        result = dict(alias=photo.alias, taken_utc=None, tolerance_seconds=photo.tolerance,
                      deadline_utc=None, confirmed=photo.confirmed, status='open')
        results.append(result)
        if photo.taken is not None:
            result.update(taken_utc=utc(photo.taken), deadline_utc=utc(photo.taken + OBSERVATION_SECONDS))
        if not photo.confirmed:
            result.update(reason='unconfirmed_photo')
            continue
        deadline = photo.taken + OBSERVATION_SECONDS

        matches = {ident: sightings for ident, sightings in seen.items()
                   if photo.matches(sightings[0][0])}
        shared = any(other is not photo and other.matches(sightings[0][0])
                     for sightings in matches.values() for other in references)
        if len(matches) > 1 or shared:
            result.update(reason='ambiguous_match', event_ids=sorted(matches))
            continue
        if any(request['begin'] <= photo.taken + photo.tolerance
               and photo.taken - photo.tolerance <= request['end'] for request in incomplete):
            result.update(reason='incomplete_observation_evidence')
            continue
        if matches:
            (ident, sightings), = matches.items()
            stamp, first = sightings[0]
            result.update(status='observed', event_id=ident, event_utc=utc(stamp),
                          first_observed_utc=utc(first['finished_utc']),
                          first_requested_utc=utc(first['request']['requested_utc']),
                          observed_in_polls=len(sightings), deduplicated=len(sightings) > 1)
            continue

        controls = [poll['request'] for poll in good if poll['request']['requested_utc'] >= deadline]
        covering = next((request for request in controls
                         if request['begin'] <= photo.taken - photo.tolerance
                         and photo.taken + photo.tolerance <= request['end']), None)
        if covering is not None:
            result.update(status='not_observed', control_utc=utc(covering['requested_utc']),
                          begin_utc=utc(covering['begin']), end_utc=utc(covering['end']))
        elif controls:
            last = controls[-1]
            result.update(reason='window_not_covered', control_utc=utc(last['requested_utc']),
                          begin_utc=utc(last['begin']), end_utc=utc(last['end']))
        else:
            late = [poll for poll in polls
                    if (poll['request'] or {'requested_utc': poll['cycle_utc']})['requested_utc'] >= deadline]
            result.update(reason='no_successful_control' if late else 'no_control_after_deadline')
            if late:
                result.update(control_statuses=[poll['status'] for poll in late],
                              last_cycle_utc=utc(late[-1]['cycle_utc']))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--references', required=True, type=Path)
    parser.add_argument('logs', type=Path, nargs='+', help='Cloud evidence logs in chronological order')
    args = parser.parse_args(argv)
    try:
        references = read_references(args.references)
        polls = []
        for path in args.logs:
            with path.open(encoding='utf-8') as source:
                polls.extend(read_polls(source))
        results = evaluate(references, polls)
    except (OSError, KeyError, TypeError, ValueError):
        parser.exit(2, 'Invalid or discontinuous references or poll evidence.\n')
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    main()
