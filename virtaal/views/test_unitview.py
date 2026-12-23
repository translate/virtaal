#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Regression test for translate/virtaal#3329: Alt+Down on a plural
unit's second (or later) target copied the singular source instead of
the matching plural source form.
"""

from types import SimpleNamespace

import pytest
from gi.repository import Gdk, Gtk
from translate.misc.multistring import multistring
from translate.storage import pypo, ts2
from translate.storage.placeables import general, parse
from translate.storage.placeables.strelem import StringElem

from virtaal.support import sdlxliff_compat
from virtaal.views.unitview import (
    UnitView,
    _active_dialog,
    _NotesView,
    _programmer_notes,
    modal_dialog,
)


class _FakeParent:
    props = SimpleNamespace(visible=True)

    def show_all(self):
        pass

    def hide_all(self):
        pass

    def hide(self):
        pass


class _FakeStyleContext:
    def add_provider(self, *_a):
        pass


class _FakeTextbox:
    def __init__(self, visible=True):
        self.props = type('_Props', (), {'visible': visible})()
        self.text = None
        self.editable = True
        self.selector_textboxes = None
        self.selector_textbox = None

    def get_style_context(self):
        return _FakeStyleContext()

    def set_text(self, text):
        self.text = text

    def set_editable(self, editable):
        self.editable = editable

    def get_editable(self):
        return self.editable

    def get_parent(self):
        return _FakeParent()


class _FakeUnit:
    def __init__(self, target):
        # A real plural target (>1 form) is what actually matters here -
        # matches qm_compat.py's own real-world hasplural() shape,
        # where a .qm unit's single source never itself becomes a
        # multistring even when the target is genuinely plural.
        self.target = target

    def hasplural(self):
        return isinstance(self.target, multistring) and len(self.target.strings) > 1

    @property
    def rich_target(self):
        return list(self.target.strings) if isinstance(self.target, multistring) else [self.target]


def _make_view(source_forms, target):
    view = UnitView.__new__(UnitView)
    view._widgets = {
        'sources': [_FakeTextbox() for _ in source_forms],
        'targets': [_FakeTextbox() for _ in range(UnitView.MAX_TARGETS)],
        'vbox_below': object(),
    }
    view.unit = _FakeUnit(target)

    nplurals = len(target.strings) if isinstance(target, multistring) else 1

    class _FakeLangController:
        def get_target_nplurals(self):
            return nplurals

    class _FakeMainController:
        lang_controller = _FakeLangController()

    view.controller = type('_C', (), {'main_controller': _FakeMainController()})()
    return view


def test_each_target_gets_its_own_matching_source_for_gettext_plurals():
    # Two real source forms (msgid, msgid_plural) - target[i]'s
    # selector_textbox should be sources[i], not always sources[0].
    view = _make_view(['%d file', '%d files'], multistring(['form 0', 'form 1']))
    view._layout_update_targets()

    assert view.targets[0].selector_textbox is view.sources[0]
    assert view.targets[1].selector_textbox is view.sources[1]


def test_targets_fall_back_to_the_single_source_when_there_is_only_one():
    # .qm-style: one source covers every plural target form.
    view = _make_view(['%n file(s) selected'], multistring(['form 0', 'form 1']))
    view._layout_update_targets()

    assert view.targets[0].selector_textbox is view.sources[0]
    assert view.targets[1].selector_textbox is view.sources[0]


class _SourceLabel(Gtk.Label):
    def set_text(self, text):
        Gtk.Label.set_text(self, str(text))


def test_a_ts_plural_after_a_po_plural_uses_only_its_own_source():
    # Only the source's parent is hidden, so a source box left over from
    # an earlier gettext plural (msgid_plural) is still visible itself.
    po = pypo.pofile.parsestring(
        b'msgid "%d file"\nmsgid_plural "%d files"\nmsgstr[0] ""\nmsgstr[1] ""\n'
    )
    ts = ts2.tsfile.parsestring(
        b'<?xml version="1.0" encoding="utf-8"?><!DOCTYPE TS><TS version="2.1">'
        b'<context><name>C</name><message numerus="yes"><source>%n file(s)</source>'
        b'<translation><numerusform></numerusform><numerusform></numerusform>'
        b'</translation></message></context></TS>'
    )
    view = _make_view([], multistring(['', '']))
    parents = [Gtk.Box() for _ in range(UnitView.MAX_SOURCES)]
    for parent in parents:
        parent.add(_SourceLabel())
        view.sources.append(parent.get_children()[0])

    for unit in (po.units[0], ts.units[0]):
        view.unit = unit
        view._layout_update_sources()
        view._layout_update_targets()

    assert view.targets[1].selector_textbox is view.sources[0]
    assert view.targets[1].selector_textboxes == [view.sources[0]]


def test_every_target_anchors_tm_suggestions_below_the_last_target_and_the_comment():
    view = _make_view(['%d file', '%d files'], multistring(['form 0', 'form 1']))
    last_parent = _FakeParent()
    view.targets[1].get_parent = lambda: last_parent
    view._layout_update_targets()

    assert view.targets[0].below_widgets == (last_parent, view._widgets['vbox_below'])
    assert view.targets[1].below_widgets == (last_parent, view._widgets['vbox_below'])


class _FakeMenuWidget:
    def __init__(self):
        self._sensitive = True

    def set_sensitive(self, value):
        self._sensitive = value

    def get_sensitive(self):
        return self._sensitive

    def connect(self, signal, handler):
        pass

    def set_accel_path(self, path):
        pass

    def set_accel_group(self, group):
        pass

    def get_accel_group(self):
        return None


class _FakeSetupMenusGui:
    def __init__(self):
        names = (
            'mnu_cut',
            'mnu_copy',
            'mnu_paste',
            'mnu_placnext',
            'mnu_placprev',
            'mnu_transfer',
            'mnu_placinsert',
            'menu_edit',
        )
        self._widgets = {name: _FakeMenuWidget() for name in names}

    def get_object(self, name):
        return self._widgets[name]


class _FakeSetupMenusMainView:
    def __init__(self):
        self.gui = _FakeSetupMenusGui()

    def add_accel_group(self, group):
        pass

    def sync_menubar(self):
        pass


class _FakeSetupMenusStoreController:
    def connect(self, signal, handler):
        pass


def test_cut_copy_paste_disabled_before_any_store_event():
    # _set_menu_items_sensitive(False) (called right after this in the
    # real constructor) doesn't touch Cut/Copy/Paste - only the
    # store-closed handler does, and it's otherwise never called until
    # a real store-closed event fires, which never happens on a fresh
    # startup with no file ever opened.
    view = UnitView.__new__(UnitView)
    main_controller = type(
        '_MC',
        (),
        {
            'view': _FakeSetupMenusMainView(),
            'store_controller': _FakeSetupMenusStoreController(),
        },
    )()
    view.controller = type('_C', (), {'main_controller': main_controller})()

    view._setup_menus()

    assert not view.mnu_cut.get_sensitive()
    assert not view.mnu_copy.get_sensitive()
    assert not view.mnu_paste.get_sensitive()


class _FakeBuffer:
    def __init__(self, has_selection=True):
        self.has_selection = has_selection
        self.cut_calls = []
        self.copy_calls = []
        self.paste_calls = []

    def cut_clipboard(self, clipboard, default_editable):
        self.cut_calls.append(default_editable)

    def copy_clipboard(self, clipboard):
        self.copy_calls.append(clipboard)

    def get_has_selection(self):
        return self.has_selection

    def paste_clipboard(self, clipboard, override_location, default_editable):
        self.paste_calls.append(default_editable)


class _FakeEditableTextbox:
    def __init__(self, focused=False, has_selection=True, text='', selector_textbox=None):
        self._focused = focused
        self.buffer = _FakeBuffer(has_selection)
        self.move_calls = []
        self._text = text
        self.selector_textbox = selector_textbox or self

    def get_text(self):
        return self._text

    def get_editable(self):
        return True

    def is_focus(self):
        return self._focused

    def get_buffer(self):
        return self.buffer

    def move_elem_selection(self, direction):
        self.move_calls.append(direction)

    def emit(self, signal, *args):
        self.emitted = getattr(self, 'emitted', []) + [signal]


@pytest.fixture(autouse=True)
def no_active_dialog(monkeypatch):
    """No dialog has the focus unless a test says so."""
    monkeypatch.setattr('virtaal.views.unitview._active_dialog', lambda widget: None)


@pytest.fixture(autouse=True)
def no_native_window(monkeypatch):
    """No native macOS window has the focus unless a test says so."""
    monkeypatch.setattr('virtaal.views.unitview.native_window_active', lambda: False)
    monkeypatch.setattr('virtaal.views.unitview.send_to_native_window', lambda action: False)


@pytest.fixture
def native_window(monkeypatch):
    """A native macOS window, such as a file panel, has the focus;
    returns the AppKit actions sent to it."""
    sent = []
    monkeypatch.setattr('virtaal.views.unitview.native_window_active', lambda: True)
    monkeypatch.setattr(
        'virtaal.views.unitview.send_to_native_window',
        lambda action: sent.append(action) or True,
    )
    return sent


@pytest.fixture
def dialog_entry(monkeypatch):
    """A text field in a dialog that has the focus."""
    entry = Gtk.Entry()
    dialog = SimpleNamespace(get_focus=lambda: entry)
    monkeypatch.setattr('virtaal.views.unitview._active_dialog', lambda widget: dialog)
    emitted = []
    monkeypatch.setattr(entry, 'emit', lambda signal: emitted.append(signal))
    return entry, emitted


class _FakeWindow:
    def __init__(self, active=False, visible=True, over=None, modal=False):
        self._active, self._visible, self._over, self._modal = active, visible, over, modal

    def is_active(self):
        return self._active

    def get_modal(self):
        return self._modal

    def get_visible(self):
        return self._visible

    def get_transient_for(self):
        return self._over

    def get_toplevel(self):
        return self


@pytest.mark.parametrize(
    'windows, expected',
    [
        (lambda main: [main, _FakeWindow(active=True, over=main)], 1),
        (
            lambda main: [
                main,
                _FakeWindow(over=main),
                _FakeWindow(active=True, over=_FakeWindow(over=main)),
            ],
            2,
        ),
        (lambda main: [main, _FakeWindow(active=True)], None),
        (lambda main: [main, _FakeWindow(active=True, visible=False, over=main)], None),
    ],
    ids=['dialog', 'dialog over a dialog', 'unrelated window', 'hidden dialog'],
)
def test_active_dialog_is_an_active_window_over_the_main_one(monkeypatch, windows, expected):
    main = _FakeWindow()
    toplevels = windows(main)
    monkeypatch.setattr('virtaal.views.unitview.Gtk.Window.list_toplevels', lambda: toplevels)

    assert _active_dialog(main) is (None if expected is None else toplevels[expected])


@pytest.mark.parametrize(
    'windows, expected',
    [
        (lambda main: [main, _FakeWindow(modal=True, over=main)], 1),
        (lambda main: [main, _FakeWindow(over=main)], None),
        (lambda main: [main, _FakeWindow(modal=True)], None),
        (lambda main: [main, _FakeWindow(modal=True, visible=False, over=main)], None),
        (
            lambda main: [
                main,
                prefs := _FakeWindow(modal=True, over=main),
                _FakeWindow(modal=True, over=prefs),
            ],
            2,
        ),
        (
            lambda main: [
                main,
                prefs := _FakeWindow(modal=True, over=main),
                _FakeWindow(modal=True, over=_FakeWindow(over=prefs)),
            ],
            2,
        ),
        (
            lambda main: [
                main,
                _FakeWindow(modal=True, over=main),
                _FakeWindow(modal=True, over=main),
            ],
            2,
        ),
        (
            lambda main: [
                main,
                _FakeWindow(modal=True, over=main, active=True),
                _FakeWindow(modal=True, over=main),
            ],
            1,
        ),
    ],
    ids=[
        'modal dialog',
        'non-modal window',
        'unrelated modal window',
        'hidden modal dialog',
        'About over Preferences',
        'over a window over Preferences',
        'the newer of two',
        'the active one of two',
    ],
)
def test_modal_dialog_is_a_visible_modal_window_over_the_main_one(monkeypatch, windows, expected):
    main = _FakeWindow()
    toplevels = windows(main)
    monkeypatch.setattr('virtaal.views.unitview.Gtk.Window.list_toplevels', lambda: toplevels)

    assert modal_dialog(main) is (None if expected is None else toplevels[expected])


@pytest.mark.parametrize(
    'action, signal',
    [
        ('_on_cut', 'cut-clipboard'),
        ('_on_copy', 'copy-clipboard'),
        ('_on_paste', 'paste-clipboard'),
    ],
)
def test_clipboard_actions_go_to_a_focused_dialog_field(dialog_entry, action, signal):
    # #4609: on macOS, Cmd+V in Preferences pasted into the translation.
    entry, emitted = dialog_entry
    target = _FakeEditableTextbox(focused=True)
    view = UnitView.__new__(UnitView)
    view._widgets = {'targets': [target], 'sources': []}

    getattr(view, action)(None)

    assert emitted == [signal]
    assert (target.buffer.cut_calls, target.buffer.copy_calls, target.buffer.paste_calls) == (
        [],
        [],
        [],
    )


@pytest.mark.parametrize(
    'action, appkit_action',
    [('_on_cut', 'cut:'), ('_on_copy', 'copy:'), ('_on_paste', 'paste:')],
)
@pytest.mark.parametrize('has_selection', [True, False], ids=['selection', 'no selection'])
def test_clipboard_actions_go_to_a_native_window_with_the_focus(
    monkeypatch, native_window, action, appkit_action, has_selection
):
    # #5372: on macOS, Cmd+V in a file panel pasted into the translation behind it.
    clipboard = _FakeClipboard()
    monkeypatch.setattr('virtaal.views.unitview.Gtk.Clipboard.get', lambda selection: clipboard)
    target = _FakeEditableTextbox(focused=True, has_selection=has_selection)
    view = UnitView.__new__(UnitView)
    view._widgets = {'targets': [target], 'sources': []}

    getattr(view, action)(None)

    assert getattr(target, 'emitted', []) == []
    assert clipboard.texts == []
    assert native_window == [appkit_action]


def test_paste_does_nothing_when_the_dialog_has_no_text_field_focused(monkeypatch):
    dialog = SimpleNamespace(get_focus=lambda: Gtk.Button())
    monkeypatch.setattr('virtaal.views.unitview._active_dialog', lambda widget: dialog)
    target = _FakeEditableTextbox(focused=True)
    view = UnitView.__new__(UnitView)
    view._widgets = {'targets': [target], 'sources': []}

    view._on_paste(None)

    assert target.buffer.paste_calls == []


@pytest.mark.parametrize(
    ('action', 'selectable', 'copied'),
    [
        ('_on_copy', True, ['copy-clipboard']),
        ('_on_copy', False, []),
        ('_on_cut', True, []),
        ('_on_paste', True, []),
    ],
    ids=['copy', 'not-selectable', 'cut', 'paste'],
)
def test_copy_copies_a_dialogs_selected_label_text(monkeypatch, action, selectable, copied):
    # macOS: Cmd+C is the Edit menu's Copy even in a dialog (#4609), and
    # a dialog's text to copy can be a selectable label's.
    label = Gtk.Label(label="Exported to '/tmp/af.tmx'.")
    label.set_selectable(selectable)
    emitted = []
    monkeypatch.setattr(label, 'emit', lambda signal: emitted.append(signal))
    dialog = SimpleNamespace(get_focus=lambda: label)
    monkeypatch.setattr('virtaal.views.unitview._active_dialog', lambda widget: dialog)
    target = _FakeEditableTextbox(focused=True)
    view = UnitView.__new__(UnitView)
    view._widgets = {'targets': [target], 'sources': []}

    getattr(view, action)(None)

    assert emitted == copied
    assert (target.buffer.cut_calls, target.buffer.copy_calls, target.buffer.paste_calls) == (
        [],
        [],
        [],
    )


def test_cut_cuts_from_the_focused_target_only():
    view = UnitView.__new__(UnitView)
    unfocused, focused = _FakeEditableTextbox(), _FakeEditableTextbox(focused=True)
    view._widgets = {'targets': [unfocused, focused], 'sources': []}

    view._on_cut(None)

    assert focused.emitted == ['cut-clipboard']
    assert not hasattr(unfocused, 'emitted')


def test_cut_does_nothing_when_no_target_is_focused():
    view = UnitView.__new__(UnitView)
    view._widgets = {'targets': [_FakeEditableTextbox()], 'sources': []}

    view._on_cut(None)  # must not raise


def test_copy_copies_from_a_focused_source_as_well_as_a_focused_target():
    view = UnitView.__new__(UnitView)
    focused_source = _FakeEditableTextbox(focused=True)
    view._widgets = {'targets': [_FakeEditableTextbox()], 'sources': [focused_source]}

    view._on_copy(None)

    assert focused_source.emitted == ['copy-clipboard']


class _FakeClipboard:
    def __init__(self):
        self.texts = []

    def set_text(self, text, length):
        self.texts.append(text)


def test_copy_with_nothing_selected_copies_the_source(monkeypatch):
    clipboard = _FakeClipboard()
    monkeypatch.setattr('virtaal.views.unitview.Gtk.Clipboard.get', lambda selection: clipboard)
    view = UnitView.__new__(UnitView)
    source = _FakeEditableTextbox(text='%s files copied')
    target = _FakeEditableTextbox(focused=True, has_selection=False, selector_textbox=source)
    view._widgets = {'targets': [target], 'sources': [source]}

    view._on_copy(None)

    assert clipboard.texts == ['%s files copied']
    assert target.buffer.copy_calls == []


def test_paste_pastes_into_the_focused_target():
    view = UnitView.__new__(UnitView)
    focused = _FakeEditableTextbox(focused=True)
    view._widgets = {'targets': [focused], 'sources': []}

    view._on_paste(None)

    # The text box's own paste, as its key binding and context menu use.
    assert focused.emitted == ['paste-clipboard']


def test_placeable_actions_do_nothing_while_a_dialog_has_the_focus(dialog_entry):
    # #4609: the main window's shortcuts still fire on macOS while a dialog has the focus.
    view = UnitView.__new__(UnitView)
    target = _FakeEditableTextbox(focused=True)
    view._widgets = {'targets': [target], 'sources': []}
    view._focused_target_n = 0
    changed = []
    view.copy_original = view.insert_placeable = lambda textbox: changed.append(textbox)

    view._on_next_placeable()
    view._on_prev_placeable()
    view._on_transfer()
    view._on_insert_placeable()

    assert target.move_calls == []
    assert changed == []


def test_placeable_actions_do_nothing_while_a_native_window_has_the_focus(native_window):
    # #5372: the native menu's shortcuts still reach Virtaal while a file panel has the focus.
    view = UnitView.__new__(UnitView)
    target = _FakeEditableTextbox(focused=True)
    view._widgets = {'targets': [target], 'sources': []}
    view._focused_target_n = 0
    changed = []
    view.copy_original = view.insert_placeable = lambda textbox: changed.append(textbox)

    view._on_next_placeable()
    view._on_prev_placeable()
    view._on_transfer()
    view._on_insert_placeable()

    assert target.move_calls == []
    assert changed == []
    assert native_window == []


def test_next_placeable_moves_selection_forward_on_the_focused_target():
    view = UnitView.__new__(UnitView)
    other, current = _FakeEditableTextbox(), _FakeEditableTextbox()
    view._widgets = {'targets': [other, current], 'sources': []}
    view._focused_target_n = 1

    view._on_next_placeable()

    assert current.move_calls == [1]
    assert other.move_calls == []


def test_prev_placeable_moves_selection_backward_on_the_focused_target():
    view = UnitView.__new__(UnitView)
    current, other = _FakeEditableTextbox(), _FakeEditableTextbox()
    view._widgets = {'targets': [current, other], 'sources': []}
    view._focused_target_n = 0

    view._on_prev_placeable()

    assert current.move_calls == [-1]


def test_insert_placeable_acts_on_the_focused_target():
    view = UnitView.__new__(UnitView)
    focused = _FakeEditableTextbox(focused=True)
    view._widgets = {'targets': [_FakeEditableTextbox(), focused], 'sources': []}
    inserted = []
    view.insert_placeable = lambda textbox: inserted.append(textbox)

    view._on_insert_placeable()

    assert inserted == [focused]


def test_transfer_copies_the_source_into_the_focused_target():
    view = UnitView.__new__(UnitView)
    focused = _FakeEditableTextbox(focused=True)
    view._widgets = {'targets': [focused], 'sources': []}
    copied = []
    view.copy_original = lambda textbox: copied.append(textbox)

    view._on_transfer()

    assert copied == [focused]


def _placeable_menu_view(sources):
    view = UnitView.__new__(UnitView)
    view.mnu_next = _FakeMenuWidget()
    view.mnu_prev = _FakeMenuWidget()
    view.mnu_transfer = _FakeMenuWidget()
    view.mnu_insert = _FakeMenuWidget()
    view.mnu_cut = _FakeMenuWidget()
    view.mnu_copy = _FakeMenuWidget()
    view.mnu_paste = _FakeMenuWidget()
    view._widgets = {'targets': [], 'sources': sources}
    view.unit = None
    return view


def _placeable_source(elems, visible=True):
    parent = SimpleNamespace(props=SimpleNamespace(visible=visible))
    return SimpleNamespace(selectable_elems=lambda: elems, get_parent=lambda: parent)


def test_store_loaded_enables_transfer_and_recomputes_edit_menu():
    view = _placeable_menu_view([])

    view._on_store_loaded()

    assert view.mnu_transfer.get_sensitive()
    # No sources yet, so no placeables to navigate or insert.
    assert not view.mnu_next.get_sensitive()
    assert not view.mnu_prev.get_sensitive()
    assert not view.mnu_insert.get_sensitive()
    # Nothing focused, so _update_edit_menu_sensitivity() disables all three.
    assert not view.mnu_cut.get_sensitive()
    assert not view.mnu_copy.get_sensitive()
    assert not view.mnu_paste.get_sensitive()


def test_placeable_menu_disabled_when_source_has_no_placeables():
    view = _placeable_menu_view([_placeable_source([])])

    view._update_placeable_menu_sensitivity()

    assert not view.mnu_next.get_sensitive()
    assert not view.mnu_prev.get_sensitive()
    assert not view.mnu_insert.get_sensitive()


def test_placeable_menu_enabled_when_source_has_placeables():
    view = _placeable_menu_view([_placeable_source(['%s'])])
    for widget in (view.mnu_next, view.mnu_prev, view.mnu_insert):
        widget.set_sensitive(False)

    view._update_placeable_menu_sensitivity()

    assert view.mnu_next.get_sensitive()
    assert view.mnu_prev.get_sensitive()
    assert view.mnu_insert.get_sensitive()


def test_a_locked_trados_segment_offers_no_placeable_to_insert(monkeypatch):
    monkeypatch.setattr(sdlxliff_compat, 'is_locked', lambda unit: True)
    view = _placeable_menu_view([_placeable_source(['%s'])])

    view._update_placeable_menu_sensitivity()

    assert view.mnu_next.get_sensitive()
    assert not view.mnu_insert.get_sensitive()


def test_placeable_menu_ignores_hidden_sources():
    # A hidden plural source keeps the previous unit's text.
    view = _placeable_menu_view([_placeable_source([]), _placeable_source(['%s'], visible=False)])

    view._update_placeable_menu_sensitivity()

    assert not view.mnu_next.get_sensitive()
    assert not view.mnu_insert.get_sensitive()


def test_copy_stays_enabled_with_nothing_selected():
    # Copy with nothing selected copies the source (#3963).
    view = UnitView.__new__(UnitView)
    view.mnu_cut = _FakeMenuWidget()
    view.mnu_copy = _FakeMenuWidget()
    view.mnu_paste = _FakeMenuWidget()
    target = _FakeEditableTextbox(focused=True, has_selection=False)
    view._widgets = {'targets': [target], 'sources': []}

    view._update_edit_menu_sensitivity()

    assert view.mnu_copy.get_sensitive()
    assert not view.mnu_cut.get_sensitive()


# _on_target_key_pressed() #


def _view_for_key_press():
    view = UnitView.__new__(UnitView)
    view.unit = object()
    return view


def test_on_target_key_pressed_with_no_eventname_falls_through():
    view = _view_for_key_press()

    assert view._on_target_key_pressed(None, None, '', None) is False


def test_on_target_key_pressed_enter_focuses_the_next_visible_target():
    view = _view_for_key_press()
    focused = []
    view.focus_text_view = lambda tb: focused.append(tb)
    next_textbox = SimpleNamespace(
        get_parent=lambda: SimpleNamespace(props=SimpleNamespace(visible=True))
    )

    result = view._on_target_key_pressed(None, None, 'enter', next_textbox)

    assert result is True
    assert focused == [next_textbox]


def test_on_target_key_pressed_ctrl_enter_changes_the_state_and_moves_on():
    view = _view_for_key_press()
    calls = []
    view.change_state_and_advance = lambda offset: calls.append(offset)

    result = view._on_target_key_pressed(None, 'the-event', 'ctrl-enter', None)

    assert result is True
    assert calls == [1]


def test_on_target_key_pressed_ctrl_shift_enter_changes_the_state_backward():
    view = _view_for_key_press()
    calls = []
    view.change_state_and_advance = lambda offset: calls.append(offset)

    result = view._on_target_key_pressed(None, 'the-event', 'ctrl-shift-enter', None)

    assert result is True
    assert calls == [-1]


def test_on_target_key_pressed_alt_down_schedules_insert_placeable(monkeypatch):
    view = _view_for_key_press()
    scheduled = []
    monkeypatch.setattr('virtaal.views.unitview.GLib.idle_add', lambda func: scheduled.append(func))
    copied = []
    view.insert_placeable = lambda textbox: copied.append(textbox)
    textbox = object()

    result = view._on_target_key_pressed(textbox, None, 'alt-down', None)

    assert result is True
    assert len(scheduled) == 1
    scheduled[0]()  # run the deferred call as GLib would

    assert copied == [textbox]


def test_on_target_key_pressed_alt_down_skips_copy_if_the_unit_changed_first(monkeypatch):
    view = _view_for_key_press()
    scheduled = []
    monkeypatch.setattr('virtaal.views.unitview.GLib.idle_add', lambda func: scheduled.append(func))
    copied = []
    view.copy_original = lambda textbox: copied.append(textbox)

    view._on_target_key_pressed(object(), None, 'alt-down', None)
    view.unit = object()  # a different unit loaded before the idle callback runs
    scheduled[0]()

    assert copied == []


def test_on_target_key_pressed_shift_tab_moves_focus_back():
    view = _view_for_key_press()
    view._focused_target_n = 1
    focused = []
    view.focus_text_view = lambda tb: focused.append(tb)
    view._widgets = {'targets': ['t0', 't1'], 'sources': []}

    result = view._on_target_key_pressed(None, None, 'shift-tab', None)

    assert result is True
    # focused_target_n's setter delegates to focus_text_view(), which
    # (mocked here) is what actually updates _focused_target_n for real.
    assert focused == ['t0']


def test_on_target_key_pressed_shift_tab_does_nothing_at_the_first_target():
    view = _view_for_key_press()
    view._focused_target_n = 0
    focused = []
    view.focus_text_view = lambda tb: focused.append(tb)

    result = view._on_target_key_pressed(None, None, 'shift-tab', None)

    assert result is True
    assert view._focused_target_n == 0
    assert focused == []


def test_on_target_key_pressed_ctrl_tab_focuses_the_language_controller():
    view = _view_for_key_press()
    focused = []
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            lang_controller=SimpleNamespace(
                view=SimpleNamespace(focus=lambda: focused.append(True))
            ),
        )
    )

    result = view._on_target_key_pressed(None, None, 'ctrl-tab', None)

    assert result is True
    assert focused == [True]


def test_on_target_key_pressed_ctrl_shift_tab_focuses_the_mode_controller():
    view = _view_for_key_press()
    focused = []
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            mode_controller=SimpleNamespace(
                view=SimpleNamespace(focus=lambda: focused.append(True))
            ),
        )
    )

    result = view._on_target_key_pressed(None, None, 'ctrl-shift-tab', None)

    assert result is True
    assert focused == [True]


def test_on_target_key_pressed_unrecognized_eventname_falls_through():
    view = _view_for_key_press()

    assert view._on_target_key_pressed(None, None, 'something-else', None) is False


# is_modified() / get_target_n() / set_target_n() #


def test_is_modified_reflects_the_modified_flag():
    view = UnitView.__new__(UnitView)
    view._modified = True

    assert view.is_modified() is True


def test_get_target_n_returns_the_textboxs_text():
    view = UnitView.__new__(UnitView)
    tb = _FakeTextbox()
    tb.get_text = lambda: 'hello'
    view._widgets = {'targets': [tb]}

    assert view.get_target_n(0) == 'hello'


def test_set_target_n_sets_text_without_moving_the_cursor_by_default():
    view = UnitView.__new__(UnitView)
    tb = _FakeTextbox()
    view._widgets = {'targets': [tb]}

    view.set_target_n(0, 'hello')

    assert tb.text == 'hello'


def test_set_target_n_leaves_a_read_only_target_alone():
    # A locked Trados segment.
    view = UnitView.__new__(UnitView)
    tb = _FakeTextbox()
    tb.set_editable(False)
    view._widgets = {'targets': [tb]}

    view.set_target_n(0, 'hello')

    assert tb.text is None


def test_set_target_n_places_the_cursor_when_a_position_is_given():
    view = UnitView.__new__(UnitView)
    buf = Gtk.TextBuffer()
    buf.set_text('hello')
    placed = []
    tb = _FakeTextbox()
    tb.buffer = SimpleNamespace(
        place_cursor=lambda it: placed.append(it.get_offset()),
        get_iter_at_offset=lambda offset: buf.get_iter_at_offset(offset),
    )
    view._widgets = {'targets': [tb]}

    view.set_target_n(0, 'hello', cursor_pos=3)

    assert tb.text == 'hello'
    assert placed == [3]


# insert_placeable() #


class _FakeSource:
    def __init__(self, elems):
        self._elems = elems
        self.selected_elem = None

    def select_first_elem(self):
        if self._elems and self.selected_elem is None:
            self.selected_elem = self._elems[0]


def _insert_placeable_target(source, deferred=False, editable=True):
    inserted, moved = [], []
    textbox = SimpleNamespace(
        get_editable=lambda: editable,
        selector_textbox=source,
        insert_translation=lambda elem: inserted.append(elem) or not deferred,
        move_elem_selection=moved.append,
    )
    return textbox, inserted, moved


def test_insert_placeable_inserts_the_selected_placeable_and_moves_on():
    source = _FakeSource(['first', 'second'])
    source.selected_elem = 'second'
    textbox, inserted, moved = _insert_placeable_target(source)

    UnitView.__new__(UnitView).insert_placeable(textbox)

    assert inserted == ['second']
    assert moved == [1]


def test_insert_placeable_selects_the_first_placeable_when_none_is_selected():
    textbox, inserted, moved = _insert_placeable_target(_FakeSource(['first', 'second']))

    UnitView.__new__(UnitView).insert_placeable(textbox)

    assert inserted == ['first']


def test_insert_placeable_does_nothing_without_placeables():
    # Alt+Down no longer falls back to copying the whole source.
    textbox, inserted, moved = _insert_placeable_target(_FakeSource([]))

    UnitView.__new__(UnitView).insert_placeable(textbox)

    assert inserted == []
    assert moved == []


def test_insert_placeable_keeps_the_selection_while_a_candidate_is_chosen():
    # #962: the source selection moved on as soon as the term list opened.
    source = _FakeSource(['term'])
    textbox, inserted, moved = _insert_placeable_target(source, deferred=True)

    UnitView.__new__(UnitView).insert_placeable(textbox)

    assert inserted == ['term']
    assert moved == []


def test_insert_placeable_leaves_a_read_only_target_alone():
    textbox, inserted, moved = _insert_placeable_target(_FakeSource(['first']), editable=False)

    UnitView.__new__(UnitView).insert_placeable(textbox)

    assert (inserted, moved) == ([], [])


def test_select_first_placeables_skips_hidden_targets():
    view = UnitView.__new__(UnitView)
    visible_source, hidden_source = _FakeSource(['a']), _FakeSource(['b'])

    def parent(visible):
        return SimpleNamespace(props=SimpleNamespace(visible=visible))

    view._widgets = {
        'targets': [
            SimpleNamespace(selector_textbox=visible_source, get_parent=lambda: parent(True)),
            SimpleNamespace(selector_textbox=hidden_source, get_parent=lambda: parent(False)),
        ]
    }

    view.select_first_placeables()

    assert visible_source.selected_elem == 'a'
    assert hidden_source.selected_elem is None


# copy_original() #


def _copy_original_view(source_text, target_lang_code, role='target', editable=True):
    view = UnitView.__new__(UnitView)
    view._get_editing_start_pos = lambda elem: 0
    undo_calls = []
    placeables_controller = SimpleNamespace(
        get_parsers_for_textbox=lambda tb: [],
        apply_parsers=lambda elem, parsers: None,
        non_target_placeables=[],
    )
    main_controller = SimpleNamespace(
        undo_controller=SimpleNamespace(push_current_text=undo_calls.append),
        lang_controller=SimpleNamespace(target_lang=SimpleNamespace(code=target_lang_code)),
        placeables_controller=placeables_controller,
    )
    view.controller = SimpleNamespace(main_controller=main_controller)
    view.unit = SimpleNamespace(rich_source=[StringElem(source_text)])

    source_textbox = SimpleNamespace(selected_elem=None)
    set_calls, refresh_calls = [], []
    textbox = SimpleNamespace(
        get_editable=lambda: editable,
        selector_textbox=source_textbox,
        selector_textboxes=[source_textbox],
        role=role,
        elem=None,
        set_text=lambda tgt: set_calls.append(str(tgt)),
        refresh=lambda: refresh_calls.append(True),
    )
    return view, textbox, undo_calls, set_calls, refresh_calls


def test_copy_original_leaves_a_read_only_target_alone():
    # A locked Trados segment.
    view, textbox, undo_calls, set_calls, refresh_calls = _copy_original_view(
        'Hello world', 'en', editable=False
    )

    assert view.copy_original(textbox) is False
    assert (undo_calls, set_calls, refresh_calls) == ([], [], [])


def test_copy_original_copies_the_source_verbatim_when_punctuation_is_unaffected():
    view, textbox, undo_calls, set_calls, refresh_calls = _copy_original_view('Hello world', 'en')

    view.copy_original(textbox)

    assert set_calls == ['Hello world']
    assert len(undo_calls) == 1
    assert refresh_calls == [True]


def test_copy_original_applies_punctuation_translation_when_it_differs():
    view, textbox, undo_calls, set_calls, refresh_calls = _copy_original_view('Hello: world', 'fr')

    view.copy_original(textbox)

    assert set_calls == ['Hello: world', 'Hello\xa0: world']
    assert len(undo_calls) == 2
    assert refresh_calls == [True]


# do_start_editing() #


def _start_editing_view(focused_unit, focused_target_n, visible=(True, True)):
    view = UnitView.__new__(UnitView)
    view._widgets = {'targets': [_FakeTextbox() for _ in visible]}
    for target, shown in zip(view.targets, visible):
        target.get_parent = lambda shown=shown: SimpleNamespace(
            props=SimpleNamespace(visible=shown)
        )
    view.unit = object()
    view._focused_unit = view.unit if focused_unit == 'same' else focused_unit
    view._focused_target_n = focused_target_n
    focused = []
    view.focus_text_view = lambda textbox: focused.append(view.targets.index(textbox))
    return view, focused


def test_do_start_editing_focuses_the_first_target():
    view, focused = _start_editing_view(None, None)

    view.do_start_editing()

    assert focused == [0]


def test_do_start_editing_on_the_same_unit_stays_in_its_focused_form():
    # Enter in the last unit's last plural form finishes the unit in
    # place and restarts editing on it (#4940).
    view, focused = _start_editing_view('same', 1)

    view.do_start_editing()

    assert focused == [1]


def test_do_start_editing_on_another_unit_focuses_its_first_target():
    view, focused = _start_editing_view(object(), 1)

    view.do_start_editing()

    assert focused == [0]


def test_do_start_editing_focuses_the_first_target_when_the_form_is_hidden():
    # A language with fewer plural forms hides the one that had the focus.
    view, focused = _start_editing_view('same', 1, visible=(True, False))

    view.do_start_editing()

    assert focused == [0]


# load_unit() #


def test_load_unit_does_nothing_when_the_same_unit_is_already_loaded():
    view = UnitView.__new__(UnitView)
    unit = object()
    view.unit = unit
    view._update_editor_gui = lambda: pytest.fail('must not rebuild the editor for the same unit')

    view.load_unit(unit)  # must not raise


# update_languages() / _update_textview_language() #


class _FakePangoContext:
    def __init__(self):
        self.language = None
        self.font_description = None

    def set_language(self, lang):
        self.language = lang

    def set_font_description(self, desc):
        self.font_description = desc


def test_update_languages_applies_fonts_and_languages_to_sources_and_targets():
    view = UnitView.__new__(UnitView)
    pango_ctx_src = _FakePangoContext()
    pango_ctx_tgt = _FakePangoContext()
    src = _FakeTextbox()
    src.get_pango_context = lambda: pango_ctx_src
    tgt = _FakeTextbox()
    tgt.get_pango_context = lambda: pango_ctx_tgt
    view._widgets = {'sources': [src], 'targets': [tgt]}
    emitted = []
    view.emit = lambda signal, *args: emitted.append((signal, args))
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            lang_controller=SimpleNamespace(
                source_lang=SimpleNamespace(code='en'),
                target_lang=SimpleNamespace(code='fr'),
            )
        )
    )

    view.update_languages()

    assert pango_ctx_src.language is not None
    assert pango_ctx_tgt.language is not None
    assert pango_ctx_tgt.font_description is not None
    assert ('textview-language-changed', (src, 'en')) in emitted
    assert ('textview-language-changed', (tgt, 'fr')) in emitted


# _create_workflow_liststore() #


def test_create_workflow_liststore_returns_an_empty_store_without_a_workflow():
    view = UnitView.__new__(UnitView)
    view.controller = SimpleNamespace(current_unit=SimpleNamespace(_workflow=None))

    lst = view._create_workflow_liststore()

    assert len(lst) == 0


# _layout_update_notes() #


def test_layout_update_notes_shows_a_long_translator_comment_in_full():
    view = UnitView.__new__(UnitView)
    label = SimpleNamespace(texts=[])
    label.set_text = label.texts.append
    label.show_all = lambda: None
    label.hide = lambda: None
    view._widgets = {'notes': {'translator': label}}
    long_comment = 'x' * 250
    view.unit = SimpleNamespace(getnotes=lambda origin: long_comment, getlocations=lambda: [])

    view._layout_update_notes('translator')

    assert label.texts == [long_comment]


def test_layout_update_notes_puts_the_translator_comment_below_the_targets_row():
    # The state buttons follow the bottom of the targets' grid row.
    view = UnitView.__new__(UnitView)
    view._widgets = {'notes': {}, 'vbox_middle': Gtk.VBox(), 'vbox_below': Gtk.VBox()}
    view.unit = SimpleNamespace(getnotes=lambda origin: 'Comment', getlocations=lambda: [])

    view._layout_update_notes('translator')

    assert view._widgets['notes']['translator'].get_parent() is view._widgets['vbox_below']
    assert view._widgets['vbox_middle'].get_children() == []


_XLIFF_NOTES = b'''<?xml version="1.0"?>
<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">
<file original="a" source-language="en" datatype="plaintext"><body>
<trans-unit id="1"><source>Title</source><note>Blub</note></trans-unit>
<trans-unit id="2"><source>Save</source>
  <note from="description">Button label</note>
  <note from="translator">Checked</note>
  <note from="programmer">Toolbar</note>
</trans-unit>
</body></file></xliff>'''


def test_programmer_notes_include_xliff_notes_with_no_or_another_origin():
    # #2076: Angular's i18n extraction writes notes like these.
    from translate.storage import xliff

    units = xliff.xlifffile.parsestring(_XLIFF_NOTES).units

    assert _programmer_notes(units[0]) == 'Blub'
    assert _programmer_notes(units[1]) == 'Button label\nToolbar'


def test_programmer_notes_leave_out_po_translator_comments():
    from translate.storage import pypo

    unit = pypo.pofile.parsestring(b'# Checked\n#. Toolbar\nmsgid "Save"\nmsgstr ""\n').units[0]

    assert _programmer_notes(unit) == 'Toolbar'


def test_programmer_notes_keep_notes_of_a_format_without_origins():
    unit = SimpleNamespace(getnotes=lambda origin=None: 'Toolbar')

    assert _programmer_notes(unit) == 'Toolbar'


def test_notes_scroll_once_taller_than_the_line_limit():
    notes = _NotesView()
    window = Gtk.OffscreenWindow()
    window.set_size_request(300, -1)
    window.add(notes)
    notes.set_text('One line.')
    window.show_all()
    _minimum, short = notes.get_preferred_height_for_width(300)
    _minimum, one_line = notes.label.get_preferred_height_for_width(300)
    assert short == one_line  # not padded to the scrollbar's height

    notes.set_text('\n'.join('Line %d.' % i for i in range(20)))
    _minimum, tall = notes.get_preferred_height_for_width(300)
    _minimum, unclipped = notes.label.get_preferred_height_for_width(300)

    assert short < tall < unclipped
    assert tall == notes.max_height()
    line_height = notes.label.create_pango_layout('X').get_pixel_size()[1]
    assert tall % line_height  # a part line shows there is more
    window.destroy()


def test_notes_are_indented_secondary_text():
    notes = _NotesView()

    assert notes.label.get_style_context().has_class('dim-label')
    assert notes.get_margin_start() == _NotesView.INDENT
    assert notes.get_margin_end() == _NotesView.INDENT


# _layout_update_sources() / _layout_update_targets() - unit-is-None branch #


def test_layout_update_sources_hides_extra_boxes_when_no_unit_is_loaded():
    view = UnitView.__new__(UnitView)
    view._create_sources = lambda: None
    src0, src1 = _FakeTextbox(), _FakeTextbox()
    parent0, parent1 = SimpleNamespace(shown=[]), SimpleNamespace(hidden=[])
    parent0.show = lambda: parent0.shown.append(True)
    parent1.hide_all = lambda: parent1.hidden.append(True)
    src0.get_parent = lambda: parent0
    src1.get_parent = lambda: parent1
    view._widgets = {'sources': [src0, src1]}
    view.unit = None

    view._layout_update_sources()

    assert src0.text == ''
    assert parent0.shown == [True]
    assert parent1.hidden == [True]


def test_layout_update_targets_hides_extra_boxes_when_no_unit_is_loaded():
    view = UnitView.__new__(UnitView)
    view._create_targets = lambda: None
    tgt0, tgt1 = _FakeTextbox(), _FakeTextbox()
    parent0, parent1 = SimpleNamespace(shown=[]), SimpleNamespace(hidden=[])
    parent0.show_all = lambda: parent0.shown.append(True)
    parent1.hide_all = lambda: parent1.hidden.append(True)
    tgt0.get_parent = lambda: parent0
    tgt1.get_parent = lambda: parent1
    view._widgets = {'targets': [tgt0, tgt1]}
    view.unit = None

    view._layout_update_targets()

    assert tgt0.text == ''
    assert parent0.shown == [True]
    assert parent1.hidden == [True]


# _layout_update_states() / advance_workflow_state() / update_state() #


def test_layout_update_states_hides_the_state_widget_without_any_state_names():
    view = UnitView.__new__(UnitView)
    widget = SimpleNamespace(hidden=[])
    widget.hide = lambda: widget.hidden.append(True)
    view._widgets = {'state': widget}
    view.controller = SimpleNamespace(get_unit_state_names=lambda: {})
    view.unit = SimpleNamespace(STATE=True)

    view._layout_update_states()

    assert widget.hidden == [True]


def test_layout_update_states_names_the_icon_only_state_buttons():
    # The arrow buttons have no label, so GTK gives them no accessible name
    view = UnitView.__new__(UnitView)
    view._widgets = {'state': None, 'vbox_right': Gtk.VBox()}
    view.controller = SimpleNamespace(get_unit_state_names=lambda: {})
    view.unit = SimpleNamespace(STATE=True)

    view._layout_update_states()

    statenav = view._widgets['state']
    assert statenav.btn_back.get_accessible().get_name() == 'Previous state'
    assert statenav.btn_forward.get_accessible().get_name() == 'Next state'


def test_advance_workflow_state_does_nothing_without_a_stateful_unit():
    view = UnitView.__new__(UnitView)
    view.unit = SimpleNamespace(STATE=False)
    view._widgets = {
        'state': SimpleNamespace(move_state=lambda offset: pytest.fail('must not move state'))
    }

    view.advance_workflow_state(1)  # must not raise


def test_update_state_selects_by_name():
    view = UnitView.__new__(UnitView)
    selected = []
    view._widgets = {'state': SimpleNamespace(select_by_name=selected.append)}

    view.update_state('translated')

    assert selected == ['translated']


# _on_state_changed() #


def test_on_state_changed_updates_workflow_state_and_marks_modified():
    view = UnitView.__new__(UnitView)
    calls = []
    view.controller = SimpleNamespace(
        current_unit=SimpleNamespace(_workflow=True),
        set_current_state=lambda newstate, from_user: calls.append((newstate, from_user)),
    )
    view.modified = lambda: calls.append('modified')

    view._on_state_changed(None, 'reviewed')

    assert calls == [('reviewed', True), 'modified']


def test_on_state_changed_skips_setting_state_without_a_workflow():
    view = UnitView.__new__(UnitView)
    calls = []
    view.controller = SimpleNamespace(current_unit=SimpleNamespace(_workflow=None))
    view.modified = lambda: calls.append('modified')

    view._on_state_changed(None, 'reviewed')

    assert calls == ['modified']


# _on_key_press_event() #


def test_on_key_press_event_resets_must_advance_for_a_non_enter_key():
    view = UnitView.__new__(UnitView)
    view.must_advance = True

    result = view._on_key_press_event(None, SimpleNamespace(keyval=Gdk.KEY_a))

    assert result is False
    assert view.must_advance is False


# _unselectable_states() #

_STATE_NAMES = {
    0: 'Untranslated',
    30: 'Needs work',
    80: 'Needs review',
    100: 'Translated',
    120: 'Reviewed',
}


def _states_view(target, plural=False):
    view = UnitView.__new__(UnitView)
    view.controller = SimpleNamespace(get_unit_state_names=lambda: _STATE_NAMES)
    view.unit = SimpleNamespace(hasplural=lambda: plural, target=target)
    return view


@pytest.mark.parametrize(
    'target, plural, unselectable',
    [
        ('', False, ['Untranslated', 'Translated', 'Reviewed']),
        (None, False, ['Untranslated', 'Translated', 'Reviewed']),
        ('Oop', False, ['Untranslated']),
        (SimpleNamespace(strings=['een', '']), True, ['Untranslated', 'Translated', 'Reviewed']),
        (SimpleNamespace(strings=['een', 'twee']), True, ['Untranslated']),
    ],
)
def test_an_empty_target_cant_be_translated_or_reviewed(target, plural, unselectable):
    # Needs work/Needs review stay available, e.g. XLIFF needs-translation.
    assert _states_view(target, plural)._unselectable_states() == unselectable


def test_typing_updates_which_states_can_be_picked():
    view = _states_view('')
    view.unit.STATE = {0: (0, 30)}
    tb = _FakeTextbox()
    tb.elem = None
    tb.get_text = lambda: 'Oop'
    updates = []
    view._widgets = {'targets': [tb], 'state': SimpleNamespace(set_unselectable=updates.append)}
    view.controller.main_controller = SimpleNamespace(
        lang_controller=SimpleNamespace(get_target_nplurals=lambda: 1)
    )
    view.modified = lambda: None

    view._on_target_changed(None, 0)

    assert updates == [['Untranslated']]


# _on_target_changed() #


def test_on_target_changed_writes_a_plain_string_target_and_marks_modified():
    view = UnitView.__new__(UnitView)
    tb = _FakeTextbox()
    tb.elem = None
    tb.get_text = lambda: 'hello'
    view._widgets = {'targets': [tb]}
    view.unit = SimpleNamespace(STATE={}, hasplural=lambda: False, target=None)
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            lang_controller=SimpleNamespace(get_target_nplurals=lambda: 1)
        )
    )
    modified_calls = []
    view.modified = lambda: modified_calls.append(True)

    view._on_target_changed(None, 0)

    assert view.unit.target == 'hello'
    assert modified_calls == [True]


def test_on_target_changed_raises_for_a_nonzero_index_on_a_non_plural_unit():
    view = UnitView.__new__(UnitView)
    tb = _FakeTextbox()
    tb.elem = None
    tb.get_text = lambda: 'hello'
    view._widgets = {'targets': [None, tb]}
    view.unit = SimpleNamespace(STATE={}, hasplural=lambda: False)
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            lang_controller=SimpleNamespace(get_target_nplurals=lambda: 1)
        )
    )
    view.modified = lambda: None

    with pytest.raises(IndexError):
        view._on_target_changed(None, 1)


def test_on_target_changed_pads_and_writes_a_plural_target():
    view = UnitView.__new__(UnitView)
    tb = _FakeTextbox()
    tb.elem = None
    tb.get_text = lambda: 'two'
    view._widgets = {'targets': [None, tb]}
    view.unit = SimpleNamespace(
        STATE={}, hasplural=lambda: True, target=SimpleNamespace(strings=['one'])
    )
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            lang_controller=SimpleNamespace(get_target_nplurals=lambda: 3)
        )
    )
    modified_calls = []
    view.modified = lambda: modified_calls.append(True)

    view._on_target_changed(None, 1)

    assert view.unit.target == ['one', 'two', '']
    assert modified_calls == [True]


def test_on_target_changed_writes_a_placeable_element_and_marks_modified():
    view = UnitView.__new__(UnitView)
    elem = object()
    tb = _FakeTextbox()
    tb.elem = elem
    view._widgets = {'targets': [tb]}
    view.unit = SimpleNamespace(STATE={}, hasplural=lambda: False, rich_target=[None])
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            lang_controller=SimpleNamespace(get_target_nplurals=lambda: 1)
        )
    )
    modified_calls = []
    view.modified = lambda: modified_calls.append(True)

    view._on_target_changed(None, 0)

    assert view.unit.rich_target == [elem]
    assert modified_calls == [True]


def test_on_target_changed_pads_a_plural_rich_target_before_writing_the_element():
    view = UnitView.__new__(UnitView)
    elem = object()
    tb = _FakeTextbox()
    tb.elem = elem
    view._widgets = {'targets': [None, tb]}
    view.unit = SimpleNamespace(STATE={}, hasplural=lambda: True, rich_target=['one'])
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            lang_controller=SimpleNamespace(get_target_nplurals=lambda: 3)
        )
    )
    modified_calls = []
    view.modified = lambda: modified_calls.append(True)

    view._on_target_changed(None, 1)

    assert view.unit.rich_target == ['one', elem, '']
    assert modified_calls == [True]


# _on_textbox_paste_clipboard() / _on_textbox_focused() / _on_textbox_unfocused() #


def test_on_textbox_paste_clipboard_emits_paste_start_with_offsets():
    view = UnitView.__new__(UnitView)
    buf = Gtk.TextBuffer()
    buf.set_text('hello world')
    buf.place_cursor(buf.get_iter_at_offset(5))
    textbox = SimpleNamespace(buffer=buf, get_text=lambda: 'hello world')
    emitted = []
    view.emit = lambda signal, *args: emitted.append((signal, args))

    view._on_textbox_paste_clipboard(textbox, 2)

    assert emitted == [
        ('paste-start', ('hello world', {'insert_offset': 5, 'selection_offset': 5}, 2))
    ]


def test_on_textbox_focused_recomputes_edit_menu_sensitivity():
    view = UnitView.__new__(UnitView)
    view._widgets = {'targets': [], 'sources': []}
    calls = []
    view._update_edit_menu_sensitivity = lambda: calls.append('focused')

    view._on_textbox_focused(None, None)

    assert calls == ['focused']


def test_on_textbox_unfocused_recomputes_edit_menu_sensitivity():
    view = UnitView.__new__(UnitView)
    calls = []
    view._update_edit_menu_sensitivity = lambda: calls.append('unfocused')

    view._on_textbox_unfocused(None, None)

    assert calls == ['unfocused']


# update_plural_forms() #


def _plural_forms_view(unit):
    view = UnitView.__new__(UnitView)
    view._enabled_signals = set()
    view.unit = unit
    view.laid_out = []
    view._layout_update_targets = lambda: view.laid_out.append(True)
    return view


def test_update_plural_forms_lays_out_a_plural_units_targets_again():
    view = _plural_forms_view(SimpleNamespace(hasplural=lambda: True))

    assert view.update_plural_forms() is True
    assert view.laid_out == [True]


@pytest.mark.parametrize('unit', [None, SimpleNamespace(hasplural=lambda: False)])
def test_update_plural_forms_leaves_other_units_alone(unit):
    view = _plural_forms_view(unit)

    assert view.update_plural_forms() is False
    assert view.laid_out == []


def test_the_targets_end_level_with_the_state_buttons_on_a_one_line_unit():
    # The right-hand column (checks button, state buttons) is taller than
    # a one-line unit, so the grid stretches the middle column.
    builder = Gtk.Builder()
    builder.add_objects_from_file('share/virtaal/virtaal.ui', ['UnitEditor'])
    grid = builder.get_object('tbl_editor')
    grid.get_parent().remove(grid)
    for name, height in (('vbox_sources', 21), ('vbox_targets', 21), ('vbox_right', 70)):
        child = Gtk.Label()
        child.set_size_request(-1, height)
        builder.get_object(name).pack_start(child, False, False, 0)
    window = Gtk.OffscreenWindow()
    window.add(grid)
    window.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()

    def bottom(name):
        alloc = builder.get_object(name).get_allocation()
        return alloc.y + alloc.height

    assert bottom('vbox_targets') == bottom('vbox_right')
    # The space goes above the source: neither stretches, or the source
    # would shrink back as the target grows.
    assert builder.get_object('vbox_sources').get_allocated_height() == 21
    assert builder.get_object('vbox_targets').get_allocated_height() == 21
    assert bottom('vbox_sources') == builder.get_object('vbox_targets').get_allocation().y

    window.destroy()


# Which plural form has the focus #


class _FocusingTextbox:
    """grab_focus() fires focus-in, as GTK does for an unfocused widget."""

    def __init__(self, view):
        self.view = view

        class _Buffer:
            def place_cursor(self, it):
                pass

            def get_iter_at_offset(self, offset):
                return offset

        self.buffer = _Buffer()

    def get_text(self):
        return ''

    def grab_focus(self):
        self.view._on_textbox_focused(self, None)


def _focus_view(monkeypatch):
    view = UnitView.__new__(UnitView)
    targets = [_FocusingTextbox(view) for _ in range(3)]
    view._widgets = {'targets': targets, 'sources': []}
    view._focused_target_n = 0
    view.unit = object()
    emitted = []
    monkeypatch.setattr(view, 'emit', lambda *args: emitted.append(args), raising=False)
    monkeypatch.setattr(view, '_update_edit_menu_sensitivity', lambda: None, raising=False)
    monkeypatch.setattr(view, '_get_editing_start_pos', lambda textbox: 0, raising=False)
    return view, targets, emitted


def test_clicking_another_plural_form_makes_it_the_focused_one(monkeypatch):
    # A click only gives the textbox focus-in; Enter goes through focus_text_view().
    view, targets, emitted = _focus_view(monkeypatch)

    view._on_textbox_focused(targets[2], None)

    assert view.focused_target_n == 2
    assert view._focused_unit is view.unit
    assert emitted == [('target-focused', 2)]


def test_focus_returning_to_the_focused_form_emits_nothing(monkeypatch):
    view, targets, emitted = _focus_view(monkeypatch)

    view._on_textbox_focused(targets[0], None)

    assert emitted == []


def test_focus_text_view_emits_once(monkeypatch):
    view, targets, emitted = _focus_view(monkeypatch)

    view.focus_text_view(targets[1])

    assert view.focused_target_n == 1
    assert emitted == [('target-focused', 1)]


# _on_target_populate_popup(): right-click "Placeables" submenu


class _FakeSourceTextbox:
    unselectables = [StringElem]

    def __init__(self, text):
        self.elem = parse(text, general.parsers)


class _FakeTargetTextbox:
    def __init__(self, source_textbox):
        self.selector_textbox = source_textbox
        self.inserted = []

    def insert_translation(self, elem):
        self.inserted.append(elem)


def _make_popup_view():
    view = UnitView.__new__(UnitView)
    non_target_placeables = [general.UrlPlaceable]
    placeables_controller = type('_PC', (), {'non_target_placeables': non_target_placeables})()
    main_controller = type('_MC', (), {'placeables_controller': placeables_controller})()
    view.controller = type('_C', (), {'main_controller': main_controller})()
    return view


def _submenu_labels(menu):
    for item in menu.get_children():
        if item.get_submenu() is not None:
            return [i.get_label() for i in item.get_submenu().get_children()]
    return None


def test_populate_popup_lists_every_recognised_source_placeable():
    view = _make_popup_view()
    source = _FakeSourceTextbox('Save %s files now')
    target = _FakeTargetTextbox(source)
    menu = Gtk.Menu()

    view._on_target_populate_popup(target, menu)

    assert _submenu_labels(menu) == ['%s']


def test_populate_popup_excludes_non_target_placeables():
    # URLs stay source-only - matches copy_original()'s own filtering.
    view = _make_popup_view()
    source = _FakeSourceTextbox('Save %s files at https://example.com now')
    target = _FakeTargetTextbox(source)
    menu = Gtk.Menu()

    view._on_target_populate_popup(target, menu)

    assert _submenu_labels(menu) == ['%s']


def test_populate_popup_adds_nothing_when_the_source_has_no_placeables():
    view = _make_popup_view()
    source = _FakeSourceTextbox('Just plain text, nothing to offer')
    target = _FakeTargetTextbox(source)
    menu = Gtk.Menu()

    view._on_target_populate_popup(target, menu)

    assert menu.get_children() == []


def test_populate_popup_item_inserts_the_placeable_on_activate():
    view = _make_popup_view()
    source = _FakeSourceTextbox('Save %s files now')
    target = _FakeTargetTextbox(source)
    menu = Gtk.Menu()

    view._on_target_populate_popup(target, menu)
    for item in menu.get_children():
        if item.get_submenu() is not None:
            item.get_submenu().get_children()[0].activate()

    assert len(target.inserted) == 1
    assert str(target.inserted[0]) == '%s'
