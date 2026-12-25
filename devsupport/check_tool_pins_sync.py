#!/usr/bin/env python3
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Check that tools pinned in more than one place are pinned to one version:

- ruff: the ruff-pre-commit hook, pyproject.toml's lint group and uv.lock.
- uv: the uv-pre-commit hook, every setup-uv in .github and Read the
  Docs' asdf install.

Dependabot bumps the hooks and pyproject.toml in separate PRs, and the
other uv pins not at all. YAML is read with
regexes, as in check_flatpak_deps_sync.py, to need no PyYAML."""

import re
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PRE_COMMIT = REPO_ROOT / '.pre-commit-config.yaml'
PYPROJECT = REPO_ROOT / 'pyproject.toml'
UV_LOCK = REPO_ROOT / 'uv.lock'
READTHEDOCS = REPO_ROOT / '.readthedocs.yaml'
GITHUB = REPO_ROOT / '.github'


def hook_rev(text, repo):
    """The rev of a .pre-commit-config.yaml repo, without a leading v."""
    match = re.search(
        r'^\s*-\s*repo:\s*%s\s*\n\s*rev:\s*["\']?v?([^\s"\']+)' % re.escape(repo),
        text,
        re.MULTILINE,
    )
    if not match:
        raise ValueError('no rev for %s in %s' % (repo, PRE_COMMIT.name))
    return match.group(1)


def group_pin(text, group, name):
    """The == version of a package in a pyproject.toml dependency group."""
    for requirement in tomllib.loads(text).get('dependency-groups', {}).get(group, []):
        match = re.fullmatch(r'\s*%s\s*==\s*(\S+)\s*' % re.escape(name), requirement)
        if match:
            return match.group(1)
    raise ValueError('no %s== pin in the %s dependency group' % (name, group))


def locked_version(text, name):
    versions = {p['version'] for p in tomllib.loads(text).get('package', []) if p['name'] == name}
    if len(versions) != 1:
        raise ValueError('expected one %s version in uv.lock, found %s' % (name, sorted(versions)))
    return versions.pop()


def setup_uv_versions(text):
    """The version: input of each setup-uv step, None where it has none."""
    versions = []
    lines = text.splitlines()
    for i, line in enumerate(lines):
        uses = re.match(r'^(\s*)(?:-\s*)?uses:\s*astral-sh/setup-uv@', line)
        if not uses:
            continue
        indent = len(uses.group(1))
        version = None
        for following in lines[i + 1 :]:
            stripped = following.lstrip()
            if (
                stripped
                and not stripped.startswith('#')
                and len(following) - len(stripped) <= indent
            ):
                break
            match = re.match(r'^\s*version:\s*["\']?([^\s"\']+)', following)
            if match:
                version = match.group(1)
                break
        versions.append(version)
    return versions


def asdf_uv_versions(text):
    return re.findall(r'asdf\s+(?:install|global)\s+uv\s+(\S+)', text)


def ruff_pins():
    """[(place, version)] for each ruff pin."""
    return [
        (
            PRE_COMMIT.name,
            hook_rev(
                PRE_COMMIT.read_text(encoding='utf-8'),
                'https://github.com/astral-sh/ruff-pre-commit',
            ),
        ),
        (PYPROJECT.name, group_pin(PYPROJECT.read_text(encoding='utf-8'), 'lint', 'ruff')),
        (UV_LOCK.name, locked_version(UV_LOCK.read_text(encoding='utf-8'), 'ruff')),
    ]


def uv_pins():
    """[(place, version)] for each uv pin; None for an unpinned setup-uv."""
    pins = [
        (
            PRE_COMMIT.name,
            hook_rev(
                PRE_COMMIT.read_text(encoding='utf-8'), 'https://github.com/astral-sh/uv-pre-commit'
            ),
        )
    ]
    for path in sorted(GITHUB.rglob('*.y*ml')):
        place = path.relative_to(REPO_ROOT).as_posix()
        pins += [(place, v) for v in setup_uv_versions(path.read_text(encoding='utf-8'))]
    pins += [
        (READTHEDOCS.name, v) for v in asdf_uv_versions(READTHEDOCS.read_text(encoding='utf-8'))
    ]
    return pins


def report(tool, pins):
    """Print, and return 1 for, a tool whose pins differ or are missing."""
    versions = {version for _, version in pins}
    if len(versions) == 1 and None not in versions:
        return 0
    print('%s is pinned to different versions:' % tool)
    places = {}
    for place, version in pins:
        counts = places.setdefault(version or 'unpinned', {})
        counts[place] = counts.get(place, 0) + 1
    for version, counts in places.items():
        print(
            ' - %s: %s'
            % (
                version,
                ', '.join(p if n == 1 else '%s (%d)' % (p, n) for p, n in counts.items()),
            )
        )
    return 1


def main():
    failures = report('ruff', ruff_pins()) + report('uv', uv_pins())
    if failures:
        print()
        print('Move every pin of a tool to one version.')
        return 1
    print('ruff and uv are each pinned to one version everywhere.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
