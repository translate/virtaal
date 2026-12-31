#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import logging
import xmlrpc.client as xmlrpclib
from types import SimpleNamespace

from gi.repository import GObject

from virtaal.common import pan_app
from virtaal.plugins.tm._testhelpers import fake_controller
from virtaal.plugins.tm.models.moses import TMModel
from virtaal.support.httpclient import HTTPRequest


def _model():
    model = TMModel.__new__(TMModel)
    GObject.GObject.__init__(model)
    model.source_lang = None
    model.target_lang = None
    model.cache = {}
    model.clients = {}
    return model


class _FakeMosesClient:
    def __init__(self, server):
        self.server = server
        self.multilang = False
        self.translated = []

    def set_multilang(self):
        self.multilang = True

    def serves(self, target_lang):
        return True

    def translate_unit(self, query_str, callback, target_lang):
        self.translated.append((query_str, callback, target_lang))
        return HTTPRequest(self.server, 'POST', b'')


# _init_plugin(): maps "src->tgt" config entries to per-server clients,
# reusing one client (and flagging it multilang) when the same server
# backs more than one language pair. MosesClient itself is imported
# locally inside _init_plugin(), so patch it at its source module.


def _init_plugin(monkeypatch, model, config):
    import virtaal.support.mosesclient as mosesclient_module

    monkeypatch.setattr(mosesclient_module, 'MosesClient', _FakeMosesClient)
    model.config = config
    model._init_plugin()


def test_init_loads_config_and_builds_clients(monkeypatch):
    import virtaal.support.mosesclient as mosesclient_module

    monkeypatch.setattr(mosesclient_module, 'MosesClient', _FakeMosesClient)
    monkeypatch.setattr(
        TMModel, 'load_config', lambda self: setattr(self, 'config', {'fr->en': 'http://a'})
    )

    model = TMModel('moses', fake_controller('fr', 'en'))

    assert model.internal_name == 'moses'
    assert model.clients['fr']['en'].server == 'http://a'


def test_init_plugin_maps_each_pair_to_a_client(monkeypatch):
    model = _model()
    _init_plugin(monkeypatch, model, {'fr->en': 'http://a'})

    assert model.clients['fr']['en'].server == 'http://a'


def test_init_plugin_reuses_one_client_for_a_shared_server(monkeypatch):
    model = _model()
    _init_plugin(monkeypatch, model, {'fr->en': 'http://a', 'de->en': 'http://a'})

    client_fr = model.clients['fr']['en']
    client_de = model.clients['de']['en']
    assert client_fr is client_de
    assert client_fr.multilang is True


def test_init_plugin_creates_separate_clients_for_different_servers(monkeypatch):
    model = _model()
    _init_plugin(monkeypatch, model, {'fr->en': 'http://a', 'de->en': 'http://b'})

    client_fr = model.clients['fr']['en']
    client_de = model.clients['de']['en']
    assert client_fr is not client_de
    assert client_fr.multilang is False
    assert client_de.multilang is False


def test_init_plugin_logs_a_key_that_is_not_a_pair(monkeypatch, caplog):
    model = _model()
    config = {'fr->en': 'http://a', 'fr-en': 'http://b', 'prefetch': 2}

    with caplog.at_level(logging.DEBUG):
        _init_plugin(monkeypatch, model, config)

    assert list(model.clients) == ['fr']
    assert "'fr-en'" in caplog.text
    assert 'prefetch' not in caplog.text


def test_a_mixed_case_pair_is_used_after_a_restart(monkeypatch, tmp_path):
    ini = str(tmp_path / 'tm.ini')
    pan_app.save_config(ini, {'en->pt_BR': 'http://a'}, 'moses')
    model = _model()
    _init_plugin(monkeypatch, model, pan_app.load_config(ini, 'moses'))
    model.source_lang, model.target_lang = 'en', 'pt_BR'

    model.query(None, SimpleNamespace(source='hello'))

    client = model.clients['en']['pt_br']
    assert [(q, t) for q, _callback, t in client.translated] == [('hello', 'pt_BR')]


# query() / _handle_response()


def test_query_does_nothing_for_an_unconfigured_language_pair():
    model = _model()
    model.source_lang, model.target_lang = 'fr', 'en'

    model.query(None, SimpleNamespace(source='bonjour'))  # must not raise


def test_query_emits_a_cached_match():
    model = _model()
    model.source_lang, model.target_lang = 'fr', 'en'
    model.clients = {'fr': {'en': _FakeMosesClient('http://a')}}
    model.cache = {'bonjour': {'target': 'hello'}}
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))

    model.query(None, SimpleNamespace(source='bonjour'))

    assert emitted == [('bonjour', [{'target': 'hello'}])]


def test_query_delegates_to_the_matching_language_pairs_client():
    model = _model()
    model.source_lang, model.target_lang = 'fr', 'en'
    client = _FakeMosesClient('http://a')
    model.clients = {'fr': {'en': client}}

    model.query(None, SimpleNamespace(source='bonjour'))

    [(query_str, callback, target_lang)] = client.translated
    assert (query_str, target_lang) == ('bonjour', 'en')
    callback('bonjour', 'hello')
    assert model.cache['bonjour']['target'] == 'hello'


def test_query_sends_a_surrogate_as_a_replacement_character():
    # #5469: the answer still belongs to the unit's own text.
    model = _model()
    model.source_lang, model.target_lang = 'fr', 'en'
    client = _FakeMosesClient('http://a')
    model.clients = {'fr': {'en': client}}

    model.query(None, SimpleNamespace(source='a\ud800b'))

    [(sent, callback, _target_lang)] = client.translated
    assert sent == 'a\ufffdb'
    callback(sent, 'hello')
    assert model.cache['a\ud800b']['target'] == 'hello'


def test_one_unknown_system_leaves_the_other_pairs_on_a_shared_server(monkeypatch):
    # #4711: after one fault every pair went without 'system', and a
    # shared server answered in its default language.
    from virtaal.support import mosesclient

    sent = []
    monkeypatch.setattr(mosesclient.MosesClient, 'add', lambda self, request: sent.append(request))
    model = _model()
    model.config = {'en->af': 'http://moses', 'en->fr': 'http://moses'}
    model._init_plugin()
    model.source_lang, model.target_lang = 'en', 'af'
    model.query(None, SimpleNamespace(source='one'))
    fault = xmlrpclib.dumps(
        xmlrpclib.Fault(1, 'Unknown translation system id: af'), methodresponse=True
    )
    sent[0].emit('http-success', fault)

    model.query(None, SimpleNamespace(source='two'))
    assert len(sent) == 1

    model.target_lang = 'fr'
    model.query(None, SimpleNamespace(source='three'))
    (params,), _method = xmlrpclib.loads(sent[1].data)
    assert params['system'] == 'fr'


def test_a_cached_suggestion_still_shows_once_its_language_is_stopped(monkeypatch):
    from virtaal.support import mosesclient

    monkeypatch.setattr(mosesclient.MosesClient, 'add', lambda self, request: None)
    model = _model()
    model.config = {'en->af': 'http://moses', 'en->fr': 'http://moses'}
    model._init_plugin()
    model.source_lang, model.target_lang = 'en', 'af'
    model.cache['one'] = {'source': 'one', 'target': 'een', 'tmsource': 'Moses'}
    model.clients['en']['af'].unknown_systems.add('af')
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append(q))

    model.query(None, SimpleNamespace(source='one'))

    assert emitted == ['one']


def test_handle_response_ignores_an_empty_response():
    model = _model()

    model._handle_response('bonjour', None)  # must not raise

    assert model.cache == {}


def test_handle_response_caches_and_emits_a_translation():
    model = _model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))

    model._handle_response('bonjour', 'hello')

    assert model.cache['bonjour'] == {'source': 'bonjour', 'target': 'hello', 'tmsource': 'Moses'}
    assert emitted == [('bonjour', [model.cache['bonjour']])]


# Preloads (#3953): one request per string, and a reply goes only into
# the cache of the languages it was asked for.


def _sending_model():
    model = _model()
    model.controller = None
    model.source_lang, model.target_lang = 'fr', 'en'
    client = _FakeMosesClient('http://a')
    model.clients = {'fr': {'en': client, 'de': client}}
    return model, client


def test_a_query_already_on_its_way_is_not_sent_again():
    model, client = _sending_model()

    model.prefetch(SimpleNamespace(source='bonjour'))
    model.query(None, SimpleNamespace(source='bonjour'))

    assert len(client.translated) == 1
    assert model.has_cached('bonjour')


def test_a_reply_after_a_language_change_is_dropped():
    model, client = _sending_model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append(q))
    model.prefetch(SimpleNamespace(source='bonjour'))
    [(_query_str, callback, _target_lang)] = client.translated

    model._set_target_lang(None, 'de')
    callback('bonjour', 'hello')

    assert model.cache == {}
    assert emitted == []
    assert not model.has_cached('bonjour')


def test_the_accelerator_is_left_out_of_the_text_sent():
    model, client = _sending_model()
    found = []
    model.connect('match-found', lambda m, query, matches: found.append((query, matches)))

    model.query(None, SimpleNamespace(source='Enr_egistrer'))

    [(sent, callback, _target_lang)] = client.translated
    assert sent == 'Enregistrer'
    callback(sent, 'Save')
    assert [(query, m[0]['target']) for query, m in found] == [('Enr_egistrer', 'Save')]
