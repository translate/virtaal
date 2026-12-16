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

# How often to look, how long a click's button must be up before it is
# replayed, and how long to wait for that at most.
_POLL_MS = 30
_RELEASE_GRACE_US = 100_000
_GIVE_UP_US = 10_000_000
_BUTTON_MASKS = {
    1: Gdk.ModifierType.BUTTON1_MASK,
    2: Gdk.ModifierType.BUTTON2_MASK,
    3: Gdk.ModifierType.BUTTON3_MASK,
}


def _now():
    return GLib.get_monotonic_time()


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
    # Where the click was, not where the pointer is by the time it's
    # replayed; and the signal's own event is freed by then.
    GLib.timeout_add(
        _POLL_MS,
        _replay_once_released,
        toplevel,
        _window_under_pointer(event),
        Gtk.get_current_event() or event.copy(),
        {'up_since': None, 'give_up': _now() + _GIVE_UP_US},
    )
    return False


def _replay_once_released(toplevel, clicked, event, wait):
    # macOS can deliver the click's release after the menu has closed,
    # and a release reaching the new menu closes it (#5339): replay once
    # the click's button has been up for a moment.
    now = _now()
    if now < wait['give_up']:
        if mouse_button_held(toplevel, event.get_button()[-1]):
            wait['up_since'] = None
            return GLib.SOURCE_CONTINUE
        if wait['up_since'] is None:
            wait['up_since'] = now
        if now - wait['up_since'] < _RELEASE_GRACE_US:
            return GLib.SOURCE_CONTINUE
    return _replay_right_click(toplevel, clicked, event)


def mouse_button_held(widget, button):
    """Whether mouse button C{button} (1-3) is still down, wherever the
    pointer is (C{widget}'s window is only what GTK reads it through) -
    only that button, so that another one held at the same time doesn't
    count."""
    # Gtk.Widget's: a TextView's own get_window() wants a window type.
    window = Gtk.Widget.get_window(widget)
    pointer = widget.get_display().get_default_seat().get_pointer()
    if window is None or pointer is None or button not in _BUTTON_MASKS:
        return False
    return bool(window.get_device_position(pointer)[-1] & _BUTTON_MASKS[button])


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
