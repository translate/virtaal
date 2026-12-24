#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""The Local Translation Memory dialog, against a real TM server."""

import datetime
import os
import socket
import time
from types import SimpleNamespace

import pytest
from babel.dates import format_date
from gi.repository import GObject, Gtk
from translate.storage import tmx

from virtaal.common import pan_app
from virtaal.plugins.tm import localtmdialog
from virtaal.plugins.tm.localtmdialog import (
    COL_EXISTS,
    COL_KIND,
    COL_NAME,
    COL_PAIR,
    COL_TOOLTIP,
    COL_UNITS,
    COL_UPDATED,
    RESPONSE_EXPORT_ALL,
    RESPONSE_EXPORT_SELECTED,
    RESPONSE_REMOVE,
    RESPONSE_SHOW_IN_FOLDER,
    LocalTMDialog,
    export_name,
)
from virtaal.plugins.tm.models import localtm
from virtaal.support import tmclient, tmdb


class _MainView:
    def __init__(self):
        self.main_window = Gtk.Window()
        self.notices = []
        self.errors = []
        self.error_parents = []

    def show_info_notice(self, text):
        self.notices.append(text)

    def show_error_dialog(self, title='', message='', markup='', parent=None):
        self.errors.append(message)
        self.error_parents.append(parent)


@pytest.fixture
def tm(tmp_path, monkeypatch):
    """(app, model, pump): a real server, a local TM model talking to
    it, and pump() to complete every request the model queued."""
    from virtaal.support import test_tmserver

    app, port = test_tmserver._start_server(tmp_path / 'tm.db')
    model = localtm.TMModel.__new__(localtm.TMModel)
    GObject.GObject.__init__(model)
    model.source_lang = 'en'
    model.target_lang = 'af'
    model.cache = {}
    model.controller = SimpleNamespace(
        main_controller=SimpleNamespace(view=_MainView()), changed=[]
    )
    model.controller.local_tm_changed = lambda: model.controller.changed.append(True)
    model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % port, test_tmserver.TOKEN)
    requests = []
    monkeypatch.setattr(model.tmclient, 'add', lambda request: requests.append(request) or True)
    monkeypatch.setattr(localtmdialog.GLib, 'idle_add', lambda func, *args: func(*args))

    def pump():
        while requests:
            request = requests.pop(0)
            try:
                request.curl.perform()
            except Exception as e:
                request.emit('http-failed', str(e))
                continue
            request.handle_result()

    yield app, model, pump
    while test_tmserver._servers:
        test_tmserver._servers.pop().stop()


def _seed(app, tmp_path):
    """The legacy store, a saved file still there, an imported file
    that is gone, and a bundle's file; returns the saved file's path."""
    app.tmdb.add_dict({'source': 'dog', 'target': 'hond', 'context': ''}, 'en', 'af')
    saved = tmp_path / 'af.po'
    saved.write_text('')
    app.tmdb.sync_store(
        str(saved),
        [{'source': 'cat', 'target': 'kat'}, {'source': 'cow', 'target': 'koei'}],
        'en',
        'af',
    )
    app.tmdb.sync_store(
        '/gone/memory.tmx',
        [{'source': 'cat', 'target': 'kat'}, {'source': 'Open', 'target': 'Öffnen'}],
        'en',
        'de',
        kind=tmdb.STORE_IMPORTED,
    )
    app.tmdb.sync_store(
        '/gone/project.zip', [{'source': 'fish', 'target': 'vis'}], 'en', 'af', member='doc.po'
    )
    return str(saved)


def _rows(dialog):
    return [
        (row[COL_NAME], row[COL_EXISTS], row[COL_PAIR], row[COL_UNITS], row[COL_KIND])
        for row in dialog.liststore
    ]


def _open(model, pump):
    dialog = LocalTMDialog(model)
    dialog.show()
    pump()
    return dialog


def _select(dialog, *names):
    """Select the rows named C{names}, and only them."""
    selection = dialog.treeview.get_selection()
    selection.unselect_all()
    for name in names:
        for row in dialog.liststore:
            if row[COL_NAME] == name:
                selection.select_iter(row.iter)
                break
        else:
            raise AssertionError(name)


def _notice(dialog):
    """(type, text, whether Show in Folder shows) of the window's notice,
    or None."""
    if not dialog.infobar.get_visible():
        return None
    return (
        dialog.infobar.get_message_type(),
        dialog.notice.get_text(),
        dialog.btn_show_in_folder.get_visible(),
    )


def _store(**fields):
    return {'path': '', 'member': '', 'kind': tmdb.STORE_SAVED, **fields}


def test_store_name_labels_the_legacy_store():
    assert (
        localtmdialog.store_name(_store(id=tmdb.LEGACY_STORE_ID, kind=tmdb.STORE_LEGACY))
        == 'Earlier translations (file not recorded)'
    )


@pytest.mark.parametrize('kind', [tmdb.STORE_SAVED, tmdb.STORE_IMPORTED])
def test_store_name_never_calls_another_store_the_legacy_one(kind):
    assert localtmdialog.store_name(_store(id=7, kind=kind)) == ''
    assert localtmdialog.store_name(_store(id=7, kind=kind, path='/x/af.po')) == 'af.po'
    assert (
        localtmdialog.store_name(_store(id=7, kind=kind, path='/x/p.zip', member='doc.po'))
        == 'p.zip:doc.po'
    )


@pytest.mark.parametrize(
    'lang, expected', [('en', 'Nov 10, 2026'), ('de', '10.11.2026'), ('fa', '۱۰ نوامبر ۲۰۲۶')]
)
def test_dates_are_written_as_the_ui_language_writes_them(monkeypatch, lang, expected):
    monkeypatch.setattr(pan_app, 'ui_language', lang)
    noon = time.mktime((2026, 11, 10, 12, 0, 0, 0, 0, -1))

    assert localtmdialog._date(noon) == expected
    assert localtmdialog._date(0) == ''


def test_a_language_pair_shows_by_the_languages_names(monkeypatch):
    monkeypatch.setattr(pan_app, 'ui_language', 'en')

    assert localtmdialog._pair_name({'source_lang': 'en', 'target_lang': 'af'}) == (
        'English → Afrikaans'
    )
    assert localtmdialog._pair_name({'source_lang': 'en', 'target_lang': 'qaa'}) == (
        'English → qaa'
    )


def test_the_list_sorts_by_codes_and_times_not_by_what_it_shows(tm, tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app, 'ui_language', 'en')
    app, model, pump = tm
    app.tmdb.sync_store(str(tmp_path / 'fr.po'), [{'source': 'a', 'target': 'b'}], 'en', 'fr')
    app.tmdb.sync_store(str(tmp_path / 'de.po'), [{'source': 'a', 'target': 'b'}], 'en', 'de')
    dialog = _open(model, pump)
    try:
        columns = {col.get_title(): col for col in dialog.treeview.get_columns()}
        assert columns['Languages'].get_sort_column_id() == localtmdialog.COL_PAIR_CODES
        assert columns['Last updated'].get_sort_column_id() == localtmdialog.COL_TIME
        dialog.liststore.set_sort_column_id(localtmdialog.COL_PAIR_CODES, Gtk.SortType.ASCENDING)
        # German (de) before French (fr), though French sorts first by name.
        assert [row[COL_PAIR] for row in dialog.liststore] == [
            'English → German',
            'English → French',
        ]
    finally:
        dialog.dialog.destroy()


def test_the_window_links_to_microsofts_ui_strings_glossaries(tm):
    _app, model, pump = tm
    dialog = _open(model, pump)
    try:
        link = dialog.glossary_link
        assert link.get_label() == "Get Microsoft's UI strings glossaries"
        assert link.get_uri() == 'https://my.visualstudio.com/downloads?pid=6822'
        assert link.get_parent() is dialog.dialog.get_content_area()
        assert link.get_visible()
    finally:
        dialog.dialog.destroy()


def test_the_list_shows_each_file_per_language_pair(tm, tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app, 'ui_language', 'en')
    app, model, pump = tm
    # Either side of midnight.
    days = {format_date(datetime.date.today(), 'medium', locale='en')}
    saved = _seed(app, tmp_path)
    days.add(format_date(datetime.date.today(), 'medium', locale='en'))

    dialog = _open(model, pump)

    assert dialog.dialog.get_title() == 'Local Translation Memory'
    assert _rows(dialog) == [
        ('Earlier translations (file not recorded)', True, 'English → Afrikaans', 1, ''),
        ('af.po', True, 'English → Afrikaans', 2, 'Saved'),
        ('memory.tmx (file not found)', False, 'English → German', 2, 'Imported'),
        ('project.zip:doc.po (file not found)', False, 'English → Afrikaans', 1, 'Saved'),
    ]
    assert [row[COL_TOOLTIP] for row in dialog.liststore] == [
        '',
        saved,
        '/gone/memory.tmx',
        '/gone/project.zip',
    ]
    assert {row[COL_UPDATED] for row in dialog.liststore} <= days
    assert [col.get_title() for col in dialog.treeview.get_columns()] == [
        'File',
        'Languages',
        'Translations',
        'Last updated',
        'Type',
    ]
    dialog.dialog.destroy()


def test_remove_and_export_need_a_selection_and_a_row(tm, tmp_path):
    app, model, pump = tm

    dialog = _open(model, pump)
    assert not dialog.btn_remove.get_sensitive()
    assert not dialog.btn_export_all.get_sensitive()
    assert not dialog.btn_export_selected.get_sensitive()
    assert _notice(dialog) is None

    _seed(app, tmp_path)
    dialog.refresh()
    pump()
    assert dialog.btn_export_all.get_sensitive()
    assert not dialog.btn_export_selected.get_sensitive()
    _select(dialog, 'af.po')
    assert dialog.btn_remove.get_sensitive()
    assert dialog.btn_export_selected.get_sensitive()
    assert [
        dialog.dialog.get_widget_for_response(response).get_label()
        for response in (RESPONSE_REMOVE, RESPONSE_EXPORT_ALL, RESPONSE_EXPORT_SELECTED)
    ] == ['_Remove', 'Export _All…', 'Export _Selected…']
    dialog.dialog.destroy()


def test_remove_after_confirming_removes_the_file_and_refreshes(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    # Another file of the same pair also has af.po's cat -> kat.
    app.tmdb.sync_store('/a/other.po', [{'source': 'cat', 'target': 'kat'}], 'en', 'af')
    dialog = _open(model, pump)
    asked = []
    monkeypatch.setattr(
        dialog, 'confirm_remove', lambda rows: asked.append([p['units'] for _s, p in rows]) or True
    )
    _select(dialog, 'af.po')

    dialog.dialog.response(RESPONSE_REMOVE)
    pump()

    assert asked == [[2]]
    assert [row[COL_NAME] for row in dialog.liststore] == [
        'Earlier translations (file not recorded)',
        'memory.tmx (file not found)',
        'project.zip:doc.po (file not found)',
        'other.po (file not found)',
    ]
    assert app.tmdb.translate_unit('cow', 'en', 'af') == []
    # other.po's stays.
    assert app.tmdb.translate_unit('cat', 'en', 'af')[0]['target'] == 'kat'
    dialog.dialog.destroy()


def test_remove_looks_the_open_unit_up_again_once(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(dialog, 'confirm_remove', lambda rows: True)
    _select(dialog, 'af.po', 'project.zip:doc.po (file not found)')

    dialog.dialog.response(RESPONSE_REMOVE)
    assert model.controller.changed == []
    pump()

    # Its suggestions may have come from a removed file.
    assert model.controller.changed == [True]
    dialog.dialog.destroy()


def test_a_failed_remove_leaves_the_suggestions_alone(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(dialog, 'confirm_remove', lambda rows: True)
    _select(dialog, 'af.po')
    app.tmdb.forget_store(os.path.join(str(tmp_path), 'af.po'), 'en', 'af')

    dialog.dialog.response(RESPONSE_REMOVE)
    pump()

    assert model.controller.changed == []
    dialog.dialog.destroy()


def test_remove_the_legacy_store(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(dialog, 'confirm_remove', lambda rows: True)
    _select(dialog, 'Earlier translations (file not recorded)')

    dialog.dialog.response(RESPONSE_REMOVE)
    pump()

    assert app.tmdb.translate_unit('dog', 'en', 'af') == []
    assert len(dialog.liststore) == 3
    dialog.dialog.destroy()


def test_remove_declined_changes_nothing(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(dialog, 'confirm_remove', lambda rows: False)
    _select(dialog, 'af.po')

    dialog.dialog.response(RESPONSE_REMOVE)
    pump()

    assert len(dialog.liststore) == 4
    assert app.tmdb.translate_unit('cow', 'en', 'af')[0]['target'] == 'koei'
    dialog.dialog.destroy()


def test_confirm_remove_takes_the_focus_and_gives_it_back(tm, monkeypatch):
    _app, model, _pump = tm
    dialog = LocalTMDialog(model)
    shown = []
    presented = []
    monkeypatch.setattr(Gtk.MessageDialog, 'present', lambda d: presented.append(d))
    monkeypatch.setattr(
        Gtk.MessageDialog,
        'run',
        lambda d: shown.append((d.get_visible(), presented == [d])) or Gtk.ResponseType.ACCEPT,
    )
    idle = []
    monkeypatch.setattr('gi.repository.GLib.idle_add', lambda func, *args: idle.append(func))

    dialog.confirm_remove(
        [({'path': '/a/af.po', 'member': '', 'kind': tmdb.STORE_SAVED}, {'units': 1})]
    )

    assert shown == [(True, True)]
    assert idle == [dialog.dialog.present]
    dialog.dialog.destroy()


@pytest.mark.parametrize('answer, wanted', [(Gtk.ResponseType.ACCEPT, True), (-4, False)])
def test_confirm_remove_asks_with_the_count_and_the_file(tm, monkeypatch, answer, wanted):
    _app, model, _pump = tm
    dialog = LocalTMDialog(model)
    asked = []

    def run(message_dialog):
        asked.append(
            (message_dialog.get_property('text'), message_dialog.get_property('secondary-text'))
        )
        return answer

    monkeypatch.setattr(Gtk.MessageDialog, 'run', run)
    store = {'path': '/a/af.po', 'member': '', 'kind': tmdb.STORE_SAVED}

    assert dialog.confirm_remove([(store, {'units': 1})]) is wanted
    dialog.confirm_remove([(store, {'units': 3})])
    # Several files: one question, their translations counted together.
    dialog.confirm_remove([(store, {'units': 1}), ({'path': '', 'member': ''}, {'units': 1})])

    assert asked == [
        (
            "Remove 1 translation from 'af.po'?",
            'Translations another file also added stay in the translation memory.',
        ),
        (
            "Remove 3 translations from 'af.po'?",
            'Translations another file also added stay in the translation memory.',
        ),
        (
            'Remove 2 translations from the selected files?',
            'Translations another file also added stay in the translation memory.',
        ),
    ]
    dialog.dialog.destroy()


def test_a_failed_remove_shows_an_error(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(dialog, 'confirm_remove', lambda rows: True)
    _select(dialog, 'af.po')
    app.tmdb.forget_store(os.path.join(str(tmp_path), 'af.po'), 'en', 'af')

    dialog.dialog.response(RESPONSE_REMOVE)
    pump()

    # In the window, not behind it.
    assert _notice(dialog) == (
        Gtk.MessageType.ERROR,
        "Couldn't remove 'af.po' from the translation memory.",
        False,
    )
    assert model.controller.main_controller.view.errors == []
    dialog.dialog.destroy()


@pytest.mark.parametrize('outcome', ['removed', 'failed'])
def test_remove_waits_for_the_removal_under_way(tm, tmp_path, monkeypatch, outcome):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    asked = []
    monkeypatch.setattr(dialog, 'confirm_remove', lambda rows: asked.append(1) or True)
    calls = []
    monkeypatch.setattr(model, 'remove_store', lambda *args: calls.append(args))
    _select(dialog, 'af.po')

    dialog.dialog.response(RESPONSE_REMOVE)
    assert not dialog.btn_remove.get_sensitive()
    dialog.dialog.response(RESPONSE_REMOVE)
    assert (len(asked), len(calls)) == (1, 1)

    on_done, on_error = calls[0][-2:]
    if outcome == 'removed':
        on_done(2)
    else:
        on_error()
    pump()

    assert dialog.btn_remove.get_sensitive() is (outcome == 'failed')
    dialog.dialog.destroy()


def test_remove_takes_out_every_selected_file(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    asked = []
    monkeypatch.setattr(
        dialog, 'confirm_remove', lambda rows: asked.append([p['units'] for _s, p in rows]) or True
    )
    _select(dialog, 'af.po', 'project.zip:doc.po (file not found)')

    dialog.dialog.response(RESPONSE_REMOVE)
    pump()

    # One question for both.
    assert asked == [[2, 1]]
    assert [row[COL_NAME] for row in dialog.liststore] == [
        'Earlier translations (file not recorded)',
        'memory.tmx (file not found)',
    ]
    assert app.tmdb.translate_unit('cow', 'en', 'af') == []
    assert app.tmdb.translate_unit('fish', 'en', 'af') == []
    assert app.tmdb.translate_unit('dog', 'en', 'af')[0]['target'] == 'hond'
    assert _notice(dialog) is None
    dialog.dialog.destroy()


def test_remove_of_several_files_names_each_that_failed(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(dialog, 'confirm_remove', lambda rows: True)
    _select(dialog, 'af.po', 'project.zip:doc.po (file not found)')
    app.tmdb.forget_store(os.path.join(str(tmp_path), 'af.po'), 'en', 'af')

    dialog.dialog.response(RESPONSE_REMOVE)
    pump()

    assert _notice(dialog) == (
        Gtk.MessageType.ERROR,
        "Couldn't remove 'af.po' from the translation memory.",
        False,
    )
    assert app.tmdb.translate_unit('fish', 'en', 'af') == []
    assert dialog.btn_remove.get_sensitive() is False
    dialog.dialog.destroy()


def test_several_files_can_be_selected_and_a_click_below_them_clears_it(tm, tmp_path):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    while Gtk.events_pending():
        Gtk.main_iteration()
    selection = dialog.treeview.get_selection()
    assert selection.get_mode() == Gtk.SelectionMode.MULTIPLE
    _select(dialog, 'af.po', 'memory.tmx (file not found)')
    assert len(dialog.selected()) == 2
    assert dialog.btn_remove.get_sensitive() and dialog.btn_export_selected.get_sensitive()

    def click(y):
        event = SimpleNamespace(button=1, x=10.0, y=float(y))
        return dialog._on_treeview_button_press(dialog.treeview, event)

    first = dialog.treeview.get_background_area(Gtk.TreePath(0), None)
    assert click(first.y + first.height // 2) is False
    assert len(dialog.selected()) == 2
    last = dialog.treeview.get_background_area(Gtk.TreePath(len(dialog.liststore) - 1), None)
    assert last.y + last.height + 5 < dialog.treeview.get_allocated_height() - 30
    click(last.y + last.height + 5)

    assert dialog.selected() == []
    assert not dialog.btn_remove.get_sensitive()
    assert not dialog.btn_export_selected.get_sensitive()
    dialog.dialog.destroy()


def _export(dialog, pump, monkeypatch, filename, selected_only):
    """Export All… or Export Selected… to C{filename}; returns the names
    offered."""
    chosen = []

    def choose(default_name):
        chosen.append(default_name)
        return filename

    monkeypatch.setattr(dialog, 'choose_export_file', choose)
    dialog.dialog.response(RESPONSE_EXPORT_SELECTED if selected_only else RESPONSE_EXPORT_ALL)
    pump()
    return chosen


def _tus(path):
    """How many <tu> the TMX file at C{path} holds."""
    return path.read_bytes().count(b'<tu ') + path.read_bytes().count(b'<tu>')


def test_export_writes_the_selected_files_translations(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    _select(dialog, 'memory.tmx (file not found)')
    out = tmp_path / 'out.tmx'

    presented = []
    monkeypatch.setattr(dialog.dialog, 'present', lambda: presented.append(True))

    chosen = _export(dialog, pump, monkeypatch, str(out), True)

    assert chosen == ['memory.tmx']
    assert _tus(out) == 2
    exported = tmx.tmxfile(out.read_bytes())
    assert sorted((u.source, u.target) for u in exported.units) == [
        ('Open', 'Öffnen'),
        ('cat', 'kat'),
    ]
    # In the window, in front again after the chooser, with the path
    # selectable and Show in Folder.
    assert presented == [True]
    assert _notice(dialog) == (
        Gtk.MessageType.INFO,
        "Exported the translation memory to '%s'." % out,
        True,
    )
    assert dialog.notice.get_selectable()
    assert model.controller.main_controller.view.notices == []
    dialog.dialog.destroy()


def test_export_limited_to_a_bundles_file_writes_only_that_file(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    app.tmdb.sync_store(
        '/gone/project.zip', [{'source': 'bird', 'target': 'voël'}], 'en', 'af', member='other.po'
    )
    dialog = _open(model, pump)
    _select(dialog, 'project.zip:doc.po (file not found)')
    out = tmp_path / 'out.tmx'

    chosen = _export(dialog, pump, monkeypatch, str(out), True)

    assert chosen == ['doc.tmx']
    assert _tus(out) == 1
    exported = tmx.tmxfile(out.read_bytes())
    assert [(u.source, u.target) for u in exported.units] == [('fish', 'vis')]
    dialog.dialog.destroy()


def test_export_all_writes_the_selected_rows_language_pair(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    _select(dialog, 'af.po')
    out = tmp_path / 'out.tmx'

    chosen = _export(dialog, pump, monkeypatch, str(out), False)

    assert chosen == ['en-af.tmx']
    exported = tmx.tmxfile(out.read_bytes())
    assert sorted(u.target for u in exported.units) == ['hond', 'kat', 'koei', 'vis']
    assert _tus(out) == 4
    dialog.dialog.destroy()


def test_export_selected_of_several_files_writes_them_in_one_file(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    _select(dialog, 'af.po', 'project.zip:doc.po (file not found)')
    out = tmp_path / 'out.tmx'

    chosen = _export(dialog, pump, monkeypatch, str(out), True)

    assert chosen == ['en-af.tmx']
    assert _tus(out) == 3
    exported = tmx.tmxfile(out.read_bytes())
    assert sorted(u.target for u in exported.units) == ['kat', 'koei', 'vis']
    dialog.dialog.destroy()


@pytest.mark.parametrize(
    ('selected_only', 'targets'),
    [
        (True, ['kat', 'kat', 'koei', 'Öffnen']),
        (False, ['hond', 'kat', 'kat', 'koei', 'vis', 'Öffnen']),
    ],
    ids=['selected', 'all'],
)
def test_an_export_across_language_pairs_writes_one_file(
    tm, tmp_path, monkeypatch, selected_only, targets
):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    _select(dialog, 'af.po', 'memory.tmx (file not found)')
    out = tmp_path / 'out.tmx'

    chosen = _export(dialog, pump, monkeypatch, str(out), selected_only)

    assert chosen == ['translation-memory.tmx']
    assert _tus(out) == len(targets)
    exported = tmx.tmxfile(out.read_bytes())
    assert sorted(u.target for u in exported.units) == sorted(targets)
    assert b'xml:lang="af"' in out.read_bytes()
    assert b'xml:lang="de"' in out.read_bytes()
    dialog.dialog.destroy()


def test_merge_tmx_keeps_each_unit_once():
    from virtaal.plugins.tm.localtmdialog import merge_tmx

    def tmx_bytes(srclang, *pairs):
        store = tmx.tmxfile(sourcelanguage=srclang, targetlanguage='af')
        for source, target in pairs:
            store.addtranslation(source, srclang, target, 'af')
        return bytes(store)

    merged = merge_tmx(
        [tmx_bytes('en', ('cat', 'kat'), ('dog', 'hond')), tmx_bytes('de', ('Katze', 'kat'))]
        + [tmx_bytes('en', ('cat', 'kat'))]
    )

    assert merged.startswith(b"<?xml version='1.0' encoding='UTF-8'?>")
    assert merged.count(b'<tu ') == 3
    # Units of more than one source language.
    assert b'srclang="*all*"' in merged
    assert len(tmx.tmxfile(merged).units) == 3


def test_export_selected_needs_a_selected_file(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    out = tmp_path / 'out.tmx'

    assert _export(dialog, pump, monkeypatch, str(out), True) == []
    assert not out.exists()
    dialog.dialog.destroy()


@pytest.mark.parametrize(
    ('store', 'name'),
    [
        ({'path': '/a/glossary.tmx', 'member': ''}, 'glossary.tmx'),
        ({'path': '/a/old-project.po', 'member': ''}, 'old-project.tmx'),
        ({'path': '/a/project.zip', 'member': 'af/doc.po'}, 'doc.tmx'),
        ({'path': '/a/notes', 'member': ''}, 'notes.tmx'),
        ({'path': '', 'member': ''}, 'en-af.tmx'),
        (None, 'en-af.tmx'),
    ],
    ids=['tmx', 'po', 'bundle-file', 'no-extension', 'earlier-translations', 'all'],
)
def test_the_name_offered_has_one_tmx_extension(store, name):
    assert export_name(store, 'en', 'af') == name


def test_export_with_nothing_selected_writes_the_current_pair(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    model.target_lang = 'de'
    dialog = _open(model, pump)
    out = tmp_path / 'out.tmx'

    chosen = _export(dialog, pump, monkeypatch, str(out), False)

    assert chosen == ['en-de.tmx']
    assert _tus(out) == 2
    assert sorted(u.target for u in tmx.tmxfile(out.read_bytes()).units) == ['kat', 'Öffnen']
    dialog.dialog.destroy()


def test_export_cancelled_writes_nothing(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(dialog, 'choose_export_file', lambda *args: None)

    dialog.dialog.response(RESPONSE_EXPORT_ALL)
    pump()

    assert list(tmp_path.glob('*.tmx')) == []
    assert model.controller.main_controller.view.notices == []
    dialog.dialog.destroy()


def test_export_to_a_file_that_cant_be_written_shows_an_error(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    out = tmp_path / 'no-such-folder' / 'out.tmx'

    _export(dialog, pump, monkeypatch, str(out), False)

    view = model.controller.main_controller.view
    assert _notice(dialog) == (
        Gtk.MessageType.ERROR,
        "Couldn't export the translation memory to '%s'." % out,
        False,
    )
    assert view.errors == view.notices == []
    dialog.dialog.destroy()


@pytest.mark.parametrize('folder', ['no-such-folder', ''], ids=['failed', 'exported'])
def test_an_export_that_ends_after_closing_says_so_over_the_main_window(
    tm, tmp_path, monkeypatch, folder
):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    out = tmp_path / folder / 'out.tmx'
    monkeypatch.setattr(dialog, 'choose_export_file', lambda *args: str(out))
    queued = []
    monkeypatch.setattr(localtmdialog.GLib, 'idle_add', lambda func: queued.append(func))

    dialog.dialog.response(RESPONSE_EXPORT_ALL)
    dialog.dialog.response(Gtk.ResponseType.CLOSE)
    pump()
    for func in queued:
        func()

    view = model.controller.main_controller.view
    if folder:
        assert view.errors == ["Couldn't export the translation memory to '%s'." % out]
        assert view.error_parents == [None]
    else:
        assert view.notices == ["Exported the translation memory to '%s'." % out]


def _closed_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def test_a_server_that_doesnt_answer_shows_an_error(tm, tmp_path, monkeypatch):
    _app, model, pump = tm
    model.tmclient.base_url = 'http://127.0.0.1:%d' % _closed_port()

    dialog = _open(model, pump)

    assert _notice(dialog) == (
        Gtk.MessageType.ERROR,
        "Couldn't read the local translation memory.",
        False,
    )
    assert len(dialog.liststore) == 0
    out = tmp_path / 'out.tmx'
    _export(dialog, pump, monkeypatch, str(out), False)
    assert _notice(dialog)[1] == "Couldn't export the translation memory to '%s'." % out
    assert not out.exists()
    assert model.controller.main_controller.view.errors == []
    dialog.dialog.destroy()


def test_cancelling_the_export_chooser_exports_nothing(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    monkeypatch.setattr(Gtk.FileChooserNative, 'run', lambda c: Gtk.ResponseType.CANCEL)
    exports = []
    monkeypatch.setattr(model, 'export_tmx', lambda *args, **kwargs: exports.append(args))

    assert dialog.choose_export_file('af.tmx') is None
    dialog.dialog.response(RESPONSE_EXPORT_ALL)
    pump()

    assert exports == []
    dialog.dialog.destroy()


def test_a_row_without_a_date_shows_none():
    assert localtmdialog._date(None) == localtmdialog._date(0) == ''


def test_a_reply_after_closing_is_ignored(tm, tmp_path):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = LocalTMDialog(model)
    dialog.show()

    dialog.dialog.response(Gtk.ResponseType.CLOSE)
    pump()

    assert len(dialog.liststore) == 0
    assert model.controller.main_controller.view.errors == []


def test_a_failure_after_closing_shows_no_error(tm):
    _app, model, pump = tm
    model.tmclient.base_url = 'http://127.0.0.1:%d' % _closed_port()
    dialog = LocalTMDialog(model)
    dialog.show()

    dialog.dialog.response(Gtk.ResponseType.CLOSE)
    pump()

    assert model.controller.main_controller.view.errors == []


def test_choose_export_file_is_the_platforms_save_dialog(tm, tmp_path, monkeypatch):
    _app, model, _pump = tm
    dialog = LocalTMDialog(model)
    seen = {}

    def run(chooser):
        # Native, as File > Save's, and nothing added to it: macOS shows
        # GTK's own dialog for a chooser with an extra widget or choice.
        seen['native'] = isinstance(chooser, Gtk.FileChooserNative)
        seen['modal'] = chooser.get_modal()
        seen['parent'] = chooser.get_transient_for() is dialog.dialog
        seen['title'] = chooser.get_title()
        seen['filters'] = [f.get_name() for f in chooser.list_filters()]
        seen['name'] = chooser.get_current_name()
        seen['extra'] = chooser.get_extra_widget()
        return Gtk.ResponseType.ACCEPT

    monkeypatch.setattr(Gtk.FileChooserNative, 'run', run)
    monkeypatch.setattr(Gtk.FileChooserNative, 'get_filename', lambda c: str(tmp_path / 'x.tmx'))
    monkeypatch.setitem(pan_app.settings.general, 'lastdir', str(tmp_path))
    choices = []
    monkeypatch.setattr(Gtk.FileChooserNative, 'add_choice', lambda *args: choices.append(args))

    assert dialog.choose_export_file('af.tmx') == str(tmp_path / 'x.tmx')
    assert seen == {
        'native': True,
        'modal': True,
        'parent': True,
        'title': 'Export Translation Memory',
        # macOS's save panel adds a filter's extension to the name given.
        'filters': [],
        'name': 'af.tmx',
        'extra': None,
    }
    assert choices == []
    dialog.dialog.destroy()


def test_show_in_folder_shows_the_exported_file(tm, tmp_path, monkeypatch):
    app, model, pump = tm
    _seed(app, tmp_path)
    dialog = _open(model, pump)
    out = tmp_path / 'out.tmx'
    _export(dialog, pump, monkeypatch, str(out), False)
    shown = []
    monkeypatch.setattr('virtaal.support.reveal.show_in_folder', shown.append)

    dialog.infobar.response(RESPONSE_SHOW_IN_FOLDER)
    assert shown == [str(out)]
    assert _notice(dialog) is not None
    dialog.infobar.response(Gtk.ResponseType.CLOSE)

    assert _notice(dialog) is None
    dialog.dialog.destroy()


def test_the_remove_confirmation_button_is_not_red(tm, monkeypatch):
    _app, model, _pump = tm
    dialog = LocalTMDialog(model)
    styled = []

    def run(message_dialog):
        button = message_dialog.get_widget_for_response(Gtk.ResponseType.ACCEPT)
        styled.append(button.get_style_context().has_class('destructive-action'))
        return Gtk.ResponseType.CANCEL

    monkeypatch.setattr(Gtk.MessageDialog, 'run', run)

    dialog.confirm_remove(
        [({'path': '/a/af.po', 'member': '', 'kind': tmdb.STORE_SAVED}, {'units': 1})]
    )

    assert styled == [False]
    dialog.dialog.destroy()


def test_escape_closes_the_dialog(tm):
    _app, model, _pump = tm
    dialog = LocalTMDialog(model)
    dialog.show()

    # Escape is bound to "close", which sends the window a delete event.
    dialog.dialog.emit('close')
    for _ in range(50):
        if dialog._closed:
            break
        Gtk.main_iteration_do(False)

    assert dialog._closed
