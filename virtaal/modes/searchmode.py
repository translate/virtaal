#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import bisect
import logging
import re

from gi.repository import Gdk, GLib, Gtk
from translate.storage.placeables import StringElem

from virtaal.controllers.cursor import Cursor
from virtaal.support import sdlxliff_compat
from virtaal.views.theme import base_color, current_theme, rgba_to_str
from virtaal.views.widgets.textbox import off_crlf

from .basemode import BaseMode

# The search still finds and moves to every match.
MAX_HIGHLIGHTED = 500


def _rich_offset(rich, plain, offset):
    """The offset in C{rich} of C{plain}'s C{offset}, where C{plain} is
    C{rich} with runs of whitespace collapsed (XLIFF targets)."""
    i = 0
    for j in range(offset + 1):
        want = plain[j] if j < len(plain) else None
        if want is not None and not want.isspace():
            while i < len(rich) and rich[i] != want and rich[i].isspace():
                i += 1
        if j == offset:
            break
        if want.isspace():
            while i < len(rich) and rich[i].isspace():
                i += 1
        else:
            i += 1
    return i


def replace_in_elem(elem, plain, start, end, replace_str):
    """Replace C{plain[start:end]} inside the string tree C{elem},
    keeping its placeables. C{plain} is the unit's plain target."""
    rich = str(elem)
    if rich != plain:
        start, end = _rich_offset(rich, plain, start), _rich_offset(rich, plain, end)
    if replace_str and end > start and elem.insert(start + 1, replace_str):
        # Inserted inside the first replaced character's placeable, so
        # replacing all of a tag's text keeps the tag.
        n = len(replace_str)
        elem.delete_range(start + 1 + n, end + n)
        elem.delete_range(start, start + 1)
    else:
        if end > start:
            elem.delete_range(start, end)
        if replace_str:
            elem.insert(start, replace_str)
    elem.prune()
    return elem


def _has_placeables(elem):
    return any(type(leaf) is not StringElem for leaf in elem.flatten())


def _replaceable(match):
    """Replace changes targets, and never a locked Trados segment's."""
    return match.part == 'target' and not sdlxliff_compat.is_locked(match.unit)


class SearchMode(BaseMode):
    """Search mode - Includes only units matching the given search string."""

    display_name = _("Search")
    circular = True
    name = 'Search'
    widgets = []

    MAX_RESULTS = 200000
    SEARCH_DELAY = 500
    _timed_out_search = None

    # INITIALIZERS #
    def __init__(self, controller):
        """Constructor.
        @type  controller: virtaal.controllers.ModeController
        @param controller: The ModeController managing navigation modes."""
        self.controller = controller
        self.unitview = controller.main_controller.unit_controller.view
        self._search_bg_provider = None

        self._create_widgets()
        self._setup_key_bindings()
        # We alter the colours of ent_search, so let's listen for changes on
        # ent_replace to ensure we are always compliant to the style.
        self.ent_replace.connect('style-set', self._on_style_set)
        self.ent_replace.connect('style-updated', self._on_style_set)

        self.filter = None
        self.matches = []
        self.select_first_match = True
        self._search_timeout = 0
        self._unit_modified_id = 0
        self._undo_redo_ids = []
        # (unit id, part, part_n) -> the text self.matches' offsets into
        # it were last computed against; see _sync_matches_for_key().
        self._match_text_cache = {}
        # textbox -> (adjustment, handler id, highlighted span or None);
        # see _highlight_textbox_matches().
        self._scroll_watch = {}

    def _create_widgets(self):
        # Widgets for search functionality (in first row)
        self.ent_search = Gtk.Entry()
        self.ent_search.connect('changed', self._on_search_text_changed)
        self.ent_search.connect('activate', self._on_entry_activate)
        self.ent_search.connect('focus-out-event', self._on_search_focus_out)
        self.ent_search.connect('focus-in-event', self._on_search_focus_in)
        self._search_cursor_pos = None
        self.btn_search = Gtk.Button(label=_('Search'))
        self.btn_search.connect('clicked', self._on_search_clicked)
        self.chk_casesensitive = Gtk.CheckButton.new_with_mnemonic(_('_Case sensitive'))
        self.chk_casesensitive.connect('toggled', self._refresh_proxy)
        # l10n: To read about what regular expressions are, see
        # http://en.wikipedia.org/wiki/Regular_expression
        self.chk_regex = Gtk.CheckButton.new_with_mnemonic(_("_Regular expression"))
        self.chk_regex.connect('toggled', self._refresh_proxy)

        # Widgets for replace (second row)
        # l10n: This text label shows in front of the text box where the replacement
        # text is typed. Keep in mind that the text box will appear after this text.
        # If this sentence construction is hard to use, consider translating this as
        # "Replacement"
        self.lbl_replace = Gtk.Label(label=_('Replace with'))
        self.ent_replace = Gtk.Entry()
        # l10n: Button text
        self.btn_replace = Gtk.Button(label=_('Replace'))
        self.btn_replace.connect('clicked', self._on_replace_clicked)
        # l10n: Check box
        self.chk_replace_all = Gtk.CheckButton.new_with_mnemonic(_('Replace _All'))

        self.widgets = [
            self.ent_search,
            self.btn_search,
            self.chk_casesensitive,
            self.chk_regex,
            self.lbl_replace,
            self.ent_replace,
            self.btn_replace,
            self.chk_replace_all,
        ]

    def _setup_key_bindings(self):
        Gtk.AccelMap.add_entry("<Virtaal>/Edit/Search", Gdk.KEY_F3, 0)
        Gtk.AccelMap.add_entry(
            "<Virtaal>/Edit/Search Ctrl+F", Gdk.KEY_F, Gdk.ModifierType.CONTROL_MASK
        )
        Gtk.AccelMap.add_entry(
            "<Virtaal>/Edit/Search: Next", Gdk.KEY_G, Gdk.ModifierType.CONTROL_MASK
        )
        Gtk.AccelMap.add_entry(
            "<Virtaal>/Edit/Search: Previous",
            Gdk.KEY_G,
            Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK,
        )
        # tmview.py's Escape ("Hide TM") is tried first and only takes the
        # key while suggestions are showing.
        Gtk.AccelMap.add_entry("<Virtaal>/Edit/Search: Close", Gdk.KEY_Escape, 0)

        self.accel_group = Gtk.AccelGroup()
        # F3 has no menu item of its own.
        self.accel_group.connect_by_path("<Virtaal>/Edit/Search", self._on_start_search)
        self.accel_group.connect_by_path("<Virtaal>/Edit/Search: Close", self._on_close_search)

        mainview = self.controller.main_controller.view
        mainview.add_accel_group(self.accel_group)

        menu_edit = mainview.gui.get_object('menu_edit')
        if not menu_edit.get_accel_group():
            menu_edit.set_accel_group(self.accel_group)
        self.mnu_find = mainview.gui.get_object('mnu_find')
        self.mnu_find_next = mainview.gui.get_object('mnu_find_next')
        self.mnu_find_prev = mainview.gui.get_object('mnu_find_prev')
        self.mnu_find.connect('activate', self._on_find)
        self.mnu_find_next.connect('activate', self._on_search_next)
        self.mnu_find_prev.connect('activate', self._on_search_prev)
        self.mnu_find.set_accel_path("<Virtaal>/Edit/Search Ctrl+F")
        self.mnu_find_next.set_accel_path("<Virtaal>/Edit/Search: Next")
        self.mnu_find_prev.set_accel_path("<Virtaal>/Edit/Search: Previous")
        # GtkosxApplication only shows an item's shortcut in the native
        # menu when the item is (re)parented after its accel path is set.
        for item in (self.mnu_find, self.mnu_find_next, self.mnu_find_prev):
            pos = menu_edit.get_children().index(item)
            menu_edit.remove(item)
            menu_edit.insert(item, pos)
        mainview.sync_menubar()

        store_controller = self.controller.main_controller.store_controller
        store_controller.connect('store-loaded', lambda *args: self._update_menu_sensitivity())
        store_controller.connect('store-closed', lambda *args: self._update_menu_sensitivity())
        self.controller.connect('mode-selected', lambda *args: self._update_menu_sensitivity())
        self._update_menu_sensitivity()

    def _update_menu_sensitivity(self):
        """Find needs a file; Find Next and Find Previous also need Search
        to be the current mode."""
        has_file = self.controller.main_controller.store_controller.get_store() is not None
        searching = getattr(self.controller, 'current_mode', None) is self
        self.mnu_find.set_sensitive(has_file)
        self.mnu_find_next.set_sensitive(has_file and searching)
        self.mnu_find_prev.set_sensitive(has_file and searching)

    # METHODS #
    def selected(self):
        # Each new store has a new cursor; refresh_mode() reselects the
        # mode after every open, revert and update.
        self.storecursor = self.controller.main_controller.store_controller.cursor
        if not self.storecursor or not self.storecursor.model:
            return

        self._add_widgets()
        self._connect_highlighting()
        self._connect_textboxes()
        unitcont = self.controller.main_controller.unit_controller
        if self._unit_modified_id:
            unitcont.disconnect(self._unit_modified_id)
        self._unit_modified_id = unitcont.connect('unit-modified', self._on_unit_modified)
        self._connect_undo_redo()
        if not self.ent_search.get_text():
            self.storecursor.indices = self.storecursor.model.stats['total']
        else:
            self._cancel_search_timeout()
            self.update_search()

        def grab_focus():
            curpos = self.ent_search.props.cursor_position
            self.ent_search.grab_focus()
            # that will select all text, so reset the cursor position
            self.ent_search.set_position(curpos)
            return False

        # FIXME: The delay outlasts StoreTreeView._start_editing_cycle()'s
        # idle set_cursor(), which takes focus; nothing orders the two.
        GLib.timeout_add(100, grab_focus)

    def select_match(self, match):
        """Select the specified match in the GUI."""
        main_controller = self.controller.main_controller
        logging.debug(
            'select_match: unit=%r part=%s part_n=%d'
            % (getattr(match.unit, 'source', match.unit), match.part, match.part_n)
        )
        main_controller.select_unit(match.unit)
        view = main_controller.unit_controller.view

        # TODO: 'notes' and 'locations' parts, once update_search() searches them.
        if match.part == 'target':
            textbox = view.targets[match.part_n]
        elif match.part == 'source':
            textbox = view.sources[match.part_n]

        if not textbox:
            return False

        # Wait for SearchMode to finish with its highlighting and stuff, and then we do...
        def select_match_text():
            textbox.grab_focus()
            buff = textbox.buffer

            start, end = match.start, match.end
            if hasattr(textbox.elem, 'gui_info'):
                start_iter = textbox.elem.gui_info.treeindex_to_iter(start)
                end_iter = textbox.elem.gui_info.treeindex_to_iter(
                    end, start_at=(start, start_iter)
                )
            else:
                start_iter = buff.get_iter_at_offset(start)
                end_iter = buff.get_iter_at_offset(end)

            buff.select_range(off_crlf(end_iter), off_crlf(start_iter, backward=True))
            return False

        GLib.idle_add(select_match_text)

    def replace_match(self, match, replace_str):
        main_controller = self.controller.main_controller
        unit_controller = main_controller.unit_controller
        if not _replaceable(match):
            return

        if unit_controller is not None:
            main_controller.select_unit(match.unit)
        unit = match.unit
        strings = list(unit.target.strings) if unit.hasplural() else [unit.target]
        plain = str(strings[match.part_n])
        # A copy: some units keep their rich target cached.
        rich = list(unit.rich_target)
        elem = rich[match.part_n].copy()
        if _has_placeables(elem):
            # #4714: replacing in the plain text dropped the inline tags.
            value = rich[match.part_n] = replace_in_elem(
                elem, plain, match.start, match.end, replace_str
            )
        else:
            rich = None
            value = strings[match.part_n] = plain[: match.start] + replace_str + plain[match.end :]

        if unit_controller is not None:
            # Through the editor, so the replacement shows at once.
            main_controller.undo_controller.push_current_text(
                unit_controller.view.targets[match.part_n]
            )
            unit_controller.set_unit_target(match.part_n, value)
        elif rich is not None:
            unit.rich_target = rich
        else:
            unit.target = strings if unit.hasplural() else value

    def _search_units(self):
        """Search the file for the search box's text; return the indexes
        of the matching units."""
        # See virtaal.support.pogrep_compat for why this isn't imported
        # straight from translate.tools.pogrep.
        from virtaal.support.pogrep_compat import GrepFilter, SearchTimeout
        from virtaal.support.regexsearch import SearchTooSlow

        store_units = self.storecursor.model.get_units()
        filter_args = dict(
            searchparts=('source', 'target'),
            ignorecase=not self.chk_casesensitive.get_active(),
            useregexp=self.chk_regex.get_active(),
            max_matches=self.MAX_RESULTS,
        )
        self._timed_out_search = None
        error = None
        try:
            self.filter = GrepFilter(searchstring=self.ent_search.get_text(), **filter_args)
            self.matches, indexes = self.filter.getmatches(store_units)
        except (re.error, OverflowError, SearchTimeout) as e:
            # An invalid or unfinished regular expression matches nothing,
            # nor does one stopped for taking too long (#4692).
            if isinstance(e, SearchTooSlow):
                self._timed_out_search = self.ent_search.get_text()
            elif not isinstance(e, SearchTimeout):
                # l10n: %s is the reason, in English, such as "missing ), unterminated subpattern"
                error = _('Invalid regular expression: %s') % e
            self.filter = GrepFilter(searchstring='', **filter_args)
            self.matches, indexes = [], []
        self.ent_search.set_tooltip_text(error)
        return indexes

    def update_search(self):
        self._search_timeout = 0
        indexes = self._search_units()
        self.matchcursor = Cursor(self.matches, range(len(self.matches)))

        self._match_text_cache = {}
        for match in self.matches:
            self._match_text_cache.setdefault(self._match_key(match), match.get_getter()())

        logging.debug('Search text: %s (%d matches)' % (self.ent_search.get_text(), len(indexes)))

        if indexes:
            self._set_search_bg(self.default_base)

            self.storecursor.indices = indexes
            # Select initial match for in the current unit.
            match_index = 0
            selected_unit = self.storecursor.model[self.storecursor.index]
            for match in self.matches:
                if match.unit is selected_unit:
                    break
                match_index += 1
            self.matchcursor.index = match_index
        else:
            if self.ent_search.get_text():
                self._set_search_bg(current_theme['warning_bg'])
            else:
                self._set_search_bg(self.default_base)

            self.filter.re_search = None
            if self.ent_search.get_text():
                self.storecursor.indices = []
            else:
                # No search text is no filter: act like the "Default" mode.
                self.storecursor.indices = self.storecursor.model.stats['total']
        self._highlight_matches()

        def grabfocus():
            curpos = self.ent_search.props.cursor_position
            self.ent_search.grab_focus()
            # that will select all text, so reset the cursor position
            self.ent_search.set_position(curpos)
            return False

        GLib.idle_add(grabfocus)

    def unselected(self):
        for textbox in self.unitview.sources + self.unitview.targets:
            self._clear_textbox_highlight(textbox)
        if hasattr(self, '_signalid_cursor_changed'):
            self.storecursor.disconnect(self._signalid_cursor_changed)

        if hasattr(self, '_textbox_signals'):
            for textbox, signal_id in self._textbox_signals.items():
                textbox.disconnect(signal_id)

        if self._unit_modified_id:
            self.controller.main_controller.unit_controller.disconnect(self._unit_modified_id)
            self._unit_modified_id = 0
        self._disconnect_undo_redo()
        for adjustment, handler_id, _span in getattr(self, '_scroll_watch', {}).values():
            adjustment.disconnect(handler_id)
        self._scroll_watch = {}

        self.matches = []
        self._match_text_cache = {}

    def _add_widgets(self):
        table = self.controller.view.mode_box

        widgets = [
            self.ent_search,
            self.btn_search,
            self.chk_casesensitive,
            self.chk_regex,
            self.lbl_replace,
            self.ent_replace,
            self.btn_replace,
            self.chk_replace_all,
        ]
        for widget in widgets:
            widget.set_vexpand(True)

        table.attach(self.ent_search, 2, 0, 1, 1)
        table.attach(self.btn_search, 3, 0, 1, 1)
        table.attach(self.chk_casesensitive, 4, 0, 1, 1)
        table.attach(self.chk_regex, 5, 0, 1, 1)

        table.attach(self.lbl_replace, 1, 1, 1, 1)
        table.attach(self.ent_replace, 2, 1, 1, 1)
        table.attach(self.btn_replace, 3, 1, 1, 1)
        table.attach(self.chk_replace_all, 4, 1, 1, 1)

        table.show_all()

    def _connect_highlighting(self):
        self._signalid_cursor_changed = self.storecursor.connect(
            'cursor-changed', self._on_cursor_changed
        )

    def _connect_textboxes(self):
        self._textbox_signals = {}
        for textbox in self.unitview.sources + self.unitview.targets:
            self._textbox_signals[textbox] = textbox.connect(
                'refreshed', self._on_textbox_refreshed
            )

    def _get_matches_for_unit(self, unit):
        return [match for match in self.matches if match.unit is unit]

    def _get_unit_matches_dict(self):
        # Keyed by id(), not the unit itself - translate-toolkit's
        # lxml-based units (XLIFF, TMX, TS) define __eq__ without
        # __hash__, making them unhashable.
        d = {}
        for match in self.matches:
            d.setdefault(id(match.unit), []).append(match)
        return d

    def _highlight_matches(self):
        no_search = getattr(self.filter, 're_search', None) is None
        for textbox in self.unitview.sources + self.unitview.targets:
            if textbox.props.visible:
                if no_search:
                    # No active search (e.g. the search term was cleared) -
                    # clear any highlighting left over from a previous search.
                    self._clear_textbox_highlight(textbox)
                else:
                    self._highlight_textbox_matches(textbox)

    def _clear_textbox_highlight(self, textbox):
        buff = textbox.buffer
        try:
            tagtable = buff.get_tag_table()
            tag = tagtable.lookup('search_highlight')
            if tag:
                tagtable.remove(tag)
        except ValueError:
            logging.exception("Removing search highlighting tag exception:")

    def _get_textbox_part(self, textbox):
        """@returns: (role, part_n) identifying which part of the current
        unit this textbox renders, e.g. ('target', 0)."""
        role = textbox.role
        if role == 'source':
            return role, self.unitview.sources.index(textbox)
        elif role == 'target':
            return role, self.unitview.targets.index(textbox)
        raise ValueError('Could not find text box in sources or targets: %s' % (textbox))

    def _get_matches_for_textbox(self, textbox):
        unit = self.unitview.unit
        role, textbox_n = self._get_textbox_part(textbox)
        return [
            m for m in self.matches if m.unit is unit and m.part == role and m.part_n == textbox_n
        ]

    def _match_key(self, match):
        return (id(match.unit), match.part, match.part_n)

    def _sync_matches_for_key(self, key):
        """Re-align this unit/part's matches with its live text: shift
        offsets past an edit, or drop a match the edit itself
        overlapped.

        Only handles a single contiguous edit region - one keystroke
        or one undo/redo step, which is all this needs to handle."""
        matches = [m for m in self.matches if self._match_key(m) == key]
        if not matches:
            self._match_text_cache.pop(key, None)
            return

        new_text = matches[0].get_getter()()
        old_text = self._match_text_cache.get(key)
        self._match_text_cache[key] = new_text
        if old_text is None or old_text == new_text:
            return

        # Between the common prefix and suffix: a diff of a long text
        # took minutes.
        shorter = min(len(old_text), len(new_text))
        edit_start = 0
        while edit_start < shorter and old_text[edit_start] == new_text[edit_start]:
            edit_start += 1
        suffix = 0
        while suffix < shorter - edit_start and old_text[-1 - suffix] == new_text[-1 - suffix]:
            suffix += 1
        edit_end = len(old_text) - suffix
        delta = len(new_text) - len(old_text)

        dropped = set()
        for match in matches:
            if match.end <= edit_start:
                continue  # entirely before the edit - unaffected
            elif match.start >= edit_end:
                match.start += delta
                match.end += delta
            else:
                # The edit overlapped the match's own text, which no
                # longer means what it matched.
                dropped.add(id(match))
        if dropped:
            self.matches[:] = [m for m in self.matches if id(m) not in dropped]
            if getattr(self, 'matchcursor', None) is not None:
                self.matchcursor.indices = range(len(self.matches))

    def _highlight_textbox_matches(self, textbox, select_match=True):
        buff = textbox.buffer

        # Make sure the 'search_highlight' tag in the textbox's tag table
        # is "fresh".
        try:
            tagtable = buff.get_tag_table()
            tag = tagtable.lookup('search_highlight')
            if tag:
                tagtable.remove(tag)
            tagtable.add(self._make_highlight_tag())
        except ValueError:
            logging.exception("(Re-)adding search highlighting tag exception:")

        # Merge touching or overlapping matches, and drop empty ones that
        # have nothing to highlight: converting each match to buffer
        # iterators made dense matches in a long text slow (#4343).
        ranges = []
        for match in self._get_matches_for_textbox(textbox):
            if match.start == match.end:
                continue
            if ranges and match.start <= ranges[-1][1]:
                ranges[-1][1] = max(ranges[-1][1], match.end)
            else:
                ranges.append([match.start, match.end])

        # Each tag on a long line costs time growing with the line, so
        # thousands of matches (every space in a long text) froze it (#4452).
        # Highlight those around what the box shows, not the first ones:
        # at the end of a long text no match looked highlighted.
        span = None
        if len(ranges) > MAX_HIGHLIGHTED:
            top, bottom = self._visible_offsets(textbox)
            first = bisect.bisect_left([end for _start, end in ranges], top)
            shown = bisect.bisect_right([start for start, _end in ranges], bottom) - first
            first -= max(0, MAX_HIGHLIGHTED - shown) // 2
            first = max(0, min(first, len(ranges) - MAX_HIGHLIGHTED))
            span = (
                ranges[first][0] if first > 0 else 0,
                ranges[first + MAX_HIGHLIGHTED - 1][1]
                if first + MAX_HIGHLIGHTED < len(ranges)
                else None,
            )
            ranges = ranges[first : first + MAX_HIGHLIGHTED]
        self._watch_scrolling(textbox, span)

        gui_info = getattr(textbox.elem, 'gui_info', None)
        elem_len = len(textbox.elem) if gui_info else None

        def to_iter(index, start_at=None):
            if gui_info:
                return gui_info.treeindex_to_iter(index, start_at=start_at, elem_len=elem_len)
            return buff.get_iter_at_offset(index)

        # We keep the iterator and index pointing to the end of the previous
        # range so that we continue searching from there for the next one.
        end_iter = None
        old_end = -1
        for start, end in ranges:
            start_iter = to_iter(start, (old_end, end_iter) if end_iter else None)
            end_iter = to_iter(end, (start, start_iter))
            old_end = end
            buff.apply_tag_by_name('search_highlight', start_iter, end_iter)

        select_iters = []
        if ranges and select_match and textbox.role == 'target' and self.select_first_match:
            first = next(m for m in self._get_matches_for_textbox(textbox) if m.start != m.end)
            first_start = to_iter(first.start)
            select_iters = [first_start, to_iter(first.end, (first.start, first_start))]

        if select_iters:
            buff.select_range(off_crlf(select_iters[1]), off_crlf(select_iters[0], backward=True))

    def _visible_offsets(self, textbox):
        """The tree indexes of the first and last character the box shows."""
        gui_info = getattr(textbox.elem, 'gui_info', None)
        rect = textbox.get_visible_rect()
        offsets = []
        for y in (rect.y, rect.y + rect.height):
            _found, itr = textbox.get_iter_at_location(rect.x, y)
            offset = itr.get_offset()
            offsets.append(gui_info.gui_to_tree_index(offset) if gui_info else offset)
        return tuple(offsets)

    def _watch_scrolling(self, textbox, span):
        """Re-highlight when the box scrolls outside C{span}, the part of
        its text highlighted; None: every match is."""
        adjustment = textbox.props.vadjustment
        old = self._scroll_watch.get(textbox)
        if old is not None and old[0] is not adjustment:
            old[0].disconnect(old[1])
            old = None
        if old is None:
            if span is None or adjustment is None:
                self._scroll_watch.pop(textbox, None)
                return
            handler_id = adjustment.connect('value-changed', self._on_textbox_scrolled, textbox)
        else:
            handler_id = old[1]
        self._scroll_watch[textbox] = (adjustment, handler_id, span)

    def _on_textbox_scrolled(self, _adjustment, textbox):
        span = self._scroll_watch.get(textbox, (None, None, None))[2]
        if span is None or not textbox.props.visible:
            return
        top, bottom = self._visible_offsets(textbox)
        if top >= span[0] and (span[1] is None or bottom <= span[1]):
            return
        # Once per scroll, after the scrolling it is part of.
        self._scroll_watch[textbox] = self._scroll_watch[textbox][:2] + (None,)
        GLib.idle_add(self._rehighlight_scrolled, textbox)

    def _rehighlight_scrolled(self, textbox):
        if (
            textbox in self._scroll_watch
            and textbox.props.visible
            and getattr(self.filter, 're_search', None) is not None
        ):
            self._highlight_textbox_matches(textbox, select_match=False)
        return False

    def _make_highlight_tag(self):
        tag = Gtk.TextTag(name='search_highlight')
        tag.set_property('background', 'yellow')
        tag.set_property('foreground', 'black')
        return tag

    def _move_match(self, offset):
        if self.controller.current_mode is not self:
            logging.debug(
                '_move_match: not the current mode (%s is current) - ignoring'
                % (self.controller.current_mode.name if self.controller.current_mode else None)
            )
            return

        if getattr(self, 'matchcursor', None) is None:
            self._cancel_search_timeout()
            self.update_search()
            self._move_match(offset)
            return

        old_match_index = self.matchcursor.index
        if not self.matches or old_match_index != self.matchcursor.index:
            logging.debug(
                '_move_match: no matches or stale matchcursor - re-searching instead of moving'
            )
            self._cancel_search_timeout()
            self.update_search()
            return

        with self._arriving('jump'):
            self.matchcursor.move(offset)
            self.select_match(self.matches[self.matchcursor.index])

    def _arriving(self, kind):
        return self.controller.main_controller.store_controller.arriving(kind)

    def _replace_all(self):
        self.controller.main_controller.undo_controller.record_start()

        repl_str = self.ent_replace.get_text()
        unit_matches = self._get_unit_matches_dict()

        for matches in unit_matches.values():
            for match in reversed(matches):
                self.replace_match(match, repl_str)

        self.controller.main_controller.undo_controller.record_stop()
        self._cancel_search_timeout()
        self.update_search()

    # EVENT HANDLERS #
    def _on_search_focus_out(self, entry, event):
        self._search_cursor_pos = entry.get_position()
        return False

    def _on_search_focus_in(self, entry, event):
        # Tabbing back into the entry otherwise resets the cursor to the
        # start instead of restoring where the user was last editing (#3699).
        pos = self._search_cursor_pos
        if pos is not None:
            GLib.idle_add(entry.set_position, pos)
        return False

    def _on_entry_activate(self, entry):
        logging.debug(
            '_on_entry_activate: Enter activated ent_search (text=%r)' % (entry.get_text())
        )
        self._cancel_search_timeout()
        self.update_search()
        self._move_match(0)  # Select the current match.

    def _on_cursor_changed(self, cursor):
        assert cursor is self.storecursor

        self._highlight_matches()

    def _on_replace_clicked(self, btn):
        if not self.storecursor or not self.ent_search.get_text():
            return
        self._cancel_search_timeout()
        self.update_search()

        if self.chk_replace_all.get_active():
            self._replace_all()
        else:
            current_unit = self.storecursor.deref()
            # Find matches in the current unit.
            unit_matches = [
                match
                for match in self.matches
                if match.unit is current_unit and _replaceable(match)
            ]
            if len(unit_matches) > 0:
                self.controller.main_controller.undo_controller.record_start()
                self.replace_match(unit_matches[0], self.ent_replace.get_text())
                self.controller.main_controller.undo_controller.record_stop()
            elif self.filter.re_search:
                # If there is no current search, we don't want to advance and
                # give the impression that we replaced something (bug 1636)
                with self._arriving('commit'):
                    self.storecursor.move(1)

        self._cancel_search_timeout()
        # Moves on if the unit no longer matches.
        with self._arriving('commit'):
            self.update_search()

    def _on_search_clicked(self, btn):
        self._move_match(1)

    def _on_search_next(self, *args):
        self._move_match(1)

    def _on_search_prev(self, *args):
        self._move_match(-1)

    def _cancel_search_timeout(self):
        """Cancel any pending debounced update_search() call - needed
        before calling update_search() directly, bypassing the
        debounce, so a stale timeout doesn't also fire later."""
        if self._search_timeout:
            GLib.source_remove(self._search_timeout)
            self._search_timeout = 0

    def _on_search_text_changed(self, entry):
        self._cancel_search_timeout()
        self._search_timeout = GLib.timeout_add(self.SEARCH_DELAY, self._update_search_as_typed)

    def _update_search_as_typed(self):
        with self._arriving('typing'):
            return self.update_search()

    def _on_start_search(self, _accel_group, _acceleratable, _keyval, _modifier):
        """F3: unlike a menu item's shortcut, this fires with no file open too."""
        if self.controller.main_controller.store_controller.store is None:
            return
        self._on_find()

    def _on_find(self, *args):
        self.controller.select_mode(self)

    def _on_close_search(self, *args):
        """Escape leaves Search mode for the mode used before it.
        This accelerator is always registered (see _setup_key_bindings()),
        not just while Search is the active mode, so guard on that here -
        otherwise Escape would do this from *any* mode."""
        if self.controller.current_mode is not self:
            return False
        previous = self.controller.previous_mode
        if previous is None or previous is self:
            self.controller.select_default_mode()
        else:
            self.controller.select_mode(previous)
        # The search entry that had the focus is gone.
        self.controller._focus_translation()
        return True

    def _set_search_bg(self, color):
        """Colour ent_search's background - override_background_color()
        is deprecated."""
        style = self.ent_search.get_style_context()
        if self._search_bg_provider is not None:
            style.remove_provider(self._search_bg_provider)
        provider = Gtk.CssProvider()
        # Not '*': that also matches the entry's selection node, and
        # selected text then vanishes into the background (#5151).
        provider.load_from_data(
            ('entry { background-color: %s; background-image: none; }' % color).encode()
        )
        style.add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self._search_bg_provider = provider

    def _on_style_set(self, widget, prev_style=None):
        background = base_color(widget.get_style_context())
        self.default_base = rgba_to_str(background)
        self._set_search_bg(self.default_base)

    def _on_textbox_refreshed(self, textbox, elem):
        """Redoes highlighting after a C{StringElem} render destroyed it.
        Unlike 'unit-modified', undo doesn't suppress this signal, so
        it's also where matches get re-synced after an undo/redo."""
        if not textbox.props.visible or not bool(elem):
            return

        unit = self.unitview.unit
        if unit is not None:
            try:
                role, part_n = self._get_textbox_part(textbox)
            except ValueError:
                role = None
            if role is not None:
                self._sync_matches_for_key((id(unit), role, part_n))

        self._highlight_textbox_matches(textbox, select_match=False)

    def _on_unit_modified(self, unit_controller, current_unit):
        # Modifications can only affect the target:
        part_ns = {m.part_n for m in self._get_matches_for_unit(current_unit) if m.part == 'target'}
        for part_n in part_ns:
            self._sync_matches_for_key((id(current_unit), 'target', part_n))

    def _connect_undo_redo(self):
        self._disconnect_undo_redo()
        gui = getattr(getattr(self.controller.main_controller, 'view', None), 'gui', None)
        if gui is None:
            return
        for name in ('mnu_undo', 'mnu_redo'):
            item = gui.get_object(name)
            self._undo_redo_ids.append((item, item.connect_after('activate', self._on_undo_redo)))

    def _disconnect_undo_redo(self):
        for item, handler_id in getattr(self, '_undo_redo_ids', []):
            item.disconnect(handler_id)
        self._undo_redo_ids = []

    def _on_undo_redo(self, _item):
        # Undo and redo can bring back text the search matches (#4384).
        # Wait for the undo's own deferred refresh to write the text back.
        # A search that took too long would only block again.
        text = self.ent_search.get_text()
        if text and text != self._timed_out_search:
            self._cancel_search_timeout()
            self._search_timeout = GLib.timeout_add(self.SEARCH_DELAY, self._refresh_results)

    def _refresh_results(self):
        """Re-run the search over the file without moving the cursor."""
        self._search_timeout = 0
        # The box's text, not the last search's: undo can come before
        # the search for newly typed text has run (#4844).
        indexes = self._search_units()
        self.matchcursor = Cursor(self.matches, range(len(self.matches)))
        self._match_text_cache = {}
        for match in self.matches:
            self._match_text_cache.setdefault(self._match_key(match), match.get_getter()())

        # Stay on the unit undo loaded, even if it no longer matches: pin
        # the cursor to it before the results change.
        current = self.controller.main_controller.unit_controller.current_unit
        units = self.storecursor.model.get_units()
        index = next((i for i, unit in enumerate(units) if unit is current), -1)
        if index >= 0:
            self.storecursor.force_index(index)
        self.storecursor.set_indices(indexes, keep_current=True)
        # Find Next/Previous go on from that unit's match.
        self.matchcursor.index = next(
            (i for i, match in enumerate(self.matches) if match.unit is current), 0
        )
        if indexes:
            self._set_search_bg(self.default_base)
        else:
            self._set_search_bg(current_theme['warning_bg'])
            self.filter.re_search = None
        self._highlight_matches()
        return False

    def _refresh_proxy(self, *args):
        self._cancel_search_timeout()
        self.update_search()
