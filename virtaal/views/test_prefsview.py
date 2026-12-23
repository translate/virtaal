#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import pytest
from gi.repository import Gtk

from virtaal.views import baseview, prefsview
from virtaal.views.baseview import BaseView
from virtaal.views.prefsview import PreferencesView


@pytest.fixture(autouse=True)
def _fresh_builder_cache(monkeypatch, destroy_new_windows):
    # _load_widgets() below loads real widgets from virtaal.ui - a
    # cached builder would hand back the very same GtkComboBoxText
    # object (and whatever it was left showing) across tests.
    monkeypatch.setattr(baseview, '_builders', {})


class _FakeSelectView:
    def select_item(self, item):
        pass


def test_run_restores_the_parents_focus_on_close(monkeypatch):
    monkeypatch.setattr(prefsview.GLib, 'idle_add', lambda func, *args: func(*args))
    view = PreferencesView.__new__(PreferencesView)
    parent = Gtk.Window()
    dialog = Gtk.Dialog()
    dialog.set_transient_for(parent)
    view._widgets = {'dialog': dialog}
    view.placeables_select = _FakeSelectView()
    view.plugins_select = _FakeSelectView()
    view.controller = type('_FakeController', (), {'update_prefs_gui_data': lambda self: None})()
    view.emit = lambda *args: None
    view._focus_tabs = lambda: None
    calls = []
    monkeypatch.setattr(dialog, 'run', lambda: Gtk.ResponseType.CLOSE)
    monkeypatch.setattr(parent, 'present', lambda: calls.append('parent'))

    view.show()

    assert calls == ['parent']


def _load_widgets():
    view = PreferencesView.__new__(PreferencesView)
    gui = BaseView.load_builder_file(
        ["virtaal", "virtaal.ui"], root='PreferencesDlg', domain="virtaal"
    )
    view._widgets = {
        'cmb_ui_language': gui.get_object('cmb_ui_language'),
        'scrwnd_placeables': gui.get_object('scrwnd_placeables'),
        'scrwnd_plugins': gui.get_object('scrwnd_plugins'),
    }
    return view


def test_init_language_gui_puts_system_default_first_then_the_available_languages(monkeypatch):
    monkeypatch.setattr(
        prefsview.pan_app,
        'get_available_ui_languages',
        lambda: [('af', 'Afrikaans'), ('fr', 'French')],
    )
    view = _load_widgets()

    view._init_language_gui()

    ids = [row[1] for row in view._widgets['cmb_ui_language'].get_model()]
    assert ids == ['', 'af', 'fr']


def test_init_language_gui_adds_each_languages_own_name(monkeypatch):
    monkeypatch.setattr(
        prefsview.pan_app,
        'get_available_ui_languages',
        lambda: [('fr', 'Französisch'), ('de', 'Deutsch'), ('zzz', 'zzz')],
    )
    monkeypatch.setattr(
        prefsview.pan_app, 'get_language_endonym', {'fr': 'français', 'de': 'Deutsch'}.get
    )
    view = _load_widgets()

    view._init_language_gui()

    names = [row[0] for row in view._widgets['cmb_ui_language'].get_model()][1:]
    assert names == ['Französisch - français', 'Deutsch', 'zzz']


def test_init_language_gui_opens_the_language_menu_below_the_combo_box(monkeypatch):
    monkeypatch.setattr(prefsview.pan_app, 'get_available_ui_languages', lambda: [])
    view = _load_widgets()

    view._init_language_gui()

    assert view._widgets['cmb_ui_language'].get_wrap_width() == 1


def test_get_language_endonym_names_a_language_in_itself():
    assert prefsview.pan_app.get_language_endonym('de') == 'Deutsch'
    assert prefsview.pan_app.get_language_endonym('zzz') is None


def test_get_language_endonym_is_none_when_untranslated():
    # Neither pycountry nor the CLDR fallback has a Songhay name for
    # Songhay - the English one isn't its own name.
    assert prefsview.pan_app.get_language_endonym('son') is None
    assert prefsview.pan_app.get_language_endonym('en_GB') == 'English (United Kingdom)'


def test_get_language_endonym_falls_back_to_cldr():
    # Afrikaans is spelled the same in English and Afrikaans; pycountry
    # has no Faroese or Akan catalog at all.
    assert prefsview.pan_app.get_language_endonym('af') == 'Afrikaans'
    assert prefsview.pan_app.get_language_endonym('fo') == 'føroyskt'
    assert prefsview.pan_app.get_language_endonym('ak') == 'Akan'


def test_ui_language_property_round_trips_through_the_combo(monkeypatch):
    monkeypatch.setattr(
        prefsview.pan_app, 'get_available_ui_languages', lambda: [('af', 'Afrikaans')]
    )
    view = _load_widgets()
    view._init_language_gui()

    view.ui_language = 'af'

    assert view.ui_language == 'af'


def test_ui_language_defaults_to_empty_string_when_nothing_selected(monkeypatch):
    monkeypatch.setattr(prefsview.pan_app, 'get_available_ui_languages', lambda: [])
    view = _load_widgets()
    view._init_language_gui()

    assert view.ui_language == ''


def test_plugins_page_scrolled_window_propagates_natural_width():
    view = _load_widgets()

    view._init_plugins_page()

    assert view._widgets['scrwnd_plugins'].get_property('propagate-natural-width')


def test_placeables_page_scrolled_window_propagates_natural_width():
    view = _load_widgets()

    view._init_placeables_page()

    assert view._widgets['scrwnd_placeables'].get_property('propagate-natural-width')


def test_placeables_description_does_not_widen_the_dialog():
    # A long translation of the description (French is about 1.5 times
    # the English) set the whole dialog's width.
    gui = BaseView.load_builder_file(
        ["virtaal", "virtaal.ui"], root='PreferencesDlg', domain="virtaal"
    )
    dialog = gui.get_object('PreferencesDlg')
    label = gui.get_object('label19')
    natural_width = dialog.get_preferred_width().natural_width

    label.set_text(label.get_text() * 3)

    assert dialog.get_preferred_width().natural_width == natural_width


def test_plugins_page_scrolled_window_is_not_focusable():
    # The .ui file marks it focusable, which swallows Tab/Down meant
    # for the list inside it.
    view = _load_widgets()

    view._init_plugins_page()

    assert not view._widgets['scrwnd_plugins'].get_can_focus()


def test_placeables_page_scrolled_window_is_not_focusable():
    view = _load_widgets()

    view._init_placeables_page()

    assert not view._widgets['scrwnd_placeables'].get_can_focus()


def _make_plugin_items(count, enabled_name=None):
    return [
        {
            'name': 'Plugin %02d' % i,
            'desc': '',
            'enabled': 'Plugin %02d' % i == enabled_name,
            'data': {'internal_name': 'plugin%02d' % i},
            'config': None,
        }
        for i in range(count)
    ]


def test_plugin_data_restores_scroll_position_after_a_rebuild(monkeypatch):
    # Restoring scroll position is deferred via GLib.idle_add() -
    # captured and called directly here rather than pumping the real
    # main loop: an unrealized treeview (no window, no allocation)
    # never finishes GTK's own idle-driven row-height revalidation,
    # hanging a real macOS CI runner for 10+ minutes before being
    # force-cancelled.
    idle_calls = []
    monkeypatch.setattr(
        prefsview.GLib, 'idle_add', lambda func, *args: idle_calls.append((func, args))
    )

    view = _load_widgets()
    view._init_plugins_page()

    view.plugin_data = _make_plugin_items(50, enabled_name='Plugin 25')
    view.plugins_select.select_item({'data': {'internal_name': 'plugin25'}})
    vadj = view.plugins_select.props.vadjustment
    vadj.set_upper(2000)
    vadj.set_value(900)

    view.plugin_data = _make_plugin_items(50, enabled_name='Plugin 25')

    # One idle_add per plugin_data assignment above - the second one
    # is the rebuild whose scroll position this test cares about.
    assert len(idle_calls) == 2
    func, args = idle_calls[-1]
    func(*args)
    assert vadj.get_value() == 900


class _FakeGui:
    def __init__(self, objects):
        self._objects = objects

    def get_object(self, name):
        return self._objects[name]


class _FakeMainView:
    def __init__(self, gui, main_window=None):
        self.gui = gui
        self.main_window = main_window
        self.accel_groups_added = []
        self.synced = 0

    def add_accel_group(self, group):
        self.accel_groups_added.append(group)

    def sync_menubar(self):
        self.synced += 1


def test_setup_menu_item_creates_an_accel_group_when_none_exists(monkeypatch):
    view = PreferencesView.__new__(PreferencesView)
    menu_edit = Gtk.Menu()
    mnu_prefs = Gtk.MenuItem()
    mainview = _FakeMainView(_FakeGui({'menu_edit': menu_edit, 'mnu_prefs': mnu_prefs}))
    view.controller = SimpleNamespace(main_controller=SimpleNamespace(view=mainview))
    calls = []
    monkeypatch.setattr(view, '_show_preferences', lambda *a: calls.append(a))

    view._setup_menu_item()

    assert mnu_prefs.get_accel_path() == "<Virtaal>/Edit/Preferences"
    assert menu_edit.get_accel_group() is not None
    assert mainview.accel_groups_added == [menu_edit.get_accel_group()]
    assert mainview.synced == 1
    mnu_prefs.emit('activate')
    assert calls == [(mnu_prefs,)]


def test_setup_menu_item_reuses_an_existing_accel_group():
    view = PreferencesView.__new__(PreferencesView)
    menu_edit = Gtk.Menu()
    existing_group = Gtk.AccelGroup()
    menu_edit.set_accel_group(existing_group)
    mnu_prefs = Gtk.MenuItem()
    mainview = _FakeMainView(_FakeGui({'menu_edit': menu_edit, 'mnu_prefs': mnu_prefs}))
    view.controller = SimpleNamespace(main_controller=SimpleNamespace(view=mainview))

    view._setup_menu_item()

    assert menu_edit.get_accel_group() is existing_group
    assert mainview.accel_groups_added == []


def test_init_sets_up_widgets_dict_and_bindings():
    menu_edit = Gtk.Menu()
    mnu_prefs = Gtk.MenuItem()
    mainview = _FakeMainView(_FakeGui({'menu_edit': menu_edit, 'mnu_prefs': mnu_prefs}))
    controller = SimpleNamespace(main_controller=SimpleNamespace(view=mainview))

    view = PreferencesView(controller)

    assert view.controller is controller
    assert view._widgets == {}
    assert mnu_prefs.get_accel_path() == "<Virtaal>/Edit/Preferences"


def _load_full_view(monkeypatch, source_lang=None, target_lang=None):
    monkeypatch.setattr(prefsview.pan_app, 'get_available_ui_languages', lambda: [])
    view = PreferencesView.__new__(PreferencesView)
    main_window = Gtk.Window()
    view.controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(main_window=main_window),
            lang_controller=SimpleNamespace(source_lang=source_lang, target_lang=target_lang),
        ),
    )
    view._widgets = {}
    view._font_settings = {}
    view._init_gui()
    return view


def test_get_widgets_makes_the_dialog_transient_for_the_main_window(monkeypatch):
    view = _load_full_view(monkeypatch)

    assert (
        view._widgets['dialog'].get_transient_for()
        is view.controller.main_controller.view.main_window
    )


def test_init_gui_wires_the_default_fonts_button(monkeypatch):
    monkeypatch.setattr(prefsview.pan_app, 'get_default_font', lambda: 'Sans 10')
    view = _load_full_view(monkeypatch)
    view._widgets['fbtn_source'].set_font('Serif 20')
    view._widgets['fbtn_target'].set_font('Serif 20')

    view._widgets['btn_default_fonts'].emit('clicked')

    assert view._widgets['fbtn_source'].get_font() == 'Sans 10'
    assert view._widgets['fbtn_target'].get_font() == 'Sans 10'


def test_init_font_gui_previews_both_fonts_with_the_whole_language_pair(monkeypatch):
    monkeypatch.setattr(
        prefsview, 'tr_lang', lambda code: lambda name, lang_code=None: f'{name} [{code}]'
    )
    monkeypatch.setattr(prefsview.platform, 'is_windows', False)
    source_lang = SimpleNamespace(code='fr')
    target_lang = SimpleNamespace(code='am')

    view = _load_full_view(monkeypatch, source_lang=source_lang, target_lang=target_lang)

    assert view._widgets['fbtn_source'].get_preview_text() == 'French [fr] → Amharic [am]'
    assert view._widgets['fbtn_target'].get_preview_text() == 'French [fr] → Amharic [am]'


def test_init_font_gui_leaves_the_default_preview_when_no_language_is_selected(monkeypatch):
    default_preview = Gtk.FontButton().get_preview_text()

    view = _load_full_view(monkeypatch)

    assert view._widgets['fbtn_source'].get_preview_text() == default_preview
    assert view._widgets['fbtn_target'].get_preview_text() == default_preview


def test_init_font_gui_leaves_the_default_preview_for_an_unknown_language_code(monkeypatch):
    default_preview = Gtk.FontButton().get_preview_text()

    view = _load_full_view(
        monkeypatch,
        source_lang=SimpleNamespace(code='not-a-real-code'),
        target_lang=SimpleNamespace(code='fr'),
    )

    assert view._widgets['fbtn_source'].get_preview_text() == default_preview
    assert view._widgets['fbtn_target'].get_preview_text() == default_preview


# _pair_preview_text() #


def test_pair_preview_text_rtl(monkeypatch):
    monkeypatch.setattr(prefsview.platform, 'is_windows', False)
    monkeypatch.setattr(prefsview, 'tr_lang', lambda code: lambda name, lang_code=None: name)
    view = PreferencesView.__new__(PreferencesView)
    view._widgets = {'fbtn_target': Gtk.Button()}
    view._widgets['fbtn_target'].set_direction(Gtk.TextDirection.RTL)

    result = view._pair_preview_text(SimpleNamespace(code='en'), SimpleNamespace(code='ar'))

    assert result == '\u202bEnglish ← \u202bArabic'


def test_pair_preview_text_ltr_default(monkeypatch):
    monkeypatch.setattr(prefsview.platform, 'is_windows', False)
    monkeypatch.setattr(prefsview, 'tr_lang', lambda code: lambda name, lang_code=None: name)
    view = PreferencesView.__new__(PreferencesView)
    view._widgets = {'fbtn_target': Gtk.Button()}
    view._widgets['fbtn_target'].set_direction(Gtk.TextDirection.LTR)

    result = view._pair_preview_text(SimpleNamespace(code='en'), SimpleNamespace(code='fr'))

    assert result == 'English → French'


def test_pair_preview_text_uses_french_quotes_on_windows(monkeypatch):
    monkeypatch.setattr(prefsview.platform, 'is_windows', True)
    monkeypatch.setattr(prefsview, 'tr_lang', lambda code: lambda name, lang_code=None: name)
    view = PreferencesView.__new__(PreferencesView)
    view._widgets = {'fbtn_target': Gtk.Button()}
    view._widgets['fbtn_target'].set_direction(Gtk.TextDirection.LTR)

    result = view._pair_preview_text(SimpleNamespace(code='en'), SimpleNamespace(code='fr'))

    assert result == 'English » French'


def test_pair_preview_text_names_a_script_variant(monkeypatch):
    monkeypatch.setattr(prefsview.platform, 'is_windows', False)
    monkeypatch.setattr(prefsview, 'tr_lang', lambda code: lambda name, lang_code=None: name)
    view = PreferencesView.__new__(PreferencesView)
    view._widgets = {'fbtn_target': Gtk.Button()}
    view._widgets['fbtn_target'].set_direction(Gtk.TextDirection.LTR)

    result = view._pair_preview_text(SimpleNamespace(code='en'), SimpleNamespace(code='sr@latin'))

    assert result == 'English → Serbian (Latin)'


def test_on_font_button_clicked_presents_the_open_font_dialog_and_restores_focus(monkeypatch):
    idle_calls = []
    monkeypatch.setattr(
        prefsview.GLib, 'idle_add', lambda func, *args: idle_calls.append((func, args))
    )
    view = _load_full_view(monkeypatch)
    prefs_dialog = view._widgets['dialog']
    prefs_dialog.show()
    font_dialog = Gtk.Dialog(transient_for=prefs_dialog)
    font_dialog.show()
    try:
        # find_and_present() below scans every real GTK toplevel window
        # still alive in the process (Gtk.Window.list_toplevels()),
        # including whatever earlier test files left un-destroyed.
        # Restrict it to this test's own two dialogs so it doesn't
        # depend on - or crash on - that ambient global state.
        monkeypatch.setattr(
            prefsview.Gtk.Window,
            'list_toplevels',
            staticmethod(lambda: [prefs_dialog, font_dialog]),
        )
        presented = []
        monkeypatch.setattr(font_dialog, 'present', lambda: presented.append(True))

        view._on_font_button_clicked(view._widgets['fbtn_source'])
        # _on_font_button_clicked runs its work via GLib.idle_add - fire it now.
        func, args = idle_calls[-1]
        func(*args)

        assert presented == [True]
        hide_calls = []
        monkeypatch.setattr(prefs_dialog, 'present', lambda: hide_calls.append(True))
        font_dialog.emit('hide')
        hide_func, hide_args = idle_calls[-1]
        hide_func(*hide_args)
        assert hide_calls == [True]
    finally:
        font_dialog.destroy()


def test_font_data_round_trips_through_the_font_buttons(monkeypatch):
    view = _load_full_view(monkeypatch)

    view.font_data = {'source': 'Sans 10', 'target': 'Serif 12'}

    assert view.font_data == {'source': 'Sans 10', 'target': 'Serif 12'}


def test_font_buttons_show_a_font_setting_without_a_size_or_family_at_the_default(monkeypatch):
    # #4863: "Serif" and "17" have no size or family of their own.
    monkeypatch.setattr(prefsview.rendering.pan_app, 'defaultfont', 'Mono 11')
    view = _load_full_view(monkeypatch)

    view.font_data = {'source': 'Serif', 'target': '17'}

    assert view._widgets['fbtn_source'].get_font() == 'Serif 11'
    assert view._widgets['fbtn_target'].get_font() == 'Mono 17'
    # Left unchanged, the settings stay as written.
    assert view.font_data == {'source': 'Serif', 'target': '17'}


@pytest.mark.parametrize('picked', ['Serif 14', 'Serif 11'])
def test_font_data_returns_a_picked_font_for_a_setting_without_a_size(monkeypatch, picked):
    monkeypatch.setattr(prefsview.rendering.pan_app, 'defaultfont', 'Mono 11')
    view = _load_full_view(monkeypatch)
    view.font_data = {'source': 'Serif', 'target': 'Serif'}

    view._widgets['fbtn_source'].set_font(picked)
    view._widgets['fbtn_source'].emit('font-set')

    assert view.font_data == {'source': picked, 'target': 'Serif'}


def test_default_fonts_button_replaces_a_setting_without_a_size(monkeypatch):
    monkeypatch.setattr(prefsview.rendering.pan_app, 'defaultfont', 'Mono 11')
    monkeypatch.setattr(prefsview.pan_app, 'get_default_font', lambda: 'Mono 11')
    view = _load_full_view(monkeypatch)
    view.font_data = {'source': 'Mono', 'target': '11'}

    view._widgets['btn_default_fonts'].emit('clicked')

    assert view.font_data == {'source': 'Mono 11', 'target': 'Mono 11'}


def test_font_data_setter_rejects_a_non_dict_value(monkeypatch):
    view = _load_full_view(monkeypatch)

    with pytest.raises(ValueError):
        view.font_data = 'not a dict'


def test_placeables_data_returns_the_select_views_items(monkeypatch):
    view = _load_full_view(monkeypatch)

    assert view.placeables_data == []


def test_placeables_data_restores_scroll_position_after_a_rebuild(monkeypatch):
    idle_calls = []
    monkeypatch.setattr(
        prefsview.GLib, 'idle_add', lambda func, *args: idle_calls.append((func, args))
    )
    view = _load_full_view(monkeypatch)

    view.placeables_data = _make_plugin_items(50, enabled_name='Plugin 25')
    view.placeables_select.select_item({'data': {'internal_name': 'plugin25'}})
    vadj = view.placeables_select.props.vadjustment
    vadj.set_upper(2000)
    vadj.set_value(900)

    view.placeables_data = _make_plugin_items(50, enabled_name='Plugin 25')

    func, args = idle_calls[-1]
    func(*args)
    assert vadj.get_value() == 900


def test_plugin_data_returns_the_select_views_items(monkeypatch):
    view = _load_full_view(monkeypatch)

    assert view.plugin_data == []


def test_user_data_round_trips_through_the_entries(monkeypatch):
    view = _load_full_view(monkeypatch)

    view.user_data = {'name': 'Jane', 'email': 'jane@example.com', 'team': 'af'}

    assert view.user_data == {'name': 'Jane', 'email': 'jane@example.com', 'team': 'af'}


def test_user_data_setter_only_updates_the_given_keys(monkeypatch):
    view = _load_full_view(monkeypatch)
    view.user_data = {'name': 'Jane', 'email': 'jane@example.com', 'team': 'af'}

    view.user_data = {'name': 'Joe'}

    assert view.user_data == {'name': 'Joe', 'email': 'jane@example.com', 'team': 'af'}


def test_user_data_setter_rejects_a_non_dict_value(monkeypatch):
    view = _load_full_view(monkeypatch)

    with pytest.raises(ValueError):
        view.user_data = 'not a dict'


def test_show_initialises_the_gui_on_first_call(monkeypatch):
    monkeypatch.setattr(prefsview.pan_app, 'get_available_ui_languages', lambda: [])
    monkeypatch.setattr(prefsview.GLib, 'idle_add', lambda func, *args: None)
    view = PreferencesView.__new__(PreferencesView)
    main_window = Gtk.Window()
    controller = SimpleNamespace(
        main_controller=SimpleNamespace(
            view=SimpleNamespace(main_window=main_window),
            lang_controller=SimpleNamespace(source_lang=None, target_lang=None),
        ),
        update_prefs_gui_data=lambda: None,
    )
    view.controller = controller
    view._widgets = {}
    view.emit = lambda *args: None
    monkeypatch.setattr(prefsview.Gtk.Dialog, 'run', lambda self: Gtk.ResponseType.CLOSE)

    view.show()

    assert view._widgets  # _init_gui() populated it


def _focus_on_reopening(monkeypatch, page_of):
    """The focus when Preferences reopens on the page C{page_of(view)}
    after it was closed with a click on Close."""
    view = _load_full_view(monkeypatch)
    view.controller.update_prefs_gui_data = lambda: None
    view.emit = lambda *args: None
    monkeypatch.setattr(prefsview.GLib, 'idle_add', lambda func, *args: None)
    dialog = view._widgets['dialog']
    focused = []
    monkeypatch.setattr(dialog, 'run', lambda: focused.append(dialog.get_focus()))
    notebook = view.gui.get_object('notebook1')
    view.show()
    notebook.set_current_page(page_of(view))
    view.gui.get_object('btn_close1').grab_focus()

    view.show()

    assert focused[0] is notebook  # on first opening too
    return view, focused[-1]


@pytest.mark.parametrize('page', [0, 1, 2])
def test_preferences_reopen_with_the_focus_on_the_tabs(monkeypatch, page):
    # #5306: on Close, Enter closed it again; on the tabs, Left/Right switch
    # pages and Down goes into the page.
    view, focus = _focus_on_reopening(monkeypatch, lambda view: page)

    assert focus is view.gui.get_object('notebook1')
    assert focus is not view.gui.get_object('btn_close1')
    assert view.gui.get_object('notebook1').get_current_page() == page


def test_on_placeable_toggled_enables_the_parser(monkeypatch):
    view = PreferencesView.__new__(PreferencesView)
    calls = []
    view.controller = SimpleNamespace(
        set_placeable_enabled=lambda parser, enabled: calls.append((parser, enabled)),
    )

    view._on_placeable_toggled(None, {'data': 'someparser', 'enabled': True})

    assert calls == [('someparser', True)]


def test_on_plugin_toggled_disables_the_plugin(monkeypatch):
    view = PreferencesView.__new__(PreferencesView)
    calls = []
    view.controller = SimpleNamespace(
        set_plugin_enabled=lambda plugin_name, enabled: calls.append((plugin_name, enabled)),
    )

    view._on_plugin_toggled(None, {'data': {'internal_name': 'myplugin'}, 'enabled': False})

    assert calls == [('myplugin', False)]


def test_show_preferences_shows_the_dialog(monkeypatch):
    view = PreferencesView.__new__(PreferencesView)
    calls = []
    monkeypatch.setattr(view, 'show', lambda: calls.append(True))

    view._show_preferences('menuitem')

    assert calls == [True]
