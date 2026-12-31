#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import re

from diff_match_patch import diff_match_patch

from virtaal.common.utils import encodable
from virtaal.support.abstraction import placeables
from virtaal.views.theme import current_theme, readable_fg

# We want to draw unexpected spaces specially so that users can spot them
# easily without having to resort to showing all spaces weirdly
_unusual_spaces_re = re.compile(
    r"""(?m)  #Multiline expression
        [ ]{2,}|     #More than two consecutive regular spaces
        ^[ ]+|       #Regular space(s) at start of a line
        [ ]+$|       #Regular space(s) at end of a line
        #Tab and the Unicode space separators below are unusual wherever
        #they occur, even singly - unlike a regular space, there's no
        #innocent reason for one of these to be in translated text.
        #Written as code points (not the literal characters, which are
        #invisible and indistinguishable from each other in a diff or
        #an editor):
        #  \u00a0        NO-BREAK SPACE
        #  \u1680        OGHAM SPACE MARK
        #  \u2000-\u200b EN QUAD .. ZERO WIDTH SPACE
        #  \u202f        NARROW NO-BREAK SPACE
        #  \u205f        MEDIUM MATHEMATICAL SPACE
        #  \u3000        IDEOGRAPHIC SPACE
        [\t\u00a0\u1680\u2000-\u200b\u202f\u205f\u3000]+
        """,
    re.VERBOSE,
)
"""A regular expression object to find all unusual spaces we want to show"""


def _fancyspaces(string):
    """Indicate the fancy spaces with a grey squigly."""
    spaces = string.group()
    #    while spaces[0] in "\t\n\r":
    #        spaces = spaces[1:]
    return '<span underline="error" foreground="grey">%s</span>' % spaces


# Highlighting for XML

# incorrect XML might be marked up incorrectly:  "<a> text </a more text bla"
_xml_re = re.compile("&lt;[^>]+>")


def _fancy_xml(escape):
    """Marks up the XML to appear in the warning red colour."""
    return '<span foreground="%s">%s</span>' % (current_theme['markup_warning_fg'], escape.group())


def _subtle_escape(escape):
    """Marks up the given escape to appear in a subtle grey colour."""
    return '<span foreground="%s">%s</span>' % (current_theme['subtle_fg'], escape)


def _escape_entities(s):
    """Escapes '&' and '<' in literal text so that they are not seen as markup."""
    s = s.replace("&", "&amp;")  # Must be done first!
    s = s.replace("<", "&lt;")
    s = _xml_re.sub(_fancy_xml, s)
    return s


# Public methods


def shown_text(text):
    """C{text} as a text view shows it, one character for one: a NUL as a
    symbol, since GTK stops a string at one (#4349), and a surrogate as
    U+FFFD, since GTK's UTF-8 can't hold one (#5469)."""
    return encodable(text.replace('\0', '\u2400'))


def markuptext(text, fancyspaces=True, markupescapes=True, diff_text=""):
    """Markup the given text to be pretty Pango markup.

    Special characters (&, <) are converted, XML markup highlighted with
    escapes and unusual spaces optionally being indicated."""
    # locations are coming through here for some reason - tooltips, maybe
    if not text:
        return ""
    text = shown_text(text)
    if diff_text:
        diff_text = shown_text(diff_text)

    if diff_text and diff_text != text:
        text = pango_diff(diff_text, text)
    else:
        text = _escape_entities(text)

    if fancyspaces:
        text = _unusual_spaces_re.sub(_fancyspaces, text)

    if markupescapes:
        #        text = text.replace(u"\r\n", _subtle_escape(u'¶\r\n')
        text = text.replace("\n", _subtle_escape('¶\n'))
        if text.endswith('\n</span>'):
            text = text[: -len('\n</span>')] + '</span>'

    return text


def escape(text):
    """This is to escape text for use with Gtk.TextView"""
    if not text:
        return ""
    text = text.replace("\n", '¶\n')
    if text.endswith("\n"):
        text = text[: -len("\n")]
    return text


def unescape(text):
    """This is to unescape text for use with Gtk.TextView"""
    if not text:
        return ""
    text = text.replace("\t", "")
    text = text.replace("\n", "")
    text = text.replace("\r", "")
    text = text.replace("\\t", "\t")
    text = text.replace("\\n", "\n")
    text = text.replace("\\r", "\r")
    text = text.replace("\\\\", "\\")
    return text


def _pango_spans(attr, text):
    return "<span %s>%s</span>" % (attr, _escape_entities(text))


# Templates for pango markup
# Variable substitution is done later, so that it can react to theme changes.
_diff_pango_templates = {
    'insert_attr': "underline='single'"
    "underline_color='#777777'"
    "weight='bold'"
    "background='%(diff_insert_bg)s'"
    "foreground='%(diff_insert_fg)s'",
    'delete_attr': "strikethrough='true'"
    "strikethrough_color='#777'"
    "background='%(diff_delete_bg)s'"
    "foreground='%(diff_delete_fg)s'",
    # The removed part of a replacement uses delete_attr.
    'replace_attr_add': "underline='single'"
    "underline_color='#777777'"
    "weight='bold'"
    "background='%(diff_replace_bg)s'"
    "foreground='%(diff_replace_fg)s'",
    'replace_attr_add_case': "underline='single'"
    "underline_color='#777777'"
    "background='%(diff_replace_bg)s'"
    "foreground='%(diff_replace_fg)s'",
}

differencer = diff_match_patch()

# While diffing, one plane-15 private-use character per distinct placeable.
_TOKEN_BASE = 0xF0000
_TOKEN_RE = re.compile('[\U000f0000-\U000ffffd]')


def _diff(a, b):
    """diff_match_patch's diff of a and b, with each placeable one unit,
    so a difference inside one shows the whole placeable (#3925)."""
    if _TOKEN_RE.search(a) or _TOKEN_RE.search(b):
        diff = differencer.diff_main(a, b)
        differencer.diff_cleanupSemantic(diff)
        return diff
    tokens = {}
    raws = []

    def encode(text):
        out = []
        offset = 0
        for placeable in placeables(text):
            token = tokens.get(placeable.raw)
            if token is None:
                token = tokens[placeable.raw] = chr(_TOKEN_BASE + len(raws))
                raws.append(placeable.raw)
            out.append(text[offset : placeable.start])
            out.append(token)
            offset = placeable.end
        out.append(text[offset:])
        return ''.join(out)

    diff = differencer.diff_main(encode(a), encode(b))
    differencer.diff_cleanupSemantic(diff)
    return [
        (op, _TOKEN_RE.sub(lambda found: raws[ord(found.group()) - _TOKEN_BASE], text))
        for op, text in diff
    ]


def pango_diff(a, b):
    """Highlights the differences between a and b for Pango rendering.

    We try to simplify things by only showing the new part of a replacement,
    unless it might be misleading (e.g. when a big chunk is replaced with a
    much shorter string). Certain cases with mostly case differences are
    highlighted more subtly."""

    # The highlight's own text colour, or a selected row's (white) text
    # can be unreadable on a light highlight.
    colours = dict(current_theme)
    for key in ('diff_insert', 'diff_delete', 'diff_replace'):
        colours[key + '_fg'] = readable_fg(current_theme[key + '_bg'])
    insert_attr = _diff_pango_templates['insert_attr'] % colours
    delete_attr = _diff_pango_templates['delete_attr'] % colours
    replace_attr_add = _diff_pango_templates['replace_attr_add'] % colours
    replace_attr_add_case = _diff_pango_templates['replace_attr_add_case'] % colours

    textdiff = ""  # to store the final result
    removed = ""  # the removed text that we might still want to add
    for op, text in _diff(a, b):
        if op == 0:  # equality
            if removed:
                textdiff += _pango_spans(delete_attr, removed)
                removed = ""
            textdiff += _escape_entities(text)
        elif op == 1:  # insertion
            if removed:
                # this is part of a substitution, not a plain insertion. We
                # will format this differently.
                len_text = len(text)
                len_removed = len(removed)
                # if the new insertion is big enough (will draw attention) or
                # the removed part is not much bigger than the insertion we
                # can give a subtle highlighting for mostly case differences:
                if (len_text > 5 or len_removed < len_text + 2) and removed.lower().endswith(
                    text.lower()
                ):
                    # a more subtle replace highlighting, since only case differs
                    textdiff += _pango_spans(replace_attr_add_case, text)
                else:
                    # Replacement. We only show the deleted part of the
                    # replacement if it is much longer than the new insertion
                    # and not alphanumeric (to draw attention):
                    if len_text < 3 and len_removed > 2 * len_text and not removed.isalpha():
                        textdiff += _pango_spans(delete_attr, removed)
                    textdiff += _pango_spans(replace_attr_add, text)
                removed = ""
            else:
                # plain insertion
                textdiff += _pango_spans(insert_attr, text)
        elif op == -1:  # deletion
            removed = text
    if removed:
        textdiff += _pango_spans(delete_attr, removed)
    return textdiff
