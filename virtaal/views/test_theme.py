#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

from types import SimpleNamespace

import pytest
from gi.repository import Gtk
from translate.storage.workflow import StateEnum

from virtaal.views import theme
from virtaal.views.theme import set_widget_bg_color, set_widget_fg_color


def test_set_widget_fg_color_accepts_a_hex_colour():
    # A malformed generated CSS string raises Gtk.CssProvider's own
    # GLib.GError - this is really a check that the string built here
    # is valid CSS, not just that the call completes.
    label = Gtk.Label()
    set_widget_fg_color(label, '#666')


def test_set_widget_fg_color_accepts_a_named_colour():
    label = Gtk.Label()
    set_widget_fg_color(label, 'grey')


def test_set_widget_bg_color_accepts_a_hex_colour():
    label = Gtk.Label()
    set_widget_bg_color(label, '#666')


def test_set_widget_bg_color_accepts_a_named_colour():
    label = Gtk.Label()
    set_widget_bg_color(label, 'grey')


def test_has_good_contrast_black_on_white():
    assert theme.has_good_contrast('#000', '#fff') is True


def test_has_good_contrast_false_for_close_greys():
    # reasonably distinguishable, but not good enough for text:
    assert theme.has_reasonable_contrast('#777', '#888') is True
    assert theme.has_good_contrast('#777', '#888') is False


def test_has_reasonable_contrast_false_for_identical_colours():
    assert theme.has_reasonable_contrast('#fff', '#fff') is False


def test_distinguishable_from_keeps_colour_with_good_contrast():
    assert theme._distinguishable_from('#fff', '#000', '#000') == '#000'


def test_distinguishable_from_falls_back_when_indistinguishable():
    theme.INVERSE = False
    try:
        # '#eee' on '#eee' would vanish into the page background entirely
        assert theme._distinguishable_from('#eee', '#000', '#eee') == '#fff'
    finally:
        theme.INVERSE = False


def test_distinguishable_from_falls_back_to_black_when_inverse():
    theme.INVERSE = True
    try:
        assert theme._distinguishable_from('#333', '#fff', '#333') == '#000'
    finally:
        theme.INVERSE = False


def test_distinguishable_from_keeps_a_highlight_the_fallback_would_hide():
    # #3968: yellow on a white page is below the contrast threshold, but the
    # '#fff' fallback is identical to the page and would hide it completely.
    theme.INVERSE = False
    try:
        assert theme._distinguishable_from('#ffffff', '#000000', '#ffff70') == '#ffff70'
    finally:
        theme.INVERSE = False


def test_distinguishable_from_keeps_original_when_fallback_also_unreadable():
    theme.INVERSE = False
    try:
        # the '#fff' fallback wouldn't be readable against this near-white fg,
        # so the original (still indistinguishable from bg) colour is kept
        assert theme._distinguishable_from('#ddd', '#eee', '#ddd') == '#ddd'
    finally:
        theme.INVERSE = False


def test_update_style_detects_a_light_theme():
    # get_background_color() always returns fully transparent in
    # current GTK3, regardless of the widget's real theme - is_inverse()
    # then always read that as "darker than the foreground", so every
    # theme-dependent colour app-wide was picked for the wrong theme
    # entirely (#3240), not just badly. gtk-application-prefer-dark-theme
    # is a process-wide GtkSettings property another test may already
    # have flipped - pin and restore it so this test doesn't depend on
    # what ran before it.
    settings = Gtk.Settings.get_default()
    original = settings.get_property('gtk-application-prefer-dark-theme')
    settings.set_property('gtk-application-prefer-dark-theme', False)
    try:
        win = Gtk.Window()
        lbl = Gtk.Label()
        win.add(lbl)
        win.show_all()

        theme.update_style(lbl)

        assert theme.INVERSE is False
    finally:
        settings.set_property('gtk-application-prefer-dark-theme', original)


@pytest.mark.parametrize(
    'state_n, styled',
    [
        (StateEnum.EMPTY, False),
        (StateEnum.NEEDS_WORK, True),
        (StateEnum.REJECTED, True),
        (StateEnum.NEEDS_REVIEW, True),
        (StateEnum.UNREVIEWED - 1, True),
        (StateEnum.UNREVIEWED, False),
        (StateEnum.FINAL, False),
    ],
)
def test_state_style_covers_the_states_needing_work(state_n, styled):
    expected = {'background': theme.current_theme['fuzzy_row_bg']} if styled else {}

    assert theme.state_style(state_n) == expected


@pytest.mark.parametrize('palette', [theme._default_theme, theme._inverse_theme])
def test_row_separator_is_subtler_than_the_context_gap(palette):
    separator = theme.str_to_rgba(palette['row_separator'])
    gap = theme.str_to_rgba(palette['context_gap'])

    assert 0 < separator.alpha < gap.alpha


@pytest.mark.parametrize('set_theme', [theme.set_default, theme.set_inverse])
def test_row_separator_follows_the_selected_theme(monkeypatch, set_theme):
    monkeypatch.setattr(theme, 'current_theme', dict(theme.current_theme))
    monkeypatch.setattr(theme, 'INVERSE', theme.INVERSE)

    set_theme()

    palette = theme._inverse_theme if set_theme is theme.set_inverse else theme._default_theme
    assert theme.current_theme['row_separator'] == palette['row_separator']


def test_state_style_follows_the_current_theme(monkeypatch):
    monkeypatch.setitem(theme.current_theme, 'fuzzy_row_bg', '#123456')

    assert theme.state_style(StateEnum.NEEDS_WORK) == {'background': '#123456'}


def test_unit_style_uses_the_saved_state():
    from translate.storage import pypo

    unit = pypo.pofile().addsourceunit('Open')
    unit.target = 'Maak oop'
    unit.markfuzzy(True)

    assert theme.unit_style(unit) == theme.state_style(StateEnum.NEEDS_WORK)


@pytest.mark.parametrize('fuzzy, styled', [(True, True), (False, False)])
def test_unit_style_of_a_format_without_states_follows_fuzzy(fuzzy, styled):
    unit = SimpleNamespace(STATE={}, isfuzzy=lambda: fuzzy)

    assert bool(theme.unit_style(unit)) is styled


def test_rgba_to_str_keeps_leading_zeros():
    for value in ('#0a0a0a', '#ff0000', '#000000', '#ffffff'):
        assert theme.rgba_to_str(theme.str_to_rgba(value)) == value


def _over(color, background, alpha):
    c, bg = theme.str_to_rgba(color), theme.str_to_rgba(background)
    mixed = [
        alpha * a + (1 - alpha) * b
        for a, b in zip((c.red, c.green, c.blue), (bg.red, bg.green, bg.blue))
    ]
    return '#' + ''.join('%02x' % round(v * 255) for v in mixed)


# Adwaita's colours: the base (a normal row), the text in rows and editor
# labels, and the foreground of buttons such as the failing checks'.
# Its dim-label is the text at 55% opacity.
_ADWAITA = {
    'light': {'base': '#ffffff', 'text': '#000000', 'fg': '#2e3436'},
    'dark': {'base': '#2d2d2d', 'text': '#ffffff', 'fg': '#eeeeec'},
}
_PALETTES = [('light', theme._default_theme), ('dark', theme._inverse_theme)]


@pytest.mark.parametrize('variant, palette', _PALETTES)
def test_text_on_a_fuzzy_row_is_readable(variant, palette):
    # #5101
    adwaita, background = _ADWAITA[variant], palette['fuzzy_row_bg']
    texts = {
        'text': adwaita['text'],
        'fg': adwaita['fg'],
        'dim-label': _over(adwaita['text'], background, 0.55),
        'markup_warning_fg': palette['markup_warning_fg'],
    }
    for name, color in texts.items():
        assert theme.wcag_contrast_ratio(color, background) >= 4.5, name


@pytest.mark.parametrize('variant, palette', _PALETTES)
def test_a_fuzzy_row_stands_out_from_a_normal_row(variant, palette):
    base, background = _ADWAITA[variant]['base'], palette['fuzzy_row_bg']

    # update_style() swaps a colour below this for black or white.
    assert theme.has_reasonable_contrast(base, background)
    assert theme.wcag_contrast_ratio(palette['context_gap'], background) >= 3


# Adwaita's text box backgrounds, which the unit editor's text boxes keep on
# fuzzy and selected rows too; the dark palette also clears those rows.
@pytest.mark.parametrize(
    'palette, backgrounds',
    [
        (theme._default_theme, ['#ffffff']),
        (theme._inverse_theme, ['#2d2d2d', theme._inverse_theme['fuzzy_row_bg'], '#15539e']),
    ],
)
def test_spelling_underline_stands_out_from_the_text_background(palette, backgrounds):
    for background in backgrounds:
        assert theme.wcag_contrast_ratio(palette['spelling_underline'], background) >= 3, background


def test_spelling_underline_is_lighter_in_the_dark_palette():
    assert theme.wcag_contrast_ratio(
        theme._inverse_theme['spelling_underline'], '#000'
    ) > theme.wcag_contrast_ratio(theme._default_theme['spelling_underline'], '#000')


def test_update_style_swaps_a_spelling_underline_lost_in_the_background(monkeypatch):
    # Dark text on a dark grey text box still reads as a light theme.
    monkeypatch.setattr(theme, 'current_theme', dict(theme.current_theme))
    monkeypatch.setattr(theme, 'INVERSE', theme.INVERSE)
    label = Gtk.Label()
    provider = Gtk.CssProvider()
    provider.load_from_data(b'@define-color theme_base_color #404040; * { color: #000; }')
    label.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    theme.update_style(label)

    assert theme.INVERSE is False
    assert theme.current_theme['spelling_underline'] == theme._inverse_theme['spelling_underline']


def test_update_style_takes_the_better_spelling_underline_when_neither_stands_out(monkeypatch):
    monkeypatch.setattr(theme, 'current_theme', dict(theme.current_theme))
    monkeypatch.setattr(theme, 'INVERSE', theme.INVERSE)
    label = Gtk.Label()
    provider = Gtk.CssProvider()
    provider.load_from_data(b'@define-color theme_base_color #a04040; * { color: #000; }')
    label.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    theme.update_style(label)

    assert theme.current_theme['spelling_underline'] == theme._inverse_theme['spelling_underline']


@pytest.mark.parametrize(
    'c1, c2, ratio', [('#000', '#fff', 21), ('#767676', '#fff', 4.54), ('#fff', '#fff', 1)]
)
def test_wcag_contrast_ratio(c1, c2, ratio):
    # #767676 is the lightest grey with 4.5:1 on white.
    assert theme.wcag_contrast_ratio(c1, c2) == pytest.approx(ratio, abs=0.01)


def test_update_style_keeps_the_palettes_spelling_underline(monkeypatch):
    monkeypatch.setattr(theme, 'current_theme', dict(theme.current_theme))
    monkeypatch.setattr(theme, 'INVERSE', theme.INVERSE)
    label = Gtk.Label()
    provider = Gtk.CssProvider()
    provider.load_from_data(b'@define-color theme_base_color #ffffff; * { color: #000; }')
    label.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

    theme.update_style(label)

    assert theme.current_theme['spelling_underline'] == theme._default_theme['spelling_underline']
