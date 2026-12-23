#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os

from gi.repository import Gdk, GLib, Gtk, Pango
from translate.storage import factory as store_factory

from virtaal.common import SignalTracker, pan_app
from virtaal.common.utils import collation_key
from virtaal.support.multiterm import MissingReaderError
from virtaal.support.trados_compat import TERMINOLOGY_FORMATS
from virtaal.views.baseview import BaseView
from virtaal.views.mainview import run_native
from virtaal.views.theme import current_theme, set_widget_bg_color
from virtaal.views.widgets.wordatcursor import WordAtCursorSelector

from .extendable import is_extendable


class LocalFileView:
    """
    Class that manages the localfile terminology plug-in's GUI presence and interaction.
    """

    # INITIALIZERS #
    def __init__(self, model):
        self.term_model = model
        self.controller = model.controller
        self.mainview = model.controller.main_controller.view
        self._signal_tracker = SignalTracker()
        self._word_selector = WordAtCursorSelector()
        self._setup_menus()
        self._connect_context_menu()
        self._addterm = None
        self._fileselect = None

    # METHODS #
    def _connect_context_menu(self):
        unitview = self.controller.main_controller.unit_controller.view
        self._word_selector.connect_unit_textboxes(
            self._signal_tracker, unitview, self._on_populate_popup
        )

    def _setup_menus(self):
        mnu_transfer = self.mainview.gui.get_object('mnu_placnext')
        self.mnui_edit = self.mainview.gui.get_object('menuitem_edit')
        self.menu = self.mnui_edit.get_submenu()

        self.mnu_select_files, _menu = self.mainview.find_menu_item(
            _('Terminology _Files…'), self.mnui_edit
        )
        if not self.mnu_select_files:
            self.mnu_select_files = self.mainview.append_menu_item(
                _('Terminology _Files…'), self.mnui_edit, after=mnu_transfer
            )
        self._signal_tracker.connect(self.mnu_select_files, 'activate', self._on_select_term_files)

        self.mnu_add_term, _menu = self.mainview.find_menu_item(_('Add _Term…'), self.mnui_edit)
        if not self.mnu_add_term:
            self.mnu_add_term = self.mainview.append_menu_item(
                _('Add _Term…'), self.mnui_edit, after=mnu_transfer
            )
        self._signal_tracker.connect(self.mnu_add_term, 'activate', self._on_add_term)

        Gtk.AccelMap.add_entry(
            "<Virtaal>/Terminology/Add Term", Gdk.KEY_t, Gdk.ModifierType.CONTROL_MASK
        )
        accel_group = self.menu.get_accel_group()
        if accel_group is None:
            # Attaching an already-attached group is a Gtk-CRITICAL -
            # the Edit menu usually already has one by this point.
            accel_group = Gtk.AccelGroup()
            self.mainview.add_accel_group(accel_group)
        self.mnu_add_term.set_accel_path("<Virtaal>/Terminology/Add Term")
        self.menu.set_accel_group(accel_group)
        self.mainview.sync_menubar()
        # sync_menubar() alone doesn't fire the shortcut - connect_by_path()
        # activates straight off an accel group instead, same as
        # _python_console.py/tmview.py. A group of its own, so that
        # destroy() can take it away.
        self._accel_group = Gtk.AccelGroup()
        self._accel_group.connect_by_path("<Virtaal>/Terminology/Add Term", self._on_add_term)
        self.mainview.add_accel_group(self._accel_group)

    def destroy(self):
        self._signal_tracker.disconnect_all()
        self.mainview.remove_accel_group(self._accel_group)

        # Destroyed, not only removed: a menu item keeps its accel path's
        # closure, and the native macOS menu its key equivalent.
        for item in (self.mnu_select_files, self.mnu_add_term):
            if item is not None:
                self.menu.remove(item)
                item.destroy()
        self.mainview.sync_menubar()

    # PROPERTIES #
    def _get_addterm(self):
        if not self._addterm:
            self._addterm = TermAddDialog(model=self.term_model)
        return self._addterm

    addterm = property(_get_addterm)

    def _get_fileselect(self):
        if not self._fileselect:
            self._fileselect = FileSelectDialog(model=self.term_model)
        return self._fileselect

    fileselect = property(_get_fileselect)

    # EVENT HANDLERS #
    def _on_add_term(self, *args):
        # Bound to both 'activate' and connect_by_path() - different argument counts.
        self.addterm.run(parent=self.mainview.main_window)

    def _on_select_term_files(self, menuitem):
        self.fileselect.run(parent=self.mainview.main_window)

    def _on_populate_popup(self, textbox, menu):
        selection = self._word_selector.selected_text(textbox.buffer)
        if selection is None:
            return

        label = _('Add Term "%(selection)s"…') % {'selection': selection}
        menu_item = Gtk.MenuItem(label=label)
        # Pango ellipsizes on grapheme clusters, unlike a raw string
        # slice - safer for combining marks (e.g. Arabic niqqud,
        # Devanagari conjuncts) than truncating the string ourselves.
        menu_item.get_child().set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        menu_item.get_child().set_max_width_chars(40)
        # addterm.reset() already picks up whatever's currently
        # selected in any source/target textbox - no need to pass the
        # selection through explicitly.
        menu_item.connect('activate', self._on_add_term)
        menu_item.show()

        sep = Gtk.SeparatorMenuItem()
        sep.show()
        menu.append(sep)
        menu.append(menu_item)


class FileSelectDialog:
    """
    Wrapper for the selection dialog, created in GtkBuilder, to manage the list of
    files used by this plug-in.
    """

    COL_FILE, COL_EXTEND = range(2)

    # INITIALIZERS #
    def __init__(self, model):
        self.term_model = model
        self.gui = BaseView.load_builder_file(
            ["virtaal", "virtaal.ui"], root='TermFilesDlg', domain='virtaal'
        )
        self._get_widgets()
        self._init_treeview()
        self._init_add_chooser()

    def _get_widgets(self):
        widget_names = ('btn_add_file', 'btn_remove_file', 'btn_open_termfile', 'tvw_termfiles')

        for name in widget_names:
            setattr(self, name, self.gui.get_object(name))

        self.dialog = self.gui.get_object('TermFilesDlg')
        self.btn_add_file.connect('clicked', self._on_add_file_clicked)
        self.btn_remove_file.connect('clicked', self._on_remove_file_clicked)
        self.btn_open_termfile.connect('clicked', self._on_open_termfile_clicked)
        self.tvw_termfiles.get_selection().connect('changed', self._on_selection_changed)

    def _init_treeview(self):
        # The .ui file marks this focusable, swallowing Tab/Down meant
        # for the treeview inside it.
        self.tvw_termfiles.get_parent().set_can_focus(False)

        self.lst_files = Gtk.ListStore(str, bool)
        self.tvw_termfiles.set_model(self.lst_files)

        cell = Gtk.CellRendererText()
        cell.props.ellipsize = Pango.EllipsizeMode.MIDDLE
        col = Gtk.TreeViewColumn(_('File'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'text', self.COL_FILE)
        col.set_expand(True)
        # Sized to the whole path, it pushed Extendable out of view: the
        # path is shortened to the room left instead.
        col.set_sizing(Gtk.TreeViewColumnSizing.FIXED)
        col.set_fixed_width(100)
        col.set_sort_column_id(0)
        self.tvw_termfiles.append_column(col)

        cell = Gtk.CellRendererToggle()
        cell.set_radio(True)
        cell.connect('toggled', self._on_toggle)
        col = self.col_extendable = Gtk.TreeViewColumn(_('Extendable'))
        col.pack_start(cell, True)
        col.add_attribute(cell, 'active', self.COL_EXTEND)
        col.set_cell_data_func(cell, self._extendable_cell_data)
        col.set_expand(False)
        col.set_min_width(90)  # wide enough for the header label itself
        self.tvw_termfiles.append_column(col)
        self.tvw_termfiles.set_has_tooltip(True)
        self.tvw_termfiles.connect('query-tooltip', self._on_query_tooltip)

        extend_file = self.term_model.config.get('extendfile', '')
        files = self.term_model.config['files']
        for f in files:
            # One that can no longer be written to is replaced below.
            self.lst_files.append([f, f == extend_file and is_extendable(f)])

        # If there was no extend file, select the first one Add Term can save to.
        for row in self.lst_files:
            if row[self.COL_EXTEND]:
                break
        else:
            row = self._first_extendable_row()
            if row is not None:
                row[self.COL_EXTEND] = True
                self.term_model.config['extendfile'] = row[self.COL_FILE]
                self.term_model.save_config()

    def _first_extendable_row(self):
        return next((row for row in self.lst_files if is_extendable(row[self.COL_FILE])), None)

    def _extendable_cell_data(self, column, cell, model, itr, data=None):
        # A read-only termbase can't be the file Add Term saves to.
        extendable = is_extendable(model.get_value(itr, self.COL_FILE))
        cell.set_property('activatable', extendable)
        cell.set_property('visible', extendable)

    def _on_query_tooltip(self, treeview, x, y, keyboard_mode, tooltip):
        hit, bin_x, bin_y, model, path, itr = treeview.get_tooltip_context(x, y, keyboard_mode)
        if not hit or is_extendable(model.get_value(itr, self.COL_FILE)):
            return False
        if not keyboard_mode:
            at = treeview.get_path_at_pos(bin_x, bin_y)
            if at is None or at[1] is not self.col_extendable:
                return False
        # l10n: Shown over a terminology file that new terms can't be saved to
        tooltip.set_text(_("This glossary can't be changed"))
        treeview.set_tooltip_cell(tooltip, path, self.col_extendable, None)
        return True

    def _init_add_chooser(self):
        # Extensions only, as for File > Open: a mime type filter makes
        # Windows use GTK's own dialog (#4712).
        dlg = Gtk.FileChooserNative.new(
            _('Add Files'),
            self.dialog,
            Gtk.FileChooserAction.OPEN,
            None,
            None,
        )
        all_supported_filter = Gtk.FileFilter()
        all_supported_filter.set_name(_("All Supported Files"))
        dlg.add_filter(all_supported_filter)
        formats = list(store_factory.supported_files())
        formats += [(name, extensions, []) for name, extensions in TERMINOLOGY_FORMATS]
        supported_files_dict = dict(
            [(_(name), (extension, mimetype)) for name, extension, mimetype in formats]
        )
        supported_file_names = list(supported_files_dict.keys())
        supported_file_names.sort(key=collation_key)
        for name in supported_file_names:
            extensions, mimetypes = supported_files_dict[name]
            # Only CSV with source and target headers loads correctly.
            if "csv" in extensions:
                continue
            new_filter = Gtk.FileFilter()
            new_filter.set_name(name)
            if extensions:
                for extension in extensions:
                    new_filter.add_pattern("*." + extension)
                    all_supported_filter.add_pattern("*." + extension)
                    for compress_extension in store_factory.decompressclass.keys():
                        new_filter.add_pattern("*.%s.%s" % (extension, compress_extension))
                        all_supported_filter.add_pattern(
                            "*.%s.%s" % (extension, compress_extension)
                        )
            dlg.add_filter(new_filter)
        all_filter = Gtk.FileFilter()
        all_filter.set_name(_("All Files"))
        all_filter.add_pattern("*")
        dlg.add_filter(all_filter)
        dlg.set_select_multiple(True)

        self.add_chooser = dlg

    # METHODS #
    def clear_selection(self):
        self.tvw_termfiles.get_selection().unselect_all()

    def run(self, parent=None):
        if isinstance(parent, Gtk.Widget):
            self.dialog.set_transient_for(parent)

        self.clear_selection()

        self.dialog.show_all()
        self.dialog.present()
        transient_for = self.dialog.get_transient_for()
        self.dialog.run()
        self.dialog.hide()
        if transient_for is not None:
            GLib.idle_add(transient_for.present)

    def _add_files(self, filenames):
        if filenames:
            pan_app.settings.general["lastdir"] = os.path.dirname(filenames[0])
        currfiles = [row[self.COL_FILE] for row in self.lst_files]
        errors = []
        for filename in filenames:
            if filename in currfiles:
                continue
            # Try and open filename as a translation store
            try:
                if not os.path.isfile(filename):
                    raise OSError('"%s" is not a usable file.' % filename)
                store_factory.getobject(filename)
                currfiles.append(filename)
                self.lst_files.append([filename, False])
            except Exception as exc:
                errormsg = str(exc)
                if isinstance(exc, MissingReaderError):
                    errormsg = _(
                        # l10n: Shown when a Trados MultiTerm termbase (.sdltb) can't be
                        # read. MultiTerm XML is the name of MultiTerm's export format.
                        'Virtaal can only read this termbase with the access-parser '
                        'Python module, which is not installed. In MultiTerm, export '
                        'the termbase as MultiTerm XML and add that file instead.'
                    )
                errors.append(
                    _('Unable to load %(filename)s:\n\n%(errormsg)s')
                    % {'filename': filename, 'errormsg': errormsg}
                )

        self.term_model.config['files'] = currfiles
        self.term_model.save_config()
        self.term_model.load_files()
        if errors:
            # One dialog: closing each queues the main window's present(),
            # which the next one's main loop would run.
            self.term_model.controller.main_controller.view.show_error_dialog(
                title=_('Error opening file'), message='\n\n'.join(errors), parent=self.dialog
            )

    # EVENT HANDLERS #
    def _on_add_file_clicked(self, button):
        last_dir = pan_app.settings.general["lastdir"] or ""
        if os.path.isdir(last_dir):
            self.add_chooser.set_current_folder(last_dir)
        response = run_native(self.add_chooser)
        self.add_chooser.hide()

        # GtkFileChooserNative returns ACCEPT on a real accept, never OK.
        if response == Gtk.ResponseType.ACCEPT:
            self._add_files(self.add_chooser.get_filenames())
        # Queued after any error dialog has closed, or its main loop
        # would run this and take the focus from it.
        GLib.idle_add(self.dialog.present)

    def _on_remove_file_clicked(self, button):
        model, selected = self.tvw_termfiles.get_selection().get_selected()
        if not selected:
            return

        remfile = model.get_value(selected, self.COL_FILE)
        extend = model.get_value(selected, self.COL_EXTEND)
        self.term_model.config['files'].remove(remfile)
        model.remove(selected)

        if extend:
            self.term_model.config['extendfile'] = ''
            row = self._first_extendable_row()
            if row is not None:
                row[self.COL_EXTEND] = True
                self.term_model.config['extendfile'] = row[self.COL_FILE]

        self.term_model.save_config()
        self.term_model.load_files()

    def _on_open_termfile_clicked(self, button):
        selection = self.tvw_termfiles.get_selection()
        model, itr = selection.get_selected()
        if itr is None:
            return
        selected_file = model.get_value(itr, self.COL_FILE)
        self.term_model.controller.main_controller.open_file(selected_file)

    def _on_selection_changed(self, treesel):
        model, itr = treesel.get_selected()
        enabled = itr is not None
        self.btn_open_termfile.set_sensitive(enabled)
        self.btn_remove_file.set_sensitive(enabled)

    def _on_toggle(self, renderer, path):
        toggled_file = self.lst_files.get_value(self.lst_files.get_iter(path), self.COL_FILE)
        if not is_extendable(toggled_file):
            return

        itr = self.lst_files.get_iter_first()
        while itr is not None and self.lst_files.iter_is_valid(itr):
            self.lst_files.set_value(
                itr, self.COL_EXTEND, self.lst_files.get_value(itr, self.COL_FILE) == toggled_file
            )
            itr = self.lst_files.iter_next(itr)

        self.term_model.config['extendfile'] = toggled_file
        self.term_model.save_config()


class TermAddDialog:
    """
    Wrapper for the dialog used to add a new term to the terminology file.
    """

    # INITIALIZERS #
    def __init__(self, model):
        self.term_model = model
        self.lang_controller = model.controller.main_controller.lang_controller
        self.unit_controller = model.controller.main_controller.unit_controller

        self.gui = BaseView.load_builder_file(
            ["virtaal", "virtaal.ui"], root='TermAddDlg', domain='virtaal'
        )
        self._get_widgets()

    def _get_widgets(self):
        widget_names = (
            'btn_add_term',
            'cmb_termfile',
            'eb_add_term_errors',
            'ent_source',
            'ent_target',
            'lbl_add_term_errors',
            'lbl_srclang',
            'lbl_tgtlang',
            'txt_comment',
        )

        for name in widget_names:
            setattr(self, name, self.gui.get_object(name))

        self.dialog = self.gui.get_object('TermAddDlg')
        self.dialog.set_default_response(Gtk.ResponseType.OK)

        self.lst_termfiles = Gtk.ListStore(str)
        self.cmb_termfile.set_model(self.lst_termfiles)
        cellr = self.cmb_termfile.get_cells()[0]
        cellr.props.ellipsize = Pango.EllipsizeMode.MIDDLE
        cellr.props.max_width_chars = 50
        self.cmb_termfile.connect('changed', self._on_termfile_changed)

        self.ent_source.connect('changed', self._on_entry_changed)
        self.ent_target.connect('changed', self._on_entry_changed)

    # METHODS #
    def add_term_unit(self, source, target):
        filename = self.cmb_termfile.get_active_text()
        if not filename:
            # No termbase Add Term can save to.
            return False
        store = self.term_model.get_store_for_filename(filename)
        if store is None:
            import logging

            logging.debug('No terminology store to extend :(')
            return
        buff = self.txt_comment.get_buffer()
        comments = buff.get_text(buff.get_start_iter(), buff.get_end_iter(), True)
        try:
            unit = self.term_model.add_term(store, source, target, comments)
        except Exception as exc:
            if isinstance(exc, OSError):
                message = _(
                    "Could not save file.\n\n%(error_message)s\n\nTry saving to a different location."
                )
            else:
                import logging

                logging.exception('TermAddDialog.add_term_unit(filename="%s")' % filename)
                message = _("Could not save file.\n\n%(error_message)s")
            self.term_model.controller.main_controller.show_error(
                message % {'error_message': str(exc)}, parent=self.dialog
            )
            GLib.idle_add(self.dialog.present)
            return False
        if unit is not None:
            self.term_model.controller.rescan_current_unit()
        return True

    def reset(self):
        unitview = self.unit_controller.view

        source_text = ''
        for src in unitview.sources:
            selection = src.buffer.get_selection_bounds()
            if selection:
                source_text = src.get_text(*selection)
                break

        from virtaal.views import rendering

        rendering.set_widget_font(self.ent_source, rendering.get_source_font_description())
        self.ent_source.set_text(source_text.strip())
        srclang = self.lang_controller.source_lang.code
        self.ent_source.get_pango_context().set_language(rendering.get_language(srclang))

        target_text = ''
        for tgt in unitview.targets:
            selection = tgt.buffer.get_selection_bounds()
            if selection:
                target_text = tgt.get_text(*selection)
                break
        rendering.set_widget_font(self.ent_target, rendering.get_target_font_description())
        self.ent_target.set_text(target_text.strip())
        tgtlang = self.lang_controller.target_lang.code
        self.ent_target.get_pango_context().set_language(rendering.get_language(tgtlang))

        self.txt_comment.get_buffer().set_text('')

        self.eb_add_term_errors.hide()
        self.btn_add_term.props.sensitive = True
        self.lbl_srclang.set_text_with_mnemonic(
            _('_Source term — %(langname)s') % {'langname': self.lang_controller.source_lang.name}
        )
        self.lbl_tgtlang.set_text_with_mnemonic(
            _('_Target term — %(langname)s') % {'langname': self.lang_controller.target_lang.name}
        )

        self.lst_termfiles.clear()

        extendfile = self.term_model.config.get('extendfile', None)
        select_index = -1
        i = 0
        for f in self.term_model.config['files']:
            if not is_extendable(f):
                continue
            if f == extendfile:
                select_index = i
            self.lst_termfiles.append([f])
            i += 1

        if len(self.lst_termfiles):
            self.cmb_termfile.set_active(max(select_index, 0))

    def run(self, parent=None):
        self.reset()

        if isinstance(parent, Gtk.Widget):
            self.dialog.set_transient_for(parent)

        self.dialog.show()
        self.dialog.present()
        transient_for = self.dialog.get_transient_for()
        self._on_entry_changed(None)
        self.ent_source.grab_focus()
        while True:
            response = self.dialog.run()
            if response != Gtk.ResponseType.OK:
                break
            # Stay open on a failed save so the term isn't lost.
            if (
                self.add_term_unit(self.ent_source.get_text(), self.ent_target.get_text())
                is not False
            ):
                break
        self.dialog.hide()
        if transient_for is not None:
            GLib.idle_add(transient_for.present)

    # EVENT HANDLERS #
    def _on_termfile_changed(self, combo):
        combo.set_tooltip_text(combo.get_active_text())

    def _on_entry_changed(self, entry):
        self.btn_add_term.props.sensitive = len(self.lst_termfiles) > 0
        self.eb_add_term_errors.hide()

        src_text = self.ent_source.get_text()
        tgt_text = self.ent_target.get_text()

        if not src_text.strip():
            # An empty source would be saved as a second header in a PO
            # glossary, and a blank one matches the header (#4334).
            self.btn_add_term.props.sensitive = False
            return

        if not tgt_text.strip():
            # Still show the source's existing translations below.
            self.btn_add_term.props.sensitive = False
        elif self.term_model.get_duplicates(src_text, tgt_text):
            self.lbl_add_term_errors.set_text(_('Identical entry already exists.'))
            set_widget_bg_color(self.eb_add_term_errors, current_theme['warning_bg'])
            self.eb_add_term_errors.show_all()
            self.btn_add_term.props.sensitive = False
            return

        same_src_units = self.term_model.get_units_with_source(src_text)
        if src_text and same_src_units:
            # We want to separate multiple terms with the correct list
            # separator for the UI language:
            from translate.lang import factory as lang_factory

            from virtaal.common.pan_app import ui_language

            separator = lang_factory.getlanguage(ui_language).listseperator

            translations = separator.join(
                [
                    # l10n: The variable is an existing term formatted for emphasis. The default is bold formatting, but you can remove/change the markup if needed. Leave it unchanged if you are unsure.
                    _('<b>%s</b>') % GLib.markup_escape_text(str(u.target), -1)
                    for u in same_src_units
                ]
            )
            errormsg = _('Existing translations: %(translations)s') % {'translations': translations}
            self.lbl_add_term_errors.set_markup(errormsg)
            set_widget_bg_color(self.eb_add_term_errors, current_theme['warning_bg'])
            self.eb_add_term_errors.show_all()
            return
