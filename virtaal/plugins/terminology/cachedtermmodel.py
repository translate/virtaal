#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

# Lives outside models/ so the plug-in controller doesn't list it as a
# terminology backend.

import logging
import os
import time
from urllib.parse import quote

from translate.search.match import terminologymatcher
from translate.storage import factory
from translate.storage.base import TranslationStore
from translate.storage.placeables.terminology import TerminologyPlaceable

from virtaal.common import pan_app
from virtaal.common.langpath import is_safe_lang_code, path_inside
from virtaal.common.utils import write_file_atomically
from virtaal.support.httpclient import HTTPClient

from .models.basetermmodel import BaseTerminologyModel

THREE_DAYS = 60 * 60 * 24 * 3


class DamagedCacheError(ValueError):
    """A cached file that no longer reads as its format."""


class CachedRemoteTerminologyModel(BaseTerminologyModel):
    """Terminology downloaded per language pair from a server and cached
    as a local file in C{TERMDIR}, refreshed when older than C{REFRESH_AGE}."""

    __gtype_name__ = None

    _l10n_URL = None
    """URL template, formatted with C{srclang} and C{tgtlang}."""
    TERMDIR = None
    """Directory holding the cached files."""
    DEFAULT_EXT = 'po'
    """Extension for a language pair with no cached file yet."""
    REFRESH_AGE = THREE_DAYS
    """Seconds before a cached file is checked again."""
    term_controller = None
    _destroyed = False

    # INITIALIZERS #
    def __init__(self, internal_name, controller):
        super().__init__(controller)
        self.internal_name = internal_name
        self.client = HTTPClient()
        self.client.set_virtaal_useragent()

        self.load_config()

        if not os.path.isdir(self.TERMDIR):
            os.mkdir(self.TERMDIR)

        self.main_controller = controller.main_controller
        self.term_controller = controller
        self.matcher = None
        self.init_matcher()

        lang_controller = self.main_controller.lang_controller
        self.source_lang = lang_controller.source_lang.code
        self.target_lang = lang_controller.target_lang.code
        self._signal_tracker.connect(
            lang_controller, 'source-lang-changed', self._on_lang_changed, 'source'
        )
        self._signal_tracker.connect(
            lang_controller, 'target-lang-changed', self._on_lang_changed, 'target'
        )

        self.update_terms()

    def init_matcher(self, filename=''):
        """
        Initialize the matcher to be used by the C{TerminologyPlaceable} parser.
        Return False if C{filename} exists but can't be loaded.
        """
        if self.matcher in TerminologyPlaceable.matchers:
            TerminologyPlaceable.matchers.remove(self.matcher)

        self.store = None
        if os.path.isfile(filename):
            logging.debug('Loading terminology from %s' % (filename))
            try:
                self.store = self._load_store(filename)
            except DamagedCacheError:
                logging.warning('Terminology file "%s" is damaged, downloading it again', filename)
            except Exception:
                logging.exception('Skipping terminology file "%s"' % (filename))
        loaded = self.store is not None or not os.path.isfile(filename)
        if self.store is None:
            logging.debug('Creating empty terminology store')
            self.store = TranslationStore()
        self.store.makeindex()
        self.matcher = terminologymatcher(self.store)
        TerminologyPlaceable.matchers.append(self.matcher)
        return loaded

    def destroy(self):
        self._destroyed = True
        if self.matcher in TerminologyPlaceable.matchers:
            TerminologyPlaceable.matchers.remove(self.matcher)
        super().destroy()

    # HOOKS #
    def _load_store(self, filename):
        return factory.getobject(filename)

    def _skips_language_pair(self, srclang, tgtlang):
        """Whether the server has nothing for this pair, so an empty
        store is used without fetching."""
        return False

    def _url_lang_code(self, langcode):
        """The language code as the server's URLs spell it."""
        return langcode

    def _accepts_response(self, content, ext):
        """Whether a 200 response is worth saving as an C{ext} file."""
        return True

    # ACCESSORS #
    def _get_curr_term_filename(self, srclang=None, tgtlang=None, ext=None):
        if srclang is None:
            srclang = self.source_lang
        if tgtlang is None:
            tgtlang = self.target_lang
        if not ext:
            ext = self.DEFAULT_EXT
        if not (is_safe_lang_code(srclang) and is_safe_lang_code(tgtlang)):
            return None

        base = '%s__%s' % (srclang, tgtlang)
        for filename in os.listdir(self.TERMDIR):
            # Exactly, or en__pt would find en__pt_BR's file (#4881).
            if filename.startswith(base + os.extsep):
                return filename
        return base + os.extsep + ext

    curr_term_filename = property(_get_curr_term_filename)

    def _term_path(self, srclang=None, tgtlang=None, ext=None):
        """The cache file for this language pair in TERMDIR, or None if
        a language code can't be part of a file name."""
        filename = self._get_curr_term_filename(srclang, tgtlang, ext)
        if filename is None:
            return None
        return path_inside(self.TERMDIR, filename)

    def _init_matcher_for(self, srclang, tgtlang, filename=''):
        """init_matcher(filename), unless the languages changed after
        srclang/tgtlang were requested."""
        if srclang is None or (srclang, tgtlang) == (self.source_lang, self.target_lang):
            self.init_matcher(filename)
            # The download ends after the unit was shown: mark its terms.
            if self.term_controller is not None:
                self.term_controller.rescan_current_unit()

    # METHODS #
    def update_terms(self, srclang=None, tgtlang=None):
        """Update the terminology file for the given language or all if none specified."""
        if srclang is None:
            srclang = self.source_lang
        if tgtlang is None:
            tgtlang = self.target_lang

        if srclang is None and tgtlang is None:
            # Update all files
            return

        if srclang is None or tgtlang is None:
            raise ValueError('Both srclang and tgtlang must be specified')

        if self._skips_language_pair(srclang, tgtlang):
            self.init_matcher()
            return

        if self._term_path(srclang, tgtlang) is None:
            logging.debug('No terminology file name for (%r, %r)' % (srclang, tgtlang))
            self.init_matcher()
            return

        if not self.is_update_needed(srclang, tgtlang):
            logging.debug('Skipping update for (%s, %s) language pair' % (srclang, tgtlang))
            if not self._load_cached_file(srclang, tgtlang):
                self._check_for_update(srclang, tgtlang)
            return

        self._update_term_file(srclang, tgtlang)

    def is_update_needed(self, srclang, tgtlang):
        localfile = self._term_path(srclang, tgtlang)
        if localfile is None or not os.path.isfile(localfile):
            return True
        stats = os.stat(localfile)
        from datetime import datetime

        return (time.mktime(datetime.now().timetuple()) - stats.st_mtime) > self.REFRESH_AGE

    def _check_for_update(self, srclang, tgtlang):
        localfile = self._term_path(srclang, tgtlang)
        if localfile is None:
            return
        key = pan_app.config_key(os.path.basename(localfile))
        etag = None
        if os.path.isfile(localfile) and key in self.config:
            etag = self.config[key]

        url = self._l10n_URL % {
            'srclang': quote(self._url_lang_code(srclang), safe=''),
            'tgtlang': quote(self._url_lang_code(tgtlang), safe=''),
        }

        if not os.path.isfile(localfile):
            localfile = None

        def callback(*args):
            return self._process_header(
                *args, localfile=localfile, srclang=srclang, tgtlang=tgtlang
            )

        if logging.root.level != logging.DEBUG:
            self.client.get(url, callback, etag, download=True)
        else:

            def error_log(request, result):
                logging.debug('Could not get %s: status %d' % (url, request.status))

            self.client.get(url, callback, etag, error_callback=error_log, download=True)

    def _get_ext_from_url(self, url):
        from urllib.parse import urlparse

        filename = os.path.basename(urlparse(url).path)
        if not filename or '.' not in filename:
            return None
        ext = filename.split('.')[-1]
        if not ext:
            ext = None
        return ext

    def _get_ext_from_store_guess(self, content):
        # content is real bytes, not str - BytesIO, not StringIO.
        from io import BytesIO

        from translate.storage.factory import _guess_extension

        s = BytesIO(content)
        try:
            return _guess_extension(s)
        except ValueError:
            pass
        return None

    def _process_header(self, request, result, localfile=None, srclang=None, tgtlang=None):
        if self._destroyed:
            # Turned off while it downloaded.
            return
        if request.status == 304:
            logging.debug('ETag matches for file %s :)' % (localfile))
        elif request.status == 200:
            if not localfile:
                ext = self._get_ext_from_url(request.get_effective_url())
                if ext is None:
                    ext = self._get_ext_from_store_guess(result)
                if ext is None:
                    logging.debug('Unable to determine extension for store. Defaulting to "po".')
                    ext = 'po'
                localfile = self._term_path(srclang, tgtlang, ext=ext)
                if localfile is None:
                    self._init_matcher_for(srclang, tgtlang)
                    return
            else:
                ext = os.path.splitext(localfile)[1].lstrip(os.extsep)

            if not self._accepts_response(result, ext):
                logging.debug(
                    'Response for %s does not parse as %s - discarding' % (localfile, ext)
                )
                self._init_matcher_for(
                    srclang, tgtlang, localfile if os.path.isfile(localfile) else ''
                )
                return

            logging.debug('Saving to %s' % (localfile))
            try:
                write_file_atomically(localfile, result)
            except OSError as e:
                logging.warning('Could not save %s: %s', localfile, e)
                self._init_matcher_for(
                    srclang, tgtlang, localfile if os.path.isfile(localfile) else ''
                )
                return

            # Headers are bytes too; only the stored etag value itself
            # is decoded to str (used later as a str header value).
            headers = request.result_headers.getvalue().splitlines()
            etag = ''
            etagline = [line for line in headers if line.lower().startswith(b'etag:')]
            if etagline:
                etag = etagline[0][7:-1].decode('ascii', errors='replace')
            self.config[pan_app.config_key(os.path.basename(localfile))] = etag
        else:
            # Keep the cached copy, and try again next time.
            logging.debug('Unhandled status code: %d' % (request.status))
            self._init_matcher_for(srclang, tgtlang, localfile or '')
            return

        if os.path.isfile(localfile):
            # Update mtime
            os.utime(localfile, None)
        self._init_matcher_for(srclang, tgtlang, localfile)

    def _update_term_file(self, srclang, tgtlang):
        """Update the terminology file for the given languages."""
        # The cached copy until a download replaces it: a failed one may
        # never call back.
        self._load_cached_file(srclang, tgtlang)
        self._check_for_update(srclang, tgtlang)

    def _load_cached_file(self, srclang, tgtlang):
        """Load the cached file for the language pair. If it can't be
        loaded, forget its ETag, so the next download replaces it
        instead of being told it is unchanged. Return whether it
        loaded."""
        localfile = self._term_path(srclang, tgtlang)
        if self.init_matcher(localfile or ''):
            return True
        self.config.pop(pan_app.config_key(os.path.basename(localfile)), None)
        return False

    # SIGNAL HANDLERS #
    def _on_lang_changed(self, lang_controller, lang, which):
        setattr(self, '%s_lang' % (which), lang)
        self.update_terms(self.source_lang, self.target_lang)
        # The term controller rescanned the unit shown before this model
        # had the new pair's glossary: mark its terms now (#5161).
        if self.term_controller is not None:
            self.term_controller.rescan_current_unit()
