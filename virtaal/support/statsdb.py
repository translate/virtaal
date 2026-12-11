#
# Copyright 2007-2010 Zuza Software Foundation
#
# This file is part of the Translate Toolkit.
#
# This program is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <http://www.gnu.org/licenses/>.

# --- Vendored into Virtaal ---
# Copied verbatim from translate-toolkit (PyPI: translate-toolkit), file
# translate/storage/statsdb.py, at:
#   repo:      https://github.com/translate/translate
#   tag:       2.5.1
#   commit:    1dc4f89bdb35edc71177eb23533764b06532db11
#   blob sha:  de64169db162aaeffdaff591a475fc6ba68bd3fd
# This module was removed from translate-toolkit with no replacement
# between releases 3.2.0 and 3.3.0 (early 2021); nothing below this
# banner has been altered yet in this commit. See the follow-up commit
# for the Python-3-only adaptation (dropping the six dependency).


"""Module to provide a cache of statistics in a database."""

import _thread
import logging
import os.path
import re
import stat
import sys
import time
from collections import UserDict
from sqlite3 import dbapi2

from translate import __version__ as toolkitversion
from translate.lang.common import Common
from translate.misc.multistring import multistring
from translate.storage import factory
from translate.storage.workflow import StateEnum

logger = logging.getLogger(__name__)

# kdepluralre = re.compile("^_n: ") #Restore this if you really need support for old kdeplurals
brtagre = re.compile(r"<br\s*?/?>")
# xmltagre is a direct copy of the from placeables/general.py
xmltagre = re.compile(
    r'''
        <                         # start of opening tag
        ([\w.:]+)                 # tag name, possibly namespaced
        (\s([\w.:]+=              # space and attribute name followed by =
            ((".*?")|('.*?'))     # attribute value, single or double quoted
        )?)*/?>                   # end of opening tag, possibly self closing
        |</([\w.]+)>              # or a closing tag
        ''',
    re.VERBOSE,
)
numberre = re.compile("\\D\\.\\D")

extended_state_strings = {
    StateEnum.EMPTY: "empty",
    StateEnum.NEEDS_WORK: "needs-work",
    StateEnum.REJECTED: "rejected",
    StateEnum.NEEDS_REVIEW: "needs-review",
    StateEnum.UNREVIEWED: "unreviewed",
    StateEnum.FINAL: "final",
}

UNTRANSLATED = StateEnum.EMPTY
FUZZY = StateEnum.NEEDS_WORK
TRANSLATED = StateEnum.UNREVIEWED

ORPHANS_DROPPED = 1
"""PRAGMA user_version once rows left by re-caching are dropped"""

state_strings = {
    UNTRANSLATED: "untranslated",
    FUZZY: "fuzzy",
    TRANSLATED: "translated",
}


def wordcount(string):
    # TODO: po class should understand KDE style plurals ##
    # string = kdepluralre.sub("", string) #Restore this if you really need support for old kdeplurals
    string = brtagre.sub("\n", string)
    string = xmltagre.sub("", string)
    string = numberre.sub(" ", string)
    # TODO: This should still use the correct language to count in the target
    # language
    return len(Common.words(string))


def wordsinunit(unit):
    """Counts the words in the unit's source and target, taking plurals into
    account. The target words are only counted if the unit is translated.
    """
    (sourcewords, targetwords) = (0, 0)
    if isinstance(unit.source, multistring):
        sourcestrings = unit.source.strings
    else:
        sourcestrings = [unit.source or ""]
    for s in sourcestrings:
        sourcewords += wordcount(s)
    if not unit.istranslated():
        return sourcewords, targetwords
    if isinstance(unit.target, multistring):
        targetstrings = unit.target.strings
    else:
        targetstrings = [unit.target or ""]
    for s in targetstrings:
        targetwords += wordcount(s)
    return sourcewords, targetwords


class Record(UserDict):
    def __init__(self, record_keys, record_values=None, compute_derived_values=lambda x: x):
        if record_values is None:
            record_values = (0 for _i in record_keys)
        self.record_keys = record_keys
        self.data = dict(zip(record_keys, record_values))
        self._compute_derived_values = compute_derived_values
        self._compute_derived_values(self)

    def to_tuple(self):
        return tuple(self[key] for key in self.record_keys)

    def __add__(self, other):
        result = Record(self.record_keys)
        for key in self.keys():
            result[key] = self[key] + other[key]
        self._compute_derived_values(self)
        return result

    def __sub__(self, other):
        result = Record(self.record_keys)
        for key in self.keys():
            result[key] = self[key] - other[key]
        self._compute_derived_values(self)
        return result


def transaction(f):
    """Modifies f to commit database changes if it executes without exceptions.
    Otherwise it rolls back the database.

    ALL publicly accessible methods in StatsCache MUST be decorated with this
    decorator.
    """

    def decorated_f(self, *args, **kwargs):
        try:
            result = f(self, *args, **kwargs)
            self.con.commit()
            return result
        except Exception:
            # If ANY exception is raised, we're left in an
            # uncertain state and we MUST roll back any changes to avoid getting
            # stuck in an inconsistent state.
            if self.con:
                self.con.rollback()
            raise

    return decorated_f


def statefordb(unit):
    """Returns the numeric database state for the unit."""
    if unit.istranslated():
        return TRANSLATED
    if unit.isfuzzy() and unit.target:
        return FUZZY
    return UNTRANSLATED


class FileTotals:
    keys = [
        'translatedsourcewords',
        'fuzzysourcewords',
        'untranslatedsourcewords',
        'translated',
        'fuzzy',
        'untranslated',
        'translatedtargetwords',
    ]

    def db_keys(self):
        return ",".join(self.keys)

    def __init__(self, cur):
        self.cur = cur
        self.cur.execute("""
            CREATE TABLE IF NOT EXISTS filetotals(
                fileid                  INTEGER PRIMARY KEY AUTOINCREMENT,
                translatedsourcewords   INTEGER NOT NULL,
                fuzzysourcewords        INTEGER NOT NULL,
                untranslatedsourcewords INTEGER NOT NULL,
                translated              INTEGER NOT NULL,
                fuzzy                   INTEGER NOT NULL,
                untranslated            INTEGER NOT NULL,
                translatedtargetwords   INTEGER NOT NULL);""")

    @classmethod
    def new_record(cls, state_for_db=None, sourcewords=None, targetwords=None):
        record = Record(cls.keys, compute_derived_values=cls._compute_derived_values)
        if state_for_db is not None:
            if state_for_db is UNTRANSLATED:
                record['untranslated'] = 1
                record['untranslatedsourcewords'] = sourcewords
            if state_for_db is TRANSLATED:
                record['translated'] = 1
                record['translatedsourcewords'] = sourcewords
                record['translatedtargetwords'] = targetwords
            elif state_for_db is FUZZY:
                record['fuzzy'] = 1
                record['fuzzysourcewords'] = sourcewords
        return record

    @classmethod
    def _compute_derived_values(cls, record):
        record["total"] = record["untranslated"] + record["translated"] + record["fuzzy"]
        record["totalsourcewords"] = (
            record["untranslatedsourcewords"]
            + record["translatedsourcewords"]
            + record["fuzzysourcewords"]
        )
        record["review"] = 0

    def __getitem__(self, fileid):
        result = self.cur.execute(
            """
            SELECT %(keys)s
            FROM   filetotals
            WHERE  fileid=?;"""
            % {'keys': self.db_keys()},
            (fileid,),
        )
        return Record(FileTotals.keys, result.fetchone(), self._compute_derived_values)

    def __setitem__(self, fileid, record):
        placeholders = ", ".join(["?"] * (len(record.record_keys) + 1))
        self.cur.execute(
            "INSERT OR REPLACE INTO filetotals VALUES (%s);" % placeholders,
            (fileid,) + record.to_tuple(),
        )

    def __delitem__(self, fileid):
        self.cur.execute(
            """
            DELETE FROM filetotals
            WHERE fileid=?;
        """,
            (fileid,),
        )


def emptyfiletotals():
    """Returns a dictionary with all statistics initialised to 0."""
    return FileTotals.new_record()


def emptyfilechecks():
    return {}


def emptyfilestats():
    return {"total": [], "translated": [], "fuzzy": [], "untranslated": []}


def emptyunitstats():
    return {"sourcewordcount": [], "targetwordcount": []}


# We allow the caller to specify which value to return when errors_return_empty
# is True. We do this, since Poolte wants None to be returned when it calls
# get_mod_info directly, whereas we want an integer to be returned for
# uses of get_mod_info within this module.
# TODO: Get rid of empty_return when Pootle code is improved to not require
#       this.


def get_mod_info(file_path):
    file_stat = os.stat(file_path)
    assert not stat.S_ISDIR(file_stat.st_mode)
    return file_stat.st_mtime, file_stat.st_size


def suggestion_extension():
    return os.path.extsep + 'pending'


def suggestion_filename(filename):
    return filename + suggestion_extension()


# ALL PUBLICLY ACCESSIBLE METHODS MUST BE DECORATED WITH THE transaction DECORATOR.
class StatsCache:
    """An object instantiated as a singleton for each statsfile that provides
    access to the database cache from a pool of StatsCache objects.
    """

    _caches = {}
    defaultfile = None
    unusable_files = set()
    """Stats files kept in memory instead, as they can't be opened (#4430)"""
    con = None
    """This cache's connection"""
    cur = None
    """The current cursor"""

    def __new__(cls, statsfile=None):
        current_thread = _thread.get_ident()

        def make_database(statsfile):

            def connect(cache, name=statsfile):
                # sqlite needs to get the name in utf-8 on all platforms
                cache.con = dbapi2.connect(name)
                cache.cur = cache.con.cursor()

            def clear_old_data(cache):
                try:
                    cache.cur.execute("""SELECT min(toolkitbuild) FROM files""")
                    val = cache.cur.fetchone()
                    # An empty database has nothing out of date, and another
                    # process may have it open.
                    if val and val[0] is not None and val[0] < toolkitversion.build:
                        cache.con.close()
                        del cache
                        os.unlink(statsfile)
                        return True
                    return False
                except dbapi2.OperationalError:
                    return False

            def open_database(name=statsfile):
                cache = object.__new__(cls)
                connect(cache, name)
                try:
                    if clear_old_data(cache):
                        connect(cache)
                    cache.create()
                except Exception:
                    cache.con.close()
                    raise
                return cache

            def in_memory(error):
                # Once per process: every thread and later open use memory.
                logging.warning(
                    "Keeping statistics in memory, %s can't be used: %s", statsfile, error
                )
                cls.unusable_files.add(statsfile)
                return open_database(':memory:')

            if statsfile in cls.unusable_files:
                cache = open_database(':memory:')
            else:
                try:
                    cache = open_database()
                except dbapi2.DatabaseError as e:
                    # It only holds statistics, so a corrupt one is replaced
                    # rather than stopping every file from opening (#4430).
                    if os.path.exists(statsfile) and not os.path.isfile(statsfile):
                        cache = in_memory(e)
                    else:
                        logging.warning(
                            "The statistics cache %s can't be read, starting a new one: %s",
                            statsfile,
                            e,
                        )
                        try:
                            if os.path.isfile(statsfile):
                                os.unlink(statsfile)
                            cache = open_database()
                        except (OSError, dbapi2.DatabaseError) as e:
                            cache = in_memory(e)
                except OSError as e:
                    # Windows can't delete an out-of-date one while another
                    # process has it open (#4870).
                    cache = in_memory(e)
            cls._caches.setdefault(current_thread, {})[statsfile] = cache
            return cache

        if not statsfile:
            if not cls.defaultfile:
                # Not at the top: virtaal.common starts GTK, which the
                # statsworker child process mustn't.
                from virtaal.common.platform import platform

                userdir = os.path.expanduser("~")
                cachedir = None
                if platform.is_windows:
                    cachedir = os.path.join(userdir, "Translate Toolkit")
                elif platform.is_flatpak:
                    cachedir = os.path.join(os.environ['XDG_CACHE_HOME'], "translate_toolkit")
                else:
                    cachedir = os.path.join(userdir, ".translate_toolkit")
                # The stats worker may create it at the same time.
                try:
                    os.makedirs(cachedir, exist_ok=True)
                except FileExistsError:
                    # Not a directory: the statistics are kept in memory.
                    pass
                cls.defaultfile = os.path.realpath(os.path.join(cachedir, "stats.db"))
            statsfile = cls.defaultfile
        else:
            statsfile = os.path.realpath(statsfile)
        # First see if a cache for this file already exists:
        if current_thread in cls._caches and statsfile in cls._caches[current_thread]:
            return cls._caches[current_thread][statsfile]
        # No existing cache. Let's build a new one and keep a copy
        return make_database(statsfile)

    @transaction
    def create(self):
        """Create all tables and indexes."""
        self.file_totals = FileTotals(self.cur)

        self.cur.execute("""CREATE TABLE IF NOT EXISTS files(
            fileid INTEGER PRIMARY KEY AUTOINCREMENT,
            path VARCHAR NOT NULL UNIQUE,
            st_mtime INTEGER NOT NULL,
            st_size INTEGER NOT NULL,
            toolkitbuild INTEGER NOT NULL);""")

        self.cur.execute("""CREATE UNIQUE INDEX IF NOT EXISTS filepathindex
            ON files (path);""")

        self.cur.execute("""CREATE TABLE IF NOT EXISTS units(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unitid VARCHAR NOT NULL,
            fileid INTEGER NOT NULL,
            unitindex INTEGER NOT NULL,
            source VARCHAR NOT NULL,
            target VARCHAR,
            state INTEGER,
            e_state INTEGER,
            sourcewords INTEGER,
            targetwords INTEGER);""")

        self.cur.execute("""CREATE INDEX IF NOT EXISTS fileidindex
            ON units(fileid);""")

        self.cur.execute("""CREATE TABLE IF NOT EXISTS checkerconfigs(
            configid INTEGER PRIMARY KEY AUTOINCREMENT,
            config VARCHAR);""")

        self.cur.execute("""CREATE INDEX IF NOT EXISTS configindex
            ON checkerconfigs(config);""")

        self.cur.execute("""CREATE TABLE IF NOT EXISTS uniterrors(
            errorid INTEGER PRIMARY KEY AUTOINCREMENT,
            unitindex INTEGER NOT NULL,
            fileid INTEGER NOT NULL,
            configid INTEGER NOT NULL,
            name VARCHAR NOT NULL,
            message VARCHAR);""")

        self.cur.execute("""CREATE INDEX IF NOT EXISTS uniterrorindex
            ON uniterrors(fileid, configid);""")

    @transaction
    def drop_orphaned_rows(self, seconds=1.0):
        """Drop the rows that re-caching used to leave behind (#4868), one
        old file at a time, for about C{seconds}. Return whether all are
        gone; once they are, this does nothing."""
        if self.cur.execute("PRAGMA user_version;").fetchone()[0] >= ORPHANS_DROPPED:
            return True
        deadline = time.monotonic() + seconds
        try:
            row = self.cur.execute("SELECT seq FROM sqlite_sequence WHERE name='files';").fetchone()
            live = {fileid for (fileid,) in self.cur.execute("SELECT fileid FROM files;")}
            # Every orphan's fileid is a gap in the files' id sequence.
            for fileid in range(1, row[0] + 1 if row else 1):
                if fileid in live:
                    continue
                if not any(
                    self.cur.execute(
                        "SELECT 1 FROM %s WHERE fileid=? LIMIT 1;" % table, (fileid,)
                    ).fetchone()
                    for table in ("units", "uniterrors", "filetotals")
                ):
                    continue
                if time.monotonic() > deadline:
                    return False
                for table in ("units", "uniterrors", "filetotals"):
                    self.cur.execute(
                        """DELETE FROM %s WHERE fileid=? AND fileid NOT IN
                        (SELECT fileid FROM files);"""
                        % table,
                        (fileid,),
                    )
                self.con.commit()
            self.cur.execute("PRAGMA user_version = %d;" % ORPHANS_DROPPED)
            self.con.commit()
            return True
        except dbapi2.OperationalError as e:
            # Read-only or locked: the next call carries on.
            self.con.rollback()
            logger.debug("Old statistics rows not dropped: %s", e)
            return False

    @transaction
    def _getfileid(self, filename, check_mod_info=True, store=None):
        """return fileid representing the given file in the statscache.

        if file not in cache or has been updated since last record
        update, recalculate stats.

        optional argument store can be used to avoid unnecessary
        reparsing of already loaded translation files.

        store can be a TranslationFile object or a callback that returns one.
        """
        if isinstance(filename, bytes):
            filename = str(filename, sys.getfilesystemencoding())
        realpath = os.path.realpath(filename)
        self.cur.execute(
            """SELECT fileid, st_mtime, st_size FROM files
                WHERE path=?;""",
            (realpath,),
        )
        filerow = self.cur.fetchone()
        mod_info = get_mod_info(realpath)
        if filerow:
            fileid = filerow[0]
            if not check_mod_info:
                # Update the mod_info of the file
                self.cur.execute(
                    """UPDATE files
                        SET st_mtime=?, st_size=?
                        WHERE fileid=?;""",
                    (mod_info[0], mod_info[1], fileid),
                )
                return fileid
            if (filerow[1], filerow[2]) == mod_info:
                return fileid

        # file wasn't in db at all, lets recache it
        if callable(store):
            store = store()
        else:
            store = store or factory.getobject(realpath)

        return self._cachestore(store, realpath, mod_info)

    def _getstoredcheckerconfig(self, checker):
        """See if this checker configuration has been used before."""
        config = str(checker.config.__dict__)
        self.cur.execute(
            """SELECT configid, config FROM checkerconfigs WHERE
            config=?;""",
            (config,),
        )
        configrow = self.cur.fetchone()
        if not configrow or configrow[1] != config:
            return None
        else:
            return configrow[0]

    @transaction
    def _cacheunitstats(self, units, fileid, unitindex=None, file_totals_record=None):
        """Cache the statistics for the supplied unit(s)."""
        if file_totals_record is None:
            file_totals_record = FileTotals.new_record()
        unitvalues = []
        for index, unit in enumerate(units):
            if unit.istranslatable():
                sourcewords, targetwords = wordsinunit(unit)
                if unitindex:
                    index = unitindex
                # what about plurals in .source and .target?
                unit_state_for_db = statefordb(unit)
                unitvalues.append(
                    (
                        unit.getid(),
                        fileid,
                        index,
                        unit.source or "",
                        unit.target,
                        sourcewords,
                        targetwords,
                        unit_state_for_db,
                        unit.get_state_id(),
                    )
                )
                file_totals_record = file_totals_record + FileTotals.new_record(
                    unit_state_for_db, sourcewords, targetwords
                )
        # XXX: executemany is non-standard
        self.cur.executemany(
            """INSERT INTO units
            (unitid, fileid, unitindex, source, target, sourcewords, targetwords, state, e_state)
            values (?, ?, ?, ?, ?, ?, ?, ?, ?);""",
            unitvalues,
        )
        self.file_totals[fileid] = file_totals_record
        if unitindex:
            return state_strings[statefordb(units[0])]
        return ""

    @transaction
    def _cachestore(self, store, realpath, mod_info):
        """Calculates and caches the statistics of the given store
        unconditionally.
        """
        # Keyed by path so the lookup runs under the write lock the first
        # DELETE takes, as the stats worker process writes here too.
        for table in ("units", "uniterrors", "filetotals"):
            self.cur.execute(
                """DELETE FROM %s WHERE fileid IN
                (SELECT fileid FROM files WHERE path=?);"""
                % table,
                (realpath,),
            )
        self.cur.execute(
            """DELETE FROM files WHERE
            path=?;""",
            (realpath,),
        )
        self.cur.execute(
            """INSERT INTO files
            (fileid, path, st_mtime, st_size, toolkitbuild) values (NULL, ?, ?, ?, ?);""",
            (realpath, mod_info[0], mod_info[1], toolkitversion.build),
        )
        # Unusual capitalisation intended. See bug 2073.
        fileid = self.cur.lastrowid
        self._cacheunitstats(store.units, fileid)
        return fileid

    def file_extended_totals(self, filename, store=None):
        stats = {}
        fileid = self._getfileid(filename, store=store)

        self.cur.execute(
            """SELECT e_state, COUNT(id), SUM(sourcewords), SUM(targetwords)
            FROM units WHERE fileid=? GROUP BY e_state""",
            (fileid,),
        )
        values = self.cur.fetchall()

        for value in values:
            stats[extended_state_strings[value[0]]] = {
                "units": value[1],
                "sourcewords": value[2],
                "targetwords": value[3],
            }
        return stats

    def filetotals(self, filename, store=None, extended=False):
        """Retrieves the statistics for the given file if possible, otherwise
        delegates to cachestore().
        """
        stats = self.file_totals[self._getfileid(filename, store=store)]
        if extended:
            stats["extended"] = self.file_extended_totals(filename, store=store)
        return stats

    @transaction
    def _cacheunitschecks(self, units, fileid, configid, checker, unitindex=None):
        """Helper method for cachestorechecks() and recacheunit()"""
        # We always want to store one dummy error to know that we have actually
        # run the checks on this file with the current checker configuration
        dummy = (-1, fileid, configid, "noerror", "")
        unitvalues = [dummy]
        # if we are doing a single unit, we want to return the checknames
        errornames = []
        for index, unit in enumerate(units):
            if unit.istranslatable():
                # Correctly assign the unitindex
                if unitindex:
                    index = unitindex
                failures = checker.run_filters(unit)
                for checkname, checkmessage in failures.items():
                    unitvalues.append((index, fileid, configid, checkname, checkmessage))
                    errornames.append("check-" + checkname)
        checker.setsuggestionstore(None)

        if unitindex:
            # We are only updating a single unit, so we don't want to add an
            # extra noerror-entry
            unitvalues.remove(dummy)
            errornames.append("total")

        # XXX: executemany is non-standard
        self.cur.executemany(
            "INSERT INTO uniterrors "
            "(unitindex, fileid, configid, name, message) "
            "values (?, ?, ?, ?, ?);",
            unitvalues,
        )
        return errornames

    @transaction
    def _cachestorechecks(self, fileid, store, checker, configid):
        """Calculates and caches the error statistics of the given store
        unconditionally.
        """
        # Let's purge all previous failures because they will probably just
        # fill up the database without much use.
        self.cur.execute(
            """DELETE FROM uniterrors WHERE
            fileid=?;""",
            (fileid,),
        )
        self._cacheunitschecks(store.units, fileid, configid, checker)
        return fileid

    def get_unit_stats(self, fileid, unitid):
        values = self.cur.execute(
            """
            SELECT   state, sourcewords, targetwords
            FROM     units
            WHERE    fileid=? AND unitid=?
        """,
            (fileid, unitid),
        )
        result = values.fetchone()
        if result is not None:
            return result
        else:
            logger.warning(
                "Database in inconsistent state - fileid %d and "
                "unitid %s have no entries in the table units.",
                fileid,
                unitid,
            )
            # If values.fetchone() is None, then we return an empty list,
            # to make FileTotals.new_record(*self.get_unit_stats(fileid, unitid))
            # do the right thing.
            return []

    @transaction
    def recacheunit(self, filename, checker, unit):
        """Recalculate all information for a specific unit. This is necessary
        for updating all statistics when a translation of a unit took place,
        for example.

        This method assumes that everything was up to date before (file totals,
        checks, checker config, etc.
        """
        fileid = self._getfileid(filename, check_mod_info=False)
        configid = self._get_config_id(fileid, checker)
        unitid = unit.getid()
        # get the unit index
        totals_without_unit = self.file_totals[fileid] - FileTotals.new_record(
            *self.get_unit_stats(fileid, unitid)
        )
        self.cur.execute(
            """SELECT unitindex FROM units WHERE
            fileid=? AND unitid=?;""",
            (fileid, unitid),
        )
        unitindex = self.cur.fetchone()[0]
        self.cur.execute(
            """DELETE FROM units WHERE
            fileid=? AND unitid=?;""",
            (fileid, unitid),
        )
        state = [self._cacheunitstats([unit], fileid, unitindex, totals_without_unit)]
        # remove the current errors
        self.cur.execute(
            """DELETE FROM uniterrors WHERE
            fileid=? AND unitindex=?;""",
            (fileid, unitindex),
        )
        if os.path.exists(suggestion_filename(filename)):
            checker.setsuggestionstore(
                factory.getobject(suggestion_filename(filename), ignore=suggestion_extension())
            )
        state.extend(self._cacheunitschecks([unit], fileid, configid, checker, unitindex))
        return state

    def _checkerrors(self, filename, fileid, configid, checker, store):

        def geterrors():
            self.cur.execute(
                """SELECT
                name,
                unitindex
                FROM uniterrors WHERE fileid=? and configid=?
                ORDER BY unitindex;""",
                (fileid, configid),
            )
            return self.cur.fetchone(), self.cur

        first, cur = geterrors()
        if first is not None:
            return first, cur

        # This could happen if we haven't done the checks before, or the
        # file changed, or we are using a different configuration
        if callable(store):
            store = store()
        else:
            store = store or factory.getobject(filename)

        if os.path.exists(suggestion_filename(filename)):
            checker.setsuggestionstore(
                factory.getobject(suggestion_filename(filename), ignore=suggestion_extension())
            )
        self._cachestorechecks(fileid, store, checker, configid)
        return geterrors()

    def _geterrors(self, filename, fileid, configid, checker, store):
        result = []
        first, cur = self._checkerrors(filename, fileid, configid, checker, store)
        result.append(first)
        result.extend(cur.fetchall())
        return result

    @transaction
    def _get_config_id(self, fileid, checker):
        configid = self._getstoredcheckerconfig(checker)
        if configid:
            return configid
        self.cur.execute(
            "INSERT INTO checkerconfigs (configid, config) values (NULL, ?);",
            (str(checker.config.__dict__),),
        )
        # Unusual capitalisation intended. See bug 2073.
        return self.cur.lastrowid

    def filechecks(self, filename, checker, store=None):
        """Retrieves the error statistics for the given file if possible,
        otherwise delegates to cachestorechecks().
        """
        fileid = self._getfileid(filename, store=store)
        configid = self._get_config_id(fileid, checker)
        values = self._geterrors(filename, fileid, configid, checker, store)

        errors = emptyfilechecks()
        for value in values:
            if value[1] == -1:
                continue
            checkkey = 'check-' + value[0]  # value[0] is the error name
            if checkkey not in errors:
                errors[checkkey] = []
            errors[checkkey].append(value[1])  # value[1] is the unitindex

        return errors

    def file_fails_test(self, filename, checker, name):
        fileid = self._getfileid(filename)
        configid = self._get_config_id(fileid, checker)
        self._checkerrors(filename, fileid, configid, checker, None)
        self.cur.execute(
            """SELECT
            name,
            unitindex
            FROM uniterrors
            WHERE fileid=? and configid=? and name=?;""",
            (fileid, configid, name),
        )
        return self.cur.fetchone() is not None

    def filestatestats(self, filename, store=None, extended=False):
        """Return a dictionary of unit stats mapping sets of unit indices with
        those states
        """
        stats = emptyfilestats()
        if extended:
            stats["extended"] = {}

        fileid = self._getfileid(filename, store=store)

        self.cur.execute(
            """SELECT state, e_state, unitindex
            FROM units WHERE fileid=? ORDER BY unitindex;""",
            (fileid,),
        )
        values = self.cur.fetchall()

        for value in values:
            stats[state_strings[value[0]]].append(value[2])
            if extended:
                if value[1] not in stats["extended"]:
                    stats["extended"][value[1]] = []
                stats["extended"][value[1]].append(value[2])
            stats["total"].append(value[2])
        return stats

    def filestats(self, filename, checker, store=None, extended=False):
        """Return a dictionary of property names mapping sets of unit indices
        with those properties.
        """
        stats = emptyfilestats()
        stats.update(self.filechecks(filename, checker, store))
        stats.update(self.filestatestats(filename, store, extended=extended))
        return stats

    def unitstats(self, filename, _lang=None, store=None):
        # For now, lang and store are unused. lang will allow the user to
        # base stats information on the given language. See the commented
        # line containing stats.update below.
        """Return a dictionary of property names mapping to arrays which map
        unit indices to property values.

        Please note that this is different from filestats, since filestats
        supplies sets of unit indices with a given property, whereas this
        method supplies arrays which map unit indices to given values.
        """
        stats = emptyunitstats()

        # stats.update(self.unitchecks(filename, lang, store))
        fileid = self._getfileid(filename, store=store)

        self.cur.execute(
            """SELECT
          sourcewords, targetwords
          FROM units WHERE fileid=?
          ORDER BY unitindex;""",
            (fileid,),
        )

        for sourcecount, targetcount in self.cur.fetchall():
            stats["sourcewordcount"].append(sourcecount)
            stats["targetwordcount"].append(targetcount)

        return stats

    def close(self):
        for threads in self._caches.values():
            for cache in threads.values():
                cache.con.close()
        self._caches.clear()
