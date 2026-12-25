#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""MainView's own dialogs, built for real. Only Gtk.Dialog.run(), which
blocks until a button is pressed, is replaced."""

from types import SimpleNamespace

import gi
import pytest

gi.require_version('Gtk', '3.0')
# After gi.require_version(), so GTK 3 is the version loaded.
from gi.repository import GLib, Gtk  # noqa: E402

from virtaal.common.platform import platform  # noqa: E402
from virtaal.views.mainview import EntryDialog, MainView  # noqa: E402


@pytest.fixture
def view(monkeypatch):
    view = MainView.__new__(MainView)
    view.main_window = Gtk.Window()
    view._top_window = view.main_window
    # show_*_dialog() hands focus back to the main window from an idle.
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: None)
    yield view
    for name in ('input_dialog', 'error_dialog', 'prompt_dialog', 'info_dialog', 'confirm_dialog'):
        if name in view.__dict__:
            view.__dict__[name].destroy()
    view.main_window.destroy()


def _button_labels(widget):
    # A set: Windows lays the buttons out in the alternative order.
    if isinstance(widget, Gtk.Button):
        return {widget.get_label()}
    if isinstance(widget, Gtk.Container):
        return {label for child in widget.get_children() for label in _button_labels(child)}
    return set()


def _press(monkeypatch, response, typed=None):
    """Make Gtk.Dialog.run() return C{response}, after typing C{typed}
    into an EntryDialog."""

    def run(dialog):
        if typed is not None:
            dialog.ent_input.set_text(typed)
        return response

    monkeypatch.setattr(Gtk.Dialog, 'run', run)


@pytest.mark.parametrize(
    'name, message_type',
    [
        ('error_dialog', Gtk.MessageType.ERROR),
        ('prompt_dialog', Gtk.MessageType.QUESTION),
        ('info_dialog', Gtk.MessageType.INFO),
        ('confirm_dialog', Gtk.MessageType.QUESTION),
    ],
)
def test_message_dialogs_are_modal_on_the_main_window(view, name, message_type):
    dialog = getattr(view, name)

    assert dialog.get_transient_for() is view.main_window
    assert dialog.get_modal()
    assert dialog.props.message_type == message_type
    assert getattr(view, name) is dialog


def test_error_dialog_has_an_ok_button_and_a_title(view):
    assert _button_labels(view.error_dialog) == {'_OK'}
    assert view.error_dialog.get_title() == 'Error'


def test_info_dialog_has_an_ok_button(view):
    assert _button_labels(view.info_dialog) == {'_OK'}


def test_prompt_dialog_buttons_name_their_actions_and_default_to_no(view, monkeypatch):
    _press(monkeypatch, Gtk.ResponseType.YES)

    assert view.show_prompt_dialog(message='Revert?', yes_label='_Revert')
    assert view.show_prompt_dialog(message='Import?', yes_label='_Import', no_label='_Skip')

    dialog = view.prompt_dialog
    assert _button_labels(dialog) == {'_Skip', '_Import'}
    assert dialog.get_widget_for_response(Gtk.ResponseType.NO).has_default()
    assert dialog.get_widget_for_response(Gtk.ResponseType.YES).get_label() == '_Import'


def test_prompt_dialog_offers_cancel_and_ok_by_default(view, monkeypatch):
    _press(monkeypatch, Gtk.ResponseType.NO)

    assert not view.show_prompt_dialog(message='Go on?')
    assert _button_labels(view.prompt_dialog) == {'_Cancel', '_OK'}


@pytest.mark.parametrize(
    'show, name, response, untitled',
    [
        ('show_prompt_dialog', 'prompt_dialog', Gtk.ResponseType.NO, ''),
        ('show_info_dialog', 'info_dialog', Gtk.ResponseType.OK, ''),
        ('show_error_dialog', 'error_dialog', Gtk.ResponseType.OK, 'Error'),
    ],
    ids=['prompt', 'info', 'error'],
)
def test_a_reused_dialog_drops_the_last_title(view, monkeypatch, show, name, response, untitled):
    # Revert to Saved's title stayed on the next "reload the file?" prompt (#4775).
    _press(monkeypatch, response)

    getattr(view, show)(title='Revert to Saved', message='Revert?')
    assert getattr(view, name).get_title() == 'Revert to Saved'
    getattr(view, show)(message='Reload the file?')

    assert getattr(view, name).get_title() == untitled


def _button_order(dialog):
    row = dialog.get_widget_for_response(Gtk.ResponseType.CANCEL).get_parent()
    labels = [button.get_label() for button in row.get_children()]
    # Windows lays the buttons out in the alternative order.
    return sorted(labels) if platform.is_windows else labels


def test_confirm_dialog_puts_cancel_before_save_and_defaults_to_save(view):
    dialog = view.confirm_dialog
    save = dialog.get_widget_for_response(Gtk.ResponseType.YES)

    expected = ['_Don’t Save', '_Cancel', '_Save']
    assert _button_order(dialog) == (sorted(expected) if platform.is_windows else expected)
    assert dialog.get_widget_for_response(Gtk.ResponseType.NO).get_label() == '_Don’t Save'
    assert dialog.get_widget_for_response(Gtk.ResponseType.CANCEL).get_label() == '_Cancel'
    assert save.has_default()
    # show_save_confirm_dialog() focuses this button.
    assert dialog._MainView__save_button is save


def test_the_save_confirm_dialog_names_the_file(view, monkeypatch):
    shown = []

    def run(dialog):
        shown.append((dialog.props.text, dialog.props.secondary_text))
        return Gtk.ResponseType.CANCEL

    monkeypatch.setattr(Gtk.Dialog, 'run', run)
    view.controller = SimpleNamespace(get_store_filename=lambda: '/tmp/af.po')

    view.show_save_confirm_dialog()

    assert shown == [('Save changes to “af.po”?', 'If you don’t save, your changes will be lost.')]


@pytest.mark.parametrize(
    'response, expected',
    [
        (Gtk.ResponseType.YES, 'save'),
        (Gtk.ResponseType.NO, 'discard'),
        (Gtk.ResponseType.CANCEL, 'cancel'),
        (Gtk.ResponseType.DELETE_EVENT, 'cancel'),
    ],
)
def test_show_save_confirm_dialog_runs_the_real_dialog(view, monkeypatch, response, expected):
    _press(monkeypatch, response)
    view.controller = SimpleNamespace(get_store_filename=lambda: '/tmp/af.po')

    assert view.show_save_confirm_dialog() == expected
    assert not view.confirm_dialog.get_visible()
    assert view._top_window is view.main_window


def test_input_dialog_is_an_entry_dialog_on_the_main_window(view):
    dialog = view.input_dialog

    assert isinstance(dialog, EntryDialog)
    assert dialog.get_transient_for() is view.main_window
    assert _button_labels(dialog) == {'_Cancel', '_OK'}
    assert dialog.get_widget_for_response(Gtk.ResponseType.OK).has_default()
    # Enter in the entry presses OK.
    assert dialog.ent_input.get_activates_default()


def test_show_input_dialog_returns_the_text_on_ok(view, monkeypatch):
    _press(monkeypatch, Gtk.ResponseType.OK, typed='Some text')

    assert view.show_input_dialog(title='Rename', message='<b>New name</b>') == 'Some text'
    dialog = view.input_dialog
    assert dialog.ok_button.get_label() == '_OK'
    assert dialog.get_title() == 'Rename'
    assert dialog.lbl_message.get_text() == 'New name'
    assert not dialog.get_visible()
    assert view._top_window is view.main_window


def test_show_input_dialog_labels_its_button(view, monkeypatch):
    _press(monkeypatch, Gtk.ResponseType.OK, typed='3')

    assert view.show_input_dialog(message='Plurals', ok_label='_Use') == '3'
    assert view.input_dialog.ok_button.get_label() == '_Use'


@pytest.mark.parametrize('response', [Gtk.ResponseType.CANCEL, Gtk.ResponseType.DELETE_EVENT])
def test_show_input_dialog_returns_none_unless_ok(view, monkeypatch, response):
    _press(monkeypatch, response, typed='Some text')

    assert view.show_input_dialog(title='Rename', message='New name') is None
    assert view._top_window is view.main_window


def test_entry_dialog_clears_the_last_input_unless_asked_to_keep_it(view, monkeypatch):
    dialog = view.input_dialog
    _press(monkeypatch, Gtk.ResponseType.OK)
    dialog.ent_input.set_text('old')

    assert dialog.run(keepInput=True) == (Gtk.ResponseType.OK, 'old')
    assert dialog.run() == (Gtk.ResponseType.OK, '')


def test_entry_dialog_keeps_its_title_and_message_when_given_none(view, monkeypatch):
    dialog = view.input_dialog
    dialog.set_title('Kept title')
    dialog.set_message('Kept message')
    _press(monkeypatch, Gtk.ResponseType.CANCEL)

    dialog.run()

    assert dialog.get_title() == 'Kept title'
    assert dialog.lbl_message.get_text() == 'Kept message'
