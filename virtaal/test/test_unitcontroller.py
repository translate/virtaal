#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os
import tempfile

import pytest
from gi.repository import Gdk, GLib, Gtk
from test_scaffolding import TestScaffolding
from translate.storage import factory, workflow

from virtaal.controllers.placeablescontroller import PlaceablesController
from virtaal.views import placeablesguiinfo, theme
from virtaal.views.theme import current_theme


class TestUnitController(TestScaffolding):
    def test_get_target(self):
        # The unit indexes below differ by 1, because the StoreModel class (and thus the rest of Virtaal)
        # ignores PO headers (and other untranslatable units), whereas the Toolkit's stores do not.

        test_unit = self.trans_store.getunits()[1]
        self.unit_controller.load_unit(test_unit)

        assert (
            str(self.unit_controller.view.targets[0].elem) == self.trans_store.getunits()[1].target
        )

    def test_set_target(self):
        test_unit = self.trans_store.getunits()[1]
        self.unit_controller.load_unit(test_unit)

        self.unit_controller.set_unit_target(
            0,
            [
                'Test',
            ],
        )
        assert str(self.unit_controller.view.targets[0].elem) == 'Test'

    def test_cut_disabled_without_a_selection(self, monkeypatch):
        # #1021: Cut used to stay enabled the whole time a textbox had
        # focus. Copy stays enabled: with nothing selected it copies the
        # source (#3963).
        test_unit = self.trans_store.getunits()[1]
        view = self.unit_controller.load_unit(test_unit)
        monkeypatch.setattr(view.targets[0], 'is_focus', lambda: True)

        view._update_edit_menu_sensitivity()

        assert not view.mnu_cut.get_sensitive()
        assert view.mnu_copy.get_sensitive()
        assert view.mnu_paste.get_sensitive()  # no selection needed to paste

    def test_cut_copy_enabled_with_a_selection_in_the_target(self, monkeypatch):
        if not getattr(self.main_controller, 'placeables_controller', None):
            PlaceablesController(self.main_controller)

        test_unit = self.trans_store.getunits()[1]
        view = self.unit_controller.load_unit(test_unit)
        target = view.targets[0]
        target.set_text('some text')
        buf = target.get_buffer()
        buf.select_range(buf.get_start_iter(), buf.get_end_iter())
        monkeypatch.setattr(target, 'is_focus', lambda: True)

        view._update_edit_menu_sensitivity()

        assert view.mnu_cut.get_sensitive()
        assert view.mnu_copy.get_sensitive()

    def test_copy_but_not_cut_enabled_for_a_selection_in_a_source(self, monkeypatch):
        # Sources aren't editable - Cut never applies to them, even
        # with text selected.
        if not getattr(self.main_controller, 'placeables_controller', None):
            PlaceablesController(self.main_controller)

        # A different unit than the other tests here use - load_unit()
        # no-ops if asked to reload whatever's already showing, which
        # would leave a stale/empty source buffer since these tests
        # share one UnitController across the whole class.
        test_unit = self.trans_store.getunits()[2]
        view = self.unit_controller.load_unit(test_unit)
        source = view.sources[0]
        buf = source.get_buffer()
        buf.select_range(buf.get_start_iter(), buf.get_end_iter())
        monkeypatch.setattr(source, 'is_focus', lambda: True)

        view._update_edit_menu_sensitivity()

        assert not view.mnu_cut.get_sensitive()
        assert view.mnu_copy.get_sensitive()
        assert not view.mnu_paste.get_sensitive()  # can't paste into a source

    def _assert_initial_cursor_position(self, text, expected_marked):
        """expected_marked is text with a '|' inserted at the offset
        _get_editing_start_tree_offset() returns."""
        if not getattr(self.main_controller, 'placeables_controller', None):
            PlaceablesController(self.main_controller)

        test_unit = self.trans_store.getunits()[1]
        view = self.unit_controller.load_unit(test_unit)
        target = view.targets[0]
        target.set_text(text)

        pos = view._get_editing_start_tree_offset(target.elem)

        assert text[:pos] + '|' + text[pos:] == expected_marked

    def test_initial_cursor_skips_a_leading_newline(self):
        # translate/virtaal#1841
        self._assert_initial_cursor_position("\nSome text", "\n|Some text")

    def test_initial_cursor_skips_a_leading_xml_tag(self):
        # translate/virtaal#1841
        self._assert_initial_cursor_position("<b>bold</b>", "<b>|bold</b>")

    def test_initial_cursor_goes_to_the_end_after_a_lone_xml_tag(self):
        self._assert_initial_cursor_position("<b>", "<b>|")

    def test_initial_cursor_skips_a_recognised_python_format_specifier(self):
        # translate/virtaal#1841
        self._assert_initial_cursor_position("%s files copied", "%s| files copied")

    def test_initial_cursor_skips_a_recognised_qt_format_specifier(self):
        self._assert_initial_cursor_position("%1 files copied", "%1| files copied")

    def test_initial_cursor_goes_to_the_end_when_the_whole_string_is_a_placeable(self):
        self._assert_initial_cursor_position("%s", "%s|")

    def test_initial_cursor_lands_mid_token_for_an_unrecognised_percent_sequence(self):
        """#1841's reported "%B" case: %B isn't a valid Python or Qt
        format specifier, so translate-toolkit doesn't recognise it as
        a placeable at all - it's just punctuation followed by a word
        character, and the cursor lands between them. Documenting the
        actual (still slightly awkward) behaviour, not asserting it's
        fixed - it isn't, and it isn't a bug in this function either."""
        self._assert_initial_cursor_position("%B", "%|B")

    def test_initial_cursor_is_a_buffer_offset_past_a_leading_pilcrow(self):
        # The buffer has the pilcrow widget before the line break.
        if not getattr(self.main_controller, 'placeables_controller', None):
            PlaceablesController(self.main_controller)
        view = self.unit_controller.load_unit(self.trans_store.getunits()[1])
        target = view.targets[0]
        target.set_text("\nSome text")

        pos = view._get_editing_start_pos(target)

        assert target.buffer.get_iter_at_offset(pos).get_char() == 'S'

    def test_advance_workflow_state_on_a_freshly_loaded_unit(self):
        """load_unit() left the state-nav widget's own selection
        unset - move_state() (Ctrl+Enter, Ctrl+Shift+Enter, and the
        Navigation menu's equivalent items) crashed with TypeError on
        the very first attempt on any freshly loaded unit."""
        test_unit = self.trans_store.getunits()[1]
        view = self.unit_controller.load_unit(test_unit)
        view.advance_workflow_state(1)  # must not raise

    def test_load_unit_builds_the_state_names_once(self, monkeypatch):
        from translate.storage import pypo

        calls = []
        real = self.unit_controller.get_unit_state_names

        def counting(unit=None):
            calls.append(unit)
            return real(unit)

        monkeypatch.setattr(self.unit_controller, 'get_unit_state_names', counting)
        # UnitView.load_unit() asks for the names itself - count only the
        # controller's own calls, made before it.
        view = self.unit_controller.view
        before_view = []
        real_view_load = view.load_unit

        def recording_view_load(unit):
            before_view.append(len(calls))
            return real_view_load(unit)

        monkeypatch.setattr(view, 'load_unit', recording_view_load)
        unit = pypo.pofile().addsourceunit("State names test string")
        self.unit_controller.load_unit(unit)

        assert before_view == [1]
        names = self.unit_controller._unit_state_names
        assert [s.name for s in unit._workflow.states] == [
            names[state_id] for state_id in sorted(unit.STATE) if unit.STATE[state_id][0] >= 0
        ]

    def test_load_unit_leaves_the_unit_state_alone(self, monkeypatch):
        from translate.storage import pypo

        unit = pypo.pofile().addsourceunit("Reset test string")
        unit.target = "Reset test string, translated"
        unit.markfuzzy(True)
        calls = []
        monkeypatch.setattr(unit, 'set_state_n', lambda value: calls.append(value))

        self.unit_controller.load_unit(unit)

        assert calls == []
        assert unit.isfuzzy()

    def test_advance_workflow_state_alone_does_not_persist(self):
        """advance_workflow_state() only moves the state-nav widget's
        own selection - the real underlying unit state is only written
        once editing finishes (UnitController._unit_done(), fired when
        loading the next unit after finish_editing_and_advance()/
        editing_done() - not exercised by this lightweight harness, but
        verified live end to end). The Navigation menu's combined
        actions must call both, not just the state change."""
        test_unit = self.trans_store.getunits()[1]
        test_unit.target = 'A translation'
        view = self.unit_controller.load_unit(test_unit)
        view.modified()  # marks the unit modified, as a real edit would

        before = test_unit.get_state_id()
        view.advance_workflow_state(1)
        assert test_unit.get_state_id() == before, (
            "advance_workflow_state() alone shouldn't persist to the real unit yet"
        )

    def test_advance_workflow_state_records_an_undoable_state_change(self):
        # Not one of the shared units: leaving it commits the picked state.
        from translate.storage import pypo

        test_unit = pypo.pofile().addsourceunit("Advanced state test string")
        test_unit.target = "Advanced state test string, translated"
        view = self.unit_controller.load_unit(test_unit)
        self.undo_controller.model.clear()
        before_state = test_unit._current_state
        before_sticky = test_unit._state_sticky

        view.advance_workflow_state(-1)  # already-translated unit moves back a step

        assert test_unit._current_state != before_state
        assert self.undo_controller.model.pop() == {
            'kind': 'state',
            'unit': test_unit,
            'from_state': before_state,
            'from_sticky': before_sticky,
            'to_state': test_unit._current_state,
        }

    def test_restore_state_reapplies_state_and_stickiness_without_recording_again(self):
        # Not one of the shared units: leaving it commits the restored state.
        from translate.storage import pypo

        test_unit = pypo.pofile().addsourceunit("Restored state test string")
        test_unit.target = "Restored state test string, translated"
        self.unit_controller.load_unit(test_unit)
        self.undo_controller.model.clear()

        self.unit_controller.restore_state(workflow.StateEnum.NEEDS_REVIEW, True)

        assert test_unit._current_state == workflow.StateEnum.NEEDS_REVIEW
        assert test_unit._state_sticky is True
        assert self.undo_controller.model.undo_stack == []

    def test_a_restored_state_is_committed_when_the_unit_is_left(self):
        # Undoing a state pick on a unit that was left and loaded again
        # (Ctrl+Enter on the last unit reloads it): nothing else marks it
        # modified, and only a modified unit's state is committed.
        from translate.storage import pypo

        fuzzy_unit = pypo.pofile().addsourceunit("Fuzzy test string")
        fuzzy_unit.target = "Fuzzy test string, translated"
        fuzzy_unit.markfuzzy(True)
        self.unit_controller.load_unit(fuzzy_unit)

        self.unit_controller.restore_state(workflow.StateEnum.UNREVIEWED, False)
        self.unit_controller._unit_done(None, fuzzy_unit)

        assert not fuzzy_unit.isfuzzy()

    def _plural_unit(self, fuzzy=False):
        from translate.storage import pypo

        store = pypo.pofile.parsestring(
            b'msgid ""\nmsgstr ""\n"Plural-Forms: nplurals=2; plural=(n != 1);\\n"\n\n'
            + (b'#, fuzzy\n' if fuzzy else b'')
            + b'msgid "One file"\nmsgid_plural "%d files"\n'
            + (b'msgstr[0] "1"\nmsgstr[1] ""\n' if fuzzy else b'msgstr[0] ""\nmsgstr[1] ""\n')
        )
        unit = [u for u in store.units if not u.isheader()][0]
        self.unit_controller.load_unit(unit)
        return unit

    def _type(self, unit, forms):
        """Edit the target and let the state timer run."""
        unit.target = forms
        unit._modified = True
        self.unit_controller._correct_empty_state(unit)

    def test_a_partly_translated_plural_needs_work_while_typing(self):
        # #4237: a plural with an empty form compiles to a blank string
        # unless it's fuzzy.
        unit = self._plural_unit()

        self._type(unit, ['1', ''])

        assert unit._current_state == workflow.StateEnum.NEEDS_WORK

    def test_filling_every_form_moves_an_automatic_needs_work_to_translated(self):
        unit = self._plural_unit()
        self._type(unit, ['1', ''])

        self._type(unit, ['1', '2'])

        assert unit._current_state == workflow.StateEnum.UNREVIEWED

    def test_emptying_a_form_of_a_translated_plural_makes_it_need_work(self):
        unit = self._plural_unit()
        self._type(unit, ['1', '2'])

        self._type(unit, ['1', ''])

        assert unit._current_state == workflow.StateEnum.NEEDS_WORK

    def test_filling_every_form_keeps_a_fuzzy_from_the_file(self):
        unit = self._plural_unit(fuzzy=True)

        self._type(unit, ['1', '2'])

        assert unit._current_state == workflow.StateEnum.NEEDS_WORK

    def test_filling_every_form_keeps_a_picked_needs_work(self):
        unit = self._plural_unit()
        self._type(unit, ['1', ''])
        self.unit_controller.set_current_state(workflow.StateEnum.NEEDS_WORK, from_user=True)

        self._type(unit, ['1', '2'])

        assert unit._current_state == workflow.StateEnum.NEEDS_WORK

    def test_a_partly_translated_plural_left_before_the_timer_is_fuzzy(self):
        unit = self._plural_unit()
        unit.target = ['1', '']
        unit._modified = True

        self.unit_controller._unit_done(None, unit)

        assert unit.isfuzzy()
        assert unit.target.strings == ['1', '']

    def test_correct_empty_state_attaches_state_after_to_the_undo_entry(self):
        # translate/virtaal#1886: the text-change entry an edit already
        # pushed must learn what the automatic correction changed the
        # state to - see test_undocontroller.py for the actual
        # undo/redo restoration this feeds into.
        from translate.storage import pypo

        fuzzy_unit = pypo.pofile().addsourceunit("Fuzzy test string")
        fuzzy_unit.target = "Fuzzy test string, translated"
        fuzzy_unit.markfuzzy(True)
        fuzzy_unit._modified = False
        self.unit_controller.load_unit(fuzzy_unit)
        self.undo_controller.model.clear()
        before_state = fuzzy_unit._current_state
        assert before_state != workflow.StateEnum.EMPTY

        self.undo_controller._on_unit_delete_text(
            None, fuzzy_unit, fuzzy_unit.rich_target, None, 0, 0, fuzzy_unit.rich_target, 0
        )
        fuzzy_unit.target = ''
        self.unit_controller._correct_empty_state(fuzzy_unit)  # the debounced timer's own effect

        assert fuzzy_unit._current_state == workflow.StateEnum.EMPTY
        entry = self.undo_controller.model.undo_stack[-1]
        assert entry['state_before'] == before_state
        assert entry['state_after'] == workflow.StateEnum.EMPTY

    def test_loading_a_fuzzy_unit_colours_the_editor_background(self, monkeypatch):
        # The row being actively edited is drawn by UnitView itself, not
        # StoreCellRenderer.do_render() - #3321's fix doesn't reach it.
        # Uses a fresh, isolated unit rather than this fixture's shared
        # ones - pypo.pounit.set_state_n() force-clears fuzzy on a unit
        # with an empty target, and this class's other tests leave the
        # shared units' target content in whatever state they last set
        # it to, which markfuzzy() alone can't reliably override here.
        from translate.storage import pypo

        fuzzy_unit = pypo.pofile().addsourceunit("Fuzzy test string")
        fuzzy_unit.target = "Fuzzy test string, translated"
        fuzzy_unit.markfuzzy(True)
        fuzzy_unit._modified = False  # normally set by UnitController.load_unit(), bypassed here
        assert fuzzy_unit.isfuzzy()

        other_unit = self.trans_store.getunits()[2]
        self.unit_controller.load_unit(other_unit)  # a real reload below, not a same-unit no-op
        view = self.unit_controller.view
        calls = []
        monkeypatch.setattr(view, '_set_background', lambda color: calls.append(color))

        view.load_unit(fuzzy_unit)

        assert calls and calls[-1] is not None

    def _translated_unit(self):
        from translate.storage import pypo

        unit = pypo.pofile().addsourceunit("State style test string")
        unit.target = "State style test string, translated"
        self.unit_controller.load_unit(unit)
        return unit

    def test_picking_a_state_restyles_the_editor_straight_away(self, monkeypatch):
        # The saved state, which load_unit() styles from, only changes when
        # the unit is left.
        self._translated_unit()
        calls = []
        monkeypatch.setattr(self.unit_controller.view, '_set_background', calls.append)

        self.unit_controller.set_current_state(workflow.StateEnum.NEEDS_WORK, from_user=True)

        assert calls == [current_theme['fuzzy_row_bg']]

    def test_an_automatic_state_change_restyles_the_editor(self, monkeypatch):
        self._translated_unit()
        calls = []
        monkeypatch.setattr(self.unit_controller.view, '_set_background', calls.append)

        self.unit_controller.set_current_state(workflow.StateEnum.UNREVIEWED)

        assert calls == [None]

    def test_undoing_a_state_pick_restyles_the_editor(self, monkeypatch):
        self._translated_unit()
        calls = []
        monkeypatch.setattr(self.unit_controller.view, '_set_background', calls.append)

        self.unit_controller.restore_state(workflow.StateEnum.NEEDS_WORK, False)

        assert calls == [current_theme['fuzzy_row_bg']]

    _THEME_SETTINGS = ('gtk-theme-name', 'gtk-application-prefer-dark-theme')

    def _switch_theme(self, dark, signal):
        settings = Gtk.Settings.get_default()
        for name, value in zip(self._THEME_SETTINGS, ('Adwaita', dark)):
            settings.set_property(name, value)
        self.main_controller.view.main_window.emit(*signal)

    @pytest.mark.parametrize('signal', [('style-updated',), ('style-set', None)])
    @pytest.mark.parametrize('dark', [True, False])
    @pytest.mark.parametrize('picked', [False, True])
    def test_the_editor_background_follows_a_theme_switch(self, monkeypatch, dark, signal, picked):
        # #5100: a fuzzy unit, or one just set to Needs work, stays open.
        monkeypatch.setattr(theme, 'INVERSE', theme.INVERSE)
        settings = Gtk.Settings.get_default()
        original = [settings.get_property(name) for name in self._THEME_SETTINGS]
        try:
            self._switch_theme(not dark, signal)
            unit = self._translated_unit()
            if picked:
                self.unit_controller.set_current_state(
                    workflow.StateEnum.NEEDS_WORK, from_user=True
                )
            else:
                unit.markfuzzy(True)
                self.unit_controller.load_unit(self.trans_store.getunits()[1])
                self.unit_controller.load_unit(unit)
            calls = []
            monkeypatch.setattr(self.unit_controller.view, '_set_background', calls.append)

            self._switch_theme(dark, signal)

            palette = theme._inverse_theme if dark else theme._default_theme
            assert calls and calls[-1] == palette['fuzzy_row_bg']
        finally:
            for name, value in zip(self._THEME_SETTINGS, original):
                settings.set_property(name, value)
            self.main_controller.view.main_window.emit('style-updated')

    @staticmethod
    def _colours_at(textbox, offset):
        """The text and background colours at offset, from its top tags."""
        fg = bg = None
        for tag in textbox.buffer.get_iter_at_offset(offset).get_tags():
            if tag.props.foreground_set:
                fg = tag.props.foreground_rgba.to_string()
            if tag.props.background_set:
                bg = tag.props.background_rgba.to_string()
        return fg, bg

    @pytest.mark.parametrize('dark', [True, False])
    def test_the_editor_text_follows_a_theme_switch(self, monkeypatch, dark):
        # #5100: the text boxes kept the old theme's text colours.
        if not getattr(self.main_controller, 'placeables_controller', None):
            PlaceablesController(self.main_controller)
        monkeypatch.setattr(theme, 'INVERSE', theme.INVERSE)
        settings = Gtk.Settings.get_default()
        original = [settings.get_property(name) for name in self._THEME_SETTINGS]
        try:
            self._switch_theme(not dark, ('style-updated',))
            units = self.trans_store.getunits()
            unit = next(u for u in units if u.source.startswith('%prog'))
            # A real load, in this theme.
            self.unit_controller.load_unit(next(u for u in units if u is not unit))
            source = self.unit_controller.load_unit(unit).sources[0]
            assert source.selected_elem is not None
            # The editor isn't in a shown window here.
            monkeypatch.setattr(source, 'is_visible', lambda: True)

            self._switch_theme(dark, ('style-updated',))

            style = source.get_style_context()
            base = style.lookup_color('theme_base_color')[1].to_string()
            text = style.get_color(style.get_state()).to_string()
            selected = source.elem.find(source.selected_elem)
            plain = next(
                leaf
                for leaf in source.elem.flatten()
                if type(leaf.gui_info) is placeablesguiinfo.StringElemGUI
                and leaf is not source.selected_elem
            )
            palette = theme._inverse_theme if dark else theme._default_theme
            assert self._colours_at(source, source.elem.find(plain)) == (text, base)
            assert self._colours_at(source, selected) == tuple(
                theme.str_to_rgba(palette[key]).to_string()
                for key in ('selected_placeable_fg', 'selected_placeable_bg')
            )
        finally:
            for name, value in zip(self._THEME_SETTINGS, original):
                settings.set_property(name, value)
            self.main_controller.view.main_window.emit('style-updated')

    def test_loading_a_non_fuzzy_unit_clears_the_editor_background(self, monkeypatch):
        units = self.trans_store.getunits()
        plain_unit, other_unit = units[1], units[2]
        assert not plain_unit.isfuzzy()
        self.unit_controller.load_unit(other_unit)
        view = self.unit_controller.view
        calls = []
        monkeypatch.setattr(view, '_set_background', lambda color: calls.append(color))

        self.unit_controller.load_unit(plain_unit)

        assert calls and calls[-1] is None

    def test_stale_alt_down_does_not_corrupt_a_later_unit(self):
        """Alt+Down ('transfer from source') defers its copy via
        GLib.idle_add(). If the loaded unit changes before that runs,
        it must skip rather than overwrite the new unit with the old
        one's source text."""
        if not getattr(self.main_controller, 'placeables_controller', None):
            PlaceablesController(self.main_controller)

        units = self.trans_store.getunits()
        unit_a, unit_b = units[1], units[2]

        self.unit_controller.load_unit(unit_a)
        view = self.unit_controller.view
        textbox = view.targets[0]

        original_b_target = str(unit_b.target)

        # Intercept GLib.idle_add() rather than pumping the real main
        # loop - main-loop pumping has hung CI elsewhere in this
        # codebase. Invoking the captured callback directly tests the
        # real closure with no main-loop involvement at all.
        scheduled = []
        real_idle_add = GLib.idle_add
        GLib.idle_add = lambda callback, *a, **kw: scheduled.append(callback)
        try:
            # Real Alt+Down keypress on unit A.
            textbox.emit('key-pressed', None, 'alt-down')
        finally:
            GLib.idle_add = real_idle_add
        assert scheduled, 'Alt+Down should have scheduled a deferred copy'

        # Navigate to a different unit before that callback runs.
        self.unit_controller.load_unit(unit_b)
        self.store_controller.set_modified(False)

        scheduled[0]()  # run the now-stale callback

        assert str(unit_b.target) == original_b_target
        assert not self.store_controller.is_modified()

    class _FakeReturnEvent:
        keyval = Gdk.KEY_Return

        def get_state(self):
            return Gdk.ModifierType(0)

    def _make_temp_store(self, suffix, contents):
        fd, path = tempfile.mkstemp(suffix=suffix)
        os.write(fd, contents.encode('utf-8'))
        os.close(fd)
        return path

    def _assert_enter_key_survives_plural_unit(self, plural_unit, *rest_units):
        """Exhaust a plural unit's forms with Enter, then walk Enter
        through each of rest_units (mixed types/states) confirming it
        still advances. Shared across formats - see
        test_enter_key_after_plural_unit_still_advances_po for the bug."""
        assert plural_unit.hasplural()
        assert rest_units, "need at least one unit after the plural one to test"
        for u in rest_units:
            assert not u.hasplural()

        self.main_controller.lang_controller.target_lang.nplurals = 2

        # Exhaust the plural unit's two forms - this part already worked
        # before the fix, kept here so a future regression in the
        # *other* direction gets caught too.
        view = self.unit_controller.load_unit(plural_unit)
        view.targets[0].set_text('one file')
        view.targets[0].emit('key-pressed', self._FakeReturnEvent(), 'enter')
        view.targets[1].set_text('N files')

        done_calls = []
        view.connect('editing-done', lambda *a: done_calls.append(a))
        view.targets[1].emit('key-pressed', self._FakeReturnEvent(), 'enter')
        assert done_calls, "Enter on the plural unit's last form should fire editing-done"
        assert view.must_advance

        # Now the real regression: load each *following* unit in turn
        # (standing in for _keyboard_move()/select_index() actually
        # advancing there in the real app) and confirm its own Enter
        # key still works, whatever type or state it is.
        for i, unit in enumerate(rest_units):
            view = self.unit_controller.load_unit(unit)
            assert not view.targets[1].get_parent().props.visible, (
                "targets[1] should be hidden for a non-plural unit"
            )

            view.targets[0].set_text('translated %d' % i)
            done_calls = []
            view.connect('editing-done', lambda *a, calls=done_calls: calls.append(a))
            view.targets[0].emit('key-pressed', self._FakeReturnEvent(), 'enter')

            assert done_calls, (
                "Enter on unit %d (fuzzy=%s) after a plural one should still "
                "fire editing-done, not silently focus a hidden target box" % (i, unit.isfuzzy())
            )
            assert view.must_advance

    def test_enter_key_after_plural_unit_still_advances_po(self):
        """Enter on a plural unit's last form used to permanently break
        Enter for every unit after it - see unitview.py's
        target_key_press_event() for the actual fix/why."""
        po_contents = """\
msgid ""
msgstr ""
"Plural-Forms: nplurals=2; plural=(n != 1);\\n"

msgid "One file"
msgid_plural "%d files"
msgstr[0] ""
msgstr[1] ""

msgid "Second message"
msgstr ""

msgid "Third message"
msgstr ""
"""
        path = self._make_temp_store('.po', po_contents)
        try:
            store = factory.getobject(path)
            units = [u for u in store.units if not u.isheader()]
            # units[1] stands in for "some other type/state", not just
            # "the next plain unit" - see the shared helper's docstring.
            units[1].markfuzzy(True)
            self._assert_enter_key_survives_plural_unit(units[0], units[1], units[2])
        finally:
            os.unlink(path)

    def test_enter_key_after_plural_unit_still_advances_ts(self):
        """Same regression as the PO test above, for Qt Linguist's
        numerus="yes"/numerusform plural mechanism."""
        ts_contents = """\
<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="af">
<context>
    <name>Test</name>
    <message numerus="yes">
        <source>%n file(s)</source>
        <translation type="unfinished">
            <numerusform></numerusform>
            <numerusform></numerusform>
        </translation>
    </message>
    <message>
        <source>Second message</source>
        <translation type="unfinished"></translation>
    </message>
    <message>
        <source>Third message</source>
        <translation type="unfinished"></translation>
    </message>
</context>
</TS>
"""
        path = self._make_temp_store('.ts', ts_contents)
        try:
            store = factory.getobject(path)
            units = list(store.units)
            # units[1] stands in for "some other type/state", not just
            # "the next plain unit" - see the shared helper's docstring.
            units[1].markfuzzy(True)
            self._assert_enter_key_survives_plural_unit(units[0], units[1], units[2])
        finally:
            os.unlink(path)

    def test_finish_current_unit_applies_its_state_and_reloads_it(self):
        test_unit = next(u for u in self.trans_store.getunits()[1:] if u.target)
        self.unit_controller.load_unit(test_unit)
        was_fuzzy = test_unit.isfuzzy()
        new_state = workflow.StateEnum.UNREVIEWED if was_fuzzy else workflow.StateEnum.NEEDS_WORK
        done = []
        handler = self.unit_controller.connect(
            'unit-done', lambda c, unit, modified: done.append(unit)
        )
        try:
            self.unit_controller.set_current_state(new_state, from_user=True)
            test_unit._modified = True

            self.unit_controller.finish_current_unit()
        finally:
            self.unit_controller.disconnect(handler)

        assert done == [test_unit]
        assert test_unit.isfuzzy() is not was_fuzzy
        assert self.unit_controller.current_unit is test_unit
        assert test_unit._modified is False

    LAST_UNIT_PLURAL_PO = """\
msgid ""
msgstr ""
"Plural-Forms: nplurals=2; plural=(n != 1);\\n"

msgid "Open"
msgstr "Oop"

msgid "One file"
msgid_plural "%d files"
msgstr[0] "Een leer"
msgstr[1] "%d leers"
"""

    def _finish_last_form(self, eventname):
        """Enter (or eventname) in each form of the file's last unit, a
        plural one, then what the store view does when there's no unit to
        move to: finish the unit in place and restart editing."""
        self.main_controller.lang_controller.target_lang.nplurals = 2
        path = self._make_temp_store('.po', self.LAST_UNIT_PLURAL_PO)
        try:
            unit = [u for u in factory.getobject(path).units if not u.isheader()][-1]
            view = self.unit_controller.load_unit(unit)
            view.do_start_editing()
            view.targets[0].emit('key-pressed', self._FakeReturnEvent(), 'enter')
            assert view.focused_target_n == 1
            view.targets[1].emit('key-pressed', self._FakeReturnEvent(), eventname)
            assert view.must_advance

            self.unit_controller.finish_current_unit()
            view.do_start_editing()
            return unit, view
        finally:
            os.unlink(path)

    @pytest.mark.parametrize('eventname', ['enter', 'ctrl-enter', 'ctrl-shift-enter'])
    def test_enter_in_the_last_units_last_form_stays_in_that_form(self, eventname):
        _unit, view = self._finish_last_form(eventname)

        assert view.focused_target_n == 1

    def test_ctrl_shift_enter_in_the_last_units_last_form_applies_the_state(self):
        unit, _view = self._finish_last_form('ctrl-shift-enter')

        assert unit.isfuzzy()

    def test_finishing_a_singular_unit_in_place_focuses_its_target(self):
        test_unit = next(u for u in self.trans_store.getunits()[1:] if not u.hasplural())
        view = self.unit_controller.load_unit(test_unit)
        view.do_start_editing()

        self.unit_controller.finish_current_unit()
        view.do_start_editing()

        assert view.focused_target_n == 0


def _change_language(old_nplurals, new_nplurals):
    from types import SimpleNamespace

    from virtaal.controllers.unitcontroller import UnitController

    controller = UnitController.__new__(UnitController)
    controller.nplurals = old_nplurals
    calls = []
    controller.view = SimpleNamespace(
        update_languages=lambda: calls.append('languages'),
        update_plural_forms=lambda: calls.append('plural forms') or True,
    )
    treeview = SimpleNamespace(refresh_current_row=lambda: calls.append('row'))
    controller.main_controller = SimpleNamespace(
        store_controller=SimpleNamespace(view=SimpleNamespace(_treeview=treeview))
    )
    controller._on_language_changed(SimpleNamespace(get_target_nplurals=lambda: new_nplurals), 'uk')
    return controller, calls


def test_language_change_shows_a_new_number_of_plural_forms():
    controller, calls = _change_language(3, 4)

    assert controller.nplurals == 4
    assert calls == ['languages', 'plural forms', 'row']


def test_language_change_keeps_the_same_number_of_plural_forms():
    controller, calls = _change_language(3, 3)

    assert calls == ['languages']
