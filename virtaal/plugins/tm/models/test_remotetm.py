#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import pytest
from gi.repository import GObject

from virtaal.plugins.tm.models.remotetm import TMModel, unit2dict

# The settings dialogs a test makes are destroyed when it ends.
pytestmark = pytest.mark.usefixtures('destroy_new_windows')


def _model(source_lang='en', target_lang='af', checker=None, cache=None):
    model = TMModel.__new__(TMModel)
    GObject.GObject.__init__(model)
    model.source_lang = source_lang
    model.target_lang = target_lang
    model.checker = checker
    model.cache = cache if cache is not None else {}
    model.shortname = 'Remote TM'
    return model


def _unit(source='hello'):
    return SimpleNamespace(source=source)


# query()


def test_query_does_nothing_when_source_and_target_languages_match():
    model = _model(source_lang='en', target_lang='en')
    model.tmclient = SimpleNamespace(
        translate_unit=lambda *a: (_ for _ in ()).throw(
            AssertionError('should not query with a misconfigured en->en pair')
        )
    )
    matches = []
    model.connect('match-found', lambda m, q, r: matches.append((q, r)))

    model.query(None, _unit('hello'))

    assert matches == []


def test_query_emits_a_cached_match_without_calling_the_client():
    model = _model(cache={'hello': [{'target': 'Hallo'}]})
    model.tmclient = SimpleNamespace(
        translate_unit=lambda *a: (_ for _ in ()).throw(AssertionError('should use the cache'))
    )
    matches = []
    model.connect('match-found', lambda m, q, r: matches.append((q, r)))

    model.query(None, _unit('hello'))

    assert matches == [('hello', [{'target': 'Hallo'}])]


def test_query_emits_nothing_for_a_cached_negative_result():
    model = _model(cache={'hello': None})
    model.tmclient = SimpleNamespace(
        translate_unit=lambda *a: (_ for _ in ()).throw(AssertionError('should use the cache'))
    )
    matches = []
    model.connect('match-found', lambda m, q, r: matches.append((q, r)))

    model.query(None, _unit('hello'))

    assert matches == []


def test_query_asks_the_tmclient_when_not_cached():
    calls = []
    model = _model()
    model.tmclient = SimpleNamespace(translate_unit=lambda *a: calls.append(a))

    model.query(None, _unit('hello'))

    (query_str, source_lang, target_lang, callback, params) = calls[0]
    assert (query_str, source_lang, target_lang) == ('hello', 'en', 'af')
    assert callback.func == model._handle_matches
    assert params == {}


def test_query_includes_the_checker_style_when_set():
    calls = []
    model = _model(checker='standard')
    model.tmclient = SimpleNamespace(translate_unit=lambda *a: calls.append(a))

    model.query(None, _unit('hello'))

    assert calls[0][4] == {'style': 'standard'}


def test_a_reply_after_the_cache_is_cleared_is_not_cached():
    # The project style or a language can change while a query is out.
    calls = []
    model = _model(checker='gnome')
    model.tmclient = SimpleNamespace(translate_unit=lambda *a: calls.append(a))
    model.query(None, _unit('hello'))
    callback = calls[0][3]

    model.cache = {}
    callback(None, 'hello', [{'source': 'hello', 'target': 'Hallo'}])

    assert model.cache == {}


# _handle_matches()


def test_handle_matches_caches_none_and_emits_nothing_when_there_are_no_matches():
    model = _model()
    matches = []
    model.connect('match-found', lambda m, q, r: matches.append((q, r)))

    model._handle_matches(None, 'hello', [])

    assert model.cache['hello'] is None
    assert matches == []


def test_handle_matches_labels_each_match_then_emits():
    model = _model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))
    raw_matches = [{'target': 'Hallo', 'source': 'hello'}]

    model._handle_matches(None, 'hello', raw_matches)

    assert model.cache['hello'] == raw_matches
    assert raw_matches[0]['target'] == 'Hallo'
    assert raw_matches[0]['tmsource'] == 'Remote TM'
    assert emitted == [('hello', raw_matches)]


# push_store() / upload_store()


def test_push_store_only_sends_translated_units():
    added = []
    model = _model()
    model.tmclient = SimpleNamespace(add_store=lambda *a: added.append(a))
    translated = SimpleNamespace(
        source='hello', target='Hallo', getcontext=lambda: '', istranslated=lambda: True
    )
    untranslated = SimpleNamespace(
        source='bye', target='', getcontext=lambda: '', istranslated=lambda: False
    )
    store_controller = SimpleNamespace(
        store=SimpleNamespace(
            get_units=lambda: [translated, untranslated], get_filename=lambda: 'file.po'
        )
    )

    model.push_store(store_controller)

    (filename, units, source_lang, target_lang) = added[0]
    assert filename == 'file.po'
    assert units == [{'source': 'hello', 'target': 'Hallo', 'context': ''}]
    assert (source_lang, target_lang) == ('en', 'af')


def test_push_store_resets_the_cache():
    model = _model(cache={'stale': 'entry'})
    model.tmclient = SimpleNamespace(add_store=lambda *a: None)
    store_controller = SimpleNamespace(
        store=SimpleNamespace(get_units=lambda: [], get_filename=lambda: 'file.po')
    )

    model.push_store(store_controller)

    assert model.cache == {}


def test_upload_store_resets_the_cache():
    model = _model(cache={'stale': 'entry'})
    model.tmclient = SimpleNamespace(upload_store=lambda *a: None)
    store_controller = SimpleNamespace(store=SimpleNamespace(_trans_store='store'))

    model.upload_store(store_controller)

    assert model.cache == {}


def test_unit2dict_extracts_the_relevant_fields():
    unit = SimpleNamespace(source='hello', target='Hallo', getcontext=lambda: 'greeting')

    assert unit2dict(unit) == {'source': 'hello', 'target': 'Hallo', 'context': 'greeting'}


@pytest.mark.parametrize(
    'reply', [{'source': 'x'}, 'text', 42, None, [1, 'x'], [{'target': 'only'}]]
)
def test_handle_matches_treats_a_reply_of_another_shape_as_no_matches(reply):
    # #4437: JSON that isn't a list of matches raised TypeError.
    model = _model()
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))

    model._handle_matches(None, 'hello', reply)

    assert model.cache['hello'] is None
    assert emitted == []


# Setting the server from Configure… (#1647).


def _configured_model(monkeypatch, tmp_path):
    from virtaal.plugins.tm._testhelpers import fake_controller
    from virtaal.support import tmclient

    monkeypatch.setattr('virtaal.common.pan_app.get_config_dir', lambda: str(tmp_path))
    monkeypatch.setattr(tmclient.TMClient, 'set_virtaal_useragent', lambda self: None)
    return TMModel('remotetm', fake_controller())


def test_the_server_can_be_configured(monkeypatch, tmp_path):
    model = _configured_model(monkeypatch, tmp_path)

    assert model.configure_func == model.configure
    assert [field.key for field in model.settings] == ['host', 'port', 'token']
    assert model.tmclient.base_url == 'http://localhost:55555/tmserver'


def test_a_new_server_is_used_at_once(monkeypatch, tmp_path):
    model = _configured_model(monkeypatch, tmp_path)
    model.cache = {'hello': [{'source': 'hello', 'target': 'Hallo'}]}

    model.update_settings({'host': 'tm.example.org', 'port': '8080'})

    assert model.tmclient.base_url == 'http://tm.example.org:8080/tmserver'
    assert model.cache == {}
    ini = (tmp_path / 'tm.ini').read_text()
    assert 'host = tm.example.org' in ini and 'port = 8080' in ini


def test_a_reply_from_the_previous_server_is_dropped(monkeypatch, tmp_path):
    model = _configured_model(monkeypatch, tmp_path)
    calls = []
    model.tmclient = SimpleNamespace(translate_unit=lambda *a: calls.append(a))
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))
    model.query(None, _unit('hello'))

    model.update_settings({'host': 'tm.example.org', 'port': '8080'})
    calls[0][3](None, 'hello', [{'source': 'hello', 'target': 'Hallo'}])

    assert emitted == [] and model.cache == {}


def test_the_token_is_hidden_with_its_own_show_label():
    from virtaal.views.widgets.settingsdialog import SECRET, SettingsDialog, valid

    token = TMModel.settings[2]
    assert (token.kind, token.label, token.show) == (SECRET, '_Token:', '_Show token')
    # Servers started without one take requests without it.
    assert valid(token, '')
    dialog = SettingsDialog(None, 'Remote Server', TMModel.settings, TMModel.default_config)
    assert not dialog.entries['token'].get_visibility()
    assert dialog.btn_ok.get_sensitive()


def _configure(model, monkeypatch, **texts):
    """Configure… with texts typed into its entries, then OK."""
    from virtaal.views.widgets.settingsdialog import SettingsDialog

    def run(dialog):
        for key, text in texts.items():
            dialog.entries[key].set_text(text)
        values = dialog.get_values()
        dialog.dialog.destroy()
        return values

    monkeypatch.setattr(SettingsDialog, 'run', run)
    model.configure(None)


def test_a_new_token_is_used_at_once(monkeypatch, tmp_path):
    from virtaal.support.tmauth import TOKEN_HEADER

    model = _configured_model(monkeypatch, tmp_path)
    assert model.tmclient.headers is None
    old_client = model.tmclient
    model.cache = {'hello': [{'source': 'hello', 'target': 'Hallo'}]}

    _configure(model, monkeypatch, token='abc123')

    assert model.tmclient is not old_client
    assert model.tmclient.headers == ['%s: abc123' % TOKEN_HEADER]
    assert model.cache == {}
    assert 'token = abc123' in (tmp_path / 'tm.ini').read_text()


def test_an_empty_token_sends_none(monkeypatch, tmp_path):
    model = _configured_model(monkeypatch, tmp_path)
    _configure(model, monkeypatch, token='abc123')

    _configure(model, monkeypatch, token='')

    assert model.tmclient.headers is None
    assert 'token = \n' in (tmp_path / 'tm.ini').read_text()


def test_a_reply_sent_with_the_previous_token_is_dropped(monkeypatch, tmp_path):
    model = _configured_model(monkeypatch, tmp_path)
    calls = []
    model.tmclient = SimpleNamespace(translate_unit=lambda *a: calls.append(a))
    emitted = []
    model.connect('match-found', lambda m, q, r: emitted.append((q, r)))
    model.query(None, _unit('hello'))

    _configure(model, monkeypatch, token='abc123')
    calls[0][3](None, 'hello', [{'source': 'hello', 'target': 'Hallo'}])

    assert emitted == [] and model.cache == {}


def test_the_same_server_again_changes_nothing(monkeypatch, tmp_path):
    model = _configured_model(monkeypatch, tmp_path)
    client = model.tmclient

    model.update_settings({'host': 'localhost', 'port': '55555'})

    assert model.tmclient is client
    assert not (tmp_path / 'tm.ini').exists()


@pytest.mark.parametrize('name', ['localtm', 'amagama'])
def test_a_subclass_with_its_own_server_is_not_configurable(name):
    import importlib

    model = importlib.import_module('virtaal.plugins.tm.models.' + name)

    assert model.TMModel.settings == ()


@pytest.mark.parametrize(
    ('host', 'url'),
    [
        ('localhost', 'http://localhost:55555/tmserver'),
        ('::1', 'http://[::1]:55555/tmserver'),
        ('[::1]', 'http://[::1]:55555/tmserver'),
        ('fe80::1', 'http://[fe80::1]:55555/tmserver'),
    ],
)
def test_an_ipv6_host_is_bracketed_in_the_url(monkeypatch, tmp_path, host, url):
    model = _configured_model(monkeypatch, tmp_path)

    model.update_settings({'host': host, 'port': '55555'})

    assert model.tmclient.base_url == url
