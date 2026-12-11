#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os
import tempfile
import time

from gi.repository import Gdk, Gtk

from virtaal.controllers.placeablescontroller import PlaceablesController
from virtaal.test.test_scaffolding import TestScaffolding


def _source_exists(source_id):
    from gi.repository import GLib

    return GLib.MainContext.default().find_source_by_id(source_id) is not None


class TestStoreView(TestScaffolding):
    def setup_method(self):
        self.store_controller.open_file(self.testfile[1])

    def teardown_method(self):
        self.store_controller.close_file()

    def test_open_file_loads_and_shows_the_store(self):
        view = self.store_controller.view

        assert view.store is self.store_controller.store
        assert view._treeview.get_model() is not None
        assert view.mnu_up.get_sensitive()

    def test_close_file_hides_the_view(self):
        view = self.store_controller.view

        self.store_controller.close_file()

        assert view.parent_widget.props.visible is False
        assert view.store is None
        assert not view.mnu_up.get_sensitive()

    def _start_move_burst(self):
        from gi.repository import GLib

        treeview = self.store_controller.view._treeview
        # Key repeats waiting for the next throttle tick.
        treeview._pending_move_offset = 1
        treeview._move_throttle_id = GLib.timeout_add(50, treeview._on_move_throttle)
        return treeview, treeview._move_throttle_id

    def test_close_file_cancels_a_pending_move(self):
        treeview, timer = self._start_move_burst()

        self.store_controller.close_file()

        assert treeview._move_throttle_id is None
        assert treeview._pending_move_offset == 0
        assert not _source_exists(timer)

    def test_opening_another_file_drops_a_pending_move(self):
        treeview, timer = self._start_move_burst()

        self.store_controller.open_file(self.testfile[1])

        assert treeview._move_throttle_id is None
        assert treeview._pending_move_offset == 0
        assert not _source_exists(timer)
        assert self.store_controller.cursor.index == 0

    def test_move_throttle_tick_without_a_file_does_nothing(self):
        treeview = self.store_controller.view._treeview
        self.store_controller.close_file()
        # A tick already dispatched when the file closed.
        treeview._pending_move_offset = 1
        treeview._move_throttle_id = 'timer-id'

        assert treeview._on_move_throttle() is False
        assert treeview._move_throttle_id is None
        assert treeview._pending_move_offset == 0

    def test_get_store_returns_the_current_store(self):
        view = self.store_controller.view

        assert view.get_store() is self.store_controller.store

    def test_get_unit_celleditor_delegates_to_the_controller(self, monkeypatch):
        view = self.store_controller.view
        calls = []
        monkeypatch.setattr(
            self.store_controller,
            'get_unit_celleditor',
            lambda unit: calls.append(unit) or 'editor',
        )

        result = view.get_unit_celleditor('some-unit')

        assert calls == ['some-unit']
        assert result == 'editor'

    def test_cursor_change_selects_the_new_index(self, monkeypatch):
        view = self.store_controller.view
        calls = []
        monkeypatch.setattr(view._treeview, 'select_index', lambda i, force=False: calls.append(i))

        view.cursor.index = 1

        assert calls[-1] == 1

    def test_on_style_set_applies_a_background_provider(self):
        view = self.store_controller.view
        first_provider = view._treeview_bg_provider

        view._on_style_set(self.main_controller.view.main_window)

        assert view._treeview_bg_provider is not None
        assert view._treeview_bg_provider is not first_provider

    def test_show_replaces_a_placeholder_child(self):
        view = self.store_controller.view
        view.parent_widget.remove(view._treeview)
        placeholder = Gtk.Label()
        view.parent_widget.add(placeholder)

        view.show()

        assert view._treeview.get_parent() is view.parent_widget
        assert placeholder.get_parent() is None

    def test_show_does_not_select_a_row_without_a_store(self, monkeypatch):
        view = self.store_controller.view
        self.store_controller.close_file()
        calls = []
        monkeypatch.setattr(view._treeview, 'select_index', lambda i, force=False: calls.append(i))

        view.show()

        assert calls == []

    # __init__()'s "main_window already visible" branch (line 40) is
    # deliberately left uncovered: exercising it needs a second,
    # independent MainController/main_window construction while
    # another one is potentially still alive in the same process -
    # confirmed live to segfault (real SIGSEGV inside GTK's own theme
    # reload, gtk_widget_get_screen on an invalid widget), not just an
    # intermittent pytest-xdist worker crash.


PLURAL_LAST_PO = """msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"
"Plural-Forms: nplurals=2; plural=(n != 1);\\n"

msgid "Open"
msgstr "Oop"

msgid "One file"
msgid_plural "%d files"
msgstr[0] "Een leer"
msgstr[1] "%d leers"
"""


class _ReturnEvent:
    keyval = Gdk.KEY_Return

    def get_state(self):
        return Gdk.ModifierType(0)


def _settle(frames=200):
    for _ in range(frames):
        Gtk.main_iteration_do(False)


def _wait_until(condition, what, timeout=10):
    """Run the main loop until condition() holds: a fixed number of
    iterations can end before GTK's next layout (#5145)."""
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
    assert condition(), 'Timed out waiting for %s' % what


def _settle_editing(treeview, timeout=10):
    """Settle until the tree view has restarted editing: Enter is ignored
    while that is pending, and on Windows 200 frames weren't always
    enough to get there (#5049)."""
    deadline = time.monotonic() + timeout
    while treeview._waiting_for_row_change and time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
    _settle()
    assert not treeview._waiting_for_row_change


class TestEnterOnTheLastUnit(TestScaffolding):
    """Enter with no unit to move to finishes the unit in place (#4087)."""

    def setup_class(self):
        TestScaffolding.setup_class(self)
        PlaceablesController(self.main_controller)
        self.main_controller.lang_controller.target_lang.nplurals = 2
        fd, self.path = tempfile.mkstemp(suffix='.po')
        os.write(fd, PLURAL_LAST_PO.encode('utf-8'))
        os.close(fd)

    def teardown_class(self):
        self.main_controller.view.main_window.hide()
        os.unlink(self.path)
        TestScaffolding.teardown_class(self)

    def test_enter_in_the_last_plural_form_stays_in_that_form(self):
        # It reopened the editor in the first form (#4940).
        self.store_controller.open_file(self.path)
        window = self.main_controller.view.main_window
        window.resize(800, 600)
        window.show()
        treeview = self.store_controller.view._treeview
        _settle_editing(treeview)
        self.store_controller.cursor.index = 1
        _settle_editing(treeview)
        unit_view = self.unit_controller.view
        assert unit_view.unit.hasplural()

        unit_view.targets[0].emit('key-pressed', _ReturnEvent(), 'enter')
        assert unit_view.focused_target_n == 1
        unit_view.targets[1].emit('key-pressed', _ReturnEvent(), 'enter')
        _settle_editing(treeview)

        assert self.store_controller.cursor.index == 1
        assert unit_view.focused_target_n == 1
        assert unit_view.targets[1].is_focus()


STATE_KEYS_PO = """msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"

#, fuzzy
msgid "One"
msgstr "Een"

#, fuzzy
msgid "Two"
msgstr "Twee"

#, fuzzy
msgid "Three"
msgstr "Drie"

msgid "Four"
msgstr ""

#, fuzzy
msgid "Five"
msgstr "Vyf"

msgid "Six"
msgstr "Ses"

msgid "Seven"
msgstr "Sewe"

msgid "Eight"
msgstr "Agt"
"""


class _StateKeysScaffolding(TestScaffolding):
    """The main window showing C{PO}, for pressing state keys in."""

    PO = None

    def setup_class(self):
        TestScaffolding.setup_class(self)
        PlaceablesController(self.main_controller)
        fd, self.path = tempfile.mkstemp(suffix='.po')
        os.write(fd, self.PO.encode('utf-8'))
        os.close(fd)

    def teardown_class(self):
        self.main_controller.view.main_window.hide()
        os.unlink(self.path)
        TestScaffolding.teardown_class(self)

    def setup_method(self):
        self.store_controller.open_file(self.path)
        self.window = self.main_controller.view.main_window
        self.window.resize(800, 600)
        self.window.show()
        self.treeview = self.store_controller.view._treeview
        _settle_editing(self.treeview)

    def teardown_method(self):
        self.store_controller.close_file()

    def _go_to(self, index):
        self.store_controller.cursor.index = index
        _settle_editing(self.treeview)

    def _states(self):
        return [unit.get_state_n() for unit in self.store_controller.get_store().get_units()]


class TestStateKeys(_StateKeysScaffolding):
    """Ctrl+Enter and Ctrl+Shift+Enter, pressed as real keys in the
    main window, change the state of the unit they're pressed in only
    (#5089)."""

    PO = STATE_KEYS_PO

    def _press(self, state):
        # Through the window, as GTK delivers it: accelerators match the
        # hardware keycode.
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.key.keyval = Gdk.KEY_Return
        event.key.state = state
        event.key.window = self.window.get_window()
        keymap = Gdk.Keymap.get_for_display(Gdk.Display.get_default())
        found, keys = keymap.get_entries_for_keyval(Gdk.KEY_Return)
        if found:
            event.key.hardware_keycode = keys[0].keycode
        event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        self.unit_controller.view.targets[0].grab_focus()
        _settle()
        assert self.window.emit('key-press-event', event)
        _settle_editing(self.treeview)

    def _type(self, text):
        buffer = self.unit_controller.view.targets[0].buffer
        buffer.place_cursor(buffer.get_end_iter())
        buffer.begin_user_action()
        buffer.insert_interactive_at_cursor(text, -1, True)
        buffer.end_user_action()
        _settle()

    def test_ctrl_enter_leaves_the_next_unit_alone(self):
        self._go_to(0)
        self._press(Gdk.ModifierType.CONTROL_MASK)
        assert self.store_controller.cursor.index == 1
        assert self._states()[:3] == [100, 30, 30]

        self._go_to(0)

        assert self._states()[:3] == [100, 30, 30]

    def test_ctrl_shift_enter_leaves_the_next_unit_alone(self):
        self._go_to(5)
        self._press(Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        assert self.store_controller.cursor.index == 6
        assert self._states()[5:] == [30, 100, 100]

        self._go_to(5)

        assert self._states()[5:] == [30, 100, 100]

    def test_editing_the_next_unit_keeps_its_state(self):
        self._go_to(1)
        self._press(Gdk.ModifierType.CONTROL_MASK)
        self._type('X')
        self._go_to(4)

        assert self._states()[1:3] == [100, 30]

    def test_typing_in_an_empty_next_unit_translates_it(self):
        self._go_to(2)
        self._press(Gdk.ModifierType.CONTROL_MASK)
        assert self.store_controller.cursor.index == 3
        self._type('Vier')
        self._go_to(0)

        assert self._states()[2:4] == [100, 100]


PLURAL_STATE_KEYS_PO = """msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"
"Plural-Forms: nplurals=%(nplurals)d; plural=%(plural)s;\\n"

#, fuzzy
msgid "One file"
msgid_plural "%%d files"
%(fuzzy)s
#, fuzzy
msgid "Two"
msgstr "Twee"

#, fuzzy
msgid "Three"
msgstr "Drie"

msgid "One dog"
msgid_plural "%%d dogs"
%(translated)s
msgid "Five"
msgstr "Vyf"

#, fuzzy
msgid "One cat"
msgid_plural "%%d cats"
%(partial)s"""


def _plural_po(nplurals, plural):
    forms = range(nplurals)
    return PLURAL_STATE_KEYS_PO % {
        'nplurals': nplurals,
        'plural': plural,
        'fuzzy': ''.join('msgstr[%d] "Leer %d"\n' % (n, n) for n in forms),
        'translated': ''.join('msgstr[%d] "Hond %d"\n' % (n, n) for n in forms),
        'partial': ''.join(
            'msgstr[%d] "%s"\n' % (n, 'Kat' if n < nplurals - 1 else '') for n in forms
        ),
    }


class _PluralStateKeys(_StateKeysScaffolding):
    """Ctrl+Enter and Ctrl+Shift+Enter in a plural unit change its state
    once, on the first press, and move through the forms to the next
    unit (#5093)."""

    def setup_method(self):
        super().setup_method()
        self.view = self.unit_controller.view
        self.changes = []
        change = self.view.advance_workflow_state

        def counted(offset):
            self.changes.append(offset)
            return change(offset)

        self.view.advance_workflow_state = counted

    def teardown_method(self):
        del self.view.advance_workflow_state
        super().teardown_method()

    def _press(self, state, form=None):
        if form is not None:
            self.view.focus_text_view(self.view.targets[form])
            _settle()
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.key.keyval = Gdk.KEY_Return
        event.key.state = state
        event.key.window = self.window.get_window()
        keymap = Gdk.Keymap.get_for_display(Gdk.Display.get_default())
        found, keys = keymap.get_entries_for_keyval(Gdk.KEY_Return)
        if found:
            event.key.hardware_keycode = keys[0].keycode
        event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        assert self.window.emit('key-press-event', event)
        _settle_editing(self.treeview)

    def _forms(self):
        return sum(1 for target in self.view.targets if target.get_parent().props.visible)

    def _assert_in_form(self, index, form):
        assert self.store_controller.cursor.index == index
        assert self.view.focused_target_n == form
        assert self.view.targets[form].is_focus()

    def _run_through(self, state, offset):
        forms = self._forms()
        index = self.store_controller.cursor.index
        self._press(state, form=0)
        for form in range(1, forms):
            self._assert_in_form(index, form)
            assert self.changes == [offset]
            self._press(state)
        assert self.changes == [offset]

    def test_first_ctrl_enter_changes_the_state_and_moves_to_the_next_form(self):
        self._go_to(0)
        self._press(Gdk.ModifierType.CONTROL_MASK, form=0)

        self._assert_in_form(0, 1)
        assert self.changes == [1]
        # The state is saved on leaving the unit.
        self._go_to(2)
        assert self._states()[:2] == [100, 30]

    def test_ctrl_enter_through_every_form_changes_the_state_once(self):
        self._go_to(0)
        self._run_through(Gdk.ModifierType.CONTROL_MASK, 1)

        assert self.store_controller.cursor.index == 1
        assert self._states()[:3] == [100, 30, 30]

    def test_ctrl_shift_enter_through_every_form_changes_the_state_once(self):
        self._go_to(3)
        self._run_through(Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK, -1)

        assert self.store_controller.cursor.index == 4
        assert self._states()[3:5] == [30, 100]

    def test_ctrl_shift_enter_after_ctrl_enter_reverses_once_and_moves_on(self):
        self._go_to(0)
        forms = self._forms()
        self._press(Gdk.ModifierType.CONTROL_MASK, form=0)
        self._press(Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        assert self.changes == [1, -1]
        for form in range(2, forms):
            self._assert_in_form(0, form)
            self._press(Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        assert self.changes == [1, -1]

        assert self.store_controller.cursor.index == 1
        assert self._states()[:2] == [30, 30]

    def test_ctrl_enter_after_filling_an_empty_form_translates_the_unit(self):
        # An empty form keeps the first press from translating the unit.
        self._go_to(5)
        forms = self._forms()
        self._press(Gdk.ModifierType.CONTROL_MASK, form=0)
        assert self.changes == [1]
        for _form in range(1, forms - 1):
            self._press(Gdk.ModifierType.CONTROL_MASK)
        self._assert_in_form(5, forms - 1)
        target = self.view.targets[forms - 1]
        target.buffer.place_cursor(target.buffer.get_end_iter())
        target.buffer.begin_user_action()
        target.buffer.insert_interactive_at_cursor('Katte', -1, True)
        target.buffer.end_user_action()
        _settle()
        self._press(Gdk.ModifierType.CONTROL_MASK)

        assert self.changes == [1] * forms
        self._go_to(0)
        assert self._states()[5] == 100

    def test_ctrl_enter_in_the_last_form_changes_the_state_and_moves_on(self):
        self._go_to(0)
        self._press(Gdk.ModifierType.CONTROL_MASK, form=self._forms() - 1)

        assert self.store_controller.cursor.index == 1
        assert self.changes == [1]
        assert self._states()[:2] == [100, 30]

    def test_coming_back_to_the_unit_changes_the_state_again(self):
        self._go_to(0)
        self._press(Gdk.ModifierType.CONTROL_MASK, form=0)
        self._go_to(2)
        self._go_to(0)
        self._press(Gdk.ModifierType.CONTROL_MASK, form=0)

        assert self.changes == [1, 1]

    def test_ctrl_enter_in_a_single_form_unit_moves_to_the_next_unit(self):
        self._go_to(1)
        self._press(Gdk.ModifierType.CONTROL_MASK, form=0)

        assert self.store_controller.cursor.index == 2
        assert self.changes == [1]
        assert self._states()[1:3] == [100, 30]


class TestTwoFormStateKeys(_PluralStateKeys):
    PO = _plural_po(2, '(n != 1)')

    def test_the_unit_has_two_forms(self):
        self._go_to(0)
        assert self._forms() == 2


class TestThreeFormStateKeys(_PluralStateKeys):
    PO = _plural_po(
        3, '(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2)'
    )

    def test_the_unit_has_three_forms(self):
        self._go_to(0)
        assert self._forms() == 3

    def test_alternating_keys_change_the_state_each_time(self):
        # Advance, reverse, advance.
        self._go_to(0)
        self._press(Gdk.ModifierType.CONTROL_MASK, form=0)
        self._press(Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        self._assert_in_form(0, 2)
        self._press(Gdk.ModifierType.CONTROL_MASK)

        assert self.changes == [1, -1, 1]
        assert self.store_controller.cursor.index == 1
        assert self._states()[:2] == [100, 30]


def _event_window(widget):
    """The input-only window a no-window button gets its clicks through."""
    # By owner, not by geometry: another widget's input window can have
    # the same geometry, and GTK hands an event to its window's owner
    # (#5145).
    for child in widget.get_window().get_children():
        event = Gdk.Event.new(Gdk.EventType.BUTTON_PRESS)
        event.button.window = child
        if Gtk.get_event_widget(event) is widget:
            return child
    raise AssertionError('No event window for %r' % widget)


class TestStateButtons(_PluralStateKeys):
    """After a click on a state button, Enter, Ctrl+Enter and
    Ctrl+Shift+Enter work as in the target (#5103)."""

    PO = _plural_po(2, '(n != 1)')

    def _click(self, button):
        # A real press and release, as the mouse gives them: emitting
        # "clicked" doesn't move the focus.
        # Until it is laid out, the button's input window is a 1x1 one
        # at -1,-1, off the click.
        _wait_until(
            lambda: button.get_mapped() and button.get_allocated_width() > 2,
            '%r to be laid out' % button,
        )
        window = _event_window(button)
        pointer = Gdk.Display.get_default().get_default_seat().get_pointer()
        for event_type in (Gdk.EventType.BUTTON_PRESS, Gdk.EventType.BUTTON_RELEASE):
            event = Gdk.Event.new(event_type)
            event.button.window = window
            event.button.button = 1
            event.button.x = event.button.y = 2.0
            event.button.time = Gtk.get_current_event_time()
            event.set_device(pointer)
            Gtk.main_do_event(event)
        _settle()

    def _key(self, keyval, state=Gdk.ModifierType(0)):
        event = Gdk.Event.new(Gdk.EventType.KEY_PRESS)
        event.key.keyval = keyval
        event.key.state = state
        event.key.window = self.window.get_window()
        keymap = Gdk.Keymap.get_for_display(Gdk.Display.get_default())
        found, keys = keymap.get_entries_for_keyval(keyval)
        if found:
            event.key.hardware_keycode = keys[0].keycode
        event.set_device(Gdk.Display.get_default().get_default_seat().get_keyboard())
        self.window.emit('key-press-event', event)
        _settle_editing(self.treeview)

    def _state_name(self):
        return self.view._widgets['state'].btn_popup.get_label()

    def _click_in_form(self, form, button):
        self.view.focus_text_view(self.view.targets[form])
        _settle()
        name = self._state_name()
        self._click(button)
        assert self._state_name() != name
        assert self.view.targets[form].is_focus()

    def test_enter_after_a_click_moves_to_the_next_unit(self):
        self._go_to(1)
        self._click_in_form(0, self.view._widgets['state'].btn_forward)
        self._key(Gdk.KEY_Return)

        assert self.store_controller.cursor.index == 2
        assert self._states()[1] == 100
        assert self.changes == []

    def test_ctrl_enter_after_a_click_moves_on_as_from_the_target(self):
        self._go_to(4)
        self._click_in_form(0, self.view._widgets['state'].btn_back)
        self._key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK)

        assert self.store_controller.cursor.index == 5
        assert self.changes == [1]
        assert self._states()[4] == 100

    def test_ctrl_enter_after_a_forward_click_moves_through_the_forms(self):
        # The click was this unit's change forward: no second one.
        self._go_to(0)
        self._click_in_form(0, self.view._widgets['state'].btn_forward)
        self._key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK)
        self._assert_in_form(0, 1)
        self._key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK)

        assert self.store_controller.cursor.index == 1
        assert self.changes == []
        assert self._states()[0] == 100

    def test_ctrl_shift_enter_after_a_back_click_moves_through_the_forms(self):
        self._go_to(3)
        self._click_in_form(0, self.view._widgets['state'].btn_back)
        self._key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)
        self._assert_in_form(3, 1)
        self._key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK)

        assert self.store_controller.cursor.index == 4
        assert self.changes == []
        assert self._states()[3] == 30

    def test_ctrl_enter_after_a_back_click_changes_the_state_forward(self):
        self._go_to(3)
        self._click_in_form(0, self.view._widgets['state'].btn_back)
        self._key(Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK)

        self._assert_in_form(3, 1)
        assert self.changes == [1]

    def test_enter_after_picking_a_state_from_the_list_moves_to_the_next_unit(self):
        statenav = self.view._widgets['state']
        self._go_to(1)
        self.view.focus_text_view(self.view.targets[0])
        _settle()
        # The list closes when its button loses the focus, as it does when
        # another window (another xdist worker's) takes the OS focus.
        button = statenav.btn_popup
        button.handler_block_by_func(button._on_focus_out_event)
        try:
            self._click(button)
            assert button.get_active()
            # Picking a row as a click in the list does.
            statenav.tvw_items.set_cursor(2)
            button.hide_popup()
            _settle()
        finally:
            button.handler_unblock_by_func(button._on_focus_out_event)
        assert self._state_name() == 'Translated'
        assert self.view.targets[0].is_focus()
        self._key(Gdk.KEY_Return)

        assert self.store_controller.cursor.index == 2
        assert self._states()[1] == 100

    def test_the_state_buttons_can_still_take_the_focus(self):
        statenav = self.view._widgets['state']
        for button in (statenav.btn_back, statenav.btn_popup, statenav.btn_forward):
            assert button.get_can_focus()


FAR_JUMP_PO = 'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n' + ''.join(
    '\nmsgid "Unit %d: a line of source text"\nmsgstr "Eenheid %d: \'n reël teks"\n' % (n, n)
    for n in range(800)
)


class TestFarJump(TestScaffolding):
    """A unit far from the shown rows still gets its editor (#5153)."""

    def setup_class(self):
        TestScaffolding.setup_class(self)
        PlaceablesController(self.main_controller)
        fd, self.path = tempfile.mkstemp(suffix='.po')
        os.write(fd, FAR_JUMP_PO.encode('utf-8'))
        os.close(fd)

    def teardown_class(self):
        self.main_controller.view.main_window.hide()
        os.unlink(self.path)
        TestScaffolding.teardown_class(self)

    def setup_method(self):
        self.store_controller.open_file(self.path)
        self.window = self.main_controller.view.main_window
        self.window.resize(800, 600)
        self.window.show()
        self.treeview = self.store_controller.view._treeview
        _settle_editing(self.treeview)

    def teardown_method(self):
        self.store_controller.close_file()

    def test_the_editor_is_shown_after_a_jump_to_a_far_unit(self):
        # Rows far from the shown ones have estimated heights, and
        # re-measuring the editing row cancelled its edit.
        view = self.unit_controller.view
        self.store_controller.cursor.index = 700
        _settle_editing(self.treeview)

        assert view.get_parent() is self.treeview
        assert view.targets[0].get_mapped()
