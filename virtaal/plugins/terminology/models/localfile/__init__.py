#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import os

from translate.storage import factory, po
from translate.storage.placeables.terminology import TerminologyPlaceable

from virtaal.common import pan_app
from virtaal.plugins.terminology.models.basetermmodel import BaseTerminologyModel
from virtaal.support.match_compat import terminologymatcher

from .localfileview import LocalFileView


class TerminologyModel(BaseTerminologyModel):
    """
    Terminology model that loads terminology from a PO file on the local filesystem.
    """

    __gtype_name__ = 'LocalFileTerminologyModel'
    display_name = _('Local Files')
    description = _('Local terminology files')

    default_config = {
        'extendfile': os.path.join(pan_app.get_config_dir(), 'terminology.po'),
        'files': '',
    }

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        super().__init__(controller)

        self.matcher = None
        self.internal_name = internal_name
        self.stores = []
        self._loaded = {}

        self.load_config()
        self.load_files()
        self.view = LocalFileView(self)

    # METHODS #
    def destroy(self):
        self.view.destroy()
        self.save_config()
        super().destroy()
        if self.matcher in TerminologyPlaceable.matchers:
            TerminologyPlaceable.matchers.remove(self.matcher)

    def add_term(self, store, source, target, comment=''):
        """Add a term to store, save it and make it matchable.

        Returns the new unit, or None if store already has it."""
        for unit in store.units:
            if unit.source.strip() == source.strip() and unit.target.strip() == target.strip():
                return None
        ids = {unit.getid() for unit in store.units}
        unit = store.addsourceunit(source)
        unit.target = target
        if isinstance(store, po.pofile):
            # A repeated msgid is invalid PO, so tell it apart by its target (#1238).
            context, n = target, 1
            while unit.getid() in ids:
                unit.setcontext(context)
                n += 1
                context = '%s %d' % (target, n)
        if comment:
            unit.addnote(comment)
        try:
            store.save()
        except Exception:
            store.removeunit(unit)
            raise
        # Not extendtm(): only inittm() lowercases the sources it matches on.
        self.matcher.inittm(self.stores)
        return unit

    def get_duplicates(self, src_text, tgt_text):
        base_src_text = src_text.strip()
        base_tgt_text = tgt_text.strip()
        for store in self.stores:
            for unit in store.units:
                if unit.source.strip() == base_src_text and unit.target.strip() == base_tgt_text:
                    return True
        return False

    def get_extend_store(self):
        extendfile = self.config['extendfile']
        for store in self.stores:
            if os.path.abspath(getattr(store, 'filename', '')) == os.path.abspath(extendfile):
                return store
        return None

    def get_store_for_filename(self, filename):
        for store in self.stores:
            if os.path.abspath(getattr(store, 'filename', '')) == os.path.abspath(filename):
                return store
        return None

    def get_units_with_source(self, src_text):
        stripped_src_text = src_text.strip().lower()
        units = []
        for store in self.stores:
            for unit in store.units:
                if unit.source.strip().lower() == stripped_src_text:
                    units.append(unit)
        return units

    def load_config(self):
        super().load_config()
        conffiles = []
        for filename in self.config['files'].split(','):
            if os.path.exists(filename):
                conffiles.append(filename)
        self.config['files'] = conffiles

        if not os.path.exists(self.config['extendfile']) and len(self.config['files']) > 0:
            self.config['extendfile'] = self.config['files'][0]

        if not os.path.exists(self.config['extendfile']):
            self.config['extendfile'] = self.default_config['extendfile']

        if self.config['extendfile'] not in self.config['files']:
            self.config['files'].append(self.config['extendfile'])

    def load_files(self):
        """Load the configured files, reading only those not loaded yet."""
        if self.matcher in TerminologyPlaceable.matchers:
            TerminologyPlaceable.matchers.remove(self.matcher)

        loaded = {}
        for filename in self.config['files']:
            if not filename:
                continue
            if filename not in self._loaded:
                try:
                    self._loaded[filename] = factory.getobject(filename)
                except Exception:
                    logging.exception('Skipping terminology file "%s"' % (filename))
                    continue
            loaded[filename] = self._loaded[filename]
        self._loaded = loaded
        self.stores = list(loaded.values())
        self.matcher = terminologymatcher(self.stores)
        TerminologyPlaceable.matchers.append(self.matcher)
