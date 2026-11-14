#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import ctypes
import ctypes.util
import locale
import logging
import os
import subprocess
from contextlib import contextmanager
from functools import cache, cached_property

from gi.repository import Gdk, GLib, Gtk

from virtaal.common import pan_app
from virtaal.common.pan_app import ngettext
from virtaal.common.platform import platform
from virtaal.common.utils import collation_key
from virtaal.support.libi18n.locale import rebind_library_domain
from virtaal.views import rendering, theme
from virtaal.views.macmenu import (
    menu_title,
    strip_bracket_mnemonics,
    strip_window_access_keys,
)

from .baseview import BaseView


def save_extensions(store_type, current_filename):
    """The extensions translate-toolkit gives the store_type format, the
    current file's own first; just the current file's when the format
    has none listed."""
    from translate.storage import factory

    extensions = next(
        (list(exts) for name, exts, _mimetypes in factory.supported_files() if name == store_type),
        [],
    )
    name = os.path.basename(current_filename or '')
    root, ext = os.path.splitext(name)
    if ext[1:].lower() in factory.decompressclass:
        ext = os.path.splitext(root)[1]
    ext = ext[1:]
    if not ext:
        return extensions
    for known in extensions:
        if known.lower() == ext.lower():
            extensions.remove(known)
            return [known] + extensions
    return extensions or [ext]


def with_extension(filename, extensions):
    """filename with extensions[0] added, unless it ends in a translation
    format's extension, compressed or not."""
    if not extensions:
        return filename
    from translate.storage import factory

    known = {ext.lower() for _name, exts, _mimetypes in factory.supported_files() for ext in exts}
    known.update(ext.lower() for ext in extensions)
    filename = filename.rstrip('.')
    parts = os.path.basename(filename).lower().split('.')[1:]
    if parts and parts[-1] in factory.decompressclass:
        parts.pop()
    if parts and parts[-1] in known:
        return filename
    return filename + '.' + extensions[0]


# GTK's own file chooser wording, translated from its catalog.
_REPLACE_QUESTION = 'A file named “%s” already exists.  Do you want to replace it?'
_REPLACE_DETAIL = 'The file already exists in “%s”.  Replacing it will overwrite its contents.'


def _gtk_text(msgid):
    """GTK's own translation of msgid, kept out of virtaal.pot."""
    return GLib.dgettext('gtk30', msgid)


def _file_name(path):
    """A file's or folder's name, for a notice that has the full path in
    its tooltip."""
    return os.path.basename(os.path.normpath(path)) or path


def _format_time(timestamp):
    """timestamp as the UI language writes a time, with the date unless
    it is today."""
    import datetime

    from babel.dates import format_datetime, format_time

    from virtaal.support.libi18n.numbers import localise_digits, ui_locale

    when = datetime.datetime.fromtimestamp(timestamp)
    locale = ui_locale()
    if when.date() == datetime.date.today():
        text = format_time(when, 'short', locale=locale)
    else:
        text = format_datetime(when, 'short', locale=locale)
    return localise_digits(text, locale)


def _nswindow(gdk_window):
    """ctypes.CDLL(None) reuses libgdk, already loaded via
    gi.repository.Gdk, rather than a hardcoded library path.
    hash() on a PyGObject object is its underlying GObject
    pointer - a long-standing PyGObject convention."""
    libgdk = ctypes.CDLL(None)
    libgdk.gdk_quartz_window_get_nswindow.restype = ctypes.c_void_p
    libgdk.gdk_quartz_window_get_nswindow.argtypes = [ctypes.c_void_p]
    return libgdk.gdk_quartz_window_get_nswindow(ctypes.c_void_p(hash(gdk_window)))


def _set_document_edited(gdk_window, edited):
    nswindow_ptr = _nswindow(gdk_window)

    objc = ctypes.CDLL(ctypes.util.find_library("objc"))
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.objc_msgSend.restype = None
    objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]
    sel = objc.sel_registerName(b"setDocumentEdited:")
    objc.objc_msgSend(ctypes.c_void_p(nswindow_ptr), sel, edited)


@cache
def _objc_runtime():
    objc = ctypes.CDLL(ctypes.util.find_library("objc"))
    objc.sel_registerName.restype = ctypes.c_void_p
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    return objc


def _objc_sel(name):
    return _objc_runtime().sel_registerName(name.encode())


def _objc_class(name):
    return _objc_runtime().objc_getClass(name.encode())


def _objc_send(receiver, selector, *args, argtypes=None, restype=ctypes.c_void_p):
    f = ctypes.CDLL(None).objc_msgSend
    f.restype = restype
    f.argtypes = [ctypes.c_void_p, ctypes.c_void_p] + (argtypes or [ctypes.c_void_p] * len(args))
    return f(receiver, _objc_sel(selector), *args)


def native_window_active():
    """Whether a native macOS window, such as a file panel
    (Gtk.FileChooserNative), has the focus: the native menu bar's
    shortcuts still reach Virtaal's menu items then (#5372)."""
    if not platform.is_mac:
        return False
    nsapp = _objc_send(_objc_class("NSApplication"), "sharedApplication")
    key_window = _objc_send(nsapp, "keyWindow")
    return bool(key_window) and all(
        _nswindow(window.get_window()) != key_window
        for window in Gtk.Window.list_toplevels()
        if window.get_window() is not None
    )


def send_to_native_window(action):
    """Sends AppKit's C{action}, such as "paste:", to the native window
    with the focus, if one has it; returns whether one had."""
    if not native_window_active():
        return False
    nsapp = _objc_send(_objc_class("NSApplication"), "sharedApplication")
    _objc_send(nsapp, "sendAction:to:from:", _objc_sel(action), None, None, restype=ctypes.c_bool)
    return True


# The main window's MenuLocks for a dialog and for a native panel, which
# leaves only the Edit items the panel takes, once the macOS menu bar is
# set up.
_panel_menus = None


def run_native(chooser):
    """C{chooser.run()} for a native file chooser. On macOS the menu bar
    stays live over its panel: only the Edit items it takes, sent to it,
    stay usable (#5376)."""
    if _panel_menus is None:
        return chooser.run()
    dialog_lock, panel_lock = _panel_menus
    was_locked = dialog_lock.locked
    dialog_lock.unlock()
    panel_lock.lock(enable=True)
    try:
        return chooser.run()
    finally:
        panel_lock.unlock()
        if was_locked:
            dialog_lock.lock()


def _disable_window_tabbing():
    """macOS adds Show Tab Bar and Show All Tabs to the View menu while
    automatic window tabbing is on; Virtaal has one window (#4615)."""
    _objc_send(
        _objc_class("NSWindow"),
        "setAllowsAutomaticWindowTabbing:",
        False,
        argtypes=[ctypes.c_bool],
        restype=None,
    )


def _wait_for_draw(widget, timeout=300):
    """Run the main loop until C{widget} has drawn and 50ms more, so the
    frame reaches the screen before the caller blocks the main loop;
    at most C{timeout} ms."""
    # Not "while Gtk.events_pending()": inside a native macOS menu's
    # action it reports nothing pending, and nothing is drawn.
    if not widget.is_drawable():
        return
    from gi.repository import GLib

    loop = GLib.MainLoop()

    def on_draw(*args):
        widget.disconnect(handler)
        sources.append(GLib.timeout_add(50, loop.quit))
        return False

    handler = widget.connect_after('draw', on_draw)
    sources = [GLib.timeout_add(timeout, loop.quit)]
    widget.queue_draw()
    loop.run()
    if widget.handler_is_connected(handler):
        widget.disconnect(handler)
    for source in sources:
        if GLib.MainContext.default().find_source_by_id(source):
            GLib.source_remove(source)


def _note_recent_document(path):
    """Feeds macOS's own document-tracking, independent of
    GtkosxApplication (works even without gtk-mac-integration
    installed) - the Dock icon's right-click menu and File > Open
    Recent both come from here, complete with real Finder file-type
    icons, and AppKit re-reads this list live on every right-click.
    Clicking an entry re-delivers it through the same
    NSApplicationOpenFile signal a Finder double-click uses."""
    nsstring = _objc_send(
        _objc_class("NSString"), "stringWithUTF8String:", path.encode(), argtypes=[ctypes.c_char_p]
    )
    url = _objc_send(_objc_class("NSURL"), "fileURLWithPath:", nsstring)
    shared = _objc_send(_objc_class("NSDocumentController"), "sharedDocumentController")
    _objc_send(shared, "noteNewRecentDocumentURL:", url, restype=None)


def _set_native_help_menu():
    """GtkosxApplication.set_help_menu() never tells AppKit, which then
    only adds its search field to a menu titled with its own "Help"."""
    nsapp = _objc_send(_objc_class("NSApplication"), "sharedApplication")
    menubar = _objc_send(nsapp, "mainMenu")
    if not menubar or not _objc_send(
        menubar, "respondsToSelector:", _objc_sel("helpMenu"), restype=ctypes.c_bool
    ):
        return
    item = _objc_send(menubar, "helpMenu")
    submenu = _objc_send(item, "submenu") if item else None
    if submenu:
        _objc_send(nsapp, "setHelpMenu:", submenu, restype=None)


def _find_native_menu_item(menu, title):
    for i in range(_objc_send(menu, "numberOfItems", restype=ctypes.c_long)):
        item = _objc_send(menu, "itemAtIndex:", i, argtypes=[ctypes.c_long])
        item_title = _objc_send(_objc_send(item, "title"), "UTF8String", restype=ctypes.c_char_p)
        if item_title and item_title.decode() == title:
            return item
        submenu = _objc_send(item, "submenu")
        if submenu:
            found = _find_native_menu_item(submenu, title)
            if found:
                return found
    return None


# The language-change notice's Restart; any positive id is the app's own.
RESTART_RESPONSE = 1

NS_SHIFT_KEY_MASK = 1 << 17
NS_CONTROL_KEY_MASK = 1 << 18


def _set_native_return_key(title, modifiers):
    """gtk-mac-integration has no key equivalent for Return, so the
    native menu shows no shortcut for an item bound to it (#3993)."""
    nsapp = _objc_send(_objc_class("NSApplication"), "sharedApplication")
    menubar = _objc_send(nsapp, "mainMenu")
    item = _find_native_menu_item(menubar, title) if menubar else None
    if not item:
        return
    key = _objc_send(
        _objc_class("NSString"), "stringWithUTF8String:", b"\r", argtypes=[ctypes.c_char_p]
    )
    _objc_send(item, "setKeyEquivalent:", key, restype=None)
    _objc_send(
        item, "setKeyEquivalentModifierMask:", modifiers, argtypes=[ctypes.c_ulong], restype=None
    )


def add_translation_file_filters(chooser, extra_formats=()):
    """Give a file chooser the Open dialog's filters: all supported
    files, each format, and all files. C{extra_formats}: (name,
    extensions) of more formats to offer."""
    all_supported_filter = Gtk.FileFilter()
    all_supported_filter.set_name(_("All Supported Files"))
    chooser.add_filter(all_supported_filter)
    from translate.storage import factory as storage_factory

    formats = list(storage_factory.supported_files())
    formats += [(name, extensions, []) for name, extensions in extra_formats]
    supported_files_dict = dict(
        [(_(name), (extensions, mimetypes)) for name, extensions, mimetypes in formats]
    )
    supported_file_names = list(supported_files_dict.keys())
    supported_file_names.sort(key=collation_key)
    for name in supported_file_names:
        extensions, mimetypes = supported_files_dict[name]
        new_filter = Gtk.FileFilter()
        new_filter.set_name(name)
        # Extensions only - mimetypes prevent native file dialogues.
        if extensions:
            for extension in extensions:
                new_filter.add_pattern("*." + extension)
                all_supported_filter.add_pattern("*." + extension)
                for compress_extension in storage_factory.decompressclass.keys():
                    new_filter.add_pattern("*.%s.%s" % (extension, compress_extension))
                    all_supported_filter.add_pattern("*.%s.%s" % (extension, compress_extension))
        chooser.add_filter(new_filter)

    # proj_filter = Gtk.FileFilter()
    # proj_filter.set_name(_('Translate project bundles'))
    # proj_filter.add_pattern('*.zip')
    # all_supported_filter.add_pattern('*.zip')
    # chooser.add_filter(proj_filter)

    all_filter = Gtk.FileFilter()
    all_filter.set_name(_("All Files"))
    all_filter.add_pattern("*")
    chooser.add_filter(all_filter)


def fill_dialog(dialog, title='', message='', markup=''):
    dialog.set_title(title)
    if markup:
        dialog.set_markup(markup)
    else:
        dialog.set_markup(GLib.markup_escape_text(message))


class EntryDialog(Gtk.Dialog):
    """A simple dialog containing a dialog for user input."""

    def __init__(self, parent):
        super().__init__(title='Input Dialog', transient_for=parent)
        self.set_size_request(450, 100)

        self.lbl_message = Gtk.Label()
        self.vbox.pack_start(self.lbl_message, True, True, 0)

        self.ent_input = Gtk.Entry()
        self.ent_input.set_activates_default(True)
        self.vbox.pack_start(self.ent_input, True, True, 0)

        self.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        self.ok_button = self.add_button(_("_OK"), Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)

    def run(self, title=None, message=None, keepInput=False):
        if message:
            self.set_message(message)
        if title:
            self.set_title(title)

        if not keepInput:
            self.ent_input.set_text('')

        self.show_all()
        self.present()
        self.ent_input.grab_focus()
        response = super().run()

        return response, self.ent_input.get_text()

    def set_message(self, message):
        self.lbl_message.set_markup(message)

    def set_title(self, title):
        super().set_title(title)


# XXX: This class is based on main_window.py:Virtaal from the pre-MVC days (Virtaal 0.2).
class MainView(BaseView):
    """The view containing the main window and menus."""

    # INITIALIZERS #
    def __init__(self, controller):
        """Constructor.
        @type  controller: virtaal.controllers.MainController
        @param controller: The controller that this view is "connected" to."""
        self.controller = controller
        self.modified = False
        self._tooltip_fg_provider = None

        settings = Gtk.Settings.get_default()
        font_name = settings.get_property('gtk-font-name')
        if font_name:
            settings.set_property('gtk-font-name', rendering.with_font_fallbacks(font_name))

        if platform.is_windows:
            # Make sure that rule-hints are shown in Windows
            provider = Gtk.CssProvider()
            provider.load_from_data(b'treeview { -GtkTreeView-allow-rules: 1; }')
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )

        # Set the GtkBuilder file
        self.gui = self.load_builder_file(
            ["virtaal", "virtaal.ui"], root='MainWindow', domain="virtaal"
        )
        self.main_window = self.gui.get_object("MainWindow")

        # The classic menu bar:
        self.menubar = self.gui.get_object('menubar')
        # The menu structure, regardless of where it is shown (initially the menubar):
        self.menu_structure = self.menubar
        self.status_bar = self.gui.get_object("status_bar")
        self.status_bar.set_sensitive(False)
        self.statusbar_context_id = self.status_bar.get_context_id("statusbar")
        # Only used in full screen, initialised as needed
        self.btn_app = None
        self.app_menu = None

        self._appearance_poll_source = None
        self.main_window.connect('destroy', self._stop_appearance_polling)
        if platform.is_mac:
            self._setup_macos_integration()
        elif platform.is_windows:
            self._setup_windows_integration()
        elif platform.is_flatpak:
            self._setup_flatpak_integration()

        self.main_window.connect('destroy', self._on_quit)
        self.main_window.connect('delete-event', self._on_quit)
        self._connect_menu_signals()

        self._restore_window_geometry()
        self._top_window = self.main_window

        self.main_window.connect('window-state-event', self._on_window_state_event)

        self.controller.connect('controller-registered', self._on_controller_registered)
        self._setup_key_bindings()
        self._track_window_state()
        self._setup_dnd()
        from gi.repository import GLib

        GLib.idle_add(self._setup_recent_files, priority=GLib.PRIORITY_LOW)
        self.main_window.connect('style-set', self._on_style_set)
        self.main_window.connect('style-updated', self._on_style_set)

    def _connect_menu_signals(self):
        # File menu signals
        self.gui.get_object('mnu_open').connect('activate', self._on_file_open)
        self.gui.get_object('mnu_save').connect('activate', self._on_file_save)
        self.gui.get_object('mnu_saveas').connect('activate', self._on_file_saveas)
        self.gui.get_object('mnu_close').connect('activate', self._on_file_close)
        self.gui.get_object('mnu_update').connect('activate', self._on_file_update)
        self.gui.get_object('mnu_binary_export').connect('activate', self._on_file_binary_export)
        self.gui.get_object('mnu_revert').connect('activate', self._on_file_revert)
        self.gui.get_object('mnu_quit').connect('activate', self._on_quit)
        # Navigation menu signals
        self.gui.get_object('mnu_next_unit').connect('activate', self._on_next_unit)
        self.gui.get_object('mnu_state_advance').connect('activate', self._on_state_advance)
        self.gui.get_object('mnu_state_reverse').connect('activate', self._on_state_reverse)
        # View menu signals
        self.gui.get_object('mnu_fullscreen').connect('activate', self._on_fullscreen)
        # Help menu signals
        self.gui.get_object('mnu_documentation').connect('activate', self._on_documentation)
        self.gui.get_object('mnu_tutorial').connect('activate', self._on_tutorial)
        self.gui.get_object('mnu_localization_guide').connect(
            'activate', self._on_localization_guide
        )
        self.gui.get_object('mnu_report_bug').connect('activate', self._on_report_bug)
        mnu_show_logs = self.gui.get_object('mnu_show_logs')
        # Matches pan_app.py's own gate on writing these logs at all.
        if platform.is_windows and platform.is_frozen:
            mnu_show_logs.connect('activate', self._on_show_logs)
        else:
            mnu_show_logs.hide()
        self.gui.get_object('mnu_shortcuts').connect('activate', self._on_shortcuts)
        self.gui.get_object('mnu_about').connect('activate', self._on_help_about)

    def _restore_window_geometry(self):
        self.main_window.set_icon_from_file(pan_app.get_abs_data_filename(["icons", "virtaal.png"]))
        general, defaults = pan_app.settings.general, pan_app.Settings.general
        # GDK's limit for a window's size and position.
        self.main_window.resize(
            pan_app.config_int(
                general['windowwidth'], defaults['windowwidth'], 1, 32767, 'windowwidth'
            ),
            pan_app.config_int(
                general['windowheight'], defaults['windowheight'], 1, 32767, 'windowheight'
            ),
        )
        windowx = general['windowx']
        windowy = general['windowy']
        if windowx != '' and windowy != '':
            windowx = pan_app.config_int(windowx, None, -32768, 32767, 'windowx')
            windowy = pan_app.config_int(windowy, None, -32768, 32767, 'windowy')
            if windowx is not None and windowy is not None:
                self.main_window.move(windowx, windowy)

    def _detect_macos_is_dark(self):
        try:
            return (
                subprocess.run(
                    ["defaults", "read", "-g", "AppleInterfaceStyle"], capture_output=True
                ).stdout.strip()
                == b"Dark"
            )
        except (OSError, subprocess.SubprocessError):
            logging.exception("Couldn't determine macOS appearance")
            return None

    def _apply_appearance(self, detect_is_dark):
        is_dark = detect_is_dark()
        if is_dark is None:
            return
        settings = Gtk.Settings.get_default()
        if settings.get_property("gtk-application-prefer-dark-theme") != is_dark:
            settings.set_property("gtk-application-prefer-dark-theme", is_dark)

    def _poll_appearance(self, detect_is_dark):
        if self._appearance_poll_source is None:
            return False  # the main window is gone
        self._apply_appearance(detect_is_dark)
        return True  # keep polling

    def _start_appearance_polling(self, detect_is_dark):
        # Follow the system light/dark appearance - GTK3 themes (Adwaita
        # included) already derive their colours from this setting.
        # Polled rather than pushed: neither platform's live
        # notification for this (AppleInterfaceThemeChangedNotification,
        # WM_SETTINGCHANGE) is reliably delivered to a bare, unbundled
        # process.
        self._stop_appearance_polling()
        self._apply_appearance(detect_is_dark)
        from gi.repository import GLib

        self._appearance_poll_source = GLib.timeout_add_seconds(
            2, self._poll_appearance, detect_is_dark
        )

    def _stop_appearance_polling(self, *_args):
        if self._appearance_poll_source is not None:
            GLib.source_remove(self._appearance_poll_source)
            self._appearance_poll_source = None

    def _setup_macos_integration(self):
        self._start_appearance_polling(self._detect_macos_is_dark)
        _disable_window_tabbing()
        strip_window_access_keys()

        # Sometimes we have two resize grips: one from GTK, one from Aqua. We
        # might want to disable the GTK one:
        # self.gui.get_object('status_bar').set_property("has-resize-grip", False)
        try:
            import gi

            gi.require_version("GtkosxApplication", "1.0")
            from gi.repository import GtkosxApplication

            osxapp = GtkosxApplication.Application()
            # It binds its own catalogs on creation; the app menu's
            # strings are looked up in set_menu_bar() below.
            rebind_library_domain(b"gtk-mac-integration")
            strip_bracket_mnemonics(self.menubar)
            # Move the menu bar to the mac menu
            self.menubar.hide()
            osxapp.set_menu_bar(self.menubar)
            # Ensure Ctrl-O change to Cmd-O, etc
            osxapp.set_use_quartz_accelerators(True)
            # Move the quit menu item
            mnu_quit = self.gui.get_object("mnu_quit")
            mnu_quit.hide()
            self.gui.get_object("separator_mnu_file_2").hide()
            # macOS already adds its own native "Enter Full Screen" to
            # every resizable window's View menu.
            self.gui.get_object("mnu_fullscreen").hide()
            # Move the about menu item
            mnu_about = self.gui.get_object("mnu_about")
            osxapp.insert_app_menu_item(mnu_about, 0)
            self.gui.get_object("separator_mnu_help_1").hide()
            # Move the preferences menu item
            osxapp.insert_app_menu_item(Gtk.SeparatorMenuItem(), 1)
            mnu_prefs = self.gui.get_object("mnu_prefs")
            # macOS renames only an English "Preferences" to "Settings…".
            mnu_prefs.set_property('use-stock', False)
            # l10n: macOS app menu item that opens the Preferences dialog
            mnu_prefs.set_label(_("Settings…"))
            osxapp.insert_app_menu_item(mnu_prefs, 2)
            self.gui.get_object("separator_mnu_edit_3").hide()
            self._setup_osx_help_menu(osxapp)
            Gtk.AccelMap.load(pan_app.get_abs_data_filename(["virtaal", "virtaal.accel"]))
            osxapp.ready()
            osxapp.connect("NSApplicationOpenFile", self._on_osx_openfile_event)
            osxapp.connect("NSApplicationBlockTermination", self._on_quit)
            self._osxapp = osxapp  # keep a reference; the signals need it to stay alive
            self._grey_menus_behind_dialogs()
        except (ImportError, ValueError):
            logging.debug(
                "GtkosxApplication not found (Homebrew: gtk-mac-integration; MacPorts: gtk-osx-application-gtk3, its typelib on GI_TYPELIB_PATH). Expect zero integration with the Mac desktop."
            )

    def _setup_osx_help_menu(self, osxapp):
        osxapp.set_help_menu(self.gui.get_object("menuitem_help"))
        _set_native_help_menu()

    def _detect_windows_is_dark(self):
        # AppsUseLightTheme: 0 means dark, 1 (or absent) means light.
        try:
            import winreg

            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
            )
            apps_use_light_theme, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            winreg.CloseKey(key)
        except OSError:
            logging.exception("Couldn't determine Windows theme")
            return None
        return apps_use_light_theme == 0

    def _setup_windows_integration(self):
        self._start_appearance_polling(self._detect_windows_is_dark)

    def _setup_flatpak_integration(self):
        # The sandbox has only its runtime's themes, so the desktop's dark
        # setting arrives only through the settings portal (#5164).
        # Outside a Flatpak the host's GTK theme already follows it, and
        # the portal's "no preference" would undo a dark theme chosen in
        # GTK's own settings.ini.
        from virtaal.support import portal_settings

        self._theme_overridden = False
        self._portal_settings = (
            portal_settings.PortalSetting(
                portal_settings.APPEARANCE, 'color-scheme', self._on_portal_color_scheme
            ),
            portal_settings.PortalSetting(
                portal_settings.GNOME_INTERFACE, 'gtk-theme', self._on_portal_gtk_theme
            ),
        )
        for setting in self._portal_settings:
            setting.start()

    def _on_portal_color_scheme(self, value):
        from virtaal.support.portal_settings import prefers_dark

        is_dark = prefers_dark(value)
        self._apply_appearance(lambda: is_dark)

    def _on_portal_gtk_theme(self, name):
        # GTK takes the host's theme name from the portal too (Yaru-dark on
        # Ubuntu); one the sandbox lacks loads as Adwaita without its dark
        # variant, so name Adwaita instead.
        from virtaal.support.portal_settings import sandbox_theme, theme_exists

        if not isinstance(name, str) or (theme_exists(name) and not self._theme_overridden):
            return
        self._theme_overridden = True
        theme = sandbox_theme(name)
        settings = Gtk.Settings.get_default()
        if settings.get_property('gtk-theme-name') != theme:
            settings.set_property('gtk-theme-name', theme)

    def _setup_recent_files(self):
        from virtaal.views import recent

        recent_files = self.gui.get_object("mnu_recent_files")
        recent.rc.connect("item-activated", self._on_recent_file_activated)
        recent_files.set_submenu(recent.rc)

    @cached_property
    def input_dialog(self):
        # Generic input dialog
        return EntryDialog(self.main_window)

    @cached_property
    def error_dialog(self):
        dialog = Gtk.MessageDialog(
            transient_for=self.main_window,
            modal=True,
            message_type=Gtk.MessageType.ERROR,
            buttons=Gtk.ButtonsType.OK,
        )
        dialog.set_title(_("Error"))
        return dialog

    @cached_property
    def prompt_dialog(self):
        # Question dialog: its buttons come from show_prompt_dialog().
        return Gtk.MessageDialog(
            transient_for=self.main_window,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
        )

    @cached_property
    def info_dialog(self):
        # Informational dialog
        return Gtk.MessageDialog(
            transient_for=self.main_window,
            modal=True,
            message_type=Gtk.MessageType.INFO,
            buttons=Gtk.ButtonsType.OK,
        )

    @cached_property
    def open_chooser(self):
        # FileChooserNative, not FileChooserDialog, for the real native
        # Windows/macOS picker instead of GTK's own drawn one.
        chooser = Gtk.FileChooserNative.new(
            _('Choose a Translation File'),
            self.main_window,
            Gtk.FileChooserAction.OPEN,
            None,
            None,
        )
        add_translation_file_filters(chooser)
        return chooser

    @cached_property
    def template_chooser(self):
        # "Update from Template" (#3808) should only offer .pot files,
        # unlike open_chooser above which lists every translatable format.
        chooser = Gtk.FileChooserNative.new(
            _('Choose a PO Template File'),
            self.main_window,
            Gtk.FileChooserAction.OPEN,
            None,
            None,
        )
        pot_filter = Gtk.FileFilter()
        pot_filter.set_name(_("PO Template Files"))
        from translate.storage import factory as storage_factory

        pot_filter.add_pattern("*.pot")
        for compress_extension in storage_factory.decompressclass.keys():
            pot_filter.add_pattern("*.pot.%s" % compress_extension)
        chooser.add_filter(pot_filter)
        return chooser

    @cached_property
    def save_chooser(self):
        # Save (file chooser) dialog - see open_chooser above for why
        # FileChooserNative, not FileChooserDialog.
        chooser = Gtk.FileChooserNative.new(
            _("Save"),
            self.main_window,
            Gtk.FileChooserAction.SAVE,
            None,
            None,
        )
        chooser.set_do_overwrite_confirmation(True)
        return chooser

    @cached_property
    def confirm_dialog(self):
        # Save confirmation dialog (Don't Save/Cancel/Save buttons)
        (RESPONSE_SAVE, RESPONSE_DISCARD) = (Gtk.ResponseType.YES, Gtk.ResponseType.NO)
        dialog = Gtk.MessageDialog(
            transient_for=self.main_window,
            modal=True,
            message_type=Gtk.MessageType.QUESTION,
            buttons=Gtk.ButtonsType.NONE,
        )
        dialog.add_button(_("_Don’t Save"), RESPONSE_DISCARD)
        dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        dialog.__save_button = dialog.add_button(_("_Save"), RESPONSE_SAVE)
        dialog.set_default_response(RESPONSE_SAVE)
        return dialog

    def _setup_key_bindings(self):
        self.accel_group = Gtk.AccelGroup()
        self.main_window.add_accel_group(self.accel_group)

        # These items' own accel_path is already set via virtaal.ui - the
        # missing piece was a registered Gtk.AccelMap entry and an accel
        # group actually reaching the menu, both of which virtaal.ui's own
        # hardcoded <accelerator modifiers="GDK_CONTROL_MASK"> bypassed
        # (fires literal Ctrl directly, never going through GtkosxApplication's
        # Ctrl->Cmd translation on macOS - see mnu_add_term's identical fix).
        for path, key in (
            ("<Virtaal>/File/Open", Gdk.KEY_o),
            ("<Virtaal>/File/Save", Gdk.KEY_s),
            ("<Virtaal>/File/Close", Gdk.KEY_w),
        ):
            Gtk.AccelMap.add_entry(path, key, Gdk.ModifierType.CONTROL_MASK)
        if not platform.is_mac:
            # Ctrl+P here, not the usual Ctrl->Cmd translation above -
            # macOS keeps its own conventional Cmd+, from virtaal.accel
            # instead (loaded in _setup_macos_integration()).
            Gtk.AccelMap.add_entry(
                "<Virtaal>/Edit/Preferences", Gdk.KEY_p, Gdk.ModifierType.CONTROL_MASK
            )
        if platform.is_mac:
            # Ctrl->Cmd translation doesn't reach shifted keys - see Redo.
            primary = Gdk.ModifierType.META_MASK | Gdk.ModifierType.MOD2_MASK
        else:
            primary = Gdk.ModifierType.CONTROL_MASK
        Gtk.AccelMap.add_entry(
            "<Virtaal>/File/Save As", Gdk.KEY_s, primary | Gdk.ModifierType.SHIFT_MASK
        )
        # macOS reserves Cmd+? for opening the Help menu.
        Gtk.AccelMap.add_entry(
            "<Virtaal>/Help/Shortcuts",
            Gdk.KEY_slash if platform.is_mac else Gdk.KEY_question,
            primary,
        )
        self.gui.get_object('menu_file').set_accel_group(self.accel_group)
        self.gui.get_object('menu_help').set_accel_group(self.accel_group)
        self.gui.get_object('mnu_shortcuts').set_accel_path("<Virtaal>/Help/Shortcuts")

        # GtkosxApplication only pushes a menu item's accelerator into the
        # native menu when that item is (re)parented - mnu_add_term's own
        # fix relied on being added to its menu for the first time post-
        # ready(); these items were already in place at ready() time, so
        # sync_menubar() alone doesn't touch them. Removing and
        # reinserting at the same position triggers the same "parent-set"
        # GtkosxApplication is watching for.
        for menu_id, item_id in (
            ('menu_file', 'mnu_open'),
            ('menu_file', 'mnu_save'),
            ('menu_file', 'mnu_saveas'),
            ('menu_file', 'mnu_close'),
            ('menu_help', 'mnu_shortcuts'),
        ):
            menu = self.gui.get_object(menu_id)
            item = self.gui.get_object(item_id)
            pos = menu.get_children().index(item)
            menu.remove(item)
            menu.insert(item, pos)
        self.sync_menubar()

    def _track_window_state(self):
        self._window_is_maximized = False
        self._pre_fullscreen_size = None

        def on_state_event(widget, event):
            self._window_is_maximized = bool(event.new_window_state & Gdk.WindowState.MAXIMIZED)

        self.main_window.connect('window-state-event', on_state_event)

        # Covers entering fullscreen via macOS's own native mechanism
        # (the green button, Fn+F), not just our own _on_fullscreen() -
        # by the time a window-state-event confirms fullscreen has
        # started, get_size() already reports the fullscreen size, so
        # the pre-fullscreen size has to be tracked beforehand instead.
        # Debounced, not committed on every event: macOS's own
        # fullscreen transition is a multi-frame animation, and an
        # intermediate frame's own configure-event can still report
        # not-yet-fullscreen (the state bit lags the size changes) -
        # only a size that's stayed put for a real moment is trustworthy.
        self._size_settle_source = None

        def commit_pre_fullscreen_size():
            self._size_settle_source = None
            gdk_window = self.main_window.get_window()
            if gdk_window and not (gdk_window.get_state() & Gdk.WindowState.FULLSCREEN):
                self._pre_fullscreen_size = self.main_window.get_size()
                logging.debug(
                    "fullscreen: captured pre-fullscreen size %s", self._pre_fullscreen_size
                )
            return False

        def on_configure_event(widget, event):
            from gi.repository import GLib

            if self._size_settle_source is not None:
                GLib.source_remove(self._size_settle_source)
            self._size_settle_source = GLib.timeout_add(300, commit_pre_fullscreen_size)

        self.main_window.connect('configure-event', on_configure_event)

    def _setup_dnd(self):
        """configures drag and drop"""
        # Konqueror needs Gdk.DragAction.MOVE
        self.main_window.drag_dest_set(
            Gtk.DestDefaults.ALL, None, Gdk.DragAction.COPY | Gdk.DragAction.MOVE
        )
        self.main_window.drag_dest_add_uri_targets()
        self.main_window.connect("drag-data-received", self._on_drag_data_received)

    def _on_drag_data_received(self, w, context, x, y, data, info, time):
        if platform.is_mac or Gtk.targets_include_uri(context.list_targets()):
            # We don't check for valid targets on Mac (darwin) since there is
            # a bug in target_incude_uri on that platform, no adverse situations
            # seem to arise but we leave other platforms to do the right thing.

            # the data comes as a string with each URI on a line; lines
            # terminated with '\r\n. For now we just take the first one:
            raw = data.get_data().split(b"\r\n")[0]
            filename = self._decode_dropped_uri(raw)
            if filename is None:
                self.controller.show_error(
                    _("Could not open the dropped file - its file name could not be decoded.")
                )
            elif raw.startswith(b"file://"):
                self.controller.open_file(filename)

        return True

    def _decode_dropped_uri(self, raw):
        """Decode one dropped text/uri-list line to the local path of a
        file:// URI (any other line as text), or None if it can't be
        decoded at all.

        Percent-encoded non-ASCII bytes are assumed to be UTF-8 - what
        GLib/GDK use on Linux/macOS. GTK's Windows backend has been
        reported to percent-encode using the system codepage instead
        for non-ASCII file names (#3331), so retry with that rather
        than silently losing the file on decode failure."""
        from urllib.parse import quote, unquote

        from virtaal.common.utils import path_from_file_uri

        try:
            filename = raw.decode('utf-8')
        except UnicodeDecodeError:
            return None
        if not filename.startswith("file://"):
            return filename
        try:
            unquote(filename, errors='strict')
        except UnicodeDecodeError:
            encoding = locale.getpreferredencoding(False) if platform.is_windows else 'utf-8'
            rest = unquote(filename[len("file://") :], encoding=encoding, errors='replace')
            filename = "file://" + quote(rest, safe="/:")
        return path_from_file_uri(filename)

    def _on_style_set(self, widget, prev_style=None):
        theme.update_style(widget)
        # on windows the tooltip colour is wrong in inverse themes (bug 1923)
        if platform.is_windows:
            tooltip_text = "white" if theme.INVERSE else "black"
            screen = Gdk.Screen.get_default()
            if self._tooltip_fg_provider is not None:
                Gtk.StyleContext.remove_provider_for_screen(screen, self._tooltip_fg_provider)
            provider = Gtk.CssProvider()
            provider.load_from_data(('.tooltip { color: %s; }' % tooltip_text).encode())
            Gtk.StyleContext.add_provider_for_screen(
                screen, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
            self._tooltip_fg_provider = provider

    # ACCESSORS #
    def add_accel_group(self, accel_group):
        """Add the given accelerator group to the main window.
        @type accel_group: Gtk.AccelGroup"""
        self.main_window.add_accel_group(accel_group)

    def remove_accel_group(self, accel_group):
        """Remove an accelerator group add_accel_group() added.
        @type accel_group: Gtk.AccelGroup"""
        self.main_window.remove_accel_group(accel_group)

    def sync_menubar(self):
        """On macOS, push a plugin's own accelerator (added to the
        native menu bar after GtkosxApplication.ready() already
        ran) into the native menu items' key equivalents - without
        this, the accelerator's GtkAccelGroup entry exists but
        never actually fires. No-op elsewhere."""
        osxapp = getattr(self, '_osxapp', None)
        if osxapp is not None:
            osxapp.sync_menubar()
            # The native menu takes a key equivalent before GTK sees the
            # key, so plain Return (Next Unit) is left out: it would stop
            # Return working in every entry.
            for item_id, modifiers in (
                ('mnu_state_advance', NS_CONTROL_KEY_MASK),
                ('mnu_state_reverse', NS_CONTROL_KEY_MASK | NS_SHIFT_KEY_MASK),
            ):
                label = self.gui.get_object(item_id).get_child()
                if isinstance(label, Gtk.Label) and label.get_text():
                    _set_native_return_key(label.get_text(), modifiers)
            # The resync skips app-menu items; reinserting rereads the key
            # equivalent of Preferences, whose accel group keeps changing.
            osxapp.insert_app_menu_item(self.gui.get_object("mnu_prefs"), 2)

    def _grey_menus_behind_dialogs(self):
        """The native menu bar stays live while a dialog has the focus: grey
        out what can't act on the dialog (#4611)."""
        from virtaal.views.menulock import MenuLock

        # Cut, Copy and Paste act on the dialog's field (#4609); the Help
        # items open something of their own. The tutorial opens in the main
        # window, so it doesn't stay.
        keep = [
            self.gui.get_object(name)
            for name in (
                'mnu_cut',
                'mnu_copy',
                'mnu_paste',
                'mnu_select_all',
                'mnu_documentation',
                'mnu_localization_guide',
                'mnu_report_bug',
                'mnu_show_logs',
                'mnu_shortcuts',
                'mnu_about',
            )
        ]
        self._menu_lock = MenuLock(lambda: self.menu_structure, keep)
        global _panel_menus
        panel_items = [
            self.gui.get_object(name)
            for name in (
                'mnu_undo',
                'mnu_redo',
                'mnu_cut',
                'mnu_copy',
                'mnu_paste',
                'mnu_select_all',
            )
        ]
        _panel_menus = self._menu_lock, MenuLock(lambda: self.menu_structure, panel_items)
        self.main_window.connect('notify::is-active', self._on_main_window_active)

    def _on_main_window_active(self, window, pspec):
        if window.is_active():
            from virtaal.views.unitview import modal_dialog

            dialog = modal_dialog(window)
            if dialog is not None:
                # macOS lets a click make the window active behind a modal
                # dialog, though it takes no input (#4617).
                dialog.present()
                return
            self._menu_lock.unlock()
        else:
            # A dialog becomes active only after the main window stops being.
            from gi.repository import GLib

            GLib.idle_add(self._lock_menus_for_dialog)

    def _lock_menus_for_dialog(self):
        from virtaal.views.unitview import dialog_active

        if not self.main_window.is_active() and dialog_active(self.main_window):
            self._menu_lock.lock()
        return False

    def set_saveable(self, value):
        # Repeatedly doing all of this is unnecessary, and can make the window
        # title flash slightly. So if the file is already modified, don't
        # bother redoing all of this.
        if value and self.modified:
            return
        menuitem = self.gui.get_object("mnu_save")
        menuitem.set_sensitive(value)
        menuitem = self.gui.get_object("mnu_revert")
        menuitem.set_sensitive(value)
        native_marker = self._update_document_edited(value)
        filename = self.controller.get_store_filename()
        if filename:
            modified = ""
            if value and not native_marker:
                modified = "*"
            if platform.use_app_name_in_title():
                # l10n: This is the title of the main window of Virtaal
                # %(modified_marker)s is a star that is displayed if the file is modified, and should be at the start of the window title
                # %(current_file)s is the file name of the current file
                # most languages will not need to change this
                title_format = _('%(modified_marker)s%(current_file)s - Virtaal')
            else:
                # l10n: This is the title of the main window of Virtaal, without the app name
                # %(modified_marker)s is a star that is displayed if the file is modified, and should be at the start of the window title
                # %(current_file)s is the file name of the current file
                # most languages will not need to change this
                title_format = _('%(modified_marker)s%(current_file)s')
            self.main_window.set_title(
                (
                    title_format
                    % {"current_file": os.path.basename(filename), "modified_marker": modified}
                ).rstrip()
            )
        self.modified = value

    def _update_document_edited(self, modified):
        """Mirror the modified state in macOS's native window-close-
        button marker. Returns whether it was actually set, so
        set_saveable() can fall back to the title-bar star when
        it wasn't (off mac, unrealized window, or a ctypes
        failure)."""
        if not platform.is_mac:
            return False
        gdk_window = self.main_window.get_window()
        if gdk_window is None:
            return False
        try:
            _set_document_edited(gdk_window, modified)
            return True
        except (OSError, AttributeError):
            logging.exception("Couldn't set the native macOS unsaved-changes marker")
            return False

    def set_statusbar_message(self, msg):
        self.status_bar.pop(self.statusbar_context_id)
        self.status_bar.push(self.statusbar_context_id, msg)

    @contextmanager
    def busy(self, msg):
        """Show a wait cursor and C{msg} in the status bar while the
        body blocks the main loop."""
        gdk_window = self.main_window.get_window()
        if gdk_window is not None:
            previous = gdk_window.get_cursor()
            gdk_window.set_cursor(Gdk.Cursor.new_from_name(gdk_window.get_display(), 'wait'))
        self.status_bar.push(self.statusbar_context_id, msg)
        _wait_for_draw(self.status_bar)
        try:
            yield
        finally:
            if gdk_window is not None:
                gdk_window.set_cursor(previous)
            self.status_bar.pop(self.statusbar_context_id)

    def show_progress(self, msg):
        """Show a progress cursor and C{msg} in the status bar while work
        continues in a window that can still be used."""
        gdk_window = self.main_window.get_window()
        if gdk_window is not None:
            gdk_window.set_cursor(Gdk.Cursor.new_from_name(gdk_window.get_display(), 'progress'))
        self.status_bar.push(self.status_bar.get_context_id('progress'), msg)

    def hide_progress(self):
        gdk_window = self.main_window.get_window()
        if gdk_window is not None:
            gdk_window.set_cursor(None)
        self.status_bar.remove_all(self.status_bar.get_context_id('progress'))

    # METHODS #
    def ask_plural_info(self):
        """Ask the user to provide plural information.
        @returns: A 2-tuple containing the number of plurals as the first
            element and the plural equation as the second element."""

        # Adapted from Virtaal 0.2's document.py:compute_nplurals
        def ask_for_number_of_plurals():
            while True:
                try:
                    nplurals = self.show_input_dialog(
                        message=_("Please enter the number of noun forms (plurals) to use"),
                        ok_label=_("_Use"),
                    )
                    return int(nplurals)
                except ValueError as _e:
                    pass

        def ask_for_plurals_equation():
            return self.show_input_dialog(
                message=_("Please enter the plural equation to use"), ok_label=_("_Use")
            )

        from translate.lang import factory as langfactory

        lang = langfactory.getlanguage(self.controller.lang_controller.target_lang.code)
        nplurals = lang.nplurals or ask_for_number_of_plurals()
        if nplurals > 1 and lang.pluralequation == "0":
            return nplurals, ask_for_plurals_equation()
        else:
            # Note that if nplurals == 1, the default equation "0" is correct
            return nplurals, lang.pluralequation

    def append_menu_item(self, name, menu, after=None):
        """Add a new menu item with the given name to the menu with the given
        name (C{menu})."""
        if isinstance(after, str):
            after = self.find_menu(after)

        parent_item = None
        if isinstance(menu, Gtk.MenuItem):
            parent_item = menu
        else:
            parent_item = self.find_menu(menu)
        if parent_item is None:
            return None

        parent_menu = parent_item.get_submenu()
        menuitem = Gtk.MenuItem.new_with_mnemonic(name)
        if after is None:
            parent_menu.add(menuitem)
        else:
            after_index = parent_menu.get_children().index(after) + 1
            parent_menu.insert(menuitem, after_index)
        # Not gated on self.menu_structure's own visibility - on macOS
        # that's self.menubar, permanently hidden once handed off to
        # the native menu bar, so a plugin's own menu item never
        # showed there at all.
        menuitem.show()
        return menuitem

    def find_menu(self, label):
        """Find the menu with the given label on the menu bar."""
        for menuitem in self.menu_structure.get_children():
            if menuitem.get_child() and menuitem.get_child().get_text() == label:
                return menuitem

        return self._find_by_display_label(self.find_menu, label)

    def find_menu_item(self, label, menu):
        """Find the menu item with the given label in C{menu}'s submenu.

        @param label: The label of the menu item to find.
        @param menu: The menu bar item to search in."""
        for item in menu.get_submenu().get_children():
            if item.get_child() and str(item.get_child().get_text()) == str(label):
                return item, menu

        return self._find_by_display_label(lambda text: self.find_menu_item(text, menu), label) or (
            None,
            None,
        )

    @staticmethod
    def _find_by_display_label(find, label):
        # As shown: without the access key's "_", or on macOS without a
        # bracketed access key.
        for text in (label.replace('_', ''), menu_title(label)):
            if text != label:
                found = find(text)
                if found and found != (None, None):
                    return found
        return None

    def open_file(self):
        filename = self.show_open_dialog()
        if filename:
            return self.controller.open_file(filename)
        return False

    def hide(self):
        """Hide and don't return until it is really hidden."""
        # get_size()/get_position() are unreliable once the window is
        # hidden - capture geometry now, quit() reads this instead of
        # asking the (by then hidden) window directly.
        self._pre_hide_size = self.main_window.get_size()
        self._pre_hide_position = self.main_window.get_position()
        self.main_window.hide()
        while Gtk.events_pending():
            Gtk.main_iteration()

    def quit(self):
        if self._window_is_maximized:
            pan_app.settings.general['maximized'] = 1
        else:
            width, height = getattr(self, '_pre_hide_size', None) or self.main_window.get_size()
            pan_app.settings.general['windowwidth'] = width
            pan_app.settings.general['windowheight'] = height
            x, y = getattr(self, '_pre_hide_position', None) or self.main_window.get_position()
            pan_app.settings.general['windowx'] = x
            pan_app.settings.general['windowy'] = y
            pan_app.settings.general['maximized'] = ''
        pan_app.settings.write()
        Gtk.main_quit()

    def show(self):
        if pan_app.settings.general['maximized']:
            self.main_window.maximize()
        self.main_window.show()
        Gtk.main()

    def show_input_dialog(self, title='', message='', ok_label=''):
        """Shows a simple dialog containing a text entry, with an OK button
        labelled C{ok_label}.
        @returns: The text entered into the dialog, or C{None}."""
        self.input_dialog.ok_button.set_label(ok_label or _("_OK"))
        self.input_dialog.set_transient_for(self._top_window)
        old_top = self._top_window
        self._top_window = self.input_dialog
        response, text = self.input_dialog.run(title=title, message=message)
        self.input_dialog.hide()
        from gi.repository import GLib

        GLib.idle_add(old_top.present)
        self._top_window = old_top

        if response == Gtk.ResponseType.OK:
            return text
        return None

    def show_translator_dialog(self, name='', email='', team=''):
        """Asks for the translator details stored in a file's header.
        @returns: (name, email, team), or C{None} if cancelled."""
        dialog = Gtk.Dialog(
            title=_('Header information'), transient_for=self._top_window, modal=True
        )
        dialog.add_button(_("_Cancel"), Gtk.ResponseType.CANCEL)
        dialog.add_button(_("_Save"), Gtk.ResponseType.OK)
        dialog.set_default_response(Gtk.ResponseType.OK)

        grid = Gtk.Grid(row_spacing=6, column_spacing=12, border_width=12)
        fields = (
            # l10n: This label is for the name of the translator
            (_("Name:"), _("The name stored in the file header"), name),
            (_("E-mail address:"), _("The e-mail address stored in the file header"), email),
            (
                _("Team:"),
                _(
                    "The team information stored in the file header. "
                    "This can be an e-mail address or a URL, for example."
                ),
                team,
            ),
        )
        entries = []
        for row, (text, tooltip, value) in enumerate(fields):
            label = Gtk.Label(label=text, xalign=0)
            entry = Gtk.Entry(
                text=value or '', activates_default=True, hexpand=True, width_chars=30
            )
            entry.set_tooltip_text(tooltip)
            label.set_mnemonic_widget(entry)
            grid.attach(label, 0, row, 1, 1)
            grid.attach(entry, 1, row, 1, 1)
            entries.append(entry)
        dialog.get_content_area().add(grid)
        grid.show_all()
        next((e for e in entries if not e.get_text()), entries[0]).grab_focus()

        old_top = self._top_window
        self._top_window = dialog
        dialog.show()
        dialog.present()
        response = dialog.run()
        details = tuple(entry.get_text() for entry in entries)
        dialog.destroy()
        from gi.repository import GLib

        GLib.idle_add(old_top.present)
        self._top_window = old_top

        if response == Gtk.ResponseType.OK:
            return details
        return None

    def show_open_dialog(self, title='', chooser=None):
        """@returns: The selected file name if the OK button was clicked.
        C{None} otherwise."""
        if chooser is None:
            chooser = self.open_chooser
        last_path = pan_app.settings.general["lastdir"] or ""

        if title:
            chooser.set_title(title)

        if os.path.exists(last_path):
            chooser.set_current_folder(last_path)

        # Not tracked as the new _top_window (unlike the other dialogs
        # below): FileChooserNative isn't a Gtk.Window, so it can't
        # itself be passed to another dialog's set_transient_for later.
        chooser.set_transient_for(self._top_window)
        response = run_native(chooser) == Gtk.ResponseType.ACCEPT
        chooser.hide()

        if response:
            filename = chooser.get_filename()
            pan_app.settings.general["lastdir"] = os.path.dirname(filename)
            return filename
        return None

    def show_error_dialog(self, title='', message='', markup='', parent=None):
        fill_dialog(self.error_dialog, title or _("Error"), message, markup)

        self.error_dialog.set_transient_for(parent or self._top_window)
        old_top = self._top_window
        self._top_window = self.error_dialog
        self.error_dialog.show()
        self.error_dialog.present()
        self.error_dialog.run()
        self.error_dialog.hide()
        from gi.repository import GLib

        GLib.idle_add(old_top.present)
        self._top_window = old_top

    def show_prompt_dialog(
        self, title='', message='', markup='', parent=None, yes_label='', no_label=''
    ):
        """Ask a question with two buttons, C{no_label} (the default) and
        C{yes_label}, which say what each does.
        @returns: Whether C{yes_label} was pressed."""
        fill_dialog(self.prompt_dialog, title, message, markup)
        for response in (Gtk.ResponseType.NO, Gtk.ResponseType.YES):
            button = self.prompt_dialog.get_widget_for_response(response)
            if button is not None:
                button.destroy()
        self.prompt_dialog.add_button(no_label or _("_Cancel"), Gtk.ResponseType.NO)
        self.prompt_dialog.add_button(yes_label or _("_OK"), Gtk.ResponseType.YES)
        self.prompt_dialog.set_default_response(Gtk.ResponseType.NO)

        self.prompt_dialog.set_transient_for(parent or self._top_window)
        old_top = self._top_window
        self._top_window = self.prompt_dialog
        self.prompt_dialog.show()
        self.prompt_dialog.present()
        response = self.prompt_dialog.run()
        self.prompt_dialog.hide()
        from gi.repository import GLib

        GLib.idle_add(old_top.present)
        self._top_window = old_top

        return response == Gtk.ResponseType.YES

    def show_info_dialog(self, title='', message='', markup='', parent=None):
        """shows a simple info dialog containing a message and an OK button"""
        fill_dialog(self.info_dialog, title, message, markup)

        self.info_dialog.set_transient_for(parent or self._top_window)
        old_top = self._top_window
        self._top_window = self.info_dialog
        self.info_dialog.show()
        self.info_dialog.present()
        self.info_dialog.run()
        self.info_dialog.hide()
        from gi.repository import GLib

        GLib.idle_add(old_top.present)
        self._top_window = old_top

    def show_save_dialog(self, title, current_filename=None, store_type=None):
        """Ask for a file name to save a store_type file as (a
        translate-toolkit format name), adding the format's extension
        to a name without one.

        @returns: The file name, or C{None} if cancelled."""
        if not current_filename:
            current_filename = self.controller.get_store().get_filename()

        if title:
            self.save_chooser.set_title(title)

        extensions = save_extensions(store_type, current_filename) if store_type else []
        self._set_save_filters(store_type, extensions)

        directory, filename = os.path.split(current_filename)

        if os.access(directory, os.F_OK | os.R_OK | os.X_OK | os.W_OK):
            self.save_chooser.set_current_folder(directory)
        self.save_chooser.set_current_name(filename)

        while True:
            # Not tracked as the new _top_window - see show_open_dialog.
            self.save_chooser.set_transient_for(self._top_window)
            response = run_native(self.save_chooser)
            self.save_chooser.hide()

            if response != Gtk.ResponseType.ACCEPT:
                return None
            chosen = self.save_chooser.get_filename()
            # The sandbox may write only the file the portal granted.
            filename = chosen if platform.is_flatpak else with_extension(chosen, extensions)
            # The dialog asked about replacing only the name as typed.
            if (
                filename == chosen
                or not os.path.exists(filename)
                or self._confirm_replace(filename)
            ):
                return filename
            self.save_chooser.set_current_folder(os.path.dirname(chosen))
            self.save_chooser.set_current_name(os.path.basename(chosen))

    def _set_save_filters(self, store_type, extensions):
        chooser = self.save_chooser
        for old in chooser.list_filters():
            chooser.remove_filter(old)
        all_filter = Gtk.FileFilter()
        all_filter.set_name(_("All Files"))
        all_filter.add_pattern('*')
        selected = all_filter
        if extensions:
            selected = Gtk.FileFilter()
            selected.set_name(_(store_type))
            # No compressed patterns: a save isn't compressed.
            for extension in extensions:
                selected.add_pattern('*.' + extension)
            chooser.add_filter(selected)
        chooser.add_filter(all_filter)
        chooser.set_filter(selected)

    def _confirm_replace(self, filename):
        directory, name = os.path.split(filename)
        return self.show_prompt_dialog(
            message=_gtk_text(_REPLACE_QUESTION).replace('%s', name)
            + '\n\n'
            + _gtk_text(_REPLACE_DETAIL).replace('%s', os.path.basename(directory) or directory),
            yes_label=_gtk_text('_Replace'),
        )

    def show_save_confirm_dialog(self):
        """@returns: One of C{'save'}, C{'discard'}, or C{'cancel'},
        depending on the button pressed."""
        lost = _("If you don’t save, your changes will be lost.")
        self.confirm_dialog.props.text = _("Save changes to “%(filename)s”?") % {
            'filename': os.path.basename(self.controller.get_store_filename() or '')
        }
        self.confirm_dialog.props.secondary_text = lost
        self.confirm_dialog.set_transient_for(self._top_window)
        old_top = self._top_window
        self._top_window = self.confirm_dialog
        self.confirm_dialog.__save_button.grab_focus()
        self.confirm_dialog.show()
        self.confirm_dialog.present()
        response = self.confirm_dialog.run()
        self.confirm_dialog.hide()
        from gi.repository import GLib

        GLib.idle_add(old_top.present)
        self._top_window = old_top

        if response == Gtk.ResponseType.YES:
            return 'save'
        elif response == Gtk.ResponseType.NO:
            return 'discard'
        return 'cancel'

    def show_app_icon(self):
        if not self.btn_app:
            self.btn_app = self.gui.get_object('btn_app')
            image = self.gui.get_object('img_app')
            # icons/, not icons/hicolor/ - that's Linux-only desktop/MIME data.
            image.set_from_file(pan_app.get_abs_data_filename(['icons', 'x-translation.png']))
            self.app_menu = Gtk.Menu()
            self.btn_app.connect('pressed', self._on_app_pressed)
            self.btn_app.show()
        self._move_menus(self.menu_structure, self.app_menu)
        self.menu_structure = self.app_menu
        self.btn_app.show()

    def hide_app_icon(self):
        self.btn_app.hide()
        self._move_menus(self.app_menu, self.menubar)
        self.menu_structure = self.menubar

    @staticmethod
    def _move_menus(source, target):
        for child in source.get_children():
            source.remove(child)
            target.append(child)

    # SIGNAL HANDLERS #
    def _on_controller_registered(self, main_controller, new_controller):
        if not main_controller.store_controller == new_controller:
            return
        if getattr(self, '_store_loaded_handler_id', None):
            main_controller.store_controller.disconnect(self._store_loaded_handler_id)

        self._store_closed_handler_id = new_controller.connect(
            'store-closed', self._on_store_closed
        )
        self._store_loaded_handler_id = new_controller.connect(
            'store-loaded', self._on_store_loaded
        )
        self._store_saved_handler_id = new_controller.connect('store-saved', self._on_store_saved)

    def _on_documentation(self, _widget=None):
        from virtaal.common.docs import docs_url
        from virtaal.support import openmailto

        openmailto.open(docs_url('using_virtaal.html'))

    def show_update_notice(self, tag_name, html_url, asset_url=None):
        """Called at most once per session, from a frozen build only,
        if virtaal.support.update_check finds a newer release than
        this one. asset_url is the platform-specific installer
        found by update_check.find_asset_url(), or None if it
        couldn't work one out - in which case Download itself
        falls back to the release page, same as before this
        existed, and there's no separate Release Notes button."""
        from virtaal.__version__ import ver

        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.INFO)
        infobar.set_show_close_button(True)
        # The tag is v1.0.0; ver has no v.
        label = Gtk.Label(
            label=_('Virtaal %s is available (you have %s)') % (tag_name.removeprefix('v'), ver)
        )
        infobar.get_content_area().pack_start(label, True, True, 0)
        if asset_url:
            infobar.add_button(_('Release Notes'), Gtk.ResponseType.HELP)
        infobar.add_button(_('Download'), Gtk.ResponseType.OK)

        def on_response(infobar, response_id):
            from virtaal.support import openmailto

            if response_id == Gtk.ResponseType.HELP:
                # Stays, so Download is still there after reading the notes.
                openmailto.open(html_url)
                return
            if response_id == Gtk.ResponseType.OK:
                openmailto.open(asset_url or html_url)
            elif response_id == Gtk.ResponseType.CLOSE:
                # Not offered again; a newer release is (#5061).
                pan_app.settings.general['ignored_update_version'] = tag_name.removeprefix('v')
                pan_app.settings.write()
            infobar.destroy()

        infobar.connect('response', on_response)

        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def show_config_recovery_notice(self, backup_path):
        """Called at most once per session, if pan_app.Settings found
        virtaal.ini unreadable and started fresh with defaults."""
        self._show_recovery_notice(
            _(
                "Your settings file could not be read, so Virtaal started with "
                "default settings. The old file was kept at: %s"
            )
            % backup_path
        )

    def show_tm_recovery_notice(self, kept_path):
        """Called when Local TM found tm.db damaged and moved it aside."""
        self._show_recovery_notice(
            _(
                "Your translation memory could not be read, so Virtaal started "
                "a new one. The old file was kept at: %s"
            )
            % kept_path
        )

    def _show_recovery_notice(self, text):
        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.WARNING)
        infobar.set_show_close_button(True)
        label = Gtk.Label(label=text)
        label.set_line_wrap(True)
        infobar.get_content_area().pack_start(label, True, True, 0)

        def on_response(infobar, response_id):
            infobar.destroy()

        infobar.connect('response', on_response)

        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def show_loading_notice(self, filename):
        """Shown instead of the full Welcome screen while a startup
        file is still being opened (main.py's deferred
        _open_startup_file) - plain text, not this file's usual
        Gtk.InfoBar, since there's nothing to acknowledge for
        something this transient."""
        existing = getattr(self, '_loading_label', None)
        if existing is not None:
            return

        label = Gtk.Label(label=_("Loading '%s'…") % filename)
        label.set_halign(Gtk.Align.CENTER)
        label.set_valign(Gtk.Align.CENTER)
        label.show()

        self._loading_label = label
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(label, True, True, 0)
        # Same slot the Welcome screen itself occupies (see
        # welcomescreenview.py's PARENT_VBOX_POSITION) - nothing else is
        # in it yet at this point, since WelcomeScreenController is
        # constructed but deliberately left un-activated for this gap.
        vbox_main.reorder_child(label, 2)

    def hide_loading_notice(self):
        label = getattr(self, '_loading_label', None)
        if label is not None:
            self._loading_label = None
            label.destroy()

    def show_startup_open_failure_notice(self, filename, reason=None):
        """Called when the file passed on the command line at startup
        couldn't be opened - main.py's own deferred open already
        triggers the usual show_error_dialog() for the specific
        error; this is a lasting reminder on the Welcome screen
        once that dialog is dismissed, not a duplicate of it. Also
        cleared by main.py once the user successfully opens any
        other file - see hide_startup_open_failure_notice()."""
        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.WARNING)
        infobar.set_show_close_button(True)
        name = _file_name(filename)
        if reason:
            text = _("Couldn't open '%(file)s': %(reason)s") % {'file': name, 'reason': reason}
        else:
            text = _("Couldn't open '%(file)s'.") % {'file': name}
        label = Gtk.Label(label=text)
        label.set_line_wrap(True)
        label.set_tooltip_text(os.path.abspath(filename))
        infobar.get_content_area().pack_start(label, True, True, 0)

        def on_response(infobar, response_id):
            self._startup_open_failure_infobar = None
            infobar.destroy()

        infobar.connect('response', on_response)

        self._startup_open_failure_infobar = infobar
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def hide_startup_open_failure_notice(self):
        infobar = getattr(self, '_startup_open_failure_infobar', None)
        if infobar is not None:
            self._startup_open_failure_infobar = None
            infobar.destroy()

    def show_resume_blocked_notice(self, filename, on_reopen):
        """Virtaal crashed each time it reopened filename after a crash,
        so it showed the welcome screen instead; on_reopen tries again."""
        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.WARNING)
        infobar.set_show_close_button(True)
        label = Gtk.Label(
            # l10n: Shown on the welcome screen after Virtaal crashed twice in a
            # row while reopening a file it was editing when it last crashed.
            label=_("Virtaal closed unexpectedly while reopening '%(file)s'.")
            % {'file': _file_name(filename)}
        )
        label.set_line_wrap(True)
        label.set_tooltip_text(os.path.abspath(filename))
        infobar.get_content_area().pack_start(label, True, True, 0)
        infobar.add_button(_('_Reopen'), Gtk.ResponseType.OK)

        def on_response(infobar, response_id):
            self.hide_resume_blocked_notice()
            if response_id == Gtk.ResponseType.OK:
                on_reopen()

        infobar.connect('response', on_response)

        self._resume_blocked_infobar = infobar
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def hide_resume_blocked_notice(self):
        infobar = getattr(self, '_resume_blocked_infobar', None)
        if infobar is not None:
            self._resume_blocked_infobar = None
            infobar.destroy()

    def show_recovery_notice(self, count, timestamp, on_recover, on_discard):
        """After a crash: count units of unsaved work, last written at
        timestamp, can be re-applied (on_recover) or dropped (on_discard)."""
        from virtaal.support.libi18n.numbers import format_number

        self.hide_recovery_notice()
        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.WARNING)
        label = Gtk.Label(
            label=ngettext(
                # l10n: Shown when Virtaal reopens the file it was editing when it
                # crashed. %(time)s is when the unsaved work was last kept.
                "Virtaal closed unexpectedly. %(count)s unsaved unit from %(time)s "
                "can be recovered.",
                "Virtaal closed unexpectedly. %(count)s unsaved units from %(time)s "
                "can be recovered.",
                count,
            )
            % {'count': format_number(count), 'time': _format_time(timestamp)}
        )
        label.set_line_wrap(True)
        infobar.get_content_area().pack_start(label, True, True, 0)
        infobar.add_button(_('_Discard'), Gtk.ResponseType.REJECT)
        infobar.add_button(_('_Recover'), Gtk.ResponseType.ACCEPT)

        def on_response(infobar, response_id):
            if response_id == Gtk.ResponseType.ACCEPT:
                on_recover()
            elif response_id == Gtk.ResponseType.REJECT:
                on_discard()

        infobar.connect('response', on_response)

        self._recovery_infobar = infobar
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def hide_recovery_notice(self):
        infobar = getattr(self, '_recovery_infobar', None)
        if infobar is not None:
            self._recovery_infobar = None
            infobar.destroy()

    def show_restored_notice(self, count, unplaced=0):
        """Unsaved work from the last session was re-applied to count
        units; unplaced more couldn't be, the file having changed."""
        from virtaal.support.libi18n.numbers import format_number

        lines = []
        if count:
            lines.append(
                ngettext(
                    # l10n: Shown when Virtaal reopens the file it was editing when it
                    # last closed without saving, with the unsaved work re-applied.
                    "Restored %(count)s unsaved unit from your last session.",
                    "Restored %(count)s unsaved units from your last session.",
                    count,
                )
                % {'count': format_number(count)}
            )
        if unplaced:
            lines.append(
                ngettext(
                    # l10n: Shown with or instead of the restored notice above, when the
                    # file was changed by something else after Virtaal last kept the work.
                    "%(count)s unsaved unit could not be restored because the file changed.",
                    "%(count)s unsaved units could not be restored because the file changed.",
                    unplaced,
                )
                % {'count': format_number(unplaced)}
            )
        if lines:
            self.show_info_notice('\n'.join(lines))

    def show_language_change_notice(self):
        """Called once the UI language is changed in Preferences - a
        running app can't retranslate widgets already built with the
        old language's strings, so restarting is the only way to
        see the new one applied throughout."""
        # Changing the language repeatedly without restarting shouldn't
        # stack up a duplicate copy of this notice each time (#3695).
        existing = getattr(self, '_language_change_infobar', None)
        if existing is not None:
            return

        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.INFO)
        infobar.set_show_close_button(True)
        label = Gtk.Label(label=_('Restart Virtaal for the new language to take effect.'))
        infobar.get_content_area().pack_start(label, True, True, 0)
        infobar.add_button(_('_Restart'), RESTART_RESPONSE)

        def on_response(infobar, response_id):
            if response_id == RESTART_RESPONSE:
                # Through the usual quit, which may be cancelled: keep the notice.
                self.controller.restart()
                return
            self._language_change_infobar = None
            infobar.destroy()

        infobar.connect('response', on_response)

        self._language_change_infobar = infobar
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def show_template_update_notice(self, title, before, after):
        """Dismissable notice with the before/after unit counts from "Update from Template" (#3808).

        @param before, after: dicts of 'translated', 'fuzzy', 'untranslated' and 'total' counts"""
        existing = getattr(self, '_template_update_infobar', None)
        if existing is not None:
            existing.destroy()

        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.INFO)
        infobar.set_show_close_button(True)

        heading = Gtk.Label()
        heading.set_markup('<b>%s</b>' % title.replace('&', '&amp;').replace('<', '&lt;'))
        heading.set_xalign(0)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        box.pack_start(heading, False, False, 0)
        box.pack_start(self._template_stats_grid(before, after), False, False, 0)
        infobar.get_content_area().pack_start(box, True, True, 0)

        def on_response(infobar, response_id):
            self.hide_template_update_notice()

        infobar.connect('response', on_response)

        self._template_update_infobar = infobar
        store_controller = getattr(getattr(self, 'controller', None), 'store_controller', None)
        self._template_update_store = getattr(store_controller, 'store', None)
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def hide_template_update_notice(self):
        infobar = getattr(self, '_template_update_infobar', None)
        self._template_update_infobar = None
        self._template_update_store = None
        if infobar is not None:
            infobar.destroy()

    @staticmethod
    def _template_stats_grid(before, after):
        grid = Gtk.Grid(column_spacing=18, row_spacing=2)
        headings = (
            # l10n: Column heading: unit counts before updating to the new template
            _("Before"),
            # l10n: Column heading: unit counts after updating to the new template
            _("After"),
            # l10n: Column heading: difference between the before and after unit counts
            _("Change"),
        )
        for column, text in enumerate(headings, 1):
            label = Gtk.Label()
            label.set_markup('<b>%s</b>' % text.replace('&', '&amp;').replace('<', '&lt;'))
            label.set_xalign(1)
            grid.attach(label, column, 0, 1, 1)

        rows = (
            ('translated', _("Translated")),
            ('fuzzy', _("Fuzzy")),
            ('untranslated', _("Untranslated")),
            # l10n: Row heading: total number of units in the file
            ('total', _("Total")),
        )
        for row, (key, text) in enumerate(rows, 1):
            name = Gtk.Label(label=text)
            name.set_xalign(0)
            grid.attach(name, 0, row, 1, 1)
            change = after[key] - before[key]
            values = (str(before[key]), str(after[key]), '%+d' % change if change else '')
            for column, value in enumerate(values, 1):
                label = Gtk.Label(label=value)
                label.set_xalign(1)
                grid.attach(label, column, row, 1, 1)
        return grid

    def show_same_lang_notice(self, on_change_pair):
        """Show a dismissable notice that source and target language are
        the same; on_change_pair runs if its button is clicked."""
        existing = getattr(self, '_same_lang_infobar', None)
        if existing is not None:
            return

        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.WARNING)
        infobar.set_show_close_button(True)
        label = Gtk.Label(label=_('Source and target language are the same.'))
        infobar.get_content_area().pack_start(label, True, True, 0)
        infobar.add_button(_('Change Language Pair'), Gtk.ResponseType.OK)

        def on_response(infobar, response_id):
            if response_id == Gtk.ResponseType.OK:
                on_change_pair()
                return
            self._same_lang_infobar = None
            infobar.destroy()

        infobar.connect('response', on_response)

        self._same_lang_infobar = infobar
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def hide_same_lang_notice(self):
        infobar = getattr(self, '_same_lang_infobar', None)
        if infobar is not None:
            self._same_lang_infobar = None
            infobar.destroy()

    def show_read_only_notice(self):
        """Show a dismissable notice that the opened file can't be
        written to (#517); its own button offers Save As directly."""
        existing = getattr(self, '_read_only_infobar', None)
        if existing is not None:
            return

        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.WARNING)
        infobar.set_show_close_button(True)
        label = Gtk.Label(label=_('This file is read-only.'))
        infobar.get_content_area().pack_start(label, True, True, 0)
        infobar.add_button(_('Save As…'), Gtk.ResponseType.OK)

        def on_response(infobar, response_id):
            if response_id == Gtk.ResponseType.OK:
                self.controller.save_file(force_saveas=True)
                return
            self._read_only_infobar = None
            infobar.destroy()

        infobar.connect('response', on_response)

        self._read_only_infobar = infobar
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def hide_read_only_notice(self):
        infobar = getattr(self, '_read_only_infobar', None)
        if infobar is not None:
            self._read_only_infobar = None
            infobar.destroy()

    def show_info_notice(self, text):
        """Show a dismissable notice with C{text}, in place of the last one."""
        self.hide_info_notice()

        infobar = Gtk.InfoBar()
        infobar.set_message_type(Gtk.MessageType.INFO)
        infobar.set_show_close_button(True)
        label = Gtk.Label(label=text)
        label.set_line_wrap(True)
        infobar.get_content_area().pack_start(label, True, True, 0)

        def on_response(infobar, response_id):
            self.hide_info_notice()

        infobar.connect('response', on_response)

        self._info_infobar = infobar
        infobar.show_all()
        vbox_main = self.gui.get_object('vbox_main')
        vbox_main.pack_start(infobar, False, False, 0)
        vbox_main.reorder_child(infobar, 1)  # directly below the menu bar

    def hide_info_notice(self):
        infobar = getattr(self, '_info_infobar', None)
        if infobar is not None:
            self._info_infobar = None
            infobar.destroy()

    def _on_file_open(self, _widget):
        self.open_file()

    def _on_file_save(self, widget=None):
        self.controller.save_file()

    def _on_file_saveas(self, widget=None):
        self.controller.save_file(force_saveas=True)

    def _on_file_binary_export(self, widget=None):
        self.controller.binary_export()

    def _on_file_close(self, widget=None):
        self.controller.close_file()

    def _on_file_update(self, _widget):
        filename = self.show_open_dialog(chooser=self.template_chooser)
        if filename:
            self.controller.update_file(filename)

    def _on_file_revert(self, widget=None):
        self.controller.revert_file()

    def _on_fullscreen(self, widget=None):
        if platform.is_mac:
            # Moving the menus into the app button empties the native
            # menu bar.
            if widget.get_active():
                self.main_window.fullscreen()
            else:
                self.main_window.unfullscreen()
            return
        if widget.get_active():
            self.main_window.fullscreen()
            self.status_bar.hide()
            self.show_app_icon()
            self.menubar.hide()
        else:
            self.main_window.unfullscreen()
            self.status_bar.show()
            self.hide_app_icon()
            self.menubar.show()

    def _on_tutorial(self, widget=None):
        self.controller.open_tutorial()

    def _on_localization_guide(self, _widget=None):
        # Should be more redundant
        # If the guide is installed and no internet then open local
        # If Internet then go live, if no Internet or guide then disable
        from virtaal.support import openmailto

        openmailto.open("https://docs.translatehouse.org/projects/localization-guide/en/")

    def _on_help_about(self, _widget=None):
        from .widgets.aboutdialog import AboutDialog

        self._over_modal_dialog(AboutDialog(self.main_window))

    def _on_shortcuts(self, _widget=None):
        from .widgets.shortcutswindow import show_shortcuts

        self._over_modal_dialog(show_shortcuts(self.main_window))

    def _over_modal_dialog(self, window):
        """Put C{window} over a modal dialog such as Preferences, if one is
        open: it takes the input otherwise, so C{window} couldn't be used
        or closed. Only the macOS menu bar reaches these then (#4617)."""
        from virtaal.views.unitview import modal_dialog

        # The Keyboard Shortcuts window is reused: drop the handlers an
        # earlier call left on it.
        disconnect = getattr(window, '_virtaal_modal_disconnect', None)
        if disconnect is not None:
            disconnect()
        dialog = modal_dialog(self.main_window)
        if dialog is None:
            return
        window.set_transient_for(dialog)
        window.set_modal(True)

        # A click on the dialog makes it active though it takes no input
        # now: give the focus back, as for the main window.
        def keep_on_top(dialog, pspec):
            if dialog.is_active() and window.get_visible():
                window.present()

        def disconnect():
            window._virtaal_modal_disconnect = None
            for window_handler in window_handlers:
                if window.handler_is_connected(window_handler):
                    window.disconnect(window_handler)
            if not dialog.handler_is_connected(handler):
                return False
            dialog.disconnect(handler)
            return True

        # Closing it doesn't give the dialog back the focus on macOS.
        def stop(*args):
            if disconnect() and dialog.get_visible():
                dialog.present()

        handler = dialog.connect('notify::is-active', keep_on_top)
        window_handlers = [window.connect('hide', stop), window.connect('destroy', stop)]
        window._virtaal_modal_disconnect = disconnect
        window.present()

    def _on_quit(self, *args):
        self.controller.quit()
        return True

    def _on_next_unit(self, _widget=None):
        self.controller.unit_controller.view.finish_editing_and_advance()

    def _on_state_advance(self, _widget=None):
        self.controller.unit_controller.view.change_state_and_advance(1)

    def _on_state_reverse(self, _widget=None):
        self.controller.unit_controller.view.change_state_and_advance(-1)

    def _on_recent_file_activated(self, chooser):
        self._open_recent_item(chooser.get_current_item())

    def _open_recent_item(self, item):
        if item.exists():
            # For now we only handle local files, and limited the recent
            # manager to only give us those anyway, so we can get the filename
            self.controller.open_file(item.get_uri_display())

    def _on_report_bug(self, _widget=None):
        from virtaal.support import openmailto
        from virtaal.support.bug_report import build_bug_report_url

        openmailto.open(build_bug_report_url())

    def _on_show_logs(self, _widget=None):
        # Only reachable once mnu_show_logs's own gate is satisfied,
        # and pan_app.py writes a launch marker to both files at import
        # time regardless - always non-empty here.
        log_names = ('stdout_virtaal.log', 'stderr_virtaal.log')
        found = []
        for name in log_names:
            path = os.path.join(pan_app.get_config_dir(), name)
            try:
                with open(path, encoding='utf-8', errors='replace') as f:
                    content = f.read()
            except OSError:
                continue
            if content:
                found.append((name, content))

        dialog = Gtk.Dialog(title=_("Logs"), transient_for=self.main_window)
        dialog.add_button(_("_Close"), Gtk.ResponseType.CLOSE)
        dialog.set_default_size(700, 500)

        textview = Gtk.TextView()
        textview.set_editable(False)
        textview.set_monospace(True)
        textview.set_left_margin(6)
        textview.set_top_margin(6)
        from virtaal.__version__ import version_string

        textview.get_buffer().set_text(
            'Virtaal %s\n\n' % version_string()
            + '\n\n'.join('=== %s ===\n%s' % (name, content) for name, content in found)
        )

        scrolled = Gtk.ScrolledWindow()
        scrolled.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        scrolled.add(textview)
        dialog.get_content_area().pack_start(scrolled, True, True, 0)

        dialog.show_all()
        dialog.present()
        dialog.run()
        dialog.destroy()
        from gi.repository import GLib

        GLib.idle_add(self.main_window.present)

    def _on_store_closed(self, store_controller):
        self.hide_template_update_notice()
        for widget_name in (
            'mnu_saveas',
            'mnu_close',
            'mnu_update',
            'mnu_properties',
            'mnu_binary_export',
            'mnu_next_unit',
            'mnu_state_advance',
            'mnu_state_reverse',
        ):
            self.gui.get_object(widget_name).set_sensitive(False)
        self.status_bar.set_sensitive(False)
        self.main_window.set_title(_('Virtaal'))

    def _on_store_loaded(self, store_controller):
        # Update from Template loads the same store again; any other
        # file makes its counts stale.
        if getattr(store_controller, 'store', None) is not getattr(
            self, '_template_update_store', None
        ):
            self.hide_template_update_notice()
        self.gui.get_object('mnu_saveas').set_sensitive(True)
        self.gui.get_object('mnu_close').set_sensitive(True)
        self.gui.get_object('mnu_update').set_sensitive(
            getattr(getattr(store_controller, 'store', None), 'can_update_from_template', False)
        )
        self.gui.get_object('mnu_properties').set_sensitive(True)
        self.gui.get_object('mnu_next_unit').set_sensitive(True)
        self.gui.get_object('mnu_state_advance').set_sensitive(True)
        self.gui.get_object('mnu_state_reverse').set_sensitive(True)
        self.gui.get_object('mnu_binary_export').set_sensitive(store_controller.can_binary_export())

        self.status_bar.set_sensitive(True)
        self._add_recent_file(store_controller)

    def _on_store_saved(self, store_controller):
        self._add_recent_file(store_controller)

    def _add_recent_file(self, store_controller):
        from virtaal.views import recent

        if store_controller.project:
            path = store_controller.get_bundle_filename()
        else:
            path = os.path.abspath(store_controller.store.filename)
        recent.rm.add_item(GLib.filename_to_uri(os.path.abspath(path), None))
        if platform.is_mac:
            _note_recent_document(path)

    def _on_window_state_event(self, widget, event):
        mnu_fullscreen = self.gui.get_object('mnu_fullscreen')
        mnu_fullscreen.set_active(event.new_window_state & Gdk.WindowState.FULLSCREEN)
        logging.debug(
            "fullscreen: window-state-event new=%s changed=%s size=%s",
            event.new_window_state,
            event.changed_mask,
            self.main_window.get_size(),
        )
        # React to the real, confirmed transition, not the unfullscreen()
        # call itself (which doesn't reliably take effect synchronously
        # on Windows).
        left_fullscreen = event.changed_mask & Gdk.WindowState.FULLSCREEN and not (
            event.new_window_state & Gdk.WindowState.FULLSCREEN
        )
        if left_fullscreen and getattr(self, '_pre_fullscreen_size', None):
            target_size = self._pre_fullscreen_size
            self._pre_fullscreen_size = None
            logging.debug("fullscreen: leaving, will restore to %s in 250ms", target_size)
            # Deferred, not resized right here: this event fires the
            # moment the state *changes*, still mid-transition on both
            # the Win32 and Quartz backends (Quartz's exit-fullscreen is
            # a genuinely animated ~0.3-0.5s transition) - a resize()
            # issued now gets silently overridden once that transition's
            # own final frame lands, on both platforms alike. 250ms is
            # enough - the transition's own settle is already visible in
            # storetreeview's 200ms debounce well before this fires.
            from gi.repository import GLib

            GLib.timeout_add(250, self._restore_pre_fullscreen_size, target_size)

    def _restore_pre_fullscreen_size(self, target_size):
        logging.debug(
            "fullscreen: resizing to %s (get_size() was %s)",
            target_size,
            self.main_window.get_size(),
        )
        self.main_window.resize(*target_size)
        logging.debug("fullscreen: get_size() now reports %s", self.main_window.get_size())
        return False  # one-shot: don't repeat this GLib.timeout_add

    def _on_app_pressed(self, btn):
        self.app_menu.popup_at_widget(
            btn, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, Gtk.get_current_event()
        )

    def _on_osx_openfile_event(self, macapp, filename):
        # Note! A limitation of GtkosxApplication is that we cannot perform
        # any operations involving the GTK run-loop within this handler,
        # therefore we schedule the load to occur afterwards.
        # See gdk/quartz/gdkeventloop-quartz.c in the GTK+ source.
        from gi.repository import GLib

        def callback():
            self.controller.open_file(filename)

        GLib.idle_add(callback)
        # We must indicate we handled this or crash
        return True
