#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os
from types import SimpleNamespace

import pytest
from gi.repository import Gdk, Gtk, Pango

from virtaal.common import pan_app
from virtaal.plugins.terminology.models.localfile import localfileview
from virtaal.plugins.terminology.models.localfile.localfileview import (
    FileSelectDialog,
    LocalFileView,
    TermAddDialog,
)
from virtaal.support.multiterm import MissingReaderError
from virtaal.views.widgets.wordatcursor import WordAtCursorSelector


@pytest.fixture(autouse=True)
def _lastdir(monkeypatch):
    # Add's file chooser reads and stores the last folder used.
    monkeypatch.setitem(pan_app.settings.general, 'lastdir', '')


def _fake_view_with_selection(text=None):
    view = LocalFileView.__new__(LocalFileView)
    view._word_selector = WordAtCursorSelector()
    calls = []
    view._on_add_term = lambda *args: calls.append(args)
    textbox = SimpleNamespace(buffer=Gtk.TextBuffer())
    if text is not None:
        textbox.buffer.set_text(text)
        textbox.buffer.select_range(textbox.buffer.get_start_iter(), textbox.buffer.get_end_iter())
    return view, textbox, calls


class _FakeEntry:
    def grab_focus(self):
        pass


class _FakeTopWindow:
    def __init__(self):
        self.presented = False

    def present(self):
        self.presented = True


class _FakeDialog:
    def __init__(self, transient_for=None):
        self.calls = []
        self._transient_for = transient_for

    def set_transient_for(self, window):
        pass

    def get_transient_for(self):
        return self._transient_for

    def show(self):
        self.calls.append('show')

    def present(self):
        self.calls.append('present')

    def run(self):
        return Gtk.ResponseType.CANCEL

    def hide(self):
        pass


def test_run_shows_before_presenting():
    # present() only raises/focuses an already-realized window - on the
    # very first run() it isn't yet, so show() has to come first or the
    # dialog opens without real OS-level keyboard focus on macOS.
    add_dialog = TermAddDialog.__new__(TermAddDialog)
    add_dialog.dialog = _FakeDialog()
    add_dialog.ent_source = _FakeEntry()
    add_dialog.reset = lambda: None
    add_dialog._on_entry_changed = lambda *args: None

    add_dialog.run()

    assert add_dialog.dialog.calls == ['show', 'present']


def test_run_restores_the_parents_focus_on_close(monkeypatch):
    from virtaal.plugins.terminology.models.localfile import localfileview

    monkeypatch.setattr(localfileview.GLib, 'idle_add', lambda func, *args: func(*args))

    add_dialog = TermAddDialog.__new__(TermAddDialog)
    top_window = _FakeTopWindow()
    add_dialog.dialog = _FakeDialog(transient_for=top_window)
    add_dialog.ent_source = _FakeEntry()
    add_dialog.reset = lambda: None
    add_dialog._on_entry_changed = lambda *args: None

    add_dialog.run()

    assert top_window.presented


def test_run_sets_the_transient_parent_when_given_a_real_widget():
    add_dialog = TermAddDialog.__new__(TermAddDialog)
    add_dialog.dialog = _FakeDialog()
    calls = []
    add_dialog.dialog.set_transient_for = calls.append
    add_dialog.ent_source = _FakeEntry()
    add_dialog.reset = lambda: None
    add_dialog._on_entry_changed = lambda *args: None
    window = Gtk.Window()

    add_dialog.run(parent=window)

    assert calls == [window]


def test_run_adds_the_term_when_the_dialog_is_accepted():
    add_dialog = TermAddDialog.__new__(TermAddDialog)
    dialog = _FakeDialog()
    dialog.run = lambda: Gtk.ResponseType.OK
    add_dialog.dialog = dialog
    add_dialog.ent_source = SimpleNamespace(get_text=lambda: 'cat', grab_focus=lambda: None)
    add_dialog.ent_target = SimpleNamespace(get_text=lambda: 'kat')
    add_dialog.reset = lambda: None
    add_dialog._on_entry_changed = lambda *args: None
    added = []
    add_dialog.add_term_unit = lambda source, target: added.append((source, target))

    add_dialog.run()

    assert added == [('cat', 'kat')]


def test_init_wires_entry_changed_signals_to_on_entry_changed(monkeypatch):
    # Real Gtk.Builder construction (like FileSelectDialog's own
    # construction tests) - __init__/_get_widgets() themselves are
    # otherwise pure widget-wiring boilerplate not worth faking.
    calls = []
    monkeypatch.setattr(TermAddDialog, '_on_entry_changed', lambda self, entry: calls.append(entry))
    model = SimpleNamespace(
        controller=SimpleNamespace(
            main_controller=SimpleNamespace(lang_controller=None, unit_controller=None)
        )
    )

    dialog = TermAddDialog(model=model)

    assert dialog.cmb_termfile.get_model() is dialog.lst_termfiles

    dialog.ent_source.emit('changed')
    dialog.ent_target.emit('changed')

    assert len(calls) == 2


def test_termfile_combo_ellipsizes_long_paths():
    model = SimpleNamespace(
        controller=SimpleNamespace(
            main_controller=SimpleNamespace(lang_controller=None, unit_controller=None)
        )
    )
    dialog = TermAddDialog(model=model)
    path = '/very/long/directory/' * 10 + 'terminology.po'

    # Only GtkComboBoxText's own cell, which actually shows the text.
    cells = dialog.cmb_termfile.get_cells()
    assert len(cells) == 1
    assert cells[0].props.ellipsize == Pango.EllipsizeMode.MIDDLE

    dialog.lst_termfiles.append([path])
    dialog.cmb_termfile.set_active(0)

    assert dialog.cmb_termfile.get_tooltip_text() == path

    # The dialog must not have to be as wide as the full path: compare
    # with an unellipsized combo showing the same path.
    plain = Gtk.ComboBoxText()
    plain.append_text(path)
    plain.set_active(0)
    window = Gtk.Window()
    window.add(plain)
    plain.show()
    try:
        _minimum, natural = dialog.cmb_termfile.get_preferred_width()
        plain_minimum, _natural = plain.get_preferred_width()
        assert natural < plain_minimum / 2
    finally:
        window.destroy()
        dialog.dialog.destroy()


def test_populate_popup_does_nothing_without_a_selection():
    view, textbox, calls = _fake_view_with_selection()
    menu = Gtk.Menu()

    view._on_populate_popup(textbox, menu)

    assert menu.get_children() == []


def test_populate_popup_uses_the_word_under_the_cursor_when_nothing_is_selected():
    # A plain right-click (nothing dragged out first) shouldn't
    # require selecting a word first - same as the Look-up plugin.
    view = LocalFileView.__new__(LocalFileView)
    view._word_selector = WordAtCursorSelector()
    calls = []
    view._on_add_term = lambda *args: calls.append(args)
    textbox = SimpleNamespace(buffer=Gtk.TextBuffer())
    textbox.buffer.set_text('a widget here')
    textbox.buffer.place_cursor(textbox.buffer.get_iter_at_offset(4))  # inside "widget"
    menu = Gtk.Menu()

    view._on_populate_popup(textbox, menu)

    items = menu.get_children()
    assert items[1].get_label() == 'Add Term "widget"…'


def test_populate_popup_adds_add_term_for_a_selection():
    view, textbox, calls = _fake_view_with_selection('widget')
    menu = Gtk.Menu()

    view._on_populate_popup(textbox, menu)

    items = menu.get_children()
    assert len(items) == 2
    assert isinstance(items[0], Gtk.SeparatorMenuItem)
    assert items[1].get_label() == 'Add Term "widget"…'

    items[1].activate()
    assert calls


def test_populate_popup_ellipsizes_a_long_selection():
    view, textbox, calls = _fake_view_with_selection('a' * 60)
    menu = Gtk.Menu()

    view._on_populate_popup(textbox, menu)

    item = menu.get_children()[1]
    assert item.get_label() == 'Add Term "%s"…' % ('a' * 60)
    label_widget = item.get_child()
    assert label_widget.get_ellipsize() == Pango.EllipsizeMode.MIDDLE
    assert label_widget.get_max_width_chars() == 40


def test_treeview_scrolled_window_is_not_focusable(monkeypatch):
    # The .ui file marks it focusable, which swallows Tab/Down meant
    # for the treeview inside it (same issue as prefsview.py's
    # plugin/placeables lists and weblookup.py's URL list).
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)

    dialog = FileSelectDialog(model=SimpleNamespace(controller=None, config={'files': []}))

    assert not dialog.tvw_termfiles.get_parent().get_can_focus()


def test_a_long_path_leaves_the_extendable_column_in_view(
    monkeypatch, tmp_path, destroy_new_windows
):
    # #5379: the File column asked for the whole path, pushing
    # Extendable past the dialog's right edge.
    from virtaal.views import baseview

    monkeypatch.setattr(baseview, '_builders', {})
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    deep = tmp_path.joinpath(*['a-rather-long-folder-name'] * 6)
    deep.mkdir(parents=True)
    glossary = deep / 'glossary.po'
    glossary.write_text('')
    model = SimpleNamespace(
        controller=None, config={'files': [str(glossary)], 'extendfile': str(glossary)}
    )
    dialog = FileSelectDialog(model=model)
    dialog.dialog.show_all()
    for _ in range(200):
        Gtk.main_iteration_do(False)

    hadjustment = dialog.tvw_termfiles.get_parent().get_hadjustment()
    assert hadjustment.get_upper() <= hadjustment.get_page_size()


class _FakeAddChooser:
    def __init__(self, response, filenames=()):
        self._response = response
        self._filenames = filenames
        self.folders = []

    def set_current_folder(self, folder):
        self.folders.append(folder)

    def run(self):
        return self._response

    def hide(self):
        pass

    def get_filenames(self):
        return self._filenames


def test_the_add_files_chooser_filters_by_extension_only():
    # A mime type filter makes Windows use GTK's own dialog (#4712).
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    dialog.dialog = None

    dialog._init_add_chooser()

    filters = dialog.add_chooser.list_filters()
    names = [f.get_name() for f in filters]
    assert names[0] == 'All Supported Files'
    assert names[-1] == 'All Files'
    rules = [rule for f in filters for rule in f.to_gvariant().unpack()[1]]
    assert rules
    assert {kind for kind, _pattern in rules} == {0}  # globs, no mime types
    assert dialog.add_chooser.get_select_multiple()


def test_the_add_files_chooser_sorts_a_file_type_name_with_a_ring(
    monkeypatch, c_collation, strxfrm_fails_on_aring
):
    formats = [('Zulu', ['zu'], []), ('Åland', ['ax'], []), ('Afrikaans', ['af'], [])]
    monkeypatch.setattr(localfileview.store_factory, 'supported_files', lambda: formats)
    monkeypatch.setattr(localfileview, 'TERMINOLOGY_FORMATS', [])
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    dialog.dialog = None

    dialog._init_add_chooser()

    names = [f.get_name() for f in dialog.add_chooser.list_filters()]
    assert names[1:4] == ['Afrikaans', 'Åland', 'Zulu']


def test_add_file_clicked_adds_the_file_on_accept(monkeypatch, tmp_path):
    # GtkFileChooserNative returns ACCEPT on a real accept, never OK -
    # comparing against OK meant a real pick silently did nothing.
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    picked = tmp_path / 'terms.po'
    picked.write_text('')
    config = {'files': []}
    fake_controller = SimpleNamespace(main_controller=SimpleNamespace(view=None))
    model = SimpleNamespace(
        controller=fake_controller, config=config, save_config=lambda: None, load_files=lambda: None
    )
    dialog = FileSelectDialog(model=model)
    dialog.add_chooser = _FakeAddChooser(Gtk.ResponseType.ACCEPT, filenames=[str(picked)])

    dialog._on_add_file_clicked(None)

    assert str(picked) in config['files']


def test_add_file_clicked_shows_an_error_for_a_file_that_no_longer_exists(monkeypatch):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    config = {'files': []}
    errors = []
    fake_controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(
                show_error_dialog=lambda title, message, parent=None: errors.append(
                    (title, message, parent)
                )
            )
        )
    )
    model = SimpleNamespace(
        controller=fake_controller, config=config, save_config=lambda: None, load_files=lambda: None
    )
    dialog = FileSelectDialog(model=model)
    dialog.add_chooser = _FakeAddChooser(Gtk.ResponseType.ACCEPT, filenames=['/no/such/file.po'])

    dialog._on_add_file_clicked(None)

    assert config['files'] == []
    assert len(errors) == 1
    assert 'not a usable file' in errors[0][1]
    # On the main window, the dialog can be raised over it.
    assert errors[0][2] is dialog.dialog


def test_add_file_clicked_skips_a_filename_already_in_the_list(monkeypatch, tmp_path):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    picked = tmp_path / 'terms.po'
    picked.write_text('')
    config = {'files': [str(picked)]}
    model = SimpleNamespace(
        controller=SimpleNamespace(main_controller=SimpleNamespace(view=None)),
        config=config,
        save_config=lambda: None,
        load_files=lambda: None,
    )
    dialog = FileSelectDialog(model=model)
    dialog.add_chooser = _FakeAddChooser(Gtk.ResponseType.ACCEPT, filenames=[str(picked)])

    dialog._on_add_file_clicked(None)

    assert config['files'] == [str(picked)]  # not duplicated


def _add_file_dialog(monkeypatch, response, filenames=(), view=None):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    monkeypatch.setattr(localfileview.GLib, 'idle_add', lambda func, *args: None)
    model = SimpleNamespace(
        controller=SimpleNamespace(main_controller=SimpleNamespace(view=view)),
        config={'files': []},
        save_config=lambda: None,
        load_files=lambda: None,
    )
    dialog = FileSelectDialog(model=model)
    dialog.add_chooser = _FakeAddChooser(response, filenames=filenames)
    return dialog


def test_add_file_clicked_starts_in_the_last_folder_used(monkeypatch, tmp_path):
    # As File > Open and File > Import into Translation Memory do.
    monkeypatch.setitem(pan_app.settings.general, 'lastdir', str(tmp_path))
    dialog = _add_file_dialog(monkeypatch, Gtk.ResponseType.CANCEL)

    dialog._on_add_file_clicked(None)

    assert dialog.add_chooser.folders == [str(tmp_path)]
    assert pan_app.settings.general['lastdir'] == str(tmp_path)


def test_add_file_clicked_leaves_the_folder_alone_when_the_last_one_is_gone(monkeypatch, tmp_path):
    monkeypatch.setitem(pan_app.settings.general, 'lastdir', str(tmp_path / 'gone'))
    dialog = _add_file_dialog(monkeypatch, Gtk.ResponseType.CANCEL)

    dialog._on_add_file_clicked(None)

    assert dialog.add_chooser.folders == []


def test_add_file_clicked_remembers_the_folder_of_the_file_picked(monkeypatch, tmp_path):
    picked = tmp_path / 'terms.po'
    picked.write_text('')
    dialog = _add_file_dialog(monkeypatch, Gtk.ResponseType.ACCEPT, filenames=[str(picked)])

    dialog._on_add_file_clicked(None)

    assert pan_app.settings.general['lastdir'] == str(tmp_path)


def test_add_file_clicked_hands_the_focus_back_after_the_error(monkeypatch):
    events = []
    view = SimpleNamespace(
        show_error_dialog=lambda **kwargs: events.append(('error', kwargs['parent']))
    )
    dialog = _add_file_dialog(
        monkeypatch, Gtk.ResponseType.ACCEPT, filenames=['/no/such/file.po'], view=view
    )
    dialog.dialog = _FakeTopWindow()
    monkeypatch.setattr(
        localfileview.GLib, 'idle_add', lambda func, *args: events.append(('idle', func))
    )

    dialog._on_add_file_clicked(None)

    # Queued before it, the error dialog's main loop would run the
    # present() and the error would lose the focus (macOS).
    assert events == [('error', dialog.dialog), ('idle', dialog.dialog.present)]


def test_add_file_clicked_shows_one_error_for_every_file_it_cant_add(monkeypatch):
    errors = []
    view = SimpleNamespace(show_error_dialog=lambda **kwargs: errors.append(kwargs['message']))
    dialog = _add_file_dialog(
        monkeypatch,
        Gtk.ResponseType.ACCEPT,
        filenames=['/no/such/a.po', '/no/such/b.po'],
        view=view,
    )

    dialog._on_add_file_clicked(None)

    assert len(errors) == 1
    assert '/no/such/a.po' in errors[0]
    assert '/no/such/b.po' in errors[0]


def test_add_file_clicked_restores_the_parents_focus_regardless_of_response(monkeypatch):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    calls = []
    monkeypatch.setattr(
        localfileview.GLib, 'idle_add', lambda func, *args: calls.append((func, args))
    )
    dialog = FileSelectDialog(model=SimpleNamespace(controller=None, config={'files': []}))
    dialog.add_chooser = _FakeAddChooser(Gtk.ResponseType.CANCEL)

    dialog._on_add_file_clicked(None)

    assert len(calls) == 1


# LocalFileView.destroy() #


def test_destroy_disconnects_signals_and_removes_menu_items():
    view = LocalFileView.__new__(LocalFileView)
    disconnected = []
    view._signal_tracker = SimpleNamespace(disconnect_all=lambda: disconnected.append(True))
    removed = []
    view.menu = SimpleNamespace(remove=removed.append)
    view.mainview = SimpleNamespace(
        sync_menubar=lambda: removed.append('sync'), remove_accel_group=removed.append
    )
    view.mnu_select_files = Gtk.MenuItem()
    view.mnu_add_term = Gtk.MenuItem()
    view._accel_group = Gtk.AccelGroup()
    items = [view.mnu_select_files, view.mnu_add_term]

    view.destroy()

    assert disconnected == [True]
    assert removed == [view._accel_group, *items, 'sync']


_ADD_TERM = '<Virtaal>/Terminology/Add Term'


def _wired_view(window, menu, opened):
    """A LocalFileView with Add Term wired up as __init__ does it."""
    view = LocalFileView.__new__(LocalFileView)
    view._on_add_term = lambda *args: opened.append(True)
    view._signal_tracker = SimpleNamespace(disconnect_all=lambda: None)
    view.menu = menu
    view.mainview = SimpleNamespace(
        sync_menubar=lambda: None,
        add_accel_group=window.add_accel_group,
        remove_accel_group=window.remove_accel_group,
    )
    view.mnu_select_files = Gtk.MenuItem(label='Terminology Files…')
    view.mnu_add_term = Gtk.MenuItem(label='Add Term…')
    menu.append(view.mnu_select_files)
    menu.append(view.mnu_add_term)
    Gtk.AccelMap.add_entry(_ADD_TERM, Gdk.KEY_t, Gdk.ModifierType.CONTROL_MASK)
    view.mnu_add_term.set_accel_path(_ADD_TERM)
    view._accel_group = Gtk.AccelGroup()
    view._accel_group.connect_by_path(_ADD_TERM, view._on_add_term)
    window.add_accel_group(view._accel_group)
    return view


def _ctrl_t(window):
    return Gtk.accel_groups_activate(window, Gdk.KEY_t, Gdk.ModifierType.CONTROL_MASK)


def test_destroy_stops_ctrl_t_opening_add_term():
    # It opened the turned-off source's Add Term (#4890), also with all of
    # Terminology turned off.
    window = Gtk.Window()
    try:
        menu = Gtk.Menu()
        menu.set_accel_group(Gtk.AccelGroup())
        window.add_accel_group(menu.get_accel_group())
        opened = []
        view = _wired_view(window, menu, opened)

        view.destroy()

        _ctrl_t(window)
        assert opened == []
        assert menu.get_children() == []

        # Turned on again: Ctrl+T opens Add Term once.
        _wired_view(window, menu, opened)

        _ctrl_t(window)
        assert opened == [True]
    finally:
        window.destroy()


# LocalFileView.addterm / .fileselect properties #


def test_addterm_property_lazily_constructs_and_caches(monkeypatch):
    created = []

    class _FakeAddDialog:
        def __init__(self, model):
            created.append(model)

    monkeypatch.setattr(localfileview, 'TermAddDialog', _FakeAddDialog)
    view = LocalFileView.__new__(LocalFileView)
    view.term_model = 'model'
    view._addterm = None

    first = view.addterm
    second = view.addterm

    assert isinstance(first, _FakeAddDialog)
    assert first is second
    assert created == ['model']


def test_fileselect_property_lazily_constructs_and_caches(monkeypatch):
    created = []

    class _FakeFileSelect:
        def __init__(self, model):
            created.append(model)

    monkeypatch.setattr(localfileview, 'FileSelectDialog', _FakeFileSelect)
    view = LocalFileView.__new__(LocalFileView)
    view.term_model = 'model'
    view._fileselect = None

    first = view.fileselect
    second = view.fileselect

    assert isinstance(first, _FakeFileSelect)
    assert first is second
    assert created == ['model']


# LocalFileView's trivial event-handler delegators #


def test_on_add_term_runs_the_addterm_dialog():
    view = LocalFileView.__new__(LocalFileView)
    calls = []
    view._addterm = SimpleNamespace(run=lambda parent: calls.append(parent))
    view.mainview = SimpleNamespace(main_window='main-window')

    view._on_add_term()

    assert calls == ['main-window']


def test_on_select_term_files_runs_the_fileselect_dialog():
    view = LocalFileView.__new__(LocalFileView)
    calls = []
    view._fileselect = SimpleNamespace(run=lambda parent: calls.append(parent))
    view.mainview = SimpleNamespace(main_window='main-window')

    view._on_select_term_files(None)

    assert calls == ['main-window']


def test_populate_popup_does_nothing_for_a_whitespace_only_selection():
    # buf.get_text().strip() can turn a real, non-empty GTK selection
    # into an empty string - a second, later guard from the one
    # covered by test_populate_popup_does_nothing_without_a_selection.
    view, textbox, calls = _fake_view_with_selection('   ')
    menu = Gtk.Menu()

    view._on_populate_popup(textbox, menu)

    assert menu.get_children() == []


# FileSelectDialog._init_treeview()'s extend-file selection logic #


def test_init_treeview_lists_configured_files_and_marks_the_extend_file(monkeypatch):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    model = SimpleNamespace(
        controller=None, config={'files': ['a.po', 'b.po'], 'extendfile': 'b.po'}
    )

    dialog = FileSelectDialog(model=model)

    assert [(row[0], row[1]) for row in dialog.lst_files] == [('a.po', False), ('b.po', True)]


def test_init_treeview_defaults_to_the_first_file_when_none_is_marked_to_extend(monkeypatch):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    saved = []
    model = SimpleNamespace(
        controller=None,
        config={'files': ['a.po', 'b.po'], 'extendfile': ''},
        save_config=lambda: saved.append(True),
    )

    dialog = FileSelectDialog(model=model)

    assert [(row[0], row[1]) for row in dialog.lst_files] == [('a.po', True), ('b.po', False)]
    assert model.config['extendfile'] == 'a.po'
    assert saved == [True]


# FileSelectDialog.clear_selection() / run() #


def test_clear_selection_unselects_all_rows():
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    unselected = []
    dialog.tvw_termfiles = SimpleNamespace(
        get_selection=lambda: SimpleNamespace(unselect_all=lambda: unselected.append(True))
    )

    dialog.clear_selection()

    assert unselected == [True]


class _FakeFileSelectGtkDialog:
    def __init__(self, transient_for=None):
        self.calls = []
        self._transient_for = transient_for

    def set_transient_for(self, window):
        self.calls.append(('set_transient_for', window))

    def get_transient_for(self):
        return self._transient_for

    def show_all(self):
        self.calls.append('show_all')

    def show(self):
        self.calls.append('show')

    def present(self):
        self.calls.append('present')

    def run(self):
        self.calls.append('run')
        return Gtk.ResponseType.CANCEL

    def hide(self):
        self.calls.append('hide')


def test_run_shows_the_dialog_and_clears_selection():
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    dialog.dialog = _FakeFileSelectGtkDialog()
    cleared = []
    dialog.clear_selection = lambda: cleared.append(True)

    dialog.run()

    assert cleared == [True]
    assert dialog.dialog.calls == ['show_all', 'show', 'present', 'run', 'hide']


def test_file_select_dialog_run_sets_the_transient_parent_when_given_a_real_widget():
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    dialog.dialog = _FakeFileSelectGtkDialog()
    dialog.clear_selection = lambda: None
    window = Gtk.Window()

    dialog.run(parent=window)

    assert ('set_transient_for', window) in dialog.dialog.calls


def test_file_select_dialog_run_restores_the_parents_focus_on_close(monkeypatch):
    idle_calls = []
    monkeypatch.setattr(
        localfileview.GLib, 'idle_add', lambda func, *args: idle_calls.append((func, args))
    )
    top_window = _FakeTopWindow()
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    dialog.dialog = _FakeFileSelectGtkDialog(transient_for=top_window)
    dialog.clear_selection = lambda: None

    dialog.run()

    assert idle_calls == [(top_window.present, ())]


# FileSelectDialog's remaining event handlers - real Gtk.ListStore/TreeView #


def _dialog_with_files(files, extendfile=''):
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    dialog.lst_files = Gtk.ListStore(str, bool)
    for f in files:
        dialog.lst_files.append([f, f == extendfile])
    dialog.tvw_termfiles = Gtk.TreeView(model=dialog.lst_files)
    dialog.btn_open_termfile = Gtk.Button()
    dialog.btn_remove_file = Gtk.Button()
    return dialog


def test_on_remove_file_clicked_does_nothing_without_a_selection():
    dialog = _dialog_with_files(['a.po'])
    dialog.term_model = SimpleNamespace(config={'files': ['a.po']})

    dialog._on_remove_file_clicked(None)

    assert dialog.term_model.config['files'] == ['a.po']


def test_on_remove_file_clicked_removes_the_selected_non_extend_file():
    dialog = _dialog_with_files(['a.po', 'b.po'], extendfile='a.po')
    saved = []
    dialog.term_model = SimpleNamespace(
        config={'files': ['a.po', 'b.po'], 'extendfile': 'a.po'},
        save_config=lambda: saved.append(True),
        load_files=lambda: None,
    )
    dialog.tvw_termfiles.get_selection().select_path(Gtk.TreePath(1))  # b.po

    dialog._on_remove_file_clicked(None)

    assert dialog.term_model.config['files'] == ['a.po']
    assert saved == [True]
    assert [row[0] for row in dialog.lst_files] == ['a.po']


def test_on_remove_file_clicked_picks_a_new_extend_file_when_removing_the_current_one():
    dialog = _dialog_with_files(['a.po', 'b.po'], extendfile='a.po')
    dialog.term_model = SimpleNamespace(
        config={'files': ['a.po', 'b.po'], 'extendfile': 'a.po'},
        save_config=lambda: None,
        load_files=lambda: None,
    )
    dialog.tvw_termfiles.get_selection().select_path(Gtk.TreePath(0))  # a.po, the extend file

    dialog._on_remove_file_clicked(None)

    assert dialog.term_model.config['extendfile'] == 'b.po'
    assert [(row[0], row[1]) for row in dialog.lst_files] == [('b.po', True)]


def test_on_open_termfile_clicked_does_nothing_without_a_selection():
    dialog = _dialog_with_files(['a.po'])
    dialog.term_model = SimpleNamespace(
        controller=SimpleNamespace(
            main_controller=SimpleNamespace(
                open_file=lambda f: pytest.fail('must not open without a selection')
            )
        )
    )

    dialog._on_open_termfile_clicked(None)


def test_on_open_termfile_clicked_opens_the_selected_file():
    dialog = _dialog_with_files(['a.po', 'b.po'])
    opened = []
    dialog.term_model = SimpleNamespace(
        controller=SimpleNamespace(main_controller=SimpleNamespace(open_file=opened.append))
    )
    dialog.tvw_termfiles.get_selection().select_path(Gtk.TreePath(1))

    dialog._on_open_termfile_clicked(None)

    assert opened == ['b.po']


def test_on_selection_changed_disables_buttons_without_a_selection():
    dialog = _dialog_with_files(['a.po'])

    dialog._on_selection_changed(dialog.tvw_termfiles.get_selection())

    assert dialog.btn_open_termfile.get_sensitive() is False
    assert dialog.btn_remove_file.get_sensitive() is False


def test_on_selection_changed_enables_buttons_with_a_selection():
    dialog = _dialog_with_files(['a.po'])
    dialog.tvw_termfiles.get_selection().select_path(Gtk.TreePath(0))

    dialog._on_selection_changed(dialog.tvw_termfiles.get_selection())

    assert dialog.btn_open_termfile.get_sensitive() is True
    assert dialog.btn_remove_file.get_sensitive() is True


def test_on_toggle_marks_only_the_toggled_row_as_the_extend_file():
    dialog = _dialog_with_files(['a.po', 'b.po'], extendfile='a.po')
    saved = []
    dialog.term_model = SimpleNamespace(
        config={'extendfile': 'a.po'}, save_config=lambda: saved.append(True)
    )

    dialog._on_toggle(None, '1')  # toggle b.po

    assert [(row[0], row[1]) for row in dialog.lst_files] == [('a.po', False), ('b.po', True)]
    assert dialog.term_model.config['extendfile'] == 'b.po'
    assert saved == [True]


MILI = os.path.join('devsupport', 'testfiles', 'trados', 'kaur2k-termconv', 'mili_1.xml')


def test_on_toggle_refuses_a_read_only_termbase():
    dialog = _dialog_with_files([MILI, 'b.po'], extendfile='b.po')
    dialog.term_model = SimpleNamespace(
        config={'extendfile': 'b.po'}, save_config=lambda: pytest.fail('nothing to save')
    )

    dialog._on_toggle(None, '0')

    assert [row[1] for row in dialog.lst_files] == [False, True]
    assert dialog.term_model.config['extendfile'] == 'b.po'


def test_a_read_only_termbase_has_no_extendable_button():
    dialog = _dialog_with_files([MILI, 'b.po'])
    cell = Gtk.CellRendererToggle()

    states = []
    for row in dialog.lst_files:
        dialog._extendable_cell_data(None, cell, dialog.lst_files, row.iter)
        states.append((cell.props.activatable, cell.props.visible))

    assert states == [(False, False), (True, True)]


class _Tooltip:
    text = None

    def set_text(self, text):
        self.text = text


def _query_tooltip(dialog, row, hit=True, column='extendable', keyboard=False):
    dialog.col_extendable = Gtk.TreeViewColumn()
    columns = {'file': Gtk.TreeViewColumn(), 'extendable': dialog.col_extendable}
    cells = []
    treeview = SimpleNamespace(
        get_tooltip_context=lambda x, y, keyboard: (
            hit,
            x,
            y,
            dialog.lst_files,
            row.path,
            row.iter,
        ),
        get_path_at_pos=lambda x, y: (row.path, columns[column], 0, 0),
        set_tooltip_cell=lambda tooltip, path, col, cell: cells.append(
            (path.to_string(), col is dialog.col_extendable)
        ),
    )
    tooltip = _Tooltip()
    shown = dialog._on_query_tooltip(treeview, 5, 5, keyboard, tooltip)
    return shown, tooltip.text, cells


def test_a_read_only_termbase_says_why_it_cant_be_extended():
    dialog = _dialog_with_files([MILI, 'b.po'])

    for keyboard in (False, True):
        assert _query_tooltip(dialog, dialog.lst_files[0], keyboard=keyboard) == (
            True,
            "This glossary can't be changed",
            [('0', True)],
        )


def test_the_reason_shows_only_over_the_extendable_button():
    dialog = _dialog_with_files([MILI, 'b.po'])

    assert _query_tooltip(dialog, dialog.lst_files[0], column='file') == (False, None, [])


def test_a_writable_termbase_or_no_row_has_no_tooltip():
    dialog = _dialog_with_files([MILI, 'b.po'])

    assert _query_tooltip(dialog, dialog.lst_files[1]) == (False, None, [])
    assert _query_tooltip(dialog, dialog.lst_files[0], hit=False) == (False, None, [])


def test_init_treeview_replaces_an_extend_file_that_cant_be_saved_to(monkeypatch):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    model = SimpleNamespace(
        controller=None,
        config={'files': [MILI, 'b.po'], 'extendfile': MILI},
        save_config=lambda: None,
    )

    dialog = FileSelectDialog(model=model)

    assert [row[1] for row in dialog.lst_files] == [False, True]
    assert model.config['extendfile'] == 'b.po'


def test_init_treeview_defaults_to_the_first_file_add_term_can_save_to(monkeypatch):
    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    model = SimpleNamespace(
        controller=None,
        config={'files': [MILI, 'b.po'], 'extendfile': ''},
        save_config=lambda: None,
    )

    dialog = FileSelectDialog(model=model)

    assert [row[1] for row in dialog.lst_files] == [False, True]
    assert model.config['extendfile'] == 'b.po'


# TermAddDialog.add_term_unit() #


def _add_term_dialog(comment_text='', adds=True):
    dialog = TermAddDialog.__new__(TermAddDialog)
    dialog.cmb_termfile = SimpleNamespace(get_active_text=lambda: 'terms.po')
    buff = Gtk.TextBuffer()
    buff.set_text(comment_text)
    dialog.txt_comment = SimpleNamespace(get_buffer=lambda: buff)
    store = object()
    added = []
    rescanned = []

    def add_term(*args):
        added.append(args)
        return object() if adds else None

    dialog.term_model = SimpleNamespace(
        get_store_for_filename=lambda f: store,
        add_term=add_term,
        controller=SimpleNamespace(rescan_current_unit=lambda: rescanned.append(True)),
    )
    return dialog, store, added, rescanned


def test_add_term_unit_does_nothing_without_a_target_store():
    dialog = _add_term_dialog()[0]
    dialog.term_model = SimpleNamespace(get_store_for_filename=lambda f: None)

    dialog.add_term_unit('cat', 'kat')  # must not raise


def test_add_term_unit_stays_open_without_a_termbase_to_save_to():
    dialog = _add_term_dialog()[0]
    dialog.cmb_termfile = SimpleNamespace(get_active_text=lambda: None)
    dialog.term_model = SimpleNamespace(get_store_for_filename=lambda f: pytest.fail('no file'))

    assert dialog.add_term_unit('cat', 'kat') is False


def test_add_is_greyed_without_a_termbase_to_save_to():
    dialog = _entry_changed_dialog(termfiles=())

    dialog._on_entry_changed(None)

    assert dialog.btn_add_term.get_sensitive() is False


def test_add_term_unit_adds_the_term_with_its_comment_and_rescans():
    dialog, store, added, rescanned = _add_term_dialog('a helpful comment')

    dialog.add_term_unit('cat', 'kat')

    assert added == [(store, 'cat', 'kat', 'a helpful comment')]
    assert rescanned == [True]


def test_add_term_unit_does_not_rescan_when_nothing_was_added():
    dialog, _store, _added, rescanned = _add_term_dialog(adds=False)

    dialog.add_term_unit('cat', 'kat')

    assert rescanned == []


# TermAddDialog._on_entry_changed() #


def _entry_changed_dialog(
    duplicates=None, same_src_units=None, source='cat', target='kat', termfiles=('terms.po',)
):
    dialog = TermAddDialog.__new__(TermAddDialog)
    dialog.lst_termfiles = Gtk.ListStore(str)
    for termfile in termfiles:
        dialog.lst_termfiles.append([termfile])
    dialog.btn_add_term = Gtk.Button()
    dialog.eb_add_term_errors = Gtk.EventBox()
    dialog.lbl_add_term_errors = Gtk.Label()
    dialog.ent_source = SimpleNamespace(get_text=lambda: source)
    dialog.ent_target = SimpleNamespace(get_text=lambda: target)
    dialog.term_model = SimpleNamespace(
        get_duplicates=lambda src, tgt: duplicates or [],
        get_units_with_source=lambda src: same_src_units or [],
    )
    return dialog


@pytest.mark.parametrize('source', ['', ' \t', '\n'])
def test_on_entry_changed_disables_add_for_a_blank_source(source):
    # #4334: an empty source was saved as a second PO header, and a blank
    # one showed the header as an existing translation.
    header = SimpleNamespace(target='Project-Id-Version: x')
    dialog = _entry_changed_dialog(same_src_units=[header], source=source, target='x')
    dialog.eb_add_term_errors.show_all()

    dialog._on_entry_changed(None)

    assert dialog.btn_add_term.get_sensitive() is False
    assert dialog.eb_add_term_errors.get_visible() is False


@pytest.mark.parametrize('target', ['', '\xa0'])
def test_on_entry_changed_disables_add_but_shows_existing_translations_for_a_blank_target(target):
    dialog = _entry_changed_dialog(same_src_units=[SimpleNamespace(target='kat')], target=target)

    dialog._on_entry_changed(None)

    assert dialog.btn_add_term.get_sensitive() is False
    assert 'kat' in dialog.lbl_add_term_errors.get_text()


def test_on_entry_changed_flags_an_identical_existing_entry():
    dialog = _entry_changed_dialog(duplicates=[object()])

    dialog._on_entry_changed(None)

    assert dialog.btn_add_term.get_sensitive() is False
    assert dialog.eb_add_term_errors.get_visible() is True
    assert dialog.lbl_add_term_errors.get_text() == 'Identical entry already exists.'


def test_on_entry_changed_warns_about_an_existing_translation_for_the_same_source():
    existing = SimpleNamespace(target='kitty')
    dialog = _entry_changed_dialog(same_src_units=[existing])

    dialog._on_entry_changed(None)

    assert dialog.eb_add_term_errors.get_visible() is True
    assert 'kitty' in dialog.lbl_add_term_errors.get_text()


@pytest.mark.parametrize(
    'target', ['stoor & bewaar', 'a <br> b', '<span foreground="red">x</span>']
)
def test_on_entry_changed_shows_an_existing_translation_as_text_not_markup(target):
    # #4342: an unescaped "&" was rejected as markup, leaving the label's
    # previous text; a tag was rendered.
    dialog = _entry_changed_dialog(same_src_units=[SimpleNamespace(target=target)])
    dialog.lbl_add_term_errors.set_text('the previous term')

    dialog._on_entry_changed(None)

    assert target in dialog.lbl_add_term_errors.get_text()


def test_on_entry_changed_clears_errors_and_enables_add_when_clean():
    dialog = _entry_changed_dialog()
    dialog.btn_add_term.set_sensitive(False)
    dialog.eb_add_term_errors.show_all()

    dialog._on_entry_changed(None)

    assert dialog.btn_add_term.get_sensitive() is True
    assert dialog.eb_add_term_errors.get_visible() is False


def _add_dialog_for_store(store, save_error=None):
    add_dialog = TermAddDialog.__new__(TermAddDialog)
    add_dialog.dialog = SimpleNamespace(present=lambda: None)
    add_dialog.cmb_termfile = SimpleNamespace(get_active_text=lambda: store.filename)
    buff = Gtk.TextBuffer()
    add_dialog.txt_comment = SimpleNamespace(get_buffer=lambda: buff)
    extended, errors, rescans = [], [], []
    from virtaal.plugins.terminology.models.localfile import TerminologyModel

    model = SimpleNamespace(stores=[store], matcher=SimpleNamespace(inittm=extended.append))
    add_dialog.term_model = SimpleNamespace(
        get_store_for_filename=lambda filename: store,
        add_term=lambda *args: TerminologyModel.add_term(model, *args),
        controller=SimpleNamespace(
            rescan_current_unit=lambda: rescans.append(True),
            main_controller=SimpleNamespace(
                show_error=lambda msg, parent=None: errors.append((msg, parent))
            ),
        ),
    )
    if save_error is not None:

        def save():
            raise save_error

        store.save = save
    return add_dialog, extended, errors, rescans


def _po_glossary(tmp_path):
    from translate.storage import factory

    path = tmp_path / 'glossary.po'
    path.write_text('msgid "dog"\nmsgstr "hond"\n', encoding='utf-8')
    return factory.getobject(str(path))


def test_add_term_unit_saves_and_extends_the_matcher(tmp_path):
    store = _po_glossary(tmp_path)
    add_dialog, extended, errors, rescans = _add_dialog_for_store(store)

    assert add_dialog.add_term_unit('cat', 'kat') is True

    assert 'msgid "cat"' in (tmp_path / 'glossary.po').read_text(encoding='utf-8')
    assert extended == [[store]]
    assert rescans and not errors


def test_add_term_unit_reports_a_failed_save_and_drops_the_term(tmp_path):
    # A read-only glossary, read-only folder or full disk (#4891).
    store = _po_glossary(tmp_path)
    add_dialog, extended, errors, rescans = _add_dialog_for_store(
        store, PermissionError(13, 'Permission denied', store.filename)
    )

    assert add_dialog.add_term_unit('cat', 'kat') is False

    assert [u.source for u in store.units if u.source] == ['dog']
    assert not extended and not rescans
    [(msg, parent)] = errors
    assert msg.startswith('Could not save file.')
    assert 'Permission denied' in msg
    assert 'Try saving to a different location.' in msg
    assert parent is add_dialog.dialog


def test_add_term_unit_reports_an_unexpected_save_error(tmp_path):
    store = _po_glossary(tmp_path)
    add_dialog, extended, errors, rescans = _add_dialog_for_store(
        store, ValueError('cannot serialise')
    )

    assert add_dialog.add_term_unit('cat', 'kat') is False

    assert not extended
    [(msg, parent)] = errors
    assert msg == 'Could not save file.\n\ncannot serialise'


def test_add_term_unit_drops_the_term_from_a_tbx_glossary_on_a_failed_save(tmp_path):
    from translate.storage import tbx

    path = tmp_path / 'glossary.tbx'
    store = tbx.tbxfile()
    store.addsourceunit('dog').target = 'hond'
    store.savefile(str(path))
    store = tbx.tbxfile.parsefile(str(path))
    add_dialog, extended, errors, rescans = _add_dialog_for_store(
        store, OSError(28, 'No space left on device')
    )

    assert add_dialog.add_term_unit('cat', 'kat') is False

    assert [u.source for u in store.units] == ['dog']
    assert b'cat' not in bytes(store)


def test_run_stays_open_after_a_failed_save_until_the_term_is_added():
    add_dialog = TermAddDialog.__new__(TermAddDialog)
    dialog = _FakeDialog()
    runs = []
    dialog.run = lambda: runs.append(True) or Gtk.ResponseType.OK
    add_dialog.dialog = dialog
    add_dialog.ent_source = SimpleNamespace(get_text=lambda: 'cat', grab_focus=lambda: None)
    add_dialog.ent_target = SimpleNamespace(get_text=lambda: 'kat')
    add_dialog.reset = lambda: None
    add_dialog._on_entry_changed = lambda *args: None
    results = [False, True]
    add_dialog.add_term_unit = lambda source, target: results.pop(0)

    add_dialog.run()

    assert len(runs) == 2 and not results


def test_run_closes_on_cancel_after_a_failed_save():
    add_dialog = TermAddDialog.__new__(TermAddDialog)
    dialog = _FakeDialog()
    responses = [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL]
    dialog.run = lambda: responses.pop(0)
    add_dialog.dialog = dialog
    add_dialog.ent_source = SimpleNamespace(get_text=lambda: 'cat', grab_focus=lambda: None)
    add_dialog.ent_target = SimpleNamespace(get_text=lambda: 'kat')
    add_dialog.reset = lambda: None
    add_dialog._on_entry_changed = lambda *args: None
    added = []
    add_dialog.add_term_unit = lambda source, target: added.append(source) or False

    add_dialog.run()

    assert added == ['cat'] and not responses


def test_add_file_clicked_suggests_a_multiterm_xml_export_without_access_parser(
    monkeypatch, tmp_path
):
    def no_reader(filename):
        raise MissingReaderError('access-parser')

    monkeypatch.setattr(FileSelectDialog, '_init_add_chooser', lambda self: None)
    monkeypatch.setattr(localfileview.store_factory, 'getobject', no_reader)
    picked = tmp_path / 'terms.sdltb'
    picked.write_bytes(b'')
    config = {'files': []}
    errors = []
    fake_controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(
                show_error_dialog=lambda title, message, parent=None: errors.append(
                    (title, message)
                )
            )
        )
    )
    model = SimpleNamespace(
        controller=fake_controller, config=config, save_config=lambda: None, load_files=lambda: None
    )
    dialog = FileSelectDialog(model=model)
    dialog.add_chooser = _FakeAddChooser(Gtk.ResponseType.ACCEPT, filenames=[str(picked)])

    dialog._on_add_file_clicked(None)

    assert config['files'] == []
    assert 'export the termbase as MultiTerm XML' in errors[0][1]


def test_the_add_chooser_offers_multiterm_termbases():
    dialog = FileSelectDialog.__new__(FileSelectDialog)
    dialog.dialog = None

    dialog._init_add_chooser()

    names = [f.get_name() for f in dialog.add_chooser.list_filters()]
    assert 'MultiTerm XML Termbase' in names
    assert 'MultiTerm Termbase' in names
    dialog.add_chooser.destroy()
