#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import time

import pytest
from gi.repository import Gdk, Gtk
from test_scaffolding import TestScaffolding
from translate.storage import pypo

from virtaal.controllers.placeablescontroller import PlaceablesController


def _settle(seconds=0.2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)


class TestUnitViewEnter(TestScaffolding):
    def setup_class(self):
        TestScaffolding.setup_class(self)
        PlaceablesController(self.main_controller)

    def setup_method(self):
        unit = pypo.pounit('Source text')
        unit.target = 'Teks'
        unit.addnote('A note from the developer', origin='developer')
        unit.addnote('A note from the translator', origin='translator')
        self.view = self.unit_controller.load_unit(unit)
        self.window = Gtk.Window()
        self.window.add(self.view)
        self.window.show_all()
        _settle()
        self.view.must_advance = False

    def teardown_method(self):
        self.window.remove(self.view)
        self.window.destroy()

    def _press(self, keyval, state=Gdk.ModifierType(0)):
        # Through the window, as GTK delivers it: key bindings match the
        # hardware keycode, not the keyval.
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.key.keyval = keyval
        event.key.state = state
        event.key.window = self.window.get_window()
        keymap = Gdk.Keymap.get_for_display(Gdk.Display.get_default())
        found, keys = keymap.get_entries_for_keyval(keyval)
        if found:
            event.key.hardware_keycode = keys[0].keycode
        seat = Gdk.Display.get_default().get_default_seat()
        event.set_device(seat.get_keyboard())
        return self.window.emit('key-press-event', event)

    def _focus_note(self, origin, select):
        label = self.view._widgets['notes'][origin].label
        label.grab_focus()
        if select:
            label.select_region(2, 6)
        _settle()
        assert self.window.get_focus() is label
        return label

    @pytest.mark.parametrize('origin', ['translator', 'programmer'])
    @pytest.mark.parametrize('select', [False, True], ids=['focused', 'selected'])
    @pytest.mark.parametrize('keyval', [Gdk.KEY_Return, Gdk.KEY_KP_Enter],
                             ids=['return', 'kp-enter'])
    def test_enter_in_a_note_moves_to_the_next_unit(self, origin, select, keyval):
        self._focus_note(origin, select)
        self._press(keyval)
        assert self.view.must_advance

    @pytest.mark.parametrize('origin', ['translator', 'programmer'])
    def test_copy_in_a_note_still_copies(self, origin):
        label = self._focus_note(origin, True)
        copied = []
        label.connect('copy-clipboard', lambda *_args: copied.append(True))
        keyval, state = Gtk.accelerator_parse('<Primary>c')
        self._press(keyval, state)
        assert copied
        assert not self.view.must_advance

    def test_enter_in_the_source_moves_to_the_next_unit(self):
        self.view.sources[0].grab_focus()
        _settle()
        self._press(Gdk.KEY_Return)
        assert self.view.must_advance
