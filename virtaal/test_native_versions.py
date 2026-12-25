#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib.util
import os
import re
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGING = os.path.join(ROOT, "devsupport", "packaging")


@pytest.fixture(scope="module")
def nv():
    spec = importlib.util.spec_from_file_location(
        "native_versions", os.path.join(PACKAGING, "native_versions.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_every_pin_loads_with_a_version(nv):
    pins = nv.load()
    assert pins
    for name, pin in pins.items():
        assert re.fullmatch(r"[0-9.]+", pin["version"]), name


def test_get_prints_a_pin_value(nv, capsys):
    nv.main(["get", "enchant", "version"])
    assert capsys.readouterr().out == nv.load()["enchant"]["version"] + "\n"


def test_the_flatpak_builds_the_pinned_gtkspell3(nv):
    # The Flathub copy of the manifest can't read native-versions.toml.
    pin = nv.load()["gtkspell3"]
    with open(
        os.path.join(PACKAGING, "flatpak", "io.github.translate.Virtaal.yml"), encoding="utf-8"
    ) as f:
        manifest = f.read()
    source = re.search(r"url: (\S*/gtkspell3-(\S+)\.tar\.xz)\n\s+sha256: (\w+)", manifest)
    assert source.group(2, 3) == (pin["version"], pin["sha256"])


def test_each_pinned_checksum_is_written_once(nv):
    """Build scripts and workflows read native-versions.toml rather than
    repeating a pin; only the Flatpak manifest has its own copy."""
    allowed = {
        "devsupport/packaging/native-versions.toml",
        "devsupport/packaging/flatpak/io.github.translate.Virtaal.yml",
    }
    try:
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True)
    except OSError:
        listed = None
    if not listed or listed.returncode:
        pytest.skip("not a git checkout")
    files = listed.stdout.decode("utf-8").split("\0")
    checksums = {
        value
        for pin in nv.load().values()
        for key, value in pin.items()
        if key.startswith("sha256")
    }
    found = []
    for name in files:
        path = os.path.join(ROOT, name)
        # A submodule is listed as a directory.
        if not name or name in allowed or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                text = f.read()
        except UnicodeDecodeError:
            continue
        found += [(name, checksum) for checksum in checksums if checksum in text]
    assert found == []
