#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging

from virtaal.common import pan_app
from virtaal.common.utils import encodable

from ..mtplaceables import without_accelerator
from .basetmmodel import BaseTMModel


class TMModel(BaseTMModel):
    """This is the Moses translation memory model.

    The plugin uses the Moses Statistical Machine Translation software's server to
    query over RPC for MT suggestions."""

    __gtype_name__ = 'MosesTMModel'
    display_name = _('Moses')
    description = _('Unreviewed machine translations from a Moses server')

    PREFETCH_MAX = 2
    default_config = {
        "fr->en": "http://localhost:8080",
        "prefetch": 2,
    }

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        self.internal_name = internal_name
        super().__init__(controller)

        self.load_config()
        self.clients = {}
        self._init_plugin()

    def _init_plugin(self):
        from virtaal.support.mosesclient import MosesClient

        # let's map servers to clients to detect duplicates
        client_map = {}
        for lang_pair, server in self.config.items():
            if lang_pair == 'prefetch':
                continue
            pair = pan_app.config_key(lang_pair).split("->")
            if len(pair) != 2:
                logging.debug('Moses: %r is not a "source->target" pair', lang_pair)
                continue
            if self.clients.get(pair[0]) is None:
                self.clients[pair[0]] = {}
            if server in client_map:
                client = client_map[server]
                client.set_multilang()
            else:
                client = MosesClient(server)
                client_map[server] = client
            self.clients[pair[0]].update({pair[1]: client})

    # METHODS #
    def query(self, tmcontroller, unit):
        srclang = pan_app.config_key(self.source_lang or '')
        tgtlang = pan_app.config_key(self.target_lang or '')
        client = self.clients.get(srclang, {}).get(tgtlang)
        if client is not None:
            query_str = str(unit.source)  # cast in case of multistrings
            if query_str in self.cache:
                self.emit('match-found', query_str, [self.cache[query_str]])
                return
            if self._awaiting(query_str) or not client.serves(self.target_lang):
                return

            cache = self.cache

            def callback(_sent, response):
                self._handle_response(query_str, response, cache=cache)

            sent = encodable(without_accelerator(query_str, self._accel_markers()))
            request = client.translate_unit(sent, callback, self.target_lang)
            self._await_reply(query_str, request)

    def requests_in_flight(self):
        clients = {id(c): c for targets in self.clients.values() for c in targets.values()}
        return sum(len(c.requests) for c in clients.values())

    def _handle_response(self, id, response, cache=None):
        if cache is None:
            cache = self.cache
        if not response:
            return
        result = {
            'source': id,
            'target': response,
            # l10n: Try to keep this as short as possible. Feel free to transliterate in CJK languages for vertical display optimization.
            'tmsource': _('Moses'),
        }

        cache[id] = result
        # Not for a reply asked for before a language or style change.
        if cache is self.cache:
            self.emit('match-found', id, [result])
