#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import pytest

from virtaal.support import keyrepeat


def _on(monkeypatch, mac=False, windows=False, flatpak=False):
    monkeypatch.setattr(keyrepeat.platform, 'is_mac', mac)
    monkeypatch.setattr(keyrepeat.platform, 'is_windows', windows)
    monkeypatch.setattr(keyrepeat.platform, 'is_flatpak', flatpak)


def _gnome(monkeypatch, desktop='GNOME', delay=500, interval=30):
    """GNOME's keyboard settings, not the machine's."""
    from gi.repository import Gio

    _on(monkeypatch)
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', desktop)
    source = SimpleNamespace(lookup=lambda schema, recursive: schema == keyrepeat.GNOME_KEYBOARD)
    monkeypatch.setattr(Gio.SettingsSchemaSource, 'get_default', staticmethod(lambda: source))
    values = {'delay': delay, 'repeat-interval': interval}
    settings = SimpleNamespace(get_uint=values.__getitem__)
    monkeypatch.setattr(Gio.Settings, 'new', staticmethod(lambda schema: settings))


@pytest.mark.parametrize('desktop', ['GNOME', 'ubuntu:GNOME', 'Budgie:gnome'])
def test_repeat_timing_reads_gnomes_keyboard_settings(monkeypatch, desktop):
    _gnome(monkeypatch, desktop)

    assert keyrepeat.repeat_timing() == (500, 30)


def test_repeat_timing_with_no_repeat_delay_is_unknown(monkeypatch):
    _gnome(monkeypatch, delay=0)

    assert keyrepeat.repeat_timing() is None


@pytest.mark.parametrize('desktop', ['KDE', 'XFCE', 'X-Cinnamon', ''])
def test_repeat_timing_on_another_desktop_is_unknown(monkeypatch, desktop):
    # Its GNOME settings, if installed, aren't the ones in use.
    _gnome(monkeypatch, desktop)

    assert keyrepeat.repeat_timing() is None


def test_repeat_timing_without_gnomes_schema_is_unknown(monkeypatch):
    from gi.repository import Gio

    _gnome(monkeypatch)
    monkeypatch.setattr(Gio.SettingsSchemaSource, 'get_default', staticmethod(lambda: None))

    assert keyrepeat.repeat_timing() is None


def test_repeat_timing_on_windows_is_unknown(monkeypatch):
    _on(monkeypatch, windows=True)
    monkeypatch.setattr(keyrepeat, '_gnome', lambda: pytest.fail('read GNOME settings'))

    assert keyrepeat.repeat_timing() is None


def test_repeat_timing_in_a_flatpak_is_unknown(monkeypatch):
    # Without dconf access the sandbox's GSettings has only the defaults.
    _on(monkeypatch, flatpak=True)
    monkeypatch.setattr(keyrepeat, '_gnome', lambda: (500, 30))

    assert keyrepeat.repeat_timing() is None


def test_repeat_timing_on_macos_asks_appkit(monkeypatch):
    _on(monkeypatch, mac=True)
    monkeypatch.setattr(keyrepeat, '_macos', lambda: (500, 83))

    assert keyrepeat.repeat_timing() == (500, 83)


@pytest.mark.parametrize('timing', [None, (0, 30), (500, -1)])
def test_repeat_timing_ignores_unusable_values(monkeypatch, timing):
    _on(monkeypatch)
    monkeypatch.setattr(keyrepeat, '_gnome', lambda: timing)

    assert keyrepeat.repeat_timing() is None


def test_repeat_timing_that_fails_is_unknown(monkeypatch):
    _on(monkeypatch, mac=True)

    def broken():
        raise OSError('no objc')

    monkeypatch.setattr(keyrepeat, '_macos', broken)

    assert keyrepeat.repeat_timing() is None
