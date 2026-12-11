#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Generates Contents/Info.plist for the macOS .app bundle (see
devsupport/packaging/macos/build.sh). Run with the same Python environment
`bin/virtaal` runs with - CFBundleDocumentTypes is derived from
translate-toolkit's factory.supported_files(), the same source the old
(dead, py2app-based) devsupport/mac-bundle/Info.plist got its document
types from, just generated fresh instead of hand-maintained.

Usage: generate_info_plist.py OUTPUT_PATH
"""

import plistlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from release_version import release_numbers
from translate.storage import factory

from virtaal.__version__ import ver as virtaal_version
from virtaal.support.libi18n.lite import read_linguas

ROOT = Path(__file__).resolve().parents[3]

# LINGUAS codes whose plain "_" -> "-" form AppKit doesn't match to the
# user's language setting.
APPLE_LOCALIZATIONS = {"ca@valencia": "ca-ES-valencia"}


def document_types():
    types = []
    for description, extensions, mimetypes in factory.supported_files():
        if not extensions:
            continue
        types.append(
            {
                "CFBundleTypeExtensions": [ext.lstrip("*.") for ext in extensions],
                "CFBundleTypeIconFile": "VirtaalDocument.icns",
                "CFBundleTypeMIMETypes": list(mimetypes) if mimetypes else [],
                "CFBundleTypeName": description,
                "CFBundleTypeRole": "Editor",
            }
        )
    return types


def bundle_localizations(languages):
    """CFBundleLocalizations: without it AppKit runs the app in English
    whatever the user's language, so its own menu items, and the Help
    menu's search field, never localize."""
    return ["en"] + sorted(
        {APPLE_LOCALIZATIONS.get(lang, lang.replace("_", "-")) for lang in languages} - {"en"}
    )


def bundle_version(ver):
    """CFBundleVersion: up to three integers that macOS compares, and that
    must grow with every release (Launch Services opens documents with the
    copy that has the highest). X.Y.Z-stageN becomes X.Y.(Z*100 + stage),
    so 1.0.0-rc3 is 1.0.63 and 1.0.0 is 1.0.99."""
    major, minor, patch, stage = release_numbers(ver)
    return "%d.%d.%d" % (major, minor, patch * 100 + stage)


def build_plist():
    return {
        "CFBundleDevelopmentRegion": "en",
        "CFBundleDisplayName": "Virtaal",
        "CFBundleExecutable": "Virtaal",
        "CFBundleIconFile": "virtaal.icns",
        "CFBundleIdentifier": "org.translatehouse.virtaal",
        "CFBundleInfoDictionaryVersion": "6.0",
        "CFBundleName": "Virtaal",
        "CFBundlePackageType": "APPL",
        # User-visible, so it keeps the pre-release label (as Firefox does);
        # CFBundleVersion is the machine-comparable one.
        "CFBundleShortVersionString": virtaal_version,
        "CFBundleVersion": bundle_version(virtaal_version),
        "NSHumanReadableCopyright": "Copyright 2007-2026 Translate. GNU General Public License.",
        # A guess, not rigorously tested against a matrix of older macOS
        # versions - matches roughly what current Homebrew itself expects.
        # Adjust if a real compatibility problem turns up.
        "LSMinimumSystemVersion": "10.15",
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "CFBundleDocumentTypes": document_types(),
        "CFBundleLocalizations": bundle_localizations(read_linguas(ROOT / "po" / "LINGUAS")),
    }


def main():
    if len(sys.argv) != 2:
        print("usage: generate_info_plist.py OUTPUT_PATH", file=sys.stderr)
        sys.exit(1)
    with open(sys.argv[1], "wb") as f:
        plistlib.dump(build_plist(), f)


if __name__ == "__main__":
    main()
