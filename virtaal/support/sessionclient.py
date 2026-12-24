#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Hear from the desktop's session manager before a logout or shutdown.

At logout GNOME closes the display before anything signals Virtaal, and
GTK then ends the process at once. A client registered with
org.gnome.SessionManager (GNOME, and desktops that provide the same
interface) is asked first, as GtkApplication's own session support
does."""

import logging
import os

from gi.repository import Gio, GLib

BUS_NAME = 'org.gnome.SessionManager'
MANAGER_PATH = '/org/gnome/SessionManager'
MANAGER_INTERFACE = 'org.gnome.SessionManager'
CLIENT_INTERFACE = 'org.gnome.SessionManager.ClientPrivate'
TIMEOUT_MS = 2000


class SessionClient:
    """This process's registration with the session manager.

    on_query_end: the session may end; keep the work now.
    on_end: the session is ending; quit without asking.
    on_cancel: a queried end was called off.
    on_unavailable: no session manager answered."""

    def __init__(self, connection, app_id, on_query_end, on_end, on_cancel, on_unavailable=None):
        self._connection = connection
        self._on_query_end = on_query_end
        self._on_end = on_end
        self._on_cancel = on_cancel
        self._on_unavailable = on_unavailable
        self.client_path = None
        self._subscription = None
        self._manager = None
        startup_id = os.environ.pop('DESKTOP_AUTOSTART_ID', '')
        # Subscribed first, so the bus has the match rule before the
        # registration's reply comes back.
        self._subscription = connection.signal_subscribe(
            None,
            CLIENT_INTERFACE,
            None,
            None,
            None,
            Gio.DBusSignalFlags.NONE,
            self._on_signal,
        )
        message = Gio.DBusMessage.new_method_call(
            BUS_NAME, MANAGER_PATH, MANAGER_INTERFACE, 'RegisterClient'
        )
        message.set_body(GLib.Variant('(ss)', (app_id, startup_id)))
        message.set_flags(Gio.DBusMessageFlags.NO_AUTO_START)
        connection.send_message_with_reply(
            message, Gio.DBusSendMessageFlags.NONE, TIMEOUT_MS, None, self._on_registered
        )

    @classmethod
    def register(
        cls, app_id, on_query_end, on_end, on_cancel, connection=None, on_unavailable=None
    ):
        """A client, or None with no session bus."""
        try:
            connection = connection or Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error as exc:
            logging.debug('No session bus: %s', exc.message)
            return None
        return cls(connection, app_id, on_query_end, on_end, on_cancel, on_unavailable)

    def _on_registered(self, connection, result):
        try:
            reply = connection.send_message_with_reply_finish(result)
            if reply.get_message_type() == Gio.DBusMessageType.ERROR:
                raise GLib.Error(reply.get_error_name() or 'error')
            (client_path,) = reply.get_body().unpack()
        except (GLib.Error, TypeError, ValueError) as exc:
            # No session manager: nothing warns of a logout.
            logging.debug('Not registered with a session manager: %s', exc)
            self._unsubscribe()
            if self._on_unavailable is not None:
                self._on_unavailable()
            return
        # Only the session manager that answered may end the session.
        self._manager = reply.get_sender()
        self.client_path = client_path

    def _unsubscribe(self):
        if self._subscription is not None:
            self._connection.signal_unsubscribe(self._subscription)
            self._subscription = None

    def _on_signal(self, connection, sender, path, interface, signal, parameters):
        if self.client_path is None or path != self.client_path or sender != self._manager:
            return
        try:
            if signal == 'QueryEndSession':
                # The manager waits about a second for the answer.
                self._respond()
                self._on_query_end()
            elif signal == 'EndSession':
                self._on_query_end()
                self._respond()
                self._on_end()
            elif signal == 'CancelEndSession':
                self._on_cancel()
            elif signal == 'Stop':
                self._on_end()
        except Exception:
            logging.exception('Session manager %s failed', signal)
            if signal == 'EndSession':
                self._respond()

    def _respond(self):
        # Never holds up the logout: the work is already kept.
        self._connection.call(
            BUS_NAME,
            self.client_path,
            CLIENT_INTERFACE,
            'EndSessionResponse',
            GLib.Variant('(bs)', (True, '')),
            None,
            Gio.DBusCallFlags.NONE,
            TIMEOUT_MS,
            None,
            None,
        )

    def unregister(self):
        """Leave the session, for a quit the user asked for."""
        self._unsubscribe()
        if self.client_path is None:
            return
        self._connection.call(
            BUS_NAME,
            MANAGER_PATH,
            MANAGER_INTERFACE,
            'UnregisterClient',
            GLib.Variant('(o)', (self.client_path,)),
            None,
            Gio.DBusCallFlags.NONE,
            TIMEOUT_MS,
            None,
            None,
        )
        try:
            # Sent before the process exits; the answer doesn't matter.
            self._connection.flush_sync(None)
        except GLib.Error as exc:
            logging.debug('Unregistering from the session manager: %s', exc.message)
        self.client_path = None
