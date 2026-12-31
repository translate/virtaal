#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Tests for the Python console plug-in. PythonConsole needs no Virtaal
scaffolding to construct, so the key tests drive its key-press dispatch
(__key_press_event_cb) directly with a minimal fake Gdk.Event."""

import sys
import warnings
from types import SimpleNamespace

import pytest
from gi.repository import Gdk, GLib, Gtk

from virtaal.common.platform import platform
from virtaal.plugins._python_console import Plugin, PythonConsole


class _FakeEvent:
    def __init__(self, keyval, state=0):
        self.keyval = keyval
        self._state = state

    def get_state(self):
        return self._state


def _send(console, keyval, state=0):
    # __key_press_event_cb is name-mangled (double leading underscore).
    # Calling it directly, rather than through a real signal emission,
    # means the history Up/Down handlers' stop_emission_by_name() has no
    # live emission to stop and logs a GLib warning - harmless here, but
    # pytest-xdist can't serialize that particular warning class back to
    # the master process (a PyGObject/xdist incompatibility), which
    # crashes the worker. Suppress it rather than let it escape.
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return console._PythonConsole__key_press_event_cb(console.view, _FakeEvent(keyval, state))


def _text(console):
    buf = console.view.get_buffer()
    return buf.get_text(buf.get_start_iter(), buf.get_end_iter(), True)


def test_ctrl_d_destroys_the_console():
    console = PythonConsole(namespace={})
    destroyed = []
    console.destroy_cb = lambda: destroyed.append(True)

    result = _send(console, Gdk.KEY_d, Gdk.ModifierType.CONTROL_MASK)

    assert destroyed == [True]
    assert result is None


def test_exit_destroys_the_console():
    console = PythonConsole(namespace={})
    destroyed = []
    console.destroy_cb = lambda: destroyed.append(True)
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), "exit()")

    _send(console, Gdk.KEY_Return)

    assert destroyed == [True]
    assert _text(console) == '>>> exit()\n'  # no new prompt


def test_an_error_is_shown_and_the_console_stays():
    console = PythonConsole(namespace={})
    destroyed = []
    console.destroy_cb = lambda: destroyed.append(True)
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), "1 / 0")

    _send(console, Gdk.KEY_Return)

    assert destroyed == []
    assert "ZeroDivisionError" in _text(console)


def test_return_evaluates_the_command_and_prints_its_result():
    console = PythonConsole(namespace={})
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), "1 + 1")

    result = _send(console, Gdk.KEY_Return)

    assert result is True
    assert _text(console) == '>>> 1 + 1\n2\n>>> '
    assert console.current_command == ''
    assert console.history == ['1 + 1', '']


def test_consoles_without_a_namespace_do_not_share_one():
    first = PythonConsole()
    first.view.get_buffer().insert(first.view.get_buffer().get_end_iter(), "x = 1")
    _send(first, Gdk.KEY_Return)

    second = PythonConsole()

    assert first.namespace['x'] == 1
    assert 'x' not in second.namespace
    assert second.namespace['__history__'] is second.history


def test_return_on_an_unfinished_block_command_stays_in_block_mode():
    console = PythonConsole(namespace={})
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), "if True:")

    result = _send(console, Gdk.KEY_Return)

    assert result is True
    assert console.block_command is True
    assert _text(console) == '>>> if True:\n... '


def test_return_on_a_blank_line_ends_a_block_command_and_runs_it():
    console = PythonConsole(namespace={})
    buf = console.view.get_buffer()
    buf.insert(buf.get_end_iter(), "if True:")
    _send(console, Gdk.KEY_Return)
    buf.insert(buf.get_end_iter(), "    pass")
    _send(console, Gdk.KEY_Return)
    assert console.block_command is True  # still open before the blank line

    result = _send(console, Gdk.KEY_Return)

    assert result is True
    assert console.block_command is False
    assert console.current_command == ''
    assert _text(console) == '>>> if True:\n...     pass\n... \n>>> '


def test_ctrl_return_inserts_a_continuation_line_without_running():
    console = PythonConsole(namespace={})
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), "  x = 1")

    result = _send(console, Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK)

    assert result is True
    assert console.current_command == '  x = 1\n'
    assert _text(console) == '>>>   x = 1\n...   '  # keeps the previous line's indentation


def test_history_up_and_down_navigate_previous_commands():
    console = PythonConsole(namespace={})
    buf = console.view.get_buffer()
    buf.insert(buf.get_end_iter(), "first")
    _send(console, Gdk.KEY_Return)
    buf.insert(buf.get_end_iter(), "second")
    _send(console, Gdk.KEY_Return)

    _send(console, Gdk.KEY_Up)
    assert console.get_command_line() == 'second'

    _send(console, Gdk.KEY_Up)
    assert console.get_command_line() == 'first'

    _send(console, Gdk.KEY_Down)
    assert console.get_command_line() == 'second'


def test_left_at_the_input_mark_blocks_moving_into_the_prompt():
    console = PythonConsole(namespace={})
    buf = console.view.get_buffer()
    buf.place_cursor(buf.get_iter_at_mark(buf.get_mark("input")))

    assert _send(console, Gdk.KEY_Left) is True


def test_left_elsewhere_in_the_command_line_is_unblocked():
    console = PythonConsole(namespace={})
    buf = console.view.get_buffer()
    buf.insert(buf.get_end_iter(), "abc")
    buf.place_cursor(buf.get_end_iter())

    assert _send(console, Gdk.KEY_Left) is False


def test_home_moves_the_cursor_to_the_input_mark():
    console = PythonConsole(namespace={})
    buf = console.view.get_buffer()
    buf.insert(buf.get_end_iter(), "hello")

    result = _send(console, Gdk.KEY_Home)

    assert result is True
    cursor = buf.get_iter_at_mark(buf.get_insert())
    inp = buf.get_iter_at_mark(buf.get_mark("input"))
    assert cursor.equal(inp)


def test_shift_home_selects_back_to_the_input_mark():
    console = PythonConsole(namespace={})
    buf = console.view.get_buffer()
    buf.insert(buf.get_end_iter(), "hello")

    result = _send(console, Gdk.KEY_Home, Gdk.ModifierType.SHIFT_MASK)

    assert result is True
    start, end = buf.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (4, 9)


# NumLock (MOD2) and CapsLock (LOCK) are part of the event state while on.
NOT_MAC = pytest.mark.skipif(platform.is_mac, reason="MOD2 is Command on macOS")
LOCKS = [
    pytest.param(Gdk.ModifierType.MOD2_MASK, id='NumLock', marks=NOT_MAC),
    pytest.param(Gdk.ModifierType.LOCK_MASK, id='CapsLock'),
]


@pytest.mark.parametrize(
    ('lock', 'keyval'),
    # CapsLock makes the keyval upper case.
    [
        pytest.param(Gdk.ModifierType.MOD2_MASK, Gdk.KEY_d, id='NumLock', marks=NOT_MAC),
        pytest.param(Gdk.ModifierType.LOCK_MASK, Gdk.KEY_D, id='CapsLock'),
    ],
)
def test_ctrl_d_with_a_lock_on_destroys_the_console(lock, keyval):
    console = PythonConsole(namespace={})
    destroyed = []
    console.destroy_cb = lambda: destroyed.append(True)

    _send(console, keyval, Gdk.ModifierType.CONTROL_MASK | lock)

    assert destroyed == [True]


@pytest.mark.parametrize('lock', LOCKS)
def test_ctrl_return_with_a_lock_on_inserts_a_continuation_line(lock):
    console = PythonConsole(namespace={})
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), "x = 1")

    _send(console, Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK | lock)

    assert _text(console) == '>>> x = 1\n... '


@pytest.mark.parametrize('lock', LOCKS)
def test_shift_home_with_a_lock_on_selects_back_to_the_input_mark(lock):
    console = PythonConsole(namespace={})
    buf = console.view.get_buffer()
    buf.insert(buf.get_end_iter(), "hello")

    _send(console, Gdk.KEY_Home, Gdk.ModifierType.SHIFT_MASK | lock)

    start, end = buf.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (4, 9)


def test_unhandled_key_falls_through():
    console = PythonConsole(namespace={})

    assert _send(console, Gdk.KEY_a) is None


def test_writelines_to_stdout_prints_each_line_unchanged():
    console = PythonConsole(namespace={})
    console.view.get_buffer().insert(
        console.view.get_buffer().get_end_iter(), "import sys; sys.stdout.writelines(['a\\n', 'b'])"
    )

    _send(console, Gdk.KEY_Return)

    assert _text(console) == ">>> import sys; sys.stdout.writelines(['a\\n', 'b'])\na\nb>>> "


def _main_controller():
    menu = Gtk.Menu()
    main_window = Gtk.Window()
    synced = []
    view = SimpleNamespace(
        gui=SimpleNamespace(get_object={'menu_view': menu}.get),
        main_window=main_window,
        add_accel_group=main_window.add_accel_group,
        sync_menubar=lambda: synced.append(True),
    )
    controller = SimpleNamespace(view=None)
    focused = []
    return SimpleNamespace(
        view=view,
        store_controller=controller,
        unit_controller=controller,
        mode_controller=SimpleNamespace(_focus_translation=lambda: focused.append(True)),
        menu=menu,
        synced=synced,
        focused=focused,
    )


@pytest.fixture
def presented(monkeypatch):
    windows = []
    present = Gtk.Window.present
    monkeypatch.setattr(Gtk.Window, 'present', lambda w: windows.append(w) or present(w))
    return windows


@pytest.fixture
def main_controller(destroy_new_windows):
    return _main_controller()


def test_disabling_the_plugin_removes_its_window_menu_item_and_shortcut(main_controller):
    mc = main_controller
    plugin = Plugin('_python_console', mc)
    plugin.show_console()
    window = plugin.window
    destroyed = []
    window.connect('destroy', lambda w: destroyed.append(w))

    plugin.destroy()

    assert destroyed == [window]
    assert plugin.window is None
    assert plugin.menuitem not in mc.menu.get_children()
    assert plugin.accel_group not in Gtk.accel_groups_from_object(mc.view.main_window)
    assert mc.synced == [True]
    plugin.menuitem.activate()
    assert plugin.window is None


@pytest.mark.parametrize(
    ('keyval', 'state', 'command'),
    [(Gdk.KEY_d, Gdk.ModifierType.CONTROL_MASK, ''), (Gdk.KEY_Return, 0, 'exit()')],
    ids=['Ctrl+D', 'exit()'],
)
def test_closing_the_console_closes_its_window(main_controller, keyval, state, command):
    plugin = Plugin('_python_console', main_controller)
    plugin.show_console()
    window = plugin.window
    console = window.get_child()
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), command)
    destroyed = []
    window.connect('destroy', lambda w: destroyed.append(w))

    _send(console, keyval, state)

    assert destroyed == [window]
    assert plugin.window is None
    console.destroy()  # a second close does nothing


def test_opening_the_console_gives_it_the_focus(main_controller, presented):
    # #5450: typing stayed in the translation until the console was clicked.
    plugin = Plugin('_python_console', main_controller)

    plugin.show_console()
    plugin.show_console()  # again while it's open, behind the main window

    assert presented == [plugin.window, plugin.window]
    assert plugin.window.get_focus() is plugin.console.view


@pytest.mark.parametrize(
    ('keyval', 'state', 'command'),
    [(Gdk.KEY_d, Gdk.ModifierType.CONTROL_MASK, ''), (Gdk.KEY_Return, 0, 'exit()')],
    ids=['Ctrl+D', 'exit()'],
)
def test_closing_the_console_gives_the_focus_back(
    main_controller, presented, keyval, state, command
):
    plugin = Plugin('_python_console', main_controller)
    plugin.show_console()
    console = plugin.console
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), command)
    del presented[:]

    _send(console, keyval, state)

    assert presented == [main_controller.view.main_window]
    assert main_controller.focused == [True]


def test_closing_the_console_window_gives_the_focus_back(main_controller, presented):
    plugin = Plugin('_python_console', main_controller)
    plugin.show_console()
    del presented[:]

    plugin.window.destroy()

    assert presented == [main_controller.view.main_window]
    assert main_controller.focused == [True]


def test_disabling_the_plugin_leaves_the_focus_alone(main_controller, presented):
    plugin = Plugin('_python_console', main_controller)
    plugin.show_console()
    del presented[:]

    plugin.destroy()

    assert presented == []
    assert main_controller.focused == []


def _run_idle_callbacks(monkeypatch):
    # Each command scrolls to the end from an idle callback; an exception
    # there goes to sys.excepthook, not to the caller.
    errors = []
    monkeypatch.setattr(sys, 'excepthook', lambda *exc: errors.append(exc[1]))
    context = GLib.MainContext.default()
    while context.iteration(False):
        pass
    return errors


def test_return_scrolls_to_the_end_without_error(monkeypatch):
    console = PythonConsole(namespace={})
    console.view.get_buffer().insert(console.view.get_buffer().get_end_iter(), "1")
    _run_idle_callbacks(monkeypatch)

    _send(console, Gdk.KEY_Return)

    assert _run_idle_callbacks(monkeypatch) == []
    assert _text(console) == '>>> 1\n1\n>>> '


def test_eval_of_a_string_displays_the_command_and_its_result(monkeypatch):
    console = PythonConsole(namespace={})

    console.eval("1 + 1", display_command=True)

    assert _run_idle_callbacks(monkeypatch) == []
    assert _text(console) == '>>> 1 + 1\n2\n>>> '


def test_eval_of_a_list_runs_each_command(monkeypatch):
    console = PythonConsole(namespace={})

    console.eval(["x = 2", "x * 3"], display_command=True)

    assert _run_idle_callbacks(monkeypatch) == []
    assert _text(console) == '>>> x = 2\n>>> x * 3\n6\n>>> '
