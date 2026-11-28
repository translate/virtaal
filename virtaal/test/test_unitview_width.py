#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import time

from gi.repository import Gtk
from test_scaffolding import TestScaffolding
from translate.storage import pypo

from virtaal.controllers.placeablescontroller import PlaceablesController


def _settle(seconds=0.5):
    # Bounded by time: text views validate their lines in idles.
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)


class TestUnitViewWidth(TestScaffolding):
    def setup_class(self):
        TestScaffolding.setup_class(self)
        PlaceablesController(self.main_controller)

    def test_a_narrower_window_narrows_the_editor(self):
        # A wrapped text view is as wide as it was last laid out; without
        # EXTERNAL its scrolled window passed that up as a minimum, and the
        # editor stayed wide after the window narrowed (#5076).
        unit = pypo.pounit(' '.join(['Words that wrap'] * 60))
        unit.target = ' '.join(['Woorde wat vou'] * 60)
        unit.addnote(' '.join(['A note that wraps'] * 30), origin='developer')
        unit.addnote('Unbreakable' * 40, origin='translator')
        view = self.unit_controller.load_unit(unit)
        window = Gtk.Window()
        window.add(view)
        window.show_all()
        try:
            for width in (1200, 800):
                window.resize(width, 400)
                _settle()
            assert window.get_size()[0] == 800
            assert view.get_preferred_width().minimum_width <= 800
            # A long word in a note breaks instead of being cut off.
            label = view._widgets['notes']['translator'].label
            assert label.get_layout().get_pixel_size()[0] <= label.get_allocation().width
        finally:
            window.remove(view)
            window.destroy()
