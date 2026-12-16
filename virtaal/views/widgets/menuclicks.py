#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Right-clicks that an open popup menu would otherwise swallow.

An open Gtk.Menu holds the pointer grab, so a right-click elsewhere goes
to the menu, which only closes: no new menu opens until a second
right-click (#5325)."""

from gi.repository import Gdk, GLib, Gtk


def point_in(window, event):
    """C{event}'s position in the GdkWindow C{window}, or None if it's
    outside it."""
    if window is None:
        return None
    # Gdk.Event gives (found, x, y), a signal's Gdk.EventButton just (x, y).
    x_root, y_root = event.get_root_coords()[-2:]
    origin_x, origin_y = window.get_origin()[1:]
    x, y = int(x_root) - origin_x, int(y_root) - origin_y
    if 0 <= x < window.get_width() and 0 <= y < window.get_height():
        return x, y
    return None


def pass_on_right_clicks(menu, toplevel):
    """A right-click outside C{menu} on C{toplevel} goes, once C{menu}
    has closed, to whatever is under it: a text box opens its menu."""
    menu.connect('button-press-event', _on_menu_button_press, toplevel)


def _on_menu_button_press(menu, event, toplevel):
    # A right-click, or Ctrl-click on macOS.
    if not event.triggers_context_menu():
        return False
    if point_in(menu.get_toplevel().get_window(), event) is not None:
        return False
    # Where the click was, not where the pointer is by the time the idle
    # runs; and the signal's own event is freed by then.
    GLib.idle_add(
        _replay_right_click,
        toplevel,
        _window_under_pointer(event),
        Gtk.get_current_event() or event.copy(),
    )
    return False


def _window_under_pointer(event):
    """The GdkWindow under the pointer, and the position in it."""
    device = event.get_device()
    if device is None:
        device = Gdk.Display.get_default().get_default_seat().get_pointer()
    return device.get_window_at_position()


def _replay_right_click(toplevel, clicked, event):
    # Only on the menu's own main window (not on a part of it gone since).
    window, x, y = clicked
    toplevel_window = toplevel.get_window()
    if window is not None and toplevel_window is not None:
        if window.get_toplevel() == toplevel_window:
            _press(window, x, y, event)
    return GLib.SOURCE_REMOVE


def _press(window, x, y, like):
    origin_x, origin_y = window.get_origin()[1:]
    press = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
    button = press.button
    button.window = window
    button.button = Gdk.BUTTON_SECONDARY
    button.x, button.y = float(x), float(y)
    button.x_root, button.y_root = float(origin_x + x), float(origin_y + y)
    button.time = like.get_time()
    button.state = like.get_state()[-1]
    device = like.get_device()
    if device is not None:
        press.set_device(device)
    # Handled as a fresh right-click: on a text box, GtkSpell reads the
    # word under it and the menu opens at the pointer.
    _dispatch(press)


def _dispatch(event):
    Gtk.main_do_event(event)
