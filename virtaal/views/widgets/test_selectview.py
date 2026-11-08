#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import pytest
from gi.repository import Gdk, Gtk, Pango

from virtaal.views.widgets.selectview import SelectView


def _make_view():
    return SelectView(
        items=[
            {'name': 'A', 'enabled': True, 'data': 'a'},
            {'name': 'B', 'enabled': True, 'data': 'b'},
        ]
    )


def test_items_with_a_ring_in_a_name_sort(c_collation, strxfrm_fails_on_aring):
    sview = SelectView(items=[{'name': 'Zulu'}, {'name': 'Åland'}, {'name': 'Afrikaans'}])

    assert [item['name'] for item in sview.get_all_items()] == ['Afrikaans', 'Åland', 'Zulu']


def test_selection_change_does_not_start_editing(monkeypatch):
    # Arrow-key navigation changes the selection without activating the
    # row - starting editing here stole focus into the row's embedded
    # widget, leaving Up/Down with nothing left to navigate.
    sview = _make_view()
    calls = []
    monkeypatch.setattr(sview, 'set_cursor', lambda *a, **k: calls.append((a, k)))

    sview.get_selection().select_path(Gtk.TreePath.new_from_indices([1]))

    assert calls == []


def test_row_activated_still_starts_editing(monkeypatch):
    sview = _make_view()
    calls = []
    monkeypatch.setattr(sview, 'set_cursor', lambda *a, **k: calls.append((a, k)))

    sview.do_row_activated(Gtk.TreePath.new_from_indices([0]), sview.namedesc_col)

    assert calls


def test_space_toggles_the_enabled_state_at_the_cursor_row():
    sview = _make_view()
    sview.set_cursor(Gtk.TreePath.new_from_indices([0]))
    before = sview.get_all_items()[0]['enabled']

    sview._on_key_press(sview, SimpleNamespace(keyval=Gdk.KEY_space))

    assert sview.get_all_items()[0]['enabled'] != before


def test_enter_activates_the_cursor_row(monkeypatch):
    sview = _make_view()
    sview.set_cursor(Gtk.TreePath.new_from_indices([0]))
    calls = []
    monkeypatch.setattr(sview, 'set_cursor', lambda *a, **k: calls.append((a, k)))

    sview._on_key_press(sview, SimpleNamespace(keyval=Gdk.KEY_Return))

    assert calls


def test_enter_calls_config_directly_when_the_row_has_one():
    # Configure... only exists as a real widget once the row's in
    # GTK's editing state - calling straight through on Enter matches
    # what a mouse click on the button itself already does, instead of
    # needing a second press once editing starts.
    calls = []
    sview = SelectView(
        items=[
            {
                'name': 'A',
                'enabled': True,
                'data': 'a',
                'config': lambda parent: calls.append(parent),
            }
        ]
    )
    sview.set_cursor(Gtk.TreePath.new_from_indices([0]))

    sview._on_key_press(sview, SimpleNamespace(keyval=Gdk.KEY_Return))

    assert calls


def test_other_keys_are_left_to_the_default_handling():
    sview = _make_view()
    sview.set_cursor(Gtk.TreePath.new_from_indices([0]))

    handled = sview._on_key_press(sview, SimpleNamespace(keyval=Gdk.KEY_Down))

    assert handled is False


def test_column_width_accounts_for_a_configure_button_on_any_row():
    plain = SelectView(items=[{'name': 'A', 'enabled': True, 'data': 'a'}])
    with_button = SelectView(
        items=[{'name': 'A', 'enabled': True, 'data': 'a', 'config': lambda parent: None}]
    )

    assert with_button.namedesc_col.get_min_width() > plain.namedesc_col.get_min_width()


def test_select_item_matches_a_row_whose_enabled_state_has_changed():
    # Toggling a row's own checkbox rebuilds the model from scratch,
    # then re-selects using a snapshot taken just before the toggle -
    # matching on the whole item (including 'enabled', the very field
    # that just flipped) meant it could never find itself again.
    sview = _make_view()
    stale = dict(sview.get_all_items()[1], enabled=False)  # the real row is enabled=True

    sview.select_item(stale)

    assert sview.get_selected_item()['data'] == stale['data']


def test_select_item_moves_the_keyboard_cursor_too():
    sview = _make_view()
    target_path = Gtk.TreePath.new_from_indices([1])
    sview.set_cursor(Gtk.TreePath.new_from_indices([0]))
    target = sview.get_all_items()[1]

    sview.select_item(target)

    assert sview.get_cursor()[0] == target_path


def test_scroll_position_round_trips_through_a_scrolled_window():
    # set_model() replaces the ListStore, resetting scroll to the top -
    # a caller reselecting the same row afterwards needs its own way
    # to put the view back where it was, since GTK only scrolls as far
    # as needed to reveal that row again, not necessarily to the same
    # place.
    sview = _make_view()
    scrolled = Gtk.ScrolledWindow()
    scrolled.add(sview)
    sview.props.vadjustment.set_upper(1000)
    sview.props.vadjustment.set_value(42)

    position = sview.get_scroll_position()
    sview.props.vadjustment.set_value(0)
    sview.set_scroll_position(position)

    assert sview.props.vadjustment.get_value() == 42


def test_set_scroll_position_to_the_value_it_has_still_scrolls_the_rows():
    # #5331: a rebuilt model draws its rows from the top but keeps the
    # value, and setting that value again is no change to GTK.
    sview = _make_view()
    scrolled = Gtk.ScrolledWindow()
    scrolled.add(sview)
    vadj = sview.props.vadjustment
    vadj.set_upper(1000)
    vadj.set_value(42)
    changes = []
    vadj.connect('value-changed', lambda adj: changes.append(adj.get_value()))

    sview.set_scroll_position(42)

    assert changes[-1:] == [42]


def test_set_scroll_position_does_nothing_for_none():
    sview = _make_view()
    scrolled = Gtk.ScrolledWindow()
    scrolled.add(sview)
    sview.props.vadjustment.set_upper(1000)
    sview.props.vadjustment.set_value(42)

    sview.set_scroll_position(None)

    assert sview.props.vadjustment.get_value() == 42


def test_configure_button_responds_to_the_clicked_signal():
    # Enter/Space on a focused button fires 'clicked' - the button
    # used to only listen for 'button-release-event', which a real
    # mouse click fires but keyboard activation never does.
    sview = _make_view()
    calls = []
    item = {'name': 'A', 'config': lambda parent: calls.append(parent)}
    widget = sview._create_widget_for_item(item)
    button = widget.get_children()[-1]

    button.emit('clicked')

    assert calls


def _row_text(sview, row=0):
    """The text the list draws for a row that isn't being edited."""
    cell = sview.namedesc_col.get_cells()[0]
    string = sview._get_widget_string(sview.get_model()[row][4])
    return cell.create_pango_layout(string, sview, 300).get_text()


@pytest.mark.parametrize('bold_name', [True, False])
def test_a_row_shows_markup_characters_in_its_name_and_description(bold_name):
    sview = SelectView(
        items=[{'name': 'Spelling & Grammar', 'desc': 'Tags, such as <b> & </i>', 'data': 'a'}],
        bold_name=bold_name,
    )
    widget = sview.get_model()[0][4].get_children()[0]

    assert widget.lbl_name.get_text() == 'Spelling & Grammar'
    assert widget.lbl_desc.get_text() == 'Tags, such as <b> & </i>'
    assert _row_text(sview) == 'Spelling & Grammar\nTags, such as <b> & </i>'


def test_configure_button_passes_the_views_toplevel():
    calls = []
    sview = SelectView(items=[{'name': 'A', 'data': 'a', 'config': calls.append}])
    parent = Gtk.Box()
    parent.add(sview)
    button = sview.get_model()[0][4].get_children()[-1]

    button.emit('clicked')

    assert calls == [parent]


def test_toggling_a_row_emits_whether_it_is_now_enabled():
    sview = SelectView(items=[{'name': 'A', 'enabled': False, 'data': 'a'}])
    emitted = []
    sview.connect('item-enabled', lambda view, item: emitted.append(('enabled', item['data'])))
    sview.connect('item-disabled', lambda view, item: emitted.append(('disabled', item['data'])))

    sview._on_item_toggled(None, '0')
    sview._on_item_toggled(None, '0')

    assert emitted == [('enabled', 'a'), ('disabled', 'a')]


def test_get_item_ignores_an_iter_whose_row_was_removed():
    sview = _make_view()
    model = sview.get_model()
    itr = model.get_iter_first()
    model.remove(model.get_iter_first())

    assert sview.get_item(itr) is None


def test_select_item_clears_the_selection_for_an_item_not_in_the_list():
    sview = _make_view()
    sview.select_item(sview.get_all_items()[0])

    sview.select_item({'name': 'C', 'data': 'c'})

    assert sview.get_selected_item() is None


def test_keys_are_left_to_the_default_handling_without_a_cursor_row():
    sview = _make_view()

    assert sview._on_key_press(sview, SimpleNamespace(keyval=Gdk.KEY_space)) is False
    assert all(item['enabled'] for item in sview.get_all_items())


def _online_item(**extra):
    item = {
        'name': 'MT',
        'desc': 'Machine translations',
        'data': 'mt',
        'notice': 'Sends the text you translate to Example & Co.',
        'link': ('Terms of service', 'https://example.org/terms?a=1&b=2'),
    }
    item.update(extra)
    return item


def test_an_online_row_shows_its_notice_and_link():
    sview = SelectView(items=[_online_item()])

    assert _row_text(sview) == (
        'MT\nMachine translations\nSends the text you translate to Example & Co. Terms of service'
    )


def _italic_text(layout):
    """The text a layout draws in italics."""
    text = layout.get_text().encode()
    italic = bytearray(len(text))
    for attr in layout.get_attributes().get_attributes():
        if attr.klass.type == Pango.AttrType.STYLE and attr.as_int().value == Pango.Style.ITALIC:
            italic[attr.start_index : min(attr.end_index, len(text))] = b'\x01' * (
                min(attr.end_index, len(text)) - attr.start_index
            )
    return bytes(c for c, i in zip(text, italic) if i).decode()


def test_the_notice_and_its_link_are_italic_in_the_drawn_row_and_the_live_row():
    # Set apart from the description above it.
    sview = SelectView(items=[_online_item()])
    cell = sview.namedesc_col.get_cells()[0]
    drawn = cell.create_pango_layout(sview._get_widget_string(sview.get_model()[0][4]), sview, 300)
    label = sview.get_model()[0][4].get_children()[0].lbl_notice
    notice = 'Sends the text you translate to Example & Co. Terms of service'

    assert _italic_text(drawn) == notice
    assert _italic_text(label.get_layout()) == notice


def test_a_row_without_a_notice_shows_no_extra_line():
    sview = SelectView(items=[{'name': 'A', 'desc': 'Local', 'data': 'a'}])

    assert _row_text(sview) == 'A\nLocal'
    assert sview.get_model()[0][4].get_children()[0].lbl_notice is None


def test_a_notice_without_a_link_has_no_link():
    sview = SelectView(items=[_online_item(link=None)])
    label = sview.get_model()[0][4].get_children()[0].lbl_notice

    assert _row_text(sview).endswith('\nSends the text you translate to Example & Co.')
    assert label.get_current_uri() is None
    assert '<a ' not in label.get_label()


def test_activating_the_link_opens_it(monkeypatch):
    opened = []
    monkeypatch.setattr('virtaal.support.openmailto.open', opened.append)
    sview = SelectView(items=[_online_item()])
    label = sview.get_model()[0][4].get_children()[0].lbl_notice

    handled = label.emit('activate-link', 'https://example.org/terms?a=1&b=2')

    assert handled is True
    assert opened == ['https://example.org/terms?a=1&b=2']


def test_get_item_keeps_the_notice_and_link():
    # The live row is rebuilt from get_item() while editing.
    sview = SelectView(items=[_online_item()])

    item = sview.get_item(sview.get_model().get_iter_first())

    assert item['notice'] == _online_item()['notice']
    assert item['link'] == _online_item()['link']


def test_set_item_config_adds_and_removes_a_rows_configure_button():
    # A source ticked in the dialog gets Configure… at once (#4715).
    calls = []
    sview = SelectView(
        items=[
            {'name': 'A', 'data': 'a', 'notice': 'Sends text'},
            {'name': 'B', 'data': 'b'},
        ]
    )

    sview.set_item_config('a', calls.append)

    item = sview.get_item(sview.get_model().get_iter_first())
    assert item['config'] == calls.append
    assert item['notice'] == 'Sends text'
    sview.get_model()[0][4].get_children()[-1].emit('clicked')
    assert len(calls) == 1
    assert 'config' not in sview.get_item(sview.get_model()[1].iter)

    sview.set_item_config('a', None)

    assert 'config' not in sview.get_item(sview.get_model().get_iter_first())
