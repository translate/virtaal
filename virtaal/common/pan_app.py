#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.


# XXX: main imports lower down


# Before we even try to get anything done, set up stdout and stderr on our
# packaged windows build. This has to happen as early as possible, otherwise
# error messages will not be available for inspection.
import os
import re
import sys

from virtaal.__version__ import version_string

from .platform import platform


def _read_ini_recovering(parser, filename):
    """Read filename into parser, recovering from a corrupt/unreadable
    file instead of crashing - it may be a user's own hand-edited file
    they'd want back, so back it up rather than overwriting or
    discarding it silently, and leave parser empty so the caller falls
    back to its own defaults. The backup is readable only by its owner
    (on macOS and Linux).

    Returns the backup path, or None if the file was fine (or absent)."""
    try:
        # utf-8-sig: some Windows editors add a byte order mark (#4340).
        parser.read(filename, encoding='utf-8-sig')
        return None
    except (ConfigParser.Error, UnicodeDecodeError) as e:
        for section in parser.sections():
            parser.remove_section(section)
        backup_path = filename + '.broken'
        n = 1
        while os.path.exists(backup_path):
            n += 1
            backup_path = '%s.broken.%d' % (filename, n)
        if not platform.is_windows and not os.path.islink(filename):
            # It may hold keys (tm.ini). If this fails, it is backed up
            # no more readable than it is now; a symlink's target is
            # left alone.
            try:
                import stat

                os.chmod(filename, stat.S_IMODE(os.stat(filename).st_mode) & ~0o077)
            except OSError:
                pass
        try:
            os.replace(filename, backup_path)
        except OSError:
            backup_path = None
        import logging

        logging.warning(
            "%r is corrupt (%s) - backed up to %r and starting fresh", filename, e, backup_path
        )
        return backup_path


reset_settings = []
"""Names of the config values Virtaal used the defaults of instead, for
start-up to list them."""


def note_reset(name):
    if name not in reset_settings:
        reset_settings.append(name)


def config_int(value, default, minimum, maximum, name):
    """value as a whole number from minimum to maximum, or default: a
    hand edit or another tool can leave anything in a config file, and
    a bad value used to stop Virtaal starting or turn a feature off
    (#4340)."""
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = None
    if number is None or not minimum <= number <= maximum:
        import logging

        logging.warning(
            "Using %s for %s: %r isn't a whole number from %d to %d",
            default,
            name,
            value,
            minimum,
            maximum,
        )
        note_reset(name)
        return default
    return number


def _write_ini(parser, filename, private=False):
    """Write parser to filename, or log why it can't be (a directory in
    its place, a read-only file, #4340) rather than fail to quit.

    It is written to a temporary file that then replaces filename, so a
    write that fails part-way leaves the old file whole (#4202).

    A new file is readable only by its owner; an existing one keeps its
    mode, unless private is set: then group and other access is removed
    (on macOS and Linux), so a file holding keys that an older Virtaal
    left 0644 becomes 0600 (#4749)."""
    import tempfile

    # Replace a symlink's target, not the link.
    target = os.path.realpath(filename)
    tmp = None
    try:
        mode = None
        if os.path.lexists(target):
            if not os.path.isfile(target):
                raise OSError(f"{target!r} is not a file")
            # os.replace() would replace a read-only file on POSIX.
            if not os.access(target, os.W_OK):
                raise PermissionError(f"{target!r} is read-only")
            import stat

            mode = stat.S_IMODE(os.stat(target).st_mode)
        fd, tmp = tempfile.mkstemp(
            dir=os.path.dirname(target), prefix=os.path.basename(target) + '.', suffix='.tmp'
        )
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            parser.write(f)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            if private and not platform.is_windows:
                mode &= ~0o077
            os.chmod(tmp, mode)
        os.replace(tmp, target)
        tmp = None
    except OSError as e:
        import logging

        logging.warning("%r can't be saved: %s", filename, e)
    finally:
        if tmp is not None:
            try:
                os.remove(tmp)
            except OSError:
                pass


def get_config_dir():
    if platform.is_windows:
        confdir = os.path.join(os.environ['APPDATA'], 'Virtaal')
    elif platform.is_mac:
        confdir = os.path.expanduser('~/Library/Application Support/Virtaal')
    elif platform.is_flatpak:
        # The sandbox's home is discarded on exit; XDG_CONFIG_HOME persists.
        confdir = os.path.join(os.environ['XDG_CONFIG_HOME'], 'virtaal')
    else:
        # TODO: move to ~/.config/virtaal and migrate
        confdir = os.path.expanduser('~/.virtaal')

    try:
        os.makedirs(confdir, exist_ok=True)
    except FileExistsError:
        import logging

        logging.warning("%r exists but is not a directory", confdir)

    return confdir


def get_state_dir():
    """The directory for machine-local state that should outlive a
    restart but isn't a setting: the platform's per-user state or local
    data directory, never a roaming one."""
    if platform.is_windows:
        statedir = os.path.join(os.environ['LOCALAPPDATA'], 'Virtaal')
    elif platform.is_mac:
        statedir = os.path.expanduser('~/Library/Application Support/Virtaal')
    else:
        base = os.environ.get('XDG_STATE_HOME')
        if not base and platform.is_flatpak:
            # Older Flatpak sets no XDG_STATE_HOME; the sandbox's home is
            # discarded on exit, the app's own folder beside its config isn't.
            base = os.path.join(os.path.dirname(os.environ['XDG_CONFIG_HOME']), '.local', 'state')
        statedir = os.path.join(base or os.path.expanduser('~/.local/state'), 'virtaal')
    os.makedirs(statedir, exist_ok=True)
    return statedir


def _build_launch_marker(timestamp):
    """The separator line written to a frozen build's log at each
    launch - a single file can span several runs, so this both marks
    where one starts and identifies which build produced it."""
    return '=== launch %s | Virtaal %s ===\n' % (timestamp, version_string())


_LAUNCH_MARKER_RE = re.compile(r'^=== launch .*? \| Virtaal .* ===$', re.MULTILINE)
KEEP_LAST_N_LAUNCHES = 2


def _trim_log_to_last_launches(path, keep=KEEP_LAST_N_LAUNCHES):
    """Keep only the last `keep` launches of an existing frozen log,
    splitting on its own launch-marker line rather than a raw byte
    count - a byte cut risks starting mid-launch with nothing to
    orient from, a launch-count cut always leaves complete records."""
    try:
        with open(path, encoding='utf-8', errors='backslashreplace') as f:
            content = f.read()
    except OSError:
        return
    markers = [m.start() for m in _LAUNCH_MARKER_RE.finditer(content)]
    if len(markers) <= keep:
        return
    with open(path, 'w', encoding='utf-8', errors='backslashreplace') as f:
        f.write(content[markers[-keep] :])


def _open_frozen_log(path):
    """Open a frozen-build log file for append, trimmed to its last
    few launches first - unbounded growth was fine for an occasional
    --debug run, not as a default for every launch.

    No explicit encoding defaults to the system locale's codepage on
    Windows (e.g. cp1252), which can't represent arbitrary translated
    text - logging.debug() itself could then raise UnicodeEncodeError."""
    _trim_log_to_last_launches(path)
    return open(path, 'a', buffering=1, encoding='utf-8', errors='backslashreplace')


# Only for the packaged (frozen/PyInstaller) build - a windowed
# subsystem executable has no console, so this is the only way to get
# error messages out of it.
def _redirect_output_to_logs():
    import time

    filename_template = os.path.join(get_config_dir(), '%s_virtaal.log')
    sys.stdout = _open_frozen_log(filename_template % ('stdout'))
    sys.stderr = _open_frozen_log(filename_template % ('stderr'))
    launch_marker = _build_launch_marker(time.strftime('%Y-%m-%d %H:%M:%S'))
    sys.stdout.write(launch_marker)
    sys.stderr.write(launch_marker)


if platform.is_windows and platform.is_frozen:  # pragma: no cover
    _redirect_output_to_logs()


# Imported after the redirect above, so a frozen build logs an error
# they raise.
import builtins as __builtin__  # noqa: E402
import configparser as ConfigParser  # noqa: E402
import gettext  # noqa: E402
import locale  # noqa: E402
import shutil  # noqa: E402

from translate.lang import data  # noqa: E402
from translate.misc import file_discovery  # noqa: E402

from virtaal.__version__ import ver  # noqa: E402
from virtaal.support.libi18n.locale import (  # noqa: E402
    bind_libintl_posix,
    fix_libintl,
    fix_locale,
    set_language_env,
)

# fix_locale(lang) sets these unconditionally (LANG/LC_ALL too on
# Windows) whenever an explicit language is requested below - captured
# here so _install_system_ui_language() can restore them.
_ORIGINAL_LOCALE_ENV = {name: os.environ.get(name) for name in ('LANGUAGE', 'LANG', 'LC_ALL')}

DEBUG = True  # Enable debugging by default, while bin/virtaal still disables it by default.
# This means that if Virtaal (or parts thereof) is run in some other strange way,
# debugging is enabled.


x_generator = 'Virtaal ' + ver
default_config_name = "virtaal.ini"


# A language code: "af", "zh_CN", "pt-BR", "sr@latin".
_LANGUAGE_CODE_RE = re.compile(r'[a-z]{2,3}(?:[_-][A-Za-z0-9]+)*(?:@[A-Za-z0-9]+)?')


def is_language_code(code):
    """Whether start-up keeps code as a language setting."""
    return _LANGUAGE_CODE_RE.fullmatch(code) is not None


def osx_lang():
    """The user's most preferred language on macOS, or None."""
    from virtaal.support.libi18n.locale import (
        get_macos_preferred_languages,
        macos_to_posix,
    )

    languages = get_macos_preferred_languages()
    return macos_to_posix(languages[0]) if languages else None


def get_locale_lang():
    # guess default target lang based on locale, simplify to commonly used form
    try:
        lang = locale.getdefaultlocale(('LANGUAGE', 'LC_ALL', 'LANG'))[0]
        # The C/POSIX locale names no language (#4671).
        if lang and lang.split('.')[0] in ('C', 'POSIX'):
            lang = None
        if not lang and platform.is_mac:
            lang = osx_lang()
        if lang:
            return data.simplify_to_common(lang)
    except Exception as e:
        import logging

        logging.warning("%s", e)
    return 'en'


def name():
    import getpass

    try:
        name = getpass.getuser()  # username only
    except (ImportError, KeyError, OSError):
        return ""
    # pwd is only available on UNIX
    try:
        import pwd

        name = pwd.getpwnam(name)[4].split(",")[0]
    except (ImportError, KeyError):
        pass
    return name or ""


def get_default_font():
    # The desktop's own monospace font on Linux. Bundles carry their build
    # machine's schemas, and Gio.Settings.new() aborts on a missing schema.
    if not platform.is_mac and not platform.is_windows:
        try:
            from gi.repository import Gio

            source = Gio.SettingsSchemaSource.get_default()
            if source is not None and source.lookup('org.gnome.desktop.interface', True):
                font_name = Gio.Settings.new('org.gnome.desktop.interface').get_string(
                    'monospace-font-name'
                )
                if font_name:
                    return font_name
        except Exception:
            import logging

            logging.debug('Unable to read the desktop monospace font', exc_info=True)

    # Otherwise monospace, at GTK's default size.
    import gi

    gi.require_version('Gtk', '3.0')
    from gi.repository import Gtk

    font_name = Gtk.Label().get_pango_context().get_font_description().to_string()
    return 'monospace ' + font_name.split(' ')[-1]


defaultfont = get_default_font()


def _repo_root():
    """The checkout root two levels above this file - only meaningful
    for a dev checkout, never called when C{platform.is_frozen}."""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _ensure_dev_library_catalogs(lang, localedir):
    """A dev checkout's version of setup.py's lite step: for each
    library (GTK, GLib, gtkspell, gtk-mac-integration, gettext-tools), its own
    installed catalog for C{lang} merged with Virtaal's lite one
    from C{po/lite/}, into C{localedir} - where
    bind_libintl_posix() then points that library. Rebuilt when
    either source is newer. On macOS this is also what translates
    GTK at all: there it otherwise looks in Python.app."""
    import logging

    from virtaal.support.libi18n import lite

    for domain in lite.LIBRARY_DOMAINS:
        lite_po = os.path.join(_repo_root(), 'po', 'lite', domain, lang + '.po')
        upstream_dir = lite.upstream_locale_dir(domain)
        upstream_mo = (
            os.path.join(upstream_dir, lang, 'LC_MESSAGES', domain + '.mo')
            if upstream_dir
            else None
        )
        sources = [p for p in (lite_po, upstream_mo) if p and os.path.isfile(p)]
        if not sources:
            continue
        target = os.path.join(localedir, lang, 'LC_MESSAGES', domain + '.mo')
        if os.path.isfile(target) and os.path.getmtime(target) >= max(
            os.path.getmtime(p) for p in sources
        ):
            continue
        # Built beside the target and swapped in, so a failure never
        # leaves a broken catalog behind to be reused.
        tmp_target = target + '.tmp'
        try:
            lite.merge(upstream_mo, lite_po, tmp_target)
            os.replace(tmp_target, target)
        except Exception:
            logging.exception("Could not build the %s catalog for %s", domain, lang)
            if os.path.exists(tmp_target):
                os.remove(tmp_target)


def _ensure_dev_locale_installed(lang, localedir):
    """A C{pip install -e .} dev checkout never actually gets
    setup.py's own compiled C{mo/<lang>/virtaal.mo} copied into
    C{sys.prefix}'s C{share/locale/} - a known setuptools
    limitation with C{data_files} and editable installs. Self-heal
    it here, rebuilt when a source is newer: reuse the repo's own
    compiled C{mo/} tree if C{setup.py} built one since the last
    C{po/<lang>.po} change, otherwise compile C{po/<lang>.po}
    directly - translate-toolkit (a hard dependency already) ships
    the exact compiler C{setup.py} itself uses, so this needs
    nothing beyond what's already installed, in a checkout that's
    never run C{pip install -e .} at all."""
    if platform.is_frozen or platform.is_flatpak:
        return
    _ensure_dev_library_catalogs(lang, localedir)
    target = os.path.join(localedir, lang, 'LC_MESSAGES', 'virtaal.mo')
    repo_root = _repo_root()
    source = os.path.join(repo_root, 'mo', lang, 'virtaal.mo')
    po_file = os.path.join(repo_root, 'po', lang + '.po')
    sources = [p for p in (source, po_file) if os.path.isfile(p)]
    if not sources or (
        os.path.isfile(target)
        and os.path.getmtime(target) >= max(os.path.getmtime(p) for p in sources)
    ):
        return

    copy = os.path.isfile(source) and (
        not os.path.isfile(po_file) or os.path.getmtime(source) >= os.path.getmtime(po_file)
    )
    os.makedirs(os.path.dirname(target), exist_ok=True)
    # A plain file beside the target, not mkstemp()'s 0600 one, so the
    # catalog keeps the umask's permissions.
    tmp_target = target + '.tmp'
    try:
        if copy:
            shutil.copyfile(source, tmp_target)
        else:
            from translate.tools.pocompile import convertmo

            # convertmo() reopens outfile by its .name; fdopen()'s .name is
            # an int, not a path, so this must be a real path-backed file.
            with open(tmp_target, 'w') as outfile, open(po_file, 'rb') as infile:
                convertmo(infile, outfile, None)
        os.replace(tmp_target, target)
    except Exception:
        if os.path.exists(tmp_target):
            os.remove(tmp_target)
        raise
    # gettext.translation() caches catalogs by path, so a later install
    # in this process would otherwise keep the old catalog.
    target = os.path.abspath(target)
    cache = getattr(gettext, '_translations', {})
    for key in [key for key in cache if key[1:] == (target,)]:
        del cache[key]


class Settings:
    """Handles loading/saving settings from/to a configuration file."""

    sections = [
        "translator",
        "general",
        "language",
        "placeable_state",
        "plugin_state",
        "undo",
        "installed_assets",
    ]

    translator = {
        "name": name(),
        "email": "",
        "team": "",
    }
    general = {
        "lastdir": "",
        "maximized": '',
        "windowwidth": 796,
        "windowheight": 544,
        "windowx": '',
        "windowy": '',
        "assets_manifest_fetched": "",
        "assets_manifest_etag": "",
        # The version the update bar was closed for (#5061).
        "ignored_update_version": "",
    }
    language = {
        "nplurals": 0,
        "plural": None,
        "recentlangs": "",
        "sourcefont": defaultfont,
        "sourcelang": "en",
        "targetfont": defaultfont,
        "targetlang": None,
        "uilang": "",
    }
    placeable_state = {
        "altattrplaceable": "disabled",
        "fileplaceable": "disabled",
    }
    plugin_state = {
        "_helloworld": "disabled",
        "_python_console": "disabled",
    }
    undo = {
        "depth": 10000,
    }
    # Dynamic keys, one per "<resource_type>.<locale>" already downloaded
    # via asset_manifest.py (configparser lowercases keys and rejects
    # ':' as a delimiter, so '.' + lower() - see asset_manifest.py's own
    # installed_asset_key()) - value is the comma-joined shas of the
    # files last installed for it, compared against the manifest's
    # current shas to decide whether a redownload is needed.
    installed_assets = {}

    def __init__(self, filename=None):
        """Load settings, using the given or default filename"""
        if not filename:
            self.filename = os.path.join(get_config_dir(), default_config_name)
        else:
            self.filename = filename
            if not os.path.isfile(self.filename):
                raise FileNotFoundError(self.filename)
        # Another file (--config) replaces the one read before it.
        reset_settings.clear()

        # The class dicts are defaults; each instance reads into its own copy.
        for section in self.sections:
            setattr(self, section, dict(getattr(Settings, section)))
        self.language["targetlang"] = data.simplify_to_common(get_locale_lang())
        self.config = ConfigParser.RawConfigParser()
        self.config_recovery_backup = None
        self.read()

    def read(self):
        """Read the configuration file and set the dictionaries up."""
        self.config_recovery_backup = _read_ini_recovering(self.config, self.filename)
        for section in self.sections:
            if not self.config.has_section(section):
                self.config.add_section(section)

        for key, value in self.config.items("translator"):
            self.translator[key] = value
        for key, value in self.config.items("general"):
            self.general[key] = value
        language_defaults = dict(self.language)
        for key, value in self.config.items("language"):
            self.language[key] = value
        for key, value in self.config.items("placeable_state"):
            self.placeable_state[key] = value
        for key, value in self.config.items("plugin_state"):
            self.plugin_state[key] = value
        for key, value in self.config.items("undo"):
            self.undo[key] = value
        for key, value in self.config.items("installed_assets"):
            self.installed_assets[key] = value

        # A code that isn't one broke every TM request (#4340): "af",
        # "zh_CN", "pt-BR", "sr@latin".
        for lang in ('sourcelang', 'targetlang'):
            if not self.language[lang]:
                # Blank is the same as not set (#4432).
                self.language[lang] = language_defaults[lang]
            elif not _LANGUAGE_CODE_RE.fullmatch(self.language[lang]):
                import logging

                logging.warning(
                    "Using %s for %s: %r isn't a language code",
                    language_defaults[lang],
                    lang,
                    self.language[lang],
                )
                note_reset(lang)
                self.language[lang] = language_defaults[lang]

        # Make sure we have some kind of font names to work with, and
        # ones GTK's CSS accepts: a newline broke the editor (#4340).
        for font in ('sourcefont', 'targetfont'):
            if not self.language[font]:
                self.language[font] = defaultfont
            elif re.search(r'[\x00-\x1f\x7f]', self.language[font]):
                note_reset(font)
                self.language[font] = defaultfont

    def write(self):
        """Write the configuration file."""

        # Don't save the default font to file
        fonts = (self.language['sourcefont'], self.language['targetfont'])
        for font in ('sourcefont', 'targetfont'):
            if self.language[font] == defaultfont:
                self.language[font] = ''

        for key in self.translator:
            self.config.set("translator", key, self.translator[key])
        for key in self.general:
            self.config.set("general", key, self.general[key])
        for key in self.language:
            self.config.set("language", key, self.language[key])
        for key in self.placeable_state:
            self.config.set("placeable_state", key, self.placeable_state[key])
        for key in self.plugin_state:
            self.config.set("plugin_state", key, self.plugin_state[key])
        for key in self.undo:
            self.config.set("undo", key, self.undo[key])
        for key in self.installed_assets:
            self.config.set("installed_assets", key, self.installed_assets[key])

        # make sure that the configuration directory exists
        project_dir = os.path.split(self.filename)[0]
        if not os.path.isdir(project_dir):
            os.makedirs(project_dir)
        _write_ini(self.config, self.filename)

        self.language['sourcefont'] = fonts[0]
        self.language['targetfont'] = fonts[1]


def _ensure_dev_locales_installed(languages, localedir):
    """_ensure_dev_locale_installed for each of languages: gettext walks
    the whole list, so a dev checkout needs every catalog in it (#3781)."""
    for lang in dict.fromkeys(languages):
        _ensure_dev_locale_installed(lang, localedir)


def _install_explicit_ui_language(lang, languages, fallback):
    """Shared plumbing for installing one specific language's gettext
    catalog: self-heal a dev checkout's catalogs (see
    _ensure_dev_locale_installed), then _install_ui_catalog. `lang` is
    the process locale to request; `languages` is gettext's own lookup
    order, which can fall further back than `lang` alone (e.g. to the
    OS locale, for a saved uilang preference). Used by both startup's
    "uilang saved" branch and set_ui_language()'s explicit-language
    case."""
    _ensure_dev_locales_installed(languages, platform.locale_dir)
    _install_ui_catalog(lang, languages, fallback)


def _install_ui_catalog(lang, languages, fallback, language_env=None):
    """Set the process locale, install the catalog, and bind libintl
    for Gtk.Builder's C-level gettext calls. language_env, a
    colon-separated list, replaces LANGUAGE's `lang` so GTK and GLib
    fall back through the same languages as Virtaal.

    localedir is passed explicitly - gettext's default search path is
    keyed off sys.base_prefix rather than sys.prefix, so it misses
    translations installed into a venv (which is where
    devsupport/pseudo-translation's own generated locales land) -
    platform.locale_dir additionally corrects for sys.prefix being
    wrong in a frozen build."""
    fix_locale(lang)
    if language_env:
        set_language_env(language_env)
    try:
        locale.setlocale(locale.LC_ALL, lang)
    except locale.Error:
        pass
    localedir = platform.locale_dir
    gettext.translation(
        'virtaal', localedir=localedir, languages=languages, fallback=fallback
    ).install()
    if not platform.is_windows:
        # Gtk.Builder's own translatable strings go through C-level
        # gettext, not Python's - see bind_libintl_posix's docstring.
        bind_libintl_posix(localedir)


def _install_system_ui_language():
    """Install whatever gettext resolves from the OS's own locale
    environment (LANGUAGE/LC_ALL/LC_MESSAGES/LANG), ignoring any saved
    uilang preference. Shared between startup's "no uilang saved"
    branch and bin/virtaal's --lang=system override."""
    for name, value in _ORIGINAL_LOCALE_ENV.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    fix_locale()
    # Same localedir reason as _install_explicit_ui_language's own
    # docstring. bind_libintl_posix re-points libintl's C-level
    # textdomain too, in case a language was already bound (e.g. a
    # saved uilang preference) - otherwise Gtk.Builder strings stay in
    # that old language while Python-level strings switch.
    localedir = platform.locale_dir
    # Best-guess at what gettext is about to resolve, so a dev checkout
    # self-heals here too (see _ensure_dev_locale_installed) - otherwise
    # this stays untranslated for a language --lang=<code> would find.
    _ensure_dev_locales_installed(_system_language_chain(), localedir)
    try:
        # if the locale is not installed it can cause a traceback
        locale.setlocale(locale.LC_ALL, '')
        gettext.install('virtaal', localedir=localedir)
    except locale.Error as e:
        import logging

        logging.warning("Couldn't set the locale: %s", e)
        # See bug 3109
        __builtin__.__dict__['_'] = lambda s: s
    if not platform.is_windows:
        bind_libintl_posix(localedir)


def ngettext(singular, plural, n):
    """The plural form of a message for C{n}, from the catalog the
    installed C{_} translates with."""
    translations = getattr(__builtin__.__dict__.get('_'), '__self__', None)
    if translations is None:
        return singular if n == 1 else plural
    return translations.ngettext(singular, plural, n)


def _system_language_chain():
    """The languages gettext walks for the OS's own locale environment,
    most preferred first: each item of the first of LANGUAGE, LC_ALL,
    LC_MESSAGES and LANG that is set, without its encoding and then
    simplified ("fr_FR", "fr"), up to C; then get_locale_lang(), which
    also knows the macOS preferred language."""
    for name in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        value = os.environ.get(name)
        if value:
            break
    else:
        value = ''
    chain = []
    for item in value.split(':'):
        item = re.sub(r'\.[^@]*', '', item.strip())
        if item in ('C', 'POSIX'):
            break
        if item:
            chain += [item, data.simplify_to_common(item)]
    chain.append(get_locale_lang())
    return list(dict.fromkeys(chain))


def _first_with_catalog(languages, localedir):
    """The first of languages with a Virtaal catalog in localedir, or None."""
    return next((lang for lang in languages if gettext.find('virtaal', localedir, [lang])), None)


def _catalog_language(languages, localedir):
    """The language of the Virtaal catalog gettext picks for languages
    ("fr" for "fr_FR"), or None."""
    mofile = gettext.find('virtaal', localedir, languages)
    return os.path.basename(os.path.dirname(os.path.dirname(mofile))) if mofile else None


def _has_real_translation():
    """Whether a real virtaal.mo catalog is currently installed, as
    opposed to gettext's NullTranslations fallback - the empty msgid
    always resolves to the PO header's own metadata for a real
    catalog, and is only ever '' for NullTranslations."""
    return bool(_(''))


def install_saved_ui_language():
    """Install the UI language saved in settings, or the OS's own if none.
    Called again by bin/virtaal's --config once it replaces settings."""
    global ui_language, has_ui_translation
    saved = settings.language["uilang"]
    if saved:
        languages = [saved, get_locale_lang()]
        _install_explicit_ui_language(saved, languages, fallback=True)
    else:
        _install_system_ui_language()
        languages = _system_language_chain()
    has_ui_translation = _has_real_translation()
    if has_ui_translation:
        # The language gettext found, not one it fell back past.
        ui_language = (
            _catalog_language(languages, platform.locale_dir) or saved or get_locale_lang()
        )
    else:
        ui_language = 'en'


settings = Settings()
install_saved_ui_language()


def get_available_ui_languages():
    """Language codes Virtaal has a real, loadable translation for,
    mapped to display names, sorted by name. Looks both at
    C{platform.locale_dir} (a packaged install) and the repo's own
    C{mo/} tree (a dev checkout - see
    C{_ensure_dev_locale_installed}'s docstring), since either one
    alone can be empty depending on how Virtaal is currently run.

    Doesn't include a "system default" placeholder itself - this
    module is in po/POTFILES.skip (its own _('') probe below would
    otherwise mean gettext isn't set up yet when it runs), so a
    user-facing label belongs in the caller instead."""
    from virtaal.common.utils import collation_key
    from virtaal.support.translate_compat import tr_lang

    codes = set()
    for localedir in (platform.locale_dir, os.path.join(_repo_root(), 'mo')):
        try:
            entries = os.listdir(localedir)
        except OSError:
            continue
        for code in entries:
            if code in ('pseudo', 'pseudo-bidi', 'pseudo-source', 'pseudo-priority'):
                continue
            mo_names = ('virtaal.mo', os.path.join('LC_MESSAGES', 'virtaal.mo'))
            if any(os.path.isfile(os.path.join(localedir, code, mo_name)) for mo_name in mo_names):
                codes.add(code)

    # In the UI language, as the language selector shows them. tr_lang()
    # also cleans up toolkit's semicolon-joined MARC/ISO 639-2 names
    # ("Catalan; Valencian").
    translate_name = tr_lang(ui_language)

    def display_name(code):
        name = _english_language_name(code)
        return translate_name(name, code) if name else code

    result = [(code, display_name(code)) for code in codes]
    result.sort(key=lambda pair: collation_key(pair[1]))
    return result


def _english_language_name(code):
    """toolkit's English name for a language code, else pycountry's, or
    None."""
    from translate.lang.data import languages as toolkit_langs

    from virtaal.support import translate_compat

    if code in toolkit_langs:
        return toolkit_langs[code][0]
    if translate_compat.pycountry is None:
        return None
    base = code.split('@')[0].split('_')[0]
    language = translate_compat.pycountry.languages.get(
        alpha_2=base
    ) or translate_compat.pycountry.languages.get(alpha_3=base)
    return language.name if language else None


# CLDR names for UI languages iso-codes can't name in themselves: no catalog,
# or a name spelled as in English (Afrikaans), indistinguishable from untranslated.
_CLDR_ENDONYMS = {
    'af': 'Afrikaans',
    'ak': 'Akan',
    'cgg': 'Rukiga',
    'ff': 'Pulaar',
    'fo': 'føroyskt',
    'km': 'ខ្មែរ',
    'lg': 'Luganda',
    'ne': 'नेपाली',
    'nso': 'Sesotho sa Leboa',
    'oc': 'occitan',
    'pa': 'ਪੰਜਾਬੀ',
    'si': 'සිංහල',
    'sq': 'shqip',
    'st': 'Sesotho',
    'sw': 'Kiswahili',
    'te': 'తెలుగు',
}


def get_language_endonym(code):
    """A UI language's name in that language itself, or None if unknown
    or untranslated."""
    from virtaal.support.translate_compat import _fix_language_name, tr_lang

    name = _english_language_name(code)
    if name is None:
        return _CLDR_ENDONYMS.get(code)
    endonym = tr_lang(code)(name, code)
    if endonym == _fix_language_name(name) and not code.startswith('en'):
        return _CLDR_ENDONYMS.get(code)
    return endonym


def set_ui_language(lang):
    """Override the UI language after startup - used by bin/virtaal's
    --lang and the --pseudo-translation* options.

    lang='system' re-resolves the OS's own locale via
    _install_system_ui_language, ignoring any saved uilang preference.
    'en' aliases to 'en_US', and neither raises for a missing catalog -
    English is Virtaal's own source language and ships no catalog of
    its own; any other requested language still raises (fallback=False)
    as a likely typo. The explicit-language case shares
    _install_explicit_ui_language with startup's own "uilang saved"
    branch.

    A colon-separated list, gettext's own LANGUAGE syntax ("zu:af"),
    uses the first of them with a catalog - see _set_ui_language_chain.
    """
    global ui_language, has_ui_translation
    if lang == 'system':
        _install_system_ui_language()
        # Matches startup's own has_ui_translation guard below - a
        # resolved system locale with no real catalog must report
        # 'en', not the untranslated locale code (aboutdialog.py keys
        # RTL layout off ui_language).
        has_ui_translation = _has_real_translation()
        if has_ui_translation:
            chain = _system_language_chain()
            ui_language = _catalog_language(chain, platform.locale_dir) or get_locale_lang()
        else:
            ui_language = 'en'
        return
    if ':' in lang:
        _set_ui_language_chain(lang)
        return

    if lang == 'en':
        lang = 'en_US'
    _install_explicit_ui_language(lang, [lang], fallback=lang == 'en_US')
    has_ui_translation = _has_real_translation()
    # 'en' is this module's canonical "untranslated UI" value elsewhere
    # (the 'system' branch above, the module-level fallback below) -
    # collapse en_US back to it too, so a future `== 'en'` check (like
    # aboutdialog.py's `== 'ar'`) doesn't miss this case.
    ui_language = 'en' if lang == 'en_US' else lang


def _is_untranslated(code):
    """Whether code names Virtaal's own untranslated English strings."""
    return code.split('.')[0].split('@')[0] in ('en', 'en_US', 'C', 'POSIX')


def parse_ui_language_chain(value):
    """--lang's colon-separated list of language codes ("zu:af"), most
    preferred first. English needs no catalog, so it ends the list, as
    'en_US'. Empty items and repeats are dropped; 'system' and anything
    that isn't a language code are logged and skipped."""
    import logging

    chain = []
    for item in value.split(':'):
        item = item.strip()
        if not item or item in chain:
            continue
        if _is_untranslated(item):
            chain.append('en_US')
            break
        if item == 'system':
            logging.warning(
                "Skipping %r in the UI language list %r: use it on its own", item, value
            )
        elif not _LANGUAGE_CODE_RE.fullmatch(item):
            logging.warning(
                "Skipping %r in the UI language list %r: not a language code", item, value
            )
        else:
            chain.append(item)
    return chain


def _set_ui_language_chain(value):
    """set_ui_language() for a list ("zu:af"): self-heal every catalog in
    it (#3781), then install from the first language that has one.
    Languages before it are dropped, so GTK's strings, and its
    right-to-left direction, follow the language Virtaal is shown in.
    Raises FileNotFoundError, as a single code does, if none has a
    catalog and the list doesn't end in English."""
    import errno
    import logging

    global ui_language, has_ui_translation
    chain = parse_ui_language_chain(value)
    if len(chain) == 1:
        set_ui_language(chain[0])
        return
    candidates = [lang for lang in chain if lang != 'en_US']
    localedir = platform.locale_dir
    _ensure_dev_locales_installed(candidates, localedir)
    effective = _first_with_catalog(candidates, localedir)
    start = candidates.index(effective) if effective else len(candidates)
    for skipped in candidates[:start]:
        logging.warning("No translation found for UI language %r, trying the next one", skipped)
    if effective is None:
        if chain and chain[-1] == 'en_US':
            set_ui_language('en_US')
            return
        raise FileNotFoundError(errno.ENOENT, 'No translation file found for domain', 'virtaal')
    languages = candidates[start:]
    _install_ui_catalog(effective, languages, fallback=False, language_env=':'.join(languages))
    has_ui_translation = _has_real_translation()
    ui_language = effective


# Determine the directory the main executable is running from
main_dir = platform.bundle_dir or os.path.dirname(sys.argv[0])


if platform.is_windows and platform.is_frozen:  # pragma: no cover
    fix_libintl(main_dir)


def get_abs_data_filename(path_parts, basedirs=None):
    """Get the absolute path to the given file- or directory name in Virtaal's
    data directory.

    @type  path_parts: list
    @param path_parts: The path parts that can be joined by os.path.join().
    """
    if basedirs is None:
        basedirs = []
    basedirs += [
        os.path.join(os.path.dirname(__file__), os.path.pardir),
    ]
    return file_discovery.get_abs_data_filename(path_parts, basedirs=basedirs)


def config_key(name):
    """The key load_config() gives name back under: configparser
    lowercases keys."""
    return name.lower()


def load_config(filename, section=None):
    """Load the configuration from the given filename (and optional section
    into a dictionary structure.

    @returns: A 2D-dictionary representing the configuration file if no
        section was specified. Otherwise a simple dictionary representing
        the given configuration section."""
    parser = ConfigParser.RawConfigParser()
    _read_ini_recovering(parser, filename)

    if section:
        if section not in parser.sections():
            return {}
        return dict(parser.items(section))

    conf = {}
    for section in parser.sections():
        conf[section] = dict(parser.items(section))
    return conf


def save_config(filename, config, section=None, private=False):
    """Save the given configuration data to the given filename and under the
    given section (if specified).

    @param config: A dictionary containing the configuration section data
        if C{section} was specified. Otherwise, if C{section} is not
        specified, it should be a 2D-dictionary representing the entire
        configuration file.
    @param private: True if the file holds keys: see _write_ini()."""
    parser = ConfigParser.RawConfigParser()
    _read_ini_recovering(parser, filename)

    if section:
        config = {section: config}
        for sect in config.keys():
            parser.remove_section(sect)
    else:
        # config is the entire file's content per this function's own
        # contract above - a section missing from it (e.g. an item the
        # caller deleted since the last save) must not survive from
        # what's already on disk.
        for sect in parser.sections():
            parser.remove_section(sect)

    for section, section_conf in config.items():
        if section not in parser.sections():
            parser.add_section(section)
        for key, value in section_conf.items():
            if isinstance(value, list):
                value = ','.join(value)
            parser.set(section, key, str(value))

    _write_ini(parser, filename, private)
