#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging

from gi.repository import Gdk, GLib, Gtk
from gi.repository.GObject import SignalFlags
from translate.storage.placeables import StringElem
from translate.storage.placeables import parse as elem_parse

from virtaal.common.platform import platform
from virtaal.support.translate_compat import forceunicode
from virtaal.views import placeablesguiinfo, theme
from virtaal.views.markup import shown_text
from virtaal.views.theme import current_theme
from virtaal.views.widgets import menuclicks


def colors_equal(a, b):
    """Compare two colors that could be Gdk.RGBA or str."""
    if isinstance(a, str):
        x = Gdk.RGBA()
        x.parse(a)
        a = x

    if isinstance(b, str):
        x = Gdk.RGBA()
        x.parse(b)
        b = x

    return a.equal(b)


def unlock_partly_covered_leaves(elem, start, end):
    """Make each non-editable leaf that [start, end) only partly covers
    plain text, since the toolkit refuses to edit inside one. Every
    such leaf with text is parsed from the text (%s, &amp;, a newline),
    so a reparse recognises whatever is left of it. With start == end,
    this unlocks a leaf that offset falls strictly inside of.
    @returns: Whether any leaf was unlocked."""
    unlocked = False
    for leaf in elem.flatten():
        if leaf.iseditable:
            continue
        leaf_start = elem.elem_offset(leaf)
        leaf_end = leaf_start + len(leaf)
        if start < leaf_end and leaf_start < end and not (start <= leaf_start and leaf_end <= end):
            parent = elem.get_parent_elem(leaf)
            if parent is None:
                continue
            parent.sub = [StringElem(str(leaf)) if sub is leaf else sub for sub in parent.sub]
            unlocked = True
    return unlocked


_suggestion_provider = None
_suggestion_color = None


def off_crlf(itr, backward=False):
    """C{itr}, moved past the LF (or with C{backward}, before the CR) if it's
    between a CR and its LF: an offset from before the buffer was rebuilt,
    or a match starting or ending there, can land there, where Pango has no
    cursor position and logs criticals."""
    before = itr.copy()
    if itr.get_char() == '\n' and before.backward_char() and before.get_char() == '\r':
        if backward:
            itr.backward_char()
        else:
            itr.forward_char()
    return itr


def _ensure_suggestion_css(screen):
    """Style a suggestion's selection as subtle text rather than a real
    selection. Screen-wide, since the selection node doesn't see
    providers added to the textview's own style context."""
    global _suggestion_provider, _suggestion_color
    color = current_theme['subtle_fg']
    if _suggestion_provider is None:
        _suggestion_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            screen, _suggestion_provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
    if color != _suggestion_color:
        _suggestion_provider.load_from_data(
            (
                'textview.suggestion text selection '
                '{ color: %s; background-color: transparent; }' % color
            ).encode()
        )
        _suggestion_color = color


class TextBox(Gtk.TextView):
    """
    A C{Gtk.TextView} extended to work with our nifty L{StringElem} parsed
    strings.
    """

    __gtype_name__ = 'TextBox'
    __gsignals__ = {
        'element-selected': (SignalFlags.RUN_FIRST, None, (object,)),
        'key-pressed': (SignalFlags.RUN_LAST, bool, (object, str)),
        'refreshed': (SignalFlags.RUN_FIRST, None, (object,)),
        'text-deleted': (SignalFlags.RUN_LAST, bool, (object, object, int, int, object)),
        'text-inserted': (SignalFlags.RUN_LAST, bool, (object, int, object)),
        'changed': (SignalFlags.RUN_LAST, None, ()),
    }

    # On macOS GTK logs a gdk_atom_intern critical for every clipboard
    # format without a MIME type whenever the clipboard's formats are listed
    # (a paste, the context menu), and GtkTextBuffer's copy offers four
    # (#4647). So copy and paste plain text there: it's all a translation takes.

    def do_copy_clipboard(self):
        if not platform.is_mac:
            Gtk.TextView.do_copy_clipboard(self)
            return
        bounds = self.get_buffer().get_selection_bounds()
        if bounds:
            Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(
                self.get_buffer().get_text(*bounds, False), -1
            )

    def do_cut_clipboard(self):
        if not platform.is_mac:
            Gtk.TextView.do_cut_clipboard(self)
            return
        self.do_copy_clipboard()
        self.get_buffer().delete_selection(True, self.get_editable())

    def do_paste_clipboard(self):
        if not platform.is_mac:
            Gtk.TextView.do_paste_clipboard(self)
            return
        text = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).wait_for_text()
        if text is None or not self.get_editable():
            return
        buffer = self.get_buffer()
        buffer.begin_user_action()
        buffer.delete_selection(True, True)
        buffer.insert_interactive_at_cursor(text, -1, True)
        buffer.end_user_action()
        self.scroll_mark_onscreen(buffer.get_insert())

    SPECIAL_KEYS = {
        'alt-down': [(Gdk.KEY_Down, Gdk.ModifierType.MOD1_MASK)],
        'alt-left': [(Gdk.KEY_Left, Gdk.ModifierType.MOD1_MASK)],
        'alt-right': [(Gdk.KEY_Right, Gdk.ModifierType.MOD1_MASK)],
        'enter': [(Gdk.KEY_Return, 0), (Gdk.KEY_KP_Enter, 0)],
        'ctrl-enter': [
            (Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK),
            (Gdk.KEY_KP_Enter, Gdk.ModifierType.CONTROL_MASK),
        ],
        'ctrl-shift-enter': [
            (Gdk.KEY_Return, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK),
            (Gdk.KEY_KP_Enter, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK),
        ],
        'shift-tab': [
            (Gdk.KEY_ISO_Left_Tab, Gdk.ModifierType.SHIFT_MASK),
            (Gdk.KEY_Tab, Gdk.ModifierType.SHIFT_MASK),
        ],
        'ctrl-tab': [
            (Gdk.KEY_ISO_Left_Tab, Gdk.ModifierType.CONTROL_MASK),
            (Gdk.KEY_Tab, Gdk.ModifierType.CONTROL_MASK),
        ],
        'ctrl-shift-tab': [
            (Gdk.KEY_ISO_Left_Tab, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK),
            (Gdk.KEY_Tab, Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK),
        ],
    }
    """A table of name-keybinding mappings. The name (key) is passed as the
    second parameter to the 'key-pressed' event."""
    unselectables = [StringElem]
    """A list of classes that should not be selectable with Alt+Left or Alt+Right."""

    # INITIALIZERS #
    def __init__(self, main_controller, text=None, selector_textbox=None, role=None):
        """Constructor.
        @type  main_controller: L{virtaal.controllers.main_controller}
        @param main_controller: The main controller instance.
        @type  text: String
        @param text: The initial text to set in the new text box. Optional.
        @type  selector_textbox: C{TextBox}
        @param selector_textbox: The text box in which placeable selection
            (@see{select_elem}) should happen. Optional."""
        super().__init__()
        self.set_input_hints(self.get_input_hints() | Gtk.InputHints.NO_EMOJI)
        self.buffer = self.get_buffer()
        self.elem = None
        self.main_controller = main_controller
        self.placeables_controller = main_controller.placeables_controller
        self.refresh_cursor_pos = -1
        self._structural_change_pending = False
        self._render_pending = False
        self.elem_before_edit = None
        self.role = role
        # Removes characters the unit's file format can't store, or None.
        self.text_filter = None
        # Called with how many characters text_filter removed from one change.
        self.on_filtered = None
        self.selector_textbox = selector_textbox or self
        self.selector_textboxes = [selector_textbox or self]
        self.selected_elem = None
        self.selected_elem_index = None
        self._suggestion = None
        self._completion_popup = None
        # Hides the typed text while a suggestion shows its final form.
        self._typed_tag = None
        # The tag table is shared (search highlight, gtkspell): remove only ours.
        self._placeable_tags = []
        # A selection is shown by tags over the placeables' own, so that
        # selecting doesn't redo every placeable's tag (#4347).
        self._selection_tags = []
        self._selected_in_base = None
        # Widgets rendered while this is a list wait to be attached.
        self._deferred_children = None
        self._last_cursor_offset = 0
        self.undo_controller = main_controller.undo_controller

        self.__connect_default_handlers()

        if self.placeables_controller is None or self.undo_controller is None:
            # This should always happen, because the text boxes are created
            # when the unit controller is created, which happens before the
            # creation of the placeables- and undo controllers.
            self.__controller_connect_id = main_controller.connect(
                'controller-registered', self.__on_controller_register
            )
        if text:
            self.set_text(text)

    def __connect_default_handlers(self):
        self.connect('button-press-event', self._on_event_remove_suggestion)
        self.connect('focus-out-event', self._on_event_remove_suggestion)
        self.connect('key-press-event', self._on_key_pressed)
        self.connect('move-cursor', self._on_event_remove_suggestion)
        self.connect('populate-popup', self._on_populate_popup)
        self.connect('unmap', self._on_event_remove_suggestion)
        self.connect('unmap', self._on_unmap)
        self.buffer.connect('insert-text', self._on_insert_text)
        self.buffer.connect_after('insert-text', self._on_insert_text_after)
        self.buffer.connect('delete-range', self._on_delete_range)
        self.buffer.connect('begin-user-action', self._on_begin_user_action)
        self.buffer.connect('end-user-action', self._on_end_user_action)
        self.buffer.connect('mark-set', self._on_mark_set)

    def _get_suggestion(self):
        return self._suggestion

    def _set_suggestion(self, value):
        if value is None:
            self.hide_suggestion()
            self._suggestion = None
            self.get_style_context().remove_class('suggestion')
            return

        if not (
            isinstance(value, dict)
            and 'text' in value
            and value['text']
            and 'offset' in value
            and value['offset'] >= 0
        ):
            raise ValueError('invalid suggestion dictionary: %s' % (value))

        if self.suggestion_is_visible():
            self.suggestion = None
        self._suggestion = value
        self.show_suggestion()

    suggestion = property(_get_suggestion, _set_suggestion)

    @property
    def completion_popup(self):
        if self._completion_popup is None:
            from virtaal.views.widgets.completionpopup import CompletionPopup

            self._completion_popup = CompletionPopup()
        return self._completion_popup

    # OVERRIDDEN METHODS #
    def get_stringelem(self):
        if self.elem is None:
            return None
        return elem_parse(self.elem, self.placeables_controller.get_parsers_for_textbox(self))

    def get_text(self, start_iter=None, end_iter=None):
        """Return the text rendered in this text box.
        Uses C{Gtk.TextBuffer.get_text()}."""
        if isinstance(start_iter, int):
            start_iter = self.buffer.get_iter_at_offset(start_iter)
        if isinstance(end_iter, int):
            end_iter = self.buffer.get_iter_at_offset(end_iter)
        if start_iter is None:
            start_iter = self.buffer.get_start_iter()
        if end_iter is None:
            end_iter = self.buffer.get_end_iter()
        return forceunicode(self.buffer.get_text(start_iter, end_iter, include_hidden_chars=True))

    def set_text(self, text, update=False):
        """Set the text rendered in this text box.
        Uses C{Gtk.TextBuffer.set_text()}.
        @type  text: str|str|L{StringElem}
        @param text: The text to render in this text box."""
        if not isinstance(text, StringElem):
            text = StringElem(text)

        if self.elem is None:
            self.elem = StringElem('')

        if text is not self.elem:
            # If text is self.elem, we are busy with a refresh and we should remember the selected element.
            self.selected_elem = None
            self.selected_elem_index = None

            if self.text_filter is not None:
                text = text.copy()
                length = len(str(text))
                text.apply_to_strings(self.text_filter)
                self._report_filtered(length - len(str(text)))

            # We have to edit the existing .elem for the sake of the undo controller
            if self.placeables_controller:
                self.elem.sub = [
                    elem_parse(text, self.placeables_controller.get_parsers_for_textbox(self))
                ]
                self.elem.prune()
            else:
                self.elem.sub = [text]
            self.update_tree()
        elif update:
            self.update_tree()
        self.emit("changed")

    # METHODS #
    def add_default_gui_info(self, elem):
        """Add default GUI info to string elements in the tree that does not
        have any GUI info.

        Only leaf nodes are (currently) extended with a C{StringElemGUI}
        (or sub-class) instance. Other nodes has C{gui_info} set to C{None}.

        @type  elem: StringElem
        @param elem: The root of the string element tree to add default
            GUI info to.
        """
        if not isinstance(elem, StringElem):
            return

        if not hasattr(elem, 'gui_info') or not elem.gui_info:
            if not self.placeables_controller:
                return
            elem.gui_info = self.placeables_controller.get_gui_info(elem)(elem=elem, textbox=self)

        for sub in elem.sub:
            self.add_default_gui_info(sub)

    def apply_gui_info(self, elem, include_subtree=True, offset=None, tags=None):
        if tags is None:
            tags = self._placeable_tags
        if getattr(elem, 'gui_info', None):
            if offset is None:
                offset = self.elem.gui_info.index(elem)
            # logging.debug('offset for %s: %d' % (repr(elem), offset))
            if offset >= 0:
                # logging.debug('[%s] at offset %d' % (str(elem).encode('utf-8'), offset))
                start_index = offset
                end_index = offset + elem.gui_info.length()
                for tag, tag_start, tag_end in elem.gui_info.create_tags():
                    if tag is None:
                        continue
                    # Calculate tag start and end offsets
                    if tag_start is None:
                        tag_start = 0
                    if tag_end is None:
                        tag_end = end_index
                    if tag_start < 0:
                        tag_start += end_index + 1
                    else:
                        tag_start += start_index
                    if tag_end < 0:
                        tag_end += end_index + 1
                    else:
                        tag_end += start_index
                    if tag_start < start_index:
                        tag_start = start_index
                    if tag_end > end_index:
                        tag_end = end_index

                    # logging.debug('  Apply tag at interval (%d, %d) [%s]' % (tag_start, tag_end, self.get_text(*iters)))
                    if (
                        not include_subtree
                        or not colors_equal(elem.gui_info.fg, placeablesguiinfo.StringElemGUI.fg)
                        or not colors_equal(elem.gui_info.bg, placeablesguiinfo.StringElemGUI.bg)
                    ):
                        self.buffer.get_tag_table().add(tag)
                        tags.append(tag)
                        start_iter = self.buffer.get_iter_at_offset(tag_start)
                        end_iter = self.buffer.get_iter_at_offset(tag_end)
                        self.buffer.apply_tag(tag, start_iter, end_iter)

        if include_subtree:
            for sub, index in elem.gui_info.iter_sub_with_index():
                if isinstance(sub, StringElem):
                    self.apply_gui_info(sub, offset=index + offset, tags=tags)

    def _remove_placeable_tags(self):
        self._remove_selection_tags()
        self._remove_tags(self._placeable_tags)
        self._placeable_tags = []

    def _remove_selection_tags(self):
        self._remove_tags(self._selection_tags)
        self._selection_tags = []

    def _remove_tags(self, tags):
        tagtable = self.buffer.get_tag_table()
        # Newest first: GTK renumbers every tag above a removed one.
        for tag in reversed(tags):
            tagtable.remove(tag)

    def _apply_all_tags(self):
        self._remove_placeable_tags()
        # The whole text's own colours, under every placeable's.
        self.apply_gui_info(self.elem, include_subtree=False)
        self.apply_gui_info(self.elem)
        # Its tag has the selected colours until the next full apply.
        self._selected_in_base = self.selected_elem

    def _dim_nul_symbols(self):
        """A NUL shows as a symbol (#4349), dimmed like a pilcrow: it
        isn't text anyone can see."""
        text = str(self.elem)
        if '\0' not in text:
            return
        table = self.buffer.get_tag_table()
        tag = table.lookup('nul_symbol') or self.buffer.create_tag('nul_symbol')
        tag.props.foreground = current_theme['subtle_fg']
        tag.set_priority(table.get_size() - 1)
        gui_info = self.elem.gui_info
        for index, char in enumerate(text):
            if char == '\0':
                start = gui_info.treeindex_to_iter(index, elem_len=len(text))
                end = start.copy()
                end.forward_char()
                self.buffer.apply_tag(tag, start, end)

    def _show_selection(self, elem):
        """Show C{elem} as selected over the placeables' own tags."""
        self._remove_selection_tags()
        stale = self._selected_in_base
        if stale is not None and stale is not elem and getattr(stale, 'gui_info', None):
            self.apply_gui_info(stale, include_subtree=False, tags=self._selection_tags)
        self.apply_gui_info(elem, include_subtree=False, tags=self._selection_tags)

    def get_cursor_position(self):
        return self.buffer.props.cursor_position

    def hide_suggestion(self):
        self._show_typed()
        if not self.suggestion_is_visible():
            return
        selection = self.buffer.get_selection_bounds()

        self.buffer.handler_block_by_func(self._on_delete_range)
        self.buffer.delete(*selection)
        self.buffer.handler_unblock_by_func(self._on_delete_range)

    def insert_translation(self, elem):
        """Insert C{elem}'s translation at the cursor, or offer its candidates
        to choose from. Returns C{False} if the insert waits on a choice."""
        candidates = elem.gui_info.get_insert_candidates()
        if candidates:
            self._show_insert_candidates(candidates)
            return False

        # Group the selection-delete with whatever follows into one undo entry.
        recording = self.undo_controller and not self.undo_controller.model.recording
        if recording:
            self.undo_controller.record_start()

        selection = self.buffer.get_selection_bounds()
        if selection:
            self.buffer.delete(*selection)

        while Gtk.events_pending():
            Gtk.main_iteration()

        cursor_pos = self.buffer.props.cursor_position
        translation = elem.translate()
        if isinstance(translation, StringElem):
            self.add_default_gui_info(translation)
            insert_offset = self.elem.gui_info.gui_to_tree_index(cursor_pos)
            self.elem_before_edit = self.elem.copy()
            self.elem.insert(insert_offset, translation)
            self.elem.prune()

            self.emit('text-inserted', translation, cursor_pos, self.elem)

            if hasattr(translation, 'gui_info'):
                cursor_pos += translation.gui_info.length()
            else:
                cursor_pos += len(translation)
        else:
            self.buffer.insert_at_cursor(translation)
            cursor_pos += len(translation)
        if recording:
            self.undo_controller.record_stop()
        self.refresh_cursor_pos = cursor_pos
        self.refresh(update=True)
        return True

    def insert_text(self, text):
        """Insert plain C{text} at the cursor, over the selection if any, as
        one typed edit: one undo entry, and the unit is marked modified."""
        if not self.get_editable():
            return
        if self.suggestion_is_visible():
            self.suggestion = None
        self.buffer.begin_user_action()
        self.buffer.delete_selection(True, True)
        self.buffer.insert_interactive_at_cursor(text, -1, True)
        self.buffer.end_user_action()

    def _show_insert_candidates(self, candidates):
        # Deferred so the text layout is valid when positioning the popup.
        def show():
            if not self.get_mapped():
                return False
            bounds = self.buffer.get_selection_bounds()
            if bounds:
                start, end = (itr.get_offset() for itr in bounds)
            else:
                start = end = self.buffer.props.cursor_position
            self.completion_popup.show_at(
                self,
                start,
                candidates,
                lambda text: self._insert_candidate(text, start, end),
            )
            return False

        GLib.idle_add(show)

    def _accept_suggestion(self, suggestion):
        """Insert suggestion's text; with a 'typed' count, its text is the
        final form of the word, which replaces as many characters typed
        before it (another case, digits or script)."""
        start = suggestion['offset']
        text = suggestion['text']
        typed = suggestion.get('typed')
        if not typed:
            self.buffer.insert(self.buffer.get_iter_at_offset(start), text)
            return
        recording = self.undo_controller and not self.undo_controller.model.recording
        if recording:
            self.undo_controller.record_start()
        start -= typed
        self.buffer.delete(
            self.buffer.get_iter_at_offset(start),
            self.buffer.get_iter_at_offset(start + typed),
        )
        self.buffer.insert(self.buffer.get_iter_at_offset(start), text)
        if recording:
            self.undo_controller.record_stop()

    def _insert_candidate(self, text, start, end):
        # The selection-delete and the insert are one undo entry.
        recording = self.undo_controller and not self.undo_controller.model.recording
        if recording:
            self.undo_controller.record_start()
        if end > start:
            self.buffer.delete(
                self.buffer.get_iter_at_offset(start), self.buffer.get_iter_at_offset(end)
            )
        self.refresh_cursor_pos = start
        self.buffer.insert(self.buffer.get_iter_at_offset(start), text)
        if recording:
            self.undo_controller.record_stop()
        self.emit('changed')
        self.move_elem_selection(1)

    def move_elem_selection(self, offset):
        """Move the source placeable selection C{offset} places, stopping at
        the first and last placeable."""
        source = self.selector_textbox
        elems = source.selectable_elems()
        if not elems:
            return
        if source._has_valid_selection(elems):
            index = max(0, min(source.selected_elem_index + offset, len(elems) - 1))
        else:
            index = 0 if offset > 0 else len(elems) - 1
        source.select_elem(elem=elems[index])
        self.__color_selector_textboxes()

    def selectable_elems(self):
        """The placeables that can be selected for insertion, in order."""
        if self.elem is None:
            return []
        return [e for e in self.elem.depth_first() if e.__class__ not in self.unselectables]

    def select_first_elem(self):
        """Select the first placeable, unless one is already selected."""
        if not getattr(self.elem, 'gui_info', None):
            return  # Not rendered with placeables, so nothing to highlight.
        elems = self.selectable_elems()
        if elems and not self._has_valid_selection(elems):
            self.select_elem(elem=elems[0])

    def _has_valid_selection(self, elems):
        # The selection goes stale when the text is re-parsed (e.g. a
        # terminology rescan replaces the placeables).
        return self.selected_elem_index is not None and any(e is self.selected_elem for e in elems)

    @staticmethod
    def __set_selector_fg(widget, color):
        """Colour one selector's parent - override_color() is
        deprecated. Tracks its own provider on the widget itself,
        since each of self.selector_textboxes' parents needs its
        own (this recolours all of them on every selection
        change)."""
        style = widget.get_style_context()
        old = getattr(widget, '_selector_fg_provider', None)
        if old is not None:
            style.remove_provider(old)
        provider = Gtk.CssProvider()
        provider.load_from_data(('* { color: %s; }' % color).encode())
        style.add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        widget._selector_fg_provider = provider

    def __color_selector_textboxes(self, *args):
        """Put a highlighting border around the current selector text box."""
        if not hasattr(self, 'selector_color'):
            self.selector_color = current_theme['selector_textbox']
        if not hasattr(self, 'nonselector_color'):
            fg = self.get_parent().get_style_context().get_color(Gtk.StateType.NORMAL)
            self.nonselector_color = theme.rgba_to_str(fg)

        for selector in self.selector_textboxes:
            if selector is self.selector_textbox:
                self.__set_selector_fg(selector.get_parent(), self.selector_color)
            else:
                self.__set_selector_fg(selector.get_parent(), self.nonselector_color)

    def _on_unmap(self, _widget):
        # The scrolled window next ends a running scroll animation, and GTK
        # logs criticals if a value-changed handler sets the value then.
        for adjustment in (self.props.hadjustment, self.props.vadjustment):
            if adjustment is not None:
                adjustment.set_value(adjustment.get_value())

    def place_cursor(self, cursor_pos):
        cursor_iter = off_crlf(self.buffer.get_iter_at_offset(cursor_pos))
        # logging.debug('setting cursor to position %d' % (cursor_pos))
        self.buffer.place_cursor(cursor_iter)
        # Make sure the cursor is visible to reduce jitters (with backspace at
        # the end of a long unit with scrollbar, for example). Unlike
        # scroll_to_iter(), this waits for the rebuilt buffer's line heights.
        self.scroll_mark_onscreen(self.buffer.get_insert())

    def restyle(self):
        """Redraw the text in the theme's current colours: its tags
        keep the colours they were made with."""
        gui_info = getattr(self.selected_elem, 'gui_info', None)
        if gui_info is not None:
            gui_info.fg = current_theme['selected_placeable_fg']
            gui_info.bg = current_theme['selected_placeable_bg']
        self.refresh(update=True)

    def refresh(self, preserve_selection=True, update=False):
        """Refresh the text box by setting its text to the current text."""
        if not self.props.visible:
            return  # Don't refresh if this text box is not going to be seen anyway
        # logging.debug('self.refresh_cursor_pos = %d' % (self.refresh_cursor_pos))
        if self.refresh_cursor_pos < 0:
            self.refresh_cursor_pos = self.buffer.props.cursor_position
        selection = [itr.get_offset() for itr in self.buffer.get_selection_bounds()]

        if self.elem is not None:
            self.set_text(self.elem, update=update)
        else:
            self.set_text(self.get_text())

        if preserve_selection and selection:
            self.buffer.select_range(
                off_crlf(self.buffer.get_iter_at_offset(selection[0]), backward=True),
                off_crlf(self.buffer.get_iter_at_offset(selection[1])),
            )
        elif self.refresh_cursor_pos >= 0:
            self.place_cursor(self.refresh_cursor_pos)
        self.refresh_cursor_pos = -1

        self.emit('refreshed', self.elem)

    def select_elem(self, elem=None, offset=None):
        if elem is not None and offset is not None:
            raise ValueError('Only one of "elem" or "offset" may be specified.')

        if elem is None and offset is None:
            # Clear current selection
            # logging.debug('Clearing selected placeable from %s' % (repr(self)))
            if self.selected_elem is not None:
                # logging.debug('Selected item *was* %s' % (repr(self.selected_elem)))
                self.selected_elem.gui_info = None
                self.add_default_gui_info(self.selected_elem)
                self.selected_elem = None
            self.selected_elem_index = None
            self.emit('element-selected', self.selected_elem)
            return

        filtered_elems = self.selectable_elems()
        if not filtered_elems:
            return

        if elem is None and offset is not None:
            if self.selected_elem_index is not None and not (0 <= offset < len(filtered_elems)):
                # Clear selection when we go past the first or last placeable
                self.select_elem(None)
                self._apply_all_tags()
                return
            return self.select_elem(elem=filtered_elems[offset % len(filtered_elems)])

        if elem not in filtered_elems:
            return

        # Reset the default tag for the previously selected element
        if self.selected_elem is not None:
            self.selected_elem.gui_info = None
            self.add_default_gui_info(self.selected_elem)

        i = 0
        for fe in filtered_elems:
            if fe is elem:
                break
            i += 1
        self.selected_elem_index = i
        self.selected_elem = elem
        # logging.debug('Selected element: %s (%s)' % (repr(self.selected_elem), str(self.selected_elem)))
        if not hasattr(elem, 'gui_info') or not elem.gui_info:
            elem.gui_info = placeablesguiinfo.StringElemGUI(
                elem,
                self,
                fg=current_theme['selected_placeable_fg'],
                bg=current_theme['selected_placeable_bg'],
            )
        else:
            elem.gui_info.fg = current_theme['selected_placeable_fg']
            elem.gui_info.bg = current_theme['selected_placeable_bg']
        self._show_selection(elem)
        cursor_offset = self.elem.find(self.selected_elem) + len(self.selected_elem)
        if getattr(self.elem, 'gui_info', None):
            # A buffer offset: widgets, like a newline's pilcrow, add to it (#4348).
            cursor_offset = self.elem.gui_info.treeindex_to_iter(cursor_offset).get_offset()
        self.place_cursor(cursor_offset)
        self.emit('element-selected', self.selected_elem)

    def show_suggestion(self, suggestion=None):
        if isinstance(suggestion, dict):
            self.suggestion = suggestion  # The setter shows it.
            return
        if self.suggestion is None:
            return
        iters = (self.buffer.get_iter_at_offset(self.suggestion['offset']),)
        self.buffer.handler_block_by_func(self._on_insert_text)
        self.buffer.insert(iters[0], self.suggestion['text'])
        self.buffer.handler_unblock_by_func(self._on_insert_text)
        iters = (
            self.buffer.get_iter_at_offset(self.suggestion['offset']),
            self.buffer.get_iter_at_offset(
                self.suggestion['offset'] + len(self.suggestion['text'])
            ),
        )
        self.buffer.select_range(*iters)
        self._hide_typed(self.suggestion)
        _ensure_suggestion_css(self.get_screen())
        self.get_style_context().add_class('suggestion')

    def _hide_typed(self, suggestion):
        """Show a final form instead of the typed text before it."""
        typed = suggestion.get('typed')
        if not typed:
            return
        if self._typed_tag is None:
            self._typed_tag = self.buffer.create_tag(None, invisible=True)
        offset = suggestion['offset']
        self.buffer.apply_tag(
            self._typed_tag,
            self.buffer.get_iter_at_offset(offset - typed),
            self.buffer.get_iter_at_offset(offset),
        )

    def _show_typed(self):
        if self._typed_tag is not None:
            self.buffer.remove_tag(
                self._typed_tag, self.buffer.get_start_iter(), self.buffer.get_end_iter()
            )

    def suggestion_is_visible(self):
        """Checks whether the current text suggestion is visible."""
        selection = self.buffer.get_selection_bounds()
        if not selection or self.suggestion is None:
            return False
        start_offset = selection[0].get_offset()
        text = self.buffer.get_text(*selection, include_hidden_chars=False)
        return (
            self.suggestion['text']
            and self.suggestion['text'] == text
            and self.suggestion['offset'] >= 0
            and self.suggestion['offset'] == start_offset
        )

    def update_tree(self):
        if not self.placeables_controller:
            return
        if self.elem is None:
            self.elem = StringElem('')

        self.add_default_gui_info(self.elem)

        self.buffer.handler_block_by_func(self._on_delete_range)
        self.buffer.handler_block_by_func(self._on_insert_text)
        self.buffer.handler_block_by_func(self._on_insert_text_after)
        # Tags applied with thousands of widgets (a pilcrow per newline)
        # in the view cost time per widget, so the widgets go in after.
        self._deferred_children = []
        try:
            self.elem.gui_info.render()
            self.show_suggestion()
            # At this point we have a tree of string elements with GUI info.
            self._apply_all_tags()
            self._dim_nul_symbols()
        finally:
            children, self._deferred_children = self._deferred_children, None
            for child, anchor in children:
                self.add_child_at_anchor(child, anchor)
            self.buffer.handler_unblock_by_func(self._on_delete_range)
            self.buffer.handler_unblock_by_func(self._on_insert_text)
            self.buffer.handler_unblock_by_func(self._on_insert_text_after)

    def add_child_at_anchor(self, child, anchor):
        if self._deferred_children is not None:
            self._deferred_children.append((child, anchor))
        else:
            super().add_child_at_anchor(child, anchor)

    # EVENT HANDLERS #
    def __on_controller_register(self, main_controller, controller):
        if controller is main_controller.placeables_controller:
            self.placeables_controller = controller
        elif controller is main_controller.undo_controller:
            self.undo_controller = controller

        if self.placeables_controller is not None and self.undo_controller is not None:
            main_controller.disconnect(self.__controller_connect_id)

    def _on_begin_user_action(self, buffer):
        if not self.undo_controller:
            # Maybe not ready yet, so we'll loose a bit of undo data
            return
        if not self.undo_controller.model.recording:
            self.undo_controller.record_start()

    @staticmethod
    def _is_inside_newline(itr):
        """Whether C{itr} sits between a newline's pilcrow and its line break."""
        if itr.get_char() != '\n' or itr.is_start():
            return False
        before = itr.copy()
        before.backward_char()
        anchor = before.get_child_anchor()
        return anchor is not None and any(
            getattr(w, 'is_newline_marker', False) for w in anchor.get_widgets()
        )

    def _on_mark_set(self, buffer, itr, mark):
        if mark is not buffer.get_insert():
            return
        offset = itr.get_offset()
        previous, self._last_cursor_offset = self._last_cursor_offset, offset
        if not self._is_inside_newline(itr):
            return
        # Moving right steps over the whole newline; anything else (Left,
        # a click or End on the line) stays at the end of the line.
        target = buffer.get_iter_at_offset(offset + 1 if previous == offset - 1 else offset - 1)
        if buffer.get_iter_at_mark(buffer.get_selection_bound()).get_offset() == offset:
            buffer.place_cursor(target)
        else:
            buffer.move_mark(mark, target)

    def _on_end_user_action(self, buffer):
        if not self.undo_controller:
            return
        if self.undo_controller.model.recording:
            self.undo_controller.record_stop()
        # A typed placeable's widgets only reach the buffer in the deferred refresh.
        if (
            self.elem is not None
            and not self._structural_change_pending
            and not self._render_pending
            and not self._matches_tree(self.get_text(), self.buffer.get_char_count())
        ):
            logging.warning('Target text out of step with its placeables: %r', self.elem)
            self._structural_change_pending = True
        if self._structural_change_pending:
            self._structural_change_pending = False
            self.refresh(update=True)
        elif self.refresh_cursor_pos >= 0:
            # No structure changed, so the buffer already matches self.elem -
            # skip the rebuild, just keep the cursor onscreen. set_text()
            # would normally emit 'changed' as part of that rebuild - do it
            # directly instead, or the edit never reaches unit.target.
            if not self._render_pending:
                # Else the offset is for the pending render's buffer, with
                # its new widgets: in this one it can fall inside a CRLF.
                self.place_cursor(self.refresh_cursor_pos)
            self.refresh_cursor_pos = -1
            self.emit("changed")

    def _delete_at_placeable_boundary(
        self,
        start_iter,
        start_elem,
        start_elem_offset,
        start_elem_len,
        cursor_pos,
        key_is_delete,
        start_offset,
        end_offset,
    ):
        """Handle a single-character Backspace/Delete landing on one of
        the four boundary positions around a placeable, per the table
        below. Returns (done, deleted, parent, index, start_offset,
        end_offset); done is True if this fully handled the deletion
        (the generic range-delete fallback must then be skipped)."""
        deleted, parent, index = None, None, None
        position = None
        #################################
        #  Placeable:  |<<|content|>>|  #
        #  Cursor:     a  b       c  d  #
        # ===============================#
        #           Editable            #
        # ===============================#
        #   |  Backspace  |  Delete     #
        # ---|-------------|-------------#
        # a |  N/A        |  Placeable  #
        # b |  Nothing    | @Delete "c" #
        # c | @Delete "t" |  Nothing    #
        # d |  Placeable  |  N/A        #
        # ===============================#
        #         Non-Editable          #
        # ===============================#
        # a |  N/A        |  Placeable  #
        # b | *Nothing    | *Nothing    #
        # c | *Nothing    | *Nothing    #
        # d |  Placeable  |  N/A        #
        #################################
        # The table above specifies what should be deleted for editable and
        # non-editable placeables when the cursor is at a specific boundary
        # position (a, b, c, d) and a specified key is pressed (backspace or
        # delete). Without widgets, positions b and c fall away.
        #
        # @ It is unnecessary to handle these cases, as long as control drops
        #   through to a place where it is handled below.
        # * Or "Placeable" depending on the value of the XXX flag in the
        #   placeable's GUI info object

        # First we check if we fall in any of the situations represented by
        # the table above.
        has_start_widget = has_end_widget = False
        if hasattr(start_elem, 'gui_info'):
            has_start_widget = start_elem.gui_info.has_start_widget()
            has_end_widget = start_elem.gui_info.has_end_widget()

        if cursor_pos == start_elem_offset:
            position = 'a'
        elif has_start_widget and cursor_pos == start_elem_offset + 1:
            position = 'b'
        elif has_end_widget and cursor_pos == start_elem_offset + start_elem_len - 1:
            position = 'c'
        elif cursor_pos == start_elem_offset + start_elem_len:
            position = 'd'

        done = False
        # If the current state is in the table, handle it
        if position:
            # logging.debug('(a)<<(b)content(c)>>(d)   pos=%s' % (position))
            if (position == 'a' and not key_is_delete) or (position == 'd' and key_is_delete):
                # "N/A" fields in table
                pass
            elif (position == 'a' and key_is_delete) or (position == 'd' and not key_is_delete):
                # "Placeable" fields
                if (position == 'a' and (has_start_widget or not start_elem.iseditable)) or (
                    position == 'd' and (has_end_widget or not start_elem.iseditable)
                ):
                    deleted = start_elem.copy()
                    parent = self.elem.get_parent_elem(start_elem)
                    index = self.elem.elem_offset(start_elem)
                    self.elem.delete_elem(start_elem)

                    self.refresh_cursor_pos = start_elem_offset
                    start_offset = start_elem_offset
                    end_offset = start_elem_offset + start_elem_len
                    done = True

            elif not start_elem.iseditable and position in ('b', 'c'):
                # "*Nothing" fields
                if start_elem.isfragile:
                    deleted = start_elem.copy()
                    parent = self.elem.get_parent_elem(start_elem)
                    index = self.elem.elem_offset(start_elem)
                    self.elem.delete_elem(start_elem)

                    self.refresh_cursor_pos = start_elem_offset
                    start_offset = start_elem_offset
                    end_offset = start_elem_offset + start_elem_len
                done = True
            # At this point we have checked for all cases except where
            # position in ('b', 'c') for editable elements.
            elif (position == 'c' and not key_is_delete) or (position == 'b' and key_is_delete):
                # '@Delete "t"' and '@Delete "c"' fields; handled normally below
                pass
            elif (position == 'b' and not key_is_delete) or (position == 'c' and key_is_delete):
                done = True
            else:
                raise Exception('Unreachable code reached. Please close the black hole nearby.')

        return done, deleted, parent, index, start_offset, end_offset

    def _matches_tree(self, text, length):
        """Whether a buffer with C{text} and C{length} positions (text and
        widgets) shows self.elem as it is now."""
        self.add_default_gui_info(self.elem)
        return text == shown_text(str(self.elem)) and length == self.elem.gui_info.length()

    def _delete_inside_widget_leaf(self, leaf, start, end):
        """Delete tree range [start, end) from the content of C{leaf}, a
        placeable shown with widgets (<g>). Unlike delete_range(), this
        keeps the placeable when all of its content goes."""
        leaf_offset = self.elem.elem_offset(leaf)
        text = str(leaf)
        local_start, local_end = start - leaf_offset, end - leaf_offset
        if not 0 <= local_start <= local_end <= len(text):
            return self.elem.delete_range(start, end)
        leaf.sub = [text[:local_start] + text[local_end:]]
        return StringElem(text[local_start:local_end]), leaf, local_start

    def _reparse_at(self, tree_offset):
        """Reparse the plain leaves either side of C{tree_offset} after an
        edit there. @returns: Whether new placeables were found."""
        parsers = self.placeables_controller.get_parsers_for_textbox(self)
        found = False
        for offset in sorted({max(tree_offset - 1, 0), tree_offset}):
            leaf = self.elem.elem_at_offset(offset)
            if leaf is None or type(leaf) is not StringElem or not leaf.isleaf():
                continue
            elem_parse(leaf, parsers)
            if not leaf.isleaf():
                leaf.gui_info = None
                self.add_default_gui_info(leaf)
                found = True
        return found

    def _on_delete_range(self, buffer, start_iter, end_iter):
        if self.elem is None:
            return
        before = self.elem.copy()

        cursor_pos = self.refresh_cursor_pos
        if cursor_pos < 0:
            cursor_pos = self.buffer.props.cursor_position

        start_offset = start_iter.get_offset()
        end_offset = end_iter.get_offset()

        start_elem = self.elem.gui_info.elem_at_offset(start_offset)
        if start_elem is None:
            return
        start_elem_len = start_elem.gui_info.length()
        start_elem_offset = self.elem.gui_info.index(start_elem)

        # None if end_offset == self.elem.gui_info.length()
        end_elem = self.elem.gui_info.elem_at_offset(end_offset)

        # logging.debug('pre-checks: %s[%d:%d]' % (repr(self.elem), start_offset, end_offset))
        # logging.debug('start_elem_offset= %d' % (start_elem_offset))
        # logging.debug('start_elem_len   = %d' % (start_elem_len))
        # logging.debug('start_offset     = %d\tend_offset     = %d' % (start_offset, end_offset))

        # Per definition of a selection, cursor_pos must be at either
        # start_offset or end_offset
        key_is_delete = cursor_pos == start_offset
        done = False

        deleted, parent, index = None, None, None

        if abs(start_offset - end_offset) == 1:
            done, deleted, parent, index, start_offset, end_offset = (
                self._delete_at_placeable_boundary(
                    start_iter,
                    start_elem,
                    start_elem_offset,
                    start_elem_len,
                    cursor_pos,
                    key_is_delete,
                    start_offset,
                    end_offset,
                )
            )
            if deleted is not None:
                # Make GTK delete the whole placeable, widgets included.
                start_iter.set_offset(start_offset)
                end_iter.set_offset(end_offset)
            elif done:
                # Nothing to delete here: GTK mustn't delete the widget either.
                buffer.stop_emission_by_name('delete-range')
                return

        # logging.debug('%s[%d] >===> %s[%d]' % (repr(start_elem), start_offset, repr(end_elem), end_offset))

        structural = False
        if not done:
            start_tree_offset = self.elem.gui_info.gui_to_tree_index(start_offset)
            end_tree_offset = self.elem.gui_info.gui_to_tree_index(end_offset)
            if unlock_partly_covered_leaves(self.elem, start_tree_offset, end_tree_offset):
                self.add_default_gui_info(self.elem)
                structural = True
            if (
                start_elem is end_elem
                and start_elem.isleaf()
                and start_elem.iseditable
                and (start_elem.gui_info.has_start_widget() or start_elem.gui_info.has_end_widget())
            ):
                deleted, parent, index = self._delete_inside_widget_leaf(
                    start_elem, start_tree_offset, end_tree_offset
                )
            else:
                deleted, parent, index = self.elem.delete_range(start_tree_offset, end_tree_offset)

            if index is not None:
                parent_offset = self.elem.elem_offset(parent)
                if parent_offset < 0:
                    # prune() merged the leaf it was deleted from into a sibling.
                    index = start_tree_offset
                else:
                    index = parent_offset + index
            self.refresh_cursor_pos = start_offset

        if index is None:
            index = start_offset

        if deleted is not None:
            self.elem.prune()
            if not done and self._reparse_at(start_tree_offset):
                structural = True
            # The tree may lose more than GTK deletes (a whole fragile
            # placeable), or the deletion may change which placeables
            # there are: the buffer then needs rebuilding from the tree.
            remaining = self.get_text(None, start_iter) + self.get_text(end_iter, None)
            remaining_len = self.buffer.get_char_count() - (
                end_iter.get_offset() - start_iter.get_offset()
            )
            if structural or not self._matches_tree(remaining, remaining_len):
                self._structural_change_pending = True
            self.elem_before_edit = before
            self.emit(
                'text-deleted', deleted, parent, index, self.buffer.props.cursor_position, self.elem
            )

    def _report_filtered(self, removed):
        if removed and self.on_filtered is not None:
            self.on_filtered(removed)

    def _on_insert_text(self, buffer, iter, ins_text, length):
        if self.elem is None:
            return

        # length counts UTF-8 bytes. Backspace after a combining mark (Indic
        # vowel signs, Arabic harakat) deletes the whole cluster, then
        # reinserts it with a length that leaves out the last character.
        ins_text = forceunicode(ins_text).encode('utf-8')[:length].decode('utf-8')
        if self.text_filter is not None:
            filtered = self.text_filter(ins_text)
            if filtered != ins_text:
                self._report_filtered(len(ins_text) - len(filtered))
                # Insert the filtered text instead; this handler runs again for it.
                buffer.stop_emission_by_name('insert-text')
                if filtered:
                    buffer.insert(iter, filtered)
                return
        before = self.elem.copy()
        buff_offset = iter.get_offset()
        gui_info = self.elem.gui_info
        tree_offset = gui_info.gui_to_tree_index(buff_offset)
        unlocked = unlock_partly_covered_leaves(self.elem, tree_offset, tree_offset)
        if unlocked:
            self.add_default_gui_info(self.elem)
        left = gui_info.elem_at_offset(buff_offset - 1)
        right = gui_info.elem_at_offset(buff_offset)

        # logging.debug('"%s[[%s]]%s" | elem=%s[%d] | left=%s right=%s' % (
        #    buffer.get_text(buffer.get_start_iter(), iter),
        #    ins_text,
        #    buffer.get_text(iter, buffer.get_end_iter()),
        #    repr(self.elem), buff_offset,
        #    repr(left), repr(right)
        # ))

        inside = self._insert_inside_placeable(iter, ins_text)
        succeeded = bool(inside)
        if (
            inside is None
            and not (left is None and right is None)
            and (left is not right or not str(left))
        ):
            succeeded = self.elem.insert_between(left, right, ins_text)
            # logging.debug('self.elem.insert_between(%s, %s, "%s"): %s' % (repr(left), repr(right), ins_text, succeeded))
        if not succeeded and inside is None:
            succeeded = self.elem.insert(tree_offset, ins_text)
            # logging.debug('self.elem.insert(%d, "%s"): %s' % (tree_offset, ins_text, succeeded))

        if succeeded:
            self.elem.prune()
            cursor_pos = self.refresh_cursor_pos
            if cursor_pos < 0:
                cursor_pos = self.buffer.props.cursor_position
            cursor_pos += len(ins_text)
            self.refresh_cursor_pos = cursor_pos
            self._live_insert_pending = (tree_offset, unlocked)
            # logging.debug('text-inserted: %s@%d of %s' % (ins_text, iter.get_offset(), repr(self.elem)))
            self.elem_before_edit = before
            self.emit('text-inserted', ins_text, buff_offset, self.elem)
        else:
            # GTK still inserts the text: rebuild the buffer from the tree.
            self._structural_change_pending = True

    def _insert_inside_placeable(self, itr, text):
        """Insert C{text} into the paired placeable (<g>) whose opening
        widget is just before C{itr} or closing widget just after it:
        the tree can't tell those positions from just outside it.
        @returns: None if C{itr} isn't at either, else whether the
        text was inserted."""
        gui_info = self.elem.gui_info
        offset = itr.get_offset()
        for widget_offset, widget_index in ((offset, 1), (offset - 1, 0)):
            if widget_offset < 0:
                continue
            anchor = self.buffer.get_iter_at_offset(widget_offset).get_child_anchor()
            if anchor is None:
                continue
            elem = gui_info.elem_at_offset(widget_offset)
            if (
                elem is None
                or len(elem.gui_info.widgets) < 2
                or not any(w is elem.gui_info.widgets[widget_index] for w in anchor.get_widgets())
            ):
                continue
            if not elem.iseditable:
                return False
            if elem.isleaf():
                content = str(elem)
                elem.sub = [content + text if widget_index else text + content]
                return True
            return elem.insert(len(elem) if widget_index else 0, text)
        return None

    def _on_insert_text_after(self, buffer, iter, ins_text, length):
        pending = getattr(self, '_live_insert_pending', None)
        self._live_insert_pending = None
        if pending is None or self.elem is None:
            return
        tree_offset, unlocked = pending

        affected_leaf = self.elem.elem_at_offset(tree_offset)
        if affected_leaf is None:
            return

        # Character count is unchanged by reparse - only node structure is -
        # so any GUI-length growth here is purely new widgets (e.g. a
        # pilcrow), and the cursor needs correcting by exactly that.
        plain_len = len(str(affected_leaf))
        elem_parse(affected_leaf, self.placeables_controller.get_parsers_for_textbox(self))

        if affected_leaf.isleaf() and not unlocked:
            return

        affected_leaf.gui_info = None
        self.add_default_gui_info(affected_leaf)

        cursor_pos = self.refresh_cursor_pos
        if cursor_pos < 0:
            cursor_pos = self.buffer.props.cursor_position
        target_cursor_pos = cursor_pos + (affected_leaf.gui_info.length() - plain_len)
        self.refresh_cursor_pos = target_cursor_pos

        scheduled_elem = self.elem
        self._render_pending = True

        def do_refresh():
            self._render_pending = False
            if self.elem is scheduled_elem:
                # Placing the cursor drops a suggestion's selection: show
                # it again after, at the corrected cursor.
                suggestion = self.suggestion if self.suggestion_is_visible() else None
                if suggestion is not None:
                    self.suggestion = None
                self.refresh(update=True)
                self.place_cursor(target_cursor_pos)
                if suggestion is not None:
                    self.suggestion = {**suggestion, 'offset': target_cursor_pos}
            return False

        GLib.idle_add(do_refresh)

    def _on_key_pressed(self, widget, event, *args):
        evname = None

        if self._completion_popup is not None and self._completion_popup.is_showing():
            if self._on_completion_key(event):
                return True

        if self.suggestion_is_visible():
            if event.keyval == Gdk.KEY_Tab:
                self.hide_suggestion()
                self._accept_suggestion(self.suggestion)
                self.suggestion = None
                self.emit("changed")
                return True
            self.suggestion = None

        # Uncomment the following block to get nice textual logging of key presses in the textbox
        # keyname = '<unknown>'
        # for attr in dir(Gtk.keysyms):
        #    if getattr(Gtk.keysyms, attr) == event.keyval:
        #        keyname = attr
        # statenames = []
        # for attr in [a for a in ('MOD1_MASK', 'MOD2_MASK', 'MOD3_MASK', 'MOD4_MASK', 'MOD5_MASK', 'CONTROL_MASK', 'SHIFT_MASK', 'RELEASE_MASK', 'LOCK_MASK', 'SUPER_MASK', 'HYPER_MASK', 'META_MASK')]:
        #    if event.get_state() & getattr(Gtk.gdk, attr):
        #        statenames.append(attr)
        # statenames = '|'.join(statenames)
        # logging.debug('Key pressed: %s (%s)' % (keyname, statenames))
        # logging.debug('state (raw): %x' % (event.get_state(),))

        # Filter out unimportant flags that is present with other keyboard
        # layouts and input methods. The following has been encountered:
        # * MOD2_MASK - Num Lock (bug 926)
        # * LEAVE_NOTIFY_MASK - Arabic keyboard layout (?) (bug 926)
        # * 0x2000000 - IBus input method (bug 1281)
        filtered_state = event.get_state() & (
            Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.MOD1_MASK
            | Gdk.ModifierType.MOD4_MASK
            | Gdk.ModifierType.SHIFT_MASK
        )

        for name, keyslist in self.SPECIAL_KEYS.items():
            for keyval, state in keyslist:
                if event.keyval == keyval and filtered_state == state:
                    evname = name

        return self.emit('key-pressed', event, evname)

    def _on_completion_key(self, event):
        """Handle a key press while the completion popup is showing.
        Returns C{True} if the key was used by the popup."""
        if event.is_modifier:
            return True
        state = event.get_state() & (
            Gdk.ModifierType.CONTROL_MASK
            | Gdk.ModifierType.MOD1_MASK
            | Gdk.ModifierType.MOD4_MASK
            | Gdk.ModifierType.SHIFT_MASK
        )
        popup = self._completion_popup
        if not state:
            if event.keyval in (Gdk.KEY_Up, Gdk.KEY_KP_Up):
                popup.move_selection(-1)
                return True
            if event.keyval in (Gdk.KEY_Down, Gdk.KEY_KP_Down):
                popup.move_selection(1)
                return True
            if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter, Gdk.KEY_Tab):
                popup.accept()
                return True
            if event.keyval == Gdk.KEY_Escape:
                popup.dismiss()
                return True
        popup.dismiss()
        return False

    def _on_populate_popup(self, _textbox, popup):
        # A right-click on another word while this menu is open opens
        # that word's menu, not just closes this one (#5325).
        if isinstance(popup, Gtk.Menu):
            menuclicks.pass_on_right_clicks(popup, self.get_toplevel())

    def _on_event_remove_suggestion(self, *args):
        if self._completion_popup is not None:
            self._completion_popup.dismiss()
        self.suggestion = None
        self.refresh_cursor_pos = -1

    # SPECIAL METHODS #
    def __repr__(self):
        return '<TextBox %x %s "%s">' % (id(self), self.role, str(self.elem))
