#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""PortalSessionMonitor against a stand-in desktop portal on a private bus."""

import shutil
import sys

import pytest
from gi.repository import Gio, GLib

from virtaal.support import portalsession
from virtaal.support.portalsession import ENDING, QUERY_END, RUNNING, PortalSessionMonitor
from virtaal.support.test_sessionclient import PrivateBus, pump

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith('linux') or not shutil.which('dbus-daemon'),
    reason='needs a Linux dbus-daemon',
)

INHIBIT_XML = '''
<node>
  <interface name="org.freedesktop.portal.Inhibit">
    <method name="CreateMonitor">
      <arg type="s" direction="in"/><arg type="a{sv}" direction="in"/>
      <arg type="o" direction="out"/>
    </method>
    <method name="QueryEndResponse"><arg type="o" direction="in"/></method>
  </interface>
</node>'''

SESSION_XML = '''
<node>
  <interface name="org.freedesktop.portal.Session">
    <method name="Close"/>
  </interface>
</node>'''


class FakePortal:
    """org.freedesktop.portal.Desktop's Inhibit monitor, as a client sees
    it (the xdg-desktop-portal front end and a backend together)."""

    def __init__(self, connection, response=0):
        self.connection = connection
        self.response = response
        self.calls = []
        self.session_handle = None
        inhibit = Gio.DBusNodeInfo.new_for_xml(INHIBIT_XML).interfaces[0]
        self._session = Gio.DBusNodeInfo.new_for_xml(SESSION_XML).interfaces[0]
        connection.register_object(portalsession.PORTAL_PATH, inhibit, self._on_call)
        connection.call_sync(
            'org.freedesktop.DBus',
            '/org/freedesktop/DBus',
            'org.freedesktop.DBus',
            'RequestName',
            GLib.Variant('(su)', (portalsession.BUS_NAME, 0)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )

    def _on_call(self, connection, sender, path, interface, method, parameters, invocation):
        args = parameters.unpack()
        self.calls.append((method, args))
        if method == 'CreateMonitor':
            _window, options = args
            caller = sender.lstrip(':').replace('.', '_')
            request = '%s/request/%s/%s' % (
                portalsession.PORTAL_PATH,
                caller,
                options['handle_token'],
            )
            session = '%s/session/%s/%s' % (
                portalsession.PORTAL_PATH,
                caller,
                options['session_handle_token'],
            )
            invocation.return_value(GLib.Variant('(o)', (request,)))
            results = {}
            if self.response == 0:
                self.session_handle = session
                connection.register_object(session, self._session, self._on_call)
                # Typed s, not o, as the front end sends it.
                results['session_handle'] = GLib.Variant('s', session)
            connection.emit_signal(
                sender,
                request,
                portalsession.REQUEST_INTERFACE,
                'Response',
                GLib.Variant('(ua{sv})', (self.response, results)),
            )
        else:
            invocation.return_value(None)

    def change_state(self, state, handle=None, connection=None):
        (connection or self.connection).emit_signal(
            None,
            portalsession.PORTAL_PATH,
            portalsession.INHIBIT_INTERFACE,
            'StateChanged',
            GLib.Variant(
                '(oa{sv})',
                (
                    handle or self.session_handle,
                    {
                        'screensaver-active': GLib.Variant('b', False),
                        'session-state': GLib.Variant('u', state),
                    },
                ),
            ),
        )

    def methods(self):
        return [method for method, _args in self.calls]


@pytest.fixture
def bus():
    bus = PrivateBus()
    yield bus
    bus.close()


def _monitor(bus, events):
    return PortalSessionMonitor.start(
        lambda: events.append('query-end'),
        lambda: events.append('end'),
        lambda: events.append('cancel'),
        connection=bus.connect(),
    )


def test_creates_a_monitor_and_keeps_its_session(bus):
    portal = FakePortal(bus.connect())

    monitor = _monitor(bus, [])

    assert pump(lambda: monitor.session_handle)
    assert monitor.session_handle == portal.session_handle
    assert portal.methods() == ['CreateMonitor']


def test_a_queried_end_keeps_the_work_and_answers(bus):
    portal = FakePortal(bus.connect())
    events = []
    monitor = _monitor(bus, events)
    assert pump(lambda: monitor.session_handle)

    portal.change_state(QUERY_END)

    assert pump(lambda: 'QueryEndResponse' in portal.methods())
    assert events == ['query-end']
    assert portal.calls[-1] == ('QueryEndResponse', (portal.session_handle,))


def test_the_end_keeps_the_work_then_quits(bus):
    portal = FakePortal(bus.connect())
    events = []
    monitor = _monitor(bus, events)
    assert pump(lambda: monitor.session_handle)

    portal.change_state(QUERY_END)
    portal.change_state(ENDING)

    assert pump(lambda: events == ['query-end', 'end'])


def test_an_end_with_no_query_first_still_keeps_the_work(bus):
    portal = FakePortal(bus.connect())
    events = []
    monitor = _monitor(bus, events)
    assert pump(lambda: monitor.session_handle)

    portal.change_state(ENDING)

    assert pump(lambda: events == ['query-end', 'end'])


def test_back_to_running_after_a_query_cancels(bus):
    portal = FakePortal(bus.connect())
    events = []
    monitor = _monitor(bus, events)
    assert pump(lambda: monitor.session_handle)

    # Running with no query first (a screensaver change) is no cancel.
    portal.change_state(RUNNING)
    portal.change_state(QUERY_END)
    portal.change_state(RUNNING)

    assert pump(lambda: events == ['query-end', 'cancel'])


def test_other_sessions_and_senders_are_ignored(bus):
    portal = FakePortal(bus.connect())
    events = []
    monitor = _monitor(bus, events)
    assert pump(lambda: monitor.session_handle)

    portal.change_state(ENDING, handle='/org/freedesktop/portal/desktop/session/1_9/other')
    other = bus.connect()
    portal.change_state(ENDING, connection=other)
    other.flush_sync(None)
    pump(lambda: False, seconds=0.5)
    assert events == []
    portal.change_state(ENDING)

    assert pump(lambda: events == ['query-end', 'end'])


def test_unregister_closes_the_session(bus):
    portal = FakePortal(bus.connect())
    monitor = _monitor(bus, [])
    assert pump(lambda: monitor.session_handle)
    handle = monitor.session_handle

    monitor.unregister()

    assert pump(lambda: portal.methods()[-1] == 'Close')
    assert monitor.session_handle is None
    portal.change_state(ENDING, handle=handle)


def test_a_refused_monitor_does_nothing(bus):
    portal = FakePortal(bus.connect(), response=2)
    monitor = _monitor(bus, [])

    assert pump(lambda: portal.methods() == ['CreateMonitor'])
    pump(lambda: False, seconds=0.5)
    assert monitor.session_handle is None
    monitor.unregister()  # must not raise


def test_without_a_portal_nothing_happens(bus):
    monitor = _monitor(bus, [])

    pump(lambda: False, seconds=0.5)
    assert monitor.session_handle is None
    monitor.unregister()  # must not raise


def test_without_a_session_bus_there_is_no_monitor(monkeypatch):
    def no_bus(*args):
        raise GLib.Error('no bus')

    monkeypatch.setattr(portalsession.Gio, 'bus_get_sync', no_bus)

    assert PortalSessionMonitor.start(None, None, None) is None
