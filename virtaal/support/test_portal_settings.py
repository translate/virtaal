#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import shutil
import subprocess
import sys
import time

import pytest
from gi.repository import Gio, GLib, Gtk

from virtaal.support import portal_settings
from virtaal.support.portal_settings import (
    PortalSetting,
    prefers_dark,
    sandbox_theme,
    theme_exists,
)


@pytest.mark.parametrize(
    'value, expected',
    [
        (1, True),
        (0, False),
        (2, False),
        (3, False),
        (-1, False),
        ('1', None),
        (True, None),
        (None, None),
    ],
)
def test_prefers_dark(value, expected):
    assert prefers_dark(value) is expected


class _FakeConnection:
    """Records the portal calls; answer() completes the last one."""

    def __init__(self):
        self.calls = []
        self.subscriptions = []

    def signal_subscribe(self, *args):
        self.subscriptions.append(args)
        return 1

    def call(
        self,
        name,
        path,
        interface,
        method,
        parameters,
        reply_type,
        flags,
        timeout,
        cancellable,
        callback,
        user_data,
    ):
        self.calls.append(
            (
                name,
                path,
                interface,
                method,
                parameters.unpack(),
                reply_type.dup_string(),
                timeout,
                callback,
                user_data,
            )
        )

    def call_finish(self, result):
        if isinstance(result, GLib.Error):
            raise result
        return result

    def answer(self, result):
        callback, user_data = self.calls[-1][-2:]
        callback(self, result, user_data)

    def emit(self, namespace, key, value):
        handler = self.subscriptions[-1][-1]
        handler(
            self,
            ':1.1',
            portal_settings.PORTAL_PATH,
            portal_settings.SETTINGS_INTERFACE,
            'SettingChanged',
            GLib.Variant('(ssv)', (namespace, key, value)),
        )


def _started():
    reported = []
    connection = _FakeConnection()
    PortalSetting('org.freedesktop.appearance', 'color-scheme', reported.append).start(connection)
    return connection, reported


def _dbus_error(code, message='error'):
    return GLib.Error.new_literal(Gio.dbus_error_quark(), message, code)


def test_start_subscribes_to_appearance_changes_then_reads_with_read_one():
    connection, reported = _started()

    [subscription] = connection.subscriptions
    assert subscription[:6] == (
        'org.freedesktop.portal.Desktop',
        'org.freedesktop.portal.Settings',
        'SettingChanged',
        '/org/freedesktop/portal/desktop',
        'org.freedesktop.appearance',
        Gio.DBusSignalFlags.NONE,
    )
    [call] = connection.calls
    assert call[:7] == (
        'org.freedesktop.portal.Desktop',
        '/org/freedesktop/portal/desktop',
        'org.freedesktop.portal.Settings',
        'ReadOne',
        ('org.freedesktop.appearance', 'color-scheme'),
        '(v)',
        portal_settings.TIMEOUT_MS,
    )
    assert reported == []


def test_read_one_reports_the_value():
    connection, reported = _started()

    connection.answer(GLib.Variant('(v)', (GLib.Variant('u', 1),)))

    assert reported == [1]


def test_falls_back_to_read_on_an_old_portal_and_unwraps_its_extra_variant():
    connection, reported = _started()

    connection.answer(_dbus_error(Gio.DBusError.UNKNOWN_METHOD))

    assert [call[3] for call in connection.calls] == ['ReadOne', 'Read']
    connection.answer(GLib.Variant('(v)', (GLib.Variant('v', GLib.Variant('u', 1)),)))
    assert reported == [1]


def test_read_failing_too_reports_nothing():
    connection, reported = _started()
    connection.answer(_dbus_error(Gio.DBusError.UNKNOWN_METHOD))

    connection.answer(_dbus_error(Gio.DBusError.UNKNOWN_METHOD))

    assert [call[3] for call in connection.calls] == ['ReadOne', 'Read']
    assert reported == []


@pytest.mark.parametrize(
    'code', [Gio.DBusError.SERVICE_UNKNOWN, Gio.DBusError.NO_REPLY, Gio.DBusError.FAILED]
)
def test_no_portal_or_missing_key_reports_nothing(code):
    connection, reported = _started()

    connection.answer(_dbus_error(code))

    assert [call[3] for call in connection.calls] == ['ReadOne']
    assert reported == []


def test_setting_changed_reports_the_new_value():
    connection, reported = _started()

    connection.emit('org.freedesktop.appearance', 'color-scheme', GLib.Variant('u', 1))
    connection.emit('org.freedesktop.appearance', 'color-scheme', GLib.Variant('u', 0))

    assert reported == [1, 0]


@pytest.mark.parametrize(
    'namespace, key',
    [
        ('org.gnome.desktop.interface', 'color-scheme'),
        ('org.freedesktop.appearance', 'accent-color'),
    ],
)
def test_setting_changed_ignores_other_settings(namespace, key):
    connection, reported = _started()

    connection.emit(namespace, key, GLib.Variant('u', 1))

    assert reported == []


def test_setting_changed_ignores_a_malformed_signal():
    connection, reported = _started()
    handler = connection.subscriptions[-1][-1]

    handler(
        connection,
        ':1.1',
        portal_settings.PORTAL_PATH,
        portal_settings.SETTINGS_INTERFACE,
        'SettingChanged',
        GLib.Variant('(ss)', ('org.freedesktop.appearance', 'color-scheme')),
    )

    assert reported == []


def test_start_without_a_connection_gets_the_session_bus_asynchronously(monkeypatch):
    requested = []
    monkeypatch.setattr(portal_settings.Gio, 'bus_get', lambda *args: requested.append(args))
    watcher = PortalSetting('org.freedesktop.appearance', 'color-scheme', lambda value: None)

    watcher.start()

    assert requested == [(Gio.BusType.SESSION, None, watcher._on_bus)]


def test_no_session_bus_reports_nothing(monkeypatch):
    def _raise(result):
        raise _dbus_error(Gio.DBusError.FILE_NOT_FOUND)

    monkeypatch.setattr(portal_settings.Gio, 'bus_get_finish', _raise)
    reported = []

    PortalSetting('org.freedesktop.appearance', 'color-scheme', reported.append)._on_bus(
        None, object()
    )

    assert reported == []


# A fake portal on a private session bus: the real D-Bus calls, signal
# matching and variant shapes, not a stand-in connection.

_BUS_CONFIG = """<!DOCTYPE busconfig PUBLIC "-//freedesktop//DTD D-Bus Bus Configuration 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/busconfig.dtd">
<busconfig>
  <type>session</type>
  <listen>unix:dir={dir}</listen>
  <auth>EXTERNAL</auth>
  <policy context="default">
    <allow send_destination="*" eavesdrop="true"/>
    <allow eavesdrop="true"/>
    <allow own="*"/>
  </policy>
</busconfig>
"""

_SETTINGS_XML = """<node><interface name="org.freedesktop.portal.Settings">
  <method name="Read"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>
  {read_one}
  <signal name="SettingChanged"><arg type="s"/><arg type="s"/><arg type="v"/></signal>
</interface></node>"""

_READ_ONE = '<method name="ReadOne"><arg type="s" direction="in"/><arg type="s" direction="in"/><arg type="v" direction="out"/></method>'


def _wait_for(predicate, timeout=5):
    context = GLib.MainContext.default()
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.005)
    return predicate()


@pytest.fixture
def session_bus(tmp_path):
    if not sys.platform.startswith('linux') or shutil.which('dbus-daemon') is None:
        pytest.skip('needs dbus-daemon (the settings portal is Linux-only)')
    config = tmp_path / 'bus.conf'
    config.write_text(_BUS_CONFIG.format(dir=tmp_path), encoding='utf-8')
    daemon = subprocess.Popen(
        ['dbus-daemon', '--nofork', '--print-address=1', f'--config-file={config}'],
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        address = daemon.stdout.readline().strip()
        yield address
    finally:
        daemon.kill()
        daemon.wait()
        daemon.stdout.close()


def _connect(address):
    return Gio.DBusConnection.new_for_address_sync(
        address,
        Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
        | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION,
        None,
        None,
    )


class _FakePortal:
    """The settings portal on a private bus; C{settings} maps
    (namespace, key) to a GLib.Variant."""

    def __init__(self, address, settings, read_one=True):
        self.settings = settings
        self.connection = _connect(address)
        node = Gio.DBusNodeInfo.new_for_xml(
            _SETTINGS_XML.format(read_one=_READ_ONE if read_one else '')
        )
        self.connection.register_object(
            portal_settings.PORTAL_PATH, node.interfaces[0], self._on_call, None, None
        )
        self.connection.call_sync(
            'org.freedesktop.DBus',
            '/org/freedesktop/DBus',
            'org.freedesktop.DBus',
            'RequestName',
            GLib.Variant('(su)', (portal_settings.PORTAL_NAME, 0)),
            None,
            Gio.DBusCallFlags.NONE,
            -1,
            None,
        )

    def _on_call(self, _connection, _sender, _path, _interface, method, parameters, invocation):
        variant = self.settings.get(parameters.unpack())
        if variant is None:
            invocation.return_dbus_error(
                'org.freedesktop.portal.Error.NotFound', 'Requested setting not found'
            )
            return
        if method == 'Read':
            variant = GLib.Variant('v', variant)
        invocation.return_value(GLib.Variant('(v)', (variant,)))

    def change(self, namespace, key, variant):
        self.settings[(namespace, key)] = variant
        self.connection.emit_signal(
            None,
            portal_settings.PORTAL_PATH,
            portal_settings.SETTINGS_INTERFACE,
            'SettingChanged',
            GLib.Variant('(ssv)', (namespace, key, variant)),
        )
        self.connection.flush_sync(None)


_KEY = ('org.freedesktop.appearance', 'color-scheme')
_THEME = ('org.gnome.desktop.interface', 'gtk-theme')


def _u(value):
    return GLib.Variant('u', value)


@pytest.mark.parametrize('read_one', [True, False], ids=['ReadOne', 'Read'])
def test_real_portal_read_and_live_changes(session_bus, read_one):
    portal = _FakePortal(session_bus, {_KEY: _u(1)}, read_one=read_one)
    reported = []
    PortalSetting(*_KEY, reported.append).start(_connect(session_bus))

    assert _wait_for(lambda: reported == [1])

    portal.change('org.gnome.desktop.interface', 'color-scheme', GLib.Variant('s', 'default'))
    portal.change('org.freedesktop.appearance', 'contrast', _u(0))
    portal.change(*_KEY, _u(2))
    assert _wait_for(lambda: len(reported) > 1)
    assert reported == [1, 2]


def test_real_portal_reports_the_gtk_theme_alongside_the_colour_scheme(session_bus):
    portal = _FakePortal(session_bus, {_KEY: _u(0), _THEME: GLib.Variant('s', 'Yaru')})
    schemes, themes = [], []
    connection = _connect(session_bus)
    PortalSetting(*_KEY, schemes.append).start(connection)
    PortalSetting(*_THEME, themes.append).start(connection)
    assert _wait_for(lambda: schemes == [0] and themes == ['Yaru'])

    # Ubuntu's Appearance > Dark.
    portal.change('org.gnome.desktop.interface', 'color-scheme', GLib.Variant('s', 'prefer-dark'))
    portal.change(*_KEY, _u(1))
    portal.change(*_THEME, GLib.Variant('s', 'Yaru-dark'))
    portal.change('org.gnome.desktop.interface', 'icon-theme', GLib.Variant('s', 'Yaru-dark'))

    assert _wait_for(lambda: themes == ['Yaru', 'Yaru-dark'])
    assert schemes == [0, 1]


def test_real_portal_without_the_key_reports_nothing_but_still_follows_changes(session_bus):
    portal = _FakePortal(session_bus, {})
    reported = []
    watcher = PortalSetting(*_KEY, reported.append)
    connection = _connect(session_bus)
    read = []
    original_on_read = watcher._on_read
    watcher._on_read = lambda *args: (original_on_read(*args), read.append(args[-1]))
    watcher.start(connection)

    assert _wait_for(lambda: read == ['ReadOne'])
    assert reported == []

    portal.change(*_KEY, _u(1))
    assert _wait_for(lambda: reported == [1])


def test_real_bus_without_a_portal_reports_nothing(session_bus):
    reported = []
    watcher = PortalSetting(*_KEY, reported.append)
    read = []
    original_on_read = watcher._on_read
    watcher._on_read = lambda *args: (original_on_read(*args), read.append(args[-1]))
    watcher.start(_connect(session_bus))

    assert _wait_for(lambda: read == ['ReadOne'])
    assert reported == []


# theme_exists() / sandbox_theme()


@pytest.mark.parametrize('name', ['Adwaita', 'HighContrast'])
def test_gtk_built_in_themes_exist(name):
    assert theme_exists(name)
    assert sandbox_theme(name) == name


@pytest.mark.parametrize('name', ['', None, 'No-such-theme-dark', '../Adwaita', 'Adwaita/gtk-3.0'])
def test_missing_or_odd_theme_names_fall_back_to_adwaita(theme_roots, name):
    assert not theme_exists(name)
    assert sandbox_theme(name) == 'Adwaita'


@pytest.fixture
def theme_roots(monkeypatch, tmp_path):
    """Every place theme_exists() looks, empty and under tmp_path."""
    roots = {name: tmp_path / name for name in ('data', 'home', 'system', 'prefix')}
    monkeypatch.setattr(portal_settings.GLib, 'get_user_data_dir', lambda: str(roots['data']))
    monkeypatch.setattr(portal_settings.GLib, 'get_home_dir', lambda: str(roots['home']))
    monkeypatch.setattr(
        portal_settings.GLib, 'get_system_data_dirs', lambda: [str(roots['system'])]
    )
    monkeypatch.setenv('GTK_DATA_PREFIX', str(roots['prefix']))
    return roots


def _add_theme(base, name, version):
    css = base / name / version / 'gtk.css'
    css.parent.mkdir(parents=True)
    css.write_text('', encoding='utf-8')


@pytest.mark.parametrize(
    'root, subdir',
    [
        ('data', 'themes'),
        ('home', '.themes'),
        ('system', 'themes'),
        ('prefix', 'share/themes'),
    ],
)
def test_a_theme_in_any_gtk_theme_dir_exists(theme_roots, root, subdir):
    _add_theme(theme_roots[root] / subdir, 'Test-theme-dark', 'gtk-3.0')

    assert theme_exists('Test-theme-dark')
    assert sandbox_theme('Test-theme-dark') == 'Test-theme-dark'


@pytest.mark.parametrize('minor', [0, 20, 24])
def test_a_theme_for_this_gtk_or_an_older_one_exists(theme_roots, minor):
    if minor > Gtk.get_minor_version():
        pytest.skip(f'GTK 3.{Gtk.get_minor_version()} only reads themes up to its own version')
    _add_theme(theme_roots['data'] / 'themes', 'Test-theme-dark', f'gtk-3.{minor}')

    assert theme_exists('Test-theme-dark')


def test_a_theme_dir_for_gtk_4_or_an_unread_gtk_3_doesnt_count(theme_roots):
    for version in ('gtk-4.0', 'gtk-3.12', f'gtk-3.{Gtk.get_minor_version() + 2}'):
        _add_theme(theme_roots['data'] / 'themes', 'Test-theme-dark', version)

    assert not theme_exists('Test-theme-dark')
    assert sandbox_theme('Test-theme-dark') == 'Adwaita'
