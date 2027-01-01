#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Importing Lokalize's and Poedit's translation memories into the local
TM, for the Migration Assistant. It runs in a child process: a large TM
takes a minute, all of it CPU work that would hold up the window."""

import argparse
import json
import logging
import os
import sys
from os import path
from sqlite3 import dbapi2

from virtaal.support import poedittm, tmdb


def lokalize_databases(directory):
    """The translation memories Lokalize keeps in C{directory}."""
    # Each configured TM in Lokalize is a "<name>.db" sqlite file
    # directly under this directory (see src/tm/dbfilesmodel.cpp and
    # the TM_DATABASE_EXTENSION/REMOTETM_DATABASE_EXTENSION macros in
    # src/tm/jobs.h upstream) - "*-journal.db" is sqlite's own journal
    # file, not a database, and "*.remotedb" just points at a remote
    # TM server, with nothing local to read.
    if not path.isdir(directory):
        return []
    found = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith('.db') or name.endswith('-journal.db'):
            continue
        filename = path.join(directory, name)
        if path.isfile(filename):
            found.append(filename)
    return found


def read_lokalize(filename, default_target):
    """The units of the Lokalize TM at C{filename}, with its source and
    target language: C{(units, source_lang, target_lang)}."""
    connection = dbapi2.connect(filename)
    cursor = connection.cursor()
    try:
        # tm_config holds one row per (key, value): key 2 is the
        # source language code, key 3 the target - see setConfig()/
        # getConfig() in src/tm/jobs.cpp upstream. Older/emptied
        # databases may not have it, hence the fallback below.
        cursor.execute("SELECT value FROM tm_config WHERE key = 2;")
        row = cursor.fetchone()
        source_lang = row[0] if row else "en"
        cursor.execute("SELECT value FROM tm_config WHERE key = 3;")
        row = cursor.fetchone()
        target_lang = row[0] if row else default_target

        # Lokalize normalizes its schema across source_strings/
        # target_strings/main (foreign keys), not a single flat table -
        # see initSqliteDb() in src/tm/jobs.cpp upstream.
        cursor.execute("""
            SELECT main.rowid, source_strings.source, target_strings.target
            FROM main
            JOIN source_strings ON main.source = source_strings.id
            JOIN target_strings ON main.target = target_strings.id;
        """)
        # Keyed by Lokalize's row: one source can have several targets.
        units = [
            {"source": source, "target": target, "context": "", "key": str(rowid)}
            for rowid, source, target in cursor
        ]
    finally:
        connection.close()
    return units, source_lang, target_lang


def read_poedit(directory):
    """The translation memory of Poedit 2 and later in C{directory}, as
    L{tmdb.TMDB.import_pairs} takes it. (Poedit 1's and KBabel's were
    Berkeley DB files, which Python 3 can't read.)

    @raise poedittm.PoeditTMError: if it can't be read."""
    pairs = {}
    for entry in poedittm.read_entries(directory):
        pairs.setdefault((entry.source_lang, entry.target_lang), []).append(
            {
                "source": entry.source,
                "target": entry.target,
                "key": entry.uuid or "\0".join(entry[:4]),
            }
        )
    return pairs


def import_all(db, lokalize, poedit_dir, default_target):
    """Import the Lokalize TMs at the paths in C{lokalize} and Poedit's
    in C{poedit_dir} (if given) into the L{tmdb.TMDB} C{db}.

    @return: a report: C{added}, the translations new to C{db};
        C{imported}, the paths of the TMs that had translations;
        C{failed}, those that couldn't be read or imported; and
        C{poedit_unreadable}, whether Poedit's couldn't be read."""
    report = {"added": 0, "imported": [], "failed": [], "poedit_unreadable": False}

    def add(filename, counts):
        report["imported"].append(filename)
        if counts:
            report["added"] += counts["added"] + counts["replaced"]

    for filename in lokalize:
        try:
            units, source_lang, target_lang = read_lokalize(filename, default_target)
            if units:
                add(
                    filename,
                    db.sync_store(
                        path.realpath(filename),
                        units,
                        source_lang,
                        target_lang,
                        kind=tmdb.STORE_IMPORTED,
                    ),
                )
        except dbapi2.Error as e:
            logging.warning("Can't import Lokalize's translation memory %s: %s", filename, e)
            report["failed"].append(filename)

    if poedit_dir:
        try:
            pairs = read_poedit(poedit_dir)
        except poedittm.PoeditTMError as e:
            logging.warning("Can't read Poedit's translation memory: %s", e)
            report["poedit_unreadable"] = True
        else:
            try:
                if pairs:
                    add(poedit_dir, db.import_pairs(path.realpath(poedit_dir), pairs))
            except dbapi2.Error as e:
                logging.warning("Can't import Poedit's translation memory: %s", e)
                report["failed"].append(poedit_dir)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tmdb", help="the local TM's database")
    parser.add_argument("target", help="the target language of a Lokalize TM that has none")
    parser.add_argument("--poedit", help="Poedit's translation memory directory")
    parser.add_argument(
        "--lokalize", action="append", default=[], help="a Lokalize translation memory"
    )
    args = parser.parse_args(argv)
    report = import_all(tmdb.TMDB(args.tmdb), args.lokalize, args.poedit, args.target)
    json.dump(report, sys.stdout)


if __name__ == "__main__":
    main()
