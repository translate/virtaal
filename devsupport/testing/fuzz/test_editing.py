#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import editing
import pytest


class _Unrealized:
    def get_realized(self):
        return False


def test_press_skips_a_widget_with_no_window():
    # Sending a key to it segfaulted in gdk_window_get_user_data().
    editing._press(_Unrealized(), 0xFF0D)


def test_press_works_on_a_text_view():
    # Gtk.TextView.get_window() takes a window type, unlike Gtk.Widget's.
    import gi

    gi.require_version('Gdk', '3.0')
    gi.require_version('Gtk', '3.0')
    from gi.repository import Gdk, Gtk

    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    window = Gtk.Window()
    view = Gtk.TextView()
    window.add(view)
    window.show_all()
    try:
        editing._press(view, ord('a'))
    finally:
        window.destroy()
