#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib.util
import os

import pytest

SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "devsupport",
    "packaging",
    "flatpak",
    "trim_data.py",
)


@pytest.fixture
def trim():
    spec = importlib.util.spec_from_file_location("trim_data", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _touch(root, *paths):
    for path in paths:
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text("")


def test_unused_files_are_the_pycountry_files_virtaal_never_reads(trim, tmp_path):
    _touch(
        tmp_path,
        "pycountry/locales/de/LC_MESSAGES/iso639-3.mo",
        "pycountry/locales/de/LC_MESSAGES/iso3166-2.mo",
        "pycountry/databases/iso639-3.json",
        "pycountry/databases/iso4217.json",
        "pycountry/__init__.py",
    )

    unused = [path.relative_to(tmp_path).as_posix() for path in trim.unused_files(tmp_path)]

    assert unused == [
        "pycountry/databases/iso4217.json",
        "pycountry/locales/de/LC_MESSAGES/iso3166-2.mo",
    ]


def test_main_refuses_a_pycountry_outside_the_prefix(trim, tmp_path):
    with pytest.raises(SystemExit, match="isn't installed under"):
        trim.main([str(tmp_path)])
