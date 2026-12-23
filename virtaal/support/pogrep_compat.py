#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Compatibility shim around translate-toolkit's pogrep.GrepFilter.

GrepFilter.getmatches() always ORs re.LOCALE into its flags, even
though it only ever compiles str patterns - Python 3.14+ raises
"ValueError: cannot use LOCALE flag with a str pattern" instead of
silently accepting it, crashing every search/replace. It also wraps
the pattern in a group, which moves a leading inline flag such as
"(?i)" off the start - an error since Python 3.11. Upstream bugs;
drop this shim once translate-toolkit fixes them.

The shim also stops at max_matches instead of raising ValueError, which
the search never caught (#4395), runs an expression that can take
exponential time in a child process with a time limit, raising
SearchTimeout if it's stopped (#4692), and maps match offsets in a text
that NFC changes in one pass, where upstream's real_index() normalises
the text's prefixes for every match (#5178); keep those when the rest
goes.
"""

import bisect
import functools
import re
import unicodedata

from translate.lang import data
from translate.tools import pogrep
from translate.tools.pogrep import GrepFilter as _UpstreamGrepFilter

from virtaal.support import regexsearch
from virtaal.support.regexsearch import SearchTimeout  # noqa: F401


class _Match:
    def __init__(self, start, end):
        self._start = start
        self._end = end

    def start(self):
        return self._start

    def end(self):
        return self._end


class _FoundSpans:
    """Stands in for the compiled expression in find_matches(), with
    the matches a child process found."""

    def __init__(self, spans):
        self.spans = spans

    def finditer(self, string):
        return [_Match(*span) for span in self.spans.get(string, ())]


@functools.cache
def _composes_with_previous():
    """The characters NFC can join to the one before them."""
    seconds = {chr(c) for c in range(0x1161, 0x1176)} | {chr(c) for c in range(0x11A8, 0x11C3)}
    for code in range(0x110000):
        char = chr(code)
        parts = unicodedata.decomposition(char).split()
        if len(parts) == 2 and not parts[0].startswith('<'):
            if unicodedata.normalize('NFC', unicodedata.normalize('NFD', char)) == char:
                seconds.add(chr(int(parts[1], 16)))
    return frozenset(seconds)


@functools.lru_cache(maxsize=4096)
def _starts_piece(char):
    """Whether NFC normalises the text from C{char} on apart from the
    text before it."""
    return (
        unicodedata.combining(char) == 0
        and unicodedata.combining(unicodedata.normalize('NFD', char)[0]) == 0
        and char not in _composes_with_previous()
    )


def index_map(string, normalized):
    """A function from an index in C{normalized}, C{string}'s NFC form,
    to upstream's real_index() of it in C{string}."""
    starts = [0] + [
        i for i in range(1, len(string)) if string[i] < '\x80' or _starts_piece(string[i])
    ]
    starts.append(len(string))
    nfc_starts, length = [], 0
    for start, end in zip(starts, starts[1:]):
        nfc_starts.append(length)
        length += len(data.normalize(string[start:end]))
    # A piece that should have joined the one before normalises longer.
    if length != len(normalized):
        return lambda nfc_index: pogrep.real_index(string, nfc_index)

    def real_index(nfc_index):
        n = bisect.bisect_right(nfc_starts, nfc_index) - 1
        piece = string[starts[n] : starts[n + 1]]
        return starts[n] + pogrep.real_index(piece, nfc_index - nfc_starts[n])

    return real_index


def find_matches(unit, part, strings, re_search):
    """Upstream's find_matches(), mapping offsets with index_map()."""
    matches = []
    for n, string in enumerate(strings):
        if not string:
            continue
        normalized = data.normalize(string)
        index = (lambda i: i) if normalized == string else index_map(string, normalized)
        for matchobj in re_search.finditer(normalized):
            matches.append(
                pogrep.GrepMatch(
                    unit,
                    part=part,
                    part_n=n,
                    start=index(matchobj.start()),
                    end=index(matchobj.end()),
                )
            )
    return matches


class GrepFilter(_UpstreamGrepFilter):
    """GrepFilter with the re.LOCALE and inline-flag errors fixed."""

    def getmatches(self, units):
        if not self.searchstring:
            return [], []

        searchstring = self.searchstring
        # Same flags as upstream, minus re.LOCALE (invalid for str
        # patterns - see module docstring above).
        flags = re.MULTILINE | re.UNICODE

        if self.ignorecase:
            flags |= re.IGNORECASE
        if not self.useregexp:
            searchstring = re.escape(searchstring)
        self.re_search = re.compile(searchstring, flags)
        pattern = self.re_search
        if self.useregexp and regexsearch.is_risky(searchstring, flags):
            strings = {
                data.normalize(string)
                for unit in units
                for _part, unit_strings in self._parts(unit)
                for string in unit_strings
                if string
            }
            strings = sorted(strings)
            spans = regexsearch.find_spans(searchstring, flags, strings)
            pattern = _FoundSpans(dict(zip(strings, spans)))

        # Everything below here is upstream's getmatches(), except that
        # it stops at max_matches instead of raising.
        matches = []
        indexes = []

        for index, unit in enumerate(units):
            old_length = len(matches)

            for part, unit_strings in self._parts(unit):
                matches.extend(find_matches(unit, part, unit_strings, pattern))

            if len(matches) > old_length:
                old_length = len(matches)
                indexes.append(index)

            # Upstream raises ValueError here; stop at the limit instead,
            # keeping the matches found so far (#4395).
            if self.max_matches and len(matches) >= self.max_matches:
                del matches[self.max_matches :]
                break

        return matches, indexes

    def _parts(self, unit):
        """The (part, strings) of unit to search, in upstream's order."""
        if self.search_target:
            yield "target", unit.target.strings if unit.hasplural() else [unit.target]
        if self.search_source:
            yield "source", unit.source.strings if unit.hasplural() else [unit.source]
        if self.search_notes:
            yield "notes", unit.getnotes()
        if self.search_locations:
            yield "locations", unit.getlocations()
