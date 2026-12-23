#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import re

from gi.repository import Gdk, GLib, GObject, Gtk
from gi.repository.GObject import TYPE_PYOBJECT
from translate.lang import factory
from translate.misc.multistring import multistring
from translate.misc.xml_helpers import valid_chars_only
from translate.storage.lisa import LISAunit
from translate.storage.workflow import StateEnum

from virtaal.common import GObjectWrapper
from virtaal.common.pan_app import ngettext
from virtaal.common.platform import platform
from virtaal.support import sdlxliff_compat

from . import rendering
from .baseview import BaseView
from .mainview import native_window_active, send_to_native_window
from .theme import state_style, unit_style
from .widgets.listnav import ListNavigator
from .widgets.textbox import TextBox


def _get_focused_widget(widgets):
    for textview in widgets:
        if textview.is_focus():
            return textview
    return None


def _is_over(window, other):
    """Whether C{window} is over C{other}, directly or through another."""
    parent = window.get_transient_for()
    while parent is not None:
        if parent is other:
            return True
        parent = parent.get_transient_for()
    return False


def _dialogs_over(widget):
    """Visible windows over C{widget}'s window, directly or through another."""
    toplevel = widget.get_toplevel()
    for window in Gtk.Window.list_toplevels():
        if window.get_visible() and window is not toplevel and _is_over(window, toplevel):
            yield window


def _active_dialog(widget):
    """The active dialog over C{widget}'s window, if any: on macOS the main
    window's menu shortcuts still fire while a dialog has the focus (#4609)."""
    return next((window for window in _dialogs_over(widget) if window.is_active()), None)


def modal_dialog(widget):
    """The top modal dialog over C{widget}'s window, if any: the one no other
    is over. Of two side by side, the active one, else the newest."""
    dialogs = [window for window in _dialogs_over(widget) if window.get_modal()]
    top = [dialog for dialog in dialogs if not any(_is_over(other, dialog) for other in dialogs)]
    return next((dialog for dialog in top if dialog.is_active()), top[-1] if top else None)


def dialog_active(widget):
    """Whether a dialog over C{widget}'s window has the focus."""
    return _active_dialog(widget) is not None


def _clipboard_widgets(widgets, copy=False):
    """(one of C{widgets}, a dialog's text field) for the Edit menu's Cut,
    Copy and Paste; for C{copy}, a dialog's selectable label too."""
    if native_window_active():
        return None, None
    dialog = _active_dialog(widgets[0]) if widgets else None
    if dialog is None:
        return _get_focused_widget(widgets), None
    focus = dialog.get_focus()
    if isinstance(focus, (Gtk.Editable, Gtk.TextView)):
        return None, focus
    if copy and isinstance(focus, Gtk.Label) and focus.get_selectable():
        return None, focus
    return None, None


def _programmer_notes(unit):
    """Every note but the translator's, so that notes with no or another
    origin (XLIFF's from="description") show above the source too."""
    programmer = set((unit.getnotes('programmer') or '').splitlines())
    translator = set((unit.getnotes('translator') or '').splitlines())
    return '\n'.join(
        line
        for line in (unit.getnotes() or '').splitlines()
        if line in programmer or line not in translator
    )


class _NotesView(Gtk.ScrolledWindow):
    """A unit's notes, scrolling once they are taller than MAX_LINES.
    The half line shows there is more, as the overlay scrollbar only
    appears while scrolling or hovering."""

    MAX_LINES = 4.5
    INDENT = 12

    def __init__(self):
        super().__init__()
        # EXTERNAL, as the text boxes: no minimum width from the label (#5076).
        self.set_policy(Gtk.PolicyType.EXTERNAL, Gtk.PolicyType.AUTOMATIC)
        self.set_propagate_natural_height(True)
        self.set_margin_start(self.INDENT)
        self.set_margin_end(self.INDENT)

        self.label = Gtk.Label(xalign=0, yalign=0)
        self.label.get_style_context().add_class('dim-label')
        self.label.set_line_wrap(True)
        self.label.set_justify(Gtk.Justification.FILL)
        self.label.set_property('selectable', True)
        self.add(self.label)
        self.get_child().set_shadow_type(Gtk.ShadowType.NONE)

    # A ScrolledWindow is never shorter than its scrollbar, even a hidden
    # one, which would pad a one-line note: ask for the label's height.
    def do_get_preferred_height(self):
        return self._height(self.label.get_preferred_height()[1])

    def do_get_preferred_height_for_width(self, width):
        return self._height(self.label.get_preferred_height_for_width(width)[1])

    def max_height(self):
        # A laid-out line, not the font's ascent and descent: macOS fonts
        # add line spacing, which would leave no half line showing.
        line_height = self.label.create_pango_layout('X').get_pixel_size()[1]
        return int(line_height * self.MAX_LINES)

    def _height(self, natural):
        height = min(natural, self.max_height())
        return height, height

    def get_text(self):
        return self.label.get_text()

    def set_text(self, text):
        self.label.set_text(text)


class UnitView(Gtk.EventBox, GObjectWrapper, Gtk.CellEditable, BaseView):
    """View for translation units and its actions. It should not be used at
    all when no current unit is being edited."""

    __gtype_name__ = "UnitView"
    __gsignals__ = {
        'delete-text': (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (TYPE_PYOBJECT, TYPE_PYOBJECT, int, int, TYPE_PYOBJECT, int),
        ),
        'insert-text': (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (TYPE_PYOBJECT, int, TYPE_PYOBJECT, int),
        ),
        'paste-start': (GObject.SignalFlags.RUN_FIRST, None, (TYPE_PYOBJECT, TYPE_PYOBJECT, int)),
        'modified': (GObject.SignalFlags.RUN_FIRST, None, ()),
        'unit-done': (GObject.SignalFlags.RUN_FIRST, None, (TYPE_PYOBJECT,)),
        'targets-created': (GObject.SignalFlags.RUN_FIRST, None, (TYPE_PYOBJECT,)),
        'sources-created': (GObject.SignalFlags.RUN_FIRST, None, (TYPE_PYOBJECT,)),
        'target-focused': (GObject.SignalFlags.RUN_FIRST, None, (int,)),
        'editor-popup-toggled': (GObject.SignalFlags.RUN_FIRST, None, (bool,)),
        'textview-language-changed': (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (TYPE_PYOBJECT, TYPE_PYOBJECT),
        ),
    }
    __gproperties__ = {
        'editing-canceled': (
            bool,
            'Editing cancelled',
            'Editing was cancelled',
            False,
            GObject.ParamFlags.READWRITE,
        ),
    }

    first_word_re = re.compile("(?m)(?u)^(<[^>]+>|\\\\[nt]|[\\W$^\n])*(\\b|\\Z)")
    """A regular expression to help us find a meaningful place to position the
        cursor initially."""

    MAX_SOURCES = 6
    """The number of text boxes to manage as sources."""
    MAX_TARGETS = 6
    """The number of text boxes to manage as targets."""

    # INITIALIZERS #
    def __init__(self, controller):
        Gtk.EventBox.__init__(self)
        GObjectWrapper.__init__(self)

        self.controller = controller
        self._focused_target_n = None
        self._focused_unit = None
        # The direction (1, -1) Ctrl+Enter/Ctrl+Shift+Enter or a state
        # button last changed this unit's state in, until they leave it or
        # another unit loads.
        self._last_state_change = None
        self.gui = self.load_builder_file(
            ["virtaal", "virtaal.ui"], root='UnitEditor', domain="virtaal"
        )

        self.must_advance = False
        self._modified = False
        self._bg_provider = None
        # The state the editor is styled for; None for the unit's saved one.
        self._style_state = None

        self.connect('key-press-event', self._on_key_press_event)

        self._widgets = {
            'context_info': None,
            'state': None,
            'notes': {},
            'sources': [],
            'targets': [],
        }
        self._get_widgets()
        # Gtk.Widget.reparent is deprecated with no direct replacement;
        # this is the documented manual equivalent.
        vbox_editor = self._widgets['vbox_editor']
        vbox_editor.get_parent().remove(vbox_editor)
        self.add(vbox_editor)
        tbl_editor = self.gui.get_object('tbl_editor')
        tbl_editor.set_margin_start(rendering.UNIT_MARGIN)
        tbl_editor.set_margin_end(rendering.UNIT_MARGIN)
        self._setup_menus()
        self.unit = None
        # After MainView's handlers, which switch the theme's colours.
        main_window = controller.main_controller.view.main_window
        main_window.connect('style-set', self._on_style_set)
        main_window.connect('style-updated', self._on_style_set)

    def _setup_menus(self):
        maingui = self.controller.main_controller.view.gui
        self.mnu_cut = maingui.get_object('mnu_cut')
        self.mnu_copy = maingui.get_object('mnu_copy')
        self.mnu_paste = maingui.get_object('mnu_paste')

        self.mnu_cut.connect('activate', self._on_cut)
        self.mnu_copy.connect('activate', self._on_copy)
        self.mnu_paste.connect('activate', self._on_paste)

        # And now for the "Transfer from source" and placeable selection menu items
        self.mnu_next = maingui.get_object('mnu_placnext')
        self.mnu_prev = maingui.get_object('mnu_placprev')
        self.mnu_transfer = maingui.get_object('mnu_transfer')
        self.mnu_insert = maingui.get_object('mnu_placinsert')
        menu_edit = maingui.get_object('menu_edit')

        self.mnu_next.connect('activate', self._on_next_placeable)
        self.mnu_prev.connect('activate', self._on_prev_placeable)
        self.mnu_transfer.connect('activate', self._on_transfer)
        self.mnu_insert.connect('activate', self._on_insert_placeable)

        Gtk.AccelMap.add_entry(
            "<Virtaal>/Edit/Next Placeable", Gdk.KEY_Right, Gdk.ModifierType.MOD1_MASK
        )
        Gtk.AccelMap.add_entry(
            "<Virtaal>/Edit/Prev Placeable", Gdk.KEY_Left, Gdk.ModifierType.MOD1_MASK
        )
        Gtk.AccelMap.add_entry(
            "<Virtaal>/Edit/Insert Placeable", Gdk.KEY_Down, Gdk.ModifierType.MOD1_MASK
        )
        if platform.is_mac:
            # Same as Redo (undocontroller.py): GtkosxApplication's Ctrl->Cmd
            # translation doesn't reach a compound Ctrl+Shift accelerator.
            transfer_mods = (
                Gdk.ModifierType.META_MASK
                | Gdk.ModifierType.MOD2_MASK
                | Gdk.ModifierType.SHIFT_MASK
            )
        else:
            transfer_mods = Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.SHIFT_MASK
        Gtk.AccelMap.add_entry("<Virtaal>/Edit/Transfer", Gdk.KEY_v, transfer_mods)
        # virtaal.ui's own accel_path for these three (Cut/Copy/Paste) was
        # shadowed by a hardcoded <accelerator modifiers="GDK_CONTROL_MASK">,
        # which fires literal Ctrl directly and never reaches
        # GtkosxApplication's Ctrl->Cmd translation on macOS.
        Gtk.AccelMap.add_entry("<Virtaal>/Edit/Cut", Gdk.KEY_x, Gdk.ModifierType.CONTROL_MASK)
        Gtk.AccelMap.add_entry("<Virtaal>/Edit/Copy", Gdk.KEY_c, Gdk.ModifierType.CONTROL_MASK)
        Gtk.AccelMap.add_entry("<Virtaal>/Edit/Paste", Gdk.KEY_v, Gdk.ModifierType.CONTROL_MASK)

        accel_group = menu_edit.get_accel_group()
        if not accel_group:
            accel_group = Gtk.AccelGroup()

        self.controller.main_controller.view.add_accel_group(accel_group)
        menu_edit.set_accel_group(accel_group)
        self.mnu_next.set_accel_path("<Virtaal>/Edit/Next Placeable")
        self.mnu_prev.set_accel_path("<Virtaal>/Edit/Prev Placeable")
        self.mnu_transfer.set_accel_path("<Virtaal>/Edit/Transfer")
        self.mnu_insert.set_accel_path("<Virtaal>/Edit/Insert Placeable")
        self.mnu_cut.set_accel_path("<Virtaal>/Edit/Cut")
        self.mnu_copy.set_accel_path("<Virtaal>/Edit/Copy")
        self.mnu_paste.set_accel_path("<Virtaal>/Edit/Paste")
        self.controller.main_controller.view.sync_menubar()

        # Disable the menu items to start with, because we can't assume that a
        # store is loaded. See _set_menu_items_sensitive() for more activation.
        self._set_menu_items_sensitive(False)

        self._on_store_closed()
        self.controller.main_controller.store_controller.connect(
            'store-closed', self._on_store_closed
        )
        self.controller.main_controller.store_controller.connect(
            'store-loaded', self._on_store_loaded
        )

    def _on_cut(self, menuitem):
        if send_to_native_window('cut:'):
            return
        focused, other = _clipboard_widgets(self.targets)
        if other is not None:
            other.emit('cut-clipboard')
        elif focused is not None:
            focused.emit('cut-clipboard')

    def _on_copy(self, menuitem):
        if send_to_native_window('copy:'):
            return
        focused, other = _clipboard_widgets(self.targets + self.sources, copy=True)
        if other is not None:
            other.emit('copy-clipboard')
        elif focused is not None:
            if focused.get_buffer().get_has_selection():
                focused.emit('copy-clipboard')
            else:
                # Nothing selected: copy the source.
                clipboard = Gtk.Clipboard.get(selection=Gdk.SELECTION_CLIPBOARD)
                clipboard.set_text(focused.selector_textbox.get_text(), -1)

    def _on_paste(self, menuitem):
        if send_to_native_window('paste:'):
            return
        focused, other = _clipboard_widgets(self.targets)
        if other is not None:
            other.emit('paste-clipboard')
        elif focused is not None:
            focused.emit('paste-clipboard')

    def _on_next_placeable(self, *args):
        target = self.targets[self.focused_target_n]
        if not dialog_active(target) and not native_window_active():
            target.move_elem_selection(1)

    def _on_prev_placeable(self, *args):
        target = self.targets[self.focused_target_n]
        if not dialog_active(target) and not native_window_active():
            target.move_elem_selection(-1)

    def _on_transfer(self, *args):
        focused, _other = _clipboard_widgets(self.targets)
        if focused is not None:
            self.copy_original(focused)

    def _on_insert_placeable(self, *args):
        focused, _other = _clipboard_widgets(self.targets)
        if focused is not None:
            self.insert_placeable(focused)

    @property
    def locked(self):
        """Whether the unit is shown read-only: a locked Trados segment."""
        return sdlxliff_compat.is_locked(self.unit)

    def _on_store_closed(self, *args):
        self.mnu_next.set_sensitive(False)
        self.mnu_prev.set_sensitive(False)
        self.mnu_transfer.set_sensitive(False)
        self.mnu_insert.set_sensitive(False)
        self.mnu_cut.set_sensitive(False)
        self.mnu_copy.set_sensitive(False)
        self.mnu_paste.set_sensitive(False)

    def _on_store_loaded(self, *args):
        self.mnu_transfer.set_sensitive(True)
        self._update_placeable_menu_sensitivity()
        self._update_edit_menu_sensitivity()

    # ACCESSORS #
    def is_modified(self):
        return self._modified

    def _get_focused_target_n(self):
        return self._focused_target_n

    def _set_focused_target_n(self, target_n):
        self.focus_text_view(self.targets[target_n])

    focused_target_n = property(_get_focused_target_n, _set_focused_target_n)

    def get_target_n(self, n):
        return self.targets[n].get_text()

    def set_target_n(self, n, newtext, cursor_pos=-1):
        if not self.targets[n].get_editable():
            return
        self.targets[n].set_text(newtext)
        if cursor_pos > -1:
            self.targets[n].buffer.place_cursor(
                self.targets[n].buffer.get_iter_at_offset(cursor_pos)
            )

    sources = property(lambda self: self._widgets['sources'])
    targets = property(lambda self: self._widgets['targets'])

    # METHODS #
    def select_first_placeables(self):
        """Select the first source placeable for each visible target, so that
        Alt+Down inserts it straight away."""
        for target in self.targets:
            if target.get_parent().props.visible and target.selector_textbox is not target:
                target.selector_textbox.select_first_elem()

    def insert_placeable(self, textbox):
        """Insert the selected source placeable's translation into
        C{textbox}, then select the next placeable."""
        source = textbox.selector_textbox
        if source is textbox or not textbox.get_editable():
            return
        source.select_first_elem()
        if source.selected_elem is None:
            return
        if textbox.insert_translation(source.selected_elem):
            textbox.move_elem_selection(1)

    def copy_original(self, textbox):
        """Replace C{textbox}'s text with the source, adapted to the target
        language's punctuation - undone in two steps, first the
        punctuation, then the copy."""
        if not textbox.get_editable():
            return False
        undocontroller = self.controller.main_controller.undo_controller
        lang = factory.getlanguage(self.controller.main_controller.lang_controller.target_lang.code)

        selector_textbox_index = textbox.selector_textboxes.index(textbox.selector_textbox)
        tgt = self.unit.rich_source[selector_textbox_index].copy()
        placeables_controller = self.controller.main_controller.placeables_controller
        parsers = placeables_controller.get_parsers_for_textbox(textbox)
        placeables_controller.apply_parsers(tgt, parsers)
        if textbox.role == 'target':
            for plac in placeables_controller.non_target_placeables:
                tgt.remove_type(plac)
        tgt.prune()

        punctgt = tgt.copy()
        punctgt.map(
            lambda e: e.apply_to_strings(lang.punctranslate),
            lambda e: e.isleaf() and e.istranslatable,
        )

        if punctgt != tgt:
            undocontroller.push_current_text(textbox)
            textbox.set_text(tgt)
            tgt = punctgt

        undocontroller.push_current_text(textbox)
        textbox.set_text(tgt)

        textbox.refresh_cursor_pos = self._get_editing_start_pos(textbox)
        textbox.refresh()

        return False

    def do_start_editing(self, *_args):
        """C{Gtk.CellEditable.start_editing()}"""
        # Editing restarted on the same unit (finished in place at the end
        # of the list, a refreshed row) stays in the form it was in.
        target_n = 0
        if self.unit is not None and self.unit is self._focused_unit:
            target_n = self._focused_target_n or 0
            if (
                target_n >= len(self.targets)
                or not self.targets[target_n].get_parent().props.visible
            ):
                target_n = 0
        self.focus_text_view(self.targets[target_n])

    def do_editing_done(self, *_args):
        pass

    def get_editing_state(self):
        """Where the focus, cursor and selection are in this editor: the
        focused text box or note, else the target last used."""
        for notes in self._widgets['notes'].values():
            if notes.label.is_focus():
                selected, start, end = notes.label.get_selection_bounds()
                return {
                    'unit': self.unit,
                    'widget': notes.label,
                    'focus': True,
                    'bounds': (start, end) if selected else (0, 0),
                }
        textbox = next((box for box in self.targets + self.sources if box.is_focus()), None)
        has_focus = textbox is not None
        if textbox is None:
            target_n = self._focused_target_n or 0
            if self.unit is not self._focused_unit or target_n >= len(self.targets):
                return None
            textbox = self.targets[target_n]
        buf = textbox.buffer
        return {
            'unit': self.unit,
            'widget': textbox,
            'focus': has_focus,
            'bounds': (
                buf.get_iter_at_mark(buf.get_insert()).get_offset(),
                buf.get_iter_at_mark(buf.get_selection_bound()).get_offset(),
            ),
            'scroll': textbox.get_parent().get_vadjustment().get_value(),
        }

    def restore_editing_state(self, state):
        """Put back what L{get_editing_state} returned, once editing has
        restarted on the same unit."""
        if not state or state['unit'] is not self.unit:
            return
        widget = state['widget']
        if isinstance(widget, Gtk.Label):
            widget.grab_focus()
            widget.select_region(*state['bounds'])
            return
        if not widget.get_parent().props.visible:
            return
        if widget in self.targets:
            self._focused_target_n = self.targets.index(widget)
        if state['focus']:
            self._focusing_text_view = True
            try:
                widget.grab_focus()
            finally:
                self._focusing_text_view = False
        buf = widget.buffer
        insert, bound = (
            buf.get_iter_at_offset(min(offset, buf.get_char_count())) for offset in state['bounds']
        )
        buf.select_range(insert, bound)
        widget.get_parent().get_vadjustment().set_value(state['scroll'])

    def focus_text_view(self, textbox):
        # The focus-in this causes is reported below, once.
        self._focusing_text_view = True
        try:
            textbox.grab_focus()
        finally:
            self._focusing_text_view = False

        translation_start = self._get_editing_start_pos(textbox)
        textbox.buffer.place_cursor(textbox.buffer.get_iter_at_offset(translation_start))

        self._focused_target_n = self.targets.index(textbox)
        self._focused_unit = self.unit
        # logging.debug('emit("target-focused", focused_target_n=%d)' % (self._focused_target_n))
        self.emit('target-focused', self._focused_target_n)

    def _set_background(self, color):
        """Highlight (or clear, if C{color} is C{None}) this unit's
        background - override_background_color() is deprecated."""
        style = self.get_style_context()
        if self._bg_provider is not None:
            style.remove_provider(self._bg_provider)
            self._bg_provider = None
        if color is not None:
            provider = Gtk.CssProvider()
            provider.load_from_data(('* { background-color: %s; }' % color).encode())
            style.add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            self._bg_provider = provider

    def load_unit(self, unit):
        """Load a GUI (C{Gtk.CellEditable}) for the given unit."""
        assert unit
        if unit is None:
            logging.error("UnitView can't load a None unit")

        if unit is self.unit:
            return

        # logging.debug('emit("unit-done", self.unit=%s)' % (self.unit))
        if self.unit:
            self.emit('unit-done', self.unit)
        for src in self.sources:
            src.select_elem(elem=None)

        self.unit = unit
        self._last_state_change = None
        self._style_state = None
        self._update_background()
        self.disable_signals(['modified', 'insert-text', 'delete-text'])
        self._update_editor_gui()
        self.enable_signals(['modified', 'insert-text', 'delete-text'])

        for i in range(len(self.targets)):
            # For storecellrenderer's height estimate of an empty target.
            self.targets[i]._source_text = unit.source
            self.targets[i]._opened_height = None
        self.select_first_placeables()

        self._modified = False

    def modified(self):
        self._modified = True
        self.emit('modified')

    def show(self):
        super().show()

    def update_plural_forms(self):
        """Show a target box for each plural form the target language has now.
        @returns: Whether the boxes were laid out again."""
        if self.unit is None or not self.unit.hasplural():
            return False
        self.disable_signals(['modified', 'insert-text', 'delete-text'])
        self._layout_update_targets()
        self.enable_signals(['modified', 'insert-text', 'delete-text'])
        return True

    def update_languages(self):
        srclang = self.controller.main_controller.lang_controller.source_lang.code
        tgtlang = self.controller.main_controller.lang_controller.target_lang.code

        for textview in self.sources:
            self._update_textview_language(textview, srclang)
            rendering.set_widget_font(textview, rendering.get_source_font_description())
            # This causes some problems, so commented out for now
            # textview.get_pango_context().set_font_description(rendering.get_source_font_description())
        for textview in self.targets:
            self._update_textview_language(textview, tgtlang)
            rendering.set_widget_font(textview, rendering.get_target_font_description())
            textview.get_pango_context().set_font_description(
                rendering.get_target_font_description()
            )

    def _get_editing_start_pos(self, textbox):
        """The buffer offset where editing C{textbox} should start: after
        any leading markup, punctuation and placeables."""
        elem = textbox.elem
        if not elem:
            return 0
        tree_offset = self._get_editing_start_tree_offset(elem)
        if getattr(elem, 'gui_info', None) is None:
            return tree_offset
        return elem.gui_info.treeindex_to_iter(tree_offset).get_offset()

    def _get_editing_start_tree_offset(self, elem):
        translation_start = self.first_word_re.match(str(elem)).span()[1]
        start_elem = elem.elem_at_offset(translation_start)
        if start_elem is not None and not start_elem.iseditable:
            flattened = elem.flatten()
            start_index = flattened.index(start_elem)
            if start_index == len(flattened) - 1:
                return len(elem)
            next_elem = flattened[start_index + 1]
            return elem.elem_offset(next_elem)
        return translation_start

    def _get_widgets(self):
        """Get the widgets we would like to use from the loaded GtkBuilder XML object."""
        if not getattr(self, '_widgets', None):
            self._widgets = {}

        widget_names = (
            'vbox_editor',
            'vbox_middle',
            'vbox_below',
            'vbox_sources',
            'vbox_targets',
            'vbox_right',
        )

        for name in widget_names:
            self._widgets[name] = self.gui.get_object(name)

        self._widgets['vbox_targets'].connect('key-press-event', self._on_key_press_event)

    def _set_menu_items_sensitive(self, sensitive=True):
        for widget in (self.mnu_next, self.mnu_prev, self.mnu_transfer, self.mnu_insert):
            widget.set_sensitive(sensitive)

    def _update_placeable_menu_sensitivity(self):
        """Only offer placeable navigation/insertion when a visible source
        has a placeable to select."""
        has_placeables = any(
            src.get_parent().props.visible and src.selectable_elems() for src in self.sources
        )
        self.mnu_next.set_sensitive(has_placeables)
        self.mnu_prev.set_sensitive(has_placeables)
        # A locked Trados segment takes no placeable.
        self.mnu_insert.set_sensitive(has_placeables and not self.locked)

    def _update_editor_gui(self):
        """Build the default editor with the following components:
        - A C{Gtk.TextView} for each source
        - A C{Gtk.TextView} for each target
        - A C{ListNavigator} for the unit states
        - A L{_NotesView} for programmer notes
        - A L{_NotesView} for translator notes
        - A C{Gtk.Label} for context info"""
        # We assume a unit exists, otherwise none of this makes sense:
        self._layout_update_notes('programmer')
        self._layout_update_sources()
        self._layout_update_context_info()
        self._layout_update_targets()
        self._layout_update_notes('translator')
        self._layout_update_states()
        self.mnu_transfer.set_sensitive(not self.locked)
        self._update_placeable_menu_sensitivity()

    def _update_textview_language(self, text_view, language):
        language = str(language)
        # logging.debug('Updating text view for language %s' % (language))
        text_view.get_pango_context().set_language(rendering.get_language(language))
        self.emit('textview-language-changed', text_view, language)

    # GUI BUILDING CODE #
    def _create_sources(self):
        for _i in range(len(self.sources), self.MAX_SOURCES):
            source = self._create_textbox('', editable=False, role='source')
            textbox = source.get_child()
            rendering.set_widget_font(textbox, rendering.get_source_font_description())
            self._widgets['vbox_sources'].pack_start(source, True, True, 0)
            self.sources.append(textbox)

            # The following fixes a very weird crash (bug #810)
            def ignore_tab(txtbx, event, eventname):
                if event.keyval in (Gdk.KEY_Tab, Gdk.KEY_ISO_Left_Tab):
                    self.focused_target_n = 0
                    return True

            textbox.connect('key-pressed', ignore_tab)

        self.emit('sources-created', self.sources)

    def _create_targets(self):
        for i in range(len(self.targets), self.MAX_TARGETS):
            self._add_target_textbox(i)

        for target, next_target in zip(self.targets, self.targets[1:] + [None]):
            target.connect('key-pressed', self._on_target_key_pressed, next_target)

        self.emit('targets-created', self.targets)

    def _add_target_textbox(self, index):
        target = self._create_textbox('', editable=True, role='target')
        textbox = target.get_child()
        rendering.set_widget_font(textbox, rendering.get_target_font_description())
        textbox.selector_textboxes = self.sources
        textbox.selector_textbox = self.sources[0]
        textbox.connect('paste-clipboard', self._on_textbox_paste_clipboard, index)
        textbox.connect('text-inserted', self._on_target_insert_text, index)
        textbox.connect('text-deleted', self._on_target_delete_range, index)
        textbox.connect('changed', self._on_target_changed, index)
        textbox.completion_popup.connect('show', self._on_popup_toggled, True)
        textbox.completion_popup.connect('hide', self._on_popup_toggled, False)
        textbox.connect('populate-popup', self._on_target_populate_popup)

        self._widgets['vbox_targets'].pack_start(target, True, True, 0)
        self.targets.append(textbox)

    def _on_popup_toggled(self, popup, showing):
        self.emit('editor-popup-toggled', showing)

    def _on_populate_popup(self, textbox, menu):
        self._on_popup_toggled(menu, True)
        menu.connect('hide', self._on_popup_toggled, False)

    def _on_target_key_pressed(self, textbox, event, eventname, next_textbox):
        if not eventname:
            return False
        if eventname in ('ctrl-enter', 'ctrl-shift-enter'):
            self.change_state_and_advance(1 if eventname == 'ctrl-enter' else -1)
            return True
        if eventname == 'enter':
            if next_textbox is not None and next_textbox.get_parent().props.visible:
                self.focus_text_view(next_textbox)
            else:
                # textbox is the last text view in this unit, so we need to move on
                # to the next one.
                self._on_key_press_event(None, event)

            return True

        # Alt-Down
        elif eventname == 'alt-down':
            # Deferred; skip it if the unit changed in the meantime, or it
            # would write into whatever unit is now loaded.
            scheduled_unit = self.unit

            def do_insert_placeable():
                if self.unit is scheduled_unit:
                    self.insert_placeable(textbox)
                return False

            GLib.idle_add(do_insert_placeable)
            return True

        # Shift-Tab
        elif eventname == 'shift-tab':
            if self.focused_target_n > 0:
                self.focused_target_n -= 1
            return True
        # Ctrl-Tab
        elif eventname == 'ctrl-tab':
            self.controller.main_controller.lang_controller.view.focus()
            return True
        # Ctrl-Shift-Tab
        elif eventname == 'ctrl-shift-tab':
            self.controller.main_controller.mode_controller.view.focus()
            return True

        return False

    def _create_textbox(
        self, text='', editable=True, role=None, scroll_policy=Gtk.PolicyType.EXTERNAL
    ):
        textbox = TextBox(self.controller.main_controller, role=role)
        textbox.set_editable(editable)
        textbox.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        textbox.set_border_window_size(Gtk.TextWindowType.TOP, 1)
        textbox.set_left_margin(2)
        textbox.set_right_margin(2)
        textbox.set_text(text or '')
        textbox.connect('focus-in-event', self._on_textbox_focused)
        textbox.connect('focus-out-event', self._on_textbox_unfocused)
        textbox.connect('populate-popup', self._on_populate_popup)
        textbox.get_buffer().connect(
            'notify::has-selection', lambda *args: self._update_edit_menu_sensitivity()
        )

        scrollwnd = Gtk.ScrolledWindow()
        # Not NEVER: that passes up the wrapped text view's last width as a
        # minimum, and the editor stays wide after the window narrows (#5076).
        scrollwnd.set_policy(Gtk.PolicyType.EXTERNAL, scroll_policy)
        # It never shows a scrollbar. GTK keeps an overlay indicator's
        # handler on the adjustment after unrealize, and a text view
        # still validating then logs criticals for it (#4398).
        scrollwnd.set_overlay_scrolling(False)
        scrollwnd.set_shadow_type(Gtk.ShadowType.IN)
        scrollwnd.add(textbox)

        return scrollwnd

    def _create_workflow_liststore(self):
        workflow = self.controller.current_unit._workflow
        lst = Gtk.ListStore(str, object)
        if not workflow:
            return lst
        for state in workflow.states:
            lst.append([state.name, state])
        return lst

    def _layout_update_notes(self, origin):
        if origin not in self._widgets['notes']:
            notes = _NotesView()
            # A selectable label takes Enter to activate a link.
            notes.label.connect('key-press-event', self._on_key_press_event)
            if origin == 'translator':
                # Below the grid row with the targets, so the state
                # buttons stay level with the target.
                self._widgets['vbox_below'].pack_start(notes, True, True, 0)
            else:
                self._widgets['vbox_middle'].pack_start(notes, False, True, 0)
                self._widgets['vbox_middle'].reorder_child(notes, 0)

            self._widgets['notes'][origin] = notes

        if origin == 'programmer':
            note_text = _programmer_notes(self.unit)
        else:
            note_text = '\n'.join(
                line for line in [self.unit.getnotes(origin)] + self._trados_notes() if line
            )

        if (
            origin == "programmer"
            and len(note_text) < 15
            and self.unit is not None
            and self.unit.getlocations()
        ):
            note_text += "  " + " ".join(self.unit.getlocations()[:3])

        self._widgets['notes'][origin].set_text(note_text)

        if note_text:
            self._widgets['notes'][origin].show_all()
        else:
            self._widgets['notes'][origin].hide()

    def _trados_notes(self):
        """Lines about the unit's Trados segment, shown with the
        translator's notes."""
        notes = []
        if self.locked:
            notes.append(
                _(
                    # l10n: A Trados Studio file can lock a translation.
                    "Locked: this translation can't be changed."
                )
            )
        seg = sdlxliff_compat.segment_def(self.unit)
        origin, system, percent = (
            (None,) * 3 if seg is None else sdlxliff_compat.segment_origin(seg)
        )
        if origin and system:
            origin = f"{origin} ({system})"
        if origin and percent:
            notes.append(
                _(
                    # l10n: Where Trados Studio's translation came from, e.g.
                    # "tm (Main TM), 100% match". The origin is Trados's own
                    # name: tm, mt, interactive, auto-propagated and others.
                    "Origin: %(origin)s, %(percent)s%% match"
                )
                % {'origin': origin, 'percent': percent}
            )
        elif origin:
            notes.append(
                _(
                    # l10n: Where Trados Studio's translation came from, e.g.
                    # "interactive". The origin is Trados's own name: tm, mt,
                    # interactive, auto-propagated and others.
                    "Origin: %(origin)s"
                )
                % {'origin': origin}
            )
        for user, comment in sdlxliff_compat.comments(self.unit):
            if user:
                comment = _(
                    # l10n: A comment in a Trados Studio file, and who wrote it.
                    "Comment from %(user)s: %(comment)s"
                ) % {'user': user, 'comment': comment}
            notes.append(comment)
        return notes

    def _layout_update_sources(self):
        num_source_widgets = len(self.sources)

        if num_source_widgets < self.MAX_SOURCES:
            # Technically the condition above will only be True when num_target_widgets == 0, ie.
            # no target text boxes has been created yet.
            self._create_sources()
            num_source_widgets = len(self.sources)

        if self.unit is None:
            if num_source_widgets >= 1:
                # The above condition should *never* be False
                textbox = self.sources[0]
                textbox.set_text('')
                textbox.get_parent().show()
            for i in range(1, num_source_widgets):
                self.sources[i].get_parent().hide_all()
            return

        num_unit_sources = 1
        if self.unit.hasplural() and isinstance(self.unit.source, multistring):
            # Gettext-style msgid/msgid_plural formats have a separate
            # source string per plural form - Qt's .qm doesn't (a
            # single "%n ..." source covers every target form), so
            # source stays a single string even for a plural unit.
            num_unit_sources = len(self.unit.source.strings)

        for i in range(self.MAX_SOURCES):
            parent = self.sources[i].get_parent()
            if i < num_unit_sources:
                # A copy: parsing placeables and rendering both change the tree.
                sourcestr = self.unit.rich_source[i].copy()
                rendering.set_widget_font(self.sources[i], rendering.get_source_font_description())
                self.sources[i].set_text(sourcestr)
                parent.show_all()
                # logging.debug('Showing source #%d: %s' % (i, self.sources[i]))
            else:
                # logging.debug('Hiding source #%d: %s' % (i, self.sources[i]))
                parent.hide()

    def _layout_update_context_info(self):
        if not self._widgets['context_info']:
            label = Gtk.Label()
            label.set_line_wrap(True)
            label.set_justify(Gtk.Justification.FILL)
            label.set_property('selectable', True)
            self._widgets['vbox_middle'].pack_start(label, False, True, 0)
            self._widgets['vbox_middle'].reorder_child(label, 2)
            self._widgets['context_info'] = label

        if self.unit.getcontext():
            self._widgets['context_info'].show()
            self._widgets['context_info'].set_text(self.unit.getcontext() or "")
        else:
            self._widgets['context_info'].hide()

    def _say_characters_removed(self, removed):
        self.controller.main_controller.view.show_info_notice(
            ngettext(
                "Removed %(count)d character this file format can't store.",
                "Removed %(count)d characters this file format can't store.",
                removed,
            )
            % {'count': removed}
        )

    def _layout_update_targets(self):
        num_target_widgets = len(self.targets)

        if num_target_widgets < self.MAX_TARGETS:
            # Technically the condition above will only be True when num_target_widgets == 0, ie.
            # no target text boxes has been created yet.
            self._create_targets()
            num_target_widgets = len(self.targets)

        if self.unit is None:
            if num_target_widgets >= 1:
                # The above condition should *never* be False
                textbox = self.targets[0]
                textbox.set_text('')
                textbox.get_parent().show_all()
            for i in range(1, num_target_widgets):
                self.targets[i].get_parent().hide_all()
            return

        nplurals = 1
        if self.unit.hasplural():
            nplurals = self.controller.main_controller.lang_controller.get_target_nplurals()

        visible_sources = [src for src in self.sources if src.get_parent().props.visible]

        text_filter = valid_chars_only if isinstance(self.unit, LISAunit) else None
        for textbox in self.targets:
            textbox.text_filter = text_filter
            textbox.on_filtered = self._say_characters_removed
            textbox.set_editable(not self.locked)

        rich_target = self.unit.rich_target
        rich_target_len = len(rich_target)
        for i in range(self.MAX_TARGETS):
            if i < nplurals:
                # plural forms already in file
                targetstr = ''
                if i < rich_target_len and rich_target[i] is not None:
                    targetstr = rich_target[i]
                rendering.set_widget_font(self.targets[i], rendering.get_target_font_description())
                self.targets[i].set_text(targetstr)
                self.targets[i].get_parent().show_all()
                self.targets[i].selector_textboxes = visible_sources
                # Match each target's own plural form to the
                # corresponding source form (msgid vs msgid_plural) -
                # not always source[0], or Alt+Down on target[1] copies
                # the singular msgid instead of msgid_plural
                # (translate/virtaal#3329). Formats with only one
                # source regardless of plural count (e.g. .qm's single
                # "%n ..." source) still fall back to it.
                self.targets[i].selector_textbox = visible_sources[min(i, len(visible_sources) - 1)]
                # The TM suggestions go below the last target and the
                # translator comment, whichever target is focused.
                last_target = self.targets[min(nplurals, self.MAX_TARGETS) - 1]
                self.targets[i].below_widgets = (
                    last_target.get_parent(),
                    self._widgets['vbox_below'],
                )
                # logging.debug('Showing target #%d: %s' % (i, self.targets[i]))
            else:
                # outside plural range
                # logging.debug('Hiding target #%d: %s' % (i, self.targets[i]))
                self.targets[i].get_parent().hide()

    def _layout_update_states(self):
        if not self._widgets['state'] and self.unit.STATE:
            statenav = ListNavigator()
            statenav.set_tooltips_text(
                _("Move one step back in the workflow (Ctrl+Shift+Enter)"),
                _("Click to move to a specific state in the workflow"),
                _("Move one step forward in the workflow (Ctrl+Enter)"),
            )
            statenav.btn_back.get_accessible().set_name(_("Previous state"))
            statenav.btn_forward.get_accessible().set_name(_("Next state"))
            # A click leaves the focus in the text box, so Enter and typing
            # carry on there.
            statenav.btn_back.props.focus_on_click = False
            statenav.btn_forward.props.focus_on_click = False
            # The state list keeps the focus while open, for the arrow
            # keys, and hands it back on closing.
            statenav.btn_popup.connect('hidden', self._on_state_list_hidden)
            statenav.connect('back-clicked', self._on_state_button_clicked, -1)
            statenav.connect('forward-clicked', self._on_state_button_clicked, 1)
            statenav.connect('selection-changed', self._on_state_changed)
            self._widgets['vbox_right'].pack_end(statenav, False, True, 0)
            self._widgets['state'] = statenav

        state_names = self.controller.get_unit_state_names()
        if not state_names or not self.unit.STATE:
            widget = self._widgets['state']
            if widget:
                widget.hide()
            return
        state_name = state_names[self.unit.get_state_id()]

        self._widgets['state'].set_model(
            self._create_workflow_liststore(),
            unselectable=self._unselectable_states(),
            select_name=state_name,
        )
        self._widgets['state'].set_sensitive(not self.locked)
        self._widgets['state'].show_all()

    def _unselectable_states(self):
        """Untranslated follows the target text, and an empty target
        can't be translated or reviewed (XLIFF 2 requires a
        translation past its initial state)."""
        state_names = self.controller.get_unit_state_names()
        unselectable = [state_names[StateEnum.EMPTY]]
        if self._target_is_empty():
            unselectable += [
                name for state, name in state_names.items() if state >= StateEnum.UNREVIEWED
            ]
        return unselectable

    def _target_is_empty(self):
        target = self.unit.target
        if self.unit.hasplural():
            return min((len(s) for s in getattr(target, 'strings', [target or ''])), default=0) == 0
        return not target

    def advance_workflow_state(self, offset):
        """Move the current unit's workflow state one step forward
        (offset=1) or back (offset=-1) - shared by Ctrl+Enter/
        Ctrl+Shift+Enter and the Navigation menu's equivalent items.
        @returns: Whether the state changed."""
        if not self.unit.STATE or self.locked:
            return False
        return self._widgets['state'].move_state(offset)

    def change_state_and_advance(self, offset):
        """Ctrl+Enter (offset=1) and Ctrl+Shift+Enter (offset=-1): change
        the unit's workflow state, then move to the next plural form,
        or from the last form to the next unit.

        A press changes the state unless the last change on this unit,
        by a press or a state button, went the same way, until they
        move on from the last form or another unit is loaded (#5093)."""
        if self._last_state_change != offset and self.advance_workflow_state(offset):
            self._last_state_change = offset
        target_n = (self._focused_target_n or 0) if self._focused_unit is self.unit else 0
        next_n = target_n + 1
        if next_n < len(self.targets) and self.targets[next_n].get_parent().props.visible:
            self.focus_text_view(self.targets[next_n])
            return
        self._last_state_change = None
        self.finish_editing_and_advance()

    def update_state(self, newstate):
        """Update it without emitting any signals or recreating anything."""
        self._widgets['state'].select_by_name(newstate)

    def update_state_style(self, state_n):
        """Style the unit for its current, not yet saved, workflow state."""
        self._style_state = state_n
        self._update_background()

    def _update_background(self):
        if self._style_state is None:
            style = unit_style(self.unit)
        else:
            style = state_style(self._style_state)
        self._set_background(style.get('background'))

    # EVENT HANDLERS #
    def _on_style_set(self, _widget, _prev_style=None):
        if self.unit is not None:
            self._update_background()

    def _on_state_changed(self, listnav, newstate):
        if self.controller.current_unit._workflow:
            self.controller.set_current_state(newstate, from_user=True)
        self.modified()

    def _on_state_button_clicked(self, _listnav, offset):
        self._last_state_change = offset

    def _on_state_list_hidden(self, button):
        target_n = self._focused_target_n or 0
        if button.is_focus() and target_n < len(self.targets):
            self.targets[target_n].grab_focus()

    def _on_key_press_event(self, _widget, event, *_args):
        if event.keyval == Gdk.KEY_Return or event.keyval == Gdk.KEY_KP_Enter:
            self.finish_editing_and_advance()
            return True
        self.must_advance = False
        return False

    def finish_editing_and_advance(self):
        """Finish editing the current unit and move to the next one -
        what Enter does once there's no further target textbox to move
        to within this unit (also used by Ctrl+Enter/Ctrl+Shift+Enter,
        after they've changed the workflow state)."""
        self.must_advance = True
        # Clear selected elements
        self.editing_done()

    def _on_target_changed(self, buffer, index):
        tgt = self.targets[index]
        nplurals = self.controller.main_controller.lang_controller.get_target_nplurals()
        if tgt.elem is not None:
            rich_target = self.unit.rich_target
            if self.unit.hasplural() and len(rich_target) < nplurals:
                # pad the target with empty strings
                rich_target += (nplurals - len(rich_target)) * [""]
            rich_target[index] = tgt.elem
            self.unit.rich_target = rich_target
        else:
            newtext = self.get_target_n(index)
            if self.unit.hasplural():
                # unit.target is a new multistring on every read: change a copy, assign it back.
                target = self.unit.target.strings
                if len(target) < nplurals:
                    # pad the target with empty strings
                    target += (nplurals - len(target)) * [""]
                target[index] = newtext
                self.unit.target = target
            elif index == 0:
                self.unit.target = newtext
            else:
                raise IndexError()

        if self.unit.STATE and self._widgets['state']:
            self._widgets['state'].set_unselectable(self._unselectable_states())
        self.modified()

    def _on_target_populate_popup(self, textbox, menu):
        # Every placeable Virtaal recognised in the *source*, regardless
        # of the target's own cursor/selection - matches copy_original()'s
        # own non_target_placeables filtering for what's sensible to
        # insert on the target side (URLs, email addresses, CamelCase,
        # etc. stay source-only).
        source_textbox = textbox.selector_textbox
        if source_textbox.elem is None:
            return
        non_target_placeables = (
            self.controller.main_controller.placeables_controller.non_target_placeables
        )
        elems = [
            e
            for e in source_textbox.elem.depth_first()
            if e.__class__ not in source_textbox.unselectables
            and e.__class__ not in non_target_placeables
        ]
        if not elems:
            return

        placeables_menu = Gtk.Menu()
        for elem in elems:
            item = Gtk.MenuItem(label=str(elem))
            item.connect('activate', lambda item, elem=elem: textbox.insert_translation(elem))
            item.show()
            placeables_menu.append(item)

        sep = Gtk.SeparatorMenuItem()
        sep.show()
        menu.append(sep)

        # l10n: A submenu listing every placeable recognised in the source, to insert into the target.
        menu_item = Gtk.MenuItem(label=_('Placeables'))
        menu_item.set_submenu(placeables_menu)
        menu_item.show_all()
        menu.append(menu_item)

    def _on_target_insert_text(self, textbox, ins_text, offset, elem, target_num):
        # logging.debug('emit("insert-text", ins_text="%s", offset=%d, elem=%s, target_num=%d)' % (ins_text, offset, repr(elem), target_num))
        self.emit('insert-text', ins_text, offset, elem, target_num)

    def _on_target_delete_range(
        self, textbox, deleted, parent, offset, cursor_pos, elem, target_num
    ):
        # logging.debug('emit("delete-text", deleted=%s, offset=%d, cursor_pos=%d, elem=%s, target_num=%d)' % (deleted, offset, cursor_pos, repr(elem), target_num))
        self.emit('delete-text', deleted, parent, offset, cursor_pos, elem, target_num)

    def _on_textbox_paste_clipboard(self, textbox, target_num):
        buff = textbox.buffer
        old_text = textbox.get_text()
        ins_iter = buff.get_iter_at_mark(buff.get_insert())
        selb_iter = buff.get_iter_at_mark(buff.get_selection_bound())

        offsets = {
            'insert_offset': ins_iter.get_offset(),
            'selection_offset': selb_iter.get_offset(),
        }

        # logging.debug('emit("paste-start", old_text="%s", offsets=%s, target_num=%d)' % (old_text, offsets, target_num))
        self.emit('paste-start', old_text, offsets, target_num)

    def _on_textbox_focused(self, textbox, event):
        self._update_edit_menu_sensitivity()
        # A click on another plural form makes it the one TM suggestions
        # and other actions use.
        if getattr(self, '_focusing_text_view', False) or textbox not in self.targets:
            return
        target_n = self.targets.index(textbox)
        self._focused_unit = self.unit
        if target_n != self._focused_target_n:
            self._focused_target_n = target_n
            self.emit('target-focused', target_n)

    def _on_textbox_unfocused(self, textbox, event):
        self._update_edit_menu_sensitivity()

    def _update_edit_menu_sensitivity(self):
        """Recompute Cut/Copy/Paste sensitivity for whichever textbox
        is currently focused, if any."""
        focused = None
        for textbox in self.targets + self.sources:
            if textbox.is_focus():
                focused = textbox
                break

        if focused is None:
            self.mnu_cut.set_sensitive(False)
            self.mnu_copy.set_sensitive(False)
            self.mnu_paste.set_sensitive(False)
            return

        has_selection = focused.get_buffer().get_has_selection()
        is_target = focused in self.targets and focused.get_editable()
        self.mnu_cut.set_sensitive(is_target and has_selection)
        # With nothing selected, Copy copies the source.
        self.mnu_copy.set_sensitive(True)
        self.mnu_paste.set_sensitive(is_target)
