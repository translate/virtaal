#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from virtaal.common import pan_app
from virtaal.common.pan_app import (
    _build_launch_marker,
    _open_frozen_log,
    _read_ini_recovering,
    _trim_log_to_last_launches,
    get_config_dir,
)


def test_build_launch_marker_includes_version(monkeypatch):
    monkeypatch.setattr(pan_app, 'version_string', lambda: '1.0.0-beta1 (5bb637f)')
    marker = _build_launch_marker('2026-09-07 22:00:00')
    assert marker == '=== launch 2026-09-07 22:00:00 | Virtaal 1.0.0-beta1 (5bb637f) ===\n'


def test_open_frozen_log_survives_characters_a_locale_codepage_cant(tmp_path):
    """Real Windows crash: the frozen build's stdout/stderr log used to
    open with no explicit encoding, defaulting to the system locale's
    codepage (e.g. cp1252) - logging.debug() writing a check-failure
    message containing "≠" (U+2260) raised UnicodeEncodeError from
    inside the logging call itself."""
    message = "Different capitalization ≠ expected\n"

    # Confirm this is a real failure mode, not a hypothetical one - the
    # exact codepage the original crash's own traceback named.
    with pytest.raises(UnicodeEncodeError):
        message.encode('cp1252')

    path = str(tmp_path / "test.log")
    f = _open_frozen_log(path)
    try:
        f.write(message)
    finally:
        f.close()

    with open(path, encoding='utf-8') as f:
        assert message in f.read()


def _launch(n):
    return '=== launch 2026-09-%02d 00:00:00 | Virtaal 1.0.0-beta1 (abc%04d) ===\ncontent %d\n' % (
        n,
        n,
        n,
    )


def test_trim_log_to_last_launches_keeps_only_the_tail(tmp_path):
    path = str(tmp_path / "test.log")
    with open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(_launch(n) for n in range(1, 6)))

    _trim_log_to_last_launches(path, keep=2)

    with open(path, encoding='utf-8') as f:
        kept = f.read()
    assert kept == _launch(4) + _launch(5)


def test_trim_log_to_last_launches_leaves_a_short_log_alone(tmp_path):
    path = str(tmp_path / "test.log")
    original = _launch(1) + _launch(2)
    with open(path, 'w', encoding='utf-8') as f:
        f.write(original)

    _trim_log_to_last_launches(path, keep=2)

    with open(path, encoding='utf-8') as f:
        assert f.read() == original


def test_trim_log_to_last_launches_tolerates_a_missing_file(tmp_path):
    _trim_log_to_last_launches(str(tmp_path / "missing.log"), keep=2)  # doesn't raise


def test_the_suite_never_uses_the_real_home():
    # conftest points these at a scratch dir before pan_app is imported (#4082).
    from gi.repository import GLib

    scratch = os.environ['HOME']
    assert os.path.basename(scratch).startswith('virtaal-test-home-')
    for path in (
        pan_app.settings.filename,
        get_config_dir(),
        os.path.expanduser('~'),
        GLib.get_user_config_dir(),
        GLib.get_user_data_dir(),
        pan_app.get_state_dir(),
    ):
        assert os.path.commonpath([path, scratch]) == scratch, path
    # GTK's file chooser doesn't check it (GLib criticals on Windows).
    assert GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DESKTOP)


def test_get_config_dir_tolerates_a_plain_file_at_that_path(tmp_path, monkeypatch):
    # Real crash (#1427): os.makedirs() raised unhandled if the config
    # path already existed as a plain file, not a directory.
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, 'is_mac', False)
    confdir = tmp_path / ".virtaal"
    confdir.write_text("not a directory")
    monkeypatch.setattr(os.path, 'expanduser', lambda p: str(confdir) if p == '~/.virtaal' else p)

    assert get_config_dir() == str(confdir)  # doesn't raise
    assert confdir.is_file()  # left alone, not clobbered


def test_read_ini_recovering_leaves_a_valid_file_alone(tmp_path):
    path = tmp_path / "settings.ini"
    path.write_text("[general]\nlastdir = /tmp\n")

    parser = pan_app.ConfigParser.RawConfigParser()
    backup_path = _read_ini_recovering(parser, str(path))

    assert backup_path is None
    assert parser.get("general", "lastdir") == "/tmp"
    assert path.exists()


def test_read_ini_recovering_reads_a_file_with_a_byte_order_mark(tmp_path):
    # #4340: some Windows editors add one; it was taken for corruption
    # and every setting in the file was replaced.
    path = tmp_path / "settings.ini"
    path.write_bytes(b"\xef\xbb\xbf[general]\nlastdir = /tmp\n")

    parser = pan_app.ConfigParser.RawConfigParser()
    backup_path = _read_ini_recovering(parser, str(path))

    assert backup_path is None
    assert parser.get("general", "lastdir") == "/tmp"


def test_read_ini_recovering_backs_up_a_corrupt_file(tmp_path):
    # Real Windows crash (#3327): a user's virtaal.ini got zero-filled,
    # raising configparser.MissingSectionHeaderError unhandled at
    # startup, before any window could even be drawn.
    path = tmp_path / "settings.ini"
    path.write_bytes(b"\x00" * 200)

    parser = pan_app.ConfigParser.RawConfigParser()
    backup_path = _read_ini_recovering(parser, str(path))

    assert backup_path == str(path) + ".broken"
    assert not path.exists()
    assert Path(backup_path).read_bytes() == b"\x00" * 200
    assert parser.sections() == []


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes")
def test_read_ini_recovering_makes_the_backup_owner_only(tmp_path):
    # A corrupt tm.ini can still hold API keys.
    path = tmp_path / "tm.ini"
    path.write_bytes(b"\x00" * 10)
    path.chmod(0o644)

    backup_path = _read_ini_recovering(pan_app.ConfigParser.RawConfigParser(), str(path))

    assert os.stat(backup_path).st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes and symlinks")
def test_read_ini_recovering_leaves_a_symlinks_target_mode_alone(tmp_path):
    real = tmp_path / "shared.ini"
    real.write_bytes(b"\x00" * 10)
    real.chmod(0o644)
    link = tmp_path / "tm.ini"
    link.symlink_to(real)

    _read_ini_recovering(pan_app.ConfigParser.RawConfigParser(), str(link))

    assert real.stat().st_mode & 0o777 == 0o644


def test_read_ini_recovering_does_not_clobber_an_existing_backup(tmp_path):
    path = tmp_path / "settings.ini"
    path.write_bytes(b"\x00" * 10)
    (tmp_path / "settings.ini.broken").write_text("earlier backup")

    parser = pan_app.ConfigParser.RawConfigParser()
    backup_path = _read_ini_recovering(parser, str(path))

    assert backup_path == str(path) + ".broken.2"


def test_settings_recovers_from_a_corrupt_virtaal_ini(tmp_path):
    path = tmp_path / "virtaal.ini"
    path.write_bytes(b"\x00" * 200)

    settings = pan_app.Settings(str(path))

    assert settings.config_recovery_backup == str(path) + ".broken"
    assert settings.config.sections() == settings.sections  # all empty, none lost


@pytest.mark.parametrize(
    'value', ['ఆంగ్ల', 'en\u202e', 'af za', 'af\x00', 'Engels', 'english', 'EN']
)
def test_settings_replaces_a_language_that_isnt_a_code(tmp_path, value, caplog):
    # #4340: a non-ASCII sourcelang broke every TM request.
    path = tmp_path / "virtaal.ini"
    path.write_text(
        "[language]\nsourcelang = %s\ntargetlang = %s\n" % (value, value), encoding='utf-8'
    )

    settings = pan_app.Settings(str(path))

    assert settings.language['sourcelang'] == 'en'
    assert settings.language['targetlang'] == pan_app.data.simplify_to_common(
        pan_app.get_locale_lang()
    )
    assert "isn't a language code" in caplog.text


@pytest.mark.parametrize('value', ['', '   '])
def test_settings_takes_a_blank_language_as_not_set(tmp_path, value, caplog):
    # #4432: a blank targetlang reached enchant as an empty language code.
    path = tmp_path / "virtaal.ini"
    path.write_text("[language]\nsourcelang = %s\ntargetlang = %s\n" % (value, value))

    settings = pan_app.Settings(str(path))

    assert settings.language['sourcelang'] == 'en'
    assert settings.language['targetlang'] == pan_app.data.simplify_to_common(
        pan_app.get_locale_lang()
    )
    assert "isn't a language code" not in caplog.text


@pytest.mark.parametrize(
    'value', ['af', 'nso', 'sr@latin', 'ca@valencia', 'zh_CN', 'zh_Hant', 'pt-BR']
)
def test_settings_keeps_a_language_code(tmp_path, value):
    path = tmp_path / "virtaal.ini"
    path.write_text("[language]\nsourcelang = %s\n" % value)

    assert pan_app.Settings(str(path)).language['sourcelang'] == value


def test_settings_replaces_a_font_with_a_control_character(tmp_path):
    # #4340: a newline in a font name broke the unit editor.
    path = tmp_path / "virtaal.ini"
    path.write_text("[language]\nsourcefont = Sans\n\tBold 10\ntargetfont = Serif\x07 12\n")

    settings = pan_app.Settings(str(path))

    assert settings.language['sourcefont'] == pan_app.defaultfont
    assert settings.language['targetfont'] == pan_app.defaultfont


def test_save_config_without_a_section_removes_entries_absent_from_the_new_data(tmp_path):
    # #1906: deleting a web look-up entry showed as removed in the UI
    # but stayed in weblookup.ini - each entry is its own section, and
    # a deleted one is simply absent from the dict handed to the next
    # save, not explicitly removed by the caller.
    path = str(tmp_path / 'test.ini')
    pan_app.save_config(
        path, {'Google': {'url': 'http://google.com'}, 'Wikipedia': {'url': 'http://wikipedia.org'}}
    )

    pan_app.save_config(path, {'Google': {'url': 'http://google.com'}})

    assert pan_app.load_config(path) == {'Google': {'url': 'http://google.com'}}


def test_save_config_with_a_section_leaves_other_sections_alone(tmp_path):
    path = str(tmp_path / 'test.ini')
    pan_app.save_config(path, {'name': 'af_ZA'}, section='plugin_a')
    pan_app.save_config(path, {'name': 'de_DE'}, section='plugin_b')

    pan_app.save_config(path, {'name': 'af_ZA_updated'}, section='plugin_a')

    conf = pan_app.load_config(path)
    assert conf['plugin_a'] == {'name': 'af_ZA_updated'}
    assert conf['plugin_b'] == {'name': 'de_DE'}


def test_settings_keeps_the_ignored_update_version(tmp_path):
    # #5061: the version the update bar was closed for survives a restart.
    path = tmp_path / "virtaal.ini"
    path.write_text("", encoding='utf-8')
    settings = pan_app.Settings(str(path))
    assert settings.general['ignored_update_version'] == ''

    settings.general['ignored_update_version'] = '1.1.0-beta1'
    settings.write()

    assert pan_app.Settings(str(path)).general['ignored_update_version'] == '1.1.0-beta1'


def test_settings_disable_the_python_console_by_default(tmp_path):
    path = tmp_path / "virtaal.ini"
    path.write_text("", encoding='utf-8')

    assert pan_app.Settings(str(path)).plugin_state['_python_console'] == 'disabled'


def test_settings_keep_an_enabled_python_console(tmp_path):
    path = tmp_path / "virtaal.ini"
    path.write_text("[plugin_state]\n_python_console = enabled\n", encoding='utf-8')

    assert pan_app.Settings(str(path)).plugin_state['_python_console'] == 'enabled'


def test_save_config_round_trips_non_ascii_values(tmp_path):
    # save_config()'s own file open had no explicit encoding, so it
    # silently used the platform default (cp1252 on Windows) instead
    # of UTF-8 - crashed outright saving a translated (e.g. Arabic)
    # display_name.
    path = str(tmp_path / 'test.ini')
    pan_app.save_config(path, {'google': {'display_name': 'ﺝﻮﺠﻟ'}})

    assert pan_app.load_config(path) == {'google': {'display_name': 'ﺝﻮﺠﻟ'}}


@pytest.mark.parametrize('key', ['en->pt_BR', 'en__zh_CN.tbx', 'sr@Latin', 'af'])
def test_load_config_gives_a_key_back_as_config_key(tmp_path, key):
    path = str(tmp_path / 'test.ini')
    pan_app.save_config(path, {key: 'x'}, section='s')

    assert pan_app.load_config(path, 's') == {pan_app.config_key(key): 'x'}


def test_open_frozen_log_trims_before_appending(tmp_path):
    path = str(tmp_path / "test.log")
    with open(path, 'w', encoding='utf-8') as f:
        f.write(''.join(_launch(n) for n in range(1, 4)))

    f = _open_frozen_log(path)
    try:
        f.write(_launch(4))
    finally:
        f.close()

    with open(path, encoding='utf-8') as f:
        kept = f.read()
    assert kept == _launch(2) + _launch(3) + _launch(4)


# UI language selector (translate/virtaal#1492)


def _library_sources(tmp_path, monkeypatch, upstream=True, lite_text='Lite save'):
    from virtaal.support.libi18n import lite

    upstream_dir = tmp_path / 'upstream'
    if upstream:
        lite.write_mo(
            str(upstream_dir / 'xx' / 'LC_MESSAGES' / 'gtk30.mo'),
            {'': 'Content-Type: text/plain; charset=UTF-8\n', '_Open': 'Upstream open'},
        )
    monkeypatch.setattr(
        lite,
        'library_locale_dir',
        lambda namespace: str(upstream_dir) if namespace == 'Gtk' else None,
    )
    repo_root = tmp_path / 'repo'
    (repo_root / 'po' / 'lite' / 'gtk30').mkdir(parents=True)
    po = repo_root / 'po' / 'lite' / 'gtk30' / 'xx.po'
    po.write_text(
        'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "_Save"\nmsgstr "%s"\n' % lite_text,
        encoding='utf-8',
    )
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    return po


def _library_catalog(localedir):
    import gettext

    return gettext.translation('gtk30', str(localedir), languages=['xx'])


def test_ensure_dev_library_catalogs_merges_upstream_and_lite(tmp_path, monkeypatch):
    _library_sources(tmp_path, monkeypatch)
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_library_catalogs('xx', str(localedir))

    catalog = _library_catalog(localedir)
    assert catalog.gettext('_Open') == 'Upstream open'
    assert catalog.gettext('_Save') == 'Lite save'


def test_ensure_dev_library_catalogs_rebuilds_only_when_a_source_is_newer(tmp_path, monkeypatch):
    from virtaal.support.libi18n import lite

    po = _library_sources(tmp_path, monkeypatch)
    localedir = tmp_path / 'localedir'
    pan_app._ensure_dev_library_catalogs('xx', str(localedir))
    target = localedir / 'xx' / 'LC_MESSAGES' / 'gtk30.mo'
    os.utime(target, (os.path.getmtime(po) + 10,) * 2)
    po.write_text(
        po.read_text(encoding='utf-8').replace('Lite save', 'Newer save'), encoding='utf-8'
    )
    os.utime(po, (os.path.getmtime(target) - 5,) * 2)

    pan_app._ensure_dev_library_catalogs('xx', str(localedir))
    # read_mo(), not gettext.translation(), which caches by path.
    assert lite.read_mo(str(target))['_Save'] == 'Lite save'

    os.utime(po, (os.path.getmtime(target) + 5,) * 2)
    pan_app._ensure_dev_library_catalogs('xx', str(localedir))
    assert lite.read_mo(str(target))['_Save'] == 'Newer save'


def test_ensure_dev_library_catalogs_leaves_nothing_behind_on_a_failed_merge(tmp_path, monkeypatch):
    from virtaal.support.libi18n import lite

    _library_sources(tmp_path, monkeypatch)
    localedir = tmp_path / 'localedir'

    def broken_merge(upstream_mo, lite_po, out_mo):
        Path(out_mo).write_text('partial', encoding='utf-8')
        raise ValueError('broken')

    monkeypatch.setattr(lite, 'merge', broken_merge)
    (localedir / 'xx' / 'LC_MESSAGES').mkdir(parents=True)

    pan_app._ensure_dev_library_catalogs('xx', str(localedir))  # must not raise

    assert os.listdir(localedir / 'xx' / 'LC_MESSAGES') == []


def test_ensure_dev_library_catalogs_builds_gettext_tools_from_lite_alone(tmp_path, monkeypatch):
    # The macOS and Windows builds' libgettextpo comes without catalogs.
    from virtaal.support.libi18n import lite

    monkeypatch.setattr(lite, 'upstream_locale_dir', lambda domain: None)
    repo_root = tmp_path / 'repo'
    (repo_root / 'po' / 'lite' / 'gettext-tools').mkdir(parents=True)
    (repo_root / 'po' / 'lite' / 'gettext-tools' / 'xx.po').write_text(
        'msgid ""\nmsgstr "Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "invalid plural expression"\nmsgstr "Lite plural"\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_library_catalogs('xx', str(localedir))

    import gettext

    catalog = gettext.translation('gettext-tools', str(localedir), languages=['xx'])
    assert catalog.gettext('invalid plural expression') == 'Lite plural'


def test_ensure_dev_library_catalogs_skips_a_library_with_no_catalog_at_all(tmp_path, monkeypatch):
    from virtaal.support.libi18n import lite

    monkeypatch.setattr(lite, 'library_locale_dir', lambda namespace: None)
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_library_catalogs('xx', str(localedir))

    assert not localedir.exists()


def test_ensure_dev_locale_installed_copies_from_the_repo_mo_tree(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    (repo_root / 'mo' / 'xx').mkdir(parents=True)
    (repo_root / 'mo' / 'xx' / 'virtaal.mo').write_bytes(b'fake-mo-content')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_locale_installed('xx', str(localedir))

    installed = localedir / 'xx' / 'LC_MESSAGES' / 'virtaal.mo'
    assert installed.read_bytes() == b'fake-mo-content'


def test_ensure_dev_locale_installed_is_a_noop_when_already_present(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    localedir = tmp_path / 'localedir'
    existing = localedir / 'xx' / 'LC_MESSAGES'
    existing.mkdir(parents=True)
    (existing / 'virtaal.mo').write_bytes(b'already-there')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'unused'))

    pan_app._ensure_dev_locale_installed('xx', str(localedir))

    assert (existing / 'virtaal.mo').read_bytes() == b'already-there'


def _write_po(path, translation):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "Hello"\nmsgstr "%s"\n' % translation,
        encoding='utf-8',
    )


def _installed_hello(localedir):
    import gettext

    with open(localedir / 'xx' / 'LC_MESSAGES' / 'virtaal.mo', 'rb') as f:
        return gettext.GNUTranslations(f).gettext('Hello')


def test_ensure_dev_locale_installed_rebuilds_when_the_po_is_newer(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    po = repo_root / 'po' / 'xx.po'
    _write_po(po, 'Kgotso')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'
    pan_app._ensure_dev_locale_installed('xx', str(localedir))
    target = localedir / 'xx' / 'LC_MESSAGES' / 'virtaal.mo'

    _write_po(po, 'Dumela')
    os.utime(po, (os.path.getmtime(target) - 5,) * 2)
    pan_app._ensure_dev_locale_installed('xx', str(localedir))
    assert _installed_hello(localedir) == 'Kgotso'

    os.utime(po, (os.path.getmtime(target) + 5,) * 2)
    pan_app._ensure_dev_locale_installed('xx', str(localedir))
    assert _installed_hello(localedir) == 'Dumela'


def test_ensure_dev_locale_installed_drops_gettexts_cached_catalog(tmp_path, monkeypatch):
    import gettext

    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    po = repo_root / 'po' / 'xx.po'
    _write_po(po, 'Kgotso')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'
    pan_app._ensure_dev_locale_installed('xx', str(localedir))
    assert gettext.translation('virtaal', str(localedir), ['xx']).gettext('Hello') == 'Kgotso'

    _write_po(po, 'Dumela')
    target = localedir / 'xx' / 'LC_MESSAGES' / 'virtaal.mo'
    os.utime(po, (os.path.getmtime(target) + 5,) * 2)
    pan_app._ensure_dev_locale_installed('xx', str(localedir))

    assert gettext.translation('virtaal', str(localedir), ['xx']).gettext('Hello') == 'Dumela'


def test_ensure_dev_locale_installed_compiles_the_po_over_an_older_repo_mo(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    (repo_root / 'mo' / 'xx').mkdir(parents=True)
    stale_mo = repo_root / 'mo' / 'xx' / 'virtaal.mo'
    stale_mo.write_bytes(b'stale')
    po = repo_root / 'po' / 'xx.po'
    _write_po(po, 'Kgotso')
    os.utime(po, (os.path.getmtime(stale_mo) + 5,) * 2)
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_locale_installed('xx', str(localedir))

    assert _installed_hello(localedir) == 'Kgotso'


def test_ensure_dev_locale_installed_leaves_nothing_behind_on_a_failed_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    (repo_root / 'mo' / 'xx').mkdir(parents=True)
    (repo_root / 'mo' / 'xx' / 'virtaal.mo').write_bytes(b'fake-mo-content')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'

    def broken_copy(src, dst):
        with open(dst, 'wb') as f:
            f.write(b'partial')
        raise OSError('disk full')

    monkeypatch.setattr(pan_app.shutil, 'copyfile', broken_copy)

    with pytest.raises(OSError):
        pan_app._ensure_dev_locale_installed('xx', str(localedir))
    assert os.listdir(localedir / 'xx' / 'LC_MESSAGES') == []


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes")
def test_ensure_dev_locale_installed_keeps_the_umask_permissions(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    _write_po(repo_root / 'po' / 'xx.po', 'Kgotso')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'
    old_umask = os.umask(0o022)
    try:
        pan_app._ensure_dev_locale_installed('xx', str(localedir))
    finally:
        os.umask(old_umask)

    assert os.stat(localedir / 'xx' / 'LC_MESSAGES' / 'virtaal.mo').st_mode & 0o777 == 0o644


@pytest.mark.parametrize('packaging', ['is_frozen', 'is_flatpak'])
def test_ensure_dev_locale_installed_does_nothing_when_packaged(tmp_path, monkeypatch, packaging):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    monkeypatch.setattr(pan_app.platform, 'is_flatpak', False)
    monkeypatch.setattr(pan_app.platform, packaging, True)
    repo_root = tmp_path / 'repo'
    (repo_root / 'mo' / 'xx').mkdir(parents=True)
    (repo_root / 'mo' / 'xx' / 'virtaal.mo').write_bytes(b'fake')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_locale_installed('xx', str(localedir))

    assert not (localedir / 'xx').exists()


def test_ensure_dev_locale_installed_tolerates_a_missing_source(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'nonexistent'))
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_locale_installed('xx', str(localedir))  # should not raise

    assert not (localedir / 'xx').exists()


def test_ensure_dev_locale_installed_compiles_the_po_when_no_mo_was_ever_built(
    tmp_path, monkeypatch
):
    # A checkout that's never run `pip install -e .` (so setup.py's own
    # mo/ compile step never ran) still has po/<lang>.po - translate-
    # toolkit (a hard dependency already) can compile that directly.
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    (repo_root / 'po').mkdir(parents=True)
    (repo_root / 'po' / 'xx.po').write_text(
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        'msgid "Hello"\nmsgstr "Kgotso"\n',
        encoding='utf-8',
    )
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'

    pan_app._ensure_dev_locale_installed('xx', str(localedir))

    import gettext

    with open(localedir / 'xx' / 'LC_MESSAGES' / 'virtaal.mo', 'rb') as f:
        translation = gettext.GNUTranslations(f)
    assert translation.gettext('Hello') == 'Kgotso'


def test_ensure_dev_locale_installed_does_not_poison_the_cache_on_a_failed_compile(
    tmp_path, monkeypatch
):
    # A convertmo() failure (#3926) must not poison the .mo cache.
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    repo_root = tmp_path / 'repo'
    (repo_root / 'po').mkdir(parents=True)
    (repo_root / 'po' / 'xx.po').write_text('bogus', encoding='utf-8')
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    localedir = tmp_path / 'localedir'

    def _broken_convertmo(infile, outfile, template):
        raise ValueError('simulated compile failure')

    monkeypatch.setattr('translate.tools.pocompile.convertmo', _broken_convertmo)

    with pytest.raises(ValueError):
        pan_app._ensure_dev_locale_installed('xx', str(localedir))

    target_dir = localedir / 'xx' / 'LC_MESSAGES'
    assert not (target_dir / 'virtaal.mo').exists()
    assert not target_dir.exists() or list(target_dir.iterdir()) == []


def test_get_available_ui_languages_has_no_system_default_entry_of_its_own(tmp_path, monkeypatch):
    # pan_app.py is in po/POTFILES.skip - a label here would never be
    # translatable. The caller (prefsview.py) adds one instead.
    monkeypatch.setattr(
        pan_app.platform, 'locale_dir', str(tmp_path / 'prefix' / 'share' / 'locale')
    )
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))

    langs = pan_app.get_available_ui_languages()

    assert langs == []


def test_get_available_ui_languages_finds_languages_in_either_location(tmp_path, monkeypatch):
    # A packaged install populates platform.locale_dir; a dev checkout
    # instead has the repo's own flat mo/<code>/virtaal.mo (see
    # _ensure_dev_locale_installed) - both need to be offered.
    locale_dir = tmp_path / 'prefix' / 'share' / 'locale'
    repo = tmp_path / 'repo'
    (locale_dir / 'fr' / 'LC_MESSAGES').mkdir(parents=True)
    (locale_dir / 'fr' / 'LC_MESSAGES' / 'virtaal.mo').write_bytes(b'x')
    (repo / 'mo' / 'af').mkdir(parents=True)
    (repo / 'mo' / 'af' / 'virtaal.mo').write_bytes(b'x')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(locale_dir))
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo))
    monkeypatch.setattr(pan_app, 'ui_language', 'en')

    langs = dict(pan_app.get_available_ui_languages())

    assert langs['fr'] == 'French'
    assert langs['af'] == 'Afrikaans'


def test_get_available_ui_languages_cleans_up_a_semicolon_joined_name(tmp_path, monkeypatch):
    # toolkit's own raw name for 'nso' is the semicolon-joined MARC/ISO
    # 639-2 entry "Pedi; Sepedi; Northern Sotho" - not something to
    # show a user as-is.
    locale_dir = tmp_path / 'prefix' / 'share' / 'locale'
    (locale_dir / 'nso' / 'LC_MESSAGES').mkdir(parents=True)
    (locale_dir / 'nso' / 'LC_MESSAGES' / 'virtaal.mo').write_bytes(b'x')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(locale_dir))
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))
    monkeypatch.setattr(pan_app, 'ui_language', 'en')

    langs = dict(pan_app.get_available_ui_languages())

    assert langs['nso'] == 'Northern Sotho'


def test_get_available_ui_languages_names_languages_in_the_ui_language(tmp_path, monkeypatch):
    locale_dir = tmp_path / 'prefix' / 'share' / 'locale'
    (locale_dir / 'fr' / 'LC_MESSAGES').mkdir(parents=True)
    (locale_dir / 'fr' / 'LC_MESSAGES' / 'virtaal.mo').write_bytes(b'x')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(locale_dir))
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))
    monkeypatch.setattr(pan_app, 'ui_language', 'de')

    langs = dict(pan_app.get_available_ui_languages())

    assert langs['fr'] == 'Französisch'


def test_get_available_ui_languages_falls_back_to_pycountrys_name(tmp_path, monkeypatch):
    # toolkit has no entry for Ganda.
    locale_dir = tmp_path / 'prefix' / 'share' / 'locale'
    (locale_dir / 'lg' / 'LC_MESSAGES').mkdir(parents=True)
    (locale_dir / 'lg' / 'LC_MESSAGES' / 'virtaal.mo').write_bytes(b'x')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(locale_dir))
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))
    monkeypatch.setattr(pan_app, 'ui_language', 'en')

    langs = dict(pan_app.get_available_ui_languages())

    assert langs['lg'] == 'Ganda'


def test_get_available_ui_languages_falls_back_to_the_code_for_an_unknown_language(
    tmp_path, monkeypatch
):
    locale_dir = tmp_path / 'prefix' / 'share' / 'locale'
    (locale_dir / 'zzz' / 'LC_MESSAGES').mkdir(parents=True)
    (locale_dir / 'zzz' / 'LC_MESSAGES' / 'virtaal.mo').write_bytes(b'x')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(locale_dir))
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))

    langs = dict(pan_app.get_available_ui_languages())

    assert langs['zzz'] == 'zzz'


def test_get_available_ui_languages_sorts_ignoring_case_and_accents(
    tmp_path, monkeypatch, c_collation
):
    # Zulu names languages in lowercase: German is "isi-Jalimani".
    names = {
        'af': 'Afrikaans',
        'ca': 'Ças',
        'ceb': 'Cebuano',
        'de': 'isi-Jalimani',
        'xh': 'isiXhosa',
        'zu': 'Zulu',
    }
    locale_dir = tmp_path / 'prefix' / 'share' / 'locale'
    for code in names:
        (locale_dir / code / 'LC_MESSAGES').mkdir(parents=True)
        (locale_dir / code / 'LC_MESSAGES' / 'virtaal.mo').write_bytes(b'x')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(locale_dir))
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))
    monkeypatch.setattr(
        'virtaal.support.translate_compat.tr_lang',
        lambda langcode=None: lambda name, code: names[code],
    )

    langs = [name for code, name in pan_app.get_available_ui_languages()]

    assert langs == ['Afrikaans', 'Ças', 'Cebuano', 'isi-Jalimani', 'isiXhosa', 'Zulu']


def test_get_available_ui_languages_excludes_pseudo_translations(tmp_path, monkeypatch):
    # devsupport/pseudo-translation's own generated locales - a testing
    # aid, not a real language a user would pick in Preferences.
    locale_dir = tmp_path / 'prefix' / 'share' / 'locale'
    for code in ('pseudo', 'pseudo-bidi', 'pseudo-source', 'af'):
        (locale_dir / code / 'LC_MESSAGES').mkdir(parents=True)
        (locale_dir / code / 'LC_MESSAGES' / 'virtaal.mo').write_bytes(b'x')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(locale_dir))
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(tmp_path / 'repo'))

    langs = dict(pan_app.get_available_ui_languages())

    assert set(langs) == {'af'}


# _read_ini_recovering()'s remaining branches #


def test_read_ini_recovering_clears_sections_already_on_the_parser(tmp_path):
    # A parser handed in already populated (e.g. re-reading into one
    # that outlived an earlier successful read) must not keep stale
    # sections once the file underneath it turns out to be corrupt.
    path = tmp_path / "settings.ini"
    path.write_bytes(b"\x00" * 200)
    parser = pan_app.ConfigParser.RawConfigParser()
    parser.add_section('stale')

    _read_ini_recovering(parser, str(path))

    assert parser.sections() == []


def test_read_ini_recovering_tolerates_a_failed_backup_rename(tmp_path, monkeypatch):
    path = tmp_path / "settings.ini"
    path.write_bytes(b"\x00" * 200)
    monkeypatch.setattr(pan_app.os, 'replace', lambda *a: (_ for _ in ()).throw(OSError()))
    parser = pan_app.ConfigParser.RawConfigParser()

    backup_path = _read_ini_recovering(parser, str(path))

    assert backup_path is None
    assert path.exists()  # never actually moved


# get_config_dir()'s Windows branch #


def test_get_config_dir_on_windows(monkeypatch, tmp_path):
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    monkeypatch.setenv('APPDATA', str(tmp_path))

    confdir = get_config_dir()

    assert confdir == os.path.join(str(tmp_path), 'Virtaal')
    assert os.path.isdir(confdir)


def test_get_config_dir_in_flatpak_is_under_xdg_config_home(monkeypatch, tmp_path):
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, 'is_mac', False)
    monkeypatch.setattr(pan_app.platform, 'is_flatpak', True)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))

    confdir = get_config_dir()

    assert confdir == os.path.join(str(tmp_path), 'virtaal')
    assert os.path.isdir(confdir)


# get_state_dir() #


def _on_linux(monkeypatch):
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, 'is_mac', False)
    monkeypatch.setattr(pan_app.platform, 'is_flatpak', False)


def test_get_state_dir_on_linux_is_under_xdg_state_home(monkeypatch, tmp_path):
    _on_linux(monkeypatch)
    monkeypatch.setenv('XDG_STATE_HOME', str(tmp_path))

    assert pan_app.get_state_dir() == os.path.join(str(tmp_path), 'virtaal')
    assert (tmp_path / 'virtaal').is_dir()


@pytest.mark.skipif(os.name == 'nt', reason='POSIX home paths')
def test_get_state_dir_on_linux_defaults_to_local_state(monkeypatch, tmp_path):
    _on_linux(monkeypatch)
    monkeypatch.delenv('XDG_STATE_HOME', raising=False)
    monkeypatch.setenv('HOME', str(tmp_path))

    assert pan_app.get_state_dir() == os.path.join(str(tmp_path), '.local', 'state', 'virtaal')


@pytest.mark.skipif(os.name == 'nt', reason='POSIX home paths')
def test_get_state_dir_on_mac_is_application_support(monkeypatch, tmp_path):
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, 'is_mac', True)
    monkeypatch.setenv('HOME', str(tmp_path))

    assert pan_app.get_state_dir() == os.path.join(
        str(tmp_path), 'Library', 'Application Support', 'Virtaal'
    )


def test_get_state_dir_on_windows_is_local_not_roaming(monkeypatch, tmp_path):
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'Local'))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'Roaming'))

    assert pan_app.get_state_dir() == os.path.join(str(tmp_path), 'Local', 'Virtaal')


@pytest.mark.skipif(os.name == 'nt', reason='POSIX home paths')
def test_get_state_dir_in_an_older_flatpak_is_beside_its_config(monkeypatch, tmp_path):
    _on_linux(monkeypatch)
    monkeypatch.setattr(pan_app.platform, 'is_flatpak', True)
    monkeypatch.delenv('XDG_STATE_HOME', raising=False)
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'app' / 'config'))
    monkeypatch.setenv('HOME', str(tmp_path / 'sandbox-home'))

    assert pan_app.get_state_dir() == os.path.join(
        str(tmp_path), 'app', '.local', 'state', 'virtaal'
    )


# _repo_root() #


def test_repo_root_resolves_to_the_real_checkout_root():
    root = pan_app._repo_root()

    assert os.path.isdir(os.path.join(root, 'virtaal'))
    assert os.path.isfile(os.path.join(root, 'pyproject.toml'))


# name() #


def test_name_tolerates_a_missing_pwd_module(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, 'pwd', None)  # forces `import pwd` to raise ImportError
    monkeypatch.setenv('LOGNAME', 'someone')

    result = pan_app.name()

    assert result == 'someone'  # falls back to plain getpass.getuser()


def test_name_tolerates_a_user_without_a_passwd_entry(monkeypatch):
    # Containers, sudo with another user's environment, some LDAP setups.
    import sys
    import types

    def getpwnam(name):
        raise KeyError('getpwnam(): name not found: ' + name)

    monkeypatch.setitem(sys.modules, 'pwd', types.SimpleNamespace(getpwnam=getpwnam))
    monkeypatch.setenv('LOGNAME', 'nobody-here')

    assert pan_app.name() == 'nobody-here'


def test_name_is_empty_when_the_user_name_is_unknown(monkeypatch):
    import getpass

    def getuser():
        raise OSError('No username set in the environment')

    monkeypatch.setattr(getpass, 'getuser', getuser)

    assert pan_app.name() == ''


# get_locale_lang() #


def test_get_locale_lang_uses_osx_lang_when_locale_is_unset_on_mac(monkeypatch):
    monkeypatch.setattr(pan_app.locale, 'getdefaultlocale', lambda *a: (None, None))
    monkeypatch.setattr(pan_app.platform, 'is_mac', True)
    monkeypatch.setattr(pan_app, 'osx_lang', lambda: 'fr_FR')

    assert pan_app.get_locale_lang() == pan_app.data.simplify_to_common('fr_FR')


def test_osx_lang_returns_the_most_preferred_language(monkeypatch):
    from virtaal.support.libi18n import locale as locale_module

    monkeypatch.setattr(
        locale_module, 'get_macos_preferred_languages', lambda: ['zh-Hant-TW', 'en']
    )

    assert pan_app.osx_lang() == 'zh_TW'


def test_osx_lang_returns_none_without_preferred_languages(monkeypatch):
    from virtaal.support.libi18n import locale as locale_module

    monkeypatch.setattr(locale_module, 'get_macos_preferred_languages', lambda: [])

    assert pan_app.osx_lang() is None


@pytest.mark.parametrize('lang', ['C', 'POSIX', 'C.UTF-8'])
def test_get_locale_lang_treats_the_c_locale_as_unset(monkeypatch, lang):
    # CI runners and containers run with LANG=C.UTF-8; "C" became the
    # default target language, which isn't a language code (#4671).
    monkeypatch.setattr(pan_app.locale, 'getdefaultlocale', lambda *a: (lang, 'UTF-8'))
    monkeypatch.setattr(pan_app.platform, 'is_mac', False)

    assert pan_app.get_locale_lang() == 'en'


def test_get_locale_lang_falls_back_to_en_on_error(monkeypatch, caplog):
    def _raise(*a):
        raise RuntimeError('no locale')

    monkeypatch.setattr(pan_app.locale, 'getdefaultlocale', _raise)

    with caplog.at_level(logging.WARNING):
        result = pan_app.get_locale_lang()

    assert result == 'en'
    assert any('no locale' in r.message for r in caplog.records)


# get_default_font() #


def _desktop_interface_schema():
    from gi.repository import Gio

    source = Gio.SettingsSchemaSource.get_default()
    return source and source.lookup('org.gnome.desktop.interface', True)


def test_get_default_font_uses_the_desktops_monospace_font_on_linux(monkeypatch):
    if not _desktop_interface_schema():
        pytest.skip("needs GNOME's desktop interface settings schema")
    from gi.repository import Gio

    monkeypatch.setattr(pan_app.platform, 'is_mac', False)
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    desktop = Gio.Settings.new('org.gnome.desktop.interface').get_string('monospace-font-name')

    assert pan_app.get_default_font() == desktop


def test_get_default_font_without_the_desktop_schema_uses_gtks_size(monkeypatch):
    from gi.repository import Gio

    monkeypatch.setattr(pan_app.platform, 'is_mac', False)
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(Gio.SettingsSchemaSource, 'get_default', staticmethod(lambda: None))

    font = pan_app.get_default_font()

    assert font.startswith('monospace ')
    assert font.split(' ')[-1].replace('.', '').isdigit()


def test_get_default_font_falls_back_to_gtks_size_when_the_desktop_settings_fail(monkeypatch):
    from gi.repository import Gio

    monkeypatch.setattr(pan_app.platform, 'is_mac', False)
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)

    def broken():
        raise RuntimeError('no settings backend')

    monkeypatch.setattr(Gio.SettingsSchemaSource, 'get_default', staticmethod(broken))

    assert pan_app.get_default_font().startswith('monospace ')


@pytest.mark.parametrize('flag', ['is_mac', 'is_windows'])
def test_get_default_font_ignores_bundled_desktop_settings_on_mac_and_windows(monkeypatch, flag):
    # A bundle's schemas are its build machine's, not the user's.
    from gi.repository import Gio

    monkeypatch.setattr(pan_app.platform, 'is_mac', False)
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, flag, True)

    def never(*args):
        raise AssertionError('read the desktop settings')

    monkeypatch.setattr(Gio.Settings, 'new', staticmethod(never))

    assert pan_app.get_default_font().startswith('monospace ')


# Settings #


def test_settings_reads_every_section_of_virtaal_ini(tmp_path):
    path = tmp_path / 'virtaal.ini'
    path.write_text(
        '[translator]\nname = Ann\n'
        '[general]\nlastdir = /tmp/work\nwindowwidth = 1024\n'
        '[placeable_state]\nxmltagplaceable = disabled\n'
        '[plugin_state]\nautocorrector = enabled\n'
        '[undo]\ndepth = 50\n',
        encoding='utf-8',
    )

    settings = pan_app.Settings(str(path))

    assert settings.translator['name'] == 'Ann'
    assert settings.general['lastdir'] == '/tmp/work'
    # Values come back as text; their users convert them (config_int()).
    assert settings.general['windowwidth'] == '1024'
    assert settings.general['windowheight'] == 544
    assert settings.placeable_state['xmltagplaceable'] == 'disabled'
    assert settings.placeable_state['altattrplaceable'] == 'disabled'
    assert settings.plugin_state['autocorrector'] == 'enabled'
    assert settings.undo['depth'] == '50'


def test_settings_raises_for_a_missing_explicit_filename(tmp_path):
    with pytest.raises(FileNotFoundError):
        pan_app.Settings(str(tmp_path / 'does-not-exist.ini'))


def test_settings_instances_do_not_share_values(tmp_path):
    # #3826: --config must not inherit the default config's values.
    real = tmp_path / 'real.ini'
    real.write_text(
        '[translator]\nname = Real Name\n[language]\nuilang = af\n'
        '[installed_assets]\nautocorrect.af = abc\n'
    )
    isolated = tmp_path / 'isolated.ini'
    isolated.write_text('')

    pan_app.Settings(str(real))
    settings = pan_app.Settings(str(isolated))

    assert settings.translator['name'] != 'Real Name'
    assert settings.language['uilang'] == ''
    assert settings.installed_assets == {}


def test_settings_write_skips_a_config_file_that_is_a_directory(tmp_path, caplog):
    # #4340: quitting raised IsADirectoryError.
    seed = tmp_path / 'seed.ini'
    seed.write_text('')
    settings = pan_app.Settings(str(seed))
    path = tmp_path / 'virtaal.ini'
    path.mkdir()
    settings.filename = str(path)

    settings.write()  # must not raise

    assert path.is_dir()
    assert settings.language['sourcefont'] == pan_app.defaultfont
    assert "can't be saved" in caplog.text


def test_save_config_skips_a_config_file_that_is_a_directory(tmp_path, caplog):
    path = tmp_path / 'tm.ini'
    path.mkdir()

    pan_app.save_config(str(path), {'url': 'x'}, section='remotetm')  # must not raise

    assert path.is_dir()
    assert "can't be saved" in caplog.text


class _FailingParser:
    """Writes one line, then fails like a full disk."""

    def write(self, f):
        f.write('[translator]\n')
        raise OSError(28, 'No space left on device')


def test_write_ini_failing_part_way_keeps_the_old_file(tmp_path, caplog):
    # #4202: the file was emptied before the write, so a failed write lost every setting.
    path = tmp_path / 'virtaal.ini'
    path.write_text('[translator]\nname = Test Translator\n')

    pan_app._write_ini(_FailingParser(), str(path))

    assert path.read_text() == '[translator]\nname = Test Translator\n'
    assert os.listdir(tmp_path) == ['virtaal.ini']  # no temporary file left
    assert "can't be saved" in caplog.text


def test_write_ini_tolerates_a_temporary_file_it_cannot_remove(tmp_path, monkeypatch, caplog):
    path = tmp_path / 'virtaal.ini'
    path.write_text('[translator]\nname = Test Translator\n')

    def refuse(name):
        raise OSError(13, 'Permission denied')

    monkeypatch.setattr(pan_app.os, 'remove', refuse)

    pan_app._write_ini(_FailingParser(), str(path))  # must not raise

    assert path.read_text() == '[translator]\nname = Test Translator\n'
    assert "can't be saved" in caplog.text


def test_settings_survive_a_failed_write(tmp_path, monkeypatch):
    path = tmp_path / 'virtaal.ini'
    path.write_text('')
    settings = pan_app.Settings(str(path))
    settings.translator['name'] = 'Test Translator'
    settings.write()

    monkeypatch.setattr(settings.config, 'write', _FailingParser().write)
    settings.write()

    assert pan_app.Settings(str(path)).translator['name'] == 'Test Translator'


@pytest.mark.skipif(os.name == 'nt' or os.geteuid() == 0, reason="root can write a read-only file")
def test_write_ini_leaves_a_read_only_file_alone(tmp_path, caplog):
    path = tmp_path / 'tm.ini'
    path.write_text('[remotetm]\nurl = old\n')
    path.chmod(0o444)
    try:
        pan_app.save_config(str(path), {'url': 'new'}, section='remotetm')

        assert path.read_text() == '[remotetm]\nurl = old\n'
        assert "can't be saved" in caplog.text
    finally:
        path.chmod(0o644)


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes and symlinks")
def test_write_ini_keeps_the_files_mode_and_a_symlink(tmp_path):
    real = tmp_path / 'dotfiles' / 'tm.ini'
    real.parent.mkdir()
    real.write_text('')
    real.chmod(0o640)
    link = tmp_path / 'tm.ini'
    link.symlink_to(real)

    pan_app.save_config(str(link), {'url': 'new'}, section='remotetm')

    assert link.is_symlink()
    assert pan_app.load_config(str(real), 'remotetm') == {'url': 'new'}
    assert real.stat().st_mode & 0o777 == 0o640


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes")
def test_write_ini_private_makes_an_open_file_owner_only(tmp_path):
    # #4749: an older Virtaal left tm.ini, with its API keys, 0644.
    path = tmp_path / 'tm.ini'
    path.write_text('[google_translate]\nkey = old\n')
    path.chmod(0o644)

    pan_app.save_config(str(path), {'key': 'new'}, section='google_translate', private=True)

    assert pan_app.load_config(str(path), 'google_translate') == {'key': 'new'}
    assert path.stat().st_mode & 0o777 == 0o600


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes")
@pytest.mark.parametrize('mode', [0o600, 0o700])
def test_write_ini_private_never_loosens_a_stricter_mode(tmp_path, mode):
    path = tmp_path / 'tm.ini'
    path.write_text('')
    path.chmod(mode)

    pan_app.save_config(str(path), {'key': 'new'}, section='google_translate', private=True)

    assert pan_app.load_config(str(path), 'google_translate') == {'key': 'new'}
    assert path.stat().st_mode & 0o777 == mode


@pytest.mark.skipif(os.name == 'nt', reason="POSIX file modes")
def test_write_ini_private_creates_an_owner_only_file(tmp_path):
    path = tmp_path / 'tm.ini'

    pan_app.save_config(str(path), {'key': 'new'}, section='google_translate', private=True)

    assert path.stat().st_mode & 0o777 == 0o600


def test_write_ini_private_leaves_the_mode_alone_on_windows(tmp_path, monkeypatch):
    # POSIX modes don't apply on Windows: save as usual, no error.
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    path = tmp_path / 'tm.ini'
    path.write_text('')
    if os.name != 'nt':
        path.chmod(0o644)
    before = path.stat().st_mode & 0o777

    pan_app.save_config(str(path), {'key': 'new'}, section='google_translate', private=True)

    assert pan_app.load_config(str(path), 'google_translate') == {'key': 'new'}
    assert path.stat().st_mode & 0o777 == before


def test_settings_write_creates_the_config_directory_if_missing(tmp_path):
    seed = tmp_path / 'seed.ini'
    seed.write_text('')
    settings = pan_app.Settings(str(seed))
    new_path = tmp_path / 'newdir' / 'virtaal.ini'
    settings.filename = str(new_path)

    settings.write()

    assert new_path.is_file()


# save_config() #


def test_save_config_joins_list_values(tmp_path):
    path = str(tmp_path / 'test.ini')

    pan_app.save_config(path, {'section': {'items': ['a', 'b', 'c']}})

    assert pan_app.load_config(path, 'section')['items'] == 'a,b,c'


# set_ui_language() #


def test_set_ui_language_installs_the_translation_and_updates_the_module_global(monkeypatch):
    installed = []
    fake_translation = SimpleNamespace(install=lambda: installed.append(True))
    monkeypatch.setattr(pan_app.gettext, 'translation', lambda *a, **kw: fake_translation)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)  # skips bind_libintl_posix

    pan_app.set_ui_language('af')

    assert installed == [True]
    assert pan_app.ui_language == 'af'


def test_set_ui_language_sets_has_ui_translation_true_for_a_real_catalog(monkeypatch):
    # cli.py's own RTL-without-translation fix (issue #1806) depends on
    # this flag staying in sync with whatever set_ui_language() just
    # installed, not just the module-level startup install.
    fake_translation = SimpleNamespace(install=lambda: None)
    monkeypatch.setattr(pan_app.gettext, 'translation', lambda *a, **kw: fake_translation)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)  # skips bind_libintl_posix
    monkeypatch.setattr('builtins._', lambda s: s or 'PO header')  # a real catalog is loaded

    pan_app.set_ui_language('af')

    assert pan_app.has_ui_translation is True


def test_set_ui_language_sets_has_ui_translation_false_without_a_real_catalog(monkeypatch):
    fake_translation = SimpleNamespace(install=lambda: None)
    monkeypatch.setattr(pan_app.gettext, 'translation', lambda *a, **kw: fake_translation)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    monkeypatch.setattr('builtins._', lambda s: s)  # NullTranslations-style passthrough

    pan_app.set_ui_language('en')

    assert pan_app.has_ui_translation is False


def test_set_ui_language_binds_libintl_on_non_windows(monkeypatch):
    fake_translation = SimpleNamespace(install=lambda: None)
    monkeypatch.setattr(pan_app.gettext, 'translation', lambda *a, **kw: fake_translation)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, 'locale_dir', '/fake/venv/share/locale')
    bound = []
    monkeypatch.setattr(pan_app, 'bind_libintl_posix', bound.append)

    pan_app.set_ui_language('af')

    assert bound == ['/fake/venv/share/locale']


def test_set_ui_language_uses_platform_locale_dir(monkeypatch):
    # Real bug this guards against: pan_app.py used to compute this
    # itself from sys.prefix directly, which is wrong in a frozen
    # build (see test_platform.py's own coverage of that) - it must go
    # through platform.locale_dir instead, not re-derive it.
    seen_localedirs = []
    fake_translation = SimpleNamespace(install=lambda: None)

    def fake_gettext_translation(domain, localedir, languages, fallback):
        seen_localedirs.append(localedir)
        return fake_translation

    monkeypatch.setattr(pan_app.gettext, 'translation', fake_gettext_translation)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)  # skips bind_libintl_posix
    monkeypatch.setattr(pan_app.platform, 'locale_dir', '/fake/bundle/share/locale')

    pan_app.set_ui_language('af')

    assert seen_localedirs == ['/fake/bundle/share/locale']


def test_set_ui_language_tolerates_an_unsupported_locale(monkeypatch):
    fake_translation = SimpleNamespace(install=lambda: None)
    monkeypatch.setattr(pan_app.gettext, 'translation', lambda *a, **kw: fake_translation)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    monkeypatch.setattr(
        pan_app.locale, 'setlocale', lambda *a: (_ for _ in ()).throw(pan_app.locale.Error())
    )

    pan_app.set_ui_language('xx_XX')  # must not raise

    assert pan_app.ui_language == 'xx_XX'


def test_set_ui_language_aliases_en_to_en_us(monkeypatch):
    seen = {}

    def fake_gettext_translation(domain, localedir, languages, fallback):
        seen['languages'] = languages
        seen['fallback'] = fallback
        return SimpleNamespace(install=lambda: None)

    monkeypatch.setattr(pan_app.gettext, 'translation', fake_gettext_translation)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)

    pan_app.set_ui_language('en')

    assert seen['languages'] == ['en_US']
    # 'en' is this module's canonical "untranslated UI" value elsewhere
    # (see the 'system' and module-level fallbacks) - en_US collapses
    # back to it rather than being reported as a one-off.
    assert pan_app.ui_language == 'en'


def test_set_ui_language_en_us_does_not_raise_without_a_catalog(monkeypatch):
    # #3774: English is Virtaal's own source language and ships no
    # catalog of its own - unlike any other requested language, a
    # missing catalog for it isn't a typo and must not raise.
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    monkeypatch.setattr(pan_app.platform, 'locale_dir', '/nonexistent/locale/dir')

    pan_app.set_ui_language('en_US')  # must not raise OSError

    assert pan_app.ui_language == 'en'


def test_set_ui_language_other_missing_catalogs_still_raise(monkeypatch):
    # Only en/en_US get the "no catalog is fine" treatment - any other
    # requested language with no catalog is still very likely a typo.
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    monkeypatch.setattr(pan_app.platform, 'locale_dir', '/nonexistent/locale/dir')

    with pytest.raises(OSError):
        pan_app.set_ui_language('xx_XX_bogus')


def test_set_ui_language_system_ignores_a_saved_preference(monkeypatch):
    # --lang=system must re-resolve the OS locale even when a uilang
    # preference is already saved/installed.
    installed = []
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: installed.append(a))
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setattr('builtins._', lambda s: s or 'PO header')  # a real catalog is loaded
    monkeypatch.delenv('LANGUAGE', raising=False)
    pan_app.ui_language = 'en'  # simulate an already-installed override

    pan_app.set_ui_language('system')

    assert installed == [('virtaal',)]
    assert pan_app.ui_language == 'fr'


def test_set_ui_language_system_sets_has_ui_translation_true_for_a_real_catalog(monkeypatch):
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setattr('builtins._', lambda s: s or 'PO header')  # a real catalog is loaded
    monkeypatch.delenv('LANGUAGE', raising=False)

    pan_app.set_ui_language('system')

    assert pan_app.has_ui_translation is True


def test_set_ui_language_system_sets_has_ui_translation_false_without_a_real_catalog(monkeypatch):
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fa')
    monkeypatch.setattr('builtins._', lambda s: s)  # NullTranslations-style passthrough
    monkeypatch.delenv('LANGUAGE', raising=False)

    pan_app.set_ui_language('system')

    assert pan_app.has_ui_translation is False


def test_set_ui_language_system_reports_en_without_a_real_catalog(monkeypatch):
    # Matches startup's own `if _(''): ... else: 'en'` guard -
    # a resolved system locale with no real catalog must report 'en',
    # not the untranslated locale code (aboutdialog.py keys RTL layout
    # off ui_language).
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'ar')
    monkeypatch.setattr('builtins._', lambda s: s)  # NullTranslations-style passthrough
    monkeypatch.delenv('LANGUAGE', raising=False)

    pan_app.set_ui_language('system')

    assert pan_app.ui_language == 'en'


def test_set_ui_language_system_self_heals_a_dev_checkout(monkeypatch):
    # The explicit-language branch below self-heals a dev
    # checkout's uncompiled catalog (_ensure_dev_locale_installed) -
    # --lang=system must do the same for its best-guess language, or
    # it silently stays untranslated where --lang=<code> would work.
    seen = []
    monkeypatch.setattr(
        pan_app,
        '_ensure_dev_locale_installed',
        lambda lang, localedir: seen.append((lang, localedir)),
    )
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setattr(pan_app.platform, 'locale_dir', '/fake/venv/share/locale')
    monkeypatch.setattr(
        pan_app, '_ORIGINAL_LOCALE_ENV', {'LANGUAGE': None, 'LANG': None, 'LC_ALL': None}
    )
    for name in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        monkeypatch.setenv(name, 'C')

    pan_app.set_ui_language('system')

    assert seen == [('fr', '/fake/venv/share/locale')]


def test_set_ui_language_system_clears_a_language_env_override(monkeypatch):
    # fix_locale(lang) sets os.environ['LANGUAGE'] unconditionally, even
    # on POSIX - gettext checks LANGUAGE before LC_ALL/LANG, so
    # --lang=system must undo that override or it keeps resolving to
    # the previous explicit language.
    monkeypatch.setattr(
        pan_app, '_ORIGINAL_LOCALE_ENV', {'LANGUAGE': None, 'LANG': None, 'LC_ALL': None}
    )
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setenv('LANGUAGE', 'af')

    pan_app.set_ui_language('system')

    assert 'LANGUAGE' not in os.environ


def test_set_ui_language_system_restores_the_original_locale_env(monkeypatch):
    # Also covers Windows, where fix_locale(lang=None) recomputes LANG/
    # LC_ALL/LANGUAGE via _getlang(), which reads LANG back - a stale
    # LANG left over from an earlier explicit language would otherwise
    # poison that resolution too.
    monkeypatch.setattr(
        pan_app, '_ORIGINAL_LOCALE_ENV', {'LANGUAGE': 'de', 'LANG': 'de', 'LC_ALL': 'de'}
    )
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'de')
    monkeypatch.setenv('LANGUAGE', 'af')
    monkeypatch.setenv('LANG', 'af')
    monkeypatch.setenv('LC_ALL', 'af')

    pan_app.set_ui_language('system')

    assert os.environ['LANGUAGE'] == 'de'
    assert os.environ['LANG'] == 'de'
    assert os.environ['LC_ALL'] == 'de'


def test_set_ui_language_system_uses_platform_locale_dir(monkeypatch):
    # Same bug class as test_set_ui_language_uses_platform_locale_dir:
    # gettext's own default search path misses a venv's installed
    # translations - must go through platform.locale_dir explicitly
    # here too.
    seen_localedirs = []

    def fake_gettext_install(domain, localedir):
        seen_localedirs.append(localedir)

    monkeypatch.setattr(pan_app.gettext, 'install', fake_gettext_install)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)  # skips bind_libintl_posix
    monkeypatch.setattr(pan_app.platform, 'locale_dir', '/fake/venv/share/locale')
    monkeypatch.delenv('LANGUAGE', raising=False)

    pan_app.set_ui_language('system')

    assert seen_localedirs == ['/fake/venv/share/locale']


def test_set_ui_language_system_binds_libintl_on_non_windows(monkeypatch):
    # A previously-bound explicit language (e.g. a saved uilang
    # preference already installed at startup) needs libintl's
    # C-level textdomain re-pointed too, or Gtk.Builder-sourced
    # strings stay in that old language.
    monkeypatch.setattr(pan_app.gettext, 'install', lambda *a, **kw: None)
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, 'locale_dir', '/fake/venv/share/locale')
    bound = []
    monkeypatch.setattr(pan_app, 'bind_libintl_posix', bound.append)
    monkeypatch.delenv('LANGUAGE', raising=False)

    pan_app.set_ui_language('system')

    assert bound == ['/fake/venv/share/locale']


def test_set_ui_language_system_tolerates_an_unsupported_locale(monkeypatch):
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: None)
    monkeypatch.setattr(
        pan_app.locale, 'setlocale', lambda *a: (_ for _ in ()).throw(pan_app.locale.Error())
    )
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.delenv('LANGUAGE', raising=False)

    pan_app.set_ui_language('system')  # must not raise

    # _install_system_ui_language()'s own locale.Error recovery installs
    # an untranslated passthrough _, so this matches the "no real
    # catalog" case: 'en', not the raw locale code.
    assert pan_app.ui_language == 'en'


def test_save_config_keeps_a_percent_sign(tmp_path):
    # Plural expressions in langs.ini, e.g. n%10==1 (#3197).
    path = str(tmp_path / 'langs.ini')
    pan_app.save_config(path, {'uk': {'plural': 'n%10==1 ? 0 : 1'}})

    assert pan_app.load_config(path, 'uk') == {'plural': 'n%10==1 ? 0 : 1'}


# config_int() #


@pytest.mark.parametrize(
    'value, expected',
    [
        ('400', 400),
        ('1', 1),
        ('32767', 32767),
        ('', 450),
        ('1.5', 450),
        ('abc', 450),
        ('True', 450),
        (None, 450),
        ('0', 450),
        ('-3', 450),
        ('99999999999999999999', 450),
    ],
)
def test_config_int_falls_back_to_the_default_outside_its_range(value, expected):
    # #4340: a bad value stopped Virtaal starting or turned a plugin off.
    assert pan_app.config_int(value, 450, 1, 32767, 'width') == expected


def test_config_int_logs_the_value_it_replaced(caplog):
    pan_app.config_int('abc', 5, 0, 1000, 'max_matches')

    assert "Using 5 for max_matches: 'abc'" in caplog.text


def test_config_int_notes_each_setting_it_reset_once():
    # Start-up lists them (#4358).
    pan_app.config_int('abc', 5, 0, 1000, 'max_matches')
    pan_app.config_int('7', 5, 0, 1000, 'min_quality')
    pan_app.config_int('', 5, 0, 1000, 'max_matches')

    assert pan_app.reset_settings == ['max_matches']


def test_settings_note_a_language_code_and_font_they_reset(tmp_path):
    ini = tmp_path / 'virtaal.ini'
    ini.write_text('[language]\ntargetlang = a|b\nsourcefont = Sans\x01 10\ntargetfont =\n')

    pan_app.Settings(str(ini))

    assert pan_app.reset_settings == ['targetlang', 'sourcefont']


def test_settings_from_another_file_forget_the_first_files_resets(tmp_path):
    bad, good = tmp_path / 'bad.ini', tmp_path / 'good.ini'
    bad.write_text('[language]\ntargetlang = a|b\n')
    good.write_text('[language]\ntargetlang = af\n')
    pan_app.Settings(str(bad))

    pan_app.Settings(str(good))

    assert pan_app.reset_settings == []


# install_saved_ui_language() #


@pytest.fixture
def ui_language_globals(monkeypatch):
    monkeypatch.setattr(pan_app, 'ui_language', pan_app.ui_language)
    monkeypatch.setattr(pan_app, 'has_ui_translation', pan_app.has_ui_translation)


def test_install_saved_ui_language_installs_the_saved_language(monkeypatch, ui_language_globals):
    installed = []
    monkeypatch.setitem(pan_app.settings.language, 'uilang', 'af')
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setattr(
        pan_app,
        '_install_explicit_ui_language',
        lambda lang, languages, fallback: installed.append((lang, languages, fallback)),
    )
    monkeypatch.setattr('builtins._', lambda s: s or 'PO header')  # a real catalog is loaded

    pan_app.install_saved_ui_language()

    # The OS language is gettext's fallback for a saved language it lacks.
    assert installed == [('af', ['af', 'fr'], True)]
    assert pan_app.ui_language == 'af'
    assert pan_app.has_ui_translation is True


def test_install_saved_ui_language_uses_the_os_language_without_a_saved_one(
    monkeypatch, ui_language_globals
):
    installed = []
    monkeypatch.setitem(pan_app.settings.language, 'uilang', '')
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')
    monkeypatch.setattr(pan_app, '_install_system_ui_language', lambda: installed.append('system'))
    monkeypatch.setattr('builtins._', lambda s: s or 'PO header')

    pan_app.install_saved_ui_language()

    assert installed == ['system']
    assert pan_app.ui_language == 'fr'


def test_install_saved_ui_language_reports_en_without_a_catalog(monkeypatch, ui_language_globals):
    monkeypatch.setitem(pan_app.settings.language, 'uilang', 'af')
    monkeypatch.setattr(
        pan_app, '_install_explicit_ui_language', lambda lang, languages, fallback: None
    )
    monkeypatch.setattr('builtins._', lambda s: s)  # NullTranslations-style passthrough

    pan_app.install_saved_ui_language()

    assert pan_app.ui_language == 'en'
    assert pan_app.has_ui_translation is False


# _english_language_name() #


def test_english_language_name_without_pycountry_is_none_for_a_code_toolkit_lacks(monkeypatch):
    from virtaal.support import translate_compat

    monkeypatch.setattr(translate_compat, 'pycountry', None)

    assert pan_app._english_language_name('xqz') is None
    assert pan_app._english_language_name('af') == 'Afrikaans'


# _redirect_output_to_logs() #


def test_redirect_output_to_logs_writes_stdout_and_stderr_to_the_config_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(pan_app, 'get_config_dir', lambda: str(tmp_path))
    monkeypatch.setattr(pan_app.sys, 'stdout', pan_app.sys.stdout)
    monkeypatch.setattr(pan_app.sys, 'stderr', pan_app.sys.stderr)

    pan_app._redirect_output_to_logs()
    try:
        pan_app.sys.stdout.write('out line\n')
        pan_app.sys.stderr.write('err line\n')
    finally:
        pan_app.sys.stdout.close()
        pan_app.sys.stderr.close()

    for name, line in (('stdout', 'out line\n'), ('stderr', 'err line\n')):
        log = (tmp_path / f'{name}_virtaal.log').read_text(encoding='utf-8')
        assert pan_app._LAUNCH_MARKER_RE.match(log)
        assert log.endswith(line)


# Language chains: --lang=zu:af, LANGUAGE=ja:fr (#3781) #


def _installed_translation(msgid):
    import builtins

    return builtins._(msgid)


def _write_po(path, msgstr):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        'msgid ""\nmsgstr ""\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'
        f'msgid "Hello"\nmsgstr "{msgstr}"\n',
        encoding='utf-8',
    )


@pytest.fixture
def chain_checkout(tmp_path, monkeypatch, ui_language_globals):
    """A dev checkout in tmp_path: po/<lang>.po for each language given
    to add(), compiled into localedir by the self-heal. Records the
    languages the library-catalog self-heal was asked for."""
    import builtins

    repo_root = tmp_path / 'repo'
    localedir = tmp_path / 'localedir'
    (repo_root / 'po').mkdir(parents=True)
    monkeypatch.setattr(pan_app, '_repo_root', lambda: str(repo_root))
    monkeypatch.setattr(pan_app.platform, 'is_frozen', False)
    monkeypatch.setattr(pan_app.platform, 'is_flatpak', False)
    monkeypatch.setattr(pan_app.platform, 'is_windows', False)
    monkeypatch.setattr(pan_app.platform, 'locale_dir', str(localedir))
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app, 'bind_libintl_posix', lambda localedir: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    library_langs = []
    monkeypatch.setattr(
        pan_app, '_ensure_dev_library_catalogs', lambda lang, localedir: library_langs.append(lang)
    )
    monkeypatch.setattr(builtins, '_', builtins._, raising=False)
    # setenv, not delenv: restores an unset variable too.
    for name in ('LANGUAGE', 'LC_ALL', 'LC_MESSAGES', 'LANG'):
        monkeypatch.setenv(name, 'C')
    return SimpleNamespace(
        add=lambda lang, msgstr=None: _write_po(repo_root / 'po' / f'{lang}.po', msgstr or lang),
        localedir=localedir,
        library_langs=library_langs,
        installed=lambda lang: (localedir / lang / 'LC_MESSAGES' / 'virtaal.mo').is_file(),
    )


@pytest.mark.parametrize(
    'value, expected',
    [
        ('zu:af', ['zu', 'af']),
        ('zu::af:', ['zu', 'af']),
        ('zu:af:zu', ['zu', 'af']),
        (' zu : af ', ['zu', 'af']),
        ('sr@latin:sr', ['sr@latin', 'sr']),
        ('he:en:fr', ['he', 'en_US']),
        ('he:en_US:fr', ['he', 'en_US']),
        ('he:C:fr', ['he', 'en_US']),
        ('zu:system:af', ['zu', 'af']),
        ('zu:not a code:af', ['zu', 'af']),
        (':', []),
    ],
)
def test_parse_ui_language_chain(value, expected):
    assert pan_app.parse_ui_language_chain(value) == expected


def test_parse_ui_language_chain_warns_about_what_it_skips(caplog):
    pan_app.parse_ui_language_chain('zu:system:x!:af')

    assert "'system'" in caplog.text
    assert "'x!'" in caplog.text


def test_set_ui_language_chain_self_heals_every_candidate(chain_checkout):
    chain_checkout.add('fr')
    chain_checkout.add('af')

    pan_app.set_ui_language('ja:fr:af')

    assert chain_checkout.installed('fr')
    assert chain_checkout.installed('af')
    assert chain_checkout.library_langs == ['ja', 'fr', 'af']


def test_set_ui_language_chain_uses_the_first_language_with_a_catalog(chain_checkout):
    chain_checkout.add('fr', 'Bonjour')
    chain_checkout.add('af', 'Hallo')

    pan_app.set_ui_language('ja:fr:af')

    assert _installed_translation('Hello') == 'Bonjour'
    assert pan_app.ui_language == 'fr'
    assert pan_app.has_ui_translation is True
    # GTK's own libintl lookups, and its direction, start there too.
    assert os.environ['LANGUAGE'] == 'fr:af'


def test_set_ui_language_chain_sets_language_to_the_whole_chain(chain_checkout):
    chain_checkout.add('zu')
    chain_checkout.add('af')

    pan_app.set_ui_language('zu:af')

    assert os.environ['LANGUAGE'] == 'zu:af'
    assert pan_app.ui_language == 'zu'


def test_set_ui_language_chain_stops_at_english(chain_checkout):
    chain_checkout.add('fr')

    pan_app.set_ui_language('ja:en:fr')

    assert not chain_checkout.installed('fr')
    assert pan_app.ui_language == 'en'
    assert pan_app.has_ui_translation is False


def test_set_ui_language_chain_leaves_english_out_of_language(chain_checkout):
    chain_checkout.add('he')

    pan_app.set_ui_language('he:en')

    assert pan_app.ui_language == 'he'
    assert os.environ['LANGUAGE'] == 'he'


def test_set_ui_language_chain_with_no_catalog_at_all_raises(chain_checkout):
    with pytest.raises(FileNotFoundError):
        pan_app.set_ui_language('xx:yy')


def test_set_ui_language_chain_of_one_is_a_single_language(monkeypatch):
    switched = []
    monkeypatch.setattr(
        pan_app,
        '_install_explicit_ui_language',
        lambda lang, languages, fallback: switched.append((lang, languages, fallback)),
    )
    monkeypatch.setattr(pan_app, 'ui_language', pan_app.ui_language)
    monkeypatch.setattr(pan_app, 'has_ui_translation', pan_app.has_ui_translation)

    pan_app.set_ui_language('af::af')

    assert switched == [('af', ['af'], False)]


def test_set_ui_language_chain_is_not_saved_as_the_ui_language(chain_checkout, monkeypatch):
    chain_checkout.add('zu')
    chain_checkout.add('af')
    monkeypatch.setitem(pan_app.settings.language, 'uilang', 'de')

    pan_app.set_ui_language('zu:af')

    assert pan_app.settings.language['uilang'] == 'de'


def test_set_ui_language_system_self_heals_the_whole_language_chain(chain_checkout, monkeypatch):
    chain_checkout.add('fr', 'Bonjour')
    monkeypatch.setattr(
        pan_app, '_ORIGINAL_LOCALE_ENV', {'LANGUAGE': 'ja:fr', 'LANG': None, 'LC_ALL': None}
    )
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'ja')

    pan_app.set_ui_language('system')

    assert chain_checkout.installed('fr')
    assert _installed_translation('Hello') == 'Bonjour'
    assert pan_app.ui_language == 'fr'


def test_set_ui_language_system_follows_lc_messages(chain_checkout, monkeypatch):
    # gettext reads LC_MESSAGES before LANG.
    chain_checkout.add('fr', 'Bonjour')
    monkeypatch.setattr(
        pan_app, '_ORIGINAL_LOCALE_ENV', {'LANGUAGE': None, 'LANG': 'en_US.UTF-8', 'LC_ALL': None}
    )
    monkeypatch.setenv('LC_MESSAGES', 'fr_FR.UTF-8')
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'en')

    pan_app.set_ui_language('system')

    assert _installed_translation('Hello') == 'Bonjour'
    assert pan_app.ui_language == 'fr'


def test_set_ui_language_system_self_heals_the_first_language_as_given(chain_checkout, monkeypatch):
    # get_locale_lang() simplifies ca@valencia to ca.
    chain_checkout.add('ca@valencia', 'Hola')
    chain_checkout.add('ca', 'Hola ca')
    monkeypatch.setattr(
        pan_app, '_ORIGINAL_LOCALE_ENV', {'LANGUAGE': 'ca@valencia', 'LANG': None, 'LC_ALL': None}
    )
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'ca')

    pan_app.set_ui_language('system')

    assert _installed_translation('Hello') == 'Hola'
    assert pan_app.ui_language == 'ca@valencia'


def test_install_explicit_ui_language_self_heals_every_fallback(monkeypatch):
    seen = []
    monkeypatch.setattr(
        pan_app, '_ensure_dev_locale_installed', lambda lang, localedir: seen.append(lang)
    )
    monkeypatch.setattr(pan_app, 'fix_locale', lambda lang=None: None)
    monkeypatch.setattr(pan_app.locale, 'setlocale', lambda *a: None)
    monkeypatch.setattr(pan_app.platform, 'is_windows', True)
    monkeypatch.setattr(
        pan_app.gettext, 'translation', lambda *a, **kw: SimpleNamespace(install=lambda: None)
    )

    pan_app._install_explicit_ui_language('af', ['af', 'fr', 'af'], fallback=True)

    assert seen == ['af', 'fr']


def test_install_saved_ui_language_self_heals_and_reports_the_os_fallback(
    chain_checkout, monkeypatch
):
    chain_checkout.add('fr', 'Bonjour')
    monkeypatch.setitem(pan_app.settings.language, 'uilang', 'xx')
    monkeypatch.setattr(pan_app, 'get_locale_lang', lambda: 'fr')

    pan_app.install_saved_ui_language()

    assert chain_checkout.installed('fr')
    assert _installed_translation('Hello') == 'Bonjour'
    assert pan_app.ui_language == 'fr'


def test_set_ui_language_chain_warns_about_languages_without_a_catalog(chain_checkout, caplog):
    chain_checkout.add('af')

    pan_app.set_ui_language('xx:af')

    assert "No translation found for UI language 'xx'" in caplog.text


# ngettext(): plural forms from the catalog behind the installed _().


def test_ngettext_uses_the_installed_catalogs_plural_forms(monkeypatch):
    import builtins
    import gettext

    class Catalog(gettext.NullTranslations):
        def ngettext(self, singular, plural, n):
            return ['een %(count)d', 'baie %(count)d'][n != 1]

    monkeypatch.setattr(builtins, '_', Catalog().gettext, raising=False)

    assert pan_app.ngettext('one %(count)d', 'many %(count)d', 1) == 'een %(count)d'
    assert pan_app.ngettext('one %(count)d', 'many %(count)d', 4) == 'baie %(count)d'


@pytest.mark.parametrize('n, expected', [(1, 'one'), (0, 'many'), (2, 'many')])
def test_ngettext_picks_the_english_form_without_a_catalog(monkeypatch, n, expected):
    import builtins

    monkeypatch.setattr(builtins, '_', lambda s: s, raising=False)

    assert pan_app.ngettext('one', 'many', n) == expected
