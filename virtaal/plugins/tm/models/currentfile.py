#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import weakref

from translate.misc.multistring import multistring
from translate.search import match

from virtaal.common import pan_app
from virtaal.support.match_compat import matcher as _matcher

from .basetmmodel import BaseTMModel


class _UnitMatcher(_matcher):
    """Matcher whose candidates and matches carry weak references to the
    units they came from, so a match can be told apart from the unit being
    translated.

    Units with the same source and target share one candidate, which
    lists them all in unit_refs."""

    def inittm(self, stores, reverse=False):
        self._shared = {}
        super().inittm(stores, reverse=reverse)

    def usable(self, unit):
        # Upstream's existingunits keeps only the last target per source,
        # so deduplicate on (source, target) here instead.
        source, target = unit.source, unit.target
        if not (source and target and (self.usefuzzy or not unit.isfuzzy())):
            return False
        if len(source) < 2:
            return False
        key = (source, target)
        refs = self._shared.get(key)
        if refs is not None:
            refs[:] = [ref for ref in refs if ref() is not None]
            if not any(ref() is unit for ref in refs):
                refs.append(weakref.ref(unit))
            return False
        self._shared[key] = [weakref.ref(unit)]
        self._usable.append(key)
        return True

    def extendtm(self, units, store=None, sort=True):
        # Upstream appends one candidate per usable unit, in order.
        self._usable = []
        start = len(self.candidates.units)
        super().extendtm(units, store=store, sort=False)
        for candidate, key in zip(self.candidates.units[start:], self._usable):
            candidate.unit_key = key
            candidate.unit_refs = self._shared[key]
        self._usable = []
        if sort:
            self.candidates.units.sort(key=match.sourcelen, reverse=self.sort_reverse)

    def forget(self, unit):
        """Drop unit's candidate, or just unit's share of it if other
        units still have it. Owners that are gone are dropped too."""
        for candidate in self.candidates.units:
            refs = candidate.unit_refs
            if not any(ref() is unit for ref in refs):
                continue
            refs[:] = [ref for ref in refs if ref() is not None and ref() is not unit]
            if not refs:
                self.candidates.units.remove(candidate)
                del self._shared[candidate.unit_key]
            # A unit is in at most one candidate.
            return

    def buildunits(self, candidates):
        units = super().buildunits(candidates)
        for unit, (_score, candidate) in zip(units, candidates):
            unit.unit_refs = list(getattr(candidate, 'unit_refs', ()))
        return units


def _offered_to(unit, refs):
    """Whether a 100% match from the units behind refs helps unit: not its
    own translation, and from a unit whose context doesn't differ."""
    others = [other for other in (ref() for ref in refs) if other is not None]
    if not others:
        return True
    if any(other is unit for other in others):
        return False
    context = unit.getcontext()
    return any(
        not (context and other.getcontext() and context != other.getcontext()) for other in others
    )


class TMModel(BaseTMModel):
    """Translation memory model that matches against translated strings from current file"""

    __gtype_name__ = 'CurrentFileTMModel'
    display_name = _('Current File')
    description = _('Translated units from the currently open file')

    # In-process: nothing to hide, and the unit just left can be a match.
    PREFETCH_MAX = 0
    default_config = {'max_length': 1000, 'prefetch': 0}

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
            # One more: a unit's own translation is left out afterwards.
            'max_candidates': self.controller.max_matches + 1,
            'min_similarity': self.controller.min_quality,
        }
        self.matcher = _UnitMatcher(store, **options)
        self.cache = {}

    def query(self, tmcontroller, unit):
        query_str = unit.source
        found = []
        # The cache is cleared when translated units change, so this is safe
        if query_str in self.cache:
            found = self.cache[query_str]
        else:
            found = self._find_matches(unit)
            # Cache even empty results, so we don't need to query again
            self.cache[query_str] = found
            # We don't want to cache alt trans or the 100% filter, since these
            # are different for units with the same source text.

        matches = (
            self._filter_for(unit, found)
            + self._check_alttrans(unit)
            + self._check_plural_forms(unit, getattr(tmcontroller, 'target_n', 0))
        )
        if matches:
            self.emit('match-found', query_str, matches)

    def _check_other_units(self, unit):
        return self._filter_for(unit, self._find_matches(unit))

    def _find_matches(self, unit):
        """Return (match, unit refs) pairs for unit's source text."""
        found = []

        query_str = unit.source
        if not isinstance(query_str, str):
            query_str = query_str.decode('utf-8')

        for candidate in self.matcher.matches(query_str):
            m = match.unit2dict(candidate)
            # l10n: Try to keep this as short as possible.
            m['tmsource'] = _('This file')
            found.append((m, getattr(candidate, 'unit_refs', ())))
        return found

    @staticmethod
    def _filter_for(unit, found):
        # The controller makes a cached quality an int in place
        return [m for (m, refs) in found if int(m['quality'] or 0) < 100 or _offered_to(unit, refs)]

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
        """Replace the unit's previous translation in the TM with the new one."""
        if not modified:
            return
        self.matcher.forget(new_unit)
        if new_unit.istranslated():
            self.matcher.extendtm(new_unit)
        # The old and new target text might be relevant for other units that
        # are already cached, so let's remove ones with source text of similar
        # length
        min_quality = self.controller.min_quality
        start = self.matcher.getstartlength(min_quality, new_unit.source)
        stop = self.matcher.getstoplength(min_quality, new_unit.source)

        def unaffected(key):
            length = len(key)
            return length < start or length > stop

        self.cache = dict((k, v) for (k, v) in self.cache.items() if unaffected(k))
