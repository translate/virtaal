#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import runpy

import gi
from translate.storage import factory

gi.require_version('Gtk', '3.0')
# After gi.require_version(), so GTK 3 is the version loaded.
from gi.repository import Gtk  # noqa: E402


def _patterns(monkeypatch, extensions):
    """The file patterns the recent files filter gets for C{extensions}."""
    added = []
    monkeypatch.setattr(factory, 'supported_files', lambda: [('Probe', extensions, [])])
    monkeypatch.setattr(factory, 'decompressclass', {'gz': None})
    monkeypatch.setattr(
        Gtk.RecentFilter, 'add_pattern', lambda self, pattern: added.append(pattern)
    )
    # A fresh run of the module, leaving the imported one as it is.
    module = runpy.run_module('virtaal.views.recent')
    module['rc'].destroy()
    return added


def test_only_txt_files_are_left_out(monkeypatch):
    patterns = _patterns(monkeypatch, ['txt', 't', 'x', 'tx', 'po'])

    assert patterns == ['*.t', '*.t.gz', '*.x', '*.x.gz', '*.tx', '*.tx.gz', '*.po', '*.po.gz']
