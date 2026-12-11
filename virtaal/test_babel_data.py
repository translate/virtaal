#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import gettext
import glob
import importlib.util
import os
import shutil

import pytest
from babel import localedata
from translate.lang.data import simplify_to_common

from virtaal.common import pan_app
from virtaal.support.libi18n.numbers import (
    format_number,
    format_percent,
    format_size,
    ui_locale,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING_DIR = os.path.join(ROOT, "devsupport", "packaging")
PO_DIR = os.path.join(ROOT, "po")


def _babel_data():
    spec = importlib.util.spec_from_file_location(
        "babel_data", os.path.join(PACKAGING_DIR, "babel_data.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_ui_locale_names_include_each_languages_parents(tmp_path):
    for lang in ("pt_BR", "zh_CN", "sr@latin"):
        (tmp_path / (lang + ".po")).write_text("")

    names = _babel_data().ui_locale_names(str(tmp_path))

    assert {"pt_BR", "pt", "zh_Hans_CN", "zh_Hans", "zh", "sr_Latn", "root"} <= names
    assert "de" not in names


def test_trim_drops_only_unused_babel_locale_files(tmp_path):
    (tmp_path / "de.po").write_text("")
    datas = [
        ("babel/locale-data/de.dat", "/src/de.dat", "DATA"),
        ("babel/locale-data/root.dat", "/src/root.dat", "DATA"),
        ("babel/locale-data/fr.dat", "/src/fr.dat", "DATA"),
        ("babel/global.dat", "/src/global.dat", "DATA"),
        ("share/virtaal/virtaal.ui", "/src/virtaal.ui", "DATA"),
    ]

    kept = [dest for dest, _src, _kind in _babel_data().trim(datas, str(tmp_path))]

    assert kept == [
        "babel/locale-data/de.dat",
        "babel/locale-data/root.dat",
        "babel/global.dat",
        "share/virtaal/virtaal.ui",
    ]


@pytest.fixture
def trimmed_babel(tmp_path, monkeypatch):
    """Babel's locale data trimmed the way the PyInstaller bundles trim it."""
    every_locale = localedata.locale_identifiers()
    data_dir = tmp_path / "locale-data"
    data_dir.mkdir()
    for name in _babel_data().ui_locale_names(PO_DIR):
        shutil.copy(localedata.resolve_locale_filename(name), data_dir)
    monkeypatch.setattr(localedata, "_dirname", str(data_dir))
    localedata._cache.clear()
    localedata.locale_identifiers.cache_clear()
    yield every_locale
    localedata._cache.clear()
    localedata.locale_identifiers.cache_clear()


@pytest.mark.parametrize(
    "lang, number, percent, size",
    [
        ("es_AR", "1.234.567", "25,0\xa0%", "5,2 MB"),
        ("pt_PT", "1.234.567", "25,0%", "5,2 MB"),
    ],
)
def test_trimmed_bundle_formats_regional_codes_in_their_language(
    trimmed_babel, monkeypatch, lang, number, percent, size
):
    monkeypatch.setattr(pan_app, "ui_language", lang)

    assert (format_number(1234567), format_percent(0.25), format_size(5_242_880)) == (
        number,
        percent,
        size,
    )


@pytest.mark.parametrize(
    "lang, expected",
    [
        ("es_AR", "es"),
        ("pt_PT", "pt"),
        ("fr_CA", "fr"),
        ("sr_RS@latin", "sr"),
        ("sr_Latn_RS", "sr"),
        ("ca_AD@valencia", "ca"),
        ("ach_UG", "root"),
        ("xx_YY@latin", "root"),
    ],
)
def test_trimmed_bundle_falls_back_to_the_language(trimmed_babel, lang, expected):
    locale = ui_locale(lang)

    assert (locale.language if str(locale) != "root" else "root") == expected


def test_trimmed_bundle_keeps_the_language_of_every_catalog_gettext_picks(trimmed_babel, tmp_path):
    """Every system locale or --lang code whose catalog gettext finds
    formats numbers in that catalog's language."""
    po_codes = [
        os.path.basename(path)[: -len(".po")] for path in glob.glob(os.path.join(PO_DIR, "*.po"))
    ]
    localedir = tmp_path / "locale"
    for code in po_codes:
        (localedir / code / "LC_MESSAGES").mkdir(parents=True)
        (localedir / code / "LC_MESSAGES" / "virtaal.mo").write_bytes(b"")
    regional = {
        code + "@" + modifier for code in trimmed_babel for modifier in ("latin", "valencia")
    }
    wrong = {}
    for lang in (
        set(trimmed_babel) | {simplify_to_common(code) for code in trimmed_babel} | regional
    ):
        found = gettext.find("virtaal", str(localedir), languages=[lang])
        if not found:
            continue
        catalog = os.path.basename(os.path.dirname(os.path.dirname(found)))
        expected = ui_locale(catalog)
        locale = ui_locale(lang)
        if str(expected) != "root" and locale.language != expected.language:
            wrong[lang] = str(locale)

    assert not wrong
