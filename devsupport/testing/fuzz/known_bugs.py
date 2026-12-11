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
    # A plain search over a long text with decomposed accents maps every
    # match back through translate-toolkit's real_index().
    dict(
        issue=5178,
        sweep='random',
        kind='timeout',
        match='getmatches',
        cases=['search', 'switch_mode', 'undo', 'redo'],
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
    dict(
        issue=4433,
        sweep='config-virtaal.ini',
        kind='log-error',
        match='ModuleNotFoundError <module>',
        cases=[
            'whole file: 5 MB',
            'whole file: binary garbage',
            'whole file: byte order mark',
            'whole file: directory',
            'whole file: duplicate key',
            'whole file: duplicate section',
            'whole file: empty file',
            'whole file: invalid UTF-8',
            'whole file: no section header',
            'whole file: only comments',
        ],
    ),
    dict(
        issue=4433,
        sweep='config-virtaal.ini',
        kind='log-error',
        match='root _get_plugin_class',
        cases=[
            'whole file: 5 MB',
            'whole file: binary garbage',
            'whole file: byte order mark',
            'whole file: directory',
            'whole file: duplicate key',
            'whole file: duplicate section',
            'whole file: empty file',
            'whole file: invalid UTF-8',
            'whole file: no section header',
            'whole file: only comments',
        ],
    ),
    dict(
        issue=4433,
        sweep='config-virtaal.ini',
        kind='log-error',
        match='Exception _get_plugin_class',
        cases=[
            'whole file: 5 MB',
            'whole file: binary garbage',
            'whole file: byte order mark',
            'whole file: directory',
            'whole file: duplicate key',
            'whole file: duplicate section',
            'whole file: empty file',
            'whole file: invalid UTF-8',
            'whole file: no section header',
            'whole file: only comments',
        ],
    ),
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
    # Preferences loads every plug-in's class to list it.
    dict(
        issue=4433,
        sweep=[s for s in EVERY_SWEEP if s.startswith('ui-')],
        kind='log-error',
        match='IPython',
        cases=['preferences'],
        platforms=['linux'],
    ),
    dict(
        issue=4433,
        sweep=[s for s in EVERY_SWEEP if s.startswith('ui-')],
        kind='log-error',
        match='_get_plugin_class',
        cases=['preferences'],
        platforms=['linux'],
    ),
]
