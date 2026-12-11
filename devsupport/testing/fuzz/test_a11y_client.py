#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import types

import pytest

gi = pytest.importorskip('gi')
try:
    gi.require_version('Atspi', '2.0')
except ValueError:
    pytest.skip('no Atspi typelib', allow_module_level=True)

import a11y_client  # noqa: E402
from gi.repository import GLib  # noqa: E402


def test_signal_add_falls_back_when_glibunix_lacks_it(monkeypatch):
    # GLib 2.80 has the GLibUnix typelib; PyGObject 3.48 doesn't give it signal_add.
    monkeypatch.setattr(gi, 'require_version', lambda *args: None)
    monkeypatch.setattr(gi.repository, 'GLibUnix', types.SimpleNamespace(), raising=False)
    assert a11y_client.unix_signal_add() == GLib.unix_signal_add


def test_signal_add_falls_back_without_glibunix(monkeypatch):
    def missing(namespace, version):
        raise ValueError('Namespace %s not available' % namespace)

    monkeypatch.setattr(gi, 'require_version', missing)
    assert a11y_client.unix_signal_add() == GLib.unix_signal_add
