#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Read the translation memory of Poedit 2 and later.

Poedit keeps it as a Lucene index written by Lucene++, in Lucene 3.0's
file format. Only what reading every stored entry once needs is read:
the newest segments_N file, each segment's field names (.fnm), stored
fields (.fdx/.fdt, in a compound file or not, in the segment's own doc
store or a shared one) and deletions (.del). The terms, postings and
norms used for searching are never read.

Each document holds the fields Poedit's transmem.cpp writes: uuid, v,
created, srclang, lang, source and trans. A document with no "v" comes
from Poedit before 1.8, which stored C-escaped text.
"""

import mmap
import os
import re
import struct
import zlib
from collections import namedtuple

# SegmentInfos.FORMAT_DIAGNOSTICS: Lucene 2.9 and 3.0, the only format
# Lucene++ writes.
SEGMENTS_FORMAT = -9
# FieldInfos.FORMAT_START (2.9 and later).
FIELD_INFOS_FORMAT = -2
# FieldsWriter.FORMAT_LUCENE_3_0_NO_COMPRESSED_FIELDS.
STORED_FIELDS_FORMAT = 2

FIELDS = frozenset(("uuid", "v", "created", "srclang", "lang", "source", "trans"))
REQUIRED_FIELDS = ("srclang", "lang", "source", "trans")

_FIELD_IS_BINARY = 0x2
_FIELD_IS_COMPRESSED = 0x4
# SegmentInfo.YES / NO; CHECK_DIR (0) only appears in pre-2.1 indexes.
_YES = 1
_NO = -1

_SEGMENTS_FILE = re.compile(r"segments_([0-9a-z]+)")
_SEGMENT_NAME = re.compile(r"_[0-9a-z]+")
_C_ESCAPES = {
    "a": "\a",
    "b": "\b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    '"': '"',
    "'": "'",
    "?": "?",
}

Entry = namedtuple("Entry", "source_lang target_lang source target uuid")


class PoeditTMError(Exception):
    """The folder isn't a Poedit translation memory this module can read."""


class _Input:
    """A Lucene IndexInput over the bytes of one file."""

    def __init__(self, data, name, start=0, end=None):
        self.data = data
        self.name = name
        self.start = start
        self.end = len(data) if end is None else end
        self.pos = start

    def __len__(self):
        return self.end - self.start

    def seek(self, offset):
        if not 0 <= offset <= len(self):
            raise PoeditTMError("%s: offset %d is past the end" % (self.name, offset))
        self.pos = self.start + offset

    def tell(self):
        return self.pos - self.start

    def read_bytes(self, count):
        if count < 0 or self.pos + count > self.end:
            raise PoeditTMError("%s: unexpected end of file" % self.name)
        value = self.data[self.pos : self.pos + count]
        self.pos += count
        return value

    def read_byte(self):
        return self.read_bytes(1)[0]

    def read_int(self):
        return struct.unpack(">i", self.read_bytes(4))[0]

    def read_long(self):
        return struct.unpack(">q", self.read_bytes(8))[0]

    def read_vint(self):
        """A VInt as Lucene++ reads it: the low 32 bits, signed."""
        value = shift = 0
        while True:
            byte = self.read_byte()
            value |= (byte & 0x7F) << shift
            if not byte & 0x80:
                break
            shift += 7
            if shift > 28:
                raise PoeditTMError("%s: VInt longer than 5 bytes" % self.name)
        value &= 0xFFFFFFFF
        return value - (1 << 32) if value & 0x80000000 else value

    def read_string(self):
        length = self.read_vint()
        try:
            return self.read_bytes(length).decode("utf-8")
        except UnicodeDecodeError as e:
            raise PoeditTMError("%s: invalid UTF-8 in a string" % self.name) from e

    def read_map(self):
        return {self.read_string(): self.read_string() for _i in range(self.read_int())}


class _Folder:
    """The index folder's files, and those inside its compound files."""

    def __init__(self, path):
        self.path = path
        self._compound = {}
        self._maps = []

    def open(self, name):
        try:
            with open(os.path.join(self.path, name), "rb") as f:
                if not os.fstat(f.fileno()).st_size:
                    return _Input(b"", name)
                data = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
        except (OSError, ValueError) as e:
            raise PoeditTMError("can't read %s: %s" % (name, e)) from e
        self._maps.append(data)
        return _Input(data, name)

    def close(self):
        for data in self._maps:
            data.close()

    def open_in(self, compound_name, name):
        """The file C{name} inside the compound file C{compound_name}."""
        if compound_name not in self._compound:
            self._compound[compound_name] = _read_compound(self.open(compound_name))
        data, entries = self._compound[compound_name]
        if name not in entries:
            raise PoeditTMError("%s has no %s" % (compound_name, name))
        start, end = entries[name]
        return _Input(data, name, start, end)


def _read_compound(cfs):
    """The bytes of a compound file (.cfs/.cfx) and {name: (start, end)}."""
    offsets = []
    for _i in range(cfs.read_vint()):
        offset = cfs.read_long()
        offsets.append((offset, cfs.read_string()))
    entries = {}
    ends = [offset for offset, _name in offsets[1:]] + [len(cfs)]
    for (offset, name), end in zip(offsets, ends):
        if not cfs.tell() <= offset <= end <= len(cfs):
            raise PoeditTMError("%s: bad offset for %s" % (cfs.name, name))
        entries[name] = (offset, end)
    return cfs.data, entries


def _base36(number):
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    text = ""
    while True:
        number, digit = divmod(number, 36)
        text = digits[digit] + text
        if not number:
            return text


def _newest_segments_file(folder):
    generations = []
    try:
        names = os.listdir(folder.path)
    except OSError as e:
        raise PoeditTMError("can't list %s: %s" % (folder.path, e)) from e
    for name in names:
        match = _SEGMENTS_FILE.fullmatch(name)
        if match:
            generations.append((int(match.group(1), 36), name))
    if not generations:
        raise PoeditTMError("no segments file")
    return max(generations)[1]


def _read_segments(folder):
    """The segments of the newest commit, as dictionaries."""
    infos = folder.open(_newest_segments_file(folder))
    if len(infos) < 8:
        raise PoeditTMError("%s is too short" % infos.name)
    body = infos.data[: len(infos) - 8]
    infos.seek(len(infos) - 8)
    if infos.read_long() != zlib.crc32(body):
        raise PoeditTMError("%s: checksum mismatch" % infos.name)
    infos.seek(0)
    file_format = infos.read_int()
    if file_format != SEGMENTS_FORMAT:
        raise PoeditTMError("%s: unknown format %d" % (infos.name, file_format))
    infos.read_long()  # version
    infos.read_int()  # name counter
    segments = []
    for _i in range(infos.read_int()):
        segment = {"name": infos.read_string(), "docs": infos.read_int()}
        segment["del_gen"] = infos.read_long()
        segment["doc_store_offset"] = infos.read_int()
        if segment["doc_store_offset"] != -1:
            segment["doc_store"] = infos.read_string()
            segment["doc_store_compound"] = infos.read_byte() == _YES
        else:
            segment["doc_store"] = segment["name"]
            segment["doc_store_compound"] = False
        infos.read_byte()  # has a single norms file
        norm_gens = infos.read_int()
        for _j in range(max(norm_gens, 0)):
            infos.read_long()
        compound = struct.unpack("b", bytes([infos.read_byte()]))[0]
        segment["deleted"] = infos.read_int()
        infos.read_byte()  # has prox
        infos.read_map()  # diagnostics
        if compound not in (_YES, _NO) or segment["del_gen"] == 0:
            # Pre-2.1 ("check the folder") segments.
            raise PoeditTMError("%s: segment %s is too old" % (infos.name, segment["name"]))
        for name in (segment["name"], segment["doc_store"]):
            if not _SEGMENT_NAME.fullmatch(name):
                raise PoeditTMError("%s: bad segment name %r" % (infos.name, name))
        if segment["docs"] < 0 or not 0 <= segment["deleted"] <= segment["docs"]:
            raise PoeditTMError("%s: bad counts for %s" % (infos.name, segment["name"]))
        segment["compound"] = compound == _YES
        segments.append(segment)
    infos.read_map()  # commit user data
    if infos.tell() != len(infos) - 8:
        raise PoeditTMError("%s: unexpected data after the segments" % infos.name)
    return segments


def _field_names(fnm):
    file_format = fnm.read_vint()
    if file_format != FIELD_INFOS_FORMAT:
        raise PoeditTMError("%s: unknown format %d" % (fnm.name, file_format))
    names = []
    for _i in range(fnm.read_vint()):
        names.append(fnm.read_string())
        fnm.read_byte()  # indexed, term vectors, norms...
    unknown = set(names) - FIELDS
    if unknown:
        raise PoeditTMError("%s: unknown fields %s" % (fnm.name, ", ".join(sorted(unknown))))
    missing = [name for name in REQUIRED_FIELDS if name not in names]
    if missing:
        raise PoeditTMError("%s: no %s field" % (fnm.name, ", ".join(missing)))
    return names


def _deleted_docs(folder, segment):
    """A bit per document of the segment, set for a deleted one."""
    if segment["del_gen"] == -1:
        if segment["deleted"]:
            raise PoeditTMError("segment %s has deletions but no .del file" % segment["name"])
        return bytes((segment["docs"] >> 3) + 1)
    bits = folder.open("%s_%s.del" % (segment["name"], _base36(segment["del_gen"])))
    size = bits.read_int()
    if size == -1:
        # Sparse: gaps between the non-zero bytes.
        size = bits.read_int()
        count = bits.read_int()
        data = bytearray((size >> 3) + 1)
        index = seen = 0
        while seen < count:
            index += bits.read_vint()
            if not 0 <= index < len(data):
                raise PoeditTMError("%s: bad gap" % bits.name)
            data[index] = bits.read_byte()
            seen += bin(data[index]).count("1")
    else:
        count = bits.read_int()
        data = bits.read_bytes((size >> 3) + 1)
    if size != segment["docs"]:
        raise PoeditTMError("%s: %d documents, not %d" % (bits.name, size, segment["docs"]))
    if sum(bin(byte).count("1") for byte in data) != count or count != segment["deleted"]:
        raise PoeditTMError("%s: deletion counts differ" % bits.name)
    return data


def _stored_fields(folder, segment):
    """The .fdx and .fdt of the segment's documents."""
    store = segment["doc_store"]
    if segment["doc_store_offset"] != -1:
        if segment["doc_store_compound"]:
            return (folder.open_in(store + ".cfx", store + ".fdx"),
                    folder.open_in(store + ".cfx", store + ".fdt"))  # fmt: skip
    elif segment["compound"]:
        return (folder.open_in(store + ".cfs", store + ".fdx"),
                folder.open_in(store + ".cfs", store + ".fdt"))  # fmt: skip
    return folder.open(store + ".fdx"), folder.open(store + ".fdt")


def _unescape(text):
    """Undo the C escapes of Poedit before 1.8, as its UnescapeCString() does."""
    if "\\" not in text:
        return text
    out = []
    chars = iter(text)
    for char in chars:
        if char != "\\":
            out.append(char)
            continue
        escaped = next(chars, None)
        if escaped is None:
            out.append(char)
        else:
            out.append(_C_ESCAPES.get(escaped, char + escaped))
    return "".join(out)


def _segment_entries(folder, segment):
    if segment["compound"]:
        fnm = folder.open_in(segment["name"] + ".cfs", segment["name"] + ".fnm")
    else:
        fnm = folder.open(segment["name"] + ".fnm")
    names = _field_names(fnm)
    deleted = _deleted_docs(folder, segment)
    fdx, fdt = _stored_fields(folder, segment)
    for stream in (fdx, fdt):
        file_format = stream.read_int()
        if file_format != STORED_FIELDS_FORMAT:
            raise PoeditTMError("%s: unknown format %d" % (stream.name, file_format))
    first = max(segment["doc_store_offset"], 0)
    if (len(fdx) - 4) % 8 or (len(fdx) - 4) // 8 < first + segment["docs"]:
        raise PoeditTMError("%s: %d documents missing" % (fdx.name, segment["docs"]))
    for doc in range(segment["docs"]):
        if deleted[doc >> 3] & (1 << (doc & 7)):
            continue
        fdx.seek(4 + (first + doc) * 8)
        fdt.seek(fdx.read_long())
        fields = {}
        for _i in range(fdt.read_vint()):
            number = fdt.read_vint()
            if not 0 <= number < len(names):
                raise PoeditTMError("%s: unknown field number %d" % (fdt.name, number))
            bits = fdt.read_byte()
            if bits & _FIELD_IS_COMPRESSED:
                raise PoeditTMError("%s: compressed field" % fdt.name)
            if bits & _FIELD_IS_BINARY:
                raise PoeditTMError("%s: binary field %s" % (fdt.name, names[number]))
            fields[names[number]] = fdt.read_string()
        missing = [name for name in REQUIRED_FIELDS if name not in fields]
        if missing:
            raise PoeditTMError("%s: a document without %s" % (fdt.name, ", ".join(missing)))
        source, target = fields["source"], fields["trans"]
        if not fields.get("v"):
            source, target = _unescape(source), _unescape(target)
        yield Entry(fields["srclang"], fields["lang"], source, target, fields.get("uuid", ""))


def read_entries(path):
    """Yield an L{Entry} for every translation the Poedit translation
    memory in the folder C{path} holds.

    @raise PoeditTMError: for anything other than the index Poedit 2 and
        later write, or a damaged one."""
    folder = _Folder(path)
    try:
        for segment in _read_segments(folder):
            yield from _segment_entries(folder, segment)
    finally:
        folder.close()
