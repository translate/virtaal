#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Tests for dictionary_source's pure enumerate/parse/match logic - the
raw network calls (fetch_dictionary_tree/fetch_xcu/fetch_dictionary_file)
are thin, untested wrappers (see that module's own docstring);
download_dictionary()'s own orchestration is tested here with those
three monkeypatched away. Fixtures below are actual copies from
github.com/LibreOffice/dictionaries, not hand-written guesses, so a
real repo-shape change would actually be caught.
"""

import os
import subprocess
import sys
import textwrap
from urllib.error import HTTPError, URLError

import pytest

from virtaal.common import platform as platform_module
from virtaal.support import dictionary_source
from virtaal.support.dictionary_source import (
    candidate_folders,
    dictionary_file_url_candidates,
    download_dictionary,
    find_dictionary,
    list_dictionary_folders,
    lookup_codes,
    parse_dictionaries_xcu,
)

# Actual copy (trimmed to the parts these tests need) of
# de/dictionaries.xcu (blob 0cccf05960e3d6479e9b7df39eb486dc21214e72) -
# de_DE_frami.aff isn't guessable from the locale code (de_DE.aff
# would be the guess), and one folder covers three distinct locales.
DE_XCU = b"""<?xml version="1.0" encoding="UTF-8"?>
<oor:component-data xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" oor:name="Linguistic" oor:package="org.openoffice.Office">
 <node oor:name="ServiceManager">
    <node oor:name="Dictionaries">
        <node oor:name="HunSpellDic_de-AT_frami" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/de_AT_frami.aff %origin%/de_AT_frami.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>de-AT</value>
            </prop>
        </node>
        <node oor:name="HunSpellDic_de-DE_frami" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/de_DE_frami.aff %origin%/de_DE_frami.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>de-DE</value>
            </prop>
        </node>
        <node oor:name="HyphDic_de-DE" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/hyph_de_DE.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_HYPH</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>de de-DE</value>
            </prop>
        </node>
    </node>
 </node>
</oor:component-data>
"""

# Actual copy of ar/dictionaries.xcu (blob
# cd34b51d72c3ae0dd4801fe3c28cde29e20290cc) - the case with the most
# locales sharing one dictionary (17).
AR_XCU = b"""<?xml version="1.0" encoding="UTF-8"?>
<oor:component-data xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" oor:name="Linguistic" oor:package="org.openoffice.Office">
 <node oor:name="ServiceManager">
    <node oor:name="Dictionaries">
        <node oor:name="HunSpellDic_ar" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/ar.aff %origin%/ar.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>ar-SA ar-DZ ar-BH ar-EG ar-IQ ar-JO ar-KW ar-LB ar-LY ar-MA ar-OM ar-QA ar-SD ar-SY ar-TN ar-AE ar-YE</value>
            </prop>
        </node>
    </node>
 </node>
</oor:component-data>
"""


def test_parse_dictionaries_xcu_strips_origin_prefix_and_normalises_locale():
    """de_DE's real filename isn't derivable from the locale code, and
    Locales use hyphens where enchant/Virtaal want underscores."""
    entries = parse_dictionaries_xcu(DE_XCU)
    by_locale = {loc: e for e in entries for loc in e['locales']}
    assert by_locale['de_DE']['files'] == ['de_DE_frami.aff', 'de_DE_frami.dic']
    assert by_locale['de_AT']['files'] == ['de_AT_frami.aff', 'de_AT_frami.dic']


def test_parse_dictionaries_xcu_ignores_non_spelling_nodes():
    """HyphDic_* (hyphenation) is real content in the same file but out
    of scope - only DICT_SPELL/HunSpellDic_* nodes should come back."""
    entries = parse_dictionaries_xcu(DE_XCU)
    assert len(entries) == 2
    assert all('frami' in f for e in entries for f in e['files'])


def test_parse_dictionaries_xcu_handles_one_dict_covering_many_locales():
    entries = parse_dictionaries_xcu(AR_XCU)
    assert len(entries) == 1
    assert entries[0]['files'] == ['ar.aff', 'ar.dic']
    assert 'ar_EG' in entries[0]['locales']
    assert len(entries[0]['locales']) == 17


def test_list_dictionary_folders_from_real_tree_shape():
    tree_json = {
        'truncated': False,
        'tree': [
            {'path': 'de/dictionaries.xcu', 'sha': 'abc123'},
            {'path': 'af_ZA/dictionaries.xcu', 'sha': 'def456'},
            {'path': 'de/de_DE_frami.dic', 'sha': 'not-an-xcu'},
            {'path': 'README.md', 'sha': 'irrelevant'},
        ],
    }
    folders = list_dictionary_folders(tree_json)
    assert folders == {'de': 'abc123', 'af_ZA': 'def456'}


def test_candidate_folders_tries_exact_then_bare_language():
    known = {'af_ZA': 'x', 'de': 'y'}
    assert candidate_folders('af_ZA', known) == ['af_ZA']
    assert candidate_folders('de_DE', known) == ['de']
    assert candidate_folders('xx_YY', known) == []


def test_candidate_folders_bare_language_resolves_single_region():
    # af has no bare folder of its own, only af_ZA - real LibreOffice data.
    known = {'af_ZA': 'x'}
    assert candidate_folders('af', known) == ['af_ZA']


def test_candidate_folders_bare_language_ambiguous_region_gives_up():
    known = {'en_AU': 'x', 'en_GB': 'y', 'en_US': 'z'}
    assert candidate_folders('en', known) == []


def test_find_dictionary_uses_candidate_before_scanning_everything():
    folders = {'de': 's1', 'ar': 's2'}
    fetched = []

    def fetch_xcu(folder):
        fetched.append(folder)
        return {'de': DE_XCU, 'ar': AR_XCU}[folder]

    result = find_dictionary('de_DE', folders, fetch_xcu)
    assert result == ('de', ['de_DE_frami.aff', 'de_DE_frami.dic'])
    # 'de' is de_DE's own candidate folder - no need to have also
    # fetched 'ar' to find it.
    assert fetched == ['de']


def test_find_dictionary_falls_back_to_scanning_other_folders():
    """ar_EG's own dictionary isn't in a folder candidate_folders()
    would guess from the locale code alone ('ar_EG'/'ar_EG's folder
    is actually just 'ar') - covered by candidate_folders itself, but
    confirm the orchestration doesn't silently miss a match sitting in
    a folder named differently from any prefix of the locale code."""
    folders = {'de': 's1', 'ar': 's2'}
    fetched = []

    def fetch_xcu(folder):
        fetched.append(folder)
        return {'de': DE_XCU, 'ar': AR_XCU}[folder]

    result = find_dictionary('ar_EG', folders, fetch_xcu)
    assert result == ('ar', ['ar.aff', 'ar.dic'])


def test_find_dictionary_returns_none_when_nothing_matches():
    result = find_dictionary('xx_YY', {'de': 's1'}, lambda folder: DE_XCU)
    assert result is None


# Actual copy of ca/dictionaries.xcu (blob
# 2939195f27f7f005cd7082b355276938a9d00d0d) - the general dictionary's
# own Locales never lists bare "ca", only its regional variants. Also
# has a real ThesDic_ca-ES (DICT_THES) node alongside the spelling
# ones, same file.
CA_XCU = b"""<?xml version="1.0" encoding="UTF-8"?>
<oor:component-data xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" oor:name="Linguistic" oor:package="org.openoffice.Office">
 <node oor:name="ServiceManager">
    <node oor:name="Dictionaries">
        <node oor:name="HunSpellDic_catalan_general" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/ca.aff %origin%/ca.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>ca-ES ca-AD ca-FR ca-IT</value>
            </prop>
        </node>
        <node oor:name="HunSpellDic_catalan_valencia" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/ca-valencia.aff %origin%/ca-valencia.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>ca-ES-valencia</value>
            </prop>
        </node>
        <node oor:name="ThesDic_ca-ES" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/th_ca_ES_v3.dat %origin%/th_ca_ES_v3.idx</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_THES</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>ca-ES ca-ES-valencia ca-AD ca-FR ca-IT</value>
            </prop>
        </node>
    </node>
 </node>
</oor:component-data>
"""


def test_find_dictionary_matches_a_bare_language_against_regional_variants():
    result = find_dictionary('ca', {'ca': 's1'}, lambda folder: CA_XCU)
    assert result == ('ca', ['ca.aff', 'ca.dic'])


# Actual copy (trimmed to its spelling nodes) of sr/dictionaries.xcu
# (blob b01ebd0a75dfdfff857d99add6ef38485222ab83) - Cyrillic first, so
# a bare prefix match on "sr" alone can't tell the scripts apart.
SR_XCU = b"""<?xml version="1.0" encoding="UTF-8"?>
<oor:component-data xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" oor:name="Linguistic" oor:package="org.openoffice.Office">
 <node oor:name="ServiceManager">
    <node oor:name="Dictionaries">
        <node oor:name="HunSpellDic_sr" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/sr.aff %origin%/sr.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>sr-RS sr-CS</value>
            </prop>
        </node>
        <node oor:name="HunSpellDic_sr_Latn" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/sr-Latn.aff %origin%/sr-Latn.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>sr-Latn-RS sr-Latn-CS</value>
            </prop>
        </node>
    </node>
 </node>
</oor:component-data>
"""


@pytest.mark.parametrize(
    'code, codes',
    [
        ('en', ['en_US', 'en']),
        ('zh_HK', ['zh_HK', 'zh_TW']),
        ('zh-HK', ['zh_HK', 'zh_TW']),
        ('sr@latin', ['sr@latin', 'sr_Latn_RS']),
        ('af', ['af']),
        ('sv', ['sv_SE', 'sv']),
    ],
)
def test_lookup_codes(code, codes):
    assert lookup_codes(code) == codes


@pytest.mark.parametrize(
    'code, folders, xcu, found',
    [
        # Script and regional variants use DEFAULT_REGIONS live too
        ('sr@latin', {'sr': 's1'}, SR_XCU, ('sr', ['sr-Latn.aff', 'sr-Latn.dic'])),
        ('sr', {'sr': 's1'}, SR_XCU, ('sr', ['sr.aff', 'sr.dic'])),
        ('ca@valencia', {'ca': 's1'}, CA_XCU, ('ca', ['ca-valencia.aff', 'ca-valencia.dic'])),
    ],
    ids=['sr@latin', 'sr', 'ca@valencia'],
)
def test_find_dictionary_uses_default_regions(code, folders, xcu, found):
    assert find_dictionary(code, folders, lambda folder: xcu) == found


def test_find_dictionary_tries_a_default_regions_folder_first():
    fetched = []

    def fetch_xcu(folder):
        fetched.append(folder)
        return CA_XCU if folder == 'ca' else DE_XCU

    assert find_dictionary('ca@valencia', {'de': 's1', 'ca': 's2'}, fetch_xcu)[0] == 'ca'
    assert fetched == ['ca']


def test_parse_dictionaries_xcu_can_select_a_thesaurus_instead():
    entries = parse_dictionaries_xcu(CA_XCU, dict_format='DICT_THES')
    assert len(entries) == 1
    assert entries[0]['files'] == ['th_ca_ES_v3.dat', 'th_ca_ES_v3.idx']


def test_find_dictionary_can_look_for_a_thesaurus_instead():
    result = find_dictionary('ca_ES', {'ca': 's1'}, lambda folder: CA_XCU, dict_format='DICT_THES')
    assert result == ('ca', ['th_ca_ES_v3.dat', 'th_ca_ES_v3.idx'])


# Actual copy of pl_PL/dictionaries.xcu (blob
# 5dcbd4d3de75e9438369329e80b8e6384c183d28) - its node names are
# prefixed ("org.openoffice.pl.HunSpellDic_pl_PL"), not bare.
PL_XCU = b"""<?xml version="1.0" encoding="UTF-8"?>
<oor:component-data xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" oor:name="Linguistic" oor:package="org.openoffice.Office">
 <node oor:name="ServiceManager">
    <node oor:name="Dictionaries">
        <node oor:name="org.openoffice.pl.HunSpellDic_pl_PL" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/pl_PL.aff %origin%/pl_PL.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value>pl-PL</value>
            </prop>
        </node>
    </node>
 </node>
</oor:component-data>
"""

# Actual copy of tr_TR/dictionaries.xcu (blob
# e69f2834515b273de95127d11897929c7dcd4ae7) - Locales is a list of
# <it> elements, not plain space-separated text.
TR_XCU = b"""<?xml version="1.0" encoding="UTF-8"?>
<oor:component-data xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" oor:name="Linguistic" oor:package="org.openoffice.Office">
 <node oor:name="ServiceManager">
    <node oor:name="Dictionaries">
        <node oor:name="HunSpellDic_tr_TR" oor:op="fuse">
            <prop oor:name="Locations" oor:type="oor:string-list">
                <value>%origin%/tr_TR.aff %origin%/tr_TR.dic</value>
            </prop>
            <prop oor:name="Format" oor:type="xs:string">
                <value>DICT_SPELL</value>
            </prop>
            <prop oor:name="Locales" oor:type="oor:string-list">
                <value><it>tr-TR</it><it>tr</it></value>
            </prop>
        </node>
    </node>
 </node>
</oor:component-data>
"""


def test_parse_dictionaries_xcu_matches_a_namespaced_node_name():
    entries = parse_dictionaries_xcu(PL_XCU)
    assert len(entries) == 1
    assert entries[0]['files'] == ['pl_PL.aff', 'pl_PL.dic']
    assert entries[0]['locales'] == ['pl_PL']


def test_parse_dictionaries_xcu_reads_locales_given_as_it_elements():
    entries = parse_dictionaries_xcu(TR_XCU)
    assert len(entries) == 1
    assert entries[0]['locales'] == ['tr_TR', 'tr']


def test_dictionary_file_url_candidates_tries_the_folder_before_a_dictionaries_subfolder():
    candidates = dictionary_file_url_candidates('fr_FR', 'fr.aff')
    assert candidates[0].endswith('/fr_FR/fr.aff')
    assert candidates[1].endswith('/fr_FR/dictionaries/fr.aff')


def test_fetch_dictionary_file_falls_back_to_the_dictionaries_subfolder(monkeypatch):
    calls = []

    def fake_get(url):
        calls.append(url)
        if url.endswith('/dictionaries/fr.aff'):
            return b'real content'
        raise HTTPError(url, 404, 'not found', {}, None)

    monkeypatch.setattr(dictionary_source, '_get', fake_get)

    assert dictionary_source.fetch_dictionary_file('fr_FR', 'fr.aff') == b'real content'
    assert len(calls) == 2


def test_fetch_dictionary_file_raises_a_non_404_error_immediately(monkeypatch):
    def fake_get(url):
        raise HTTPError(url, 500, 'server error', {}, None)

    monkeypatch.setattr(dictionary_source, '_get', fake_get)

    try:
        dictionary_source.fetch_dictionary_file('de', 'de_DE_frami.aff')
        assert False, 'expected HTTPError'
    except HTTPError as e:
        assert e.code == 500


def test_download_dictionary_cleans_up_partial_write_on_failure(monkeypatch, tmp_path):
    """de_DE_frami has two files - if the second one fails, the first
    must not be left behind for a later run to mistake as a complete,
    real dictionary."""
    monkeypatch.setattr(
        dictionary_source,
        'fetch_dictionary_tree',
        lambda: {'tree': [{'path': 'de/dictionaries.xcu'}]},
    )
    monkeypatch.setattr(dictionary_source, 'fetch_xcu', lambda folder: DE_XCU)

    def fetch_dictionary_file(folder, filename):
        if filename.endswith('.dic'):
            raise URLError('boom')
        return b'aff content'

    monkeypatch.setattr(dictionary_source, 'fetch_dictionary_file', fetch_dictionary_file)

    result = download_dictionary('de_DE', target_dir=str(tmp_path))

    assert result is None
    assert list(tmp_path.iterdir()) == []


def test_dictionary_write_dir_is_enchants_hunspell_dir(monkeypatch):
    enchant = pytest.importorskip('enchant')
    monkeypatch.setattr(platform_module.platform, 'bundles_spelling', False)
    assert dictionary_source.dictionary_write_dir() == os.path.join(
        enchant.get_user_config_dir(), 'hunspell'
    )


def test_dictionary_write_dir_in_the_macos_build(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_module.platform, 'bundles_spelling', True)
    monkeypatch.setattr(platform_module.platform, 'is_mac', True)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    assert dictionary_source.dictionary_write_dir() == str(tmp_path / 'Library' / 'Spelling')


def test_imports_without_translate_toolkit_or_gtk():
    # The asset manifest generator installs only lxml and PyYAML.
    code = textwrap.dedent("""
        import sys

        class Block:
            def find_spec(self, name, path=None, target=None):
                if name.split('.')[0] in ('translate', 'gi'):
                    raise ModuleNotFoundError(name)

        sys.meta_path.insert(0, Block())
        import virtaal.support.dictionary_source
    """)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    result = subprocess.run([sys.executable, '-c', code], cwd=root, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
