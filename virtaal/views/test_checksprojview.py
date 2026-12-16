#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

from virtaal.views.checksprojview import ChecksProjectView


def test_the_project_types_sort_with_a_ring_in_a_name(c_collation, strxfrm_fails_on_aring):
    names = {'zu': 'Zulu', 'ax': 'Åland', 'af': 'Afrikaans'}
    controller = SimpleNamespace(checker_info=names, _checker_code_to_name=names)

    view = ChecksProjectView(controller)

    labels = [item.get_label() for item in view.btn_proj.menu.get_children()]
    assert labels == ['Afrikaans', 'Zulu', 'Åland']
