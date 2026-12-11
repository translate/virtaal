#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import ctypes
import ctypes.util
import os
import sys
from types import SimpleNamespace

import pytest

from virtaal.common.platform import platform
from virtaal.support.libi18n import locale as locale_module
from virtaal.support.libi18n.locale import (
    _bundled_macos_libintl,
    _getlang,
    _isofromlangid,
    _macos_locale,
    _putenv,
    bind_libintl_posix,
    fix_libintl,
    fix_locale,
    get_win32_lang,
    macos_to_posix,
)


@pytest.fixture(autouse=True)
def _restore_locale_env():
    # fix_locale() writes os.environ itself, and monkeypatch.delenv() of an
    # unset variable records nothing to restore. A leaked LANGUAGE=af made
    # GTK label keys in Afrikaans in later tests (#4135).
    saved = {name: os.environ.get(name) for name in ('LANG', 'LC_ALL', 'LANGUAGE')}
    yield
    for name, value in saved.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


def test_isofromlangid_maps_a_known_langid():
    assert _isofromlangid(1033) == 'en'  # English - United States


def test_isofromlangid_returns_none_for_an_explicitly_unmapped_langid():
    assert _isofromlangid(1083) is None  # Sami (Lappish)


def test_isofromlangid_returns_none_for_an_unknown_langid():
    assert _isofromlangid(999999) is None


def _fake_windll(**kernel32_methods):
    return SimpleNamespace(kernel32=SimpleNamespace(**kernel32_methods))


def test_get_win32_lang_maps_the_users_langid(monkeypatch):
    monkeypatch.setattr(
        ctypes, 'windll', _fake_windll(GetUserDefaultLangID=lambda: 1033), raising=False
    )

    assert get_win32_lang() == 'en'


def test_get_win32_lang_uses_the_system_ui_langid_when_requested(monkeypatch):
    monkeypatch.setattr(
        ctypes, 'windll', _fake_windll(GetUserDefaultUILanguage=lambda: 2057), raising=False
    )

    assert get_win32_lang(system_ui=True) == 'en_GB'


def test_get_win32_lang_defaults_to_c_when_langid_is_zero(monkeypatch):
    monkeypatch.setattr(
        ctypes, 'windll', _fake_windll(GetUserDefaultLangID=lambda: 0), raising=False
    )

    assert get_win32_lang() == 'C'


def test_get_win32_lang_defaults_to_c_for_an_unmapped_langid(monkeypatch):
    monkeypatch.setattr(
        ctypes, 'windll', _fake_windll(GetUserDefaultLangID=lambda: 999999), raising=False
    )

    assert get_win32_lang() == 'C'


def test_getlang_prefers_the_lang_environment_variable(monkeypatch):
    monkeypatch.setenv('LANG', 'af_ZA.UTF-8')

    assert _getlang() == 'af_ZA.UTF-8'


def test_getlang_falls_back_to_win32_lang_when_unset(monkeypatch):
    monkeypatch.delenv('LANG', raising=False)
    monkeypatch.setattr(locale_module, 'get_win32_lang', lambda: 'fr')

    assert _getlang() == 'fr'


def test_fix_locale_sets_the_language_env_var_when_given_a_lang(monkeypatch):
    monkeypatch.setattr(locale_module.platform, 'is_windows', False)
    monkeypatch.setattr(locale_module.platform, 'is_mac', False)
    monkeypatch.delenv('LANGUAGE', raising=False)

    fix_locale('af')

    assert locale_module.os.environ['LANGUAGE'] == 'af'


def test_fix_locale_does_nothing_without_a_lang_on_posix(monkeypatch):
    monkeypatch.setattr(locale_module.platform, 'is_windows', False)
    monkeypatch.setattr(locale_module.platform, 'is_mac', False)
    monkeypatch.delenv('LANGUAGE', raising=False)

    fix_locale(None)

    assert 'LANGUAGE' not in locale_module.os.environ


def test_fix_locale_on_windows_sets_every_locale_env_var(monkeypatch):
    monkeypatch.setattr(locale_module.platform, 'is_windows', True)
    putenv_calls = []
    monkeypatch.setattr(
        locale_module, '_putenv', lambda name, value: putenv_calls.append((name, value))
    )
    for name in ('LANG', 'LC_ALL', 'LANGUAGE'):
        monkeypatch.delenv(name, raising=False)

    fix_locale('af')

    assert putenv_calls == [('LANGUAGE', 'af'), ('LANG', 'af'), ('LC_ALL', 'af')]
    assert locale_module.os.environ['LANG'] == 'af'
    assert locale_module.os.environ['LC_ALL'] == 'af'
    assert locale_module.os.environ['LANGUAGE'] == 'af'


def test_fix_locale_on_windows_falls_back_to_getlang_when_no_lang_given(monkeypatch):
    monkeypatch.setattr(locale_module.platform, 'is_windows', True)
    monkeypatch.setattr(locale_module, '_getlang', lambda: 'fr')
    monkeypatch.setattr(locale_module, '_putenv', lambda name, value: None)
    for name in ('LANG', 'LC_ALL', 'LANGUAGE'):
        monkeypatch.delenv(name, raising=False)

    fix_locale(None)

    assert locale_module.os.environ['LANGUAGE'] == 'fr'


@pytest.mark.parametrize(
    'code, posix',
    [
        ('de', 'de'),
        ('de-DE', 'de_DE'),
        ('pt-BR', 'pt_BR'),
        ('es-419', 'es_419'),
        ('zh-Hans', 'zh_CN'),
        ('zh-Hans-CN', 'zh_CN'),
        ('zh-Hant-HK', 'zh_TW'),
        ('sr-Latn', 'sr@latin'),
        ('sr-Cyrl-RS', 'sr_RS'),
        ('ca-ES-valencia', 'ca@valencia'),
    ],
)
def test_macos_to_posix(code, posix):
    assert macos_to_posix(code) == posix


def _mac_without_locale_env(monkeypatch, preferred):
    monkeypatch.setattr(locale_module.platform, 'is_mac', True)
    monkeypatch.setattr(locale_module.platform, 'is_windows', False)
    monkeypatch.setattr(locale_module, 'get_macos_preferred_languages', lambda: preferred)
    for name in ('LANG', 'LC_ALL', 'LC_MESSAGES', 'LANGUAGE'):
        monkeypatch.delenv(name, raising=False)


def test_fix_locale_on_macos_uses_the_preferred_languages(monkeypatch):
    # Started from Finder, an app gets no LANG.
    _mac_without_locale_env(monkeypatch, ['de-DE', 'zh-Hant'])
    probed = []
    monkeypatch.setattr(
        locale_module, '_macos_locale', lambda languages: probed.append(languages) or 'de_DE.UTF-8'
    )

    fix_locale(None)

    # Not the others too: each string missing from German would be Chinese.
    assert os.environ['LANGUAGE'] == 'de_DE'
    assert os.environ['LANG'] == 'de_DE.UTF-8'
    assert probed == [['de_DE']]


def test_fix_locale_on_macos_gives_a_chosen_language_a_locale(monkeypatch):
    # Or libintl, under the C locale, ignores LANGUAGE.
    _mac_without_locale_env(monkeypatch, ['de-DE'])
    monkeypatch.setattr(
        locale_module,
        '_macos_locale',
        lambda languages: 'af_ZA.UTF-8' if languages == ['af'] else None,
    )

    fix_locale('af')

    assert os.environ['LANGUAGE'] == 'af'
    assert os.environ['LANG'] == 'af_ZA.UTF-8'


def test_fix_locale_on_macos_leaves_a_set_locale_alone(monkeypatch):
    _mac_without_locale_env(monkeypatch, ['de-DE'])
    monkeypatch.setenv('LANG', 'fr_FR.UTF-8')

    fix_locale(None)

    assert os.environ['LANG'] == 'fr_FR.UTF-8'
    assert 'LANGUAGE' not in os.environ


def test_fix_locale_on_macos_without_preferred_languages_changes_nothing(monkeypatch):
    _mac_without_locale_env(monkeypatch, [])

    fix_locale(None)

    assert 'LANGUAGE' not in os.environ
    assert 'LANG' not in os.environ


@pytest.mark.skipif(sys.platform != 'darwin', reason='macOS locales')
def test_macos_locale_picks_the_first_language_with_a_locale():
    import locale

    before = locale.setlocale(locale.LC_ALL)

    assert _macos_locale(['xx', 'de']) == 'de_DE.UTF-8'
    # No es_419 locale: the language's own.
    assert _macos_locale(['es_419']) == 'es_ES.UTF-8'
    assert _macos_locale(['xx']) is None
    assert locale.setlocale(locale.LC_ALL) == before


@pytest.mark.skipif(sys.platform != 'darwin', reason='Core Foundation')
def test_a_finder_launch_uses_the_macos_preferred_language(tmp_path):
    # -AppleLanguages stands in for System Settings, in a process with
    # Finder's empty environment.
    import subprocess

    script = (
        "import os; from virtaal.common import pan_app;"
        "from virtaal.support.libi18n.locale import get_macos_preferred_languages;"
        "print(get_macos_preferred_languages(), os.environ.get('LANGUAGE'), os.environ.get('LANG'),"
        " pan_app.ui_language, pan_app.settings.language['targetlang'])"
    )
    root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    )
    result = subprocess.run(
        [sys.executable, '-c', script, '-AppleLanguages', '(de, fr-CA)'],
        env={'HOME': str(tmp_path), 'PYTHONPATH': root},
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.split('\n')[-2] == "['de', 'fr-CA'] de de_DE.UTF-8 de de"


def test_bundled_macos_libintl_finds_the_versioned_file(tmp_path):
    bundle_dir = tmp_path / 'Contents' / 'MacOS'
    bundle_dir.mkdir(parents=True)
    frameworks_dir = tmp_path / 'Contents' / 'Frameworks'
    frameworks_dir.mkdir()
    (frameworks_dir / 'libintl.8.dylib').touch()

    assert _bundled_macos_libintl(str(bundle_dir)) == str(frameworks_dir / 'libintl.8.dylib')


def test_bundled_macos_libintl_returns_none_when_absent(tmp_path):
    bundle_dir = tmp_path / 'Contents' / 'MacOS'
    bundle_dir.mkdir(parents=True)

    assert _bundled_macos_libintl(str(bundle_dir)) is None


def test_bind_libintl_posix_prefers_the_bundled_macos_copy(
    tmp_path, monkeypatch, fresh_library_defaults
):
    # A frozen macOS build vendors its own libintl in Contents/
    # Frameworks/ - a separate loaded image from any system copy
    # (e.g. Homebrew's) that ctypes.util.find_library() would find
    # instead. Regression test: GTK's own translation calls are
    # linked against the bundled copy, so binding the wrong one
    # leaves every .ui string untranslated with no error at all.
    bundle_dir = tmp_path / 'Contents' / 'MacOS'
    bundle_dir.mkdir(parents=True)
    frameworks_dir = tmp_path / 'Contents' / 'Frameworks'
    frameworks_dir.mkdir()
    (frameworks_dir / 'libintl.8.dylib').touch()
    monkeypatch.setattr(locale_module.platform, 'is_mac', True)
    monkeypatch.setattr(locale_module.platform, 'is_frozen', True)
    monkeypatch.setattr(locale_module.platform, 'bundle_dir', str(bundle_dir))
    opened = []
    monkeypatch.setattr(
        ctypes,
        'CDLL',
        lambda name: (
            opened.append(name)
            or SimpleNamespace(
                bindtextdomain=lambda *a: None, bind_textdomain_codeset=lambda *a: None
            )
        ),
    )
    monkeypatch.setattr(ctypes.util, 'find_library', lambda name: '/opt/homebrew/lib/libintl.dylib')

    bind_libintl_posix('/tmp/some/locale/dir')

    assert opened == [str(frameworks_dir / 'libintl.8.dylib')]


def test_bind_libintl_posix_binds_the_domain():
    bind_libintl_posix('/tmp/some/locale/dir')  # must not raise


def test_bind_libintl_posix_swallows_a_missing_library(monkeypatch):
    monkeypatch.setattr(ctypes.util, 'find_library', lambda name: None)
    monkeypatch.setattr(
        ctypes, 'CDLL', lambda name: (_ for _ in ()).throw(OSError('no such library'))
    )

    bind_libintl_posix('/tmp/some/locale/dir')  # must not raise


def test_bind_libintl_posix_swallows_a_missing_symbol(monkeypatch):
    monkeypatch.setattr(ctypes, 'CDLL', lambda name: SimpleNamespace())

    bind_libintl_posix('/tmp/some/locale/dir')  # must not raise


@pytest.fixture(autouse=True)
def _uncached_libintl():
    # Tests replace find_library() and CDLL(), which _posix_libintl() caches
    # (some replace _posix_libintl itself, so hold on to the real one).
    posix_libintl = locale_module._posix_libintl
    posix_libintl.cache_clear()
    yield
    posix_libintl.cache_clear()


def test_posix_libintl_looks_the_library_up_once(monkeypatch):
    monkeypatch.setattr(
        os, 'confstr', lambda name: (_ for _ in ()).throw(ValueError(name)), raising=False
    )
    looked_up = []
    monkeypatch.setattr(
        ctypes.util, 'find_library', lambda name: looked_up.append(name) or 'libintl.so.8'
    )
    monkeypatch.setattr(ctypes, 'CDLL', lambda name: SimpleNamespace(name=name))

    first = locale_module._posix_libintl()
    assert locale_module._posix_libintl() is first
    assert looked_up == ['intl']


@pytest.fixture
def fresh_library_defaults(monkeypatch):
    monkeypatch.setattr(locale_module, '_library_default_dirs', {})


def _fake_libintl(defaults):
    """A libintl stand-in whose bindtextdomain() answers a NULL dirname
    query from `defaults` and records every real binding."""
    bound = {}

    def bindtextdomain(domain, dirname):
        if dirname is None:
            return bound.get(domain, defaults.get(domain))
        bound[domain] = dirname
        return dirname

    return SimpleNamespace(
        bindtextdomain=bindtextdomain, bind_textdomain_codeset=lambda *a: None, bound=bound
    )


def _write_catalog(locale_dir, lang, domain):
    mo_dir = locale_dir / lang / 'LC_MESSAGES'
    mo_dir.mkdir(parents=True, exist_ok=True)
    (mo_dir / (domain + '.mo')).touch()


def test_bind_library_domains_binds_a_domain_with_a_catalog_for_the_language(
    tmp_path, monkeypatch, fresh_library_defaults
):
    _write_catalog(tmp_path, 'af', 'gtk30')
    monkeypatch.setenv('LANGUAGE', 'af')
    libintl = _fake_libintl({b'gtk30': b'/gtk/default', b'glib20': b'/glib/default'})

    locale_module._bind_library_domains(libintl, str(tmp_path))

    assert libintl.bound[b'gtk30'] == str(tmp_path).encode(sys.getfilesystemencoding())
    assert libintl.bound[b'glib20'] == b'/glib/default'


def test_rebind_library_domain_binds_to_virtaals_catalog(
    tmp_path, monkeypatch, fresh_library_defaults
):
    _write_catalog(tmp_path, 'af', 'gtkspell3')
    monkeypatch.setenv('LANGUAGE', 'af')
    libintl = _fake_libintl({b'gtkspell3': b'/gtkspell/default'})
    monkeypatch.setattr(locale_module, '_posix_libintl', lambda: libintl)
    monkeypatch.setattr(locale_module.platform, 'is_windows', False)
    monkeypatch.setattr(locale_module.platform, 'locale_dir', str(tmp_path))

    locale_module.rebind_library_domain(b'gtkspell3')

    assert libintl.bound[b'gtkspell3'] == str(tmp_path).encode(sys.getfilesystemencoding())


def test_rebind_library_domain_does_nothing_on_windows(monkeypatch):
    monkeypatch.setattr(locale_module.platform, 'is_windows', True)
    monkeypatch.setattr(
        locale_module, '_posix_libintl', lambda: pytest.fail('must not load libintl')
    )

    locale_module.rebind_library_domain(b'gtkspell3')


def test_bind_library_domains_restores_the_default_when_switching_away(
    tmp_path, monkeypatch, fresh_library_defaults
):
    # Switching the UI language at runtime to one Virtaal has no gtk30
    # catalog for must give GTK back its own catalogs, not leave it
    # pointed at a directory where it finds nothing.
    _write_catalog(tmp_path, 'af', 'gtk30')
    libintl = _fake_libintl({b'gtk30': b'/gtk/default', b'glib20': b'/glib/default'})
    monkeypatch.setenv('LANGUAGE', 'af')
    locale_module._bind_library_domains(libintl, str(tmp_path))

    monkeypatch.setenv('LANGUAGE', 'de')
    locale_module._bind_library_domains(libintl, str(tmp_path))

    assert libintl.bound[b'gtk30'] == b'/gtk/default'


_FRESH_PROCESS_BIND = """
import ctypes, ctypes.util, os, sys, types
from gi.repository import GLib
import virtaal
# A bare virtaal.common package, skipping its __init__: that imports
# pan_app, whose own startup already imports GTK and has GLib translate
# something - exactly the ordering this test needs to control.
common = types.ModuleType('virtaal.common')
common.__path__ = [os.path.join(os.path.dirname(virtaal.__file__), 'common')]
sys.modules['virtaal.common'] = common
from virtaal.support.libi18n.locale import bind_libintl_posix
bind_libintl_posix(sys.argv[1])
# What the app does next: import GTK and let GLib translate something.
import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk
GLib.format_size(3000)
libname = ctypes.util.find_library('intl')
libintl = ctypes.CDLL(libname) if libname else ctypes.CDLL(None)
libintl.bindtextdomain.restype = ctypes.c_char_p
for domain in (b'gtk30', b'glib20'):
    print(libintl.bindtextdomain(domain, None).decode())
"""


@pytest.mark.skipif(platform.is_windows, reason="bind_libintl_posix() is POSIX-only")
def test_bind_libintl_posix_library_bindings_outlast_gtk_and_glib_first_use(tmp_path):
    # Real libintl, real GTK and GLib: each binds its own domain on
    # first use (GTK at import, GLib lazily on its first translated
    # message), so a binding made too early is silently overwritten.
    # A fresh process, since either may already have happened in this
    # one.
    import subprocess

    _write_catalog(tmp_path, 'af', 'gtk30')
    _write_catalog(tmp_path, 'af', 'glib20')
    repo_root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    )
    env = dict(os.environ, LANGUAGE='af', PYTHONPATH=repo_root)

    result = subprocess.run(
        [sys.executable, '-c', _FRESH_PROCESS_BIND, str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert result.stdout.split() == [str(tmp_path), str(tmp_path)]


@pytest.mark.skipif(not platform.is_windows, reason="_putenv() is Windows-only ctypes plumbing")
def test_putenv_sets_the_real_process_environment_variable():
    # A real WinAPI round trip (not mocked) - this only runs on the
    # test-windows CI job, which is the one place it can mean anything.
    name = 'VIRTAAL_TEST_PUTENV'
    value = 'hello world'

    _putenv(name, value)

    buf = ctypes.create_unicode_buffer(len(value) + 1)
    ctypes.windll.kernel32.GetEnvironmentVariableW(name, buf, len(buf))
    assert buf.value == value


def test_fix_libintl_passes_bytes_not_str_to_bindtextdomain(monkeypatch):
    # Real bug: with no argtypes declared, ctypes marshals a plain str
    # argument as a wide (wchar_t*) string - bindtextdomain is a narrow
    # char* function, so a str "virtaal" arrived there as just "v".
    # The real DLL call (below) doesn't catch this: a wrong domain name
    # still binds *something* without raising.
    #
    # Replaces ctypes.cdll itself (not just its .intl attribute) -
    # monkeypatch.setattr's own bookkeeping reads the current value of
    # whatever it's about to replace, and ctypes.cdll.intl is a real
    # LibraryLoader.__getattr__ property that dlopens on access, which
    # fails outright on a Linux runner with no bare "intl" library to
    # find at all.
    calls = []
    fake_libintl = SimpleNamespace(
        bindtextdomain=lambda domain, dirname: calls.append(('bindtextdomain', domain, dirname)),
        bind_textdomain_codeset=lambda domain, codeset: calls.append(
            ('bind_textdomain_codeset', domain, codeset)
        ),
    )
    monkeypatch.setattr(ctypes, 'cdll', SimpleNamespace(intl=fake_libintl))

    fix_libintl('/fake/bundle')

    expected_dir = os.path.join('/fake/bundle', 'share', 'locale').encode(
        sys.getfilesystemencoding()
    )
    assert calls == [
        ('bindtextdomain', b'virtaal', expected_dir),
        ('bind_textdomain_codeset', b'virtaal', b'UTF-8'),
        ('bindtextdomain', b'gettext-tools', expected_dir),
        ('bind_textdomain_codeset', b'gettext-tools', b'UTF-8'),
    ]


@pytest.mark.skipif(
    not platform.is_windows,
    reason="fix_libintl() is Windows-only, frozen-build-only ctypes plumbing",
)
def test_fix_libintl_binds_the_domain_via_the_real_intl_dll(tmp_path):
    # intl.dll ships in C:\gtk\bin (gvsbuild's own gettext.py build
    # recipe) and that directory is on PATH for the whole CI job - a
    # real, unmocked call here fails loudly if that ever stops being
    # true, rather than silently masking it like bind_libintl_posix's
    # own best-effort try/except does for its POSIX equivalent.
    fix_libintl(str(tmp_path))
