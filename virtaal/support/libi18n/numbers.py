#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Numbers formatted for the UI language: Babel's CLDR patterns and
symbols, with the digits of the locale's default numbering system."""

import copy

from babel import Locale, UnknownLocaleError
from babel.core import get_locale_identifier, parse_locale
from babel.units import format_unit

from virtaal.support.libi18n.cldr_numbering_systems import DIGITS

LATIN = "0123456789"

# gettext's @modifiers as CLDR (script, territory, variant) subtags.
_MODIFIERS = {
    "latin": ("Latn", None, None),
    "cyrillic": ("Cyrl", None, None),
    "valencia": (None, "ES", "VALENCIA"),
}


def _babel_codes(lang):
    """Babel identifiers for a UI language code, most specific first.
    Like gettext's own catalog lookup, the territory goes before the
    script or @modifier, and the bare language comes last, so a code
    without data of its own (es_AR in a bundle that keeps only es)
    still gets its language's formats."""
    code, _, modifier = lang.partition("@")
    try:
        language, territory, script, variant = parse_locale(code)[:4]
    except ValueError:
        return []
    mod_script, mod_territory, mod_variant = _MODIFIERS.get(modifier, (None, None, None))
    script = script or mod_script
    variant = variant or mod_variant
    codes = [
        (language, territory or mod_territory, script, variant),
        (language, mod_territory, script, variant),
        (language, territory, None, None),
        (language, None, None, None),
    ]
    return list(dict.fromkeys(get_locale_identifier(parts) for parts in codes))


def ui_locale(lang=None):
    """The Babel Locale for a UI language code such as "pt_BR" or
    "sr@latin" (the current UI language by default), falling back as
    _babel_codes() does, or CLDR's root locale for a language Babel
    doesn't know."""
    if lang is None:
        from virtaal.common import pan_app

        lang = pan_app.ui_language or "en"
    for code in _babel_codes(lang):
        try:
            return Locale.parse(code)
        except (ValueError, UnknownLocaleError):
            pass
    return Locale.parse("root")


def localise_digits(text, locale=None):
    """text with its ASCII digits replaced by those of the locale's
    default numbering system."""
    digits = DIGITS.get((locale or ui_locale()).default_numbering_system, LATIN)
    if digits == LATIN:
        return text
    return text.translate(str.maketrans(LATIN, digits))


def format_number(number):
    """An integer in the UI language's digits and grouping."""
    locale = ui_locale()
    return localise_digits(
        locale.decimal_formats[None].apply(number, locale, numbering_system="default"), locale
    )


def format_percent(fraction, decimals=1):
    """fraction (0.25 for 25%) as a percentage in the UI language's
    own pattern, with exactly decimals decimal places."""
    locale = ui_locale()
    pattern = copy.copy(locale.percent_formats[None])
    pattern.frac_prec = (decimals, decimals)
    return localise_digits(pattern.apply(fraction, locale, numbering_system="default"), locale)


def format_size(size):
    """A file size of size bytes in the UI language, in decimal units like
    GLib.format_size: bytes below 1,000, then kB, MB, GB or TB with
    one decimal place. CLDR's short unit names, because many
    locales lack the long ones."""
    locale = ui_locale()
    if size < 1000:
        text = format_unit(size, "digital-byte", "short", locale=locale, numbering_system="default")
    else:
        # unit is read after the loop: the first that keeps size below 1000.
        for unit in ("kilobyte", "megabyte", "gigabyte", "terabyte"):  # noqa: B007
            size /= 1000
            if size < 1000:
                break
        text = format_unit(
            size, "digital-" + unit, "short", "#,##0.0", locale, numbering_system="default"
        )
    return localise_digits(text, locale)
