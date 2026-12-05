#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import os
import time
from urllib.parse import quote

from translate.lang.data import normalize_code
from translate.storage import factory
from translate.storage.base import TranslationStore
from translate.storage.placeables.terminology import TerminologyPlaceable

from virtaal.common import pan_app
from virtaal.common.langpath import is_safe_lang_code, path_inside
from virtaal.common.utils import write_file_atomically
from virtaal.support.dictionary_source import lookup_codes
from virtaal.support.httpclient import HTTPClient
from virtaal.support.match_compat import terminologymatcher

from .basetermmodel import BaseTerminologyModel

THREE_DAYS = 60 * 60 * 24 * 3


class TerminologyModel(BaseTerminologyModel):
    """A terminology back-end to access community-maintained localization terminology.

        Was originally Translate.org.za's own terminology.locamotion.org,
        a set of static per-language-pair files - now decommissioned.
        Replaced with Mozilla's Pontoon terminology
        (pontoon.mozilla.org/terminology/<locale>.tbx), a live,
        actively-maintained source. Two structural differences from the
        old source that matter here: (1) English-source only - Pontoon's
        terminology has no concept of an arbitrary source language,
        every file is English-to-<locale>, so this model only fetches
        anything when the project's own source language is English;
        other source languages get an empty store, same as before this
        file existed at all. (2) TBX-Basic format (ISO 30042:ed-2, root
        <tbx style="dca" type="TBX-Basic">, <conceptEntry> entries), not
        the older MARTIF-rooted TBX (root <martif>, <termEntry>)
        translate-toolkit's own tbx.py module supports - parsed directly
        in this file (_parse_tbx_basic()) rather than waiting on/
        extending translate-toolkit's own TBX support.
        """

    __gtype_name__ = 'PontoonTerminology'
    display_name = _('Mozilla Pontoon')
    description = _('Community localization terminology from Mozilla Pontoon')

    # Locale-only (no source language segment) - see class docstring.
    _l10n_URL = 'https://pontoon.mozilla.org/terminology/%(tgtlang)s.tbx'

    TERMDIR = os.path.join(pan_app.get_config_dir(), 'pontoon')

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
        self._signal_tracker.connect(lang_controller, 'source-lang-changed', self._on_lang_changed, 'source')
        self._signal_tracker.connect(lang_controller, 'target-lang-changed', self._on_lang_changed, 'target')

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
                if filename.lower().endswith('.tbx'):
                    # Pontoon exports TBX-Basic, which translate-toolkit's
                    # MARTIF-based tbx.py doesn't parse.
                    with open(filename, 'rb') as f:
                        self.store = _parse_tbx_basic(f.read(), filename)
                else:
                    self.store = factory.getobject(filename)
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


    # ACCESSORS #
    def _get_curr_term_filename(self, srclang=None, tgtlang=None, ext=None):
        if srclang is None:
            srclang = self.source_lang
        if tgtlang is None:
            tgtlang = self.target_lang
        if not ext:
            # Pontoon only ever serves .tbx - see class docstring. 'po'
            # was the old terminology.locamotion.org source's format.
            ext = 'tbx'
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

        if not _is_english(srclang):
            # Pontoon's terminology is English-source only (see class
            # docstring) - nothing to fetch for any other source
            # language. Same end state as before this source existed:
            # an empty store, no placeable matches, no error.
            logging.debug('Source language %r is not English - Pontoon terminology has nothing to offer, using an empty store' % (srclang,))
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
        return (time.mktime(datetime.now().timetuple()) - stats.st_mtime) > THREE_DAYS

    def _check_for_update(self, srclang, tgtlang):
        localfile = self._term_path(srclang, tgtlang)
        if localfile is None:
            return
        filename = os.path.basename(localfile)
        etag = None
        if os.path.isfile(localfile) and _config_key(filename) in self.config:
            etag = self.config[_config_key(filename)]

        url = self._l10n_URL % {
            'srclang': quote(_pontoon_locale_code(srclang), safe=''),
            'tgtlang': quote(_pontoon_locale_code(tgtlang), safe=''),
        }

        if not os.path.isfile(localfile):
            localfile = None
        callback = lambda *args: self._process_header(*args, localfile=localfile, srclang=srclang, tgtlang=tgtlang)

        if logging.root.level != logging.DEBUG:
            self.client.get(url, callback, etag, download=True)
        else:
            def error_log(request, result):
                logging.debug('Could not get %s: status %d' % (url, request.status))
            self.client.get(url, callback, etag, error_callback=error_log, download=True)

    def _get_ext_from_url(self, url):
        from urllib.parse import urlparse
        parsed = urlparse(url)
        #dir, filename = os.path.split(parsed.path)
        #rewritten for compatibility with Python 2.4:
        dir, filename = os.path.split(parsed[2])
        if not filename or '.' not in filename:
            return None
        ext = filename.split('.')[-1]
        if not ext:
            ext = None
        return ext

    def _get_ext_from_store_guess(self, content):
        # content (from _process_header's result, ultimately
        # httpclient.py's BytesIO().getvalue()) is real bytes, not str -
        # BytesIO, not StringIO. translate.storage.factory's own guess
        # function was also renamed upstream from the misspelled
        # _guessextention to _guess_extension.
        from io import BytesIO

        from translate.storage.factory import _guess_extension
        s = BytesIO(content)
        try:
            return _guess_extension(s)
        except ValueError:
            pass
        return None

    def _parses_as(self, content, ext):
        """Whether a 200 response is a real C{ext} file: a captive portal
        or proxy answers with its own page and a 200 status."""
        if ext.lower() == 'tbx':
            # _parse_tbx_basic() takes anything, as an empty store.
            return _is_tbx(content)
        from io import BytesIO

        buf = BytesIO(content)
        buf.name = 'dummy.%s' % (ext)
        try:
            factory.getobject(buf)
        except Exception:
            return False
        return True

    def _process_header(self, request, result, localfile=None, srclang=None, tgtlang=None):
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

            if not self._parses_as(result, ext):
                logging.debug('Response for %s does not parse as %s - discarding' % (localfile, ext))
                self._init_matcher_for(srclang, tgtlang, localfile if os.path.isfile(localfile) else '')
                return

            logging.debug('Saving to %s' % (localfile))
            try:
                write_file_atomically(localfile, result)
            except OSError as e:
                logging.warning('Could not save %s: %s', localfile, e)
                self._init_matcher_for(srclang, tgtlang, localfile if os.path.isfile(localfile) else '')
                return

            # request.result_headers is httpclient.py's own BytesIO too -
            # .getvalue().splitlines() is a list of bytes lines, so the
            # b'etag:' match and slice both work in bytes; only the
            # stored value itself is decoded to str, since self.config's
            # value ends up formatted into a str header
            # ('If-None-Match: "%s"' % etag) in _check_for_update().
            headers = request.result_headers.getvalue().splitlines()
            etag = ''
            etagline = [l for l in headers if l.lower().startswith(b'etag:')]
            if etagline:
                etag = etagline[0][7:-1].decode('ascii', errors='replace')
            self.config[_config_key(os.path.basename(localfile))] = etag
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
        filename = os.path.basename(localfile)
        for key in (filename, _config_key(filename)):
            self.config.pop(key, None)
        return False


    # SIGNAL HANDLERS #
    def _on_lang_changed(self, lang_controller, lang, which):
        setattr(self, '%s_lang' % (which), lang)
        self.update_terms(self.source_lang, self.target_lang)


def _config_key(filename):
    """The key a cached file's ETag is saved under. terminology.ini's
        keys come back lowercased (RawConfigParser): en__pt_BR.tbx's ETag
        is read back under en__pt_br.tbx (#4897)."""
    return filename.lower()


def _is_english(langcode):
    """Whether the given language code is some variety of English
        (en, en_US, en-GB, ...) - Pontoon's terminology is English-source
        only, see TerminologyModel's own docstring."""
    normalized = normalize_code(langcode)
    return bool(normalized) and normalized.split('-')[0] == 'en'


# Pontoon's locales with a region or variant, spelled as its file
# names are (case matters), and the languages it has only with one.
_PONTOON_REGIONAL = (
    'ca-valencia', 'en-CA', 'en-GB', 'en-ZA', 'es-AR', 'es-CL', 'es-ES',
    'es-MX', 'fy-NL', 'ga-IE', 'gu-IN', 'hi-IN', 'hy-AM', 'nan-tw',
    'nb-NO', 'ne-NP', 'nn-NO', 'pa-IN', 'pa-PK', 'pap-AW', 'pt-BR',
    'pt-PT', 'rm-sursilv', 'rm-vallader', 'sv-SE', 'zh-CN', 'zh-HK',
    'zh-TW',
)
_PONTOON_REGIONAL_BY_LOWER = {code.lower(): code for code in _PONTOON_REGIONAL}
_PONTOON_REGION_ONLY = frozenset(
    ('en', 'fy', 'ga', 'gu', 'hy', 'nan', 'nb', 'ne', 'nn', 'pa', 'sv', 'zh'))


def _pontoon_locale_code(langcode):
    """The Pontoon locale for a Virtaal language code: the code itself
        if Pontoon has it, else the first of lookup_codes() it has
        (sv: sv-SE), else the bare language (bn_IN: bn)."""
    code = langcode.replace('-', '_')
    lang = code.split('@')[0].split('_')[0].lower()
    candidates = [code] + lookup_codes(code)
    if '@' not in code:
        candidates += lookup_codes(lang)
    for candidate in candidates:
        pontoon = _bcp47_code(candidate)
        if pontoon.lower() in _PONTOON_REGIONAL_BY_LOWER:
            return _PONTOON_REGIONAL_BY_LOWER[pontoon.lower()]
        if pontoon == lang and lang not in _PONTOON_REGION_ONLY:
            return pontoon
    return _bcp47_code(code)


def _bcp47_code(langcode):
    """A Virtaal-style language code (e.g. "en_GB") with a hyphen and
        the region uppercase ("en-GB"): Pontoon's file names are
        case-sensitive."""
    normalized = normalize_code(langcode)
    parts = normalized.split('-')
    if len(parts) > 1:
        parts[1] = parts[1].upper()
    return '-'.join(parts)


# TBX-Basic dialect (ISO 30042:ed-2) namespace - what Pontoon actually
# exports. Distinct from, and structurally incompatible with, the older
# MARTIF-rooted TBX translate-toolkit's own tbx.py module supports (see
# TerminologyModel's own docstring).
_TBX_BASIC_NS = 'urn:iso:std:iso:30042:ed-2'
_XML_NS = 'http://www.w3.org/XML/1998/namespace'


def _is_tbx(content):
    """Whether content is a TBX document."""
    from lxml import etree

    try:
        root = etree.fromstring(content)
    except (etree.Error, ValueError):
        return False
    qname = etree.QName(root)
    return qname.namespace == _TBX_BASIC_NS and qname.localname == 'tbx'


def _parse_tbx_basic(content, filename=''):
    """Parse a TBX-Basic (ISO 30042:ed-2) document's bytes into a plain
        C{TranslationStore}, one unit per concept entry that has both an
        English source term and a target-language term. Malformed or
        genuinely empty input (e.g. a locale Pontoon has no terminology
        for - a valid header with a completely empty <body>) both just
        produce an empty store, matching this model's existing "nothing
        to show" behaviour rather than raising; C{filename} names the
        malformed file in the log."""
    store = TranslationStore()
    from lxml import etree
    try:
        root = etree.fromstring(content)
    except etree.Error as e:
        logging.warning('Skipping terminology file "%s": %s' % (filename, e))
        return store

    ns = {'t': _TBX_BASIC_NS, 'xml': _XML_NS}
    for entry in root.findall('.//t:conceptEntry', ns):
        source_term = None
        target_term = None
        for langsec in entry.findall('t:langSec', ns):
            lang = langsec.get('{%s}lang' % (_XML_NS,)) or ''
            term_el = langsec.find('t:termSec/t:term', ns)
            if term_el is None or not term_el.text:
                continue
            if _is_english(lang):
                source_term = term_el.text
            else:
                # First non-English langSec found is the target - a
                # concept entry only ever carries the one target locale
                # that was requested (Pontoon builds the file per
                # locale), so there's nothing to disambiguate between
                # multiple targets here.
                target_term = term_el.text
        if source_term and target_term:
            unit = store.addsourceunit(source_term)
            unit.target = target_term

    return store
