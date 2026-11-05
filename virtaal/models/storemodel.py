#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import functools
import io
import os
import re

from virtaal.common import pan_app
from virtaal.common.platform import platform
from virtaal.support import (
    fluent_compat,  # noqa: F401 - applies its patch on import
    lisa_compat,  # noqa: F401 - applies its patch on import
    poparser_compat,  # noqa: F401 - applies its patch on import
    qm_compat,  # noqa: F401 - applies its patch on import
    sdlxliff_compat,  # noqa: F401 - applies its patch on import
    tmx_compat,  # noqa: F401 - applies its patch on import
    ts2_compat,  # noqa: F401 - applies its patch on import
    xliff_compat,  # noqa: F401 - applies its patch on import
)

from .basemodel import BaseModel
from .langmodel import LanguageModel, same_language


def fix_indexes(stats, valid_units=None):
    """convert statsdb array to use model index instead of storage class index"""
    if valid_units is None:
        valid_units = stats['total']

    new_stats = {}
    if valid_units:
        valid_unit_indexes = dict([(uindex, index) for (index, uindex) in enumerate(valid_units)])
        # Adjust stats
        for key in stats:
            if key == 'extended':
                new_stats['extended'] = {}
                for estate in stats['extended']:
                    new_stats['extended'][estate] = [
                        valid_unit_indexes[i] for i in stats['extended'][estate]
                    ]
                continue
            new_stats[key] = [valid_unit_indexes[i] for i in stats[key]]
    return new_stats


def _update_contributor(store, name, email=None):
    """store.updatecontributor() for a file with any line endings:
    translate-toolkit joins the comments it rebuilds with LF but splits
    them on the file's own line ending (#4594)."""
    header = store.header()
    newline = getattr(header, 'newline', '\n')
    if header is None or newline == '\n':
        store.updatecontributor(name, email)
        return
    addnote = header.addnote
    header.addnote = lambda text, *args, **kwargs: addnote(
        text.replace('\n', newline), *args, **kwargs
    )
    try:
        store.updatecontributor(name, email)
    finally:
        del header.addnote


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


@functools.cache
def _usable_plural(nplurals, plural):
    """Whether gettext can read this plural equation and it gives exactly
    the forms 0 to nplurals - 1. One entered in Add Missing Language or
    Edit Translation Language isn't checked (#4351)."""
    import gettext

    try:
        forms = {gettext.c2py(plural)(n) for n in _PLURAL_SAMPLES} | _plural_constants(plural)
        expected = set(range(int(nplurals)))
    except (TypeError, ValueError, ZeroDivisionError):
        forms, expected = None, set()
    if forms != expected:
        import logging

        logging.warning(
            "Not writing a plural equation that doesn't give %s forms into the header: %r",
            nplurals,
            plural,
        )
        return False
    return True


# The filename of a store opened from a file object with no name.
_NO_FILENAME = '<projectfile>'


class StoreModel(BaseModel):
    """
    This model represents a translation store/file. It is basically a wrapper
    for the C{translate.storage.store} class. It is mostly based on the old
    C{Document} class from Virtaal's pre-MVC days.
    """

    __gtype_name__ = "StoreModel"
    _unit_positions = None

    # INITIALIZERS #
    def __init__(self, fileobj, controller):
        super().__init__()
        self.controller = controller
        self.load_file(fileobj)

    # SPECIAL METHODS #
    def __getitem__(self, index):
        """Alias for C{get_unit}."""
        return self.get_unit(index)

    def __len__(self):
        if not self._trans_store:
            return 0
        return len(self._valid_units)

    # ACCESSORS #
    def get_filename(self):
        return self._trans_store and self._trans_store.filename or None

    def get_checker(self):
        return self._checker

    def get_source_language(self):
        """Return the current store's source language."""
        candidate = self._trans_store.units[0].getsourcelanguage()
        # If we couldn't get the language from the first unit, try the store
        if candidate is None:
            candidate = self._trans_store.getsourcelanguage()
        if candidate and candidate not in ['und', 'en', 'en_US']:
            return candidate

    def set_source_language(self, langcode):
        """Returns whether the file's language changed."""
        if same_language(self._trans_store.getsourcelanguage(), langcode):
            return False
        self._trans_store.setsourcelanguage(langcode)
        return True

    def get_target_language(self):
        """Return the current store's target language."""
        candidate = self._trans_store.units[0].gettargetlanguage()
        # If we couldn't get the language from the first unit, try the store
        if candidate is None:
            candidate = self._trans_store.gettargetlanguage()
        if candidate and candidate != 'und':
            return candidate

    def set_target_language(self, langcode):
        """Returns whether the file's language changed."""
        old_langcode = self._trans_store.gettargetlanguage()
        if same_language(old_langcode, langcode):
            return False
        self._trans_store.settargetlanguage(langcode)
        from translate.storage.poheader import poheader

        lang = LanguageModel(langcode)
        # Plural forms declared without a language are taken to be this one's.
        if (
            isinstance(self._trans_store, poheader)
            and lang.plural
            and (old_langcode or self.get_declared_nplurals() is None)
            and _usable_plural(lang.nplurals, lang.plural)
        ):
            self._trans_store.updateheaderplural(lang.nplurals, lang.plural)
            self.nplurals = self._compute_nplurals(self._trans_store)
        return True

    def get_store_type(self):
        return self._trans_store.Name

    def get_unit(self, index):
        """Get a specific unit by index."""
        return self._trans_store.units[self._valid_units[index]]

    def get_units(self):
        """Return the current store's (filtered) units."""
        return [self._trans_store.units[i] for i in self._valid_units]

    def index_of(self, unit):
        """The model index of C{unit} itself (not of a unit equal to it),
        or C{None}."""
        units = self._trans_store.units
        key = (len(units), len(self._valid_units))
        if self._unit_positions is None or self._unit_positions[0] != key:
            self._unit_positions = (key, {id(u): (i, u) for i, u in enumerate(self.get_units())})
        entry = self._unit_positions[1].get(id(unit))
        if entry is None or entry[1] is not unit:
            return None
        return entry[0]

    def _set_units(self, trans_store, valid_units):
        self._trans_store = trans_store
        self._valid_units = valid_units
        self._unit_positions = None

    def get_stats_totals(self):
        """Return totals for word and string counts."""
        if not self.filename:
            return {}
        if not os.path.isfile(self.filename):
            return self.get_live_stats_totals()
        from virtaal.support import statsdb, statsworker

        statsworker.wait()
        return statsdb.StatsCache().file_extended_totals(self.filename, self._trans_store)

    def get_live_stats_totals(self):
        """Return totals like C{get_stats_totals()}, counted from the units
        in memory, unsaved changes included."""
        from virtaal.support import statsdb

        totals = {}
        for unit in self._trans_store.units:
            if not unit.istranslatable():
                continue
            sourcewords, targetwords = statsdb.wordsinunit(unit)
            state = statsdb.extended_state_strings[unit.get_state_id()]
            state_totals = totals.setdefault(
                state, {'units': 0, 'sourcewords': 0, 'targetwords': 0}
            )
            state_totals['units'] += 1
            state_totals['sourcewords'] += sourcewords
            state_totals['targetwords'] += targetwords
        return totals

    # METHODS #
    def load_file(self, fileobj):
        # Adapted from Document.__init__()
        filename = fileobj
        if isinstance(filename, str):
            if not os.path.exists(filename):
                if platform.is_flatpak:
                    raise OSError(
                        _(
                            "The file does not exist, or Virtaal can't reach it from its Flatpak sandbox. Open it with File > Open or from your file manager."
                        )
                    )
                raise OSError(_('The file does not exist.'))
            if not os.path.isfile(filename):
                raise OSError(_('Not a valid file.'))
        else:
            # Try and determine the file name of the file object
            filename = getattr(fileobj, 'name', None)
            if filename is None:
                filename = getattr(fileobj, 'filename', None)
            if filename is None:
                filename = _NO_FILENAME
        import logging

        logging.info('Loading file %s' % (filename))
        from translate.storage import factory

        self._set_units(factory.getobject(fileobj), [])
        self.filename = filename
        self._checker = None
        self.checks = None
        # Indices of units that may differ from the file on disk.
        self._edited_units = set()
        self.update_stats()
        self._fill_stats_cache()
        self.nplurals = self._compute_nplurals(self._trans_store)

    def write_copy(self, fileobj):
        """Write the store as it is now to fileobj, its header updated as
        a save would but without asking for translator details, leaving
        its own file and filename untouched (unlike save_file(), which
        renames)."""
        try:
            self._update_header(ask=False)
        except Exception:
            import logging

            logging.exception("Couldn't update the header of the copy")
        self._trans_store.serialize(fileobj)

    def save_file(self, filename=None):
        # ttk's save() truncates the file before a format that can't be
        # written (Qt .qm) raises, so fail before touching it.
        self._check_writable()
        self._update_header()
        if filename is None:
            filename = self.filename
        if filename == _NO_FILENAME:
            self._trans_store.save()
        else:
            from virtaal.support.storesave import save_store

            save_store(self._trans_store, filename)
        self.filename = filename
        self._edited_units = set()
        self.update_stats()
        self._fill_stats_cache()

    def _check_writable(self):
        """Raise NotImplementedError if this file's format can't be written."""
        try:
            type(self._trans_store)().serialize(io.BytesIO())
        except NotImplementedError:
            raise
        except Exception:
            pass

    def _fill_stats_cache(self):
        if os.path.isfile(self.filename):
            from virtaal.support import statsworker

            statsworker.fill_in_background(self.filename)

    def update_stats(self):
        self.stats = None
        if self._trans_store is None:
            return

        from virtaal.support import statsworker

        stats = statsworker.state_lists(self._trans_store)
        self._set_units(self._trans_store, stats['total'])
        self.stats = fix_indexes(stats)
        return self.stats

    def update_unit_stats(self, index):
        """Move the unit at C{index} to the stats lists for its current
        state, without re-reading the file.
        @returns: Whether the unit's state lists changed."""
        if not self.stats:
            return False
        from bisect import insort

        from virtaal.support import statsdb

        unit = self[index]
        extended = self.stats.setdefault('extended', {})
        wanted = {statsdb.state_strings[statsdb.statefordb(unit)]}
        current = {
            key for key in statsdb.state_strings.values() if index in self.stats.get(key, [])
        }
        wanted_extended = unit.get_state_id()
        current_extended = {state for state, indices in extended.items() if index in indices}
        if current == wanted and current_extended == {wanted_extended}:
            return False

        for key in current:
            self.stats[key].remove(index)
        for key in wanted:
            insort(self.stats.setdefault(key, []), index)
        for state in current_extended:
            extended[state].remove(index)
            # Extended stats only list the states some unit is in.
            if not extended[state]:
                del extended[state]
        insort(extended.setdefault(wanted_extended, []), index)
        return True

    def update_checks(self, checker=None, filename=None):
        self.checks = None
        if self._trans_store is None:
            return

        if filename is None:
            filename = self.filename

        if checker is None:
            checker = self._checker
        else:
            self._checker = checker

        if not os.path.isfile(filename):
            checks = {}
            edited_units = range(len(self))
        else:
            from virtaal.support import statsdb, statsworker

            statsworker.wait()
            errors = statsdb.StatsCache().filechecks(filename, checker, self._trans_store)
            # The stats cache only knows the file on disk.
            checks = fix_indexes(errors, self._valid_units)
            edited_units = self._edited_units
        for index in edited_units:
            self._recheck_unit(checks, index)
        self.checks = checks
        return self.checks

    def update_unit_checks(self, index, failures=None):
        """Recheck the unit at C{index}, which may have unsaved changes.
        @param failures: The unit's failures from C{self.get_checker()},
            if already known.
        @returns: Whether its check failures changed."""
        self._edited_units.add(index)
        if self.checks is None:
            return False
        return self._recheck_unit(self.checks, index, failures)

    def _recheck_unit(self, checks, index, failures=None):
        from bisect import insort

        if failures is None:
            failures = self._checker.run_filters(self[index])
        wanted = {'check-' + name for name in failures}
        current = {key for key, indices in checks.items() if index in indices}
        if current == wanted:
            return False
        for key in current - wanted:
            checks[key].remove(index)
            if not checks[key]:
                del checks[key]
        for key in wanted - current:
            insort(checks.setdefault(key, []), index)
        return True

    @property
    def can_update_from_template(self):
        """pot2po.convert_stores() always gives a PO store, so only a PO
        file keeps its format."""
        from translate.storage import pocommon

        return isinstance(self._trans_store, pocommon.pofile)

    def update_file(self, filename):
        # Adapted from Document.__init__()
        if not self.can_update_from_template:
            raise ValueError('Only Gettext PO files can be updated from a template.')
        from translate.storage import factory

        from virtaal.support import statsdb, statsworker

        newstore = factory.getobject(filename)
        oldfilename = self._trans_store.filename
        oldfileobj = self._trans_store.fileobj

        # get a copy of old stats before we convert
        if os.path.isfile(oldfilename):
            from translate.filters import checks

            statsworker.wait()
            oldstats = statsdb.StatsCache().filestats(
                oldfilename, checks.UnitChecker(), self._trans_store
            )
        else:
            oldstats = statsworker.state_lists(self._trans_store)

        from translate.convert import pot2po

        merged = pot2po.convert_stores(newstore, self._trans_store, fuzzymatching=False)
        # convert_stores() returns a store without them, which confuses
        # save (#3808).
        merged.filename = oldfilename
        merged.fileobj = oldfileobj
        nplurals = self._compute_nplurals(merged)
        newstats = statsworker.state_lists(merged)
        stats = fix_indexes(newstats)

        self.controller.compare_stats(oldstats, stats)

        # Nothing changes until everything above has worked.
        self._set_units(merged, newstats['total'])
        self.stats = stats
        self.checks = None
        self._edited_units = set(range(len(self)))
        self.nplurals = nplurals

    def get_declared_nplurals(self):
        """The number of plural forms the file's own Plural-Forms header
        declares, or C{None}."""
        from translate.storage.poheader import poheader

        if isinstance(self._trans_store, poheader):
            return self.nplurals
        return None

    def _compute_nplurals(self, store):
        # translate-toolkit has no format-neutral way to ask a store for this.
        from translate.storage.poheader import poheader

        if isinstance(store, poheader):
            nplurals, _pluralequation = store.getheaderplural()
            if nplurals is None:
                return
            return int(nplurals)
        else:
            from translate.storage import ts2 as ts

            if isinstance(store, ts.tsfile):
                # The TS language attribute is optional; nplural() needs it
                # (#4399). Without it the target language's count is used.
                if not store.gettargetlanguage():
                    return None
                return store.nplural()
            # No plural-count declaration to read for this format (e.g.
            # .qm - translate-toolkit's own NumerusRules section reader
            # is unimplemented) - infer it from the data itself: the
            # longest target multistring actually present, same as
            # this used to work before poheader/tsfile got a proper
            # declaration to read instead.
            from translate.misc.multistring import multistring

            return max(
                (
                    len(unit.target.strings)
                    for unit in store.units
                    if isinstance(unit.target, multistring)
                ),
                default=None,
            )

    def _update_header(self, ask=True):
        """Make sure that headers are complete and update with current time (if applicable).
        With ask=False the translator details are the saved ones, with
        no dialog."""
        # This method comes from Virtaal 0.2's main_window.py:Virtaal._on_file_save().
        # It makes sure that, if we are working with a PO file, that all header info is present.
        from translate.storage.poheader import poheader, tzstring

        if isinstance(self._trans_store, poheader):
            if ask:
                name, email, team = self.controller.main_controller.get_translator_details()
                if name:
                    pan_app.settings.translator["name"] = name
                if email:
                    pan_app.settings.translator["email"] = email
                if team:
                    pan_app.settings.translator["team"] = team
                pan_app.settings.write()
            else:
                translator = pan_app.settings.translator
                name, email, team = (
                    ' '.join((translator[key] or '').split()) for key in ('name', 'email', 'team')
                )

            header_updates = {}
            import time

            header_updates["PO_Revision_Date"] = time.strftime("%Y-%m-%d %H:%M") + tzstring()
            header_updates["X_Generator"] = pan_app.x_generator
            if name and email:
                header_updates["Last_Translator"] = "%s <%s>" % (name, email)
                _update_contributor(self._trans_store, name, email)
            elif name:
                header_updates["Last_Translator"] = name
                _update_contributor(self._trans_store, name)
            if team:
                header_updates["Language-Team"] = team
            target_lang = self.controller.main_controller.lang_controller.target_lang
            if not same_language(self._trans_store.parseheader().get("Language"), target_lang.code):
                header_updates["Language"] = target_lang.code
            project_code = self.controller.main_controller.checks_controller.code
            if project_code:
                header_updates["X-Project-Style"] = project_code
            self._trans_store.updateheader(add=True, **header_updates)

            # A file's own plural forms stay: its msgstr order follows them.
            if (
                target_lang.plural
                and self.get_declared_nplurals() is None
                and _usable_plural(target_lang.nplurals, target_lang.plural)
            ):
                self._trans_store.updateheaderplural(target_lang.nplurals, target_lang.plural)
                self.nplurals = self._compute_nplurals(self._trans_store)
