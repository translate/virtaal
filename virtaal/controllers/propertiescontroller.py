#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from virtaal.common import GObjectWrapper

from .basecontroller import BaseController


class PropertiesController(BaseController):
    """Controller for driving the properties GUI."""

    __gtype_name__ = 'PropertiesController'

    # INITIALIZERS #
    def __init__(self, main_controller):
        GObjectWrapper.__init__(self)

        self.main_controller = main_controller
        from virtaal.views.propertiesview import PropertiesView

        self.view = PropertiesView(self)

    # METHODS #

    def update_gui_data(self):
        import os.path

        filename = os.path.abspath(self.main_controller.store_controller.get_store().get_filename())
        if os.path.exists(filename):
            self.view.data['file_location'] = filename
            self.view.data['file_size'] = os.path.getsize(filename)
        else:
            # Not the previous file's (#4862).
            self.view.data.pop('file_location', None)
            self.view.data.pop('file_size', None)
        store_controller = self.main_controller.store_controller
        store = store_controller.get_store()
        self.view.data['file_type'] = store.get_store_type()
        self.view.stats = store.get_stats_totals()
        self.view.live_stats = (
            store.get_live_stats_totals() if store_controller.is_modified() else None
        )

    def save_file(self):
        return self.main_controller.save_file()

    # EVENT HANDLERS #
