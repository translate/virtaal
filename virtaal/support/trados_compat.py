#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""translate-toolkit's factory opens Virtaal's read-only Trados readers:
.sdltm translation memories, .sdltb termbases and MultiTerm XML (.xml
whose content is a MultiTerm export), and Microsoft's UI strings
glossaries (.csv, or a .zip of them). The factory can only name classes
inside translate.storage, so its getclass() is wrapped.

translate-toolkit reads a Trados Workbench .txt export but keeps its RTF
codes ({\\cs6\\f1 ...}, \\{, \\'e9) in the text and gives the file no
languages; here the codes are stripped and the store takes the
languages of its first unit's segments."""

import os
import re

from translate.storage import factory

from virtaal.support import ms_glossary
from virtaal.support.multiterm import MultiTermXmlFile, SdltbFile, is_multiterm_xml
from virtaal.support.sdltm import SdltmFile

_CLASSES = {"sdltm": SdltmFile, "sdltb": SdltbFile}

# (name, extensions) of the files each chooser offers beyond
# translate-toolkit's supported_files(). The names are in
# devsupport/tmp_strings.py.
TM_IMPORT_FORMATS = [
    (SdltmFile.Name, SdltmFile.Extensions),
    (MultiTermXmlFile.Name, MultiTermXmlFile.Extensions),
    (ms_glossary.MicrosoftGlossaryFile.Name, ms_glossary.MicrosoftGlossaryFile.Extensions),
]
TERMINOLOGY_FORMATS = [
    (MultiTermXmlFile.Name, MultiTermXmlFile.Extensions),
    (SdltbFile.Name, SdltbFile.Extensions),
]


def _head(storefile, size=2048):
    if isinstance(storefile, (str, os.PathLike)):
        try:
            with open(storefile, "rb") as f:
                return f.read(size)
        except OSError:
            return b""
    try:
        position = storefile.tell()
        head = storefile.read(size)
        storefile.seek(position)
    except (AttributeError, OSError, ValueError):
        return b""
    return head if isinstance(head, bytes) else b""


def _trados_class(storefile, ignore):
    if isinstance(storefile, (str, os.PathLike)):
        name = os.fspath(storefile)
    else:
        name = getattr(storefile, "name", None)
        if not isinstance(name, str):
            return None
    if ignore and name.endswith(ignore):
        name = name[: -len(ignore)]
    ext = os.path.splitext(name)[1][1:].lower()
    if ext in _CLASSES:
        return _CLASSES[ext]
    if ext == "xml" and is_multiterm_xml(_head(storefile)):
        return MultiTermXmlFile
    if ext == "csv" and ms_glossary.is_glossary_csv(_head(storefile, ms_glossary.HEAD_SIZE)):
        return ms_glossary.MicrosoftGlossaryFile
    if ext == "zip" and ms_glossary.is_glossary_zip(storefile):
        return ms_glossary.MicrosoftGlossaryFile
    return None


_getclass = factory.getclass


def getclass(
    storefile,
    localfiletype=None,
    ignore=None,
    classes=None,
    classes_str=None,
    hiddenclasses=None,
):
    # getobject() passes the factory's own table on.
    if localfiletype is None and not classes and classes_str in (None, factory._classes_str):
        storeclass = _trados_class(storefile, ignore)
        if storeclass is not None:
            return storeclass
    return _getclass(storefile, localfiletype, ignore, classes, classes_str, hiddenclasses)


factory.getclass = getclass


_RTF_TOKEN = re.compile(r"\\'([0-9a-fA-F]{2})|\\u(-?\d+) ?|\\([{}\\])|\\([a-zA-Z]+)(-?\d+)? ?|[{}]")
_RTF_WHITESPACE = {"tab": "\t", "line": "\n", "par": "\n"}
_SURROGATE_PAIR = re.compile("[\ud800-\udbff][\udc00-\udfff]")


def rtf_to_text(text, escapes=None):
    """C{text} from a Workbench segment with its RTF codes stripped:
    groups and control words dropped, escaped characters kept. A \\uN
    character's fallback (one character, or as many as \\ucN says) is
    dropped."""
    escapes = escapes or {}
    for escape in ("\\~", "\\-", "\\_"):
        if escape in escapes:
            text = text.replace(escape, escapes[escape])
    parts = []
    fallback = 1
    skip = 0
    position = 0
    for match in _RTF_TOKEN.finditer(text):
        plain = text[position : match.start()]
        dropped = min(skip, len(plain))
        parts.append(plain[dropped:])
        skip -= dropped
        position = match.end()
        hex_byte, unicode_char, escaped, word, parameter = match.groups()
        if unicode_char:
            parts.append(chr(int(unicode_char) % 0x10000))
            skip = fallback
        elif hex_byte or escaped:
            if skip:
                skip -= 1
            elif hex_byte:
                parts.append(bytes([int(hex_byte, 16)]).decode("cp1252", "replace"))
            else:
                parts.append(escaped)
        elif word == "uc" and parameter:
            fallback = int(parameter)
        elif word:
            parts.append(escapes.get("\\" + word, _RTF_WHITESPACE.get(word, "")))
    parts.append(text[position:][skip:])
    # A character beyond U+FFFF comes as two \uN, a UTF-16 surrogate pair.
    return _SURROGATE_PAIR.sub(
        lambda pair: pair.group().encode("utf-16-le", "surrogatepass").decode("utf-16-le"),
        "".join(parts),
    )


try:
    from translate.storage import trados
except ImportError:
    # translate-toolkit 3.17 reads Workbench files with BeautifulSoup.
    trados = None

if trados is not None:
    _rtf_escapes = trados.RTF_ESCAPES

    def unescape(text):
        # translate-toolkit 3.17 keeps the line end.
        return rtf_to_text(text, _rtf_escapes).rstrip("\r\n")

    trados.unescape = unescape

    def _segment_languages(unit):
        element = getattr(unit, "_element", None)
        if element is not None:
            return [seg.get("l") for seg in element.xpath(".//seg")]
        soup = getattr(unit, "_soup", None)
        if soup is not None:
            return [seg.get("l") for seg in soup.findAll("seg")]
        return []

    _parse = trados.TradosTxtTmFile.parse

    def parse(self, input):
        _parse(self, input)
        if self.units:
            languages = _segment_languages(self.units[0])
            if len(languages) >= 2 and all(languages[:2]):
                self.sourcelanguage, self.targetlanguage = languages[:2]

    trados.TradosTxtTmFile.parse = parse
    TM_IMPORT_FORMATS.append((trados.TradosTxtTmFile.Name, trados.TradosTxtTmFile.Extensions))
