#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository import Gtk


class WordAtCursorSelector:
    """Selects the word under a right-click when nothing's already
    selected - copy/spell-checker style interactions (Look-up, Add
    Term) shouldn't require dragging out a selection first when a
    plain right-click already says which word is meant.

    connect_unit_textboxes() wires up a unit view's textboxes; the
    'populate-popup' handler then takes the text from selected_text()."""

    def __init__(self):
        self._pending_click_iter = None

    def connect_unit_textboxes(self, signal_tracker, unitview, on_populate_popup):
        """Connects on_button_press() and on_populate_popup to each of
        unitview's source and target textboxes, now or once created."""

        def connect(_unitview, textboxes):
            for textbox in textboxes:
                signal_tracker.connect(textbox, 'button-press-event', self.on_button_press)
                signal_tracker.connect(textbox, 'populate-popup', on_populate_popup)

        if unitview.sources:
            connect(unitview, unitview.sources)
        else:
            signal_tracker.connect(unitview, 'sources-created', connect)
        if unitview.targets:
            connect(unitview, unitview.targets)
        else:
            signal_tracker.connect(unitview, 'targets-created', connect)

    def on_button_press(self, textbox, event):
        # Only the click that's about to open the context menu - a
        # right-click, or Ctrl-click on macOS (#5337) - capturing every
        # click would leave a stale position behind for a later
        # keyboard-triggered menu (Shift+F10/Menu key) that never
        # involved a click at all.
        if event.triggers_context_menu():
            self._pending_click_iter = self._iter_at_event(textbox, event)
        return False

    def select_word_at_cursor(self, buf):
        """Prefers the position on_button_press() just captured over
        the buffer's own insertion-cursor mark: a right-click doesn't
        reliably move that mark first (right-clicking anywhere in a
        never-yet-clicked text box picked the word at its very start,
        not the word under the pointer).
        Falls back to the insertion mark for a menu triggered without
        a click at all (e.g. the keyboard Menu key)."""
        cursor = self._pending_click_iter
        self._pending_click_iter = None
        if cursor is None:
            cursor = buf.get_iter_at_mark(buf.get_insert())
        if not cursor.inside_word():
            return
        start = cursor.copy()
        if not start.starts_word():
            start.backward_word_start()
        end = cursor.copy()
        if not end.ends_word():
            end.forward_word_end()
        buf.select_range(start, end)

    def selected_text(self, buf):
        """buf's selection, or else the word select_word_at_cursor()
        selects, stripped; None if that leaves nothing."""
        if buf.get_has_selection():
            self._pending_click_iter = None
        else:
            self.select_word_at_cursor(buf)
        if not buf.get_has_selection():
            return None
        text = buf.get_text(*buf.get_selection_bounds(), include_hidden_chars=False)
        return text.strip() or None

    def _iter_at_event(self, textbox, event):
        bx, by = textbox.window_to_buffer_coords(
            Gtk.TextWindowType.WIDGET, int(event.x), int(event.y)
        )
        found, it = textbox.get_iter_at_location(bx, by)
        return it if found else None
