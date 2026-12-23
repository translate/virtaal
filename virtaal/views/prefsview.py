#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository import GLib, GObject, Gtk
from translate.lang.data import languages as toolkit_langs

from virtaal.common import GObjectWrapper, pan_app
from virtaal.common.platform import platform
from virtaal.models.langmodel import VARIANT_LANGUAGES
from virtaal.support.translate_compat import tr_lang
from virtaal.views.widgets.selectview import SelectView
from virtaal.views.widgets.util import entry_value, keep_one_line

from . import rendering
from .baseview import BaseView


class PreferencesView(BaseView, GObjectWrapper):
    """Load, display and control the "Preferences" dialog."""

    __gtype_name__ = 'PreferencesView'
    __gsignals__ = {
        'prefs-done': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    # INITIALIZERS #
    def __init__(self, controller):
        GObjectWrapper.__init__(self)
        self.controller = controller
        self._widgets = {}
        self._font_settings = {}
        self._setup_menu_item()

    def _get_widgets(self):
        self.gui = self.load_builder_file(
            ["virtaal", "virtaal.ui"], root='PreferencesDlg', domain="virtaal"
        )

        widget_names = (
            'btn_default_fonts',
            'cmb_ui_language',
            'ent_email',
            'ent_team',
            'ent_translator',
            'fbtn_source',
            'fbtn_target',
            'scrwnd_placeables',
            'scrwnd_plugins',
        )
        for name in widget_names:
            self._widgets[name] = self.gui.get_object(name)
        for name in ('ent_translator', 'ent_email', 'ent_team'):
            keep_one_line(self._widgets[name])

        self._widgets['dialog'] = self.gui.get_object('PreferencesDlg')
        self._widgets['dialog'].set_transient_for(self.controller.main_controller.view.main_window)
        self._widgets['dialog'].set_icon(
            self.controller.main_controller.view.main_window.get_icon()
        )
        if platform.is_mac:
            self._widgets['dialog'].set_title(_('Settings'))

    def _init_gui(self):
        self._get_widgets()
        self._init_font_gui()
        self._init_language_gui()
        self._init_placeables_page()
        self._init_plugins_page()

    def _init_language_gui(self):
        # Any wrap width opens the menu below the combo box, instead of
        # over it lined up with the active language.
        self._widgets['cmb_ui_language'].set_wrap_width(1)
        self._widgets['cmb_ui_language'].append('', _('System default'))
        for code, name in pan_app.get_available_ui_languages():
            endonym = pan_app.get_language_endonym(code)
            if endonym and endonym != name:
                # l10n: A UI language: its name in your language, then in
                # itself, e.g. "French - Français"
                name = _("%(language)s - %(endonym)s") % {'language': name, 'endonym': endonym}
            self._widgets['cmb_ui_language'].append(code, name)

    def _init_font_gui(self):
        def reset_fonts(button):
            self._font_settings.clear()
            self._widgets['fbtn_source'].set_font(pan_app.get_default_font())
            self._widgets['fbtn_target'].set_font(pan_app.get_default_font())

        self._widgets['btn_default_fonts'].connect('clicked', reset_fonts)

        for role in ('source', 'target'):
            fbtn = self._widgets['fbtn_' + role]
            fbtn.connect('clicked', self._on_font_button_clicked)
            fbtn.connect('font-set', lambda fbtn, role=role: self._font_settings.pop(role, None))

        # Preview both fonts with the whole language pair, source and
        # target, in their own scripts - either font may end up showing
        # source-language content too (placeables, copy-paste, mixed
        # text), so a translator needs to see both, not just the one
        # language that font's own text box normally carries.
        lang_controller = self.controller.main_controller.lang_controller
        preview = self._pair_preview_text(lang_controller.source_lang, lang_controller.target_lang)
        if preview is not None:
            self._widgets['fbtn_source'].set_preview_text(preview)
            self._widgets['fbtn_target'].set_preview_text(preview)

    def _on_font_button_clicked(self, fbtn):
        # GtkFontButton manages its own internal GtkFontChooserDialog with
        # no public accessor for it, so find the dialog it just opened via
        # the toplevel window list to manage its focus like every other
        # dialog in this view (present()/restore-focus - see the rest of
        # this file and its sibling dialogs for the same pattern).
        def find_and_present():
            prefs_dialog = self._widgets['dialog']
            for window in Gtk.Window.list_toplevels():
                if window is prefs_dialog or not window.get_visible():
                    continue
                if isinstance(window, Gtk.Dialog) and window.get_transient_for() is prefs_dialog:
                    window.present()
                    window.connect('hide', lambda w: GLib.idle_add(prefs_dialog.present))
                    break
            return False

        GLib.idle_add(find_and_present)

    def _pair_preview_text(self, source_lang, target_lang):
        source_name = self._lang_endonym(source_lang)
        target_name = self._lang_endonym(target_lang)
        if source_name is None or target_name is None:
            return None
        # Same arrow/RTL/Windows convention as LanguageView's own
        # language-pair label (langview.py's _get_display_string).
        if self._widgets['fbtn_target'].get_direction() == Gtk.TextDirection.RTL:
            return '\u202b%s ← \u202b%s' % (source_name, target_name)
        if platform.is_windows:
            return '%s » %s' % (source_name, target_name)
        return '%s → %s' % (source_name, target_name)

    def _lang_endonym(self, lang):
        if lang is None:
            return None
        known = toolkit_langs.get(lang.code) or VARIANT_LANGUAGES.get(lang.code)
        if known is None:
            return None
        return tr_lang(lang.code)(known[0], lang.code)

    def _init_placeables_page(self):
        self.placeables_select = SelectView()
        self.placeables_select.connect('item-enabled', self._on_placeable_toggled)
        self.placeables_select.connect('item-disabled', self._on_placeable_toggled)
        self._widgets['scrwnd_placeables'].set_propagate_natural_width(True)
        # The .ui file marks this focusable, which swallows Tab/Down
        # meant for the list inside it - the scroller chrome itself
        # has no reason to be a stop in the focus chain.
        self._widgets['scrwnd_placeables'].set_can_focus(False)
        self._widgets['scrwnd_placeables'].add(self.placeables_select)
        self._widgets['scrwnd_placeables'].show_all()

    def _init_plugins_page(self):
        self.plugins_select = SelectView()
        self.plugins_select.connect('item-enabled', self._on_plugin_toggled)
        self.plugins_select.connect('item-disabled', self._on_plugin_toggled)
        self._widgets['scrwnd_plugins'].set_propagate_natural_width(True)
        self._widgets['scrwnd_plugins'].set_can_focus(False)
        self._widgets['scrwnd_plugins'].add(self.plugins_select)
        self._widgets['scrwnd_plugins'].show_all()

    def _setup_menu_item(self):
        mainview = self.controller.main_controller.view
        menu_edit = mainview.gui.get_object('menu_edit')
        mnu_prefs = mainview.gui.get_object('mnu_prefs')

        accel_group = menu_edit.get_accel_group()
        if accel_group is None:
            accel_group = Gtk.AccelGroup()
            menu_edit.set_accel_group(accel_group)
            mainview.add_accel_group(accel_group)

        mnu_prefs.set_accel_path("<Virtaal>/Edit/Preferences")
        mnu_prefs.connect('activate', self._show_preferences)
        mainview.sync_menubar()

    # ACCESSORS #
    def _get_font_data(self):
        # A font not picked is saved as it was written, not as shown.
        return {
            role: self._font_settings.get(role, self._widgets['fbtn_' + role].get_font())
            for role in ('source', 'target')
        }

    def _set_font_data(self, value):
        if not isinstance(value, dict) or 'source' not in value or 'target' not in value:
            raise ValueError('Value must be a dictionary')
        self._font_settings = {role: value[role] for role in ('source', 'target')}
        for role in ('source', 'target'):
            self._widgets['fbtn_' + role].set_font(rendering.complete_font_name(value[role]))

    font_data = property(_get_font_data, _set_font_data)

    def _get_placeables_data(self):
        return self.placeables_select.get_all_items()

    def _set_placeables_data(self, value):
        selected = self.placeables_select.get_selected_item()
        scroll = self.placeables_select.get_scroll_position()
        self.placeables_select.set_model(value)
        self.placeables_select.select_item(selected)
        # GTK defers scrolling the reselected row into view until it's
        # revalidated the rebuilt model's row heights (its own idle
        # callback) - restoring the old position synchronously here
        # gets overwritten by that once it runs. Queue behind it.
        GLib.idle_add(self.placeables_select.set_scroll_position, scroll)

    placeables_data = property(_get_placeables_data, _set_placeables_data)

    def _get_plugin_data(self):
        return self.plugins_select.get_all_items()

    def _set_plugin_data(self, value):
        selected = self.plugins_select.get_selected_item()
        scroll = self.plugins_select.get_scroll_position()
        self.plugins_select.set_model(value)
        self.plugins_select.select_item(selected)
        GLib.idle_add(self.plugins_select.set_scroll_position, scroll)

    plugin_data = property(_get_plugin_data, _set_plugin_data)

    def _get_ui_language(self):
        return self._widgets['cmb_ui_language'].get_active_id() or ''

    def _set_ui_language(self, value):
        self._widgets['cmb_ui_language'].set_active_id(value or '')

    ui_language = property(_get_ui_language, _set_ui_language)

    def _get_user_data(self):
        return {
            'name': entry_value(self._widgets['ent_translator']),
            'email': entry_value(self._widgets['ent_email']),
            'team': entry_value(self._widgets['ent_team']),
        }

    def _set_user_data(self, value):
        if not isinstance(value, dict):
            raise ValueError('Value must be a dictionary')
        if 'name' in value:
            self._widgets['ent_translator'].set_text(value['name'] or '')
        if 'email' in value:
            self._widgets['ent_email'].set_text(value['email'] or '')
        if 'team' in value:
            self._widgets['ent_team'].set_text(value['team'] or '')

    user_data = property(_get_user_data, _set_user_data)

    # METHODS #
    def show(self):
        if not self._widgets:
            self._init_gui()
        self.placeables_select.select_item(None)
        self.plugins_select.select_item(None)
        self.controller.update_prefs_gui_data()
        # logging.debug('Plug-in data: %s' % (str(self.plugin_data)))
        # present() only raises/focuses an already-realized window -
        # show() explicitly first, run() alone doesn't guarantee that.
        self._widgets['dialog'].show()
        self._widgets['dialog'].present()
        self._focus_tabs()
        transient_for = self._widgets['dialog'].get_transient_for()
        self._widgets['dialog'].run()
        self._widgets['dialog'].hide()
        if transient_for is not None:
            GLib.idle_add(transient_for.present)
        self.emit('prefs-done')

    def _focus_tabs(self):
        """Focus the tabs, on the page shown last: Left and Right switch
        pages, Down and Tab go into the page. The dialog is only hidden on
        closing, and would keep the focus on Close, where Enter closes it."""
        self.gui.get_object('notebook1').grab_focus()

    # EVENT HANDLERS #
    def _on_placeable_toggled(self, sview, item):
        self.controller.set_placeable_enabled(parser=item['data'], enabled=item['enabled'])

    def _on_plugin_toggled(self, sview, item):
        self.controller.set_plugin_enabled(
            plugin_name=item['data']['internal_name'], enabled=item['enabled']
        )

    def _show_preferences(self, *args):
        self.show()
