#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import pytest

from virtaal import __version__
from virtaal.common.docs import docs_url

DOCS = 'https://docs.translatehouse.org/projects/virtaal/en/'


@pytest.mark.parametrize(
    'ver,version',
    [
        ('1.1.0', '1.1.x'),
        ('1.0.1', '1.0.x'),
        ('10.12.3', '10.12.x'),
        ('1.1.0-dev0', 'latest'),
        ('1.1.0-alpha1', 'latest'),
        ('1.1.0-beta2', 'latest'),
        ('1.1.0-rc1', 'latest'),
    ],
)
def test_docs_url_follows_the_build(monkeypatch, ver, version):
    monkeypatch.setattr(__version__, 'ver', ver)

    assert docs_url('using_virtaal.html') == DOCS + version + '/using_virtaal.html'


def test_docs_url_without_a_page_is_the_front_page(monkeypatch):
    monkeypatch.setattr(__version__, 'ver', '1.0.1')

    assert docs_url() == DOCS + '1.0.x/'
