#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""The reader of Poedit's translation memory, against the indexes in
devsupport/testfiles/poedit-tm: written by Poedit 2.3 and 3.4 from af.po
and pt_BR.po there, and by Lucene++ in layouts and documents those
don't show."""

import json
import os
import shutil
import struct
import zlib

import pytest

from virtaal.support import poedittm

SAMPLES = os.path.join(
    os.path.dirname(__file__), '..', '..', 'devsupport', 'testfiles', 'poedit-tm'
)


def _sample(*parts):
    return os.path.join(SAMPLES, *parts)


def _entries(path):
    return [tuple(entry[:4]) for entry in poedittm.read_entries(path)]


def _texts(path):
    return [(source, target) for _s, _t, source, target in _entries(path)]


def _copy(tmp_path, *parts):
    path = str(tmp_path / 'TranslationMemory')
    shutil.copytree(_sample(*parts), path)
    return path


def _segments_file(path):
    (name,) = [name for name in os.listdir(path) if name.startswith('segments_')]
    return os.path.join(path, name)


def _rewrite_segments(path, change):
    """Change the segments file's body and give it a matching checksum."""
    filename = _segments_file(path)
    with open(filename, 'rb') as f:
        body = f.read()[:-8]
    body = change(body)
    with open(filename, 'wb') as f:
        f.write(body + struct.pack('>q', zlib.crc32(body)))


def _listings():
    """Each sample's listing by Lucene++ (lucene-dump.cpp), but the
    escaped one's, which lists the text as stored."""
    for folder, _dirs, names in sorted(os.walk(SAMPLES)):
        for name in sorted(names):
            if name.endswith('.json') and name != 'escaped.json':
                yield os.path.relpath(os.path.join(folder, name), SAMPLES)


LISTINGS = list(_listings())


def test_every_sample_has_a_listing():
    assert len(LISTINGS) == 3 + 4 + 4


@pytest.mark.parametrize('listing', LISTINGS)
def test_reads_every_document_lucene_does(listing):
    with open(_sample(listing), encoding='utf-8') as f:
        expected = [tuple(document) for document in json.load(f)]

    entries = list(poedittm.read_entries(_sample(listing[: -len('.json')])))

    assert [tuple(entry) for entry in entries] == expected


# What Poedit stores from af.po: finished translations only, without
# their context; a two-form plural as two entries.

AF_STORED = [
    ('Open the file', 'Maak die lêer oop'),
    ('Close', 'Sluit'),
    ('Close', 'Naby'),
    ('%d file was copied', '%d lêer is gekopieer'),
    ('%d files were copied', '%d lêers is gekopieer'),
    (
        'The first line\nThe second line\tafter a tab',
        "Die eerste reël\nDie tweede reël\tná 'n oortjie",
    ),
    ('Saved %s to the disk', '%s is op die skyf gestoor'),
    ('Keep    the spacing', 'Behou    die spasiëring'),
    ('Café ☕ naïve and smiling 🙂', 'Kafee ☕ naïef en glimlaggend 🙂'),
    ('Resume\u0301 with a combining accent', "Re\u0301sume\u0301 met 'n kombinerende aksent"),
    ('Identical text', 'Identical text'),
    ('Rename the folder', 'Hernoem die vouer'),
    ('Remove this entry later', 'Verwyder hierdie inskrywing later'),
]
# msgfmt -c fails it: Poedit 2.3 checks the file when it opens it, an
# import in 3.4 doesn't.
AF_FAILING_CHECK = ('Copied %s of %d', '%s gekopieer')


def test_poedit_2_3_stores_the_finished_translations_of_a_saved_file():
    path = _sample('poedit-2.3', 'af-saved')

    assert {entry[:2] for entry in _entries(path)} == {('en', 'af')}
    assert _texts(path) == AF_STORED


def test_poedit_3_4_stores_nothing_from_saving_a_file():
    assert _entries(_sample('poedit-3.4', 'af-saved')) == []


def test_poedit_3_4_stores_the_finished_translations_of_an_imported_file():
    path = _sample('poedit-3.4', 'af-imported')

    assert {entry[:2] for entry in _entries(path)} == {('en', 'af')}
    assert _texts(path) == AF_STORED[:11] + [AF_FAILING_CHECK] + AF_STORED[11:]


@pytest.mark.parametrize('version', ['poedit-2.3', 'poedit-3.4'])
def test_poedit_keeps_a_retyped_and_a_removed_translation(version):
    texts = _texts(_sample(version, 'af-edited'))

    assert ('Rename the folder', 'Hernoem die vouer') in texts
    assert ('Rename the folder', 'Herbenoem die vouer') in texts
    assert ('Remove this entry later', 'Verwyder hierdie inskrywing later') in texts
    assert len(texts) == len(set(texts))


def test_poedit_3_4_replaces_a_translation_typed_again():
    texts = _texts(_sample('poedit-3.4', 'merged'))

    assert texts.count(('Show the table', 'Mostrar mesa')) == 1
    assert ('Show the table', 'Exibir mesa') in texts


# Lucene++ writing Poedit's fields (lucene-variants.cpp).


def test_reads_segments_kept_as_separate_files():
    path = _sample('lucene++-3.0.9', 'noncompound')
    assert not [name for name in os.listdir(path) if name.endswith('.cfs')]

    assert _entries(path) == [
        ('en', 'af', 'Open the file', 'Maak die lêer oop'),
        ('en', 'de', 'Smiling 🙂', 'Lächelnd 🙂'),
        ('en', 'af', 'Save the file', 'Stoor die lêer'),
    ]


@pytest.mark.parametrize('layout', ['shared-docstore', 'shared-docstore-noncompound'])
def test_reads_segments_that_share_a_doc_store(layout):
    assert _texts(_sample('lucene++-3.0.9', layout)) == [
        ('Message 1', 'Boodskap 1'),
        ('Message 2', 'Boodskap 2'),
        ('Message 4', 'Boodskap 4'),
        ('Message 5', 'Boodskap 5'),
    ]


def test_skips_documents_deleted_in_a_sparse_del_file():
    path = _sample('lucene++-3.0.9', 'sparse-deletions')
    (del_file,) = [name for name in os.listdir(path) if name.endswith('.del')]
    with open(os.path.join(path, del_file), 'rb') as f:
        assert f.read(4) == b'\xff\xff\xff\xff'  # d-gaps

    sources = [source for source, _target in _texts(path)]

    assert len(sources) == 398
    assert 'Message 7' not in sources
    assert 'Message 250' not in sources
    assert sources[:8] == ['Message %d' % i for i in (0, 1, 2, 3, 4, 5, 6, 8)]


def test_unescapes_the_text_of_poedit_before_1_8():
    assert _texts(_sample('lucene++-3.0.9', 'escaped')) == [
        ('First line\nSecond line', 'Eerste reël\nTweede reël'),
        ('Say "hi"\tand \\ go\\q', 'Sê "hallo"\ten \\ gaan\\q'),
        # Has "v": stored as is.
        ('Ends with \\', 'Eindig met \\'),
    ]


@pytest.mark.parametrize(
    'stored, text',
    [
        ('No escapes', 'No escapes'),
        ('Ends with \\', 'Ends with \\'),
        ('\\a\\b\\f\\r\\v\\?\\\'', '\a\b\f\r\v?\''),
    ],
)
def test_unescapes_as_poedit_does(stored, text):
    assert poedittm._unescape(stored) == text


# Indexes it refuses.


def test_refuses_a_folder_without_an_index(tmp_path):
    with pytest.raises(poedittm.PoeditTMError, match='no segments file'):
        list(poedittm.read_entries(str(tmp_path)))


def test_refuses_a_missing_folder(tmp_path):
    with pytest.raises(poedittm.PoeditTMError, match="can't list"):
        list(poedittm.read_entries(str(tmp_path / 'missing')))


@pytest.mark.parametrize('file_format', [-8, -10, -11, 1])
def test_refuses_another_lucene_version(tmp_path, file_format):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    _rewrite_segments(path, lambda body: struct.pack('>i', file_format) + body[4:])

    with pytest.raises(poedittm.PoeditTMError, match='unknown format %d' % file_format):
        list(poedittm.read_entries(path))


def test_refuses_a_segment_name_that_is_a_path(tmp_path):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    _rewrite_segments(path, lambda body: body.replace(b'\x02_0', b'\x02..', 1))

    with pytest.raises(poedittm.PoeditTMError, match="bad segment name '..'"):
        list(poedittm.read_entries(path))


@pytest.mark.parametrize(
    'change, error',
    [
        (lambda body: body + b'\0', 'unexpected data after the segments'),
        (lambda body: body[:4], 'unexpected end of file'),
    ],
)
def test_refuses_a_segments_file_of_another_length(tmp_path, change, error):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    _rewrite_segments(path, change)

    with pytest.raises(poedittm.PoeditTMError, match=error):
        list(poedittm.read_entries(path))


def test_refuses_a_segments_file_too_short_for_a_checksum(tmp_path):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    with open(_segments_file(path), 'wb') as f:
        f.write(b'\xff\xff\xff\xf7')

    with pytest.raises(poedittm.PoeditTMError, match='too short'):
        list(poedittm.read_entries(path))


# A byte of the first segment's file changed: (file, offset, bytes, error).
DAMAGE = [
    ('.fnm', 0, b'\xfd', 'unknown format -3'),
    ('.fnm', 4, b'\x8f', 'VInt longer than 5 bytes'),
    ('.fnm', 34, b'uuid', 'no lang field'),
    ('.fnm', 7, b'\xff', 'invalid UTF-8'),
    ('.fdx', 3, b'\x01', 'unknown format 1'),
    ('.fdx', 4, b'\x7f', 'past the end'),
    ('.fdt', 3, b'\x03', 'unknown format 3'),
    ('.fdt', 4, b'\x06', 'a document without trans'),
    ('.fdt', 5, b'\x09', 'unknown field number 9'),
    ('.fdt', 6, b'\x02', 'binary field uuid'),
    ('.fdt', 6, b'\x04', 'compressed field'),
    ('.del', 3, b'\x04', '4 documents, not 3'),
    ('.del', 7, b'\x02', 'deletion counts differ'),
]


@pytest.mark.parametrize('suffix, offset, data, error', DAMAGE)
def test_refuses_a_damaged_file(tmp_path, suffix, offset, data, error):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    with open(_files(path, suffix)[0], 'r+b') as f:
        f.seek(offset)
        f.write(data)

    with pytest.raises(poedittm.PoeditTMError, match=error):
        list(poedittm.read_entries(path))


@pytest.mark.parametrize(
    'offset, data, error',
    [(1, b'\x7f', 'bad offset for _0.fdt'), (14, b'x', '_0.cfs has no _0.fdt')],
)
def test_refuses_a_damaged_compound_file(tmp_path, offset, data, error):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'sparse-deletions')
    with open(os.path.join(path, '_0.cfs'), 'r+b') as f:
        f.seek(offset)
        f.write(data)

    with pytest.raises(poedittm.PoeditTMError, match=error):
        list(poedittm.read_entries(path))


def test_refuses_an_empty_file(tmp_path):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    open(_files(path, '.fdt')[0], 'wb').close()

    with pytest.raises(poedittm.PoeditTMError, match='unexpected end of file'):
        list(poedittm.read_entries(path))


def test_refuses_a_segments_file_with_a_wrong_checksum(tmp_path):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    filename = _segments_file(path)
    with open(filename, 'r+b') as f:
        f.seek(12)
        f.write(b'\x7f')

    with pytest.raises(poedittm.PoeditTMError, match='checksum mismatch'):
        list(poedittm.read_entries(path))


def _files(path, suffix):
    return sorted(os.path.join(path, name) for name in os.listdir(path) if name.endswith(suffix))


def test_refuses_fields_poedit_does_not_write(tmp_path):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    for fnm in _files(path, '.fnm'):
        with open(fnm, 'rb') as f:
            data = f.read()
        with open(fnm, 'wb') as f:
            f.write(data.replace(b'\x05trans', b'\x05notes'))

    with pytest.raises(poedittm.PoeditTMError, match='unknown fields notes'):
        list(poedittm.read_entries(path))


@pytest.mark.parametrize('suffix', ['.fdt', '.fdx', '.fnm'])
def test_refuses_a_truncated_file(tmp_path, suffix):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    filename = _files(path, suffix)[0]
    with open(filename, 'r+b') as f:
        f.truncate(os.path.getsize(filename) - 3)

    with pytest.raises(poedittm.PoeditTMError):
        list(poedittm.read_entries(path))


def test_refuses_a_missing_segment_file(tmp_path):
    path = _copy(tmp_path, 'lucene++-3.0.9', 'noncompound')
    os.remove(_files(path, '.fdt')[0])

    with pytest.raises(poedittm.PoeditTMError, match="can't read"):
        list(poedittm.read_entries(path))
