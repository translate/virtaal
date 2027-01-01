#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Plugin to import data from other applications.

Currently there is some support for importing settings from Poedit and
Lokalize, and Translation Memory from Lokalize and Poedit 2 and later.
"""

import configparser as ConfigParser
import json
import logging
import os
import subprocess
from io import StringIO
from os import path

from gi.repository import GLib

from virtaal.common import pan_app
from virtaal.common.pan_app import ngettext
from virtaal.common.platform import platform
from virtaal.controllers.baseplugin import BasePlugin
from virtaal.support import helperprocess, tmmigration


class Plugin(BasePlugin):
    description = _('Migrate settings from KBabel, Lokalize and/or Poedit to Virtaal')
    display_name = _('Migration Assistant')
    version = 0.1

    default_config = {"tmdb": path.join(pan_app.get_config_dir(), "tm.db")}

    def __init__(self, internal_name, main_controller):
        self.internal_name = internal_name
        self.main_controller = main_controller
        self.load_config()
        self._init_plugin()

    def _init_plugin(self):
        # Source paths need to be set up before the evidence check below.
        if platform.is_mac:
            self.poedit_dir = path.expanduser('~/Library/Preferences')
        else:
            self.poedit_dir = path.expanduser('~/.poedit')

        # KDE moved app configs/data from ~/.kde/share/{config,apps}/ to
        # the XDG base dirs with the KDE4->Frameworks 5 transition
        # (~2014) - these are the current locations, not the ~/.kde/...
        # ones this code originally targeted.
        xdg_config_home = os.environ.get('XDG_CONFIG_HOME') or path.expanduser('~/.config')
        xdg_data_home = os.environ.get('XDG_DATA_HOME') or path.expanduser('~/.local/share')
        self.lokalize_rc = path.join(xdg_config_home, 'lokalizerc')
        self.lokalize_tm_dir = path.join(xdg_data_home, 'lokalize')
        # Poedit 2 and later keep their TM here, as a Lucene index.
        if platform.is_mac:
            poedit_data = path.join(
                path.expanduser('~'), 'Library', 'Application Support', 'Poedit'
            )
        elif platform.is_windows:
            poedit_data = path.join(os.environ.get('APPDATA', ''), 'Poedit')
        else:
            poedit_data = path.join(xdg_data_home, 'poedit')
        self.poedit_tm_dir = path.join(poedit_data, 'TranslationMemory')

        # No evidence of anything to migrate - stay silent, and persist
        # that with write() so it sticks across launches.
        if not self._has_anything_to_migrate():
            logging.debug('Migration: nothing found to import - staying silent')
            pan_app.settings.plugin_state[self.internal_name] = "disabled"
            pan_app.settings.write()
            return

        message = _('Should Virtaal try to import settings and data from other applications?')
        must_migrate = self.main_controller.show_prompt(
            _('Import data from other applications?'), message
        )
        # Done whatever happens, or the prompt comes back at every start
        # and imports again what it did import (#4887).
        try:
            if not must_migrate:
                logging.debug('Migration not done due to user choice')
            else:
                self.migrated = []

                self.poedit_settings_import()
                self.lokalize_settings_import()
                importing = self._start_tm_import()

                if self.migrated:
                    message = _('Migration was successfully completed') + '\n\n'
                    message += _('The following items were migrated:') + '\n\n'
                    message += "\n".join([" • %s" % item for item in self.migrated])
                    #   (we can mark this ^^^ for translation if somebody asks)
                    title = _('Migration completed')
                elif importing:
                    message = ''
                    # l10n: The Migration Assistant's summary, when it found
                    # Lokalize's or Poedit's translation memory but no settings
                    title = _('Importing translation memories')
                else:
                    message = _("Virtaal was not able to migrate any settings or data")
                    title = _('Nothing migrated')
                if importing:
                    if message:
                        message += '\n\n'
                    message += _(
                        # l10n: In the Migration Assistant's summary, before the
                        # list of Lokalize's and Poedit's translation memories
                        "Importing these translation memories. Virtaal tells you when it's done:"
                    )
                    message += '\n\n' + '\n'.join(' • %s' % name for name in importing)
                self.main_controller.show_info(title, message)
                logging.debug('Migration plugin executed')
        finally:
            pan_app.settings.plugin_state[self.internal_name] = "disabled"
            pan_app.settings.write()

    def _has_anything_to_migrate(self):
        """Cheap existence-only checks (no parsing) for whether *any*
        supported source has real data to offer - the gate for
        whether to prompt at all."""
        if self._poedit_config_exists() or self._poedit_tm_exists():
            return True
        if path.exists(self.lokalize_rc):
            return True
        return bool(tmmigration.lokalize_databases(self.lokalize_tm_dir))

    def _poedit_tm_exists(self):
        return path.isdir(self.poedit_tm_dir) and bool(os.listdir(self.poedit_tm_dir))

    @staticmethod
    def poedit_tm_hint():
        return _(
            # l10n: Use Poedit's own translation of its menu names where it
            # has one; the last one is Virtaal's File menu item.
            "Poedit's translation memory can't be imported directly. In Poedit, "
            "choose Preferences > Translation Memory > Manage… > Export to TMX…, "
            "then add that file in Virtaal with File > Import into Translation Memory…"
        )

    def _poedit_config_exists(self):
        if platform.is_mac:
            config_filename = path.join(self.poedit_dir, 'net.poedit.Poedit.cfg')
        else:
            config_filename = path.join(self.poedit_dir, 'config')
        if path.exists(config_filename):
            return True
        if not platform.is_windows:
            return False
        try:
            import winreg
        except ImportError:
            return False
        try:
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Vaclav Slavik\Poedit")
            return True
        except OSError:
            return False

    def poedit_settings_import(self):
        """Attempt to import the settings from Poedit."""
        if platform.is_mac:
            config_filename = path.join(self.poedit_dir, 'net.poedit.Poedit.cfg')
        else:
            config_filename = path.join(self.poedit_dir, 'config')
        if not path.exists(config_filename):
            # winreg (no underscore) is the Python 3 name; the Python 2
            # name was _winreg.
            try:
                import winreg
            except ImportError:
                return

            def get_thing(item):
                try:
                    key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Vaclav Slavik\Poedit")
                    return winreg.QueryValueEx(key, item)[0]
                except OSError:
                    return None

        else:
            # Raw: a % in a value isn't an interpolation (#4887).
            self.poedit_config = ConfigParser.RawConfigParser()
            try:
                with open(config_filename, encoding='utf-8') as poedit_config_file:
                    contents = StringIO('[poedit_headerless_file]\n' + poedit_config_file.read())
                self.poedit_config.read_file(contents)
            except (OSError, UnicodeDecodeError, ConfigParser.Error) as e:
                logging.warning("Can't read Poedit's settings in %s: %s", config_filename, e)
                return

            def get_thing(item):
                return self.poedit_config.get('poedit_headerless_file', item, fallback=None)

        lastdir = get_thing('last_file_path')
        name = get_thing('translator_name')
        translator_email = get_thing('translator_email')

        if lastdir:
            pan_app.settings.general['lastdir'] = lastdir
        if name:
            pan_app.settings.translator['name'] = name
        if translator_email:
            pan_app.settings.translator['email'] = translator_email

        if lastdir or name or translator_email:
            pan_app.settings.write()
            self.migrated.append(_("Poedit settings"))

    def _tell_tm(self):
        """Have the TM look up again what it looked up or preloaded before
        the import: Virtaal opens its file before the plug-ins start."""
        tm = self.main_controller.plugin_controller.plugins.get('tm')
        if tm is not None:
            tm.controller.local_tm_changed()

    def lokalize_settings_import(self):
        """Attempt to import the settings from Lokalize."""
        if not path.exists(self.lokalize_rc):
            return

        # Raw: a % in a value isn't an interpolation; and any section or
        # key can be missing (#4887).
        lokalize_config = ConfigParser.RawConfigParser()
        try:
            with open(self.lokalize_rc, encoding='utf-8') as rc_file:
                lokalize_config.read_file(rc_file)
        except (OSError, UnicodeDecodeError, ConfigParser.Error) as e:
            logging.warning("Can't read Lokalize's settings in %s: %s", self.lokalize_rc, e)
            return

        def get_thing(section, item):
            return lokalize_config.get(section, item, fallback=None)

        project = get_thing('State', 'project')
        found = [
            (pan_app.settings.translator, 'name', get_thing('Identity', 'authorname')),
            (pan_app.settings.translator, 'email', get_thing('Identity', 'authoremail')),
            (pan_app.settings.translator, 'team', get_thing('Identity', 'defaultmailinglist')),
            (pan_app.settings.general, 'lastdir', project and path.dirname(project)),
        ]
        found = [(section, item, value) for section, item, value in found if value]
        if not found:
            return
        for section, item, value in found:
            section[item] = value

        pan_app.settings.write()
        self.migrated.append(_("Lokalize settings"))

    def _start_tm_import(self):
        """Start importing Lokalize's and Poedit's translation memories
        in a child process, and show the result once it's done.

        @return: the names of the translation memories, for the summary."""
        lokalize = tmmigration.lokalize_databases(self.lokalize_tm_dir)
        poedit = self._poedit_tm_exists()
        if not (lokalize or poedit):
            return []
        command = helperprocess.command('virtaal.support.tmmigration') + [
            self.config["tmdb"],
            self.main_controller.lang_controller.target_lang.code,
        ]
        names = []
        for filename in lokalize:
            command += ['--lokalize', filename]
            names.append(
                _("Lokalize's Translation Memory: %(database_name)s")
                % {"database_name": path.basename(filename)}
            )
        if poedit:
            command += ['--poedit', self.poedit_tm_dir]
            # l10n: An item in the Migration Assistant's list of the
            # translation memories it imports from other translation tools
            names.append(_("Poedit's Translation Memory"))
        try:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, env=helperprocess.env())
        except OSError as e:
            logging.warning("Can't import the translation memories of other tools: %s", e)
            return []
        process.sources = lokalize + ([self.poedit_tm_dir] if poedit else [])
        GLib.timeout_add(500, self._check_tm_import, process)
        return names

    def _check_tm_import(self, process):
        if process.poll() is None:
            return True
        self._tm_imported(process)
        return False

    def _tm_imported(self, process):
        """Say what the import in C{process} added, and what failed."""
        output = process.stdout.read()
        process.stdout.close()
        try:
            report = json.loads(output) if process.returncode == 0 else None
        except ValueError:
            report = None
        if report is None:
            logging.warning(
                "The import of other tools' translation memories stopped (exit status %s)",
                process.returncode,
            )
            report = {"added": 0, "imported": [], "failed": process.sources}
        view = self.main_controller.view
        notices = []
        unread = len(report["failed"]) + bool(report.get("poedit_unreadable"))
        if unread < len(process.sources):
            notices.append(
                ngettext(
                    # l10n: After the Migration Assistant imported Lokalize's
                    # and Poedit's translation memories
                    'Added %(count)d translation to the translation memory.',
                    'Added %(count)d translations to the translation memory.',
                    report["added"],
                )
                % {'count': report["added"]}
            )
        if report.get("poedit_unreadable"):
            notices.append(self.poedit_tm_hint())
        if notices:
            view.show_info_notice('\n\n'.join(notices))
        if report["failed"]:
            view.show_error_dialog(
                message='\n'.join(
                    _("Couldn't import '%(file)s' into the translation memory.")
                    % {'file': path.basename(filename)}
                    for filename in report["failed"]
                )
            )
        if report["added"]:
            self._tell_tm()
