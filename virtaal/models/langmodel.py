#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import functools
import logging
import re

from translate.lang import data
from translate.lang.data import languages as toolkit_langs

from virtaal.common.pan_app import ui_language
from virtaal.support.translate_compat import tr_lang

from .basemodel import BaseModel

gettext_lang = tr_lang(ui_language)

# Script variants translate-toolkit's list lacks, which simplify_to_common()
# would turn into the base language and its script (#4681): code -> (name,
# base language for the plural forms).
VARIANT_LANGUAGES = {
    'be@latin': ('Belarusian (Latin)', 'be'),
    'sr@latin': ('Serbian (Latin)', 'sr'),
    'uz@cyrillic': ('Uzbek (Cyrillic)', 'uz'),
}
# A script subtag (sr_Latn, sr_Latn_RS) names the same variant.
SCRIPT_VARIANTS = {'Latn': 'latin', 'Cyrl': 'cyrillic'}

# Every n%10 and n%100 case; Breton's fourth form needs a multiple of a million.
_PLURAL_SAMPLES = (*range(200), *(m * 10**k for k in range(3, 10) for m in range(1, 10)))


def _close_paren(tokens, i):
    depth = 0
    for j in range(i, len(tokens)):
        depth += (tokens[j] == '(') - (tokens[j] == ')')
        if not depth:
            return j


def _plural_branches(tokens):
    """The ?: branches of a tokenised plural equation, or the equation."""
    while tokens[0] == '(' and _close_paren(tokens, 0) == len(tokens) - 1:
        tokens = tokens[1:-1]
    depth, question, nested = 0, None, 0
    for i, t in enumerate(tokens):
        depth += (t == '(') - (t == ')')
        if depth or t not in '?:':
            continue
        if question is None:
            if t == '?':
                question = i
        elif t == '?':
            nested += 1
        elif nested:
            nested -= 1
        else:
            yield from _plural_branches(tokens[question + 1 : i])
            yield from _plural_branches(tokens[i + 1 :])
            return
    yield tokens


def _plural_constants(plural):
    """The forms plural's branches without n give, including any the
    samples never reach."""
    import gettext

    branches = _plural_branches(re.findall(r'\d+|\w+|\S', plural))
    return {gettext.c2py(''.join(b))(0) for b in branches if 'n' not in b}


@functools.lru_cache(maxsize=256)
def plural_forms(plural):
    """The forms a plural equation gives, or None if gettext can't read it."""
    import gettext

    try:
        return frozenset(
            {gettext.c2py(plural)(n) for n in _PLURAL_SAMPLES} | _plural_constants(plural)
        )
    except (SyntaxError, TypeError, ValueError, ZeroDivisionError):
        return None


def same_language(code, langcode):
    """Whether a file's own language C{code} (e.g. "en-US") is the language
    Virtaal knows as C{langcode} (e.g. "en")."""
    return bool(code) and LanguageModel(code).code == langcode


class LanguageModel(BaseModel):
    """
    A simple container for language information for use by the C{LanguageController}
    and C{LanguageView}.
    """

    __gtype_name__ = 'LanguageModel'

    languages = {}

    # INITIALIZERS #
    def __init__(self, langcode='und'):
        """Constructor.
        Looks up the language information based on the given language code
        (C{langcode})."""
        super().__init__()
        if not self.languages:
            self.languages.update(toolkit_langs)
            for code, (name, base) in VARIANT_LANGUAGES.items():
                if base in toolkit_langs:
                    self.languages.setdefault(code, (name,) + tuple(toolkit_langs[base][1:]))
        self.load(langcode)

    # SPECIAL METHODS #
    def __eq__(self, otherlang):
        """Check that the C{code}, C{nplurals} and C{plural} attributes are the
        same. The C{name} attribute may differ, seeing as it is localised.

        @type  otherlang: LanguageModel
        @param otherlang: The language to compare the current instance to."""
        return (
            isinstance(otherlang, LanguageModel)
            and self.code == otherlang.code
            and self.nplurals == otherlang.nplurals
            and self.plural == otherlang.plural
        )

    # METHODS #
    def load(self, langcode):
        langcode = self._script_variant(langcode)
        if langcode not in self.languages:
            try:
                langcode = self._match_normalized_langcode(langcode)
            except ValueError:
                langcode = data.simplify_to_common(langcode)
                if langcode not in self.languages:
                    try:
                        langcode = self._match_normalized_langcode(langcode)
                    except ValueError:
                        logging.info("unknown language %s" % langcode)
                        self.name = langcode
                        self.code = langcode
                        self.nplurals = 0
                        self.plural = ""
                        return

        self.name = gettext_lang(self.languages[langcode][0], langcode)
        self.code = langcode
        self.nplurals = self.languages[langcode][1]
        self.plural = self.languages[langcode][2]

    def _script_variant(self, langcode):
        """sr_Latn or sr_Latn_RS as sr@latin, when that is a known language."""
        parts = langcode.replace('-', '_').split('_')
        if len(parts) > 1 and parts[1].title() in SCRIPT_VARIANTS:
            variant = '%s@%s' % (parts[0].lower(), SCRIPT_VARIANTS[parts[1].title()])
            if variant in self.languages:
                return variant
        return langcode

    def _match_normalized_langcode(self, langcode):
        languages_keys = list(self.languages.keys())
        normalized_keys = [data.normalize_code(lang) for lang in languages_keys]
        i = normalized_keys.index(data.normalize_code(langcode))
        return languages_keys[i]
