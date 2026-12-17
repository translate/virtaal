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
from gi.repository import GLib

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
    for name in ('_request', 'push_store', 'upload_store'):
        monkeypatch.setattr(
            localtm.remotetm.TMModel,
            name,
            lambda self, *args, name=name: sent.append((name, *args)),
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
