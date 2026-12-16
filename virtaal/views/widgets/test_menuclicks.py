#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import pytest
from gi.repository import Gdk, Gtk

from virtaal.views.widgets import menuclicks

# Each test makes windows: destroyed afterwards, not leaked into the worker.
pytestmark = pytest.mark.usefixtures('destroy_new_windows')


def _process_events():
    while Gtk.events_pending():
        Gtk.main_iteration()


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
    menuclicks.pass_on_right_clicks(menu, main_window)
    menu.main_window = main_window
    return menu


def test_a_right_click_elsewhere_goes_on_to_what_is_under_it_once_the_menu_closes(menu):
    handled = menu.emit('button-press-event', _button_press(3))

    # Left to the menu, which closes on it with its grab ...
    assert handled is False
    assert menu.passed_on == []
    _process_events()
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
    _process_events()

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
