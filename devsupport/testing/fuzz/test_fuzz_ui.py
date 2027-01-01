#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import json
import sys
import types
from pathlib import Path

import fuzz_ui
import record


def _events(path, *events):
    with open(path, 'w', encoding='utf-8') as f:
        for event in events:
            f.write(json.dumps(event) + '\n')
    return str(path)


def _marker(**event):
    return record.STDERR_MARKER + json.dumps(event)


def test_glib_criticals_on_stderr_go_to_the_running_case(tmp_path):
    path = _events(
        tmp_path / 'r.jsonl',
        {'event': 'begin', 'sweep': 'source', 'case': 'a'},
        {'event': 'end', 'elapsed': 0.1},
        {'event': 'begin', 'sweep': 'source', 'case': 'b'},
        {'event': 'end', 'elapsed': 0.1},
        {'event': 'done'},
    )
    stderr = '\n'.join(
        [
            _marker(event='begin', sweep='source', case='a'),
            _marker(event='end'),
            _marker(event='begin', sweep='source', case='b'),
            "(sweep.py:12): Pango-CRITICAL **: 13:47:35.778: pango_layout_get_cursor_pos: assertion 'x' failed",
            _marker(event='end'),
            _marker(event='done'),
        ]
    )
    cases, finished, _ = fuzz_ui.parse_child(path, stderr)
    assert finished
    assert cases[0]['problems'] == []
    assert cases[1]['problems'][0]['kind'] == 'critical'
    assert (
        cases[1]['problems'][0]['signature']
        == "Pango: pango_layout_get_cursor_pos: assertion 'x' failed"
    )


def test_glib_warning_between_cases_is_outside_a_case(tmp_path):
    path = _events(
        tmp_path / 'r.jsonl',
        {'event': 'begin', 'sweep': 's', 'case': 'a'},
        {'event': 'end', 'elapsed': 0},
    )
    cases, finished, _ = fuzz_ui.parse_child(path, '(x:1): Gtk-WARNING **: 10:00:00.000: odd\n')
    assert not finished
    assert cases[-1]['case'] == record.OUTSIDE_CASE
    assert cases[-1]['problems'][0]['kind'] == 'glib-warning'


def test_a_case_without_an_end_is_unfinished(tmp_path):
    path = _events(tmp_path / 'r.jsonl', {'event': 'begin', 'sweep': 's', 'case': 'a'})
    cases, finished, _ = fuzz_ui.parse_child(path, '')
    assert cases[0]['elapsed'] is None and not finished


def _cut(path, line):
    with open(path, 'a', encoding='utf-8') as f:
        f.write(line)


def test_a_line_cut_short_ends_the_childs_results(tmp_path):
    path = _events(
        tmp_path / 'r.jsonl',
        {'event': 'begin', 'sweep': 's', 'case': 'a'},
        {'event': 'end', 'elapsed': 0.1},
        {'event': 'begin', 'sweep': 's', 'case': 'b'},
    )
    _cut(path, '{"event": "problem", "kind": "exce')

    cases, finished, _ = fuzz_ui.parse_child(path, '')

    assert [(c['case'], c['elapsed'], c['problems']) for c in cases] == [
        ('a', 0.1, []),
        ('b', None, []),
    ]
    assert not finished


def test_a_marker_cut_short_on_stderr_is_skipped(tmp_path):
    path = _events(tmp_path / 'r.jsonl', {'event': 'begin', 'sweep': 's', 'case': 'a'})
    stderr = '\n'.join(
        [
            _marker(event='begin', sweep='s', case='a'),
            '(x:1): Gtk-WARNING **: 10:00:00.000: odd',
            record.STDERR_MARKER + '{"event": "en',
        ]
    )

    cases, _, _ = fuzz_ui.parse_child(path, stderr)

    assert [c['kind'] for c in cases[0]['problems']] == ['glib-warning']


def test_a_child_killed_mid_write_is_a_crash_in_its_case(tmp_path, monkeypatch):
    # The section goes on in a new child after the case the first died in.
    begin = {'event': 'begin', 'sweep': 'search'}
    end = {'event': 'end', 'elapsed': 0.1}

    def run_child(args, env, outdir, name, debugger, limit):
        path = tmp_path / (name + '.jsonl')
        if name.endswith('-0'):
            _events(path, dict(begin, case='a'), end, dict(begin, case='b'))
            _cut(path, '{"event": "prob')
        else:
            _events(path, dict(begin, case='c'), end, {'event': 'done'})
        return fuzz_ui.parse_child(str(path), 'Fatal Python error: Segmentation fault')

    monkeypatch.setattr(fuzz_ui, 'run_child', run_child)
    monkeypatch.setattr(fuzz_ui, 'KNOWN_BUGS', [])

    cases = fuzz_ui.run_section('search', {}, str(tmp_path), None, 'linux')

    assert [(c['case'], [p['kind'] for p in c['problems']]) for c in cases] == [
        ('a', []),
        ('b', ['crash']),
        ('c', []),
    ]


def test_died_in_tells_a_timeout_from_a_crash():
    begun = _marker(event='begin', sweep='s', case='a')
    assert fuzz_ui.died_in([], begun + '\nTimeout (0:01:00)!\nThread 0x1')['kind'] == 'timeout'
    assert (
        fuzz_ui.died_in([], begun + '\nFatal Python error: Segmentation fault')['kind'] == 'crash'
    )
    # The innermost Virtaal function, even with a debugger's output after the dump.
    dump = (
        '\nTimeout (0:01:00)!\nThread 0x1 (most recent call first):\n'
        '  File "/w/virtaal/virtaal/modes/searchmode.py", line 483 in _highlight_textbox_matches\n'
        '  File "/w/virtaal/virtaal/modes/searchmode.py", line 288 in update_search\n'
        '  File "/w/virtaal/devsupport/testing/fuzz/fuzz_ui.py", line 382 in _act_search\n'
    )
    problem = fuzz_ui.died_in([], begun + dump + 'x' * 5000)
    assert problem['signature'] == '_highlight_textbox_matches'
    assert 'update_search' in problem['detail']
    # A timeout dump from an earlier, finished case doesn't count.
    assert fuzz_ui.died_in([], 'Timeout (0:01:00)!\n' + begun + '\nSegfault')['kind'] == 'crash'


def _traceback_through(filename):
    code = compile('def translate_unit():\n    raise ValueError("x")\n', filename, 'exec')
    namespace = {}
    exec(code, namespace)
    try:
        namespace['translate_unit']()
    except ValueError:
        return sys.exc_info()


def test_signature_names_the_innermost_virtaal_function():
    exc_type, _, tb = _traceback_through('/src/virtaal/support/tmdb.py')
    assert record.exception_signature(exc_type, tb) == 'ValueError translate_unit'


def test_signature_skips_harness_frames_but_not_virtaal_reached_through_them():
    exc_type, _, tb = _traceback_through(
        '/src/devsupport/testing/fuzz/../../../virtaal/support/tmdb.py'
    )
    assert record.exception_signature(exc_type, tb) == 'ValueError translate_unit'
    exc_type, _, tb = _traceback_through('/src/devsupport/testing/fuzz/sweep.py')
    assert record.exception_signature(exc_type, tb) == 'ValueError '


def test_offline_environment(tmp_path):
    env = fuzz_ui.child_env(str(tmp_path))
    assert env['HOME'] == str(tmp_path)
    assert env['https_proxy'].startswith('http://127.0.0.1')
    assert '127.0.0.1' in env['no_proxy']


def test_accessibility_bridge_stays_on_only_under_run_a11y(tmp_path, monkeypatch):
    monkeypatch.delenv('FUZZ_ACCESSIBILITY', raising=False)
    monkeypatch.delenv('NO_AT_BRIDGE', raising=False)
    assert fuzz_ui.child_env(str(tmp_path))['NO_AT_BRIDGE'] == '1'
    monkeypatch.setenv('FUZZ_ACCESSIBILITY', '1')
    assert 'NO_AT_BRIDGE' not in fuzz_ui.child_env(str(tmp_path))


def test_prepared_config_turns_off_network_plugins(tmp_path, monkeypatch):
    monkeypatch.setattr(fuzz_ui, 'sys', types.SimpleNamespace(platform='linux'))
    home = fuzz_ui.prepare_home(str(tmp_path))
    plugins = Path(fuzz_ui.config_dir(home) + '/plugins.ini').read_text(encoding='utf-8')
    assert 'amagama' in plugins and 'thesaurus' in plugins and 'pontoon' in plugins


def test_virtaal_paths_exclude_other_packages_in_a_checkout_virtualenv():
    assert record.is_virtaal_path('/home/runner/work/virtaal/virtaal/virtaal/views/unitview.py')
    assert record.is_virtaal_path('/opt/py/lib/python3.14/site-packages/virtaal/views/unitview.py')
    assert record.is_virtaal_path('D:\\a\\virtaal\\virtaal\\virtaal\\modes\\searchmode.py')
    assert not record.is_virtaal_path(
        '/Users/runner/work/virtaal/virtaal/.venv/lib/python3.14/site-packages/translate/storage/lisa.py'
    )
    assert not record.is_virtaal_path('/src/devsupport/testing/fuzz/sweep.py')
    assert not record.is_virtaal_path('/usr/lib/python3/dist-packages/translate/storage/lisa.py')


def _random_runs(monkeypatch, tmp_path, outcomes, duration_seconds=None):
    runs = []
    clock = [0]

    def run_child(args, env, outdir, name, debugger, limit):
        case, finished = outcomes[len(runs)]
        runs.append(args)
        clock[0] += 100
        cases = [{'sweep': 'random', 'case': record.OUTSIDE_CASE, 'problems': [], 'elapsed': 0}]
        if case:
            cases.insert(
                0,
                {
                    'sweep': 'random',
                    'case': case,
                    'problems': [],
                    'elapsed': 0.1 if finished else None,
                },
            )
        return cases, finished, ''

    monkeypatch.setattr(fuzz_ui, 'run_child', run_child)
    monkeypatch.setattr(fuzz_ui.time, 'monotonic', lambda: clock[0])
    args = types.SimpleNamespace(
        seed=7, log='actions.log', duration_seconds=duration_seconds, iterations=10
    )
    found = fuzz_ui.run_random(args, {}, str(tmp_path), None)
    return runs, found


def _option(args, name):
    return args[args.index(name) + 1]


def test_random_part_goes_on_in_a_new_process_after_a_quit(monkeypatch, tmp_path):
    runs, _ = _random_runs(
        monkeypatch, tmp_path, [('edit_quit', True), ('edit_quit', True), ('navigate', True)]
    )
    assert [_option(args, '--seed') for args in runs] == ['7', '8', '9']
    assert [_option(args, '--iterations') for args in runs] == ['10', '9', '8']


def test_random_part_goes_on_with_the_time_left(monkeypatch, tmp_path):
    runs, _ = _random_runs(monkeypatch, tmp_path, [('edit_quit', True)] * 3, duration_seconds=250)
    assert [_option(args, '--duration-seconds') for args in runs] == ['250', '150', '50']


def test_random_part_goes_on_after_a_crash(monkeypatch, tmp_path):
    runs, found = _random_runs(monkeypatch, tmp_path, [('navigate', False), ('navigate', True)])
    assert len(runs) == 2
    assert [(c['case'], [p['kind'] for p in c['problems']]) for c in found] == [
        ('navigate', ['crash'])
    ]


def test_random_part_stops_after_a_crash_before_the_first_action(monkeypatch, tmp_path):
    runs, _ = _random_runs(monkeypatch, tmp_path, [(None, False)])
    assert len(runs) == 1
