#!/usr/bin/env python
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import parse_qs, urlsplit

from virtaal.common.platform import Platform
from virtaal.support.bug_report import REPO_URL, build_bug_report_url


def _fields(url):
    split = urlsplit(url)
    assert split.geturl().startswith(REPO_URL + "/issues/new?")
    return {k: v[0] for k, v in parse_qs(split.query).items()}


def test_windows_installer():
    plat = Platform(os_name='nt', frozen=True)
    fields = _fields(build_bug_report_url(plat=plat))
    assert fields['template'] == 'bug_report.yml'
    assert fields['os'] == 'Windows'
    assert fields['install-method'] == 'Windows installer'


def test_source_checkout_leaves_install_method_unset():
    # install_method() itself is Platform's own responsibility and
    # tested there (test_platform.py) - this just confirms a None is
    # left out of the URL rather than showing up as "install-
    # method=None".
    plat = Platform(frozen=False, environ={})
    fields = _fields(build_bug_report_url(plat=plat))
    assert 'install-method' not in fields


def test_version_uses_version_string():
    from virtaal import __version__

    fields = _fields(build_bug_report_url(plat=Platform()))
    assert fields['version'] == __version__.version_string()


def test_extra_fields_override_builtin():
    fields = _fields(
        build_bug_report_url(extra_fields={'logs': 'Traceback...', 'os': 'Other'}, plat=Platform())
    )
    assert fields['logs'] == 'Traceback...'
    assert fields['os'] == 'Other'


def test_template_version_placeholder_is_the_newest_release():
    # The newest release, not main's development version: reports come
    # from released builds. 5e7cca9 is no real commit, so a report that
    # copied the placeholder stands out.
    root = os.path.join(os.path.dirname(__file__), os.pardir, os.pardir)
    template = os.path.join(root, '.github', 'ISSUE_TEMPLATE', 'bug_report.yml')
    metainfo = os.path.join(
        root, 'share', 'metainfo', 'io.github.translate.Virtaal.metainfo.xml.in'
    )
    with open(template, encoding='utf-8') as f:
        placeholder = re.search(r'id: version\n(?:.*\n)*?\s+placeholder: (.*)', f.read()).group(1)
    # 1.0.0~rc1 is the tag v1.0.0-rc1.
    newest = ET.parse(metainfo).find('releases/release').get('version').replace('~', '-')
    assert placeholder == "%s (5e7cca9)" % newest
