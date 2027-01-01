#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""translate-toolkit 3.18+ takes a TMX unit's source from the tuv in the
header's srclang and gives None when no tuv has it, so a Trados
Workbench export with srclang EN-GB and tuvs in EN-US opened as an empty
file (#4626). Such a unit's first tuv is its source here, as in
translate-toolkit 3.17 and earlier and in Virtaal's TM import.

TMX 1.1 and 1.2 give a tuv's language as lang, which 1.3 replaced with
xml:lang; translate-toolkit reads only xml:lang, so none of such a
file's tuvs had a language: a translation looked up by language wasn't
found, and the TM import put every translation under one language or
refused the file (#4726). Reading turns lang into xml:lang, and saving
puts lang back."""

from translate.misc.xml_helpers import XML_NS
from translate.storage import tmx

_XML_LANG = '{%s}lang' % XML_NS

_get_source_dom = tmx.tmxunit.get_source_dom


def get_source_dom(self):
    node = _get_source_dom(self)
    if node is None:
        node = next(iter(self.getlanguageNodes()), None)
    return node


tmx.tmxunit.get_source_dom = get_source_dom
tmx.tmxunit.source_dom = property(get_source_dom, tmx.tmxunit.set_source_dom)


def _rename(node, old, new):
    """Rename C{node}'s attribute C{old} to C{new}, in its place."""
    items = [(new if key == old else key, value) for key, value in node.attrib.items()]
    node.attrib.clear()
    for key, value in items:
        node.set(key, value)


def _tuvs(store):
    return store.document.getroot().iter(store.namespaced(tmx.tmxunit.languageNode))


def _inherited(self, name):
    """tmxfile's own C{name}, else its base class's as patched now: looked
    up at each call, so lisa_compat's patches apply whatever the order
    the two were imported in."""
    own = _OWN.get(name)
    if own is not None:
        return own.__get__(self)
    return getattr(super(tmx.tmxfile, self), name)


_OWN = {name: tmx.tmxfile.__dict__.get(name) for name in ('parse', 'serialize')}


def parse(self, xml):
    _inherited(self, 'parse')(xml)
    self._tuv_lang = False
    for tuv in _tuvs(self):
        if tuv.get('lang') is not None and tuv.get(_XML_LANG) is None:
            _rename(tuv, 'lang', _XML_LANG)
            self._tuv_lang = True


def serialize(self, out):
    """Save a file that gave languages as lang with lang, new tuvs too."""
    if not getattr(self, '_tuv_lang', False):
        return _inherited(self, 'serialize')(out)
    renamed = [
        tuv for tuv in _tuvs(self) if tuv.get('lang') is None and tuv.get(_XML_LANG) is not None
    ]
    for tuv in renamed:
        _rename(tuv, _XML_LANG, 'lang')
    try:
        return _inherited(self, 'serialize')(out)
    finally:
        for tuv in renamed:
            _rename(tuv, 'lang', _XML_LANG)


tmx.tmxfile.parse = parse
tmx.tmxfile.serialize = serialize
