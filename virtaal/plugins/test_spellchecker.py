#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Tests for the spellchecker plugin.

These mostly avoid instantiating virtaal.plugins.spellchecker.Plugin
itself, since __init__ needs a full MainController/GTK unit view - out of
reach for a plain unit test. What's covered instead: the plugin's
dependency-free helper logic, and a regression check for the fix landed in
commit 7663e3e9 (the plugin silently failing to load because pyenchant was
never installed, not because of any GTK2/GTK3 incompatibility). The one
exception is the frozen-build check below, which is guaranteed to raise
before __init__ ever touches main_controller.

The rest of the methods (_disable_checking, _activate_checker,
_on_populate_popup, _connect_to_textboxes/destroy) don't touch
main_controller at all - built directly via Plugin.__new__(Plugin) with
just the instance state each one reads, same as the tests above.
"""

from types import SimpleNamespace

import pytest
from gi.repository import Gdk, GLib, Gtk

from virtaal.common import SignalTracker
from virtaal.common.platform import platform
from virtaal.controllers.baseplugin import PluginUnsupported
from virtaal.plugins import spellchecker
from virtaal.plugins.spellchecker import Plugin


class _FakeEnchant:
    """Records what language code it was actually asked about, without
    needing real enchant/dictionaries installed."""

    def __init__(self, known_dicts):
        self.known_dicts = known_dicts
        self.checked = []

    def dict_exists(self, language):
        self.checked.append(language)
        return language in self.known_dicts

    def Dict(self, language):
        if language not in self.known_dicts:
            raise LookupError(language)
        return 'dictionary:' + language


class _FakeChunked:
    """Stands in for ChunkedChecker."""

    def __init__(self, text_view, dictionary):
        self.text_view = text_view
        self.dictionary = dictionary
        self.stopped = None

    def set_dictionary(self, dictionary):
        self.dictionary = dictionary

    def stop(self, clear=False):
        self.stopped = 'cleared' if clear else 'kept'


def _text_view(text='', **attrs):
    """A stand-in text view holding text in a real buffer."""
    buffer = Gtk.TextBuffer()
    buffer.set_text(text)
    attrs.setdefault('get_mapped', lambda: True)
    return SimpleNamespace(get_buffer=lambda: buffer, **attrs)


def _hidden_text_view():
    """A text view not shown yet, that records its 'map' handlers."""
    handlers = {}
    text_view = _text_view(get_mapped=lambda: False, handlers=handlers)
    text_view.connect = lambda name, func: handlers.setdefault(name, func) and 1
    text_view.disconnect = lambda handler_id: handlers.clear()
    return text_view


class _FakeChecker:
    """Stands in for a real gtkspell.Checker instance."""

    def __init__(self):
        self.language = None
        self.rechecked = False
        self.attached_to = None
        self.detached = False

    def attach(self, text_view):
        self.attached_to = text_view

    def detach(self):
        self.detached = True

    def set_language(self, language):
        self.language = language

    def recheck_all(self):
        self.rechecked = True


def _fake_gtkspell(existing=None, get_from_text_view_raises=None):
    """A stand-in for the `gtkspell` module: `.Checker` needs to work
    both as a callable constructor and as the type
    `.Checker.get_from_text_view(...)` is a static method on."""
    created = []

    class _Checker(_FakeChecker):
        def __init__(self):
            super().__init__()
            created.append(self)

    def get_from_text_view(text_view):
        if get_from_text_view_raises:
            raise get_from_text_view_raises
        return existing

    _Checker.get_from_text_view = staticmethod(get_from_text_view)
    return SimpleNamespace(Checker=_Checker), created


@pytest.mark.parametrize(
    "language,expected", [("pt", "pt_PT"), ("de", "de_DE"), ("ca", "ca_ES"), ("sr", "sr_RS")]
)
def test_on_unit_lang_changed_maps_to_country_variant(language, expected):
    """Regression: a `==` vs `=` typo made these branches no-ops, so 'pt'
    and 'de' were probed against enchant as themselves instead of the
    country variant, the same treatment 'en' already got correctly."""
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts={expected})
    plugin._seen_languages = {}
    plugin._enchant_languages = []

    Plugin._on_unit_lang_changed(
        plugin, unit_view=None, text_view=SimpleNamespace(), language=language
    )

    assert plugin.enchant.checked == [expected]


def test_on_unit_lang_changed_falls_back_to_any_region_without_the_default_one():
    # es tries es_ES first (#4675), but a system with only es_MX still gets it.
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts=set())
    plugin._seen_languages = {}
    plugin._enchant_languages = ['es_MX']
    text_view = SimpleNamespace()

    with pytest.MonkeyPatch.context() as mp:
        calls = []
        mp.setattr(GLib, 'idle_add', lambda *a, **k: calls.append((a, k)))
        Plugin._on_unit_lang_changed(plugin, unit_view=None, text_view=text_view, language='es')

    assert plugin.enchant.checked == ['es_ES', 'es']
    assert calls == [((plugin._run_activation, text_view), {'priority': GLib.PRIORITY_LOW})]
    assert text_view.spell_pending == 'es_MX'


def test_on_unit_lang_changed_does_nothing_once_gtkspell_is_gone():
    # _activate_checker() sets gtkspell to None on an unexpected error -
    # every later call for this text view must stay a no-op from then on.
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = None

    Plugin._on_unit_lang_changed(
        plugin, unit_view=None, text_view=None, language='en'
    )  # must not raise


def test_on_unit_lang_changed_reuses_a_previously_seen_country_variant():
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts=set())
    plugin._seen_languages = {'xx': 'xx_YY'}
    plugin._enchant_languages = []
    text_view = SimpleNamespace()

    with pytest.MonkeyPatch.context() as mp:
        calls = []
        mp.setattr(GLib, 'idle_add', lambda *a, **k: calls.append((a, k)))
        Plugin._on_unit_lang_changed(plugin, unit_view=None, text_view=text_view, language='xx')

    # Already resolved once, so enchant is never re-asked about 'xx' itself.
    assert plugin.enchant.checked == []
    assert calls == [((plugin._run_activation, text_view), {'priority': GLib.PRIORITY_LOW})]
    assert text_view.spell_pending == 'xx_YY'


def test_on_unit_lang_changed_finds_a_country_variant_enchant_supports():
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts=set())
    plugin._seen_languages = {}
    plugin._enchant_languages = ['xx_YY']
    text_view = SimpleNamespace()

    with pytest.MonkeyPatch.context() as mp:
        calls = []
        mp.setattr(GLib, 'idle_add', lambda *a, **k: calls.append((a, k)))
        Plugin._on_unit_lang_changed(plugin, unit_view=None, text_view=text_view, language='xx')

    assert plugin._seen_languages['xx'] == 'xx_YY'
    assert calls == [((plugin._run_activation, text_view), {'priority': GLib.PRIORITY_LOW})]
    assert text_view.spell_pending == 'xx_YY'


def test_on_unit_lang_changed_asks_enchant_for_the_locales_tag():
    # Enchant ignores "@" names: ca@valencia's dictionary is ca_VALENCIA (#4665).
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts={'ca_VALENCIA'})
    plugin._seen_languages = {}
    plugin._enchant_languages = ['ca_VALENCIA']
    text_view = SimpleNamespace()

    with pytest.MonkeyPatch.context() as mp:
        calls = []
        mp.setattr(GLib, 'idle_add', lambda *a, **k: calls.append((a, k)))
        Plugin._on_unit_lang_changed(
            plugin, unit_view=None, text_view=text_view, language='ca@valencia'
        )

    assert calls == [((plugin._run_activation, text_view), {'priority': GLib.PRIORITY_LOW})]
    assert text_view.spell_pending == 'ca_VALENCIA'


def test_on_unit_lang_changed_disables_and_caches_a_language_with_no_dictionary(monkeypatch):
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts=set())
    plugin._seen_languages = {}
    plugin._enchant_languages = []
    disabled = []
    monkeypatch.setattr(plugin, '_disable_checking', lambda tv: disabled.append(tv))
    text_view = SimpleNamespace()

    Plugin._on_unit_lang_changed(plugin, unit_view=None, text_view=text_view, language='zz')

    assert disabled == [text_view]
    assert plugin._seen_languages['zz'] is None


def test_on_unit_lang_changed_disables_for_a_language_cached_as_unavailable(monkeypatch):
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts=set())
    plugin._seen_languages = {'zz': None}
    plugin._enchant_languages = []
    disabled = []
    monkeypatch.setattr(plugin, '_disable_checking', lambda tv: disabled.append(tv))
    text_view = SimpleNamespace()

    Plugin._on_unit_lang_changed(plugin, unit_view=None, text_view=text_view, language='zz')

    assert disabled == [text_view]
    # A previously-failed lookup is trusted from the cache - enchant isn't
    # asked about it again.
    assert plugin.enchant.checked == []


def test_on_unit_lang_changed_skips_an_already_active_language():
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = object()
    plugin.enchant = _FakeEnchant(known_dicts={'en_US'})
    plugin._seen_languages = {}
    plugin._enchant_languages = []
    text_view = SimpleNamespace(spell_lang='en_US')

    with pytest.MonkeyPatch.context() as mp:
        calls = []
        mp.setattr(GLib, 'idle_add', lambda *a, **k: calls.append((a, k)))
        Plugin._on_unit_lang_changed(plugin, unit_view=None, text_view=text_view, language='en')

    assert calls == []


# _disable_checking() #


def test_disable_checking_is_a_noop_when_already_disabled():
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = SimpleNamespace(
        Checker=SimpleNamespace(get_from_text_view=lambda tv: pytest.fail('should not be called'))
    )
    text_view = SimpleNamespace(spell_lang=None)

    plugin._disable_checking(text_view)  # must not raise


def test_disable_checking_detaches_an_active_checker():
    plugin = Plugin.__new__(Plugin)
    gtkspell, _created = _fake_gtkspell()
    checker = _FakeChecker()
    gtkspell.Checker.get_from_text_view = staticmethod(lambda tv: checker)
    plugin.gtkspell = gtkspell
    text_view = SimpleNamespace()  # no spell_lang attr yet

    plugin._disable_checking(text_view)

    assert checker.detached is True
    assert text_view.spell_lang is None


def test_disable_checking_handles_no_active_checker():
    plugin = Plugin.__new__(Plugin)
    gtkspell, _created = _fake_gtkspell(existing=None)
    plugin.gtkspell = gtkspell
    text_view = SimpleNamespace()

    plugin._disable_checking(text_view)  # must not raise

    assert text_view.spell_lang is None


def test_disable_checking_ignores_a_systemerror_from_get_from_text_view(caplog):
    # Regression: this used to re-raise via a stray `raise e` that
    # contradicted its own comment (and _activate_checker's identical
    # comment on the equivalent branch, which really does swallow it).
    plugin = Plugin.__new__(Plugin)
    gtkspell, _created = _fake_gtkspell(get_from_text_view_raises=SystemError('mandriva'))
    plugin.gtkspell = gtkspell
    text_view = SimpleNamespace()

    with caplog.at_level('DEBUG'):
        plugin._disable_checking(text_view)  # must not raise

    assert text_view.spell_lang is None
    # Swallowed, but not silently - still logged for anyone debugging.
    assert 'mandriva' in caplog.text


# _activate_checker() #


def test_activate_checker_reuses_an_existing_checker():
    existing = _FakeChecker()
    plugin = Plugin.__new__(Plugin)
    gtkspell, created = _fake_gtkspell(existing=existing)
    plugin.gtkspell = gtkspell
    text_view = _text_view(spell_pending='en_US')

    plugin._activate_checker(text_view, 'en_US')

    assert created == []  # reused, never constructed a new one
    assert existing.attached_to is None  # ... and so never (re)attached either
    assert existing.language == 'en_US'
    # Setting the language checks the text; again would double the time.
    assert existing.rechecked is False
    assert text_view.spell_lang == 'en_US'


def test_activate_checker_creates_and_attaches_a_new_checker_when_none_exists():
    plugin = Plugin.__new__(Plugin)
    gtkspell, created = _fake_gtkspell(existing=None)
    plugin.gtkspell = gtkspell
    text_view = _text_view(spell_pending='en_US')

    plugin._activate_checker(text_view, 'en_US')

    assert len(created) == 1
    assert created[0].attached_to is text_view
    assert created[0].language == 'en_US'
    # Attaching checks the text.
    assert created[0].rechecked is False
    assert text_view.spell_lang == 'en_US'


def test_activate_checker_rebinds_gtkspells_domain_after_creating_a_checker(monkeypatch):
    # Every new gtkspell checker binds gtkspell3 to gtkspell's own
    # catalogs, so a lite or pseudo translation of it is only read if
    # bound again after.
    from virtaal.plugins import spellchecker

    rebound = []
    monkeypatch.setattr(spellchecker, 'rebind_library_domain', rebound.append)
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell, _created = _fake_gtkspell(existing=None)

    plugin._activate_checker(_text_view(spell_pending='en_US'), 'en_US')

    assert rebound == [b'gtkspell3']


def test_activate_checker_ignores_a_systemerror_from_get_from_text_view(caplog):
    plugin = Plugin.__new__(Plugin)
    gtkspell, created = _fake_gtkspell(get_from_text_view_raises=SystemError('mandriva'))
    plugin.gtkspell = gtkspell
    text_view = _text_view(spell_pending='en_US')

    with caplog.at_level('DEBUG'):
        plugin._activate_checker(text_view, 'en_US')  # must not raise

    assert len(created) == 1
    assert text_view.spell_lang == 'en_US'
    assert 'mandriva' in caplog.text


def test_activate_checker_unloads_the_plugin_on_an_unexpected_error():
    other = Gtk.TextView()
    failing = Gtk.TextView()
    attached = _FakeChecker()

    class _BrokenChecker:
        get_from_text_view = staticmethod(lambda tv: attached if tv is other else None)

        def __init__(self):
            raise RuntimeError('boom')

    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = SimpleNamespace(Checker=_BrokenChecker)
    plugin.unit_view = SimpleNamespace(sources=[other], targets=[failing])
    plugin._signal_tracker = SignalTracker()
    plugin._signal_tracker.connect(other, 'populate-popup', lambda *a: None)
    other.spell_lang = 'en_US'
    failing.spell_pending = 'af_ZA'

    plugin._activate_checker(failing, 'af_ZA')  # must not raise

    assert plugin.gtkspell is None
    assert attached.detached
    assert plugin._signal_tracker._ids == []
    plugin.destroy()  # again at shutdown


def _lang_plugin(monkeypatch, known_dicts):
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell, created = _fake_gtkspell(existing=None)
    plugin.enchant = _FakeEnchant(known_dicts=known_dicts)
    plugin._seen_languages = {}
    plugin._enchant_languages = sorted(known_dicts)
    scheduled = []
    monkeypatch.setattr(
        spellchecker.GLib, 'idle_add', lambda func, *args, **kw: scheduled.append((func, args))
    )
    monkeypatch.setattr(spellchecker, 'ChunkedChecker', _FakeChunked)
    return plugin, created, scheduled


def test_a_pending_activation_is_dropped_when_the_language_loses_its_dictionary(monkeypatch):
    # #4441: English was scheduled first; switching to a language with no
    # dictionary yet must not let that pending activation attach English.
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = SimpleNamespace()

    plugin._on_unit_lang_changed(None, text_view, 'en')
    plugin._on_unit_lang_changed(None, text_view, 'af')
    for func, args in scheduled:
        func(*args)

    assert created == []
    assert text_view.spell_lang is None


def test_only_the_latest_pending_language_is_activated(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US', 'af_ZA'})
    text_view = _text_view()

    plugin._on_unit_lang_changed(None, text_view, 'en')
    plugin._on_unit_lang_changed(None, text_view, 'af')
    for func, args in scheduled:
        func(*args)

    assert [c.language for c in created] == ['af_ZA']
    assert text_view.spell_lang == 'af_ZA'


def _run(scheduled):
    while scheduled:
        func, args = scheduled.pop(0)
        func(*args)


def _insert(plugin, text_view, text):
    """The plugin's view of text typed or pasted at the end."""
    buffer = text_view.get_buffer()
    plugin._on_insert_text(buffer, buffer.get_end_iter(), text, -1, text_view)


def test_a_large_insert_is_checked_after_it_goes_in(monkeypatch):
    # #4443: GtkSpell checks a long paste word by word against the whole line.
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    _insert(plugin, text_view, 'x' * spellchecker.LARGE_INSERT)

    assert text_view.spell_lang is None
    assert [func for func, _ in scheduled] == [plugin._run_activation]


def test_a_small_insert_is_left_to_gtkspell(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    _insert(plugin, text_view, 'word')

    assert text_view.spell_lang == 'en_US'
    assert scheduled == []


def test_an_insert_that_makes_its_line_too_long_is_checked_again(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('x' * spellchecker.LONGEST_CHECKED_LINE)
    buffer = text_view.get_buffer()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)
    assert text_view.spell_lang == 'en_US'

    plugin._on_insert_text(buffer, buffer.get_iter_at_line_offset(0, 3), 'y', -1, text_view)
    buffer.insert(buffer.get_iter_at_line_offset(0, 3), 'y')
    _run(scheduled)

    assert text_view.spell_too_long
    assert text_view.spell_chunked is not None


def test_typing_in_a_long_line_queues_one_check_at_a_time(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('x' * (spellchecker.LONGEST_CHECKED_LINE + 1))
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    for _ in range(5):
        _insert(plugin, text_view, 'a\n')

    assert len(scheduled) == 1
    _run(scheduled)
    _insert(plugin, text_view, 'a\n')
    assert len(scheduled) == 1


def test_text_with_a_very_long_line_is_checked_in_chunks(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('short\n' + 'x' * (spellchecker.LONGEST_CHECKED_LINE + 1))

    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    assert created == []
    assert text_view.spell_chunked.dictionary == 'dictionary:en_US'
    assert text_view.spell_lang == 'en_US'


def test_a_language_change_rechecks_long_text(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US', 'af_ZA'})
    text_view = _text_view('x' * (spellchecker.LONGEST_CHECKED_LINE + 1))
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)
    chunked = text_view.spell_chunked

    plugin._on_unit_lang_changed(None, text_view, 'af')
    _run(scheduled)

    assert text_view.spell_chunked is chunked
    assert chunked.dictionary == 'dictionary:af_ZA'
    assert text_view.spell_lang == 'af_ZA'


def test_long_text_stops_being_checked_with_no_dictionary(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('x' * (spellchecker.LONGEST_CHECKED_LINE + 1))
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)
    chunked = text_view.spell_chunked

    plugin._on_unit_lang_changed(None, text_view, 'xx')
    _run(scheduled)

    assert chunked.stopped == 'cleared'
    assert text_view.spell_chunked is None
    assert text_view.spell_lang is None


def test_many_lines_of_a_long_text_are_checked(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('word\n' * spellchecker.LONGEST_CHECKED_LINE)

    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    assert text_view.spell_lang == 'en_US'


@pytest.mark.parametrize('edit', ['insert', 'delete'])
def test_gtkspell_takes_over_once_the_long_line_is_gone(monkeypatch, edit):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('x' * (spellchecker.LONGEST_CHECKED_LINE + 1))
    buffer = text_view.get_buffer()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)
    chunked = text_view.spell_chunked

    buffer.set_text('short')
    if edit == 'insert':
        # A new line end can split a long line.
        _insert(plugin, text_view, '\n')
    else:
        plugin._on_delete_range(buffer, None, None, text_view)
    _run(scheduled)

    assert chunked.stopped == 'cleared'
    assert len(created) == 1 and created[0].attached_to is text_view
    assert text_view.spell_lang == 'en_US'


def test_an_edit_in_long_text_keeps_its_chunked_checker(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('x' * (spellchecker.LONGEST_CHECKED_LINE + 1))
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)
    chunked = text_view.spell_chunked

    plugin._on_insert_text(
        text_view.get_buffer(), None, 'y\n' * spellchecker.LARGE_INSERT, -1, text_view
    )
    plugin._on_delete_range(text_view.get_buffer(), None, None, text_view)
    assert len(scheduled) == 1  # one reconsideration for both
    _run(scheduled)

    assert text_view.spell_chunked is chunked and chunked.stopped is None
    assert created == []


def test_typing_in_long_text_doesnt_measure_it_again(monkeypatch):
    # Only a line end makes text cheaper to check.
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view('x' * (spellchecker.LONGEST_CHECKED_LINE + 1))
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    _insert(plugin, text_view, 'z')

    assert scheduled == []


def test_long_text_that_fails_to_start_unloads_the_plugin(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    plugin.unit_view = SimpleNamespace(sources=[], targets=[])
    plugin._signal_tracker = SignalTracker()

    def broken(text_view, dictionary):
        raise RuntimeError('boom')

    monkeypatch.setattr(spellchecker, 'ChunkedChecker', broken)
    text_view = _text_view('x' * (spellchecker.LONGEST_CHECKED_LINE + 1))
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)  # must not raise

    assert plugin.gtkspell is None


def test_an_insert_doesnt_turn_checking_back_on_once_disabled(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _text_view()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)
    plugin._disable_checking(text_view)

    _insert(plugin, text_view, 'x' * spellchecker.LARGE_INSERT)

    assert scheduled == []
    assert text_view.spell_lang is None


def test_several_long_lines_together_are_checked_in_chunks(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    line = 'x' * (spellchecker.LONGEST_CHECKED_LINE * 3 // 4)
    text_view = _text_view('\n'.join([line] * 2))

    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    assert created == []
    assert text_view.spell_chunked is not None


@pytest.mark.parametrize(
    'text,expected',
    [
        ('', 0),
        ('ab\ncde', 13),
        ('ab\r\ncde', 13),
        ('ab\rcde', 13),
        ('ab\u2029cde', 13),
        # Not a line end in a GtkTextBuffer.
        ('ab\u2028cde', 36),
    ],
)
def test_check_cost_splits_where_a_text_buffer_does(text, expected):
    buffer = Gtk.TextBuffer()
    buffer.set_text(text)

    assert spellchecker._check_cost(buffer) == expected


def test_activate_checker_sets_the_language_before_attaching():
    # #4439: attaching a checker with no language yet rechecked the text
    # without a speller ('speller != NULL' criticals).
    order = []

    class _Checker(_FakeChecker):
        get_from_text_view = staticmethod(lambda tv: None)

        def set_language(self, language):
            order.append('set_language')
            super().set_language(language)

        def attach(self, text_view):
            order.append('attach')
            super().attach(text_view)

    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = SimpleNamespace(Checker=_Checker)

    plugin._activate_checker(_text_view(spell_pending='en_US'), 'en_US')

    assert order == ['set_language', 'attach']


def test_activate_checker_leaves_nothing_attached_when_set_language_fails():
    class _Checker(_FakeChecker):
        get_from_text_view = staticmethod(lambda tv: None)

        def set_language(self, language):
            raise RuntimeError('no dictionary')

    attached = []
    _Checker.attach = lambda self, text_view: attached.append(text_view)
    plugin = Plugin.__new__(Plugin)
    plugin.gtkspell = SimpleNamespace(Checker=_Checker)
    plugin.unit_view = SimpleNamespace(sources=[], targets=[])
    plugin._signal_tracker = SignalTracker()

    plugin._activate_checker(_text_view(spell_pending='en_US'), 'en_US')

    assert attached == []


# _on_populate_popup() #


def _menu_with(*labels_or_separator):
    """A real Gtk.Menu, populated with real Gtk.MenuItems for each label
    (or a real Gtk.SeparatorMenuItem for the literal `None`)."""
    menu = Gtk.Menu()
    for label in labels_or_separator:
        item = Gtk.SeparatorMenuItem() if label is None else Gtk.MenuItem(label=label)
        menu.append(item)
    return menu


def test_fix_menu_removes_an_exact_languages_match():
    menu = _menu_with('Languages')
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=Gtk.TextView(), menu=menu)

    assert menu.get_children() == []


def test_fix_menu_removes_a_translated_languages_item(monkeypatch):
    # gtkspell shows "Languages" from its own gtkspell3 catalog, so a
    # translated UI only matches through that same domain.
    from virtaal.plugins import spellchecker

    monkeypatch.setattr(
        spellchecker.GLib,
        'dgettext',
        lambda domain, msgid: 'Tale' if (domain, msgid) == ('gtkspell3', 'Languages') else msgid,
    )
    menu = _menu_with('Ignore All', 'Tale')
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=Gtk.TextView(), menu=menu)

    assert [item.get_property('label') for item in menu.get_children()] == ['Ignore All']


def test_fix_menu_keeps_a_label_that_is_only_a_substring_of_languages():
    # Regression: `label in dgettext(...)` did a substring check rather
    # than comparing the whole label, so a short label like "an" was
    # wrongly removed too ("an" is a substring of "Languages").
    menu = _menu_with('an')
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=Gtk.TextView(), menu=menu)

    assert len(menu.get_children()) == 1


def test_fix_menu_stops_at_the_first_separator():
    menu = _menu_with('Ignore All', None, 'Languages')
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=Gtk.TextView(), menu=menu)

    # The separator had real entries before it, so it's kept, and
    # everything after it - including "Languages" - is never reached.
    remaining = menu.get_children()
    assert len(remaining) == 3
    assert remaining[1].get_name() == 'GtkSeparatorMenuItem'
    assert remaining[2].get_property('label') == 'Languages'


def _read_only_textview():
    textview = Gtk.TextView()
    textview.set_editable(False)
    return textview


def test_fix_menu_offers_no_suggestions_for_read_only_source_text(monkeypatch):
    from virtaal.plugins import spellchecker

    monkeypatch.setattr(spellchecker.GLib, 'dgettext', lambda domain, msgid: msgid)
    # gtkspell's items come before the text view's own, up to a separator
    menu = _menu_with(
        'The', 'More...', 'Add "virtaal" to Dictionary', 'Ignore All', 'Languages', None, 'Copy'
    )
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=_read_only_textview(), menu=menu)

    assert [item.get_label() for item in menu.get_children()] == [
        'Add "virtaal" to Dictionary',
        'Ignore All',
        '',
        'Copy',
    ]


def test_fix_menu_keeps_translated_dictionary_items_for_read_only_text(monkeypatch):
    from virtaal.plugins import spellchecker

    translations = {
        'Ignore All': 'Ignoreer almal',
        'Add "%s" to Dictionary': 'Voeg "%s" by die woordeboek',
    }
    monkeypatch.setattr(
        spellchecker.GLib, 'dgettext', lambda domain, msgid: translations.get(msgid, msgid)
    )
    menu = _menu_with('The', 'Voeg "virtaal" by die woordeboek', 'Ignoreer almal', None, 'Copy')
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=_read_only_textview(), menu=menu)

    assert [item.get_label() for item in menu.get_children()][:2] == [
        'Voeg "virtaal" by die woordeboek',
        'Ignoreer almal',
    ]


def test_fix_menu_keeps_suggestions_for_editable_text():
    menu = _menu_with('The', 'More...', None, 'Ignore All')
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=Gtk.TextView(), menu=menu)

    assert [item.get_property('label') for item in menu.get_children()][:2] == ['The', 'More...']


def test_fix_menu_removes_a_leading_separator_with_nothing_before_it():
    menu = _menu_with(None, 'Ignore All')
    plugin = Plugin.__new__(Plugin)

    plugin._on_populate_popup(textbox=Gtk.TextView(), menu=menu)

    remaining = menu.get_children()
    assert len(remaining) == 1
    assert remaining[0].get_name() != 'GtkSeparatorMenuItem'


# _connect_to_textboxes() / destroy() #


def test_connect_to_textboxes_wires_populate_popup():
    plugin = Plugin.__new__(Plugin)
    plugin._signal_tracker = SignalTracker()
    fix_menu_calls = []
    plugin._on_populate_popup_start = lambda textbox, menu: None
    plugin._on_populate_popup = lambda textbox, menu: fix_menu_calls.append((textbox, menu))
    textbox = Gtk.TextView()

    plugin._connect_to_textboxes(unitview=None, textboxes=[textbox])
    textbox.emit('populate-popup', Gtk.Menu())

    assert len(fix_menu_calls) == 1
    assert fix_menu_calls[0][0] is textbox


def test_connect_to_textboxes_wires_button_press():
    plugin = Plugin.__new__(Plugin)
    plugin._signal_tracker = SignalTracker()
    presses = []
    plugin._on_button_press = lambda textbox, event: presses.append(textbox) or False
    textbox = Gtk.TextView()

    plugin._connect_to_textboxes(unitview=None, textboxes=[textbox])
    textbox.emit('button-press-event', Gdk.Event.new(Gdk.EventType.BUTTON_PRESS))

    assert presses == [textbox]


def test_connect_to_textboxes_runs_after_other_populate_popup_handlers():
    # Regression: connected as a normal (before-phase) handler, ours used
    # to run before gtkspell's own populate-popup handler ever added
    # "Languages" - forcing a reactive remove-after-show that couldn't
    # cleanly shrink the already-displayed popup. connect_after ensures
    # ours runs last, so removal happens before the menu is ever shown.
    plugin = Plugin.__new__(Plugin)
    plugin._signal_tracker = SignalTracker()
    order = []
    plugin._on_populate_popup_start = lambda textbox, menu: None
    plugin._on_populate_popup = lambda textbox, menu: order.append('spellchecker')
    textbox = Gtk.TextView()
    textbox.connect('populate-popup', lambda *a: order.append('other-plugin'))

    plugin._connect_to_textboxes(unitview=None, textboxes=[textbox])
    textbox.emit('populate-popup', Gtk.Menu())

    assert order == ['other-plugin', 'spellchecker']


@pytest.fixture
def clicked_text_view():
    """A shown text view with GtkSpell's click mark at its start, and a
    stand-in press on "écrrit"."""
    window, text_view = Gtk.Window(), Gtk.TextView()
    window.add(text_view)
    buffer = text_view.get_buffer()
    buffer.set_text('Ceci est mal écrrit encorre.')
    buffer.create_mark('gtkspell-click', buffer.get_start_iter(), True)
    window.show_all()
    while Gtk.events_pending():
        Gtk.main_iteration()
    rect = text_view.get_iter_location(buffer.get_iter_at_offset(14))
    x, y = text_view.buffer_to_window_coords(Gtk.TextWindowType.TEXT, rect.x + 1, rect.y + 1)

    def press(button, menu):
        return SimpleNamespace(button=button, x=x, y=y, triggers_context_menu=lambda: menu)

    yield text_view, press
    window.destroy()


def _click_mark_offset(text_view):
    buffer = text_view.get_buffer()
    return buffer.get_iter_at_mark(buffer.get_mark('gtkspell-click')).get_offset()


@pytest.mark.parametrize(
    'button, menu, offset',
    [(1, True, 14), (3, True, 0), (1, False, 0)],
    ids=['Ctrl-click on macOS', 'right-click: GtkSpell moves it', 'left-click'],
)
def test_a_ctrl_click_moves_gtkspells_click_mark(clicked_text_view, button, menu, offset):
    text_view, press = clicked_text_view
    plugin = Plugin.__new__(Plugin)

    handled = plugin._on_button_press(text_view, press(button, menu))

    assert handled is False
    assert _click_mark_offset(text_view) == offset


def test_a_ctrl_click_without_gtkspell_does_nothing():
    plugin = Plugin.__new__(Plugin)
    press = SimpleNamespace(button=1, x=1.0, y=1.0, triggers_context_menu=lambda: True)

    assert plugin._on_button_press(Gtk.TextView(), press) is False


def test_destroy_disconnects_signals_and_disables_every_textview():
    plugin = Plugin.__new__(Plugin)
    plugin._signal_tracker = SignalTracker()
    source = Gtk.TextView()
    target = Gtk.TextView()
    plugin.unit_view = SimpleNamespace(sources=[source], targets=[target])
    disabled = []
    plugin._disable_checking = lambda tv: disabled.append(tv)
    tracked = Gtk.TextView()
    plugin._signal_tracker.connect(tracked, 'populate-popup', lambda *a: None)

    plugin.destroy()

    assert disabled == [source, target]
    assert plugin._signal_tracker._ids == []


def test_a_text_view_without_placeables_has_its_words_checked():
    text_view = Gtk.TextView()
    text_view.get_buffer().set_text('renamd')
    start, end = text_view.get_buffer().get_bounds()

    assert not spellchecker._in_placeable(text_view, start, end)


def test_unsupported_in_a_frozen_build(monkeypatch):
    """The Windows and macOS builds don't bundle a version-matched
    gtkspell3 - a system-found one can mismatch the frozen app's own
    bundled GTK3 and crash outright."""
    monkeypatch.setattr(platform, 'is_frozen', True)
    monkeypatch.setattr(platform, 'is_appimage', False)
    monkeypatch.setattr(platform, 'bundles_spelling', False)
    with pytest.raises(PluginUnsupported, match='frozen'):
        Plugin('spellchecker', None)


@pytest.mark.parametrize('flag', ['is_appimage', 'bundles_spelling'])
def test_a_build_with_its_own_gtkspell_passes_the_frozen_build_check(monkeypatch, flag):
    """The AppImage, and a macOS or Windows build whose runtime hook
    sets up its bundled enchant and gtkspell3."""
    try:
        import gi

        gi.require_version('GtkSpell', '3.0')
        from gi.repository import GtkSpell  # noqa: F401
    except (ImportError, ValueError):
        pytest.skip("GtkSpell 3.0 typelib not installed - optional")
    monkeypatch.setattr(platform, 'is_frozen', True)
    monkeypatch.setattr(platform, 'is_appimage', False)
    monkeypatch.setattr(platform, 'bundles_spelling', False)
    monkeypatch.setattr(platform, flag, True)
    monkeypatch.setattr(platform, 'is_windows', False)
    # Stops the plugin before it needs a main_controller.
    monkeypatch.setattr(spellchecker, 'import_enchant', lambda: None)

    with pytest.raises(PluginUnsupported, match='pyenchant'):
        Plugin('spellchecker', None)


def _windows_plugin(monkeypatch, config_dir, bundle_dir=None):
    """Plugin() on Windows, with enchant's user folder config_dir: stops
    just after the non-ASCII folder check."""
    try:
        import gi

        gi.require_version('GtkSpell', '3.0')
        from gi.repository import GtkSpell  # noqa: F401
    except (ImportError, ValueError):
        pytest.skip("GtkSpell 3.0 typelib not installed - optional")
    monkeypatch.setattr(platform, 'is_windows', True)
    monkeypatch.setattr(platform, 'is_frozen', bundle_dir is not None)
    monkeypatch.setattr(platform, 'bundles_spelling', True)
    monkeypatch.setattr(platform, 'bundle_dir', bundle_dir)
    enchant = SimpleNamespace(get_user_config_dir=lambda: config_dir, list_languages=lambda: [])
    monkeypatch.setattr(spellchecker, 'import_enchant', lambda: enchant)
    Plugin('spellchecker', None)


def test_unsupported_on_windows_with_a_non_ascii_user_folder(monkeypatch):
    # hunspell finds the dictionary, then marks every word.
    with pytest.raises(PluginUnsupported, match='non-ASCII'):
        _windows_plugin(monkeypatch, 'C:\\Users\\\u00e9lise\\AppData\\Local\\enchant')


def test_unsupported_on_windows_installed_in_a_non_ascii_folder(monkeypatch):
    with pytest.raises(PluginUnsupported, match='non-ASCII'):
        _windows_plugin(
            monkeypatch,
            'C:\\Users\\x\\AppData\\Local\\enchant',
            'C:\\Users\\\u00e9lise\\AppData\\Local\\Programs\\Virtaal',
        )


def test_supported_on_windows_with_ascii_folders(monkeypatch):
    # Gets past the check, to where it needs a main_controller.
    with pytest.raises(AttributeError, match='unit_controller'):
        _windows_plugin(
            monkeypatch,
            'C:\\Users\\elise\\AppData\\Local\\enchant',
            'C:\\Program Files (x86)\\Virtaal',
        )


def test_unsupported_without_gtkspell(monkeypatch):
    """The GtkSpell typelib isn't always installed."""
    import gi

    require_version = gi.require_version

    def missing_gtkspell(namespace, version):
        if namespace == 'GtkSpell':
            raise ValueError('Namespace GtkSpell not available')
        return require_version(namespace, version)

    monkeypatch.setattr(gi, 'require_version', missing_gtkspell)
    monkeypatch.setattr(platform, 'is_frozen', False)
    monkeypatch.setattr(platform, 'is_windows', False)

    with pytest.raises(PluginUnsupported, match='GtkSpell'):
        Plugin('spellchecker', None)


def test_unsupported_without_a_usable_enchant(monkeypatch):
    """#4313: a leftover "enchant" directory isn't pyenchant."""
    try:
        import gi

        gi.require_version('GtkSpell', '3.0')
        from gi.repository import GtkSpell  # noqa: F401
    except (ImportError, ValueError):
        pytest.skip("GtkSpell 3.0 typelib not installed - optional")
    monkeypatch.setattr(platform, 'is_frozen', False)
    monkeypatch.setattr(platform, 'is_windows', False)
    monkeypatch.setattr(spellchecker, 'import_enchant', lambda: None)

    with pytest.raises(PluginUnsupported, match='pyenchant'):
        Plugin('spellchecker', None)


def test_spellchecker_dependencies_importable():
    """enchant and GtkSpell 3.0 must both be importable, and enchant must
    report at least one available dictionary/provider, for the
    spellchecker plugin to load at all.

    Skips (rather than fails) when these optional system dependencies
    aren't installed, since the plugin is designed to degrade gracefully
    without them. CI always installs them (.github/workflows/ci.yml), so
    this is a real, enforced check there rather than a permanent skip.
    """
    try:
        import enchant
    except ImportError:
        pytest.skip("pyenchant not installed - optional")

    try:
        import gi

        gi.require_version("GtkSpell", "3.0")
        from gi.repository import GtkSpell  # noqa: F401
    except (ImportError, ValueError):
        pytest.skip("GtkSpell 3.0 typelib not installed - optional")

    assert enchant.list_languages(), (
        "enchant imported but reports no available dictionaries/providers "
        "- check the enchant backend (hunspell/aspell) is installed"
    )


def _recording_glib(monkeypatch):
    """Records the log handlers spellchecker sets and removes. Patches its
    GLib name, not GLib's own functions: undoing that deletes them
    (pytest 9.2), which frees PyGObject's wrapper and the callback
    data of every handler it set that is still installed (a crash
    at the next warning)."""
    glib = SimpleNamespace(
        LogLevelFlags=GLib.LogLevelFlags,
        calls=[],
        passed=[],
        handlers=[],
        log_set_handler=lambda *args: (
            glib.calls.append(('set', args[0])) or glib.handlers.append(args) or 7
        ),
        log_remove_handler=lambda *args: glib.calls.append(('remove',) + args),
        log_default_handler=lambda *args: glib.passed.append(args[2]),
    )
    monkeypatch.setattr(spellchecker, 'GLib', glib)
    return glib


def test_gtkspells_iso_codes_warnings_are_dropped(monkeypatch):
    # #4448: GtkSpell warns that it can't find iso-codes on macOS.
    glib = _recording_glib(monkeypatch)
    for message in (
        'iso_639.xml: Failed to open file',
        'iso_3166.xml: Failed to open file',
        'Something else',
    ):
        spellchecker._NoIsoCodesWarnings._log('', GLib.LogLevelFlags.LEVEL_WARNING, message)

    assert glib.passed == ['Something else']


def test_the_iso_codes_filter_is_removed_afterwards(monkeypatch):
    glib = _recording_glib(monkeypatch)

    with spellchecker._NoIsoCodesWarnings():
        pass

    assert glib.calls == [('set', ''), ('remove', '', 7)]


def test_the_iso_codes_filter_installed_drops_only_those_warnings(monkeypatch):
    glib = _recording_glib(monkeypatch)

    with spellchecker._NoIsoCodesWarnings():
        [(domain, level, callback, data)] = glib.handlers
        for message in ('iso_639.xml: Failed to open file', 'Something else'):
            callback(domain, GLib.LogLevelFlags.LEVEL_WARNING, message, data)

    assert level == GLib.LogLevelFlags.LEVEL_WARNING
    assert glib.passed == ['Something else']


def test_a_popup_that_never_ends_leaves_no_filter_after_destroy(monkeypatch):
    # A populate-popup emission stopped before the after-handlers ran
    # left the iso-codes filter installed for good.
    glib = _recording_glib(monkeypatch)
    plugin = Plugin.__new__(Plugin)
    plugin._signal_tracker = SignalTracker()
    plugin.unit_view = SimpleNamespace(sources=[], targets=[])

    plugin._on_populate_popup_start(Gtk.TextView(), Gtk.Menu())
    plugin._on_populate_popup_start(Gtk.TextView(), Gtk.Menu())
    plugin.destroy()

    assert glib.calls == [('set', ''), ('remove', '', 7)]


def test_a_downloaded_dictionary_is_checked_without_a_restart(monkeypatch):
    # #4585: a language remembered as having no dictionary stayed unchecked.
    plugin, created, scheduled = _lang_plugin(monkeypatch, set())
    target = _text_view()
    plugin.unit_view = SimpleNamespace(sources=[], targets=[target])
    plugin._on_unit_lang_changed(None, target, 'af')
    assert plugin._seen_languages == {'af': None}

    plugin.enchant.known_dicts.add('af_ZA')
    plugin.enchant.list_languages = lambda: ['af_ZA']
    lang_controller = SimpleNamespace(
        source_lang=SimpleNamespace(code='en'), target_lang=SimpleNamespace(code='af')
    )
    plugin._on_dictionary_installed(lang_controller, 'af_ZA')
    _run(scheduled)

    assert target.spell_lang == 'af_ZA'


@pytest.mark.parametrize('code, tag', [('ca@valencia', 'ca_VALENCIA'), ('pt-BR', 'pt_BR')])
def test_a_downloaded_variant_dictionary_is_checked_without_a_restart(monkeypatch, code, tag):
    plugin, created, scheduled = _lang_plugin(monkeypatch, set())
    target = _text_view()
    plugin.unit_view = SimpleNamespace(sources=[], targets=[target])
    plugin._on_unit_lang_changed(None, target, code)
    assert plugin._seen_languages == {tag: None}

    plugin.enchant.known_dicts.add(tag)
    plugin.enchant.list_languages = lambda: [tag]
    lang_controller = SimpleNamespace(
        source_lang=SimpleNamespace(code='en'), target_lang=SimpleNamespace(code=code)
    )
    plugin._on_dictionary_installed(lang_controller, code)
    _run(scheduled)

    assert target.spell_lang == tag


def test_a_hidden_text_box_is_checked_once_it_shows(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _hidden_text_view()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    assert created == []
    assert list(text_view.handlers) == ['map']

    text_view.get_mapped = lambda: True
    text_view.handlers['map'](text_view)
    _run(scheduled)

    assert text_view.handlers == {}
    assert [c.attached_to for c in created] == [text_view]
    assert text_view.spell_lang == 'en_US'


def test_a_hidden_text_box_waits_for_one_map_only(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _hidden_text_view()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)
    connected = []
    text_view.connect = lambda name, func: connected.append(name)

    plugin._check_again(text_view)
    _run(scheduled)

    assert connected == []


def test_disabling_checking_forgets_a_hidden_text_box(monkeypatch):
    plugin, created, scheduled = _lang_plugin(monkeypatch, {'en_US'})
    text_view = _hidden_text_view()
    plugin._on_unit_lang_changed(None, text_view, 'en')
    _run(scheduled)

    plugin._disable_checking(text_view)

    assert text_view.handlers == {}
    assert text_view.spell_map_handler is None
