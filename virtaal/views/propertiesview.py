#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging

from gi.repository import GLib, Gtk

from virtaal.common import GObjectWrapper
from virtaal.support.libi18n.numbers import format_number, format_percent, format_size

from .baseview import BaseView, run_dialog


def _statistics(stats, states=None):
    """return string tuples (Description, value) when given the output of
    statsdb.StatsCache::file_extended_totals

    states lists the state keys to include, counting absent ones as zero;
    defaults to the states in stats."""
    descriptions = {
        "empty": _("Untranslated:"),
        "needs-work": _("Needs work:"),
        "rejected": _("Rejected:"),
        "needs-review": _("Needs review:"),
        "unreviewed": _("Translated:"),
        "final": _("Reviewed:"),
    }
    from virtaal.support import statsdb

    state_dict = statsdb.extended_state_strings

    # just to check that the code didn't get out of sync somewhere:
    if not set(descriptions.keys()) == set(state_dict.values()):
        logging.warning("statsdb.state_dict doesn't correspond to descriptions here")

    if states is None:
        states = stats
    statistics = []
    # We want to build them up from untranslated -> reviewed
    for state in sorted(state_dict.keys()):
        key = state_dict[state]
        if key not in states:
            continue
        values = stats.get(key, {})
        statistics.append((descriptions[key], values.get('units', 0), values.get('sourcewords', 0)))
    return statistics


def _nice_percentage(numerator, denominator):
    """numerator as a percentage of denominator, in parentheses, with one
    decimal place unless it is 0% or 100%."""
    decimals = 0 if numerator in (0, denominator) else 1
    # l10n: A percentage in the file properties, e.g. "(25.5%)"
    return _("(%s)") % format_percent(numerator / denominator if denominator else 0, decimals)


def _figures(text, bold=False):
    """Markup for text in tabular figures, so that a column of numbers
    lines up digit by digit where the font has them (#5130)."""
    markup = '<span font_features="tnum">%s</span>' % GLib.markup_escape_text(text)
    return '<b>%s</b>' % markup if bold else markup


def _figures_label(text, bold=False):
    label = Gtk.Label()
    label.set_markup(_figures(text, bold))
    label.set_xalign(1.0)
    label.show()
    return label


class PropertiesView(BaseView, GObjectWrapper):
    """Load, display and control the "Properties" dialog."""

    __gtype_name__ = 'PropertiesView'

    # INITIALIZERS #
    def __init__(self, controller):
        GObjectWrapper.__init__(self)
        self.controller = controller
        self._widgets = {}
        self.data = {}
        self.stats = {}
        self.live_stats = None
        self._setup_key_bindings()
        self._setup_menu_item()

    def _get_widgets(self):
        self.gui = self.load_builder_file(
            ["virtaal", "virtaal.ui"], root='PropertiesDlg', domain="virtaal"
        )

        widget_names = (
            'tbl_properties',
            'lbl_type',
            'lbl_location',
            'lbl_filesize',
            'lbl_word_total',
            'lbl_string_total',
            'vbox_word_labels',
            'vbox_word_stats',
            'vbox_word_perc',
            'vbox_string_labels',
            'vbox_string_stats',
            'vbox_string_perc',
            'lbl_saved_heading',
            'lbl_live_heading',
            'lbl_word_live_total',
            'lbl_string_live_total',
            'vbox_word_live_stats',
            'vbox_string_live_stats',
        )
        for name in widget_names:
            self._widgets[name] = self.gui.get_object(name)

        self._widgets['dialog'] = self.gui.get_object('PropertiesDlg')
        self._widgets['dialog'].set_transient_for(self.controller.main_controller.view.main_window)
        self._widgets['dialog'].set_icon(
            self.controller.main_controller.view.main_window.get_icon()
        )
        self._widgets['infobar'] = self._create_unsaved_infobar()
        self._init_columns()

    def _init_columns(self):
        """Each stats column as (numbers, percentages, total): the
        numbers and percentages right aligned, each in a box as wide as
        its widest, and the total right aligned with the numbers (#5130)."""
        self._columns = {}
        for kind in ('word', 'string'):
            self._columns[kind, 'saved'] = (
                self._widgets['vbox_%s_stats' % kind],
                self._widgets['vbox_%s_perc' % kind],
                self._widgets['lbl_%s_total' % kind],
            )
            numbers, percentages = Gtk.VBox(), Gtk.VBox()
            row = Gtk.Box(spacing=6)
            row.pack_start(numbers, False, False, 0)
            row.pack_start(percentages, False, False, 0)
            row.show_all()
            self._widgets['vbox_%s_live_stats' % kind].pack_start(row, False, False, 0)
            self._columns[kind, 'live'] = (
                numbers,
                percentages,
                self._widgets['lbl_%s_live_total' % kind],
            )
        self._size_groups = []
        for numbers, _percentages, total in self._columns.values():
            total.set_xalign(1.0)
            total.set_halign(Gtk.Align.START)
            sizes = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)
            sizes.add_widget(numbers)
            sizes.add_widget(total)
            self._size_groups.append(sizes)

    def _create_unsaved_infobar(self):
        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.WARNING)
        label = Gtk.Label(label=_("This file has unsaved changes."))
        label.show()
        infobar.get_content_area().pack_start(label, False, False, 0)
        infobar.add_button(_("_Save"), Gtk.ResponseType.ACCEPT)
        infobar.connect('response', self._on_infobar_response)
        content_area = self._widgets['dialog'].get_content_area()
        content_area.pack_start(infobar, False, False, 0)
        content_area.reorder_child(infobar, 0)
        return infobar

    def _init_gui(self):
        self._get_widgets()

    def _setup_key_bindings(self):
        from gi.repository import Gdk

        Gtk.AccelMap.add_entry(
            "<Virtaal>/File/Properties", Gdk.KEY_Return, Gdk.ModifierType.MOD1_MASK
        )

    def _setup_menu_item(self):
        mainview = self.controller.main_controller.view
        menu_file = mainview.gui.get_object('menu_file')
        mnu_properties = mainview.gui.get_object('mnu_properties')

        accel_group = menu_file.get_accel_group()
        if not accel_group:
            accel_group = Gtk.AccelGroup()
            menu_file.set_accel_group(accel_group)
            mainview.add_accel_group(accel_group)

        mnu_properties.set_accel_path("<Virtaal>/File/Properties")
        mnu_properties.connect('activate', self._show_properties)

    # ACCESSORS #

    # METHODS #
    def show(self):
        if not self._widgets:
            self._init_gui()
        self._refresh()

        run_dialog(self._widgets['dialog'])
        self._widgets['dialog'].hide()

    def _refresh(self):
        self.controller.update_gui_data()
        modified = self.live_stats is not None
        states = set(self.stats) | set(self.live_stats or {})
        self._clear_stat_rows()
        self._populate_stat_rows(_statistics(self.stats, states))
        if modified:
            self._populate_live_stat_rows(
                _statistics(self.live_stats, states), _statistics(self.stats, states)
            )
        for name in (
            'infobar',
            'lbl_saved_heading',
            'lbl_live_heading',
            'lbl_word_live_total',
            'lbl_string_live_total',
            'vbox_word_live_stats',
            'vbox_string_live_stats',
        ):
            self._widgets[name].set_visible(modified)
        self._update_file_info_labels()
        # Shrink back to fit once the unsaved-changes column is hidden.
        self._widgets['dialog'].resize(1, 1)

    def _clear_stat_rows(self):
        # Remove all previous work so that we can start afresh:
        boxes = [self._widgets['vbox_word_labels'], self._widgets['vbox_string_labels']]
        for numbers, percentages, _total in self._columns.values():
            boxes += [numbers, percentages]
        for vbox in boxes:
            for child in vbox.get_children():
                child.destroy()

    def _populate_stat_rows(self, statistics):
        vbox_word_labels = self._widgets['vbox_word_labels']
        vbox_string_labels = self._widgets['vbox_string_labels']
        total_words = sum(words for (_desc, _strings, words) in statistics)
        total_strings = sum(strings for (_desc, strings, _words) in statistics)

        for description, strings, words in statistics:
            # Add two identical labels for the word/string descriptions
            lbl_desc = Gtk.Label(label=description)
            lbl_desc.set_xalign(1.0)  # Right aligned
            lbl_desc.show()
            vbox_word_labels.pack_start(lbl_desc, True, True, 0)

            lbl_desc = Gtk.Label(label=description)
            lbl_desc.set_xalign(1.0)  # Right aligned
            lbl_desc.show()
            vbox_string_labels.pack_start(lbl_desc, True, True, 0)

            for kind, value, total in (
                ('word', words, total_words),
                ('string', strings, total_strings),
            ):
                numbers, percentages, _total = self._columns[kind, 'saved']
                numbers.pack_start(_figures_label(format_number(value)), True, True, 0)
                percentages.pack_start(
                    _figures_label(_nice_percentage(value, total)), True, True, 0
                )

        self._columns['word', 'saved'][2].set_markup(_figures(format_number(total_words), True))
        self._columns['string', 'saved'][2].set_markup(_figures(format_number(total_strings), True))

    def _populate_live_stat_rows(self, statistics, saved_statistics):
        """Fill the unsaved-changes column, in bold where it differs from the saved file."""
        total_words = sum(words for (_desc, _strings, words) in statistics)
        total_strings = sum(strings for (_desc, strings, _words) in statistics)

        for (_desc, strings, words), (_saved_desc, saved_strings, saved_words) in zip(
            statistics, saved_statistics
        ):
            for kind, value, saved_value, total in (
                ('word', words, saved_words, total_words),
                ('string', strings, saved_strings, total_strings),
            ):
                bold = value != saved_value
                numbers, percentages, _total = self._columns[kind, 'live']
                numbers.pack_start(_figures_label(format_number(value), bold), True, True, 0)
                percentages.pack_start(
                    _figures_label(_nice_percentage(value, total), bold), True, True, 0
                )

        self._columns['word', 'live'][2].set_markup(_figures(format_number(total_words), True))
        self._columns['string', 'live'][2].set_markup(_figures(format_number(total_strings), True))

    def _update_file_info_labels(self):
        self._widgets['lbl_type'].set_text(_(self.data['file_type']))
        # Every label is set, so none keeps the previous file's (#4862).
        filename = self.data.get('file_location', '')
        self._widgets['lbl_location'].set_text(filename)
        self._widgets['lbl_location'].set_tooltip_text(filename or None)
        file_size = self.data.get('file_size')
        self._widgets['lbl_filesize'].set_text('' if file_size is None else format_size(file_size))

    # EVENT HANDLERS #
    def _show_properties(self, *args):
        self.show()

    def _on_infobar_response(self, _infobar, response_id):
        if response_id == Gtk.ResponseType.ACCEPT and self.controller.save_file():
            self._refresh()
