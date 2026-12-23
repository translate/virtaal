#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""The TM plugin's controller and models built the way the app builds
them, on a real main controller with a file open."""

import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import warnings

import pytest
from gi.repository import GLib, GObject

from virtaal.plugins.tm.models.currentfile import TMModel as CurrentFileTMModel
from virtaal.plugins.tm.tmcontroller import TMController
from virtaal.test.test_scaffolding import TestScaffolding

MODELS = [
    '_dummytm',
    'amagama',
    'apertium',
    'currentfile',
    'deepl',
    'google_translate',
    'localtm',
    'microsoft_translator',
    'moses',
    'remotetm',
]

REAL_POPEN = subprocess.Popen


def _free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def _listening(model, timeout=20):
    """C{model} once its server says where it listens."""
    deadline = time.monotonic() + timeout
    while model.tmclient is None:
        if time.monotonic() > deadline:
            pytest.fail('the local TM server never said where it listens')
        time.sleep(0.05)
    return model


def _own_server_status(model, timeout=20):
    """The HTTP status of a lookup sent to C{model}'s server with its
    token, once the server answers."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        client = model.tmclient
        if client is not None:
            req = urllib.request.Request(
                client.base_url + '/en/fr/unit/owl', headers=dict([client.headers[0].split(': ')])
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as resp:
                    return resp.status
            except urllib.error.HTTPError as e:
                return e.code
            except OSError:
                pass
        time.sleep(0.1)
    pytest.fail('no answer from the local TM server within %ds' % timeout)


class TestTMStartup(TestScaffolding):
    def setup_class(self):
        TestScaffolding.setup_class(self)
        self.store_controller.open_file(self.testfile[1])

    @pytest.fixture(autouse=True)
    def _environment(self, monkeypatch, tmp_path):
        monkeypatch.setattr('virtaal.common.pan_app.get_config_dir', lambda: str(tmp_path))
        self.config_dir = tmp_path
        # Plug-ins load from idle callbacks; pumping the real main loop
        # hangs in this suite.
        monkeypatch.setattr(GLib, 'idle_add', lambda func, *args, **kwargs: func(*args) and None)
        self.launched = []
        real_popen = subprocess.Popen

        def popen(command, **kwargs):
            # A child that says it listens and lives until it's killed, in
            # place of tmserver.
            self.launched.append(command)
            url = 'http://localhost:%s/tmserver' % command[command.index('-p') + 1]
            script = 'import time; print(%r, flush=True); time.sleep(60)' % url
            return real_popen([sys.executable, '-c', script], **kwargs)

        monkeypatch.setattr(subprocess, 'Popen', popen)
        self.controllers = []
        yield
        for controller in self.controllers:
            controller.destroy()

    def _controller(self, *enabled):
        controller = TMController(
            self.main_controller, {'disabled_models': [m for m in MODELS if m not in enabled]}
        )
        self.controllers.append(controller)
        return controller

    def _remove(self, controller):
        self.controllers.remove(controller)
        controller.destroy()

    def _unit(self, source):
        unit = self.store_controller.get_store().get_units()[1].copy()
        unit.source = source
        return unit

    def _matches(self, model, source):
        found = []
        model.connect('match-found', lambda model, query, matches: found.append(matches))
        model.query(None, self._unit(source))
        return found

    def test_current_file_model_matches_against_the_open_file(self):
        model = self._controller('currentfile').plugin_controller.plugins['currentfile']

        found = self._matches(
            model, 'You must specify a folder or a translation file for --terminology'
        )

        assert [m['target'] for m in found[0]] == [
            "U moet 'n gids of vertaallêer spesifiseer vir --terminology"
        ]
        assert found[0][0]['tmsource'] == 'This file'

    def test_current_file_model_starts_afresh_for_a_newly_opened_file(self):
        model = self._controller('currentfile').plugin_controller.plugins['currentfile']
        matcher = model.matcher
        model.cache['stale'] = []

        model.recreate_matcher(self.store_controller)

        assert model.matcher is not matcher
        assert model.cache == {}

    def test_current_file_model_waits_for_a_file(self, monkeypatch):
        monkeypatch.setattr(self.store_controller, 'get_store', lambda: None)

        model = CurrentFileTMModel('currentfile', self._controller())

        assert model.matcher is None
        model.destroy()

    def test_remote_tm_model_uses_the_configured_server(self):
        (self.config_dir / 'tm.ini').write_text('[remotetm]\nhost = tm.example.org\nport = 8080\n')

        model = self._controller('remotetm').plugin_controller.plugins['remotetm']

        assert model.tmclient.base_url == 'http://tm.example.org:8080/tmserver'
        assert model.tmclient.headers is None
        assert model.source_lang == self.lang_controller.source_lang.code
        assert model.target_lang == self.lang_controller.target_lang.code

    def test_remote_tm_model_sends_the_configured_token(self):
        (self.config_dir / 'tm.ini').write_text('[remotetm]\nhost = tm.example.org\ntoken = abc\n')

        model = self._controller('remotetm').plugin_controller.plugins['remotetm']

        assert model.tmclient.headers == ['X-Virtaal-TM-Token: abc']

    def test_local_tm_model_starts_its_server_on_the_configured_database(self):
        (self.config_dir / 'tm.ini').write_text('[localtm]\ntmdb = memory.db\n')

        model = _listening(self._controller('localtm').plugin_controller.plugins['localtm'])

        command = self.launched[0]
        assert command[command.index('-d') + 1] == str(self.config_dir / 'memory.db')
        port = command[command.index('-p') + 1]
        assert model.tmclient.base_url == 'http://localhost:%s/tmserver' % port

    def test_local_tms_started_together_each_reach_their_own_server(self, monkeypatch):
        # Several files opened at once, each in its own Virtaal: every
        # server is asked for the same port.
        monkeypatch.setattr(subprocess, 'Popen', REAL_POPEN)
        port = _free_port()
        models = []
        for name in ('a', 'b'):
            (self.config_dir / 'tm.ini').write_text(
                '[localtm]\ntmserver_port = %d\ntmdb = %s.db\n' % (port, name)
            )
            models.append(self._controller('localtm').plugin_controller.plugins['localtm'])

        assert [_own_server_status(model) for model in models] == [200, 200]

    def test_disabling_the_local_tm_stops_its_server_and_its_queries(self):
        controller = self._controller('localtm')
        model = _listening(controller.plugin_controller.plugins['localtm'])
        server = model.tmserver
        queried = []
        model.tmclient.translate_unit = lambda *args, **kwargs: queried.append(args)

        controller.plugin_controller.disable_plugin('localtm')
        controller.emit('start-query', self._unit('hello'))

        assert server.wait(timeout=10) != 0
        assert queried == []

    def test_a_query_preloads_the_next_units_needing_work(self):
        controller = self._controller('amagama')
        model = controller.plugin_controller.plugins['amagama']
        sent = []
        model.tmclient.translate_abstract = lambda base, query_str, *args: sent.append(query_str)
        cursor = self.store_controller.cursor
        controller.storecursor = cursor
        cursor.pos = 0
        units = self.store_controller.get_store().get_units()
        ahead = [units[i] for i in cursor.upcoming(2)]

        controller.send_tm_query(cursor.deref())

        assert sent == [cursor.deref().source] + [u.source for u in ahead if not u.istranslated()]
        assert len(sent) > 1

    def test_the_preload_depth_comes_from_tm_ini(self):
        (self.config_dir / 'tm.ini').write_text(
            '[amagama]\nprefetch = 1\n[localtm]\nprefetch = 0\n'
        )

        plugins = self._controller('amagama', 'localtm').plugin_controller.plugins

        assert plugins['amagama'].prefetch_depth() == 1
        assert plugins['localtm'].prefetch_depth() == 0

    def test_closing_saves_each_models_config(self):
        controller = self._controller('currentfile')

        self._remove(controller)

        assert '[currentfile]' in (self.config_dir / 'tm.ini').read_text()

    def test_google_translate_without_an_api_key_never_queries(self):
        model = self._controller('google_translate').plugin_controller.plugins['google_translate']

        assert not hasattr(model, 'client')
        assert self._matches(model, 'hello') == []

    def test_deepl_without_an_api_key_never_queries(self):
        model = self._controller('deepl').plugin_controller.plugins['deepl']

        assert model.client is None
        assert self._matches(model, 'hello') == []

    def test_microsoft_translator_without_an_api_key_never_queries(self):
        model = self._controller('microsoft_translator').plugin_controller.plugins[
            'microsoft_translator'
        ]

        assert model.client is None
        assert self._matches(model, 'hello') == []

    def test_turning_suggestions_off_cancels_a_pending_query(self):
        controller = self._controller('currentfile')
        controller.view.mnu_suggestions.set_active(False)
        controller.unit = self._unit('PROFILE')
        controller.unit.target = 'PROFIEL'
        controller._rested = False  # a wait, not a query at once
        controller.start_query()
        pending = controller._delay_id

        controller.update_suggestions()

        assert controller._delay_id is None
        assert GLib.MainContext.default().find_source_by_id(pending) is None

    def test_a_new_query_replaces_the_editor_popup_handler(self):
        controller = self._controller('currentfile')
        unit_view = self.unit_controller.view
        controller.start_query()
        first = controller._popup_toggled_id

        controller.start_query()

        assert not GObject.signal_handler_is_connected(unit_view, first)
        assert GObject.signal_handler_is_connected(unit_view, controller._popup_toggled_id)

    def test_closing_while_the_main_window_settles_cancels_the_wait(self):
        controller = self._controller('currentfile')
        view = controller.view
        window = self.main_controller.view.main_window
        for x in (0, 10):
            view._on_configure_mainwindow(window, _Configure(x))
        pending = view._move_settle_id
        assert pending

        self._remove(controller)

        assert view._move_settle_id is None
        assert GLib.MainContext.default().find_source_by_id(pending) is None

    def test_closing_a_file_after_turning_the_plugin_off_warns_nothing(self):
        # #4803: GLib warns about disconnecting a handler twice.
        self._remove(self._controller('currentfile'))
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter('always')
                self.store_controller.close_file()
        finally:
            self.store_controller.open_file(self.testfile[1])

        assert [str(w.message) for w in caught] == []

    def test_suggestions_are_not_placed_for_a_target_that_isnt_shown(self):
        view = self._controller('currentfile').view

        assert not view._selected_target_in_view()


class _Configure:
    """A main window configure event, moved to C{x}."""

    def __init__(self, x):
        self.x, self.y, self.width, self.height = x, 0, 800, 600
