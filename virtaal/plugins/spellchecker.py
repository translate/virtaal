#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import re

from gi.repository import Gdk, GLib, Gtk

from virtaal.common import SignalTracker
from virtaal.common.platform import platform
from virtaal.controllers.baseplugin import BasePlugin, PluginUnsupported
from virtaal.support.chunked_spelling import ChunkedChecker
from virtaal.support.enchant_compat import enchant_tag, find_dictionary, import_enchant
from virtaal.support.libi18n.locale import rebind_library_domain
from virtaal.views.theme import current_theme, str_to_rgba

# GtkSpell finds each word's ends from the whole line it's on, so
# checking text takes time growing with the square of its lines' lengths
# (#4443): several seconds for a line of 10,000 characters. A large
# insert is checked in one go after it instead, and text that would take
# GtkSpell more than a few tenths of a second, a line of 2,000
# characters, is checked a chunk at a time (ChunkedChecker).
LARGE_INSERT = 1000
LONGEST_CHECKED_LINE = 2000
CHECK_COST_LIMIT = LONGEST_CHECKED_LINE**2
# GtkTextBuffer's line ends.
_LINE_END_RE = re.compile('\r\n|[\r\n\u2029]')
# GtkSpell reads iso-codes for its Languages submenu, which Virtaal removes,
# and warns where they aren't installed, as on macOS (#4448).
_ISO_CODES_WARNING_RE = re.compile(r'iso_(639|3166)\.xml: ')


class _NoIsoCodesWarnings:
    """Drops GtkSpell's iso-codes warnings while in use; GLib's default
    handler gets the rest."""

    def __enter__(self):
        self._handler_id = GLib.log_set_handler(
            '', GLib.LogLevelFlags.LEVEL_WARNING, self._log, None
        )
        return self

    def __exit__(self, *exc_info):
        GLib.log_remove_handler('', self._handler_id)

    @staticmethod
    def _log(domain, level, message, *data):
        if not _ISO_CODES_WARNING_RE.match(message):
            GLib.log_default_handler(domain, level, message, None)


def _color_underline(text_view):
    """Draw text_view's misspelled words' underline in the theme's colour."""
    tag = text_view.get_buffer().get_tag_table().lookup('gtkspell-misspelled')
    if tag is not None:
        tag.props.underline_rgba = str_to_rgba(current_theme['spelling_underline'])


def _gtkspell_text(msgid):
    """gtkspell's own translation of msgid, kept out of virtaal.pot."""
    return GLib.dgettext('gtkspell3', msgid)


def _is_dictionary_entry(label):
    """Whether a gtkspell menu item changes only the dictionary, not the text."""
    if label == _gtkspell_text('Ignore All'):
        return True
    add = re.escape(_gtkspell_text('Add "%s" to Dictionary')).replace('%s', '.*')
    return re.fullmatch(add, label) is not None


def _check_cost(buffer):
    """How long checking buffer's text takes, relatively: the sum of its
    lines' squared lengths."""
    text = buffer.get_text(buffer.get_start_iter(), buffer.get_end_iter(), True)
    return sum(len(line) ** 2 for line in _LINE_END_RE.split(text))


def _line_length(iter):
    """The length of iter's line, without its line end."""
    end = iter.copy()
    if not end.ends_line():
        end.forward_to_line_end()
    return end.get_line_offset()


def _in_placeable(textbox, start, end):
    """Whether the text from C{start} to C{end} is in a placeable that
    isn't translated, such as a variable."""
    gui_info = getattr(getattr(textbox, 'elem', None), 'gui_info', None)
    if gui_info is None:
        return False
    for offset in (start.get_offset(), end.get_offset() - 1):
        elem = gui_info.elem_at_offset(offset)
        if elem is not None and not elem.istranslatable:
            return True
    return False


class Plugin(BasePlugin):
    """A plugin to control spell checking."""

    display_name = _('Spell Checker')
    description = _('Check spelling and provide suggestions')
    version = 0.1

    # INITIALIZERS #
    def __init__(self, internal_name, main_controller):
        self.internal_name = internal_name

        if platform.is_frozen and not (platform.is_appimage or platform.bundles_spelling):
            # A frozen build must never trust a system-found gtkspell3: a
            # mismatched GTK3 copy crashes outright (GTK_IS_TEXT_VIEW
            # assertion, ObjC duplicate-class registration) rather than
            # just failing to import.
            raise PluginUnsupported("gtkspell3 isn't bundled in a frozen build")

        # If these imports fail, the plugin is automatically disabled -
        # gi.require_version() raises ValueError (not ImportError) when
        # the typelib itself is simply missing (true for this project's
        # gvsbuild GTK3 build, which doesn't ship GtkSpell/enchant at
        # all), so both need catching here, not just ImportError.
        try:
            import gi

            gi.require_version('GtkSpell', '3.0')
            from gi.repository import GtkSpell as gtkspell
        except (ImportError, ValueError) as e:
            raise PluginUnsupported(str(e)) from e
        enchant = import_enchant()
        if enchant is None:
            raise PluginUnsupported("pyenchant isn't installed")
        if platform.is_windows:
            # hunspell can't open a dictionary in a folder with a non-ASCII
            # name there, and enchant then marks every word: the user's
            # downloaded ones, or this build's own.
            folders = [enchant.get_user_config_dir()] + (
                [platform.bundle_dir] if platform.is_frozen else []
            )
            if not all(folder.isascii() for folder in folders):
                raise PluginUnsupported(
                    "Spell checking is not supported with a non-ASCII folder name"
                )
        self.gtkspell = gtkspell
        self.enchant = enchant
        # languages that we've handled before:
        self._seen_languages = {}
        # languages supported by enchant:
        self._enchant_languages = self.enchant.list_languages()

        unit_view = main_controller.unit_controller.view
        self.unit_view = unit_view
        self._signal_tracker = SignalTracker()
        self._signal_tracker.connect(
            self.unit_view, 'textview-language-changed', self._on_unit_lang_changed
        )
        self.lang_controller = main_controller.lang_controller
        self._signal_tracker.connect(
            self.lang_controller, 'dictionary-installed', self._on_dictionary_installed
        )
        # Connected after MainView's handlers, which pick the theme.
        for signal in ('style-set', 'style-updated'):
            self._signal_tracker.connect(
                main_controller.view.main_window, signal, self._on_style_updated
            )

        # For some reason the i18n of gtkspell doesn't work on Windows, so we
        # intervene. We also don't want the Languages submenu, so we remove it.
        if unit_view.sources:
            self._connect_to_textboxes(unit_view, unit_view.sources)
            srclang = main_controller.lang_controller.source_lang.code
            for textview in unit_view.sources:
                self._on_unit_lang_changed(unit_view, textview, srclang)
        else:
            self._signal_tracker.connect(unit_view, 'sources-created', self._connect_to_textboxes)
        if unit_view.targets:
            self._connect_to_textboxes(unit_view, unit_view.targets)
            tgtlang = main_controller.lang_controller.target_lang.code
            for textview in unit_view.targets:
                self._on_unit_lang_changed(unit_view, textview, tgtlang)
        else:
            self._signal_tracker.connect(unit_view, 'targets-created', self._connect_to_textboxes)

    def destroy(self):
        """Remove signal connections and disable spell checking."""
        self._end_popup_filter()
        self._signal_tracker.disconnect_all()
        for text_view in self.unit_view.sources + self.unit_view.targets:
            self._disable_checking(text_view)

    def _connect_to_textboxes(self, unitview, textboxes):
        for textbox in textboxes:
            # after=True: gtkspell (and the other populate-popup plugins)
            # connect normally and build their items synchronously in the
            # same emission - running after them means "Languages" can be
            # removed before the menu is ever shown, instead of shrinking
            # an already-visible popup (which GTK doesn't support cleanly).
            self._signal_tracker.connect(textbox, 'button-press-event', self._on_button_press)
            self._signal_tracker.connect(textbox, 'populate-popup', self._on_populate_popup_start)
            self._signal_tracker.connect(
                textbox, 'populate-popup', self._on_populate_popup, after=True
            )
            self._signal_tracker.connect(
                textbox.get_buffer(), 'apply-tag', self._on_apply_tag, textbox
            )
            self._signal_tracker.connect(
                textbox.get_buffer(), 'insert-text', self._on_insert_text, textbox
            )
            self._signal_tracker.connect(
                textbox.get_buffer(), 'delete-range', self._on_delete_range, textbox
            )

    # METHODS #

    def _disable_checking(self, text_view):
        """Disable checking on the given text_view."""
        # Drop any activation still waiting to run (#4441).
        text_view.spell_pending = None
        text_view.spell_wanted = None
        handler = getattr(text_view, 'spell_map_handler', None)
        if handler:
            text_view.disconnect(handler)
            text_view.spell_map_handler = None
        self._detach(text_view)

    def _detach(self, text_view):
        """Take the checker off text_view, still wanting its language."""
        if self.gtkspell is None or getattr(text_view, 'spell_lang', 'xxxx') is None:
            # No change necessary - already disabled
            return
        spell = None
        try:
            spell = self.gtkspell.Checker.get_from_text_view(text_view)
        except SystemError as e:
            # At least on Mandriva .get_from_text_view() sometimes returns
            # a SystemError without a description. Things seem to work fine
            # anyway, so let's ignore it and hope for the best.
            logging.debug("gtkspell.Checker.get_from_text_view() raised: %s", e)
        if spell is not None:
            spell.detach()
        self._stop_chunked(text_view)
        text_view.spell_lang = None

    # SIGNAL HANDLERS #
    def _on_unit_lang_changed(self, unit_view, text_view, language):
        if not self.gtkspell:
            return

        # enchant doesn't like anything except plain strings (bug 1852)
        language = str(language)

        tag = enchant_tag(language)
        if tag not in self._seen_languages:
            self._seen_languages[tag] = find_dictionary(
                self.enchant, language, self._enchant_languages
            )
        language = self._seen_languages[tag]
        if language is None:
            # DictionaryDownloadWatcher (wired to LanguageController,
            # not this per-textview signal) handles trying to
            # download a missing dictionary - nothing to do here but
            # degrade gracefully for now.

            # We couldn't find a dictionary for "language", so we should make sure that we don't
            # have a spell checker for a different language on the text view. See bug 717.
            self._disable_checking(text_view)
            return

        # Activation runs on idle; only the latest language may run (#4441).
        text_view.spell_wanted = language
        text_view.spell_pending = language
        if getattr(text_view, 'spell_lang', None) == language:
            # No change necessary - already enabled
            return
        self._queue_activation(text_view)

    def _queue_activation(self, text_view):
        """Activate text_view's pending language on idle: one job at most."""
        if getattr(text_view, 'spell_queued', False):
            return
        text_view.spell_queued = True
        GLib.idle_add(self._run_activation, text_view, priority=GLib.PRIORITY_LOW)

    def _run_activation(self, text_view):
        text_view.spell_queued = False
        language = getattr(text_view, 'spell_pending', None)
        if language is None:
            return False
        if not text_view.get_mapped():
            # Each checker loads its own dictionary: leave the hidden
            # plural form boxes until they show.
            self._activate_on_map(text_view)
            return False
        self._activate_checker(text_view, language)
        return False

    def _activate_on_map(self, text_view):
        if getattr(text_view, 'spell_map_handler', None):
            return

        def on_map(widget):
            widget.disconnect(widget.spell_map_handler)
            widget.spell_map_handler = None
            if self.gtkspell is not None:
                self._queue_activation(widget)

        text_view.spell_map_handler = text_view.connect('map', on_map)

    def _activate_checker(self, text_view, language):
        # All the expensive stuff in here called on idle.
        if getattr(text_view, 'spell_pending', None) != language:
            # The language changed again before this ran.
            return
        text_view.spell_too_long = _check_cost(text_view.get_buffer()) > CHECK_COST_LIMIT
        if text_view.spell_too_long:
            try:
                self._check_in_chunks(text_view, language)
            except Exception as e:
                logging.exception("Could not initialize spell checking: %s", e)
                self.destroy()
                self.gtkspell = None
            return
        self._stop_chunked(text_view)
        try:
            spell = None
            try:
                spell = self.gtkspell.Checker.get_from_text_view(text_view)
            except SystemError as e:
                # At least on Mandriva .get_from_text_view() sometimes returns
                # a SystemError without a description. Things seem to work fine
                # anyway, so let's ignore it and hope for the best.
                logging.debug("gtkspell.Checker.get_from_text_view() raised: %s", e)
            if spell is None:
                with _NoIsoCodesWarnings():
                    spell = self.gtkspell.Checker()
                # Creating a checker binds gtkspell3 to its own catalogs.
                rebind_library_domain(b"gtkspell3")
                # Attaching checks the text, so it needs a language
                # first (#4439).
                spell.set_language(language)
                spell.attach(text_view)
            else:
                # Setting the language checks the text again.
                spell.set_language(language)
            text_view.spell_lang = language
            _color_underline(text_view)
        except Exception as e:
            logging.exception("Could not initialize spell checking: %s", e)
            self.destroy()
            self.gtkspell = None

    def _check_in_chunks(self, text_view, language):
        """Check text too long for GtkSpell with a ChunkedChecker."""
        spell = None
        try:
            spell = self.gtkspell.Checker.get_from_text_view(text_view)
        except SystemError as e:
            logging.debug("gtkspell.Checker.get_from_text_view() raised: %s", e)
        if spell is not None:
            spell.detach()
        try:
            dictionary = self.enchant.Dict(language)
        except Exception as e:
            logging.debug("No dictionary for %s: %s", language, e)
            self._stop_chunked(text_view)
            text_view.spell_lang = None
            return
        chunked = getattr(text_view, 'spell_chunked', None)
        if chunked is None:
            text_view.spell_chunked = ChunkedChecker(text_view, dictionary)
        elif getattr(text_view, 'spell_lang', None) != language:
            chunked.set_dictionary(dictionary)
        text_view.spell_lang = language
        _color_underline(text_view)

    def _stop_chunked(self, text_view):
        chunked = getattr(text_view, 'spell_chunked', None)
        if chunked is not None:
            chunked.stop(clear=True)
            text_view.spell_chunked = None

    def _on_insert_text(self, buffer, iter, text, length, text_view):
        """Check a large insert after it, not word by word as it goes in,
        and one that makes its line too long for GtkSpell."""
        if getattr(text_view, 'spell_chunked', None) is not None:
            # It checks around the insert itself; a split line may be
            # short enough for GtkSpell.
            if _LINE_END_RE.search(text):
                self._reconsider(text_view)
        elif (
            len(text) >= LARGE_INSERT
            or getattr(text_view, 'spell_too_long', False)
            or _line_length(iter) + len(text) > LONGEST_CHECKED_LINE
        ):
            self._check_again(text_view)

    def _on_delete_range(self, buffer, start, end, text_view):
        if getattr(text_view, 'spell_chunked', None) is not None:
            self._reconsider(text_view)
        elif getattr(text_view, 'spell_too_long', False):
            self._check_again(text_view)

    def _reconsider(self, text_view):
        """Once idle, give text that has become short enough back to GtkSpell."""
        if getattr(text_view, 'spell_reconsidering', False):
            return
        text_view.spell_reconsidering = True

        def reconsider():
            text_view.spell_reconsidering = False
            if (
                getattr(text_view, 'spell_chunked', None) is not None
                and _check_cost(text_view.get_buffer()) <= CHECK_COST_LIMIT
            ):
                self._check_again(text_view)
            return False

        GLib.idle_add(reconsider, priority=GLib.PRIORITY_LOW)

    def _check_again(self, text_view):
        """Check text_view's text on idle, from scratch."""
        language = getattr(text_view, 'spell_wanted', None)
        if language is None:
            return
        self._detach(text_view)
        text_view.spell_pending = language
        self._queue_activation(text_view)

    def _on_dictionary_installed(self, lang_controller, language):
        """Check spelling with a dictionary downloaded since start-up (#4585)."""
        base = enchant_tag(language).split('_')[0]
        for seen in [seen for seen in self._seen_languages if seen.split('_')[0] == base]:
            del self._seen_languages[seen]
        self._enchant_languages = self.enchant.list_languages()
        for text_view in self.unit_view.sources:
            self._on_unit_lang_changed(self.unit_view, text_view, lang_controller.source_lang.code)
        for text_view in self.unit_view.targets:
            self._on_unit_lang_changed(self.unit_view, text_view, lang_controller.target_lang.code)

    def _on_style_updated(self, widget, *args):
        for text_view in self.unit_view.sources + self.unit_view.targets:
            _color_underline(text_view)

    def _on_apply_tag(self, buffer, tag, start, end, textbox):
        """Don't mark words in placeables (variables, tags) as misspelled."""
        if tag.props.name == 'gtkspell-misspelled' and _in_placeable(textbox, start, end):
            buffer.stop_emission_by_name('apply-tag')

    def _on_button_press(self, textbox, event):
        # GtkSpell takes the menu's word from its click mark, which it only
        # moves to a button-3 click; macOS's Ctrl-click (button 1) opens
        # the menu too, which then had the word at the mark's old place
        # (#5337).
        if event.button == Gdk.BUTTON_SECONDARY or not event.triggers_context_menu():
            return False
        buffer = textbox.get_buffer()
        mark = buffer.get_mark('gtkspell-click')
        if mark is None:
            return False
        x, y = textbox.window_to_buffer_coords(Gtk.TextWindowType.TEXT, int(event.x), int(event.y))
        found, text_iter = textbox.get_iter_at_location(x, y)
        if found:
            buffer.move_mark(mark, text_iter)
        return False

    def _on_populate_popup_start(self, textbox, menu):
        # Runs before gtkspell's own handler builds its items. One filter
        # at most: a start without its end (a stopped emission) must not
        # leave a second one installed.
        if getattr(self, '_popup_filter', None) is None:
            self._popup_filter = _NoIsoCodesWarnings().__enter__()
        chunked = getattr(textbox, 'spell_chunked', None)
        if chunked is not None:
            chunked.populate_popup(menu, _gtkspell_text)

    def _end_popup_filter(self):
        popup_filter, self._popup_filter = getattr(self, '_popup_filter', None), None
        if popup_filter is not None:
            popup_filter.__exit__(None, None, None)

    def _on_populate_popup(self, textbox, menu):
        self._end_popup_filter()
        editable = textbox.get_editable()
        _entries_above_separator = False
        for item in menu:
            if item.get_name() == 'GtkSeparatorMenuItem':
                if not _entries_above_separator:
                    menu.remove(item)
                break

            label = item.get_property('label')

            if not editable and not _is_dictionary_entry(label):
                menu.remove(item)
                continue

            # We don't want a language selector - we have our own
            if label == _gtkspell_text('Languages'):
                menu.remove(item)
                if not _entries_above_separator:
                    continue

            _entries_above_separator = True
