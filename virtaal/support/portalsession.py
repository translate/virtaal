#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Hear from the desktop portal before a logout or shutdown.

The Inhibit portal's session-state monitor (interface version 3) says
when the session is about to end. A Flatpak reaches it where it can't
reach org.gnome.SessionManager; what it reports depends on the desktop's
portal backend."""

import logging
import os

from gi.repository import Gio, GLib

BUS_NAME = 'org.freedesktop.portal.Desktop'
PORTAL_PATH = '/org/freedesktop/portal/desktop'
INHIBIT_INTERFACE = 'org.freedesktop.portal.Inhibit'
REQUEST_INTERFACE = 'org.freedesktop.portal.Request'
SESSION_INTERFACE = 'org.freedesktop.portal.Session'
TIMEOUT_MS = 2000

RUNNING, QUERY_END, ENDING = 1, 2, 3


class PortalSessionMonitor:
    """This process's session-state monitor.

    on_query_end: the session may end; keep the work now.
    on_end: the session is ending; quit without asking.
    on_cancel: a queried end was called off."""

    def __init__(self, connection, on_query_end, on_end, on_cancel):
        self._connection = connection
        self._on_query_end = on_query_end
        self._on_end = on_end
        self._on_cancel = on_cancel
        self.session_handle = None
        self._state = RUNNING
        self._state_subscription = None
        token = 'virtaal%d' % os.getpid()
        sender = connection.get_unique_name().lstrip(':').replace('.', '_')
        self._request_path = '%s/request/%s/%s' % (PORTAL_PATH, sender, token)
        # Subscribed first, so the bus has the match rules before the
        # portal answers or the state changes.
        self._state_subscription = connection.signal_subscribe(
            BUS_NAME,
            INHIBIT_INTERFACE,
            'StateChanged',
            PORTAL_PATH,
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_state_changed,
        )
        self._request_subscription = connection.signal_subscribe(
            BUS_NAME,
            REQUEST_INTERFACE,
            'Response',
            self._request_path,
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_response,
        )
        options = {
            'handle_token': GLib.Variant('s', token),
            'session_handle_token': GLib.Variant('s', token),
        }
        connection.call(
            BUS_NAME,
            PORTAL_PATH,
            INHIBIT_INTERFACE,
            'CreateMonitor',
            GLib.Variant('(sa{sv})', ('', options)),
            GLib.VariantType('(o)'),
            # The portal starts on demand.
            Gio.DBusCallFlags.NONE,
            TIMEOUT_MS,
            None,
            self._on_created,
        )

    @classmethod
    def start(cls, on_query_end, on_end, on_cancel, connection=None):
        """A monitor, or None with no session bus."""
        try:
            connection = connection or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as exc:
            logging.debug('No session bus: %s', exc.message)
            return None
        return cls(connection, on_query_end, on_end, on_cancel)

    def _on_created(self, connection, result):
        try:
            connection.call_finish(result)
        except GLib.Error as exc:
            # No portal, or one without the monitor.
            logging.debug('No session-state monitor: %s', exc.message)
            self._unsubscribe()

    def _on_response(self, connection, sender, path, interface, signal, parameters):
        self._unsubscribe_request()
        response, results = parameters.unpack()
        if response != 0 or not results.get('session_handle'):
            logging.debug('Session-state monitor refused: %s', response)
            self._unsubscribe()
            return
        self.session_handle = results['session_handle']

    def _on_state_changed(self, connection, sender, path, interface, signal, parameters):
        handle, state = parameters.unpack()
        if self.session_handle is None or handle != self.session_handle:
            return
        if 'session-state' not in state:
            return
        new, old = state['session-state'], self._state
        self._state = new
        try:
            if new == QUERY_END:
                # Asked to answer within a second.
                self._respond()
                self._on_query_end()
            elif new == ENDING:
                if old != QUERY_END:
                    self._on_query_end()
                self._on_end()
            elif new == RUNNING and old == QUERY_END:
                self._on_cancel()
        except Exception:
            logging.exception('Session state %s failed', new)

    def _respond(self):
        # Never holds up the logout: the work is already kept.
        self._connection.call(
            BUS_NAME,
            PORTAL_PATH,
            INHIBIT_INTERFACE,
            'QueryEndResponse',
            GLib.Variant('(o)', (self.session_handle,)),
            None,
            Gio.DBusCallFlags.NONE,
            TIMEOUT_MS,
            None,
            None,
        )

    def _unsubscribe_request(self):
        if self._request_subscription is not None:
            self._connection.signal_unsubscribe(self._request_subscription)
            self._request_subscription = None

    def _unsubscribe(self):
        self._unsubscribe_request()
        if self._state_subscription is not None:
            self._connection.signal_unsubscribe(self._state_subscription)
            self._state_subscription = None

    def unregister(self):
        """Stop monitoring, for a quit the user asked for."""
        self._unsubscribe()
        if self.session_handle is None:
            return
        self._connection.call(
            BUS_NAME,
            self.session_handle,
            SESSION_INTERFACE,
            'Close',
            None,
            None,
            Gio.DBusCallFlags.NONE,
            TIMEOUT_MS,
            None,
            None,
        )
        try:
            self._connection.flush_sync(None)
        except GLib.Error as exc:
            logging.debug('Closing the session-state monitor: %s', exc.message)
        self.session_handle = None
