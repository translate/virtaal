#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import unicodedata

import pytest
from translate.storage import po

from virtaal.support import regexsearch
from virtaal.support.pogrep_compat import GrepFilter, SearchTimeout


def _unit(source, target):
    u = po.pofile().addsourceunit(source)
    u.target = target
    return u


def test_getmatches_does_not_raise():
    # Real crash (Python 3.14+): upstream GrepFilter.getmatches() ORs
    # in re.LOCALE, which is invalid with a str pattern.
    units = [_unit("Don't know", "Don't know")]
    f = GrepFilter(
        searchstring="Don't know",
        searchparts=('source', 'target'),
        ignorecase=True,
        useregexp=False,
        max_matches=200000,
    )

    matches, indexes = f.getmatches(units)

    assert indexes == [0]
    assert [m.start for m in matches] == [0, 0]  # matched in both source and target


def test_getmatches_maps_offsets_through_nfd_decomposed_accents():
    # A search term with no accents at all must still land on the right
    # offsets when *other* text in the same string is NFD-decomposed
    # (e.g. a Java/Oracle export), since the underlying normalize()/
    # real_index() machinery matches against the NFC-composed form.
    nfd_e_acute = unicodedata.normalize('NFD', "é")
    units = [_unit("x", nfd_e_acute + " Don't know and also Don't know " + nfd_e_acute)]
    f = GrepFilter(
        searchstring="Don't know",
        searchparts=('target',),
        ignorecase=True,
        useregexp=False,
        max_matches=200000,
    )

    matches, _ = f.getmatches(units)

    raw = units[0].target
    assert [raw[m.start : m.end] for m in matches] == ["Don't know", "Don't know"]


def test_getmatches_accepts_a_leading_inline_flag():
    # Upstream wraps the pattern in a group: "((?i)f)" is an error since
    # Python 3.11.
    units = [_unit("Open the file", "Maak oop")]
    f = GrepFilter(
        searchstring="(?i)F",
        searchparts=('source', 'target'),
        ignorecase=False,
        useregexp=True,
        max_matches=200000,
    )

    matches, indexes = f.getmatches(units)

    assert indexes == [0]
    assert [units[0].source[m.start : m.end] for m in matches] == ["f"]


def test_getmatches_stops_at_max_matches_instead_of_raising():
    # #4395: upstream raised ValueError("Too many matches found").
    units = [_unit("x", "aa"), _unit("x", "aa"), _unit("x", "aa")]
    f = GrepFilter(
        searchstring="a", searchparts=('target',), ignorecase=False, useregexp=False, max_matches=3
    )

    matches, indexes = f.getmatches(units)

    assert len(matches) == 3
    assert indexes == [0, 1]


def _regexp_filter(searchstring):
    return GrepFilter(
        searchstring=searchstring,
        searchparts=('source', 'target'),
        ignorecase=True,
        useregexp=True,
        max_matches=200,
    )


def test_getmatches_finds_a_nested_repetition_match():
    units = [_unit("x", "xaab"), _unit("aab", "y")]

    matches, indexes = _regexp_filter(r'(a+)+b').getmatches(units)

    assert indexes == [0, 1]
    assert [(m.part, m.start, m.end) for m in matches] == [('target', 1, 4), ('source', 0, 3)]


def test_getmatches_stops_a_nested_repetition_that_takes_too_long(monkeypatch, caplog):
    # #4692: re backtracks exponentially on this, for minutes.
    monkeypatch.setattr(regexsearch, 'TIME_LIMIT', 1)
    units = [_unit("Open the file before you save your changes.", "x")]

    with pytest.raises(SearchTimeout):
        _regexp_filter(r'(\w+\s?)+$').getmatches(units)

    assert 'stopped after 1 seconds' in caplog.text
