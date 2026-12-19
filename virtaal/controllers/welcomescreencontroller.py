#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from virtaal.common.docs import docs_url

from .basecontroller import BaseController


class WelcomeScreenController(BaseController):
    """
    Contains logic for the welcome screen.
    """

    MAX_RECENT = 5
    """The maximum number of recent items to display."""

    DOCS_PAGES = {
        'manual': 'using_virtaal.html',
        'feedback': 'index.html#contact',
        'features_more': 'features.html',
    }
    """Link buttons that open a page of this build's docs."""

    LINKS = {
        'locguide': _('https://docs.translatehouse.org/projects/localization-guide/en/'),
    }

    # INITIALIZERS #
    def __init__(self, main_controller):
        self.main_controller = main_controller
        main_controller.welcomescreen_controller = self

        self._recent_files = []
        from virtaal.views.welcomescreenview import WelcomeScreenView

        self.view = WelcomeScreenView(self)

        main_controller.store_controller.connect('store-closed', self._on_store_closed)
        main_controller.store_controller.connect('store-loaded', self._on_store_loaded)

    # METHODS #
    def activate(self):
        """Show the welcome screen and trigger activation logic (ie. find
        recent files)."""
        from gi.repository import GLib

        GLib.idle_add(self.update_recent, priority=GLib.PRIORITY_LOW)
        self.view.show()

    def open_cheatsheat(self):
        from virtaal.views.widgets.shortcutswindow import show_shortcuts

        show_shortcuts(self.main_controller.view.main_window)

    def open_file(self, filename=None):
        self.main_controller.open_file(filename)

    def open_recent(self, n):
        n -= 1  # Shift from nominal value [1; 5] to index value [0; 4]
        if 0 <= n <= len(self._recent_files) - 1:
            self.open_file(self._recent_files[n]['uri'])
        else:
            import logging

            logging.debug(
                'Invalid recent file index (%d) given. Recent files: %s)' % (n, self._recent_files)
            )

    def open_tutorial(self):
        self.main_controller.open_tutorial()

    def link_url(self, name):
        """The URL link button name opens, or None."""
        if name in self.DOCS_PAGES:
            return docs_url(self.DOCS_PAGES[name])
        return self.LINKS.get(name)

    def try_open_link(self, name):
        url = self.link_url(name)
        if url is None:
            return False
        from virtaal.support import openmailto

        openmailto.open(url)
        return True

    def open_bug_report(self):
        from virtaal.support import openmailto
        from virtaal.support.bug_report import build_bug_report_url

        openmailto.open(build_bug_report_url())

    def update_recent(self):
        from virtaal.views import recent

        self._recent_files = [
            {'name': i.get_display_name(), 'uri': i.get_uri_display()}
            for i in recent.rc.get_items()[: self.MAX_RECENT]
        ]
        self.view.update_recent_buttons(self._recent_files)

    # EVENT HANDLERS #
    def _on_store_closed(self, store_controller):
        self.activate()

    def _on_store_loaded(self, store_controller):
        self.view.hide()
