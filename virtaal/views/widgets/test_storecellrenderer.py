#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import cairo
import pytest
from gi.repository import Gdk, Gtk, Pango
from translate.storage import tmx, xliff
from translate.storage.placeables import StringElem

from virtaal.support import sdlxliff_compat  # noqa: F401 - one unit per segment
from virtaal.views import rendering
from virtaal.views.placeablesguiinfo import NewlineGUI
from virtaal.views.widgets import storecellrenderer
from virtaal.views.widgets.storecellrenderer import (
    StoreCellRenderer,
    compute_optimal_height,
)
from virtaal.views.widgets.storetreemodel import StoreTreeModel


def test_compute_optimal_height_unregistered_type_raises():
    with pytest.raises(NotImplementedError):
        compute_optimal_height(object(), 100)


def test_compute_optimal_height_widget_is_a_noop():
    # Gtk.Widget itself is abstract - Gtk.Separator is a plain concrete
    # widget with no more specific registration of its own, so it
    # dispatches to the Gtk.Widget handler.
    widget = Gtk.Separator()
    compute_optimal_height(widget, 100)  # must not raise


def test_compute_optimal_height_label_sets_size_request():
    label = Gtk.Label(label='hello')
    compute_optimal_height(label, 200)

    assert label.get_size_request() == (200, label.get_size_request()[1])
    assert label.get_size_request()[1] > 0


def _realized_textview(text, pilcrows=0):
    """A real, off-screen-rendered Gtk.TextView with `text` as its
    content - optionally with `pilcrows` real NewlineGUI pilcrow
    widgets (the actual production class, not a stand-in - its
    deliberately-small size_request, smaller than a line of text, is
    exactly what makes this bug real), one inserted before each of
    `text`'s first `pilcrows` newlines."""
    win = Gtk.OffscreenWindow()
    textview = Gtk.TextView()
    textview.role = 'target'
    # unitview.py sets this on every real textview regardless of
    # placeables - without it, a NewlineGUI's own font override (it
    # sets the same font, but only as a side effect of existing) makes
    # a with-pilcrow textview measure in a different font than a plain
    # one, comparing two fonts' line heights instead of the
    # placeable's actual contribution.
    rendering.set_widget_font(textview, rendering.get_target_font_description())
    textview.get_pango_context().set_font_description(rendering.get_target_font_description())
    buf = textview.get_buffer()
    remaining = pilcrows
    while remaining and '\n' in text:
        before, text = text.split('\n', 1)
        buf.insert(buf.get_end_iter(), before)
        widget = NewlineGUI(StringElem('\n'), textview).widgets[0]
        anchor = buf.create_child_anchor(buf.get_end_iter())
        textview.add_child_at_anchor(widget, anchor)
        widget.show()
        buf.insert(buf.get_end_iter(), '\n')
        remaining -= 1
    buf.insert(buf.get_end_iter(), text)
    win.add(textview)
    win.show_all()
    return textview


def test_compute_optimal_height_textview_matches_a_plain_two_line_estimate():
    textview = _realized_textview('First line.\nSecond line.')
    compute_optimal_height(textview, 200)

    assert textview.get_parent().get_size_request()[1] > 0


def test_compute_optimal_height_textview_accounts_for_an_embedded_placeable_widget():
    # The plain-text Pango layout compute_optimal_height() builds its
    # estimate from has no idea about child-anchor widgets (e.g. the
    # pilcrow standing in for a newline) - those take real vertical
    # space this text-only estimate doesn't, undercounting the row
    # height needed and clipping the wrapped line below the widget
    # (#3536).
    plain = _realized_textview('First line.\nSecond line.')
    compute_optimal_height(plain, 200)
    plain_height = plain.get_parent().get_size_request()[1]

    with_pilcrow = _realized_textview('First line.\nSecond line.', pilcrows=1)
    compute_optimal_height(with_pilcrow, 200)
    pilcrow_height = with_pilcrow.get_parent().get_size_request()[1]

    assert pilcrow_height > plain_height


def test_compute_optimal_height_does_not_fully_stack_multiple_embedded_widgets():
    # A unit with several placeables needs a bit more real room than
    # one with a single one, but nowhere near each widget's full own
    # height added on top of the others - a four-pilcrow unit came out
    # roughly four times taller than it needed to be before this.
    text = 'One.\nTwo.\nThree.\nFour.'
    plain = _realized_textview(text)
    compute_optimal_height(plain, 200)
    plain_height = plain.get_parent().get_size_request()[1]

    pilcrow_holder = _realized_textview('\n', pilcrows=1)
    pilcrow_natural_height = pilcrow_holder.get_children()[0].get_preferred_height()[1]

    three_pilcrows = _realized_textview(text, pilcrows=3)
    compute_optimal_height(three_pilcrows, 200)
    three_pilcrows_height = three_pilcrows.get_parent().get_size_request()[1]

    assert plain_height < three_pilcrows_height < plain_height + 3 * pilcrow_natural_height


def test_compute_optimal_height_reflects_a_reused_widgets_new_content():
    # A unit switch reuses the same editor widget - the old anchor
    # widget is destroyed and a new one created for the new unit's
    # content, so this must look at the widget's current children each
    # time, not anything cached from an earlier call.
    textview = _realized_textview('First line.\nSecond line.')
    compute_optimal_height(textview, 200)
    plain_height = textview.get_parent().get_size_request()[1]

    buf = textview.get_buffer()
    buf.set_text('First line.')
    widget = NewlineGUI(StringElem('\n'), textview).widgets[0]
    anchor = buf.create_child_anchor(buf.get_end_iter())
    textview.add_child_at_anchor(widget, anchor)
    widget.show()
    buf.insert(buf.get_end_iter(), '\nSecond line.')
    compute_optimal_height(textview, 200)
    pilcrow_height = textview.get_parent().get_size_request()[1]

    assert pilcrow_height > plain_height


def test_compute_optimal_height_container_skips_invisible_children():
    box = Gtk.Box()
    box.set_visible(True)
    visible_label = Gtk.Label(label='visible')
    visible_label.set_visible(True)
    hidden_label = Gtk.Label(label='hidden')
    hidden_label.set_visible(False)
    box.add(visible_label)
    box.add(hidden_label)

    compute_optimal_height(box, 200)

    assert visible_label.get_size_request()[0] == 200
    assert hidden_label.get_size_request() == (-1, -1)


def _rectangle(width=10, height=10):
    return SimpleNamespace(x=0, y=0, width=width, height=height)


def _blank_pixel(fuzzy, flags):
    """Paint into a fresh transparent surface and return its first
    pixel - non-zero means something was actually painted there."""
    renderer = StoreCellRenderer(None)
    renderer.unit = SimpleNamespace(STATE={}, isfuzzy=lambda: fuzzy)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 10, 10)
    cr = cairo.Context(surface)

    renderer._paint_state_background_if_selected(cr, _rectangle(), flags)

    surface.flush()
    return bytes(surface.get_data()[:4])


def test_paints_fuzzy_background_when_selected():
    # GTK only honours cell_background while a row isn't selected - the
    # selection highlight otherwise unconditionally replaces it,
    # hiding the fuzzy indicator on exactly the rows a translator is
    # most likely to have selected (#3321).
    assert _blank_pixel(fuzzy=True, flags=Gtk.CellRendererState.SELECTED) != b'\x00\x00\x00\x00'


def test_does_not_paint_when_not_selected():
    # GTK's own cell_background already handles this case correctly.
    assert _blank_pixel(fuzzy=True, flags=Gtk.CellRendererState(0)) == b'\x00\x00\x00\x00'


def test_does_not_paint_a_selected_non_fuzzy_row():
    assert _blank_pixel(fuzzy=False, flags=Gtk.CellRendererState.SELECTED) == b'\x00\x00\x00\x00'


# compute_optimal_height() - remaining dispatch branches #


def test_compute_optimal_height_invisible_container_is_a_noop():
    box = Gtk.Box()
    box.set_visible(False)
    label = Gtk.Label(label='hidden')
    box.add(label)

    compute_optimal_height(box, 200)  # must not raise, and must not touch label

    assert label.get_size_request() == (-1, -1)


def test_compute_optimal_height_grid_only_recomputes_its_middle_column_children():
    grid = Gtk.Grid()
    middle = Gtk.Label(label='middle')
    middle.set_name('vbox_middle')
    below = Gtk.Label(label='below')
    below.set_name('vbox_below')
    other = Gtk.Label(label='other')
    other.set_name('not_middle')
    grid.attach(middle, 0, 0, 1, 1)
    grid.attach(below, 0, 1, 1, 1)
    grid.attach(other, 1, 0, 1, 1)

    compute_optimal_height(grid, 200)

    assert middle.get_size_request()[0] == 100  # width / 2
    assert below.get_size_request()[0] == 100
    assert other.get_size_request() == (-1, -1)


def test_compute_optimal_height_grid_leaves_out_its_own_margins():
    # The unit editor's grid has the window margins (#4287).
    grid = Gtk.Grid()
    grid.set_margin_start(12)
    grid.set_margin_end(12)
    middle = Gtk.Label(label='middle')
    middle.set_name('vbox_middle')
    grid.attach(middle, 0, 0, 1, 1)

    compute_optimal_height(grid, 224)

    assert middle.get_size_request()[0] == 100


def test_compute_optimal_height_invisible_textview_is_a_noop():
    textview = Gtk.TextView()
    textview.set_visible(False)
    box = Gtk.Box()
    box.add(textview)

    compute_optimal_height(textview, 200)  # must not raise

    assert box.get_size_request() == (-1, -1)


def test_compute_optimal_height_textview_falls_back_to_source_text_when_buffer_is_empty():
    # An empty buffer (nothing typed yet) still needs a real height
    # estimate - based on the *source* text's own length (adjusted for
    # the target language), since that's the best guess of how much
    # room the eventual translation will need.
    textview = _realized_textview('')
    textview._source_text = 'A reasonably long source sentence.'

    compute_optimal_height(textview, 200)

    assert textview.get_parent().get_size_request()[1] > 0


def test_compute_optimal_height_textview_survives_a_buggy_length_difference(monkeypatch):
    # A language class's own length_difference() misbehaving (#3770)
    # shouldn't crash row-height estimation.
    textview = _realized_textview('')
    textview._source_text = 'A reasonably long source sentence.'

    class _BuggyLang:
        def alter_length(self, text):
            raise TypeError("slice indices must be integers or None or have an __index__ method")

    monkeypatch.setattr(
        'virtaal.views.widgets.storecellrenderer.factory.getlanguage', lambda code: _BuggyLang()
    )

    compute_optimal_height(textview, 200)  # must not raise

    assert textview.get_parent().get_size_request()[1] > 0


def test_compute_optimal_height_label_with_only_whitespace_gets_zero_height():
    label = Gtk.Label(label='   ')

    compute_optimal_height(label, 150)

    # GTK's own size_request getter floors a requested height of 0 to
    # 1 - the real assertion is "requested 0", not "reports back 0".
    width, height = label.get_size_request()
    assert width == 150
    assert height <= 1


# do_set_property() / do_get_property() #


def test_property_roundtrip_via_the_gobject_property_interface():
    renderer = StoreCellRenderer(None)

    renderer.set_property('editable', True)

    assert renderer.get_property('editable') is True


# _get_pango_layout() #


def test_get_pango_layout_sets_the_wrapped_markup_text():
    renderer = StoreCellRenderer(None)
    textview = Gtk.TextView()

    layout = renderer._get_pango_layout(
        textview, 'hello <world>', 200, rendering.get_source_font_description()
    )

    assert 'hello' in layout.get_text()


def test_an_empty_targets_height_estimate_takes_a_surrogate_in_the_source():
    # #5469: the estimate measures the source, which a TS file's
    # <byte value="xd800"/> can hold.
    textview = _realized_textview('')
    textview._source_text = 'a\ud800b'

    compute_optimal_height(textview, 200)

    assert textview.get_parent().get_size_request()[1] > 0


def test_get_pango_layout_shows_a_surrogate_as_a_replacement_character():
    # #5469: a TS file's <byte value="xd800"/> raised UnicodeEncodeError.
    renderer = StoreCellRenderer(None)

    layout = renderer._get_pango_layout(
        Gtk.TextView(), 'a\ud800b', 200, rendering.get_source_font_description()
    )

    assert layout.get_text() == 'a\ufffdb'


def test_get_pango_layout_defaults_a_falsy_text_to_empty():
    renderer = StoreCellRenderer(None)
    textview = Gtk.TextView()

    layout = renderer._get_pango_layout(
        textview, None, 200, rendering.get_source_font_description()
    )

    assert layout.get_text() == ''


# compute_cell_height() #


def _renderer_for_unit(source, target):
    renderer = StoreCellRenderer(
        SimpleNamespace(
            controller=SimpleNamespace(
                main_controller=SimpleNamespace(
                    lang_controller=SimpleNamespace(
                        source_lang=SimpleNamespace(code='en'),
                        target_lang=SimpleNamespace(code='en'),
                    )
                ),
                # A falsy store makes _row_needs_exact_height() always pick
                # the real-measurement branch these tests are exercising.
                get_store=lambda: None,
            ),
            _treeview=SimpleNamespace(
                mark_row_estimated=lambda unit: None, mark_row_measured_exactly=lambda unit: None
            ),
        )
    )
    renderer.unit = SimpleNamespace(STATE={}, isfuzzy=lambda: False, source=source, target=target)
    return renderer


def test_compute_cell_height_uses_the_taller_of_source_and_target():
    renderer = _renderer_for_unit('short', 'a much, much longer translated string than the source')
    textview = Gtk.TextView()

    height = renderer.compute_cell_height(textview, 200)

    assert height > renderer.ROW_PADDING
    _w, target_h = renderer.target_layout.get_pixel_size()
    assert height == target_h + renderer.ROW_PADDING


def _gdk_rectangle(x, y, width, height):
    rectangle = Gdk.Rectangle()
    rectangle.x, rectangle.y, rectangle.width, rectangle.height = x, y, width, height
    return rectangle


def _text_at(renderer, widget, x, y):
    renderer.do_get_size = lambda widget, cell_area: (0, 0, 400, 50)
    cell_area = _gdk_rectangle(0, 100, 400, 50)
    return renderer.text_at(widget, cell_area, x, y)


@pytest.mark.parametrize(
    'side, text',
    [('targets', 'Z\u00f6rp now'), ('sources', '\u00d6pen now')],
    ids=['target', 'source'],
)
def test_text_at_finds_the_clicked_character(side, text):
    # The 6th character, "n", follows a two-byte one.
    renderer = _renderer_for_unit('\u00d6pen now', 'Z\u00f6rp now')
    widget = Gtk.TextView()
    _text_at(renderer, widget, 0, 0)
    source_x, target_x, top = renderer._layout_origins(
        widget, _gdk_rectangle(0, 100, 400, 50), 0, 0, 400
    )
    left, layout = (
        (target_x, renderer.target_layout)
        if side == 'targets'
        else (source_x, renderer.source_layout)
    )
    n = layout.index_to_pos(len(text[:5].encode('utf-8')))
    x = left + (n.x + n.width // 2) // Pango.SCALE
    y = top + (n.y + n.height // 2) // Pango.SCALE

    assert _text_at(renderer, widget, x, y) == (side, text, 5)


def test_text_at_finds_nothing_beside_the_text():
    renderer = _renderer_for_unit('Open', 'Zorp')
    widget = Gtk.TextView()
    _source_x, _target_x, top = renderer._layout_origins(
        widget, _gdk_rectangle(0, 100, 400, 50), 0, 0, 400
    )

    # On the text's line, past its end.
    assert _text_at(renderer, widget, 399, top + 1) is None


def test_compute_cell_height_right_aligns_for_rtl():
    renderer = _renderer_for_unit('source', 'target')
    textview = Gtk.TextView()
    textview.set_direction(Gtk.TextDirection.RTL)

    renderer.compute_cell_height(textview, 200)

    assert renderer.source_layout.get_alignment() == 2  # Pango.Alignment.RIGHT
    assert renderer.target_layout.get_alignment() == 2
    textview.set_direction(Gtk.TextDirection.NONE)


# _row_needs_exact_height() / _unit_index() - the estimate/exact split #


def _fake_unit():
    return SimpleNamespace(STATE={}, isfuzzy=lambda: False)


def _fake_treeview(visible_start, visible_end, model=None):
    return SimpleNamespace(
        get_cached_visible_range=lambda: (visible_start, visible_end), get_model=lambda: model
    )


def test_row_needs_exact_height_true_for_the_last_row_even_far_off_range():
    store = [_fake_unit() for _ in range(100)]
    renderer = StoreCellRenderer(None)
    renderer.unit = store[-1]

    assert renderer._row_needs_exact_height(_fake_treeview(0, 5), store) is True


def test_row_needs_exact_height_true_within_the_viewport_buffer():
    store = [_fake_unit() for _ in range(200)]
    renderer = StoreCellRenderer(None)
    renderer.unit = store[30]  # visible end (10) + VIEWPORT_ROW_BUFFER (25) covers it

    assert renderer._row_needs_exact_height(_fake_treeview(0, 10), store) is True


def test_row_needs_exact_height_false_far_outside_the_viewport():
    store = [_fake_unit() for _ in range(200)]
    renderer = StoreCellRenderer(None)
    renderer.unit = store[100]

    assert renderer._row_needs_exact_height(_fake_treeview(0, 10), store) is False


def test_row_needs_exact_height_uses_rows_not_store_indices():
    # With rows hidden, store index 100 can be the 3rd row on screen.
    store = [_fake_unit() for _ in range(200)]
    model = StoreTreeModel(store, rows=[0, 50, 100, 150])
    renderer = StoreCellRenderer(None)
    renderer.unit = store[100]

    assert renderer._row_needs_exact_height(_fake_treeview(0, 2, model), store) is True


def test_row_needs_exact_height_true_for_the_last_shown_row():
    store = [_fake_unit() for _ in range(200)]
    model = StoreTreeModel(store, rows=list(range(0, 200, 2)))
    renderer = StoreCellRenderer(None)
    renderer.unit = store[198]

    assert renderer._is_last_row(_fake_treeview(0, 2, model), store) is True
    renderer.unit = store[-1]
    assert renderer._is_last_row(_fake_treeview(0, 2, model), store) is False


def test_row_needs_exact_height_true_without_a_store():
    renderer = StoreCellRenderer(None)
    renderer.unit = _fake_unit()

    assert renderer._row_needs_exact_height(_fake_treeview(0, 10), None) is True


def test_row_needs_exact_height_false_when_the_visible_range_is_unknown():
    # Falls back to the estimate rather than forcing exact measurement
    # for every row just because the range is momentarily unknown.
    store = [_fake_unit() for _ in range(5)]
    renderer = StoreCellRenderer(None)
    renderer.unit = store[0]
    treeview = SimpleNamespace(get_cached_visible_range=lambda: None, get_model=lambda: None)

    assert renderer._row_needs_exact_height(treeview, store) is False


def test_unit_index_rebuilds_only_when_the_store_changes():
    store = [_fake_unit(), _fake_unit(), _fake_unit()]
    renderer = StoreCellRenderer(None)

    renderer.unit = store[1]
    assert renderer._unit_index(store) == 1
    cache_after_first = renderer._index_cache

    renderer.unit = store[2]
    assert renderer._unit_index(store) == 2
    assert renderer._index_cache is cache_after_first  # same store, reused

    other_store = [_fake_unit()]
    renderer.unit = other_store[0]
    assert renderer._unit_index(other_store) == 0
    assert renderer._index_cache is not cache_after_first


# _estimate_text_height() / _font_metrics() #


def test_estimate_text_height_is_positive_and_grows_with_more_text():
    renderer = StoreCellRenderer(None)
    textview = Gtk.TextView()
    font_description = rendering.get_source_font_description()

    short_height = renderer._estimate_text_height(textview, 'hi', 200, font_description)
    long_height = renderer._estimate_text_height(textview, 'word ' * 200, 200, font_description)

    assert short_height > 0
    assert long_height > short_height


def test_estimate_text_height_treats_falsy_text_as_a_single_line():
    renderer = StoreCellRenderer(None)
    textview = Gtk.TextView()

    height = renderer._estimate_text_height(
        textview, '', 200, rendering.get_source_font_description()
    )

    assert height > 0


def test_font_metrics_are_cached_per_font_description():
    renderer = StoreCellRenderer(None)
    textview = Gtk.TextView()
    font_description = rendering.get_source_font_description()

    first = renderer._font_metrics(textview, font_description)
    second = renderer._font_metrics(textview, font_description)

    assert first == second
    assert len(renderer._metrics_cache) == 1


# compute_cell_height() - the estimate/exact split, end to end #


def _renderer_for_bulk_store(store, index, visible_start=0, visible_end=5):
    marks = []
    treeview = SimpleNamespace(
        is_resizing=False,
        get_cached_visible_range=lambda: (visible_start, visible_end),
        get_model=lambda: None,
        mark_row_estimated=lambda unit: marks.append(('estimated', unit)),
        mark_row_measured_exactly=lambda unit: marks.append(('exact', unit)),
        schedule_revalidate_visible_estimated_rows=lambda: marks.append(('revalidate',)),
    )
    renderer = StoreCellRenderer(
        SimpleNamespace(
            controller=SimpleNamespace(
                main_controller=SimpleNamespace(
                    lang_controller=SimpleNamespace(
                        source_lang=SimpleNamespace(code='en'),
                        target_lang=SimpleNamespace(code='en'),
                    )
                ),
                get_store=lambda: store,
            ),
            _treeview=treeview,
        )
    )
    renderer.unit = store[index]
    return renderer, marks


def test_compute_cell_height_uses_the_cheap_estimate_far_outside_the_viewport():
    store = [
        SimpleNamespace(STATE={}, isfuzzy=lambda: False, source=f's{i}', target=f't{i}')
        for i in range(200)
    ]
    renderer, marks = _renderer_for_bulk_store(store, index=100)
    textview = Gtk.TextView()

    height = renderer.compute_cell_height(textview, 200)

    assert height > 0
    assert renderer.source_layout is None
    assert renderer.target_layout is None
    assert marks == [('estimated', store[100])]


def test_compute_cell_height_uses_a_real_layout_within_the_viewport():
    store = [
        SimpleNamespace(STATE={}, isfuzzy=lambda: False, source=f's{i}', target=f't{i}')
        for i in range(200)
    ]
    renderer, marks = _renderer_for_bulk_store(store, index=2)
    textview = Gtk.TextView()

    renderer.compute_cell_height(textview, 200)

    assert renderer.source_layout is not None
    assert marks == [('exact', store[2])]


# check_editor_height() #


def _sized_textbox(height, visible=True):
    # Realized (via a real OffscreenWindow, like _realized_textview()
    # above) so the parent box's own get_preferred_size() actually
    # reflects the child's requested height - an unrealized box's
    # requisition stays at its default (0), never recomputed from
    # children at all.
    win = Gtk.OffscreenWindow()
    box = Gtk.Box()
    label = Gtk.Label()
    label.set_size_request(-1, height)
    box.add(label)
    win.add(box)
    win.show()
    box.show()
    if visible:
        label.show()
    # Keep the parent window/box alive for as long as the label is -
    # once their only Python reference (these locals) goes out of
    # scope, the child's own .props.visible silently resets to False,
    # a real PyGObject pitfall (the C-level parent/child link alone
    # isn't enough to keep the Python wrapper's property state intact).
    label._test_parent_refs = (win, box)
    return label


def test_check_editor_height_shrinks_a_too_tall_textbox():
    renderer = StoreCellRenderer(None)
    tall_target = _sized_textbox(500)
    editor = SimpleNamespace(
        _widgets={
            'notes': {},
            'sources': [],
            'targets': [tall_target],
        }
    )

    renderer.check_editor_height(editor, width=200, parentheight=100)

    assert tall_target.get_parent().get_size_request()[1] == 100


def test_check_editor_height_skips_an_invisible_textbox():
    renderer = StoreCellRenderer(None)
    hidden_target = _sized_textbox(500, visible=False)
    visible_source = _sized_textbox(500)
    editor = SimpleNamespace(
        _widgets={
            'notes': {},
            'sources': [visible_source],
            'targets': [hidden_target],
        }
    )

    renderer.check_editor_height(editor, width=200, parentheight=100)

    # The invisible one is left alone - only the visible source got
    # resized (there's only one visible textbox, so it alone absorbs
    # the full max_tb_height, same as the "shrinks" test above).
    assert hidden_target.get_parent().get_size_request() == (-1, -1)
    assert visible_source.get_parent().get_size_request()[1] == 100


def test_check_editor_height_skips_a_textbox_whose_parent_is_hidden():
    # Unused source forms are hidden by their parent only, e.g. a PO
    # msgid_plural box left over when a single-source unit loads.
    renderer = StoreCellRenderer(None)
    stale_source = _sized_textbox(500)
    stale_source.get_parent().hide()
    target = _sized_textbox(500)
    editor = SimpleNamespace(
        _widgets={
            'notes': {},
            'sources': [stale_source],
            'targets': [target],
        }
    )

    renderer.check_editor_height(editor, width=200, parentheight=100)

    assert target.get_parent().get_size_request()[1] == 100


def test_check_editor_height_gives_up_when_notes_leave_no_room():
    renderer = StoreCellRenderer(None)
    tall_target = _sized_textbox(500)
    # check_editor_height() calls get_preferred_size() on the note
    # directly (not via a parent) - it needs to be realized itself,
    # same as _sized_textbox()'s own targets/sources, or its explicit
    # request never shows up in the computed size it reports.
    huge_note = _sized_textbox(1000)
    editor = SimpleNamespace(
        _widgets={
            'notes': {'note1': huge_note},
            'sources': [],
            'targets': [tall_target],
        }
    )

    renderer.check_editor_height(editor, width=200, parentheight=100)  # must not raise

    # No textbox was ever resized - the explicit (not natural) size
    # request stays at its GTK default.
    assert tall_target.get_parent().get_size_request() == (-1, -1)


# do_get_size() - the non-editable branch and the resize-debounce cache #


def _renderer_with_view(is_resizing=False):
    treeview = SimpleNamespace(
        is_resizing=is_resizing,
        get_model=lambda: None,
        mark_row_estimated=lambda unit: None,
        mark_row_measured_exactly=lambda unit: None,
        schedule_revalidate_visible_estimated_rows=lambda: None,
    )
    view = SimpleNamespace(
        _treeview=treeview,
        controller=SimpleNamespace(
            main_controller=SimpleNamespace(
                lang_controller=SimpleNamespace(
                    source_lang=SimpleNamespace(code='en'),
                    target_lang=SimpleNamespace(code='en'),
                )
            ),
            get_store=lambda: None,
        ),
    )
    renderer = StoreCellRenderer(view)
    renderer.unit = SimpleNamespace(STATE={}, isfuzzy=lambda: False, source='src', target='tgt')
    return renderer


def _toplevel_widget():
    win = Gtk.OffscreenWindow()
    win.set_default_size(400, 300)
    box = Gtk.Box()
    win.add(box)
    win.show_all()
    return box


def test_do_get_size_computes_and_caches_height_when_not_resizing():
    renderer = _renderer_with_view(is_resizing=False)
    renderer.editable = False
    widget = _toplevel_widget()

    _x, _y, _width, height = renderer.do_get_size(widget, None)

    assert height > 0
    assert renderer._cached_height == height


def test_do_get_size_reuses_the_cached_height_while_resizing():
    renderer = _renderer_with_view(is_resizing=True)
    renderer.editable = False
    renderer._cached_height = 12345
    widget = _toplevel_widget()

    _x, _y, _width, height = renderer.do_get_size(widget, None)

    assert height == 12345


def test_do_get_size_pads_the_last_units_row_with_extra_scrollable_space():
    renderer = _renderer_with_view(is_resizing=False)
    renderer.editable = False
    renderer.view._treeview.get_allocation = lambda: SimpleNamespace(height=300)
    widget = _toplevel_widget()

    renderer.view.controller.get_store = lambda: []
    _x, _y, _width, height_without_padding = renderer.do_get_size(widget, None)

    renderer._cached_height = None
    renderer.view.controller.get_store = lambda: [renderer.unit]
    _x, _y, _width, height_with_padding = renderer.do_get_size(widget, None)

    assert height_with_padding == height_without_padding + 150


def test_do_get_size_keeps_padding_trailing_for_a_non_active_last_row():
    # A non-active last row (some other unit is being edited) must not
    # shift its content down within the padded cell - that would open
    # up a gap between the previous row and this one's visible source
    # text, instead of the padding staying after it as intended.
    renderer = _renderer_with_view(is_resizing=False)
    renderer.editable = False
    renderer.view._treeview.get_allocation = lambda: SimpleNamespace(height=300)
    renderer.view.controller.get_store = lambda: [renderer.unit]
    widget = _toplevel_widget()

    _x, y_offset, _width, _height = renderer.do_get_size(widget, None)

    assert y_offset == renderer.ROW_PADDING / 2


def test_do_get_size_centres_the_last_units_own_content_when_it_is_active():
    # Once the last row is itself the one being edited, its content
    # needs to sit at the padded cell's own centre - scroll_to_cell
    # centres the whole cell, and every other (unpadded) active row's
    # content already sits at its own cell's centre by construction
    # (ROW_PADDING split evenly above/below), so this keeps the last
    # unit levelled with the rest instead of rendering high.
    renderer = _renderer_with_view(is_resizing=True)
    renderer.editable = True
    renderer._cached_height = 100
    renderer.view._treeview.get_allocation = lambda: SimpleNamespace(height=300)
    renderer.view.controller.get_store = lambda: [renderer.unit]
    widget = _toplevel_widget()

    _x, y_offset, _width, _height = renderer.do_get_size(widget, None)

    assert y_offset == renderer.ROW_PADDING / 2 + 75


def test_set_unit_clears_the_cached_height():
    renderer = StoreCellRenderer(None)
    renderer._cached_height = 999

    renderer.unit = SimpleNamespace(STATE={}, isfuzzy=lambda: False)

    assert renderer._cached_height is None


def test_set_unit_marks_the_cell_background_for_a_fuzzy_unit():
    renderer = StoreCellRenderer(None)

    renderer.unit = SimpleNamespace(STATE={}, isfuzzy=lambda: True)

    assert renderer.props.cell_background_set is True


def test_set_unit_clears_the_cell_background_for_a_non_fuzzy_unit():
    renderer = StoreCellRenderer(None)
    renderer.unit = SimpleNamespace(STATE={}, isfuzzy=lambda: True)

    renderer.unit = SimpleNamespace(STATE={}, isfuzzy=lambda: False)

    assert renderer.props.cell_background_set is False


# do_render() #


def test_do_render_paints_nothing_and_returns_true_when_editable():
    renderer = StoreCellRenderer(None)
    renderer.editable = True

    assert renderer.do_render(None, None, None, None, Gtk.CellRendererState(0)) is True


def test_do_render_paints_the_source_and_target_layouts(monkeypatch):
    # Real pixel-level verification (render to a surface, check
    # non-zero data) hit a genuine Windows-only Cairo failure
    # (cairo.MemoryError on surface.flush(), confirmed via CI - not
    # reproducible on macOS/Linux). Verifying the calls themselves is
    # both more portable and a more direct test of do_render()'s own
    # logic (source/target offsets, which layout goes where) anyway.
    paints = []
    monkeypatch.setattr(
        Gtk,
        'render_layout',
        lambda context, cr, x, y, layout: paints.append({'x': x, 'y': y, 'layout': layout}),
    )
    renderer = _renderer_with_view()
    renderer.editable = False
    widget = _toplevel_widget()

    renderer.do_render(
        object(), widget, _rectangle(200, 50), _rectangle(200, 50), Gtk.CellRendererState(0)
    )

    assert len(paints) == 2
    assert paints[0]['layout'] is renderer.source_layout
    assert paints[1]['layout'] is renderer.target_layout
    assert paints[1]['x'] > paints[0]['x']  # target sits right of source (LTR)


@pytest.mark.parametrize('direction', [Gtk.TextDirection.LTR, Gtk.TextDirection.RTL])
def test_do_render_keeps_the_text_off_the_row_edges_and_apart(monkeypatch, direction):
    # #4287: the source text touched the window's left side.
    paints = []
    monkeypatch.setattr(
        Gtk,
        'render_layout',
        lambda context, cr, x, y, layout: paints.append({'x': x, 'layout': layout}),
    )
    renderer = _renderer_with_view()
    renderer.editable = False
    widget = _toplevel_widget()
    widget.set_direction(direction)
    _x, _y, width, _height = renderer.do_get_size(widget, None)
    margin = rendering.UNIT_MARGIN
    column_width = (width - 3 * margin) / 2

    renderer.do_render(
        object(), widget, _rectangle(width, 50), _rectangle(width, 50), Gtk.CellRendererState(0)
    )

    first, second = margin, margin + column_width + margin
    if direction == Gtk.TextDirection.LTR:
        expected = {'source': first, 'target': second}
    else:
        expected = {'source': second, 'target': first}
    assert paints[0]['layout'] is renderer.source_layout
    assert paints[0]['x'] == expected['source']
    assert paints[1]['x'] == expected['target']
    assert renderer.source_layout.get_width() == int(column_width * Pango.SCALE)
    assert renderer.target_layout.get_width() == int(column_width * Pango.SCALE)


def test_do_render_forces_a_real_layout_for_a_row_do_get_size_only_estimated(monkeypatch):
    # do_get_size()'s own decision reads a cached (so sometimes stale)
    # viewport - must not paint the None layouts an estimated row leaves
    # behind just because that decision was stale (Gtk.render_layout(...,
    # None) raises).
    paints = []
    monkeypatch.setattr(
        Gtk, 'render_layout', lambda context, cr, x, y, layout: paints.append(layout)
    )
    store = [
        SimpleNamespace(STATE={}, isfuzzy=lambda: False, source=f's{i}', target=f't{i}')
        for i in range(200)
    ]
    renderer, _marks = _renderer_for_bulk_store(store, index=100)  # outside the fake viewport
    widget = _toplevel_widget()

    renderer.do_render(
        object(), widget, _rectangle(200, 50), _rectangle(200, 50), Gtk.CellRendererState(0)
    )

    assert renderer.source_layout is not None
    assert renderer.target_layout is not None
    assert paints == [renderer.source_layout, renderer.target_layout]


def test_do_render_leaves_a_row_do_get_size_only_estimated_for_revalidation(monkeypatch):
    # GTK still holds the estimated height, which can be a line short
    # (#3990) - only the revalidation's row_changed() makes it re-query.
    monkeypatch.setattr(Gtk, 'render_layout', lambda context, cr, x, y, layout: None)
    store = [
        SimpleNamespace(STATE={}, isfuzzy=lambda: False, source=f's{i}', target=f't{i}')
        for i in range(200)
    ]
    renderer, marks = _renderer_for_bulk_store(store, index=100)  # outside the fake viewport
    widget = _toplevel_widget()

    renderer.do_render(
        object(), widget, _rectangle(200, 50), _rectangle(200, 50), Gtk.CellRendererState(0)
    )

    assert ('exact', store[100]) not in marks
    assert marks[-1] == ('revalidate',)


# _on_editor_done() / _on_modified() #


def test_on_editor_done_emits_editing_done_with_the_editors_state():
    renderer = StoreCellRenderer(None)
    editor = SimpleNamespace(
        get_path=lambda: '/tmp/f.po:1', must_advance=True, is_modified=lambda: False
    )
    emitted = []
    renderer.connect(
        'editing-done', lambda r, path, advance, modified: emitted.append((path, advance, modified))
    )

    result = renderer._on_editor_done(editor)

    assert result is True
    assert emitted == [('/tmp/f.po:1', True, False)]


def test_on_modified_emits_modified():
    renderer = StoreCellRenderer(None)
    emitted = []
    renderer.connect('modified', lambda r: emitted.append(True))

    renderer._on_modified(None)

    assert emitted == [True]


# _gap_edges() / _paint_gaps() #


def _gap_renderer(rows, unit_index, n=10):
    store = [_fake_unit() for _ in range(n)]
    model = StoreTreeModel(store, rows=rows)
    renderer = StoreCellRenderer(
        SimpleNamespace(controller=SimpleNamespace(get_store=lambda: store))
    )
    renderer.unit = store[unit_index]
    return renderer, SimpleNamespace(
        get_model=lambda: model,
        get_allocation=lambda: SimpleNamespace(height=0),
        get_cursor=lambda: (None, None),
    )


@pytest.mark.parametrize(
    'rows, unit_index, edges',
    [
        ([2, 3, 7], 3, (False, False)),  # follows unit 2 directly
        ([2, 3, 7], 7, (True, True)),  # units 4-6 and 8-9 hidden
        ([2, 3, 7], 2, (True, False)),  # units 0-1 hidden
        ([0, 1, 9], 0, (False, False)),
        ([0, 1, 9], 9, (True, False)),  # last unit of the file
    ],
)
def test_gap_edges_mark_where_units_are_hidden(rows, unit_index, edges):
    renderer, treeview = _gap_renderer(rows, unit_index)

    assert renderer._gap_edges(treeview) == edges


def test_gap_edges_none_when_every_unit_is_shown():
    renderer, treeview = _gap_renderer(None, 5)

    assert renderer._gap_edges(treeview) == (False, False)


class _RecordingCairo:
    def __init__(self):
        self.rectangles = []
        self.filled = False
        self.fills = []  # (rgba, rectangles) in paint order
        self._rgba = None
        self._path = []

    def save(self):
        pass

    def restore(self):
        pass

    def set_source_rgba(self, *rgba):
        self._rgba = rgba

    def rectangle(self, *rect):
        self.rectangles.append(rect)
        self._path.append(rect)

    def fill(self):
        self.filled = True
        self.fills.append((self._rgba, self._path))
        self._path = []


def test_paint_gaps_draws_a_line_on_each_hidden_edge():
    renderer, treeview = _gap_renderer([2, 3, 7], 7)
    cr = _RecordingCairo()

    renderer._paint_gaps(cr, treeview, SimpleNamespace(x=0, y=100, width=300, height=40))

    assert cr.rectangles == [(0, 100, 300, 2), (0, 138, 300, 2)]
    assert cr.filled


def test_paint_gaps_draws_nothing_between_adjacent_units():
    renderer, treeview = _gap_renderer([2, 3, 7], 3)
    cr = _RecordingCairo()

    renderer._paint_gaps(cr, treeview, SimpleNamespace(x=0, y=100, width=300, height=40))

    assert cr.rectangles == []


def test_paint_gaps_puts_the_bottom_line_above_the_last_rows_scroll_padding():
    renderer, treeview = _gap_renderer([2, 3, 7], 7)
    treeview.get_allocation = lambda: SimpleNamespace(height=200)  # 100px padding
    cr = _RecordingCairo()

    renderer._paint_gaps(cr, treeview, SimpleNamespace(x=0, y=100, width=300, height=140))

    assert cr.rectangles[-1] == (0, 138, 300, 2)


# _paint_separator() #


def _rgba(colour):
    rgba = Gdk.RGBA()
    rgba.parse(colour)
    return (rgba.red, rgba.green, rgba.blue, rgba.alpha)


def test_paint_separator_draws_a_theme_line_along_the_rows_top(monkeypatch):
    monkeypatch.setitem(storecellrenderer.current_theme, 'row_separator', '#123456')
    renderer, treeview = _gap_renderer(None, 5)
    cr = _RecordingCairo()

    renderer._paint_separator(cr, treeview, SimpleNamespace(x=0, y=100, width=300, height=40))

    assert cr.fills == [(_rgba('#123456'), [(0, 100, 300, 1)])]


def test_paint_separator_draws_nothing_above_the_first_row():
    renderer, treeview = _gap_renderer([2, 3, 7], 2)
    cr = _RecordingCairo()

    renderer._paint_separator(cr, treeview, SimpleNamespace(x=0, y=0, width=300, height=40))

    assert cr.fills == []


def test_paint_separator_leaves_the_row_below_the_editor_to_the_editors_row():
    renderer, treeview = _gap_renderer(None, 5)
    treeview.get_cursor = lambda: ((4,), None)
    cr = _RecordingCairo()

    renderer._paint_separator(cr, treeview, SimpleNamespace(x=0, y=100, width=300, height=40))

    assert cr.fills == []


def test_paint_separator_draws_the_editors_row_top_and_bottom_line():
    renderer, treeview = _gap_renderer(None, 5)
    renderer.editable = True
    cr = _RecordingCairo()

    renderer._paint_separator(cr, treeview, SimpleNamespace(x=0, y=100, width=300, height=40))

    assert cr.rectangles == [(0, 100, 300, 1), (0, 139, 300, 1)]


def test_paint_separator_draws_no_line_below_the_last_row():
    renderer, treeview = _gap_renderer(None, 9)
    renderer.editable = True
    cr = _RecordingCairo()

    renderer._paint_separator(cr, treeview, SimpleNamespace(x=0, y=100, width=300, height=40))

    assert cr.rectangles == [(0, 100, 300, 1)]


def test_do_render_paints_the_context_gap_over_the_separator(monkeypatch):
    monkeypatch.setitem(storecellrenderer.current_theme, 'row_separator', '#123456')
    monkeypatch.setitem(storecellrenderer.current_theme, 'context_gap', '#654321')
    renderer, treeview = _gap_renderer([2, 3, 7], 7)
    renderer.editable = True
    cr = _RecordingCairo()

    renderer.do_render(
        cr,
        treeview,
        SimpleNamespace(x=0, y=100, width=300, height=40),
        None,
        Gtk.CellRendererState(0),
    )

    assert cr.fills == [
        (_rgba('#123456'), [(0, 100, 300, 1)]),
        (_rgba('#654321'), [(0, 100, 300, 2), (0, 138, 300, 2)]),
    ]


# _clear_last_row_padding() #


def _padding_treeview(found=True):
    base = SimpleNamespace(red=1.0, green=1.0, blue=1.0, alpha=1.0)
    return SimpleNamespace(
        get_style_context=lambda: SimpleNamespace(lookup_color=lambda name: (found, base))
    )


def test_clear_last_row_padding_repaints_a_fuzzy_last_rows_padding():
    renderer = StoreCellRenderer(None)
    renderer.props.cell_background_set = True
    renderer._last_row_padding = lambda treeview: 100
    cr = _RecordingCairo()

    renderer._clear_last_row_padding(
        cr, _padding_treeview(), SimpleNamespace(x=0, y=50, width=300, height=140)
    )

    assert cr.rectangles == [(0, 90, 300, 100)]


@pytest.mark.parametrize('fuzzy, padding', [(False, 100), (True, 0)])
def test_clear_last_row_padding_leaves_other_rows_alone(fuzzy, padding):
    renderer = StoreCellRenderer(None)
    renderer.props.cell_background_set = fuzzy
    renderer._last_row_padding = lambda treeview: padding
    cr = _RecordingCairo()

    renderer._clear_last_row_padding(
        cr, _padding_treeview(), SimpleNamespace(x=0, y=50, width=300, height=140)
    )

    assert cr.rectangles == []


# Growing the editing row while typing (#4182) #


def test_compute_optimal_height_textview_keeps_the_source_estimate_after_the_first_keystroke():
    textview = _realized_textview('')
    textview._source_text = 'Line one\nline two\nline three\nline four\nline five'
    textview._opened_height = None
    compute_optimal_height(textview, 200)
    opened_height = textview.get_parent().get_size_request()[1]

    textview.get_buffer().set_text('a')
    compute_optimal_height(textview, 200)

    assert textview.get_parent().get_size_request()[1] == opened_height


def test_compute_optimal_height_textview_grows_and_shrinks_with_typed_lines():
    textview = _realized_textview('Maak')
    textview._opened_height = None
    compute_optimal_height(textview, 200)
    opened_height = textview.get_parent().get_size_request()[1]

    textview.get_buffer().set_text('Maak\nx\ny\nz')
    compute_optimal_height(textview, 200)
    grown_height = textview.get_parent().get_size_request()[1]
    textview.get_buffer().set_text('Maak')
    compute_optimal_height(textview, 200)

    assert grown_height > opened_height
    assert textview.get_parent().get_size_request()[1] == opened_height


def test_compute_optimal_height_textview_remeasures_the_opened_height_at_a_new_width():
    textview = _realized_textview('A sentence long enough to wrap at a narrow width.')
    textview._opened_height = None
    compute_optimal_height(textview, 100)
    narrow_height = textview.get_parent().get_size_request()[1]

    compute_optimal_height(textview, 1000)

    assert textview.get_parent().get_size_request()[1] < narrow_height


def _regrow_renderer(monkeypatch, measured, editor_height=100, is_resizing=False):
    renderer = _renderer_with_view(is_resizing=is_resizing)
    resizes = []
    column = SimpleNamespace(queue_resize=lambda: resizes.append(True))
    renderer.view._treeview.get_cursor = lambda: ('path', column)
    renderer.view._treeview.scroll_to_cell = lambda *args: resizes.append(('scroll',) + args)
    renderer.view._treeview.get_toplevel = lambda: SimpleNamespace(
        get_allocation=lambda: SimpleNamespace(width=400)
    )
    renderer.view._treeview.get_columns = lambda: [column]
    renderer._editor_height = editor_height
    monkeypatch.setattr(renderer, '_measure_editor', lambda *_args: measured)
    return renderer, resizes


def test_regrow_editor_row_resizes_and_keeps_the_row_in_view_when_its_height_changed(monkeypatch):
    renderer, resizes = _regrow_renderer(monkeypatch, measured=122)
    column = renderer.view._treeview.get_columns()[0]

    renderer._regrow_editor_row(SimpleNamespace(targets=[]))

    assert resizes == [True, ('scroll', 'path', column, False, 0, 0)]


def test_regrow_editor_row_leaves_an_unchanged_height_alone(monkeypatch):
    renderer, resizes = _regrow_renderer(monkeypatch, measured=100)

    renderer._regrow_editor_row(SimpleNamespace(targets=[]))

    assert resizes == []


def test_regrow_editor_row_waits_for_a_window_resize_to_settle(monkeypatch):
    renderer, resizes = _regrow_renderer(monkeypatch, measured=122, is_resizing=True)

    renderer._regrow_editor_row(SimpleNamespace(targets=[]))

    assert resizes == []


def test_regrow_editor_row_needs_a_measured_editing_row(monkeypatch):
    renderer, resizes = _regrow_renderer(monkeypatch, measured=122, editor_height=None)

    renderer._regrow_editor_row(SimpleNamespace(targets=[]))

    assert resizes == []


def test_a_target_buffer_change_schedules_one_regrow_per_burst_of_edits(monkeypatch):
    renderer = _renderer_with_view()
    scheduled = []
    monkeypatch.setattr(
        'virtaal.views.widgets.storecellrenderer.GLib.idle_add',
        lambda func, *args: scheduled.append((func, args)),
    )
    target = Gtk.TextView()
    editor = SimpleNamespace(targets=[target], sources=[])
    renderer._watch_editor_textboxes(editor)
    renderer._watch_editor_textboxes(editor)

    target.get_buffer().set_text('a')
    target.get_buffer().set_text('ab')

    assert scheduled == [(renderer._regrow_editor_row, (editor,))]


def test_a_source_gets_its_scroll_refreshed_on_resize_but_never_regrows_the_row(monkeypatch):
    # Opening a unit selects its first source placeable, scrolling the
    # source while its box still has the previous unit's height.
    renderer = _renderer_with_view()
    scheduled = []
    monkeypatch.setattr(
        'virtaal.views.widgets.storecellrenderer.GLib.idle_add',
        lambda func, *args: scheduled.append((func, args)),
    )
    allocated = []
    monkeypatch.setattr(
        renderer, '_on_textbox_size_allocate', lambda textbox, _alloc: allocated.append(textbox)
    )
    source = Gtk.TextView()
    editor = SimpleNamespace(targets=[], sources=[source])
    renderer._watch_editor_textboxes(editor)
    renderer._watch_editor_textboxes(editor)

    source.get_buffer().set_text('a')
    allocation = Gdk.Rectangle()
    allocation.height = 40
    source.emit('size-allocate', allocation)

    assert allocated == [source]
    assert scheduled == []


def test_a_textbox_whose_height_changed_gets_its_scroll_refreshed_once(monkeypatch):
    renderer = _renderer_with_view()
    scheduled = []
    monkeypatch.setattr(
        'virtaal.views.widgets.storecellrenderer.GLib.idle_add',
        lambda func, *args: scheduled.append((func, args)),
    )
    target = SimpleNamespace()

    renderer._on_textbox_size_allocate(target, SimpleNamespace(height=41))
    renderer._on_textbox_size_allocate(target, SimpleNamespace(height=41))
    renderer._on_textbox_size_allocate(target, SimpleNamespace(height=63))

    assert scheduled == [(renderer._refresh_textbox_scroll, (target,))] * 2


def test_refresh_textbox_scroll_ends_a_running_scroll_animation_then_resizes():
    # GtkTextView skips its scroll-page update on an allocation while the
    # adjustment animates; set_value() is what ends the animation.
    calls = []
    adjustment = SimpleNamespace(
        get_value=lambda: 20, set_value=lambda value: calls.append(('set_value', value))
    )
    target = SimpleNamespace(
        get_parent=lambda: SimpleNamespace(get_vadjustment=lambda: adjustment),
        queue_resize=lambda: calls.append('queue_resize'),
    )

    StoreCellRenderer._refresh_textbox_scroll(target)

    assert calls == [('set_value', 20), 'queue_resize']


def _editor_with_target(text):
    """A real editor box holding one target TextView in a ScrolledWindow,
    shaped like UnitView for _measure_editor() and check_editor_height()."""
    win = Gtk.OffscreenWindow()
    editor = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
    scrolled = Gtk.ScrolledWindow()
    target = Gtk.TextView()
    target.get_buffer().set_text(text)
    scrolled.add(target)
    editor.add(scrolled)
    win.add(editor)
    win.show_all()
    editor.targets = [target]
    editor.sources = []
    editor._widgets = {'notes': {}, 'sources': [], 'targets': [target]}
    editor._test_parent_refs = (win,)
    return editor


def test_measure_editor_grows_with_the_targets_lines():
    renderer = _renderer_with_view()
    editor = _editor_with_target('Maak')
    widget = _toplevel_widget()
    one_line = renderer._measure_editor(editor, widget, 300)

    editor.targets[0].get_buffer().set_text('Maak\ntwee\ndrie\nvier')

    assert renderer._measure_editor(editor, widget, 300) > one_line


def test_do_get_size_records_the_editing_rows_height():
    renderer = _renderer_with_view()
    renderer.editable = True
    editor = _editor_with_target('Maak')
    renderer.view.get_unit_celleditor = lambda unit: editor
    widget = _toplevel_widget()

    _x, _y, _width, height = renderer.do_get_size(widget, None)

    assert renderer._editor_height == renderer._cached_height == height


def test_do_start_editing_watches_the_target_buffers_once():
    renderer = _renderer_with_view()
    editor = _editor_with_target('Maak')
    editor.connect = lambda *args: 1
    renderer.view.get_unit_celleditor = lambda unit: editor
    cell_area = SimpleNamespace(width=300, height=50)

    renderer.do_start_editing(None, None, None, None, cell_area, 0)
    renderer.do_start_editing(None, None, None, None, cell_area, 0)

    assert renderer._watched_buffers == {editor.targets[0].get_buffer()}


# _content_width() #


class _Window(Gtk.Window):
    def get_allocation(self):
        return SimpleNamespace(width=848)

    def get_size(self):
        return (796, 544)


class _ShownWindow(_Window):
    def get_mapped(self):
        return True


def test_content_width_leaves_out_the_wayland_shadow(monkeypatch):
    monkeypatch.setattr(storecellrenderer, 'is_wayland', lambda: True)

    assert storecellrenderer._content_width(_ShownWindow()) == 796


def test_content_width_of_a_hidden_window_is_its_allocation_on_wayland(monkeypatch):
    monkeypatch.setattr(storecellrenderer, 'is_wayland', lambda: True)

    assert storecellrenderer._content_width(_Window()) == 848


def test_measuring_rows_in_a_hidden_window_does_not_measure_them_again(monkeypatch):
    # A hidden window's get_size() asks for its preferred size, which
    # measures the rows: on Wayland, closing Virtaal recursed until
    # RecursionError (#5122).
    monkeypatch.setattr(storecellrenderer, 'is_wayland', lambda: True)
    depth = {'now': 0, 'max': 0}
    content_width = storecellrenderer._content_width

    def counting_content_width(window):
        depth['now'] += 1
        depth['max'] = max(depth['max'], depth['now'])
        try:
            if depth['now'] > 3:
                raise RuntimeError('row measured again while measuring it')
            return content_width(window)
        finally:
            depth['now'] -= 1

    monkeypatch.setattr(storecellrenderer, '_content_width', counting_content_width)

    renderer = _renderer_with_view()
    renderer.editable = False
    model = Gtk.ListStore(str)
    for _row in range(3):
        model.append(['row'])
    treeview = Gtk.TreeView(model=model)
    treeview.append_column(Gtk.TreeViewColumn('', renderer))
    window = Gtk.Window()
    window.add(treeview)
    window.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    window.hide()
    treeview.get_columns()[0].queue_resize()

    try:
        window.get_size()
    finally:
        window.destroy()

    assert depth['max'] == 1


def test_content_width_is_the_allocation_elsewhere(monkeypatch):
    monkeypatch.setattr(storecellrenderer, 'is_wayland', lambda: False)

    assert storecellrenderer._content_width(_Window()) == 848


def test_compute_optimal_height_leaves_out_a_containers_margins():
    # The unit's notes are indented both sides; their label must fit
    # inside, or it widens the editor.
    box = Gtk.Box()
    box.set_margin_start(12)
    box.set_margin_end(12)
    label = Gtk.Label(label='A note')
    box.add(label)
    box.show_all()

    compute_optimal_height(box, 300)

    assert label.get_size_request()[0] == 276


@pytest.mark.parametrize('width', [-1, -0.5, 10])
def test_compute_optimal_height_never_requests_a_width_below_minus_one(width):
    # Before the window is allocated the editor width is -1 ("unknown");
    # taking the margins off that gave GTK an invalid -25 (Gtk-CRITICAL).
    box = Gtk.Box()
    box.set_margin_start(12)
    box.set_margin_end(12)
    label = Gtk.Label(label='A note')
    box.add(label)
    box.show_all()
    requested = []
    label.set_size_request = lambda w, h: requested.append(w)

    compute_optimal_height(box, width)

    assert requested and all(int(w) >= -1 for w in requested)


@pytest.mark.parametrize('width', [-1, -0.5, 10])
def test_compute_optimal_height_keeps_an_unknown_width_inside_the_editor_grid(width):
    # The unit editor's grid has margins too; its middle column's notes
    # asked GTK for a width below -1 before the window was allocated.
    grid = Gtk.Grid()
    grid.set_margin_start(12)
    grid.set_margin_end(12)
    middle = Gtk.Box()
    middle.set_name('vbox_middle')
    label = Gtk.Label(label='A note')
    middle.add(label)
    grid.attach(middle, 0, 0, 1, 1)
    grid.show_all()
    requested = []
    label.set_size_request = lambda w, h: requested.append(w)

    compute_optimal_height(grid, width)

    assert requested and all(int(w) >= -1 for w in requested)


def _trados_unit(source, target):
    data = (
        '<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2"'
        ' xmlns:sdl="http://sdl.com/FileTypes/SdlXliff/1.0" version="1.2">'
        '<file original="f" datatype="x-sdlfilterframework2" source-language="en"'
        ' target-language="af"><body><trans-unit id="u1"><source>All</source>'
        f'<seg-source><mrk mtype="seg" mid="1">{source}</mrk></seg-source>'
        f'<target><mrk mtype="seg" mid="1">{target}</mrk></target>'
        '</trans-unit></body></file></xliff>'
    )
    return xliff.xlifffile.parsestring(data.encode('utf-8')).units[0]


def test_row_text_shows_a_tag_only_segment_as_its_tags():
    comment = '<mrk mtype="x-sdl-comment" sdl:cid="a"><x id="5"/></mrk>'
    unit = _trados_unit(comment, '<g id="2"/><x id="5"/>')

    assert storecellrenderer.row_text(unit.source, lambda: unit.rich_source) == '[5]'
    assert storecellrenderer.row_text(unit.target, lambda: unit.rich_target) == '<2|>[5]'


def test_row_text_of_a_missing_target_is_the_target():
    # A TMX unit with only its source tuv has no rich target.
    unit = tmx.tmxfile.parsestring(
        b'<tmx version="1.4"><header srclang="en"/><body>'
        b'<tu><tuv xml:lang="en"><seg>Open</seg></tuv></tu></body></tmx>'
    ).units[0]

    assert storecellrenderer.row_text(unit.target, lambda: unit.rich_target) is None


def test_row_text_is_the_plain_text_when_there_is_any():
    unit = _trados_unit('Open <x id="5"/>', '')

    assert storecellrenderer.row_text(unit.source, lambda: unit.rich_source) == 'Open '
    assert storecellrenderer.row_text(unit.target, lambda: unit.rich_target) == ''
