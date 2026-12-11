#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Running totals of what the UI fuzzing has covered.

Each fuzz run is time-boxed and has its own seed, so coverage adds up
over many runs, but each run's counts live only in its artifacts, which
expire. After a run, "record" reads the downloaded results folders (one
fuzz-results-<platform> folder per platform) and adds one JSON line for
the run to a record file, which the workflow keeps on the fuzz-coverage
branch. "summary" adds the lines up for the last 7 and 30 days, and
optionally since a date or a commit.

A line: run_id, run_number, run_attempt, event (schedule or
workflow_dispatch), ref, commit, date, duration_seconds, and per
platform: job (the job's result), artifact (whether its results were
there), display (the random part's GDK display), processes,
random_actions, actions ({action: count}), sweeps, sweep_cases, and the
new, known and stale failure counts the job's summary gives (null when
the job ended before writing results.json).

Usage:
    python devsupport/testing/fuzz/coverage_totals.py record --artifacts DIR --record FILE
        [--jobs JSON] [--run-id N --run-number N --run-attempt N --event E --ref R --commit SHA]
        [--date ISO] [--duration-seconds N]
    python devsupport/testing/fuzz/coverage_totals.py summary --record FILE
        [--days 7,30] [--since DATE] [--since-commit SHA] [--event E] [--now ISO]

record takes the run's details from GitHub Actions' GITHUB_* variables
by default, and --jobs is toJSON(needs) of the recording job.
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(1, HERE)

import results  # noqa: E402
from record import OUTSIDE_CASE  # noqa: E402

ARTIFACT = 'fuzz-results-%s'
LABELS = {
    'linux': 'Linux (X11)',
    'wayland': 'Linux (Wayland)',
    'macos': 'macOS',
    'windows': 'Windows',
    'fedora': 'Fedora (X11, AT-SPI client)',
}
QUIT = 'edit_quit'
DISPLAY = re.compile(r'\bdisplay (Gdk\w+)')
RANDOM_JSONL = re.compile(r'^random-\d+\.jsonl$')
FAILURES = ('new', 'known', 'stale')
SUMS = ('processes', 'random_actions', 'sweep_cases') + FAILURES


# READING ONE RUN #


def results_dir(folder):
    """Where the results are: macOS uploads fuzz-results/ beside
    crash-reports/, so its artifact has one level more."""
    nested = os.path.join(folder, 'fuzz-results')
    return nested if os.path.isdir(nested) else folder


def _events(path):
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            try:
                event = json.loads(line)
            except ValueError:
                continue  # cut short when the process died
            if isinstance(event, dict):
                yield event


def _display(folder, names):
    for name in names:
        try:
            with open(os.path.join(folder, name), encoding='utf-8', errors='replace') as f:
                match = DISPLAY.search(f.read())
        except OSError:
            continue
        if match:
            return match.group(1)
    return None


def read_platform(folder, platform, known_bugs):
    """Counts from one platform's results folder. Random actions and sweep
    cases come from the per-process event files, so a job stopped part way
    still counts what it ran; failures need results.json."""
    folder = results_dir(folder)
    names = sorted(os.listdir(folder))
    random_files = [n for n in names if RANDOM_JSONL.match(n)]
    actions = {}
    swept = set()
    for name in names:
        if not name.endswith('.jsonl'):
            continue
        for event in _events(os.path.join(folder, name)):
            if event.get('event') != 'begin' or event.get('case') in (None, OUTSIDE_CASE):
                continue
            if name in random_files:
                actions[event['case']] = actions.get(event['case'], 0) + 1
            elif event.get('sweep') != 'random':
                swept.add((event.get('sweep'), event['case']))
    data = {
        'artifact': True,
        'display': _display(
            folder, [n[: -len('.jsonl')] + '.log' for n in random_files] + ['random-actions.log']
        ),
        'processes': len(random_files),
        'random_actions': sum(actions.values()),
        'actions': dict(sorted(actions.items())),
        'sweeps': len({sweep for sweep, case in swept}),
        'sweep_cases': len(swept),
        'new': None,
        'known': None,
        'stale': None,
    }
    try:
        with open(os.path.join(folder, 'results.json'), encoding='utf-8') as f:
            found = json.load(f)
    except (OSError, ValueError):
        return data  # not written, or cut short
    outcome = results.classify(found, known_bugs, platform)
    data.update(new=len(outcome.new), known=len(outcome.known), stale=len(outcome.stale))
    return data


def make_record(artifacts, run, jobs, known_bugs):
    """run: the run's details; jobs: toJSON(needs), {job: {'result'}}."""
    platforms = {}
    for platform in results.PLATFORMS:
        folder = os.path.join(artifacts, ARTIFACT % platform)
        data = (
            read_platform(folder, platform, known_bugs)
            if os.path.isdir(folder)
            else {'artifact': False}
        )
        platforms[platform] = dict(job=(jobs.get('fuzz-' + platform) or {}).get('result'), **data)
    return dict(run, platforms=platforms)


# THE RECORD FILE #


def load(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [json.loads(line) for line in f if line.strip()]


def add(records, record):
    """The records with this one added. A rerun of the same run replaces
    the earlier attempt, keeping a platform's earlier results when the
    rerun has none for it."""
    kept = []
    for old in records:
        if old['run_id'] != record['run_id']:
            kept.append(old)
            continue
        for platform, data in old['platforms'].items():
            if data.get('artifact') and not record['platforms'].get(platform, {}).get('artifact'):
                record['platforms'][platform] = data
    return kept + [record]


def save(path, records):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8', newline='\n') as f:
        for record in records:
            f.write(json.dumps(record, sort_keys=True) + '\n')
    os.replace(tmp, path)


# TOTALS #


def parse_date(text):
    """An ISO date or time (UTC unless it says otherwise), in UTC."""
    value = datetime.datetime.fromisoformat(text.replace('Z', '+00:00'))
    if value.tzinfo is None:
        return value.replace(tzinfo=datetime.UTC)
    return value.astimezone(datetime.UTC)


def is_ancestor(commit, of):
    """Whether commit is of or an ancestor of it, in the current git
    checkout; False when git doesn't know either."""
    return (
        subprocess.run(
            ['git', 'merge-base', '--is-ancestor', commit, of],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode
        == 0
    )


def select(records, since=None, since_commit=None, event=None, ancestor=is_ancestor):
    """The records from a date (an aware datetime) or of commits that
    include since_commit, optionally only of one event."""
    return [
        r
        for r in records
        if (since is None or parse_date(r['date']) >= since)
        and (event is None or r['event'] == event)
        and (since_commit is None or ancestor(since_commit, r['commit']))
    ]


def totals(records):
    """Per platform: runs with results (runs), runs without (missing),
    runs that ended before results.json (unfinished), the sums, and the
    actions."""

    def empty():
        return dict(
            {'runs': 0, 'missing': 0, 'unfinished': 0, 'actions': {}}, **dict.fromkeys(SUMS, 0)
        )

    out = {platform: empty() for platform in results.PLATFORMS}
    for record in records:
        for platform, data in record['platforms'].items():
            total = out.setdefault(platform, empty())
            if not data.get('artifact'):
                total['missing'] += 1
                continue
            total['runs'] += 1
            if data.get('new') is None:
                total['unfinished'] += 1
            for key in SUMS:
                total[key] += data.get(key) or 0
            for name, count in data.get('actions', {}).items():
                total['actions'][name] = total['actions'].get(name, 0) + count
    return out


def _n(value):
    return f'{value:,}'


def _events_line(records):
    counts = {}
    for record in records:
        counts[record['event']] = counts.get(record['event'], 0) + 1
    return ', '.join('%d %s' % (n, event) for event, n in sorted(counts.items()))


def section(title, records):
    """Markdown for one period."""
    if not records:
        return ['### %s' % title, '', 'No runs recorded.', '']
    by_platform = totals(records)
    quits = {p: t['actions'].get(QUIT, 0) for p, t in by_platform.items()}
    new = sum(t['new'] for t in by_platform.values())
    headline = '%s random actions, %s quits (%s on Wayland), %s sweep cases, %s new failures.' % (
        _n(sum(t['random_actions'] for t in by_platform.values())),
        _n(sum(quits.values())),
        _n(quits.get('wayland', 0)),
        _n(sum(t['sweep_cases'] for t in by_platform.values())),
        _n(new),
    )
    lines = [
        '### %s' % title,
        '',
        headline,
        '',
        'Runs: %d (%s).' % (len(records), _events_line(records)),
        '',
        '| Platform | Runs | Missing | Processes | Random actions | Quits | Sweep cases '
        '| New failures | Known failures | Stale entries |',
        '|---|---|---|---|---|---|---|---|---|---|',
    ]
    for platform, t in by_platform.items():
        runs = (
            '%d (%d unfinished)' % (t['runs'], t['unfinished'])
            if t['unfinished']
            else '%d' % t['runs']
        )
        lines.append(
            '| %s | %s | %d | %s | %s | %s | %s | %s | %s | %s |'
            % (
                LABELS.get(platform, platform),
                runs,
                t['missing'],
                _n(t['processes']),
                _n(t['random_actions']),
                _n(quits[platform]),
                _n(t['sweep_cases']),
                _n(t['new']),
                _n(t['known']),
                _n(t['stale']),
            )
        )
    if any(t['unfinished'] for t in by_platform.values()):
        lines += [
            '',
            "Unfinished: the job stopped before writing results.json, so its failures aren't counted.",
        ]
    names = sorted({name for t in by_platform.values() for name in t['actions']})
    if names:
        lines += [
            '',
            '<details><summary>Random actions</summary>',
            '',
            '| Action | %s |' % ' | '.join(LABELS.get(p, p) for p in by_platform),
            '|---|%s' % ('---|' * len(by_platform)),
        ]
        for name in names:
            lines.append(
                '| %s | %s |'
                % (name, ' | '.join(_n(t['actions'].get(name, 0)) for t in by_platform.values()))
            )
        lines += ['', '</details>']
    return lines + ['']


def days_back(now, days):
    """The start of the period of this many calendar days (UTC) up to
    now, today included: one nightly run a day."""
    start = now.astimezone(datetime.UTC).date() - datetime.timedelta(days=days - 1)
    return datetime.datetime.combine(start, datetime.time(), datetime.UTC)


def summary(
    records, now, days=(7, 30), since=None, since_commit=None, event=None, ancestor=is_ancestor
):
    lines = ['## UI fuzzing coverage', '']
    if event:
        lines += ['%s runs only.' % event, '']
    for n in days:
        lines += section('Last %d days' % n, select(records, since=days_back(now, n), event=event))
    if since is not None:
        lines += section(
            'Since %s' % since.date().isoformat(), select(records, since=since, event=event)
        )
    if since_commit:
        lines += section(
            'Since %s' % since_commit[:12],
            select(records, since_commit=since_commit, event=event, ancestor=ancestor),
        )
    return '\n'.join(lines)


# MAIN #


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest='command', required=True)
    rec = commands.add_parser('record', help="Add a run's counts to the record file.")
    rec.add_argument(
        '--artifacts', required=True, help='Folder holding the fuzz-results-<platform> folders.'
    )
    rec.add_argument(
        '--record', required=True, help='The record file (JSON lines); created if missing.'
    )
    rec.add_argument('--jobs', default='{}', help="toJSON(needs): each fuzz job's result.")
    env = os.environ.get
    rec.add_argument('--run-id', type=int, default=env('GITHUB_RUN_ID'))
    rec.add_argument('--run-number', type=int, default=env('GITHUB_RUN_NUMBER'))
    rec.add_argument('--run-attempt', type=int, default=env('GITHUB_RUN_ATTEMPT'))
    rec.add_argument('--event', default=env('GITHUB_EVENT_NAME'))
    rec.add_argument('--ref', default=env('GITHUB_REF_NAME'))
    rec.add_argument('--commit', default=env('GITHUB_SHA'))
    rec.add_argument('--date', default=None, help='When the run ran (default: now).')
    rec.add_argument('--duration-seconds', type=int, default=env('DURATION_SECONDS'))
    summ = commands.add_parser('summary', help='Totals per period, as Markdown.')
    summ.add_argument('--record', required=True)
    summ.add_argument(
        '--days', default='7,30', help='Periods to sum, in days back from now (default: 7,30).'
    )
    summ.add_argument('--since', default=None, help='Also sum from this date.')
    summ.add_argument(
        '--since-commit',
        default=None,
        help='Also sum the runs of commits that include this one (needs a git checkout).',
    )
    summ.add_argument('--event', default=None, help='Only runs of this event, e.g. schedule.')
    summ.add_argument('--now', default=None, help='The date the periods end at (default: now).')
    args = parser.parse_args(argv)

    now = datetime.datetime.now(datetime.UTC)
    if args.command == 'record':
        if args.run_id is None:
            parser.error('--run-id is needed outside GitHub Actions')
        from known_bugs import KNOWN_BUGS

        run = {
            'run_id': args.run_id,
            'run_number': args.run_number,
            'run_attempt': args.run_attempt,
            'event': args.event,
            'ref': args.ref,
            'commit': args.commit,
            'date': (parse_date(args.date) if args.date else now).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'duration_seconds': args.duration_seconds,
        }
        record = make_record(args.artifacts, run, json.loads(args.jobs), KNOWN_BUGS)
        save(args.record, add(load(args.record), record))
        return 0

    print(
        summary(
            load(args.record),
            parse_date(args.now) if args.now else now,
            days=[int(n) for n in args.days.split(',') if n],
            since=parse_date(args.since) if args.since else None,
            since_commit=args.since_commit,
            event=args.event,
        )
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
