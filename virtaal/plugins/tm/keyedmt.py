#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

# Lives outside models/ so the plug-in controller doesn't list it as a
# TM backend.

import json
import logging
import time

from virtaal.support.httpclient import HTTPClient

from . import mtplaceables
from .models.basetmmodel import BaseTMModel
from .models.remotetm import retry_after


class KeyedMTModel(BaseTMModel):
    """Machine translations from an online service used with the user's
    API key: one string per request, cached, nothing sent while the
    service asks to wait, and nothing at all once it refuses the key."""

    __gtype_name__ = None

    service_name = None
    """The service's name in log messages."""
    STOP_STATUSES = ()
    """HTTP statuses that stop all queries: a refused key, used-up quota."""
    WAIT_STATUSES = ()
    """HTTP statuses that mean wait and ask again, as a server problem
    does."""

    RETRY_AFTER = 60
    """Seconds to send nothing after a refusal to answer now, without a
    Retry-After."""
    MAX_RETRY_AFTER = 900

    protection = None
    """How the source's placeables are marked up for the service, as an
    mtplaceables style; None to send it without placeable markup."""

    client = None
    _stopped = False
    _retry_at = 0.0

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        self.internal_name = internal_name
        super().__init__(controller)
        self.load_config()
        self._start()

    def _start(self):
        self._retry_at = 0.0
        self._stopped = False
        if not self._key():
            self._stop("An API key is needed to use %s" % self.service_name)
            return
        if self.client is None:
            self.client = HTTPClient()
        self._get_languages()

    def _key(self):
        return self.config['api_key'].strip()

    def _credentials(self):
        """The settings a reply is for: replies sent with others are
        dropped."""
        return self.config['api_key']

    def _send(self, request, on_success, on_error, keyed=True):
        credentials = self._credentials()

        def for_credentials(handler):
            # Replies for credentials since replaced are dropped.
            def on_reply(request, value):
                if not keyed or credentials == self._credentials():
                    handler(request, value)

            return on_reply

        if self.client.add(request) is False:
            # The client's queue was full.
            on_error(request, None)
            return False
        request.connect('http-success', for_credentials(on_success))
        for signal in ('http-client-error', 'http-server-error', 'http-failed'):
            request.connect(signal, for_credentials(on_error))
        return True

    # HOOKS #
    def _get_languages(self):
        """Make the supported languages known, once a key is set."""
        self._fetch_languages()

    def _fetch_languages(self):
        """Ask for the supported languages, answered to got_languages()."""
        raise NotImplementedError

    def _has_languages(self):
        """Whether usable supported languages arrived."""
        raise NotImplementedError

    def _keep_languages(self, reply):
        """Keep the supported languages from the decoded reply, if it has
        usable ones; whether it did. Raise ValueError, KeyError, TypeError
        or AttributeError for a reply not in the service's shape."""
        raise NotImplementedError

    def _language_pair(self):
        """The service's (source, target) codes for the current languages;
        None if it doesn't support them, () if there is nothing to
        translate."""
        raise NotImplementedError

    def _translate_request(self, protected, source_lang, target_lang):
        """The RESTRequest asking for the translation of protected, an
        mtplaceables.Protected; None if it is too long for the service. A
        cut text would be translated only in part, so it isn't sent."""
        raise NotImplementedError

    def _translation(self, reply):
        """The translation in the decoded reply; raise ValueError, KeyError,
        IndexError or TypeError for an unusable one."""
        raise NotImplementedError

    def _tmsource(self):
        """The suggestion's source, for display."""
        raise NotImplementedError

    # METHODS #
    def apply_settings(self):
        self.cache = {}
        self._start()

    def query(self, tmcontroller, unit):
        if self._stopped or not self.hold_until_languages_known(tmcontroller, unit):
            return
        if not self._has_languages():
            if not self._waiting():
                # No usable language list yet: ask again.
                self._fetch_languages()
                self.hold_until_languages_known(tmcontroller, unit)
            return
        if not self.source_lang or not self.target_lang:
            return
        pair = self._language_pair()
        if not pair:
            if pair is None:
                logging.debug(
                    '%s: language pair not supported: %s => %s',
                    self.service_name,
                    self.source_lang,
                    self.target_lang,
                )
            return

        query_str = unit.source
        protected = self._protect(query_str)
        # Strings that differ only in placeables can share a translation.
        if protected.text in self.cache:
            self._found(query_str, protected, self.cache[protected.text])
            return
        if self._waiting() or self._awaiting(query_str):
            return
        request = self._translate_request(protected, *pair)
        if request is None:
            self.cache[protected.text] = None
            return
        cache = self.cache
        if self._send(
            request,
            lambda request, value: self.got_translation(request, value, query_str, cache),
            lambda request, value: self.got_error(request, value, query_str),
        ):
            self._await_reply(query_str, request)

    def has_cached(self, query_str):
        # Also true where nothing would be sent.
        return (
            self._stopped
            or self._waiting()
            or self._awaiting(query_str)
            or self._protect(query_str).text in self.cache
        )

    def _protect(self, query_str):
        if self.protection is None:
            text = mtplaceables.without_accelerator(query_str, self._accel_markers())
            return mtplaceables.Protected(text, (), False, text)
        return self.protection.protect(query_str, self._accel_markers())

    def _found(self, query_str, protected, text):
        if text is None:
            self.emit('match-found', query_str, [])
            return
        restored = mtplaceables.Restored(text, text)
        if protected.markup:
            restored = self.protection.restore(text, protected)
            if restored.returned != restored.text:
                logging.debug('%s: placeables moved in %r', self.service_name, text)
        match = mtplaceables.suggestion(query_str, restored, self._tmsource())
        self.emit('match-found', query_str, [match])

    def requests_in_flight(self):
        return len(self.client.requests) if self.client is not None else 0

    def got_translation(self, request, val, query_str, cache=None):
        if cache is None:
            cache = self.cache
        try:
            text = self._translation(json.loads(val))
        except (ValueError, KeyError, IndexError, TypeError) as e:
            logging.debug('%s: unexpected reply: %s', self.service_name, e)
            return
        if not isinstance(text, str) or not text.strip():
            return
        protected = self._protect(query_str)
        cache[protected.text] = text
        # Not for a reply asked for before a language or style change.
        if cache is self.cache:
            self._found(query_str, protected, text)

    def got_languages(self, request, val):
        try:
            kept = self._keep_languages(json.loads(val))
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            self._stop("Unexpected language list: %s" % e)
            return
        if not kept:
            self._wait(request, 'no usable languages')
        self.set_languages_known()

    def got_error(self, request, status, query_str):
        if not self._wait_or_stop(request, status):
            # 400, 413, ...: this string only.
            logging.debug('%s: no translation (HTTP %s)', self.service_name, status)

    def _languages_failed(self, request, status):
        if not self._wait_or_stop(request, status):
            self._stop("Language list refused (HTTP %s)" % status)
        self.set_languages_known()

    def _wait_or_stop(self, request, status):
        """Stop for a STOP_STATUSES status; wait for any other that isn't
        for this string only. Whether it did either."""
        if status in self.STOP_STATUSES:
            self._stop("HTTP %s" % status)
            return True
        if self._string_only(status):
            return False
        self._wait(request, 'HTTP %s' % status if isinstance(status, int) else 'no reply')
        return True

    def _string_only(self, status):
        """Whether an error's status (None for no reply) refuses only the
        string asked for: a 4xx not in WAIT_STATUSES."""
        return isinstance(status, int) and status not in self.WAIT_STATUSES and 400 <= status < 500

    def _wait(self, request, reason):
        """Send nothing for Retry-After seconds, or RETRY_AFTER."""
        headers = getattr(request, 'result_headers', None)
        seconds = retry_after(
            headers.getvalue() if headers is not None else b'',
            self.RETRY_AFTER,
            self.MAX_RETRY_AFTER,
        )
        logging.debug('%s: sending nothing for %d s (%s)', self.service_name, seconds, reason)
        self._retry_at = time.monotonic() + seconds

    def _waiting(self):
        return time.monotonic() < self._retry_at

    def _stop(self, reason):
        """Send nothing until the settings change or Virtaal starts again."""
        self._stopped = True
        logging.debug("Stopping all queries for %s. %s", self.service_name, reason)
        self.set_languages_known()
