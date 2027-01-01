#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import os

import gi

gi.require_version('Gtk', '3.0')
# After gi.require_version(), so GTK 3 is the version loaded.
from gi.repository import GLib, GObject, Gtk  # noqa: E402

from virtaal.common import GObjectWrapper, pan_app  # noqa: E402
from virtaal.views.mainview import MainView  # noqa: E402

from .basecontroller import BaseController  # noqa: E402


def _one_line(*values):
    """C{values} with each run of whitespace, newlines included, as one space."""
    return tuple(' '.join((value or '').split()) for value in values)


class MainController(BaseController):
    """The main controller that initializes the others and contains the main
    program loop."""

    __gtype_name__ = 'MainController'
    __gsignals__ = {
        'controller-registered': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'quit': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }
    # restart() asked for a quit that may still be cancelled.
    _restart_pending = False
    # Read by main.py once the main loop has ended.
    relaunch_on_exit = False

    # INITIALIZERS #
    def __init__(self):
        GObjectWrapper.__init__(self)
        self._force_saveas = False

        self._checks_controller = None
        self._lang_controller = None
        self._mode_controller = None
        self._placeables_controller = None
        self._plugin_controller = None
        self._store_controller = None
        self._undo_controller = None
        self._unit_controller = None
        self._welcomescreen_controller = None
        self._opening_file = False
        self._startup_failure_handler = None
        # Why the last open_file() failed, for main.py's start-up bar.
        self.last_open_error = None
        self.view = MainView(self)

    def load_plugins(self):
        # Helper method to be called from virtaal.main
        if self.plugin_controller:
            self.plugin_controller.load_plugins()

    def destroy(self):
        self.store_controller.destroy()

    # ACCESSORS #
    def get_store(self):
        """Returns the store model of the current open translation store or C{None}."""
        return self.store_controller.get_store()

    def get_store_filename(self):
        """C{self.store_controller.get_store_filename()}"""
        return self.store_controller.get_store_filename()

    def get_translator_details(self):
        """The translator's name, e-mail address and team, asking for all
        three in one dialog if the name or e-mail is missing; the team
        is optional. Each is one line: they go into the PO header,
        where a newline starts a new header field (#4339)."""
        translator = pan_app.settings.translator
        details = _one_line(translator["name"], translator["email"], translator["team"])
        if all(details[:2]):
            return details
        answer = self.view.show_translator_dialog(*details)
        return _one_line(*answer) if answer else details

    def set_saveable(self, value):
        self.view.set_saveable(value)

    def set_force_saveas(self, value):
        self._force_saveas = value

    def get_force_saveas(self):
        return self._force_saveas

    def _get_checks_controller(self):
        return self._checks_controller

    def _set_checks_controller(self, value):
        self._checks_controller = value
        self.emit('controller-registered', self._checks_controller)

    checks_controller = property(_get_checks_controller, _set_checks_controller)

    def _get_lang_controller(self):
        return self._lang_controller

    def _set_lang_controller(self, value):
        self._lang_controller = value
        self.emit('controller-registered', self._lang_controller)

    lang_controller = property(_get_lang_controller, _set_lang_controller)

    def _get_mode_controller(self):
        return self._mode_controller

    def _set_mode_controller(self, value):
        self._mode_controller = value
        self.emit('controller-registered', self._mode_controller)

    mode_controller = property(_get_mode_controller, _set_mode_controller)

    def _get_placeables_controller(self):
        return self._placeables_controller

    def _set_placeables_controller(self, value):
        self._placeables_controller = value
        self.emit('controller-registered', self._placeables_controller)

    placeables_controller = property(_get_placeables_controller, _set_placeables_controller)

    def _get_plugin_controller(self):
        return self._plugin_controller

    def _set_plugin_controller(self, value):
        self._plugin_controller = value
        self.emit('controller-registered', self._plugin_controller)

    plugin_controller = property(_get_plugin_controller, _set_plugin_controller)

    def _get_store_controller(self):
        return self._store_controller

    def _set_store_controller(self, value):
        self._store_controller = value
        self.emit('controller-registered', self._store_controller)

    store_controller = property(_get_store_controller, _set_store_controller)

    def _get_undo_controller(self):
        return self._undo_controller

    def _set_undo_controller(self, value):
        self._undo_controller = value
        self.emit('controller-registered', self._undo_controller)

    undo_controller = property(_get_undo_controller, _set_undo_controller)

    def _get_unit_controller(self):
        return self._unit_controller

    def _set_unit_controller(self, value):
        self._unit_controller = value
        self.emit('controller-registered', self._unit_controller)

    unit_controller = property(_get_unit_controller, _set_unit_controller)

    def _get_welcomescreen_controller(self):
        return self._welcomescreen_controller

    def _set_welcomescreen_controller(self, value):
        self._welcomescreen_controller = value
        self.emit('controller-registered', self._welcomescreen_controller)

    welcomescreen_controller = property(
        _get_welcomescreen_controller, _set_welcomescreen_controller
    )

    # METHODS #
    def open_file(self, filename=None, forget_dir=False, quiet=False):
        """Open the file given by C{filename}. With quiet, a failure only
        sets last_open_error: the caller reports it.
        @returns: The filename opened, or C{None} if an error has occurred."""
        # The wait below pumps the main loop, which can re-enter this
        # same method (e.g. a macOS "open file" event arriving while
        # placeables_controller never gets constructed at all, as
        # happens outside the real app's own startup sequence) -
        # unbounded recursive stack growth, a multi-minute CI/local
        # hang with no error output. Bailing out on a re-entrant call,
        # rather than just bounding each level's own wait, is what
        # actually stops the recursion.
        if self._opening_file:
            return None
        self._opening_file = True
        try:
            return self._open_file(filename, forget_dir, quiet)
        finally:
            self._opening_file = False

    def _open_file(self, filename, forget_dir, quiet):
        # We might be a bit early for some of the other controllers, so
        # let's make it our problem and ensure the last ones are in the
        # main controller. Bounded, not an unconditional while - belt
        # and suspenders alongside the re-entrancy guard above.
        for _attempt in range(1000):
            if self.placeables_controller:
                break
            Gtk.main_iteration()
        else:
            import logging

            logging.warning('open_file(): gave up waiting for placeables_controller')
        if filename is None:
            self._opening_file = False
            try:
                return self.view.open_file()
            finally:
                self._opening_file = True
        if self.store_controller.is_modified():
            response = self.view.show_save_confirm_dialog()
            if response == 'save':
                if not self.save_file():
                    return False
            elif response == 'cancel':
                return False
            # Unnecessary to test for 'discard'

        if filename.startswith('file://'):
            from virtaal.common.utils import path_from_file_uri

            filename = path_from_file_uri(filename)

        if self.store_controller.store and self.store_controller.store.get_filename() == filename:
            promptmsg = _(
                'You selected the currently open file for opening. Do you want to reload the file?'
            )
            if not self.show_prompt(msg=promptmsg):
                return False

        try:
            with self.view.busy(_("Loading '%s'…") % os.path.basename(filename)):
                self.store_controller.open_file(filename, forget_dir=forget_dir)
                self.mode_controller.refresh_mode()
            return True
        except Exception as exc:
            import logging

            logging.exception('MainController.open_file(filename="%s")' % filename)
            if quiet:
                self.last_open_error = str(exc)
            else:
                self.show_open_error(filename, exc)
            return False

    def show_startup_open_failure(self, filename, reason=None):
        """Say in a bar that filename didn't open at start-up, until
        another file opens."""
        self.view.show_startup_open_failure_notice(filename, reason)
        if self._startup_failure_handler is None:
            self._startup_failure_handler = self.store_controller.connect(
                'store-loaded', lambda *a: self.view.hide_startup_open_failure_notice()
            )

    def show_open_error(self, filename, exc):
        """Say that filename couldn't be opened, and why."""
        self.last_open_error = str(exc)
        self.show_error(
            filename
            + ":\n"
            + _("Could not open file.\n\n%(error_message)s\n\nTry opening a different file.")
            % {'error_message': str(exc)}
        )

    def open_tutorial(self):
        # Save on the disk a localized version of the tutorial using the
        # current locale.
        from virtaal.support.tutorial import create_localized_tutorial

        filename = create_localized_tutorial()

        # Open the file just created on the fly.
        self.open_file(filename, forget_dir=True)
        import os.path
        import shutil

        shutil.rmtree(os.path.dirname(filename))

    def save_file(self, filename=None, force_saveas=False):
        # we return True on success
        if not filename and (self.get_force_saveas() or force_saveas):
            filename = self.store_controller.get_bundle_filename()
            store_type = None
            if filename is None:
                filename = self.get_store_filename() or ''
                store = self.store_controller.get_store()
                if store is not None:
                    store_type = store.get_store_type()
            filename = self.view.show_save_dialog(
                current_filename=filename,
                # l10n: Window title of the file chooser
                title=_("Save As"),
                store_type=store_type,
            )
            if not filename:
                return False

        # A Save As target can be read-only too (e.g. the original file,
        # picked again and confirmed to replace) - fail before header-info
        # prompts or the write itself, not after (#517).
        if filename and os.path.exists(filename) and not os.access(filename, os.W_OK):
            self.show_error(
                _("%(filename)s is read-only.\n\nTry saving to a different location.")
                % {'filename': filename}
            )
            return False

        if self._do_save_file(filename):
            if self.get_force_saveas():
                self.set_force_saveas(False)
            return True
        else:
            return False

    def _do_save_file(self, filename=None):
        """Delegate saving to the store_controller, but do error handling.

        Return True on success, False otherwise."""
        try:
            self.store_controller.save_file(filename)
            return True
        except OSError as exc:
            self.show_error(
                _(
                    "Could not save file.\n\n%(error_message)s\n\nTry saving to a different location."
                )
                % {'error_message': str(exc)}
            )
        except Exception as exc:
            import logging

            logging.exception('MainController.save_file(filename="%s")' % (filename))
            self.show_error(
                _("Could not save file.\n\n%(error_message)s") % {'error_message': str(exc)}
            )
        return False

    def binary_export(self):
        # let's try to suggest a filename:
        filename = self.store_controller.get_bundle_filename()
        if filename is None:
            filename = self.get_store_filename() or ''
        if not (
            filename.endswith('.po') or filename.endswith('.po.bz2') or filename.endswith('.po.gz')
        ):
            self.show_error(_("Can only export Gettext PO files"))
            return False

        if filename.endswith('.po'):
            # TODO: suggest <domain>.mo - this gives fr.mo for fr.po and
            # gnome-shell.po.master.fr.mo for gnome-shell.po.master.fr.po.
            filename = filename[:-3] + '.mo'
        else:
            filename = 'messages.mo'
        from translate.storage import mo

        filename = self.view.show_save_dialog(
            current_filename=filename, title=_("Export"), store_type=mo.mofile.Name
        )
        if not filename:
            return False
        try:
            self.store_controller.binary_export(filename)
            return True
        except OSError as exc:
            self.show_error(
                _(
                    "Could not export file.\n\n%(error_message)s\n\nTry saving to a different location."
                )
                % {'error_message': str(exc)}
            )
        except Exception as exc:
            import logging

            logging.exception('MainController.binary_export(filename="%s")' % (filename))
            self.show_error(
                _("Could not export file.\n\n%(error_message)s") % {'error_message': str(exc)}
            )
        return False

    def close_file(self):
        if self.store_controller.is_modified():
            response = self.view.show_save_confirm_dialog()
            if response == 'save':
                if not self.save_file():
                    return False
            elif response == 'cancel':
                return False
            # Unnecessary to test for 'discard'
        self.store_controller.close_file()

    def revert_file(self, filename=None):
        confirm = self.show_prompt(
            _("Revert to Saved"), _("Revert to the last saved copy and lose all changes?")
        )
        if not confirm:
            return

        try:
            self.store_controller.revert_file()
            self.mode_controller.refresh_mode()
        except Exception as exc:
            import logging

            logging.exception('MainController.revert_file(filename="%s")' % (filename))
            self.show_error(
                _("Could not open file.\n\n%(error_message)s\n\nTry opening a different file.")
                % {'error_message': str(exc)}
            )

    def update_file(self, filename):
        """Update the current file using the file given by C{filename} as template.
        @returns: The filename opened, or C{None} if an error has occurred."""
        if self.store_controller.is_modified():
            response = self.view.show_save_confirm_dialog()
            if response == 'save':
                if not self.save_file():
                    return False
            elif response == 'cancel':
                return False
            # Unnecessary to test for 'discard'

        if self.store_controller.store and self.store_controller.store.get_filename() == filename:
            promptmsg = _(
                'You selected the currently open file for opening. Do you want to reload the file?'
            )
            if not self.show_prompt(msg=promptmsg):
                return False

        try:
            self.store_controller.update_file(filename)
            self.mode_controller.refresh_mode()
            return True
        except Exception as exc:
            import logging

            logging.exception('MainController.update_file(filename="%s")' % filename)
            self.show_error(
                _("Could not open file.\n\n%(error_message)s\n\nTry opening a different file.")
                % {'error_message': str(exc)}
            )
            return False

    def select_unit(self, unit, force=False):
        """Select the specified unit in the store view."""
        self.store_controller.select_unit(unit, force)

    def show_error(self, msg, parent=None):
        """Shortcut for C{self.view.show_error_dialog()}"""
        return self.view.show_error_dialog(message=msg, parent=parent)

    def show_prompt(self, title='', msg='', parent=None):
        """Shortcut for C{self.view.show_prompt_dialog()}"""
        return self.view.show_prompt_dialog(title=title, message=msg, parent=parent)

    def show_info(self, title='', msg='', parent=None):
        """Shortcut for C{self.view.show_info_dialog()}"""
        return self.view.show_info_dialog(title=title, message=msg, parent=parent)

    def show_template_update_notice(self, title, before, after):
        """Shortcut for C{self.view.show_template_update_notice()}"""
        return self.view.show_template_update_notice(title, before, after)

    def quit(self, force=False):
        # Gtk.Dialog.run() has its own main loop, unaffected by
        # Gtk.main_quit() below - force any open dialog closed first.
        dialogs_open = False
        for window in Gtk.Window.list_toplevels():
            if (
                isinstance(window, Gtk.Dialog)
                and window is not self.view.main_window
                and window.get_visible()
            ):
                window.response(Gtk.ResponseType.CANCEL)
                dialogs_open = True
        if dialogs_open:
            GLib.idle_add(self._quit_after_dialogs, force)
            return False

        if self.store_controller.is_modified() and not force:
            response = self.view.show_save_confirm_dialog()
            if response == 'save':
                if not self.save_file():
                    self._restart_pending = False
                    return False
            elif response != 'discard':
                self._restart_pending = False
                return True

        # A forced quit (SIGTERM) never relaunches.
        self.relaunch_on_exit = self._restart_pending and not force
        self._restart_pending = False
        self.view.hide()
        if self.plugin_controller:
            self.plugin_controller.shutdown()
        self.emit('quit')
        self.view.quit()
        return False

    def _quit_after_dialogs(self, force):
        self.quit(force)
        return GLib.SOURCE_REMOVE

    def restart(self):
        """Quit as usual, and start Virtaal again only if it really
        quits (#3605)."""
        self._restart_pending = True
        self.quit()

    def run(self):
        self.view.show()
