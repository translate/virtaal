#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Ubuntu's GNOME language packs (language-pack-gnome-<pack>-base),
which hold GTK's and GLib's catalogs, for the languages the AppImage
ships:
  language_packs.py po/LINGUAS
prints the packs to download."""

import re
import sys

# None: Ubuntu has no pack for the language.
PACKS = {
    "af": "af",
    "ar": "ar",
    "ast": "ast",
    "be": "be",
    "bn_IN": "bn",
    "ca": "ca",
    "ca@valencia": "ca",
    "co": None,
    "cs": "cs",
    "da": "da",
    "de": "de",
    "el": "el",
    "en_GB": "en",
    "en_ZA": None,
    "es": "es",
    "eu": "eu",
    "ff": None,
    "fi": "fi",
    "fo": None,  # codespell:ignore fo
    "fr": "fr",
    "gl": "gl",
    "he": "he",
    "is": "is",
    "it": "it",
    "ja": "ja",
    "ko": "ko",
    "lt": "lt",
    "nl": "nl",
    "nso": None,
    "oc": "oc",
    "pl": "pl",
    "pt": "pt",
    "pt_BR": "pt",
    "ru": "ru",
    "sk": "sk",
    "son": None,
    "sr": "sr",
    "sv": "sv",
    "tr": "tr",
    "uk": "uk",
    "vi": "vi",
    "zh_CN": "zh-hans",
    "zh_TW": "zh-hant",
    "zu": None,
}


def packs(languages):
    """The packs for languages; exits on a language PACKS doesn't list."""
    unlisted = [lang for lang in languages if lang not in PACKS]
    if unlisted:
        raise SystemExit("Not in language_packs.py's PACKS: %s" % " ".join(unlisted))
    return sorted({PACKS[lang] for lang in languages} - {None})


def missing(languages, bundled, domains=("gtk30", "glib20")):
    """[(language, domain)] for each language with a pack whose
    bundled catalogs (share/locale/ destinations) lack domain for the
    language and for the one gettext falls back to (bn for bn_IN)."""
    bundled = set(bundled)
    return [
        (lang, domain)
        for lang in languages
        if PACKS.get(lang)
        for domain in domains
        if not any(
            "share/locale/%s/LC_MESSAGES/%s.mo" % (code, domain) in bundled
            for code in (lang, re.split(r"[_@]", lang)[0])
        )
    ]


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8") as f:
        print(
            "\n".join(
                packs([line.split("#")[0].strip() for line in f if line.split("#")[0].strip()])
            )
        )
