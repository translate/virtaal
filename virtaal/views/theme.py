#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.


"""This module contains some theme dependent colors.

The colors are kept as strings so that the can easily be interpolated into
pango markup. A different solution is likely to be better in the long run."""

from gi.repository import Gdk, Gtk
from translate.storage.workflow import StateEnum

INVERSE = False
"""Whether we are currently in an inverse type of theme (lite text on dark
background).

Other code wanting to alter their behaviour on whether we run in an inverse
theme or not, can inspect this to know.
"""


def rgba_to_str(c: Gdk.RGBA):
    s = ["#"]
    for f in c.to_color().to_floats():
        s.append("%02x" % int(f * 255))
    return "".join(s)


def str_to_rgba(s):
    rgba = Gdk.RGBA()
    rgba.parse(s)
    return rgba


def set_widget_fg_color(widget, color):
    """Apply a foreground colour (any CSS colour string) to a widget -
    Gtk.Widget.modify_fg() and Gdk.color_parse() are both
    deprecated."""
    provider = Gtk.CssProvider()
    provider.load_from_data(('* { color: %s; }' % color).encode())
    widget.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def set_widget_bg_color(widget, color):
    """Apply a background colour (any CSS colour string) to a widget -
    Gtk.Widget.modify_bg() and Gdk.color_parse() are both
    deprecated. background-image: none is needed too - some
    widgets (Gtk.Entry, confirmed live) keep their theme's own
    background-image layered on top of a background-color-only
    override otherwise."""
    provider = Gtk.CssProvider()
    provider.load_from_data(
        ('* { background-color: %s; background-image: none; }' % color).encode()
    )
    widget.get_style_context().add_provider(provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


_default_theme = {
    # Generic styling for a URL
    'url_fg': '#0000ff',  # Adwaita: #1b6acb
    'subtle_fg': 'darkgrey',
    # Colours for the selected placeable (not affected by its type)
    'selected_placeable_fg': '#000000',
    'selected_placeable_bg': '#90ee90',
    # Red warning foreground colour for things like XML markup
    'markup_warning_fg': '#8b0000',  # darkred/#8b0000
    'ph_placeable_bg': '#f7f7f7',
    # XLIFF inline codes
    'bx_placeable_bg': '#e6e6fa',
    'g_placeable_bg': '#ffd27f',
    'x_placeable_bg': '#ff7fef',
    'xml_placeable_bg': '#add8e6',
    # warning background for things like no search result
    'warning_bg': '#f66',
    # misspelled word underline, libadwaita's error colour
    'spelling_underline': '#c30000',
    # row colour for fuzzy strings, pale enough for dim text to keep 4.5:1
    'fuzzy_row_bg': '#fce6ac',
    # line where units are hidden between two rows
    'context_gap': '#404040',
    # line between two unit rows, see-through to follow the row background
    'row_separator': 'rgba(0,0,0,0.12)',
    # selector text box border
    'selector_textbox': '#5096f3',
    # diffing markup:
    # background for insertion
    'diff_insert_bg': '#a0ffa0',
    # background for deletion
    'diff_delete_bg': '#ccc',
    # background for replacement (deletion+insertion)
    'diff_replace_bg': '#ffff70',
    # unit navigation ribbon: a subdued traffic-light ramp, checked
    # with has_reasonable_contrast() against the window background
    # rather than has_good_contrast()'s stricter text-contrast bar,
    # since these are status chips, not text.
    'ribbon_untranslated_bg': '#bbbbbb',
    'ribbon_fuzzy_bg': '#e0a030',
    'ribbon_check_failure_bg': '#d06060',
    'ribbon_rejected_bg': '#c87850',
    'ribbon_unreviewed_bg': '#a8d8a8',
    'ribbon_needs_review_bg': '#5aa85a',
    'ribbon_final_bg': '#2e7d32',
    'ribbon_viewport_bg': 'rgba(0, 0, 0, 0.12)',
}

_inverse_theme = {
    'url_fg': '#70aaff',  # Adwaita: #3584e4
    'subtle_fg': 'grey',
    'selected_placeable_fg': '#ffffff',
    'selected_placeable_bg': '#007010',
    'markup_warning_fg': '#ffa0a0',
    'ph_placeable_bg': '#101010',
    'bx_placeable_bg': '#4a3a70',
    'g_placeable_bg': '#664400',
    'x_placeable_bg': '#702060',
    'xml_placeable_bg': '#204a60',
    'warning_bg': '#900',
    'spelling_underline': '#ff938c',
    'fuzzy_row_bg': '#433c28',
    'context_gap': '#a0a0a0',
    'row_separator': 'rgba(255,255,255,0.12)',
    'selector_textbox': '#cbdffb',
    'diff_insert_bg': '#005500',
    'diff_delete_bg': '#333',
    'diff_replace_bg': '#4a4a00',
    'ribbon_untranslated_bg': '#5a5a5a',
    'ribbon_fuzzy_bg': '#c98a3a',
    'ribbon_check_failure_bg': '#b25454',
    'ribbon_rejected_bg': '#a86a48',
    'ribbon_unreviewed_bg': '#3a6b3a',
    'ribbon_needs_review_bg': '#4f9350',
    'ribbon_final_bg': '#5fc264',
    'ribbon_viewport_bg': 'rgba(255, 255, 255, 0.18)',
}

current_theme = _default_theme.copy()

# A unit's style by its workflow state: each entry covers states from its
# lower StateEnum bound up to, not including, its upper one, and names the
# theme key for each style property. States no entry covers get no style.
STATE_STYLES = [
    (StateEnum.NEEDS_WORK, StateEnum.UNREVIEWED, {'background': 'fuzzy_row_bg'}),
]


def state_style(state_n):
    """The style for workflow state C{state_n}, as property -> colour."""
    for low, high, style in STATE_STYLES:
        if low <= state_n < high:
            return {prop: current_theme[key] for prop, key in style.items()}
    return {}


def unit_style(unit):
    """The style for C{unit}'s saved state. A format without workflow
    states is styled as needing work when it's fuzzy."""
    if unit.STATE:
        return state_style(unit.get_state_n())
    return state_style(StateEnum.NEEDS_WORK) if unit.isfuzzy() else {}


def set_default():
    global INVERSE
    global current_theme
    INVERSE = False
    current_theme.update(_default_theme)


def set_inverse():
    global INVERSE
    global current_theme
    INVERSE = True
    current_theme.update(_inverse_theme)


def is_inverse(fg, bg):
    """Takes a guess at whether the given foreground and background colours
    represents and inverse theme (light text on a dark background)."""
    # Let's sum the three colour components to work out a rough idea of how
    # "light" the colour is:
    bg_sum = sum((bg.red, bg.green, bg.blue))
    fg_sum = sum((fg.red, fg.green, fg.blue))
    if bg_sum < fg_sum:
        return True
    else:
        return False


def base_color(style):
    """style's text-area background colour: the theme's base colour,
    else its own background."""
    found, bg = style.lookup_color('theme_base_color')
    if not found:
        bg = style.get_background_color(Gtk.StateType.NORMAL)
    return bg


def update_style(widget):
    _style = widget.get_style_context()
    fg = _style.get_color(Gtk.StateType.NORMAL)
    bg = base_color(_style)
    if is_inverse(fg, bg):
        set_inverse()
    else:
        set_default()

    fg = rgba_to_str(fg)
    bg = rgba_to_str(bg)

    # On some themes (notably Windows XP with classic style), a highlight
    # background colour can be almost identical to the page background. So we
    # fall back to something that is supposed to be different, but not much.
    for key in (
        'diff_delete_bg',
        'diff_insert_bg',
        'diff_replace_bg',
        'fuzzy_row_bg',
        'warning_bg',
        'context_gap',
    ):
        current_theme[key] = _distinguishable_from(bg, fg, current_theme[key])

    # A misspelled word's underline needs 3:1 against the text box (WCAG 1.4.11).
    underline = current_theme['spelling_underline']
    if wcag_contrast_ratio(bg, underline) < 3:
        other = (_default_theme if INVERSE else _inverse_theme)['spelling_underline']
        current_theme['spelling_underline'] = max(
            underline, other, key=lambda c: wcag_contrast_ratio(bg, c)
        )

    url_fg = rgba_to_str(_style.get_color(Gtk.StateFlags.LINK))
    if has_good_contrast(bg, url_fg):
        current_theme["url_fg"] = url_fg


# Relative luminance with a plain 2.2 gamma, from
# http://juicystudio.com/article/luminositycontrastratioalgorithm.php
# TODO: WCAG 2 uses the sRGB curve instead (wcag_contrast_ratio() below),
# which raises dark colours' luminance and so changes dark-theme fallbacks;
# the 1.2 threshold below was tuned for this curve.


def _luminance(c):
    c = str_to_rgba(c)
    r = pow(c.red, 2.2)
    g = pow(c.green, 2.2)
    b = pow(c.blue, 2.2)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _luminance_contrast_ratio(c1, c2):
    l1 = _luminance(c1)
    l2 = _luminance(c2)
    l1, l2 = max(l1, l2), min(l1, l2)
    return (l1 + 0.05) / (l2 + 0.05)


def wcag_contrast_ratio(c1, c2):
    """WCAG 2's contrast ratio of two colours."""

    def luminance(c):
        c = str_to_rgba(c)
        return sum(
            weight * (v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4)
            for weight, v in zip((0.2126, 0.7152, 0.0722), (c.red, c.green, c.blue))
        )

    l1, l2 = sorted((luminance(c1), luminance(c2)), reverse=True)
    return (l1 + 0.05) / (l2 + 0.05)


def has_good_contrast(c1, c2):
    """Takes a guess at whether the two given colours are in good contrast to
    each other (for example, to be able to be used together as foreground and
    background colour)."""
    return _luminance_contrast_ratio(c1, c2) >= 4.5


def has_reasonable_contrast(c1, c2):
    """Similarly to has_good_contrast() this says whether the two given
    colours have at least a reasonable amount of contrast, so that they would
    be distinguishable."""
    return _luminance_contrast_ratio(c1, c2) >= 1.2
    # constant determined by testing in many themes, Windows XP with "classic"
    # being the edge case


def readable_fg(bg):
    """Black or white, whichever is more readable on `bg`."""
    if _luminance_contrast_ratio(bg, "#000") >= _luminance_contrast_ratio(bg, "#fff"):
        return "#000"
    return "#fff"


def _distinguishable_from(bg, fg, color):
    """Returns `color`, unless it isn't reasonably distinguishable from `bg`
    (a highlight background disappearing into the page background), in which
    case it falls back to a plain black/white - but only if that fallback
    stands out from `bg` more than `color` does, and is still readable
    against `fg`."""
    if has_reasonable_contrast(bg, color):
        return color
    fallback = "#000" if INVERSE else "#fff"
    if _luminance_contrast_ratio(bg, fallback) <= _luminance_contrast_ratio(bg, color):
        return color
    return fallback if has_good_contrast(fg, fallback) else color
