#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import json
from types import SimpleNamespace

import pytest
from gi.repository import GObject

from virtaal.plugins.tm._testhelpers import FakeHTTPClient, fake_controller
from virtaal.plugins.tm.models import google_translate
from virtaal.plugins.tm.models.google_translate import TMModel


def _model():
    model = TMModel.__new__(TMModel)
    GObject.GObject.__init__(model)
    model.source_lang = 'en'
    model.target_lang = 'af'
    model.cache = {}
    model._languages = {'en', 'af'}
    model.config = {'api_key': 'test-key'}
    return model


# __init__(): with an API key configured, the languages-list request
# must actually build from languages_url (url_getlanguages doesn't
# exist - a plain AttributeError on every real launch with a key set).


def test_init_builds_the_languages_request_from_languages_url(monkeypatch):
    monkeypatch.setattr(google_translate, 'HTTPClient', FakeHTTPClient)
    monkeypatch.setattr(
        TMModel, 'load_config', lambda self: setattr(self, 'config', {'api_key': 'test-key'})
    )

    model = TMModel('google_translate', fake_controller())

    assert len(model.client.added) == 1
    assert model.client.added[0].url == model.languages_url % {'key': 'test-key'}


# _disable_all()


def test_disable_all_clears_the_language_set():
    model = _model()

    model._disable_all('some reason')

    assert model._languages == set()


# query()


def test_query_translates_language_codes_before_checking_support():
    model = _model()
    model._languages = {'iw', 'af'}  # Google's own code for Hebrew
    model.source_lang = 'he'
    model.client = SimpleNamespace(add=lambda req: None)

    model.query(None, SimpleNamespace(source='hello'))  # must not raise (he -> iw is supported)


def test_query_replaces_underscore_with_hyphen_in_region_codes():
    model = _model()
    model._languages = {'en', 'pt-BR'}
    model.target_lang = 'pt_BR'
    added = []
    model.client = SimpleNamespace(add=lambda req: added.append(req))

    model.query(None, SimpleNamespace(source='hello'))

    assert len(added) == 1
    assert 'target=pt-BR' in added[0].url


def test_query_does_nothing_for_an_unsupported_language_pair():
    model = _model()
    model._languages = {'fr', 'de'}
    model.client = SimpleNamespace(
        add=lambda req: (_ for _ in ()).throw(
            AssertionError('should not query an unsupported pair')
        )
    )

    model.query(None, SimpleNamespace(source='hello'))  # must not raise


def test_query_emits_a_cached_match():
    model = _model()
    model.cache = {'hello': [{'target': 'Hallo'}]}
    model.client = SimpleNamespace(
        add=lambda req: (_ for _ in ()).throw(AssertionError('should use the cache'))
    )
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))

    model.query(None, SimpleNamespace(source='hello'))

    assert emitted == [('hello', [{'target': 'Hallo'}])]


def test_query_sends_a_translate_request_for_an_uncached_pair():
    added = []
    model = _model()
    model.client = SimpleNamespace(add=lambda req: added.append(req))

    model.query(None, SimpleNamespace(source='hello'))

    assert len(added) == 1
    assert 'key=test-key' in added[0].url
    assert 'source=en' in added[0].url
    assert 'target=af' in added[0].url


# A query made before the language list arrives waits for it (#4677).


def _model_fetching_languages(monkeypatch):
    monkeypatch.setattr(google_translate, 'HTTPClient', FakeHTTPClient)
    monkeypatch.setattr(
        TMModel, 'load_config', lambda self: setattr(self, 'config', {'api_key': 'test-key'})
    )
    return TMModel('google_translate', fake_controller())


def _languages_reply(*codes):
    return json.dumps({'data': {'languages': [{'language': c} for c in codes]}})


def test_query_before_the_languages_arrive_runs_once_they_do(monkeypatch):
    model = _model_fetching_languages(monkeypatch)
    langreq = model.client.added[0]

    model.query(None, SimpleNamespace(source='hello'))
    assert model.client.added == [langreq]

    langreq.emit('http-success', _languages_reply('en', 'af'))

    assert len(model.client.added) == 2
    assert 'q=hello' in model.client.added[1].url


def test_a_failed_languages_request_stops_holding_queries(monkeypatch):
    model = _model_fetching_languages(monkeypatch)

    model.query(None, SimpleNamespace(source='hello'))
    model.client.added[0].emit('http-client-error', 403)

    assert model.languages_known
    assert len(model.client.added) == 1


def test_a_malformed_languages_reply_stops_holding_queries(monkeypatch):
    model = _model_fetching_languages(monkeypatch)

    model.query(None, SimpleNamespace(source='hello'))
    model.client.added[0].emit(
        'http-success', json.dumps({'data': {'languages': [{'name': 'English'}]}})
    )

    assert model.languages_known
    assert model._held_query is None
    assert len(model.client.added) == 1


def test_disable_all_without_an_api_key_leaves_nothing_held(monkeypatch):
    monkeypatch.setattr(
        TMModel, 'load_config', lambda self: setattr(self, 'config', {'api_key': ''})
    )

    model = TMModel('google_translate', fake_controller())
    model.query(None, SimpleNamespace(source='hello'))

    assert getattr(model, '_held_query', None) is None


# got_translation()


def test_got_translation_emits_a_match_on_success():
    model = _model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))
    response = json.dumps({'data': {'translations': [{'translatedText': 'Hallo'}]}})

    model.got_translation(response, 'hello')

    assert model.cache['hello'] == [{'source': 'hello', 'target': 'Hallo', 'tmsource': 'Google'}]
    assert emitted == [('hello', model.cache['hello'])]


def test_got_translation_unescapes_html_entities():
    model = _model()
    response = json.dumps({'data': {'translations': [{'translatedText': 'Tom &amp; Jerry'}]}})

    model.got_translation(response, 'Tom & Jerry')

    assert model.cache['Tom & Jerry'][0]['target'] == 'Tom & Jerry'


def test_got_translation_disables_all_queries_on_a_malformed_response():
    model = _model()

    model.got_translation('not json at all', 'hello')

    assert model._languages == set()
    assert model.cache == {}


def test_got_translation_disables_all_queries_on_an_unexpected_shape():
    model = _model()

    model.got_translation(json.dumps({'unexpected': 'shape'}), 'hello')

    assert model._languages == set()


# got_languages()


def test_got_languages_populates_the_language_set():
    model = _model()
    model._languages = set()
    response = json.dumps({'data': {'languages': [{'language': 'en'}, {'language': 'af'}]}})

    model.got_languages(response)

    assert model._languages == {'en', 'af'}


def test_got_languages_disables_all_on_a_malformed_response():
    model = _model()

    model.got_languages('not json at all')

    assert model._languages == set()


# got_error()


@pytest.mark.parametrize('status', [400, 401, 403])
def test_got_error_disables_all_queries_for_a_refused_key(status):
    model = _model()

    model.got_error(status, 'hello')

    assert model._languages == set()


@pytest.mark.parametrize('status', [413, 429, 500, 503])
def test_got_error_leaves_the_service_on_for_one_refused_unit(status):
    # #4896: a 413 or a 429 turned Google off until a restart.
    model = _model()

    model.got_error(status, 'hello')

    assert model._languages == {'en', 'af'}


def test_a_failed_languages_request_turns_the_service_off(monkeypatch):
    model = _model_fetching_languages(monkeypatch)

    model.client.added[0].emit('http-server-error', 503)

    assert model._languages == set()
    assert model.languages_known


# Setting the API key from Configure… (#1519).


def _model_with_key(monkeypatch, tmp_path, key):
    monkeypatch.setattr(google_translate, 'HTTPClient', FakeHTTPClient)
    monkeypatch.setattr('virtaal.common.pan_app.get_config_dir', lambda: str(tmp_path))
    if key:
        (tmp_path / 'tm.ini').write_text('[google_translate]\napi_key = %s\n' % key)
    return TMModel('google_translate', fake_controller())


def test_the_api_key_can_be_configured(monkeypatch, tmp_path):
    model = _model_with_key(monkeypatch, tmp_path, '')

    assert model.configure_func == model.configure
    assert [field.key for field in model.settings] == ['api_key']


def test_a_key_set_from_the_dialog_turns_the_service_on(monkeypatch, tmp_path):
    model = _model_with_key(monkeypatch, tmp_path, '')

    model.update_settings({'api_key': 'new-key'})

    assert 'api_key = new-key' in (tmp_path / 'tm.ini').read_text()
    assert not model.languages_known
    assert [r.url for r in model.client.added] == [model.languages_url % {'key': 'new-key'}]
    model.client.added[0].emit('http-success', _languages_reply('en', 'af'))
    model.query(None, SimpleNamespace(source='hello'))
    assert 'key=new-key' in model.client.added[1].url


def test_clearing_the_key_turns_the_service_off(monkeypatch, tmp_path):
    model = _model_with_key(monkeypatch, tmp_path, 'old-key')
    model.client.added[0].emit('http-success', _languages_reply('en', 'af'))
    sent = len(model.client.added)

    model.update_settings({'api_key': ''})
    model.query(None, SimpleNamespace(source='hello'))

    assert model.languages_known
    assert len(model.client.added) == sent
    assert 'api_key = \n' in (tmp_path / 'tm.ini').read_text()


def test_a_new_key_forgets_the_old_keys_answers(monkeypatch, tmp_path):
    model = _model_with_key(monkeypatch, tmp_path, 'old-key')
    old_langreq = model.client.added[0]
    model.cache = {'hello': [{'target': 'Hallo'}]}

    model.update_settings({'api_key': 'new-key'})
    model.client.added[1].emit('http-success', _languages_reply('en', 'af'))
    old_langreq.emit('http-client-error', 400)

    assert model.cache == {}
    assert model._languages == {'en', 'af'}


def test_the_same_key_again_sends_nothing(monkeypatch, tmp_path):
    model = _model_with_key(monkeypatch, tmp_path, 'old-key')

    model.update_settings({'api_key': 'old-key'})

    assert len(model.client.added) == 1


def test_the_key_is_not_logged(monkeypatch, tmp_path, caplog):
    caplog.set_level('DEBUG')
    model = _model_with_key(monkeypatch, tmp_path, '')

    model.update_settings({'api_key': 'secret-key'})
    model.client.added[0].emit('http-client-error', 403)

    assert 'secret-key' not in caplog.text


# Preloads (#3953): one billed request per string, and a reply goes only
# into the cache of the languages it was asked for.


def _sending_model():
    model = _model()
    model.controller = None
    model.client = FakeHTTPClient()
    return model


def _reply(text):
    return json.dumps({'data': {'translations': [{'translatedText': text}]}})


def test_a_query_already_on_its_way_is_not_sent_again():
    model = _sending_model()

    model.prefetch(SimpleNamespace(source='hello'))
    model.query(None, SimpleNamespace(source='hello'))

    assert len(model.client.added) == 1
    assert model.has_cached('hello')


def test_a_query_answered_unreadably_is_not_on_its_way():
    model = _sending_model()
    model.query(None, SimpleNamespace(source='hello'))

    model.client.added[0].emit('http-success', 'not json')

    assert not model.has_cached('hello')


def test_a_reply_after_a_language_change_is_dropped():
    model = _sending_model()
    model._languages = {'en', 'af', 'zu'}
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append(q))
    model.prefetch(SimpleNamespace(source='hello'))

    model._set_target_lang(None, 'zu')
    model.client.added[0].emit('http-success', _reply('Hallo'))

    assert model.cache == {}
    assert emitted == []
    model.query(None, SimpleNamespace(source='hello'))
    assert len(model.client.added) == 2


def test_a_unit_too_long_for_the_url_is_posted():
    # #4896: it was never shown.
    model = _sending_model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r[0]['target'])))
    long_source = 'x' * 3000

    model.query(None, SimpleNamespace(source=long_source))

    (req,) = model.client.added
    assert req.url == model.post_url % {'key': 'test-key'}
    assert json.loads(req.data) == {
        'q': [long_source],
        'source': 'en',
        'target': 'af',
        'format': 'html',
    }
    req.emit('http-success', _reply('lank'))
    assert emitted == [(long_source, 'lank')]


def test_a_unit_whose_encoded_text_is_too_long_for_the_url_is_posted():
    # The limit is on the URL, so the encoded length counts: 400 such
    # characters are 2400 once percent-encoded.
    model = _sending_model()
    model.query(None, SimpleNamespace(source='\u0436' * 400))

    (req,) = model.client.added
    assert req.url == model.post_url % {'key': 'test-key'}
    # Sent as UTF-8, unescaped.
    assert '\u0436' * 400 in req.data.decode('utf-8')


def test_a_unit_over_googles_request_limit_is_not_sent(monkeypatch):
    # A cut text would be translated only in part.
    monkeypatch.setattr(TMModel, 'MAX_CHARS', 3000)
    model = _sending_model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append(r))
    long_source = 'x' * 3001

    model.prefetch(SimpleNamespace(source=long_source))
    assert model.client.added == []
    assert model.has_cached(long_source)
    model.query(None, SimpleNamespace(source=long_source))

    assert model.client.added == []
    assert all(matches == [] for matches in emitted)


def test_a_unit_just_under_the_url_limit_is_sent_whole():
    model = _sending_model()
    room = 1999 - len(
        model.translate_url
        % {'key': model.config['api_key'], 'message': '', 'from': 'en', 'to': 'af'}
    )
    source = 'x' * room

    model.query(None, SimpleNamespace(source=source))

    assert len(model.client.added) == 1
    assert 'q=' + source + '&' in model.client.added[0].url


def test_a_query_without_an_answer_leaves_the_service_on():
    model = _sending_model()
    model.query(None, SimpleNamespace(source='hello'))

    model.client.added[0].emit('http-failed', 'timed out')

    assert model._languages == {'en', 'af'}
    assert not model.has_cached('hello')
    model.query(None, SimpleNamespace(source='hello'))
    assert len(model.client.added) == 2


def _model_with_languages(monkeypatch, tmp_path, key):
    model = _model_with_key(monkeypatch, tmp_path, key)
    model._set_source_lang(None, 'en')
    model._set_target_lang(None, 'af')
    model.client.added[-1].emit('http-success', _languages_reply('en', 'af'))
    return model


@pytest.mark.parametrize(
    ('signal', 'result'), [('http-success', _reply('Hallo')), ('http-client-error', 403)]
)
def test_a_new_key_drops_a_preload_in_flight(monkeypatch, tmp_path, signal, result):
    model = _model_with_languages(monkeypatch, tmp_path, 'old-key')
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append(q))
    model.prefetch(SimpleNamespace(source='hello'))
    preload = model.client.added[-1]

    model.update_settings({'api_key': 'new-key'})
    model.client.added[-1].emit('http-success', _languages_reply('en', 'af'))
    preload.emit(signal, result)

    assert emitted == [] and model.cache == {}
    assert 'hello' not in model._awaited
    assert model._languages == {'en', 'af'}
    model.query(None, SimpleNamespace(source='hello'))
    assert 'key=new-key' in model.client.added[-1].url


def test_a_unit_too_long_for_the_url_is_posted_once_with_a_key(monkeypatch, tmp_path):
    model = _model_with_languages(monkeypatch, tmp_path, 'some-key')
    sent = len(model.client.added)

    model.prefetch(SimpleNamespace(source='x' * 3000))
    assert len(model.client.added) == sent + 1
    model.query(None, SimpleNamespace(source='x' * 3000))

    assert len(model.client.added) == sent + 1
    assert model.client.added[-1].url == model.post_url % {'key': 'some-key'}


# The text goes as HTML, its placeables in translate="no" spans (#1423).


def test_query_sends_the_text_as_html_with_its_placeables_left_untranslated():
    from urllib.parse import parse_qs, urlsplit

    added = []
    model = _model()
    model.client = SimpleNamespace(add=lambda req: added.append(req))

    model.query(None, SimpleNamespace(source='Delete %(count)s files < folders & more'))

    (q,) = parse_qs(urlsplit(added[0].url).query)['q']
    assert q == 'Delete <span translate="no">%(count)s</span> files &lt; folders &amp; more'


def test_text_that_only_looks_like_an_entity_comes_back_as_it_was():
    # Machine translation results can contain text like "AT&T;".
    from urllib.parse import parse_qs, urlsplit

    model = _sending_model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append(r))
    source = 'AT&T; and &nosuch; &#99999999;'

    model.query(None, SimpleNamespace(source=source))
    (q,) = parse_qs(urlsplit(model.client.added[0].url).query)['q']
    model.client.added[0].emit('http-success', _reply(q))

    assert emitted[0][0]['target'] == source


def test_got_translation_restores_the_units_placeables():
    model = _model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append(r))
    # As Google returns HTML: the spans kept, an apostrophe as an entity.
    text = 'Verwyder <span translate="no">%(count)s</span> l&#39;êers'
    response = json.dumps({'data': {'translations': [{'translatedText': text}]}})

    model.got_translation(response, 'Delete %(count)s files')

    (match,) = emitted[0]
    assert match['target'] == "Verwyder %(count)s l'êers"
    assert 'tm_target' not in match


def test_got_translation_adds_a_lost_placeable_and_marks_the_suggestion():
    model = _model()
    text = '<span translate="no">%2</span> na'
    response = json.dumps({'data': {'translations': [{'translatedText': text}]}})

    model.got_translation(response, 'Copy %1 to %2')

    (match,) = model.cache['Copy %1 to %2']
    assert match['target'] == '%2 na %1'
    assert match['tm_target'] == '%2 na'


def test_query_leaves_the_accelerator_out():
    from urllib.parse import parse_qs, urlsplit

    model = _sending_model()

    model.query(None, SimpleNamespace(source='Sa_ve'))

    (q,) = parse_qs(urlsplit(model.client.added[0].url).query)['q']
    assert q == 'Save'
