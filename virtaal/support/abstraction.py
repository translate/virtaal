#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""The abstract form of a string: each placeable replaced by one marker
character for its class, and an accelerator removed, so that strings
differing only in placeables or accelerator style match.

Translation memory scores matches on the abstract form and rebuilds a
match's target with the current unit's own placeables and accelerator.
The raw text is always kept; an abstract is never turned back into text.

This module needs only translate-toolkit and the standard library, so the
local TM server process (and amaGama, from a copy) can use it.
"""

import re
from collections import Counter
from functools import lru_cache
from typing import NamedTuple

from translate.search.lshtein import LevenshteinComparer
from translate.storage.placeables import StringElem, general, parse

from virtaal.support import formatplaceables as fp
from virtaal.support import placeables_compat  # noqa: F401 - applies its patch on import

ABSTRACTION_VERSION = 2
"""Changes whenever an abstract of the same text could change: the parser
list, the parser fixes, the accelerator rule or the ellipsis rule."""

VARIABLE = '\ue001'
TAG_OPEN = '\ue002'
TAG_CLOSE = '\ue003'
TAG_EMPTY = '\ue004'
ENTITY = '\ue005'
URL = '\ue006'
EMAIL = '\ue007'
FILE = '\ue008'
NUMBER = '\ue009'
OPTION = '\ue00a'


class _UrlPlaceable(general.UrlPlaceable):
    """translate-toolkit's URL, which may also end right before a
    sentence's punctuation: without that, "https://example.org." is
    "https:" and a file path."""

    regex = re.compile(
        r"""
    ((((news|nntp|file|https?|ftp|irc)://)
    |((www|ftp)[-A-Za-z0-9]*\.))
    ([-A-Za-z0-9]+(\.[-A-Za-z0-9]+)*)
    |(\d{1,3}(\.\d{1,3}){3,3}))
    (:[0-9]{1,5})?
    (/[-A-Za-z0-9_\$\.\+\!\*\(\),;:@&=\?/~\#\%]*)?
    (?=[.,;:!?]*($|\s|([]'}>\),\"])))
    """,
        re.VERBOSE,
    )


# Fixed, and not the user's placeable settings, so stored abstracts don't
# drift between users and sessions. Any file's: {name} adapts like %s
# wherever it is. Virtaal's first, in their order, then
# translate-toolkit's in its order.
_CLASSES = (
    (fp.I18NextPlaceable, VARIABLE),
    # Before Fluent's, whose { name } would take the braces of %{name}.
    (fp.RubyPlaceable, VARIABLE),
    (fp.FluentReferencePlaceable, VARIABLE),
    (fp.ApplePlaceable, VARIABLE),
    (fp.DotNetPlaceable, VARIABLE),
    (fp.BracePlaceable, VARIABLE),
    (general.XMLTagPlaceable, None),
    (general.XMLEntityPlaceable, ENTITY),
    (general.PythonFormattingPlaceable, VARIABLE),
    (general.JavaMessageFormatPlaceable, VARIABLE),
    (general.FormattingPlaceable, VARIABLE),
    (general.QtFormattingPlaceable, VARIABLE),
    (_UrlPlaceable, URL),
    (general.FilePlaceable, FILE),
    (general.EmailPlaceable, EMAIL),
    (general.OptionPlaceable, OPTION),
    (general.NumberPlaceable, NUMBER),
)
_PARSERS = [cls.parse for cls, _marker in _CLASSES]
_MARKERS = {cls: marker for cls, marker in _CLASSES}

# A string holding one of these is left raw, so a marker is never ambiguous.
_RESERVED_RE = re.compile('[\ue000-\ue0ff]')

MAX_PARSED = 10000
"""Longer text is left raw: translate-toolkit's placeable parsers take time
quadratic in a long run of text (half a minute for a 128 KB word)."""

# "100% done": a space flag right before a letter is a word, not "% d".
_SPACE_FLAG_RE = re.compile(r'%[ ][A-Za-z]\Z')
_URL_TRAILING = '.,;:!?)'

_TAG_RE = re.compile(r'<\s*(/)?\s*([^\s/>]*)[^>]*?(/)?\s*>\Z', re.DOTALL)

# One of these before a letter or digit; a doubled one is a literal.
_ACCEL_RE = re.compile(r'__|&&|~~|([_&~])(?=[^\W_])')
# "ファイル(&F)": an accelerator in brackets after the label.
_BRACKETED_ACCEL_RE = re.compile(r'\s?[(（]\s*([_&~])[^\W_]\s*[)）]')

_ELLIPSIS = '...'


class Placeable(NamedTuple):
    marker: str
    """The class's marker character."""
    raw: str
    start: int
    end: int
    pair: int | None = None
    """For a tag, the index of its open or close partner, if it has one."""


class Rebuilt(NamedTuple):
    text: str
    rebuilt: int
    """Target placeables replaced with a current placeable of different text."""
    unresolved: int
    """Target placeables left as they were, with no current counterpart."""
    accelerator: bool
    """Whether the target's accelerator was changed or removed."""


class Adapted(NamedTuple):
    target: str
    quality: int
    raw_quality: int
    rebuilt: Rebuilt


def _tag_marker(raw):
    if raw.startswith(('<!', '<?')):
        return TAG_EMPTY, None
    found = _TAG_RE.match(raw)
    if found is None:
        return TAG_EMPTY, None
    closing, name, empty = found.groups()
    if closing:
        return TAG_CLOSE, name
    if empty:
        return TAG_EMPTY, None
    return TAG_OPEN, name


def _walk(elem):
    """(placeable class or None, text) for each top-level piece."""
    for sub in elem.sub:
        if isinstance(sub, str):
            yield None, sub
        elif type(sub) is StringElem:
            yield from _walk(sub)
        else:
            yield type(sub), str(sub)


def _pieces(text):
    """(marker or None, raw, tag name) per piece, after the parser fixes."""
    pieces = []
    for cls, raw in _walk(parse(text, _PARSERS)):
        if not raw:
            continue
        marker = _MARKERS.get(cls) if cls is not None else None
        name = None
        if cls is general.XMLTagPlaceable:
            marker, name = _tag_marker(raw)
        elif marker == VARIABLE and _SPACE_FLAG_RE.match(raw):
            marker = None
        if marker == URL:
            stripped = raw
            while stripped and stripped[-1] in _URL_TRAILING:
                if stripped[-1] == ')' and stripped.count('(') >= stripped.count(')'):
                    break
                stripped = stripped[:-1]
            if stripped != raw:
                pieces.append((URL, stripped, None))
                pieces.append((None, raw[len(stripped) :], None))
                continue
        pieces.append((marker, raw, name))
    return pieces


class _Analysis(NamedTuple):
    pieces: tuple
    placeables: tuple
    accelerator: tuple | None
    raw: bool = False
    marked: bool = False
    """Whether the text has any accelerator marker, even more than one."""


@lru_cache(maxsize=2048)
def _analyse(text):
    if len(text) > MAX_PARSED or _RESERVED_RE.search(text):
        return _Analysis(((None, text),), (), None, raw=True)
    pieces = []
    placeables = []
    accels = []
    open_tags = {}
    offset = 0
    for marker, raw, name in _pieces(text):
        end = offset + len(raw)
        if marker is None:
            if pieces and pieces[-1][0] is None:
                pieces[-1] = (None, pieces[-1][1] + raw)
            else:
                pieces.append((None, raw))
        else:
            pair = None
            index = len(placeables)
            if marker == TAG_OPEN:
                open_tags.setdefault(name, []).append(index)
            elif marker == TAG_CLOSE and open_tags.get(name):
                pair = open_tags[name].pop()
                placeables[pair] = placeables[pair]._replace(pair=index)
            placeables.append(Placeable(marker, raw, offset, end, pair))
            pieces.append((marker, raw))
        offset = end
    text_at = set()
    offset = 0
    for marker, raw in pieces:
        if marker is None:
            text_at.update(range(offset, offset + len(raw)))
        offset += len(raw)
    # Over the whole text: "_1" is an accelerator though "1" is a number.
    for found in _ACCEL_RE.finditer(text):
        if found.group(1) and found.start(1) in text_at:
            accels.append((found.start(1), found.group(1)))
    accelerator = accels[0] if len(accels) == 1 else None
    return _Analysis(tuple(pieces), tuple(placeables), accelerator, marked=bool(accels))


def placeables(text):
    """The placeables of text, in order, as L{Placeable}s."""
    return list(_analyse(str(text)).placeables)


def accelerator(text):
    """(offset, marker character) of text's accelerator, or None.

    Style-free: text has an accelerator when, outside its placeables, it
    holds exactly one C{_}, C{&} or C{~} before a letter or digit."""
    return _analyse(str(text)).accelerator


def abstract(text):
    """(abstract text, placeables) for text."""
    analysis = _analyse(str(text))
    if analysis.raw:
        return str(text), []
    accel = analysis.accelerator
    out = []
    offset = 0
    for marker, raw in analysis.pieces:
        if marker is not None:
            out.append(marker)
        else:
            piece = raw
            if accel is not None and offset <= accel[0] < offset + len(raw):
                cut = accel[0] - offset
                piece = raw[:cut] + raw[cut + 1 :]
            out.append(piece.replace(_ELLIPSIS, '…'))
        offset += len(raw)
    return ''.join(out), list(analysis.placeables)


def without_accelerator(text):
    """text without its accelerator, if it has one: its marker, or a
    bracketed one such as C{(&F)} whole."""
    text = str(text)
    accel = _analyse(text).accelerator
    return text if accel is None else _without_accelerator(text, accel[0])


def _by_class(placeables_):
    classes = {}
    for placeable in placeables_:
        classes.setdefault(placeable.marker, []).append(placeable)
    return classes


def _without_accelerator(text, offset):
    """text without its accelerator marker at offset, or without the
    whole bracketed accelerator holding it."""
    for found in _BRACKETED_ACCEL_RE.finditer(text):
        if found.start(1) == offset:
            return text[: found.start()] + text[found.end() :]
    return text[:offset] + text[offset + 1 :]


def rebuild(
    target,
    source_placeables,
    query_placeables,
    query_accelerator=None,
    accel_markers=(),
    drop_accelerator=False,
):
    """Target rebuilt with the query's placeables and accelerator, as a
    L{Rebuilt}.

    The nth placeable of a class in the match source stands for the nth of
    that class in the query. A target placeable takes the query placeable
    for the source placeable with its own text (the kth occurrence of a
    text for the kth), which keeps reordering and repeats. One with no
    such source placeable, or whose source placeable has no counterpart in
    the query, is kept and counted as unresolved.

    If the query has an accelerator whose marker is one of accel_markers,
    the target's accelerator, if it has exactly one, takes that marker.
    With drop_accelerator, that one accelerator is removed instead: its
    marker, or a bracketed one such as C{(&F)} whole."""
    target = str(target)
    analysis = _analyse(target)
    dropped = drop_accelerator and analysis.accelerator is not None
    # Removing one can expose another: "&_Open" leaves "&Open".
    while drop_accelerator and analysis.accelerator is not None:
        target = _without_accelerator(target, analysis.accelerator[0])
        analysis = _analyse(target)
    query_classes = _by_class(query_placeables)
    source_classes = _by_class(source_placeables)
    source_by_text = {}
    for placeable in source_placeables:
        source_by_text.setdefault(placeable.raw, []).append(placeable)

    def current_for(source_placeable):
        n = source_classes[source_placeable.marker].index(source_placeable)
        current = query_classes.get(source_placeable.marker, [])
        return current[n] if n < len(current) else None

    accel = analysis.accelerator
    new_marker = None
    if not dropped and query_accelerator is not None and accel is not None:
        wanted = query_accelerator[1]
        if wanted in accel_markers and wanted != accel[1]:
            new_marker = wanted

    out = []
    rebuilt = unresolved = 0
    target_seen = {}
    offset = 0
    for marker, raw in analysis.pieces:
        if marker is None:
            if new_marker is not None and offset <= accel[0] < offset + len(raw):
                cut = accel[0] - offset
                out.append(raw[:cut] + new_marker + raw[cut + 1 :])
            else:
                out.append(raw)
            offset += len(raw)
            continue
        offset += len(raw)
        k = target_seen.get(raw, 0)
        target_seen[raw] = k + 1
        same_text = source_by_text.get(raw)
        current = current_for(same_text[min(k, len(same_text) - 1)]) if same_text else None
        if current is None:
            unresolved += 1
            out.append(raw)
            continue
        if current.raw != raw:
            rebuilt += 1
        out.append(current.raw)
    return Rebuilt(''.join(out), rebuilt, unresolved, dropped or new_marker is not None)


_comparer = LevenshteinComparer(max_len=1000)


def similarity(a, b):
    """Levenshtein similarity of a and b, from 0 to 100."""
    return _comparer.similarity(a, b, 0)


REBUILT_PENALTY = 1
UNRESOLVED_PENALTY = 5
UNMATCHED_PENALTY = 8
"""Per placeable that one of query and source has and the other lacks:
on the abstracts it is a one-character edit, too cheap on its own."""


def _unmatched(query_placeables, source_placeables):
    query = Counter(placeable.marker for placeable in query_placeables)
    source = Counter(placeable.marker for placeable in source_placeables)
    return (query - source).total() + (source - query).total()


def adapt(query, source, target, raw_quality, accel_markers=()):
    """A TM match for query (with source and target) adapted to it, as an
    L{Adapted}: the target rebuilt with query's own placeables and
    accelerator, or without an accelerator if query has no marker at all,
    and a quality that is the better of raw_quality and the abstract forms'
    similarity less the penalties for the rebuild and for placeables that
    query and source don't share. Only a source identical to query scores
    100."""
    query, source, target = str(query), str(source), str(target)
    query_abstract, query_placeables = abstract(query)
    source_abstract, source_placeables = abstract(source)
    query_analysis = _analyse(query)
    result = rebuild(
        target,
        source_placeables,
        query_placeables,
        query_analysis.accelerator,
        accel_markers,
        drop_accelerator=not (query_analysis.raw or query_analysis.marked),
    )
    adjusted = round(
        similarity(query_abstract, source_abstract)
        - REBUILT_PENALTY * result.rebuilt
        - UNRESOLVED_PENALTY * result.unresolved
        - UNMATCHED_PENALTY * _unmatched(query_placeables, source_placeables)
    )
    if query != source:
        adjusted = min(adjusted, 99)
    raw_quality = int(raw_quality or 0)
    return Adapted(result.text, max(raw_quality, adjusted), raw_quality, result)
