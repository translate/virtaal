#!/usr/bin/env python3
#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Removes the pycountry files the installed app never reads, as the
PyInstaller builds leave them out.

  trim_data.py PREFIX"""

import sys
from pathlib import Path

import pycountry

from virtaal.support.libi18n.lite import is_unused_catalog


def unused_files(site_packages):
    """The pycountry catalogs and databases Virtaal doesn't read."""
    site_packages = Path(site_packages)
    return sorted(
        path
        for path in (site_packages / "pycountry").rglob("*")
        if path.is_file() and is_unused_catalog(str(path.relative_to(site_packages)))
    )


def main(argv=None):
    (prefix,) = sys.argv[1:] if argv is None else argv
    site_packages = Path(pycountry.__file__).resolve().parent.parent
    if not site_packages.is_relative_to(Path(prefix).resolve()):
        raise SystemExit("pycountry isn't installed under %s: %s" % (prefix, site_packages))
    for path in unused_files(site_packages):
        path.unlink()


if __name__ == "__main__":
    main()
