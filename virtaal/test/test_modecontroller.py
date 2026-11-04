#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from unittest.mock import MagicMock, patch

from gi.repository import Gtk
from test_scaffolding import TestScaffolding
from translate.storage import workflow

from virtaal.support import priorityfile

# Gives PriorityMode a level to list for the scaffolding's file.
PRIORITY_FILE = priorityfile.parse(
    {
        'format': 1,
        'priorities': [{'id': '1', 'name': 'First', 'order': 1}],
        'domains': {'test': {'1': ['PROFILE']}},
    }
)


class TestModeController(TestScaffolding):
    def test_get_mode_by_display_name(self):
        default_mode_display_name = self.mode_controller.modenames['Default']
        default_mode = self.mode_controller.get_mode_by_display_name(default_mode_display_name)
        assert default_mode == self.mode_controller.modes[self.mode_controller.default_mode_name]

    def test_reselecting_menu_modes_destroys_previous_popup(self):
        """WorkflowMode, QualityCheckMode and PriorityMode each build a fresh
        Gtk.Menu (with real Gtk.CheckMenuItem children) every time
        they're selected - the previous one must be destroy()ed
        deterministically, not just dropped for Python's GC to collect
        (see their own _add_widgets() comment for why relying on GC
        caused a native segfault)."""
        self.store_controller.open_file(self.testfile[1])
        default_mode = self.mode_controller.modes[self.mode_controller.default_mode_name]

        with patch.object(priorityfile, 'find', return_value=PRIORITY_FILE):
            for name in ('Workflow', 'QualityCheck', 'Priority'):
                mode = self.mode_controller.modes[name]

                self.mode_controller.select_mode(mode)
                old_button = mode.btn_popup
                old_menu = old_button.menu
                if name == 'Priority':
                    assert any(isinstance(item, Gtk.CheckMenuItem) for item in old_menu)
                old_button.destroy = MagicMock()
                old_menu.destroy = MagicMock()

                self.mode_controller.select_mode(default_mode)
                self.mode_controller.select_mode(mode)

                assert old_button.destroy.called, '%s: previous popup button was not destroyed' % (
                    name
                )
                assert old_menu.destroy.called, '%s: previous popup menu was not destroyed' % (name)

    def test_priority_progress_follows_a_unit_translated_then_made_fuzzy(self):
        self.store_controller.open_file(self.testfile[1])
        mode = self.mode_controller.modes['Priority']
        with patch.object(priorityfile, 'find', return_value=PRIORITY_FILE):
            self.mode_controller.select_mode(mode)
        store = self.store_controller.store
        # PROFILE, the level's only unit, is fuzzy.
        profile, other = store[2], store[0]
        try:
            assert [item.get_label() for item in mode._menuitem_levels] == ['First (0/1)']
            for state, progress in (
                (workflow.StateEnum.UNREVIEWED, 'First (1/1)'),
                (workflow.StateEnum.NEEDS_WORK, 'First (0/1)'),
            ):
                self.unit_controller.load_unit(profile)
                self.unit_controller.view.modified()
                self.unit_controller.set_current_state(state, from_user=True)
                self.unit_controller.load_unit(other)

                assert [item.get_label() for item in mode._menuitem_levels] == [progress]
        finally:
            self.mode_controller.select_default_mode()

    def test_select_mode(self):
        self.store_controller.open_file(self.testfile[1])
        for _name, mode in self.mode_controller.modes.items():
            self.mode_controller.select_mode(mode)
            assert self.mode_controller.current_mode is mode

    def test_select_mode_by_name(self):
        self.store_controller.open_file(self.testfile[1])
        for name, mode in self.mode_controller.modes.items():
            self.mode_controller.select_mode_by_name(name)
            assert self.mode_controller.current_mode is mode
