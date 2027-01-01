#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import os
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

from virtaal.common.platform import platform
from virtaal.controllers import plugincontroller
from virtaal.controllers.plugincontroller import PluginController
from virtaal.controllers.prefscontroller import PreferencesController
from virtaal.plugins import migration
from virtaal.support import tmdb


def _plugin(tmp_path, poedit_exists=False, lokalize_rc_exists=False):
    plugin = migration.Plugin.__new__(migration.Plugin)
    plugin.internal_name = 'migration'
    plugin.poedit_dir = str(tmp_path / 'poedit')
    plugin.lokalize_rc = (
        str(tmp_path / 'lokalizerc') if not lokalize_rc_exists else str(tmp_path / 'lokalizerc')
    )
    plugin.lokalize_tm_dir = str(tmp_path / 'lokalize_tm')
    plugin.poedit_tm_dir = str(tmp_path / 'poedit_tm')
    return plugin


# _has_anything_to_migrate() / _poedit_config_exists(): the cheap,
# parse-free gate for whether to prompt the user at all.


def test_has_anything_to_migrate_is_false_when_nothing_exists(tmp_path):
    plugin = _plugin(tmp_path)

    assert plugin._has_anything_to_migrate() is False


def test_has_anything_to_migrate_is_true_with_a_poedit_config(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, 'is_mac', False)
    plugin = _plugin(tmp_path)
    (tmp_path / 'poedit').mkdir()
    (tmp_path / 'poedit' / 'config').write_text('')

    assert plugin._has_anything_to_migrate() is True


def test_has_anything_to_migrate_is_true_with_a_lokalize_rc(tmp_path):
    plugin = _plugin(tmp_path)
    (tmp_path / 'lokalizerc').write_text('')

    assert plugin._has_anything_to_migrate() is True


def test_has_anything_to_migrate_is_true_with_a_real_lokalize_tm_database(tmp_path):
    plugin = _plugin(tmp_path)
    (tmp_path / 'lokalize_tm').mkdir()
    (tmp_path / 'lokalize_tm' / 'project.db').write_text('')

    assert plugin._has_anything_to_migrate() is True


def test_has_anything_to_migrate_ignores_sqlite_journal_files(tmp_path):
    plugin = _plugin(tmp_path)
    (tmp_path / 'lokalize_tm').mkdir()
    (tmp_path / 'lokalize_tm' / 'project-journal.db').write_text('')

    assert plugin._has_anything_to_migrate() is False


def test_poedit_config_exists_true_for_the_macos_config_file(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, 'is_mac', True)
    plugin = _plugin(tmp_path)
    (tmp_path / 'poedit').mkdir()
    (tmp_path / 'poedit' / 'net.poedit.Poedit.cfg').write_text('')

    assert plugin._poedit_config_exists() is True


def test_poedit_config_exists_false_without_a_registry_on_windows(tmp_path, monkeypatch):
    # winreg doesn't exist on this (non-Windows) test host regardless
    # of the is_windows override - exercises the "no winreg module"
    # fallback rather than a real registry lookup.
    monkeypatch.setattr(platform, 'is_mac', False)
    monkeypatch.setattr(platform, 'is_windows', True)
    plugin = _plugin(tmp_path)

    assert plugin._poedit_config_exists() is False


# poedit_settings_import(): the headerless-INI parsing trick (Poedit's
# own config file has no [section] header at all).


def _poedit_plugin(tmp_path, content=None, monkeypatch=None):
    if monkeypatch is not None:
        monkeypatch.setattr(platform, 'is_mac', False)
    plugin = _plugin(tmp_path)
    (tmp_path / 'poedit').mkdir()
    if content is not None:
        (tmp_path / 'poedit' / 'config').write_text(content)
    plugin.migrated = []
    return plugin


def test_poedit_settings_import_reads_the_headerless_config_file(tmp_path, monkeypatch):
    monkeypatch.setattr(migration.pan_app.settings, 'general', {})
    monkeypatch.setattr(migration.pan_app.settings, 'translator', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _poedit_plugin(
        tmp_path,
        monkeypatch=monkeypatch,
        content=(
            'last_file_path = /tmp/project\n'
            'translator_name = Jane\n'
            'translator_email = jane@example.com\n'
        ),
    )

    plugin.poedit_settings_import()

    assert migration.pan_app.settings.general['lastdir'] == '/tmp/project'
    assert migration.pan_app.settings.translator['name'] == 'Jane'
    assert migration.pan_app.settings.translator['email'] == 'jane@example.com'
    assert plugin.migrated == ['Poedit settings']


def test_poedit_settings_import_reads_the_macos_config_file(tmp_path, monkeypatch):
    settings = _settings(monkeypatch)
    plugin = _poedit_plugin(tmp_path)
    monkeypatch.setattr(platform, 'is_mac', True)
    (tmp_path / 'poedit' / 'net.poedit.Poedit.cfg').write_text('translator_name = Jane\n')

    plugin.poedit_settings_import()

    assert settings.translator == {'name': 'Jane'}


def test_poedit_settings_import_does_nothing_without_a_config_file_or_registry(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(platform, 'is_windows', False)
    plugin = _poedit_plugin(tmp_path, monkeypatch=monkeypatch)

    plugin.poedit_settings_import()  # must not raise

    assert plugin.migrated == []


def test_poedit_settings_import_records_nothing_when_the_file_has_no_useful_keys(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        migration.pan_app.settings,
        'write',
        lambda: (_ for _ in ()).throw(AssertionError('should not write with nothing to save')),
    )
    plugin = _poedit_plugin(tmp_path, monkeypatch=monkeypatch, content='unrelated_key = value\n')

    plugin.poedit_settings_import()

    assert plugin.migrated == []


def test_poedit_settings_import_keeps_a_percent_in_a_value(tmp_path, monkeypatch):
    # #4887: an interpolating parser raised on the %.
    monkeypatch.setattr(migration.pan_app.settings, 'general', {})
    monkeypatch.setattr(migration.pan_app.settings, 'translator', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _poedit_plugin(
        tmp_path, monkeypatch=monkeypatch, content='translator_name = Jane 100%\n'
    )

    plugin.poedit_settings_import()

    assert migration.pan_app.settings.translator == {'name': 'Jane 100%'}
    assert plugin.migrated == ['Poedit settings']


@pytest.mark.parametrize('content', [b'translator_name = \xff\n', b'a = 1\na = 2\n'])
def test_poedit_settings_import_migrates_nothing_from_an_unreadable_file(
    tmp_path, monkeypatch, content, caplog
):
    monkeypatch.setattr(migration.pan_app.settings, 'translator', {})
    plugin = _poedit_plugin(tmp_path, monkeypatch=monkeypatch)
    (tmp_path / 'poedit' / 'config').write_bytes(content)

    plugin.poedit_settings_import()

    assert migration.pan_app.settings.translator == {}
    assert plugin.migrated == []
    assert "Can't read Poedit's settings" in caplog.text


# lokalize_settings_import()


def test_lokalize_settings_import_reads_identity_and_last_project_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(migration.pan_app.settings, 'general', {})
    monkeypatch.setattr(migration.pan_app.settings, 'translator', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin(tmp_path)
    plugin.migrated = []
    (tmp_path / 'lokalizerc').write_text(
        '[Identity]\n'
        'AuthorName=Jane\n'
        'AuthorEmail=jane@example.com\n'
        'DefaultMailingList=team@example.com\n'
        '[State]\n'
        'Project=/home/jane/projects/foo/foo.lokalize\n'
    )

    plugin.lokalize_settings_import()

    assert migration.pan_app.settings.translator['name'] == 'Jane'
    assert migration.pan_app.settings.translator['email'] == 'jane@example.com'
    assert migration.pan_app.settings.translator['team'] == 'team@example.com'
    assert migration.pan_app.settings.general['lastdir'] == '/home/jane/projects/foo'
    assert plugin.migrated == ['Lokalize settings']


def _lokalize_settings(tmp_path, monkeypatch, rc):
    monkeypatch.setattr(migration.pan_app.settings, 'general', {})
    monkeypatch.setattr(migration.pan_app.settings, 'translator', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin(tmp_path)
    plugin.migrated = []
    (tmp_path / 'lokalizerc').write_bytes(rc)
    plugin.lokalize_settings_import()
    return plugin


def test_lokalize_settings_import_keeps_a_percent_in_a_value(tmp_path, monkeypatch):
    # #4887: an interpolating parser raised on the %.
    plugin = _lokalize_settings(
        tmp_path,
        monkeypatch,
        b'[Identity]\nAuthorName=Jane 100%\n[State]\nProject=/home/jane/50%/foo.lokalize\n',
    )

    assert migration.pan_app.settings.translator == {'name': 'Jane 100%'}
    assert migration.pan_app.settings.general == {'lastdir': '/home/jane/50%'}
    assert plugin.migrated == ['Lokalize settings']


@pytest.mark.parametrize(
    'rc',
    [
        b'[Identity]\nAuthorName=Jane\n',
        b'[State]\nProject=/home/jane/foo/foo.lokalize\n[Identity]\nAuthorName=Jane\n',
    ],
)
def test_lokalize_settings_import_takes_what_is_there(tmp_path, monkeypatch, rc):
    plugin = _lokalize_settings(tmp_path, monkeypatch, rc)

    assert migration.pan_app.settings.translator == {'name': 'Jane'}
    assert plugin.migrated == ['Lokalize settings']


@pytest.mark.parametrize(
    ('rc', 'unreadable'),
    [
        (b'', False),
        (b'[General]\nFoo=bar\n', False),
        (b'[Identity]\nAuthorName=\n', False),
        (b'no section header\n', True),
        (b'[Identity]\nAuthorName=\xff\n', True),
    ],
)
def test_lokalize_settings_import_migrates_nothing_from_an_unusable_rc(
    tmp_path, monkeypatch, caplog, rc, unreadable
):
    with caplog.at_level(logging.WARNING):
        plugin = _lokalize_settings(tmp_path, monkeypatch, rc)

    assert migration.pan_app.settings.translator == {}
    assert migration.pan_app.settings.general == {}
    assert plugin.migrated == []
    warned = ["Can't read Lokalize's settings" in r.getMessage() for r in caplog.records]
    assert any(warned) == unreadable


def test_lokalize_settings_import_does_nothing_without_an_rc_file(tmp_path):
    plugin = _plugin(tmp_path)
    plugin.migrated = []

    plugin.lokalize_settings_import()  # must not raise

    assert plugin.migrated == []


# _init_plugin(): the overall migrate-or-stay-silent orchestration.


def _plugin_for_init(tmp_path, has_anything, accepts=True):
    plugin = _plugin(tmp_path)
    plugin.config = {'tmdb': str(tmp_path / 'tm.db')}
    plugin._has_anything_to_migrate = lambda: has_anything
    plugin._poedit_tm_exists = lambda: False
    prompted = []
    shown = []
    plugin.main_controller = SimpleNamespace(
        show_prompt=lambda title, message: prompted.append((title, message)) or accepts,
        show_info=lambda title, message: shown.append((title, message)),
    )
    plugin._prompted = prompted
    plugin._shown = shown
    return plugin


def test_init_plugin_disables_itself_silently_with_nothing_to_migrate(tmp_path, monkeypatch):
    disabled = {}
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', disabled)
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin_for_init(tmp_path, has_anything=False)

    plugin._init_plugin()

    assert plugin._prompted == []
    assert disabled['migration'] == 'disabled'


def test_init_plugin_disables_without_migrating_when_the_user_declines(tmp_path, monkeypatch):
    disabled = {}
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', disabled)
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin_for_init(tmp_path, has_anything=True, accepts=False)
    plugin.poedit_settings_import = lambda: (_ for _ in ()).throw(
        AssertionError('should not migrate')
    )

    plugin._init_plugin()

    assert len(plugin._prompted) == 1
    assert plugin._shown == []
    assert disabled['migration'] == 'disabled'


def test_init_plugin_disables_itself_even_when_an_import_fails(tmp_path, monkeypatch):
    # #4887: otherwise the prompt comes back at every start.
    disabled = {}
    events = []
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', disabled)
    monkeypatch.setattr(
        migration.pan_app.settings, 'write', lambda: events.append(('write', dict(disabled)))
    )
    plugin = _plugin_for_init(tmp_path, has_anything=True, accepts=True)
    plugin.poedit_settings_import = lambda: None

    def fail():
        events.append(('raise', None))
        raise RuntimeError('unexpected')

    plugin.lokalize_settings_import = fail

    with pytest.raises(RuntimeError):
        plugin._init_plugin()

    # Saved, not just set: the next start reads it from the file.
    assert events[-2:] == [('raise', None), ('write', {'migration': 'disabled'})]


def test_init_plugin_shows_a_summary_of_what_was_migrated(tmp_path, monkeypatch):
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin_for_init(tmp_path, has_anything=True, accepts=True)
    plugin.poedit_settings_import = lambda: plugin.migrated.append('Poedit settings')
    plugin.lokalize_settings_import = lambda: None
    plugin._start_tm_import = lambda: []

    plugin._init_plugin()

    assert len(plugin._shown) == 1
    title, message = plugin._shown[0]
    assert title == 'Migration completed'
    assert 'Poedit settings' in message


def test_init_plugin_shows_nothing_migrated_when_all_imports_find_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin_for_init(tmp_path, has_anything=True, accepts=True)
    plugin.poedit_settings_import = lambda: None
    plugin.lokalize_settings_import = lambda: None
    plugin._start_tm_import = lambda: []

    plugin._init_plugin()

    assert plugin._shown == [
        ('Nothing migrated', 'Virtaal was not able to migrate any settings or data')
    ]


# Poedit's translation memory: a Lucene index Virtaal can't read, so the
# summary says how to export it as TMX instead.


def test_has_anything_to_migrate_with_a_poedit_tm(tmp_path):
    plugin = _plugin(tmp_path)
    os.makedirs(plugin.poedit_tm_dir)
    assert plugin._has_anything_to_migrate() is False

    open(os.path.join(plugin.poedit_tm_dir, 'segments.gen'), 'w').close()

    assert plugin._has_anything_to_migrate() is True


def test_init_plugin_says_which_translation_memories_it_imports(tmp_path, monkeypatch):
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin_for_init(tmp_path, has_anything=True, accepts=True)
    plugin.poedit_settings_import = lambda: None
    plugin.lokalize_settings_import = lambda: None
    plugin._start_tm_import = lambda: ["Poedit's Translation Memory"]

    plugin._init_plugin()

    assert plugin._shown == [
        (
            'Importing translation memories',
            "Importing these translation memories. Virtaal tells you when it's done:"
            "\n\n • Poedit's Translation Memory",
        )
    ]


def test_init_plugin_lists_the_imports_after_the_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    plugin = _plugin_for_init(tmp_path, has_anything=True, accepts=True)
    plugin.poedit_settings_import = lambda: plugin.migrated.append('Poedit settings')
    plugin.lokalize_settings_import = lambda: None
    plugin._start_tm_import = lambda: ["Lokalize's Translation Memory: kde.db"]

    plugin._init_plugin()

    ((title, message),) = plugin._shown
    assert title == 'Migration completed'
    assert message.endswith(
        " • Poedit settings\n\nImporting these translation memories. Virtaal tells you "
        "when it's done:\n\n • Lokalize's Translation Memory: kde.db"
    )


@pytest.mark.parametrize(
    'is_mac, is_windows, expected',
    [
        (True, False, ('home', 'Library', 'Application Support', 'Poedit')),
        (False, True, ('appdata', 'Poedit')),
        (False, False, ('xdg', 'poedit')),
    ],
)
def test_init_plugin_looks_for_the_poedit_tm_where_poedit_keeps_it(
    tmp_path, monkeypatch, is_mac, is_windows, expected
):
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    monkeypatch.setattr(migration.platform, 'is_mac', is_mac)
    monkeypatch.setattr(migration.platform, 'is_windows', is_windows)
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.setenv('USERPROFILE', str(tmp_path / 'home'))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'appdata'))
    monkeypatch.setenv('XDG_DATA_HOME', str(tmp_path / 'xdg'))
    plugin = _plugin_for_init(tmp_path, has_anything=False)

    plugin._init_plugin()

    assert plugin.poedit_tm_dir == os.path.join(str(tmp_path), *expected, 'TranslationMemory')


# Poedit's translation memory read with virtaal.support.poedittm, from
# the samples Poedit itself wrote.

POEDIT_SAMPLES = os.path.join(
    os.path.dirname(__file__), '..', '..', 'devsupport', 'testfiles', 'poedit-tm'
)


@pytest.fixture
def local_tm(tmp_path):
    path = str(tmp_path / 'tm.db')
    yield tmdb.TMDB(path)
    for connection, _cursor in tmdb.TMDB._tm_dbs.pop(path, {}).values():
        connection.close()


def _targets(db, source, target_lang='af'):
    """The translations of exactly C{source}, without fuzzy matches."""
    matches = db.translate_unit(source, 'en', target_lang)
    return sorted(m['target'] for m in matches if m['source'] == source)


def _start_with_poedit_tm(tmp_path, monkeypatch, sample):
    home, _settings, main_controller, _shown = _start(tmp_path, monkeypatch, accepts=True)
    shutil.copytree(
        os.path.join(POEDIT_SAMPLES, *sample),
        str(home / '.local' / 'share' / 'poedit' / 'TranslationMemory'),
    )
    shown = []
    main_controller.show_info = lambda title, message: shown.append((title, message))
    return main_controller, shown


def _tm_import(monkeypatch):
    """Returns finish(), which waits for the import the Migration
    Assistant started and checks it, as the main loop does."""
    checks = []
    monkeypatch.setattr(
        migration.GLib,
        'timeout_add',
        lambda _delay, check, process: checks.append((check, process)) or 1,
    )

    def finish():
        ((check, process),) = checks
        process.wait(timeout=120)
        assert check(process) is False

    return finish


def test_starting_imports_poedits_translation_memory_meanwhile(tmp_path, monkeypatch, local_tm):
    main_controller, shown = _start_with_poedit_tm(tmp_path, monkeypatch, ('poedit-3.4', 'merged'))
    finish = _tm_import(monkeypatch)

    migration.Plugin('migration', main_controller)

    ((title, message),) = shown
    assert title == 'Importing translation memories'
    assert message.endswith(" • Poedit's Translation Memory")
    assert main_controller.view.notices == []
    finish()
    assert main_controller.view.notices == ['Added 50 translations to the translation memory.']
    assert main_controller.view.errors == []
    assert _targets(local_tm, 'Rename the folder') == ['Herbenoem die vouer', 'Hernoem die vouer']


@pytest.fixture
def local_tm_server(tmp_path):
    """The port of a TM server on the tm.db the Migration Assistant fills."""
    from virtaal.support import test_tmserver

    _app, port = test_tmserver._start_server(tmp_path / 'tm.db')
    yield port
    while test_tmserver._servers:
        test_tmserver._servers.pop().stop()


def _looking_up_model(port, monkeypatch):
    """The Local TM model, asking the server at C{port}; returns it and
    answer(), which sends what it asked and returns the suggestions found."""
    from virtaal.plugins.tm.models import test_localtm
    from virtaal.support import test_tmserver, tmclient

    model = test_localtm._pushing_model()
    model.cache = {}
    model.checker = None
    model.tmclient = tmclient.TMClient('http://127.0.0.1:%d' % port, test_tmserver.TOKEN)
    requests = []
    monkeypatch.setattr(model.tmclient, 'add', lambda request: requests.append(request) or True)
    found = []
    model.connect(
        'match-found',
        lambda _model, source, matches: found.append(
            (source, sorted(m['target'] for m in matches))
        ),
    )

    def answer():
        while requests:
            request = requests.pop(0)
            request.curl.perform()
            request.handle_result()
        answered = list(found)
        found.clear()
        return answered

    return model, answer


def test_starting_shows_suggestions_the_tm_looked_up_before_the_import(
    tmp_path, monkeypatch, local_tm_server
):
    # Virtaal opens its file before the plug-ins start, so while the
    # Migration Assistant asks, the TM looks the first unit up and
    # preloads the next one in the still empty local TM.
    from virtaal.plugins.tm.tmcontroller import TMController

    main_controller, _shown = _start_with_poedit_tm(tmp_path, monkeypatch, ('poedit-3.4', 'merged'))
    model, answer = _looking_up_model(local_tm_server, monkeypatch)
    model.query(None, SimpleNamespace(source='Close'))
    model.prefetch(SimpleNamespace(source='Rename the folder'))
    assert answer() == []
    tm = TMController.__new__(TMController)
    tm.plugin_controller = SimpleNamespace(plugins={'localtm': model})
    tm.matches = []
    tm.view = SimpleNamespace(clear=lambda: None)
    tm.storecursor = None
    main_controller.plugin_controller.plugins['tm'] = SimpleNamespace(controller=tm)
    finish = _tm_import(monkeypatch)

    migration.Plugin('migration', main_controller)
    finish()

    model.query(None, SimpleNamespace(source='Close'))
    model.query(None, SimpleNamespace(source='Rename the folder'))
    assert answer() == [
        ('Close', ['Naby', 'Sluit']),
        ('Rename the folder', ['Herbenoem die vouer', 'Hernoem die vouer']),
    ]


def test_starting_leaves_the_tm_alone_when_nothing_was_added(tmp_path, monkeypatch):
    main_controller, _shown = _start_with_poedit_tm(
        tmp_path, monkeypatch, ('poedit-3.4', 'af-saved')
    )
    main_controller.plugin_controller.plugins['tm'] = SimpleNamespace(
        controller=SimpleNamespace(local_tm_changed=lambda: pytest.fail('told the TM'))
    )
    finish = _tm_import(monkeypatch)

    migration.Plugin('migration', main_controller)
    finish()

    assert main_controller.view.notices == ['Added 0 translations to the translation memory.']


def test_starting_explains_the_export_when_poedits_tm_is_unreadable(tmp_path, monkeypatch):
    main_controller, _shown = _start_with_poedit_tm(tmp_path, monkeypatch, ('poedit-3.4', 'merged'))
    tm_dir = tmp_path / 'home' / '.local' / 'share' / 'poedit' / 'TranslationMemory'
    for segments in tm_dir.glob('segments_*'):
        segments.write_bytes(b'\xff\xff\xff\xf5' + segments.read_bytes()[4:])
    finish = _tm_import(monkeypatch)

    migration.Plugin('migration', main_controller)
    finish()

    assert main_controller.view.notices == [migration.Plugin.poedit_tm_hint()]
    assert main_controller.view.errors == []


def _report(monkeypatch, tmp_path, returncode, output):
    """The plug-in and a finished import that printed C{output}."""
    plugin = _plugin(tmp_path)
    plugin.main_controller = SimpleNamespace(
        view=_View(), plugin_controller=SimpleNamespace(plugins={})
    )
    process = subprocess.Popen(
        [
            sys.executable,
            '-c',
            'import sys; sys.stdout.write(sys.argv[1]); sys.exit(int(sys.argv[2]))',
            output,
            str(returncode),
        ],
        stdout=subprocess.PIPE,
    )
    process.sources = ['/lokalize/kde.db', '/poedit/TranslationMemory']
    process.wait(timeout=60)
    return plugin, process


def test_an_import_that_failed_names_what_it_could_not_import(tmp_path, monkeypatch):
    report = '{"added": 3, "imported": ["/poedit/TranslationMemory"], "failed": ["/lokalize/kde.db"], "poedit_unreadable": false}'
    plugin, process = _report(monkeypatch, tmp_path, 0, report)

    assert plugin._check_tm_import(process) is False

    assert plugin.main_controller.view.notices == [
        'Added 3 translations to the translation memory.'
    ]
    assert plugin.main_controller.view.errors == [
        "Couldn't import 'kde.db' into the translation memory."
    ]


def test_an_import_that_stopped_names_every_translation_memory(tmp_path, monkeypatch, caplog):
    plugin, process = _report(monkeypatch, tmp_path, 1, '')

    plugin._tm_imported(process)

    assert plugin.main_controller.view.notices == []
    assert plugin.main_controller.view.errors == [
        "Couldn't import 'kde.db' into the translation memory.\n"
        "Couldn't import 'TranslationMemory' into the translation memory."
    ]
    assert 'stopped (exit status 1)' in caplog.text


def test_a_running_import_is_checked_again(tmp_path):
    plugin = _plugin(tmp_path)
    process = SimpleNamespace(poll=lambda: None)

    assert plugin._check_tm_import(process) is True


def test_an_import_that_cannot_start_is_left_out_of_the_summary(tmp_path, monkeypatch, caplog):
    plugin = _plugin(tmp_path)
    plugin.config = {'tmdb': str(tmp_path / 'tm.db')}
    plugin.main_controller = SimpleNamespace(
        lang_controller=SimpleNamespace(target_lang=SimpleNamespace(code='af'))
    )
    (tmp_path / 'lokalize_tm').mkdir()
    (tmp_path / 'lokalize_tm' / 'kde.db').write_text('')
    monkeypatch.setattr(
        migration.helperprocess, 'command', lambda module: [str(tmp_path / 'missing')]
    )

    assert plugin._start_tm_import() == []
    assert "Can't import the translation memories of other tools" in caplog.text


# The Windows registry: Poedit keeps its settings there when there's no
# config file.


class _FakeWinreg:
    """The calls migration makes on winreg, over a dict of keys, each a
    list of (name, data) values."""

    HKEY_CURRENT_USER = 'HKCU'
    REG_SZ = 1

    def __init__(self, keys):
        self.keys = keys

    def OpenKey(self, root, sub_key):
        sub_key = sub_key.rstrip('\\')
        if (root, sub_key) not in self.keys:
            raise FileNotFoundError(2, 'The system cannot find the file specified')
        return (root, sub_key)

    def QueryValueEx(self, key, name):
        for value_name, data in self.keys[key]:
            if value_name == name:
                return data, self.REG_SZ
        raise FileNotFoundError(2, 'The system cannot find the file specified')


POEDIT_KEY = ('HKCU', r'Software\Vaclav Slavik\Poedit')


def _registry(monkeypatch, keys):
    monkeypatch.setattr(platform, 'is_windows', True)
    monkeypatch.setitem(sys.modules, 'winreg', _FakeWinreg(keys))


def test_poedit_config_exists_true_with_poedit_in_the_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, 'is_mac', False)
    _registry(monkeypatch, {POEDIT_KEY: []})

    assert _plugin(tmp_path)._poedit_config_exists() is True


def test_poedit_config_exists_false_without_poedit_in_the_registry(tmp_path, monkeypatch):
    monkeypatch.setattr(platform, 'is_mac', False)
    _registry(monkeypatch, {})

    assert _plugin(tmp_path)._poedit_config_exists() is False


def _settings(monkeypatch):
    monkeypatch.setattr(migration.pan_app.settings, 'general', {})
    monkeypatch.setattr(migration.pan_app.settings, 'translator', {})
    monkeypatch.setattr(migration.pan_app.settings, 'write', lambda: None)
    return migration.pan_app.settings


def test_poedit_settings_import_reads_the_registry(tmp_path, monkeypatch):
    settings = _settings(monkeypatch)
    _registry(
        monkeypatch,
        {
            POEDIT_KEY: [
                ('last_file_path', r'C:\Projects'),
                ('translator_name', 'Jane'),
                ('translator_email', 'jane@example.com'),
            ]
        },
    )
    plugin = _poedit_plugin(tmp_path, monkeypatch=monkeypatch)

    plugin.poedit_settings_import()

    assert settings.general == {'lastdir': r'C:\Projects'}
    assert settings.translator == {'name': 'Jane', 'email': 'jane@example.com'}
    assert plugin.migrated == ['Poedit settings']


def test_poedit_settings_import_leaves_out_a_setting_missing_from_the_registry(
    tmp_path, monkeypatch
):
    settings = _settings(monkeypatch)
    _registry(
        monkeypatch,
        {
            POEDIT_KEY: [
                ('translator_name', 'Jane'),
                ('last_file_path', r'C:\Projects'),
            ]
        },
    )
    plugin = _poedit_plugin(tmp_path, monkeypatch=monkeypatch)

    plugin.poedit_settings_import()

    assert settings.translator == {'name': 'Jane'}


def test_poedit_settings_import_does_nothing_without_poedit_in_the_registry(tmp_path, monkeypatch):
    settings = _settings(monkeypatch)
    _registry(monkeypatch, {})
    plugin = _poedit_plugin(tmp_path, monkeypatch=monkeypatch)

    plugin.poedit_settings_import()

    assert settings.general == {}
    assert settings.translator == {}
    assert plugin.migrated == []


@pytest.mark.skipif(not platform.is_windows, reason='needs the Windows registry')
def test_poedit_settings_import_reads_the_real_registry(tmp_path, monkeypatch):
    import winreg

    key_path = r'Software\Vaclav Slavik\Poedit'
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path))
        pytest.skip("Poedit's own settings are in the registry")
    except OSError:
        pass
    settings = _settings(monkeypatch)
    key = winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path)
    try:
        winreg.SetValueEx(key, 'translator_name', 0, winreg.REG_SZ, 'Jane')
        winreg.SetValueEx(key, 'last_file_path', 0, winreg.REG_SZ, str(tmp_path))
        plugin = _poedit_plugin(tmp_path, monkeypatch=monkeypatch)

        assert plugin._poedit_config_exists()
        plugin.poedit_settings_import()
    finally:
        winreg.CloseKey(key)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key_path)

    assert settings.general == {'lastdir': str(tmp_path)}
    assert settings.translator == {'name': 'Jane'}


# The plugin as Virtaal starts it: everything found under the user's
# home directory.


def _start(tmp_path, monkeypatch, accepts):
    home = tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.setenv('USERPROFILE', str(home))  # Windows' home
    monkeypatch.setenv('XDG_CONFIG_HOME', str(home / '.config'))
    monkeypatch.setenv('XDG_DATA_HOME', str(home / '.local' / 'share'))
    monkeypatch.setattr(platform, 'is_mac', False)
    monkeypatch.setattr(platform, 'is_windows', False)
    monkeypatch.setattr(migration.pan_app, 'get_config_dir', lambda: str(tmp_path / 'config'))
    monkeypatch.setattr(migration.Plugin, 'default_config', {'tmdb': str(tmp_path / 'tm.db')})
    monkeypatch.setattr(migration.pan_app.settings, 'plugin_state', {})
    settings = _settings(monkeypatch)
    shown = []
    main_controller = SimpleNamespace(
        show_prompt=lambda title, message: accepts,
        show_info=lambda title, message: shown.append(title),
        plugin_controller=SimpleNamespace(plugins={}),
        lang_controller=SimpleNamespace(target_lang=SimpleNamespace(code='af')),
        view=_View(),
    )
    return home, settings, main_controller, shown


class _View:
    def __init__(self):
        self.notices = []
        self.errors = []

    def show_info_notice(self, text):
        self.notices.append(text)

    def show_error_dialog(self, message):
        self.errors.append(message)


def test_starting_imports_poedits_settings_when_the_user_agrees(tmp_path, monkeypatch):
    home, settings, main_controller, shown = _start(tmp_path, monkeypatch, accepts=True)
    (home / '.poedit').mkdir()
    (home / '.poedit' / 'config').write_text('translator_name = Jane\n')

    plugin = migration.Plugin('migration', main_controller)

    assert plugin.config['tmdb'] == str(tmp_path / 'tm.db')
    assert settings.translator == {'name': 'Jane'}
    assert shown == ['Migration completed']
    assert settings.plugin_state == {'migration': 'disabled'}


def test_starting_with_nothing_to_import_asks_nothing(tmp_path, monkeypatch):
    _home, settings, main_controller, shown = _start(tmp_path, monkeypatch, accepts=True)
    main_controller.show_prompt = lambda title, message: pytest.fail('asked to migrate')

    migration.Plugin('migration', main_controller)

    assert shown == []
    assert settings.plugin_state == {'migration': 'disabled'}


# Starting Virtaal, and ticking the plug-in in Preferences, which runs it
# again (#5394).


def _with_poedit(tmp_path, monkeypatch, plugin_state=''):
    home, _settings, _main_controller, _shown = _start(tmp_path, monkeypatch, accepts=False)
    (home / '.poedit').mkdir()
    (home / '.poedit' / 'config').write_text('translator_name = Jane\n')
    ini = tmp_path / 'virtaal.ini'
    ini.write_text(plugin_state and '[plugin_state]\nmigration = %s\n' % plugin_state)
    return ini


def _launch(ini, monkeypatch, asked):
    """Reads virtaal.ini, loads the plug-ins as a start does and opens
    Preferences."""
    monkeypatch.setattr(migration.pan_app, 'settings', migration.pan_app.Settings(str(ini)))
    main_controller = SimpleNamespace(
        show_prompt=lambda title, message: asked.append(title) or False,
        show_info=lambda title, message: None,
        unit_controller=SimpleNamespace(view=SimpleNamespace(update_languages=lambda: None)),
    )
    pc = PluginController(main_controller)
    pc._find_plugin_names = lambda: ['migration']
    queued = []
    monkeypatch.setattr(
        plugincontroller.GLib, 'idle_add', lambda func, name: queued.append((func, name))
    )
    pc.load_plugins()
    for func, name in queued:
        func(name)
    prefs = PreferencesController.__new__(PreferencesController)
    prefs.main_controller = main_controller
    prefs.plugin_controller = pc
    prefs.placeables_controller = SimpleNamespace(parser_info={}, parsers=[])
    prefs.view = SimpleNamespace()
    prefs.update_prefs_gui_data()
    return prefs


def _close_and_quit(prefs):
    prefs._on_prefs_done(prefs.view)
    migration.pan_app.settings.write()


def _ticked(prefs):
    return [(item['name'], item['enabled']) for item in prefs.view.plugin_data]


ASK = 'Import data from other applications?'


def test_starting_shows_it_unticked_once_it_has_run(tmp_path, monkeypatch):
    ini = _with_poedit(tmp_path, monkeypatch)
    asked = []

    prefs = _launch(ini, monkeypatch, asked)

    assert asked == [ASK]
    assert _ticked(prefs) == [('Migration Assistant', False)]


def test_ticking_it_asks_straight_away_and_saves_it_off(tmp_path, monkeypatch):
    ini = _with_poedit(tmp_path, monkeypatch, 'disabled')
    asked = []
    prefs = _launch(ini, monkeypatch, asked)
    assert asked == []

    prefs.set_plugin_enabled('migration', enabled=True)
    _close_and_quit(prefs)

    assert asked == [ASK]
    assert migration.pan_app.Settings(str(ini)).plugin_state['migration'] == 'disabled'


def test_ticking_it_shows_it_unticked_once_it_has_run(tmp_path, monkeypatch):
    ini = _with_poedit(tmp_path, monkeypatch, 'disabled')
    prefs = _launch(ini, monkeypatch, [])

    prefs.set_plugin_enabled('migration', enabled=True)

    assert _ticked(prefs) == [('Migration Assistant', False)]


def test_after_ticking_it_the_next_start_asks_nothing(tmp_path, monkeypatch):
    ini = _with_poedit(tmp_path, monkeypatch, 'disabled')
    asked = []
    prefs = _launch(ini, monkeypatch, asked)
    prefs.set_plugin_enabled('migration', enabled=True)
    _close_and_quit(prefs)

    _launch(ini, monkeypatch, asked)

    assert asked == [ASK]


def test_no_plugin_description_ends_with_a_full_stop():
    # Preferences > Plug-ins lists them together (#4549).
    pc = PluginController(SimpleNamespace(), classname='Plugin')
    pc.PLUGIN_MODULES = ['virtaal.plugins']
    names = [name for name in pc._find_plugin_names() if not name.startswith('_')]

    assert 'migration' in names
    assert [n for n in names if pc.get_plugin_info(n)['description'].endswith('.')] == []
