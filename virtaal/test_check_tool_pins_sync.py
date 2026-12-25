#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib.util
import os
import re

import pytest

SCRIPT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "devsupport",
    "check_tool_pins_sync.py",
)

PRE_COMMIT = """\
repos:
  - repo: https://github.com/astral-sh/uv-pre-commit
    rev: 0.13.16
    hooks:
      - id: uv-lock

  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.17.8
    hooks:
      - id: ruff-check
"""

WORKFLOW = """\
jobs:
  a:
    steps:
      - uses: astral-sh/setup-uv@36300bab  # v10.4.2
      # A comment at the step's indent.
        with:
          version: "0.13.16"
          python-version: "3.14"
  b:
    steps:
      - uses: astral-sh/setup-uv@36300bab  # v10.4.2
      - name: Next step
        with:
          version: "9.9.9"
"""


@pytest.fixture(scope="module")
def check():
    spec = importlib.util.spec_from_file_location("check_tool_pins_sync", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_a_hook_rev_drops_its_leading_v(check):
    assert check.hook_rev(PRE_COMMIT, "https://github.com/astral-sh/ruff-pre-commit") == "0.17.8"
    assert check.hook_rev(PRE_COMMIT, "https://github.com/astral-sh/uv-pre-commit") == "0.13.16"


def test_a_missing_hook_is_an_error(check):
    with pytest.raises(ValueError):
        check.hook_rev(PRE_COMMIT, "https://github.com/astral-sh/ty-pre-commit")


def test_the_group_pin_is_read(check):
    pyproject = '[dependency-groups]\nlint = ["prek==0.6.1", "ruff==0.17.8"]\n'

    assert check.group_pin(pyproject, "lint", "ruff") == "0.17.8"


def test_the_locked_version_is_read(check):
    lock = '[[package]]\nname = "ruff"\nversion = "0.17.8"\n\n[[package]]\nname = "uv"\nversion = "1"\n'

    assert check.locked_version(lock, "ruff") == "0.17.8"


def test_a_setup_uv_with_no_version_counts_as_unpinned(check):
    # The second step's version: belongs to the step after it.
    assert check.setup_uv_versions(WORKFLOW) == ["0.13.16", None]


def test_asdf_uv_versions_are_read(check):
    text = "    - asdf install uv 0.13.16\n    - asdf global uv 0.13.16\n"

    assert check.asdf_uv_versions(text) == ["0.13.16", "0.13.16"]


def test_matching_pins_pass(check, capsys):
    assert check.report("ruff", [("a", "0.17.8"), ("b", "0.17.8")]) == 0
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "pins",
    [
        [("a", "0.17.8"), ("b", "0.17.7")],
        [("a", "0.13.16"), ("b", None)],
    ],
)
def test_differing_or_missing_pins_fail(check, capsys, pins):
    assert check.report("uv", pins) == 1
    assert "uv is pinned to different versions" in capsys.readouterr().out


def test_every_place_in_the_repository_is_found(check):
    # Whether they agree is the pre-commit hook's job.
    assert {place for place, _ in check.ruff_pins()} == {
        ".pre-commit-config.yaml",
        "pyproject.toml",
        "uv.lock",
    }
    root = os.path.dirname(SCRIPT)
    setup_uv_steps = []
    for directory, _, files in os.walk(os.path.join(root, "..", ".github")):
        for name in files:
            if name.endswith((".yml", ".yaml")):
                with open(os.path.join(directory, name), encoding="utf-8") as f:
                    setup_uv_steps += re.findall(r"uses:\s*astral-sh/setup-uv@", f.read())
    places = [place for place, _ in check.uv_pins()]
    assert places.count(".pre-commit-config.yaml") == 1
    assert places.count(".readthedocs.yaml") == 2
    assert len(places) - 3 == len(setup_uv_steps) > 0
