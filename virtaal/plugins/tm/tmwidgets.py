#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.


from gi.repository import Gdk, GObject, Gtk, Pango

from virtaal.support.libi18n.numbers import format_percent
from virtaal.views import markup, rendering
from virtaal.views.theme import current_theme

# A long suggestion's source and target each show at most SHOWN_HEIGHT
# pixels, so the row fits in the TM window (MAX_HEIGHT) with its percentage
# and the cut-off mark in sight; only their start is laid out at all.
SHOWN_HEIGHT = 120
SHOWN_LINES = 6
SHOWN_CHARS = 1000


def _shown(text):
    """The start of text that fits in a row, and whether it's cut."""
    if not text:
        return text, False
    shown = '\n'.join(text[:SHOWN_CHARS].split('\n', SHOWN_LINES)[:SHOWN_LINES])
    return shown, shown != text


def _list_top(widget):
    """The screen y of the top of the unit list widget is in, or None."""
    treeview = widget.get_ancestor(Gtk.TreeView)
    area = treeview.get_parent() if treeview is not None else None
    toplevel = area.get_toplevel() if area is not None else None
    window = toplevel.get_window() if toplevel is not None else None
    position = area.translate_coordinates(toplevel, 0, 0) if window is not None else None
    if position is None:
        return None
    return window.get_origin().y + position[1]


class TMWindow(Gtk.Window):
    """Constructs the main TM window and all its children."""

    MAX_HEIGHT = 300
    MIN_HEIGHT = 60

    # INITIALIZERS #
    def __init__(self, view):
        super().__init__(type=Gtk.WindowType.POPUP)
        self.view = view

        # set_has_frame is the method of Gtk.Enter, not found on Gtk.Window
        # self.set_has_frame(True)

        self._build_gui()

    def _build_gui(self):
        self.scrolled_window = Gtk.ScrolledWindow()
        self.scrolled_window.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self.scrolled_window.set_shadow_type(Gtk.ShadowType.IN)

        self.treeview = self._create_treeview()

        self.scrolled_window.add(self.treeview)
        self.add(self.scrolled_window)

    def _create_treeview(self):
        self.liststore = Gtk.ListStore(GObject.TYPE_PYOBJECT, GObject.TYPE_STRING)
        treeview = Gtk.TreeView(model=self.liststore)
        treeview.set_headers_visible(False)

        self.perc_renderer = Gtk.CellRendererProgress()
        self.match_renderer = TMMatchRenderer(self.view)
        self.tm_source_renderer = TMSourceColRenderer(self.view)

        # l10n: match quality column label
        self.tvc_perc = Gtk.TreeViewColumn(_('%'), self.perc_renderer)
        self.tvc_perc.set_cell_data_func(self.perc_renderer, self._percent_data_func)
        self.tvc_match = Gtk.TreeViewColumn(_('Matches'), self.match_renderer, matchdata=0)
        self.tvc_match.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        # Otherwise the last column, TM Source, takes any spare width -
        # and update_geometry() sizes the window from that column, so
        # every update made the window wider.
        self.tvc_match.set_expand(True)
        self.tvc_tm_source = Gtk.TreeViewColumn(
            _('TM Source'), self.tm_source_renderer, matchdata=0
        )
        self.tvc_tm_source.set_sizing(Gtk.TreeViewColumnSizing.AUTOSIZE)
        self.tvc_tm_source.set_cell_data_func(self.tm_source_renderer, self._tm_source_data_func)

        treeview.append_column(self.tvc_perc)
        treeview.append_column(self.tvc_match)
        treeview.append_column(self.tvc_tm_source)
        treeview.set_has_tooltip(True)
        treeview.connect('query-tooltip', self._on_query_tooltip)

        return treeview

    # METHODS #
    def rows_height(self):
        height = 0
        itr = self.liststore.get_iter_first()
        vert_sep = self.treeview.style_get_property('vertical-separator')
        while itr and self.liststore.iter_is_valid(itr):
            # Measured from the renderers, not get_cell_area(): rows have no
            # area until the window is shown, and it must be placed before.
            # A row is as tall as its tallest cell.
            row_height = 0
            for column in self.treeview.get_columns():
                if not column.get_visible():
                    continue
                column.cell_set_cell_data(self.liststore, itr, False, False)
                row_height = max(row_height, column.cell_get_size().height)
            height += row_height + vert_sep
            itr = self.liststore.iter_next(itr)
        # This seems necessary on some themes, but on others (like wimp and the
        # large inverse theme of GNOME, it causes the scrollbar to appear.
        # if height:
        #    height -= vert_sep

        return height

    def update_geometry(self, widget):
        """Move this window to right below the given widget so that C{widget}'s
        bottom left corner and this window's top left corner line up."""
        if not self.get_realized():
            return

        widget_alloc = widget.get_parent().get_allocation()
        gdkwin = widget.get_window(Gtk.TextWindowType.WIDGET)
        if gdkwin is None:
            return
        # An AUTOSIZE column keeps its widest width until re-measured.
        self.tvc_match.queue_resize()
        vscrollbar = self.scrolled_window.get_vscrollbar()
        scrollbar_width = vscrollbar.props.visible and vscrollbar.get_allocation().width + 1 or 0

        origin = gdkwin.get_origin()
        x = origin.x

        if widget.get_direction() == Gtk.TextDirection.LTR:
            x -= self.tvc_perc.get_width()
        else:
            x -= self.tvc_tm_source.get_width() + scrollbar_width

        tm_source_width = self.tvc_tm_source.get_width()
        if tm_source_width > 100:
            # Sometimes this column is still way too wide after a reconfigure.
            # See bug 1809 for more detail.
            tm_source_width = self.tvc_perc.get_width()
        width = widget_alloc.width + self.tvc_perc.get_width() + tm_source_width + scrollbar_width
        shadow_border = self.scrolled_window.get_style_context().get_border(Gtk.StateFlags.NORMAL)
        rows_height = self.rows_height()
        if not rows_height:
            # Sized for no rows (2 pixels), the window was later shown with
            # rows at that size, and its scrollbar had less than no room (#4400).
            return
        height = min(rows_height, self.MAX_HEIGHT) + shadow_border.top + shadow_border.bottom

        # Anchor below by default; flip above the source text (not just
        # the target, which sits right below it) when below doesn't fit.
        # selector_textbox already references the target's source.
        above_anchor = widget
        source_textbox = getattr(widget, 'selector_textbox', None)
        if source_textbox is not None and source_textbox is not widget:
            above_anchor = source_textbox
        above_origin = origin
        if above_anchor is not widget:
            above_gdkwin = above_anchor.get_window(Gtk.TextWindowType.WIDGET)
            if above_gdkwin is not None:
                above_origin = above_gdkwin.get_origin()

        # Bound against the window's own frame, not the monitor - the
        # window doesn't necessarily fill it. Fall back to the monitor's
        # workarea if the frame isn't available.
        below_y = origin.y + widget_alloc.height + 2
        for below_widget in getattr(widget, 'below_widgets', ()):
            if not below_widget.get_mapped():
                continue
            below_bottom = below_widget.translate_coordinates(
                widget, 0, below_widget.get_allocated_height()
            )
            if below_bottom is not None:
                below_y = max(below_y, origin.y + below_bottom[1] + 2)
        above_bottom = above_origin.y - 2
        y = below_y

        geom = None
        toplevel_window = widget.get_toplevel().get_window()
        if toplevel_window is not None:
            geom = toplevel_window.get_frame_extents()
        if geom is None:
            monitor = Gdk.Display.get_default().get_monitor_at_window(gdkwin)
            if monitor:
                geom = monitor.get_workarea()

        if geom is not None:
            x = max(geom.x, min(x, geom.x + geom.width - width))
            # Above, stay in the unit list: off the menus and any notice bar.
            list_top = _list_top(widget)
            top = geom.y if list_top is None else max(geom.y, list_top)
            room_below = geom.y + geom.height - below_y
            room_above = above_bottom - top
            min_height = min(height, self.MIN_HEIGHT)
            if height <= room_below:
                y = below_y
            elif height <= room_above:
                y = above_bottom - height
            elif max(room_below, room_above) >= min_height:
                # Fits neither side: shrink into the roomier one (the
                # matches scroll) rather than clamp it over the unit.
                if room_above > room_below:
                    height = room_above
                    y = top
                else:
                    height = room_below
                    y = below_y
            else:
                y = max(top, min(below_y, geom.y + geom.height - height))

        # GTK keeps a window that may show a scroll bar at least as tall as
        # the scroll bar, which leaves white below a short row: hide it when
        # all the rows fit, and keep it when the window is cut shorter.
        fits = height >= rows_height + shadow_border.top + shadow_border.bottom
        self.scrolled_window.set_policy(
            Gtk.PolicyType.NEVER, Gtk.PolicyType.EXTERNAL if fits else Gtk.PolicyType.AUTOMATIC
        )

        # logging.debug('TMWindow.update_geometry(%dx%d +%d+%d)' % (width, height, x, y))
        self.move(x, y)
        self.resize(width, height)
        self.scrolled_window.set_size_request(width, height)
        window = self.get_window()
        window.move_resize(0, 0, width, height)
        window.get_toplevel().move_resize(x, y, width, height)

    # EVENT HANDLERS #
    def _on_query_tooltip(self, treeview, x, y, keyboard_mode, tooltip):
        found, x, y, model, path, itr = treeview.get_tooltip_context(x, y, keyboard_mode)
        if not found:
            return False
        match_data, shortcut = model.get(itr, 0, 1)
        at_pos = None if keyboard_mode else treeview.get_path_at_pos(x, y)
        if at_pos and at_pos[1] is self.tvc_tm_source and match_data.get('tmsource'):
            # The label may be shortened.
            tooltip.set_text('\n'.join(filter(None, (match_data['tmsource'], shortcut))))
            treeview.set_tooltip_cell(tooltip, path, self.tvc_tm_source, None)
            return True
        if not shortcut:
            return False
        tooltip.set_text(shortcut)
        treeview.set_tooltip_row(tooltip, path)
        return True

    def _tm_source_data_func(self, column, cell_renderer, tree_model, iter, user_data):
        # The label may be as long as the rest of the row is tall.
        self.match_renderer.set_property('matchdata', tree_model.get_value(iter, 0))
        cell_renderer.max_length = max(
            renderer.get_preferred_height(self.treeview).natural_size
            for renderer in (self.perc_renderer, self.match_renderer)
        )

    def _percent_data_func(self, column, cell_renderer, tree_model, iter, user_data):
        match_data = tree_model.get_value(iter, 0)
        if match_data.get('quality', None) is not None:
            quality = int(match_data['quality'])
            cell_renderer.set_property('value', quality)
            cell_renderer.set_property('text', format_percent(quality / 100, decimals=0))
            return
        cell_renderer.set_property('value', 0)
        # l10n: This indicates a suggestion from machine translation. It is displayed instead of the match percentage.
        cell_renderer.set_property('text', _("?"))


class TMSourceColRenderer(Gtk.CellRenderer):
    """
    Renders the TM source for the row.
    """

    __gtype_name__ = "TMSourceColRenderer"
    __gproperties__ = {
        "matchdata": (
            GObject.TYPE_PYOBJECT,
            "The match data.",
            "The match data that this renderer is currently handling",
            GObject.ParamFlags.READWRITE,
        ),
    }

    YPAD = 2
    MIN_CHARS = 15
    """A name too long for its row is still shown this many characters long."""

    # INITIALIZERS #
    def __init__(self, view):
        super().__init__()

        self.view = view
        self.matchdata = None
        self.max_length = 0
        """The longest the label may be in pixels, or 0 for any length."""

    # INTERFACE METHODS #
    def do_get_size(self, widget, cell_area):
        if 'tmsource' not in self.matchdata:
            return 0, 0, 0, 0
        _layout, box = self._get_layout(widget)
        return 0, 0, box.width, box.height + self.YPAD * 2

    def do_get_property(self, pspec):
        return getattr(self, pspec.name)

    def do_set_property(self, pspec, value):
        setattr(self, pspec.name, value)

    def do_render(self, window, widget, _background_area, cell_area, _flags):
        if 'tmsource' not in self.matchdata:
            return
        layout, box = self._get_layout(widget)
        x = cell_area.x - box.x
        y = cell_area.y + self.YPAD - box.y
        Gtk.render_layout(widget.get_style_context(), window, x, y, layout)

    # METHODS #
    def _get_layout(self, widget):
        """The name's layout, turned on its side and shortened to fit, and
        where it lands relative to where it is drawn."""
        context = widget.create_pango_context()
        matrix = Pango.Matrix()
        matrix.xx = matrix.yy = 1.0
        rtl = widget.get_direction() == Gtk.TextDirection.RTL
        matrix.rotate(90 if rtl else 270)
        context.set_matrix(matrix)
        # As <small> markup would.
        font = context.get_font_description().copy()
        if font.get_size_is_absolute():
            font.set_absolute_size(font.get_size() / 1.2)
        else:
            font.set_size(int(font.get_size() / 1.2))

        layout = Pango.Layout(context)
        layout.set_font_description(font)
        # Each line is shortened on its own.
        layout.set_text(self.matchdata['tmsource'], -1)
        if self.max_length:
            char_width = context.get_metrics(font, None).get_approximate_char_width()
            length = (self.max_length - self.YPAD * 2) * Pango.SCALE
            layout.set_width(max(length, self.MIN_CHARS * char_width))
            layout.set_ellipsize(Pango.EllipsizeMode.END)

        # Lines are aligned in the set width: a right-to-left one starts past 0.
        logical = layout.get_pixel_extents()[1]
        box = Gdk.Rectangle()
        box.width, box.height = logical.height, logical.width
        if rtl:
            box.x, box.y = logical.y, -(logical.x + logical.width)
        else:
            box.x, box.y = -(logical.y + logical.height), logical.x
        return layout, box


class TMMatchRenderer(Gtk.CellRenderer):
    """
    Renders translation memory matches.

    This class was adapted from C{virtaal.views.widgets.storecellrenderer.StoreCellRenderer}.
    """

    __gtype_name__ = 'TMMatchRenderer'
    __gproperties__ = {
        "matchdata": (
            GObject.TYPE_PYOBJECT,
            "The match data.",
            "The match data that this renderer is currently handling",
            GObject.ParamFlags.READWRITE,
        ),
    }

    BOX_MARGIN = 3
    """The number of pixels between where the source box is drawn and where the
        text layout begins."""
    LINE_SEPARATION = 10
    """The number of pixels between source and target in a single row."""
    ROW_PADDING = 6
    """The number of pixels between rows."""

    # INITIALIZERS #
    def __init__(self, view):
        super().__init__()

        self.view = view
        self.layout = None
        self.matchdata = None

    # INTERFACE METHODS #
    def do_get_size(self, widget, cell_area):
        width = self.view.get_target_width() - self.BOX_MARGIN
        height = self._compute_cell_height(widget, width)
        height = min(height, 600)
        # print 'do_get_size() (w, h):', width, height

        x_offset = 0
        y_offset = self.ROW_PADDING / 2
        return x_offset, y_offset, width, height

    def do_get_property(self, pspec):
        return getattr(self, pspec.name)

    def do_set_property(self, pspec, value):
        setattr(self, pspec.name, value)

    def do_render(self, window, widget, _background_area, cell_area, _flags):
        x_offset = 0
        y_offset = self.BOX_MARGIN
        width = cell_area.width
        # Builds the layouts drawn below.
        self._compute_cell_height(widget, width)
        style_context = widget.get_style_context()

        x = cell_area.x + x_offset
        if not self.source_layout:
            # We do less for MT results
            target_y = cell_area.y
            # x + source_dx?
            Gtk.render_layout(style_context, window, x, target_y, self.target_layout)
            return

        source_height = self.source_layout.get_pixel_size()[1]
        source_y = cell_area.y + y_offset
        target_y = cell_area.y + y_offset + source_height + self.LINE_SEPARATION

        source_dx = target_dx = self.BOX_MARGIN

        style_context.save()
        style_context.add_class(Gtk.STYLE_CLASS_TROUGH)
        Gtk.render_background(
            style_context,
            window,
            x,
            source_y - self.BOX_MARGIN,
            width,
            source_height + (self.LINE_SEPARATION / 2),
        )
        Gtk.render_layout(style_context, window, x + source_dx, source_y, self.source_layout)
        Gtk.render_layout(style_context, window, x + target_dx, target_y, self.target_layout)
        style_context.restore()

    # METHODS #
    def _compute_cell_height(self, widget, width):
        srclang = self.view.controller.main_controller.lang_controller.source_lang.code
        tgtlang = self.view.controller.main_controller.lang_controller.target_lang.code

        self.target_layout = self._get_pango_layout(
            widget,
            self.matchdata['target'],
            width - (2 * self.BOX_MARGIN),
            rendering.get_target_font_description(),
        )
        self.target_layout.get_context().set_language(rendering.get_language(tgtlang))

        if (
            self.matchdata.get('quality', 0) == 0
            and self.matchdata['source'] == self.matchdata['query_str']
        ):
            # We do less for MT results
            self.source_layout = None
            height = self.target_layout.get_pixel_size()[1]
            return height + self.ROW_PADDING

        else:
            self.source_layout = self._get_pango_layout(
                widget,
                self.matchdata.get('shown_source', self.matchdata['source']),
                width - (2 * self.BOX_MARGIN),
                rendering.get_source_font_description(),
                self.matchdata.get('shown_query', self.matchdata['query_str']),
            )
            self.source_layout.get_context().set_language(rendering.get_language(srclang))

            height = self.source_layout.get_pixel_size()[1] + self.target_layout.get_pixel_size()[1]
            return height + self.LINE_SEPARATION + self.ROW_PADDING

    def _get_pango_layout(self, widget, text, width, font_description, diff_text=""):
        '''Gets the Pango layout used in the cell in a TreeView widget.'''
        # We can't use widget.get_pango_context() because we'll end up
        # overwriting the language and font settings if we don't have a
        # new one
        layout = Pango.Layout(widget.create_pango_context())
        layout.set_font_description(font_description)
        layout.set_wrap(Pango.WrapMode.WORD_CHAR)
        layout.set_width(width * Pango.SCALE)
        layout.set_height(SHOWN_HEIGHT * Pango.SCALE)
        layout.set_ellipsize(Pango.EllipsizeMode.END)
        # Matches hold one plural form only (#1392).
        shown, cut = _shown(text)
        text_markup = markup.markuptext(shown, diff_text=_shown(diff_text)[0])
        if cut:
            # Dimmed like a pilcrow: it isn't part of the text.
            text_markup += '<span foreground="%s">…</span>' % current_theme['subtle_fg']
        layout.set_markup(text_markup)
        # This makes no sense, but has the desired effect to align things correctly for
        # both LTR and RTL languages:
        if widget.get_direction() == Gtk.TextDirection.RTL:
            layout.set_alignment(Pango.Alignment.RIGHT)
        return layout
