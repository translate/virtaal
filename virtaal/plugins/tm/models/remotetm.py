#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import functools

from virtaal.views.widgets.settingsdialog import PORT, SECRET, Field

from .basetmmodel import BaseTMModel


class TMModel(BaseTMModel):
    """TM back-end that allows Virtaal to connect to a remote TM server."""

    __gtype_name__ = 'RemoteTMModel'
    display_name = _('Remote Server')
    description = _('A translation memory server')
    # l10n: Try to keep this as short as possible.
    shortname = _('Remote TM')

    default_config = {
        "host": "localhost",
        "port": "55555",
        # What virtaal.support.tmserver prints when it starts.
        "token": "",
    }
    settings = (
        # l10n: The name or IP address of the translation memory server
        Field('host', _('_Host:'), required=True),
        Field('port', _('_Port:'), PORT),
        Field(
            'token',
            # l10n: What the translation memory server prints when it starts
            _('_Token:'),
            SECRET,
            # l10n: Shows the token's characters instead of dots
            show=_('_Show token'),
        ),
    )

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        super().__init__(controller)
        self.internal_name = internal_name
        self.load_config()
        self._connect()

    def _connect(self):
        host = self.config["host"]
        if ":" in host and not host.startswith("["):
            # An IPv6 address goes in brackets in a URL.
            host = "[%s]" % host
        url = "http://%s:%s/tmserver" % (host, self.config["port"])

        from virtaal.support import tmclient

        self.tmclient = tmclient.TMClient(url, self.config.get("token"))
        self.tmclient.set_virtaal_useragent()

    # METHODS #
    def apply_settings(self):
        self.cache = {}
        self._connect()

    def query(self, tmcontroller, unit):
        # We don't want to do lookups in case of misconfigurations like en->en
        if self.source_lang == self.target_lang:
            return

        query_str = unit.source
        if query_str in self.cache:
            _cached = self.cache[query_str]
            if _cached:
                # Only emit if we actually have something to offer
                self.emit('match-found', query_str, _cached)
        else:
            params = {}
            if self.checker:
                params['style'] = self.checker
            # A reply goes into the cache of its query, not one cleared since.
            callback = functools.partial(
                self._handle_matches, cache=self.cache, client=self.tmclient
            )
            self.tmclient.translate_unit(
                query_str, self.source_lang, self.target_lang, callback, params
            )

    def _handle_matches(self, widget, query_str, matches, cache=None, client=None):
        """Handle the matches when returned from self.tmclient."""
        if client is not None and client is not self.tmclient:
            return
        if cache is None:
            cache = self.cache
        # A reply of another shape than a list of matches is no matches (#4437).
        if not isinstance(matches, list):
            matches = []
        matches = [m for m in matches if isinstance(m, dict) and 'source' in m and 'target' in m]
        cache[query_str] = matches or None  # None instead of empty list
        if matches:
            for match in matches:
                match['tmsource'] = self.shortname
            self.emit('match-found', query_str, matches)

    def push_store(self, store_controller):
        """Add units in store to TM database on save."""
        units = []
        for unit in store_controller.store.get_units():
            if unit.istranslated():
                units.append(unit2dict(unit))
        self.tmclient.add_store(
            store_controller.store.get_filename(), units, self.source_lang, self.target_lang
        )
        self.cache = {}

    def upload_store(self, store_controller):
        """Upload store to TM server."""
        self.tmclient.upload_store(
            store_controller.store._trans_store, self.source_lang, self.target_lang
        )
        self.cache = {}


def unit2dict(unit):
    return {"source": unit.source, "target": unit.target, "context": unit.getcontext()}
