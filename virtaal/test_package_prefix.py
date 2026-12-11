#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import importlib.util
import os
from pathlib import Path

import pytest

PACKAGING_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "devsupport", "packaging", "macos"
)
MACPORTS_PYTHON = "/opt/local/Library/Frameworks/Python.framework/Versions/3.14"
HOMEBREW_PYTHON = "/opt/homebrew/opt/python@3.14/Frameworks/Python.framework/Versions/3.14"


@pytest.fixture
def package_prefix():
    spec = importlib.util.spec_from_file_location(
        "package_prefix", os.path.join(PACKAGING_DIR, "package_prefix.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fake_brew(formula):
    return Path("/opt/homebrew/opt") / formula


@pytest.mark.parametrize(
    ("base_prefix", "expected"),
    [(MACPORTS_PYTHON, "macports"), (HOMEBREW_PYTHON, "homebrew"), ("/usr/local", "homebrew")],
)
def test_manager_follows_the_building_python(package_prefix, base_prefix, expected):
    assert package_prefix.manager({}, base_prefix) == expected


def test_manager_environment_overrides_the_python(package_prefix):
    environ = {"VIRTAAL_MACOS_PACKAGES": "macports"}
    assert package_prefix.manager(environ, HOMEBREW_PYTHON) == "macports"


def test_manager_rejects_an_unknown_name(package_prefix):
    with pytest.raises(SystemExit):
        package_prefix.manager({"VIRTAAL_MACOS_PACKAGES": "fink"}, HOMEBREW_PYTHON)


def test_homebrew_paths(package_prefix):
    packages = package_prefix.Packages("homebrew", fake_brew)
    assert packages.prefix("gettext") == Path("/opt/homebrew/opt/gettext")
    assert packages.gtkmac_locale_dir() == Path(
        "/opt/homebrew/opt/gtk-mac-integration/share/locale"
    )
    assert packages.query_loaders() == Path(
        "/opt/homebrew/opt/gdk-pixbuf/bin/gdk-pixbuf-query-loaders"
    )
    assert packages.library_roots == ("/opt/homebrew/", "/usr/local/")
    assert packages.install_hint("librsvg") == "brew install librsvg"


def test_macports_paths(package_prefix):
    packages = package_prefix.Packages("macports", fake_brew)
    assert packages.prefix("gettext") == Path("/opt/local")
    assert packages.gtkmac_locale_dir() == Path("/opt/local/share/gtkmacintegration-gtk3/locale")
    assert packages.query_loaders() == Path("/opt/local/bin/gdk-pixbuf-query-loaders")
    # The runner's Homebrew in /usr/local mustn't count as MacPorts'.
    assert packages.library_roots == ("/opt/local/",)
    assert packages.install_hint("librsvg") == "sudo port install librsvg"


@pytest.mark.parametrize("name", ["libpixbufloader_svg.so", "libpixbufloader-svg.so"])
def test_svg_loader_takes_either_name(package_prefix, tmp_path, name):
    loaders = tmp_path / "lib" / "gdk-pixbuf-2.0" / "2.10.0" / "loaders"
    loaders.mkdir(parents=True)
    (loaders / name).touch()
    packages = package_prefix.Packages("homebrew", lambda formula: tmp_path)
    assert packages.svg_loader() == loaders / name


def test_brew_prefix_failure_names_the_formula(package_prefix, monkeypatch):
    def missing_brew(*args, **kwargs):
        raise FileNotFoundError("brew")

    monkeypatch.setattr(package_prefix.subprocess, "run", missing_brew)
    with pytest.raises(SystemExit, match="brew --prefix gettext failed"):
        package_prefix.Packages("homebrew").prefix("gettext")


def test_pkg_config_path(package_prefix):
    packages = package_prefix.Packages("homebrew", fake_brew)
    assert package_prefix.pkg_config_path(packages, "glib", "hunspell") == (
        "/opt/homebrew/opt/glib/lib/pkgconfig:/opt/homebrew/opt/hunspell/lib/pkgconfig"
    )
