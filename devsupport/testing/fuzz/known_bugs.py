#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Fuzz failures already filed. The fuzz job fails on a failure that no
entry matches (a new bug), on an entry whose failure didn't happen
(fixed: remove the entry), and on an entry whose issue is closed.

Each entry: issue, sweep (one or a list), cases (corpus case names, or
ALL: at least one case of each sweep), kind, and match (text the
signature or detail must contain). platforms defaults to all of
results.PLATFORMS.
strict=False: allowed but not required, for timings close to the limit
and for what only the random part hits.
"""

from results import ALL
from sweep import SECTIONS

SOURCES = ['source', 'source-xliff', 'source-ts', 'source-tbx', 'source-tmx', 'plural-source']
EVERY_SWEEP = [sweep for sweeps in SECTIONS.values() for sweep in sweeps] + ['random']

KNOWN_BUGS = [
    # 5-15 s depending on the runner, so not required.
    dict(
        issue=4606,
        sweep=[
            'target',
            'target-xliff',
            'search',
            'search-regex',
            'replace',
            'replace-all',
            'keys',
            'glossary',
        ]
        + SOURCES,
        kind='slow',
        match='',
        cases=['2000 lines'],
        strict=False,
    ),
    dict(
        issue=5063,
        sweep=['random', 'target', 'target-xliff', 'autocorrect'],
        kind='critical',
        match="'handler_id > 0'",
        cases=ALL,
        strict=False,
    ),
    dict(
        issue=5063,
        sweep=['random', 'target', 'target-xliff', 'autocorrect'],
        kind='critical',
        match='updating_count > 0',
        cases=ALL,
        strict=False,
    ),
    dict(
        issue=5126,
        sweep='random',
        kind='critical',
        match='pango_layout_get_cursor_pos',
        cases=['undo', 'search'],
        strict=False,
    ),
    dict(
        issue=5175,
        sweep='random',
        kind='critical',
        match='pango_layout_get_cursor_pos',
        cases=['edit_target'],
        strict=False,
    ),
    dict(
        issue=5396,
        sweep='random',
        kind='critical',
        match='pango_layout_get_cursor_pos',
        cases=['switch_mode'],
        platforms=['fedora'],
        strict=False,
    ),
    # With the AT-SPI client connected: after whichever action is running.
    dict(
        issue=5176,
        sweep='random',
        kind='critical',
        match='ATK_IS_STATE_SET',
        cases=ALL,
        platforms=['fedora'],
        strict=False,
    ),
    dict(
        issue=5176,
        sweep='random',
        kind='critical',
        match="g_object_unref: assertion 'G_IS_OBJECT",
        cases=ALL,
        platforms=['fedora'],
        strict=False,
    ),
    # A single machine translation suggestion still sizes a scrollbar below zero.
    dict(
        issue=4400,
        sweep=['service-apertium', 'service-google', 'service-moses'],
        kind='critical',
        match='gtk_box_gadget_distribute',
        cases=ALL,
        strict=False,
    ),
    # Malformed files (#4388).
    # Not filed in Virtaal: to report to translate-toolkit after 1.0.0.
    dict(
        upstream='translate-toolkit: XLIFF entity references',
        sweep='file-xlf',
        kind='save-unreadable',
        match='XMLSyntaxError',
        cases=['external entity', 'entity expansion'],
    ),
    # Config start-ups (fuzz_config.py, #4360).
    # Translation services (services.py, #4389).
    # Editing paths and interface languages (editing.py, #4411).
    # Windows' runner is slower still; the stall also outlasts the case into the next few.
    dict(
        issue=4606,
        sweep='keys',
        kind='timeout',
        match='',
        cases=['2000 lines'],
        platforms=['windows'],
        strict=False,
    ),
    dict(issue=4606, sweep='spelling', kind='slow', match='', cases=['2000 lines'], strict=False),
    # A TS source's <byte value="xd800"/> is a lone surrogate since translate-toolkit 3.21.4.
    dict(
        issue=5469,
        sweep='source-ts',
        kind=['exception', 'display-mismatch'],
        match='',
        cases=['lone surrogate'],
    ),
    # Its rows around the unit, drawn while other cases are open.
    dict(
        issue=5469,
        sweep=['source-ts', 'source-xliff'],
        kind='exception',
        match='surrogates not allowed',
        cases=ALL,
        strict=False,
    ),
    # A held local TM look-up after the refused file has closed.
    dict(
        issue=5470,
        sweep='file-po',
        kind='exception',
        match='store_key',
        cases=ALL,
        platforms=['windows'],
        strict=False,
    ),
]
