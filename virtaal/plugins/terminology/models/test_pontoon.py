#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import configparser
import io
import os
import time
from types import SimpleNamespace

import pytest
from translate.storage.placeables.terminology import TerminologyPlaceable

from virtaal.common import pan_app
from virtaal.common.test_utils import fail_binary_writes
from virtaal.plugins.terminology.models.pontoon import (
    TerminologyModel,
    _is_english,
    _parse_tbx_basic,
    _pontoon_locale_code,
)


class _FakeRequest:
    status = 200

    def __init__(
        self, headers=b'ETag: "abc123"\r\n', effective_url='https://example.com/terms.tbx'
    ):
        self.result_headers = io.BytesIO(headers)
        self._effective_url = effective_url

    def get_effective_url(self):
        return self._effective_url


@pytest.fixture(autouse=True)
def _isolate_terminology_matchers():
    # A module-level list shared across the whole process - restore it
    # so tests here don't leak matchers into unrelated test files.
    original = list(TerminologyPlaceable.matchers)
    yield
    TerminologyPlaceable.matchers[:] = original


def _model(tmp_path, **attrs):
    model = TerminologyModel.__new__(TerminologyModel)
    model.TERMDIR = str(tmp_path)
    model.config = {}
    model.matcher = None
    for name, value in attrs.items():
        setattr(model, name, value)
    return model


def test_process_header_config_key_is_a_bare_filename(tmp_path):
    """self.config used to be keyed by an absolute path, which on Windows
    always contains ":" - a char configparser rejects in a key."""
    fake_self = TerminologyModel.__new__(TerminologyModel)
    fake_self.config = {}
    fake_self.matcher = None

    localfile = os.path.join(str(tmp_path), 'en__am.tbx')
    TerminologyModel._process_header(fake_self, _FakeRequest(), _tbx(), localfile=localfile)

    assert list(fake_self.config.keys()) == ['en__am.tbx']
    assert os.path.isfile(localfile)

    # Confirm the key actually survives a real configparser round-trip.
    parser = configparser.ConfigParser()
    parser.add_section('pontoon')
    for key, value in fake_self.config.items():
        parser.set('pontoon', key, value)
    parser.write(io.StringIO())  # raises configparser.InvalidWriteError if broken


# _is_english() / _pontoon_locale_code(): Pontoon is English-source
# only, and its static files are named with case/separator rules that
# don't match Virtaal's own language-code normalization.


@pytest.mark.parametrize('code', ['en', 'en_US', 'en-GB', 'EN', 'en_ZA'])
def test_is_english_accepts_any_english_variant(code):
    assert _is_english(code) is True


@pytest.mark.parametrize('code', ['af', 'pt_BR', 'fr', ''])
def test_is_english_rejects_non_english(code):
    assert _is_english(code) is False


def test_is_english_rejects_none():
    assert _is_english(None) is False


def test_pontoon_locale_code_uppercases_the_region_and_uses_a_hyphen():
    assert _pontoon_locale_code('en_gb') == 'en-GB'


def test_pontoon_locale_code_leaves_a_bare_language_code_unchanged():
    assert _pontoon_locale_code('af') == 'af'


def test_pontoon_locale_code_does_not_lowercase_the_whole_code():
    # normalize_code() alone lowercases everything, which 404s against
    # Pontoon's case-sensitive server - the region must stay uppercase.
    assert _pontoon_locale_code('pt_br') == 'pt-BR'


@pytest.mark.parametrize(
    'code, pontoon',
    [
        # Pontoon has these only with a region (#5131).
        ('sv', 'sv-SE'),
        ('nb', 'nb-NO'),
        ('nn', 'nn-NO'),
        ('fy', 'fy-NL'),
        ('ga', 'ga-IE'),
        ('gu', 'gu-IN'),
        ('hy', 'hy-AM'),
        ('ne', 'ne-NP'),
        ('pa', 'pa-IN'),
        ('nan', 'nan-tw'),
        ('nan_TW', 'nan-tw'),
        ('sv_FI', 'sv-SE'),
        # Pontoon has only the bare language.
        ('bn_IN', 'bn'),
        ('af_ZA', 'af'),
        # Pontoon writes the variant in lowercase.
        ('ca@valencia', 'ca-valencia'),
        # Unchanged: Pontoon has these as they are.
        ('en_GB', 'en-GB'),
        ('pt_BR', 'pt-BR'),
        ('pt', 'pt'),
        ('es', 'es'),
        ('de', 'de'),
        ('af', 'af'),
        ('zh_TW', 'zh-TW'),
        ('zh_HK', 'zh-HK'),
        ('pa_PK', 'pa-PK'),
        # No default region: Simplified or Traditional.
        ('zh', 'zh'),
    ],
)
def test_pontoon_locale_code_finds_the_locale_pontoon_has(code, pontoon):
    assert _pontoon_locale_code(code) == pontoon


def test_pontoon_locale_code_does_not_fall_back_across_scripts():
    # Pontoon's sr is Cyrillic and it has no Latin Serbian.
    assert _pontoon_locale_code('sr@latin') != 'sr'


def test_a_regional_pontoon_locale_keeps_the_cache_file_name(tmp_path):
    fetched = []
    model = _model(
        tmp_path,
        source_lang='en',
        target_lang='sv',
        client=SimpleNamespace(get=lambda url, *args, **kwargs: fetched.append(url)),
    )

    model._check_for_update('en', 'sv')

    assert fetched == ['https://pontoon.mozilla.org/terminology/sv-SE.tbx']
    assert model.curr_term_filename == 'en__sv.tbx'


def test_the_reply_is_processed_for_the_pair_that_was_requested(tmp_path):
    callbacks, processed = [], []
    model = _model(
        tmp_path,
        source_lang='en',
        target_lang='sv',
        client=SimpleNamespace(
            get=lambda url, callback, *args, **kwargs: callbacks.append(callback)
        ),
    )
    model._process_header = lambda *args, **kwargs: processed.append((args, kwargs))

    model._check_for_update('en', 'sv')
    model.target_lang = 'fr'
    callbacks[0]('request', 'result')

    assert processed == [
        (('request', 'result'), {'localfile': None, 'srclang': 'en', 'tgtlang': 'sv'})
    ]


# _parse_tbx_basic(): Pontoon's TBX-Basic export, parsed directly since
# translate-toolkit's own tbx.py targets the older MARTIF-rooted TBX.

_TBX_NS = 'urn:iso:std:iso:30042:ed-2'
_XML_NS = 'http://www.w3.org/XML/1998/namespace'


def _tbx(*entries):
    body = '\n'.join(entries)
    return (
        '<tbx xmlns="%s" style="dca" type="TBX-Basic">'
        '<text><body>%s</body></text></tbx>' % (_TBX_NS, body)
    ).encode('utf-8')


def _concept_entry(pairs):
    langsecs = ''.join(
        '<langSec xml:lang="%s"><termSec><term>%s</term></termSec></langSec>' % (lang, term)
        for lang, term in pairs
    )
    return '<conceptEntry>%s</conceptEntry>' % langsecs


def test_parse_tbx_basic_extracts_the_source_and_target_terms():
    content = _tbx(_concept_entry([('en', 'Hello'), ('af', 'Hallo')]))

    store = _parse_tbx_basic(content)

    assert len(store.units) == 1
    assert store.units[0].source == 'Hello'
    assert store.units[0].target == 'Hallo'


def test_parse_tbx_basic_skips_an_entry_missing_a_target_term():
    content = _tbx(_concept_entry([('en', 'Hello')]))

    store = _parse_tbx_basic(content)

    assert len(store.units) == 0


def test_parse_tbx_basic_skips_an_entry_missing_the_english_source():
    content = _tbx(_concept_entry([('af', 'Hallo')]))

    store = _parse_tbx_basic(content)

    assert len(store.units) == 0


def test_parse_tbx_basic_skips_a_langsec_with_no_term_text():
    content = _tbx(
        '<conceptEntry><langSec xml:lang="en"><termSec></termSec></langSec>'
        '<langSec xml:lang="af"><termSec><term>Hallo</term></termSec></langSec></conceptEntry>'
    )

    store = _parse_tbx_basic(content)

    assert len(store.units) == 0


def test_parse_tbx_basic_returns_an_empty_store_for_an_empty_body():
    content = _tbx()

    store = _parse_tbx_basic(content)

    assert len(store.units) == 0


def test_parse_tbx_basic_returns_an_empty_store_for_malformed_xml():
    store = _parse_tbx_basic(b'not xml at all <<<')

    assert len(store.units) == 0


def test_parse_tbx_basic_handles_multiple_concept_entries():
    content = _tbx(
        _concept_entry([('en', 'Hello'), ('af', 'Hallo')]),
        _concept_entry([('en', 'Goodbye'), ('af', 'Totsiens')]),
    )

    store = _parse_tbx_basic(content)

    assert [(u.source, u.target) for u in store.units] == [
        ('Hello', 'Hallo'),
        ('Goodbye', 'Totsiens'),
    ]


# _get_curr_term_filename(): find an already-downloaded file for a
# language pair regardless of its extension, or name a new one.


def test_curr_term_filename_finds_an_existing_file_regardless_of_extension(tmp_path):
    (tmp_path / 'en__af.po').write_text('')
    model = _model(tmp_path, source_lang='en', target_lang='af')

    assert model.curr_term_filename == 'en__af.po'


def test_curr_term_filename_ignores_a_longer_code_with_the_same_start(tmp_path):
    # en__pt is not en__pt_BR (#4881).
    (tmp_path / 'en__pt_BR.tbx').write_text('')
    model = _model(tmp_path, source_lang='en', target_lang='pt')

    assert model.curr_term_filename == 'en__pt.tbx'


def test_curr_term_filename_defaults_to_tbx_for_a_new_pair(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')

    assert model.curr_term_filename == 'en__af.tbx'


# is_update_needed(): a missing file always needs fetching; an
# existing one only after it's more than three days old.


def test_is_update_needed_true_when_no_local_file_exists(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')

    assert model.is_update_needed('en', 'af') is True


def test_is_update_needed_false_for_a_fresh_file(tmp_path):
    (tmp_path / 'en__af.tbx').write_text('')
    model = _model(tmp_path, source_lang='en', target_lang='af')

    assert model.is_update_needed('en', 'af') is False


def test_is_update_needed_true_for_a_stale_file(tmp_path):
    localfile = tmp_path / 'en__af.tbx'
    localfile.write_text('')
    stale = time.time() - (60 * 60 * 24 * 4)  # 4 days old
    os.utime(str(localfile), (stale, stale))
    model = _model(tmp_path, source_lang='en', target_lang='af')

    assert model.is_update_needed('en', 'af') is True


# update_terms(): the top-level dispatch - English-source gate,
# staleness check, and delegating an actual fetch.


def test_update_terms_does_nothing_when_both_languages_are_unset(tmp_path):
    model = _model(tmp_path, source_lang=None, target_lang=None)
    model.init_matcher = lambda filename='': pytest.fail('should not touch the matcher')
    model._update_term_file = lambda *a: pytest.fail('should not fetch')

    model.update_terms()


def test_update_terms_requires_both_languages_or_neither(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang=None)

    with pytest.raises(ValueError):
        model.update_terms(srclang='fr')


def test_update_terms_uses_an_empty_store_for_a_non_english_source(tmp_path):
    model = _model(tmp_path, source_lang='af', target_lang='en')
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename)

    model.update_terms('af', 'en')

    assert matched == ['']


def test_update_terms_reuses_a_fresh_local_file_without_fetching(tmp_path):
    (tmp_path / 'en__af.tbx').write_text('')
    model = _model(tmp_path, source_lang='en', target_lang='af')
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename) or True
    model._update_term_file = lambda *a: pytest.fail('should not fetch a fresh file')

    model.update_terms('en', 'af')

    assert matched == [str(tmp_path / 'en__af.tbx')]


def test_update_terms_refetches_a_fresh_file_that_does_not_load(tmp_path, monkeypatch):
    from virtaal.plugins.terminology.models import pontoon

    (tmp_path / 'en__af.tbx').write_bytes(_tbx())

    def unreadable(content, filename=''):
        raise PermissionError(13, 'Permission denied', filename)

    monkeypatch.setattr(pontoon, '_parse_tbx_basic', unreadable)
    model = _model(tmp_path, source_lang='en', target_lang='af', config={'en__af.tbx': 'abc'})
    fetched = []
    model._check_for_update = lambda srclang, tgtlang: fetched.append((srclang, tgtlang))

    model.update_terms('en', 'af')

    assert fetched == [('en', 'af')]
    assert model.config == {}  # no ETag, so the server can't answer 304
    assert model.store.getunits() == []


@pytest.mark.parametrize(
    'damage', [lambda tbx: tbx[: len(tbx) // 2], lambda tbx: b''], ids=['truncated', 'empty']
)
def test_update_terms_refetches_a_cached_file_damaged_since_it_was_saved(tmp_path, caplog, damage):
    # #5269: it loaded as an empty glossary and kept its ETag, so the
    # server answered 304 to every refresh.
    (tmp_path / 'en__af.tbx').write_bytes(damage(_tbx()))
    model = _model(tmp_path, source_lang='en', target_lang='af', config={'en__af.tbx': 'abc'})
    fetched = []
    model._check_for_update = lambda srclang, tgtlang: fetched.append((srclang, tgtlang))

    model.update_terms('en', 'af')

    assert fetched == [('en', 'af')]
    assert model.config == {}
    # Expected, so a warning without a traceback.
    (record,) = [r for r in caplog.records if 'en__af.tbx' in r.getMessage()]
    assert (record.levelname, record.exc_info) == ('WARNING', None)
    assert 'damaged, downloading it again' in record.getMessage()


@pytest.mark.parametrize(
    ('langs', 'rescans'), [(('en', 'af'), 1), (('en', 'de'), 0)], ids=['current', 'changed since']
)
def test_a_finished_download_marks_the_terms_of_the_unit_shown(tmp_path, langs, rescans):
    # The unit was shown before the download ended: no terms until it was left.
    done = []
    model = _model(
        tmp_path,
        source_lang='en',
        target_lang='af',
        term_controller=SimpleNamespace(rescan_current_unit=lambda: done.append(True)),
    )
    model.init_matcher = lambda filename='': None

    model._process_header(
        _FakeRequest(),
        _tbx(),
        localfile=str(tmp_path / 'en__af.tbx'),
        srclang=langs[0],
        tgtlang=langs[1],
    )

    assert len(done) == rescans


@pytest.mark.parametrize('source_lang', ['en', 'fr'], ids=['cached glossary', 'no glossary'])
def test_a_language_change_marks_the_new_pairs_terms_in_the_unit_shown(tmp_path, source_lang):
    # The term controller rescans the unit on a language change before
    # the models have loaded the new pair's glossary (#5161).
    (tmp_path / 'en__de.tbx').write_bytes(_tbx(_concept_entry([('en', 'tab'), ('de', 'Reiter')])))
    seen = []
    model = _model(tmp_path, source_lang=source_lang, target_lang='af')
    model.term_controller = SimpleNamespace(
        rescan_current_unit=lambda: seen.append([u.source for u in model.store.units])
    )

    model._on_lang_changed(None, 'de', 'target')

    assert seen == [['tab'] if source_lang == 'en' else []]
    assert model.matcher in TerminologyPlaceable.matchers


def test_update_terms_fetches_when_the_local_file_is_stale_or_missing(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')
    fetched = []
    model._update_term_file = lambda srclang, tgtlang: fetched.append((srclang, tgtlang))

    model.update_terms('en', 'af')

    assert fetched == [('en', 'af')]


# _get_ext_from_url()


def test_get_ext_from_url_reads_the_path_extension(tmp_path):
    model = _model(tmp_path)
    assert model._get_ext_from_url('https://pontoon.mozilla.org/terminology/af.tbx') == 'tbx'


def test_get_ext_from_url_returns_none_without_an_extension(tmp_path):
    model = _model(tmp_path)
    assert model._get_ext_from_url('https://pontoon.mozilla.org/terminology/af') is None


def test_get_ext_from_url_returns_none_for_a_trailing_dot(tmp_path):
    model = _model(tmp_path)
    assert model._get_ext_from_url('https://pontoon.mozilla.org/terminology/af.') is None


def test_get_ext_from_url_returns_none_for_an_empty_path(tmp_path):
    model = _model(tmp_path)
    assert model._get_ext_from_url('https://pontoon.mozilla.org') is None


# _check_for_update(): the request for a language pair.


def test_check_for_update_requests_the_pontoon_locale_with_the_cached_etag(tmp_path):
    (tmp_path / 'en_US__pt_BR.tbx').write_text('')
    requests = []
    model = _model(
        tmp_path,
        config={'en_us__pt_br.tbx': 'abc123'},
        client=SimpleNamespace(
            get=lambda url, callback, etag, **kwargs: requests.append((url, etag))
        ),
    )

    model._check_for_update('en_US', 'pt_BR')

    assert requests == [('https://pontoon.mozilla.org/terminology/pt-BR.tbx', 'abc123')]


# _process_header(): saving a fetched file, deriving its extension
# when the caller doesn't already know it, and the ETag bookkeeping
# that drives future conditional requests.


def test_process_header_skips_saving_on_a_304_not_modified(tmp_path):
    model = _model(tmp_path)
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename)
    request = SimpleNamespace(status=304)

    model._process_header(request, b'', localfile='/tmp/unused.tbx')

    assert matched == ['/tmp/unused.tbx']
    assert model.config == {}


def test_process_header_saves_the_file_and_records_its_etag(tmp_path):
    model = _model(tmp_path)
    model.init_matcher = lambda filename='': None
    localfile = str(tmp_path / 'en__af.tbx')

    model._process_header(_FakeRequest(), _tbx(), localfile=localfile)

    assert (tmp_path / 'en__af.tbx').read_bytes() == _tbx()
    assert model.config == {'en__af.tbx': 'abc123'}


def _restart(model, tmp_path):
    """Save the model's settings and read them back, as a restart does."""
    ini = str(tmp_path / 'terminology.ini')
    pan_app.save_config(ini, model.config, 'pontoon')
    model.config = pan_app.load_config(ini, 'pontoon')


def test_a_mixed_case_codes_etag_is_sent_after_a_restart(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='pt_BR')
    model.init_matcher = lambda filename='': None
    model._process_header(_FakeRequest(), _tbx(), localfile=str(tmp_path / 'en__pt_BR.tbx'))
    _restart(model, tmp_path)
    etags = []
    model.client = SimpleNamespace(get=lambda url, callback, etag, **kwargs: etags.append(etag))

    model._check_for_update('en', 'pt_BR')

    assert etags == ['abc123']


def test_a_mixed_case_codes_etag_is_forgotten_when_its_file_does_not_load(tmp_path, monkeypatch):
    from virtaal.plugins.terminology.models import pontoon

    def unreadable(content, filename=''):
        raise PermissionError(13, 'Permission denied', filename)

    monkeypatch.setattr(pontoon, '_parse_tbx_basic', unreadable)
    (tmp_path / 'en__pt_BR.tbx').write_bytes(_tbx())
    model = _model(tmp_path, source_lang='en', target_lang='pt_BR', config={'en__pt_BR.tbx': 'abc'})
    _restart(model, tmp_path)

    assert not model._load_cached_file('en', 'pt_BR')
    assert model.config == {}


def test_process_header_derives_the_filename_and_extension_when_not_given(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')
    model.init_matcher = lambda filename='': None
    request = _FakeRequest(effective_url='https://pontoon.mozilla.org/terminology/af.tbx')

    model._process_header(request, _tbx(), localfile=None)

    assert (tmp_path / 'en__af.tbx').is_file()
    assert model.config == {'en__af.tbx': 'abc123'}


def test_process_header_falls_back_to_po_when_no_extension_can_be_determined(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')
    model.init_matcher = lambda filename='': None
    request = _FakeRequest(effective_url='https://pontoon.mozilla.org/terminology/af', headers=b'')

    model._get_ext_from_store_guess = lambda content: None
    model._process_header(request, b'msgid "Hello"\nmsgstr "Hallo"\n', localfile=None)

    assert (tmp_path / 'en__af.po').is_file()


_PORTAL_PAGE = b'<html><body><p>Please log in to continue</p></body></html>'


@pytest.mark.parametrize('content', [_PORTAL_PAGE, b'Please log in', b'', b'<tbx/>'])
def test_process_header_keeps_the_cached_file_when_the_reply_is_not_tbx(tmp_path, content):
    # A captive portal answers 200 with its own page (#4884).
    good = _tbx(_concept_entry([('en', 'Hello'), ('af', 'Hallo')]))
    localfile = tmp_path / 'en__af.tbx'
    localfile.write_bytes(good)
    os.utime(str(localfile), (1, 1))
    model = _model(tmp_path, source_lang='en', target_lang='af')

    model._process_header(_FakeRequest(), content, localfile=str(localfile))

    assert localfile.read_bytes() == good
    assert os.stat(str(localfile)).st_mtime == 1
    assert [unit.target for unit in model.store.getunits()] == ['Hallo']
    assert model.config == {}


def test_process_header_saves_nothing_new_when_the_reply_is_not_a_store(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')
    request = _FakeRequest(effective_url='https://pontoon.mozilla.org/terminology/af')

    model._process_header(request, _PORTAL_PAGE, localfile=None)

    assert os.listdir(str(tmp_path)) == []
    assert model.store.getunits() == []


def test_process_header_saves_a_tbx_reply_with_no_terms(tmp_path):
    # Pontoon's file for a locale with no terminology yet.
    localfile = tmp_path / 'en__af.tbx'
    model = _model(tmp_path, source_lang='en', target_lang='af')

    model._process_header(_FakeRequest(), _tbx(), localfile=str(localfile))

    assert localfile.read_bytes() == _tbx()


def test_process_header_records_no_etag_when_the_response_has_none(tmp_path):
    model = _model(tmp_path)
    model.init_matcher = lambda filename='': None
    localfile = str(tmp_path / 'en__af.tbx')

    model._process_header(_FakeRequest(headers=b''), _tbx(), localfile=localfile)

    assert model.config == {'en__af.tbx': ''}


def test_process_header_keeps_the_cached_file_on_an_unhandled_status(tmp_path):
    good = _tbx(_concept_entry([('en', 'Hello'), ('af', 'Hallo')]))
    localfile = tmp_path / 'en__af.tbx'
    localfile.write_bytes(good)
    os.utime(str(localfile), (1, 1))
    model = _model(tmp_path)

    model._process_header(SimpleNamespace(status=500), b'', localfile=str(localfile))

    # And it doesn't count as a fresh check (#4883).
    assert [unit.target for unit in model.store.getunits()] == ['Hallo']
    assert os.stat(str(localfile)).st_mtime == 1
    assert model.config == {}


def test_process_header_uses_an_empty_store_on_an_unhandled_status_with_no_cache(tmp_path):
    model = _model(tmp_path)
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename)

    model._process_header(SimpleNamespace(status=503), b'', localfile=None)

    assert matched == ['']


def test_update_term_file_still_checks_for_an_update_when_the_cache_does_not_parse(tmp_path):
    (tmp_path / 'en__af.po').write_bytes(b'<html>Please log in</html>')
    fetched = []
    model = _model(
        tmp_path,
        source_lang='en',
        target_lang='af',
        client=SimpleNamespace(get=lambda url, *args, **kwargs: fetched.append(url)),
    )

    model._update_term_file('en', 'af')

    assert model.store.getunits() == []
    assert len(fetched) == 1


def test_a_stale_cached_file_stays_in_use_while_offline(tmp_path):
    # The download fails without calling back (#4883).
    localfile = tmp_path / 'en__af.tbx'
    localfile.write_bytes(_tbx(_concept_entry([('en-US', 'Hello'), ('af', 'Hallo')])))
    stale = time.time() - (60 * 60 * 24 * 4)
    os.utime(str(localfile), (stale, stale))
    model = _model(
        tmp_path,
        source_lang='en',
        target_lang='af',
        client=SimpleNamespace(get=lambda *args, **kwargs: None),
    )

    model.update_terms('en', 'af')

    assert [unit.target for unit in model.store.getunits()] == ['Hallo']


def test_process_header_write_failure_keeps_the_cached_file(tmp_path, monkeypatch, caplog):
    model = _model(tmp_path)
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename)
    localfile = str(tmp_path / 'en__af.tbx')
    old = _tbx(_concept_entry([('en', 'old')]))
    (tmp_path / 'en__af.tbx').write_bytes(old)
    fail_binary_writes(monkeypatch)

    model._process_header(
        _FakeRequest(), _tbx(_concept_entry([('en', 'new')])), localfile=localfile
    )  # must not raise

    monkeypatch.undo()
    assert 'Could not save' in caplog.text
    assert (tmp_path / 'en__af.tbx').read_bytes() == old
    assert [p.name for p in tmp_path.iterdir()] == ['en__af.tbx']
    assert model.config == {}
    assert matched == [localfile]


def test_process_header_write_failure_with_nothing_cached_clears_the_matcher(
    tmp_path, monkeypatch, caplog
):
    model = _model(tmp_path)
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename)
    fail_binary_writes(monkeypatch)

    model._process_header(
        _FakeRequest(), _tbx(), localfile=str(tmp_path / 'en__af.tbx')
    )  # must not raise

    monkeypatch.undo()
    assert 'Could not save' in caplog.text
    assert list(tmp_path.iterdir()) == []
    assert model.config == {}
    assert matched == ['']


# _on_lang_changed(): re-fetches terminology for whichever side of the
# language pair just changed.


def test_on_lang_changed_updates_the_relevant_language_and_refetches(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')
    calls = []
    model.update_terms = lambda srclang, tgtlang: calls.append((srclang, tgtlang))

    model._on_lang_changed(None, 'fr', 'target')

    assert model.target_lang == 'fr'
    assert calls == [('en', 'fr')]


# Cache file names only ever come from language codes that are safe in
# a file name: a file can declare any source/target language.

HOSTILE_CODES = ['../x', '/abs', 'a/b', '..', '', '../../../../Documents/x']


@pytest.mark.parametrize(
    'tgtlang, expected',
    [
        ('af', 'en__af.tbx'),
        ('pt_BR', 'en__pt_BR.tbx'),
        ('sr@latin', 'en__sr@latin.tbx'),
        ('zh-Hans', 'en__zh-Hans.tbx'),
        ('son', 'en__son.tbx'),
        ('con', 'en__con.tbx'),
    ],
)
def test_curr_term_filename_is_unchanged_for_real_codes(tmp_path, tgtlang, expected):
    model = _model(tmp_path)

    assert model._get_curr_term_filename('en', tgtlang) == expected


@pytest.mark.parametrize('code', HOSTILE_CODES)
@pytest.mark.parametrize('which', ['source', 'target'])
def test_update_terms_skips_a_code_that_is_not_a_file_name(tmp_path, code, which):
    termdir = tmp_path / 'pontoon'
    termdir.mkdir()
    langs = {'source': 'en', 'target': 'af', which: code}
    model = _model(termdir, source_lang=langs['source'], target_lang=langs['target'])
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename)
    model.client = SimpleNamespace(get=lambda *a, **kw: pytest.fail('should not fetch'))

    model.update_terms(langs['source'], langs['target'])

    assert matched == ['']


@pytest.mark.parametrize('code', HOSTILE_CODES)
@pytest.mark.parametrize('which', ['source', 'target'])
def test_process_header_saves_nothing_for_a_code_that_is_not_a_file_name(tmp_path, code, which):
    termdir = tmp_path / 'a' / 'b' / 'pontoon'
    termdir.mkdir(parents=True)
    langs = {'source': 'en', 'target': 'af', which: code}
    model = _model(termdir, source_lang=langs['source'], target_lang=langs['target'])

    model._process_header(_FakeRequest(), _tbx())

    assert [p for p in tmp_path.rglob('*') if p.is_file()] == []
    assert model.config == {}


def test_a_reply_after_a_language_switch_is_saved_for_the_requested_pair(tmp_path):
    model = _model(tmp_path, source_lang='en', target_lang='af')
    callbacks = []
    model.client = SimpleNamespace(get=lambda url, callback, *a, **kw: callbacks.append(callback))
    matched = []
    model.init_matcher = lambda filename='': matched.append(filename)

    model._check_for_update('en', 'af')
    model.target_lang = 'fr'
    callbacks[0](_FakeRequest(), _tbx())

    assert sorted(os.listdir(str(tmp_path))) == ['en__af.tbx']
    assert matched == []


# destroy(): turning the source off (#4882).


def _turned_off(tmp_path, monkeypatch):
    model = _model(tmp_path, source_lang='en', target_lang='af')
    model.disconnected = []
    model._signal_tracker = SimpleNamespace(disconnect_all=lambda: model.disconnected.append(1))
    monkeypatch.setattr(model, 'save_config', lambda: None)
    model.init_matcher()
    model.destroy()
    return model


def test_destroy_stops_matching_its_terms(tmp_path, monkeypatch):
    model = _turned_off(tmp_path, monkeypatch)

    assert model.matcher not in TerminologyPlaceable.matchers
    assert model.disconnected == [1]


def test_a_download_finishing_after_destroy_is_ignored(tmp_path, monkeypatch):
    model = _turned_off(tmp_path, monkeypatch)
    before = list(TerminologyPlaceable.matchers)
    localfile = str(tmp_path / 'en__af.tbx')

    model._process_header(_FakeRequest(), b'<tbx/>', localfile=localfile)

    assert TerminologyPlaceable.matchers == before
    assert not os.path.exists(localfile)
