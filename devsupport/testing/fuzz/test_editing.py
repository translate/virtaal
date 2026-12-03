#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import editing


class _Unrealized:
    def get_window(self):
        return None


def test_press_skips_a_widget_with_no_window():
    # Sending a key to it segfaulted in gdk_window_get_user_data().
    editing._press(_Unrealized(), 0xff0d)
