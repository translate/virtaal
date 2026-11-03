#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import os
import signal
import socket
import sys
from types import SimpleNamespace

import pytest

from virtaal.common import SignalTracker, pan_app
from virtaal.common.platform import Platform
from virtaal.controllers.baseplugin import PluginUnsupported
from virtaal.plugins.tm.models import localtm
from virtaal.plugins.tm.models.localtm import TMModel, find_free_port
from virtaal.support import helperprocess
from virtaal.support.tmauth import TOKEN_ENV

# localtm.test_port is a production function, not a test - even a
# module-level alias here would make pytest try to collect and run it
# as one, since collection matches on the name "test_port" itself
# regardless of how it's bound. Call it as port_is_free() instead.
port_is_free = localtm.test_port


def test_test_port_true_for_a_free_port():
    # Bind a real socket to get an actually-unused ephemeral port,
    # then immediately free it - it's very unlikely (not proven
    # impossible) to be grabbed by anything else before test_port()
    # gets to it.
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('localhost', 0))
    port = s.getsockname()[1]
    s.close()

    assert port_is_free('localhost', port) is True


def test_test_port_false_for_an_occupied_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(('localhost', 0))
    port = s.getsockname()[1]
    try:
        assert port_is_free('localhost', port) is False
    finally:
        s.close()


def test_find_free_port_skips_an_occupied_port(monkeypatch):
    # Whether a real neighbouring port is free depends on the machine (it
    # made this flaky on Windows CI), so which ports are busy is set here;
    # test_port() itself is covered against real sockets above.
    monkeypatch.setattr(localtm, 'test_port', lambda host, port: port != 5000)
    # Try the occupied port first, rather than a random order.
    monkeypatch.setattr('random.shuffle', lambda ports: None)

    assert find_free_port('localhost', 5000, 5002) == 5001


def test_find_free_port_is_none_when_every_port_is_occupied(monkeypatch):
    monkeypatch.setattr(localtm, 'test_port', lambda host, port: False)

    assert find_free_port('localhost', 5000, 5002) is None


def test_destroy_uses_sigterm_on_posix(monkeypatch):
    monkeypatch.setattr(localtm, 'platform', Platform(os_name='posix'))
    killed = []
    monkeypatch.setattr(localtm.os, 'kill', lambda pid, sig: killed.append((pid, sig)))

    model = TMModel.__new__(TMModel)
    model.tmserver = SimpleNamespace(pid=12345)
    model._signal_tracker = SignalTracker()

    model.destroy()

    assert killed == [(12345, signal.SIGTERM)]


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
    model.tmserver = SimpleNamespace(_handle=999)
    model._signal_tracker = SignalTracker()

    model.destroy()

    assert terminated == [(999, -1)]


# _pick_port() #


def _model_with_config(bind='localhost', port=55555, tmdb='/tmp/tm.db'):
    model = TMModel.__new__(TMModel)
    model.config = {'tmserver_bind': bind, 'tmserver_port': port, 'tmdb': tmdb}
    return model


def test_pick_port_uses_the_configured_port_when_free(monkeypatch):
    monkeypatch.setattr(localtm, 'test_port', lambda host, port: True)
    model = _model_with_config(port=55555)

    assert model._pick_port() == 55555


def test_pick_port_falls_back_to_a_free_port_when_the_configured_one_is_taken(monkeypatch):
    monkeypatch.setattr(localtm, 'test_port', lambda host, port: False)
    calls = []
    monkeypatch.setattr(
        localtm, 'find_free_port', lambda host, lo, hi: calls.append((host, lo, hi)) or 12345
    )
    model = _model_with_config(bind='localhost', port=55555)

    assert model._pick_port() == 12345
    assert calls == [('localhost', 49152, 65535)]


def test_no_free_port_leaves_the_local_tm_off_without_starting_a_server(monkeypatch, caplog):
    monkeypatch.setattr(
        TMModel, 'load_config', lambda self: setattr(self, 'config', dict(TMModel.default_config))
    )
    monkeypatch.setattr(TMModel, '_check_config', lambda self: None)
    monkeypatch.setattr(localtm, 'test_port', lambda host, port: False)
    monkeypatch.setattr(localtm, 'find_free_port', lambda host, lo, hi: None)
    started = []
    monkeypatch.setattr('subprocess.Popen', lambda command, env: started.append(command))

    with caplog.at_level(logging.WARNING), pytest.raises(PluginUnsupported):
        TMModel('localtm', SimpleNamespace(min_quality=75, max_matches=3))

    assert started == []
    assert 'No free port' in caplog.text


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


def test_launch_tmserver_starts_the_process_and_builds_a_tmclient(monkeypatch):
    monkeypatch.setattr(helperprocess, 'platform', Platform(frozen=False))
    model = _model_with_config(bind='localhost', port=55555)
    monkeypatch.setattr(helperprocess, 'env', lambda: {'PYTHONPATH': '/x'})
    popen_calls = []

    class _FakePopen:
        def __init__(self, command, env):
            popen_calls.append((command, env))

    monkeypatch.setattr('subprocess.Popen', _FakePopen)
    tmclients = []
    monkeypatch.setattr(
        'virtaal.support.tmclient.TMClient',
        lambda url, token: tmclients.append((url, token)) or 'the-client',
    )

    model._launch_tmserver(['the', 'command'], 55555)

    [(command, env)] = popen_calls
    [(url, token)] = tmclients
    assert command == ['the', 'command']
    assert env == {'PYTHONPATH': '/x', TOKEN_ENV: token}
    assert len(token) >= 32
    assert token not in command
    assert isinstance(model.tmserver, _FakePopen)
    assert url == 'http://localhost:55555/tmserver'
    assert model.tmclient == 'the-client'


def test_launch_tmserver_uses_a_new_token_each_time(monkeypatch):
    model = _model_with_config()
    monkeypatch.setattr('subprocess.Popen', lambda command, env: None)
    tokens = []
    monkeypatch.setattr(
        'virtaal.support.tmclient.TMClient', lambda url, token: tokens.append(token)
    )

    model._launch_tmserver(['the', 'command'], 55555)
    model._launch_tmserver(['the', 'command'], 55555)

    assert tokens[0] != tokens[1]


def test_launch_tmserver_logs_and_reraises_on_oserror(monkeypatch):
    model = _model_with_config()

    def raise_oserror(command, env):
        raise OSError('boom')

    monkeypatch.setattr('subprocess.Popen', raise_oserror)

    with pytest.raises(OSError):
        model._launch_tmserver(['the', 'command'], 55555)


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
