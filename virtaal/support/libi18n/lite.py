#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Lite catalogs: Virtaal's own translations of a library's messages
for languages the library doesn't fully translate (po/lite/<domain>/
<lang>.po), shipped merged into the library's own upstream catalog -
upstream's translation wins, lite only fills the messages upstream
lacks. A lite catalog alone would hide every other upstream message,
since a gettext domain is bound to one directory.

Kept free of virtaal.common imports so setup.py can use it at build
time.
"""

import os
import re
import struct

MO_MAGIC = 0x950412DE

# The GI namespace whose install prefix holds each library's catalogs.
LIBRARY_NAMESPACES = {
    "gtk30": "Gtk",
    "glib20": "GLib",
    "gtkspell3": "GtkSpell",
    "gtk-mac-integration": "GtkosxApplication",
}
# libgettextpo's messages (the "msgfmt" check), which isn't a GI library.
GETTEXT_TOOLS = "gettext-tools"
LIBRARY_DOMAINS = tuple(LIBRARY_NAMESPACES) + (GETTEXT_TOOLS,)


def library_locale_dir(namespace):
    """share/locale/ under the install prefix of a GI namespace's
    typelib, or None if it isn't installed."""
    try:
        import gi

        if namespace in ("Gtk", "GtkSpell"):
            gi.require_version("Gtk", "3.0")
            gi.require_version(namespace, "3.0")
        elif namespace == "GtkosxApplication":
            gi.require_version(namespace, "1.0")
        __import__("gi.repository." + namespace)
        from gi import _gi

        path = _gi.Repository.get_default().get_typelib_path(namespace)
    except (ImportError, ValueError):
        return None
    while path and os.path.dirname(path) != path:
        path = os.path.dirname(path)
        locale_dir = os.path.join(path, "share", "locale")
        if os.path.isdir(locale_dir):
            return locale_dir
    return None


def find_libintl():
    """The libintl library for ctypes.CDLL(), or None for gettext built
    into the C library, as glibc's is and GTK uses there. Saves
    find_library() running ldconfig, gcc and ld each start."""
    try:
        if os.confstr("CS_GNU_LIBC_VERSION"):
            return None
    except (AttributeError, ValueError, OSError):
        pass
    import ctypes.util

    return ctypes.util.find_library("intl")


def _libintl_default_dir(domain):
    """Where libintl looks for domain's catalogs unless told
    otherwise, or None."""
    import ctypes

    try:
        name = find_libintl()
        libintl = ctypes.CDLL(name) if name else ctypes.CDLL(None)
        bindtextdomain = libintl.bindtextdomain
    except (OSError, AttributeError):
        return None
    bindtextdomain.restype = ctypes.c_char_p
    bindtextdomain.argtypes = [ctypes.c_char_p, ctypes.c_char_p]
    path = bindtextdomain(domain.encode("ascii"), None)
    return os.fsdecode(path) if path else None


def upstream_locale_dir(domain):
    """share/locale/ holding a library domain's own catalogs on this
    host, or None."""
    if domain in LIBRARY_NAMESPACES:
        return library_locale_dir(LIBRARY_NAMESPACES[domain])
    if domain == GETTEXT_TOOLS:
        return _libintl_default_dir(domain)
    return None


def _charset(header):
    match = re.search(r"charset=([\w-]+)", header)
    return match.group(1) if match else "utf-8"


def read_mo(path):
    """{original: translation} from a .mo file, header (original "")
    included. Originals keep any msgctxt in front, separated by \\x04,
    and any msgid_plural after, separated by \\0. Revision 1's extra
    system-dependent strings are left out."""
    with open(path, "rb") as f:
        data = f.read()
    order = "<" if struct.unpack("<I", data[:4])[0] == MO_MAGIC else ">"
    count, originals, translations = struct.unpack(order + "III", data[8:20])
    raw = {}
    for i in range(count):
        olength, ooffset = struct.unpack(
            order + "II", data[originals + 8 * i : originals + 8 * i + 8]
        )
        tlength, toffset = struct.unpack(
            order + "II", data[translations + 8 * i : translations + 8 * i + 8]
        )
        raw[data[ooffset : ooffset + olength]] = data[toffset : toffset + tlength]
    charset = _charset(raw.get(b"", b"").decode("ascii", "replace"))
    return {key.decode(charset): value.decode(charset) for key, value in raw.items()}


def read_lite_po(path):
    """{original: translation} of a lite .po file's translated
    messages, header (original "") included, keyed as read_mo() keys
    them."""
    from translate.storage import pypo

    with open(path, "rb") as f:
        store = pypo.pofile(f)
    messages = {}
    for unit in store.units:
        if unit.isheader():
            messages[""] = str(unit.target)
            continue
        if not unit.istranslated():
            continue
        context = unit.getcontext()
        prefix = context + "\x04" if context else ""
        if unit.hasplural():
            messages[prefix + "\0".join(unit.source.strings)] = "\0".join(unit.target.strings)
        else:
            messages[prefix + str(unit.source)] = str(unit.target)
    return messages


def write_mo(path, messages):
    """Writes {original: translation} as a UTF-8 .mo file."""
    keys = sorted(messages)
    strings = [k.encode("utf-8") for k in keys] + [messages[k].encode("utf-8") for k in keys]
    originals_table = 7 * 4
    position = originals_table + 16 * len(keys)
    entries = []
    for string in strings:
        entries.append(struct.pack("<II", len(string), position))
        position += len(string) + 1
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(
            struct.pack(
                "<7I",
                MO_MAGIC,
                0,
                len(keys),
                originals_table,
                originals_table + 8 * len(keys),
                0,
                0,
            )
        )
        f.write(b"".join(entries))
        f.write(b"".join(string + b"\0" for string in strings))


def mismatched_catalogs(datas, mo_files):
    """[(destination, bundled source, our source)] for each of our
    catalogs (mo_files: (source, destination dir) pairs, as a PyInstaller
    spec's datas list them) that a PyInstaller datas TOC
    ((destination, source, typecode) entries) bundles from somewhere
    else - e.g. GTK's own copy, which its PyInstaller hook collects at
    the same destination as a merged lite catalog."""
    ours = {
        os.path.normpath(os.path.join(dest_dir, os.path.basename(source))): source
        for source, dest_dir in mo_files
    }
    return [
        (dest, source, ours[os.path.normpath(dest)])
        for dest, source, _typecode in datas
        if os.path.normpath(dest) in ours
        and os.path.normpath(source) != os.path.normpath(ours[os.path.normpath(dest)])
    ]


# Catalogs a frozen build never reads: atk10 (GTK3 has no accessibility
# bridge on Windows or macOS), gdk-pixbuf (image loader errors), and
# every pycountry domain except
# the language, language family, country and script names translate_compat
# translates.
UNUSED_DOMAINS = ("atk10", "gdk-pixbuf")
PYCOUNTRY_DOMAINS = ("iso639-3", "iso639-5", "iso3166-1", "iso15924")


def is_unused_catalog(dest):
    """Whether a PyInstaller datas destination is a catalog or pycountry
    database a frozen build never reads."""
    parts = os.path.normpath(dest).split(os.sep)
    if parts[:2] == ["pycountry", "databases"] and parts[-1].endswith(".json"):
        return parts[-1][: -len(".json")] not in PYCOUNTRY_DOMAINS
    if not parts[-1].endswith(".mo"):
        return False
    domain = parts[-1][: -len(".mo")]
    if parts[0] == "pycountry":
        return domain not in PYCOUNTRY_DOMAINS
    return domain in UNUSED_DOMAINS


def read_linguas(path):
    """The languages a LINGUAS file lists, comments aside."""
    with open(path, encoding="utf-8") as f:
        return [line.split("#")[0].strip() for line in f if line.split("#")[0].strip()]


def listed_catalogs(root):
    """PyInstaller datas entries for the catalogs under root/mo/ that
    po/LINGUAS (virtaal.mo) and po/LINGUAS-lite list. A catalog left in
    mo/ by a language since dropped from either list isn't one."""
    listed = {(lang, "virtaal") for lang in read_linguas(os.path.join(root, "po", "LINGUAS"))}
    listed |= {
        tuple(reversed(entry.split("/")))
        for entry in read_linguas(os.path.join(root, "po", "LINGUAS-lite"))
    }
    mo_dir = os.path.join(root, "mo")
    return sorted(
        (
            os.path.join(mo_dir, lang, domain + ".mo"),
            os.path.join("share", "locale", lang, "LC_MESSAGES"),
        )
        for lang, domain in listed
        if os.path.isfile(os.path.join(mo_dir, lang, domain + ".mo"))
    )


def bundle_languages(languages):
    """The locale directories a frozen build bundles library catalogs
    from: each language, and the one gettext falls back to for it (pt
    for pt_BR, sr for sr@latin)."""
    return sorted(set(languages) | {re.split(r"[_@]", lang)[0] for lang in languages})


def _destination(lang, domain):
    return os.path.normpath(os.path.join("share", "locale", lang, "LC_MESSAGES", domain + ".mo"))


def expected_catalogs(languages, mo_files, domains=("gtk30", "glib20")):
    """The catalogs (destinations, as a PyInstaller datas TOC names them)
    a frozen build of languages must bundle: virtaal.mo for each, and
    each of domains' catalogs where this build host's library has one
    for that exact language or mo_files merges a lite one."""
    ours = {
        os.path.normpath(os.path.join(dest_dir, os.path.basename(source)))
        for source, dest_dir in mo_files
    }
    upstream = {domain: library_locale_dir(LIBRARY_NAMESPACES[domain]) for domain in domains}
    expected = set()
    for lang in languages:
        expected.add(_destination(lang, "virtaal"))
        for domain in domains:
            dest = _destination(lang, domain)
            locale_dir = upstream[domain]
            if dest in ours or (
                locale_dir
                and os.path.isfile(os.path.join(locale_dir, lang, "LC_MESSAGES", domain + ".mo"))
            ):
                expected.add(dest)
    return expected


def missing_catalogs(datas, expected):
    """The expected_catalogs() destinations a PyInstaller datas TOC
    ((destination, source, typecode) entries) lacks."""
    bundled = {os.path.normpath(dest) for dest, _source, _typecode in datas}
    return sorted(expected - bundled)


def merge(upstream_mo, lite_po, out_mo):
    """Writes out_mo: upstream_mo's messages (if it exists) with
    lite_po's translations (if it exists) filling only what upstream
    doesn't translate. Upstream's header, and so its Plural-Forms,
    wins."""
    messages = {}
    if lite_po and os.path.isfile(lite_po):
        messages = {k: v for k, v in read_lite_po(lite_po).items() if v}
    if upstream_mo and os.path.isfile(upstream_mo):
        messages.update({k: v for k, v in read_mo(upstream_mo).items() if v})
    header = messages.get("", "Content-Type: text/plain; charset=UTF-8\n")
    messages[""] = re.sub(r"charset=[\w-]+", "charset=UTF-8", header)
    write_mo(out_mo, messages)
