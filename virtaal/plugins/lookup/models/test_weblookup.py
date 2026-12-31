#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import pytest
import yaml
from gi.repository import GdkPixbuf, GLib, Gtk

from virtaal.plugins.lookup.models import weblookup
from virtaal.plugins.lookup.models.weblookup import (
    BUILTIN_PREFIX,
    LookupModel,
    WebLookupAddDialog,
    WebLookupConfigDialog,
    read_wikis,
)
from virtaal.views import baseview


@pytest.fixture(autouse=True)
def _fresh_builder_cache(monkeypatch, destroy_new_windows):
    monkeypatch.setattr(baseview, '_builders', {})


def test_treeview_scrolled_window_is_not_focusable():
    # The .ui file marks it focusable, which swallows Tab/Down meant
    # for the treeview inside it (confirmed live: Right-arrow/Down got
    # stuck, same issue as prefsview.py's plugin/placeables lists).
    dialog = WebLookupConfigDialog(parent=None)

    assert not dialog.tvw_urls.get_parent().get_can_focus()


def test_reopening_the_dialog_does_not_duplicate_columns():
    WebLookupConfigDialog(parent=None)
    dialog = WebLookupConfigDialog(parent=None)

    assert len(dialog.tvw_urls.get_columns()) == 4


def test_reopening_the_dialog_does_not_duplicate_button_handlers():
    calls = []

    class _FakeAddDialog:
        def run(self, taken_ids=()):
            calls.append('add')
            return None

    first = WebLookupConfigDialog(parent=None)
    first.add_dialog = _FakeAddDialog()
    second = WebLookupConfigDialog(parent=None)
    second.add_dialog = _FakeAddDialog()

    second.btn_url_add.clicked()

    assert len(calls) == 1


def test_every_instance_shares_the_same_url_list():
    first = WebLookupConfigDialog(parent=None)
    second = WebLookupConfigDialog(parent=None)

    second.urldata = [{'display_name': 'Example', 'url': 'http://example.com', 'quoted': False}]

    assert first.urldata == second.urldata


def test_run_restores_the_parents_focus_on_close(monkeypatch):
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args))
    dialog = WebLookupConfigDialog(parent=None)
    parent = Gtk.Window()
    calls = []
    monkeypatch.setattr(dialog.dialog, 'run', lambda: Gtk.ResponseType.CLOSE)
    monkeypatch.setattr(parent, 'present', lambda: calls.append('parent'))

    dialog.run(parent=parent)

    assert calls == ['parent']


def test_add_dialog_run_restores_the_parents_focus_on_close(monkeypatch):
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args))
    parent = Gtk.Window()
    dialog = WebLookupAddDialog(parent=parent)
    calls = []
    monkeypatch.setattr(dialog.dialog, 'run', lambda: Gtk.ResponseType.CANCEL)
    monkeypatch.setattr(parent, 'present', lambda: calls.append('parent'))

    dialog.run()

    assert calls == ['parent']


def test_add_dialog_derives_an_id_from_the_typed_name(monkeypatch):
    # Never asks the user for one directly.
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args))
    dialog = WebLookupAddDialog(parent=None)

    def _type_and_confirm():
        # run() resets the entries first - simulate the user typing
        # during the (here, mocked) modal call itself.
        dialog.ent_url_name.set_text('My Site')
        dialog.ent_url.set_text('http://example.com/?q=%(query)s')
        return Gtk.ResponseType.OK

    monkeypatch.setattr(dialog.dialog, 'run', _type_and_confirm)

    url = dialog.run()

    assert url['id'] == 'my_site'


@pytest.mark.parametrize(
    'url, ok',
    [
        (' ', False),
        ('\t', False),
        ('\n', False),
        ('http://example.com/?q=%(query)s', True),
    ],
)
def test_add_dialog_needs_a_url_with_text(monkeypatch, url, ok):
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args))
    dialog = WebLookupAddDialog(parent=None)
    seen = {}

    def _type_and_confirm():
        dialog.ent_url_name.set_text('My Site')
        dialog.ent_url.set_text(url)
        seen['ok'] = dialog.btn_url_ok.get_sensitive()
        return Gtk.ResponseType.CANCEL

    monkeypatch.setattr(dialog.dialog, 'run', _type_and_confirm)

    dialog.run()

    assert seen['ok'] is ok


def _url_state(url):
    dialog = WebLookupAddDialog(parent=None)
    dialog.ent_url_name.set_text('My Site')
    dialog.ent_url.set_text(url)
    note = dialog.lbl_url_error.get_text() if dialog.lbl_url_error.get_visible() else ''
    return dialog.btn_url_ok.get_sensitive(), note


@pytest.mark.parametrize(
    'url', ['example.com/?q=%(query)s', 'ftp://example.com/%(query)s', '--help', 'file:///etc']
)
def test_add_dialog_refuses_a_url_without_http_or_https(url):
    # Anything else is handed to the system opener as a file name or option (#4357).
    ok, note = _url_state(url)

    assert not ok
    assert 'http://' in note


@pytest.mark.parametrize('url', ['h', 'HTTP', 'https:/'])
def test_add_dialog_says_nothing_while_the_scheme_is_typed(url):
    assert _url_state(url) == (False, '')


@pytest.mark.parametrize(
    'url',
    [
        'http://',
        'https://',
        'https://?q=%(query)s',
        'http://[::1',
        'http://example.com:bad/?q=%(query)s',
        'http://example.com:99999/?q=%(query)s',
    ],
)
def test_add_dialog_refuses_a_url_without_a_usable_host(url):
    assert _url_state(url) == (False, '')


@pytest.mark.parametrize(
    'url', ['HTTPS://example.com/?q=%(query)s', 'http://example.com/%(query)s']
)
def test_add_dialog_accepts_an_http_or_https_url_with_the_query(url):
    assert _url_state(url) == (True, '')


@pytest.mark.parametrize(
    'url',
    [
        'https://example.com/?q=%(query)s&discount=50%',
        'https://example.com/?q=%(text)s',
        'https://example.com/?q=%s',
        'https://example.com/%zz/%(query)s',
    ],
)
def test_add_dialog_refuses_a_percent_that_is_not_a_placeholder_or_escape(url):
    # #4353
    ok, note = _url_state(url)

    assert not ok
    assert '%25' in note


@pytest.mark.parametrize(
    'url',
    [
        'https://example.com/?q=%(query)s&lang=%(srclang)s-%(tgtlang)s',
        'https://example.com/a%20b/?q=%(query)s&x=100%%',
        'https://example.com/?q=%(query)s&in=%(querylang)s&out=%(nonquerylang)s',
    ],
)
def test_add_dialog_accepts_placeholders_and_url_escapes(url):
    assert _url_state(url) == (True, '')


@pytest.mark.parametrize('url', ['https://example.com/', 'https://example.com/?q=%%(query)s'])
def test_add_dialog_warns_but_allows_a_url_without_the_query(url):
    # %% is a literal %, so %%(query)s leaves the text out.
    ok, note = _url_state(url)

    assert ok
    assert '%(query)s' in note


def test_add_dialog_saves_the_name_and_url_trimmed(monkeypatch):
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args))
    dialog = WebLookupAddDialog(parent=None)

    def _type_and_confirm():
        dialog.ent_url_name.set_text(' My Site ')
        dialog.ent_url.set_text(' http://example.com/?q=%(query)s\n')
        return Gtk.ResponseType.OK

    monkeypatch.setattr(dialog.dialog, 'run', _type_and_confirm)

    url = dialog.run()

    assert (url['display_name'], url['url']) == ('My Site', 'http://example.com/?q=%(query)s')


def test_config_dialog_opens_over_its_parent_with_its_icon():
    parent = Gtk.Window()
    icon = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB, False, 8, 16, 16)
    parent.set_icon(icon)

    dialog = WebLookupConfigDialog(parent)

    assert dialog.dialog.get_transient_for() is parent
    assert dialog.dialog.get_icon() is icon


def test_a_lookup_added_in_the_config_dialog_is_listed(monkeypatch):
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args))
    dialog = WebLookupConfigDialog(parent=None)
    dialog.urldata = [dict(u) for u in LookupModel.URLDATA]

    def _type_and_confirm():
        dialog.add_dialog.ent_url_name.set_text('My Site')
        dialog.add_dialog.ent_url.set_text('https://example.org/?q=%(query)s')
        return Gtk.ResponseType.OK

    monkeypatch.setattr(dialog.add_dialog.dialog, 'run', _type_and_confirm)

    dialog.btn_url_add.clicked()

    assert dialog.urldata[-1] == {
        'id': 'my_site',
        'display_name': 'My Site',
        'url': 'https://example.org/?q=%(query)s',
        'quoted': False,
        'enabled': True,
    }
    assert dialog.lst_urls[-1][dialog.COL_NAME] == 'My Site'


# Disabling a web look-up


def _model(monkeypatch, tmp_path):
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    return LookupModel('weblookup', controller=None)


def test_disabled_defaults_are_shipped_disabled(monkeypatch, tmp_path):
    # Bing/Yahoo are shipped as real entries, not left out entirely,
    # but disabled by default - redundant with Google for the
    # search-engine case.
    model = _model(monkeypatch, tmp_path)

    disabled_names = {u['display_name'] for u in model.URLDATA if not u['enabled']}

    assert disabled_names == {'Bing', 'Yahoo'}


def test_create_menu_items_skips_a_disabled_lookup(monkeypatch, tmp_path):
    model = _model(monkeypatch, tmp_path)
    model.URLDATA = [
        {
            'display_name': 'On',
            'url': 'http://example.com/?q=%(query)s',
            'quoted': False,
            'enabled': True,
        },
        {
            'display_name': 'Off',
            'url': 'http://example.org/?q=%(query)s',
            'quoted': False,
            'enabled': False,
        },
    ]

    items = model.create_menu_items('word', 'source', 'en', 'en', None)

    assert [i.get_label() for i in items] == ['On']


def test_create_menu_items_treats_a_missing_enabled_key_as_enabled(monkeypatch, tmp_path):
    # A user's own custom entry, saved before this key existed.
    model = _model(monkeypatch, tmp_path)
    model.URLDATA = [
        {'display_name': 'Custom', 'url': 'http://example.com/?q=%(query)s', 'quoted': False}
    ]

    items = model.create_menu_items('word', 'source', 'en', 'en', None)

    assert [i.get_label() for i in items] == ['Custom']


def _lookup_urls(
    monkeypatch, tmp_path, urls, query='word', role='source', srclang='en', tgtlang='af'
):
    model = _model(monkeypatch, tmp_path)
    model.URLDATA = [
        {'display_name': str(n), 'url': url, 'quoted': False} for n, url in enumerate(urls)
    ]
    opened = []
    monkeypatch.setattr(model, '_on_lookup', lambda item, url: opened.append(url))
    for item in model.create_menu_items(query, role, srclang, tgtlang, None):
        item.activate()
    return opened


def test_create_menu_items_keeps_a_literal_percent_in_a_url(monkeypatch, tmp_path):
    # #4350: one of these used to raise, which dropped every look-up.
    opened = _lookup_urls(
        monkeypatch,
        tmp_path,
        [
            'https://example.org/search?q=%(query)s&in=my%20bookmarks',
            'https://example.org/100%/?q=%(query)s',
            'https://example.org/my%20site?q=%(query)s',
            'https://example.org/?q=%(query)s&name=%(name)s&n=%s',
            'https://example.org/?q=%(query)s',
        ],
    )

    assert opened == [
        'https://example.org/search?q=word&in=my%20bookmarks',
        'https://example.org/100%/?q=word',
        'https://example.org/my%20site?q=word',
        'https://example.org/?q=word&name=%(name)s&n=%s',
        'https://example.org/?q=word',
    ]


def test_create_menu_items_fills_every_placeholder_and_a_doubled_percent(monkeypatch, tmp_path):
    opened = _lookup_urls(
        monkeypatch,
        tmp_path,
        [
            'https://%(querylang)s.example.org/%(nonquerylang)s/%(srclang)s-%(tgtlang)s/%(query)s?off=50%%',
        ],
        query='a b',
        role='target',
    )

    assert opened == ['https://af.example.org/en/en-af/a%20b?off=50%']


# The language codes come from the file being translated.
@pytest.mark.parametrize(
    'code',
    [
        'evil.example/?',
        'x@evil.example/',
        'evil.example#',
        'evil.example:80',
        'a?b',
        'a/b',
        'a b',
        '',
    ],
)
def test_create_menu_items_skips_language_lookups_for_an_invalid_code(monkeypatch, tmp_path, code):
    opened = _lookup_urls(
        monkeypatch,
        tmp_path,
        [
            'https://%(querylang)s.example.org/wiki/%(query)s',
            'https://example.org/%(srclang)s/%(tgtlang)s?q=%(query)s',
            'https://example.org/?q=%(query)s',
        ],
        role='target',
        tgtlang=code,
    )

    assert opened == ['https://example.org/?q=word']


def test_create_menu_items_skips_language_lookups_for_an_invalid_source_code(monkeypatch, tmp_path):
    opened = _lookup_urls(
        monkeypatch,
        tmp_path,
        [
            'https://%(querylang)s.example.org/wiki/%(query)s',
            'https://example.org/%(srclang)s/%(tgtlang)s?q=%(query)s',
            'https://example.org/?q=%(query)s',
        ],
        srclang='evil.example/?',
    )

    assert opened == ['https://example.org/?q=word']


def test_create_menu_items_keeps_a_lookup_in_the_other_valid_language(monkeypatch, tmp_path):
    opened = _lookup_urls(
        monkeypatch,
        tmp_path,
        [
            'https://%(querylang)s.example.org/wiki/%(query)s',
            'https://example.org/%(tgtlang)s?q=%(query)s',
        ],
        role='source',
        tgtlang='evil.example/?',
    )

    assert opened == ['https://en.example.org/wiki/word']


def test_create_menu_items_skips_wikipedia_for_an_invalid_target_language(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr('virtaal.support.openmailto.open', opened.append)
    model = _model(monkeypatch, tmp_path)

    for item in model.create_menu_items('word', 'target', 'en', 'evil.example/?', None):
        item.activate()

    assert opened == ['https://www.google.com/search?q="word"']


_WIKIS = {
    'wikipedia': {
        'subdomains': ['ca', 'en', 'no', 'pt', 'sr', 'zh', 'zh-yue'],
        'aliases': {'nb': 'no', 'yue': 'zh-yue'},
    },
    'wiktionary': {
        'subdomains': ['ca', 'en', 'kl', 'no', 'pt', 'sr', 'yue', 'zh'],
        'aliases': {'nb': 'no'},
    },
}


def _write_manifest(tmp_path, **sections):
    (tmp_path / 'asset-manifest.yaml').write_text(
        yaml.safe_dump(dict({'dictionary': {}}, **sections)), encoding='utf-8'
    )


def _wiki_lookups(model, monkeypatch, tgtlang):
    opened = []
    monkeypatch.setattr('virtaal.support.openmailto.open', opened.append)
    for item in model.create_menu_items('word', 'target', 'en', tgtlang, None):
        item.activate()
    return [url for url in opened if 'wik' in url]


def _wiki_urls(wikipedia, wiktionary):
    return [
        f'https://{wikipedia}.wikipedia.org/wiki/word',
        f'https://{wiktionary}.wiktionary.org/wiki/word',
    ]


@pytest.mark.parametrize(
    ('tgtlang', 'subdomain'),
    [
        ('af', 'af'),
        ('pt_BR', 'pt'),
        ('zh_CN', 'zh'),
        ('ca@valencia', 'ca'),
        ('sr@latin', 'sr'),
        ('en-GB', 'en'),
        ('nb', 'nb'),
    ],
)
def test_without_a_manifest_the_wikis_get_the_base_language(
    monkeypatch, tmp_path, tgtlang, subdomain
):
    # #4877: pt_BR.wikipedia.org doesn't exist.
    model = _model(monkeypatch, tmp_path)

    assert _wiki_lookups(model, monkeypatch, tgtlang) == _wiki_urls(subdomain, subdomain)


@pytest.mark.parametrize(
    ('tgtlang', 'wikipedia', 'wiktionary'),
    [
        ('pt_BR', 'pt', 'pt'),
        ('nb', 'no', 'no'),
        ('nb_NO', 'no', 'no'),
        ('yue', 'zh-yue', 'yue'),
    ],
)
def test_the_manifests_aliases_pick_each_wikis_subdomain(
    monkeypatch, tmp_path, tgtlang, wikipedia, wiktionary
):
    _write_manifest(tmp_path, wikis=_WIKIS)
    model = _model(monkeypatch, tmp_path)

    assert _wiki_lookups(model, monkeypatch, tgtlang) == _wiki_urls(wikipedia, wiktionary)


def test_a_wiki_with_no_edition_in_the_language_is_not_offered(monkeypatch, tmp_path):
    # Greenlandic has a Wiktionary but no Wikipedia.
    _write_manifest(tmp_path, wikis=_WIKIS)
    model = _model(monkeypatch, tmp_path)

    assert _wiki_lookups(model, monkeypatch, 'kl') == ['https://kl.wiktionary.org/wiki/word']


def test_a_manifest_without_the_wikis_offers_every_wiki(monkeypatch, tmp_path):
    _write_manifest(tmp_path)
    model = _model(monkeypatch, tmp_path)

    assert _wiki_lookups(model, monkeypatch, 'kl') == _wiki_urls('kl', 'kl')


def _fetched_on(monkeypatch, day):
    monkeypatch.setitem(weblookup.pan_app.settings.general, 'assets_manifest_fetched', day)


@pytest.mark.parametrize('first', [None, {}])
def test_a_manifest_fetched_later_is_used(monkeypatch, tmp_path, first):
    # Before any manifest, or with one from before the wikis section.
    _fetched_on(monkeypatch, None if first is None else '2026-12-01')
    if first is not None:
        _write_manifest(tmp_path)
    model = _model(monkeypatch, tmp_path)
    assert _wiki_lookups(model, monkeypatch, 'nb') == _wiki_urls('nb', 'nb')

    _write_manifest(tmp_path, wikis=_WIKIS)
    _fetched_on(monkeypatch, '2026-12-31')

    assert _wiki_lookups(model, monkeypatch, 'nb') == _wiki_urls('no', 'no')


def test_the_manifest_is_read_again_only_after_a_fetch(monkeypatch, tmp_path):
    _fetched_on(monkeypatch, '2026-12-01')
    _write_manifest(tmp_path, wikis=_WIKIS)
    model = _model(monkeypatch, tmp_path)
    reads = []
    real_read_wikis = weblookup.read_wikis
    monkeypatch.setattr(weblookup, 'read_wikis', lambda s: reads.append(s) or real_read_wikis(s))

    _wiki_lookups(model, monkeypatch, 'nb')
    _wiki_lookups(model, monkeypatch, 'pt_BR')
    _fetched_on(monkeypatch, '2026-12-08')
    _wiki_lookups(model, monkeypatch, 'nb')

    assert len(reads) == 2


@pytest.mark.parametrize(
    'section',
    [
        None,
        'wikipedia',
        ['wikipedia'],
        {'wikipedia': 'pt'},
        {'wikipedia': {'subdomains': 'pt'}},
        {'wikipedia': {'subdomains': ['pt', 7]}},
        {'wikipedia': {'subdomains': []}},
    ],
)
def test_read_wikis_leaves_out_an_entry_of_another_shape(section):
    assert read_wikis(section) == {}


def test_read_wikis_keeps_the_subdomains_without_usable_aliases():
    wikis = read_wikis({'wikipedia': {'subdomains': ['pt'], 'aliases': {'nb': 7}}})

    assert wikis == {'wikipedia': (frozenset({'pt'}), {})}


def test_a_custom_lookup_keeps_the_whole_language_code(monkeypatch, tmp_path):
    _write_manifest(tmp_path, wikis=_WIKIS)
    opened = _lookup_urls(
        monkeypatch, tmp_path, ['https://example.org/%(tgtlang)s/%(query)s'], tgtlang='pt_BR'
    )

    assert opened == ['https://example.org/pt_BR/word']


def test_create_menu_items_quotes_a_language_code(monkeypatch, tmp_path):
    opened = _lookup_urls(
        monkeypatch,
        tmp_path,
        [
            'https://%(tgtlang)s.example.org/',
            'https://example.org/%(tgtlang)s/%(query)s',
        ],
        role='target',
        tgtlang='sr@latin',
    )

    assert opened == ['https://sr%40latin.example.org/', 'https://example.org/sr%40latin/word']


def test_create_menu_items_skips_a_url_whose_host_the_query_changes(monkeypatch, tmp_path):
    opened = _lookup_urls(
        monkeypatch,
        tmp_path,
        [
            'https://%(query)s.example.org/',
            'example.org/?q=%(query)s',
        ],
        query='evil.example/x',
    )

    assert opened == ['example.org/?q=evil.example/x']


def test_activating_a_lookup_opens_its_url_in_the_browser(monkeypatch, tmp_path):
    opened = []
    monkeypatch.setattr('virtaal.support.openmailto.open', opened.append)
    model = _model(monkeypatch, tmp_path)

    for item in model.create_menu_items('two words', 'source', 'en', 'af', None):
        item.activate()

    # Google's query is quoted, so it searches for the phrase.
    assert opened == [
        'https://www.google.com/search?q="two%20words"',
        'https://en.wikipedia.org/wiki/two%20words',
        'https://en.wiktionary.org/wiki/two%20words',
    ]


def test_load_urldata_defaults_a_saved_entry_without_enabled_to_enabled(monkeypatch, tmp_path):
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[Old Custom]\ndisplay_name = Old Custom\nurl = http://example.com/?q=%(query)s\nquoted = False\n'
    )

    model = LookupModel('weblookup', controller=None)

    saved = next(u for u in model.URLDATA if u['display_name'] == 'Old Custom')
    assert saved['enabled'] is True


def test_load_urldata_ignores_an_entry_without_a_name_or_url(monkeypatch, tmp_path, caplog):
    # #4340: a section Virtaal didn't write raised KeyError at start-up.
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[No Name]\nurl = http://example.com/?q=%(query)s\n'
        '[No URL]\ndisplay_name = No URL\n'
        '[Good]\ndisplay_name = Good\nurl = http://example.org/?q=%(query)s\n'
    )

    model = LookupModel('weblookup', controller=None)

    names = [u['display_name'] for u in model.URLDATA]
    assert 'Good' in names and 'No URL' not in names
    assert caplog.text.count('without a name or URL') == 2


def test_load_urldata_adds_new_defaults_missing_from_a_saved_config(monkeypatch, tmp_path):
    # A config saved before Bing/Yahoo existed only has the original
    # three entries - they shouldn't vanish just because a user
    # already had a weblookup.ini.
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[Google]\ndisplay_name = Google\nurl = http://www.google.com/search?q=%(query)s\nquoted = True\nenabled = True\n'
    )

    model = LookupModel('weblookup', controller=None)

    names = {u['display_name']: u['enabled'] for u in model.URLDATA}
    assert names['Google'] is True
    assert names['Bing'] is False
    assert names['Yahoo'] is False


def test_enabled_toggle_updates_the_underlying_url_dict():
    dialog = WebLookupConfigDialog(parent=None)
    url = {'display_name': 'Example', 'url': 'http://example.com', 'quoted': False, 'enabled': True}
    dialog.urldata = [url]

    dialog._on_enabled_toggled(None, '0')

    assert dialog.lst_urls[0][dialog.COL_ENABLED] is False
    assert dialog.urldata[0]['enabled'] is False


def test_quote_toggle_updates_the_underlying_url_dict():
    # Pre-existing gap, same root cause as the enabled toggle above:
    # the CellRendererToggle had no 'toggled' handler at all, so a
    # click showed the checkbox flip but never actually saved it.
    dialog = WebLookupConfigDialog(parent=None)
    url = {'display_name': 'Example', 'url': 'http://example.com', 'quoted': False, 'enabled': True}
    dialog.urldata = [url]

    dialog._on_quote_toggled(None, '0')

    assert dialog.lst_urls[0][dialog.COL_QUOTE] is True
    assert dialog.urldata[0]['quoted'] is True


def test_save_urldata_keeps_only_a_builtins_enabled_state(monkeypatch, tmp_path):
    # Everything else about a built-in comes from the code on load -
    # saving its translated display_name froze it in that language
    # (#3621).
    model = _model(monkeypatch, tmp_path)
    for u in model.URLDATA:
        if u['id'] == 'virtaal-google':
            u['display_name'] = 'ﺝﻮﺠﻟ'
            u['enabled'] = False

    model.destroy()

    saved = weblookup.pan_app.load_config(model.urldata_file)
    assert saved['virtaal-google'] == {'id': 'virtaal-google', 'enabled': 'False'}


def test_every_builtin_id_is_in_the_reserved_namespace():
    assert all(u['id'].startswith(BUILTIN_PREFIX) for u in LookupModel.URLDATA)


def test_load_urldata_takes_a_builtins_name_and_url_from_the_code(monkeypatch, tmp_path):
    # A save made under another UI language (or before a URL change)
    # mustn't freeze either - only enabled is the user's.
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[virtaal-google]\nid = virtaal-google\ndisplay_name = ﺝﻮﺠﻟ\n'
        'url = http://old.example.com/?q=%(query)s\nquoted = False\nenabled = False\n',
        encoding='utf-8',
    )

    model = LookupModel('weblookup', controller=None)

    google = next(u for u in model.URLDATA if u['id'] == 'virtaal-google')
    default = next(u for u in LookupModel.URLDATA if u['id'] == 'virtaal-google')
    assert google == dict(default, enabled=False)


def test_load_urldata_migrates_a_beta3_bare_builtin_id(monkeypatch, tmp_path):
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[google]\nid = google\ndisplay_name = ﺝﻮﺠﻟ\n'
        'url = http://www.google.com/search?q=%(query)s\nquoted = True\nenabled = False\n',
        encoding='utf-8',
    )

    model = LookupModel('weblookup', controller=None)

    assert [u['id'] for u in model.URLDATA] == [u['id'] for u in LookupModel.URLDATA]
    google = next(u for u in model.URLDATA if u['id'] == 'virtaal-google')
    assert google['display_name'] == 'Google'
    assert google['enabled'] is False


def test_every_builtin_url_is_https():
    assert all(u['url'].startswith('https://') for u in LookupModel.URLDATA)


def test_load_urldata_migrates_a_beta3_http_url_to_the_current_https_one(monkeypatch, tmp_path):
    # beta3 shipped the built-ins over http.
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[bing]\nid = bing\ndisplay_name = Bing\n'
        'url = http://www.bing.com/search?q=%(query)s\nquoted = True\nenabled = True\n'
    )

    model = LookupModel('weblookup', controller=None)

    bing = [u for u in model.URLDATA if u['display_name'] == 'Bing']
    assert [(u['id'], u['url'], u['enabled']) for u in bing] == [
        ('virtaal-bing', 'https://www.bing.com/search?q=%(query)s', True)
    ]


def test_load_urldata_keeps_a_beta3_custom_entry_that_shared_a_builtins_id(monkeypatch, tmp_path):
    # A user's own "Google" with its own URL got id "google" in beta3 -
    # it's theirs, not the built-in.
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[google]\nid = google\ndisplay_name = Google\n'
        'url = https://www.google.co.za/search?q=%(query)s\nquoted = False\nenabled = True\n'
    )

    model = LookupModel('weblookup', controller=None)

    ids = [u['id'] for u in model.URLDATA]
    assert 'virtaal-google' in ids
    custom = next(u for u in model.URLDATA if u['id'] == 'google')
    assert custom['url'] == 'https://www.google.co.za/search?q=%(query)s'


def test_load_urldata_resolves_a_pre_id_save_by_its_url(monkeypatch, tmp_path):
    # Before ids, the section was the display_name - translated, if the
    # UI was. The URL still identifies the built-in.
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[ﺝﻮﺠﻟ]\ndisplay_name = ﺝﻮﺠﻟ\nurl = http://www.google.com/search?q=%(query)s\nquoted = True\n',
        encoding='utf-8',
    )

    model = LookupModel('weblookup', controller=None)

    assert [u['id'] for u in model.URLDATA] == [u['id'] for u in LookupModel.URLDATA]


def test_load_urldata_drops_a_builtin_no_longer_in_the_code(monkeypatch, tmp_path):
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text('[virtaal-gone]\nid = virtaal-gone\nenabled = True\n')

    model = LookupModel('weblookup', controller=None)

    assert 'virtaal-gone' not in [u['id'] for u in model.URLDATA]


def test_load_urldata_resolves_a_legacy_saves_id_by_display_name(monkeypatch, tmp_path):
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    (tmp_path / 'weblookup.ini').write_text(
        '[Google]\ndisplay_name = Google\nurl = http://www.google.com/search?q=%(query)s\nquoted = True\nenabled = True\n'
    )

    model = LookupModel('weblookup', controller=None)

    google = next(u for u in model.URLDATA if u['display_name'] == 'Google')
    assert google['id'] == 'virtaal-google'


def test_configure_saves_immediately_rather_than_waiting_for_destroy(monkeypatch, tmp_path):
    monkeypatch.setattr(weblookup.pan_app, 'get_config_dir', lambda: str(tmp_path))
    model = LookupModel('weblookup', controller=None)

    class _FakeConfigureDialog:
        def __init__(self, parent):
            self.urldata = None

        def run(self):
            # Simulates the user editing the list before closing the
            # dialog - a real dialog's urldata only reflects this once
            # run() returns, not before.
            self.urldata = [
                {
                    'display_name': 'Only',
                    'url': 'http://example.com/?q=%(query)s',
                    'quoted': False,
                    'enabled': True,
                },
            ]

    monkeypatch.setattr(
        weblookup, 'WebLookupConfigDialog', lambda parent: _FakeConfigureDialog(parent)
    )
    parent = type('_FakeParent', (), {'get_toplevel': lambda self: None})()

    model.configure(parent)

    reloaded = weblookup.pan_app.load_config(model.urldata_file)
    assert 'only' in reloaded


# Built-ins are locked to enable/disable


def _builtin():
    return dict(LookupModel.URLDATA[0])


def _custom():
    return {
        'id': 'mine',
        'display_name': 'Mine',
        'url': 'http://example.com',
        'quoted': False,
        'enabled': True,
    }


def test_quote_toggle_is_ignored_on_a_builtin():
    dialog = WebLookupConfigDialog(parent=None)
    dialog.urldata = [_builtin()]
    before = dialog.urldata[0]['quoted']

    dialog._on_quote_toggled(None, '0')

    assert dialog.urldata[0]['quoted'] is before


def test_remove_is_insensitive_for_a_builtin_and_sensitive_for_a_custom_entry():
    dialog = WebLookupConfigDialog(parent=None)
    dialog.urldata = [_builtin(), _custom()]
    selection = dialog.tvw_urls.get_selection()

    selection.select_path('0')
    builtin_sensitive = dialog.btn_url_remove.get_sensitive()
    selection.select_path('1')
    custom_sensitive = dialog.btn_url_remove.get_sensitive()

    assert (builtin_sensitive, custom_sensitive) == (False, True)


def test_remove_never_removes_a_builtin():
    # Removing one came back on the next start anyway - disabling is
    # how it's hidden.
    dialog = WebLookupConfigDialog(parent=None)
    dialog.urldata = [_builtin()]
    dialog.tvw_urls.get_selection().select_path('0')

    dialog._on_remove_clicked(None)

    assert len(dialog.urldata) == 1


def test_slugify_collapses_whitespace():
    assert weblookup._slugify(' My   Site ') == 'my_site'


@pytest.mark.parametrize(
    'name, taken, ok',
    [
        ('My Site', set(), True),
        ('Virtaal-Google', set(), False),
        ('bing ', {'bing'}, False),
        ('My  site', {'my_site'}, False),
        ('Google', {'virtaal-google'}, True),
    ],
)
def test_add_dialog_rejects_a_reserved_or_taken_name(monkeypatch, name, taken, ok):
    monkeypatch.setattr(GLib, 'idle_add', lambda func, *args: func(*args))
    dialog = WebLookupAddDialog(parent=None)
    seen = {}

    def _type_and_confirm():
        dialog.ent_url_name.set_text(name)
        dialog.ent_url.set_text('http://example.com/?q=%(query)s')
        seen['ok'] = dialog.btn_url_ok.get_sensitive()
        seen['error'] = dialog.lbl_url_name_error.get_visible()
        return Gtk.ResponseType.CANCEL

    monkeypatch.setattr(dialog.dialog, 'run', _type_and_confirm)

    dialog.run(taken)

    assert seen == {'ok': ok, 'error': not ok}


def test_config_dialog_passes_existing_ids_to_the_add_dialog():
    dialog = WebLookupConfigDialog(parent=None)
    dialog.urldata = [_builtin(), _custom()]
    received = []

    class _FakeAddDialog:
        def run(self, taken_ids=()):
            received.append(set(taken_ids))
            return None

    dialog.add_dialog = _FakeAddDialog()
    dialog._on_add_clicked(None)

    assert received == [{LookupModel.URLDATA[0]['id'], 'mine'}]


def test_remove_removes_a_custom_entry():
    dialog = WebLookupConfigDialog(parent=None)
    dialog.urldata = [_builtin(), _custom()]
    dialog.tvw_urls.get_selection().select_path('1')

    dialog._on_remove_clicked(None)

    assert [u['id'] for u in dialog.urldata] == [LookupModel.URLDATA[0]['id']]


def test_quote_cell_is_insensitive_only_on_a_builtin_row():
    dialog = WebLookupConfigDialog(parent=None)
    dialog.urldata = [_builtin(), _custom()]
    cell = Gtk.CellRendererToggle()
    model = dialog.lst_urls
    sensitive = []

    for row in model:
        dialog._lock_builtin_cell(None, cell, model, row.iter)
        sensitive.append(cell.get_sensitive())

    assert sensitive == [False, True]
