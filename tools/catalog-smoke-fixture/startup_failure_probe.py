"""Check the Catalog API's external sanitized startup failure, not its cause."""
import json
import re

def _unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate key")
    return obj

def observe(exit_code, stdout, stderr, fixture_marker):
    if type(exit_code) is not int or exit_code != 1:
        return 'wrong_exit'
    if not isinstance(fixture_marker, str) or not fixture_marker:
        return 'missing_marker'
    if len(stdout) + len(stderr) > 1_000_000:
        return 'output_too_large'
    events = []
    for stream in (stdout, stderr):
        if any(x.casefold() in stream.casefold()
               for x in (fixture_marker, 'unhandled exception', 'stacktrace')):
            return 'unsafe_output'
        for line in stream.splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line, object_pairs_hook=_unique)
            except (ValueError, RecursionError):
                return 'invalid_output'
            if not isinstance(row, dict):
                return 'invalid_output'
            if type(row.get('eventId')) is int and row['eventId'] == 5102:
                events.append(row)
    if len(events) != 1:
        return 'wrong_event_count'
    row = events[0]
    expected = dict(severity='CRITICAL', EventName='StartupFailure', Operation='HostInitialization')
    label = row.get('exceptionType')
    if (any(row.get(k) != v for k,v in expected.items()) or 'State' in row or 'Scopes' in row
        or not isinstance(label,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.+`]{0,255}',label)):
        return 'invalid_event'
    return 'sanitized_failure_observed'
