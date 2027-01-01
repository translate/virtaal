#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.


# This is the main loader for Virtaal. We want the GUI to show really quickly,
# so do a few unusual things. The _Deferer helps us to serialise events in idle
# spots in the gobject event loop, so that we can load some expensive stuff
# after the GUI is already showing.


from gi.repository import GLib

from virtaal.common.platform import platform


def _resolve_startup_path(startupfile):
    if startupfile.startswith('file://'):
        from virtaal.common.utils import path_from_file_uri

        return path_from_file_uri(startupfile)
    return startupfile


def _open_filename(main_controller):
    """The file to reopen after a restart: the open one, or its bundle."""
    store = main_controller.get_store()
    if not store:
        return None
    project = getattr(main_controller.store_controller, 'project', None)
    zipfile = getattr(getattr(project, 'store', None), 'zip', None)
    if zipfile is not None:
        return zipfile.filename
    return store.get_filename()


class _Deferer:
    _todo = []
    # Called once the queue has run dry (see Virtaal._arm_startup_exit).
    on_drained = None

    def __call__(self, func, *args):
        def next_job():
            # We return True if we want gobject to schedule this again while
            # there is still something to do
            try:
                (func, args) = self._todo.pop(0)
            except IndexError:
                # This is possible if a previous func() was last, but added
                # something during execution. Therefore a different next_job()
                # is in the event loop to handle that job, and will be gone
                # when we get round to doing this one again.
                return False
            func(*args)
            if not self._todo and self.on_drained:
                self.on_drained()
            return bool(self._todo)

        if not self._todo:
            # No existing jobs, so start one
            GLib.idle_add(next_job, priority=GLib.PRIORITY_LOW)
        self._todo.append((func, args))


class Virtaal:
    """The main Virtaal program entry point."""

    def __init__(self, startupfile):
        from virtaal.support.crash_dialog import install as install_crash_dialog

        install_crash_dialog()

        # PyGObject-wrapped GTK widgets routinely end up in Python
        # reference cycles (e.g. via bound-method signal connections),
        # and GTK's C-level widget dispose/unparent chain is not
        # reentrant: if the cyclic GC frees such a widget at an
        # arbitrary bytecode boundary - including while GTK is already
        # mid-callback tearing down something else - it segfaults deep
        # inside GTK (gtk_menu_shell_forall /
        # gtk_widget_propagate_hierarchy_changed, reached through
        # pygobject_dealloc -> g_object_unref -> gtk_widget_dispose).
        # Confirmed via macOS crash reports and reproduced directly
        # (about half of repeated test-suite runs crashed with the
        # collector left on, none did with it disabled). We rely on
        # CPython's refcounting for the deterministic case and simply
        # never run the cyclic collector for the rest.
        import gc

        gc.disable()

        # Before the window exists, so the desktop matches it to the entry.
        if platform.is_appimage:
            from virtaal.support import appimage

            appimage.integrate()

        # We try to get the welcomescreen loaded as early as possible
        from virtaal.controllers.maincontroller import MainController
        from virtaal.controllers.recoverycontroller import RecoveryController
        from virtaal.controllers.storecontroller import StoreController
        from virtaal.controllers.welcomescreencontroller import WelcomeScreenController

        main_controller = MainController()
        StoreController(main_controller)
        recovery = RecoveryController(main_controller)

        self.defer = _Deferer()
        self.main_controller = main_controller
        self._install_signal_handlers()
        self._join_desktop_session()
        import os

        self._arm_startup_exit(os.environ.get('VIRTAAL_STARTUP_EXIT', ''))

        # WelcomeScreenController is always constructed (its 'store-closed'
        # handler is what re-shows it later if the user closes their file)
        # but only activated now for the no-file case - a startup file
        # shows a lightweight loading notice instead until the open
        # resolves, falling back to the full welcome screen on failure.
        wc = WelcomeScreenController(main_controller)
        # Resumes where an unclean end left off, instead of the welcome screen.
        wanted = startupfile and _resolve_startup_path(startupfile)
        startupfile = recovery.choose_startup_file(startupfile, wanted) or startupfile
        if startupfile:
            # Only gates the loading notice - _open_startup_file always
            # runs regardless, since it does controller construction
            # later deferred code depends on either way.
            import os

            startupfile = _resolve_startup_path(startupfile)
            if os.path.exists(startupfile):
                main_controller.view.show_loading_notice(startupfile)
            self.defer(self._open_startup_file, startupfile)
        else:
            wc.activate()
            self.defer(self._open_with_welcome)
        recovery.show_startup_notices()

    def _arm_startup_exit(self, stage):
        """For timing startup (docs/testing.rst): VIRTAAL_STARTUP_EXIT=shown
        quits once the main window first draws, =idle once the deferred
        startup jobs have all run."""
        if not stage:
            return
        import logging

        from gi.repository import Gtk

        def quit_now():
            if stage == 'idle' and self.defer._todo:
                return GLib.SOURCE_REMOVE  # More jobs: on_drained fires again.
            logging.info('VIRTAAL_STARTUP_EXIT=%s reached', stage)
            # Not MainController.quit(): its hide() runs every pending
            # job first, and its quit handlers save the settings.
            plugin_controller = self.main_controller.plugin_controller
            if plugin_controller:
                plugin_controller.shutdown()
            Gtk.main_quit()
            return GLib.SOURCE_REMOVE

        if stage == 'shown':
            window = self.main_controller.view.main_window
            handler = []

            def on_draw(*args):
                window.disconnect(handler[0])
                GLib.idle_add(quit_now, priority=GLib.PRIORITY_HIGH)
                return False

            handler.append(window.connect('draw', on_draw))
        elif stage == 'idle':
            # Below the jobs' own PRIORITY_LOW, so whatever they queued
            # with idle_add runs first.
            self.defer.on_drained = lambda: GLib.idle_add(
                quit_now, priority=GLib.PRIORITY_LOW + 100
            )
        else:
            logging.warning('Unknown VIRTAAL_STARTUP_EXIT value %r', stage)

    def _install_signal_handlers(self):
        """SIGTERM/SIGHUP (kill, logout, closing the terminal) keep a
        copy of unsaved edits and the recovery slot, then quit without
        asking; the next start-up reopens the file at the same unit with
        the work re-applied. Ctrl+C asks as usual. Either way quit()
        shuts down plugins and the subprocesses they launched (e.g.
        localtm.py's tmserver). GLib.unix_signal_add integrates with the
        main loop, unlike signal.signal() - safe to call back into
        GTK/GLib from. POSIX-only; Windows has no
        equivalent signal to catch here."""
        if platform.is_windows:
            return
        import signal

        def handle_signal(signum):
            main_controller = self.main_controller
            store_controller = main_controller.store_controller
            if signum == signal.SIGINT or not store_controller.save_unsaved_copies():
                # The usual prompt, again on the next signal if cancelled.
                main_controller.quit()
                return GLib.SOURCE_CONTINUE
            recovery = getattr(main_controller, 'recovery_controller', None)
            if recovery is not None:
                recovery.end_session('signal')
            main_controller.quit(force=True)
            return GLib.SOURCE_REMOVE

        signals = [signal.SIGTERM, signal.SIGINT]
        # Closing the terminal; but not when started with nohup.
        if signal.getsignal(signal.SIGHUP) != signal.SIG_IGN:
            signals.append(signal.SIGHUP)
        for sig in signals:
            GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, handle_signal, sig)

    def _keep_work_for_next_start(self, reason):
        """The session is ending with nobody to answer a dialog: copy
        unsaved edits aside and keep the recovery slot."""
        main_controller = self.main_controller
        main_controller.store_controller.save_unsaved_copies()
        recovery = getattr(main_controller, 'recovery_controller', None)
        if recovery is not None:
            recovery.end_session(reason)

    def _join_desktop_session(self):
        """At a logout the display closes before any signal comes, and
        GTK ends the process with it: GNOME's session manager, or else
        the desktop portal (a Flatpak, other desktops), says so first.
        Linux only."""
        if platform.is_windows or platform.is_mac:
            return
        from virtaal.cli import APP_ID
        from virtaal.support.portalsession import PortalSessionMonitor
        from virtaal.support.sessionclient import SessionClient

        kept = []

        def on_query_end():
            if not kept:
                kept.append(True)
                self._keep_work_for_next_start('os-shutdown')

        def quit_now():
            self.main_controller.quit(force=True)
            return GLib.SOURCE_REMOVE

        def on_end():
            # Stop can come with no query first.
            on_query_end()
            GLib.idle_add(quit_now)

        def on_cancel():
            kept.clear()
            recovery = getattr(self.main_controller, 'recovery_controller', None)
            if recovery is not None:
                recovery.cancel_end_session()

        sessions = []

        def use_portal():
            monitor = PortalSessionMonitor.start(on_query_end, on_end, on_cancel)
            if monitor is not None:
                sessions.append(monitor)

        session = SessionClient.register(
            APP_ID, on_query_end, on_end, on_cancel, on_unavailable=use_portal
        )
        if session is None:
            return
        sessions.append(session)
        self._session_clients = sessions

        def on_quit(_main_controller):
            if not kept:
                for session in sessions:
                    session.unregister()

        self.main_controller.connect('quit', on_quit)

    def _open_with_file(self, startupfile):
        # Things needed for opening a file, including inter-dependencies
        from virtaal.controllers.langcontroller import LanguageController
        from virtaal.controllers.modecontroller import ModeController
        from virtaal.controllers.placeablescontroller import PlaceablesController
        from virtaal.controllers.unitcontroller import UnitController

        main_controller = self.main_controller

        UnitController(main_controller.store_controller)
        ModeController(main_controller)
        LanguageController(main_controller)
        PlaceablesController(main_controller)

        return main_controller.open_file(startupfile)

    def _open_startup_file(self, startupfile):
        main_controller = self.main_controller
        opened = self._open_with_file(startupfile)
        main_controller.view.hide_loading_notice()
        main_controller.recovery_controller.startup_file_opened(opened)
        if opened:
            # Plugins load next, and process the open file.
            import os

            main_controller.view.show_progress(_("Loading '%s'…") % os.path.basename(startupfile))
        else:
            main_controller.welcomescreen_controller.activate()
            main_controller.view.show_startup_open_failure_notice(
                startupfile, main_controller.last_open_error
            )
            # Otherwise it just sits there as a stale reminder about a
            # file the user has since moved past.
            main_controller.store_controller.connect(
                'store-loaded', lambda *a: main_controller.view.hide_startup_open_failure_notice()
            )
        self.defer(self._load_extras)

    def _open_with_welcome(self):
        # Each controller is imported in its own job: on X11 this first
        # job can run before the window draws, and importing them all
        # takes about 10 ms.
        defer = self.defer
        main_controller = self.main_controller

        def unit_controller():
            from virtaal.controllers.unitcontroller import UnitController

            UnitController(main_controller.store_controller)

        def mode_controller():
            from virtaal.controllers.modecontroller import ModeController

            ModeController(main_controller)

        def language_controller():
            from virtaal.controllers.langcontroller import LanguageController

            LanguageController(main_controller)

        def placeables_controller():
            from virtaal.controllers.placeablescontroller import PlaceablesController

            PlaceablesController(main_controller)

        defer(unit_controller)
        defer(mode_controller)
        defer(language_controller)
        defer(placeables_controller)
        self.defer(self._load_extras)

    def _load_extras(self):
        from virtaal.controllers.checkscontroller import ChecksController
        from virtaal.controllers.plugincontroller import PluginController
        from virtaal.controllers.prefscontroller import PreferencesController
        from virtaal.controllers.propertiescontroller import PropertiesController
        from virtaal.controllers.undocontroller import UndoController
        from virtaal.support.dictionary_download_watcher import (
            DictionaryDownloadWatcher,
        )

        defer = self.defer
        main_controller = self.main_controller

        defer(ChecksController, main_controller)
        defer(UndoController, main_controller)
        defer(PluginController, main_controller)
        defer(PreferencesController, main_controller)
        defer(PropertiesController, main_controller)
        defer(DictionaryDownloadWatcher, main_controller)
        defer(main_controller.load_plugins)
        defer(self._check_for_config_recovery)

        # Only bundled builds (macOS .app, Windows installer, AppImage) can't
        # already control their own updates the way a checkout/pip
        # install can.
        if platform.is_frozen:
            defer(self._check_for_update)
        # Deferred jobs run at low priority, after the plugins' own idle jobs.
        defer(main_controller.view.hide_progress)

    def _check_for_config_recovery(self):
        from virtaal.common import pan_app

        backup_path = pan_app.settings.config_recovery_backup
        if backup_path:
            self.main_controller.view.show_config_recovery_notice(backup_path)
        if pan_app.reset_settings:
            self.main_controller.view.show_info_notice(
                # l10n: %s lists the settings by the names they have in the settings files.
                _('Some settings were invalid, so Virtaal used their defaults instead: %s')
                % ', '.join(pan_app.reset_settings)
            )

    def _check_for_update(self):
        from virtaal.__version__ import ver
        from virtaal.common import pan_app
        from virtaal.support.update_check import UpdateChecker

        ignored = pan_app.settings.general.get('ignored_update_version', '')
        UpdateChecker(ver, self.main_controller.view.show_update_notice, ignored).check()

    # METHODS #
    def run(self):
        self.main_controller.run()
        # The main loop has ended and the plugins, the TM server with
        # them, are shut down: only now start the new instance.
        relaunch = getattr(self.main_controller, 'relaunch_on_exit', False)
        filename = relaunch and _open_filename(self.main_controller)
        self.main_controller.destroy()
        del self.main_controller
        if relaunch:
            from virtaal.support import relaunch as relauncher

            relauncher.relaunch(filename)


if __name__ == '__main__':
    virtaal = Virtaal('')
    virtaal.run()
