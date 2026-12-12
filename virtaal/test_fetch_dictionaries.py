#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import hashlib
import http.client
import importlib.util
import os
import re

import pytest

PACKAGING_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devsupport", "packaging"
)


def _fetch_dictionaries():
    spec = importlib.util.spec_from_file_location(
        "fetch_dictionaries", os.path.join(PACKAGING_DIR, "fetch_dictionaries.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pinned(module, name, content=b"x"):
    """Repins name's files to content, as if that were what's upstream."""
    digest = hashlib.sha256(content).hexdigest()
    module.DICTIONARIES[name] = {source: digest for source in module.DICTIONARIES[name]}


def test_fetches_the_pinned_files(tmp_path):
    module = _fetch_dictionaries()
    _pinned(module, "en_GB")
    urls = []

    paths = module.fetch(str(tmp_path), ["en_GB"], get=lambda url: urls.append(url) or b"x")

    assert sorted(os.path.basename(p) for p in paths) == [
        "README_en_GB.txt",
        "en_GB.aff",
        "en_GB.dic",
    ]
    assert all(url.startswith(module.RAW) for url in urls) and len(urls) == 3
    assert (tmp_path / "en_GB.dic").read_bytes() == b"x"


def test_keeps_files_already_fetched(tmp_path):
    module = _fetch_dictionaries()
    _pinned(module, "en_US")
    module.fetch(str(tmp_path), ["en_US"], get=lambda url: b"x")

    def offline(url):
        raise AssertionError("fetched %s again" % url)

    module.fetch(str(tmp_path), ["en_US"], get=offline)


def test_refuses_a_changed_file(tmp_path):
    module = _fetch_dictionaries()
    _pinned(module, "en_US")

    with pytest.raises(SystemExit):
        module.fetch(str(tmp_path), ["en_US"], get=lambda url: b"changed")


def test_pins_a_commit_not_a_branch():
    module = _fetch_dictionaries()
    assert re.fullmatch('[0-9a-f]{40}', module.COMMIT)
    assert (
        module.RAW
        == 'https://raw.githubusercontent.com/LibreOffice/dictionaries/%s/' % module.COMMIT
    )


class _Response:
    def __init__(self, read):
        self.read = read

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _cut_off():
    raise http.client.IncompleteRead(b"partial", 100)


def _urlopen(reads, opened):
    def urlopen(url, timeout):
        opened.append(url)
        return _Response(reads.pop(0))

    return urlopen


def test_retries_a_download_cut_off_mid_read(monkeypatch):
    module = _fetch_dictionaries()
    opened, sleeps = [], []
    monkeypatch.setattr(
        module.urllib.request, "urlopen", _urlopen([_cut_off, lambda: b"data"], opened)
    )
    monkeypatch.setattr(module.time, "sleep", sleeps.append)

    assert module._get("https://example.org/a.dic") == b"data"
    assert len(opened) == 2
    assert sleeps == [5]


def test_gives_up_after_four_cut_off_downloads(monkeypatch):
    module = _fetch_dictionaries()
    opened = []
    monkeypatch.setattr(module.urllib.request, "urlopen", _urlopen([_cut_off] * 4, opened))
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)

    with pytest.raises(http.client.IncompleteRead):
        module._get("https://example.org/a.dic")
    assert len(opened) == 4
