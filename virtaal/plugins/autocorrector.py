#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Contains the AutoCorrector class."""

import logging
import os
import re

from gi.repository import GLib

from virtaal.common import pan_app
from virtaal.common.langpath import is_safe_lang_code, lang_folder_name, path_inside
from virtaal.controllers.baseplugin import BasePlugin
from virtaal.support import asset_manifest as asset_manifest_module
from virtaal.support.asset_manifest import (
    AssetManifest,
    entry_shas,
    installed_asset_key,
)
from virtaal.views.widgets.textbox import TextBox

WILDCARD = '.*'


def correction_pattern(key):
    """The text C{key} replaces, and the regular expression finding it
    at the end of the text before the cursor.

    LibreOffice's wildcard: a key starting with C{.*} also replaces
    its text at the end of a word (C{.*(c)}), one ending with C{.*}
    at the start or in the middle of one (C{.*->.*}). Otherwise a
    key starting with a letter or digit starts at a word boundary,
    and one starting with punctuation (C{(c)}, C{-->}) at the start
    of the text or after whitespace.
    """
    text = key
    any_start = text.startswith(WILDCARD) and len(text) > len(WILDCARD)
    if any_start:
        text = text[len(WILDCARD) :]
    any_end = text.endswith(WILDCARD) and len(text) > len(WILDCARD)
    if any_end:
        text = text[: -len(WILDCARD)]

    if any_start:
        start = ''
    elif text[:1].isalnum():
        start = r'\b'
    else:
        start = r'(?<!\S)'
    end = r'(?=\S*$)' if any_end else '$'
    return text, re.compile(start + re.escape(text) + end)


class AutoCorrector:
    """
    Does auto-correction on editable text widgets using OpenOffice.org auto-
    correction files.
    """

    wordsep_re = re.compile(r'\W+', re.UNICODE)

    def __init__(self, main_controller, lang='', acorpath=None):
        """Create a new AutoCorrector instance and load the LibreOffice
        auto-correction data for language code 'lang'.

        @type  lang: str
        @param lang: The code of the language to load auto-correction data
            for. See M{load_dictionary} for more information about how this
            parameter is used.
        @type  acorpath: str
        @param acorpath: The path to the directory holding one
            subdirectory per locale, each with a DocumentList.xml
            (see autocorrect_source.py) - <acorpath>/<lang>/DocumentList.xml.
        """
        self.main_controller = main_controller
        self.lang = None
        self.unreadable = False
        """Whether the last list loaded couldn't be read (#4431)"""
        # The folder may not exist yet: a download creates it (#4888).
        if acorpath is None:
            acorpath = os.path.curdir
        self.acorpath = acorpath
        self.load_dictionary(lang)
        self.widgets = set()

    def add_widget(self, widget):
        """Add a widget (currently only C{TextBox}s are accepted) to the
        list of widgets to do auto-correction for.
        """
        if not self.correctiondict:
            return  # No dictionary to work with, so we can't handle any widgets

        if widget in self.widgets:
            return  # Widget already added

        if isinstance(widget, TextBox):
            self._add_textbox(widget)
            return

        raise ValueError("Widget type %s not supported." % (type(widget)))

    def autocorrect(self, src, endindex, inserted=''):
        """Apply auto-correction to source string.

        @type  src: str
        @param src: The candidate-string for auto-correction.
        @type  endindex: int
        @param endindex: The logical end of the string. ie. The part of the
            string _before_ this index tested for the presence of a
            correctable string.
        @type  inserted: str
        @param inserted: The string that was inserted at I{endindex}

        @rtype: 2-tuple
        @return: The range in C{src} to be changed (or C{None} if no
            correction was found) as well as the string to replace that
            range with.
        """
        if not self.correctiondict:
            return None, ''

        candidate = src[:endindex]

        # The longest key wins: "-->", not the "->" in it.
        best = None
        for replacement, regex in self.correctiondict.values():
            mobj = regex.search(candidate)
            if mobj and (
                best is None
                or (mobj.start() - mobj.end(), mobj.start())
                < (best[0].start() - best[0].end(), best[0].start())
            ):
                best = mobj, replacement
        if best is None:
            return None, ''  # No corrections done

        mobj, replacement = best
        if inserted and self._typing_longer_key(candidate, mobj.start(), inserted):
            return None, ''
        return (mobj.start(), mobj.end()), replacement

    def _typing_longer_key(self, candidate, start, inserted):
        """Whether C{inserted} continues a longer key starting with
        punctuation rather than ending the one found at C{start}: the
        ">" after "<--" in "<-->", or the ":" after "tv" in ":tv:".
        Keys starting with a letter or digit don't wait, so "i" still
        becomes "I" though a key starts with "i "."""
        first = max(0, len(candidate) - self._longest_key)
        for i in range(first, start + 1):
            if i != start and i != 0 and not candidate[i - 1].isspace():
                continue
            if candidate[i].isalnum():
                continue
            if candidate[i:] + inserted in self._key_prefixes:
                return True
        return False

    def clear_widgets(self):
        """Removes references to all widgets that is being auto-corrected."""
        for w in set(self.widgets):
            self.remove_widget(w)

    def load_dictionary(self, lang, force=False):
        """Load the LibreOffice auto-correction data for language 'lang'.

        Data lives one directory per locale under self.acorpath
        (see autocorrect_source.py), each holding a bare
        DocumentList.xml - <acorpath>/<lang>/DocumentList.xml. This
        handles "af", "af_ZA" or "af-ZA": tries the exact locale
        directory first ("af_ZA"), then the first directory found
        starting with the bare language part ("af").

        force re-loads even if 'lang' is already self.lang - used
        after a background download completes for a language that
        had nothing available the first time round.
        """
        if lang == self.lang and not force:
            return

        self.unreadable = False
        self._key_prefixes = set()
        self._longest_key = 0
        if not lang:
            self.correctiondict = {}
            self.lang = ''
            return

        lang = lang.replace('-', '_')
        xml_bytes = self._read_document_list(lang)
        if xml_bytes is None:
            self.correctiondict = {}
            self.lang = ''
            return

        from lxml import etree

        # Sample element from DocumentList.xml:
        #   <block-list:block block-list:abbreviated-name="teh" block-list:name="the"/>  # codespell:ignore teh
        # entry.values() returns a 2-tuple of the "abbreviated-name" and
        # "name" attributes. Several real DocumentList.xml files (e.g.
        # "ca"'s) also have license-header XML comments as top-level
        # children - iterchildren(etree.Element) excludes those, since
        # a comment's own .values() is always empty.
        try:
            xml = etree.fromstring(xml_bytes)
            if etree.QName(xml).localname != 'block-list':
                raise ValueError('not an autocorrect list: <%s>' % xml.tag)
            self.correctiondict = dict(
                [entry.values() for entry in xml.iterchildren(etree.Element)]
            )
        except (etree.XMLSyntaxError, ValueError) as e:
            # A download that was cut short, or something else saved in
            # its place (a captive portal's page, #4431).
            logging.warning("Ignoring the autocorrect list for %s, it can't be read: %s", lang, e)
            self.correctiondict = {}
            self.lang = ''
            self.unreadable = True
            return

        # Add auto-correction regex for each loaded word.
        for key, value in list(self.correctiondict.items()):
            # lxml gives bytestrings for ASCII only values
            text, regex = correction_pattern(key)
            if not text:
                del self.correctiondict[key]
                continue
            self.correctiondict[key] = (str(value), regex)
            self._key_prefixes.update(text[:i] for i in range(1, len(text) + 1))
            self._longest_key = max(self._longest_key, len(text))

        self.lang = lang
        return

    def _read_document_list(self, lang):
        """The raw DocumentList.xml bytes for lang, or None if nothing
        local covers it."""
        if not is_safe_lang_code(lang):
            return None
        exact = path_inside(self.acorpath, lang_folder_name(lang), 'DocumentList.xml')
        if exact is not None and os.path.isfile(exact):
            with open(exact, 'rb') as f:
                return f.read()

        if not os.path.isdir(self.acorpath):
            return None
        langpart = lang.split('_')[0]
        for name in sorted(os.listdir(self.acorpath)):
            if name == langpart or name.startswith(langpart + '_'):
                candidate = path_inside(self.acorpath, name, 'DocumentList.xml')
                if candidate is not None and os.path.isfile(candidate):
                    with open(candidate, 'rb') as f:
                        return f.read()
        return None

    def remove_widget(self, widget):
        """Remove a widget (currently only C{TextBox}es are accepted) from
        the list of widgets to do auto-correction for.
        """
        if not self.correctiondict:
            return

        if isinstance(widget, TextBox) and widget in self.widgets:
            self._remove_textbox(widget)

    def set_widgets(self, widget_collection):
        """Replace the widgets being auto-corrected with the collection given."""
        self.clear_widgets()
        for w in widget_collection:
            self.add_widget(w)

    def _add_textbox(self, textbox):
        """Add the given C{TextBox} to the list of widgets to do auto-
        correction on.
        """
        if not hasattr(self, '_textbox_handler_ids'):
            self._textbox_handler_ids = {}

        handler_id = textbox.connect('text-inserted', self._on_insert_text)
        self._textbox_handler_ids[textbox] = handler_id
        self.widgets.add(textbox)

    def _on_insert_text(self, textbox, text, cursorpos, elem):
        if not isinstance(text, str):
            return
        if not self.wordsep_re.split(text)[-1]:
            bufftext = str(elem)
            offset = elem.gui_info.gui_to_tree_index(cursorpos)
            reprange, replacement = self.autocorrect(bufftext, offset, text)
            if reprange is not None:
                word = bufftext[reprange[0] : reprange[1]]
                generation = getattr(textbox, 'text_generation', None)

                # Updating of the buffer is deferred until after this signal
                # and its side effects are taken care of. We abuse
                # GLib.idle_add for that.
                def correct_text():
                    # Keys typed meanwhile may have changed the word, or
                    # another unit is shown.
                    if (
                        getattr(textbox, 'text_generation', None) != generation
                        or str(elem)[reprange[0] : reprange[1]] != word
                    ):
                        return False
                    buffer = textbox.buffer
                    start_iter = elem.gui_info.treeindex_to_iter(reprange[0])
                    end_iter = elem.gui_info.treeindex_to_iter(
                        reprange[1], (reprange[0], start_iter)
                    )
                    # The cursor keeps its place in the text after the word.
                    start, end = start_iter.get_offset(), end_iter.get_offset()
                    cursor = buffer.props.cursor_position
                    if cursor >= end:
                        cursor += len(replacement) - (end - start)
                    elif cursor > start:
                        cursor = start + len(replacement)

                    self.main_controller.undo_controller.record_start()
                    buffer.delete(start_iter, end_iter)
                    buffer.insert(end_iter, replacement)
                    self.main_controller.undo_controller.record_stop()
                    textbox.refresh_cursor_pos = -1
                    buffer.place_cursor(buffer.get_iter_at_offset(cursor))

                    def refresh():
                        if getattr(textbox, 'text_generation', None) == generation:
                            textbox.refresh_cursor_pos = buffer.props.cursor_position
                            textbox.refresh()
                        return False

                    GLib.idle_add(refresh)
                    return False

                GLib.idle_add(correct_text)

    def _remove_textbox(self, textbox):
        """Remove the given C{TextBox} from the list of widgets to do
        auto-correction on.
        """
        if not hasattr(self, '_textbox_handler_ids'):
            return
        # Disconnect the "insert-text" event handler
        textbox.disconnect(self._textbox_handler_ids[textbox])
        self.widgets.remove(textbox)


class Plugin(BasePlugin):
    description = _('Automatically correct text while you type')
    display_name = _('AutoCorrector')
    version = 0.1

    def __init__(
        self, internal_name, main_controller, asset_manifest=None, schedule_after_idle_lull=None
    ):
        self.internal_name = internal_name
        self.main_controller = main_controller
        self._asset_manifest = asset_manifest
        self._schedule_after_idle_lull = (
            schedule_after_idle_lull or asset_manifest_module.schedule_after_idle_lull
        )

        self._init_plugin()

    def _get_asset_manifest(self):
        if self._asset_manifest is None:
            self._asset_manifest = AssetManifest()
        return self._asset_manifest

    def _init_plugin(self):
        from virtaal.support.autocorrect_source import autocorrect_root_dir

        self.autocorr = AutoCorrector(self.main_controller, acorpath=autocorrect_root_dir())
        self._autocorr_tried = set()
        self._destroyed = False

        def on_cursor_change(cursor):
            def add_widgets():
                if self._destroyed:
                    return False
                self.autocorr.clear_widgets()
                for target in self.main_controller.unit_controller.view.targets:
                    self.autocorr.add_widget(target)
                return False

            GLib.idle_add(add_widgets)

        def maybe_download(lang):
            # Nothing local covered it (load_dictionary() always
            # replaces correctiondict, so this reflects lang's own
            # outcome) - try once per language per run.
            if (
                not is_safe_lang_code(lang)
                or self.autocorr.correctiondict
                or lang in self._autocorr_tried
            ):
                return
            self._autocorr_tried.add(lang)

            def reload():
                # A download can finish after the plug-in is turned off.
                if self._destroyed:
                    return
                self.autocorr.load_dictionary(lang, force=True)
                on_cursor_change(None)

            def start_known(entry):
                from virtaal.support.autocorrect_downloader import AutocorrectDownloader

                def on_done(success):
                    if success:
                        pan_app.settings.installed_assets[
                            installed_asset_key('autocorrect', lang)
                        ] = entry_shas(entry)
                    reload()

                AutocorrectDownloader(lang, on_done=on_done).start_with_known_files(
                    entry['folder'], [f['name'] for f in entry['files']]
                )

            def start_live():
                from virtaal.support.autocorrect_downloader import AutocorrectDownloader

                AutocorrectDownloader(lang, on_done=lambda success: reload()).start()

            def after_manifest_fresh():
                manifest = self._get_asset_manifest()
                entry = manifest.get('autocorrect', lang)
                if entry is None:
                    if not manifest.has_data():
                        return start_live()
                    return  # manifest is authoritative - genuinely nothing for this locale
                key = installed_asset_key('autocorrect', lang)
                if (
                    pan_app.settings.installed_assets.get(key) == entry_shas(entry)
                    and not self.autocorr.unreadable
                ):
                    return  # already installed and unchanged
                self._schedule_after_idle_lull(lambda: start_known(entry))

            self._get_asset_manifest().ensure_fresh(on_done=after_manifest_fresh)

        def on_store_loaded(storecontroller):
            lang = self.main_controller.lang_controller.target_lang.code
            self.autocorr.load_dictionary(lang=lang)
            maybe_download(lang)

            if getattr(self, '_cursor_changed_id', None):
                self.store_cursor.disconnect(self._cursor_changed_id)
            self.store_cursor = storecontroller.cursor
            self._cursor_changed_id = self.store_cursor.connect('cursor-changed', on_cursor_change)
            on_cursor_change(self.store_cursor)

        def on_target_lang_changed(lang_controller, lang):
            self.autocorr.load_dictionary(lang)
            maybe_download(lang)
            # If the previous language didn't have a correction list, we might
            # have never attached, so let's make sure we attach.
            on_cursor_change(None)

        self._store_loaded_id = self.main_controller.store_controller.connect(
            'store-loaded', on_store_loaded
        )

        if self.main_controller.store_controller.get_store():
            # Connect to already loaded store. This happens when the plug-in is enabled after loading a store.
            on_store_loaded(self.main_controller.store_controller)

        self._target_lang_changed_id = self.main_controller.lang_controller.connect(
            'target-lang-changed', on_target_lang_changed
        )

    def destroy(self):
        """Remove all signal-connections."""
        self._destroyed = True
        self.autocorr.clear_widgets()
        if self._store_loaded_id:
            self.main_controller.store_controller.disconnect(self._store_loaded_id)
            self._store_loaded_id = None
        if self._target_lang_changed_id:
            self.main_controller.lang_controller.disconnect(self._target_lang_changed_id)
            self._target_lang_changed_id = None
        if getattr(self, '_cursor_changed_id', None):
            self.store_cursor.disconnect(self._cursor_changed_id)
            self._cursor_changed_id = None
