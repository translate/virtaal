#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib
import os
import shutil
import subprocess
import sys
import textwrap

import pytest
from gi.repository import Gdk, Gtk

from virtaal.common.platform import platform
from virtaal.views.widgets import shortcutswindow
from virtaal.views.widgets.shortcutswindow import SHORTCUT_GROUPS, ShortcutsWindow


def test_every_group_has_a_title_and_at_least_one_shortcut():
    for title, shortcuts in SHORTCUT_GROUPS:
        assert title
        assert len(shortcuts) > 0
        for accelerator, description in shortcuts:
            assert accelerator
            assert description


def test_construction_builds_a_window_from_every_group():
    parent = Gtk.Window()

    window = ShortcutsWindow(parent)

    assert window.get_transient_for() is parent
    window.destroy()
    parent.destroy()


def test_closing_hides_the_window_for_reuse():
    # #5142: destroying it leaves GTK's internal box pointing at the freed
    # window, and the AT-SPI bridge crashes on that box a moment later.
    parent = Gtk.Window()
    window = shortcutswindow.show_shortcuts(parent)
    destroyed = []
    window.connect('destroy', lambda window: destroyed.append(True))

    # What the close button and Escape send.
    handled = window.emit('delete-event', Gdk.Event.new(Gdk.EventType.DELETE))

    assert handled
    assert not window.get_visible()
    assert destroyed == []
    assert shortcutswindow.show_shortcuts(parent) is window
    assert window.get_visible()
    parent.destroy()


def test_reuse_puts_the_window_back_over_its_parent():
    parent, dialog = Gtk.Window(), Gtk.Window()
    window = shortcutswindow.show_shortcuts(parent)
    # As mainview's _over_modal_dialog() leaves it over Preferences.
    window.set_transient_for(dialog)
    window.set_modal(True)
    window.hide()

    shortcutswindow.show_shortcuts(parent)

    assert window.get_transient_for() is parent
    assert not window.get_modal()
    parent.destroy()
    dialog.destroy()


def test_each_parent_gets_its_own_window_until_it_is_destroyed():
    first, second = Gtk.Window(), Gtk.Window()

    window = shortcutswindow.show_shortcuts(first)

    assert shortcutswindow.show_shortcuts(second) is not window
    first.destroy()
    assert first not in shortcutswindow._windows
    second.destroy()


_ATSPI_CLIENT = textwrap.dedent("""
    import gi
    gi.require_version('Atspi', '2.0')
    from gi.repository import Atspi, GLib

    # Like a screen reader: listen, and keep asking the apps for their
    # windows, which wakes up the bridge in each app.
    listener = Atspi.EventListener.new(lambda event: None)
    for event in ('object:children-changed', 'object:state-changed',
                  'window:activate', 'focus:'):
        listener.register(event)

    def poll():
        desktop = Atspi.get_desktop(0)
        for i in range(desktop.get_child_count()):
            app = desktop.get_child_at_index(i)
            if app is not None:
                app.get_child_count()
        return True

    GLib.timeout_add(200, poll)
    Atspi.event_main()
""")

_OPEN_AND_CLOSE = textwrap.dedent("""
    import builtins, time
    builtins._ = lambda s: s
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk
    from virtaal.views.widgets.shortcutswindow import show_shortcuts

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.01)

    parent = Gtk.Window()
    parent.add(Gtk.Label(label='parent'))
    parent.show_all()
    pump(1)
    for i in range(2):
        window = show_shortcuts(parent)
        pump(1)
        window.close()
        del window  # GTK frees a destroyed window only once nothing holds it.
        pump(2)
""")


def _atspi_available():
    if not (os.environ.get('DISPLAY') and shutil.which('dbus-run-session')):
        return False
    try:
        import gi

        gi.require_version('Atspi', '2.0')
    except (ImportError, ValueError):
        return False
    return True


@pytest.mark.skipif(
    not _atspi_available(), reason='needs a display, dbus-run-session and the Atspi typelib'
)
def test_closing_survives_a_screen_reader_watching(tmp_path):
    # #5142's crash only happens with the AT-SPI bridge active, which needs
    # an accessibility bus and a client on it, as on a desktop with Orca.
    (tmp_path / 'client.py').write_text(_ATSPI_CLIENT, encoding='utf-8')
    (tmp_path / 'app.py').write_text(_OPEN_AND_CLOSE, encoding='utf-8')
    root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    )
    env = dict(os.environ, G_DEBUG='fatal-criticals', PYTHONPATH=root, HOME=str(tmp_path))
    env.pop('NO_AT_BRIDGE', None)
    script = (
        '"$1" client.py & client=$!; sleep 2; "$1" app.py; status=$?; kill $client; exit $status'
    )

    result = subprocess.run(
        ['dbus-run-session', '--', 'sh', '-c', script, 'sh', sys.executable],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr[-2000:]


@pytest.fixture
def _restore_shortcuts_module(monkeypatch):
    yield
    monkeypatch.undo()
    importlib.reload(shortcutswindow)


@pytest.mark.parametrize('is_mac, accelerator', [(True, '<Primary>i'), (False, '<Alt>Return')])
def test_properties_shortcut_matches_the_platform(
    monkeypatch, _restore_shortcuts_module, is_mac, accelerator
):
    # Cmd+I is the macOS convention for an item's info (Finder's Get Info).
    monkeypatch.setattr(platform, 'is_mac', is_mac)
    module = importlib.reload(shortcutswindow)

    shortcuts = dict(
        (description, accel)
        for _title, group in module.SHORTCUT_GROUPS
        for accel, description in group
    )

    assert shortcuts['Show file properties and statistics'] == accelerator


def test_save_as_is_listed():
    shortcuts = dict(
        (description, accel) for _title, group in SHORTCUT_GROUPS for accel, description in group
    )

    assert shortcuts['Save the current file under a new name'] == '<Primary><Shift>s'


@pytest.mark.parametrize(
    'is_mac, accelerator', [(True, '<Primary>slash'), (False, '<Primary>question')]
)
def test_keyboard_shortcuts_shortcut_matches_the_platform(
    monkeypatch, _restore_shortcuts_module, is_mac, accelerator
):
    # macOS reserves Cmd+? for opening the Help menu.
    monkeypatch.setattr(platform, 'is_mac', is_mac)
    module = importlib.reload(shortcutswindow)

    shortcuts = dict(
        (description, accel)
        for _title, group in module.SHORTCUT_GROUPS
        for accel, description in group
    )

    assert shortcuts['Show this Keyboard Shortcuts window'] == accelerator


@pytest.mark.parametrize(
    'description, accelerator',
    [
        ('Next Unit and Advance State', '<Control>Return'),
        ('Next Unit and Reverse State', '<Control><Shift>Return'),
        ('Jump to the language-pair selector', '<Control>Tab'),
        ('Jump to the "Navigation:" mode selector', '<Control><Shift>Tab'),
    ],
)
def test_textbox_shortcuts_use_control_on_every_platform(description, accelerator):
    # Handled by the target textbox as literal Ctrl, never Cmd on macOS.
    shortcuts = dict((desc, accel) for _title, group in SHORTCUT_GROUPS for accel, desc in group)

    assert shortcuts[description] == accelerator


@pytest.mark.parametrize(
    'lang, expected',
    [
        ('en', '_2'),
        ('ar_EG', '_٢'),
    ],
)
def test_page_numbers_use_the_ui_languages_digits(monkeypatch, lang, expected):
    # GTK titles the pages of a long section itself, as it adds them.
    from virtaal.common import pan_app

    monkeypatch.setattr(pan_app, 'ui_language', lang)
    window = ShortcutsWindow.__new__(ShortcutsWindow)
    stack = Gtk.Stack()
    stack.connect('add', window._on_page_added)
    page = Gtk.Box()

    stack.add_titled(page, 'page2', '_2')

    assert stack.child_get_property(page, 'title') == expected


@pytest.mark.parametrize(
    'accelerator, expected',
    [
        ('<Meta>o', [['⌘', 'O']]),
        ('<Meta><Shift>s', [['⇧', '⌘', 'S']]),
        ('<Control><Shift>Return', [['⌃', '⇧', '↩']]),
        ('<Alt>Left', [['⌥', '←']]),
        ('<Shift>Tab', [['⇧', '⇥']]),
        ('Escape', [['⎋']]),
        ('<Meta>f F3', [['⌘', 'F'], ['F3']]),
    ],
)
def test_mac_keycaps_use_apple_symbols_and_order(accelerator, expected):
    assert shortcutswindow.mac_keycaps(accelerator) == expected


def test_mac_keycaps_reject_an_unparseable_accelerator():
    assert shortcutswindow.mac_keycaps('<Meta>o <Bogus>') is None


def _keycap_texts(window):
    rows = []
    for label in shortcutswindow._shortcut_labels(window):
        rows.append([child.get_text() for child in label.get_children()])
    return rows


def test_mac_window_relabels_every_row_including_search_copies(monkeypatch):
    monkeypatch.setattr(platform, 'is_mac', True)
    parent = Gtk.Window()

    window = ShortcutsWindow(parent)
    rows = _keycap_texts(window)

    n_shortcuts = sum(len(group) for _title, group in SHORTCUT_GROUPS)
    assert len(rows) == 2 * n_shortcuts
    assert ['⇥'] in rows
    assert not any('+' in row or 'Shift' in row for row in rows)
    window.destroy()
    parent.destroy()


def test_other_platforms_keep_gtks_own_labels(monkeypatch):
    monkeypatch.setattr(platform, 'is_mac', False)
    parent = Gtk.Window()

    window = ShortcutsWindow(parent)
    rows = [
        [child.get_text() for child in label.get_children()]
        for label in shortcutswindow._shortcut_labels(window)
        if label.get_accelerator() == '<Shift>Tab'
    ]

    # The row and its search copy.
    assert rows == [['Shift', '+', 'Tab']] * 2
    window.destroy()
    parent.destroy()


def test_insert_suggestion_row_is_literal_ctrl_shift_on_every_platform():
    # Q15: Cmd+Shift+3, 4 and 5 are macOS screenshots; the handler tests Ctrl.
    rows = dict(row for _title, group in SHORTCUT_GROUPS for row in group)

    assert rows["<Control><Shift>1"] == "Insert the first translation suggestion at the cursor"
    assert "<Primary><Shift>1" not in rows
