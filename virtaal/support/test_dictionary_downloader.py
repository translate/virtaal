#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Tests for DictionaryDownloader's callback-chain orchestration - a
_FakeClient records each .get() call instead of doing real network
I/O, so the test drives the chain step by step, synchronously.
on_done(success) - done lists below record the bool passed, not just
that it fired."""

import json
import os
import sys

import pytest

from virtaal.common.test_utils import fail_binary_writes
from virtaal.support.dictionary_downloader import DictionaryDownloader
from virtaal.support.test_dictionary_source import AR_XCU, CA_XCU, DE_XCU, SR_XCU

TREE_RESULT = json.dumps(
    {
        'tree': [
            {'path': 'de/dictionaries.xcu'},
            {'path': 'ar/dictionaries.xcu'},
        ],
    }
).encode('utf-8')


class _FakeClient:
    def __init__(self):
        self.calls = []

    def get(self, url, callback, error_callback=None, download=False):
        self.calls.append((url, callback, error_callback))

    def last_url(self):
        return self.calls[-1][0]


def test_full_chain_writes_both_files(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start()
    assert client.last_url().endswith('/git/trees/master?recursive=1')

    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, TREE_RESULT)
    assert (
        client.last_url()
        == 'https://raw.githubusercontent.com/LibreOffice/dictionaries/master/de/dictionaries.xcu'
    )

    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, DE_XCU)
    assert client.last_url().endswith('de_DE_frami.aff')

    _, aff_cb, _ = client.calls[-1]
    aff_cb(None, b'aff content')
    assert client.last_url().endswith('de_DE_frami.dic')

    _, dic_cb, _ = client.calls[-1]
    dic_cb(None, b'dic content')

    assert done == [True]
    assert (tmp_path / 'de_DE.aff').read_bytes() == b'aff content'
    assert (tmp_path / 'de_DE.dic').read_bytes() == b'dic content'


def test_xcu_error_tries_the_next_folder(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'ar_EG',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, TREE_RESULT)
    # 'ar_EG' has no exact/bare-language candidate folder among
    # {'de', 'ar'} that matches its own prefix ('ar_EG' -> 'ar' is a
    # candidate, but suppose it 404s) - a failure on one folder tries
    # the next rather than giving up outright.
    assert client.last_url().endswith('ar/dictionaries.xcu')
    _, xcu_cb, xcu_err = client.calls[-1]
    xcu_err(None, 404)

    assert client.last_url().endswith('de/dictionaries.xcu')


def test_no_matching_locale_gives_up(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'xx_YY',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, TREE_RESULT)
    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, DE_XCU)
    _, xcu_cb2, _ = client.calls[-1]
    xcu_cb2(None, AR_XCU)

    assert done == [False]
    assert list(tmp_path.iterdir()) == []


def test_a_script_variant_finds_its_default_regions_dictionary(tmp_path):
    client = _FakeClient()
    downloader = DictionaryDownloader('sr@latin', client=client, target_dir=str(tmp_path))

    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(
        None,
        json.dumps(
            {'tree': [{'path': 'de/dictionaries.xcu'}, {'path': 'sr/dictionaries.xcu'}]}
        ).encode(),
    )
    assert client.last_url().endswith('/sr/dictionaries.xcu')
    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, SR_XCU)

    assert client.last_url().endswith('/sr/sr-Latn.aff')


def test_file_error_cleans_up_and_gives_up(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, TREE_RESULT)
    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, DE_XCU)

    _, aff_cb, _ = client.calls[-1]
    aff_cb(None, b'aff content')
    assert (tmp_path / 'de_DE.aff').exists()

    _, _dic_cb, dic_err = client.calls[-1]
    dic_err(None, 500)

    assert done == [False]
    assert list(tmp_path.iterdir()) == []


def test_bad_tree_response_gives_up(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, b'not json')

    assert done == [False]


@pytest.mark.parametrize(
    'result',
    [b'[]', b'"tree"', b'{"tree": null}', b'{"tree": ["de"]}'],
    ids=['list', 'string', 'null-tree', 'entry-not-object'],
)
def test_tree_reply_of_another_shape_gives_up(tmp_path, result):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE', on_done=done.append, client=client, target_dir=str(tmp_path)
    )

    downloader.start()
    client.calls[-1][1](None, result)

    assert done == [False]


# A captive portal's page, a cut-off or empty reply, or bytes that
# aren't the UTF-8 the file declares (#4872).
BAD_XCU = [
    b'<html><head><title>Sign in</title></head><body><p>Log in<br></body></html>',
    DE_XCU[: len(DE_XCU) // 2],
    b'',
    DE_XCU.replace(b'de_DE_frami', b'de_DE_fr\xe4mi'),
]


@pytest.mark.parametrize('result', BAD_XCU, ids=['html', 'truncated', 'empty', 'bad-utf-8'])
def test_unreadable_xcu_tries_the_next_folder(tmp_path, result):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE', on_done=done.append, client=client, target_dir=str(tmp_path)
    )

    downloader.start()
    client.calls[-1][1](None, TREE_RESULT)
    assert client.last_url().endswith('/de/dictionaries.xcu')
    client.calls[-1][1](None, result)

    assert client.last_url().endswith('/ar/dictionaries.xcu')
    assert done == []


@pytest.mark.parametrize('result', BAD_XCU, ids=['html', 'truncated', 'empty', 'bad-utf-8'])
def test_unreadable_last_xcu_gives_up_and_a_retry_still_works(tmp_path, result):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE', on_done=done.append, client=client, target_dir=str(tmp_path)
    )

    downloader.start()
    client.calls[-1][1](
        None, json.dumps({'tree': [{'path': 'de/dictionaries.xcu'}]}).encode('utf-8')
    )
    client.calls[-1][1](None, result)

    assert done == [False]
    assert list(tmp_path.iterdir()) == []

    retry = DictionaryDownloader(
        'de_DE', on_done=done.append, client=client, target_dir=str(tmp_path)
    )
    retry.start()
    for reply in (TREE_RESULT, DE_XCU, b'aff content', b'dic content'):
        client.calls[-1][1](None, reply)

    assert done == [False, True]
    assert (tmp_path / 'de_DE.dic').read_bytes() == b'dic content'


def test_tree_request_error_gives_up(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start()
    _, _tree_cb, tree_err = client.calls[-1]
    tree_err(None, 500)

    assert done == [False]


def test_default_on_done_is_a_noop(tmp_path):
    """on_done is optional - a missing callback must not raise."""
    client = _FakeClient()
    downloader = DictionaryDownloader('xx_YY', client=client, target_dir=str(tmp_path))
    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, TREE_RESULT)
    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, DE_XCU)
    _, xcu_cb2, _ = client.calls[-1]
    xcu_cb2(None, AR_XCU)  # no exception


def test_bare_language_matches_a_regional_only_dictionary(tmp_path):
    # "ca"'s own dictionary never lists bare "ca", only ca_ES/ca_AD/...
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'ca', on_done=lambda success: done.append(success), client=client, target_dir=str(tmp_path)
    )

    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, json.dumps({'tree': [{'path': 'ca/dictionaries.xcu'}]}).encode('utf-8'))
    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, CA_XCU)

    assert client.last_url().endswith('ca.aff')


def test_write_failure_cleans_up_and_gives_up_instead_of_crashing(tmp_path, monkeypatch):
    # dictionary_write_dir() calls into libenchant via ctypes - its
    # exact behaviour depends on whichever build got bundled (a
    # missing symbol was observed live on one packaged build).
    import virtaal.support.dictionary_downloader as dictionary_downloader

    def raises():
        raise AttributeError('symbol not found')

    monkeypatch.setattr(dictionary_downloader, 'dictionary_write_dir', raises)

    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE', on_done=lambda success: done.append(success), client=client
    )

    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, TREE_RESULT)
    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, DE_XCU)
    _, aff_cb, _ = client.calls[-1]

    aff_cb(None, b'aff content')  # must not raise

    assert done == [False]


def test_start_with_known_files_skips_discovery(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start_with_known_files('de', ['de_DE_frami.aff', 'de_DE_frami.dic'])
    assert client.last_url().endswith('de/de_DE_frami.aff')

    _, aff_cb, _ = client.calls[-1]
    aff_cb(None, b'aff content')
    _, dic_cb, _ = client.calls[-1]
    dic_cb(None, b'dic content')

    assert done == [True]
    assert (tmp_path / 'de_DE.aff').read_bytes() == b'aff content'
    assert (tmp_path / 'de_DE.dic').read_bytes() == b'dic content'


def test_default_target_dir_is_dictionary_write_dir(monkeypatch):
    import virtaal.support.background_downloader as background_downloader
    import virtaal.support.dictionary_downloader as dictionary_downloader

    monkeypatch.setattr(dictionary_downloader, 'dictionary_write_dir', lambda: '/fake/dir')
    client = _FakeClient()
    downloader = DictionaryDownloader('de_DE', client=client)
    downloader.start()
    _, tree_cb, _ = client.calls[-1]
    tree_cb(None, TREE_RESULT)
    _, xcu_cb, _ = client.calls[-1]
    xcu_cb(None, DE_XCU)
    _, aff_cb, _ = client.calls[-1]

    written = []
    monkeypatch.setattr(
        background_downloader, 'write_file_atomically', lambda path, data: written.append(path)
    )
    monkeypatch.setattr('os.makedirs', lambda *a, **k: None)
    aff_cb(None, b'aff content')

    assert written == [os.path.join('/fake/dir', 'de_DE.aff')]


def test_a_404_tries_the_dictionaries_subfolder(tmp_path):
    # ca, ckb, fr_FR and sv_SE keep their files in <folder>/dictionaries/
    # while the manifest lists only the file name (#4656).
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'ca_ES',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start_with_known_files('ca', ['ca.aff', 'ca.dic'])
    assert client.last_url().endswith('/ca/ca.aff')
    _, _aff_cb, aff_err = client.calls[-1]
    aff_err(None, 404)
    assert client.last_url().endswith('/ca/dictionaries/ca.aff')
    _, aff_cb, _ = client.calls[-1]
    aff_cb(None, b'aff content')

    assert client.last_url().endswith('/ca/ca.dic')
    _, _dic_cb, dic_err = client.calls[-1]
    dic_err(None, 404)
    _, dic_cb, _ = client.calls[-1]
    dic_cb(None, b'dic content')

    assert done == [True]
    assert (tmp_path / 'ca_ES.aff').read_bytes() == b'aff content'
    assert (tmp_path / 'ca_ES.dic').read_bytes() == b'dic content'


def test_a_404_in_both_places_gives_up(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'ca_ES',
        on_done=lambda success: done.append(success),
        client=client,
        target_dir=str(tmp_path),
    )

    downloader.start_with_known_files('ca', ['ca.aff'])
    client.calls[-1][2](None, 404)
    client.calls[-1][2](None, 404)

    assert done == [False]
    assert len(client.calls) == 2


@pytest.mark.parametrize(
    'locale, files, saved',
    [
        ('af_NA', ['af_ZA.aff', 'af_ZA.dic'], ['af_NA.aff', 'af_NA.dic']),
        ('fa_IR', ['fa-IR.aff', 'fa-IR.dic'], ['fa_IR.aff', 'fa_IR.dic']),
        (
            'ca@valencia',
            ['ca-valencia.aff', 'ca-valencia.dic'],
            ['ca_VALENCIA.aff', 'ca_VALENCIA.dic'],
        ),
    ],
)
def test_saves_the_dictionary_under_the_locales_tag(tmp_path, locale, files, saved):
    # LibreOffice names files for another locale or with "-"/"@", which
    # enchant never finds for this locale (#4665).
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        locale, on_done=done.append, client=client, target_dir=str(tmp_path)
    )

    downloader.start_with_known_files('folder', files)
    for content in (b'aff content', b'dic content'):
        client.calls[-1][1](None, content)

    assert done == [True]
    assert sorted(p.name for p in tmp_path.iterdir()) == saved


def test_disk_full_on_the_second_file_leaves_no_files(tmp_path, monkeypatch):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE', on_done=done.append, client=client, target_dir=str(tmp_path)
    )

    downloader.start_with_known_files('de', ['de_DE_frami.aff', 'de_DE_frami.dic'])
    _, aff_cb, _ = client.calls[-1]
    aff_cb(None, b'aff content')
    fail_binary_writes(monkeypatch)
    _, dic_cb, _ = client.calls[-1]
    dic_cb(None, b'dic content')  # must not raise

    assert done == [False]
    assert list(tmp_path.iterdir()) == []


def test_file_error_after_a_written_file_vanished_still_gives_up(tmp_path):
    client = _FakeClient()
    done = []
    downloader = DictionaryDownloader(
        'de_DE', on_done=done.append, client=client, target_dir=str(tmp_path)
    )

    downloader.start_with_known_files('de', ['de_DE_frami.aff', 'de_DE_frami.dic'])
    _, aff_cb, _ = client.calls[-1]
    aff_cb(None, b'aff content')
    (tmp_path / 'de_DE.aff').unlink()
    _, _dic_cb, dic_err = client.calls[-1]
    dic_err(None, 500)  # must not raise

    assert done == [False]


@pytest.mark.skipif(sys.platform == 'win32', reason='symlinks need privileges on Windows')
def test_file_error_removes_what_a_symlinked_file_pointed_to(tmp_path):
    client = _FakeClient()
    done = []
    elsewhere = tmp_path / 'elsewhere'
    elsewhere.mkdir()
    target = tmp_path / 'dicts'
    target.mkdir()
    (elsewhere / 'de_DE.aff').write_bytes(b'old aff')
    (target / 'de_DE.aff').symlink_to(elsewhere / 'de_DE.aff')
    downloader = DictionaryDownloader(
        'de_DE', on_done=done.append, client=client, target_dir=str(target)
    )

    downloader.start_with_known_files('de', ['de_DE_frami.aff', 'de_DE_frami.dic'])
    _, aff_cb, _ = client.calls[-1]
    aff_cb(None, b'new aff')
    _, _dic_cb, dic_err = client.calls[-1]
    dic_err(None, 500)

    assert done == [False]
    assert not (elsewhere / 'de_DE.aff').exists()  # no half-downloaded pair left
