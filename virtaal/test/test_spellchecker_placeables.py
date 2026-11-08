#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""The spell checker plugin with real GtkSpell on a real target text box."""

from types import SimpleNamespace

import gi
import pytest
from gi.repository import GObject, Gtk, Pango
from test_scaffolding import TestScaffolding
from translate.storage import factory

from virtaal.common import SignalTracker
from virtaal.controllers.placeablescontroller import PlaceablesController
from virtaal.plugins import spellchecker
from virtaal.plugins.spellchecker import Plugin
from virtaal.views import theme
from virtaal.views.widgets.textbox import TextBox

try:
    gi.require_version('GtkSpell', '3.0')
    import enchant
    from gi.repository import GtkSpell
except (ImportError, ValueError):
    GtkSpell = None


def _underline(textbox):
    tag = textbox.buffer.get_tag_table().lookup('gtkspell-misspelled')
    return tag.props.underline_rgba.to_string() if tag.props.underline_rgba_set else None


def _misspelled(textbox):
    tag = textbox.buffer.get_tag_table().lookup('gtkspell-misspelled')
    words, word = [], ''
    itr = textbox.buffer.get_start_iter()
    while not itr.is_end():
        if tag is not None and itr.has_tag(tag):
            word += itr.get_char()
        elif word:
            words.append(word)
            word = ''
        itr.forward_char()
    return words + [word] if word else words


class _UnitView(GObject.Object):
    """A unit view that hasn't made its text boxes yet."""

    __gsignals__ = {
        'sources-created': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'targets-created': (GObject.SignalFlags.RUN_FIRST, None, (object,)),
        'textview-language-changed': (GObject.SignalFlags.RUN_FIRST, None, (object, object)),
    }

    def __init__(self):
        super().__init__()
        self.sources = []
        self.targets = []


@pytest.mark.skipif(
    GtkSpell is None or not enchant.dict_exists('en_US'),
    reason='needs GtkSpell and an en_US dictionary',
)
class TestSpellCheckerPlaceables(TestScaffolding):
    plugin = checker = None

    def setup_class(self):
        TestScaffolding.setup_class(self)
        PlaceablesController(self.main_controller)

    def _checked_target(self, text, store="devsupport/testfiles/placeables.po", index=6):
        view = self.unit_controller.load_unit(factory.getobject(store).getunits()[index])
        textbox = view.targets[0]
        plugin = Plugin.__new__(Plugin)
        plugin._signal_tracker = SignalTracker()
        plugin._connect_to_textboxes(view, [textbox])
        if text is not None:
            textbox.set_text(text)
        checker = GtkSpell.Checker()
        checker.attach(textbox)
        checker.set_language('en_US')
        checker.recheck_all()
        return textbox, plugin, checker

    def teardown_method(self):
        if self.plugin is not None:
            self.plugin._signal_tracker.disconnect_all()
        if self.checker is not None:
            self.checker.detach()
        self.plugin = self.checker = None

    def test_words_in_placeables_are_not_marked(self):
        # #4253
        textbox, self.plugin, self.checker = self._checked_target(
            '%(couXnt)s files renamd <b>bolld</b> &nbspp; {xyzzy}'
        )

        assert _misspelled(textbox) == ['renamd', 'bolld', 'xyzzy']

    def test_words_typed_next_to_a_placeable_are_still_checked(self):
        textbox, self.plugin, self.checker = self._checked_target('%(count)s files')

        textbox.buffer.place_cursor(textbox.buffer.get_end_iter())
        textbox.buffer.insert_interactive_at_cursor(' renamd ', -1, True)

        assert _misspelled(textbox) == ['renamd']

    def test_text_inside_a_g_is_still_checked(self):
        textbox, self.plugin, self.checker = self._checked_target(
            None, store="devsupport/testfiles/placeables.xliff", index=0
        )
        textbox.buffer.place_cursor(textbox.buffer.get_iter_at_offset(8))
        textbox.buffer.insert_interactive_at_cursor('xq', -1, True)
        # GtkSpell leaves the word being typed alone.
        textbox.buffer.place_cursor(textbox.buffer.get_end_iter())
        self.checker.recheck_all()

        assert _misspelled(textbox) == ['hxqere']

    def _start(self, monkeypatch, main_controller, mapped=True):
        if mapped:
            # These text boxes are never put in a shown window, so they stay
            # unmapped; treat them as on screen, or the plugin would wait
            # for them to show (see the test below that shows one).
            monkeypatch.setattr(TextBox, 'get_mapped', lambda self: True)
        self.idle = []
        monkeypatch.setattr(
            spellchecker.GLib,
            'idle_add',
            lambda func, *args, **kwargs: self.idle.append((func, args)),
        )
        plugin = Plugin('spellchecker', main_controller)
        self._run_idle()
        return plugin

    def _run_idle(self):
        while self.idle:
            func, args = self.idle.pop(0)
            func(*args)

    def test_starting_checks_each_text_box_in_its_language(self, monkeypatch):
        view = self.unit_controller.load_unit(
            factory.getobject("devsupport/testfiles/placeables.po").getunits()[6]
        )
        monkeypatch.setattr(self.lang_controller, '_source_lang', SimpleNamespace(code='en'))
        monkeypatch.setattr(self.lang_controller, '_target_lang', SimpleNamespace(code='xx'))

        plugin = self._start(monkeypatch, self.main_controller)
        try:
            for source in view.sources:
                assert source.spell_lang == 'en_US'
                assert GtkSpell.Checker.get_from_text_view(source).get_language() == 'en_US'
            for target in view.targets:
                assert target.spell_lang is None
                assert GtkSpell.Checker.get_from_text_view(target) is None
        finally:
            plugin.destroy()

        assert all(GtkSpell.Checker.get_from_text_view(source) is None for source in view.sources)

    def test_a_hidden_text_box_is_checked_once_it_shows(self, monkeypatch):
        view = self.unit_controller.load_unit(
            factory.getobject("devsupport/testfiles/placeables.po").getunits()[6]
        )
        source = view.sources[0]
        monkeypatch.setattr(self.lang_controller, '_source_lang', SimpleNamespace(code='en'))
        monkeypatch.setattr(self.lang_controller, '_target_lang', SimpleNamespace(code='xx'))

        plugin = self._start(monkeypatch, self.main_controller, mapped=False)
        window = Gtk.Window()
        try:
            assert not source.get_mapped()
            assert GtkSpell.Checker.get_from_text_view(source) is None

            window.add(view)
            window.show_all()
            for _ in range(200):
                if source.get_mapped() and not Gtk.events_pending():
                    break
                Gtk.main_iteration_do(False)
            assert source.get_mapped()
            self._run_idle()

            assert GtkSpell.Checker.get_from_text_view(source).get_language() == 'en_US'
        finally:
            plugin.destroy()
            window.remove(view)
            window.destroy()

    def test_text_boxes_made_after_starting_are_checked(self, monkeypatch):
        view = self.unit_controller.load_unit(
            factory.getobject("devsupport/testfiles/placeables.po").getunits()[6]
        )
        textbox = view.targets[0]
        unit_view = _UnitView()
        main_controller = SimpleNamespace(
            unit_controller=SimpleNamespace(view=unit_view),
            lang_controller=self.lang_controller,
            view=self.main_controller.view,
        )
        self.plugin = self._start(monkeypatch, main_controller)

        unit_view.emit('targets-created', [textbox])
        textbox.set_text('%(couXnt)s files renamd')
        self.checker = GtkSpell.Checker()
        self.checker.attach(textbox)
        self.checker.set_language('en_US')
        self.checker.recheck_all()

        assert _misspelled(textbox) == ['renamd']

    def _english_target(self, monkeypatch):
        view = self.unit_controller.load_unit(
            factory.getobject("devsupport/testfiles/placeables.po").getunits()[6]
        )
        monkeypatch.setattr(self.lang_controller, '_source_lang', SimpleNamespace(code='en'))
        monkeypatch.setattr(self.lang_controller, '_target_lang', SimpleNamespace(code='en'))
        monkeypatch.setitem(theme.current_theme, 'spelling_underline', '#123456')
        return view.targets[0]

    def test_misspelled_words_are_underlined_in_the_themes_colour(self, monkeypatch):
        # #5098
        textbox = self._english_target(monkeypatch)

        self.plugin = self._start(monkeypatch, self.main_controller)
        try:
            assert _underline(textbox) == 'rgb(18,52,86)'
            assert (
                textbox.buffer.get_tag_table().lookup('gtkspell-misspelled').props.underline
                == Pango.Underline.ERROR
            )
        finally:
            self.plugin.destroy()
            self.plugin = None

    def test_long_text_is_marked_as_short_text_is(self, monkeypatch):
        # Checked a chunk at a time: placeables left alone, the theme's colour.
        textbox = self._english_target(monkeypatch)
        # No GtkSpell checker on the source to make the tag first.
        monkeypatch.setattr(self.lang_controller, '_source_lang', SimpleNamespace(code='xx'))
        textbox.set_text('%(couXnt)s files renamd ' + 'files ' * 500)
        textbox.buffer.place_cursor(textbox.buffer.get_start_iter())

        self.plugin = self._start(monkeypatch, self.main_controller)
        try:
            textbox.spell_chunked.run_until_done()

            assert _misspelled(textbox) == ['renamd']
            assert _underline(textbox) == 'rgb(18,52,86)'
        finally:
            self.plugin.destroy()
            self.plugin = None

    def test_text_boxes_made_after_starting_are_underlined_in_the_themes_colour(self, monkeypatch):
        textbox = self._english_target(monkeypatch)
        unit_view = _UnitView()
        main_controller = SimpleNamespace(
            unit_controller=SimpleNamespace(view=unit_view),
            lang_controller=self.lang_controller,
            view=self.main_controller.view,
        )
        plugin = self._start(monkeypatch, main_controller)
        try:
            unit_view.targets = [textbox]
            unit_view.emit('targets-created', [textbox])
            unit_view.emit('textview-language-changed', textbox, 'en')
            self._run_idle()

            assert _underline(textbox) == 'rgb(18,52,86)'
        finally:
            plugin.destroy()

    _THEME_SETTINGS = ('gtk-theme-name', 'gtk-application-prefer-dark-theme')

    @pytest.mark.usefixtures('own_the_theme')
    @pytest.mark.parametrize('signal', [('style-updated',), ('style-set', None)])
    @pytest.mark.parametrize('dark', [True, False])
    def test_the_underline_follows_a_theme_switch(self, monkeypatch, dark, signal):
        textbox = self._english_target(monkeypatch)
        main_window = self.main_controller.view.main_window
        settings = Gtk.Settings.get_default()
        monkeypatch.setattr(theme, 'INVERSE', theme.INVERSE)
        self.plugin = self._start(monkeypatch, self.main_controller)
        original = [settings.get_property(name) for name in self._THEME_SETTINGS]
        try:
            for name, value in zip(self._THEME_SETTINGS, ('Adwaita', dark)):
                settings.set_property(name, value)
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            main_window.emit(*signal)

            palette = theme._inverse_theme if dark else theme._default_theme
            assert (
                _underline(textbox) == theme.str_to_rgba(palette['spelling_underline']).to_string()
            )
        finally:
            for name, value in zip(self._THEME_SETTINGS, original):
                settings.set_property(name, value)
            main_window.emit('style-updated')
            self.plugin.destroy()
            self.plugin = None
