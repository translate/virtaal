#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import re
from html import entities as htmlentitydefs

from gi.repository import GObject

from virtaal.common import SignalTracker
from virtaal.common.configurable import Configurable
from virtaal.models.basemodel import BaseModel


# http://effbot.org/zone/re-sub.htm#unescape-html
def unescape_html_entities(text):
    def fixup(m):
        text = m.group(0)
        entity = htmlentitydefs.entitydefs.get(text[1:-1])
        if not entity:
            if text[:2] == "&#":
                try:
                    return chr(int(text[2:-1]))
                except ValueError:
                    pass
        else:
            return entity
        return text

    return re.sub(r"&(#[0-9]+|\w+);", fixup, text)


class BaseTMModel(BaseModel, Configurable):
    """The base interface to be implemented by all TM backend models."""

    __gtype_name__ = None
    __gsignals__ = {
        'match-found': (
            GObject.SignalFlags.RUN_FIRST,
            None,
            (
                GObject.TYPE_STRING,
                GObject.TYPE_PYOBJECT,
            ),
        ),
        # Emitted once changed settings are in use.
        'settings-changed': (GObject.SignalFlags.RUN_FIRST, None, ()),
    }

    CONFIG_FILENAME = "tm.ini"
    CONFIG_PRIVATE = True  # machine translation API keys (#4749)

    description = ""
    """A description of the backend. Will be displayed to users."""
    display_name = None
    """The backend's name, suitable for display."""

    configure_func = None
    """A function that starts the configuration, if available."""
    online_service = None
    """The outside service, by name, this backend sends the text being
    translated to; None if it sends none (#1301)."""
    terms_url = None
    """That service's terms of service, if it has any."""

    settings = ()
    """The settingsdialog.Field()s Configure… edits, if any (#1519)."""

    languages_known = True
    """False while a model is still fetching the languages it supports."""

    # Each backend declares its own PREFETCH_MAX, the most units ahead it
    # may be queried for (0-2; 0 for none), and a "prefetch" default in
    # default_config: the user's choice, up to that.

    # Replaced, never changed in place: the queries sent and not yet
    # answered, each with the cache its reply belongs in.
    _awaited = {}

    # INITIALIZERS #
    def __init__(self, controller):
        """Initialise the model and connects it to the appropriate events.

        Only call this from child classes once the object was successfully
        created and want to be connected to signals."""
        super().__init__()
        # Some backends load their config before this.
        if not hasattr(self, 'config'):
            self.config = {}
        self.controller = controller
        self._signal_tracker = SignalTracker()
        self._signal_tracker.connect(self.controller, 'start-query', self.query)

        # static suggestion cache for slow TM queries
        self.cache = {}

        self.source_lang = None
        self.target_lang = None
        self.checker = None
        lang_controller = self.controller.main_controller.lang_controller
        checks_controller = self.controller.main_controller.checks_controller
        self._set_source_lang(None, lang_controller.source_lang.code)
        self._set_target_lang(None, lang_controller.target_lang.code)
        self._set_checker(None, checks_controller.code)
        self._signal_tracker.connect(lang_controller, 'source-lang-changed', self._set_source_lang)
        self._signal_tracker.connect(lang_controller, 'target-lang-changed', self._set_target_lang)
        self._signal_tracker.connect(checks_controller, 'checker-set', self._set_checker)
        if self.settings:
            self.configure_func = self.configure

    # METHODS #
    def destroy(self):
        self.save_config()
        self._signal_tracker.disconnect_all()

    def configure(self, parent):
        from virtaal.views.widgets.settingsdialog import SettingsDialog

        values = SettingsDialog(parent, self.display_name, self.settings, self.config).run()
        if values is not None:
            self.update_settings(values)

    def update_settings(self, values):
        """Save values, from the settings dialog, and use them now."""
        if all(str(self.config.get(key, '')) == value for key, value in values.items()):
            return
        self.config.update(values)
        self.save_config()
        self.apply_settings()
        self.emit('settings-changed')

    def apply_settings(self):
        """Models with settings override this to use changed config."""
        pass

    def query(self, tmcontroller, unit):
        """Attempt to give suggestions applicable to query_str.

        All TM backends must implement this method, check for
        suggested translations for unit, emit "match-found" on success."""
        pass

    def prefetch_depth(self):
        """How many units ahead to look up: the "prefetch" setting, within
        0 and PREFETCH_MAX."""
        ceiling = getattr(self, 'PREFETCH_MAX', 0)
        default = self.default_config.get('prefetch', 0)
        value = self.config.get('prefetch', default)
        try:
            depth = int(value)
        except (TypeError, ValueError):
            logging.debug('%s: prefetch %r is not a number; using %s', self, value, default)
            depth = int(default)
        if not 0 <= depth <= ceiling:
            logging.debug('%s: prefetch %r is outside 0-%d', self, value, ceiling)
        return max(0, min(depth, ceiling))

    def prefetch(self, unit):
        """Look unit up ahead of its arrival, so its answer is cached.
        Not while a query waits on the languages: it would replace it."""
        if (
            self.languages_known
            and getattr(self, '_held_query', None) is None
            and not self.has_cached(unit.source)
        ):
            self.query(self.controller, unit)

    def has_cached(self, query_str):
        """Whether a query for query_str needs no wait."""
        return query_str in self.cache or self._awaiting(query_str)

    def _awaiting(self, query_str):
        """Whether query_str's answer for the current languages and style
        is on its way."""
        return self._awaited.get(query_str) is self.cache

    def _await_reply(self, query_str, request):
        """Count query_str's answer as on its way until request ends.
        Returns the cache its reply belongs in."""
        cache = self.cache
        self._awaited = {**self._awaited, query_str: cache}

        def done(_request, _result):
            if self._awaited.get(query_str) is cache:
                self._awaited = {k: v for k, v in self._awaited.items() if k != query_str}

        for signal in (
            'http-success',
            'http-redirect',
            'http-client-error',
            'http-server-error',
            'http-failed',
        ):
            request.connect(signal, done)
        return cache

    def requests_in_flight(self):
        """How many of this model's requests are still unanswered."""
        return 0

    def hold_until_languages_known(self, tmcontroller, unit):
        """True if the model knows its languages. Otherwise keep this query
        to run once they are known, and return False (#4677)."""
        if self.languages_known:
            return True
        self._held_query = (tmcontroller, unit)
        return False

    def set_languages_known(self):
        """Mark the languages as known and run the query held until then."""
        self.languages_known = True
        held, self._held_query = getattr(self, '_held_query', None), None
        if held is not None:
            self.query(*held)

    def set_source_lang(self, language):
        """models override this to implement their own
        source-lang-changed event handlers"""
        pass

    def set_target_lang(self, language):
        """models override this to implement their own
        target-lang-changed event handlers"""
        pass

    def set_checker(self, checker):
        """models override this to implement their own
        checker-set event handlers"""
        pass

    def _set_source_lang(self, controller, language):
        """private method for baseline handling of source language
        change events"""
        if language != self.source_lang:
            self.source_lang = language
            self.cache = {}
            self.set_source_lang(language)

    def _set_target_lang(self, controller, language):
        """private method for baseline handling of target language change events"""
        if language != self.target_lang:
            self.target_lang = language
            self.cache = {}
            self.set_target_lang(language)

    def _set_checker(self, controller, checker):
        """private method for handling of project style change events"""
        if checker != self.checker:
            self.checker = checker
            # Matches can depend on the style sent with the query.
            self.cache = {}
            self.set_checker(checker)
