#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os

import pytest
from gi.repository import GLib

from virtaal.common.platform import Platform
from virtaal.support import reveal

MAC = Platform(os_name='posix', sys_platform='darwin', environ={})
WINDOWS = Platform(os_name='nt', sys_platform='win32', environ={})
LINUX = Platform(os_name='posix', sys_platform='linux', environ={})
FLATPAK = Platform(os_name='posix', sys_platform='linux', environ={'FLATPAK_ID': 'x'})


@pytest.fixture
def launched(monkeypatch):
    """What show_in_folder() runs or opens instead of the real thing."""
    calls = []
    monkeypatch.setattr(
        reveal.subprocess, 'Popen', lambda command, **kwargs: calls.append(('run', command))
    )
    monkeypatch.setattr(
        'virtaal.support.openmailto.open', lambda target: calls.append(('open', target)) or True
    )
    return calls


class _Bus:
    """A session bus answering each call at once, or failing it."""

    def __init__(self, fails=False):
        self.fails = fails
        self.calls = []

    def _answer(self, done):
        done(self, 'the-result')

    def _finish(self, result):
        if self.fails:
            raise GLib.Error('org.freedesktop.DBus.Error.ServiceUnknown')

    def call(self, name, path, interface, method, params, *rest):
        self.calls.append((name, interface, method, params.unpack()))
        self._answer(rest[-1])

    def call_finish(self, result):
        self._finish(result)

    def call_with_unix_fd_list(self, name, path, interface, method, params, *rest):
        self.calls.append((name, interface, method, params.unpack()))
        self.fd_list = rest[3]
        self._answer(rest[-1])

    def call_with_unix_fd_list_finish(self, result):
        self._finish(result)


@pytest.fixture
def exported(tmp_path):
    path = tmp_path / 'my files' / 'af.tmx'
    path.parent.mkdir()
    path.write_text('')
    return str(path)


def test_finder_shows_the_file_on_macos(launched, exported):
    reveal.show_in_folder(exported, MAC)

    assert launched == [('run', ['open', '-R', exported])]


def test_explorer_shows_the_file_on_windows(launched, exported):
    reveal.show_in_folder(exported, WINDOWS)

    assert launched == [('run', 'explorer /select,"%s"' % exported)]


def test_the_file_manager_shows_the_file_on_linux(launched, exported):
    bus = _Bus()

    reveal.show_in_folder(exported, LINUX, bus)

    assert bus.calls == [
        (
            'org.freedesktop.FileManager1',
            'org.freedesktop.FileManager1',
            'ShowItems',
            ([GLib.filename_to_uri(exported, None)], ''),
        )
    ]
    assert launched == []


def test_without_a_file_manager_the_folder_opens_on_linux(launched, exported):
    reveal.show_in_folder(exported, LINUX, _Bus(fails=True))

    assert launched == [('open', os.path.dirname(exported))]


def test_without_a_session_bus_the_folder_opens(launched, exported, monkeypatch):
    monkeypatch.setattr(reveal, '_session_bus', lambda bus: None)

    reveal.show_in_folder(exported, LINUX)

    assert launched == [('open', os.path.dirname(exported))]


def test_the_portal_shows_the_file_in_a_flatpak(launched, exported, monkeypatch):
    descriptors = []
    monkeypatch.setattr(reveal, '_fd_list', lambda fd: descriptors.append(fd) or 'the-fd-list')
    bus = _Bus()

    reveal.show_in_folder(exported, FLATPAK, bus)

    assert bus.calls == [
        (
            'org.freedesktop.portal.Desktop',
            'org.freedesktop.portal.OpenURI',
            'OpenDirectory',
            ('', 0, {}),
        )
    ]
    assert bus.fd_list == 'the-fd-list'
    # The descriptor is the exported file's.
    (fd,) = descriptors
    assert os.path.samestat(os.fstat(fd), os.stat(exported))
    os.close(fd)
    assert launched == []


def test_without_the_portal_the_folder_opens_in_a_flatpak(launched, exported, monkeypatch):
    descriptors = []
    monkeypatch.setattr(reveal, '_fd_list', lambda fd: descriptors.append(fd) or 'the-fd-list')

    reveal.show_in_folder(exported, FLATPAK, _Bus(fails=True))

    os.close(descriptors[0])
    assert launched == [('open', os.path.dirname(exported))]


@pytest.mark.parametrize(
    'platform', [MAC, WINDOWS, LINUX, FLATPAK], ids=['macos', 'windows', 'linux', 'flatpak']
)
def test_a_file_that_is_gone_opens_its_folder(launched, tmp_path, platform):
    bus = _Bus()

    reveal.show_in_folder(str(tmp_path / 'gone.tmx'), platform, bus)

    assert bus.calls == []
    assert launched == [('open', str(tmp_path))]


def test_a_program_that_cant_start_is_logged(monkeypatch, exported, caplog):
    def fail(command, **kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(reveal.subprocess, 'Popen', fail)

    reveal.show_in_folder(exported, MAC)

    assert "Couldn't show" in caplog.text


def test_without_a_session_bus_the_folder_opens_in_a_flatpak(launched, exported, monkeypatch):
    monkeypatch.setattr(reveal, '_session_bus', lambda bus: None)
    closed = []
    real_close = os.close
    monkeypatch.setattr(reveal.os, 'close', lambda fd: closed.append(fd) or real_close(fd))

    reveal.show_in_folder(exported, FLATPAK)

    # The descriptor opened for the portal is closed again.
    assert len(closed) == 1
    assert launched == [('open', os.path.dirname(exported))]


def test_a_file_that_cant_be_read_opens_its_folder_in_a_flatpak(launched, exported, monkeypatch):
    def refuse(path, flags):
        raise PermissionError(path)

    monkeypatch.setattr(reveal.os, 'open', refuse)
    bus = _Bus()

    reveal.show_in_folder(exported, FLATPAK, bus)

    assert bus.calls == []
    assert launched == [('open', os.path.dirname(exported))]


def test_the_session_bus_is_the_desktops(monkeypatch):
    from gi.repository import Gio

    monkeypatch.setattr(Gio, 'bus_get_sync', lambda bus_type, cancellable: ('bus', bus_type))

    assert reveal._session_bus(None) == ('bus', Gio.BusType.SESSION)
    assert reveal._session_bus('given') == 'given'


def test_no_session_bus_is_none(monkeypatch):
    from gi.repository import Gio

    def fail(bus_type, cancellable):
        raise GLib.Error('Cannot autolaunch D-Bus without X11 $DISPLAY')

    monkeypatch.setattr(Gio, 'bus_get_sync', fail)

    assert reveal._session_bus(None) is None


@pytest.mark.skipif(os.name == 'nt', reason='descriptor lists are Unix only')
def test_the_descriptor_list_holds_the_file(exported):
    fd = os.open(exported, os.O_RDONLY)

    fds = reveal._fd_list(fd)

    assert fds.get_length() == 1


def test_a_folder_that_cant_be_opened_is_logged(monkeypatch, tmp_path, caplog):
    monkeypatch.setattr('virtaal.support.openmailto.open', lambda target: False)

    reveal.show_in_folder(str(tmp_path / 'gone.tmx'), MAC)

    assert "Couldn't open %s" % tmp_path in caplog.text
