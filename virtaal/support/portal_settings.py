#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""The desktop's appearance settings from the settings portal.

Inside a Flatpak this is the only way they arrive: the sandbox has its
runtime's themes, not the host's, and GTK 3 doesn't read the portal's
C{color-scheme} itself (#5164)."""

import logging
import os

from gi.repository import Gio, GLib, Gtk

PORTAL_NAME = 'org.freedesktop.portal.Desktop'
PORTAL_PATH = '/org/freedesktop/portal/desktop'
SETTINGS_INTERFACE = 'org.freedesktop.portal.Settings'
APPEARANCE = 'org.freedesktop.appearance'
GNOME_INTERFACE = 'org.gnome.desktop.interface'
# Asynchronous, so this only bounds how long a stuck portal is waited for.
TIMEOUT_MS = 5000
DEFAULT_THEME = 'Adwaita'


def prefers_dark(value):
    """C{color-scheme}: 1 prefers dark; 0 (no preference), 2 (prefers
    light) and, as the portal spec says, unknown values don't.
    C{None} for a value that isn't an integer."""
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value == 1


def theme_exists(name):
    """Whether GTK finds the theme C{name}, looking where
    gtk_css_provider_load_named() looks. A theme it can't find falls
    back to Adwaita without its dark variant."""
    if not name or '/' in name:
        return False
    try:
        Gio.resources_get_info(
            f'/org/gtk/libgtk/theme/{name}/gtk.css', Gio.ResourceLookupFlags.NONE
        )
        return True
    except GLib.Error:
        pass
    minor = Gtk.get_minor_version()
    versions = [f'gtk-3.{m}' for m in range(minor - minor % 2, 13, -2)] + ['gtk-3.0']
    bases = [
        os.path.join(GLib.get_user_data_dir(), 'themes'),
        os.path.join(GLib.get_home_dir(), '.themes'),
    ]
    bases += [os.path.join(d, 'themes') for d in GLib.get_system_data_dirs()]
    if os.environ.get('GTK_DATA_PREFIX'):
        bases.append(os.path.join(os.environ['GTK_DATA_PREFIX'], 'share', 'themes'))
    return any(
        os.path.isfile(os.path.join(base, name, version, 'gtk.css'))
        for base in bases
        for version in versions
    )


def sandbox_theme(name):
    """The host's theme C{name} if GTK finds it here, else Adwaita."""
    return name if theme_exists(name) else DEFAULT_THEME


class PortalSetting:
    """Reports one portal setting's value to C{on_change(value)} once
    read, and again whenever it changes. Without a portal, without the
    key, or on any error it reports nothing."""

    def __init__(self, namespace, key, on_change):
        self.namespace = namespace
        self.key = key
        self._on_change = on_change
        self._connection = None
        self._subscription = None

    def start(self, connection=None):
        if connection is not None:
            self._watch(connection)
            return
        Gio.bus_get(Gio.BusType.SESSION, None, self._on_bus)

    def _on_bus(self, _source, result):
        try:
            connection = Gio.bus_get_finish(result)
        except GLib.Error as error:
            logging.debug("No session bus for the settings portal: %s", error.message)
            return
        self._watch(connection)

    def _watch(self, connection):
        self._connection = connection
        # Subscribed before reading, so a change in between isn't missed.
        self._subscription = connection.signal_subscribe(
            PORTAL_NAME,
            SETTINGS_INTERFACE,
            'SettingChanged',
            PORTAL_PATH,
            self.namespace,
            Gio.DBusSignalFlags.NONE,
            self._on_setting_changed,
        )
        self._read('ReadOne')

    def _read(self, method):
        self._connection.call(
            PORTAL_NAME,
            PORTAL_PATH,
            SETTINGS_INTERFACE,
            method,
            GLib.Variant('(ss)', (self.namespace, self.key)),
            GLib.VariantType('(v)'),
            Gio.DBusCallFlags.NONE,
            TIMEOUT_MS,
            None,
            self._on_read,
            method,
        )

    def _on_read(self, connection, result, method):
        try:
            reply = connection.call_finish(result)
        except GLib.Error as error:
            # Portals before version 2 of the interface only have Read.
            if method == 'ReadOne' and error.matches(
                Gio.dbus_error_quark(), Gio.DBusError.UNKNOWN_METHOD
            ):
                self._read('Read')
                return
            logging.debug(
                "Couldn't read the portal's %s %s: %s", self.namespace, self.key, error.message
            )
            return
        # unpack() also unwraps the extra variant Read adds.
        self._on_change(reply.unpack()[0])

    def _on_setting_changed(self, _connection, _sender, _path, _interface, _signal, parameters):
        if parameters.get_type_string() != '(ssv)':
            return
        namespace, key, value = parameters.unpack()
        if namespace == self.namespace and key == self.key:
            self._on_change(value)
