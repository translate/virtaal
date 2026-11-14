#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import pytest
from gi.repository import Gtk

from virtaal.views.widgets import settingsdialog
from virtaal.views.widgets.settingsdialog import (
    PORT,
    SECRET,
    Field,
    SettingsDialog,
    api_key_field,
    valid,
)

# Each test's dialogs and windows are destroyed when it ends.
pytestmark = pytest.mark.usefixtures('destroy_new_windows')

_SERVER = (Field('host', '_Host:', required=True), Field('port', '_Port:', PORT))


@pytest.mark.parametrize(
    'text, ok',
    [('1', True), ('65535', True), ('0', False), ('65536', False), ('', False), ('8o', False)]
    + [('-1', False), ('٣', False), ('9' * 5000, False)]
    + [('01', False), ('080', False), ('00080', False), ('8080', True)],
)
def test_a_port_is_a_number_from_1_to_65535(text, ok):
    assert valid(Field('port', '', PORT), text) is ok


def test_an_empty_api_key_is_valid():
    # It turns the service off.
    assert valid(api_key_field(), '')


def test_save_is_only_sensitive_while_every_field_is_valid():
    dialog = SettingsDialog(None, 'Server', _SERVER, {'host': 'localhost', 'port': '55555'})
    assert dialog.btn_ok.get_label() == '_Save'
    assert dialog.btn_ok.get_sensitive()

    dialog.entries['port'].set_text('99999')
    assert not dialog.btn_ok.get_sensitive()

    dialog.entries['port'].set_text('8080')
    dialog.entries['host'].set_text('  ')
    assert not dialog.btn_ok.get_sensitive()


def test_values_are_stripped():
    dialog = SettingsDialog(None, 'Server', _SERVER, {'host': ' tm.example.org ', 'port': 8080})

    assert dialog.get_values() == {'host': 'tm.example.org', 'port': '8080'}


_REGION = Field('region', '_Region:', choices=(('', '(Global)'), ('eastus', 'eastus')))


def test_a_field_with_choices_is_an_editable_list():
    dialog = SettingsDialog(None, 'Server', (*_SERVER, _REGION), {})
    combo = dialog.entries['region'].get_ancestor(Gtk.ComboBoxText)

    assert combo.get_has_entry()
    assert combo.get_wrap_width() == 1
    assert [row[0] for row in combo.get_model()] == ['(Global)', 'eastus']
    for key in ('host', 'port'):
        assert dialog.entries[key].get_ancestor(Gtk.ComboBox) is None


@pytest.mark.parametrize(
    'stored, shown, active, saved',
    [
        ('', '(Global)', 0, ''),
        ('eastus', 'eastus', 1, 'eastus'),
        (' eastus ', 'eastus', 1, 'eastus'),
    ]
    + [('westeurope', 'westeurope', -1, 'westeurope'), ('(Global)', '(Global)', -1, '')],
)
def test_a_stored_value_shows_as_its_choice_or_as_typed(stored, shown, active, saved):
    dialog = SettingsDialog(None, 'Server', (_REGION,), {'region': stored})
    combo = dialog.entries['region'].get_ancestor(Gtk.ComboBoxText)

    assert dialog.entries['region'].get_text() == shown
    assert combo.get_active() == active
    assert dialog.get_values() == {'region': saved}


@pytest.mark.parametrize(
    'typed, value',
    [('(Global)', ''), (' (Global) ', ''), ('eastus', 'eastus'), (' my-region', 'my-region')],
)
def test_a_choice_saves_its_value_and_anything_typed_is_kept(typed, value):
    dialog = SettingsDialog(None, 'Server', (_REGION,), {'region': 'eastus'})

    dialog.entries['region'].set_text(typed)

    assert dialog.get_values() == {'region': value}
    assert dialog.btn_ok.get_sensitive()


def test_picking_a_choice_saves_its_value():
    dialog = SettingsDialog(None, 'Server', (_REGION,), {'region': 'eastus'})

    dialog.entries['region'].get_ancestor(Gtk.ComboBoxText).set_active(0)

    assert dialog.entries['region'].get_text() == '(Global)'
    assert dialog.get_values() == {'region': ''}


def test_a_list_takes_its_labels_mnemonic_and_enter_presses_ok():
    dialog = SettingsDialog(None, 'Server', (*_SERVER, _REGION), {})
    entry = dialog.entries['region']
    grid = entry.get_ancestor(Gtk.Grid)

    grid.get_child_at(0, 2).get_mnemonic_widget().mnemonic_activate(False)

    assert entry.is_focus()
    assert entry.get_activates_default()


def _show_button(dialog, key):
    grid = dialog.entries[key].get_parent()
    row = grid.child_get_property(dialog.entries[key], 'top-attach')
    return grid.get_child_at(1, row + 1)


def test_a_secret_is_hidden_until_shown():
    dialog = SettingsDialog(None, 'Google', (api_key_field(),), {'api_key': 'k'})
    entry = dialog.entries['api_key']
    show = _show_button(dialog, 'api_key')
    assert api_key_field().kind == SECRET
    assert isinstance(show, Gtk.CheckButton)

    assert not entry.get_visibility()
    show.set_active(True)
    assert entry.get_visibility()


def test_each_secret_has_its_own_show_label():
    fields = (api_key_field(), Field('token', '_Token:', SECRET, show='Sho_w token'))
    dialog = SettingsDialog(None, 'Server', fields, {})

    assert _show_button(dialog, 'api_key').get_label() == 'Sho_w key'
    assert _show_button(dialog, 'token').get_label() == 'Sho_w token'
    _show_button(dialog, 'token').set_active(True)
    assert dialog.entries['token'].get_visibility()
    assert not dialog.entries['api_key'].get_visibility()


@pytest.mark.parametrize(
    'response, expected',
    [(Gtk.ResponseType.OK, {'api_key': 'new'}), (Gtk.ResponseType.CANCEL, None)],
)
def test_run_returns_the_values_only_on_ok(monkeypatch, response, expected):
    dialog = SettingsDialog(None, 'Google', (api_key_field(),), {})
    dialog.entries['api_key'].set_text('new')
    monkeypatch.setattr(dialog.dialog, 'present', lambda: None)
    monkeypatch.setattr(dialog.dialog, 'show', lambda: None)
    monkeypatch.setattr(dialog.dialog, 'run', lambda: response)

    assert dialog.run() == expected


@pytest.mark.parametrize(
    'response', [Gtk.ResponseType.OK, Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT]
)
def test_run_gives_focus_back_to_the_parents_window(monkeypatch, response):
    # The parent is a widget in the TM sources dialog; Esc is DELETE_EVENT.
    monkeypatch.setattr(settingsdialog.GLib, 'idle_add', lambda func, *args: func(*args))
    window = Gtk.Window()
    child = Gtk.Box()
    window.add(child)
    dialog = SettingsDialog(child, 'Google', (api_key_field(),), {})
    calls = []
    monkeypatch.setattr(window, 'present', lambda: calls.append('parent'))
    monkeypatch.setattr(dialog.dialog, 'present', lambda: None)
    monkeypatch.setattr(dialog.dialog, 'show', lambda: None)
    monkeypatch.setattr(dialog.dialog, 'run', lambda: response)

    try:
        assert dialog.dialog.get_transient_for() is window
        dialog.run()

        assert calls == ['parent']
    finally:
        window.destroy()
