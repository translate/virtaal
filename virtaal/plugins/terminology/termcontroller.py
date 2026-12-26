#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository import GLib, GObject
from translate.storage.placeables import parse as elem_parse
from translate.storage.placeables import terminology

from virtaal.common import GObjectWrapper, SignalTracker
from virtaal.controllers.basecontroller import BaseController
from virtaal.controllers.plugincontroller import PluginController
from virtaal.views import placeablesguiinfo

from .models.basetermmodel import BaseTerminologyModel
from .termview import TerminologyGUIInfo, TerminologyView


class TerminologyController(BaseController):
    """The logic-filled glue between the terminology view and -model."""

    __gtype_name__ = 'TerminologyController'
    __gsignals__ = {'start-query': (GObject.SignalFlags.RUN_FIRST, None, (GObject.TYPE_STRING,))}

    # INITIALIZERS #
    def __init__(self, main_controller, config=None):
        GObjectWrapper.__init__(self)
        self._destroyed = False
        self._signal_tracker = SignalTracker()

        self.config = config if config is not None else {}
        self.main_controller = main_controller
        self.placeables_controller = main_controller.placeables_controller

        self.disabled_model_names = ['basetermmodel'] + self.config.get('disabled_models', [])
        self.placeables_controller.add_parsers(*terminology.parsers)
        self.placeables_controller.non_target_placeables.append(terminology.TerminologyPlaceable)
        track = self._signal_tracker.connect
        track(self.placeables_controller, 'parsers-changed', self._on_placeables_changed)
        track(main_controller.view.main_window, 'style-set', self._on_style_set)
        track(main_controller.view.main_window, 'style-updated', self._on_style_set)
        self._on_style_set(main_controller.view.main_window, None)

        gui_info = (terminology.TerminologyPlaceable, TerminologyGUIInfo)
        if gui_info not in placeablesguiinfo.element_gui_map:
            placeablesguiinfo.element_gui_map.insert(0, gui_info)

        self.view = TerminologyView(self)
        self._connect_signals()
        self._load_models()

    def _connect_signals(self):
        lang_controller = self.main_controller.lang_controller
        for signal in ('source-lang-changed', 'target-lang-changed'):
            self._signal_tracker.connect(
                lang_controller, signal, lambda *args: self.rescan_current_unit()
            )

    def _load_models(self):
        self.plugin_controller = PluginController.for_backend(
            self,
            'TerminologyModel',
            'terminology',
            BaseTerminologyModel,
            lambda *args: self.disabled_model_names,
        )
        self._signal_tracker.connect(
            self.plugin_controller, 'plugin-enabled', lambda *args: self.rescan_current_unit()
        )
        self._signal_tracker.connect(
            self.plugin_controller, 'plugin-disabled', self._on_plugin_disabled
        )
        self.plugin_controller.load_plugins()

    # METHODS #
    def destroy(self):
        self._destroyed = True
        # First, or parsers-changed puts the parsers back.
        self._signal_tracker.disconnect_all()
        try:
            self.view.destroy()
        finally:
            self.plugin_controller.shutdown()
            self.placeables_controller.remove_parsers(*terminology.parsers)
            if terminology.TerminologyPlaceable in self.placeables_controller.non_target_placeables:
                self.placeables_controller.non_target_placeables.remove(
                    terminology.TerminologyPlaceable
                )
            self._clear_current_unit()

    def _clear_current_unit(self):
        """Take the terms out of the current unit's sources."""
        unit_controller = getattr(self.main_controller, 'unit_controller', None)
        for src in getattr(getattr(unit_controller, 'view', None), 'sources', None) or []:
            src.elem.remove_type(terminology.TerminologyPlaceable)
            src.refresh(update=True)

    def rescan_current_unit(self):
        """Force the current unit's terminology to be re-scanned (#3240).

        remove_type() alone only strips stale matches - refresh() re-renders
        the tree but never re-runs the placeable parsers, so parse() is what
        actually re-detects current ones. The current row's own height in
        the store treeview also isn't renegotiated just because its content
        changed underneath it (#3526's same FIXED-column cause, triggered
        here by a later async event rather than a column-width change)."""
        unit_controller = getattr(self.main_controller, 'unit_controller', None)
        if unit_controller is None:
            return
        for src in unit_controller.view.sources:
            src.elem.remove_type(terminology.TerminologyPlaceable)
            elem_parse(src.elem, terminology.parsers)
            src.refresh(update=True)
        unit_controller.view.select_first_placeables()

        store_controller = getattr(self.main_controller, 'store_controller', None)
        if store_controller is None or store_controller.cursor is None:
            return
        store_controller.view._treeview.refresh_current_row()

    # EVENT HANDLERS #
    def _on_plugin_disabled(self, _plugin_controller, _plugin):
        # Emitted before the source is destroyed and drops its terms.
        GLib.idle_add(self._rescan_unless_destroyed)

    def _rescan_unless_destroyed(self):
        if not self._destroyed:
            self.rescan_current_unit()
        return False

    def _on_placeables_changed(self, placeables_controller):
        for term_parser in terminology.parsers:
            if term_parser not in placeables_controller.parsers:
                placeables_controller.add_parsers(term_parser)

    def _on_style_set(self, widget, prev_style=None):
        TerminologyGUIInfo.update_style(widget)
