#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import re
import time
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import pytest
from gi.repository import Gdk, Gtk
from lxml import etree
from translate.storage import pypo, xliff

from virtaal.common.platform import platform
from virtaal.modes import searchmode
from virtaal.modes.searchmode import SearchMode
from virtaal.support.pogrep_compat import GrepFilter
from virtaal.views.theme import current_theme, rgba_to_str


class _Fake:
    """A plain, hashable stand-in for a widget - unlike SimpleNamespace,
    whose own __eq__ makes it unusable as a dict key."""

    def __init__(self, **kwargs):
        self.__dict__.update(kwargs)


class _FakeTextbox(_Fake):
    """A stand-in for TextBox with a real Gtk.TextBuffer - enough for
    the highlighting/selection code, which only ever touches .buffer,
    .get_text(), .elem, .role, .props.visible and .grab_focus()."""

    def __init__(self, role, text=''):
        self.role = role
        self.buffer = Gtk.TextBuffer()
        self.buffer.set_text(text)
        self.elem = object()  # no gui_info - takes the plain-offset path
        self.props = SimpleNamespace(visible=True, vadjustment=None)

    def get_text(self):
        return self.buffer.get_text(self.buffer.get_start_iter(), self.buffer.get_end_iter(), True)

    def grab_focus(self):
        pass


class _FakeStoreModel:
    def __init__(self, units):
        self.units = units
        self.stats = {'total': list(range(len(units)))}

    def get_units(self):
        return self.units

    def __getitem__(self, index):
        return self.units[index]


class _FakeMatch:
    def __init__(self, unit, part_n, start, end):
        self.unit = unit
        self.part = 'target'
        self.part_n = part_n
        self.start = start
        self.end = end


def test_replace_match_updates_plural_target_string():
    """replace_match()'s plural branch read an undefined `strings` name
    instead of match.unit.target.strings - raised NameError on every
    replace of a plural target when no unit_controller is wired in
    (the "replace all" style call path)."""
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(main_controller=SimpleNamespace(unit_controller=None))

    unit = pypo.pofile.parsestring(
        b'msgid "cat"\nmsgid_plural "cats"\nmsgstr[0] "kat"\nmsgstr[1] "katte"\n'
    ).units[0]
    match = _FakeMatch(unit, part_n=1, start=0, end=5)

    mode.replace_match(match, 'honde')

    assert unit.target.strings == ['kat', 'honde']


_TAGGED_XLIFF = (
    '<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">'
    '<file original="x" source-language="en" target-language="af" datatype="plaintext"><body>'
    '<trans-unit id="1"><source>Click <g id="1">here</g> now</source>'
    '<target state="translated">Klik <g id="1">hier</g> nou</target></trans-unit>'
    '<trans-unit id="2"><source>Open <x id="1"/> now</source>'
    '<target>Klik <x id="1"/> nou</target></trans-unit>'
    '</body></file></xliff>'
)


def _tagged_unit(n=0):
    return xliff.xlifffile.parsestring(_TAGGED_XLIFF.encode('utf-8')).units[n]


@pytest.mark.parametrize(
    ('rich', 'plain', 'offsets'),
    [
        ('Klik  nou', 'Klik nou', [0, 1, 2, 3, 4, 6, 7, 8, 9]),
        # A whitespace run other than one space still maps to plain's space.
        ('a\nb c', 'a b c', [0, 1, 2, 3, 4, 5]),
        ('a \n b', 'a b', [0, 1, 4, 5]),
    ],
)
def test_rich_offset_maps_collapsed_whitespace(rich, plain, offsets):
    assert [searchmode._rich_offset(rich, plain, k) for k in range(len(plain) + 1)] == offsets


@pytest.mark.parametrize(
    ('n', 'word', 'replacement', 'expected'),
    [
        # #4714: Replace dropped the inline tags.
        (0, 'nou', 'dadelik', 'Klik <g id="1">hier</g> dadelik'),
        (0, 'hier', 'daar', 'Klik <g id="1">daar</g> nou'),
        (0, 'hier nou', 'nou', 'Klik <g id="1">nou</g>'),
        # The target's own spaces round <x/> collapse to one in unit.target.
        (1, 'nou', 'dadelik', 'Klik <x id="1"/> dadelik'),
    ],
)
def test_replace_match_keeps_the_inline_tags_of_an_xliff_target(n, word, replacement, expected):
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(main_controller=SimpleNamespace(unit_controller=None))
    unit = _tagged_unit(n)
    start = unit.target.index(word)

    mode.replace_match(_FakeMatch(unit, 0, start, start + len(word)), replacement)

    target = unit.xmlelement.find('{urn:oasis:names:tc:xliff:document:1.2}target')
    xml = etree.tostring(target, encoding='unicode', with_tail=False)
    assert xml[xml.index('>') + 1 : xml.rindex('<')] == expected


def _xliff_unit(source, target):
    u = xliff.xlifffile().addsourceunit(source)
    u.target = target
    return u


def test_replace_all_on_xliff_units():
    """_get_unit_matches_dict() keyed matches by the unit object itself
    - translate-toolkit's lxml-based units (XLIFF, TMX, TS) define
    __eq__ without __hash__, making them unhashable, so clicking
    "Replace All" on any such file crashed with TypeError before a
    single replacement happened (#3258)."""
    units = [
        _xliff_unit("Don't know", "Don't know"),
        _xliff_unit("x", "Don't know and also Don't know"),
    ]
    f = GrepFilter(
        searchstring="Don't know",
        searchparts=('target',),
        ignorecase=True,
        useregexp=False,
        max_matches=200000,
    )
    matches, _ = f.getmatches(units)

    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=None,
            undo_controller=SimpleNamespace(record_start=lambda: None, record_stop=lambda: None),
        )
    )
    mode.matches = matches
    mode.ent_replace = SimpleNamespace(get_text=lambda: 'REPLACED')
    mode._search_timeout = 0  # _cancel_search_timeout() then no-ops
    mode.update_search = lambda: None  # not under test here

    mode._replace_all()  # must not raise

    assert units[0].target == 'REPLACED'
    assert units[1].target == 'REPLACED and also REPLACED'


def _sdlxliff_units(*locked):
    units = ''.join(
        f'<trans-unit id="{n}"><source>Open</source>'
        f'<seg-source><mrk mtype="seg" mid="{n}">Open</mrk></seg-source>'
        f'<target><mrk mtype="seg" mid="{n}">Oop</mrk></target>'
        f'<sdl:seg-defs><sdl:seg id="{n}" locked="{str(lock).lower()}"/></sdl:seg-defs>'
        '</trans-unit>'
        for n, lock in enumerate(locked)
    )
    data = (
        '<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2"'
        ' xmlns:sdl="http://sdl.com/FileTypes/SdlXliff/1.0" version="1.2">'
        '<file original="a" datatype="x-sdlfilterframework2" source-language="en"'
        f' target-language="af"><body>{units}</body></file></xliff>'
    )
    return xliff.xlifffile.parsestring(data.encode('utf-8')).units


def test_replace_all_leaves_a_locked_trados_segment_alone():
    units = _sdlxliff_units(True, False)
    f = GrepFilter(searchstring='Oop', searchparts=('target',), ignorecase=True, useregexp=False)
    selected = []
    written = []
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=SimpleNamespace(
                view=SimpleNamespace(targets=[None]),
                get_unit_target=lambda n: 'Oop',
                set_unit_target=lambda n, text: written.append(text),
            ),
            select_unit=selected.append,
            undo_controller=SimpleNamespace(
                record_start=lambda: None,
                record_stop=lambda: None,
                push_current_text=lambda textbox: None,
            ),
        )
    )
    mode.matches, _ = f.getmatches(units)
    mode.ent_replace = SimpleNamespace(get_text=lambda: 'Maak oop')
    mode._search_timeout = 0
    mode.update_search = lambda: None

    mode._replace_all()

    assert selected == [units[1]]
    assert written == ['Maak oop']


def test_replace_all_replaces_in_each_trados_segment_alone():
    data = (
        '<xliff xmlns="urn:oasis:names:tc:xliff:document:1.2"'
        ' xmlns:sdl="http://sdl.com/FileTypes/SdlXliff/1.0" version="1.2">'
        '<file original="a" datatype="x-sdlfilterframework2" source-language="en"'
        ' target-language="af"><body><trans-unit id="1"><source>Open. Open. Open.</source>'
        '<seg-source><mrk mtype="seg" mid="1">Open.</mrk> <mrk mtype="seg" mid="2">Open.</mrk>'
        ' <mrk mtype="seg" mid="3">Open.</mrk></seg-source>'
        '<target><mrk mtype="seg" mid="1">Oop.</mrk> <mrk mtype="seg" mid="2">Oop.</mrk>'
        ' <mrk mtype="seg" mid="3">Oop oop.</mrk></target>'
        '<sdl:seg-defs><sdl:seg id="1"/><sdl:seg id="2" locked="true"/><sdl:seg id="3"/>'
        '</sdl:seg-defs></trans-unit></body></file></xliff>'
    )
    units = xliff.xlifffile.parsestring(data.encode('utf-8')).units
    f = GrepFilter(searchstring='oop', searchparts=('target',), ignorecase=True, useregexp=False)
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=None,
            undo_controller=SimpleNamespace(record_start=lambda: None, record_stop=lambda: None),
        )
    )
    mode.matches, _ = f.getmatches(units)
    mode.ent_replace = SimpleNamespace(get_text=lambda: 'Maak oop')
    mode._search_timeout = 0
    mode.update_search = lambda: None

    mode._replace_all()

    assert [u.target for u in units] == ['Maak oop.', 'Oop.', 'Maak oop Maak oop.']
    target = units[0].xmlelement.find(units[0].namespaced('target'))
    assert [m.tail for m in target] == [' ', ' ', None]


def test_replace_all_with_no_replacement_text_deletes_every_match():
    units = [_xliff_unit("x", "Don't know and also Don't know")]
    f = GrepFilter(
        searchstring="Don't know",
        searchparts=('target',),
        ignorecase=True,
        useregexp=False,
        max_matches=200000,
    )
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=None,
            undo_controller=SimpleNamespace(record_start=lambda: None, record_stop=lambda: None),
        )
    )
    mode.matches, _ = f.getmatches(units)
    mode.ent_replace = SimpleNamespace(get_text=lambda: '')
    mode._search_timeout = 0
    mode.update_search = lambda: None

    mode._replace_all()

    assert units[0].target == ' and also '


def test_set_search_bg_accepts_a_colour():
    # A malformed generated CSS string raises Gtk.CssProvider's own
    # GLib.GError - this is really a check that the string built here
    # is valid CSS, not just that the call completes.
    mode = SearchMode.__new__(SearchMode)
    mode.ent_search = Gtk.Entry()
    mode._search_bg_provider = None

    mode._set_search_bg('#f66')


def _pixels(widget):
    import cairo

    alloc = widget.get_allocation()
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, alloc.width, alloc.height)
    widget.draw(cairo.Context(surface))
    surface.flush()
    return surface, bytes(surface.get_data())


# pycairo ships its own cairo on Windows, so GTK can't draw into its surfaces.
@pytest.mark.skipif(platform.is_windows, reason='pycairo and GTK use different cairo libraries')
def test_set_search_bg_leaves_the_selection_colour_alone():
    # Selected text was drawn on the box's own background colour, so a
    # double-clicked word looked deleted (#5151).
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    mode = SearchMode.__new__(SearchMode)
    mode.ent_search = Gtk.Entry()
    mode._search_bg_provider = None
    window = Gtk.Window()
    window.add(mode.ent_search)
    mode.ent_search.set_text('second finger')
    # Before showing: under Xvfb a provider added later only applies on
    # the next frame, which drawing directly doesn't run.
    mode._set_search_bg('#00ff00')
    window.show_all()
    try:
        mode.ent_search.grab_focus()
        mode.ent_search.select_region(7, 13)
        # Until it's laid out the entry has no usable size (Windows).
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not (
            mode.ent_search.get_mapped() and mode.ent_search.get_allocated_width() > 50
        ):
            Gtk.main_iteration_do(False)
        assert mode.ent_search.get_allocated_width() > 50, 'the search box was never laid out'
        for _ in range(50):
            Gtk.main_iteration_do(False)
        surface, data = _pixels(mode.ent_search)
        layout = mode.ent_search.get_layout()
        x_offset, y_offset = mode.ent_search.get_layout_offsets()
        start = layout.index_to_pos(7)
        end = layout.index_to_pos(13)
        x0 = x_offset + start.x // 1024
        x1 = x_offset + end.x // 1024
        y0 = y_offset + start.y // 1024
        y1 = y0 + start.height // 1024
        stride = surface.get_stride()
        green = 0
        total = 0
        for y in range(y0 + 1, y1 - 1):
            for x in range(x0 + 1, x1 - 1):
                b, g, r = data[y * stride + 4 * x : y * stride + 4 * x + 3]
                total += 1
                if g > 200 and r < 60 and b < 60:
                    green += 1
        assert total > 0
        assert green < total // 4, '%d of %d selected pixels have the box colour' % (green, total)
        # The box itself still gets the colour, after the text.
        b, g, r = data[
            (y0 + y1) // 2 * stride + 4 * (x1 + 6) : (y0 + y1) // 2 * stride + 4 * (x1 + 6) + 3
        ]
        assert g > 200 and r < 60 and b < 60, 'the box is not green: %r' % ((r, g, b),)
    finally:
        window.destroy()


def test_set_search_bg_removes_its_previous_provider_on_a_later_call(monkeypatch):
    """Each call used to only ever add a new provider - toggling
    between the warning colour and the default on every keystroke
    would accumulate one per keystroke, never freed."""
    mode = SearchMode.__new__(SearchMode)
    mode.ent_search = Gtk.Entry()
    mode._search_bg_provider = None

    removed = []
    style = mode.ent_search.get_style_context()
    monkeypatch.setattr(style, 'remove_provider', lambda provider: removed.append(provider))

    mode._set_search_bg('#f66')
    first_provider = mode._search_bg_provider
    mode._set_search_bg('#fff')

    assert removed == [first_provider]


# _get_matches_for_unit() #


def test_get_matches_for_unit_filters_by_unit_identity():
    mode = SearchMode.__new__(SearchMode)
    unit_a, unit_b = object(), object()
    match_a = _FakeMatch(unit_a, part_n=0, start=0, end=0)
    match_b = _FakeMatch(unit_b, part_n=0, start=0, end=0)
    mode.matches = [match_a, match_b]

    assert mode._get_matches_for_unit(unit_a) == [match_a]


# _move_match() #


def test_move_match_ignores_a_call_when_not_the_current_mode():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(current_mode=SimpleNamespace(name='OtherMode'))

    mode._move_match(1)  # must not raise


def test_move_match_researches_with_no_matchcursor_yet_then_selects():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(current_mode=mode)
    calls = []
    match_obj = object()

    def fake_update_search():
        calls.append('update')
        mode.matches = [match_obj]
        mode.matchcursor = SimpleNamespace(
            index=0, move=lambda offset: calls.append(('move', offset))
        )

    mode._cancel_search_timeout = lambda: calls.append('cancel')
    mode.update_search = fake_update_search
    mode.select_match = lambda m: calls.append(('select', m))
    mode._arriving = lambda kind: nullcontext()

    mode._move_match(1)

    assert calls == ['cancel', 'update', ('move', 1), ('select', match_obj)]


def test_move_match_researches_instead_of_moving_a_stale_cursor():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(current_mode=mode)
    mode.matches = []  # no matches -> stale
    mode.matchcursor = SimpleNamespace(index=0)
    calls = []
    mode._cancel_search_timeout = lambda: calls.append('cancel')
    mode.update_search = lambda: calls.append('update')

    mode._move_match(1)

    assert calls == ['cancel', 'update']


def test_move_match_moves_and_selects_when_matches_are_fresh():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(current_mode=mode)
    match_obj = object()
    mode.matches = [match_obj]
    moved = []
    mode.matchcursor = SimpleNamespace(index=0, move=lambda offset: moved.append(offset))
    selected = []
    mode.select_match = lambda m: selected.append(m)
    kinds = []

    @contextmanager
    def arriving(kind):
        kinds.append(kind)
        yield

    mode._arriving = arriving

    mode._move_match(1)

    assert moved == [1]
    assert kinds == ['jump']
    assert selected == [match_obj]


# _cancel_search_timeout() #


def test_cancel_search_timeout_removes_a_pending_timeout(monkeypatch):
    mode = SearchMode.__new__(SearchMode)
    mode._search_timeout = 123
    removed = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.source_remove', removed.append)

    mode._cancel_search_timeout()

    assert removed == [123]
    assert mode._search_timeout == 0


def test_cancel_search_timeout_is_a_noop_without_a_pending_timeout(monkeypatch):
    mode = SearchMode.__new__(SearchMode)
    mode._search_timeout = 0
    removed = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.source_remove', removed.append)

    mode._cancel_search_timeout()

    assert removed == []


# _on_unit_modified() / _sync_matches_for_key() (#1789) #


def test_on_unit_modified_shifts_a_target_match_past_an_edit_before_it():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    match = SimpleNamespace(
        unit=unit, part='target', part_n=0, start=0, end=3, get_getter=lambda: lambda: 'xcat'
    )
    mode.matches = [match]
    mode._match_text_cache = {(id(unit), 'target', 0): 'cat'}

    mode._on_unit_modified(None, unit)

    assert (match.start, match.end) == (1, 4)
    assert mode.matches == [match]


def test_on_unit_modified_keeps_a_target_match_unaffected_by_a_later_edit():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    match = SimpleNamespace(
        unit=unit, part='target', part_n=0, start=0, end=3, get_getter=lambda: lambda: 'catx'
    )
    mode.matches = [match]
    mode._match_text_cache = {(id(unit), 'target', 0): 'cat'}

    mode._on_unit_modified(None, unit)

    assert (match.start, match.end) == (0, 3)
    assert mode.matches == [match]


def test_on_unit_modified_drops_a_target_match_the_edit_overlapped():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    match = SimpleNamespace(
        unit=unit, part='target', part_n=0, start=0, end=3, get_getter=lambda: lambda: 'dog'
    )
    mode.matches = [match]
    mode._match_text_cache = {(id(unit), 'target', 0): 'cat'}

    mode._on_unit_modified(None, unit)

    assert mode.matches == []


def test_on_unit_modified_ignores_a_source_match():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    match = SimpleNamespace(
        unit=unit, part='source', start=0, end=3, get_getter=lambda: lambda: 'xyz'
    )
    mode.matches = [match]

    mode._on_unit_modified(None, unit)

    assert mode.matches == [match]


# _sync_matches_for_key() directly - the #1789 undo path goes through
# this without 'unit-modified' ever firing (see _on_textbox_refreshed) #


def test_sync_matches_for_key_seeds_the_cache_without_shifting_on_first_sight():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    match = SimpleNamespace(
        unit=unit, part='target', part_n=0, start=2, end=5, get_getter=lambda: lambda: 'Virtaal'
    )
    mode.matches = [match]
    mode._match_text_cache = {}

    mode._sync_matches_for_key((id(unit), 'target', 0))

    assert (match.start, match.end) == (2, 5)
    assert mode._match_text_cache[(id(unit), 'target', 0)] == 'Virtaal'


def test_sync_matches_for_key_round_trips_an_insert_then_its_undo():
    """Scenario A from #1789: insert "taal" in front of "Virtaal", then
    undo it - the highlight on "rta" should end up back where it
    started, not stuck at the offset it had mid-edit."""
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    text = ['Virtaal']
    match = SimpleNamespace(
        unit=unit, part='target', part_n=0, start=2, end=5, get_getter=lambda: lambda: text[0]
    )
    mode.matches = [match]
    key = (id(unit), 'target', 0)
    mode._match_text_cache = {key: 'Virtaal'}

    text[0] = 'taalVirtaal'
    mode._sync_matches_for_key(key)
    assert (match.start, match.end) == (6, 9)
    assert text[0][match.start : match.end] == 'rta'

    text[0] = 'Virtaal'  # undo
    mode._sync_matches_for_key(key)
    assert (match.start, match.end) == (2, 5)
    assert text[0][match.start : match.end] == 'rta'


LONG_TARGET = 'Lorem ipsum dolor sit amet. ' * 3600  # the fuzz corpus's "100k chars"


@pytest.mark.timeout(10)
def test_sync_matches_for_key_drops_a_match_at_every_character_at_once():
    """#5144: regular expression a* matches at every character; replacing
    the whole text removed them one by one, which hung."""
    from virtaal.controllers.cursor import Cursor

    mode = SearchMode.__new__(SearchMode)
    unit = object()
    text = [LONG_TARGET]
    mode.matches = [
        SimpleNamespace(
            unit=unit, part='target', part_n=0, start=i, end=i, get_getter=lambda: lambda: text[0]
        )
        for i in range(len(LONG_TARGET) + 1)
    ]
    mode.matchcursor = Cursor(mode.matches, range(len(mode.matches)))
    key = (id(unit), 'target', 0)
    mode._match_text_cache = {key: LONG_TARGET}

    text[0] = 'x'
    mode._sync_matches_for_key(key)

    assert [(m.start, m.end) for m in mode.matches] == [(0, 0), (1, 1)]
    assert list(mode.matchcursor.indices) == [0, 1]


@pytest.mark.timeout(10)
def test_sync_matches_for_key_shifts_past_one_character_typed_into_a_long_text():
    """#5144: diffing a long text against itself plus one character took
    minutes."""
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    text = [LONG_TARGET]
    end = len(LONG_TARGET)
    match = SimpleNamespace(
        unit=unit,
        part='target',
        part_n=0,
        start=end - 6,
        end=end - 1,
        get_getter=lambda: lambda: text[0],
    )
    mode.matches = [match]
    key = (id(unit), 'target', 0)
    mode._match_text_cache = {key: LONG_TARGET}

    text[0] = 'x' + LONG_TARGET
    mode._sync_matches_for_key(key)

    assert text[0][match.start : match.end] == 'amet.'


def test_sync_matches_for_key_drops_the_stale_cache_entry_once_unmatched():
    mode = SearchMode.__new__(SearchMode)
    key = (1, 'target', 0)
    mode.matches = []
    mode._match_text_cache = {key: 'old text'}

    mode._sync_matches_for_key(key)

    assert key not in mode._match_text_cache


# search/replace event handler guards #


def test_on_search_next_moves_forward_with_a_store_open():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(store_controller=SimpleNamespace(store=object()))
    )
    moved = []
    mode._move_match = moved.append

    mode._on_search_next()

    assert moved == [1]


def test_on_search_prev_moves_backward_with_a_store_open():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(store_controller=SimpleNamespace(store=object()))
    )
    moved = []
    mode._move_match = moved.append

    mode._on_search_prev()

    assert moved == [-1]


def test_on_start_search_ignores_a_call_with_no_store_open():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(store_controller=SimpleNamespace(store=None))
    )
    mode.controller.select_mode = lambda m: pytest.fail(
        'must not switch mode without an open store'
    )

    mode._on_start_search(None, None, None, None)


def test_on_start_search_switches_to_search_mode_with_a_store_open():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(store_controller=SimpleNamespace(store=object()))
    )
    selected = []
    mode.controller.select_mode = selected.append

    mode._on_start_search(None, None, None, None)

    assert selected == [mode]


def test_on_close_search_ignores_a_call_when_not_the_current_mode():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(current_mode=object())
    mode.controller.select_default_mode = lambda: pytest.fail(
        'must not switch away from another mode'
    )

    assert mode._on_close_search() is False


def test_on_close_search_returns_to_the_default_mode_without_a_previous_one():
    mode = SearchMode.__new__(SearchMode)
    calls = []
    mode.controller = SimpleNamespace(
        current_mode=mode,
        previous_mode=None,
        select_default_mode=lambda: calls.append('default'),
        _focus_translation=lambda: calls.append('focus'),
    )

    assert mode._on_close_search() is True
    # Enter then moves on from the unit (#5359).
    assert calls == ['default', 'focus']


def test_on_close_search_returns_to_the_mode_used_before_searching():
    mode = SearchMode.__new__(SearchMode)
    incomplete = object()
    calls = []
    mode.controller = SimpleNamespace(
        current_mode=mode,
        previous_mode=incomplete,
        select_mode=calls.append,
        _focus_translation=lambda: calls.append('focus'),
    )

    assert mode._on_close_search() is True
    assert calls == [incomplete, 'focus']


# _on_replace_clicked() #


def _replace_clicked_mode(**overrides):
    mode = SearchMode.__new__(SearchMode)
    mode.storecursor = SimpleNamespace(deref=lambda: None, move=lambda offset: None)
    mode.ent_search = SimpleNamespace(get_text=lambda: 'search')
    mode.ent_replace = SimpleNamespace(get_text=lambda: 'replacement')
    mode.chk_replace_all = SimpleNamespace(get_active=lambda: False)
    mode.matches = []
    mode.filter = SimpleNamespace(re_search=None)
    mode._cancel_search_timeout = lambda: None
    mode.update_search = lambda: None
    mode._arriving = lambda kind: nullcontext()
    for name, value in overrides.items():
        setattr(mode, name, value)
    return mode


def test_on_replace_clicked_ignores_a_call_with_no_open_store():
    mode = _replace_clicked_mode(storecursor=None)
    mode._replace_all = lambda: pytest.fail('must not act without an open store')

    mode._on_replace_clicked(None)


def test_on_replace_clicked_ignores_a_call_with_no_search_text():
    mode = _replace_clicked_mode(ent_search=SimpleNamespace(get_text=lambda: ''))
    mode._replace_all = lambda: pytest.fail('must not act without search text')

    mode._on_replace_clicked(None)


def test_on_replace_clicked_with_no_replacement_text_deletes_the_match():
    # #4344: an empty Replace field used to do nothing.
    current_unit = object()
    current_match = SimpleNamespace(unit=current_unit, part='target')
    mode = _replace_clicked_mode(
        storecursor=SimpleNamespace(deref=lambda: current_unit),
        ent_replace=SimpleNamespace(get_text=lambda: ''),
        matches=[current_match],
    )
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            undo_controller=SimpleNamespace(record_start=lambda: None, record_stop=lambda: None)
        )
    )
    replaced = []
    mode.replace_match = lambda match, repl: replaced.append((match, repl))

    mode._on_replace_clicked(None)

    assert replaced == [(current_match, '')]


def test_on_replace_clicked_delegates_to_replace_all_when_checked():
    mode = _replace_clicked_mode(chk_replace_all=SimpleNamespace(get_active=lambda: True))
    calls = []
    mode._replace_all = lambda: calls.append(True)

    mode._on_replace_clicked(None)

    assert calls == [True]


def test_on_replace_clicked_replaces_the_current_unit_match_then_researches():
    current_unit = object()
    other_match = SimpleNamespace(unit=object(), part='target')
    current_match = SimpleNamespace(unit=current_unit, part='target')
    mode = _replace_clicked_mode(
        storecursor=SimpleNamespace(deref=lambda: current_unit),
        matches=[other_match, current_match],
    )
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            undo_controller=SimpleNamespace(record_start=lambda: None, record_stop=lambda: None)
        )
    )
    calls = []
    mode.replace_match = lambda match, repl: calls.append((match, repl))
    mode.update_search = lambda: calls.append('update')

    mode._on_replace_clicked(None)

    assert calls == ['update', (current_match, 'replacement'), 'update']


def test_on_replace_clicked_keeps_the_matches_its_edit_left_alone():
    # The edit's own 'unit-modified' re-sync drops the replaced match.
    current_unit = object()
    current_match = SimpleNamespace(unit=current_unit, part='target')
    next_match = SimpleNamespace(unit=current_unit, part='target')
    mode = _replace_clicked_mode(
        storecursor=SimpleNamespace(deref=lambda: current_unit),
        matches=[current_match, next_match],
    )
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            undo_controller=SimpleNamespace(record_start=lambda: None, record_stop=lambda: None)
        )
    )
    mode.replace_match = lambda match, repl: mode.matches.remove(match)

    mode._on_replace_clicked(None)

    assert mode.matches == [next_match]


def test_on_replace_clicked_advances_the_cursor_when_the_current_unit_has_no_match():
    mode = _replace_clicked_mode(filter=SimpleNamespace(re_search=re.compile('search')))
    moved = []
    mode.storecursor.move = moved.append

    mode._on_replace_clicked(None)

    assert moved == [1]


def test_on_replace_clicked_moves_past_a_locked_trados_segment():
    (locked,) = _sdlxliff_units(True)
    mode = _replace_clicked_mode(
        storecursor=SimpleNamespace(deref=lambda: locked, move=lambda offset: None),
        matches=[SimpleNamespace(unit=locked, part='target')],
        filter=SimpleNamespace(re_search=re.compile('Oop')),
    )
    mode.replace_match = lambda match, repl: pytest.fail('must not replace in a locked unit')
    moved = []
    mode.storecursor.move = moved.append

    mode._on_replace_clicked(None)

    assert moved == [1]


# trivial delegators #


def test_on_entry_activate_searches_and_selects_the_current_match():
    mode = SearchMode.__new__(SearchMode)
    mode.ent_search = SimpleNamespace(get_text=lambda: 'text')
    calls = []
    mode._cancel_search_timeout = lambda: calls.append('cancel')
    mode.update_search = lambda: calls.append('update')
    mode._move_match = lambda offset: calls.append(('move', offset))

    mode._on_entry_activate(mode.ent_search)

    assert calls == ['cancel', 'update', ('move', 0)]


def test_on_search_clicked_moves_to_the_next_match():
    mode = SearchMode.__new__(SearchMode)
    moved = []
    mode._move_match = moved.append

    mode._on_search_clicked(None)

    assert moved == [1]


def test_on_cursor_changed_asserts_it_is_the_store_cursor_and_rehighlights():
    mode = SearchMode.__new__(SearchMode)
    cursor = object()
    mode.storecursor = cursor
    calls = []
    mode._highlight_matches = lambda: calls.append(True)

    mode._on_cursor_changed(cursor)

    assert calls == [True]


def test_refresh_proxy_researches():
    mode = SearchMode.__new__(SearchMode)
    calls = []
    mode._cancel_search_timeout = lambda: calls.append('cancel')
    mode.update_search = lambda: calls.append('update')

    mode._refresh_proxy()

    assert calls == ['cancel', 'update']


def test_replace_match_ignores_a_source_match():
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(main_controller=SimpleNamespace(unit_controller=None))
    match = SimpleNamespace(unit=object(), part='source')

    mode.replace_match(match, 'x')  # must not raise - must not touch match.unit


def _unit_controller_mode(calls):
    mode = SearchMode.__new__(SearchMode)
    target = object()
    unit_controller = SimpleNamespace(
        view=SimpleNamespace(targets=[target]),
        set_unit_target=lambda part_n, text: calls.append(('set', part_n, text)),
    )
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            select_unit=lambda unit: calls.append(('select', unit)),
            unit_controller=unit_controller,
            undo_controller=SimpleNamespace(
                push_current_text=lambda tb: calls.append(('undo', tb))
            ),
        )
    )
    return mode, target


def test_replace_match_uses_the_unit_controller_when_one_is_wired_in():
    """The other branch of replace_match() (no unit_controller wired
    in) is covered by test_replace_match_updates_plural_target_string
    and test_replace_all_on_xliff_units - this is the normal,
    interactive "Replace" click path."""
    calls = []
    mode, target = _unit_controller_mode(calls)
    unit = pypo.pofile.parsestring(b'msgid "a"\nmsgstr "a cat sat"\n').units[0]
    match = SimpleNamespace(unit=unit, part='target', part_n=0, start=2, end=5)

    mode.replace_match(match, 'dog')

    # #4384: the target is saved for undo before it changes.
    assert calls == [('select', unit), ('undo', target), ('set', 0, 'a dog sat')]


def test_replace_match_gives_the_editor_the_tagged_target():
    calls = []
    mode, _target = _unit_controller_mode(calls)
    unit = _tagged_unit()
    match = SimpleNamespace(unit=unit, part='target', part_n=0, start=10, end=13)

    mode.replace_match(match, 'dadelik')

    elem = calls[-1][2]
    assert str(elem) == 'Klik hier dadelik'
    assert [type(e).__name__ for e in elem.flatten()] == ['StringElem', 'G', 'StringElem']
    assert unit.target == 'Klik hier nou'  # the editor saves it


def test_sync_matches_for_key_updates_matchcursor_indices_when_a_match_is_dropped():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    match = SimpleNamespace(
        unit=unit, part='target', part_n=0, start=0, end=3, get_getter=lambda: lambda: 'dog'
    )
    mode.matches = [match]
    mode._match_text_cache = {(id(unit), 'target', 0): 'cat'}
    mode.matchcursor = SimpleNamespace(indices=None)

    mode._sync_matches_for_key((id(unit), 'target', 0))

    assert mode.matches == []
    assert list(mode.matchcursor.indices) == []


# selected() / unselected() #


def _selected_mode(cursor):
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            store_controller=SimpleNamespace(cursor=cursor),
            unit_controller=SimpleNamespace(
                connect=lambda *a: 'new-sig-id', disconnect=lambda *a: None
            ),
        )
    )
    mode._add_widgets = lambda: None
    mode._connect_highlighting = lambda: None
    mode._connect_textboxes = lambda: None
    mode.ent_search = Gtk.Entry()
    mode._unit_modified_id = 0
    mode._cancel_search_timeout = lambda: None
    mode.update_search = lambda: None
    return mode


def test_selected_does_nothing_without_a_store_cursor(monkeypatch):
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add',
        lambda *a: pytest.fail('must not touch the UI without a cursor'),
    )
    mode = _selected_mode(cursor=None)

    mode.selected()  # must not raise


def test_selected_does_nothing_without_a_cursor_model(monkeypatch):
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add',
        lambda *a: pytest.fail('must not touch the UI without a cursor model'),
    )
    mode = _selected_mode(cursor=SimpleNamespace(model=None))

    mode.selected()  # must not raise


def test_selected_shows_every_unit_when_the_search_box_is_empty(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: 0)
    cursor = SimpleNamespace(model=SimpleNamespace(stats={'total': [0, 1, 2]}), indices=None)
    mode = _selected_mode(cursor=cursor)

    mode.selected()

    assert mode.storecursor is cursor
    assert cursor.indices == [0, 1, 2]


def test_selected_researches_when_the_search_box_already_has_text(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: 0)
    cursor = SimpleNamespace(model=SimpleNamespace(stats={'total': []}), indices=None)
    mode = _selected_mode(cursor=cursor)
    mode.ent_search.set_text('cat')
    calls = []
    mode._cancel_search_timeout = lambda: calls.append('cancel')
    mode.update_search = lambda: calls.append('update')

    mode.selected()

    assert calls == ['cancel', 'update']
    assert cursor.indices is None  # update_search() is stubbed, so it never actually ran


def test_selected_disconnects_a_previous_unit_modified_subscription(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: 0)
    cursor = SimpleNamespace(model=SimpleNamespace(stats={'total': []}), indices=None)
    mode = _selected_mode(cursor=cursor)
    disconnected = []
    mode.controller.main_controller.unit_controller.disconnect = disconnected.append
    mode._unit_modified_id = 'old-sig-id'

    mode.selected()

    assert disconnected == ['old-sig-id']
    assert mode._unit_modified_id == 'new-sig-id'


def test_selected_schedules_a_grab_focus_that_restores_the_cursor_position(monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: scheduled.append((delay, cb))
    )
    cursor = SimpleNamespace(model=SimpleNamespace(stats={'total': []}), indices=None)
    mode = _selected_mode(cursor=cursor)
    mode.ent_search.set_text('hello')
    mode.ent_search.set_position(2)

    mode.selected()

    assert len(scheduled) == 1
    delay, grab_focus = scheduled[0]
    assert delay == 100

    assert grab_focus() is False  # runs the deferred callback for real
    assert mode.ent_search.props.cursor_position == 2


def _unselected_mode():
    mode = SearchMode.__new__(SearchMode)
    mode.unitview = SimpleNamespace(sources=[], targets=[])
    mode.matches = [object()]
    mode._match_text_cache = {'k': 'v'}
    mode._unit_modified_id = 0
    return mode


def test_unselected_is_a_noop_when_nothing_was_ever_connected():
    mode = _unselected_mode()

    mode.unselected()  # must not raise

    assert mode.matches == []
    assert mode._match_text_cache == {}


def test_unselected_disconnects_the_cursor_textbox_and_unit_signals():
    mode = _unselected_mode()
    disconnected = []
    mode.storecursor = SimpleNamespace(disconnect=lambda sid: disconnected.append(('cursor', sid)))
    mode._signalid_cursor_changed = 42
    tb1 = _Fake(disconnect=lambda sid: disconnected.append(('tb1', sid)))
    tb2 = _Fake(disconnect=lambda sid: disconnected.append(('tb2', sid)))
    mode._textbox_signals = {tb1: 1, tb2: 2}
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=SimpleNamespace(
                disconnect=lambda sid: disconnected.append(('unit', sid))
            )
        )
    )
    mode._unit_modified_id = 99

    mode.unselected()

    assert ('cursor', 42) in disconnected
    assert ('tb1', 1) in disconnected
    assert ('tb2', 2) in disconnected
    assert ('unit', 99) in disconnected
    assert mode._unit_modified_id == 0
    assert mode.matches == []
    assert mode._match_text_cache == {}


def test_unselected_clears_the_search_highlighting():
    mode = _unselected_mode()
    source, target = _FakeTextbox('source', 'a cat'), _FakeTextbox('target', 'a cat')
    target.props.visible = False
    mode.unitview = SimpleNamespace(sources=[source], targets=[target])
    for textbox in (source, target):
        textbox.buffer.get_tag_table().add(mode._make_highlight_tag())

    mode.unselected()

    for textbox in (source, target):
        assert textbox.buffer.get_tag_table().lookup('search_highlight') is None


# select_match() #


def _select_match_mode(part, part_n, textbox):
    mode = SearchMode.__new__(SearchMode)
    selected = []
    view = SimpleNamespace(sources=[None, None], targets=[None, None])
    if part == 'target':
        view.targets[part_n] = textbox
    else:
        view.sources[part_n] = textbox
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            select_unit=selected.append, unit_controller=SimpleNamespace(view=view)
        )
    )
    match = SimpleNamespace(unit=object(), part=part, part_n=part_n, start=2, end=5)
    return mode, match, selected


def test_select_match_returns_false_when_the_matched_textbox_is_missing(monkeypatch):
    idle_calls = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', idle_calls.append)
    mode, match, selected = _select_match_mode('target', 0, None)

    assert mode.select_match(match) is False
    assert selected == [match.unit]
    assert idle_calls == []


def test_select_match_selects_the_matched_range_in_a_target_box(monkeypatch):
    idle_calls = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', idle_calls.append)
    textbox = _FakeTextbox('target', 'a cat sat')
    mode, match, selected = _select_match_mode('target', 0, textbox)

    mode.select_match(match)

    assert selected == [match.unit]
    assert len(idle_calls) == 1
    idle_calls[0]()  # run the deferred selection for real

    start, end = textbox.buffer.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (2, 5)


def test_select_match_ends_a_match_on_a_cr_after_its_lf(monkeypatch):
    # Pango has no cursor position between them (#5126).
    idle_calls = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', idle_calls.append)
    textbox = _FakeTextbox('target', 'a cat\r\nsat')
    mode, match, selected = _select_match_mode('target', 0, textbox)
    match.end = 6  # 'cat\r'

    mode.select_match(match)
    idle_calls[0]()

    start, end = textbox.buffer.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (2, 7)


def test_select_match_starts_a_match_on_an_lf_before_its_cr(monkeypatch):
    idle_calls = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', idle_calls.append)
    textbox = _FakeTextbox('target', 'a cat\r\nsat')
    mode, match, selected = _select_match_mode('target', 0, textbox)
    match.start, match.end = 6, 7  # the LF

    mode.select_match(match)
    idle_calls[0]()

    start, end = textbox.buffer.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (5, 7)


def test_select_match_selects_the_matched_range_in_a_source_box(monkeypatch):
    idle_calls = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', idle_calls.append)
    textbox = _FakeTextbox('source', 'a cat sat')
    mode, match, selected = _select_match_mode('source', 1, textbox)

    mode.select_match(match)
    idle_calls[0]()

    start, end = textbox.buffer.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (2, 5)


# _get_textbox_part() / _get_matches_for_textbox() #


def test_get_textbox_part_returns_role_and_index_for_source_and_target():
    mode = SearchMode.__new__(SearchMode)
    src0, src1 = _FakeTextbox('source'), _FakeTextbox('source')
    tgt0 = _FakeTextbox('target')
    mode.unitview = SimpleNamespace(sources=[src0, src1], targets=[tgt0])

    assert mode._get_textbox_part(src1) == ('source', 1)
    assert mode._get_textbox_part(tgt0) == ('target', 0)


def test_get_textbox_part_raises_for_an_unrecognised_role():
    mode = SearchMode.__new__(SearchMode)
    mode.unitview = SimpleNamespace(sources=[], targets=[])

    with pytest.raises(ValueError):
        mode._get_textbox_part(_FakeTextbox('notes'))


def test_get_matches_for_textbox_filters_by_current_unit_role_and_part_index():
    mode = SearchMode.__new__(SearchMode)
    unit, other_unit = object(), object()
    tgt0, tgt1 = _FakeTextbox('target'), _FakeTextbox('target')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[tgt0, tgt1])
    m_right_box = SimpleNamespace(unit=unit, part='target', part_n=1, start=0, end=1)
    m_wrong_box = SimpleNamespace(unit=unit, part='target', part_n=0, start=0, end=1)
    m_wrong_unit = SimpleNamespace(unit=other_unit, part='target', part_n=1, start=0, end=1)
    mode.matches = [m_right_box, m_wrong_box, m_wrong_unit]

    assert mode._get_matches_for_textbox(tgt1) == [m_right_box]


# _highlight_matches() / _clear_textbox_highlight() / _make_highlight_tag() #


def test_highlight_matches_clears_highlighting_when_there_is_no_active_search():
    mode = SearchMode.__new__(SearchMode)
    mode.filter = None
    visible_tb = SimpleNamespace(props=SimpleNamespace(visible=True))
    hidden_tb = SimpleNamespace(props=SimpleNamespace(visible=False))
    mode.unitview = SimpleNamespace(sources=[visible_tb], targets=[hidden_tb])
    cleared = []
    mode._clear_textbox_highlight = cleared.append
    mode._highlight_textbox_matches = lambda tb: pytest.fail(
        'must not highlight without an active search'
    )

    mode._highlight_matches()

    assert cleared == [visible_tb]


def test_highlight_matches_highlights_visible_boxes_when_a_search_is_active():
    mode = SearchMode.__new__(SearchMode)
    mode.filter = SimpleNamespace(re_search=re.compile('x'))
    visible_tb = SimpleNamespace(props=SimpleNamespace(visible=True))
    hidden_tb = SimpleNamespace(props=SimpleNamespace(visible=False))
    mode.unitview = SimpleNamespace(sources=[visible_tb], targets=[hidden_tb])
    highlighted = []
    mode._highlight_textbox_matches = highlighted.append
    mode._clear_textbox_highlight = lambda tb: pytest.fail('must not clear during an active search')

    mode._highlight_matches()

    assert highlighted == [visible_tb]


def test_clear_textbox_highlight_removes_an_existing_tag():
    mode = SearchMode.__new__(SearchMode)
    textbox = _FakeTextbox('target', 'a cat sat')
    tagtable = textbox.buffer.get_tag_table()
    tagtable.add(Gtk.TextTag(name='search_highlight'))

    mode._clear_textbox_highlight(textbox)

    assert tagtable.lookup('search_highlight') is None


def test_clear_textbox_highlight_is_a_noop_without_an_existing_tag():
    mode = SearchMode.__new__(SearchMode)
    textbox = _FakeTextbox('target', 'a cat sat')

    mode._clear_textbox_highlight(textbox)  # must not raise


def test_make_highlight_tag_is_named_search_highlight():
    mode = SearchMode.__new__(SearchMode)

    tag = mode._make_highlight_tag()

    assert isinstance(tag, Gtk.TextTag)
    assert tag.get_property('name') == 'search_highlight'


# _highlight_textbox_matches() #


def test_highlight_textbox_matches_tags_each_match_and_selects_the_first_target_match():
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    mode.select_first_match = True
    unit = object()
    textbox = _FakeTextbox('target', 'a cat and a cat')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
    mode.matches = [
        SimpleNamespace(unit=unit, part='target', part_n=0, start=2, end=5),
        SimpleNamespace(unit=unit, part='target', part_n=0, start=12, end=15),
    ]

    mode._highlight_textbox_matches(textbox)

    tag = textbox.buffer.get_tag_table().lookup('search_highlight')
    assert tag is not None
    assert textbox.buffer.get_iter_at_offset(2).has_tag(tag)
    assert textbox.buffer.get_iter_at_offset(12).has_tag(tag)
    start, end = textbox.buffer.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (2, 5)


def test_highlight_textbox_matches_selects_a_first_match_ending_on_a_cr_after_its_lf():
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    mode.select_first_match = True
    unit = object()
    textbox = _FakeTextbox('target', 'a cat\r\nsat')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
    mode.matches = [SimpleNamespace(unit=unit, part='target', part_n=0, start=2, end=6)]

    mode._highlight_textbox_matches(textbox)

    start, end = textbox.buffer.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (2, 7)


def test_highlight_textbox_matches_does_not_select_a_source_match():
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    mode.select_first_match = True
    unit = object()
    textbox = _FakeTextbox('source', 'a cat sat')
    mode.unitview = SimpleNamespace(unit=unit, sources=[textbox], targets=[])
    mode.matches = [SimpleNamespace(unit=unit, part='source', part_n=0, start=2, end=5)]

    mode._highlight_textbox_matches(textbox)

    assert textbox.buffer.get_selection_bounds() == ()


def test_highlight_textbox_matches_does_not_select_when_told_not_to():
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    mode.select_first_match = True
    unit = object()
    textbox = _FakeTextbox('target', 'a cat sat')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
    mode.matches = [SimpleNamespace(unit=unit, part='target', part_n=0, start=2, end=5)]

    mode._highlight_textbox_matches(textbox, select_match=False)

    assert textbox.buffer.get_selection_bounds() == ()


def test_highlight_textbox_matches_merges_touching_matches_and_skips_empty_ones():
    # #4343: dense or empty matches in a long target froze Virtaal.
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    mode.select_first_match = True
    unit = object()
    textbox = _FakeTextbox('target', 'abcdefgh')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
    mode.matches = [
        SimpleNamespace(unit=unit, part='target', part_n=0, start=s, end=e)
        for s, e in ((0, 0), (1, 2), (2, 3), (3, 3), (5, 6))
    ]
    applied = []
    apply_tag = textbox.buffer.apply_tag_by_name
    textbox.buffer.apply_tag_by_name = lambda name, a, b: (
        applied.append((a.get_offset(), b.get_offset())),
        apply_tag(name, a, b),
    )

    mode._highlight_textbox_matches(textbox)

    assert applied == [(1, 3), (5, 6)]
    start, end = textbox.buffer.get_selection_bounds()
    assert (start.get_offset(), end.get_offset()) == (1, 2)


def test_highlight_textbox_matches_highlights_at_most_max_highlighted(monkeypatch):
    # #4452: every space in a long target, highlighted, froze Virtaal.
    monkeypatch.setattr(searchmode, 'MAX_HIGHLIGHTED', 3)
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    mode.select_first_match = True
    unit = object()
    textbox = _FakeTextbox('target', 'a b c d e f')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
    mode.matches = [
        SimpleNamespace(unit=unit, part='target', part_n=0, start=i, end=i + 1)
        for i in (1, 3, 5, 7, 9)
    ]
    applied = []
    apply_tag = textbox.buffer.apply_tag_by_name
    textbox.buffer.apply_tag_by_name = lambda name, a, b: (
        applied.append(a.get_offset()),
        apply_tag(name, a, b),
    )

    mode._visible_offsets = lambda tb: (0, 2)
    mode._highlight_textbox_matches(textbox)

    assert applied == [1, 3, 5]


def test_highlight_textbox_matches_highlights_the_matches_the_box_shows(monkeypatch):
    # At the end of a long target only matches near its start were
    # highlighted, so a search seemed to do nothing.
    monkeypatch.setattr(searchmode, 'MAX_HIGHLIGHTED', 3)
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    mode.select_first_match = True
    unit = object()
    textbox = _FakeTextbox('target', 'a b c d e f')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
    mode.matches = [
        SimpleNamespace(unit=unit, part='target', part_n=0, start=i, end=i + 1)
        for i in (1, 3, 5, 7, 9)
    ]
    applied = []
    apply_tag = textbox.buffer.apply_tag_by_name
    textbox.buffer.apply_tag_by_name = lambda name, a, b: (
        applied.append(a.get_offset()),
        apply_tag(name, a, b),
    )

    mode._visible_offsets = lambda tb: (8, 11)
    mode._highlight_textbox_matches(textbox)

    assert applied == [5, 7, 9]


def test_visible_offsets_are_tree_indexes():
    # Placeable widgets take buffer positions that match offsets don't count.
    buffer = Gtk.TextBuffer()
    buffer.set_text('0123456789' * 3)
    textbox = _Fake(
        elem=SimpleNamespace(gui_info=SimpleNamespace(gui_to_tree_index=lambda i: i - 2)),
        get_visible_rect=lambda: SimpleNamespace(x=0, y=10, height=10),
        get_iter_at_location=lambda x, y: (True, buffer.get_iter_at_offset(y)),
    )

    assert SearchMode.__new__(SearchMode)._visible_offsets(textbox) == (8, 18)


def test_watch_scrolling_follows_the_box_adjustment():
    mode = SearchMode.__new__(SearchMode)
    mode._scroll_watch = {}
    textbox = _FakeTextbox('target', 'text')
    looked = []
    mode._visible_offsets = lambda tb: looked.append(tb) or (0, 1)
    first, second = Gtk.Adjustment(upper=100), Gtk.Adjustment(upper=100)

    textbox.props.vadjustment = first
    mode._watch_scrolling(textbox, (0, 10))
    handler_id = mode._scroll_watch[textbox][1]
    mode._watch_scrolling(textbox, (5, 10))
    assert mode._scroll_watch[textbox] == (first, handler_id, (5, 10))

    textbox.props.vadjustment = second
    mode._watch_scrolling(textbox, (0, 10))
    first.set_value(50)
    assert looked == []
    second.set_value(50)
    assert looked == [textbox]

    # Every match highlighted, or the box hidden: nothing to redo.
    mode._watch_scrolling(textbox, None)
    second.set_value(20)
    mode._watch_scrolling(textbox, (0, 10))
    textbox.props.visible = False
    second.set_value(30)
    assert looked == [textbox]


def _scrolled_textbox(text):
    window = Gtk.Window()
    window.set_default_size(300, 200)
    scrolled = Gtk.ScrolledWindow()
    textbox = Gtk.TextView()
    textbox.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
    textbox.role = 'target'
    textbox.elem = object()
    textbox.buffer = textbox.get_buffer()
    textbox.buffer.set_text(text)
    scrolled.add(textbox)
    window.add(scrolled)
    window.show_all()
    return window, textbox


def _pump(until, seconds=10):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not until():
        Gtk.main_iteration_do(False)
    for _ in range(20):
        Gtk.main_iteration_do(False)


def test_highlight_textbox_matches_follows_the_box_scrolling(monkeypatch):
    if Gdk.Display.get_default() is None:
        pytest.skip('needs a display')
    monkeypatch.setattr(searchmode, 'MAX_HIGHLIGHTED', 100)
    text = 'Die kat sit op die mat. ' * 1000
    window, textbox = _scrolled_textbox(text)
    try:
        textbox.get_text = lambda: text
        adjustment = textbox.props.vadjustment
        _pump(lambda: adjustment.get_upper() > 2 * adjustment.get_page_size() > 0)
        mode = SearchMode.__new__(SearchMode)
        mode._scroll_watch = {}
        mode.select_first_match = False
        mode.filter = SimpleNamespace(re_search=re.compile('kat'))
        unit = object()
        mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
        mode.matches = [
            SimpleNamespace(unit=unit, part='target', part_n=0, start=m.start(), end=m.end())
            for m in re.finditer('kat', text)
        ]

        def shown_is_highlighted():
            tag = textbox.buffer.get_tag_table().lookup('search_highlight')
            top, bottom = mode._visible_offsets(textbox)
            first, last = text.index('kat', top), text.rindex('kat', 0, bottom - 3)
            return all(textbox.buffer.get_iter_at_offset(i).has_tag(tag) for i in (first, last))

        # Already at the end when the search runs.
        adjustment.set_value(adjustment.get_upper() - adjustment.get_page_size())
        _pump(lambda: False, seconds=0.2)
        mode._highlight_textbox_matches(textbox)
        assert shown_is_highlighted()

        # Scrolled back to the start afterwards.
        adjustment.set_value(0)
        _pump(shown_is_highlighted)
        assert shown_is_highlighted()

        mode._unit_modified_id = 0
        mode.unselected()
        assert mode._scroll_watch == {}
    finally:
        window.destroy()


# update_search() #


def _update_search_mode(units, search_text, index=0):
    mode = SearchMode.__new__(SearchMode)
    mode.ent_search = Gtk.Entry()
    mode.ent_search.set_text(search_text)
    mode.chk_casesensitive = Gtk.CheckButton()
    mode.chk_regex = Gtk.CheckButton()
    mode.select_first_match = True
    mode.storecursor = SimpleNamespace(model=_FakeStoreModel(units), indices=None, index=index)
    mode._highlight_matches = lambda: None
    mode._search_bg_provider = None
    mode.default_base = '#ffffff'
    return mode


def test_update_search_finds_matches_and_sets_the_cursors_indices(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda f: None)
    units = [
        _xliff_unit('a', 'a cat sat'),
        _xliff_unit('b', 'no match here'),
        _xliff_unit('c', 'the cat ran'),
    ]
    mode = _update_search_mode(units, 'cat')

    mode.update_search()

    assert mode.storecursor.indices == [0, 2]
    assert [m.unit for m in mode.matches] == [units[0], units[2]]
    assert mode.matchcursor.index == 0
    assert mode.filter.re_search is not None


def test_update_search_points_the_matchcursor_at_the_currently_selected_unit(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda f: None)
    units = [
        _xliff_unit('a', 'cat one'),
        _xliff_unit('b', 'cat two'),
        _xliff_unit('c', 'cat three'),
    ]
    mode = _update_search_mode(units, 'cat', index=2)

    mode.update_search()

    assert mode.matchcursor.index == 2  # the matches for units 0 and 1 precede it


def test_update_search_caches_each_matchs_current_text(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda f: None)
    units = [_xliff_unit('a', 'a cat sat')]
    mode = _update_search_mode(units, 'cat')

    mode.update_search()

    match = mode.matches[0]
    key = (id(match.unit), match.part, match.part_n)
    assert mode._match_text_cache[key] == match.get_getter()()


@pytest.mark.parametrize(
    'target, search, found',
    [
        ('café crème', 'é', 'é'),  # NFD target, NFC search
        ('café', 'é', 'é'),  # NFC target, NFD search
        ('café', 'É', 'é'),  # ignoring case
        ('Việt', 'Việt', 'Việt'),  # marks in the other order
        ('한국', '한국', '한국'),  # NFD jamo, NFC syllables
        ('क़', 'क़', 'क़'),  # क़, which NFC decomposes
    ],
)
def test_update_search_matches_across_normalisation_forms(monkeypatch, target, search, found):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda f: None)
    mode = _update_search_mode([_xliff_unit('a', target)], search)

    mode.update_search()

    assert [m.get_getter()()[m.start : m.end] for m in mode.matches] == [found]


def test_replace_all_keeps_the_rest_of_the_target_in_its_own_form(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda f: None)
    units = [_xliff_unit('a', 'café crème é')]
    mode = _update_search_mode(units, 'é')
    mode.update_search()
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            unit_controller=None,
            undo_controller=SimpleNamespace(record_start=lambda: None, record_stop=lambda: None),
        )
    )
    mode.ent_replace = SimpleNamespace(get_text=lambda: 'E')
    mode._search_timeout = 0
    mode.update_search = lambda: None

    mode._replace_all()

    assert units[0].target == 'cafE crème E'


def test_update_search_navigates_nothing_when_nothing_matches(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda f: None)
    units = [_xliff_unit('a', 'dog'), _xliff_unit('b', 'fish')]
    mode = _update_search_mode(units, 'cat')

    mode.update_search()

    assert mode.matches == []
    assert mode.filter.re_search is None
    assert mode.storecursor.indices == []
    assert mode.ent_search.get_style_context().lookup_color(
        'theme_base_color'
    )  # provider was (re)installed
    assert mode._search_bg_provider is not None


def test_update_search_shows_everything_when_the_search_box_is_empty(monkeypatch):
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda f: None)
    units = [_xliff_unit('a', 'dog'), _xliff_unit('b', 'fish')]
    mode = _update_search_mode(units, '')

    mode.update_search()

    assert mode.matches == []
    assert mode.storecursor.indices == mode.storecursor.model.stats['total']


def test_update_search_schedules_a_grab_focus_that_restores_the_cursor_position(monkeypatch):
    scheduled = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', scheduled.append)
    units = [_xliff_unit('a', 'a cat sat')]
    mode = _update_search_mode(units, 'cat')
    mode.ent_search.set_position(1)

    mode.update_search()

    assert len(scheduled) == 1
    assert scheduled[0]() is False  # runs the deferred callback for real
    assert mode.ent_search.props.cursor_position == 1


# event handlers not yet covered above #


def test_on_search_focus_out_records_the_cursor_position():
    mode = SearchMode.__new__(SearchMode)
    entry = SimpleNamespace(get_position=lambda: 7)

    assert mode._on_search_focus_out(entry, None) is False
    assert mode._search_cursor_pos == 7


def test_on_search_focus_in_restores_the_recorded_cursor_position(monkeypatch):
    mode = SearchMode.__new__(SearchMode)
    mode._search_cursor_pos = 4
    idle_calls = []
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.idle_add', lambda f, *a: idle_calls.append((f, a))
    )
    positions = []
    entry = SimpleNamespace(set_position=positions.append)

    assert mode._on_search_focus_in(entry, None) is False

    assert idle_calls == [(entry.set_position, (4,))]


def test_on_search_focus_in_does_nothing_without_a_recorded_position(monkeypatch):
    mode = SearchMode.__new__(SearchMode)
    mode._search_cursor_pos = None
    idle_calls = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda *a: idle_calls.append(a))

    mode._on_search_focus_in(SimpleNamespace(set_position=lambda p: None), None)

    assert idle_calls == []


def test_a_search_as_typed_is_marked_as_typing():
    mode = SearchMode.__new__(SearchMode)
    kinds = []

    @contextmanager
    def arriving(kind):
        kinds.append(kind)
        yield

    mode._arriving = arriving
    mode.update_search = lambda: kinds.append('search')

    assert mode._update_search_as_typed() is None
    assert kinds == ['typing', 'search']


def test_on_search_text_changed_cancels_the_previous_timeout_and_schedules_a_new_one(monkeypatch):
    mode = SearchMode.__new__(SearchMode)
    mode._search_timeout = 111
    removed = []
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.source_remove', removed.append)
    scheduled = []
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add',
        lambda delay, cb: scheduled.append((delay, cb)) or 222,
    )

    mode._on_search_text_changed(SimpleNamespace())

    assert removed == [111]
    assert scheduled == [(SearchMode.SEARCH_DELAY, mode._update_search_as_typed)]
    assert mode._search_timeout == 222


def test_on_style_set_uses_the_theme_base_color_when_available(monkeypatch):
    mode = SearchMode.__new__(SearchMode)
    bg_calls = []
    mode._set_search_bg = bg_calls.append
    widget = Gtk.Entry()
    fake_rgba = Gdk.RGBA()
    fake_rgba.parse('#112233')
    style = widget.get_style_context()
    monkeypatch.setattr(style, 'lookup_color', lambda name: (True, fake_rgba))

    mode._on_style_set(widget)

    assert mode.default_base == rgba_to_str(fake_rgba)
    assert bg_calls == [mode.default_base]


# The lookup_color()-fails fallback branch (get_background_color()) is
# deliberately not exercised here - it's a pre-existing deprecated GTK3
# call with no clean replacement, shared verbatim by four other views
# (termview.py, theme.py, storeview.py, placeablesguiinfo.py); forcing
# it through the suite's known-deprecation-warnings gate is a separate,
# repo-wide cleanup, not a searchmode-specific test gap.


def test_on_textbox_refreshed_does_nothing_when_the_textbox_is_hidden():
    mode = SearchMode.__new__(SearchMode)
    mode._sync_matches_for_key = lambda key: pytest.fail('must not sync a hidden textbox')
    mode._highlight_textbox_matches = lambda tb, select_match=True: pytest.fail(
        'must not highlight a hidden textbox'
    )
    textbox = SimpleNamespace(props=SimpleNamespace(visible=False))

    mode._on_textbox_refreshed(textbox, elem=object())


def test_on_textbox_refreshed_does_nothing_when_the_element_is_falsy():
    mode = SearchMode.__new__(SearchMode)
    mode._sync_matches_for_key = lambda key: pytest.fail('must not sync without a rendered element')
    mode._highlight_textbox_matches = lambda tb, select_match=True: pytest.fail(
        'must not highlight without a rendered element'
    )
    textbox = SimpleNamespace(props=SimpleNamespace(visible=True))

    mode._on_textbox_refreshed(textbox, elem=None)


def test_on_textbox_refreshed_syncs_matches_then_rehighlights_without_reselecting():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    textbox = _FakeTextbox('target')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[textbox])
    synced = []
    mode._sync_matches_for_key = synced.append
    highlighted = []
    mode._highlight_textbox_matches = lambda tb, select_match: highlighted.append(
        (tb, select_match)
    )

    mode._on_textbox_refreshed(textbox, elem=object())

    assert synced == [(id(unit), 'target', 0)]
    assert highlighted == [(textbox, False)]


def test_on_textbox_refreshed_skips_the_sync_without_a_current_unit():
    mode = SearchMode.__new__(SearchMode)
    textbox = _FakeTextbox('target')
    mode.unitview = SimpleNamespace(unit=None, sources=[], targets=[textbox])
    synced = []
    mode._sync_matches_for_key = synced.append
    highlighted = []
    mode._highlight_textbox_matches = lambda tb, select_match: highlighted.append(
        (tb, select_match)
    )

    mode._on_textbox_refreshed(textbox, elem=object())

    assert synced == []
    assert highlighted == [(textbox, False)]


def test_on_textbox_refreshed_skips_the_sync_when_the_textbox_role_cannot_be_determined():
    mode = SearchMode.__new__(SearchMode)
    unit = object()
    textbox = _FakeTextbox('notes')
    mode.unitview = SimpleNamespace(unit=unit, sources=[], targets=[])
    synced = []
    mode._sync_matches_for_key = synced.append
    mode._highlight_textbox_matches = lambda tb, select_match: None

    mode._on_textbox_refreshed(textbox, elem=object())

    assert synced == []


# _connect_highlighting() / _connect_textboxes() #


def test_connect_highlighting_subscribes_to_cursor_changed():
    mode = SearchMode.__new__(SearchMode)
    connected = []

    def fake_connect(signal, handler):
        connected.append((signal, handler))
        return 'sigid'

    mode.storecursor = SimpleNamespace(connect=fake_connect)

    mode._connect_highlighting()

    assert connected == [('cursor-changed', mode._on_cursor_changed)]
    assert mode._signalid_cursor_changed == 'sigid'


def test_connect_textboxes_subscribes_every_source_and_target_to_refreshed():
    mode = SearchMode.__new__(SearchMode)
    calls = []

    def make_box(tag):
        def fake_connect(signal, handler, tag=tag):
            calls.append((tag, signal, handler))
            return tag

        return _Fake(connect=fake_connect)

    src, tgt = make_box('src'), make_box('tgt')
    mode.unitview = SimpleNamespace(sources=[src], targets=[tgt])

    mode._connect_textboxes()

    assert calls == [
        ('src', 'refreshed', mode._on_textbox_refreshed),
        ('tgt', 'refreshed', mode._on_textbox_refreshed),
    ]
    assert mode._textbox_signals == {src: 'src', tgt: 'tgt'}


# __init__() / _create_widgets() / _setup_key_bindings() #


class _Signals:
    def __init__(self):
        self.handlers = {}

    def connect(self, signal, handler):
        self.handlers[signal] = handler

    def emit(self, signal):
        self.handlers[signal](self)


class _StoreController(_Signals):
    def __init__(self, store=None):
        super().__init__()
        self.store = store

    def get_store(self):
        return self.store


class _ModeController(_Signals):
    """Emits 'mode-selected' like ModeController, after setting current_mode."""

    def __init__(self, store, view):
        super().__init__()
        self.current_mode = None
        self.main_controller = SimpleNamespace(
            unit_controller=SimpleNamespace(view=SimpleNamespace(sources=[], targets=[])),
            store_controller=_StoreController(store),
            view=view,
        )

    def select_mode(self, mode):
        self.current_mode = mode
        self.emit('mode-selected')


def _real_controller(store=None):
    menu_edit = Gtk.Menu()
    items = {
        name: Gtk.MenuItem(label=name) for name in ('mnu_find', 'mnu_find_next', 'mnu_find_prev')
    }
    for item in items.values():
        menu_edit.append(item)
    items['menu_edit'] = menu_edit
    view = Gtk.Window()
    view.gui = SimpleNamespace(get_object=items.get)
    view.sync_menubar = lambda: None
    return _ModeController(store, view)


def test_init_builds_the_expected_widgets_and_initial_state():
    mode = SearchMode(_real_controller())

    assert [type(w) for w in mode.widgets] == [
        Gtk.Entry,
        Gtk.Button,
        Gtk.CheckButton,
        Gtk.CheckButton,
        Gtk.Label,
        Gtk.Entry,
        Gtk.Button,
        Gtk.CheckButton,
    ]
    assert mode.filter is None
    assert mode.matches == []
    assert mode.select_first_match is True
    assert mode._search_timeout == 0
    assert mode._unit_modified_id == 0
    assert mode._match_text_cache == {}
    assert mode._search_bg_provider is None


def test_init_registers_the_search_accelerators_and_accel_group(monkeypatch):
    registered_paths = []
    monkeypatch.setattr(
        Gtk.AccelMap, 'add_entry', lambda path, key, mods: registered_paths.append(path)
    )
    controller = _real_controller()

    mode = SearchMode(controller)

    assert registered_paths == [
        "<Virtaal>/Edit/Search",
        "<Virtaal>/Edit/Search Ctrl+F",
        "<Virtaal>/Edit/Search: Next",
        "<Virtaal>/Edit/Search: Previous",
        "<Virtaal>/Edit/Search: Close",
    ]
    assert list(Gtk.accel_groups_from_object(controller.main_controller.view)) == [mode.accel_group]


def _sensitivity(mode):
    return [
        item.get_sensitive() for item in (mode.mnu_find, mode.mnu_find_next, mode.mnu_find_prev)
    ]


def test_find_menu_items_follow_the_open_file_and_search_mode():
    # An insensitive item's shortcut doesn't fire either.
    controller = _real_controller()
    store_controller = controller.main_controller.store_controller
    mode = SearchMode(controller)
    assert _sensitivity(mode) == [False, False, False]

    store_controller.store = object()
    store_controller.emit('store-loaded')
    # Find Next/Previous only do something in Search mode.
    assert _sensitivity(mode) == [True, False, False]

    controller.select_mode(mode)
    assert _sensitivity(mode) == [True, True, True]

    controller.select_mode(SimpleNamespace())
    assert _sensitivity(mode) == [True, False, False]

    controller.select_mode(mode)
    store_controller.store = None
    store_controller.emit('store-closed')
    assert _sensitivity(mode) == [False, False, False]


def test_find_menu_items_carry_the_search_shortcuts():
    mode = SearchMode(_real_controller(store=object()))

    assert mode.mnu_find.get_accel_path() == "<Virtaal>/Edit/Search Ctrl+F"
    assert mode.mnu_find_next.get_accel_path() == "<Virtaal>/Edit/Search: Next"
    assert mode.mnu_find_prev.get_accel_path() == "<Virtaal>/Edit/Search: Previous"


def test_find_menu_items_start_search_and_move_between_matches():
    controller = _real_controller(store=object())
    mode = SearchMode(controller)
    moved = []
    mode._move_match = moved.append

    mode.mnu_find.activate()
    assert controller.current_mode is mode
    mode.mnu_find_next.activate()
    mode.mnu_find_prev.activate()

    assert moved == [1, -1]


def test_create_widgets_wires_the_case_and_regex_toggles_to_refresh_proxy():
    mode = SearchMode(_real_controller())
    calls = []
    mode._cancel_search_timeout = lambda: calls.append('cancel')
    mode.update_search = lambda: calls.append('update')

    mode.chk_casesensitive.set_active(True)
    assert calls == ['cancel', 'update']

    calls.clear()
    mode.chk_regex.set_active(True)
    assert calls == ['cancel', 'update']


# update_search #


def _search_mode_for(text, regex):
    store = pypo.pofile.parsestring(b'msgid "Open file"\nmsgstr "Maak oop"\n')
    mode = SearchMode.__new__(SearchMode)
    mode.MAX_RESULTS = 200
    mode.tooltips = []
    mode.ent_search = SimpleNamespace(get_text=lambda: text, set_tooltip_text=mode.tooltips.append)
    mode.chk_casesensitive = SimpleNamespace(get_active=lambda: False)
    mode.chk_regex = SimpleNamespace(get_active=lambda: regex)
    mode.storecursor = SimpleNamespace(model=_FakeStoreModel(store.units), index=0, indices=None)
    mode.default_base = 'base'
    mode.backgrounds = []
    mode._set_search_bg = mode.backgrounds.append
    mode._highlight_matches = lambda: None
    return mode


@pytest.mark.parametrize('pattern', ['(', '[a-', '.*+?', '{0}', r'\p{L}', 'a{99999999999}'])
def test_update_search_treats_an_invalid_regular_expression_as_no_matches(monkeypatch, pattern):
    # #4341: search runs while typing, so "(" is seen before ")" is typed.
    from virtaal.modes import searchmode

    monkeypatch.setattr(searchmode.GLib, 'idle_add', lambda *a: None)
    mode = _search_mode_for(pattern, regex=True)

    mode.update_search()

    assert mode.matches == []
    assert mode.storecursor.indices == []
    assert mode.filter.re_search is None
    assert mode.backgrounds == [searchmode.current_theme['warning_bg']]


def test_update_search_stops_a_regular_expression_that_takes_too_long(monkeypatch, caplog):
    # #4692: nested repetition made re backtrack for minutes, freezing Virtaal.
    from virtaal.modes import searchmode
    from virtaal.support import regexsearch

    monkeypatch.setattr(searchmode.GLib, 'idle_add', lambda *a: None)
    monkeypatch.setattr(regexsearch, 'TIME_LIMIT', 1)
    mode = _search_mode_for(r'(\w+\s?)+$', regex=True)
    store = pypo.pofile.parsestring(
        b'msgid "Open the file before you save your changes."\nmsgstr ""\n'
    )
    mode.storecursor.model = _FakeStoreModel(store.units)

    mode.update_search()

    assert mode.matches == []
    assert mode.storecursor.indices == []
    assert mode.filter.re_search is None
    assert mode.backgrounds == [searchmode.current_theme['warning_bg']]
    assert 'stopped after 1 seconds' in caplog.text
    assert mode.tooltips == [None]


def test_update_search_says_why_a_regular_expression_is_invalid(monkeypatch):
    # #4356
    from virtaal.modes import searchmode

    monkeypatch.setattr(searchmode.GLib, 'idle_add', lambda *a: None)
    mode = _search_mode_for('fi(le', regex=True)

    mode.update_search()

    assert mode.tooltips == [
        'Invalid regular expression: missing ), unterminated subpattern at position 2'
    ]


def test_update_search_finds_a_valid_regular_expression(monkeypatch):
    from virtaal.modes import searchmode

    monkeypatch.setattr(searchmode.GLib, 'idle_add', lambda *a: None)
    mode = _search_mode_for('fi(le)', regex=True)

    mode.update_search()

    assert mode.storecursor.indices == [0]
    assert mode.backgrounds == ['base']
    assert mode.tooltips == [None]


# refresh after undo/redo (#4384) #


class _StoreUnits(list):
    def get_units(self):
        return self


def _refresh_mode(units, current, text=' asseblief', regex=False):
    from virtaal.controllers.cursor import Cursor

    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(unit_controller=SimpleNamespace(current_unit=current))
    )
    mode.storecursor = Cursor(_StoreUnits(units), [])
    mode.MAX_RESULTS = 200
    mode.text = text
    mode.tooltips = []
    mode.ent_search = SimpleNamespace(
        get_text=lambda: mode.text, set_tooltip_text=mode.tooltips.append
    )
    mode.chk_casesensitive = SimpleNamespace(get_active=lambda: False)
    mode.chk_regex = SimpleNamespace(get_active=lambda: regex)
    mode._match_text_cache = {}
    mode.default_base = 'base'
    mode.backgrounds = []
    mode._set_search_bg = mode.backgrounds.append
    mode._highlight_matches = lambda: None
    return mode


def test_refresh_results_finds_text_an_undo_brought_back_without_moving():
    units = [_xliff_unit('Open please', 'Maak oopX'), _xliff_unit('Save please', 'Stoor asseblief')]
    mode = _refresh_mode(units, current=units[0])

    mode._refresh_results()

    assert mode.storecursor.indices == [1]
    assert mode.storecursor.index == 0  # still on the unit undo loaded
    assert [m.unit for m in mode.matches] == [units[1]]
    assert mode.backgrounds == ['base']


def test_refresh_results_puts_the_match_cursor_on_the_loaded_units_match():
    units = [
        _xliff_unit('Save please', 'Stoor asseblief'),
        _xliff_unit('Open please', 'Maak oop'),
        _xliff_unit('Close please', 'Maak toe asseblief'),
    ]
    mode = _refresh_mode(units, current=units[2])

    mode._refresh_results()

    # Find Next/Previous go on from here, not from the file's first match.
    assert mode.matches[mode.matchcursor.index].unit is units[2]


def test_on_undo_redo_schedules_a_refresh_only_with_search_text(monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: scheduled.append(cb) or 1
    )
    mode = SearchMode.__new__(SearchMode)
    mode._search_timeout = 0
    mode.ent_search = SimpleNamespace(get_text=lambda: '')

    mode._on_undo_redo(None)
    assert scheduled == []

    mode.ent_search = SimpleNamespace(get_text=lambda: 'asseblief')
    mode._on_undo_redo(None)
    assert scheduled == [mode._refresh_results]


def test_undo_doesnt_rerun_a_search_that_took_too_long(monkeypatch):
    # Each refresh would block Virtaal for the whole time limit again (#4692).
    from virtaal.support import regexsearch

    monkeypatch.setattr(regexsearch, 'TIME_LIMIT', 1)
    scheduled = []
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: scheduled.append(cb) or 1
    )
    units = [_xliff_unit('Open the file before you save your changes.', 'x')]
    mode = _refresh_mode(units, current=units[0], text=r'(\w+\s?)+$', regex=True)
    mode._search_timeout = 0
    mode._search_units()

    mode._on_undo_redo(None)
    assert scheduled == []

    mode.text = 'file'
    mode._on_undo_redo(None)
    assert scheduled == [mode._refresh_results]


def test_undo_reruns_a_search_whose_helper_failed(monkeypatch):
    import sys

    from virtaal.support import helperprocess

    monkeypatch.setattr(
        helperprocess, 'command', lambda name: [sys.executable, '-c', 'import sys; sys.exit(3)']
    )
    scheduled = []
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: scheduled.append(cb) or 1
    )
    units = [_xliff_unit('Open the file before you save your changes.', 'x')]
    mode = _refresh_mode(units, current=units[0], text=r'(\w+\s?)+$', regex=True)
    mode._search_timeout = 0
    mode._search_units()

    mode._on_undo_redo(None)

    assert scheduled == [mode._refresh_results]


def _typing_mode(monkeypatch, units):
    scheduled = []
    monkeypatch.setattr(
        'virtaal.modes.searchmode.GLib.timeout_add', lambda delay, cb: scheduled.append(cb) or 1
    )
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.source_remove', lambda source: None)
    monkeypatch.setattr('virtaal.modes.searchmode.GLib.idle_add', lambda *a: None)
    mode = _refresh_mode(units, current=units[0], text='')
    mode.filter = None
    mode._search_timeout = 0
    return mode, scheduled


def _type_then_undo(mode, scheduled, text):
    # Undo before the debounced search for the typed text has run (#4844).
    mode.text = text
    mode._on_search_text_changed(mode.ent_search)
    mode._on_undo_redo(None)
    scheduled[-1]()


def test_undo_before_the_first_search_runs_finds_the_typed_text(monkeypatch):
    units = [_xliff_unit('Open please', 'Maak oop'), _xliff_unit('Save please', 'Stoor asseblief')]
    mode, scheduled = _typing_mode(monkeypatch, units)

    _type_then_undo(mode, scheduled, 'asseblief')

    assert [m.unit for m in mode.matches] == [units[1]]
    assert mode.storecursor.indices == [1]
    assert mode.storecursor.index == 0  # still on the unit undo loaded


def test_undo_before_the_new_search_runs_finds_the_new_text(monkeypatch):
    units = [_xliff_unit('Open please', 'Maak oop'), _xliff_unit('Save please', 'Stoor asseblief')]
    mode, scheduled = _typing_mode(monkeypatch, units)
    mode.text = 'oop'
    mode.update_search()

    _type_then_undo(mode, scheduled, 'asseblief')

    assert [m.unit for m in mode.matches] == [units[1]]
    assert mode.storecursor.indices == [1]
    assert mode.storecursor.index == 0


def test_refresh_results_with_no_matches_shows_the_warning_and_stays_put():
    units = [_xliff_unit('Open please', 'Maak oopX')]
    mode = _refresh_mode(units, current=units[0], text='(', regex=True)

    mode._refresh_results()

    assert mode.matches == []
    assert mode.storecursor.indices == []
    assert mode.storecursor.index == 0
    assert mode.filter.re_search is None
    assert mode.backgrounds == [current_theme['warning_bg']]


def test_refresh_results_says_why_a_regular_expression_is_invalid():
    # The box's text can differ from the last search's (#4844).
    units = [_xliff_unit('Open please', 'Maak oopX')]
    mode = _refresh_mode(units, current=units[0], text='(', regex=True)

    mode._refresh_results()

    assert mode.tooltips == [
        'Invalid regular expression: missing ), unterminated subpattern at position 0'
    ]


def test_undo_and_redo_hooks_are_connected_once_and_disconnected():
    class _Item:
        def __init__(self):
            self.handlers = {}

        def connect_after(self, signal, handler):
            self.handlers[len(self.handlers) + 1] = (signal, handler)
            return len(self.handlers)

        def disconnect(self, handler_id):
            del self.handlers[handler_id]

    items = {'mnu_undo': _Item(), 'mnu_redo': _Item()}
    mode = SearchMode.__new__(SearchMode)
    mode.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(gui=SimpleNamespace(get_object=items.get))
        )
    )

    mode._connect_undo_redo()
    mode._connect_undo_redo()  # selecting Search again doesn't stack handlers

    assert [list(item.handlers.values()) for item in items.values()] == [
        [('activate', mode._on_undo_redo)],
        [('activate', mode._on_undo_redo)],
    ]
    mode._disconnect_undo_redo()
    assert all(not item.handlers for item in items.values())
