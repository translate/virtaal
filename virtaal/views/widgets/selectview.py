#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from gi.repository import Gdk, GLib, GObject, Gtk
from gi.repository.GObject import TYPE_PYOBJECT

from virtaal.common import GObjectWrapper
from virtaal.common.utils import collation_key
from virtaal.views.widgets.cellrendererwidget import CellRendererWidget

__all__ = ['COL_ENABLED', 'COL_NAME', 'COL_DESC', 'COL_DATA', 'COL_WIDGET', 'SelectView']

COL_ENABLED, COL_NAME, COL_DESC, COL_DATA, COL_WIDGET = range(5)


# Coordinate and test this value with the size of PreferencesDlg in the virtaal.ui
# file as well as the size of SelectDialog all over (e.g. TMView)
DEFAULT_WIDTH = 450


class SelectView(Gtk.TreeView, GObjectWrapper):
    """
    A tree view that enables the user to select items from a list.
    """

    __gtype_name__ = 'SelectView'
    __gsignals__ = {
        'item-enabled': (GObject.SignalFlags.RUN_FIRST, None, (TYPE_PYOBJECT,)),
        'item-disabled': (GObject.SignalFlags.RUN_FIRST, None, (TYPE_PYOBJECT,)),
        'item-selected': (GObject.SignalFlags.RUN_FIRST, None, (TYPE_PYOBJECT,)),
    }

    CONTENT_VBOX = 'vb_content'
    """The name of the C{Gtk.VBox} containing the selection items."""

    # INITIALIZERS #
    def __init__(self, items=None, bold_name=True):
        Gtk.TreeView.__init__(self)
        GObjectWrapper.__init__(self)

        self.bold_name = bold_name
        self.selected_item = None
        if not items:
            items = Gtk.ListStore(bool, str, str, TYPE_PYOBJECT, TYPE_PYOBJECT)

        self._add_columns()
        self.set_model(items)
        self._set_defaults()
        self._connect_events()

    def _add_columns(self):
        cell = Gtk.CellRendererToggle()
        cell.connect('toggled', self._on_item_toggled)
        self.select_col = Gtk.TreeViewColumn(_('Enabled'), cell, active=COL_ENABLED)
        self.append_column(self.select_col)

        width = self.get_allocation().width
        if width <= 1:
            width = DEFAULT_WIDTH

        cell = CellRendererWidget(
            strfunc=self._get_widget_string,
            default_width=width,
            widget_func=self._create_widget_for_item,
        )
        self.namedesc_col = Gtk.TreeViewColumn(_('Name'), cell, widget=COL_WIDGET)
        self.append_column(self.namedesc_col)

    def _connect_events(self):
        self.get_selection().connect('changed', self._on_selection_change)
        self.connect('key-press-event', self._on_key_press)

    def _set_defaults(self):
        self.props.activate_on_single_click = True
        self.props.enable_search = False

    # METHODS #
    def _create_widget_for_item(self, item):
        hbox = Gtk.HBox()
        vbox = Gtk.VBox()
        vbox.min_height = 60

        vbox.lbl_name = None
        if 'name' in item and item['name']:
            lbl = Gtk.Label()
            lbl.set_xalign(0)
            lbl.set_yalign(0)
            if self.bold_name:
                lbl.set_markup('<b>%s</b>' % GLib.markup_escape_text(item['name']))
            else:
                lbl.set_text(item['name'])
            lbl.set_property('xpad', 2)
            lbl.set_margin_top(2)
            vbox.pack_start(lbl, True, True, 0)
            vbox.lbl_name = lbl

        vbox.lbl_desc = None
        if 'desc' in item and item['desc']:
            lbl = Gtk.Label()
            lbl.set_xalign(0)
            lbl.set_yalign(0)
            lbl.set_line_wrap(True)
            lbl.set_text(item['desc'])
            lbl.set_use_markup(False)
            lbl.set_property('xpad', 2)
            lbl.set_margin_bottom(2)
            if self.get_direction() == Gtk.TextDirection.LTR:
                # in RTL this code causes the label to be left aligned in the
                # column for some reason
                lbl.set_size_request(DEFAULT_WIDTH, -1)
            vbox.pack_start(lbl, True, True, 0)
            vbox.lbl_desc = lbl

        # An optional 'notice' line, with an optional 'link' (text, url) after it.
        hbox.extras = {key: item[key] for key in ('notice', 'link') if item.get(key)}
        vbox.lbl_notice = None
        if 'notice' in hbox.extras:
            lbl = Gtk.Label()
            lbl.set_xalign(0)
            lbl.set_yalign(0)
            lbl.set_line_wrap(True)
            lbl.set_markup(self._notice_markup(hbox.extras, link=True))
            lbl.connect('activate-link', self._on_activate_link)
            # Live only on the selected row: link blue is unreadable on its blue.
            css = Gtk.CssProvider()
            css.load_from_data(b'link { color: inherit; }')
            lbl.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            lbl.set_property('xpad', 2)
            lbl.set_margin_bottom(2)
            if self.get_direction() == Gtk.TextDirection.LTR:
                lbl.set_size_request(DEFAULT_WIDTH, -1)
            vbox.pack_start(lbl, True, True, 0)
            vbox.lbl_notice = lbl
        hbox.pack_start(vbox, True, True, 0)

        # No mnemonic yet: the button only exists in edit mode (#3549); Enter runs config.
        if 'config' in item and callable(item['config']):
            btnconf = Gtk.Button(label=_('Configure…'))

            def clicked(button):
                item['config'](self.get_toplevel())

            btnconf.connect('clicked', clicked)
            btnconf.config_func = item['config']
            hbox.pack_start(btnconf, False, True, 0)

        return hbox

    @staticmethod
    def _notice_markup(extras, link):
        """The notice, in italics: a real link in the live label, underlined in the drawn row."""
        markup = GLib.markup_escape_text(extras['notice'])
        if 'link' in extras:
            text, url = (GLib.markup_escape_text(s) for s in extras['link'])
            if link:
                markup += f' <a href="{url}">{text}</a>'
            else:
                markup += f' <u>{text}</u>'
        return f'<i>{markup}</i>'

    def _on_activate_link(self, label, uri):
        from virtaal.support import openmailto

        openmailto.open(uri)
        return True

    def _get_widget_string(self, widget):
        s = ''
        extras = getattr(widget, 'extras', {})
        widget = widget.get_children()[0]
        if widget.lbl_name:
            if widget.lbl_name.get_use_markup():
                s = widget.lbl_name.get_label()
            else:
                s = GLib.markup_escape_text(widget.lbl_name.get_text())
        if widget.lbl_desc:
            s += '\n' + GLib.markup_escape_text(widget.lbl_desc.get_text())
        if getattr(widget, 'lbl_notice', None):
            s += '\n' + self._notice_markup(extras, link=False)
        return s

    def get_all_items(self):
        return [
            {
                'enabled': row[COL_ENABLED],
                'name': row[COL_NAME],
                'desc': row[COL_DESC],
                'data': row[COL_DATA],
            }
            for row in self._model
        ]

    def get_item(self, iter):
        if not self._model.iter_is_valid(iter):
            return None

        config = None
        widget = self._model.get_value(iter, COL_WIDGET)
        extras = getattr(widget, 'extras', {})
        try:
            if widget:
                widget = widget.get_children()[1]
                config = widget.config_func
        except IndexError:
            # no button at .get_children()[1]
            pass

        item = {
            'enabled': self._model.get_value(iter, COL_ENABLED),
            'name': self._model.get_value(iter, COL_NAME),
            'desc': self._model.get_value(iter, COL_DESC),
            'data': self._model.get_value(iter, COL_DATA),
        }
        item.update(extras)
        if config:
            item['config'] = config

        return item

    def set_item_config(self, data, config):
        """Give the row whose 'data' is C{data} a Configure… button that
        runs C{config}, or no button if it's None."""
        for row in self._model:
            if row[COL_DATA] == data:
                item = self.get_item(row.iter)
                item.pop('config', None)
                if config:
                    item['config'] = config
                widget = self._create_widget_for_item(item)
                widget.show_all()
                row[COL_WIDGET] = widget
                return

    def get_scroll_position(self):
        vadj = self.props.vadjustment
        return vadj.get_value() if vadj else None

    def set_scroll_position(self, value):
        # Restores where the list was scrolled to before a
        # set_model() rebuild - replacing the model resets it to the
        # top, which reselecting the same row doesn't undo (GTK only
        # scrolls as far as needed to make that row visible again,
        # landing it wherever that happens to be, not where it was).
        if value is None:
            return
        vadj = self.props.vadjustment
        if vadj:
            # The rebuild left the value as it was but drew the rows from
            # the top, and setting the same value again changes nothing.
            if vadj.get_value() == value != vadj.get_lower():
                vadj.set_value(vadj.get_lower())
            vadj.set_value(value)

    def get_selected_item(self):
        return self.selected_item

    def select_item(self, item):
        if item is None:
            self.get_selection().unselect_all()
            return
        # Matched on 'data' alone - a stale snapshot's 'enabled' field
        # can differ from the freshly rebuilt row it should still match.
        found = False
        itr = self._model.get_iter_first()
        while itr is not None and self._model.iter_is_valid(itr):
            current = self.get_item(itr)
            if current['data'] == item['data']:
                found = True
                break
            itr = self._model.iter_next(itr)
        if found and itr and self._model.iter_is_valid(itr):
            self.get_selection().select_iter(itr)
            # select_iter() alone doesn't move the keyboard cursor -
            # Space/Enter act on get_cursor()'s row, not the selection.
            self.set_cursor(self._model.get_path(itr))
            self.selected_item = current
        else:
            self.selected_item = None

    def set_model(self, items):
        if isinstance(items, Gtk.ListStore):
            self._model = items
        else:
            self._model = Gtk.ListStore(bool, str, str, TYPE_PYOBJECT, TYPE_PYOBJECT)
            items = list(items)
            items.sort(key=lambda x: collation_key(x.get('name', '')))
            # CellRendererWidget.do_get_size() only measures whichever
            # row's widget is assigned to it at query time - measure
            # every row's real widget upfront instead.
            widest = 0
            for row in items:
                widget = self._create_widget_for_item(row)
                widget.show_all()
                widest = max(widest, widget.get_preferred_width()[1])
                self._model.append(
                    [
                        row.get('enabled', False),
                        row.get('name', ''),
                        row.get('desc', ''),
                        row.get('data', None),
                        widget,
                    ]
                )
            if widest:
                self.namedesc_col.set_min_width(widest)

        super().set_model(self._model)

    # EVENT HANDLERS #
    def _on_item_toggled(self, cellr, path):
        iter = self._model.get_iter(path)
        item_info = self.get_item(iter)
        item_info['enabled'] = not item_info['enabled']
        self._model.set_value(iter, COL_ENABLED, item_info['enabled'])

        if item_info['enabled']:
            self.emit('item-enabled', item_info)
        else:
            self.emit('item-disabled', item_info)

    def _on_selection_change(self, selection):
        model, iter = selection.get_selected()
        if iter and self._model.iter_is_valid(iter):
            self.selected_item = self.get_item(iter)
            self.emit('item-selected', self.selected_item)

    def do_row_activated(self, path, column):
        self.set_cursor(path, self.namedesc_col, start_editing=True)

    def _on_key_press(self, widget, event):
        # GTK's Space/Enter handling depends on the cursor's column,
        # which is always namedesc_col here - handle both explicitly.
        path, _column = self.get_cursor()
        if path is None:
            return False
        if event.keyval in (Gdk.KEY_space, Gdk.KEY_KP_Space):
            self._on_item_toggled(None, path)
            return True
        if event.keyval in (Gdk.KEY_Return, Gdk.KEY_KP_Enter):
            # Call straight through rather than just entering editing
            # state, matching what a mouse click on the button does.
            iter = self._model.get_iter(path)
            item = self.get_item(iter) if iter else None
            if item and 'config' in item:
                item['config'](self.get_toplevel())
            else:
                self.do_row_activated(path, self.namedesc_col)
            return True
        return False
