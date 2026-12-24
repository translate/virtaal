#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Patches for translate.storage.ts2: Qt length variants.

A Qt translation can hold several length variants, longest first:
<translation variants="yes"><lengthvariant>...</lengthvariant>...
(or the same inside each <numerusform> of a plural). tsunit reads such
a target as empty (only the whitespace between the variants), and
setting the target replaces every variant with one plain text
(translate/virtaal#4936).

Here a variants target reads as its first variant, and setting it
changes only the first variant's text, keeping the others.

Text is read and written with translate-toolkit's own helpers where it
has them (3.21.4+), so a <byte> element (a character XML can't hold)
stays part of the text."""

from lxml import etree
from translate.misc.multistring import multistring
from translate.misc.xml_helpers import safely_set_text
from translate.storage import ts2

_target = vars(ts2.tsunit).get('_virtaal_original_target', ts2.tsunit.target)
_read_text = getattr(ts2, '_read_text', lambda node: node.text)
_write_text = getattr(ts2, '_write_text', safely_set_text)


def _has_variants(node):
    return node.get('variants') == 'yes'


def _text(unit, node):
    if not _has_variants(node):
        return _read_text(node) or ''
    first = node.find(unit.namespaced('lengthvariant'))
    if first is None:
        return ''
    return _read_text(first) or ''


def _write(node, text):
    # A text node's only children are <byte> elements, rewritten here.
    for child in list(node):
        node.remove(child)
    _write_text(node, text or '')


def _set_text(unit, node, text):
    if not _has_variants(node):
        _write(node, text)
        return
    first = node.find(unit.namespaced('lengthvariant'))
    if first is None:
        first = etree.SubElement(node, unit.namespaced('lengthvariant'))
    _write(first, text)


def _forms(unit, node):
    return node.findall(unit.namespaced('numerusform'))


def _get_target(self):
    node = self._gettargetnode()
    if self.hasplural():
        return multistring([_text(self, form) for form in _forms(self, node)])
    return _text(self, node)


def _set_target(self, target):
    node = self._gettargetnode()
    forms = _forms(self, node) if self.hasplural() else [node]
    if isinstance(target, multistring):
        strings = target.strings
    elif isinstance(target, list):
        strings = target
    else:
        strings = [target]
    if not any(_has_variants(form) for form in forms) or (
        not self.hasplural() and len(strings) > 1
    ):
        _target.fset(self, target)
        return
    self._rich_target = None
    if self.target == target:
        return
    if not self.hasplural():
        _set_text(self, node, strings[0] if strings else '')
        return
    for form, string in zip(forms, strings):
        _set_text(self, form, string)
    for string in strings[len(forms) :]:
        _write(etree.SubElement(node, self.namespaced('numerusform')), string)
    for form in forms[len(strings) :]:
        node.remove(form)


ts2.tsunit.target = property(_get_target, _set_target)
ts2.tsunit._virtaal_original_target = _target
