#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import io
import logging
import os
import time

import pytest
from translate.storage.placeables.terminology import TerminologyPlaceable

from virtaal.common import pan_app
from virtaal.common.test_utils import fail_binary_writes
from virtaal.plugins.terminology.models.autoterm import TerminologyModel

GOOD_PO = b'''msgid ""
msgstr ""
"Content-Type: text/plain; charset=UTF-8\\n"

msgid "Hello"
msgstr "Bonjour"
'''

# A captive-portal/signon page: served with a normal 200 status, but
# not the terminology file it claims to be.
SIGNON_PAGE = b'<html><body>Please log in to continue</body></html>'


class _FakeRequest:
    status = 200

    def __init__(self, headers=b'ETag: "abc123"\r\n', effective_url='http://example.com/en__fr.po'):
        self.result_headers = io.BytesIO(headers)
        self._effective_url = effective_url

    def get_effective_url(self):
        return self._effective_url


class _FakeClient:
    """Records what init_matcher()/get() was actually asked for, without
    a real network request."""

    def __init__(self):
        self.calls = []

    def get(self, url, callback, etag, error_callback=None, download=False):
        self.calls.append(
            dict(
                url=url,
                callback=callback,
                etag=etag,
                error_callback=error_callback,
                download=download,
            )
        )


def _fake_self():
    fake_self = TerminologyModel.__new__(TerminologyModel)
    fake_self.config = {}
    fake_self.matcher = None
    return fake_self


@pytest.fixture(autouse=True)
def _isolate_terminology_matchers():
    """init_matcher() mutates the real, shared
    TerminologyPlaceable.matchers class-level list - restore it so a
    matcher left over from one test never leaks into the next."""
    before = list(TerminologyPlaceable.matchers)
    yield
    TerminologyPlaceable.matchers[:] = before


@pytest.fixture(autouse=True)
def _isolate_termdir(tmp_path, monkeypatch):
    """TERMDIR is a real class attribute pointing at the user's actual
    config directory (~/.virtaal/autoterm or platform equivalent) -
    patch it here, once, for every test in this file, rather than
    trusting each test to set fake_self.TERMDIR itself. A test that
    forgot used to fall back to the real ambient directory instead of
    failing loudly - harmless read-only locally where that directory
    already exists, but a FileNotFoundError on a fresh CI runner."""
    monkeypatch.setattr(TerminologyModel, 'TERMDIR', str(tmp_path))


def test_process_header_saves_a_parseable_response(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')

    TerminologyModel._process_header(fake_self, _FakeRequest(), GOOD_PO, localfile=localfile)

    assert os.path.isfile(localfile)
    assert open(localfile, 'rb').read() == GOOD_PO


def test_process_header_discards_an_unparseable_response(tmp_path):
    # #1503: a signon network's login page used to get saved and
    # cached as if it were the real terminology file.
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')

    TerminologyModel._process_header(fake_self, _FakeRequest(), SIGNON_PAGE, localfile=localfile)

    assert not os.path.isfile(localfile)
    assert fake_self.config == {}


def test_process_header_keeps_a_previously_cached_file_on_bad_response(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'wb').write(GOOD_PO)

    TerminologyModel._process_header(fake_self, _FakeRequest(), SIGNON_PAGE, localfile=localfile)

    assert open(localfile, 'rb').read() == GOOD_PO


def test_process_header_a_304_leaves_an_existing_file_untouched(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'wb').write(GOOD_PO)
    request = _FakeRequest()
    request.status = 304

    TerminologyModel._process_header(fake_self, request, b'', localfile=localfile)

    assert open(localfile, 'rb').read() == GOOD_PO


def test_process_header_with_no_localfile_derives_the_name_from_the_url(tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'

    TerminologyModel._process_header(
        fake_self, _FakeRequest(effective_url='http://x/terms.po'), GOOD_PO, localfile=None
    )

    assert open(os.path.join(str(tmp_path), 'en__fr.po'), 'rb').read() == GOOD_PO


def test_process_header_with_no_extension_in_the_url_guesses_from_content(tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'

    TerminologyModel._process_header(
        fake_self, _FakeRequest(effective_url='http://x/download'), GOOD_PO, localfile=None
    )

    assert open(os.path.join(str(tmp_path), 'en__fr.po'), 'rb').read() == GOOD_PO


def test_process_header_defaults_to_po_when_nothing_can_be_guessed(tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'
    garbage = b'not a translation file at all, just plain garbage'

    TerminologyModel._process_header(
        fake_self, _FakeRequest(effective_url='http://x/download'), garbage, localfile=None
    )

    # _parses_as() rejects it before a file ever gets written, but the
    # ext-guessing still had to fall all the way through to the 'po'
    # default first - exercised via init_matcher() not raising.
    assert not os.listdir(str(tmp_path))


def test_process_header_saves_the_etag_from_the_response_headers(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')

    TerminologyModel._process_header(
        fake_self, _FakeRequest(headers=b'ETag: "abc123"\r\n'), GOOD_PO, localfile=localfile
    )

    assert fake_self.config == {'en__fr.po': 'abc123'}


def test_process_header_an_unhandled_status_keeps_the_cached_terms(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'wb').write(GOOD_PO)
    os.utime(localfile, (1, 1))
    request = _FakeRequest()
    request.status = 404

    TerminologyModel._process_header(fake_self, request, b'', localfile=localfile)

    # A failed refresh leaves the cached terms in use, and doesn't count
    # as a fresh check (#4883).
    assert open(localfile, 'rb').read() == GOOD_PO
    assert [unit.target for unit in fake_self.store.getunits()] == ['Bonjour']
    assert os.stat(localfile).st_mtime == 1


OLD_PO = GOOD_PO.replace(b'Bonjour', b'Salut')


def test_process_header_write_failure_keeps_the_cached_file(tmp_path, monkeypatch, caplog):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'wb').write(OLD_PO)
    fail_binary_writes(monkeypatch)

    TerminologyModel._process_header(
        fake_self, _FakeRequest(), GOOD_PO, localfile=localfile
    )  # must not raise

    monkeypatch.undo()
    assert 'Could not save' in caplog.text
    assert open(localfile, 'rb').read() == OLD_PO
    assert os.listdir(str(tmp_path)) == ['en__fr.po']
    assert fake_self.config == {}
    assert [u.target for u in fake_self.store.getunits()] == ['Salut']


def test_process_header_write_failure_with_nothing_cached_uses_an_empty_store(
    tmp_path, monkeypatch, caplog
):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    fail_binary_writes(monkeypatch)

    TerminologyModel._process_header(
        fake_self, _FakeRequest(), GOOD_PO, localfile=localfile
    )  # must not raise

    monkeypatch.undo()
    assert 'Could not save' in caplog.text
    assert os.listdir(str(tmp_path)) == []
    assert fake_self.config == {}
    assert fake_self.store.getunits() == []


# init_matcher() #


def test_init_matcher_with_no_file_builds_an_empty_store():
    fake_self = _fake_self()

    TerminologyModel.init_matcher(fake_self, '')

    assert fake_self.store.getunits() == []
    assert fake_self.matcher in TerminologyPlaceable.matchers


def test_init_matcher_with_a_real_file_loads_it(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'wb').write(GOOD_PO)

    TerminologyModel.init_matcher(fake_self, localfile)

    assert [u.target for u in fake_self.store.getunits() if u.source == 'Hello'] == ['Bonjour']


def test_init_matcher_removes_the_previous_matcher_first():
    fake_self = _fake_self()
    TerminologyModel.init_matcher(fake_self, '')
    first_matcher = fake_self.matcher
    assert first_matcher in TerminologyPlaceable.matchers

    TerminologyModel.init_matcher(fake_self, '')

    assert first_matcher not in TerminologyPlaceable.matchers
    assert fake_self.matcher in TerminologyPlaceable.matchers


# _get_curr_term_filename() #


def test_get_curr_term_filename_defaults_to_the_instances_own_languages():
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'

    assert TerminologyModel._get_curr_term_filename(fake_self) == 'en__fr.po'


def test_get_curr_term_filename_finds_an_existing_file_regardless_of_extension(tmp_path):
    fake_self = _fake_self()
    open(os.path.join(str(tmp_path), 'en__fr.tbx'), 'w').close()

    assert TerminologyModel._get_curr_term_filename(fake_self, 'en', 'fr') == 'en__fr.tbx'


def test_get_curr_term_filename_ignores_a_longer_code_with_the_same_start(tmp_path):
    # en__pt is not en__pt_BR (#4881).
    (tmp_path / 'en__pt_BR.po').write_bytes(GOOD_PO)
    fake_self = _fake_self()

    assert TerminologyModel._get_curr_term_filename(fake_self, 'en', 'pt') == 'en__pt.po'


def test_get_curr_term_filename_falls_back_to_po_when_nothing_exists():
    fake_self = _fake_self()

    assert TerminologyModel._get_curr_term_filename(fake_self, 'en', 'fr') == 'en__fr.po'


# is_update_needed() #


def test_is_update_needed_is_true_when_no_local_file_exists():
    fake_self = _fake_self()

    assert TerminologyModel.is_update_needed(fake_self, 'en', 'fr') is True


def test_is_update_needed_is_false_for_a_fresh_file(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'w').close()

    assert TerminologyModel.is_update_needed(fake_self, 'en', 'fr') is False


def test_is_update_needed_is_true_for_a_stale_file(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'w').close()
    four_days_ago = time.time() - 60 * 60 * 24 * 4
    os.utime(localfile, (four_days_ago, four_days_ago))

    assert TerminologyModel.is_update_needed(fake_self, 'en', 'fr') is True


# update_terms() #


def test_update_terms_with_neither_language_is_a_noop(monkeypatch):
    fake_self = _fake_self()
    fake_self.source_lang = None
    fake_self.target_lang = None
    monkeypatch.setattr(
        fake_self, 'is_update_needed', lambda *a: pytest.fail('should not be called')
    )

    TerminologyModel.update_terms(fake_self)  # must not raise


def test_update_terms_with_only_one_language_raises():
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = None

    with pytest.raises(ValueError):
        TerminologyModel.update_terms(fake_self)


def test_update_terms_skips_the_download_when_not_needed(monkeypatch, tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'
    open(os.path.join(str(tmp_path), 'en__fr.po'), 'w').close()
    calls = []
    monkeypatch.setattr(fake_self, 'init_matcher', lambda f: calls.append(f) or True)

    TerminologyModel.update_terms(fake_self, 'en', 'fr')

    assert calls == [os.path.join(str(tmp_path), 'en__fr.po')]


def test_update_terms_refetches_a_fresh_file_that_does_not_load(monkeypatch, tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'wb').write(b'<html>Please log in</html>')
    fake_self.config = {'en__fr.po': 'abc'}
    fetched = []
    monkeypatch.setattr(fake_self, '_check_for_update', lambda s, t: fetched.append((s, t)))

    TerminologyModel.update_terms(fake_self, 'en', 'fr')

    assert fetched == [('en', 'fr')]
    assert fake_self.config == {}  # no ETag, so the server can't answer 304
    assert fake_self.store.getunits() == []


def test_update_terms_downloads_when_needed(monkeypatch, tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'
    calls = []
    monkeypatch.setattr(fake_self, '_update_term_file', lambda s, t: calls.append((s, t)))

    TerminologyModel.update_terms(fake_self, 'en', 'fr')

    assert calls == [('en', 'fr')]


# _check_for_update() #


def test_check_for_update_sends_a_known_etag(tmp_path):
    fake_self = _fake_self()
    localfile = os.path.join(str(tmp_path), 'en__fr.po')
    open(localfile, 'w').close()
    fake_self.config = {'en__fr.po': '"abc123"'}
    fake_self.client = _FakeClient()

    TerminologyModel._check_for_update(fake_self, 'en', 'fr')

    [call] = fake_self.client.calls
    assert call['etag'] == '"abc123"'
    assert call['download'] is True
    assert call['error_callback'] is None


def test_a_mixed_case_etag_is_sent_after_a_restart(tmp_path, monkeypatch):
    # The cache folder is mixed case on macOS and Windows, as is pt_BR.
    termdir = tmp_path / 'Application Support' / 'autoterm'
    termdir.mkdir(parents=True)
    monkeypatch.setattr(TerminologyModel, 'TERMDIR', str(termdir))
    fake_self = _fake_self()
    localfile = str(termdir / 'en__pt_BR.po')
    TerminologyModel._process_header(fake_self, _FakeRequest(), GOOD_PO, localfile=localfile)
    ini = str(tmp_path / 'terminology.ini')
    pan_app.save_config(ini, fake_self.config, 'autoterm')
    fake_self.config = pan_app.load_config(ini, 'autoterm')
    fake_self.client = _FakeClient()

    TerminologyModel._check_for_update(fake_self, 'en', 'pt_BR')

    [call] = fake_self.client.calls
    assert call['etag'] == 'abc123'


def test_check_for_update_passes_none_as_localfile_when_nothing_cached(tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'
    fake_self.client = _FakeClient()

    TerminologyModel._check_for_update(fake_self, 'en', 'fr')

    [call] = fake_self.client.calls
    assert call['etag'] is None
    request = _FakeRequest()
    call['callback'](request, GOOD_PO)  # must not raise - localfile=None path
    assert open(os.path.join(str(tmp_path), 'en__fr.po'), 'rb').read() == GOOD_PO


def test_check_for_update_adds_an_error_callback_at_debug_level(monkeypatch):
    fake_self = _fake_self()
    fake_self.client = _FakeClient()
    monkeypatch.setattr(logging.root, 'level', logging.DEBUG)

    TerminologyModel._check_for_update(fake_self, 'en', 'fr')

    [call] = fake_self.client.calls
    assert call['error_callback'] is not None
    call['error_callback'](_FakeRequest(), None)  # must not raise


# _get_ext_from_url() #


def test_get_ext_from_url_extracts_the_extension():
    fake_self = _fake_self()

    assert TerminologyModel._get_ext_from_url(fake_self, 'http://example.com/terms.tbx') == 'tbx'


def test_get_ext_from_url_returns_none_without_a_filename():
    fake_self = _fake_self()

    assert TerminologyModel._get_ext_from_url(fake_self, 'http://example.com/') is None


def test_get_ext_from_url_returns_none_without_an_extension():
    fake_self = _fake_self()

    assert TerminologyModel._get_ext_from_url(fake_self, 'http://example.com/download') is None


def test_get_ext_from_url_returns_none_for_a_trailing_dot_with_nothing_after_it():
    fake_self = _fake_self()

    assert TerminologyModel._get_ext_from_url(fake_self, 'http://example.com/terms.') is None


# _get_ext_from_store_guess() #


def test_get_ext_from_store_guess_recognises_a_real_po_file():
    fake_self = _fake_self()

    assert TerminologyModel._get_ext_from_store_guess(fake_self, GOOD_PO) == 'po'


def test_get_ext_from_store_guess_returns_none_for_unrecognisable_content():
    fake_self = _fake_self()

    assert TerminologyModel._get_ext_from_store_guess(fake_self, b'plain garbage') is None


# _update_term_file() #


def test_update_term_file_uses_the_cached_file_while_checking_for_an_update(monkeypatch):
    # Not an empty store: a download that fails may never call back (#4883).
    fake_self = _fake_self()
    calls = []
    monkeypatch.setattr(fake_self, 'init_matcher', lambda filename: calls.append(filename))
    monkeypatch.setattr(
        fake_self, '_check_for_update', lambda s, t: calls.append(('_check_for_update', s, t))
    )

    TerminologyModel._update_term_file(fake_self, 'en', 'fr')

    assert calls == [
        os.path.join(fake_self.TERMDIR, 'en__fr.po'),
        ('_check_for_update', 'en', 'fr'),
    ]


def test_update_term_file_still_checks_for_an_update_when_the_cache_does_not_parse(tmp_path):
    fake_self = _fake_self()
    fake_self.client = _FakeClient()
    (tmp_path / 'en__fr.po').write_bytes(SIGNON_PAGE)

    TerminologyModel._update_term_file(fake_self, 'en', 'fr')

    assert fake_self.store.getunits() == []
    assert len(fake_self.client.calls) == 1


# _on_lang_changed() #


def test_on_lang_changed_updates_the_attribute_and_refreshes_terms(monkeypatch):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'de'
    calls = []
    monkeypatch.setattr(fake_self, 'update_terms', lambda s, t: calls.append((s, t)))

    TerminologyModel._on_lang_changed(fake_self, lang_controller=None, lang='fr', which='target')

    assert fake_self.target_lang == 'fr'
    assert calls == [('en', 'fr')]


# Cache file names only ever come from language codes that are safe in
# a file name: a file can declare any source/target language.

HOSTILE_CODES = ['../x', '/abs', 'a/b', '..', '', '../../../../Documents/x']


@pytest.mark.parametrize(
    'tgtlang, expected',
    [
        ('af', 'en__af.po'),
        ('pt_BR', 'en__pt_BR.po'),
        ('sr@latin', 'en__sr@latin.po'),
        ('zh-Hans', 'en__zh-Hans.po'),
        ('son', 'en__son.po'),
        ('con', 'en__con.po'),
    ],
)
def test_get_curr_term_filename_is_unchanged_for_real_codes(tgtlang, expected):
    assert TerminologyModel._get_curr_term_filename(_fake_self(), 'en', tgtlang) == expected


@pytest.mark.parametrize('code', HOSTILE_CODES)
@pytest.mark.parametrize('which', ['source', 'target'])
def test_update_terms_skips_a_code_that_is_not_a_file_name(monkeypatch, code, which):
    fake_self = _fake_self()
    langs = {'source': 'en', 'target': 'fr'}
    langs[which] = code
    fake_self.source_lang = langs['source']
    fake_self.target_lang = langs['target']
    fake_self.client = _FakeClient()
    calls = []
    monkeypatch.setattr(fake_self, 'init_matcher', lambda filename='': calls.append(filename))

    TerminologyModel.update_terms(fake_self, langs['source'], langs['target'])

    assert calls == ['']
    assert fake_self.client.calls == []


@pytest.mark.parametrize('code', HOSTILE_CODES)
@pytest.mark.parametrize('which', ['source', 'target'])
def test_process_header_saves_nothing_for_a_code_that_is_not_a_file_name(
    monkeypatch, tmp_path, code, which
):
    termdir = tmp_path / 'a' / 'b' / 'autoterm'
    termdir.mkdir(parents=True)
    monkeypatch.setattr(TerminologyModel, 'TERMDIR', str(termdir))
    fake_self = _fake_self()
    langs = {'source': 'en', 'target': 'fr', which: code}
    fake_self.source_lang = langs['source']
    fake_self.target_lang = langs['target']

    TerminologyModel._process_header(fake_self, _FakeRequest(), GOOD_PO)

    assert [p for p in tmp_path.rglob('*') if p.is_file()] == []
    assert fake_self.config == {}


def test_check_for_update_quotes_the_codes_in_the_url():
    fake_self = _fake_self()
    fake_self.client = _FakeClient()

    TerminologyModel._check_for_update(fake_self, 'en', 'sr@latin')

    assert fake_self.client.calls[0]['url'].endswith('/en/sr%40latin')


def test_a_reply_after_a_language_switch_is_saved_for_the_requested_pair(monkeypatch, tmp_path):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'af'
    fake_self.client = _FakeClient()
    matched = []
    monkeypatch.setattr(fake_self, 'init_matcher', lambda filename='': matched.append(filename))

    TerminologyModel._check_for_update(fake_self, 'en', 'af')
    fake_self.target_lang = 'fr'
    fake_self.client.calls[0]['callback'](
        _FakeRequest(effective_url='http://example.com/en/af'), GOOD_PO
    )

    assert sorted(os.listdir(str(tmp_path))) == ['en__af.po']
    assert matched == []


def test_a_stale_unparseable_reply_leaves_the_current_matcher_alone(monkeypatch):
    fake_self = _fake_self()
    fake_self.source_lang = 'en'
    fake_self.target_lang = 'fr'
    matched = []
    monkeypatch.setattr(fake_self, 'init_matcher', lambda filename='': matched.append(filename))

    TerminologyModel._process_header(
        fake_self, _FakeRequest(), SIGNON_PAGE, srclang='en', tgtlang='af'
    )

    assert matched == []
