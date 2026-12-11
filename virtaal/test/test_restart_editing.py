#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import time
from types import SimpleNamespace

from gi.repository import Gtk
from test_scaffolding import TestScaffolding
from translate.misc.multistring import multistring
from translate.storage import pypo

from virtaal.controllers.placeablescontroller import PlaceablesController
from virtaal.views.widgets.storetreeview import StoreTreeView


def _settle(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)


class TestRestartEditing(TestScaffolding):
    """A resize restarts editing the current unit (StoreTreeView's
    _restart_editing()); the translator's place in it must survive."""

    def setup_class(self):
        TestScaffolding.setup_class(self)
        PlaceablesController(self.main_controller)

    def _edit(self, unit):
        builder = Gtk.Builder()
        builder.add_from_file('share/virtaal/virtaal.ui')
        view = SimpleNamespace(
            controller=SimpleNamespace(
                main_controller=SimpleNamespace(
                    view=SimpleNamespace(gui=builder),
                    lang_controller=self.main_controller.lang_controller,
                ),
                get_store=lambda: [unit],
            )
        )
        view.get_unit_celleditor = self.unit_controller.load_unit
        view.cursor = SimpleNamespace(index=0)
        treeview = StoreTreeView(view)
        view._treeview = treeview
        treeview.set_model([unit])
        window = Gtk.Window()
        window.add(treeview)
        window.resize(900, 600)
        window.show_all()
        self.path, self.column = Gtk.TreePath((0,)), treeview.get_columns()[0]
        treeview.set_cursor(self.path, self.column, start_editing=True)
        _settle()
        return window, treeview, self.unit_controller.view

    @staticmethod
    def _close(window, treeview, editor):
        # The editor is shared by the whole class: keep it out of destroy().
        if editor.get_parent() is treeview:
            treeview.remove(editor)
        _settle(0.1)
        window.destroy()

    def _restart(self, treeview):
        treeview._restart_editing(self.path, self.column)
        _settle()

    @staticmethod
    def _bounds(textbox):
        buf = textbox.buffer
        return tuple(
            buf.get_iter_at_mark(mark).get_offset()
            for mark in (buf.get_insert(), buf.get_selection_bound())
        )

    def test_the_cursor_stays_where_it_was(self):
        unit = pypo.pounit('Open the file')
        unit.target = 'Maak die lêer oop'
        window, treeview, editor = self._edit(unit)
        try:
            target = editor.targets[0]
            target.buffer.place_cursor(target.buffer.get_iter_at_offset(9))
            self._restart(treeview)
            assert target.is_focus()
            assert self._bounds(target) == (9, 9)
        finally:
            self._close(window, treeview, editor)

    def test_a_selection_stays_selected(self):
        unit = pypo.pounit('Save the document before closing it')
        unit.target = 'Stoor die lêer voor dit toegemaak word'
        window, treeview, editor = self._edit(unit)
        try:
            target = editor.targets[0]
            target.buffer.select_range(
                target.buffer.get_iter_at_offset(10), target.buffer.get_iter_at_offset(18)
            )
            # Checked before the main loop runs again: by then a selection
            # in another test process on the same display may have taken
            # PRIMARY, which collapses this one.
            treeview._restart_editing(self.path, self.column)
            assert self._bounds(target) == (10, 18)
        finally:
            self._close(window, treeview, editor)

    def test_the_second_plural_form_keeps_the_focus_and_its_cursor(self):
        unit = pypo.pounit(multistring(['%d file was saved', '%d files were saved']))
        unit.target = multistring(['%d lêer is gestoor', '%d lêers is gestoor'])
        window, treeview, editor = self._edit(unit)
        try:
            second = editor.targets[1]
            second.grab_focus()
            second.buffer.place_cursor(second.buffer.get_end_iter())
            end = second.buffer.get_char_count()
            self._restart(treeview)
            assert second.is_focus()
            assert self._bounds(second) == (end, end)
        finally:
            self._close(window, treeview, editor)

    def test_a_note_keeps_the_focus_and_its_selection(self):
        unit = pypo.pounit('Close')
        unit.addnote('A note for the translator', origin='translator')
        window, treeview, editor = self._edit(unit)
        try:
            label = editor._widgets['notes']['translator'].label
            label.grab_focus()
            label.select_region(2, 6)
            treeview._restart_editing(self.path, self.column)
            assert label.is_focus()
            assert tuple(label.get_selection_bounds()) == (True, 2, 6)
        finally:
            self._close(window, treeview, editor)

    def test_the_target_keeps_its_cursor_while_the_focus_is_elsewhere(self):
        # E.g. in the search box, which keeps the focus (#3984).
        unit = pypo.pounit('Open the file')
        unit.target = 'Maak die lêer oop'
        window, treeview, editor = self._edit(unit)
        try:
            target = editor.targets[0]
            target.buffer.place_cursor(target.buffer.get_iter_at_offset(4))
            window.set_focus(None)
            self._restart(treeview)
            assert self._bounds(target) == (4, 4)
        finally:
            self._close(window, treeview, editor)

    def test_a_state_for_another_unit_or_a_hidden_box_is_left_alone(self):
        unit = pypo.pounit('Open the file')
        unit.target = 'Maak die lêer oop'
        window, treeview, editor = self._edit(unit)
        try:
            target = editor.targets[0]
            target.buffer.place_cursor(target.buffer.get_iter_at_offset(3))
            state = editor.get_editing_state()
            target.buffer.place_cursor(target.buffer.get_start_iter())
            editor.restore_editing_state(None)
            editor.restore_editing_state(dict(state, unit=object()))
            target.get_parent().hide()
            editor.restore_editing_state(state)
            target.get_parent().show()
            assert self._bounds(target) == (0, 0)
            window.set_focus(None)
            editor._focused_unit = None
            assert editor.get_editing_state() is None
        finally:
            self._close(window, treeview, editor)
