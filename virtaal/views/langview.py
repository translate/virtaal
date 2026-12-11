#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import locale
import logging

from gi.repository import GLib, Gtk, Pango

from virtaal.common.platform import platform
from virtaal.models.langmodel import LanguageModel

from .baseview import BaseView
from .widgets.popupmenubutton import PopupMenuButton

# A long language name mustn't make the window wider than GTK allows (#4397).
PAIR_WIDTH_CHARS = 60


def _limit_width(label):
    label.set_ellipsize(Pango.EllipsizeMode.END)
    label.set_max_width_chars(PAIR_WIDTH_CHARS)


class LanguageView(BaseView):
    """
    Manages the language selection on the GUI and communicates with its associated
    C{LanguageController}.
    """

    # INITIALIZERS #
    def __init__(self, controller):
        self.controller = controller
        self._init_gui()

    def _create_dialogs(self):
        from .widgets.langadddialog import LanguageAddDialog
        from .widgets.langselectdialog import LanguageSelectDialog

        langs = [LanguageModel(lc) for lc in LanguageModel.languages]
        langs.sort(key=lambda x: locale.strxfrm(x.name))
        self.select_dialog = LanguageSelectDialog(
            langs, parent=self.controller.main_controller.view.main_window
        )
        self.select_dialog.btn_add.connect('clicked', self._on_addlang_clicked)
        self.select_dialog.btn_edit.connect('clicked', self._on_editlang_clicked)

        self.add_dialog = LanguageAddDialog(parent=self.select_dialog.dialog)

    def _init_gui(self):
        self.menu = None
        self.popupbutton = PopupMenuButton()
        self.popupbutton.connect('toggled', self._on_button_toggled)

        if self.controller.recent_pairs:
            self.popupbutton.text = self._get_display_string(*self.controller.recent_pairs[0])
            _limit_width(self.popupbutton.get_child())

    def _init_menu(self):
        self.menu = Gtk.Menu()
        self.popupbutton.set_menu(self.menu)

        self.recent_items = []
        for i in range(self.controller.NUM_RECENT):
            item = Gtk.MenuItem(label='')
            _limit_width(item.get_child())
            item.connect('activate', self._on_pairitem_activated, i)
            self.recent_items.append(item)
        separator = Gtk.SeparatorMenuItem()
        self.other_item = Gtk.MenuItem.new_with_mnemonic(_('_New Language Pair…'))
        self.other_item.connect('activate', self._on_other_activated)
        [self.menu.append(item) for item in (separator, self.other_item)]
        self.update_recent_pairs()

    # METHODS #
    def _get_display_string(self, srclang, tgtlang):
        if self.popupbutton.get_direction() == Gtk.TextDirection.RTL:
            # We need to make sure we get the direction correct if the
            # language names are untranslated. The right-to-left embedding
            # (RLE) characters ensure that untranslated language names will
            # still display with the correct direction as they are present
            # in the interface.
            pairlabel = '\u202b%s ← \u202b%s' % (srclang.name, tgtlang.name)
        else:
            pairlabel = '%s → %s' % (srclang.name, tgtlang.name)
        # While it seems that the arrows are not well supported on Windows
        # systems, we fall back to using the French quotes. It automatically
        # does the right thing for RTL.
        if platform.is_windows:
            pairlabel = '%s » %s' % (srclang.name, tgtlang.name)
        return pairlabel

    def notify_same_langs(self):
        GLib.idle_add(
            self.controller.main_controller.view.show_same_lang_notice,
            lambda: self._on_other_activated(None),
        )

    def notify_diff_langs(self):
        GLib.idle_add(self.controller.main_controller.view.hide_same_lang_notice)

    def show(self):
        """Add the managed C{PopupMenuButton} to the C{MainView}'s status bar."""
        statusbar = self.controller.main_controller.view.status_bar

        for child in statusbar.get_children():
            if child is self.popupbutton:
                return
        statusbar.pack_end(self.popupbutton, False, True, 0)
        statusbar.show_all()

    def focus(self):
        self.popupbutton.grab_focus()

    def update_recent_pairs(self):
        if not self.menu:
            self._init_menu()
        # Clear all menu items
        for i in range(self.controller.NUM_RECENT):
            item = self.recent_items[i]
            if item.get_parent() is self.menu:
                item.get_child().set_text('')
                self.menu.remove(item)

        # Update menu items' strings
        i = 0
        for pair in self.controller.recent_pairs:
            if i not in range(self.controller.NUM_RECENT):
                break
            self.recent_items[i].get_child().set_text_with_mnemonic(
                "_%(accesskey)d. %(language_pair)s"
                % {"accesskey": i + 1, "language_pair": self._get_display_string(*pair)}
            )
            i += 1

        # Re-add menu items that have something to show
        for i in range(self.controller.NUM_RECENT):
            item = self.recent_items[i]
            if item.get_child().get_text():
                self.menu.insert(item, i)

        self.menu.show_all()
        self.popupbutton.text = self.recent_items[0].get_child().get_text()[3:]
        _limit_width(self.popupbutton.get_child())

    # EVENT HANDLERS #
    def _on_addlang_clicked(self, button):
        if not self.add_dialog.run():
            return

        err = self.add_dialog.check_input_sanity()
        if err:
            self.controller.main_controller.show_error(err, parent=self.select_dialog.dialog)
            return

        name = self.add_dialog.langname
        code = self.add_dialog.langcode
        nplurals = self.add_dialog.nplurals
        plural = self.add_dialog.plural

        LanguageModel.languages[code] = (name, nplurals, plural)
        self.controller.new_langs.append(code)
        self.controller.save_new_langs()

        # Reload the language data in the selection dialog.
        self.select_dialog.clear_langs()
        langs = [LanguageModel(lc) for lc in LanguageModel.languages]
        langs.sort(key=lambda x: locale.strxfrm(x.name))
        self.select_dialog.update_languages(langs)
        self.select_dialog.select_target_lang(code)

    def _on_editlang_clicked(self, button):
        """Override the plural information of the selected target language,
        for files that don't declare their own."""
        code = self.select_dialog.get_selected_target_lang()
        if code not in LanguageModel.languages:
            return
        name, nplurals, plural = LanguageModel.languages[code]
        if not self.add_dialog.run_edit(name, code, nplurals, plural):
            return

        LanguageModel.languages[code] = (name, self.add_dialog.nplurals, self.add_dialog.plural)
        if code not in self.controller.new_langs:
            self.controller.new_langs.append(code)
        self.controller.save_new_langs()
        if code == self.controller.target_lang.code:
            self.controller.target_lang = code

    def _on_button_toggled(self, popupbutton):
        if not popupbutton.get_active():
            return
        detected = self.controller.get_detected_langs()
        if detected and len(detected) == 2 and detected[0] and detected[1]:
            logging.debug("Detected language pair: %s -> %s" % (detected[0].code, detected[1].code))
            if detected not in self.controller.recent_pairs:
                if len(self.controller.recent_pairs) >= self.controller.NUM_RECENT:
                    self.controller.recent_pairs[-1] = detected
                else:
                    self.controller.recent_pairs.append(detected)
        self.update_recent_pairs()

    def _on_other_activated(self, menuitem):
        if not getattr(self, 'select_dialog', None):
            self._create_dialogs()
        if self.select_dialog.run(
            self.controller.source_lang.code, self.controller.target_lang.code
        ):
            self.controller.set_language_pair(
                self.select_dialog.get_selected_source_lang(),
                self.select_dialog.get_selected_target_lang(),
            )
        self.controller.main_controller.unit_controller.view.targets[0].grab_focus()

    def _on_pairitem_activated(self, menuitem, item_n):
        logging.debug(
            'Selected language pair: %s' % (self.recent_items[item_n].get_child().get_text())
        )
        pair = self.controller.recent_pairs[item_n]
        self.controller.set_language_pair(*pair)
        self.controller.main_controller.unit_controller.view.targets[0].grab_focus()
