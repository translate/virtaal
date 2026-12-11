#!/usr/bin/env python
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Where the GTK stack the app bundles is installed: Homebrew or MacPorts.

The package manager is VIRTAAL_MACOS_PACKAGES ("homebrew" or "macports")
when set, otherwise the one the running Python comes from: a machine can
have both installed.

    package_prefix.py pkg-config-path PACKAGE...
"""

import os
import subprocess
import sys
from pathlib import Path

MACPORTS_PREFIX = Path("/opt/local")


def manager(environ=None, base_prefix=None):
    environ = os.environ if environ is None else environ
    chosen = environ.get("VIRTAAL_MACOS_PACKAGES")
    if chosen:
        if chosen not in ("homebrew", "macports"):
            raise SystemExit("VIRTAAL_MACOS_PACKAGES must be homebrew or macports: %s" % chosen)
        return chosen
    base_prefix = Path(sys.base_prefix if base_prefix is None else base_prefix)
    return "macports" if MACPORTS_PREFIX in base_prefix.parents else "homebrew"


class Packages:
    """Paths into one package manager's installed packages.

    Package names are Homebrew's formula names.
    """

    def __init__(self, name=None, brew_prefix=None):
        self.name = name or manager()
        self._brew_prefix = brew_prefix or _brew_prefix

    def prefix(self, package):
        if self.name == "macports":
            return MACPORTS_PREFIX
        return self._brew_prefix(package)

    @property
    def library_roots(self):
        """Where this manager's shared libraries live."""
        if self.name == "macports":
            return (MACPORTS_PREFIX.as_posix() + "/",)
        return ("/opt/homebrew/", "/usr/local/")

    def gtkmac_locale_dir(self):
        if self.name == "macports":
            return MACPORTS_PREFIX / "share" / "gtkmacintegration-gtk3" / "locale"
        return self.prefix("gtk-mac-integration") / "share" / "locale"

    def svg_loader(self):
        loaders = self.prefix("librsvg") / "lib" / "gdk-pixbuf-2.0" / "2.10.0" / "loaders"
        for name in ("libpixbufloader_svg.so", "libpixbufloader-svg.so"):
            if (loaders / name).exists():
                return loaders / name
        return loaders / "libpixbufloader_svg.so"

    def query_loaders(self):
        return self.prefix("gdk-pixbuf") / "bin" / "gdk-pixbuf-query-loaders"

    def install_hint(self, *packages):
        if self.name == "macports":
            return "sudo port install " + " ".join(packages)
        return "brew install " + " ".join(packages)


def _brew_prefix(formula):
    try:
        return Path(
            subprocess.run(
                ["brew", "--prefix", formula],
                capture_output=True,
                text=True,
                check=True,
            ).stdout.strip()
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(
            "brew --prefix %s failed (%s); for MacPorts set VIRTAAL_MACOS_PACKAGES=macports"
            % (formula, error)
        ) from error


def pkg_config_path(packages, *names):
    return ":".join((packages.prefix(name) / "lib" / "pkgconfig").as_posix() for name in names)


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "pkg-config-path":
        raise SystemExit(__doc__.strip().splitlines()[-1].strip())
    print(pkg_config_path(Packages(), *sys.argv[2:]))
