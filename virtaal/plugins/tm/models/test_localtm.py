#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import io
import logging
import os
import signal
import socket
import sys
import threading
from types import SimpleNamespace

import pytest
from gi.repository import GLib, GObject, Gtk
from translate.storage import pypo, xliff

from virtaal.common import SignalTracker, pan_app
from virtaal.common.platform import Platform
from virtaal.plugins.tm._testhelpers import fake_controller
from virtaal.plugins.tm.models import localtm
from virtaal.plugins.tm.models.localtm import TMModel
from virtaal.support import helperprocess, tmdb, tmlaunch


def test_destroy_uses_sigterm_on_posix(monkeypatch):
    monkeypatch.setattr(localtm, 'platform', Platform(os_name='posix'))
    killed = []
    monkeypatch.setattr(localtm.os, 'kill', lambda pid, sig: killed.append((pid, sig)))

    model = TMModel.__new__(TMModel)
    model.tmserver = SimpleNamespace(pid=12345, poll=lambda: None)
    model._signal_tracker = SignalTracker()

    model.destroy()

    assert killed == [(12345, signal.SIGTERM)]
    assert model.tmserver is None


def test_destroy_accepts_a_server_reaped_after_poll(monkeypatch):
    # poll() is None while another thread's wait() holds the lock.
    monkeypatch.setattr(localtm, 'platform', Platform(os_name='posix'))

    def kill(pid, sig):
        raise ProcessLookupError(3, 'No such process')

    monkeypatch.setattr(localtm.os, 'kill', kill)
    model = TMModel.__new__(TMModel)
    model.tmserver = SimpleNamespace(pid=12345, poll=lambda: None)
    model._signal_tracker = SignalTracker()

    model.destroy()

    assert model.tmserver is None


def test_destroy_uses_terminateprocess_on_windows(monkeypatch):
    monkeypatch.setattr(localtm, 'platform', Platform(os_name='nt'))
    terminated = []

    class _FakeKernel32:
        def TerminateProcess(self, handle, exit_code):
            terminated.append((handle, exit_code))

    class _FakeCtypes(SimpleNamespace):
        windll = SimpleNamespace(kernel32=_FakeKernel32())

    monkeypatch.setitem(sys.modules, 'ctypes', _FakeCtypes())

    model = TMModel.__new__(TMModel)
    model.tmserver = SimpleNamespace(_handle=999, poll=lambda: None)
    model._signal_tracker = SignalTracker()

    model.destroy()

    assert terminated == [(999, -1)]


def test_destroy_leaves_alone_a_server_that_exited(monkeypatch):
    # The thread reading its output reaped it: its PID may be reused.
    monkeypatch.setattr(localtm, 'platform', Platform(os_name='posix'))
    killed = []
    monkeypatch.setattr(localtm.os, 'kill', lambda pid, sig: killed.append((pid, sig)))
    model = TMModel.__new__(TMModel)
    model.tmserver = SimpleNamespace(pid=12345, poll=lambda: 1)
    model._signal_tracker = SignalTracker()

    model.destroy()

    assert killed == []
    assert model.tmserver is None


def _model_with_config(bind='localhost', port=55555, tmdb='/tmp/tm.db'):
    model = TMModel.__new__(TMModel)
    model.config = {'tmserver_bind': bind, 'tmserver_port': port, 'tmdb': tmdb}
    return model


# _set_aside_damaged_tmdb(): a damaged tm.db gave no suggestions (#4710) #


def _controller_with_view(shown):
    view = SimpleNamespace(show_tm_recovery_notice=shown.append)
    return SimpleNamespace(main_controller=SimpleNamespace(view=view))


def test_a_damaged_tm_database_is_kept_aside_and_the_user_told(tmp_path):
    tm_db = tmp_path / 'tm.db'
    tm_db.write_bytes(b'garbage' * 1000)
    model = _model_with_config(tmdb=str(tm_db))
    shown = []

    model._set_aside_damaged_tmdb(_controller_with_view(shown))

    assert shown == [str(tmp_path / 'tm-damaged.db')]
    assert (tmp_path / 'tm-damaged.db').read_bytes() == b'garbage' * 1000
    assert not tm_db.exists()


def test_a_readable_tm_database_is_left_alone(tmp_path):
    tm_db = tmp_path / 'tm.db'
    tm_db.write_bytes(b'')  # SQLite's empty database
    model = _model_with_config(tmdb=str(tm_db))
    shown = []

    model._set_aside_damaged_tmdb(_controller_with_view(shown))

    assert shown == []
    assert tm_db.exists()


# _build_tmserver_command() #


def _fake_controller(min_quality=75, max_matches=3):
    return SimpleNamespace(min_quality=min_quality, max_matches=max_matches)


def test_build_tmserver_command_uses_run_module_when_frozen(monkeypatch):
    monkeypatch.setattr(helperprocess, 'platform', Platform(frozen=True))
    model = _model_with_config()

    command = model._build_tmserver_command(55555, _fake_controller())

    assert command[:3] == [sys.executable, '--run-module', 'virtaal.support.tmserver']


def test_build_tmserver_command_uses_module_flag_when_not_frozen(monkeypatch):
    monkeypatch.setattr(helperprocess, 'platform', Platform(frozen=False))
    model = _model_with_config()

    command = model._build_tmserver_command(55555, _fake_controller())

    assert command[:3] == [sys.executable, '-m', 'virtaal.support.tmserver']


def test_build_tmserver_command_includes_bind_port_db_and_controller_settings(monkeypatch):
    monkeypatch.setattr(helperprocess, 'platform', Platform(frozen=False))
    model = _model_with_config(bind='127.0.0.1', port=55555, tmdb='/tmp/tm.db')

    command = model._build_tmserver_command(55555, _fake_controller(min_quality=80, max_matches=5))

    assert '-b' in command and command[command.index('-b') + 1] == '127.0.0.1'
    assert '-p' in command and command[command.index('-p') + 1] == '55555'
    assert '-d' in command and command[command.index('-d') + 1] == '/tmp/tm.db'
    assert '--min-similarity=80' in command
    assert '--max-candidates=5' in command


def test_build_tmserver_command_keeps_to_raw_text_without_abstract_placeables(monkeypatch):
    monkeypatch.setattr(helperprocess, 'platform', Platform(frozen=False))
    model = _model_with_config()
    controller = _fake_controller()

    assert '--raw-quality' not in model._build_tmserver_command(55555, controller)
    controller.abstract_placeables = False
    assert '--raw-quality' in model._build_tmserver_command(55555, controller)


def test_build_tmserver_command_appends_debug_flag_when_pan_app_debug(monkeypatch):
    monkeypatch.setattr(helperprocess, 'platform', Platform(frozen=False))
    monkeypatch.setattr(pan_app, 'DEBUG', True)
    model = _model_with_config()

    command = model._build_tmserver_command(55555, _fake_controller())

    assert command[-1] == '--debug'


def test_build_tmserver_command_omits_debug_flag_by_default(monkeypatch):
    monkeypatch.setattr(helperprocess, 'platform', Platform(frozen=False))
    monkeypatch.setattr(pan_app, 'DEBUG', False)
    model = _model_with_config()

    command = model._build_tmserver_command(55555, _fake_controller())

    assert '--debug' not in command


# _launch_tmserver() #


def test_launch_tmserver_starts_the_server_with_no_client_until_it_listens(monkeypatch):
    model = _model_with_config()
    process = SimpleNamespace(stdout=io.BytesIO())
    monkeypatch.setattr(tmlaunch, 'start', lambda command: (process, 'the-token'))
    waits = []
    waited = threading.Event()
    monkeypatch.setattr(
        TMModel, '_wait_for_tmserver', lambda self, *args: waits.append(args) or waited.set()
    )

    model._launch_tmserver(['the', 'command'])

    assert model.tmserver is process
    assert model.tmclient is None
    assert waited.wait(10)
    assert waits == [(process, 'the-token')]


def test_launch_tmserver_logs_and_reraises_on_oserror(monkeypatch, caplog):
    model = _model_with_config()

    def raise_oserror(command):
        raise OSError('boom')

    monkeypatch.setattr(tmlaunch, 'start', raise_oserror)

    with pytest.raises(OSError):
        model._launch_tmserver(['the', 'command'])
    assert 'Failed to start TM server' in caplog.text


def _waiting_model(monkeypatch, output):
    """A model whose server printed C{output}; idle callbacks run at once."""
    model = _model_with_config()
    model.tmclient = None
    process = SimpleNamespace(stdout=io.BytesIO(output), waited=[])
    process.wait = lambda: process.waited.append(True)
    model.tmserver = process
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args) and None)
    monkeypatch.setattr(
        'virtaal.support.tmclient.TMClient',
        lambda url, token: SimpleNamespace(url=url, token=token),
    )
    return model


def test_wait_for_tmserver_connects_to_the_url_the_server_reports(monkeypatch):
    model = _waiting_model(monkeypatch, b'noise\nhttp://[::1]:49200/tmserver\nmore\n')

    model._wait_for_tmserver(model.tmserver, 'the-token')

    assert model.tmclient == SimpleNamespace(url='http://[::1]:49200/tmserver', token='the-token')
    # Read to the end: a full pipe would stop the server. Then reaped.
    assert model.tmserver.stdout.read() == b''
    assert model.tmserver.waited == [True]


def test_wait_for_tmserver_leaves_local_tm_off_when_the_server_exits_unlistening(
    monkeypatch, caplog
):
    model = _waiting_model(monkeypatch, b'')

    with caplog.at_level(logging.WARNING):
        model._wait_for_tmserver(model.tmserver, 'the-token')

    assert model.tmclient is None
    assert "didn't start" in caplog.text


def test_wait_for_tmserver_ignores_a_server_stopped_since(monkeypatch):
    model = _waiting_model(monkeypatch, b'http://127.0.0.1:49200/tmserver\n')
    process = model.tmserver
    model.tmserver = None

    model._wait_for_tmserver(process, 'the-token')

    assert model.tmclient is None


def _starting_model(monkeypatch):
    """A model whose server hasn't said where it listens yet."""
    model = _model_with_config()
    model.PREFETCH_MAX = 2
    model.tmclient = None
    model.tmserver = 'the-process'
    model._held_queries = []
    sent = []
    for name in ('_request', 'upload_store'):
        monkeypatch.setattr(
            localtm.remotetm.TMModel,
            name,
            lambda self, *args, name=name: sent.append((name, *args)),
        )
    monkeypatch.setattr(localtm, '_saved_units', lambda store_controller: (store_controller, []))
    monkeypatch.setattr(TMModel, '_sync', lambda self, key, units: sent.append(('push_store', key)))
    monkeypatch.setattr(
        'virtaal.support.tmclient.TMClient', lambda url, token: SimpleNamespace(url=url)
    )
    return model, sent


def test_lookups_and_a_save_wait_for_the_server(monkeypatch):
    model, sent = _starting_model(monkeypatch)

    for query_str in ('old', 'cat', 'dog', 'owl', 'dog'):
        model._request(query_str)
    model.push_store('the-first-save')
    model.push_store('the-store')
    model.upload_store('the-store')

    assert sent == []
    model._tmserver_started('the-process', 'http://127.0.0.1:5/tmserver', 'the-token')
    # The latest unit and the two preloaded after it; the latest save.
    assert sent == [
        ('push_store', 'the-store'),
        ('_request', 'cat'),
        ('_request', 'owl'),
        ('_request', 'dog'),
    ]
    model._request('emu')
    assert sent[-1] == ('_request', 'emu')


def test_a_files_held_save_and_requests_outlive_its_closing(monkeypatch, tmp_path):
    # #5470: the server listened after the file had closed.
    model = _pushing_model()
    model.tmclient = None
    model.tmserver = 'the-process'
    model._held_queries = []
    asked = []

    class Client:
        def __init__(self, url, token):
            pass

        def __getattr__(self, name):
            return lambda path, *args: asked.append((name, path)) and None

    monkeypatch.setattr('virtaal.support.tmclient.TMClient', Client)
    filename = str(tmp_path / 'af.po')
    store_controller = _store_controller(PO, filename)
    errors = []
    model.push_store(store_controller)
    model.store_status(store_controller, None, lambda: errors.append('status'))
    model.set_exclude(store_controller, True, None, lambda: errors.append('exclude'))
    store_controller.store = None

    model._tmserver_started('the-process', 'http://127.0.0.1:5/tmserver', 'the-token')

    path = os.path.realpath(filename)
    assert asked == [('add_store', path), ('store_info', path), ('set_exclude', path)]
    # This client sends nothing, so each says it failed.
    assert errors == ['status', 'exclude']


def test_a_held_lookup_needs_no_wait(monkeypatch):
    model, _sent = _starting_model(monkeypatch)
    model._request('cat')

    assert model.has_cached('cat')
    assert not model.has_cached('dog')


def test_nothing_waits_once_the_server_exits_unlistening(monkeypatch):
    model, sent = _starting_model(monkeypatch)
    model._request('cat')
    model.push_store('the-store')

    model._tmserver_started('the-process', None, 'the-token')
    model._request('dog')
    model.push_store('the-store')

    assert sent == []
    assert model._held_queries is None and model._held_save is None
    # No lookup will be sent: none to wait for.
    assert model.has_cached('emu')


def _unchecked_model(**config):
    model = TMModel.__new__(TMModel)
    model.config = dict(TMModel.default_config, **config)
    return model


@pytest.mark.parametrize(
    'host', ['', '  ', 'no-such-host.invalid', 'h\x00st', 'hôst.\u202e', '1.5', '8.8.8.8']
)
def test_check_config_replaces_a_host_that_cant_be_used(host, caplog):
    # #4340: each port tried looked the host up again, blocking start-up.
    model = _unchecked_model(tmserver_bind=host)

    model._check_config()

    assert model.config['tmserver_bind'] == 'localhost'
    assert "can't be used" in caplog.text


def test_check_config_notes_the_host_it_replaced():
    # Start-up lists it (#4358).
    model = _unchecked_model(tmserver_bind='no-such-host.invalid')

    model._check_config()

    assert pan_app.reset_settings == ['tmserver_bind']


def test_check_config_keeps_a_usable_host():
    model = _unchecked_model(tmserver_bind='127.0.0.1')

    model._check_config()

    assert model.config['tmserver_bind'] == '127.0.0.1'
    assert pan_app.reset_settings == []


def test_check_config_puts_a_relative_tm_database_in_the_config_folder():
    model = _unchecked_model(tmdb='tm.db')

    model._check_config()

    assert model.config['tmdb'] == os.path.join(pan_app.get_config_dir(), 'tm.db')


def test_check_config_keeps_an_absolute_tm_database(tmp_path):
    model = _unchecked_model(tmdb=str(tmp_path / 'tm.db'))

    model._check_config()

    assert model.config['tmdb'] == str(tmp_path / 'tm.db')


@pytest.mark.parametrize('port', ['', 'abc', '0', '-1', '65536', '99999999999999999999'])
def test_check_config_replaces_an_unusable_port(port):
    model = _unchecked_model(tmserver_port=port)

    model._check_config()

    assert model.config['tmserver_port'] == 55555


# push_store(): a save syncs the file into the local TM.


class _Request:
    """A request whose outcome a test emits."""

    def __init__(self):
        self.handlers = {}

    def connect(self, signal, func):
        self.handlers.setdefault(signal, []).append(func)

    def emit(self, signal, *args):
        for func in self.handlers.get(signal, []):
            func(self, *args)


def _pushing_model():
    model = TMModel.__new__(TMModel)
    GObject.GObject.__init__(model)
    model.source_lang = 'en'
    model.target_lang = 'af'
    model.cache = {'stale': 'entry'}
    model._excluded = {}
    model.sent = []
    model.requests = []

    def add_store(*args):
        model.sent.append(args)
        model.requests.append(_Request())
        return model.requests[-1]

    model.tmclient = SimpleNamespace(add_store=add_store)
    return model


def _store_controller(po, filename, bundle=None, member=None):
    store = pypo.pofile.parsestring(po)
    return SimpleNamespace(
        store=SimpleNamespace(get_units=lambda: store.units, get_filename=lambda: filename),
        get_bundle_filename=lambda: bundle,
        # A bundle's file is extracted to a temporary one.
        project=SimpleNamespace(get_proj_filename={filename: member}.__getitem__),
    )


PO = (
    b'msgid "Open"\nmsgstr "Maak oop"\n\n'
    b'#, fuzzy\nmsgid "Close"\nmsgstr "Maak toe"\n\n'
    b'msgctxt "menu"\nmsgid "Quit"\nmsgstr "Verlaat"\n\n'
    b'msgid "Save"\nmsgstr ""\n'
)


def test_push_store_syncs_the_files_translated_units_by_key(tmp_path):
    model = _pushing_model()
    (tmp_path / 'sub').mkdir()

    model.push_store(_store_controller(PO, os.path.join(str(tmp_path), 'sub', '..', 'af.po')))

    ((path, body, source_lang, target_lang),) = model.sent
    assert path == os.path.realpath(tmp_path / 'af.po')
    assert (source_lang, target_lang) == ('en', 'af')
    assert body['replace'] is True
    assert body['member'] == ''
    assert body['units'] == [
        {'source': 'Open', 'target': 'Maak oop', 'context': '', 'key': 'Open'},
        {'source': 'Quit', 'target': 'Verlaat', 'context': 'menu', 'key': 'menu\x04Quit'},
    ]
    assert model.cache == {}


XLIFF = (
    b'<?xml version="1.0" encoding="UTF-8"?>\n'
    b'<xliff version="1.2" xmlns="urn:oasis:names:tc:xliff:document:1.2">'
    b'<file original="a" source-language="en" target-language="af" datatype="plaintext"><body>'
    b'<trans-unit id="1" approved="yes"><source>Click <g id="1">here</g></source>'
    b'<target>Klik <g id="1">hier</g></target></trans-unit>'
    b'<trans-unit id="2" approved="yes"><source>Close</source><target>Maak toe</target></trans-unit>'
    b'</body></file></xliff>'
)


def test_push_store_sends_an_xliff_units_inline_codes(tmp_path):
    model = _pushing_model()
    store = xliff.xlifffile.parsestring(XLIFF)
    store_controller = _store_controller(PO, str(tmp_path / 'af.xlf'))
    store_controller.store.get_units = lambda: store.units

    model.push_store(store_controller)

    ((_path, body, _source_lang, _target_lang),) = model.sent
    assert body['units'] == [
        {
            'source': 'Click here',
            'target': 'Klik hier',
            'context': '',
            'key': 'a\x041',
            'source_markup': 'Click <g id="1">here</g>',
            'target_markup': 'Klik <g id="1">hier</g>',
        },
        {'source': 'Close', 'target': 'Maak toe', 'context': '', 'key': 'a\x042'},
    ]


def test_push_store_keys_a_bundles_file_by_the_bundle_and_its_name(tmp_path):
    model = _pushing_model()
    bundle = str(tmp_path / 'project.zip')

    model.push_store(
        _store_controller(PO, '/tmp/extracted/doc.po', bundle=bundle, member='af/doc.po')
    )

    ((path, body, _source_lang, _target_lang),) = model.sent
    assert path == os.path.realpath(bundle)
    # Its path in the bundle: another folder's doc.po is another file.
    assert body['member'] == 'af/doc.po'


@pytest.mark.parametrize('outcome', ['http-success', 'http-server-error', 'http-failed'])
def test_a_save_during_the_files_sync_waits_for_it(tmp_path, outcome):
    model = _pushing_model()
    filename = str(tmp_path / 'af.po')
    other = str(tmp_path / 'other.po')

    model.push_store(_store_controller(PO, filename))
    model.push_store(_store_controller(PO.replace(b'"Maak oop"', b'"Open dit"'), filename))
    model.push_store(_store_controller(PO.replace(b'"Maak oop"', b'"Oop"'), filename))
    model.push_store(_store_controller(PO, other))
    # The first sync of each file is sent; the later saves wait.
    assert [path for path, *_rest in model.sent] == [filename, other]

    model.requests[0].emit(outcome, 'reply')

    # Only the latest save follows, once.
    assert len(model.sent) == 3
    assert model.sent[2][1]['units'][0]['target'] == 'Oop'
    model.requests[2].emit(outcome, 'reply')
    model.push_store(_store_controller(PO, filename))
    assert len(model.sent) == 4


def test_saving_twice_replaces_a_changed_translation_on_the_server(tmp_path, monkeypatch):
    from virtaal.support import test_tmserver, tmclient

    app, port = test_tmserver._start_server(tmp_path / 'tm.db')
    try:
        model = _pushing_model()
        model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % port, test_tmserver.TOKEN)
        requests = []
        monkeypatch.setattr(model.tmclient, 'add', lambda request: requests.append(request) or True)
        filename = str(tmp_path / 'af.po')

        for po in (PO, PO.replace(b'"Maak oop"', b'"Open dit"').replace(b'"Verlaat"', b'""')):
            model.push_store(_store_controller(po, filename))
            requests[-1].curl.perform()
            requests[-1].handle_result()

        matches = app.tmdb.translate_unit('Open', 'en', 'af')
        assert [m['target'] for m in matches] == ['Open dit']
        assert app.tmdb.translate_unit('Quit', 'en', 'af') == []
        assert app.tmdb.store_stats(os.path.realpath(filename), 'en', 'af')['units'] == 1
    finally:
        while test_tmserver._servers:
            test_tmserver._servers.pop().stop()


# import_file(): a file chosen by the user goes into the local TM.

TMX = b'''<?xml version="1.0" encoding="utf-8"?>
<tmx version="1.4"><header srclang="en" adminlang="en" datatype="plaintext"
 segtype="sentence" creationtool="test" creationtoolversion="1" o-tmf="test"/>
<body>
<tu><tuv xml:lang="en"><seg>Open file</seg></tuv><tuv xml:lang="de"><seg>Datei offnen</seg></tuv></tu>
<tu><tuv xml:lang="en"><seg>Close file</seg></tuv><tuv xml:lang="de"><seg>Datei schliessen</seg></tuv></tu>
</body></tmx>
'''


@pytest.fixture
def importing_model(tmp_path, monkeypatch):
    """A model talking to a real server; returns (model, app, send) where
    send() completes the request import_file() queued."""
    from virtaal.support import test_tmserver, tmclient

    app, port = test_tmserver._start_server(tmp_path / 'tm.db')
    model = _pushing_model()
    model._generation = 0
    model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % port, test_tmserver.TOKEN)
    requests = []
    monkeypatch.setattr(model.tmclient, 'add', lambda request: requests.append(request) or True)

    def send():
        request = requests.pop()
        try:
            request.curl.perform()
        except Exception as e:
            request.emit('http-failed', str(e))
            return
        request.handle_result()

    yield model, app, send
    while test_tmserver._servers:
        test_tmserver._servers.pop().stop()


def _import(model, path):
    """[('done', path, added)], with the skipped rows as a 4th item if any."""
    results = []

    def done(path, added, skipped):
        results.append(('done', path, added) + ((skipped,) if skipped else ()))

    model.import_file(str(path), done, lambda path: results.append(('error', path)))
    return results


def test_import_file_adds_a_tmx_under_its_own_languages(tmp_path, importing_model):
    model, app, send = importing_model
    (tmp_path / 'sub').mkdir()
    tmx = tmp_path / 'memory.tmx'
    tmx.write_bytes(TMX)

    results = _import(model, tmp_path / 'sub' / '..' / 'memory.tmx')
    send()

    assert results == [('done', os.path.realpath(tmx), 2)]
    assert app.tmdb.translate_unit('Open file', 'en', 'de')[0]['target'] == 'Datei offnen'
    assert app.tmdb.translate_unit('Open file', 'en', 'af') == []
    stats = app.tmdb.store_stats(os.path.realpath(tmx), 'en', 'de')
    assert stats['kind'] == tmdb.STORE_IMPORTED
    assert model.cache == {}
    assert model._generation == 1


def test_import_file_files_a_po_without_languages_under_the_current_pair(tmp_path, importing_model):
    model, app, send = importing_model
    po = tmp_path / 'af.po'
    po.write_bytes(PO)

    results = _import(model, po)
    send()

    assert results == [('done', os.path.realpath(po), 2)]
    assert app.tmdb.translate_unit('Quit', 'en', 'af')[0]['target'] == 'Verlaat'


def test_import_file_counts_a_glossarys_unreadable_rows(tmp_path, importing_model):
    from virtaal.support.test_ms_glossary import glossary_csv

    model, _app, send = importing_model
    glossary = tmp_path / 'af-ZA-csv-Example.csv'
    glossary.write_bytes(glossary_csv())

    results = _import(model, glossary)
    send()

    assert results == [('done', os.path.realpath(glossary), 4, 2)]


def test_importing_a_file_again_adds_nothing(tmp_path, importing_model):
    model, _app, send = importing_model
    po = tmp_path / 'af.po'
    po.write_bytes(PO)
    _import(model, po)
    send()

    results = _import(model, po)
    send()

    assert results == [('done', os.path.realpath(po), 0)]


def test_importing_a_changed_file_counts_its_new_translations(tmp_path, importing_model):
    model, app, send = importing_model
    po = tmp_path / 'af.po'
    po.write_bytes(PO)
    _import(model, po)
    send()
    po.write_bytes(PO.replace(b'"Maak oop"', b'"Open dit"'))

    results = _import(model, po)
    send()

    assert results == [('done', os.path.realpath(po), 1)]
    assert [m['target'] for m in app.tmdb.translate_unit('Open', 'en', 'af')] == ['Open dit']


@pytest.mark.parametrize(
    'content', [None, b'', b'<tmx>broken'], ids=['missing', 'empty', 'unreadable']
)
def test_import_file_reports_a_file_it_cant_import(tmp_path, importing_model, content):
    model, app, send = importing_model
    path = tmp_path / 'memory.tmx'
    if content is not None:
        path.write_bytes(content)

    results = _import(model, path)
    if content:
        send()

    assert results == [('error', os.path.realpath(path))]
    assert model.cache == {'stale': 'entry'}


def test_import_file_reports_a_server_that_doesnt_answer(tmp_path, importing_model):
    model, _app, _send = importing_model
    from virtaal.support import tmclient

    model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % _closed_port())
    requests = []
    model.tmclient.add = lambda request: requests.append(request) or True
    po = tmp_path / 'af.po'
    po.write_bytes(PO)

    results = _import(model, po)
    try:
        requests[0].curl.perform()
    except Exception as e:
        requests[0].emit('http-failed', str(e))

    assert results == [('error', os.path.realpath(po))]


def test_import_file_reports_a_full_queue(tmp_path):
    model = _pushing_model()
    model.tmclient = SimpleNamespace(import_file=lambda *a: None)
    po = tmp_path / 'af.po'
    po.write_bytes(PO)

    assert _import(model, po) == [('error', os.path.realpath(po))]


def _closed_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.mark.parametrize('reply', ['not JSON', '[]'])
def test_import_file_reports_a_reply_it_cant_read(tmp_path, reply):
    model = _pushing_model()
    model.tmclient.import_file = lambda *args: (
        model.requests.append(_Request()) or model.requests[-1]
    )
    po = tmp_path / 'af.po'
    po.write_bytes(PO)

    results = _import(model, po)
    model.requests[-1].emit('http-success', reply)

    assert results == [('error', os.path.realpath(po))]
    assert model.cache == {'stale': 'entry'}


def test_imports_and_saves_of_one_file_go_one_at_a_time(tmp_path):
    model = _pushing_model()
    imported = []

    def import_file(*args):
        imported.append(args[0])
        model.requests.append(_Request())
        return model.requests[-1]

    model.tmclient.import_file = import_file
    po = tmp_path / 'af.po'
    po.write_bytes(PO)
    results = []

    def done(path, added, skipped):
        results.append(('done', added))

    model.push_store(_store_controller(PO, str(po)))
    for _ in range(2):
        model.import_file(str(po), done, lambda path: results.append(('error',)))
    model.push_store(_store_controller(PO.replace(b'"Maak oop"', b'"Oop"'), str(po)))
    assert (len(model.sent), imported) == (1, [])

    for expected in (1, 2):
        model.requests[-1].emit('http-success', '{"added": 1}')
        assert imported == [os.path.realpath(po)] * expected
    model.requests[-1].emit('http-success', '{"added": 1}')

    # Neither import is dropped; the later save follows them.
    assert results == [('done', 1), ('done', 1)]
    assert len(model.sent) == 2
    assert model.sent[1][1]['units'][0]['target'] == 'Oop'


def test_an_import_waits_for_the_server_to_start(tmp_path, importing_model, monkeypatch):
    model, app, send = importing_model
    client, model.tmclient = model.tmclient, None
    monkeypatch.setattr('virtaal.support.tmclient.TMClient', lambda url, token: client)
    model.tmserver = 'the-process'
    model._held_queries = []
    po = tmp_path / 'af.po'
    po.write_bytes(PO)

    results = _import(model, po)
    model.target_lang = 'de'
    assert results == []

    model._tmserver_started('the-process', client.base_url, 'the-token')
    send()

    assert results == [('done', os.path.realpath(po), 2)]
    # Under the pair it was chosen for.
    assert app.tmdb.translate_unit('Quit', 'en', 'af')[0]['target'] == 'Verlaat'


@pytest.mark.parametrize('starting', [True, False], ids=['never-starts', 'failed-before'])
def test_an_import_fails_when_the_server_never_starts(tmp_path, starting):
    model = _pushing_model()
    model.tmclient = None
    model.tmserver = 'the-process'
    model._held_queries = [] if starting else None
    po = tmp_path / 'af.po'
    po.write_bytes(PO)

    results = _import(model, po)
    if starting:
        assert results == []
        model._tmserver_started('the-process', None, 'the-token')

    assert results == [('error', os.path.realpath(po))]


# list_stores(), remove_store(), export_tmx(): the Local Translation Memory dialog's calls.


def _results():
    results = []
    return (
        results,
        (lambda *args: results.append(('done', *args))),
        (lambda: results.append(('error',))),
    )


def test_list_stores_gives_each_store_and_its_pairs(importing_model):
    model, app, send = importing_model
    app.tmdb.add_dict({'source': 'dog', 'target': 'hond', 'context': ''}, 'en', 'af')
    app.tmdb.sync_store('/gone/af.po', [{'source': 'cat', 'target': 'kat'}], 'en', 'af')
    results, done, error = _results()

    model.list_stores(done, error)
    send()

    ((_done, stores),) = results
    assert [(s['path'], s['exists'], s['pairs'][0]['units']) for s in stores] == [
        ('', None, 1),
        ('/gone/af.po', False, 1),
    ]


def test_remove_store_keeps_what_another_store_holds(importing_model):
    model, app, send = importing_model
    app.tmdb.sync_store('/a/af.po', [{'source': 'cat', 'target': 'kat'}], 'en', 'af')
    app.tmdb.sync_store(
        '/a/b.po',
        [{'source': 'cat', 'target': 'kat'}, {'source': 'dog', 'target': 'hond'}],
        'en',
        'af',
    )
    results, done, error = _results()

    model.remove_store('/a/b.po', '', 'en', 'af', done, error)
    send()

    assert results == [('done', 2)]
    assert app.tmdb.translate_unit('dog', 'en', 'af') == []
    assert app.tmdb.translate_unit('cat', 'en', 'af')[0]['target'] == 'kat'
    assert model.cache == {}
    assert model._generation == 1


def test_remove_store_reports_an_unknown_store(importing_model):
    model, _app, send = importing_model
    results, done, error = _results()

    model.remove_store('/nowhere.po', '', 'en', 'af', done, error)
    send()

    assert results == [('error',)]
    assert model.cache == {'stale': 'entry'}


@pytest.mark.parametrize(
    ('call', 'reply'),
    [
        ('list', 'not JSON'),
        ('list', '{}'),
        ('remove', 'not JSON'),
        ('remove', '[]'),
        ('remove', '{}'),
    ],
)
def test_the_dialogs_calls_report_a_reply_they_cant_read(call, reply):
    model = _pushing_model()
    request = _Request()
    model.tmclient.list_stores = lambda: request
    model.tmclient.remove_store = lambda *args: request
    results, done, error = _results()

    _DIALOG_CALLS[call](model, done, error)
    request.emit('http-success', reply)

    assert results == [('error',)]
    assert model.cache == {'stale': 'entry'}


def test_export_tmx_gives_the_pair_or_one_stores_entries(importing_model):
    from translate.storage import tmx

    model, app, send = importing_model
    app.tmdb.sync_store('/a/af.po', [{'source': 'cat', 'target': 'kat'}], 'en', 'af')
    app.tmdb.sync_store('/a/b.po', [{'source': 'dog', 'target': 'hond'}], 'en', 'af')
    results, done, error = _results()

    model.export_tmx('en', 'af', done, error)
    send()
    model.export_tmx('en', 'af', done, error, path='/a/b.po')
    send()

    assert [sorted(u.target for u in tmx.tmxfile(data).units) for _done, data in results] == [
        ['hond', 'kat'],
        ['hond'],
    ]


@pytest.mark.parametrize(
    'call, args',
    [
        ('list_stores', ()),
        ('remove_store', ('/a.po', '', 'en', 'af')),
        ('export_tmx', ('en', 'af')),
    ],
)
def test_store_calls_report_a_server_that_doesnt_answer(importing_model, call, args):
    model, _app, _send = importing_model
    from virtaal.support import tmclient

    model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % _closed_port())
    requests = []
    model.tmclient.add = lambda request: requests.append(request) or True
    results, done, error = _results()

    getattr(model, call)(*args, done, error)
    try:
        requests[0].curl.perform()
    except Exception as e:
        requests[0].emit('http-failed', str(e))

    assert results == [('error',)]


@pytest.mark.parametrize('call', ['list_stores', 'remove_store', 'export_tmx'])
def test_store_calls_report_a_full_queue(call):
    model = _pushing_model()
    model.tmclient = SimpleNamespace(**{call: lambda *a: None})
    results, done, error = _results()
    args = {
        'list_stores': (),
        'remove_store': ('/a.po', '', 'en', 'af'),
        'export_tmx': ('en', 'af'),
    }

    getattr(model, call)(*args[call], done, error)

    assert results == [('error',)]


_DIALOG_CALLS = {
    'list': lambda model, done, error: model.list_stores(done, error),
    'remove': lambda model, done, error: model.remove_store(
        '/a/af.po', '', 'en', 'af', done, error
    ),
    'export': lambda model, done, error: model.export_tmx('en', 'af', done, error),
}


@pytest.mark.parametrize('call', _DIALOG_CALLS)
def test_the_dialogs_calls_wait_for_the_server_to_start(importing_model, monkeypatch, call):
    model, app, send = importing_model
    app.tmdb.sync_store('/a/af.po', [{'source': 'cat', 'target': 'kat'}], 'en', 'af')
    client, model.tmclient = model.tmclient, None
    monkeypatch.setattr('virtaal.support.tmclient.TMClient', lambda url, token: client)
    model.tmserver = 'the-process'
    model._held_queries = []
    results, done, error = _results()

    _DIALOG_CALLS[call](model, done, error)
    assert results == []
    model._tmserver_started('the-process', client.base_url, 'the-token')
    send()

    assert [r[0] for r in results] == ['done']


@pytest.mark.parametrize('call', _DIALOG_CALLS)
def test_the_dialogs_calls_fail_without_a_server(call):
    model = _pushing_model()
    model.tmclient = None
    results, done, error = _results()

    _DIALOG_CALLS[call](model, done, error)


# store_status(), set_exclude(): File > Add to Local TM on Save.


def _status(model, store_controller):
    results, done, error = _results()
    model.store_status(store_controller, done, error)
    return results


def test_store_status_of_a_file_the_tm_doesnt_know(tmp_path, importing_model):
    model, _app, send = importing_model
    store_controller = _store_controller(PO, str(tmp_path / 'af.po'))

    results = _status(model, store_controller)
    send()

    assert results == [('done', False, 0)]


def test_store_status_counts_what_a_saved_file_added_in_every_pair(tmp_path, importing_model):
    # Excluding it removes them all, so the confirmation counts them all.
    model, app, send = importing_model
    filename = str(tmp_path / 'af.po')
    app.tmdb.sync_store(filename, [{'source': 'cat', 'target': 'kat'}], 'en', 'af')
    app.tmdb.sync_store(filename, [{'source': 'cat', 'target': 'Katze'}], 'en', 'de')
    app.tmdb.sync_store(
        str(tmp_path / 'other.po'), [{'source': 'dog', 'target': 'hond'}], 'en', 'af'
    )

    results = _status(model, _store_controller(PO, filename))
    send()
    model.set_exclude(_store_controller(PO, filename), True, lambda: None, lambda: None)
    send()

    assert results == [('done', False, 2)]
    assert app.tmdb.translate_unit('cat', 'en', 'af') == []
    assert app.tmdb.translate_unit('cat', 'en', 'de') == []
    assert app.tmdb.translate_unit('dog', 'en', 'af')[0]['target'] == 'hond'


def test_excluding_a_file_removes_what_it_added_and_stops_its_saves(tmp_path, importing_model):
    model, app, send = importing_model
    filename = str(tmp_path / 'af.po')
    store_controller = _store_controller(PO, filename)
    app.tmdb.sync_store(filename, [{'source': 'Open', 'target': 'Maak oop'}], 'en', 'af')
    results, done, error = _results()

    model.set_exclude(store_controller, True, lambda: done(), error)
    send()

    assert results == [('done',)]
    assert app.tmdb.translate_unit('Open', 'en', 'af') == []
    assert model.cache == {}
    assert model._generation == 1
    results = _status(model, store_controller)
    send()
    assert results == [('done', True, 0)]
    model.tmclient.add_store = lambda *a: model.sent.append(a)
    model.push_store(store_controller)
    assert model.sent == []


def test_a_bundles_file_is_excluded_on_its_own(tmp_path, importing_model):
    model, app, send = importing_model
    bundle = str(tmp_path / 'project.zip')
    doc = _store_controller(PO, '/tmp/x/doc.po', bundle=bundle, member='doc.po')
    other = _store_controller(PO, '/tmp/x/other.po', bundle=bundle, member='other.po')

    model.set_exclude(doc, True, lambda: None, lambda: None)
    send()

    assert app.tmdb.store_stats(os.path.realpath(bundle), 'en', 'af', 'doc.po')['exclude']
    results = _status(model, other)
    send()
    assert results == [('done', False, 0)]
    results = _status(model, doc)
    send()
    assert results == [('done', True, 0)]


def test_a_file_let_in_again_is_added_by_its_next_save(tmp_path, importing_model, monkeypatch):
    model, app, send = importing_model
    filename = str(tmp_path / 'af.po')
    store_controller = _store_controller(PO, filename)
    model.set_exclude(store_controller, True, lambda: None, lambda: None)
    send()

    model.set_exclude(store_controller, False, lambda: None, lambda: None)
    send()
    model.push_store(store_controller)
    send()

    assert model._excluded == {(os.path.realpath(filename), ''): False}
    assert app.tmdb.translate_unit('Open', 'en', 'af')[0]['target'] == 'Maak oop'
    assert app.tmdb.store_stats(os.path.realpath(filename), 'en', 'af')['units'] == 2


def test_push_store_sends_when_the_files_state_is_unknown(tmp_path):
    model = _pushing_model()
    model._excluded = {(os.path.realpath(tmp_path / 'other.po'), ''): True}

    model.push_store(_store_controller(PO, str(tmp_path / 'af.po')))

    assert len(model.sent) == 1


@pytest.mark.parametrize('call', ['store_status', 'set_exclude'])
def test_exclude_calls_report_a_server_that_doesnt_answer(tmp_path, importing_model, call):
    model, _app, _send = importing_model
    from virtaal.support import tmclient

    model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % _closed_port())
    requests = []
    model.tmclient.add = lambda request: requests.append(request) or True
    results, done, error = _results()
    args = () if call == 'store_status' else (True,)

    getattr(model, call)(_store_controller(PO, str(tmp_path / 'af.po')), *args, done, error)
    try:
        requests[0].curl.perform()
    except Exception as e:
        requests[0].emit('http-failed', str(e))

    assert results == [('error',)]
    assert model._excluded == {}


@pytest.mark.parametrize('call, method', [('store_status', 'store_info'), ('set_exclude',) * 2])
def test_exclude_calls_report_a_full_queue(tmp_path, call, method):
    model = _pushing_model()
    model.tmclient = SimpleNamespace(**{method: lambda *a: None})
    results, done, error = _results()
    args = () if call == 'store_status' else (True,)

    getattr(model, call)(_store_controller(PO, str(tmp_path / 'af.po')), *args, done, error)

    assert results == [('error',)]


# A file opened with Virtaal is looked up before its server listens.


def _starting(importing_model, monkeypatch):
    model, app, send = importing_model
    client, model.tmclient = model.tmclient, None
    monkeypatch.setattr('virtaal.support.tmclient.TMClient', lambda url, token: client)
    model.tmserver = 'the-process'
    model._held_queries = []
    return model, app, send, client


def test_a_file_looked_up_before_the_server_listens_waits_for_it(
    tmp_path, importing_model, monkeypatch, caplog
):
    model, _app, send, client = _starting(importing_model, monkeypatch)
    caplog.set_level(logging.DEBUG)

    results = _status(model, _store_controller(PO, str(tmp_path / 'af.po')))
    assert results == []
    model._tmserver_started('the-process', client.base_url, 'the-token')
    send()

    assert results == [('done', False, 0)]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_excluding_a_file_before_the_server_listens_waits_for_it(
    tmp_path, importing_model, monkeypatch
):
    model, app, send, client = _starting(importing_model, monkeypatch)
    filename = str(tmp_path / 'af.po')
    results, done, error = _results()

    model.set_exclude(_store_controller(PO, filename), True, done, error)
    assert results == []
    model._tmserver_started('the-process', client.base_url, 'the-token')
    send()

    assert results == [('done',)]
    assert app.tmdb.store_stats(os.path.realpath(filename), 'en', 'af')['exclude']


def test_a_server_that_never_listens_fails_the_look_up_with_one_warning(tmp_path, caplog):
    model = _pushing_model()
    model.tmclient = None
    model.tmserver = 'the-process'
    model._held_queries = []
    caplog.set_level(logging.DEBUG)

    results = _status(model, _store_controller(PO, str(tmp_path / 'af.po')))
    model._tmserver_started('the-process', None, 'the-token')

    assert results == [('error',)]
    warnings = [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING]
    assert warnings == ["The local TM server didn't start"]


def test_a_failed_look_up_of_the_open_file_is_only_debug_logged(tmp_path, caplog):
    from virtaal.support import tmclient

    model = _pushing_model()
    model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % _closed_port())
    requests = []
    model.tmclient.add = lambda request: requests.append(request) or True
    caplog.set_level(logging.DEBUG)

    results = _status(model, _store_controller(PO, str(tmp_path / 'af.po')))
    try:
        requests[0].curl.perform()
    except Exception as e:
        requests[0].emit('http-failed', str(e))

    assert results == [('error',)]
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []
    assert "couldn't look up" in caplog.text


# Opening it: Configure… on the local TM in the sources dialog.


def test_the_local_tm_model_opens_the_dialog_from_configure(monkeypatch):
    monkeypatch.setattr(
        TMModel,
        'load_config',
        lambda self: setattr(self, 'config', dict(TMModel.default_config)),
    )
    monkeypatch.setattr(TMModel, '_check_config', lambda self: None)
    monkeypatch.setattr(TMModel, '_set_aside_damaged_tmdb', lambda self, controller: None)
    monkeypatch.setattr(TMModel, '_launch_tmserver', lambda self, command: None)
    controller = fake_controller()
    controller.min_quality, controller.max_matches = 75, 3
    controller.main_controller.store_controller = controller
    controller.main_controller.view = SimpleNamespace(main_window=Gtk.Window())
    model = TMModel('localtm', controller)
    shown = []
    from virtaal.plugins.tm.localtmdialog import LocalTMDialog

    monkeypatch.setattr(LocalTMDialog, 'show', lambda self: shown.append(self))
    parent = Gtk.Window()

    model.configure_func(parent)

    (dialog,) = shown
    assert dialog.model is model
    assert dialog.dialog.get_transient_for() is parent
    dialog.dialog.destroy()


def test_the_sources_dialog_offers_configure_only_while_the_local_tm_is_on(monkeypatch):
    from virtaal.views import backendselect

    model = SimpleNamespace(configure_func=lambda parent: None)
    runs = []

    class _SelectDialog:
        def __init__(self, **kwargs):
            pass

        def set_icon(self, icon):
            pass

        def connect(self, *args):
            pass

        def run(self, items):
            runs.append({item['data']['internal_name']: item['config'] for item in items})

    monkeypatch.setattr('virtaal.views.widgets.selectdialog.SelectDialog', _SelectDialog)
    for plugins in ({'localtm': model}, {}):
        plugin_controller = SimpleNamespace(
            _find_plugin_names=lambda: ['localtm'],
            get_plugin_info=lambda name: {'display_name': 'Local TM', 'description': ''},
            plugins=plugins,
        )
        backendselect.select_backends(
            SimpleNamespace(view=SimpleNamespace(main_window=Gtk.Window())),
            plugin_controller,
            {'disabled_models': []},
            'basetmmodel',
            'title',
            'message',
            (1, 1),
        )

    assert runs == [{'localtm': model.configure_func}, {'localtm': None}]
