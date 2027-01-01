#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import json
import os
import shutil
import sqlite3
import subprocess
from types import SimpleNamespace

import pytest

from virtaal.support import helperprocess, tmdb, tmmigration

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


class _FakeTMDB:
    def __init__(self):
        self.added = []
        self.stores = []

    def sync_store(self, path, units, source_lang, target_lang, kind):
        self.stores.append((path, kind))
        self.added.extend((unit, source_lang, target_lang) for unit in units)
        return {'added': len(units), 'replaced': 0, 'removed': 0}


# lokalize_databases(): only "*.db" files that aren't sqlite's own
# "*-journal.db" companion are real Lokalize TM databases (a
# "*.remotedb" just points at a remote server, nothing local to read).


def test_lokalize_databases_are_only_the_real_local_ones(tmp_path):
    for name in ('real.db', 'real-journal.db', 'remote.remotedb'):
        (tmp_path / name).write_text('')
    (tmp_path / 'folder.db').mkdir()

    assert tmmigration.lokalize_databases(str(tmp_path)) == [str(tmp_path / 'real.db')]


def test_lokalize_databases_without_the_directory_are_none(tmp_path):
    assert tmmigration.lokalize_databases(str(tmp_path / 'lokalize')) == []


# read_lokalize(): Lokalize's own normalized schema
# (source_strings/target_strings/main) and tm_config fallbacks.


def _lokalize_db(tmp_path, name='project.db', with_config=True, with_rows=True):
    db_path = tmp_path / name
    connection = sqlite3.connect(str(db_path))
    connection.execute('CREATE TABLE tm_config (key INTEGER, value TEXT)')
    connection.execute('CREATE TABLE source_strings (id INTEGER PRIMARY KEY, source TEXT)')
    connection.execute('CREATE TABLE target_strings (id INTEGER PRIMARY KEY, target TEXT)')
    connection.execute('CREATE TABLE main (source INTEGER, target INTEGER)')
    if with_config:
        connection.execute('INSERT INTO tm_config VALUES (2, "en")')
        connection.execute('INSERT INTO tm_config VALUES (3, "af")')
    if with_rows:
        connection.execute("INSERT INTO source_strings VALUES (1, 'Hello')")
        connection.execute("INSERT INTO target_strings VALUES (1, 'Hallo')")
        connection.execute('INSERT INTO main VALUES (1, 1)')
    connection.commit()
    connection.close()
    return str(db_path)


def test_read_lokalize_reads_units_and_language_codes(tmp_path):
    db_path = _lokalize_db(tmp_path)

    assert tmmigration.read_lokalize(db_path, 'fr') == (
        [{'source': 'Hello', 'target': 'Hallo', 'context': '', 'key': '1'}],
        'en',
        'af',
    )


def test_read_lokalize_falls_back_when_tm_config_is_missing(tmp_path):
    db_path = _lokalize_db(tmp_path, with_config=False)

    _units, source_lang, target_lang = tmmigration.read_lokalize(db_path, 'fr')

    assert (source_lang, target_lang) == ('en', 'fr')


def test_read_lokalize_closes_the_connection_even_if_the_query_fails(tmp_path, monkeypatch):
    # An older/unexpected schema shouldn't leave the sqlite connection
    # (and its file lock) open behind a raised exception.
    db_path = tmp_path / 'broken.db'
    connection = sqlite3.connect(str(db_path))
    connection.execute('CREATE TABLE unrelated (x INTEGER)')
    connection.commit()
    connection.close()
    opened = []

    def connect(filename):
        opened.append(sqlite3.connect(filename))
        return opened[-1]

    monkeypatch.setattr(tmmigration, 'dbapi2', SimpleNamespace(connect=connect))

    with pytest.raises(sqlite3.OperationalError):
        tmmigration.read_lokalize(str(db_path), 'af')

    # A closed connection raises ProgrammingError on any further use.
    with pytest.raises(sqlite3.ProgrammingError):
        opened[0].execute('SELECT 1')


# import_all(): what the child process does.


def test_import_all_files_a_lokalize_tm_under_its_own_path(tmp_path):
    db_path = _lokalize_db(tmp_path)
    db = _FakeTMDB()

    report = tmmigration.import_all(db, [db_path], None, 'fr')

    assert db.added == [
        ({'source': 'Hello', 'target': 'Hallo', 'context': '', 'key': '1'}, 'en', 'af'),
    ]
    assert db.stores == [(os.path.realpath(db_path), tmdb.STORE_IMPORTED)]
    assert report == {
        'added': 1,
        'imported': [db_path],
        'failed': [],
        'poedit_unreadable': False,
    }


def test_import_all_skips_a_lokalize_tm_it_cannot_read(tmp_path, caplog):
    # #4887: one bad database ended the whole migration.
    (tmp_path / 'broken.db').write_bytes(b'not a database')
    good = _lokalize_db(tmp_path, name='good.db')
    broken = str(tmp_path / 'broken.db')

    report = tmmigration.import_all(_FakeTMDB(), [broken, good], None, 'af')

    assert report['imported'] == [good]
    assert report['failed'] == [broken]
    assert 'broken.db' in caplog.text


def test_import_all_of_an_empty_lokalize_tm_imports_nothing(tmp_path):
    db = _FakeTMDB()

    report = tmmigration.import_all(db, [_lokalize_db(tmp_path, with_rows=False)], None, 'af')

    assert db.stores == []
    assert report['imported'] == report['failed'] == []


def test_import_all_keeps_every_target_of_a_lokalize_source(tmp_path, local_tm):
    # Lokalize keeps one row per file a translation came from.
    db_path = _lokalize_db(tmp_path)
    connection = sqlite3.connect(db_path)
    connection.execute("INSERT INTO target_strings VALUES (2, 'Haai')")
    connection.execute('INSERT INTO main VALUES (1, 2)')
    connection.commit()
    connection.close()

    assert tmmigration.import_all(local_tm, [db_path], None, 'af')['added'] == 2
    assert tmmigration.import_all(local_tm, [db_path], None, 'af')['added'] == 0

    assert local_tm.store_stats(os.path.realpath(db_path), 'en', 'af')['units'] == 2
    assert _targets(local_tm, 'Hello') == ['Haai', 'Hallo']


# Poedit's translation memory, read with virtaal.support.poedittm from
# the samples Poedit itself wrote.


def _poedit_tm(tmp_path, sample):
    directory = str(tmp_path / 'TranslationMemory')
    shutil.copytree(os.path.join(POEDIT_SAMPLES, *sample), directory)
    return directory


def test_import_all_brings_over_every_poedit_translation(tmp_path, local_tm):
    directory = _poedit_tm(tmp_path, ('poedit-2.3', 'merged'))

    report = tmmigration.import_all(local_tm, [], directory, 'af')

    assert report == {
        'added': 14 + 25,
        'imported': [directory],
        'failed': [],
        'poedit_unreadable': False,
    }
    assert _targets(local_tm, 'Open the file') == ['Maak die lêer oop']
    assert _targets(local_tm, 'Show the table', 'pt_BR') == ['Mostrar mesa']
    assert _targets(local_tm, 'Close') == ['Naby', 'Sluit']
    stats = local_tm.store_stats(os.path.realpath(directory), 'en', 'af')
    assert stats['kind'] == tmdb.STORE_IMPORTED
    assert stats['units'] == 14


def test_import_all_of_poedits_tm_again_adds_nothing(tmp_path, local_tm):
    directory = _poedit_tm(tmp_path, ('poedit-2.3', 'merged'))
    tmmigration.import_all(local_tm, [], directory, 'af')

    assert tmmigration.import_all(local_tm, [], directory, 'af')['added'] == 0


def test_import_all_of_an_empty_poedit_index_imports_nothing(tmp_path, local_tm):
    directory = _poedit_tm(tmp_path, ('poedit-3.4', 'af-saved'))

    report = tmmigration.import_all(local_tm, [], directory, 'af')

    assert report['imported'] == report['failed'] == []
    assert report['poedit_unreadable'] is False


def test_import_all_says_when_poedits_tm_is_unreadable(tmp_path, caplog):
    directory = _poedit_tm(tmp_path, ('poedit-2.3', 'merged'))
    for name in os.listdir(directory):
        if name.startswith('segments_'):
            os.remove(os.path.join(directory, name))
    db = SimpleNamespace(import_pairs=lambda *args: pytest.fail('imported'))

    report = tmmigration.import_all(db, [], directory, 'af')

    assert report['poedit_unreadable'] is True
    assert report['imported'] == report['failed'] == []
    assert "Can't read Poedit's translation memory: no segments file" in caplog.text


def test_import_all_reports_a_tm_the_local_tm_refused(tmp_path):
    directory = _poedit_tm(tmp_path, ('poedit-2.3', 'merged'))

    def import_pairs(*args):
        raise sqlite3.OperationalError('database is locked')

    report = tmmigration.import_all(SimpleNamespace(import_pairs=import_pairs), [], directory, 'af')

    assert report['failed'] == [directory]


def test_the_child_process_imports_and_reports(tmp_path):
    lokalize = _lokalize_db(tmp_path)
    poedit = _poedit_tm(tmp_path, ('poedit-2.3', 'merged'))
    tm_path = str(tmp_path / 'tm.db')
    command = helperprocess.command('virtaal.support.tmmigration') + [
        tm_path,
        'af',
        '--lokalize',
        lokalize,
        '--poedit',
        poedit,
    ]

    output = subprocess.run(
        command, env=helperprocess.env(), stdout=subprocess.PIPE, check=True, timeout=120
    ).stdout

    assert json.loads(output) == {
        'added': 1 + 14 + 25,
        'imported': [lokalize, poedit],
        'failed': [],
        'poedit_unreadable': False,
    }
    db = tmdb.TMDB(tm_path)
    try:
        assert _targets(db, 'Hello') == ['Hallo']
        assert _targets(db, 'Open the file') == ['Maak die lêer oop']
    finally:
        for connection, _cursor in tmdb.TMDB._tm_dbs.pop(tm_path, {}).values():
            connection.close()
