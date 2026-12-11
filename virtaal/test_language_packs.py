#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib.util
import os

import pytest

from virtaal.support.libi18n.lite import read_linguas

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "devsupport", "packaging", "linux", "language_packs.py")


@pytest.fixture(scope="module")
def language_packs():
    spec = importlib.util.spec_from_file_location("language_packs", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_shipped_language_is_listed(language_packs):
    # The AppImage build stops on an unlisted language.
    languages = read_linguas(os.path.join(ROOT, "po", "LINGUAS"))
    assert [lang for lang in languages if lang not in language_packs.PACKS] == []


def test_packs_maps_regional_codes_and_skips_languages_without_one(language_packs):
    assert language_packs.packs(["pt", "pt_BR", "zh_CN", "co"]) == ["pt", "zh-hans"]


def test_packs_exits_on_an_unlisted_language(language_packs):
    with pytest.raises(SystemExit, match="xx"):
        language_packs.packs(["af", "xx"])


def test_missing_accepts_the_fallback_languages_catalogs(language_packs):
    bundled = [
        "share/locale/af/LC_MESSAGES/gtk30.mo",
        "share/locale/bn/LC_MESSAGES/gtk30.mo",
        "share/locale/bn/LC_MESSAGES/glib20.mo",
    ]
    assert language_packs.missing(["af", "bn_IN", "co"], bundled) == [("af", "glib20")]
