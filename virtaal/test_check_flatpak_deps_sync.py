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
    "check_flatpak_deps_sync.py",
)

PYPROJECT = """\
[project]
dependencies = [
    # A comment with "quotes" and Virtaal's apostrophe.
    "translate-toolkit[levenshtein]==3.20.6",
    "lxml==6.2.1",
    "babel==2.18.0",
]

[project.optional-dependencies]
spellcheck = ["pyenchant==3.3.0"]
"""

DEPS_YAML = """\
modules:
  - name: python3-translate-toolkit
    sources:
      - type: file
        url: https://files.pythonhosted.org/packages/aa/translate_toolkit-3.20.6-py3-none-any.whl
      - type: file
        url: https://files.pythonhosted.org/packages/bb/lxml-6.2.1.tar.gz
      - type: file
        url: https://files.pythonhosted.org/packages/cc/regex-2026.1.1-cp314-cp314-manylinux_2_17_x86_64.whl
  - name: python3-lxml
    sources: []
  - name: python3-babel
    sources:
      - type: file
        url: https://files.pythonhosted.org/packages/dd/babel-2.17.0-py3-none-any.whl
"""


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_flatpak_deps_sync", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_pin_with_an_extra_counts(check):
    assert check.pyproject_dependency_names(PYPROJECT) == ["translate-toolkit", "lxml", "babel"]


def test_a_pin_with_an_extra_is_version_checked(check):
    assert check.pyproject_pins(PYPROJECT, (3, 14))["translate-toolkit"] == (
        "translate-toolkit",
        "3.20.6",
    )


def test_a_bundled_version_other_than_the_pin_is_reported(check):
    assert check.version_mismatches(PYPROJECT, DEPS_YAML) == [("babel", "2.18.0", ["2.17.0"])]


@pytest.mark.parametrize(
    "layout",
    [
        'dependencies = ["translate-toolkit[levenshtein]==3.20.6", "lxml==6.2.1"]\n',
        'dependencies = [\n    "translate-toolkit[levenshtein]==3.20.6",\n    "lxml==6.2.1",\n    ]\n',
    ],
    ids=["inline", "indented-bracket"],
)
def test_any_valid_toml_list_layout_is_read(check, layout):
    assert check.pyproject_dependency_names("[project]\n" + layout) == ["translate-toolkit", "lxml"]


def test_a_missing_dependencies_list_is_an_error(check):
    with pytest.raises(ValueError):
        check.pyproject_requirements("[project]\nname = 'virtaal'\n")


UV_LOCK = """\
version = 1

[[package]]
name = "translate-toolkit"
version = "3.20.6"

[[package]]
name = "regex"
version = "2026.1.2"

[[package]]
name = "lxml"
version = "6.2.1"

[[package]]
name = "virtaal"
source = { editable = "." }
"""


def test_a_bundled_package_at_a_version_uv_lock_lacks_is_reported(check):
    assert check.lock_mismatches(UV_LOCK, DEPS_YAML) == [("regex", ["2026.1.1"], ["2026.1.2"])]


def test_a_package_uv_lock_doesnt_list_is_a_build_tool(check):
    assert check.lock_mismatches(UV_LOCK.replace('"regex"', '"cmake"'), DEPS_YAML) == []


def test_only_the_lock_entry_for_the_flatpaks_python_counts(check):
    forked = UV_LOCK.replace(
        '[[package]]\nname = "regex"\nversion = "2026.1.2"\n',
        '[[package]]\nname = "regex"\nversion = "2026.1.1"\n'
        'resolution-markers = ["python_full_version < \'3.12\'"]\n\n'
        '[[package]]\nname = "regex"\nversion = "2026.1.2"\n'
        'resolution-markers = ["python_full_version >= \'3.12\'"]\n',
    )
    assert check.lock_mismatches(forked, DEPS_YAML) == [("regex", ["2026.1.1"], ["2026.1.2"])]


def test_an_unsupported_resolution_marker_is_an_error(check):
    with pytest.raises(ValueError):
        check.resolution_marker_applies("sys_platform == 'linux'", (3, 14))
