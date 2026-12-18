#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Showing a file selected in the desktop's file manager."""

import logging
import os
import subprocess

from virtaal.common.platform import platform as _platform

logger = logging.getLogger(__name__)

_FILE_MANAGER = (
    'org.freedesktop.FileManager1',
    '/org/freedesktop/FileManager1',
    'org.freedesktop.FileManager1',
)
_PORTAL = (
    'org.freedesktop.portal.Desktop',
    '/org/freedesktop/portal/desktop',
    'org.freedesktop.portal.OpenURI',
)
_TIMEOUT_MS = 5000


def show_in_folder(path, platform=None, bus=None):
    """Open the folder holding C{path} with the file selected: Finder on
    macOS, Explorer on Windows, the desktop's file manager elsewhere (the
    portal in a Flatpak), or else just the folder."""
    platform = platform or _platform
    path = os.path.abspath(path)
    if not os.path.exists(path):
        # Moved or deleted since: nothing to select.
        _open_folder(path)
    elif platform.is_mac:
        _run(['open', '-R', path])
    elif platform.is_windows:
        # explorer's own syntax: the path quoted after the comma.
        _run('explorer /select,"%s"' % path)
    elif platform.is_flatpak:
        _open_directory(path, bus)
    else:
        _show_items(path, bus)


def _run(command):
    from virtaal.support import helperprocess

    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=helperprocess.host_env(),
        )
    except OSError:
        logger.warning("Couldn't show %r", command, exc_info=True)


def _session_bus(bus):
    if bus is not None:
        return bus
    from gi.repository import Gio, GLib

    try:
        return Gio.bus_get_sync(Gio.BusType.SESSION, None)
    except GLib.Error as e:
        logger.debug('No session bus: %s', e)
        return None


def _show_items(path, bus):
    """The freedesktop file manager interface, which Nautilus, Dolphin,
    Nemo, Caja and Thunar answer."""
    from gi.repository import Gio, GLib

    bus = _session_bus(bus)
    if bus is None:
        _open_folder(path)
        return

    def done(bus, result):
        try:
            bus.call_finish(result)
        except GLib.Error as e:
            logger.debug('No file manager to show %s: %s', path, e)
            _open_folder(path)

    bus.call(
        *_FILE_MANAGER,
        'ShowItems',
        GLib.Variant('(ass)', ([GLib.filename_to_uri(path, None)], '')),
        None,
        Gio.DBusCallFlags.NONE,
        _TIMEOUT_MS,
        None,
        done,
    )


def _open_directory(path, bus):
    """The OpenURI portal's OpenDirectory, from inside a sandbox: it
    takes the file itself, as a descriptor."""
    from gi.repository import Gio, GLib

    bus = _session_bus(bus)
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_CLOEXEC', 0))
    except OSError as e:
        logger.debug("Can't open %s to show it: %s", path, e)
        fd = None
    if bus is None or fd is None:
        if fd is not None:
            os.close(fd)
        _open_folder(path)
        return
    fds = _fd_list(fd)

    def done(bus, result):
        try:
            bus.call_with_unix_fd_list_finish(result)
        except GLib.Error as e:
            logger.debug('The portal did not show %s: %s', path, e)
            _open_folder(path)

    bus.call_with_unix_fd_list(
        *_PORTAL,
        'OpenDirectory',
        GLib.Variant('(sha{sv})', ('', 0, {})),
        None,
        Gio.DBusCallFlags.NONE,
        _TIMEOUT_MS,
        fds,
        None,
        done,
    )


def _fd_list(fd):
    """A descriptor list for a D-Bus call, which takes C{fd} over."""
    from gi.repository import Gio

    return Gio.UnixFDList.new_from_array([fd])


def _open_folder(path):
    from virtaal.support import openmailto

    folder = os.path.dirname(path)
    if not openmailto.open(folder):
        logger.warning("Couldn't open %s", folder)
