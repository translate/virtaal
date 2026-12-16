#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository import Gdk, GLib, GObject, Gtk

from virtaal.common.utils import collation_key
from virtaal.views.baseview import BaseView


class LanguageSelectDialog:
    """
    Represents and manages an instance of the dialog used for language-selection.
    """

    # INITIALIZERS #
    def __init__(self, languages, parent=None):
        super().__init__()

        self.gui = BaseView.load_builder_file(
            ["virtaal", "virtaal.ui"], root='LanguageSelector', domain='virtaal'
        )

        self._get_widgets()
        self._init_treeviews()
        self.update_languages(languages)

        if isinstance(parent, Gtk.Widget):
            self.dialog.set_transient_for(parent)
            self.dialog.set_icon(parent.get_toplevel().get_icon())

    def _get_widgets(self):
        """Load the GtkBuilder file and get the widgets we would like to use."""
        widget_names = (
            'btn_add',
            'btn_cancel',
            'btn_edit',
            'btn_ok',
            'tvw_sourcelang',
            'tvw_targetlang',
        )

        for name in widget_names:
            setattr(self, name, self.gui.get_object(name))

        self.dialog = self.gui.get_object('LanguageSelector')

        self.btn_ok.connect('clicked', lambda *args: self.dialog.response(Gtk.ResponseType.OK))
        self.btn_cancel.connect(
            'clicked', lambda *args: self.dialog.response(Gtk.ResponseType.CANCEL)
        )
        for treeview in (self.tvw_sourcelang, self.tvw_targetlang):
            treeview.connect('row-activated', self._on_row_activated)

    def _init_treeviews(self):
        # The .ui file marks these focusable, swallowing Tab/Down meant
        # for the treeviews inside them.
        self.tvw_sourcelang.get_parent().set_can_focus(False)
        self.tvw_targetlang.get_parent().set_can_focus(False)

        self.lst_langs_src = Gtk.ListStore(GObject.TYPE_STRING, GObject.TYPE_STRING)
        self.lst_langs_tgt = Gtk.ListStore(GObject.TYPE_STRING, GObject.TYPE_STRING)
        self.tvw_sourcelang.set_model(self.lst_langs_src)
        self.tvw_targetlang.set_model(self.lst_langs_tgt)

        def searchfunc(model, column, key, iter):
            if model.get_value(iter, 0).lower().startswith(key.lower()) or model.get_value(
                iter, 1
            ).lower().startswith(key.lower()):
                return False
            return True

        self.tvw_sourcelang.set_search_equal_func(searchfunc)
        self.tvw_targetlang.set_search_equal_func(searchfunc)

        cell = Gtk.CellRendererText()
        col = Gtk.TreeViewColumn(_('Language'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'text', 0)
        col.set_sort_column_id(0)
        self.tvw_sourcelang.append_column(col)

        cell = Gtk.CellRendererText()
        col = Gtk.TreeViewColumn(_('Language'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'text', 0)
        col.set_sort_column_id(0)
        self.tvw_targetlang.append_column(col)

        cell = Gtk.CellRendererText()
        # l10n: This is the column heading for the language code
        col = Gtk.TreeViewColumn(_('Code'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'text', 1)
        col.set_sort_column_id(1)
        self.tvw_sourcelang.append_column(col)

        cell = Gtk.CellRendererText()
        col = Gtk.TreeViewColumn(_('Code'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'text', 1)
        col.set_sort_column_id(1)
        self.tvw_targetlang.append_column(col)

        def sortfunc(model, iter1, iter2, col):
            key1 = collation_key(model.get_value(iter1, col))
            key2 = collation_key(model.get_value(iter2, col))
            return (key1 > key2) - (key1 < key2)

        self.lst_langs_src.set_sort_func(0, sortfunc, 0)
        self.lst_langs_src.set_sort_func(1, sortfunc, 1)
        self.lst_langs_tgt.set_sort_func(0, sortfunc, 0)
        self.lst_langs_tgt.set_sort_func(1, sortfunc, 1)

    # ACCESSORS #
    def get_selected_source_lang(self):
        model, i = self.tvw_sourcelang.get_selection().get_selected()
        if i is not None and model.iter_is_valid(i):
            return model.get_value(i, 1)
        return ''

    def get_selected_target_lang(self):
        model, i = self.tvw_targetlang.get_selection().get_selected()
        if i is not None and model.iter_is_valid(i):
            return model.get_value(i, 1)
        return ''

    # METHODS #
    def clear_langs(self):
        self.lst_langs_src.clear()
        self.lst_langs_tgt.clear()

    def run(self, srclang, tgtlang):
        self.curr_srclang = srclang
        self.curr_tgtlang = tgtlang

        self._select_lang(self.tvw_sourcelang, srclang)
        self._select_lang(self.tvw_targetlang, tgtlang)

        self.tvw_targetlang.grab_focus()
        # present() only raises/focuses an already-realized window -
        # show() explicitly first, run() alone doesn't guarantee that.
        self.dialog.show()
        self.dialog.present()
        transient_for = self.dialog.get_transient_for()
        response = self.dialog.run() == Gtk.ResponseType.OK
        self.dialog.hide()
        if transient_for is not None:
            GLib.idle_add(transient_for.present)
        return response

    def update_languages(self, langs):
        selected_srccode = self.get_selected_source_lang()
        selected_tgtcode = self.get_selected_target_lang()

        for lang in langs:
            self.lst_langs_src.append([lang.name, lang.code])
            self.lst_langs_tgt.append([lang.name, lang.code])

        if selected_srccode:
            self._select_lang(self.tvw_sourcelang, selected_srccode)
        else:
            self._select_lang(self.tvw_sourcelang, getattr(self, 'curr_srclang', 'en'))
        if selected_tgtcode:
            self._select_lang(self.tvw_targetlang, selected_tgtcode)
        else:
            self._select_lang(self.tvw_targetlang, getattr(self, 'curr_tgtlang', 'en'))

    def _on_row_activated(self, treeview, path, column):
        # Enter accepts; a double-click only picks one half of the pair.
        event = Gtk.get_current_event()
        if event is not None and event.type != Gdk.EventType.KEY_PRESS:
            return
        self.dialog.response(Gtk.ResponseType.OK)

    def select_target_lang(self, langcode):
        self._select_lang(self.tvw_targetlang, langcode)
        self.tvw_targetlang.grab_focus()

    def _select_lang(self, treeview, langcode):
        model = treeview.get_model()
        i = model.get_iter_first()
        while i is not None and model.iter_is_valid(i):
            if model.get_value(i, 1) == langcode:
                break
            i = model.iter_next(i)

        if i is None or not model.iter_is_valid(i):
            return

        path = model.get_path(i)
        treeview.set_cursor(path)
        treeview.scroll_to_cell(path)
