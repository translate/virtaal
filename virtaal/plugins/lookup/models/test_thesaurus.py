#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import pytest
from gi.repository import Gtk

from virtaal.plugins.lookup.models import thesaurus as thesaurus_module
from virtaal.plugins.lookup.models.thesaurus import _WORD_ANNOTATION_RE, LookupModel
from virtaal.support import mythes

SAMPLE_DAT = ('UTF-8\nabaja|1\n-|abaja|sukmana|płaszcz\n').encode()


class _FakeUndoController:
    def __init__(self):
        self.calls = []

    def record_start(self):
        self.calls.append('start')

    def record_stop(self):
        self.calls.append('stop')


class _FakeLanguage:
    def __init__(self, code):
        self.code = code


class _FakeLangController:
    """Real signal dispatch (not a mock) - source/target-lang-changed
    also fires on opening a file, not just an explicit language-picker
    change, and the plugin's whole point is reacting to either."""

    def __init__(self, source_lang=None, target_lang=None):
        self.source_lang = _FakeLanguage(source_lang) if source_lang else None
        self.target_lang = _FakeLanguage(target_lang) if target_lang else None
        self._handlers = {}

    def connect(self, signal, handler):
        self._handlers.setdefault(signal, []).append(handler)
        return (signal, handler)

    def disconnect(self, handler_id):
        signal, handler = handler_id
        self._handlers[signal].remove(handler)

    def emit(self, signal, code):
        for handler in self._handlers.get(signal, []):
            handler(self, code)


class _FakeMainController:
    def __init__(self, source_lang=None, target_lang=None):
        self.undo_controller = _FakeUndoController()
        self.lang_controller = _FakeLangController(source_lang, target_lang)


class _FakeController:
    def __init__(self, source_lang=None, target_lang=None):
        self.main_controller = _FakeMainController(source_lang, target_lang)


class _FakeThread:
    def __init__(self, target=None, args=(), daemon=None):
        self.target = target
        self.args = args
        self.started = False

    def start(self):
        self.started = True


class _FakeAssetManifest:
    """entries: {locale: entry}. has_data defaults to whether entries
    is non-empty - pass it explicitly for the "manifest was genuinely
    fetched but has nothing for this locale" case, distinct from
    "never fetched at all". ensure_fresh() always calls on_done()
    immediately, so the fallback-to-live-check path (the default, with
    no entries) behaves exactly like every pre-manifest test here
    already expects."""

    def __init__(self, entries=None, has_data=None):
        self.entries = entries or {}
        self._has_data = bool(self.entries) if has_data is None else has_data

    def ensure_fresh(self, on_done=None):
        (on_done or (lambda: None))()

    def get(self, resource_type, locale_code):
        assert resource_type == 'thesaurus'
        return self.entries.get(locale_code)

    def has_data(self):
        return self._has_data


class _FakeDownloader:
    """Records start_with_known_files() calls instead of doing real
    network I/O - the async counterpart to _FakeThread above, for the
    one piece (the actual file fetch) that no longer runs in a plain
    thread. Real chain behaviour (fetching, writing, filtering to
    .dat) is tested on its own in test_thesaurus_downloader.py."""

    instances = []

    def __init__(self, locale_code, on_done=None, target_dir=None):
        self.locale_code = locale_code
        self.on_done = on_done
        self.target_dir = target_dir
        self.known_files_call = None
        _FakeDownloader.instances.append(self)

    def start_with_known_files(self, folder, files):
        self.known_files_call = (folder, files)


def _make_model(
    source_lang=None,
    target_lang=None,
    manifest_entries=None,
    manifest_has_data=None,
    lull_calls=None,
    downloader_factory=None,
):
    lull_calls = lull_calls if lull_calls is not None else []
    _FakeDownloader.instances = []
    return LookupModel(
        'thesaurus',
        _FakeController(source_lang, target_lang),
        asset_manifest=_FakeAssetManifest(manifest_entries, has_data=manifest_has_data),
        schedule_after_idle_lull=lambda callback: lull_calls.append(callback),
        downloader_factory=downloader_factory or _FakeDownloader,
    )


def _write_dat(cache_dir, locale_code, content):
    folder = cache_dir / locale_code
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'th_sample.dat').write_bytes(content)


def _patch_threads(monkeypatch):
    threads = []
    monkeypatch.setattr(
        thesaurus_module.threading,
        'Thread',
        lambda **kwargs: threads.append(_FakeThread(**kwargs)) or threads[-1],
    )
    return threads


def test_create_menu_items_offers_a_download_when_nothing_is_cached(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    model = _make_model()

    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)

    assert len(items) == 1
    assert 'Download' in items[0].get_label()


def test_create_menu_items_starts_a_background_parse_when_a_dat_is_cached_but_not_yet_parsed(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    _write_dat(tmp_path, 'pl_PL', SAMPLE_DAT)
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)

    assert len(items) == 1
    assert 'Loading' in items[0].get_label()
    assert not items[0].get_sensitive()
    assert len(threads) == 1
    assert threads[0].started
    assert threads[0].target == model._parse
    assert 'pl_PL' in model._parsing


def test_create_menu_items_shows_loading_without_starting_a_second_parse(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    _write_dat(tmp_path, 'pl_PL', SAMPLE_DAT)
    threads = _patch_threads(monkeypatch)
    model = _make_model()
    model._parsing.add('pl_PL')

    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)

    assert len(items) == 1
    assert 'Loading' in items[0].get_label()
    assert threads == []


def test_on_parsed_caches_the_result_and_clears_the_parsing_flag():
    model = _make_model()
    model._parsing.add('pl_PL')
    thesaurus = mythes.parse_thesaurus(SAMPLE_DAT)

    model._on_parsed('pl_PL', thesaurus)

    assert model._thesauruses['pl_PL'] is thesaurus
    assert 'pl_PL' not in model._parsing


def test_on_parse_failed_stops_retrying_the_same_cached_dat():
    model = _make_model()
    model._parsing.add('pl_PL')

    model._on_parse_failed('pl_PL')

    assert 'pl_PL' not in model._parsing
    assert 'pl_PL' in model._parse_failed


def test_create_menu_items_does_not_reparse_a_locale_that_already_failed(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    _write_dat(tmp_path, 'pl_PL', SAMPLE_DAT)
    threads = _patch_threads(monkeypatch)
    model = _make_model()
    model._parse_failed.add('pl_PL')

    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)

    assert threads == []
    assert len(items) == 1
    assert 'Download' in items[0].get_label()


def test_start_check_clears_a_previous_parse_failure(monkeypatch):
    threads = _patch_threads(monkeypatch)
    model = _make_model()
    model._parse_failed.add('pl_PL')

    model._start_check('pl_PL')

    assert 'pl_PL' not in model._parse_failed
    assert len(threads) == 1


def test_create_menu_items_offers_synonyms_once_a_thesaurus_is_parsed():
    model = _make_model()
    model._thesauruses['pl_PL'] = mythes.parse_thesaurus(SAMPLE_DAT)

    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)

    assert len(items) == 1
    labels = [i.get_label() for i in items[0].get_submenu().get_children()]
    assert labels == ['abaja', 'sukmana', 'płaszcz']


def test_word_annotation_re_strips_a_space_preceded_qualifier():
    assert _WORD_ANNOTATION_RE.sub('', 'bantam (similar term)') == 'bantam'


def test_word_annotation_re_leaves_a_glued_word_form_variant_alone():
    # French/German both glue an optional word-form variant directly
    # onto the base word with no space ("plier(se)" for "se plier",
    # "Dieberei(en)" for the plural) - structurally different from a
    # detachable qualifier, and not something this should touch.
    assert _WORD_ANNOTATION_RE.sub('', 'plier(se)') == 'plier(se)'
    assert _WORD_ANNOTATION_RE.sub('', 'Dieberei(en)') == 'Dieberei(en)'


def test_create_menu_items_inserts_the_bare_word_without_its_mythes_annotation():
    dat = b'UTF-8\nsmall|1\n-|little|bantam (similar term)\n'
    model = _make_model()
    model._thesauruses['pl_PL'] = mythes.parse_thesaurus(dat)
    calls = []
    model.controller = _FakeController()
    model._replace_selection = lambda textbox, word: calls.append(word)

    items = model.create_menu_items('small', 'source', 'pl_PL', 'en', None)

    annotated_item = next(
        i for i in items[0].get_submenu().get_children() if i.get_label() == 'bantam (similar term)'
    )
    annotated_item.activate()

    assert calls == ['bantam']


def test_create_menu_items_returns_nothing_for_an_unknown_word():
    model = _make_model()
    model._thesauruses['pl_PL'] = mythes.parse_thesaurus(SAMPLE_DAT)

    assert model.create_menu_items('notaword', 'source', 'pl_PL', 'en', None) == []


def test_create_menu_items_looks_up_a_several_word_selection_as_a_whole():
    dat = b'UTF-8\nbig|1\n-|large\nice cream|1\n-|gelato\n'
    model = _make_model()
    model._thesauruses['pl_PL'] = mythes.parse_thesaurus(dat)

    assert model.create_menu_items('big house', 'source', 'pl_PL', 'en', None) == []
    items = model.create_menu_items(' ice  cream ', 'source', 'pl_PL', 'en', None)
    labels = [i.get_label() for i in items[0].get_submenu().get_children()]
    assert labels == ['gelato']


def test_create_menu_items_returns_nothing_for_an_empty_selection(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    model = _make_model()

    assert model.create_menu_items('   ', 'source', 'pl_PL', 'en', None) == []


def test_create_menu_items_uses_the_target_language_for_a_target_selection():
    model = _make_model()
    model._thesauruses['en'] = mythes.parse_thesaurus(SAMPLE_DAT)

    items = model.create_menu_items('abaja', 'target', 'pl_PL', 'en', None)

    assert len(items) == 1
    assert items[0].get_label() == 'Synonyms'


class _Textbox:
    def __init__(self, buffer, role='target'):
        self.buffer = buffer
        self.role = role
        self.emitted = []

    def emit(self, signal, *args):
        self.emitted.append(signal)


def test_replace_selection_swaps_the_selected_text_and_records_undo():
    buf = Gtk.TextBuffer()
    buf.set_text('a płaszcz b')
    start = buf.get_iter_at_offset(2)
    end = buf.get_iter_at_offset(9)
    buf.select_range(start, end)
    textbox = _Textbox(buf)

    model = _make_model()
    model._replace_selection(textbox, 'sukmana')

    assert buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False) == 'a sukmana b'
    assert model.controller.main_controller.undo_controller.calls == ['start', 'stop']
    assert textbox.emitted == ['changed']


def test_replace_selection_keeps_the_spaces_around_the_selected_word():
    buf = Gtk.TextBuffer()
    buf.set_text('a big house')
    buf.select_range(buf.get_iter_at_offset(1), buf.get_iter_at_offset(6))
    textbox = _Textbox(buf)

    model = _make_model()
    model._replace_selection(textbox, 'large')

    assert buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False) == 'a large house'


def test_replace_selection_leaves_source_text_untouched():
    buf = Gtk.TextBuffer()
    buf.set_text('a płaszcz b')
    start = buf.get_iter_at_offset(2)
    end = buf.get_iter_at_offset(9)
    buf.select_range(start, end)
    textbox = _Textbox(buf, role='source')

    model = _make_model()
    model._replace_selection(textbox, 'sukmana')

    assert buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False) == 'a płaszcz b'
    assert model.controller.main_controller.undo_controller.calls == []
    assert textbox.emitted == []


def test_on_download_does_not_start_a_second_thread_while_one_is_in_flight(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model._on_download(None, 'pl_PL')
    model._on_download(None, 'pl_PL')

    assert len(threads) == 1
    assert threads[0].started


def test_on_download_finished_starts_parsing_the_dat_it_just_fetched(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    _write_dat(tmp_path, 'pl_PL', SAMPLE_DAT)
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model._on_download_finished('pl_PL', True)

    assert len(threads) == 1
    assert threads[0].target == model._parse
    assert threads[0].args == ('pl_PL', str(tmp_path / 'pl_PL' / 'th_sample.dat'))


def test_on_download_finished_does_not_parse_after_a_failed_download(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model._on_download_finished('pl_PL', False)

    assert threads == []


def test_init_auto_downloads_for_the_current_source_and_target_languages(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)

    _make_model(source_lang='pl_PL', target_lang='en')

    assert len(threads) == 2
    assert {t.args[0] for t in threads} == {'pl_PL', 'en'}
    assert all(t.started for t in threads)


def test_init_parses_instead_of_downloading_when_already_cached(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    _write_dat(tmp_path, 'pl_PL', SAMPLE_DAT)
    threads = _patch_threads(monkeypatch)

    model = _make_model(source_lang='pl_PL', target_lang='en')

    assert len(threads) == 2
    check_threads = [t for t in threads if t.target == model._check]
    parse_threads = [t for t in threads if t.target == model._parse]
    assert [t.args[0] for t in check_threads] == ['en']
    assert [t.args[0] for t in parse_threads] == ['pl_PL']


def test_lang_changed_signal_triggers_an_auto_download(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model()
    assert threads == []

    model.controller.main_controller.lang_controller.emit('target-lang-changed', 'de_DE')

    assert len(threads) == 1
    assert threads[0].args[0] == 'de_DE'


def test_maybe_auto_download_does_not_retry_the_same_locale_twice(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model._maybe_auto_download('de_DE')
    model._maybe_auto_download('de_DE')

    assert len(threads) == 1


def test_maybe_auto_download_normalises_hyphenated_locale_codes(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model._maybe_auto_download('de-DE')

    assert len(threads) == 1
    assert threads[0].args[0] == 'de_DE'


# Manifest-aware auto-download - a cached manifest turns the
# availability check into an instant local lookup, no thread at all.

_PL_PL_ENTRY = {'folder': 'pl', 'files': [{'name': 'th_pl_PL.dat', 'sha': 's1'}]}


def test_downloads_after_a_lull_when_the_manifest_has_an_entry(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    lull_calls = []
    model = _make_model(manifest_entries={'pl_PL': _PL_PL_ENTRY}, lull_calls=lull_calls)

    model._maybe_auto_download('pl_PL')

    assert 'pl_PL' not in model._checking  # no live check needed
    assert threads == []  # not yet - waiting for the lull
    assert _FakeDownloader.instances == []
    assert len(lull_calls) == 1
    lull_calls[0]()  # simulate the lull passing

    assert 'pl_PL' in model._downloading
    assert threads == []  # the download itself no longer needs its own thread
    assert len(_FakeDownloader.instances) == 1
    downloader = _FakeDownloader.instances[0]
    assert downloader.locale_code == 'pl_PL'
    assert downloader.known_files_call == ('pl', ['th_pl_PL.dat'])


def test_marks_unavailable_directly_when_a_fetched_manifest_confirms_no_entry(
    monkeypatch, tmp_path
):
    # The manifest is comprehensive once fetched - a miss here is
    # authoritative, not "we don't know yet" - must not redo a live
    # check every cold start for a locale with genuinely no thesaurus.
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model(manifest_has_data=True)

    model._maybe_auto_download('af_ZA')

    assert 'af_ZA' in model._unavailable
    assert threads == []


def test_falls_back_to_a_live_check_when_the_manifest_was_never_fetched(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model()  # default: empty entries, has_data() False

    model._maybe_auto_download('pl_PL')

    assert 'pl_PL' in model._checking
    assert len(threads) == 1
    assert threads[0].target == model._check


def test_lazily_constructs_a_real_asset_manifest_when_none_is_injected(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    model = LookupModel('thesaurus', _FakeController())

    assert model._asset_manifest is None
    assert isinstance(model._get_asset_manifest(), thesaurus_module.AssetManifest)


# A manual "Download" click (_on_download, still live-discovery only)
# and the manifest path can both resolve for the same locale during
# the manifest's own idle-lull-gated refresh window - whichever wins
# first must not be redundantly clobbered/duplicated by the other.


def test_on_available_does_not_start_a_second_download_once_the_manifest_already_started_one(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    model = _make_model()
    model._start_download('pl_PL', 'pl', ['th_pl_PL.dat'])  # the manifest path won already
    model._checking.add('pl_PL')  # a live check was also in flight

    model._on_available('pl_PL', 'pl', ['th_pl_PL.dat'])  # the live check's own result arrives late

    assert len(_FakeDownloader.instances) == 1  # no second downloader
    assert 'pl_PL' not in model._checking


def test_on_unavailable_does_not_override_a_download_the_manifest_already_started(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    model = _make_model()
    model._start_download('pl_PL', 'pl', ['th_pl_PL.dat'])
    model._checking.add('pl_PL')

    model._on_unavailable('pl_PL')  # the live check's own result arrives late, disagreeing

    assert 'pl_PL' not in model._unavailable
    assert 'pl_PL' not in model._checking


# Checking availability before ever downloading (a light tree + xcu
# fetch, not the .dat file itself) - a locale confirmed to have no
# thesaurus in the repo at all should never offer a "Download" button
# that would only ever fail.


def _patch_idle_add_to_run_immediately(monkeypatch):
    monkeypatch.setattr(thesaurus_module.GLib, 'idle_add', lambda func, *args: func(*args))


def test_check_marks_a_locale_unavailable_when_nothing_is_found(monkeypatch):
    monkeypatch.setattr(thesaurus_module, 'fetch_dictionary_tree', lambda: {})
    monkeypatch.setattr(thesaurus_module, 'list_dictionary_folders', lambda tree: {})
    monkeypatch.setattr(thesaurus_module, 'find_dictionary', lambda *a, **k: None)
    _patch_idle_add_to_run_immediately(monkeypatch)
    model = _make_model()
    model._checking.add('af_ZA')

    model._check('af_ZA')

    assert 'af_ZA' not in model._checking
    assert 'af_ZA' in model._unavailable


def test_check_starts_a_download_when_a_thesaurus_is_found(monkeypatch):
    monkeypatch.setattr(thesaurus_module, 'fetch_dictionary_tree', lambda: {})
    monkeypatch.setattr(thesaurus_module, 'list_dictionary_folders', lambda tree: {})
    monkeypatch.setattr(
        thesaurus_module, 'find_dictionary', lambda *a, **k: ('pl', ['th_pl_PL.dat'])
    )
    _patch_idle_add_to_run_immediately(monkeypatch)
    model = _make_model()
    model._checking.add('pl_PL')

    model._check('pl_PL')

    assert 'pl_PL' not in model._checking
    assert 'pl_PL' in model._downloading
    assert len(_FakeDownloader.instances) == 1
    downloader = _FakeDownloader.instances[0]
    assert downloader.locale_code == 'pl_PL'
    assert downloader.known_files_call == ('pl', ['th_pl_PL.dat'])


def test_create_menu_items_returns_nothing_for_an_unavailable_locale():
    model = _make_model()
    model._unavailable.add('af_ZA')

    assert model.create_menu_items('word', 'source', 'af_ZA', 'en', None) == []


def test_create_menu_items_shows_a_checking_status():
    model = _make_model()
    model._checking.add('pl_PL')

    items = model.create_menu_items('word', 'source', 'pl_PL', 'en', None)

    assert len(items) == 1
    assert 'Checking' in items[0].get_label()
    assert not items[0].get_sensitive()


def test_create_menu_items_shows_the_language_name_while_downloading():
    model = _make_model()
    model._downloading.add('pl_PL')

    items = model.create_menu_items('word', 'source', 'pl_PL', 'en', None)

    assert len(items) == 1
    assert items[0].get_label() == 'Downloading Polish thesaurus…'
    assert not items[0].get_sensitive()


# _maybe_start_parse() does real filesystem I/O (get_config_dir()'s own
# os.makedirs() plus a directory listing) - none of unavailable/
# checking/downloading can have anything on disk worth parsing yet, so
# create_menu_items() must never reach it for those, on every single
# right-click, for every locale without a cached thesaurus.


def _fail_if_called(monkeypatch):
    def boom(locale_code):
        raise AssertionError('_cached_dat_path() must not be called here')

    monkeypatch.setattr(thesaurus_module, '_cached_dat_path', boom)


def test_create_menu_items_skips_the_filesystem_check_for_an_unavailable_locale(monkeypatch):
    _fail_if_called(monkeypatch)
    model = _make_model()
    model._unavailable.add('af_ZA')

    model.create_menu_items('word', 'source', 'af_ZA', 'en', None)  # must not raise


def test_create_menu_items_skips_the_filesystem_check_while_checking(monkeypatch):
    _fail_if_called(monkeypatch)
    model = _make_model()
    model._checking.add('pl_PL')

    model.create_menu_items('word', 'source', 'pl_PL', 'en', None)  # must not raise


def test_create_menu_items_skips_the_filesystem_check_while_downloading(monkeypatch):
    _fail_if_called(monkeypatch)
    model = _make_model()
    model._downloading.add('pl_PL')

    model.create_menu_items('word', 'source', 'pl_PL', 'en', None)  # must not raise


def test_create_menu_items_download_button_names_the_language():
    model = _make_model()

    items = model.create_menu_items('word', 'source', 'af_ZA', 'en', None)

    assert len(items) == 1
    assert items[0].get_label() == 'Download Afrikaans thesaurus…'
    assert items[0].get_sensitive()


def test_on_download_starts_a_check_not_a_direct_download(monkeypatch):
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model._on_download(None, 'pl_PL')

    assert 'pl_PL' in model._checking
    assert threads[0].target == model._check


def test_create_menu_items_offers_a_download_when_the_cache_has_no_dat(monkeypatch, tmp_path):
    # A download that failed part-way can leave the folder without one.
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    (tmp_path / 'pl_PL').mkdir()
    (tmp_path / 'pl_PL' / 'README_th_pl_PL.txt').write_text('')
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)

    assert threads == []
    assert 'Download' in items[0].get_label()


def test_synonyms_are_grouped_under_their_part_of_speech():
    model = _make_model()
    model._thesauruses['pl_PL'] = mythes.parse_thesaurus(
        'UTF-8\nabaja|1\n(noun)|sukmana|płaszcz\n'.encode()
    )

    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)

    children = items[0].get_submenu().get_children()
    assert [i.get_label() for i in children] == ['(noun)', 'sukmana', 'płaszcz']
    assert not children[0].get_sensitive()
    assert children[1].get_sensitive()


def test_replace_selection_does_nothing_without_a_selection():
    buf = Gtk.TextBuffer()
    buf.set_text('a płaszcz b')
    textbox = _Textbox(buf)

    model = _make_model()
    model._replace_selection(textbox, 'sukmana')

    assert buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False) == 'a płaszcz b'
    assert model.controller.main_controller.undo_controller.calls == []
    assert textbox.emitted == []


def test_on_download_finished_does_not_start_a_second_parse(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    _write_dat(tmp_path, 'pl_PL', SAMPLE_DAT)
    threads = _patch_threads(monkeypatch)
    model = _make_model()
    model._parsing.add('pl_PL')

    model._on_download_finished('pl_PL', True)

    assert threads == []
    assert 'pl_PL' in model._parsing


def test_check_that_cannot_reach_the_server_can_be_retried(monkeypatch):
    def offline():
        raise OSError('Network is unreachable')

    monkeypatch.setattr(thesaurus_module, 'fetch_dictionary_tree', offline)
    _patch_idle_add_to_run_immediately(monkeypatch)
    model = _make_model()
    model._checking.add('af_ZA')

    model._check('af_ZA')

    assert 'af_ZA' not in model._checking
    assert 'af_ZA' not in model._unavailable
    assert (
        'Download' in model.create_menu_items('word', 'source', 'af_ZA', 'en', None)[0].get_label()
    )


def test_parse_loads_a_cached_dat(monkeypatch, tmp_path):
    _write_dat(tmp_path, 'pl_PL', SAMPLE_DAT)
    _patch_idle_add_to_run_immediately(monkeypatch)
    model = _make_model()
    model._parsing.add('pl_PL')

    model._parse('pl_PL', str(tmp_path / 'pl_PL' / 'th_sample.dat'))

    assert 'pl_PL' not in model._parsing
    items = model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)
    assert [i.get_label() for i in items[0].get_submenu().get_children()] == [
        'abaja',
        'sukmana',
        'płaszcz',
    ]


def test_parse_of_a_corrupt_dat_is_not_retried(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    _write_dat(tmp_path, 'pl_PL', b'\xff\xfe\x00not a thesaurus')
    _patch_idle_add_to_run_immediately(monkeypatch)
    threads = _patch_threads(monkeypatch)
    model = _make_model()
    model._parsing.add('pl_PL')

    model._parse('pl_PL', str(tmp_path / 'pl_PL' / 'th_sample.dat'))

    assert 'pl_PL' not in model._parsing
    assert 'pl_PL' in model._parse_failed
    model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None)
    assert threads == []


def test_a_destroyed_model_no_longer_downloads_for_a_new_language(monkeypatch, tmp_path):
    # Disabling the thesaurus in Select Look-up Services destroys it.
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model.destroy()
    model.controller.main_controller.lang_controller.emit('target-lang-changed', 'pl_PL')

    assert threads == []
    assert 'pl_PL' not in model._auto_tried


# A file can declare any language code - only ones safe as a folder
# name ever reach the cache.

HOSTILE_CODES = ['../x', '/abs', 'a/b', '..']


@pytest.mark.parametrize('code', HOSTILE_CODES)
def test_maybe_auto_download_skips_a_code_that_is_not_a_folder_name(monkeypatch, tmp_path, code):
    monkeypatch.setattr(
        thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path / 'thesaurus')
    )
    threads = _patch_threads(monkeypatch)
    lull_calls = []
    model = _make_model(manifest_entries={code: _PL_PL_ENTRY}, lull_calls=lull_calls)

    model._maybe_auto_download(code)

    assert lull_calls == []
    assert threads == []
    assert _FakeDownloader.instances == []


@pytest.mark.parametrize('code', HOSTILE_CODES)
def test_start_check_skips_a_code_that_is_not_a_folder_name(monkeypatch, code):
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    model._start_check(code)

    assert threads == []


@pytest.mark.parametrize('code', HOSTILE_CODES)
def test_start_download_skips_a_code_that_is_not_a_folder_name(monkeypatch, tmp_path, code):
    monkeypatch.setattr(
        thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path / 'thesaurus')
    )
    model = _make_model()

    model._start_download(code, 'pl', ['th_pl_PL.dat'])

    assert _FakeDownloader.instances == []


def test_create_menu_items_ignores_a_cached_dat_outside_the_cache(monkeypatch, tmp_path):
    monkeypatch.setattr(
        thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path / 'thesaurus')
    )
    _write_dat(tmp_path, 'x', SAMPLE_DAT)
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    assert model.create_menu_items('abaja', 'source', '../x', 'en', None) == []
    assert threads == []


def test_start_download_targets_the_locales_own_folder(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    model = _make_model()

    model._start_download('sr@latin', 'sr', ['th_sr.dat'])

    assert _FakeDownloader.instances[0].target_dir == str(tmp_path / 'sr@latin')


def test_start_download_uses_a_safe_folder_name_for_a_windows_device_name(monkeypatch, tmp_path):
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(tmp_path))
    model = _make_model()

    model._start_download('con', 'con', ['th_con.dat'])

    assert _FakeDownloader.instances[0].target_dir == str(tmp_path / 'con_')


def test_create_menu_items_offers_nothing_for_a_folder_linked_outside_the_cache(
    monkeypatch, tmp_path
):
    cache = tmp_path / 'thesaurus'
    cache.mkdir()
    _write_dat(tmp_path, 'outside', SAMPLE_DAT)
    try:
        (cache / 'pl_PL').symlink_to(tmp_path / 'outside')
    except OSError:
        pytest.skip('no symlink permission')
    monkeypatch.setattr(thesaurus_module, 'thesaurus_cache_dir', lambda: str(cache))
    threads = _patch_threads(monkeypatch)
    model = _make_model()

    assert model.create_menu_items('abaja', 'source', 'pl_PL', 'en', None) == []
    assert threads == []
