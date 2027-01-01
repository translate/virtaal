#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import codecs
import subprocess
import sys

import pytest
from translate.storage import lisa, tmx

from virtaal.support import statsdb, tmx_compat

TMX = b"""<?xml version="1.0" encoding="utf-8"?>
<tmx version="1.4"><header creationtool="x" creationtoolversion="1"
  segtype="sentence" o-tmf="x" adminlang="en-US" srclang="%s"
  datatype="plaintext"/><body>
<tu><tuv xml:lang="en-US"><seg>Hello world</seg></tuv>
<tuv xml:lang="de-DE"><seg>Hallo Welt</seg></tuv></tu>
</body></tmx>"""


def _unit(srclang):
    return tmx.tmxfile.parsestring(TMX % srclang).units[0]


@pytest.mark.skipif(
    not hasattr(lisa, "MultilingualLISAunit"),
    reason="translate-toolkit before 3.18 ignores the header's srclang",
)
def test_translate_toolkit_still_finds_no_source_for_an_unknown_srclang():
    # Once this fails translate-toolkit falls back by itself, and
    # tmx_compat can go.
    assert tmx_compat._get_source_dom(_unit(b"en-GB")) is None


def test_a_srclang_no_tuv_has_takes_the_first_tuv_as_source():
    unit = _unit(b"en-GB")

    assert unit.source == "Hello world"
    assert unit.target == "Hallo Welt"
    assert unit.istranslatable()


def test_a_new_target_goes_in_the_second_tuv():
    unit = _unit(b"en-GB")

    unit.target = "Guten Tag"

    reopened = tmx.tmxfile.parsestring(bytes(unit._store)).units[0]
    assert (reopened.source, reopened.target) == ("Hello world", "Guten Tag")


def test_the_stats_count_the_unit(tmp_path):
    path = tmp_path / "workbench.tmx"
    path.write_bytes(TMX % b"en-GB")

    totals = statsdb.StatsCache(str(tmp_path / "stats.db")).filetotals(str(path))

    assert totals["translatedsourcewords"] == 2


TMX_1_1 = b"""<?xml version="1.0" encoding="utf-8"?>
<tmx version="1.1"><header creationtool="x" creationtoolversion="1"
  segtype="sentence" o-tmf="x" adminlang="en" srclang="EN"
  datatype="plaintext"/><body>
<tu><tuv lang="EN" creationid="jan"><seg>Open</seg></tuv>
<tuv lang="AF" creationid="jan"><seg>Oop</seg></tuv>
<tuv lang="DE"><seg>\xc3\x96ffnen</seg></tuv></tu>
<tu><tuv lang="EN"><seg>Close</seg></tuv></tu>
</body></tmx>"""


def test_a_tmx_1_1_tuv_has_the_language_its_lang_gives():
    unit = tmx.tmxfile.parsestring(TMX_1_1).units[0]

    assert (unit.source, unit.gettarget("AF"), unit.gettarget("DE")) == ("Open", "Oop", "\xd6ffnen")


def test_a_tmx_1_1_file_is_saved_with_lang():
    store = tmx.tmxfile.parsestring(TMX_1_1)
    store.settargetlanguage("AF")
    store.units[1].target = "Sluit"

    saved = bytes(store)

    assert b"xml:lang" not in saved
    assert b'<tuv lang="EN" creationid="jan">' in saved
    assert b'<tuv lang="AF"><seg>Sluit</seg></tuv>' in saved
    # Saving leaves the open file as it was.
    assert store.units[0].gettarget("AF") == "Oop"


def test_a_tmx_1_4_file_keeps_xml_lang():
    store = tmx.tmxfile.parsestring(TMX % b"en-US")

    assert b'<tuv xml:lang="de-DE">' in bytes(store)


def test_the_tm_server_reads_tmx_1_1_languages():
    # The TM server's process imports tmdb, not statsdb or storemodel.
    code = (
        "import sys; from virtaal.support import tmserver, tmdb; "
        "from translate.storage import tmx; "
        "unit = tmx.tmxfile.parsestring(sys.stdin.buffer.read()).units[0]; "
        "print(sorted(langs[1] for langs, *_ in tmdb.unit_translations(unit)))"
    )

    out = subprocess.run(
        [sys.executable, "-c", code], input=TMX_1_1, capture_output=True, check=True
    ).stdout

    assert out.decode().strip() == "['AF', 'DE']"


def test_a_utf16_tmx_stays_utf16_with_tmx_compat_imported_first():
    # tmx_compat's parse and save call the base class's as lisa_compat
    # patches them, whichever module is imported first.
    code = (
        "import codecs, sys; from virtaal.support import tmx_compat, lisa_compat; "
        "from translate.storage import tmx; "
        "data = codecs.BOM_UTF16_LE + sys.stdin.read().encode('utf-16-le'); "
        "sys.stdout.buffer.write(bytes(tmx.tmxfile.parsestring(data))[:2])"
    )
    text = (TMX % b"en-US").decode().replace(' encoding="utf-8"', "")

    out = subprocess.run(
        [sys.executable, "-c", code], input=text.encode(), capture_output=True, check=True
    ).stdout

    assert out == codecs.BOM_UTF16_LE


def test_a_save_of_tmxfiles_own_is_used(monkeypatch):
    # For a translate-toolkit whose tmxfile has its own serialize.
    monkeypatch.setitem(tmx_compat._OWN, "serialize", lambda self, out: out.write(b"own"))

    assert bytes(tmx.tmxfile.parsestring(TMX % b"en-US")) == b"own"
