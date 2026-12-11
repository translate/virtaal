#
# Copyright 2007-2011 Zuza Software Foundation
#
# This file is part of translate.
#
# translate is free software; you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation; either version 2 of the License, or
# (at your option) any later version.
#
# translate is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, see <http://www.gnu.org/licenses/>.

# --- Vendored into Virtaal ---
# The functions/data below are copied verbatim from translate-toolkit
# (PyPI: translate-toolkit), file translate/lang/data.py, at:
#   repo:      https://github.com/translate/translate
#   tag:       2.5.1
#   commit:    1dc4f89bdb35edc71177eb23533764b06532db11
#   blob sha:  fe7cd208c2de7278280f3d5c0fcbd724cfb44721
# tr_lang() and forceunicode() were removed from translate-toolkit with no
# replacement between releases 3.2.0 and 3.3.0 (early 2021). Only the
# handful of module-level names needed by tr_lang()/forceunicode() are
# extracted here (this file itself, as a curated excerpt, is therefore
# necessarily new - but every function/constant body below is untouched
# from the commit cited above). See the follow-up commit for the
# Python-3-only adaptation (dropping the six dependency).

"""Small helpers that used to live in translate.lang.data (see the
vendoring note above for exactly where these came from and why).
"""

import gettext
import locale
import re

try:
    import pycountry
except ImportError:
    pycountry = None

from virtaal.common.platform import platform

_fixed_names = {
    "Asturian; Bable; Leonese; Asturleonese": "Asturian",
    "Bokmål, Norwegian; Norwegian Bokmål": "Norwegian Bokmål",
    "Catalan; Valencian": "Catalan",
    "Central Khmer": "Khmer",
    "Chichewa; Chewa; Nyanja": "Chewa; Nyanja",
    "Divehi; Dhivehi; Maldivian": "Divehi",
    "Dutch; Flemish": "Dutch",
    "Filipino; Pilipino": "Filipino",
    "Gaelic; Scottish Gaelic": "Scottish Gaelic",
    "Greek, Modern (1453-)": "Greek",
    "Interlingua (International Auxiliary Language Association)": "Interlingua",
    "Kirghiz; Kyrgyz": "Kirghiz",
    "Klingon; tlhIngan-Hol": "Klingon",
    "Limburgan; Limburger; Limburgish": "Limburgish",
    "Low German; Low Saxon; German, Low; Saxon, Low": "Low German",
    "Luxembourgish; Letzeburgesch": "Luxembourgish",
    "Ndebele, South; South Ndebele": "Southern Ndebele",
    "Norwegian Nynorsk; Nynorsk, Norwegian": "Norwegian Nynorsk",
    "Occitan (post 1500)": "Occitan",
    "Panjabi; Punjabi": "Punjabi",
    "Pedi; Sepedi; Northern Sotho": "Northern Sotho",
    "Pushto; Pashto": "Pashto",
    "Sinhala; Sinhalese": "Sinhala",
    "Songhai languages": "Songhay",
    "Sotho, Southern": "Sotho",
    "Spanish; Castilian": "Spanish",
    "Uighur; Uyghur": "Uyghur",
}


dialect_name_re = re.compile(r"(.+)\s\(([^)\d]{,25})\)$")
# The limit of 25 characters on the country name is so that "Interlingua (...)"
# (see above) is correctly interpreted.


def tr_lang(langcode=None):
    """Gives a function that can translate a language name, even in the form
    ``"language (country)"``, into the language with iso code langcode, or the
    system language if no language is specified. Given the named language's
    own code too, it looks that up first: translate-toolkit's name for it
    isn't always one the catalog has ("Swahili", not "Swahili
    (macrolanguage)").
    """
    langfunc = gettext_lang(langcode)
    countryfunc = gettext_country(langcode)
    scriptfunc = gettext_script(langcode)

    def translate_qualifier(qualifier):
        # A country ("Brazil"), else a script ("Latin" in "Serbian (Latin)").
        translated = countryfunc(qualifier)
        return scriptfunc(qualifier) if translated == qualifier else translated

    def translate_language(language):
        translated = langfunc(language)
        if translated == language:
            # A semicolon-joined name ("Spanish; Castilian") is often only
            # translated in its cleaned-up form.
            translated = langfunc(_fix_language_name(language))
        return _fix_language_name(translated)

    def handlelanguage(name, code=None):
        match = dialect_name_re.match(name)
        if match:
            language, country = match.groups()
            if country != "macrolanguage":
                return "%s (%s)" % (
                    _name_by_code(code, langcode) or translate_language(language),
                    translate_qualifier(country),
                )
        return _name_by_code(code, langcode) or translate_language(name)

    return handlelanguage


def _fix_language_name(name):
    """Identify and replace some unsightly names present in iso-codes.

    If the name is present in _fixed_names we assume it is untranslated and we
    replace it with a more usable rendering.  If the remaining part is long and
    includes a semi-colon, we only take the text up to the semi-colon to keep
    things neat.
    """
    if name in _fixed_names:
        return _fixed_names[name]
    elif len(name) > 11:
        # These constants are somewhat arbitrary, but testing with the Japanese
        # translation of ISO codes suggests these as the upper bounds.
        split_point = name[5:].find(';')
        if split_point >= 0:
            return name[: 5 + split_point]
    return name


def _first_alternative(english, name):
    """name without the other names a catalog lists after it ("中文; 汉语;
    华语" for "Chinese"), unless the semicolon stands for a comma in the
    English name ("Gaelic, Scottish") or is inside a qualifier."""
    if ',' in english or ';' in english:
        return name
    depth = 0
    for i, char in enumerate(name):
        if char == '(':
            depth += 1
        elif char == ')':
            depth -= 1
        elif char == ';' and depth == 0:
            return name[:i].rstrip()
    return name


def _translation(langcode, domain, localedir=None):
    """The gettext translation for given iso domain, falling back to
    Virtaal's own catalog (lite or pseudo translations) for what the one in
    localedir lacks."""
    kwargs = dict(domain=domain, fallback=True)
    if langcode:
        kwargs['languages'] = [langcode]
    elif platform.is_windows:
        # On Windows the default locale is not used for some reason
        kwargs['languages'] = [locale.getdefaultlocale()[0]]
    t = gettext.translation(localedir=localedir, **kwargs)
    t.add_fallback(gettext.translation(localedir=platform.locale_dir, **kwargs))
    return t


def gettext_domain(langcode, domain, localedir=None):
    """Returns a gettext function for given iso domain, falling back to
    Virtaal's own catalog (lite or pseudo translations) for what the one in
    localedir lacks."""
    return _translation(langcode, domain, localedir).gettext


def _translated(translation, msgid):
    """msgid's translation in translation or its fallbacks, or None if
    none has one - even one spelled the same as msgid."""
    while translation is not None:
        found = getattr(translation, '_catalog', {}).get(msgid)
        if found:
            return found
        translation = getattr(translation, '_fallback', None)
    return None


def _name_by_code(code, langcode):
    """The language with iso code code named in langcode's language, from
    the catalog's own name for it ("Pedi", "Swahili (macrolanguage)",
    or for a language family "Songhai languages") or else for its
    inverted form ("Sami, Northern"), without a qualifier
    like "(macrolanguage)" - or None if the catalog doesn't translate it."""
    if pycountry is None or not code:
        return None
    base = code.split('@')[0].split('_')[0]
    language = (
        pycountry.languages.get(alpha_2=base)
        if len(base) == 2
        else pycountry.languages.get(alpha_3=base)
    )
    domain = 'iso639-3'
    if language is None and len(base) == 3:
        language, domain = pycountry.language_families.get(alpha_3=base), 'iso639-5'
    if language is None:
        return None
    translation = _translation(langcode, domain, pycountry.LOCALES_DIR)
    english = language.name
    translated = _translated(translation, english)
    inverted_name = getattr(language, 'inverted_name', None)
    if not translated and inverted_name:
        # Some catalogs only translate the inverted form ("Frisian, Western").
        # One that copies it unchanged doesn't count.
        translated = _translated(translation, inverted_name)
        if translated == inverted_name:
            translated = None
        else:
            english = inverted_name
    if (
        translated
        and language.name.endswith(')')
        and translated.endswith(')')
        and ' (' in translated
    ):
        translated = translated[: translated.rindex(' (')]
    if translated:
        translated = _first_alternative(english, translated)
    return translated


def gettext_lang(langcode=None):
    """Returns a gettext function to translate language names into the given
    language, or the system language if no language is specified.
    """
    if pycountry is None:
        return gettext_domain(langcode, 'iso_639')
    return gettext_domain(langcode, 'iso639-3', pycountry.LOCALES_DIR)


def gettext_country(langcode=None):
    """Returns a gettext function to translate country names into the given
    language, or the system language if no language is specified.
    """
    if pycountry is None:
        return gettext_domain(langcode, 'iso_3166')
    return gettext_domain(langcode, 'iso3166-1', pycountry.LOCALES_DIR)


def gettext_script(langcode=None):
    """Returns a gettext function to translate script names ("Latin",
    "Cyrillic") into the given language, or the system language if no
    language is specified.
    """
    if pycountry is None:
        return gettext_domain(langcode, 'iso_15924')
    return gettext_domain(langcode, 'iso15924', pycountry.LOCALES_DIR)


def forceunicode(string):
    """Ensures that the string is in unicode.

    :param string: A text string
    :type string: Unicode, String
    :return: String converted to Unicode and normalized as needed.
    :rtype: Unicode
    """
    if string is None:
        return None
    from translate.storage.placeables import StringElem

    if isinstance(string, bytes):
        encoding = getattr(string, "encoding", "utf-8")
        string = string.decode(encoding)
    elif isinstance(string, StringElem):
        string = str(string)
    return string
