#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository import Gdk, GObject, Gtk

# Positioning constants below:
# POS_CENTER_BELOW: Centers the pop-up window below the button (default).
# POS_CENTER_ABOVE: Centers the pop-up window above the button.
# POS_NW_SW: Positions the pop-up window so that its North West (top left)
#            corner is on the South West corner of the button.
# POS_NE_SE: Positions the pop-up window so that its North East (top right)
#            corner is on the South East corner of the button. RTL of POS_NW_SW
# POS_NW_NE: Positions the pop-up window so that its North West (top left)
#            corner is on the North East corner of the button.
# POS_SW_NW: Positions the pop-up window so that its South West (bottom left)
#            corner is on the North West corner of the button.
# POS_SE_NE: Positions the pop-up window so that its South East (bottom right)
#            corner is on the North East corner of the button. RTL of POS_SW_NW
POS_CENTER_BELOW, POS_CENTER_ABOVE, POS_NW_SW, POS_NE_SE, POS_NW_NE, POS_SW_NW, POS_SE_NE = range(7)

_rtl_pos_map = {
        POS_CENTER_BELOW: POS_CENTER_BELOW,
        POS_CENTER_ABOVE: POS_CENTER_ABOVE,
        POS_SW_NW: POS_SE_NE,
        POS_NW_SW: POS_NE_SE,
}


_ENTER_KEYS = (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_ISO_Enter)


def close_on_enter(menu):
    """Make Enter close C{menu} like Escape, rather than toggling the
        highlighted item - for a menu of check items, where Space already
        toggles them."""
    def on_key_press(menu, event):
        if event.keyval in _ENTER_KEYS:
            menu.cancel()
            return True
        return False
    menu.connect('key-press-event', on_key_press)


class PopupMenuButton(Gtk.ToggleButton):
    """A toggle button that displays a pop-up menu when clicked."""

    # INITIALIZERS #
    def __init__(self, label=None, menu_pos=POS_SW_NW):
        GObject.GObject.__init__(self, label=label)
        self._trigger_event = None
        self.set_relief(Gtk.ReliefStyle.NONE)
        self.set_menu(Gtk.Menu())

        if self.get_direction() == Gtk.TextDirection.LTR:
            self.menu_pos = menu_pos
        else:
            self.menu_pos = _rtl_pos_map.get(menu_pos, POS_SE_NE)

        self.connect_after('toggled', self._on_toggled)


    # ACCESSORS #
    def set_menu(self, menu):
        old_menu = getattr(self, 'menu', None)
        if old_menu is not None:
            if getattr(self, '_menu_selection_done_id', None):
                old_menu.disconnect(self._menu_selection_done_id)
            # Destroy the replaced menu now, rather than dropping the
            # reference and leaving it to Python's cyclic GC: a GC pass
            # can deallocate one of the menu's own child menuitems
            # independently, in a different order, within the same
            # collection sweep that also disposes the menu itself -
            # when the menu's own C-level destroy then cascades to that
            # already-freed child (gtk_widget_dispose ->
            # gtk_container_destroy -> gtk_menu_shell_forall), GTK
            # either logs "gtk_widget_destroy: assertion 'GTK_IS_WIDGET
            # (widget)' failed" or segfaults outright, depending on
            # timing.
            old_menu.destroy()
        self.menu = menu
        self._menu_selection_done_id = self.menu.connect('selection-done', self._on_menu_selection_done)

    def _get_text(self):
        return str(self.get_label())
    def _set_text(self, value):
        self.set_label(value)
    text = property(_get_text, _set_text)


    # METHODS #

    def popdown(self):
        self.menu.popdown()
        return True

    def show_menu(self, trigger_event=None):
        """Open the menu as a click on the button does. C{trigger_event}
            is the input event that asked for it, for a call outside its
            handling, such as from an idle callback."""
        self._trigger_event = trigger_event
        try:
            self.set_active(True)
        finally:
            self._trigger_event = None

    def popup(self):
        # default is POS_SW_NW
        menu_anchor = Gdk.Gravity.SOUTH_WEST
        widget_anchor = Gdk.Gravity.NORTH_WEST
        if self.menu_pos == POS_NW_SW:
            menu_anchor = Gdk.Gravity.NORTH_WEST
            widget_anchor = Gdk.Gravity.SOUTH_WEST
        elif self.menu_pos == POS_NE_SE:
            menu_anchor = Gdk.Gravity.NORTH_EAST
            widget_anchor = Gdk.Gravity.SOUTH_EAST
        elif self.menu_pos == POS_SE_NE:
            menu_anchor = Gdk.Gravity.SOUTH_EAST
            widget_anchor = Gdk.Gravity.NORTH_EAST
        elif self.menu_pos == POS_NW_NE:
            menu_anchor = Gdk.Gravity.NORTH_WEST
            widget_anchor = Gdk.Gravity.NORTH_EAST
        elif self.menu_pos == POS_CENTER_BELOW:
            menu_anchor = Gdk.Gravity.NORTH
            widget_anchor = Gdk.Gravity.SOUTH
        elif self.menu_pos == POS_CENTER_ABOVE:
            menu_anchor = Gdk.Gravity.SOUTH
            widget_anchor = Gdk.Gravity.NORTH

        # None: GTK uses the event being handled.
        self.menu.popup_at_widget(self, widget_anchor, menu_anchor, self._trigger_event)


    # EVENT HANDLERS #
    def _on_menu_selection_done(self, menu):
        self.set_active(False)

    def _on_toggled(self, togglebutton):
        assert self is togglebutton

        if self.get_active():
            self.popup()
        else:
            self.popdown()
