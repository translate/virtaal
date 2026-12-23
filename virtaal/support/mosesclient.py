#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import xmlrpc.client as xmlrpclib

from gi.repository import GObject

from virtaal.support.httpclient import HTTPClient, HTTPRequest, loggable_url
from virtaal.support.translate_compat import forceunicode

# Moses handles these characters as spaced out
punc_symbols = '''.,?!:;'"“”‘’—)'''
punc_tuples = [(c, " %s" % c) for c in punc_symbols]


def prepare(query_str):
    query_str = query_str.lower()
    for c, repl in punc_tuples:
        query_str = query_str.replace(c, repl)
    query_str = query_str.replace("(", "( ")
    # Newlines need special handling since Moses doesn't support it:
    query_str = query_str.replace("\n", " __::__ ")
    return query_str


def fixup(source, response):
    source = forceunicode(source)
    response = forceunicode(response)
    from translate.filters.autocorrect import correct

    tmp = correct(source, response)
    if tmp:
        response = tmp
    response = response.replace(" __::__ ", "\n")
    # and again for the sake of \n\n:
    response = response.replace("__::__ ", "\n")
    response = response.replace("( ", "(")
    for c, repl in punc_tuples:
        response = response.replace(repl, c)
    return response


class MosesClient(GObject.GObject, HTTPClient):
    """A client to communicate with a moses XML RPC servers"""

    __gtype_name__ = 'MosesClient'
    __gsignals__ = {
        'source-lang-changed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
        'target-lang-changed': (GObject.SignalFlags.RUN_LAST, None, (str,)),
    }

    def __init__(self, url):
        super().__init__()
        HTTPClient.__init__(self)

        self.url = url + '/RPC2'
        self.multilang = False
        # Target languages the server said it has no system for.
        self.unknown_systems = set()

    def set_multilang(self, state=True):
        """Enable multilingual support.

        If this is set, the plugin will specify the 'system' parameter when
        communicating with the Moses XML RPC server."""
        self.multilang = state

    def serves(self, target_language):
        """Whether to ask this server for target_language at all."""
        return not (self.multilang and target_language in self.unknown_systems)

    def translate_unit(self, unit_source, callback=None, target_language=None):
        parameters = {
            'text': prepare(unit_source),
        }
        if self.multilang:
            parameters['system'] = target_language

        request_body = xmlrpclib.dumps((parameters,), "translate").encode('utf-8')
        request = HTTPRequest(
            self.url,
            "POST",
            request_body,
            headers=["Content-Type: text/xml", "Content-Length: %s" % len(request_body)],
        )
        request.source_text = unit_source
        request.target_language = target_language
        self.add(request)

        if callback:

            def call_callback(request, response):
                return callback(
                    request.source_text,
                    self._handle_response(request.source_text, response, request.target_language),
                )

            request.connect("http-success", call_callback)
        return request

    def _loads_safe(self, response, target_language=None):
        """Does the loading of the XML-RPC response, but handles exceptions."""
        try:
            (data,), _fish = xmlrpclib.loads(response)
        except xmlrpclib.Fault as exc:
            if "Unknown translation system id" in exc.faultString and self.multilang:
                # Only this language: without 'system' a server shared by
                # several pairs answers in its default one.
                logging.info(
                    "%s has no Moses system for %s", loggable_url(self.url), target_language
                )
                self.unknown_systems.add(target_language)
            else:
                logging.debug('XML-RPC fault: %s' % (exc.faultString))
            return None
        except Exception as exc:
            logging.debug('XML-RPC exception: %s' % (exc))
            return None
        return data

    def _handle_response(self, id, response, target_language=None):
        """Use the same format as tmserver."""
        suggestion = self._loads_safe(response, target_language)
        if not suggestion:
            return None
        return fixup(id, forceunicode(suggestion['text']))
