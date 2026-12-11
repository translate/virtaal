#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import sys
import types

from virtaal.common import pan_app
from virtaal.support import asset_manifest as am
from virtaal.support import dictionary_download_watcher
from virtaal.support.asset_manifest import entry_shas, installed_asset_key
from virtaal.support.dictionary_download_watcher import DictionaryDownloadWatcher


class _FakeLanguageModel:
    def __init__(self, code):
        self.code = code


class _FakeLangController:
    def __init__(self, target_lang=None):
        self.handlers = {}
        self.target_lang = _FakeLanguageModel(target_lang) if target_lang else None

    def connect(self, signal, handler):
        self.handlers[signal] = handler

    def emit_target_lang_changed(self, language):
        self.handlers['target-lang-changed'](self, language)

    def emit(self, signal, *args):
        self.emitted = getattr(self, 'emitted', []) + [(signal,) + args]


class _FakeMainController:
    def __init__(self, target_lang=None):
        self.lang_controller = _FakeLangController(target_lang)


class _FakeEnchant:
    def __init__(self, known_dicts=()):
        self.known_dicts = set(known_dicts)
        self.checked = []

    def dict_exists(self, language):
        self.checked.append(language)
        return language in self.known_dicts

    def list_languages(self):
        return list(self.known_dicts)


class _FakeDownloader:
    instances = []

    def __init__(self, language, on_done=None):
        self.language = language
        self.on_done = on_done
        self.started = False
        self.known_files_call = None
        _FakeDownloader.instances.append(self)

    def start(self):
        self.started = True

    def start_with_known_files(self, folder, files):
        self.known_files_call = (folder, files)


class _FakeAssetManifest:
    """entries: {(resource_type, locale): entry}. has_data defaults to
    whether entries is non-empty - pass it explicitly for the "manifest
    was genuinely fetched but has nothing for this locale" case, distinct
    from "never fetched at all" (empty entries, has_data left False).
    ensure_fresh() always calls on_done() immediately - the manifest's
    own refresh timing is tested separately in test_asset_manifest.py."""

    def __init__(self, entries=None, has_data=None):
        self.entries = entries or {}
        self._has_data = bool(self.entries) if has_data is None else has_data

    def ensure_fresh(self, on_done=None):
        (on_done or (lambda: None))()

    def get(self, resource_type, locale_code):
        return self.entries.get((resource_type, locale_code))

    def has_data(self):
        return self._has_data


def _make_watcher(
    known_dicts=(), target_lang=None, manifest_entries=None, manifest_has_data=None, lull_calls=None
):
    _FakeDownloader.instances = []
    lull_calls = lull_calls if lull_calls is not None else []
    main_controller = _FakeMainController(target_lang)
    watcher = DictionaryDownloadWatcher(
        main_controller,
        enchant_module=_FakeEnchant(known_dicts),
        downloader_factory=_FakeDownloader,
        asset_manifest=_FakeAssetManifest(manifest_entries, has_data=manifest_has_data),
        schedule_after_idle_lull=lambda callback: lull_calls.append(callback),
    )
    return main_controller, watcher


def _reset_installed_assets():
    pan_app.settings.installed_assets = {}


def test_does_not_connect_at_all_without_enchant():
    main_controller = _FakeMainController()
    DictionaryDownloadWatcher(main_controller, enchant_module=None)
    assert main_controller.lang_controller.handlers == {}


def test_does_not_connect_with_a_leftover_enchant_directory(monkeypatch):
    """#4313: a leftover "enchant" directory isn't pyenchant."""
    monkeypatch.setitem(sys.modules, 'enchant', types.ModuleType('enchant'))
    main_controller = _FakeMainController(target_lang='af')
    DictionaryDownloadWatcher(main_controller)
    assert main_controller.lang_controller.handlers == {}


def test_lazily_constructs_a_real_asset_manifest_when_none_is_injected():
    main_controller = _FakeMainController()
    watcher = DictionaryDownloadWatcher(
        main_controller,
        enchant_module=_FakeEnchant(known_dicts=set()),
        downloader_factory=_FakeDownloader,
    )
    assert watcher._asset_manifest is None
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    assert isinstance(watcher._asset_manifest, am.AssetManifest)


def test_skips_download_when_dictionary_already_exists():
    main_controller, _watcher = _make_watcher(known_dicts={'de_DE'})
    main_controller.lang_controller.emit_target_lang_changed('de_DE')
    assert _FakeDownloader.instances == []


def test_skips_download_when_a_country_variant_covers_a_bare_code():
    main_controller, _watcher = _make_watcher(known_dicts={'de_DE'})
    main_controller.lang_controller.emit_target_lang_changed('de')
    assert _FakeDownloader.instances == []


def test_falls_back_to_live_discovery_when_manifest_was_never_fetched():
    main_controller, _watcher = _make_watcher(known_dicts=set())
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    assert len(_FakeDownloader.instances) == 1
    assert _FakeDownloader.instances[0].language == 'af_ZA'
    assert _FakeDownloader.instances[0].started
    assert _FakeDownloader.instances[0].known_files_call is None


def test_does_nothing_when_a_fetched_manifest_confirms_no_entry_for_locale():
    # The manifest is comprehensive once fetched - a miss here is
    # authoritative, not "we don't know yet" - must not redo live
    # discovery every cold start for a locale with genuinely no
    # upstream dictionary.
    main_controller, _watcher = _make_watcher(known_dicts=set(), manifest_has_data=True)
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    assert _FakeDownloader.instances == []


def test_only_tries_each_language_once_per_run():
    main_controller, _watcher = _make_watcher(known_dicts=set())
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    assert len(_FakeDownloader.instances) == 1


def test_on_done_callback_does_not_raise():
    main_controller, _watcher = _make_watcher(known_dicts=set())
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    _FakeDownloader.instances[0].on_done(True)  # must not raise


def test_checks_the_already_current_language_at_construction():
    # target-lang-changed never fires for a language that's already
    # the saved default when LanguageController starts up - the
    # already-current value needs checking directly too.
    _watcher = _make_watcher(known_dicts=set(), target_lang='ca')[1]
    assert len(_FakeDownloader.instances) == 1
    assert _FakeDownloader.instances[0].language == 'ca'


def test_does_not_check_a_current_language_that_already_has_a_dictionary():
    _make_watcher(known_dicts={'ca'}, target_lang='ca')
    assert _FakeDownloader.instances == []


def test_no_current_language_is_not_an_error():
    _make_watcher(known_dicts=set(), target_lang=None)  # must not raise
    assert _FakeDownloader.instances == []


_AF_ZA_ENTRY = {
    'folder': 'af',
    'files': [
        {'name': 'af_ZA.aff', 'sha': 's1'},
        {'name': 'af_ZA.dic', 'sha': 's2'},
    ],
}


def test_downloads_via_known_files_after_a_lull_when_manifest_has_an_entry():
    _reset_installed_assets()
    lull_calls = []
    main_controller, _watcher = _make_watcher(
        known_dicts=set(),
        manifest_entries={('dictionary', 'af_ZA'): _AF_ZA_ENTRY},
        lull_calls=lull_calls,
    )
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')

    assert _FakeDownloader.instances == []  # not yet - waiting for the lull
    assert len(lull_calls) == 1
    lull_calls[0]()  # simulate the lull passing

    assert len(_FakeDownloader.instances) == 1
    downloader = _FakeDownloader.instances[0]
    assert downloader.known_files_call == ('af', ['af_ZA.aff', 'af_ZA.dic'])
    assert not downloader.started


def test_skips_download_when_installed_sha_already_matches_the_manifest(tmp_path, monkeypatch):
    _reset_installed_assets()
    monkeypatch.setattr(dictionary_download_watcher, 'dictionary_write_dir', lambda: str(tmp_path))
    (tmp_path / 'af_ZA.dic').write_text('')
    pan_app.settings.installed_assets[installed_asset_key('dictionary', 'af_ZA')] = entry_shas(
        _AF_ZA_ENTRY
    )
    lull_calls = []
    main_controller, _watcher = _make_watcher(
        known_dicts=set(),
        manifest_entries={('dictionary', 'af_ZA'): _AF_ZA_ENTRY},
        lull_calls=lull_calls,
    )
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    assert lull_calls == []


def test_downloads_again_when_an_older_download_kept_libreoffices_name(tmp_path, monkeypatch):
    # Before #4665 af_NA's dictionary was saved as af_ZA.aff/.dic, which
    # enchant never finds for af_NA; the recorded sha matched, so it was
    # never fetched again.
    _reset_installed_assets()
    monkeypatch.setattr(dictionary_download_watcher, 'dictionary_write_dir', lambda: str(tmp_path))
    (tmp_path / 'af_ZA.dic').write_text('')
    pan_app.settings.installed_assets[installed_asset_key('dictionary', 'af_NA')] = entry_shas(
        _AF_ZA_ENTRY
    )
    lull_calls = []
    main_controller, _watcher = _make_watcher(
        known_dicts=set(),
        manifest_entries={('dictionary', 'af_NA'): _AF_ZA_ENTRY},
        lull_calls=lull_calls,
    )
    main_controller.lang_controller.emit_target_lang_changed('af_NA')
    assert len(lull_calls) == 1


def test_asks_enchant_for_the_locales_tag():
    # Enchant ignores "@" names: ca@valencia's dictionary is ca_VALENCIA.
    main_controller, watcher = _make_watcher(known_dicts={'ca_VALENCIA'})
    main_controller.lang_controller.emit_target_lang_changed('ca@valencia')
    assert watcher._enchant.checked == ['ca_VALENCIA']
    assert _FakeDownloader.instances == []


def test_records_installed_sha_only_on_a_successful_known_download():
    _reset_installed_assets()
    lull_calls = []
    main_controller, _watcher = _make_watcher(
        known_dicts=set(),
        manifest_entries={('dictionary', 'af_ZA'): _AF_ZA_ENTRY},
        lull_calls=lull_calls,
    )
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    lull_calls[0]()
    key = installed_asset_key('dictionary', 'af_ZA')

    _FakeDownloader.instances[0].on_done(False)
    assert key not in pan_app.settings.installed_assets

    _FakeDownloader.instances[0].on_done(True)
    assert pan_app.settings.installed_assets[key] == entry_shas(_AF_ZA_ENTRY)


def test_a_downloaded_dictionary_is_announced_and_the_checks_forget_its_absence(monkeypatch):
    # #4585: the download wasn't used until a restart.
    from translate.filters import spelling

    _reset_installed_assets()
    monkeypatch.setattr(
        spelling, 'checkers', {'af': None, 'af_ZA': None, 'de': 'kept'}, raising=False
    )
    lull_calls = []
    main_controller, _watcher = _make_watcher(
        known_dicts=set(),
        manifest_entries={('dictionary', 'af_ZA'): _AF_ZA_ENTRY},
        lull_calls=lull_calls,
    )
    main_controller.lang_controller.emit_target_lang_changed('af_ZA')
    lull_calls[0]()

    _FakeDownloader.instances[0].on_done(False)
    assert getattr(main_controller.lang_controller, 'emitted', []) == []

    _FakeDownloader.instances[0].on_done(True)
    assert main_controller.lang_controller.emitted == [('dictionary-installed', 'af_ZA')]
    assert spelling.checkers == {'de': 'kept'}


def test_the_checks_forget_a_variants_absence(monkeypatch):
    from translate.filters import spelling

    _reset_installed_assets()
    monkeypatch.setattr(spelling, 'checkers', {'pt-BR': None, 'de': 'kept'}, raising=False)
    lull_calls = []
    main_controller, _watcher = _make_watcher(
        known_dicts=set(), manifest_entries={}, lull_calls=lull_calls
    )
    main_controller.lang_controller.emit_target_lang_changed('pt_BR')
    _FakeDownloader.instances[0].on_done(True)

    assert spelling.checkers == {'de': 'kept'}
