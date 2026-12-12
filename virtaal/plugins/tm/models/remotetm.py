#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import email.utils
import functools
import logging
import time
from datetime import UTC

from .basetmmodel import BaseTMModel


class TMModel(BaseTMModel):
    """TM back-end that allows Virtaal to connect to a remote TM server."""

    __gtype_name__ = 'RemoteTMModel'
    display_name = _('Remote Server')
    description = _('A translation memory server')
    # l10n: Try to keep this as short as possible.
    shortname = _('Remote TM')

    PREFETCH_MAX = 2
    default_config = {
        "host": "localhost",
        "port": "55555",
        # What virtaal.support.tmserver prints when it starts.
        "token": "",
        "prefetch": 2,
    }

    RETRY_AFTER = 60
    """Seconds to send nothing after "too many requests" without a Retry-After."""
    MAX_RETRY_AFTER = 900

    # Replaced, never changed in place: the requests sent and not yet
    # answered, by query string, and when sending may resume.
    _pending = {}
    _retry_at = 0.0
    # Counts the times the server learnt new units.
    _generation = 0

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        super().__init__(controller)
        self.internal_name = internal_name
        self.load_config()
        url = "http://%s:%s/tmserver" % (self.config["host"], self.config["port"])

        from virtaal.support import tmclient

        self.tmclient = tmclient.TMClient(url, self.config.get("token"))
        self.tmclient.set_virtaal_useragent()

    # METHODS #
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
            self._request(query_str)

    def prefetch(self, unit):
        if not self.has_cached(unit.source):
            self._request(unit.source)

    def has_cached(self, query_str):
        # Also true where nothing would be sent.
        return (
            self.source_lang == self.target_lang
            or query_str in self.cache
            or self._sent(query_str)
            or time.monotonic() < self._retry_at
        )

    def requests_in_flight(self):
        return len(getattr(self.tmclient, 'requests', ()))

    def _key(self):
        return (self.source_lang, self.target_lang, self.checker, self._generation)

    def _sent(self, query_str):
        """Whether query_str's answer for these languages is on its way."""
        request = self._pending.get(query_str)
        return request is not None and request.tm_key == self._key()

    def _request(self, query_str):
        # A string already sent shows when its answer lands.
        if self._sent(query_str) or time.monotonic() < self._retry_at:
            return
        params = {}
        if self.checker:
            params['style'] = self.checker
        # A reply goes into the cache of its query, not one cleared since.
        callback = functools.partial(self._handle_matches, cache=self.cache)
        request = self.tmclient.translate_unit(
            query_str, self.source_lang, self.target_lang, callback, params
        )
        if request is None:
            # The client's queue was full.
            return
        request.tm_key = self._key()
        self._pending = {**self._pending, query_str: request}
        for signal in (
            'http-success',
            'http-redirect',
            'http-client-error',
            'http-server-error',
            'http-failed',
        ):
            request.connect(signal, self._on_request_done, query_str)

    def _on_request_done(self, request, result, query_str):
        if self._pending.get(query_str) is request:
            self._pending = {k: v for k, v in self._pending.items() if k != query_str}
        if result not in (429, 503):
            return
        headers = getattr(request, 'result_headers', None)
        seconds = retry_after(
            headers.getvalue() if headers is not None else b'',
            self.RETRY_AFTER if result == 429 else None,
            self.MAX_RETRY_AFTER,
        )
        if seconds:
            logging.debug('%s: sending nothing for %d s (HTTP %d)', self, seconds, result)
            self._retry_at = time.monotonic() + seconds

    def _handle_matches(self, widget, query_str, matches, cache=None):
        """Handle the matches when returned from self.tmclient."""
        if getattr(widget, 'tm_key', self._key()) != self._key():
            # Asked for before a language or style change, or a save.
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
        self._generation += 1

    def upload_store(self, store_controller):
        """Upload store to TM server."""
        self.tmclient.upload_store(
            store_controller.store._trans_store, self.source_lang, self.target_lang
        )
        self.cache = {}
        self._generation += 1


def unit2dict(unit):
    return {"source": unit.source, "target": unit.target, "context": unit.getcontext()}


def retry_after(headers, default, maximum):
    """Seconds to wait from the last Retry-After in raw response headers,
    from 1 to maximum, or default."""
    value = None
    for line in headers.decode('latin-1').splitlines():
        name, _sep, rest = line.partition(':')
        if name.strip().lower() == 'retry-after':
            value = rest.strip()
    if value is None:
        return default
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = email.utils.parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return default
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = when.timestamp() - time.time()
    return max(1, min(seconds, maximum))
