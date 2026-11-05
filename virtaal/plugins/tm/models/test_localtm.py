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
import sys
import threading
from types import SimpleNamespace

import pytest
from gi.repository import GLib, GObject
from translate.storage import pypo

from virtaal.common import SignalTracker, pan_app
from virtaal.common.platform import Platform
from virtaal.plugins.tm.models import localtm
from virtaal.plugins.tm.models.localtm import TMModel
from virtaal.support import helperprocess, tmlaunch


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
    monkeypatch.setattr(
        TMModel, '_sync_store', lambda self, *args: sent.append(('push_store', *args))
    )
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


def test_check_config_keeps_a_usable_host():
    model = _unchecked_model(tmserver_bind='127.0.0.1')

    model._check_config()

    assert model.config['tmserver_bind'] == '127.0.0.1'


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
