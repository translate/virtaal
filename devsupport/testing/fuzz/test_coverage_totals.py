#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import datetime
import json
import os

import coverage_totals
from record import OUTSIDE_CASE

KNOWN = [
    dict(
        issue=1,
        sweep='file-xlf',
        kind='save-unreadable',
        match='XMLSyntaxError',
        cases=['entity expansion'],
    )
]
JOBS = {
    'fuzz-linux': {'result': 'success', 'outputs': {}},
    'fuzz-wayland': {'result': 'success', 'outputs': {}},
    'fuzz-macos': {'result': 'success', 'outputs': {}},
    'fuzz-windows': {'result': 'cancelled', 'outputs': {}},
    'fuzz-fedora': {'result': 'failure', 'outputs': {}},
}


def _write(path, lines):
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(''.join(line + '\n' for line in lines))


def _begin(sweep, case):
    return json.dumps({'event': 'begin', 'sweep': sweep, 'case': case})


END = json.dumps({'event': 'end', 'elapsed': 0.01})


def _random(folder, n, actions, display='GdkX11Display', cut=False):
    """random-<n>.jsonl and .log as fuzz_ui.py writes them; cut: the
    process died mid-line."""
    lines = []
    for action in actions:
        lines += [_begin('random', action), END]
    if cut:
        lines.append('{"event": "begin", "sweep": "ran')
    _write(os.path.join(folder, 'random-%d.jsonl' % n), lines)
    _write(
        os.path.join(folder, 'random-%d.log' % n),
        [
            '[Thread debugging using libthread_db enabled]',
            '21:25:30 [0] seed 562712145, display %s' % display,
        ],
    )


def _sweep_folder(folder, results=True):
    """A sweep platform's results folder: two sweeps, one restart, a
    setup problem outside a case, and two failures (one known)."""
    os.makedirs(folder)
    _write(
        os.path.join(folder, 'search-0.jsonl'),
        [_begin('search', 'empty'), END, _begin('search', 'one space')],
    )
    _write(
        os.path.join(folder, 'search-1.jsonl'),
        [
            _begin('setup', OUTSIDE_CASE),
            json.dumps({'event': 'problem', 'kind': 'critical', 'signature': '', 'detail': ''}),
            _begin('search', 'two spaces'),
            END,
        ],
    )
    _write(
        os.path.join(folder, 'files-0.jsonl'),
        [_begin('file-xlf', 'external entity'), END, _begin('file-xlf', 'entity expansion'), END],
    )
    _write(os.path.join(folder, 'search-skip.json'), ['[]'])
    _random(folder, 0, ['navigate', 'edit_target', 'navigate', 'edit_quit'])
    _random(folder, 1, ['undo', 'search'], cut=True)
    _write(os.path.join(folder, 'random-actions.log'), ['21:25:30 [0] navigate'])
    if results:
        problem = {
            'kind': 'save-unreadable',
            'signature': 'XMLSyntaxError',
            'detail': "Entity 'e' not defined",
        }
        with open(os.path.join(folder, 'results.json'), 'w', encoding='utf-8') as f:
            json.dump(
                [
                    {'sweep': 'search', 'case': 'empty', 'problems': [], 'elapsed': 0.2},
                    {
                        'sweep': 'file-xlf',
                        'case': 'external entity',
                        'problems': [problem],
                        'elapsed': 0.3,
                    },
                    {
                        'sweep': 'file-xlf',
                        'case': 'entity expansion',
                        'problems': [problem],
                        'elapsed': 0.7,
                    },
                ],
                f,
            )


def _artifacts(tmp_path, windows=True):
    """One run's downloaded artifacts: macOS nests its results in
    fuzz-results/ beside crash-reports/; Wayland runs the random part only;
    Windows was cancelled before results.json, or is missing."""
    root = tmp_path / 'artifacts'
    _sweep_folder(str(root / 'fuzz-results-linux'))
    _sweep_folder(str(root / 'fuzz-results-fedora'))
    _sweep_folder(str(root / 'fuzz-results-macos' / 'fuzz-results'))
    os.makedirs(str(root / 'fuzz-results-macos' / 'crash-reports'))
    wayland = str(root / 'fuzz-results-wayland')
    os.makedirs(wayland)
    _random(wayland, 0, ['edit_quit'], display='GdkWaylandDisplay')
    _random(wayland, 1, ['switch_theme', 'edit_quit'], display='GdkWaylandDisplay')
    with open(os.path.join(wayland, 'results.json'), 'w', encoding='utf-8') as f:
        json.dump([], f)
    if windows:
        _sweep_folder(str(root / 'fuzz-results-windows'), results=False)
    return str(root)


def _run(run_id, date, event='schedule', commit='c0ffee'):
    return {
        'run_id': run_id,
        'run_number': run_id % 1000,
        'run_attempt': 1,
        'event': event,
        'ref': 'main',
        'commit': commit,
        'date': date,
        'duration_seconds': 600,
    }


def test_reads_a_sweep_platform(tmp_path):
    record = coverage_totals.make_record(
        _artifacts(tmp_path), _run(1, '2026-12-04T04:00:00Z'), JOBS, KNOWN
    )
    linux = record['platforms']['linux']
    assert linux['job'] == 'success'
    assert linux['display'] == 'GdkX11Display'
    assert linux['processes'] == 2
    assert linux['actions'] == {
        'edit_quit': 1,
        'edit_target': 1,
        'navigate': 2,
        'search': 1,
        'undo': 1,
    }
    assert linux['random_actions'] == 6
    # The case the process died in counts; the setup problem doesn't.
    assert (linux['sweeps'], linux['sweep_cases']) == (2, 5)
    assert (linux['new'], linux['known'], linux['stale']) == (1, 1, 0)
    assert record['platforms']['macos'] == dict(linux, job='success')
    assert record['platforms']['fedora'] == dict(linux, job='failure')


def test_reads_the_random_part_only(tmp_path):
    record = coverage_totals.make_record(
        _artifacts(tmp_path), _run(1, '2026-12-04T04:00:00Z'), JOBS, KNOWN
    )
    wayland = record['platforms']['wayland']
    assert wayland['display'] == 'GdkWaylandDisplay'
    assert (wayland['processes'], wayland['random_actions'], wayland['sweep_cases']) == (2, 3, 0)
    assert wayland['actions'] == {'edit_quit': 2, 'switch_theme': 1}
    assert (wayland['new'], wayland['known']) == (0, 0)


def test_results_cut_short(tmp_path):
    artifacts = _artifacts(tmp_path)
    with open(
        os.path.join(artifacts, 'fuzz-results-linux', 'results.json'), 'w', encoding='utf-8'
    ) as f:
        f.write('[{"sweep": "search", "ca')
    record = coverage_totals.make_record(artifacts, _run(1, '2026-12-04T04:00:00Z'), JOBS, KNOWN)
    assert record['platforms']['linux']['new'] is None
    assert record['platforms']['linux']['sweep_cases'] == 5


def test_unfinished_platform_counts_what_ran(tmp_path):
    record = coverage_totals.make_record(
        _artifacts(tmp_path), _run(1, '2026-12-04T04:00:00Z'), JOBS, KNOWN
    )
    windows = record['platforms']['windows']
    assert windows['job'] == 'cancelled'
    assert (windows['random_actions'], windows['sweep_cases']) == (6, 5)
    assert windows['new'] is None


def test_missing_platform(tmp_path):
    jobs = dict(JOBS, **{'fuzz-windows': {'result': 'failure'}})
    record = coverage_totals.make_record(
        _artifacts(tmp_path, windows=False), _run(1, '2026-12-04T04:00:00Z'), jobs, KNOWN
    )
    assert record['platforms']['windows'] == {'job': 'failure', 'artifact': False}
    totals = coverage_totals.totals([record])
    assert totals['windows']['missing'] == 1
    assert totals['windows']['runs'] == 0
    assert '| Windows | 0 | 1 |' in coverage_totals.summary(
        [record], coverage_totals.parse_date('2026-12-05')
    )


def test_append_and_replace_a_rerun(tmp_path):
    path = str(tmp_path / 'fuzz-coverage.jsonl')
    artifacts = _artifacts(tmp_path)
    for run_id in (1, 2):
        record = coverage_totals.make_record(
            artifacts, _run(run_id, '2026-12-0%dT04:00:00Z' % run_id), JOBS, KNOWN
        )
        coverage_totals.save(path, coverage_totals.add(coverage_totals.load(path), record))
    assert [r['run_id'] for r in coverage_totals.load(path)] == [1, 2]

    # Rerunning run 1's failed jobs: its other platforms keep their results.
    rerun = dict(_run(1, '2026-12-01T06:00:00Z'), run_attempt=2)
    rerun['platforms'] = {
        p: {'job': 'skipped', 'artifact': False} for p in ('linux', 'wayland', 'macos')
    }
    rerun['platforms']['windows'] = dict(record['platforms']['linux'], job='success')
    coverage_totals.save(path, coverage_totals.add(coverage_totals.load(path), rerun))
    records = coverage_totals.load(path)
    assert [(r['run_id'], r['run_attempt']) for r in records] == [(2, 1), (1, 2)]
    assert records[1]['platforms']['linux']['artifact']
    assert records[1]['platforms']['windows']['new'] == 1
    with open(path, encoding='utf-8') as f:
        assert len(f.read().splitlines()) == 2


def _record(run_id, date, quits, event='schedule', commit='c0ffee', new=0):
    platforms = {
        p: {
            'job': 'success',
            'artifact': True,
            'processes': quits,
            'random_actions': 10 * quits,
            'actions': {'edit_quit': quits, 'navigate': 9 * quits},
            'sweeps': 0,
            'sweep_cases': 0,
            'new': new,
            'known': 0,
            'stale': 0,
        }
        for p in ('linux', 'wayland', 'macos', 'windows', 'fedora')
    }
    return dict(_run(run_id, date, event, commit), platforms=platforms)


RECORDS = [
    _record(1, '2026-10-20T04:00:00Z', 100, commit='old'),
    _record(2, '2026-11-20T04:00:00Z', 10, new=1),
    _record(3, '2026-12-01T04:00:00Z', 5, event='workflow_dispatch', commit='fix'),
    _record(4, '2026-12-04T04:00:00Z', 3, commit='after-fix'),
]
NOW = coverage_totals.parse_date('2026-12-05T05:00:00Z')


def test_dates_are_utc():
    assert coverage_totals.parse_date('2026-12-05T05:00:00+02:00') == coverage_totals.parse_date(
        '2026-12-05T03:00Z'
    )
    assert coverage_totals.parse_date('2026-12-05T05:00:00+02:00').tzinfo == datetime.UTC


def test_days_back_counts_calendar_days():
    assert coverage_totals.days_back(NOW, 7) == coverage_totals.parse_date('2026-11-29')
    assert coverage_totals.days_back(NOW, 1) == coverage_totals.parse_date('2026-12-05')


def test_rolling_totals():
    week = coverage_totals.select(RECORDS, since=coverage_totals.days_back(NOW, 7))
    assert [r['run_id'] for r in week] == [3, 4]
    totals = coverage_totals.totals(week)
    assert totals['wayland']['actions']['edit_quit'] == 8
    assert totals['wayland']['runs'] == 2
    month = coverage_totals.totals(
        coverage_totals.select(RECORDS, since=coverage_totals.days_back(NOW, 30))
    )
    assert month['linux']['random_actions'] == 180
    assert month['linux']['new'] == 1


def test_filters_by_event_and_commit():
    scheduled = coverage_totals.select(RECORDS, event='schedule')
    assert [r['run_id'] for r in scheduled] == [1, 2, 4]
    descendants = {'fix', 'after-fix'}
    since_fix = coverage_totals.select(
        RECORDS, since_commit='fix', ancestor=lambda c, of: of in descendants
    )
    assert [r['run_id'] for r in since_fix] == [3, 4]


def test_summary():
    text = coverage_totals.summary(
        RECORDS,
        NOW,
        since=coverage_totals.parse_date('2026-11-01'),
        since_commit='fix',
        ancestor=lambda c, of: of in {'fix', 'after-fix'},
    )
    week = text.split('### Last 7 days')[1].split('###')[0]
    assert '400 random actions, 40 quits (8 on Wayland), 0 sweep cases, 0 new failures.' in week
    assert 'Runs: 2 (1 schedule, 1 workflow_dispatch).' in week
    assert '| Linux (Wayland) | 2 | 0 | 8 | 80 | 8 | 0 | 0 | 0 | 0 |' in week
    assert '| Fedora (X11, AT-SPI client) | 2 | 0 | 8 | 80 | 8 | 0 | 0 | 0 | 0 |' in week
    assert '| edit_quit | 8 | 8 | 8 | 8 | 8 |' in week
    assert '### Since 2026-11-01' in text
    assert '### Since fix' in text
    assert 'Unfinished' not in text


def test_summary_of_an_empty_period():
    text = coverage_totals.summary([], NOW, days=(7,))
    assert 'No runs recorded.' in text


def test_record_command(tmp_path):
    path = str(tmp_path / 'record.jsonl')
    artifacts = _artifacts(tmp_path)
    args = [
        'record',
        '--artifacts',
        artifacts,
        '--record',
        path,
        '--jobs',
        json.dumps(JOBS),
        '--run-id',
        '7',
        '--run-number',
        '3',
        '--run-attempt',
        '1',
        '--event',
        'schedule',
        '--ref',
        'main',
        '--commit',
        'abc',
        '--date',
        '2026-12-05T03:00:00Z',
        '--duration-seconds',
        '600',
    ]
    assert coverage_totals.main(args) == 0
    (record,) = coverage_totals.load(path)
    assert (record['run_id'], record['event'], record['date']) == (
        7,
        'schedule',
        '2026-12-05T03:00:00Z',
    )
    assert record['platforms']['wayland']['processes'] == 2
