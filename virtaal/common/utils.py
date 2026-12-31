#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import functools
import locale
import re
import unicodedata

# Not strxfrm: on macOS it fails (EINVAL) for some letters, such as Å.
_strcoll_key = functools.cmp_to_key(lambda a, b: locale.strcoll(a, b))


# The combining accents NFKD splits off Latin, Greek and Cyrillic letters;
# other marks, such as Indic vowel signs and viramas, are letters' parts.
_ACCENTS = (
    (0x0300, 0x036F),
    (0x1AB0, 0x1AFF),
    (0x1DC0, 0x1DFF),
    (0x20D0, 0x20FF),
    (0xFE20, 0xFE2F),
)


def _is_accent(c):
    return any(low <= ord(c) <= high for low, high in _ACCENTS)


# Letters with a stroke or bar that NFKD doesn't split off their base.
_STROKED = str.maketrans('øØłŁđĐħĦŧŦƀƗɨ', 'oOlLdDhHtTbIi')


def _folded(text):
    decomposed = unicodedata.normalize('NFKD', text.translate(_STROKED))
    return ''.join(c for c in decomposed if not _is_accent(c)).casefold()


def _is_letter_part(c):
    return c.isalnum() or unicodedata.category(c).startswith('M')


def collation_key(text):
    """Sort key for names shown in a list: the locale's collation, or
    under the C locale, where that is code-point order, letters and digits
    first with case and accents ignored, then punctuation, then case."""
    if locale.setlocale(locale.LC_COLLATE).split('.')[0] in ('C', 'POSIX'):
        folded = _folded(text)
        return (''.join(c for c in folded if _is_letter_part(c)), folded, text)
    return (_strcoll_key(text), text)


_SURROGATE = re.compile('[\ud800-\udfff]')


def encodable(text):
    """C{text} with each surrogate as U+FFFD, the replacement character, so
    that UTF-8 can hold it: GTK, URLs and other programs take nothing else.
    A TS file's <byte value="xd800"/> reads as one (#5469). One character
    for one, so offsets still match C{text}."""
    return _SURROGATE.sub('\ufffd', text)


def get_bytes(string):
    if isinstance(string, str):
        return string.encode()
    return string


def path_from_file_uri(uri):
    """The local path a file:// URI names, %-escapes decoded.

    A URI GLib rejects (an unescaped %) keeps the path part as given."""
    from gi.repository import GLib

    from virtaal.common.platform import platform

    try:
        return GLib.filename_from_uri(uri)[0]
    except GLib.Error:
        path = uri[len('file://') :]
        if path[: len('localhost/')].lower() == 'localhost/':
            path = path[len('localhost') :]
        if platform.is_windows:
            path = path[1:]
        return path


def write_file_atomically(path, data):
    """Write data (bytes) to path through a temporary file in the same
    folder, so a failed write (a full disk) leaves no partial file and
    any existing one unchanged. The temporary name starts with a dot, so
    a folder scan by name or extension never picks it up. A new file is
    readable only by its owner; an existing one keeps its mode, and a
    read-only one is not replaced. A symlink's target is written. Raises
    OSError."""
    import os
    import stat
    import tempfile

    path = os.path.realpath(path)
    mode = None
    if os.path.exists(path):
        if not os.access(path, os.W_OK):
            raise PermissionError(f"{path!r} is read-only")
        mode = stat.S_IMODE(os.stat(path).st_mode)
    folder, name = os.path.split(path)
    fd, tmp = tempfile.mkstemp(dir=folder or '.', prefix='.' + name + '.', suffix='.tmp')
    try:
        # Write through mkstemp's own descriptor: reopening tmp by name
        # could follow something swapped in at that name meanwhile.
        with open(fd, 'wb') as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
