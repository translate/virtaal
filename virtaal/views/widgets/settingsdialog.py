#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""A dialog editing a backend's few text settings, such as an API key
or a server's host, port and token (#1519, #1647)."""

from collections import namedtuple

from gi.repository import GLib, Gtk

TEXT, SECRET, PORT = 'text', 'secret', 'port'

Field = namedtuple(
    'Field', 'key label kind required show choices', defaults=(TEXT, False, None, None)
)
"""One setting: its config key, its label (with a mnemonic), its kind
and whether it may be empty. A PORT is always required. A SECRET's show
labels the check box that shows it. A TEXT's choices, (value, label)
pairs, fill a drop-down list that still takes any typed value."""


def api_key_field():
    """The API key setting machine translation services share: empty
    turns the service off."""
    return Field(
        'api_key',
        # l10n: The key a machine translation service gives each user
        _('API _key:'),
        SECRET,
        # l10n: Shows the API key's characters instead of dots
        show=_('Sho_w key'),
    )


def valid(field, text):
    """Whether text (stripped) is a usable value for field."""
    if field.kind == PORT:
        return (
            text.isascii()
            and text.isdigit()
            and not text.startswith('0')
            and len(text) <= 5
            and int(text) <= 65535
        )
    return bool(text) or not field.required


class SettingsDialog:
    """Save is only sensitive while every field is valid."""

    def __init__(self, parent, title, fields, values):
        self.fields = tuple(fields)
        self.dialog = Gtk.Dialog(title=title, modal=True)
        if isinstance(parent, Gtk.Widget):
            self.dialog.set_transient_for(parent.get_toplevel())
        self.dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        self.btn_ok = self.dialog.add_button(_("_Save"), Gtk.ResponseType.OK)
        self.dialog.set_default_response(Gtk.ResponseType.OK)

        grid = Gtk.Grid(row_spacing=6, column_spacing=12, border_width=12)
        self.entries = {}
        self._choices = {}
        row = 0
        for field in self.fields:
            label = Gtk.Label(label=field.label, use_underline=True, xalign=0)
            text = str(values.get(field.key, ''))
            if field.choices:
                widget = Gtk.ComboBoxText.new_with_entry()
                # A list below the combo, not one laid over it from its top.
                widget.set_wrap_width(1)
                for i, (value, choice) in enumerate(field.choices):
                    widget.append_text(choice)
                    if value == text.strip():
                        widget.set_active(i)
                        text = choice
                entry = widget.get_child()
                self._choices[field.key] = {choice: value for value, choice in field.choices}
            else:
                widget = entry = Gtk.Entry()
            entry.set_text(text)
            entry.set_activates_default(True)
            widget.set_hexpand(True)
            entry.set_width_chars(6 if field.kind == PORT else 30)
            if field.kind == PORT:
                entry.set_input_purpose(Gtk.InputPurpose.DIGITS)
            entry.connect('changed', lambda _entry: self._update_ok())
            label.set_mnemonic_widget(widget)
            grid.attach(label, 0, row, 1, 1)
            grid.attach(widget, 1, row, 1, 1)
            self.entries[field.key] = entry
            row += 1
            if field.kind == SECRET:
                # Hidden from onlookers; shown to check a pasted value.
                entry.set_visibility(False)
                entry.set_input_purpose(Gtk.InputPurpose.PASSWORD)
                show = Gtk.CheckButton.new_with_mnemonic(field.show)
                show.connect('toggled', lambda btn, e=entry: e.set_visibility(btn.get_active()))
                grid.attach(show, 1, row, 1, 1)
                row += 1
        self.dialog.get_content_area().add(grid)
        grid.show_all()
        self._update_ok()

    def get_values(self):
        """The fields' stripped text, or the value of the choice it
        labels, by config key."""
        values = {}
        for key, entry in self.entries.items():
            text = entry.get_text().strip()
            values[key] = self._choices.get(key, {}).get(text, text)
        return values

    def is_valid(self):
        values = self.get_values()
        return all(valid(field, values[field.key]) for field in self.fields)

    def _update_ok(self):
        self.btn_ok.set_sensitive(self.is_valid())

    def run(self):
        """@returns: The new values by config key, or C{None} if cancelled."""
        self.dialog.show()
        self.dialog.present()
        transient_for = self.dialog.get_transient_for()
        response = self.dialog.run()
        values = self.get_values() if self.is_valid() else None
        self.dialog.destroy()
        if transient_for is not None:
            GLib.idle_add(transient_for.present)
        if response == Gtk.ResponseType.OK:
            return values
        return None
