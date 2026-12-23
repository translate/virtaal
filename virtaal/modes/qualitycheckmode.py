#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository import Gtk

from virtaal.common.utils import collation_key
from virtaal.views.widgets.popupmenubutton import (
    POS_NW_SW,
    PopupMenuButton,
    close_on_enter,
)

from .basemode import BaseMode


class QualityCheckMode(BaseMode):
    """Include units based on quality checks that units fail."""

    name = 'QualityCheck'
    display_name = _("Quality Checks")
    circular = True
    widgets = []

    # INITIALIZERS #
    def __init__(self, controller):
        """Constructor.
        @type  controller: virtaal.controllers.ModeController
        @param controller: The ModeController that managing program modes."""
        self.controller = controller
        self.store_controller = controller.main_controller.store_controller
        self.main_controller = controller.main_controller
        self._checker_set_id = None
        self.filter_checks = []
        # a way to map menuitems to their check names, and signal ids:
        self._menuitem_checks = {}
        self.store_filename = None

    # METHODS #
    def _prepare_stats(self, keep_selected=False, recheck=True):
        """Refresh the per-check failure stats.
        @param keep_selected: Keep selected checks listed even once they
            have no failures left, so they can still be deselected.
        @param recheck: Rebuild the store's checks rather than use the
            ones it already has."""
        if recheck:
            self.store_controller.update_store_checks(
                checker=self.main_controller.checks_controller.get_checker()
            )
        self.stats = self.store_controller.get_store_checks()
        if not keep_selected:
            # A currently selected check might disappear if the style changes:
            self.filter_checks = [check for check in self.filter_checks if check in self.stats]
        self.storecursor = self.store_controller.cursor
        self.checks_names = {}
        for check, indices in self.stats.items():
            if indices and check not in ('total', 'translated', 'untranslated', 'extended'):
                self.checks_names[check] = self.main_controller.checks_controller.get_check_name(
                    check
                )
        for check in self.filter_checks:
            if check not in self.checks_names:
                self.checks_names[check] = self.main_controller.checks_controller.get_check_name(
                    check
                )

    def selected(self):
        self._prepare_stats()
        self._checker_set_id = self.main_controller.checks_controller.connect(
            'checker-set', self._on_checker_set
        )
        self._store_saved_id = self.store_controller.connect('store-saved', self._on_store_saved)
        self._checks_changed_id = self.store_controller.connect(
            'checks-changed', self._on_checks_changed
        )

        self._add_widgets()
        self._update_button_label()
        self.update_indices()

    def unselected(self):
        if self._checker_set_id:
            self.main_controller.checks_controller.disconnect(self._checker_set_id)
            self._checker_set_id = None
            self.store_controller.disconnect(self._store_saved_id)
            self._store_saved_id = None
            self.store_controller.disconnect(self._checks_changed_id)
            self._checks_changed_id = None

    def update_indices(self):
        if not self.storecursor or not self.storecursor.model:
            return

        if not self.filter_checks:
            # No check selected is no filter: include every unit.
            self.storecursor.indices = list(range(len(self.storecursor.model)))
            return

        indices = set()
        for check in self.filter_checks:
            indices.update(self.stats.get(check, []))
        self.storecursor.indices = sorted(indices)

    def _add_widgets(self):
        # Destroy the previous popup button and its menu now rather
        # than just dropping the references - see
        # PopupMenuButton.set_menu()'s own comment for why relying on
        # Python's cyclic GC to eventually collect them isn't safe
        # here. destroy()ing the button doesn't reach the menu itself
        # (it's attached via GTK's popup mechanism, not as a normal
        # child), so both need doing explicitly.
        if hasattr(self, 'btn_popup'):
            self.btn_popup.menu.destroy()
            self.btn_popup.destroy()
            # destroy() above already tore down the old menuitems -
            # forget them, so _create_menu_entries() (called via
            # _create_checks_menu() below) doesn't try to disconnect/
            # destroy them a second time.
            self._menuitem_checks = {}

        table = self.controller.view.mode_box
        self.btn_popup = PopupMenuButton(menu_pos=POS_NW_SW)
        self.btn_popup.set_relief(Gtk.ReliefStyle.NORMAL)
        self.btn_popup.set_menu(self._create_checks_menu())

        self.widgets = [self.btn_popup]

        self.btn_popup.set_vexpand(True)
        table.attach(self.btn_popup, 2, 0, 1, 1)

        table.show_all()

    def _create_checks_menu(self):
        menu = Gtk.Menu()
        close_on_enter(menu)
        self._create_menu_entries(menu)
        return menu

    def _create_menu_entries(self, menu):
        for mi, (_name, signal_id) in self._menuitem_checks.items():
            mi.disconnect(signal_id)
            # destroy(), not menu.remove(): unparenting alone leaves
            # the menuitem for Python's cyclic GC to eventually
            # collect, which isn't safe to rely on here - see
            # PopupMenuButton.set_menu()'s comment for the full
            # mechanism.
            mi.destroy()
        assert not menu.get_children()
        self._menuitem_checks = {}
        for check_name, display_name in sorted(
            self.checks_names.items(), key=lambda x: collation_key(x[1])
        ):
            # l10n: A quality check in the filter menu. %(check)s is the
            # name of the check, %(count)d the number of units failing it
            label = _('%(check)s (%(count)d)') % {
                'check': display_name,
                'count': len(self.stats.get(check_name, [])),
            }
            menuitem = Gtk.CheckMenuItem(label=label)
            menuitem.set_active(check_name in self.filter_checks)
            menuitem.show()
            self._menuitem_checks[menuitem] = (
                check_name,
                menuitem.connect('toggled', self._on_check_menuitem_toggled),
            )
            menu.append(menuitem)

    def _update_button_label(self):
        check_labels = [mi.get_child().get_label() for mi in self.btn_popup.menu if mi.get_active()]
        btn_label = ''
        if not check_labels:
            # l10n: This is the button where the user can select units by failing quality checks
            btn_label = _('Select Checks')
        elif len(check_labels) == len(self.checks_names):
            # l10n: This refers to quality checks
            btn_label = _('All Checks')
        else:
            btn_label = ', '.join(check_labels[:3])
            if len(check_labels) > 3:
                btn_label += '...'
        self.btn_popup.set_label(btn_label)

    # EVENT HANDLERS #
    def _on_checker_set(self, checkscontroller, checker=None):
        self._prepare_stats()
        self._create_menu_entries(self.btn_popup.menu)
        self._update_button_label()
        self.update_indices()

    def _on_store_saved(self, store_controller):
        self._refresh_counts(recheck=True)

    def _on_checks_changed(self, store_controller):
        self._refresh_counts(recheck=False)

    def _refresh_counts(self, recheck):
        # The units under review stay until the selection changes.
        self._prepare_stats(keep_selected=True, recheck=recheck)
        self._create_menu_entries(self.btn_popup.menu)
        self._update_button_label()

    def _on_check_menuitem_toggled(self, checkmenuitem):
        self.filter_checks = []
        for menuitem in self.btn_popup.menu:
            if not isinstance(menuitem, Gtk.CheckMenuItem) or not menuitem.get_active():
                continue
            if menuitem in self._menuitem_checks:
                self.filter_checks.append(self._menuitem_checks[menuitem][0])
        self.update_indices()
        self._update_button_label()
