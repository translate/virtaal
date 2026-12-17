#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import time
from types import SimpleNamespace

import pytest
from gi.repository import Gdk, GLib, Gtk

from virtaal.views.widgets import menuclicks

# Each test makes windows: destroyed afterwards, not leaked into the worker.
pytestmark = pytest.mark.usefixtures('destroy_new_windows')


def _process_events(seconds=0.2, until=None):
    """Runs the main loop for a while: the replay waits on timeouts.
    With C{until}, stops as soon as it's true, and gives it longer: a
    busy macOS runner can take more than 0.2 s to get there (#5350)."""
    end = time.monotonic() + (seconds if until is None else 10)
    while time.monotonic() < end:
        if until is not None and until():
            return
        Gtk.main_iteration_do(False)
        time.sleep(0.002)


def _replayed(menu):
    """Runs the main loop until C{menu} has passed a click on."""
    _process_events(until=lambda: menu.passed_on)


def _button_press(button, x_root=110.0, y_root=210.0):
    window = Gtk.Window()
    window.realize()
    event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
    event.button.window = window.get_window()
    event.button.button = button
    event.button.x = event.button.y = 5.0
    event.button.x_root, event.button.y_root = x_root, y_root
    event.button.time = 1234
    return event


def _screen_area(x, y, width, height):
    """A stand-in GdkWindow at (x, y) on the screen."""
    return SimpleNamespace(
        get_origin=lambda: (True, x, y), get_width=lambda: width, get_height=lambda: height
    )


@pytest.fixture
def menu(monkeypatch):
    """An open menu at (500, 500) over a main window, and the presses
    passed on after it closes."""
    menu = Gtk.Menu()
    menu_toplevel = SimpleNamespace(get_window=lambda: _screen_area(500, 500, 100, 100))
    monkeypatch.setattr(menu, 'get_toplevel', lambda: menu_toplevel)
    main_window = Gtk.Window()
    main_window.realize()
    # The pointer is 10, 12 into the main window.
    menu.under_pointer = (main_window.get_window(), 10, 12)
    monkeypatch.setattr(menuclicks, '_window_under_pointer', lambda event: menu.under_pointer)
    menu.passed_on = []
    monkeypatch.setattr(menuclicks, '_dispatch', menu.passed_on.append)
    # The click's button: up unless a test holds it; short waits.
    menu.held = False
    monkeypatch.setattr(menuclicks, 'mouse_button_held', lambda widget, button: menu.held)
    monkeypatch.setattr(menuclicks, '_POLL_MS', 5)
    monkeypatch.setattr(menuclicks, '_RELEASE_GRACE_US', 30_000)
    menuclicks.pass_on_right_clicks(menu, main_window)
    menu.main_window = main_window
    return menu


def test_a_right_click_elsewhere_goes_on_to_what_is_under_it_once_the_menu_closes(menu):
    handled = menu.emit('button-press-event', _button_press(3))

    # Left to the menu, which closes on it with its grab ...
    assert handled is False
    assert menu.passed_on == []
    _replayed(menu)
    # ... and only then the same right-click, again.
    assert len(menu.passed_on) == 1
    press = menu.passed_on[0]
    window = menu.main_window.get_window()
    origin_x, origin_y = window.get_origin()[1:]
    assert press.type == Gdk.EventType.BUTTON_PRESS
    assert press.button.button == Gdk.BUTTON_SECONDARY
    assert press.window == window
    assert (press.button.x, press.button.y) == (10.0, 12.0)
    assert press.get_root_coords()[-2:] == (origin_x + 10.0, origin_y + 12.0)
    assert press.get_time() == 1234


@pytest.mark.parametrize(
    'button, x_root, y_root',
    [(1, 110.0, 210.0), (3, 550.0, 550.0)],
    ids=['left-click', 'on the menu itself'],
)
def test_other_clicks_are_left_to_the_menu(menu, button, x_root, y_root):
    handled = menu.emit('button-press-event', _button_press(button, x_root, y_root))
    _process_events()

    assert handled is False
    assert menu.passed_on == []


def test_a_right_click_outside_the_main_window_is_not_passed_on(menu):
    other = Gtk.Window()
    other.realize()
    menu.under_pointer = (other.get_window(), 10, 12)

    menu.emit('button-press-event', _button_press(3))
    _process_events()

    assert menu.passed_on == []


def test_a_right_click_over_nothing_is_not_passed_on(menu):
    menu.under_pointer = (None, 0, 0)

    menu.emit('button-press-event', _button_press(3))
    _process_events()

    assert menu.passed_on == []


def test_the_right_click_goes_where_it_was_made_even_if_the_pointer_moves_on(menu):
    menu.emit('button-press-event', _button_press(3))
    # The pointer moves off before the menu has gone.
    menu.under_pointer = (None, 0, 0)
    _replayed(menu)

    assert len(menu.passed_on) == 1
    assert menu.passed_on[0].window == menu.main_window.get_window()


def test_a_right_click_on_a_part_of_the_window_gone_since_is_not_passed_on(menu):
    part = Gtk.EventBox(visible_window=True)
    menu.main_window.add(part)
    part.realize()
    menu.under_pointer = (part.get_window(), 1, 1)

    menu.emit('button-press-event', _button_press(3))
    part.destroy()
    _process_events()

    assert menu.passed_on == []


def test_the_click_is_replayed_only_once_its_button_is_up(menu, monkeypatch):
    # Its release would close the new menu (#5339). Driven on a set clock.
    clock = [0]
    monkeypatch.setattr(menuclicks, '_now', lambda: clock[0])
    clicked = menuclicks._window_under_pointer(None)
    wait = {'up_since': None, 'give_up': 10_000_000}

    def poll(held, at):
        menu.held, clock[0] = held, at
        return menuclicks._replay_once_released(menu.main_window, clicked, _button_press(3), wait)

    assert poll(True, 0) == GLib.SOURCE_CONTINUE
    assert poll(False, 10_000) == GLib.SOURCE_CONTINUE
    assert poll(False, 10_000 + menuclicks._RELEASE_GRACE_US - 1) == GLib.SOURCE_CONTINUE
    assert menu.passed_on == []
    assert poll(False, 10_000 + menuclicks._RELEASE_GRACE_US) == GLib.SOURCE_REMOVE
    assert len(menu.passed_on) == 1


def test_a_button_held_for_long_stops_the_wait(menu, monkeypatch):
    monkeypatch.setattr(menuclicks, '_GIVE_UP_US', 50_000)
    menu.held = True

    menu.emit('button-press-event', _button_press(3))
    _replayed(menu)

    assert len(menu.passed_on) == 1


@pytest.mark.parametrize('realized', [False, True], ids=['no window yet', 'realized'])
def test_no_mouse_button_is_held_over_a_window(realized):
    window = Gtk.Window()
    if realized:
        window.realize()

    assert menuclicks.mouse_button_held(window, 3) is False


@pytest.mark.parametrize('button, held', [(1, True), (3, False)], ids=['that one', 'another one'])
def test_only_the_clicks_own_button_counts(monkeypatch, button, held):
    # Button 1 is down: a Ctrl-click's (button 1) wait, not a right-click's.
    down = SimpleNamespace(
        get_device_position=lambda device: (None, 0, 0, Gdk.ModifierType.BUTTON1_MASK)
    )
    monkeypatch.setattr(menuclicks.Gtk.Widget, 'get_window', lambda widget: down)

    assert menuclicks.mouse_button_held(Gtk.Window(), button) is held
