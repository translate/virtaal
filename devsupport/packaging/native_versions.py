#!/usr/bin/env python3
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Read native-versions.toml, or compare its pins with upstream.

native_versions.py get NAME KEY     print a pin's value
native_versions.py report BODY      write BODY, a Markdown list of the
                                    pins behind upstream; print
                                    behind=N for $GITHUB_OUTPUT"""

import importlib.util
import json
import os
import re
import sys
import tomllib
import urllib.request
from pathlib import Path

PINS = Path(__file__).resolve().parent / 'native-versions.toml'
TOOL_PINS = Path(__file__).resolve().parent.parent / 'check_tool_pins_sync.py'
VERSION = re.compile(r'v?(\d+(?:\.\d+)*)')
TIMEOUT = 60


def tool_version(tool):
    """uv's or ruff's version, from its pre-commit hook:
    check_tool_pins_sync.py keeps its other pins equal to it."""
    spec = importlib.util.spec_from_file_location('check_tool_pins_sync', TOOL_PINS)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return {'uv': module.uv_pins, 'ruff': module.ruff_pins}[tool]()[0][1]


def load(path=PINS, tool_version=tool_version):
    with open(path, 'rb') as f:
        pins = tomllib.load(f)
    for name, pin in pins.items():
        if isinstance(pin, dict) and pin.get('version-from') == 'tool-pins':
            pin['version'] = tool_version(name)
        if not isinstance(pin, dict) or not isinstance(pin.get('version'), str):
            raise ValueError('%s: no version' % name)
        if version_key(pin['version']) is None:
            raise ValueError('%s: version %r is not numbers and dots' % (name, pin['version']))
        kind = pin.get('upstream', '').partition(':')[0]
        if kind not in LOOKUPS and not (kind == 'sourceforge' and 'held' in pin):
            raise ValueError('%s: unknown upstream %r' % (name, pin.get('upstream')))
    return pins


def get(pins, name, key):
    value = pins.get(name, {}).get(key)
    if not isinstance(value, str):
        sys.exit('native-versions.toml has no string %s.%s' % (name, key))
    return value


def version_key(version):
    """A version's numbers, for comparing; None for anything else (a
    "continuous" build, a prerelease suffix)."""
    match = VERSION.fullmatch(version)
    return tuple(int(n) for n in match.group(1).split('.')) if match else None


def newest(versions):
    numbered = [(version_key(v), VERSION.fullmatch(v).group(1)) for v in versions if version_key(v)]
    return max(numbered)[1] if numbered else None


def _get_json(url, token=None):
    request = urllib.request.Request(url, headers={'User-Agent': 'virtaal-native-versions'})
    if token:
        request.add_header('Authorization', 'Bearer ' + token)
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.load(response)


def tag_version(tag):
    """A release tag as a version: expat tags 2.11.0 as R_2_11_0."""
    match = re.fullmatch(r'R_(\d+(?:_\d+)*)', tag)
    return match.group(1).replace('_', '.') if match else tag


def latest_github(repo, get_json=_get_json):
    """The newest versioned release, skipping drafts, prereleases and
    "continuous" builds."""
    token = os.environ.get('GH_TOKEN') or os.environ.get('GITHUB_TOKEN')
    releases = get_json('https://api.github.com/repos/%s/releases?per_page=50' % repo, token)
    return newest(
        tag_version(r['tag_name']) for r in releases if not r['draft'] and not r['prerelease']
    )


def latest_gnome(module, get_json=_get_json):
    cache = get_json('https://download.gnome.org/sources/%s/cache.json' % module)
    return newest(cache[2][module])


LOOKUPS = {'github': latest_github, 'gnome': latest_gnome}


def compare(pins, lookups=LOOKUPS):
    """(behind, held): behind lists (name, pinned, latest, note); held
    lists (name, pinned, reason). Held pins aren't looked up."""
    behind, held = [], []
    for name, pin in pins.items():
        if 'held' in pin:
            held.append((name, pin['version'], pin['held']))
            continue
        kind, _, where = pin['upstream'].partition(':')
        latest = lookups[kind](where)
        if latest is None:
            raise ValueError('%s: no release found at %s' % (name, pin['upstream']))
        if version_key(latest) > version_key(pin['version']):
            behind.append((name, pin['version'], latest, pin.get('note')))
    return behind, held


def report(behind, held, run_url=None):
    lines = [
        "These pins are behind their upstream's latest release"
        ' (devsupport/packaging/native-versions.toml):',
        '',
        '| Pin | Pinned | Latest |',
        '| --- | --- | --- |',
    ]
    lines += ['| %s | %s | %s |' % row[:3] for row in behind]
    notes = ['- %s: %s' % (row[0], row[3]) for row in behind if row[3]]
    if notes:
        lines += [''] + notes
    if held:
        lines += ['', 'Held:', '']
        lines += ['- %s %s: %s' % row for row in held]
    if run_url:
        lines += ['', 'From %s.' % run_url]
    return '\n'.join(lines) + '\n'


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    if len(args) == 3 and args[0] == 'get':
        print(get(load(), args[1], args[2]))
    elif len(args) == 2 and args[0] == 'report':
        behind, held = compare(load())
        run_url = None
        if os.environ.get('GITHUB_RUN_ID'):
            run_url = '%s/%s/actions/runs/%s' % (
                os.environ['GITHUB_SERVER_URL'],
                os.environ['GITHUB_REPOSITORY'],
                os.environ['GITHUB_RUN_ID'],
            )
        Path(args[1]).write_text(report(behind, held, run_url), encoding='utf-8')
        print('behind=%d' % len(behind))
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
