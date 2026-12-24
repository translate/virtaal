#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""The Local Translation Memory dialog: the files in the local TM, per
language pair, to remove or export."""

import os

from gi.repository import GLib, GObject, Gtk, Pango

from virtaal.common import pan_app
from virtaal.common.pan_app import ngettext
from virtaal.support import tmdb
from virtaal.views.baseview import run_dialog
from virtaal.views.mainview import run_native

(
    COL_STORE,
    COL_NAME,
    COL_TOOLTIP,
    COL_EXISTS,
    COL_PAIR,
    COL_UNITS,
    COL_UPDATED,
    COL_TIME,
    COL_KIND,
    COL_PAIR_CODES,
) = range(10)

RESPONSE_REMOVE = 1
RESPONSE_EXPORT_ALL = 2
RESPONSE_EXPORT_SELECTED = 3
RESPONSE_SHOW_IN_FOLDER = 4


def _gtk_text(msgid):
    """GTK's own translation of msgid, kept out of virtaal.pot."""
    return GLib.dgettext('gtk30', msgid)


def store_name(store):
    """The store's name as the dialog shows it."""
    if store['kind'] == tmdb.STORE_LEGACY:
        return _('Earlier translations (file not recorded)')
    name = os.path.basename(store['path'])
    if store['member']:
        name += ':' + store['member']
    return name


def _kind_name(kind):
    return {tmdb.STORE_SAVED: _('Saved'), tmdb.STORE_IMPORTED: _('Imported')}.get(kind, '')


def _date(timestamp):
    """The day of timestamp as the UI language writes a date."""
    if not timestamp:
        return ''
    import datetime

    from babel.dates import format_date

    from virtaal.support.libi18n.numbers import localise_digits, ui_locale

    locale = ui_locale()
    when = datetime.date.fromtimestamp(timestamp)
    return localise_digits(format_date(when, 'medium', locale=locale), locale)


def _pair_name(pair):
    """The language pair by the languages' names."""
    from virtaal.models.langmodel import LanguageModel

    return '%s → %s' % (
        LanguageModel(pair['source_lang']).name,
        LanguageModel(pair['target_lang']).name,
    )


# What an export of several language pairs offers to save as.
MIXED_EXPORT_NAME = 'translation-memory.tmx'


def merge_tmx(files):
    """One TMX holding every <tu> of the TMX C{files} (bytes), each once."""
    if len(files) == 1:
        return files[0]
    from lxml import etree

    root = None
    seen = set()
    srclangs = set()
    for data in files:
        tree = etree.fromstring(data)
        header = tree.find('header')
        srclangs.add(header.get('srclang') if header is not None else None)
        if root is None:
            root, body = tree, tree.find('body')
            seen.update(etree.tostring(tu, with_tail=False) for tu in body)
            continue
        for tu in tree.find('body'):
            key = etree.tostring(tu, with_tail=False)
            if key not in seen:
                seen.add(key)
                body.append(tu)
    if len(srclangs) > 1 and root.find('header') is not None:
        # Units of several source languages.
        root.find('header').set('srclang', '*all*')
    return etree.tostring(root.getroottree(), xml_declaration=True, encoding='UTF-8')


def export_name(store, source_lang, target_lang):
    """The file name to offer for exporting C{store} (all of the pair's
    translations if None): its name without its extension, and .tmx."""
    if store is not None:
        stem = os.path.splitext(os.path.basename(store['member'] or store['path']))[0]
        if stem:
            return '%s.tmx' % stem
    return '%s-%s.tmx' % (source_lang, target_lang)


def glossary_link():
    from virtaal.support import ms_glossary, openmailto

    link = Gtk.LinkButton.new_with_label(
        ms_glossary.DOWNLOAD_URL,
        # l10n: A link in the Local Translation Memory window to the page where
        # Microsoft offers its translations of its software for download, to
        # import with File > Import into Translation Memory
        _("Get Microsoft's UI strings glossaries"),
    )
    link.connect('activate-link', lambda button: openmailto.open(button.get_uri()) or True)
    return link


class LocalTMDialog:
    """Lists what each file added to the local TM C{model}, per language
    pair, and removes or exports it."""

    def __init__(self, model, parent=None):
        self.model = model
        self.mainview = model.controller.main_controller.view
        self._closed = False
        # A removal under way: Remove waits for it.
        self._removing = False

        self.dialog = Gtk.Dialog(
            title=model.display_name,
            transient_for=parent or self.mainview.main_window,
            modal=True,
        )
        self.dialog.set_default_size(820, 400)
        self.btn_remove = self.dialog.add_button(_('_Remove'), RESPONSE_REMOVE)
        self.btn_export_all = self.dialog.add_button(
            # l10n: Saves every translation of the selected language pairs as TMX
            _('Export _All…'),
            RESPONSE_EXPORT_ALL,
        )
        self.btn_export_selected = self.dialog.add_button(
            # l10n: Saves the selected files' translations as TMX
            _('Export _Selected…'),
            RESPONSE_EXPORT_SELECTED,
        )
        self.dialog.add_button(_('_Close'), Gtk.ResponseType.CLOSE)
        self.dialog.connect('response', self._on_response)

        self.liststore = Gtk.ListStore(
            object, str, str, bool, str, int, str, GObject.TYPE_INT64, str, str
        )
        self.treeview = Gtk.TreeView(model=self.liststore)
        self.treeview.set_tooltip_column(COL_TOOLTIP)
        self.treeview.get_accessible().set_name(model.display_name)
        self._add_columns()
        selection = self.treeview.get_selection()
        # Shift- and Ctrl-click (Cmd-click on macOS) pick several files.
        selection.set_mode(Gtk.SelectionMode.MULTIPLE)
        selection.connect('changed', self._on_selection_changed)
        self.treeview.connect('button-press-event', self._on_treeview_button_press)

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_shadow_type(Gtk.ShadowType.IN)
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(self.treeview)

        # What an export or a failure did, in this window rather than
        # behind it.
        self.infobar = Gtk.InfoBar()
        self.infobar.set_show_close_button(True)
        self.notice = Gtk.Label()
        self.notice.set_selectable(True)
        self.notice.set_line_wrap(True)
        self.notice.set_xalign(0)
        self.infobar.get_content_area().pack_start(self.notice, True, True, 0)
        self.btn_show_in_folder = self.infobar.add_button(
            # l10n: Shows the exported file in the file manager (Finder, Explorer)
            _('Show in _Folder'),
            RESPONSE_SHOW_IN_FOLDER,
        )
        self.infobar.connect('response', self._on_infobar_response)
        self._notice_path = None

        content = self.dialog.get_content_area()
        content.set_border_width(6)
        content.set_spacing(6)
        content.pack_start(self.infobar, False, False, 0)
        content.pack_start(scrolled, True, True, 0)
        self.glossary_link = glossary_link()
        self.glossary_link.set_halign(Gtk.Align.START)
        content.pack_start(self.glossary_link, False, False, 0)
        self._update_buttons()

    def _add_columns(self):
        def column(title, col, expand=False, numeric=False, sort_col=None, **attributes):
            renderer = Gtk.CellRendererText()
            if numeric:
                renderer.set_property('xalign', 1.0)
            if expand:
                renderer.set_property('ellipsize', Pango.EllipsizeMode.END)
            tvcol = Gtk.TreeViewColumn(title, renderer, text=col, **attributes)
            tvcol.set_resizable(True)
            tvcol.set_expand(expand)
            tvcol.set_sort_column_id(col if sort_col is None else sort_col)
            self.treeview.append_column(tvcol)
            return tvcol

        column(_('File'), COL_NAME, expand=True, sensitive=COL_EXISTS).set_min_width(280)
        column(_('Languages'), COL_PAIR, sort_col=COL_PAIR_CODES)
        column(_('Translations'), COL_UNITS, numeric=True)
        column(_('Last updated'), COL_UPDATED, sort_col=COL_TIME)
        column(
            _(
                # l10n: Column heading: how a file came into the translation
                # memory, "Saved" (by saving it) or "Imported"
                'Type'
            ),
            COL_KIND,
        )

    # METHODS #
    def show(self):
        self.dialog.show_all()
        self.infobar.hide()
        self.refresh()

    def refresh(self):
        """Ask the local TM for its stores again."""
        self.model.list_stores(
            self._fill, lambda: self._error(_("Couldn't read the local translation memory."))
        )

    def _fill(self, stores):
        if self._closed:
            return
        self.liststore.clear()
        for store in stores:
            name = store_name(store)
            exists = store['exists'] is not False
            if not exists:
                name = _(
                    # l10n: A file in the translation memory that is no longer on disk
                    '%(file)s (file not found)'
                ) % {'file': name}
            tooltip = GLib.markup_escape_text(store['path'])
            for pair in store['pairs']:
                updated = pair['updated'] or store['updated'] or 0
                self.liststore.append(
                    [
                        (store, pair),
                        name,
                        tooltip,
                        exists,
                        _pair_name(pair),
                        pair['units'],
                        _date(updated),
                        updated,
                        _kind_name(store['kind']),
                        '%s\t%s' % (pair['source_lang'], pair['target_lang']),
                    ]
                )
        self._update_buttons()

    def selected(self):
        """The selected rows' (store, pair)s, in the list's order."""
        liststore, paths = self.treeview.get_selection().get_selected_rows()
        return [liststore[path][COL_STORE] for path in paths]

    def _update_buttons(self):
        selected = bool(self.selected())
        self.btn_remove.set_sensitive(selected and not self._removing)
        self.btn_export_all.set_sensitive(len(self.liststore) > 0)
        self.btn_export_selected.set_sensitive(selected)

    def _show_notice(self, message_type, text, path=None):
        """C{text} at the top of the window; with C{path}, a file Show in
        Folder shows."""
        self._notice_path = path
        self.infobar.set_message_type(message_type)
        self.notice.set_text(text)
        self.infobar.show_all()
        self.btn_show_in_folder.set_visible(path is not None)

    def _error(self, message, after_closing=False):
        """Show C{message} in the window; with C{after_closing}, over the
        main window once this one has closed, else not at all then."""
        if not self._closed:
            self._show_notice(Gtk.MessageType.ERROR, message)
            return
        if not after_closing:
            return

        def show():
            # Not from inside the HTTP client's callback: the error dialog
            # runs a main loop of its own.
            self.mainview.show_error_dialog(message=message)
            return False

        GLib.idle_add(show)

    # Remove #
    def confirm_remove(self, rows):
        """Whether the user wants the selected files' translations removed:
        C{rows} are their (store, pair)s."""
        units = sum(pair['units'] for _store, pair in rows)
        if len(rows) == 1:
            ((store, _pair),) = rows
            text = ngettext(
                # l10n: %(file)s is a file name, or "Earlier translations (file not recorded)"
                "Remove %(count)d translation from '%(file)s'?",
                "Remove %(count)d translations from '%(file)s'?",
                units,
            ) % {'count': units, 'file': store_name(store)}
        else:
            text = ngettext(
                # l10n: Several files are selected in the list; %(count)d is
                # how many translations they added together
                "Remove %(count)d translation from the selected files?",
                "Remove %(count)d translations from the selected files?",
                units,
            ) % {'count': units}
        dialog = Gtk.MessageDialog(
            transient_for=self.dialog,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
            text=text,
        )
        dialog.format_secondary_text(
            _('Translations another file also added stay in the translation memory.')
        )
        dialog.add_button(_gtk_text('_Cancel'), Gtk.ResponseType.CANCEL)
        dialog.add_button(_('_Remove'), Gtk.ResponseType.ACCEPT)
        dialog.set_default_response(Gtk.ResponseType.CANCEL)
        try:
            return run_dialog(dialog) == Gtk.ResponseType.ACCEPT
        finally:
            dialog.destroy()

    def remove_selected(self):
        rows = self.selected()
        if not rows or self._removing:
            return
        if not self.confirm_remove(rows):
            return
        waiting = [len(rows)]
        failed = []

        def finished():
            waiting[0] -= 1
            if waiting[0]:
                return
            self._removing = False
            if len(failed) < len(rows):
                self.model.controller.local_tm_changed()
            if not self._closed:
                self._update_buttons()
                if len(failed) < len(rows):
                    self.refresh()
            if failed:
                self._error(
                    '\n'.join(
                        _("Couldn't remove '%(file)s' from the translation memory.")
                        % {'file': store_name(store)}
                        for store in failed
                    ),
                    after_closing=True,
                )

        self._removing = True
        self._update_buttons()
        for store, pair in rows:
            self.model.remove_store(
                store['path'],
                store['member'],
                pair['source_lang'],
                pair['target_lang'],
                lambda _count: finished(),
                lambda store=store: failed.append(store) or finished(),
            )

    # Export #
    def choose_export_file(self, default_name):
        """The file the user picks to export to, or None if cancelled."""
        # Native, as File > Save's: the platform's own picker. Nothing may
        # be added to it, or macOS falls back to GTK's own dialog. No
        # filter either: macOS adds a filter's extension to the name.
        chooser = Gtk.FileChooserNative.new(
            _('Export Translation Memory'), self.dialog, Gtk.FileChooserAction.SAVE, None, None
        )
        chooser.set_modal(True)
        chooser.set_do_overwrite_confirmation(True)
        last_dir = pan_app.settings.general['lastdir'] or ''
        if os.path.isdir(last_dir):
            chooser.set_current_folder(last_dir)
        chooser.set_current_name(default_name)
        try:
            if run_native(chooser) != Gtk.ResponseType.ACCEPT:
                return None
            filename = chooser.get_filename()
        finally:
            chooser.destroy()
        pan_app.settings.general['lastdir'] = os.path.dirname(filename)
        return filename

    def export(self, selected_only):
        """Export as TMX the selected files' translations, with
        C{selected_only}, else all of their language pairs' (the current
        pair's with none selected), several of either into one file."""
        rows = self.selected()
        if selected_only and not rows:
            return
        pairs = list(dict.fromkeys((p['source_lang'], p['target_lang']) for _s, p in rows))
        if not pairs:
            pairs = [(self.model.source_lang, self.model.target_lang)]
        if selected_only:
            requests = [
                (p['source_lang'], p['target_lang'], store['path'], store['member'])
                for store, p in rows
            ]
        else:
            requests = [(source, target, None, '') for source, target in pairs]
        if selected_only and len(rows) == 1:
            name = export_name(rows[0][0], *pairs[0])
        elif len(pairs) == 1:
            name = export_name(None, *pairs[0])
        else:
            name = MIXED_EXPORT_NAME
        filename = self.choose_export_file(name)
        # The chooser leaves the main window in front on some desktops.
        self.dialog.present()
        if filename is None:
            return
        replies = [None] * len(requests)
        waiting = [len(requests)]
        broken = []

        def failed():
            if broken:
                return
            broken.append(True)
            self._error(
                _("Couldn't export the translation memory to '%(file)s'.") % {'file': filename},
                after_closing=True,
            )

        def arrived(index, data):
            replies[index] = data
            waiting[0] -= 1
            if not waiting[0] and not broken:
                write(merge_tmx(replies))

        def write(data):
            try:
                with open(filename, 'wb') as f:
                    f.write(data)
            except OSError:
                failed()
                return
            text = _("Exported the translation memory to '%(file)s'.") % {'file': filename}
            if self._closed:
                self.mainview.show_info_notice(text)
            else:
                self._show_notice(Gtk.MessageType.INFO, text, path=filename)

        for index, (source, target, path, member) in enumerate(requests):
            self.model.export_tmx(
                source,
                target,
                lambda data, index=index: arrived(index, data),
                failed,
                path=path,
                member=member,
            )

    # EVENT HANDLERS #
    def _on_selection_changed(self, _selection):
        self._update_buttons()

    def _on_treeview_button_press(self, treeview, event):
        # A click below the rows clears the selection.
        if event.button == 1 and treeview.get_path_at_pos(int(event.x), int(event.y)) is None:
            treeview.get_selection().unselect_all()
        return False

    def _on_infobar_response(self, infobar, response):
        if response == RESPONSE_SHOW_IN_FOLDER:
            from virtaal.support import reveal

            reveal.show_in_folder(self._notice_path)
        else:
            infobar.hide()

    def _on_response(self, dialog, response):
        if response == RESPONSE_REMOVE:
            self.remove_selected()
        elif response == RESPONSE_EXPORT_ALL:
            self.export(selected_only=False)
        elif response == RESPONSE_EXPORT_SELECTED:
            self.export(selected_only=True)
        else:
            self._closed = True
            dialog.destroy()
