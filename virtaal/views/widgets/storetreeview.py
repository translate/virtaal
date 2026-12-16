#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import re

from gi.repository import Gdk, GLib, GObject, Gtk

from .storecellrenderer import StoreCellRenderer
from .storetreemodel import COLUMN_EDITABLE, COLUMN_UNIT, StoreTreeModel

_WORD = re.compile(r'\w+')
# How often, and how long, to wait for a new editor to be laid out.
_EDITOR_POLL_MS = 50
_EDITOR_WAIT_US = 2_000_000
# How long a button must be reported up when no release event comes.
_RELEASE_GRACE_US = 300_000


class StoreTreeView(Gtk.TreeView):
    """
    The extended C{Gtk.TreeView} we use display our units.
    This class was adapted from the old C{UnitGrid} class.
    """

    __gtype_name__ = 'StoreTreeView'

    __gsignals__ = {'modified': (GObject.SignalFlags.RUN_FIRST, None, ())}

    # INITIALIZERS #
    def __init__(self, view):
        self.view = view
        super().__init__()

        self.set_headers_visible(False)
        # self.set_direction(Gtk.TextDirection.LTR)

        self.renderer = self._make_renderer()
        self.append_column(self._make_column(self.renderer))

        self._install_callbacks()

        # This must be changed to a mutex if you ever consider
        # writing multi-threaded code. However, the motivation
        # for this horrid little variable is so dubious that you'd
        # be better off writing better code. I'm sorry to leave it
        # to you.
        self._waiting_for_row_change = 0

        # GLib.timeout_add() id for the pending debounced
        # on_configure_event() action - see that method for why.
        self._configure_timeout_id = None

        # See StoreCellRenderer.do_get_size()'s own comment - True for
        # the duration of a live resize (first configure-event to
        # debounce-settled), used there to skip expensive per-allocate
        # editor-height remeasurement until the resize actually stops.
        self.is_resizing = False
        # Set once a resize settles: restart editing after the next
        # allocation, which lays the rows out at the new width.
        self._restart_after_allocate = False
        self._restart_idle_id = None

        # Throttles rapid key-repeat navigation - see _keyboard_move() (#3805).
        self._pending_move_offset = 0
        self._pending_move_advances = False
        self._move_throttle_id = None

        # id(unit) of every row StoreCellRenderer last gave an estimated
        # (not exact) height - see _revalidate_visible_estimated_rows().
        self._estimated_unit_ids = set()
        self._visible_range_cache = None  # see get_cached_visible_range()
        self._revalidate_scheduled = False
        # GTK's own cursor moves while this is set aren't the store's.
        self._updating_rows = False
        self.connect('notify::vadjustment', self._on_vadjustment_notify)

    def _install_callbacks(self):
        self.connect('key-press-event', self._on_key_press)
        self.connect("cursor-changed", self._on_cursor_changed)
        self.connect("button-press-event", self._on_button_press)
        # Counted for a row right-click's menu: see _open_menu_in_editor().
        self._releases = 0
        self.connect("button-release-event", self._on_button_release)
        # Cancel the pending debounce timer on teardown - it would
        # otherwise fire after this widget is destroyed.
        self.connect('destroy', self._on_destroy)

        # The following connections are necessary, because Gtk+ apparently *only* uses accelerators
        # to add pretty key-bindings next to menu items and does not really care if an accelerator
        # path has a connected handler.
        mainview = self.view.controller.main_controller.view
        mainview.gui.get_object('mnu_up').connect(
            'activate', lambda *args: self._move_up(None, None, None, None)
        )
        mainview.gui.get_object('mnu_down').connect(
            'activate', lambda *args: self._move_down(None, None, None, None)
        )
        mainview.gui.get_object('mnu_pageup').connect(
            'activate', lambda *args: self._move_pgup(None, None, None, None)
        )
        mainview.gui.get_object('mnu_pagedown').connect(
            'activate', lambda *args: self._move_pgdown(None, None, None, None)
        )
        mainview.gui.get_object('mnu_first').connect(
            'activate', lambda *args: self._move_first(None, None, None, None)
        )
        mainview.gui.get_object('mnu_last').connect(
            'activate', lambda *args: self._move_last(None, None, None, None)
        )

    def _make_renderer(self):
        renderer = StoreCellRenderer(self.view)
        renderer.connect("editing-done", self._on_cell_edited, self.get_model())
        renderer.connect("modified", self._on_modified)
        return renderer

    def _make_column(self, renderer):
        column = Gtk.TreeViewColumn(None, renderer, unit=COLUMN_UNIT, editable=COLUMN_EDITABLE)
        # FIXED sizing avoids set_expand(True)'s natural-size
        # renegotiation, which could grow the column unboundedly on
        # some GTK3 builds - see do_size_allocate() for the real width.
        column.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        column.set_fixed_width(1)  # corrected on the first real size-allocate
        return column

    def do_size_allocate(self, allocation):
        # Keeps the FIXED column's width tied to this treeview's own
        # allocation (see _make_column()). Set before chaining up, so
        # this allocation already lays it out at the new width.
        changed = self._set_column_width(allocation.width)
        Gtk.TreeView.do_size_allocate(self, allocation)
        self._on_size_allocate(changed)

    def _set_column_width(self, width):
        """@returns: whether the column's width changed."""
        # A couple of pixels of margin avoids fighting a vertical
        # scrollbar for the same space; guarded on an actual change so
        # this doesn't itself trigger another reallocation.
        column = self.get_columns()[0] if self.get_columns() else None
        if not column:
            return False
        new_width = max(1, width - 2)
        if column.get_fixed_width() == new_width:
            return False
        column.set_fixed_width(new_width)
        return True

    def _on_size_allocate(self, width_changed):
        if self._restart_after_allocate and not self.is_resizing:
            self._restart_after_allocate = False
            # An editor started during an allocation stays unallocated.
            if self._restart_idle_id is None:
                self._restart_idle_id = GLib.idle_add(self._restart_editing_centred)
            width_changed = False
        # A mid-drag cell_area here is intermediate, not final -
        # defer to _on_configure_settled()'s own restore (#3595).
        if width_changed:
            if self.is_resizing:
                return
            path, editcol = self.get_cursor()
            if path is not None:
                self._restart_editing(path, editcol or self.get_columns()[0])
        self.schedule_revalidate_visible_estimated_rows()

    def _on_vadjustment_notify(self, _widget, _pspec):
        # Only assigned once this treeview is inside a Gtk.ScrolledWindow
        # (StoreView.show()), not yet at construction time.
        vadjustment = self.props.vadjustment
        if vadjustment:
            vadjustment.connect('value-changed', self._on_vscroll)

    def _on_vscroll(self, _adjustment):
        self.schedule_revalidate_visible_estimated_rows()

    def mark_row_estimated(self, unit):
        self._estimated_unit_ids.add(id(unit))

    def mark_row_measured_exactly(self, unit):
        self._estimated_unit_ids.discard(id(unit))

    def get_cached_visible_range(self):
        """The (start_index, end_index) pair get_visible_range() last
        returned, or None. StoreCellRenderer reads this instead of
        calling get_visible_range() itself - do_get_size() is called
        *by* GTK's own row-height validation, and get_visible_range()
        depends on that same in-progress row-height state, so calling
        it back from there is an unsafe reentrant call. This is only
        ever refreshed from a safe, non-reentrant context - a real
        size-allocate or scroll."""
        return self._visible_range_cache

    def schedule_revalidate_visible_estimated_rows(self):
        # Deferred, not run synchronously from the caller - this can
        # change a row's height via model.row_changed(), and so this
        # treeview's own total content height, mutating the very
        # vadjustment whose own 'value-changed' signal may still be
        # mid-dispatch in the scroll case.
        if self._revalidate_scheduled:
            return
        self._revalidate_scheduled = True
        GLib.idle_add(self._do_revalidate_visible_estimated_rows)

    def _do_revalidate_visible_estimated_rows(self):
        self._revalidate_scheduled = False
        self._revalidate_visible_estimated_rows()
        return GLib.SOURCE_REMOVE

    def _revalidate_visible_estimated_rows(self):
        """Refresh the cached visible range, then force GTK to re-query
        the height of any row within the renderer's own near-viewport
        buffer that's still carrying an estimated (not exact) height -
        see StoreCellRenderer._row_needs_exact_height(). Without the
        re-query, a row scrolled into view keeps whatever height it was
        last validated at instead of being re-measured on its own."""
        visible_range = self.get_visible_range()
        if visible_range is None:
            self._visible_range_cache = None
        else:
            start, end = visible_range
            self._visible_range_cache = (start.get_indices()[0], end.get_indices()[0])

        if not self._estimated_unit_ids or self._visible_range_cache is None:
            return
        model = self.get_model()
        if not isinstance(model, StoreTreeModel):
            return
        buffer = self.renderer.VIEWPORT_ROW_BUFFER
        start_index = max(0, self._visible_range_cache[0] - buffer)
        end_index = min(model.row_count() - 1, self._visible_range_cache[1] + buffer)
        for row in range(start_index, end_index + 1):
            unit = model.unit_at_row(row)
            if id(unit) in self._estimated_unit_ids:
                path = Gtk.TreePath((row,))
                it = model.get_iter(path)
                # The editor sets the editing row's height, and a
                # row_changed() there would cancel the edit.
                if model.get_value(it, COLUMN_EDITABLE):
                    continue
                model.row_changed(path, it)

    # METHODS #
    def select_index(self, index, force=False):
        """Select the row with the given index.
        @param force: Start editing it even if it is already selected."""
        model = self.get_model()
        if not model or not isinstance(model, StoreTreeModel):
            return
        path = model.store_index_to_path(index)
        if path is None:
            return
        newpath = Gtk.TreePath(path)
        selected = self.get_selection().get_selected()
        selected_path = (
            isinstance(selected[1], Gtk.TreeIter) and model.get_path(selected[1]) or None
        )

        if force or selected[1] is None or (selected_path and selected_path != newpath):
            self._start_editing_cycle(model, newpath)

    def _start_editing_cycle(self, model, path):
        # logging.debug('_start_editing_cycle()->self.set_cursor(path="%s")' % (path))
        # Both set_cursor() calls are needed, for Bugzilla bug 869 and for
        # search highlighting. Why is unknown: hand-test both before
        # changing either.
        #
        # No Gtk.main_iteration() flush here - it re-entered
        # UnitView.load_unit()'s signal-blocking window and
        # spuriously marked a just-opened file modified.
        self.set_cursor(path, self.get_columns()[0], start_editing=True)
        self.get_model().set_editable(path)
        # Guard against change_cursor() below (deferred via idle_add)
        # running after a different file's model is now current.
        scheduled_model = model

        def change_cursor():
            self._waiting_for_row_change -= 1
            if self.get_model() is not scheduled_model:
                return
            self.set_cursor(path, self.get_columns()[0], start_editing=True)

        self._waiting_for_row_change += 1
        GLib.idle_add(change_cursor, priority=GLib.PRIORITY_DEFAULT_IDLE)

    def refresh_current_row(self):
        """Redo the current row's editing cycle in place, without
        changing which row is selected - e.g. after a plugin has
        changed the current unit's rendered content in place (a
        terminology match appearing/disappearing, #3240). select_index()
        skips its own editing cycle when the path hasn't changed, so
        that case has to be driven directly."""
        model = self.get_model()
        if not model or not isinstance(model, StoreTreeModel):
            return
        path, _column = self.get_cursor()
        if path is None:
            return
        self._start_editing_cycle(model, path)

    def set_model(self, storemodel, rows=None):
        self._estimated_unit_ids = set()
        self._visible_range_cache = None
        if storemodel:
            model = StoreTreeModel(storemodel, rows)
        else:
            model = None
        updating_rows, self._updating_rows = self._updating_rows, True
        try:
            super().set_model(model)
        finally:
            self._updating_rows = updating_rows

    # Beyond this many rows changing, rebuilding the model is cheaper than
    # a row-inserted/row-deleted signal per row.
    MAX_INCREMENTAL_ROW_CHANGES = 100

    def set_visible_rows(self, rows):
        """Show only the units at the sorted store indices C{rows}, or every
        unit for C{None}.
        @returns: C{None} if nothing changed, else C{'changed'} or, for
            a new model, C{'rebuilt'}. Either way GTK has stopped editing."""
        model = self.get_model()
        if not isinstance(model, StoreTreeModel) or model.visible_rows == rows:
            return None
        if rows is not None:
            rows = list(rows)
        old = model.visible_rows
        if old is None or rows is None:
            changes = abs(model._store_len - len(rows if old is None else old))
        else:
            changes = len(set(old).symmetric_difference(rows))
        if changes <= self.MAX_INCREMENTAL_ROW_CHANGES:
            # GTK moves its own cursor off deleted rows; that isn't a move
            # of the store's cursor.
            self._updating_rows = True
            try:
                model.set_visible_rows(rows)
            finally:
                self._updating_rows = False
            return 'changed'
        editable = model._current_editable
        self.set_model(model._store, rows)
        self.get_model()._current_editable = editable
        return 'rebuilt'

    def _keyboard_move(self, offset, advance=False):
        """Move the cursor C{offset} units.
        @param advance: The move comes from Enter, so finish the current
        unit even when there is no unit to move to."""
        if not self.view.controller.get_store():
            return

        # We don't want to process keyboard move events until we have finished updating
        # the display after a move event. So we use this awful, awful, terrible scheme to
        # keep track of pending draw events. In reality, it should be impossible for
        # self._waiting_for_row_change to be larger than 1, but my superstition led me
        # to be safe about it.
        if self._waiting_for_row_change > 0:
            return True

        self._pending_move_offset += offset
        self._pending_move_advances = self._pending_move_advances or advance
        if self._move_throttle_id is None:
            # First move of a burst applies immediately; further
            # repeats only accumulate until the next tick (#3805).
            self._apply_pending_move()
            self._move_throttle_id = GLib.timeout_add(50, self._on_move_throttle)

        return True

    def _apply_pending_move(self):
        offset, self._pending_move_offset = self._pending_move_offset, 0
        advance, self._pending_move_advances = self._pending_move_advances, False
        old_index = self.view.cursor.index
        with self.view.controller.arriving('commit' if advance else 'step'):
            self.view.cursor.move(offset)
        if advance and offset and old_index >= 0 and self.view.cursor.index == old_index:
            # Enter at the first or last unit, or in a navigation list of
            # one: finish the unit anyway, so its workflow state is
            # applied. A plain navigation key there does nothing (#4087).
            self.view.controller.main_controller.unit_controller.finish_current_unit()
            self.refresh_current_row()

    def _on_move_throttle(self):
        if self._pending_move_offset and self.view.controller.get_store():
            self._apply_pending_move()
            return True  # keep ticking - more arrived since the last tick
        self._move_throttle_id = None
        self._pending_move_offset = 0
        self._pending_move_advances = False
        return False  # caught up - one-shot until the next burst starts

    def cancel_pending_move(self):
        """Drop moves still waiting for the throttle, e.g. when the file
        is closed or replaced."""
        if self._move_throttle_id is not None:
            GLib.source_remove(self._move_throttle_id)
            self._move_throttle_id = None
        self._pending_move_offset = 0
        self._pending_move_advances = False

    def _move_up(self, _accel_group, _acceleratable, _keyval, _modifier):
        return self._keyboard_move(-1)

    def _move_down(self, _accel_group, _acceleratable, _keyval, _modifier):
        return self._keyboard_move(1)

    def _move_pgup(self, _accel_group, _acceleratable, _keyval, _modifier):
        return self._keyboard_move(-10)

    def _move_pgdown(self, _accel_group, _acceleratable, _keyval, _modifier):
        return self._keyboard_move(10)

    def _keyboard_jump(self, last):
        """Move to the first or last unit of the navigation list."""
        if not self.view.controller.get_store():
            return
        if self._waiting_for_row_change > 0:
            return True
        cursor = self.view.cursor
        if not cursor.indices:
            return True
        # Replaces any repeats still waiting for the next throttle tick.
        self._pending_move_offset = 0
        self._pending_move_advances = False
        with self.view.controller.arriving('jump'):
            cursor.index = cursor.indices[-1] if last else cursor.indices[0]
        return True

    def _move_first(self, _accel_group, _acceleratable, _keyval, _modifier):
        return self._keyboard_jump(last=False)

    def _move_last(self, _accel_group, _acceleratable, _keyval, _modifier):
        return self._keyboard_jump(last=True)

    # EVENT HANDLERS #
    def _on_button_press(self, widget, event):
        # If the event did not happen in the treeview, but in the
        # editing widget, then the event window will not correspond to
        # the treeview's drawing window. This happens when the
        # user clicks on the edit widget. But if this happens, then
        # we don't want anything to happen, so we return True.
        if event.window != widget.get_bin_window():
            return True

        answer = self.get_path_at_pos(int(event.x), int(event.y))
        if answer is None:
            logging.debug("Not path found at (%d,%d)" % (int(event.x), int(event.y)))
            return True

        old_path, _old_column = self.get_cursor()
        path, _column, _x, _y = answer
        if old_path != path:
            index = self.get_model().path_to_store_index(path)
            clicked = None
            # A right-click, or Ctrl-click on macOS.
            if event.triggers_context_menu():
                clicked = self._text_at(path, event)
                logging.debug(
                    "storetreeview: right-click at (%d, %d) on row %s: %s",
                    event.x,
                    event.y,
                    path,
                    clicked and (clicked[1], clicked[2][clicked[3] : clicked[3] + 12]),
                )
            # A unit outside the mode's list is visited, staying in the mode.
            with self.view.controller.arriving('click'):
                self.view.cursor.visit(index)
            if clicked is not None:
                # Once the editor is in place, with the text laid out
                # differently: the clicked word's menu opens there (#5326).
                click = {
                    'deadline': GLib.get_monotonic_time() + _EDITOR_WAIT_US,
                    'releases': self._releases,
                    'time': event.time,
                    'up_since': None,
                }
                GLib.timeout_add(
                    _EDITOR_POLL_MS,
                    self._open_menu_in_editor,
                    self.get_model(),
                    index,
                    clicked,
                    click,
                )

        return True

    def _text_at(self, path, event):
        """(the row's unit, side, text as shown, offset) under the click."""
        column = self.get_columns()[0]
        model = self.get_model()
        column.cell_set_cell_data(model, model.get_iter(path), False, False)
        cell_area = self.get_cell_area(path, column)
        found = self.renderer.text_at(self, cell_area, int(event.x), int(event.y))
        return found and (self.renderer.unit, *found)

    def _on_button_release(self, _widget, _event):
        self._releases += 1
        return False

    def _open_menu_in_editor(self, model, index, clicked, click):
        unit, side, shown, offset = clicked
        if self.get_model() is not model or self.view.cursor.index != index:
            logging.debug("storetreeview: row menu dropped: another file or unit")
            return GLib.SOURCE_REMOVE
        editor = next((child for child in self.get_children() if hasattr(child, side)), None)
        if editor is not None and editor.unit is unit and not getattr(editor, side):
            return GLib.SOURCE_REMOVE
        # The one editor is reused: until it has the clicked unit, it
        # still shows the previous one's text.
        textbox = getattr(editor, side)[0] if editor is not None and editor.unit is unit else None
        if textbox is None or not textbox.get_mapped() or textbox.get_allocated_height() <= 1:
            # Not laid out yet (slower on macOS): try again, for a while.
            if GLib.get_monotonic_time() < click['deadline']:
                return GLib.SOURCE_CONTINUE
            logging.debug("storetreeview: row menu dropped: the editor wasn't ready")
            return GLib.SOURCE_REMOVE
        if not self._click_released(textbox, click):
            # The click's release would close a menu opened from the
            # keyboard: wait for it, however long it's held.
            logging.debug("storetreeview: row menu waiting for the click's release")
            return GLib.SOURCE_CONTINUE
        if 0 < offset < len(shown) and shown[offset].isspace() and not shown[offset - 1].isspace():
            # Just past a word's end: that word.
            offset -= 1
        buffer = textbox.get_buffer()
        offset = _map_offset(shown, buffer.get_text(*buffer.get_bounds(), True), offset)
        logging.debug("storetreeview: row menu at offset %s of %s", offset, side)
        if offset is not None:
            # The keyboard's menu: it opens at the cursor, beside the word,
            # and GtkSpell reads the word there.
            textbox.grab_focus()
            buffer.place_cursor(buffer.get_iter_at_offset(offset))
            _press_menu_key(textbox, click['time'])
        return GLib.SOURCE_REMOVE

    def _click_released(self, widget, click):
        """Whether the click's button release has been handled. macOS can
        report the button up before its release event arrives; a click
        replayed after another menu closed (#5325) has no release to come,
        so a button reported up for a while is enough too."""
        if self._releases > click['releases']:
            return True
        if _a_mouse_button_is_held(widget):
            click['up_since'] = None
            return False
        now = GLib.get_monotonic_time()
        if click['up_since'] is None:
            click['up_since'] = now
        return now - click['up_since'] >= _RELEASE_GRACE_US

    def _on_cell_edited(self, _cell, _path_string, must_advance, _modified, _model):
        if must_advance:
            return self._keyboard_move(1, advance=True)
        return True

    def on_configure_event(self, widget, event, *_user_args):
        # Debounced - restarting editing on every raw configure-event
        # tick during a live resize drag is wasteful.
        logging.debug("storetreeview: configure-event %dx%d", event.width, event.height)
        self.is_resizing = True
        if self._configure_timeout_id is not None:
            GLib.source_remove(self._configure_timeout_id)
        self._configure_timeout_id = GLib.timeout_add(200, self._on_configure_settled)
        return False

    def _on_configure_settled(self):
        self._configure_timeout_id = None
        self.is_resizing = False
        logging.debug("storetreeview: debounce settled, window=%s", self._window_size())
        # do_get_size() was skipping real height recomputation while
        # is_resizing was True (see its own comment) - ask GTK to
        # re-request sizes now that it's settled, so the row(s) it
        # skipped get one real, correct measurement at the final width.
        # Only the column's queue_resize() drops the rows' cached heights;
        # the tree view's own keeps them at the old width (#5076).
        column = self.get_columns()[0] if self.get_columns() else None
        if column:
            column.queue_resize()
        else:
            self.queue_resize()
        # The restore _on_size_allocate() skipped during the drag -
        # unconditional, since the column width may already match (#3595).
        # Not yet: until the rows are laid out again the cell is 1 pixel
        # wide, or still the old size (#5076).
        if column and self.get_cursor()[0] is not None:
            self._restart_after_allocate = True
        return False  # one-shot: don't repeat this GLib.timeout_add

    def _restart_editing_centred(self):
        self._restart_idle_id = None
        if self.is_resizing:
            # Another resize started: wait for it to settle.
            self._restart_after_allocate = True
            return GLib.SOURCE_REMOVE
        path, column = self.get_cursor()
        if path is not None:
            column = column or self.get_columns()[0]
            self._restart_editing(path, column)
            self.scroll_to_cell(path, column, True, 0.5, 0.0)
        return GLib.SOURCE_REMOVE

    def _restart_editing(self, path, column):
        """Re-place the editor after a resize, keeping its cursor and
        selection, without taking focus from a widget outside this tree
        view, such as the search box."""
        window = self.get_toplevel()
        focus = window.get_focus() if isinstance(window, Gtk.Window) else None
        editor = next(
            (child for child in self.get_children() if hasattr(child, 'get_editing_state')), None
        )
        state = editor.get_editing_state() if editor else None
        self.set_cursor(path, column, start_editing=True)
        if editor:
            editor.restore_editing_state(state)
        if focus is None or focus is self or focus.is_ancestor(self) or window.get_focus() is focus:
            return
        if isinstance(focus, Gtk.Entry):
            focus.grab_focus_without_selecting()
        else:
            focus.grab_focus()

    def _on_destroy(self, _widget):
        if self._configure_timeout_id is not None:
            GLib.source_remove(self._configure_timeout_id)
            self._configure_timeout_id = None
        if self._restart_idle_id is not None:
            GLib.source_remove(self._restart_idle_id)
            self._restart_idle_id = None
        self.cancel_pending_move()

    def _window_size(self):
        window = self.get_toplevel()
        if window and isinstance(window, Gtk.Window) and window.get_realized():
            return window.get_size()
        return None

    def _on_cursor_changed(self, _treeview):
        if getattr(self, '_updating_rows', False):
            return True
        path, _column = self.get_cursor()

        model = _treeview.get_model()
        if not model:
            return True

        index = model.path_to_store_index(path)
        if self.view.cursor and index != self.view.cursor.index:
            self.view.cursor.index = index

        # We defer the scrolling until GTK has finished all its current drawing
        # tasks, hence the GLib.idle_add. If we don't wait, then the TreeView
        # draws the editor widget in the wrong position. Presumably GTK issues
        # a redraw event for the editor widget at a given x-y position and then also
        # issues a TreeView scroll; thus, the editor widget gets drawn at the wrong
        # position.
        def do_scroll():
            if not self.get_cursor()[0]:
                # cursor became invalid since this was added to the idle queue
                # maybe because the file was closed since then.
                return False
            if path:
                self.scroll_to_cell(path, self.get_column(0), True, 0.5, 0.0)
            return False

        GLib.idle_add(do_scroll)
        return True

    def _on_key_press(self, _widget, _event, _data=None):
        # The TreeView does interesting things with combos like SHIFT+TAB.
        # So we're going to stop it from doing this.
        return True

    def _on_modified(self, _widget):
        self.emit("modified")
        return True


_MOUSE_BUTTONS = (
    Gdk.ModifierType.BUTTON1_MASK | Gdk.ModifierType.BUTTON2_MASK | Gdk.ModifierType.BUTTON3_MASK
)


def _a_mouse_button_is_held(widget):
    # Gtk.Widget's: a TextView's own get_window() wants a window type.
    window = Gtk.Widget.get_window(widget)
    pointer = widget.get_display().get_default_seat().get_pointer()
    if window is None or pointer is None:
        return False
    return bool(window.get_device_position(pointer)[-1] & _MOUSE_BUTTONS)


def _press_menu_key(widget, time):
    """Shift+F10 on C{widget}, which has the focus: its menu opens at its
    cursor. Pressed rather than emitting popup-menu, so that GTK has an
    event to open the menu for; at C{time}, the click's, so that the menu
    ignores the click's release as a real right-click's menu does."""
    keys = Gdk.Keymap.get_for_display(widget.get_display()).get_entries_for_keyval(Gdk.KEY_F10)
    window = widget.get_toplevel().get_window()
    if not keys[0] or window is None:
        widget.emit('popup-menu')
        return
    press = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
    key = press.key
    key.window = window
    key.keyval = Gdk.KEY_F10
    key.hardware_keycode = keys[1][0].keycode
    key.state = Gdk.ModifierType.SHIFT_MASK
    key.time = time
    press.set_device(widget.get_display().get_default_seat().get_keyboard())
    Gtk.main_do_event(press)


def _map_offset(shown, text, offset):
    """The offset in C{text} of the character at C{offset} in C{shown},
    the same text as a row shows it, or None if it isn't in a word.

    Matched by word - the same occurrence of the clicked word - since the
    row and the editor differ around it: a row adds pilcrows, and the
    editor shows some placeables as widgets (one object character)."""
    clicked = next((m for m in _WORD.finditer(shown) if m.start() <= offset < m.end()), None)
    if clicked is None:
        return None
    word = clicked.group()
    nth = sum(1 for m in _WORD.finditer(shown[: clicked.start()]) if m.group() == word)
    found = [m for m in _WORD.finditer(text) if m.group() == word]
    if not found:
        return None
    return found[min(nth, len(found) - 1)].start() + offset - clicked.start()
