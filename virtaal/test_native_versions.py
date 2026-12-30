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


def _release(tag, draft=False, prerelease=False):
    return {"tag_name": tag, "draft": draft, "prerelease": prerelease}


def test_every_pin_loads_with_a_version(nv):
    pins = nv.load()
    assert pins
    for name, pin in pins.items():
        assert nv.version_key(pin["version"]), name


def test_a_pin_needs_a_numeric_version(nv, tmp_path):
    path = tmp_path / "pins.toml"
    path.write_text('[x]\nversion = "2.9.0rc1"\nupstream = "github:a/x"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="not numbers and dots"):
        nv.load(path)


def test_a_pin_needs_a_known_upstream_unless_held(nv, tmp_path):
    path = tmp_path / "pins.toml"
    path.write_text('[x]\nversion = "1.0"\nupstream = "sourceforge:x"\n', encoding="utf-8")
    with pytest.raises(ValueError, match="unknown upstream"):
        nv.load(path)
    path.write_text(
        '[x]\nversion = "1.0"\nupstream = "sourceforge:x"\nheld = "why"\n', encoding="utf-8"
    )
    assert nv.load(path)["x"]["held"] == "why"


def test_uv_and_ruff_versions_come_from_their_tool_pins(nv, tmp_path):
    path = tmp_path / "pins.toml"
    path.write_text(
        '[uv]\nversion-from = "tool-pins"\nupstream = "github:astral-sh/uv"\n', encoding="utf-8"
    )
    assert nv.load(path, {"uv": "0.14.0"}.__getitem__)["uv"]["version"] == "0.14.0"


def test_tool_version_reads_the_pre_commit_hook(nv):
    with open(os.path.join(ROOT, ".pre-commit-config.yaml"), encoding="utf-8") as f:
        config = f.read()
    rev = re.search(r"astral-sh/uv-pre-commit\n\s+rev: (\S+)", config).group(1)
    assert nv.tool_version("uv") == rev


def test_get_prints_a_pin_value(nv, capsys):
    nv.main(["get", "enchant", "version"])
    assert capsys.readouterr().out == nv.load()["enchant"]["version"] + "\n"


def test_newest_compares_numbers_and_skips_other_tags(nv):
    assert nv.newest(["v1.7.10", "v1.7.9", "continuous", "v1.8.0-rc1"]) == "1.7.10"
    assert nv.newest(["continuous"]) is None


def test_latest_github_skips_drafts_prereleases_and_continuous_builds(nv):
    releases = [
        _release("continuous"),
        _release("v2.9.0", prerelease=True),
        _release("v3.0.0", draft=True),
        _release("v2.8.22"),
        _release("v2.8.21"),
    ]
    urls = []

    def get_json(url, token=None):
        urls.append(url)
        return releases

    assert nv.latest_github("rrthomas/enchant", get_json) == "2.8.22"
    assert urls == ["https://api.github.com/repos/rrthomas/enchant/releases?per_page=50"]


def test_latest_github_reads_expat_style_tags(nv):
    releases = [_release("R_2_10_0"), _release("R_2_11_0"), _release("R_2_9_0")]
    assert nv.latest_github("libexpat/libexpat", lambda url, token=None: releases) == "2.11.0"
    assert nv.tag_version("v2.8.22") == "v2.8.22"


def test_latest_gnome_reads_the_module_cache(nv):
    cache = [4, {}, {"adwaita-icon-theme-legacy": ["46.0", "46.2", "46.10.beta"]}, []]
    assert nv.latest_gnome("adwaita-icon-theme-legacy", lambda url: cache) == "46.2"


def test_compare_lists_pins_behind_and_held_ones_without_looking_them_up(nv):
    pins = {
        "old": {"version": "1.2", "upstream": "github:a/old", "note": "Move it"},
        "current": {"version": "2.0", "upstream": "github:a/current"},
        "kept": {"version": "0.1", "upstream": "github:a/kept", "held": "Distro's"},
    }
    latest = {"a/old": "1.10", "a/current": "2.0"}
    behind, held = nv.compare(pins, {"github": latest.__getitem__})
    assert behind == [("old", "1.2", "1.10", "Move it")]
    assert held == [("kept", "0.1", "Distro's")]


def test_compare_fails_when_an_upstream_has_no_release(nv):
    pins = {"x": {"version": "1.0", "upstream": "github:a/x"}}
    with pytest.raises(ValueError, match="no release"):
        nv.compare(pins, {"github": lambda where: None})


def test_report_tables_the_pins_behind_and_lists_held_ones(nv):
    body = nv.report(
        [("enchant", "2.8.21", "2.8.22", None), ("uv", "0.1", "0.2", "Move every pin")],
        [("gtkspell3", "3.0.10", "Unmaintained")],
        "https://github.com/o/r/actions/runs/1",
    )
    assert "| enchant | 2.8.21 | 2.8.22 |" in body
    assert "| uv | 0.1 | 0.2 |" in body
    assert "- uv: Move every pin" in body
    assert "- gtkspell3 3.0.10: Unmaintained" in body
    assert body.endswith("From https://github.com/o/r/actions/runs/1.\n")


def test_report_writes_the_body_and_the_count(nv, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(nv, "compare", lambda pins: ([("a", "1", "2", None)], []))
    monkeypatch.delenv("GITHUB_RUN_ID", raising=False)
    nv.main(["report", str(tmp_path / "body.md")])
    assert capsys.readouterr().out == "behind=1\n"
    assert "| a | 1 | 2 |" in (tmp_path / "body.md").read_text(encoding="utf-8")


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
