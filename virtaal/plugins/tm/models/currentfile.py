#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from translate.misc.multistring import multistring
from translate.search import match

from virtaal.common import pan_app
from virtaal.support.match_compat import matcher as _matcher

from .basetmmodel import BaseTMModel


class TMModel(BaseTMModel):
    """Translation memory model that matches against translated strings from current file"""

    __gtype_name__ = 'CurrentFileTMModel'
    display_name = _('Current File')
    description = _('Translated units from the currently open file')

    default_config = {'max_length': 1000}

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        super().__init__(controller)

        self.matcher = None
        self.internal_name = internal_name
        self.load_config()

        self._signal_tracker.connect(
            self.controller.main_controller.store_controller, 'store-loaded', self.recreate_matcher
        )
        if self.controller.main_controller.store_controller.get_store() is not None:
            self.recreate_matcher(self.controller.main_controller.store_controller)

        self._signal_tracker.connect(
            self.controller.main_controller.store_controller.unit_controller,
            'unit-done',
            self._on_unit_modified,
        )

    # METHODS #
    def recreate_matcher(self, storecontroller):
        store = storecontroller.get_store()._trans_store
        # A new matcher for each file: an earlier file's translations
        # aren't "This file" ones, and may be in another language.
        options = {
            'max_length': pan_app.config_int(
                self.config['max_length'],
                self.default_config['max_length'],
                1,
                1000000,
                'max_length',
            ),
            'max_candidates': self.controller.max_matches,
            'min_similarity': self.controller.min_quality,
        }
        self.matcher = _matcher(store, **options)
        self.cache = {}

    def query(self, tmcontroller, unit):
        query_str = unit.source
        matches = []
        # The cache is cleared when translated units change, so this is safe
        if query_str in self.cache:
            matches = self.cache[query_str]
        else:
            matches = self._check_other_units(unit)
            # Cache even empty results, so we don't need to query again
            self.cache[query_str] = matches
            # We don't want to cache alt trans, since this is different for
            # units with the same source text.

        matches = (
            matches
            + self._check_alttrans(unit)
            + self._check_plural_forms(unit, getattr(tmcontroller, 'target_n', 0))
        )
        if matches:
            self.emit('match-found', query_str, matches)

    def _check_other_units(self, unit):
        matches = []

        query_str = unit.source
        if not isinstance(query_str, str):
            query_str = query_str.decode('utf-8')

        for candidate in self.matcher.matches(query_str):
            m = match.unit2dict(candidate)
            # l10n: Try to keep this as short as possible.
            m['tmsource'] = _('This file')
            matches.append(m)
        return [m for m in matches if m['quality'] != '100']

    def _check_alttrans(self, unit):
        if not hasattr(unit, 'getalttrans'):
            return []
        alttrans = unit.getalttrans()
        if not alttrans:
            return []

        from translate.search.lshtein import LevenshteinComparer

        lcomparer = LevenshteinComparer(max_len=1000)

        results = []
        for alt in alttrans:
            quality = lcomparer.similarity(
                unit.source, alt.source, self.controller.min_quality - 15
            )
            # let's check if it is useful, but be more lenient
            if quality < self.controller.min_quality - 10:
                continue
            tmsource = _('This file')

            xmlelement = getattr(alt, 'xmlelement', None)
            if xmlelement is not None:
                origin = alt.xmlelement.get('origin', '')
                if origin:
                    if origin == "lmc":
                        # Experimental code to test lmc research. Everything
                        # in a try block, just in case.
                        try:
                            import os.path

                            extras = xmlelement.xpath('processing-instruction()')
                            meta = dict((pi.target, pi.text) for pi in extras)
                            tmsource = [
                                meta.get("contact-name", ""),
                                meta.get("category", ""),
                                os.path.splitext(meta.get("original", ""))[0],
                            ]
                            tmsource = "\n".join(filter(None, tmsource))
                        except Exception as e:
                            import logging

                            logging.info(e)

                    tmsource += "\n" + origin

            results.append(
                {
                    'source': alt.source,
                    'target': alt.target,
                    'quality': quality,
                    'tmsource': tmsource,
                }
            )
        return results

    def _check_plural_forms(self, unit, target_n):
        """The unit's other filled plural forms, as suggestions for form
        target_n: they are often nearly the same (#874)."""
        hasplural = getattr(unit, 'hasplural', None)
        if hasplural is None or not hasplural():
            return []
        targets = [str(t) for t in unit.target.strings]
        if isinstance(unit.source, multistring):
            sources = [str(s) for s in unit.source.strings]
        else:
            # .qm: one source for every form.
            sources = [str(unit.source)]

        def source_for(n):
            return sources[min(n, len(sources) - 1)]

        from translate.search.lshtein import LevenshteinComparer

        lcomparer = LevenshteinComparer(max_len=1000)
        own = targets[target_n] if target_n < len(targets) else ''
        seen = {own, ''}
        results = []
        for n, target in enumerate(targets):
            if n == target_n or target in seen:
                continue
            seen.add(target)
            # Never 100: it translates another form, not this one.
            quality = lcomparer.similarity(source_for(target_n), source_for(n), 0)
            results.append(
                {
                    'source': source_for(n),
                    'target': target,
                    'quality': min(int(quality), 99),
                    'tmsource': _('This file'),
                }
            )
        return results

    # EVENT HANDLERS #
    def _on_unit_modified(self, widget, new_unit, modified):
        """Add the new translation unit to the TM."""
        if modified and new_unit.istranslated():
            self.matcher.extendtm(new_unit)
            # This new target text might be relevant for other units that are
            # already cached, so let's remove ones with source text of similar
            # length
            min_quality = self.controller.min_quality
            start = self.matcher.getstartlength(min_quality, new_unit.source)
            stop = self.matcher.getstoplength(min_quality, new_unit.source)

            def unaffected(key):
                length = len(key)
                return length < start or length > stop

            self.cache = dict((k, v) for (k, v) in self.cache.items() if unaffected(k))
