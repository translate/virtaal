#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import io
import os
import sys
import zipfile
from types import SimpleNamespace

import pytest

from virtaal.common import GObjectWrapper
from virtaal.controllers.storecontroller import StoreController
from virtaal.models.storemodel import StoreModel
from virtaal.support.bundleprojstore import BundleProjectStore, InvalidBundleError


def _fake_bundle(zip_filename):
    """A BundleProjectStore with no real zip file behind it - bypasses
    __init__ (which would create one on disk) via __new__, since these
    tests only need something that isinstance()-checks as the real class."""
    bundle = BundleProjectStore.__new__(BundleProjectStore)
    bundle.zip = SimpleNamespace(filename=zip_filename)
    return bundle


class _UnitsStore:
    """A store of C{units} with StoreModel's own unit lookups."""

    _unit_positions = None
    get_units = StoreModel.get_units
    index_of = StoreModel.index_of

    def __init__(self, units):
        self._trans_store = SimpleNamespace(units=units)
        self._valid_units = list(range(len(units)))


def _fake_storemodel_factory(units):
    """A stand-in for virtaal.models.storemodel.StoreModel, constructed the
    same way open_file() constructs the real one: StoreModel(filename, self)."""

    class _FakeStoreModel:
        def __init__(self, filename, store_controller):
            self.filename = filename
            self.store_controller = store_controller
            self._trans_store = SimpleNamespace(filename=filename)
            self.stats = {'total': list(range(len(units)))}

        def get_units(self):
            return units

    return _FakeStoreModel


def _controller():
    controller = StoreController.__new__(StoreController)
    # A real GObject.Object.__init__() (not just __new__) is needed for
    # connect()/emit() to work - close_file()/update_file() below emit
    # real signals.
    GObjectWrapper.__init__(controller)
    controller.project = None
    controller.store = None
    controller.handler_ids = {}
    controller._loading_store = False
    return controller


# destroy() #


def test_destroy_with_nothing_open_is_a_noop():
    controller = _controller()
    controller.destroy()  # must not raise


def test_destroy_deletes_the_project():
    controller = _controller()
    deleted = []

    class _Project:
        def __del__(self):
            deleted.append(True)

    controller.project = _Project()

    controller.destroy()

    assert deleted == [True]


# get_nplurals() #


def test_get_nplurals_uses_own_store_by_default():
    controller = _controller()
    controller.store = SimpleNamespace(nplurals=3)

    assert controller.get_nplurals() == 3


def test_get_nplurals_uses_the_given_store_when_passed():
    controller = _controller()
    controller.store = SimpleNamespace(nplurals=3)

    assert controller.get_nplurals(SimpleNamespace(nplurals=5)) == 5


def test_get_nplurals_is_zero_without_a_store():
    controller = _controller()

    assert controller.get_nplurals() == 0


# get_bundle_filename() #


def test_get_bundle_filename_for_a_real_bundle():
    controller = _controller()
    controller.project = SimpleNamespace(store=_fake_bundle("bundle.zip"))

    assert controller.get_bundle_filename() == "bundle.zip"


def test_get_bundle_filename_without_a_project():
    controller = _controller()

    assert controller.get_bundle_filename() is None


# get_store_filename() #


def test_get_store_filename_empty_without_a_store():
    controller = _controller()

    assert controller.get_store_filename() == ''


def test_get_store_filename_uses_the_plain_store_filename():
    controller = _controller()
    controller.store = SimpleNamespace(get_filename=lambda: "/path/to/file.po")

    assert controller.get_store_filename() == "/path/to/file.po"


def test_get_store_filename_for_a_bundle():
    controller = _controller()
    controller.store = SimpleNamespace(get_filename=lambda: "/inner/doc.po")
    controller.project = SimpleNamespace(
        store=_fake_bundle("bundle.zip"),
        get_proj_filename=lambda fname: "/inner/doc.po",
    )

    assert controller.get_store_filename() == "bundle.zip:doc.po"


# can_binary_export() #


@pytest.mark.parametrize("filename", ["/path/af.po", "/path/af.po.gz", "/path/af.po.bz2"])
def test_can_binary_export_a_po_file(filename):
    controller = _controller()
    controller.store = SimpleNamespace(get_filename=lambda: filename)

    assert controller.can_binary_export() is True


@pytest.mark.parametrize("filename", ["/path/af.xlf", "/path/af.pot", "/path/po"])
def test_can_binary_export_no_other_file(filename):
    controller = _controller()
    controller.store = SimpleNamespace(get_filename=lambda: filename)

    assert controller.can_binary_export() is False


def test_can_binary_export_no_po_file_in_a_bundle():
    controller = _controller()
    controller.store = SimpleNamespace(get_filename=lambda: "/inner/doc.po")
    controller.project = SimpleNamespace(
        store=_fake_bundle("bundle.zip"),
        get_proj_filename=lambda fname: "/inner/doc.po",
    )

    assert controller.can_binary_export() is False


def test_can_binary_export_nothing_without_a_store():
    assert _controller().can_binary_export() is False


# get_store_checker()/get_store_stats()/get_store_checks() #


def test_get_store_checker_raises_without_a_store():
    controller = _controller()
    with pytest.raises(ValueError):
        controller.get_store_checker()


def test_get_store_checker_returns_the_store_checker():
    controller = _controller()
    controller.store = SimpleNamespace(get_checker=lambda: "the-checker")

    assert controller.get_store_checker() == "the-checker"


def test_get_store_stats_raises_without_a_store():
    controller = _controller()
    with pytest.raises(ValueError):
        controller.get_store_stats()


def test_get_store_stats_returns_the_store_stats():
    controller = _controller()
    controller.store = SimpleNamespace(stats={'total': 3})

    assert controller.get_store_stats() == {'total': 3}


def test_get_store_checks_raises_without_a_store():
    controller = _controller()
    with pytest.raises(ValueError):
        controller.get_store_checks()


def test_get_store_checks_returns_the_store_checks():
    controller = _controller()
    controller.store = SimpleNamespace(checks={'brackets': []})

    assert controller.get_store_checks() == {'brackets': []}


# get_unit_celleditor() #


def test_get_unit_celleditor_delegates_to_the_unit_controller():
    controller = _controller()
    unit = object()
    controller._unit_controller = SimpleNamespace(load_unit=lambda u: ('cell-editable', u))

    assert controller.get_unit_celleditor(unit) == ('cell-editable', unit)


# is_modified()/set_modified() #


def test_is_modified_reflects_the_flag():
    controller = _controller()
    controller._modified = True

    assert controller.is_modified() is True


def test_set_modified_updates_flag_and_saveable():
    controller = _controller()
    saveable_calls = []
    controller.main_controller = SimpleNamespace(set_saveable=saveable_calls.append)

    controller.set_modified(True)

    assert controller._modified is True
    assert saveable_calls == [True]


# unit_controller property #


def test_unit_controller_setter_connects_without_a_previous_one():
    controller = _controller()
    controller._unit_controller = None
    connected = []
    new_unitcontroller = SimpleNamespace(
        connect=lambda sig, cb: connected.append((sig, cb)) or 'handler-1'
    )

    controller.unit_controller = new_unitcontroller

    assert controller._unit_controller is new_unitcontroller
    assert connected == [
        ('unit-modified', controller._unit_modified),
        ('unit-done', controller._unit_done),
    ]
    assert controller.handler_ids['unitview.unit-modified'] == 'handler-1'


def test_unit_controller_setter_disconnects_the_previous_one():
    controller = _controller()
    disconnected = []
    old_unitcontroller = SimpleNamespace(disconnect=disconnected.append)
    controller._unit_controller = old_unitcontroller
    controller.handler_ids['unitview.unit-modified'] = 'old-handler'
    controller.handler_ids['unitview.unit-done'] = 'old-done-handler'
    new_unitcontroller = SimpleNamespace(connect=lambda sig, cb: 'new-handler')

    controller.unit_controller = new_unitcontroller

    assert disconnected == ['old-handler', 'old-done-handler']
    assert controller._unit_controller is new_unitcontroller
    assert controller.handler_ids['unitview.unit-modified'] == 'new-handler'


# save_unsaved_copies() #


def _unsaved_copy_controller(monkeypatch, tmp_path, filename, target_lang='af', source_lang='en'):
    from virtaal.common import pan_app

    monkeypatch.setattr(pan_app, 'get_config_dir', lambda: str(tmp_path / 'config'))
    controller = _controller()
    controller._modified = True
    controller.main_controller = SimpleNamespace(lang_controller=None)
    prepared = []
    controller._unit_controller = SimpleNamespace(prepare_for_save=lambda: prepared.append(True))
    controller.store = SimpleNamespace(
        get_filename=lambda: filename,
        get_source_language=lambda: source_lang,
        get_target_language=lambda: target_lang,
        get_store_type=lambda: 'Gettext PO file',
        write_copy=lambda fileobj: fileobj.write(b'msgid "a"\nmsgstr "b"\n'),
    )
    return controller, prepared


def _unsaved_folder(tmp_path):
    return tmp_path / 'config' / 'unsaved'


def _copies(tmp_path):
    return sorted(
        p.name for p in _unsaved_folder(tmp_path).iterdir() if not p.name.endswith('.json')
    )


def test_save_unsaved_copies_writes_a_copy_and_a_note_in_the_config_dir(monkeypatch, tmp_path):
    import json

    controller, prepared = _unsaved_copy_controller(
        monkeypatch, tmp_path, '/work/af/messages.po.gz'
    )

    assert controller.save_unsaved_copies()

    assert prepared == [True]
    [name] = _copies(tmp_path)
    assert name.endswith('-af-messages.po')
    copy = _unsaved_folder(tmp_path) / name
    assert copy.read_bytes() == b'msgid "a"\nmsgstr "b"\n'
    note = json.loads((_unsaved_folder(tmp_path) / (name + '.json')).read_text(encoding='utf-8'))
    assert note['file'] == os.path.abspath('/work/af/messages.po.gz')
    assert note['bundle_member'] is None
    assert (note['source_language'], note['target_language']) == ('en', 'af')
    assert note['format'] == 'Gettext PO file'
    assert note['extension'] == '.po'
    if sys.platform != 'win32':
        assert os.stat(_unsaved_folder(tmp_path)).st_mode & 0o777 == 0o700


def test_save_unsaved_copies_keeps_same_named_files_of_different_languages_apart(
    monkeypatch, tmp_path
):
    # e.g. af/messages.po and de/messages.po from the same project.
    import json

    for lang in ('af', 'de'):
        controller, _prepared = _unsaved_copy_controller(
            monkeypatch, tmp_path, '/work/%s/messages.po' % lang, target_lang=lang
        )
        assert controller.save_unsaved_copies()

    names = _copies(tmp_path)
    assert [n.split('-')[2] for n in names] == ['af', 'de']
    notes = [
        json.loads((_unsaved_folder(tmp_path) / (n + '.json')).read_text(encoding='utf-8'))
        for n in names
    ]
    assert [n['file'] for n in notes] == [
        os.path.abspath('/work/af/messages.po'),
        os.path.abspath('/work/de/messages.po'),
    ]


def test_save_unsaved_copies_numbers_a_name_already_taken(monkeypatch, tmp_path):
    import time

    monkeypatch.setattr(
        time, 'strftime', lambda fmt, *a: '20261123-101500' if '%H%M%S' in fmt else 'T'
    )
    for _ in range(3):
        controller, _prepared = _unsaved_copy_controller(
            monkeypatch, tmp_path, '/work/af/messages.po'
        )
        assert controller.save_unsaved_copies()

    assert _copies(tmp_path) == [
        '20261123-101500-af-messages-2.po',
        '20261123-101500-af-messages-3.po',
        '20261123-101500-af-messages.po',
    ]


@pytest.mark.parametrize('lang', ['../../escaped', '/tmp/escaped', '..', 'a\\..\\b'])
def test_save_unsaved_copies_keeps_a_hostile_language_code_in_the_folder(
    monkeypatch, tmp_path, lang
):
    controller, _prepared = _unsaved_copy_controller(
        monkeypatch, tmp_path, '/work/messages.po', target_lang=lang
    )

    assert controller.save_unsaved_copies()

    [name] = _copies(tmp_path)
    assert '/' not in name and '\\' not in name and '..' not in name
    assert list((tmp_path / 'config').iterdir()) == [_unsaved_folder(tmp_path)]


def test_save_unsaved_copies_falls_back_to_the_languages_chosen_in_the_window(
    monkeypatch, tmp_path
):
    controller, _prepared = _unsaved_copy_controller(
        monkeypatch, tmp_path, '/work/messages.po', target_lang=None, source_lang=None
    )
    controller.main_controller = SimpleNamespace(
        lang_controller=SimpleNamespace(
            source_lang=SimpleNamespace(code='en'), target_lang=SimpleNamespace(code='zu')
        )
    )

    assert controller.save_unsaved_copies()

    assert _copies(tmp_path)[0].endswith('-zu-messages.po')


def test_save_unsaved_copies_names_a_bundle_copy_after_its_member(monkeypatch, tmp_path):
    import json

    controller, _prepared = _unsaved_copy_controller(monkeypatch, tmp_path, '/tmp/tmpXYZ.po')
    controller.project = SimpleNamespace(
        store=_fake_bundle('/work/project.zip'), get_proj_filename=lambda name: 'trans/af.xlf'
    )

    assert controller.save_unsaved_copies()

    [name] = _copies(tmp_path)
    assert name.endswith('-af-af.xlf')
    note = json.loads((_unsaved_folder(tmp_path) / (name + '.json')).read_text(encoding='utf-8'))
    assert (note['file'], note['bundle_member']) == (
        os.path.abspath('/work/project.zip'),
        'trans/af.xlf',
    )


def test_save_unsaved_copies_does_nothing_without_unsaved_changes(monkeypatch, tmp_path):
    controller, prepared = _unsaved_copy_controller(monkeypatch, tmp_path, '/work/af.po')
    controller._modified = False

    assert controller.save_unsaved_copies()

    assert prepared == []
    assert not _unsaved_folder(tmp_path).exists()


def test_save_unsaved_copies_fails_and_leaves_nothing_when_it_cannot_write(monkeypatch, tmp_path):
    controller, _prepared = _unsaved_copy_controller(monkeypatch, tmp_path, '/work/af.po')

    def fail(fileobj):
        raise OSError('disk full')

    controller.store.write_copy = fail

    assert not controller.save_unsaved_copies()
    assert os.listdir(_unsaved_folder(tmp_path)) == []


def test_save_unsaved_copies_fails_and_leaves_nothing_when_it_cannot_write_the_note(
    monkeypatch, tmp_path
):
    controller, _prepared = _unsaved_copy_controller(monkeypatch, tmp_path, '/work/af.po')

    def fail():
        raise OSError('disk full')

    controller.store.get_store_type = fail

    assert not controller.save_unsaved_copies()
    assert os.listdir(_unsaved_folder(tmp_path)) == []


# select_unit() #


def test_select_unit_is_a_noop_when_already_selected():
    controller = _controller()
    unit = object()
    controller.cursor = SimpleNamespace(deref=lambda: unit)
    controller.store = None  # would blow up if select_unit tried to use it

    controller.select_unit(unit)  # must not raise


def test_select_unit_sets_the_cursor_index_when_found():
    controller = _controller()
    unit = object()
    other = object()
    controller.cursor = SimpleNamespace(deref=lambda: other, index=None)
    controller.store = _UnitsStore([other, unit])

    controller.select_unit(unit)

    assert controller.cursor.index == 1


def test_select_unit_forces_the_cursor_index_when_found_and_forced():
    controller = _controller()
    unit = object()
    other = object()
    forced = []
    controller.cursor = SimpleNamespace(deref=lambda: other, force_index=forced.append)
    controller.store = _UnitsStore([other, unit])

    controller.select_unit(unit, force=True)

    assert forced == [1]


def test_select_unit_defaults_to_index_zero_when_not_found():
    controller = _controller()
    unit = object()
    other = object()
    controller.cursor = SimpleNamespace(deref=lambda: other, index=None)
    controller.store = _UnitsStore([other])

    controller.select_unit(unit)

    assert controller.cursor.index == 0


# close_file() #


def test_close_file_resets_state_and_emits_store_closed():
    controller = _controller()
    controller.project = object()
    controller.store = object()
    controller._modified = True
    controller.cursor = object()
    saveable_calls = []
    hidden_notice = []
    controller.main_controller = SimpleNamespace(
        set_saveable=saveable_calls.append,
        view=SimpleNamespace(hide_read_only_notice=lambda: hidden_notice.append(True)),
    )
    hidden = []
    controller._view = SimpleNamespace(hide=lambda: hidden.append(True))
    emitted = []
    controller.connect('store-closed', lambda *_: emitted.append(True))

    controller.close_file()

    assert controller.project is None
    assert controller.store is None
    assert controller._modified is False
    assert saveable_calls == [False]
    assert hidden == [True]
    assert hidden_notice == [True]
    assert controller.cursor is None
    assert emitted == [True]


# open_file() - plain (non-bundle, non-converter-format) path #
# The .zip/converter-format branches aren't covered here: translate-toolkit
# dropped the modules the .zip branch needs entirely (translate/virtaal#3632).


def _open_file_controller(monkeypatch, units):
    monkeypatch.setattr(
        'virtaal.models.storemodel.StoreModel',
        _fake_storemodel_factory(units),
    )
    return _opening_controller()


def _opening_controller():
    controller = _controller()
    controller.force_saveas_calls = []
    controller.saveable_calls = []
    controller.read_only_notice_calls = []
    controller.main_controller = SimpleNamespace(
        set_force_saveas=controller.force_saveas_calls.append,
        set_saveable=controller.saveable_calls.append,
        view=SimpleNamespace(
            show_read_only_notice=lambda: controller.read_only_notice_calls.append('shown'),
            hide_read_only_notice=lambda: controller.read_only_notice_calls.append('hidden'),
        ),
    )
    controller.shown = []
    controller._view = SimpleNamespace(
        load_store=controller.shown.append,
        show=lambda: controller.shown.append('shown'),
    )
    return controller


def test_open_file_loads_and_shows_a_plain_file(monkeypatch):
    unit = object()
    controller = _open_file_controller(monkeypatch, units=[unit])
    emitted = []
    controller.connect('store-loaded', lambda *_: emitted.append(True))

    controller.open_file('file.po')

    assert controller.store.get_units() == [unit]
    assert controller._modified is False
    assert controller.force_saveas_calls == [False]
    assert controller.saveable_calls == [False]
    assert controller.cursor.model is controller.store
    assert controller.shown == [controller.store, 'shown']
    assert controller.read_only_notice_calls == ['hidden']
    assert emitted == [True]


def test_open_file_names_the_opened_file_only_once_it_has_opened(monkeypatch):
    controller = _open_file_controller(monkeypatch, units=[object()])
    controller.open_file('file.po')
    opened = controller.store

    def fail(filename):
        raise OSError('unreadable')

    controller._open_plain = fail
    with pytest.raises(OSError):
        controller.open_file('other.po')

    assert controller.store is opened
    assert controller.opened_filename == os.path.abspath('file.po')


def test_open_file_raises_and_cleans_up_for_an_empty_store(monkeypatch):
    controller = _open_file_controller(monkeypatch, units=[])
    hidden = []
    controller._view.hide = lambda: hidden.append(True)

    with pytest.raises(ValueError):
        controller.open_file('empty.po')

    assert controller.store is None  # close_file() cleaned up
    assert hidden == [True]


def test_open_file_forces_saveas_and_renames_a_pot_template(monkeypatch):
    unit = object()
    controller = _open_file_controller(monkeypatch, units=[unit])

    controller.open_file('template.pot')

    assert controller.force_saveas_calls == [True]
    assert controller.store._trans_store.filename == 'template.po'
    # A template is a deliberate force-saveas, not a surprise - no notice.
    assert controller.read_only_notice_calls == ['hidden']


@pytest.mark.skipif(
    sys.platform == "win32", reason="os.chmod doesn't model POSIX write permission on Windows"
)
def test_open_file_forces_saveas_and_shows_notice_for_a_readonly_file(monkeypatch, tmp_path):
    unit = object()
    controller = _open_file_controller(monkeypatch, units=[unit])
    real_file = tmp_path / "readonly.po"
    real_file.write_text("")
    os.chmod(real_file, 0o444)
    try:
        controller.open_file(str(real_file))
    finally:
        os.chmod(real_file, 0o644)  # allow tmp_path's own cleanup to remove it

    assert controller.force_saveas_calls == [True]
    assert controller.read_only_notice_calls == ['shown']


def test_open_file_strips_the_directory_when_forced_saveas_and_forget_dir(monkeypatch):
    unit = object()
    controller = _open_file_controller(monkeypatch, units=[unit])

    controller.open_file('/some/dir/template.pot', forget_dir=True)

    assert controller.store._trans_store.filename == 'template.po'


# open_file() - bundle (.zip) path #


class _FakeProject:
    """A stand-in for virtaal.support.project.Project - constructed the
    same way _open_bundle() builds the real one."""

    def __init__(self, projstore):
        self.store = projstore
        self.handles = []

    def _handle(self, name):
        handle = io.BytesIO()
        handle.name = '/tmp/' + name
        self.handles.append(handle)
        return handle

    def convert_forward(self, sourcefile):
        self.store.transfiles.append('converted.po')
        return self._handle('converted.po'), 'converted.po'

    def get_file(self, name):
        return self._handle(name)


def _patch_project(monkeypatch, store):
    import virtaal.support.bundleprojstore as bundleprojstore
    import virtaal.support.project as project

    monkeypatch.setattr(bundleprojstore, 'BundleProjectStore', lambda filename: store)
    monkeypatch.setattr(project, 'Project', _FakeProject)
    return bundleprojstore


def test_open_file_via_bundle_loads_the_projects_first_transfile(monkeypatch):
    _patch_project(monkeypatch, SimpleNamespace(transfiles=['doc.po'], sourcefiles=[]))
    controller = _open_file_controller(monkeypatch, units=[object()])

    controller.open_file('bundle.zip')

    assert controller.real_filename == '/tmp/doc.po'
    assert controller.force_saveas_calls == [False]
    assert all(handle.closed for handle in controller.project.handles)


def test_open_file_via_bundle_converts_the_first_source_file_when_none_exists(monkeypatch):
    store = SimpleNamespace(transfiles=[], sourcefiles=['doc.odt'])
    _patch_project(monkeypatch, store)
    controller = _open_file_controller(monkeypatch, units=[object()])

    controller.open_file('bundle.zip')

    assert store.transfiles == ['converted.po']
    assert controller.real_filename == '/tmp/converted.po'
    assert len(controller.project.handles) == 2
    assert all(handle.closed for handle in controller.project.handles)


def test_open_file_via_bundle_raises_when_nothing_to_convert(monkeypatch):
    bundleprojstore = _patch_project(monkeypatch, SimpleNamespace(transfiles=[], sourcefiles=[]))
    controller = _open_file_controller(monkeypatch, units=[])

    with pytest.raises(bundleprojstore.InvalidBundleError):
        controller.open_file('bundle.zip')


def test_revert_file_reopens_the_current_store_filename():
    controller = _controller()
    controller.store = SimpleNamespace(filename="/path/to/file.po")
    opened = []
    controller.open_file = opened.append

    controller.revert_file()

    assert opened == ["/path/to/file.po"]


# save_file() - plain (non-project) path #


def test_save_file_plain_saves_and_marks_clean():
    controller = _controller()
    controller.project = None
    prepared = []
    controller._unit_controller = SimpleNamespace(prepare_for_save=lambda: prepared.append(True))
    saved = []
    controller.store = SimpleNamespace(save_file=saved.append)
    controller._modified = True
    marked_clean = []
    hidden_notice = []
    controller.main_controller = SimpleNamespace(
        undo_controller=SimpleNamespace(
            model=SimpleNamespace(mark_clean=lambda: marked_clean.append(True))
        ),
        set_saveable=lambda v: None,
        view=SimpleNamespace(hide_read_only_notice=lambda: hidden_notice.append(True)),
    )
    emitted = []
    controller.connect('store-saved', lambda *_: emitted.append(True))

    controller.save_file('out.po')

    assert prepared == [True]
    assert saved == ['out.po']
    assert controller._modified is False
    assert marked_clean == [True]
    assert hidden_notice == [True]
    assert emitted == [True]


def _plain_save_controller(view):
    controller = _controller()
    controller._unit_controller = SimpleNamespace(prepare_for_save=lambda: None)
    saved = []
    controller.store = SimpleNamespace(save_file=saved.append)
    controller._modified = True
    # UndoController is created by a deferred start-up step, after the
    # file opens: a Ctrl+S before then has no undo controller (#4849).
    controller.main_controller = SimpleNamespace(
        undo_controller=None,
        set_saveable=lambda v: None,
        view=view,
    )
    return controller, saved


def test_save_file_before_the_undo_controller_exists_still_saves():
    controller, saved = _plain_save_controller(SimpleNamespace(hide_read_only_notice=lambda: None))
    emitted = []
    controller.connect('store-saved', lambda *_: emitted.append(True))

    controller.save_file('out.po')

    assert saved == ['out.po']
    assert controller._modified is False
    assert emitted == [True]


def _broken():
    raise RuntimeError('not ready')


@pytest.mark.parametrize(
    'view',
    [
        SimpleNamespace(hide_read_only_notice=_broken),
        SimpleNamespace(),
    ],
    ids=['raises', 'missing'],
)
def test_save_file_logs_a_failure_after_the_write_instead_of_raising(caplog, view):
    controller, saved = _plain_save_controller(view)
    emitted = []
    controller.connect('store-saved', lambda *_: emitted.append(True))

    controller.save_file('out.po')

    assert saved == ['out.po']
    assert controller._modified is False
    assert emitted == [True]
    assert 'after the write' in caplog.text


def test_save_file_still_raises_when_the_write_fails():
    controller, _saved = _plain_save_controller(SimpleNamespace(hide_read_only_notice=lambda: None))

    def fail(filename):
        raise OSError('disk full')

    controller.store = SimpleNamespace(save_file=fail)

    with pytest.raises(OSError):
        controller.save_file('out.po')
    assert controller._modified is True


# save_file() - project path #

_BUNDLE_PO = (
    b'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
    b'\nmsgid "Hello"\nmsgstr "Hallo"\n'
)


def _close_bundle(store):
    store.cleanup()
    store.zip.close()


def _make_bundle(path, target=None):
    """A real bundle with trans/x.po and, if given, a target document
    targets/x.txt recorded as converted from it."""
    store = BundleProjectStore(str(path))
    try:
        store.append_file(io.BytesIO(_BUNDLE_PO), 'x.po', ftype='trans')
        if target is not None:
            store.append_file(io.BytesIO(target), 'x.txt', ftype='tgt')
            store.convert_map['trans/x.po'] = ('targets/x.txt', None)
        store.save()
    finally:
        _close_bundle(store)


def _bundle_controller(bundle):
    """A controller with bundle open and its trans/x.po edited, as
    StoreController.save_file() finds it after store.save_file()."""
    from virtaal.support.project import Project

    controller = _controller()
    controller.project = Project(BundleProjectStore(str(bundle)))
    real_filename = controller.project.get_real_filename('trans/x.po')
    with open(real_filename, 'wb') as f:
        f.write(_BUNDLE_PO.replace(b'Hallo', b'Goeiedag'))
    controller.real_filename = real_filename
    controller._unit_controller = SimpleNamespace(prepare_for_save=lambda: None)
    controller.store = SimpleNamespace(save_file=lambda: None)
    controller.main_controller = SimpleNamespace(
        undo_controller=SimpleNamespace(model=SimpleNamespace(mark_clean=lambda: None)),
        set_saveable=lambda v: None,
        view=SimpleNamespace(hide_read_only_notice=lambda: None),
    )
    return controller


def test_save_file_project_writes_the_edit_into_the_bundle(tmp_path):
    """A real bundle with only a translatable file: translate-toolkit
    has no converter to regenerate a target document from it."""
    bundle = tmp_path / 'b.zip'
    _make_bundle(bundle)
    controller = _bundle_controller(bundle)
    try:
        controller.save_file()
    finally:
        _close_bundle(controller.project.store)

    with zipfile.ZipFile(bundle) as z:
        assert b'Goeiedag' in z.read('trans/x.po')


def test_save_file_project_keeps_a_target_document_it_cant_regenerate(tmp_path):
    bundle = tmp_path / 'b.zip'
    _make_bundle(bundle, target=b'target text')
    controller = _bundle_controller(bundle)
    try:
        controller.save_file()
    finally:
        _close_bundle(controller.project.store)

    with zipfile.ZipFile(bundle) as z:
        assert z.read('targets/x.txt') == b'target text'
        assert b'Goeiedag' in z.read('trans/x.po')
        assert b'targets/x.txt' in z.read('project.xtp')


def test_save_file_project_save_as_leaves_the_opened_bundle_alone(tmp_path):
    bundle = tmp_path / 'b.zip'
    _make_bundle(bundle)
    original = bundle.read_bytes()
    copy = tmp_path / 'copy.zip'
    controller = _bundle_controller(bundle)
    try:
        controller.save_file(str(copy))
        assert controller.get_bundle_filename() == str(copy)
    finally:
        _close_bundle(controller.project.store)

    assert bundle.read_bytes() == original
    with zipfile.ZipFile(copy) as z:
        assert b'Goeiedag' in z.read('trans/x.po')


@pytest.fixture
def plain_after_bundle(tmp_path):
    """A controller that opened bundle b.zip, then plain.po."""
    bundle = tmp_path / 'b.zip'
    _make_bundle(bundle)
    plain = tmp_path / 'plain.po'
    plain.write_bytes(_BUNDLE_PO)
    controller = _opening_controller()
    controller._unit_controller = SimpleNamespace(prepare_for_save=lambda: None)
    controller.main_controller.undo_controller = None
    controller.open_file(str(bundle))
    controller.bundle_copy = controller.real_filename
    controller.open_file(str(plain))
    yield controller, bundle, plain
    if controller.project is not None:
        _close_bundle(controller.project.store)


def test_reverting_a_bundle_leaves_the_bundle_as_the_opened_file(tmp_path):
    bundle = tmp_path / 'b.zip'
    _make_bundle(bundle)
    controller = _opening_controller()
    controller.open_file(str(bundle))
    try:
        controller.revert_file()

        assert controller.opened_filename == os.path.abspath(str(bundle))
    finally:
        _close_bundle(controller.project.store)


def test_open_file_plain_after_a_bundle_closes_the_bundle(plain_after_bundle):
    controller, _bundle, plain = plain_after_bundle

    assert controller.get_bundle_filename() is None
    assert controller.get_store_filename() == str(plain)
    assert controller.can_binary_export()
    assert not os.path.exists(controller.bundle_copy)


def test_save_file_plain_after_a_bundle_leaves_the_bundle_alone(plain_after_bundle, tmp_path):
    controller, bundle, _plain = plain_after_bundle
    saved = []
    controller.store.save_file = lambda filename=None: saved.append(filename)
    copy = tmp_path / 'copy.po'

    controller.save_file(str(copy))

    assert saved == [str(copy)]
    assert not copy.exists()
    with zipfile.ZipFile(bundle) as z:
        assert z.read('trans/x.po') == _BUNDLE_PO


def test_open_file_failed_bundle_leaves_the_open_file_alone(tmp_path):
    plain = tmp_path / 'plain.po'
    plain.write_bytes(_BUNDLE_PO)
    empty = tmp_path / 'empty.zip'
    _close_bundle(BundleProjectStore(str(empty)))
    controller = _opening_controller()
    controller.open_file(str(plain))

    with pytest.raises(InvalidBundleError):
        controller.open_file(str(empty))

    assert controller.get_bundle_filename() is None
    assert controller.store.filename == str(plain)
    assert controller.can_binary_export()


def test_revert_file_keeps_the_bundle_open(tmp_path):
    bundle = tmp_path / 'b.zip'
    _make_bundle(bundle)
    controller = _opening_controller()
    controller.open_file(str(bundle))
    try:
        working_copy = controller.real_filename

        controller.revert_file()

        assert controller.get_bundle_filename() == str(bundle)
        assert controller.store.filename == working_copy
        assert os.path.exists(working_copy)
    finally:
        _close_bundle(controller.project.store)


def test_save_file_project_opens_the_real_file_in_binary_mode(tmp_path):
    real_file = tmp_path / 'source.po'
    real_file.write_bytes(
        (
            'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n'
            '\nmsgid "coffee"\nmsgstr "café ☕"\n'
        ).encode()
    )

    controller = _controller()
    controller.project = SimpleNamespace(
        get_proj_filename=lambda fname: 'trans/source.po',
        update_file=lambda proj_fname, infile: updated.update(
            proj_fname=proj_fname, mode=infile.mode, content=infile.read()
        ),
        convert_forward=lambda *a, **k: (converted, 'targets/source.po'),
        save=lambda filename=None: None,
    )
    updated = {}
    converted = io.BytesIO()
    controller.real_filename = str(real_file)
    controller._unit_controller = SimpleNamespace(prepare_for_save=lambda: None)
    controller.store = SimpleNamespace(save_file=lambda: None)
    controller.main_controller = SimpleNamespace(
        undo_controller=SimpleNamespace(model=SimpleNamespace(mark_clean=lambda: None)),
        set_saveable=lambda v: None,
        view=SimpleNamespace(hide_read_only_notice=lambda: None),
    )

    controller.save_file()

    assert updated['proj_fname'] == 'trans/source.po'
    assert updated['mode'] == 'rb'
    assert updated['content'] == real_file.read_bytes()
    assert converted.closed


# binary_export() #


def test_binary_export_writes_the_compiled_store(monkeypatch, tmp_path):
    calls = []

    class _FakeCompiler:
        def convertstore(self, trans_store):
            calls.append(trans_store)
            return b'compiled-bytes'

    monkeypatch.setattr('translate.tools.pocompile.POCompile', _FakeCompiler)
    controller = _controller()
    trans_store = object()
    controller.store = SimpleNamespace(_trans_store=trans_store)
    outfile = tmp_path / "out.mo"

    controller.binary_export(str(outfile))

    assert calls == [trans_store]
    assert outfile.read_bytes() == b'compiled-bytes'


# update_file() #


def test_update_file_refuses_when_no_file_is_open():
    controller = _controller()
    controller.store = None
    controller.open_file = lambda *a, **k: pytest.fail('opened the template as a file')

    with pytest.raises(ValueError):
        controller.update_file("new.pot")


def test_update_file_replaces_the_cursor_on_an_already_open_store(tmp_path):
    # Regression: this method did "from cursor import Cursor" (missing the
    # leading dot) - a real, always-broken ModuleNotFoundError whenever a
    # store was already open, silently swallowed by MainController.update_file's
    # broad except-and-show-error handler.
    controller = _controller()
    controller.store = SimpleNamespace(
        update_file=lambda filename: None,
        stats={'total': [1, 2]},
    )
    saveable_calls = []
    saveas_calls = []
    controller.main_controller = SimpleNamespace(
        set_saveable=saveable_calls.append,
        set_force_saveas=saveas_calls.append,
    )
    shown = []
    controller._view = SimpleNamespace(
        load_store=shown.append,
        show=lambda: shown.append('shown'),
    )
    emitted = []
    controller.connect('store-loaded', lambda *_: emitted.append(True))

    template = tmp_path / "updated.pot"
    template.write_text('msgid "Open"\nmsgstr ""\n')
    controller.update_file(str(template))

    assert controller._modified is True
    assert saveable_calls == [True]
    # Unlike open_file() with a bare .pot, updating an already-open file
    # keeps saving to its existing path - no forced Save As (#3808).
    assert saveas_calls == []
    assert controller.cursor.model is controller.store
    assert shown == [None, controller.store, 'shown']
    assert emitted == [True]


def test_update_file_refuses_a_template_with_nothing_to_translate(tmp_path):
    template = tmp_path / "empty.pot"
    template.write_text('msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n')
    controller = _controller()
    store = controller.store = SimpleNamespace(
        update_file=lambda filename: pytest.fail("store updated")
    )
    controller._view = SimpleNamespace(load_store=lambda store: pytest.fail("view cleared"))

    with pytest.raises(ValueError, match='nothing to translate'):
        controller.update_file(str(template))

    assert controller.store is store


def test_update_file_shows_the_open_file_again_when_the_update_fails(tmp_path):
    # #4840: the view was cleared before the update and never reloaded.
    controller = _controller()

    def fail(filename):
        raise ValueError('cannot update')

    store = controller.store = SimpleNamespace(update_file=fail)
    indices = []
    cursor = controller.cursor = SimpleNamespace(index=3, force_index=indices.append)
    shown = []
    controller._view = SimpleNamespace(
        load_store=shown.append,
        show=lambda: shown.append('shown'),
    )
    template = tmp_path / "updated.pot"
    template.write_text('msgid "Open"\nmsgstr ""\n')

    with pytest.raises(ValueError, match='cannot update'):
        controller.update_file(str(template))

    assert controller.store is store
    assert controller.cursor is cursor
    assert shown == [None, store, 'shown']
    assert indices == [3]


# update_store_checks() #


def test_update_store_checks_raises_without_a_store():
    controller = _controller()
    with pytest.raises(ValueError):
        controller.update_store_checks()


def test_update_store_checks_delegates_to_the_store():
    controller = _controller()
    calls = []
    controller.store = SimpleNamespace(update_checks=lambda **kw: calls.append(kw) or 'updated')

    result = controller.update_store_checks(quick=True)

    assert result == 'updated'
    assert calls == [{'quick': True}]


# compare_stats() #


def test_compare_stats_shows_before_and_after_counts():
    # A dismissable notice, not a blocking modal (#3808).
    controller = _controller()
    shown = []
    controller.main_controller = SimpleNamespace(
        show_template_update_notice=lambda title, before, after: shown.append(
            (title, before, after)
        )
    )
    oldstats = {'translated': [1], 'fuzzy': [1, 2], 'untranslated': []}
    newstats = {'translated': [1, 2, 3], 'fuzzy': [], 'untranslated': [1]}

    controller.compare_stats(oldstats, newstats)

    assert shown == [
        (
            "File Updated",
            {'translated': 1, 'fuzzy': 2, 'untranslated': 0, 'total': 3},
            {'translated': 3, 'fuzzy': 0, 'untranslated': 1, 'total': 4},
        )
    ]


# event handlers #


def test_on_controller_registered_wires_up_lang_signals():
    controller = _controller()
    disconnected = []

    class _MainController:
        def __init__(self):
            self.lang_controller = SimpleNamespace(connections=[])
            self.checks_controller = object()  # already registered

        def disconnect(self, handler_id):
            disconnected.append(handler_id)

        def connect(self, *_a, **_kw):  # lang_controller.connect below
            pass

    main_controller = _MainController()
    main_controller.lang_controller.connect = lambda sig, cb: (
        main_controller.lang_controller.connections.append((sig, cb))
    )
    controller._controller_register_id = 'reg-id'

    controller._on_controller_registered(main_controller, main_controller.lang_controller)

    assert disconnected == ['reg-id']
    assert main_controller.lang_controller.connections == [
        ('source-lang-changed', controller._on_source_lang_changed),
        ('target-lang-changed', controller._on_target_lang_changed),
    ]


def test_on_controller_registered_stays_connected_until_the_checks_controller():
    controller = _controller()
    disconnected = []
    connections = []
    main_controller = SimpleNamespace(
        lang_controller=SimpleNamespace(connect=lambda sig, cb: None),
        checks_controller=None,
        disconnect=disconnected.append,
    )
    controller._controller_register_id = 'reg-id'

    controller._on_controller_registered(main_controller, main_controller.lang_controller)
    assert disconnected == []

    main_controller.checks_controller = SimpleNamespace(
        connect=lambda sig, cb: connections.append((sig, cb))
    )
    controller._on_controller_registered(main_controller, main_controller.checks_controller)

    assert connections == [('unit-checked', controller._on_unit_checked)]
    assert disconnected == ['reg-id']


def test_on_controller_registered_ignores_other_controllers():
    controller = _controller()

    class _MainController:
        lang_controller = object()
        checks_controller = object()

        def disconnect(self, handler_id):
            raise AssertionError("must not disconnect for an unrelated controller")

    controller._on_controller_registered(_MainController(), object())  # must not raise


def test_on_source_lang_changed_updates_the_store():
    controller = _controller()
    calls = []
    controller.store = SimpleNamespace(set_source_language=calls.append)

    controller._on_source_lang_changed(None, 'af')

    assert calls == ['af']


def test_on_target_lang_changed_updates_the_store():
    controller = _controller()
    calls = []
    controller.store = SimpleNamespace(set_target_language=calls.append)

    controller._on_target_lang_changed(None, 'af')

    assert calls == ['af']


def _lang_controller(changed):
    controller = _controller()
    modified = []
    controller.set_modified = modified.append
    controller.store = SimpleNamespace(
        set_source_language=lambda code: changed, set_target_language=lambda code: changed
    )
    return controller, modified


@pytest.mark.parametrize('handler', ['_on_source_lang_changed', '_on_target_lang_changed'])
def test_a_language_change_marks_the_file_modified(handler):
    # #3841
    controller, modified = _lang_controller(changed=True)

    getattr(controller, handler)(None, 'af')

    assert modified == [True]


@pytest.mark.parametrize('handler', ['_on_source_lang_changed', '_on_target_lang_changed'])
def test_a_language_the_file_already_has_does_not_mark_it_modified(handler):
    controller, modified = _lang_controller(changed=False)

    getattr(controller, handler)(None, 'af')

    assert modified == []


@pytest.mark.parametrize('handler', ['_on_source_lang_changed', '_on_target_lang_changed'])
def test_filling_in_a_files_languages_on_open_does_not_mark_it_modified(handler):
    # Opening a file with no language header fills it in from the current pair.
    controller, modified = _lang_controller(changed=True)
    controller.connect('store-loaded', lambda c: getattr(c, handler)(None, 'af'))

    controller._emit_store_loaded()

    assert modified == []


# _unit_modified() #


def test_unit_modified_ignores_a_signal_with_no_store_open():
    controller = _controller()
    controller.store = None

    controller._unit_modified(None, object())  # must not raise


def test_unit_modified_ignores_a_unit_from_a_replaced_store():
    controller = _controller()
    controller.store = _UnitsStore([])
    modified_calls = []
    controller.set_modified = modified_calls.append

    controller._unit_modified(None, object())

    assert modified_calls == []


def test_unit_modified_marks_the_store_modified():
    controller = _controller()
    unit = object()
    controller.store = _UnitsStore([unit])
    modified_calls = []
    controller.set_modified = modified_calls.append

    controller._unit_modified(None, unit)

    assert modified_calls == [True]


class _ComparedUnit:
    """A unit that records each == comparison, as a translate-toolkit
    unit's __eq__ reads source and target (slow in a .ts file, #5140)."""

    def __init__(self, compared, equal=False):
        self.compared = compared
        self.equal = equal

    def __eq__(self, other):
        self.compared.append(self)
        return self.equal

    __hash__ = object.__hash__


def test_unit_modified_does_not_compare_units():
    compared = []
    units = [_ComparedUnit(compared) for _ in range(5)]
    controller = _controller()
    controller.store = _UnitsStore(units)
    modified_calls = []
    controller.set_modified = modified_calls.append

    controller._unit_modified(None, units[-1])

    assert modified_calls == [True]
    assert compared == []


def test_select_unit_does_not_compare_units():
    compared = []
    units = [_ComparedUnit(compared) for _ in range(5)]
    controller = _controller()
    controller.store = _UnitsStore(units)
    controller.cursor = SimpleNamespace(deref=lambda: units[0], index=0)

    controller.select_unit(units[3])

    assert controller.cursor.index == 3
    assert compared == []


def test_select_unit_does_not_select_an_equal_unit_from_a_replaced_store():
    compared = []
    units = [_ComparedUnit(compared), _ComparedUnit(compared, equal=True)]
    controller = _controller()
    controller.store = _UnitsStore(units)
    controller.cursor = SimpleNamespace(deref=lambda: units[0], index=None)

    controller.select_unit(_ComparedUnit(compared, equal=True))

    assert controller.cursor.index == 0


def test_unit_done_updates_the_stats_without_comparing_units():
    compared = []
    units = [_ComparedUnit(compared) for _ in range(5)]
    controller, emitted = _unit_done_controller(units, cursor_unit=units[0])

    controller._unit_done(None, units[3], True)

    assert controller.store.updated == [3]
    assert compared == []


def test_unit_modified_ignores_an_equal_unit_from_a_replaced_store():
    compared = []
    controller = _controller()
    controller.store = _UnitsStore([_ComparedUnit(compared, equal=True)])
    modified_calls = []
    controller.set_modified = modified_calls.append

    controller._unit_modified(None, _ComparedUnit(compared, equal=True))

    assert modified_calls == []


# _unit_done() #


class _StatsStore(_UnitsStore):
    def __init__(self, units, changed, checks_changed=False):
        super().__init__(units)
        self.units = units
        self.stats = {'total': list(range(len(units)))}
        self.changed = changed
        self.checks_changed = checks_changed
        self.updated = []
        self.rechecked = []

    def update_unit_stats(self, index):
        self.updated.append(index)
        return self.changed

    def update_unit_checks(self, index):
        self.rechecked.append(index)
        return self.checks_changed


def _unit_done_controller(units, changed=True, cursor_unit=None, checks_changed=False):
    controller = _controller()
    controller.store = _StatsStore(units, changed, checks_changed)
    controller.cursor = SimpleNamespace(deref=lambda: cursor_unit, index=0)
    emitted = []
    controller.connect('stats-changed', lambda c: emitted.append(True))
    controller.connect('checks-changed', lambda c: emitted.append('checks'))
    return controller, emitted


def test_unit_done_updates_the_current_units_stats_and_emits_stats_changed():
    units = [object(), object()]
    controller, emitted = _unit_done_controller(units, cursor_unit=units[0])

    controller._unit_done(None, units[0], True)

    assert controller.store.updated == [0]
    assert emitted == [True]


def test_unit_done_finds_a_unit_the_cursor_already_left():
    units = [object(), object()]
    controller, _emitted = _unit_done_controller(units, cursor_unit=units[0])

    controller._unit_done(None, units[1], True)

    assert controller.store.updated == [1]


def test_unit_done_rechecks_the_unit_and_emits_checks_changed():
    units = [object(), object()]
    controller, emitted = _unit_done_controller(
        units, changed=False, cursor_unit=units[1], checks_changed=True
    )
    controller.cursor.index = 1

    controller._unit_done(None, units[1], True)

    assert controller.store.rechecked == [1]
    assert emitted == ['checks']


def test_unit_done_does_not_recheck_an_unmodified_unit():
    units = [object()]
    controller, emitted = _unit_done_controller(
        units, changed=False, cursor_unit=units[0], checks_changed=True
    )

    controller._unit_done(None, units[0], False)

    assert controller.store.rechecked == []
    assert emitted == []


def test_unit_done_without_a_state_change_emits_nothing():
    units = [object()]
    controller, emitted = _unit_done_controller(units, changed=False, cursor_unit=units[0])

    controller._unit_done(None, units[0], False)

    assert emitted == []


class _CheckedStore(_StatsStore):
    checker = object()

    def get_checker(self):
        return self.checker

    def update_unit_checks(self, index, failures=None):
        self.rechecked.append((index, failures))
        return self.checks_changed


def _unit_checked_controller(units, cursor_unit, checks_changed=True):
    controller, emitted = _unit_done_controller(units, cursor_unit=cursor_unit)
    controller.store = _CheckedStore(units, False, checks_changed)
    return controller, emitted


def test_unit_checked_passes_a_modified_units_failures_on_and_emits_checks_changed():
    unit = SimpleNamespace(_modified=True)
    controller, emitted = _unit_checked_controller([unit], unit)

    controller._on_unit_checked(None, unit, controller.store.checker, {'endpunc': 'msg'})

    assert controller.store.rechecked == [(0, {'endpunc': 'msg'})]
    assert emitted == ['checks']


def test_unit_checked_ignores_a_unit_without_unsaved_typing():
    # The checker also runs on arriving at a unit.
    unit = SimpleNamespace(_modified=False)
    controller, emitted = _unit_checked_controller([unit], unit)

    controller._on_unit_checked(None, unit, controller.store.checker, {})

    assert controller.store.rechecked == []
    assert emitted == []


def test_unit_checked_ignores_failures_from_another_checker():
    unit = SimpleNamespace(_modified=True)
    controller, emitted = _unit_checked_controller([unit], unit)

    controller._on_unit_checked(None, unit, object(), {})

    assert controller.store.rechecked == []


def test_unit_checked_with_no_file_open_does_nothing():
    controller = _controller()

    controller._on_unit_checked(None, SimpleNamespace(_modified=True), None, {})  # must not raise


def test_unit_done_with_no_file_open_does_nothing():
    controller = _controller()

    controller._unit_done(None, object(), True)  # must not raise


def test_arriving_marks_the_moves_made_inside():
    controller = StoreController.__new__(StoreController)
    seen = []

    with controller.arriving('step'):
        seen.append(controller.arrival)
        with controller.arriving('jump'):
            seen.append(controller.arrival)
        seen.append(controller.arrival)

    assert seen == ['step', 'jump', 'step']
    assert controller.arrival is None


def test_arriving_ends_when_the_move_raises():
    controller = StoreController.__new__(StoreController)

    with pytest.raises(ValueError), controller.arriving('click'):
        raise ValueError

    assert controller.arrival is None
