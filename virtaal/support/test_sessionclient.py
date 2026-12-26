#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""SessionClient against a stand-in session manager on a private bus."""

import shutil
import subprocess
import sys
import time

import pytest
from gi.repository import Gio, GLib

from virtaal.support import sessionclient
from virtaal.support.sessionclient import SessionClient

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith('linux') or not shutil.which('dbus-daemon'),
    reason='needs a Linux dbus-daemon',
)

CLIENT_PATH = '/org/gnome/SessionManager/Client1'
APP_ID = 'io.github.translate.Virtaal'

MANAGER_XML = '''
<node>
  <interface name="%s">
    <method name="RegisterClient">
      <arg type="s" direction="in"/><arg type="s" direction="in"/>
      <arg type="o" direction="out"/>
    </method>
    <method name="UnregisterClient"><arg type="o" direction="in"/></method>
  </interface>
</node>'''

CLIENT_XML = '''
<node>
  <interface name="%s">
    <method name="EndSessionResponse">
      <arg type="b" direction="in"/><arg type="s" direction="in"/>
    </method>
  </interface>
</node>'''


def pump(until, seconds=5):
    context = GLib.MainContext.default()
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        while context.pending():
            context.iteration(False)
        if until():
            return True
        time.sleep(0.01)
    return False


class PrivateBus:
    """A dbus-daemon of its own."""

    def __init__(self):
        self.process = subprocess.Popen(
            ['dbus-daemon', '--session', '--nofork', '--print-address'],
            stdout=subprocess.PIPE,
            text=True,
        )
        self.address = self.process.stdout.readline().strip()

    def connect(self):
        return Gio.DBusConnection.new_for_address_sync(
            self.address,
            Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
            | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
            None,
            None,
        )

    def close(self):
        self.process.terminate()
        self.process.wait()


class FakeSessionManager:
    """org.gnome.SessionManager (or xfce4-session's look-alike), as far
    as a client sees it."""

    def __init__(self, connection, manager=sessionclient.GNOME):
        self.connection = connection
        self.manager = manager
        # Virtaal's calls; other clients (at-spi registers too) get their own paths.
        self.calls = []
        self._paths = {}
        self._manager = Gio.DBusNodeInfo.new_for_xml(
            MANAGER_XML % manager.manager_interface
        ).interfaces[0]
        self._client = Gio.DBusNodeInfo.new_for_xml(
            CLIENT_XML % manager.client_interface
        ).interfaces[0]
        connection.register_object(manager.manager_path, self._manager, self._on_call)
        connection.call_sync(
            'org.freedesktop.DBus',
            '/org/freedesktop/DBus',
            'org.freedesktop.DBus',
            'RequestName',
            GLib.Variant('(su)', (manager.bus_name, 0)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        args = parameters.unpack()
        if method == 'RegisterClient':
            app_id = args[0]
            if app_id == APP_ID:
                client_path = CLIENT_PATH
            else:
                client_path = '%s/Other%d' % (self.manager.manager_path, len(self._paths))
            self._paths[client_path] = app_id
            connection.register_object(client_path, self._client, self._on_call)
            path = client_path
            invocation.return_value(GLib.Variant('(o)', (client_path,)))
        else:
            invocation.return_value(None)
        if path == CLIENT_PATH or (path == self.manager.manager_path and CLIENT_PATH in args):
            self.calls.append((method, args))

    def emit(self, signal, *args):
        params = GLib.Variant('(u)', args) if args else None
        self.connection.emit_signal(
            None, CLIENT_PATH, self.manager.client_interface, signal, params
        )

    def methods(self):
        return [method for method, _args in self.calls]


@pytest.fixture
def bus():
    bus = PrivateBus()
    yield bus
    bus.close()


@pytest.fixture
def manager(bus):
    return FakeSessionManager(bus.connect())


def _client(bus, events, manager=sessionclient.GNOME):
    return SessionClient.register(
        APP_ID,
        lambda: events.append('query-end'),
        lambda: events.append('end'),
        lambda: events.append('cancel'),
        connection=bus.connect(),
        manager=manager,
    )


def test_registers_with_the_session_manager(bus, manager, monkeypatch):
    monkeypatch.setenv('DESKTOP_AUTOSTART_ID', 'startup-1')

    client = _client(bus, [])

    assert pump(lambda: client.client_path == CLIENT_PATH)
    assert manager.calls[0] == ('RegisterClient', (APP_ID, 'startup-1'))


def test_a_queried_end_keeps_the_work_and_answers_yes(bus, manager):
    events = []
    client = _client(bus, events)
    assert pump(lambda: client.client_path)

    manager.emit('QueryEndSession', 1)

    assert pump(lambda: 'EndSessionResponse' in manager.methods())
    assert events == ['query-end']
    assert manager.calls[-1] == ('EndSessionResponse', (True, ''))


def test_the_end_answers_then_quits(bus, manager):
    events = []
    client = _client(bus, events)
    assert pump(lambda: client.client_path)

    manager.emit('EndSession', 0)

    assert pump(lambda: events == ['query-end', 'end'])
    assert pump(lambda: 'EndSessionResponse' in manager.methods())


def test_a_cancelled_end_and_a_stop_are_passed_on(bus, manager):
    events = []
    client = _client(bus, events)
    assert pump(lambda: client.client_path)

    manager.emit('CancelEndSession')
    manager.emit('Stop')

    assert pump(lambda: events == ['cancel', 'end'])


def test_signals_from_anyone_but_the_session_manager_are_ignored(bus, manager):
    events = []
    client = _client(bus, events)
    assert pump(lambda: client.client_path)
    other = bus.connect()

    other.emit_signal(None, CLIENT_PATH, sessionclient.CLIENT_INTERFACE, 'Stop', None)
    pump(lambda: False, seconds=0.5)
    assert events == []
    manager.emit('Stop')

    assert pump(lambda: events == ['end'])


def test_unregister_leaves_the_session(bus, manager):
    client = _client(bus, [])
    assert pump(lambda: client.client_path)

    client.unregister()

    assert pump(lambda: manager.methods()[-1] == 'UnregisterClient')
    assert manager.calls[-1] == ('UnregisterClient', (CLIENT_PATH,))
    assert client.client_path is None


def test_without_a_session_manager_nothing_happens(bus):
    client = _client(bus, [])

    pump(lambda: False, seconds=0.5)
    assert client.client_path is None
    client.unregister()  # must not raise


def test_without_a_session_bus_there_is_no_client(monkeypatch):
    def no_bus(*args):
        raise GLib.Error('no bus')

    monkeypatch.setattr(sessionclient.Gio, 'bus_get_sync', no_bus)

    assert SessionClient.register('app', None, None, None) is None


# xfce4-session: org.xfce.Session.Manager. A client registered over D-Bus
# gets EndSession with no QueryEndSession first.


def test_registers_with_xfce4_session(bus):
    manager = FakeSessionManager(bus.connect(), sessionclient.xfce())

    client = _client(bus, [], sessionclient.xfce())

    assert pump(lambda: client.client_path == CLIENT_PATH)
    assert manager.calls[0][0] == 'RegisterClient'


def test_xfces_end_keeps_the_work_answers_then_quits(bus):
    manager = FakeSessionManager(bus.connect(), sessionclient.xfce())
    events = []
    client = _client(bus, events, sessionclient.xfce())
    assert pump(lambda: client.client_path)

    manager.emit('EndSession', 1)

    assert pump(lambda: events == ['query-end', 'end'])
    assert pump(lambda: 'EndSessionResponse' in manager.methods())
    assert manager.calls[-1] == ('EndSessionResponse', (True, ''))


def test_each_client_hears_only_its_own_session_manager(bus):
    gnome = FakeSessionManager(bus.connect())
    xfce = FakeSessionManager(bus.connect(), sessionclient.xfce())
    gnome_events, xfce_events = [], []
    gnome_client = _client(bus, gnome_events)
    xfce_client = _client(bus, xfce_events, sessionclient.xfce())
    assert pump(lambda: gnome_client.client_path and xfce_client.client_path)

    xfce.emit('EndSession', 1)

    assert pump(lambda: xfce_events == ['query-end', 'end'])
    pump(lambda: False, seconds=0.5)
    assert gnome_events == []
    assert 'EndSessionResponse' not in gnome.methods()


def test_xfces_bus_name_follows_its_environment_override(monkeypatch):
    monkeypatch.setenv('XFCE4_SESSION_DBUS_BUS_NAME', 'org.xfce.SessionManager.Test')

    assert sessionclient.xfce().bus_name == 'org.xfce.SessionManager.Test'
    monkeypatch.delenv('XFCE4_SESSION_DBUS_BUS_NAME')
    assert sessionclient.xfce().bus_name == 'org.xfce.SessionManager'
