#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import random
import unicodedata

import pytest
from translate.storage import po
from translate.tools import pogrep

from virtaal.support import pogrep_compat, regexsearch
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


def test_a_long_decomposed_text_maps_every_match_in_one_pass(monkeypatch):
    # #5178: upstream normalised the text's prefixes twice per match,
    # minutes for this one.
    text = unicodedata.normalize('NFD', "é ä ñ") + "Lorem ipsum dolor sit amet. " * 360
    units = [_unit("x", text)]
    normalised = []
    normalize = pogrep.data.normalize
    monkeypatch.setattr(
        pogrep.data, 'normalize', lambda s, *a: normalised.append(len(s)) or normalize(s, *a)
    )
    f = GrepFilter(searchstring=' ', searchparts=('target',), ignorecase=True, useregexp=False)

    matches, _ = f.getmatches(units)

    assert len(matches) == 360 * 5 + 2
    assert all(text[m.start : m.end] == ' ' for m in matches)
    assert sum(normalised) < 10 * len(text)


def test_a_long_decomposed_text_without_ascii_maps_every_match_in_one_pass(monkeypatch):
    # Japanese with each "ga" as "ka" and a combining voiced sound mark.
    text = '\u304b\u3099\u306e' * 2000
    units = [_unit("x", text)]
    normalised = []
    normalize = pogrep.data.normalize
    monkeypatch.setattr(
        pogrep.data, 'normalize', lambda s, *a: normalised.append(len(s)) or normalize(s, *a)
    )
    f = GrepFilter(searchstring='\u304c', searchparts=('target',), ignorecase=True, useregexp=False)

    matches, _ = f.getmatches(units)

    assert len(matches) == 2000
    assert all(text[m.start : m.end] == '\u304b\u3099' for m in matches)
    assert sum(normalised) < 10 * len(text)


_MARKS = [chr(c) for c in range(0x300, 0x370)] + ['\u0344', '\u0f73', '\u1161', '\u11a8', '\u3099']
# Hangul jamo and syllables, and vowel signs that join the letter before
# them (Tamil, Bengali, Kannada, Malayalam), compose though they are
# starters.
_BASES = list('aeoAEO <=n.') + [
    *'\u1100\u1161\u11a8\uac00\u0bc6\u0bbe\u0bd7\u09c7\u09be\u0cc6\u0cc2\u0d46\u0d3e',
    *'é\u0391\u0915\u212b\u0958\u304b\u306f\u3099\u309a\u0f71\u0f72',
]


def test_index_map_gives_upstreams_real_index():
    rng = random.Random(5178)
    for _ in range(2000):
        string = ''.join(
            rng.choice(_MARKS if rng.random() < 0.3 else _BASES) for _ in range(rng.randint(1, 20))
        )
        string = rng.choice([string, unicodedata.normalize('NFD', string)])
        normalized = unicodedata.normalize('NFC', string)
        index = pogrep_compat.index_map(string, normalized)
        for nfc_index in range(len(normalized) + 2):
            assert index(nfc_index) == pogrep.real_index(string, nfc_index), (string, nfc_index)


def test_index_map_falls_back_to_upstream_if_the_pieces_dont_add_up(monkeypatch):
    calls = []
    monkeypatch.setattr(pogrep, 'real_index', lambda s, i: calls.append((s, i)) or 0)

    pogrep_compat.index_map('e\u0301x', 'éxx')(2)

    assert calls == [('e\u0301x', 2)]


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
