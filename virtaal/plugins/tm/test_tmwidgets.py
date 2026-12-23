#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import math
import time
import tracemalloc
from types import SimpleNamespace

import pytest
from gi.repository import Gdk, GObject, Gtk, Pango

from virtaal.common import pan_app
from virtaal.plugins.tm import tmwidgets
from virtaal.plugins.tm.tmwidgets import TMMatchRenderer, TMSourceColRenderer, TMWindow


class _FakeCellRenderer:
    def __init__(self):
        self.properties = {}

    def set_property(self, name, value):
        self.properties[name] = value


def _percent(match_data):
    tree_model = type('M', (), {'get_value': staticmethod(lambda iter, col: match_data)})()
    cell_renderer = _FakeCellRenderer()
    TMWindow._percent_data_func(None, None, cell_renderer, tree_model, None, None)
    return cell_renderer.properties


@pytest.mark.parametrize(
    'lang, expected',
    [
        ('en', '75%'),
        ('fr', '75\u00a0%'),
        ('tr', '%75'),
        ('bn_IN', '৭৫%'),
    ],
)
def test_percent_data_func_shows_the_quality_as_the_ui_language_writes_it(
    monkeypatch, lang, expected
):
    monkeypatch.setattr(pan_app, 'ui_language', lang)

    properties = _percent({'quality': 75, 'source': 'a', 'target': 'b'})

    assert properties['value'] == 75
    assert properties['text'] == expected


def test_percent_data_func_shows_a_question_mark_for_a_match_with_no_quality():
    properties = _percent({'source': 'a', 'target': 'b'})
    assert properties['value'] == 0
    assert properties['text'] == '?'


# TMSourceColRenderer: no-op when the match has no tmsource to show
# (e.g. a plain MT suggestion).


def test_do_get_size_returns_zero_without_a_tm_source():
    renderer = TMSourceColRenderer(view=None)
    renderer.matchdata = {'source': 'a'}

    assert renderer.do_get_size(widget=None, cell_area=None) == (0, 0, 0, 0)


def test_do_render_does_nothing_without_a_tm_source():
    renderer = TMSourceColRenderer(view=None)
    renderer.matchdata = {'source': 'a'}

    renderer.do_render(window=None, widget=None, _background_area=None, cell_area=None, _flags=None)


# update_geometry(): real widgets, real positions - translate/virtaal#1366
# (a unit rendered near the bottom of the screen could push the popup
# off-screen, or, once clamped, over the widget it's anchored to).


def _process_events():
    while Gtk.events_pending():
        Gtk.main_iteration()


# Tall enough to be representative of a real (large/maximized) Virtaal
# window - deliberately much taller than the popup itself, so "is there
# room" is being tested by the target's position within the window, not
# by the window being too short to ever fit the popup at all.
WINDOW_HEIGHT = 700


def _make_source_and_target(position, height=WINDOW_HEIGHT, comment=None):
    """Source and target, each in its own ScrolledWindow as in the real unit
    view, pinned to the 'top' or 'bottom' of the window by a filler, and
    an optional translator comment below the target."""
    window = Gtk.Window()
    window.set_decorated(False)
    vbox = Gtk.VBox()
    textviews = []
    for _ in range(2):
        textview = Gtk.TextView()
        textview.set_size_request(400, 30)
        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.NEVER)
        scrolled.add(textview)
        textviews.append((textview, scrolled))
    (source, source_scrolled), (target, target_scrolled) = textviews
    target.selector_textbox = source
    if position == 'bottom':
        vbox.pack_start(Gtk.Label(), True, True, 0)
    vbox.pack_start(source_scrolled, False, False, 0)
    vbox.pack_start(target_scrolled, False, False, 0)
    if comment is not None:
        label = Gtk.Label(label=comment)
        label.set_size_request(-1, 40)
        vbox.pack_start(label, False, False, 0)
        target.below_widgets = (label,)
    if position == 'top':
        vbox.pack_start(Gtk.Label(), True, True, 0)
    window.add(vbox)
    window.set_default_size(400, height)
    window.show_all()
    _process_events()
    window.move(*_workarea_origin(target))
    _process_events()
    return window, source, target


def _workarea_origin(widget):
    display = Gdk.Display.get_default()
    workarea = display.get_monitor_at_window(
        widget.get_window(Gtk.TextWindowType.WIDGET)
    ).get_workarea()
    return workarea.x + 10, workarea.y + 10


def _popup_span(tmwindow):
    popup_window = tmwindow.get_window()
    top = popup_window.get_root_origin().y
    return top, top + popup_window.get_height()


def _top(textview):
    return textview.get_window(Gtk.TextWindowType.WIDGET).get_origin().y


def _bottom(textview):
    return _top(textview) + textview.get_parent().get_allocation().height


def _fake_view():
    """Just enough of a TMView for the match renderer to size real rows."""
    lang = SimpleNamespace(
        source_lang=SimpleNamespace(code='en'), target_lang=SimpleNamespace(code='af')
    )
    return SimpleNamespace(
        get_target_width=lambda: 400,
        controller=SimpleNamespace(main_controller=SimpleNamespace(lang_controller=lang)),
    )


def _make_tmwindow_with_matches(n=1, show=True):
    tmwindow = TMWindow(_fake_view())
    for i in range(n):
        match = {
            'quality': 90 - i,
            'tmsource': 'Current file',
            'query_str': 'query',
            'source': f'source text {i}',
            'target': f'target text {i}',
        }
        tmwindow.liststore.append([match, f'match {i}'])
    tmwindow.treeview.columns_autosize()
    if show:
        tmwindow.show_all()
        _process_events()
    return tmwindow


def test_rows_height_is_known_before_the_window_is_shown():
    # update_geometry() places the window before it is first shown.
    tmwindow = _make_tmwindow_with_matches(n=3, show=False)
    before = tmwindow.rows_height()

    tmwindow.show_all()
    _process_events()

    assert before > 3 * 20
    assert tmwindow.rows_height() == before

    tmwindow.destroy()


def test_rows_height_counts_the_tm_source_label():
    # A one-line machine translation's row is as tall as its vertical
    # source label, not its text (#5298).
    tmwindow = TMWindow(_fake_view())
    match = {
        'quality': 0,
        'tmsource': 'Apertium',
        'query_str': 'Open',
        'source': 'Open',
        'target': 'Abrir',
    }
    tmwindow.liststore.append([match, 'Abrir'])
    measured = tmwindow.rows_height()

    tmwindow.show_all()
    _process_events()
    row = tmwindow.treeview.get_background_area(Gtk.TreePath(0), tmwindow.tvc_match)

    assert measured == row.height
    tmwindow.destroy()


def test_update_geometry_pops_down_when_there_is_room_below():
    window, _source, target = _make_source_and_target('top')
    tmwindow = _make_tmwindow_with_matches()

    tmwindow.update_geometry(target)
    _process_events()

    top, _ = _popup_span(tmwindow)
    assert top >= _bottom(target)

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_keeps_the_last_size_when_there_are_no_matches():
    # #4400: sized for no rows, the window was later shown with rows at
    # 2 pixels high, too little for its scrollbar.
    window, _source, target = _make_source_and_target('top')
    tmwindow = _make_tmwindow_with_matches()
    tmwindow.update_geometry(target)
    _process_events()
    before = tmwindow.scrolled_window.get_size_request()

    tmwindow.liststore.clear()
    tmwindow.update_geometry(target)

    assert tmwindow.scrolled_window.get_size_request() == before
    assert before.height > 20

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_pops_down_below_the_translator_comment():
    window, _source, target = _make_source_and_target('top', comment='A translator comment')
    tmwindow = _make_tmwindow_with_matches()

    tmwindow.update_geometry(target)
    _process_events()

    top, _ = _popup_span(tmwindow)
    assert top >= _bottom(target) + 40

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_skips_below_widgets_that_are_not_shown():
    # A plural unit's first form anchors below the last form and the
    # comment row; either can be missing.
    window, _source, target = _make_source_and_target('top', comment='A translator comment')
    target.below_widgets = (Gtk.Label(), target.below_widgets[0])
    tmwindow = _make_tmwindow_with_matches()

    tmwindow.update_geometry(target)
    _process_events()

    top, _ = _popup_span(tmwindow)
    assert top >= _bottom(target) + 40

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_ignores_a_hidden_translator_comment():
    window, _source, target = _make_source_and_target('top', comment='')
    target.below_widgets[0].hide()
    _process_events()
    tmwindow = _make_tmwindow_with_matches()

    tmwindow.update_geometry(target)
    _process_events()

    top, _ = _popup_span(tmwindow)
    assert _bottom(target) <= top < _bottom(target) + 40

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_flips_above_the_source_when_there_is_no_room_below():
    window, source, target = _make_source_and_target('bottom')
    tmwindow = _make_tmwindow_with_matches(n=3)

    tmwindow.update_geometry(target)
    _process_events()

    _, bottom = _popup_span(tmwindow)
    assert bottom <= _top(source)

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_stays_below_the_top_of_the_unit_list(monkeypatch):
    # A notice bar above the list, such as crash recovery's, stays uncovered.
    window, source, target = _make_source_and_target('bottom')
    tmwindow = _make_tmwindow_with_matches(n=3)
    list_top = _top(source) - 20
    monkeypatch.setattr(tmwidgets, '_list_top', lambda widget: list_top, raising=False)

    tmwindow.update_geometry(target)
    _process_events()

    top, _bottom_y = _popup_span(tmwindow)
    assert top >= list_top

    tmwindow.destroy()
    window.destroy()


# Too many matches to fit above or below a unit in a short window: the
# popup must shrink rather than cover the unit.


def test_update_geometry_shrinks_above_when_neither_side_fits():
    window, source, target = _make_source_and_target('bottom', height=250)
    tmwindow = _make_tmwindow_with_matches(n=20)
    assert tmwindow.rows_height() > tmwindow.MAX_HEIGHT

    tmwindow.update_geometry(target)
    _process_events()

    top, bottom = _popup_span(tmwindow)
    assert bottom <= _top(source)
    assert bottom - top < tmwindow.MAX_HEIGHT

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_shrinks_below_when_neither_side_fits():
    window, _source, target = _make_source_and_target('top', height=250)
    tmwindow = _make_tmwindow_with_matches(n=20)
    assert tmwindow.rows_height() > tmwindow.MAX_HEIGHT

    tmwindow.update_geometry(target)
    _process_events()

    top, bottom = _popup_span(tmwindow)
    assert top >= _bottom(target)
    assert bottom - top < tmwindow.MAX_HEIGHT
    assert tmwindow.scrolled_window.get_policy()[1] == Gtk.PolicyType.AUTOMATIC

    tmwindow.destroy()
    window.destroy()


@pytest.mark.usefixtures('destroy_new_windows')
@pytest.mark.parametrize('tmsource', ['DeepL', 'Google', 'Apertium'])
def test_update_geometry_fits_a_one_line_suggestion_with_a_short_tm_source(tmsource):
    # The window was never shorter than its scroll bar, leaving a blank
    # strip below a shorter row.
    window, _source, target = _make_source_and_target('top')
    tmwindow = _tmwindow_with_tm_source(tmsource)

    tmwindow.update_geometry(target)
    for _ in range(20):
        _process_events()
        time.sleep(0.01)

    row = tmwindow.treeview.get_background_area(Gtk.TreePath(0), tmwindow.tvc_match)
    border = tmwindow.scrolled_window.get_style_context().get_border(Gtk.StateFlags.NORMAL)
    assert tmwindow.rows_height() == row.height
    assert tmwindow.get_allocated_height() == row.height + border.top + border.bottom
    assert _cell_heights(tmwindow)[2] == _uncapped_height(tmsource, tmwindow.treeview)
    window.destroy()


def test_update_geometry_sizes_the_popup_from_the_real_theme_border(monkeypatch):
    # rows_height() is fixed here rather than measured from real rows -
    # its own real value isn't stable across a full suite run (a known,
    # separate GTK cross-test state issue - #3738), and isn't what this
    # test is about. What matters here is that the *border* added on
    # top of it is queried from the real theme, not a hardcoded guess.
    tmwindow = TMWindow(None)
    monkeypatch.setattr(tmwindow, 'rows_height', lambda: 100)
    tmwindow.show_all()
    _process_events()

    window = Gtk.Window()
    target = Gtk.TextView()
    target.set_size_request(200, 30)
    window.add(target)
    window.show_all()
    _process_events()

    border = tmwindow.scrolled_window.get_style_context().get_border(Gtk.StateFlags.NORMAL)
    expected_height = 100 + border.top + border.bottom

    tmwindow.update_geometry(target)
    _process_events()

    assert tmwindow.get_window().get_height() == expected_height

    tmwindow.destroy()
    window.destroy()


def test_spare_width_goes_to_the_matches_not_the_tm_source_column():
    # update_geometry() sizes the window from the TM Source column's
    # width; if that column took the spare width, each update would make
    # the window wider. GTK gives spare width to the last column unless
    # another one expands.
    tmwindow = TMWindow(None)

    assert tmwindow.tvc_match.get_expand() is True
    assert tmwindow.tvc_tm_source.get_expand() is False


def test_update_geometry_shrinks_back_when_the_target_narrows():
    # #4149: after fullscreen and back, the Matches column kept its
    # fullscreen width.
    window, _source, target = _make_source_and_target('top')
    tmwindow = TMWindow(_fake_view())
    tmwindow.view.get_target_width = lambda: target.get_parent().get_allocation().width
    tmwindow.liststore.append(
        [
            {
                'quality': 90,
                'tmsource': 'Current file',
                'query_str': 'query',
                'source': 'source text',
                'target': 'target text',
            },
            'match',
        ]
    )
    tmwindow.show_all()
    _process_events()

    def update_at(window_width):
        window.resize(window_width, WINDOW_HEIGHT)
        for _ in range(100):
            _process_events()
            if target.get_parent().get_allocation().width == window_width:
                break
            time.sleep(0.01)
        tmwindow.update_geometry(target)
        for _ in range(10):
            _process_events()
            time.sleep(0.01)
        return tmwindow.get_window().get_width(), tmwindow.tvc_match.get_width()

    update_at(400)
    wide_width, wide_match_width = update_at(900)
    width, match_width = update_at(400)

    assert width < wide_width - 400
    assert match_width < wide_match_width - 400

    tmwindow.destroy()
    window.destroy()


def test_update_geometry_waits_until_the_popup_is_realized():
    window, _source, target = _make_source_and_target('top')
    tmwindow = _make_tmwindow_with_matches(show=False)

    tmwindow.update_geometry(target)

    assert not tmwindow.get_realized()
    tmwindow.destroy()
    window.destroy()


def test_update_geometry_waits_until_the_target_is_shown():
    tmwindow = _make_tmwindow_with_matches()
    width = tmwindow.get_window().get_width()
    target = Gtk.TextView()
    scrolled = Gtk.ScrolledWindow()
    scrolled.add(target)

    tmwindow.update_geometry(target)
    _process_events()

    assert tmwindow.get_window().get_width() == width
    tmwindow.destroy()


def test_update_geometry_keeps_to_the_monitor_without_the_windows_frame(monkeypatch):
    window, _source, target = _make_source_and_target('top')
    tmwindow = _make_tmwindow_with_matches()
    monkeypatch.setattr(target, 'get_toplevel', lambda: SimpleNamespace(get_window=lambda: None))

    tmwindow.update_geometry(target)
    _process_events()

    top, bottom = _popup_span(tmwindow)
    workarea = (
        Gdk.Display.get_default()
        .get_monitor_at_window(target.get_window(Gtk.TextWindowType.WIDGET))
        .get_workarea()
    )
    assert top >= _bottom(target)
    assert bottom <= workarea.y + workarea.height
    tmwindow.destroy()
    window.destroy()


def _drawn_pixels(renderer, widget):
    """The pixels C{renderer} draws for its matchdata in a realized view
    like C{widget}, beyond those of a row it draws nothing for."""

    def render(matchdata):
        liststore = Gtk.ListStore(GObject.TYPE_PYOBJECT)
        liststore.append([matchdata])
        view = Gtk.TreeView(model=liststore)
        view.set_direction(widget.get_direction())
        view.set_headers_visible(False)
        view.append_column(Gtk.TreeViewColumn('', renderer, matchdata=0))
        window = Gtk.OffscreenWindow()
        window.set_size_request(400, 200)
        window.add(view)
        window.show_all()
        _process_events()
        pixels = window.get_pixbuf().get_pixels()
        window.destroy()
        return pixels

    matchdata = renderer.matchdata
    blank = render({'source': '', 'target': '', 'query_str': '', 'quality': 0})
    drawn = render(matchdata)
    renderer.matchdata = matchdata
    return sum(1 for a, b in zip(drawn, blank) if a != b)


@pytest.mark.parametrize('direction', [Gtk.TextDirection.LTR, Gtk.TextDirection.RTL])
def test_tm_source_is_drawn_in_either_direction(direction):
    widget = Gtk.TreeView()
    widget.set_direction(direction)
    renderer = TMSourceColRenderer(view=None)
    renderer.matchdata = {'tmsource': 'Current file'}

    assert _drawn_pixels(renderer, widget) > 0
    assert renderer.get_property('matchdata') == {'tmsource': 'Current file'}


def test_tm_source_with_markup_characters_is_shown():
    # An XLIFF alt-trans origin attribute goes into the TM source as is.
    widget = Gtk.TreeView()
    renderer = TMSourceColRenderer(view=None)
    renderer.matchdata = {'tmsource': 'Tom and Jerry'}
    plain = renderer.do_get_size(widget, None)
    renderer.matchdata = {'tmsource': 'Tom & Jerry'}

    assert renderer.do_get_size(widget, None)[3] > plain[3] * 3 // 4
    assert _drawn_pixels(renderer, widget) > 0


def _match_renderer(**match):
    renderer = TMMatchRenderer(_fake_view())
    renderer.matchdata = dict(
        {'quality': 90, 'query_str': 'query', 'source': 'source text', 'target': 'target text'},
        **match,
    )
    return renderer


def test_a_machine_translation_shows_only_its_target():
    widget = Gtk.TreeView()
    tm_height = _match_renderer().do_get_size(widget, None)[3]
    mt = _match_renderer(quality=0, source='query')

    mt_height = mt.do_get_size(widget, None)[3]

    assert mt.source_layout is None
    assert mt_height < tm_height
    assert _drawn_pixels(mt, widget) > 0
    assert mt.get_property('matchdata')['quality'] == 0


def test_the_source_line_marks_only_what_the_suggestion_still_differs_in():
    # An accelerator the suggestion was adapted to isn't a difference (#5415).
    widget = Gtk.TreeView()
    plain = _match_renderer(source='&Save', query_str='Sa_ve')
    adapted = _match_renderer(
        source='&Save', query_str='Sa_ve', shown_source='Save', shown_query='Save'
    )

    plain.do_get_size(widget, None)
    adapted.do_get_size(widget, None)

    assert plain.source_layout.get_attributes().get_attributes()
    assert adapted.source_layout.get_text() == 'Save'
    assert not adapted.source_layout.get_attributes().get_attributes()


def test_match_text_is_right_aligned_in_a_right_to_left_view():
    widget = Gtk.TreeView()
    widget.set_direction(Gtk.TextDirection.RTL)
    renderer = _match_renderer()

    renderer.do_get_size(widget, None)

    assert renderer.target_layout.get_alignment() == Pango.Alignment.RIGHT
    assert renderer.source_layout.get_alignment() == Pango.Alignment.RIGHT


@pytest.mark.parametrize(
    'text,expected',
    [
        ('', ('', False)),
        ('short', ('short', False)),
        ('line\n' * 5 + 'line', ('line\n' * 5 + 'line', False)),
        ('line\n' * 2000, ('line\n' * 5 + 'line', True)),
        ('x' * 5000, ('x' * tmwidgets.SHOWN_CHARS, True)),
    ],
)
def test_shown_cuts_a_suggestion_to_what_a_row_can_show(text, expected):
    assert tmwidgets._shown(text) == expected


def test_shown_only_splits_the_start_of_a_huge_suggestion():
    text = 'line\n' * 200000
    tracemalloc.start()
    try:
        tmwidgets._shown(text)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()

    assert peak < 100000


@pytest.mark.parametrize('target', ['line\n' * 2000, 'word ' * 2000])
def test_a_long_suggestion_fits_in_the_tm_window(target):
    # #4453: a 2,000-line target was laid out in full on every focus change,
    # and a long one hid its percentage below the window's edge.
    tmwindow = _make_tmwindow_with_matches(n=0, show=False)
    try:
        match = {
            'quality': 90,
            'tmsource': 'Current file',
            'query_str': 'query',
            'source': 'source',
            'target': target,
        }
        tmwindow.liststore.append([match, 'match'])

        assert tmwindow.rows_height() < tmwindow.MAX_HEIGHT
        renderer = tmwindow.tvc_match.get_cells()[0]
        shown = renderer.target_layout.get_text()
        assert shown.count('\n') < tmwidgets.SHOWN_LINES
        assert shown.endswith('…')
    finally:
        tmwindow.destroy()


# #5300: a long TM source name is shortened to what the rest of its row
# needs, so the row isn't as tall as the name is long.

LONG_TM_SOURCE = 'This file\nApertium machine translation'


def _tmwindow_with_tm_source(tmsource, quality=0, show=True):
    tmwindow = TMWindow(_fake_view())
    match = {
        'quality': quality,
        'tmsource': tmsource,
        'query_str': 'Open',
        'source': 'Open' if quality == 0 else 'Opened',
        'target': 'Abrir',
    }
    tmwindow.liststore.append([match, 'Ctrl+1'])
    if show:
        tmwindow.show_all()
        _process_events()
    return tmwindow


def _cell_heights(tmwindow):
    itr = tmwindow.liststore.get_iter_first()
    heights = []
    for column in tmwindow.treeview.get_columns():
        column.cell_set_cell_data(tmwindow.liststore, itr, False, False)
        heights.append(column.cell_get_size().height)
    return heights


def _uncapped_height(tmsource, widget):
    renderer = TMSourceColRenderer(view=None)
    renderer.matchdata = {'tmsource': tmsource}
    return renderer.do_get_size(widget, None)[3]


@pytest.mark.usefixtures('destroy_new_windows')
@pytest.mark.parametrize('quality', [0, 90])
def test_a_long_tm_source_is_shortened_to_what_its_row_needs(quality):
    tmwindow = _tmwindow_with_tm_source(LONG_TM_SOURCE, quality)
    perc, match, source = _cell_heights(tmwindow)
    row = tmwindow.treeview.get_background_area(Gtk.TreePath(0), tmwindow.tvc_match)

    assert source < _uncapped_height(LONG_TM_SOURCE, tmwindow.treeview) * 2 // 3
    assert tmwindow.rows_height() == row.height

    renderer = tmwindow.tm_source_renderer
    layout = renderer._get_layout(tmwindow.treeview)[0]
    metrics = layout.get_context().get_metrics(layout.get_font_description(), None)
    shortest = math.ceil(renderer.MIN_CHARS * metrics.get_approximate_char_width() / Pango.SCALE)
    assert layout.is_ellipsized()
    assert layout.get_width() >= renderer.MIN_CHARS * metrics.get_approximate_char_width()
    assert source <= max(perc, match, shortest + renderer.YPAD * 2)
    tmwindow.destroy()


@pytest.mark.usefixtures('destroy_new_windows')
def test_each_line_of_a_tm_source_is_shortened_on_its_own():
    tmwindow = _tmwindow_with_tm_source(LONG_TM_SOURCE)
    _cell_heights(tmwindow)
    renderer = tmwindow.tm_source_renderer
    layout = renderer._get_layout(tmwindow.treeview)[0]
    renderer.matchdata = {'tmsource': 'This file'}
    whole = renderer._get_layout(tmwindow.treeview)[0]

    assert layout.get_line_count() == 2
    assert not whole.is_ellipsized()
    first_line = layout.get_line_readonly(0).get_pixel_extents()[1].width
    assert first_line == whole.get_pixel_size().width
    tmwindow.destroy()


@pytest.mark.usefixtures('destroy_new_windows')
@pytest.mark.parametrize(
    'tmsource',
    ['Amagama', 'amaGama', 'Apertium', 'Google', 'Moses', 'Local TM', 'Remote TM', 'This file'],
)
def test_a_short_tm_source_is_shown_whole_beside_a_one_line_suggestion(tmsource):
    tmwindow = _tmwindow_with_tm_source(tmsource)
    source = _cell_heights(tmwindow)[2]

    assert not tmwindow.tm_source_renderer._get_layout(tmwindow.treeview)[0].is_ellipsized()
    assert source == _uncapped_height(tmsource, tmwindow.treeview)
    tmwindow.destroy()


def _tooltip_over(tmwindow, column, monkeypatch):
    treeview = tmwindow.treeview
    area = treeview.get_cell_area(Gtk.TreePath(0), column)
    x, y = treeview.convert_bin_window_to_widget_coords(
        area.x + area.width // 2, area.y + area.height // 2
    )
    shown = []
    monkeypatch.setattr(Gtk.Tooltip, 'set_text', lambda tooltip, text: shown.append(text))
    tooltip = GObject.new(Gtk.Tooltip)
    if not treeview.emit('query-tooltip', x, y, False, tooltip) or not shown:
        return None
    return shown[-1]


@pytest.mark.usefixtures('destroy_new_windows')
def test_the_tm_source_tooltip_is_the_whole_name_and_the_shortcut(monkeypatch):
    tmwindow = _tmwindow_with_tm_source(LONG_TM_SOURCE)
    source = tmwindow.tvc_tm_source

    assert _tooltip_over(tmwindow, source, monkeypatch) == LONG_TM_SOURCE + '\nCtrl+1'
    assert _tooltip_over(tmwindow, tmwindow.tvc_match, monkeypatch) == 'Ctrl+1'
    # Only the first nine suggestions have a shortcut.
    tmwindow.liststore.set_value(tmwindow.liststore.get_iter_first(), 1, '')
    assert _tooltip_over(tmwindow, source, monkeypatch) == LONG_TM_SOURCE
    tmwindow.destroy()


def _tm_source_ink(direction, tmsource):
    """Where a TM source is drawn in a realized view, and its cell there.

    Drawn into GTK's own window: on Windows pycairo has its own cairo, and
    GTK can't draw text into its surfaces."""

    def render(matchdata):
        liststore = Gtk.ListStore(GObject.TYPE_PYOBJECT)
        liststore.append([matchdata])
        view = Gtk.TreeView(model=liststore)
        view.set_direction(direction)
        view.set_headers_visible(False)
        view.get_selection().set_mode(Gtk.SelectionMode.NONE)
        # Rows as tall with the name as without it.
        spacer = Gtk.CellRendererText()
        spacer.set_fixed_size(-1, 100)
        filler = Gtk.TreeViewColumn('', spacer)
        filler.set_expand(True)
        column = Gtk.TreeViewColumn('', TMSourceColRenderer(view=None), matchdata=0)
        view.append_column(filler)
        view.append_column(column)
        window = Gtk.OffscreenWindow()
        window.set_size_request(200, 200)
        window.add(view)
        window.show_all()
        _process_events()
        area = view.get_cell_area(Gtk.TreePath(0), column)
        area.x, area.y = view.convert_bin_window_to_widget_coords(area.x, area.y)
        area.x, area.y = view.translate_coordinates(window, area.x, area.y)
        pixbuf = window.get_pixbuf()
        window.destroy()
        return pixbuf, area

    blank, _area = render({})
    drawn, cell = render({'tmsource': tmsource})
    stride, channels = drawn.get_rowstride(), drawn.get_n_channels()
    ink = [
        (i % stride // channels, i // stride)
        for i, (a, b) in enumerate(zip(drawn.get_pixels(), blank.get_pixels()))
        if a != b and i % stride < drawn.get_width() * channels
    ]
    return ink, cell


@pytest.mark.usefixtures('destroy_new_windows')
@pytest.mark.parametrize('direction', [Gtk.TextDirection.LTR, Gtk.TextDirection.RTL])
def test_tm_source_is_drawn_inside_its_cell(direction):
    # Turned the other way in a right-to-left view, it was drawn above it.
    ink, cell = _tm_source_ink(direction, 'Apertium')

    xs, ys = [x for x, _ in ink], [y for _, y in ink]
    assert ink
    assert cell.x <= min(xs) and max(xs) < cell.x + cell.width
    assert cell.y <= min(ys) and max(ys) < cell.y + cell.height
    # On its side.
    assert max(ys) - min(ys) > max(xs) - min(xs)
