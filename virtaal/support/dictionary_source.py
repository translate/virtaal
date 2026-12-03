#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Source hunspell spell-check dictionaries directly from LibreOffice's
own dictionaries repo (github.com/LibreOffice/dictionaries) - LibreOffice
is hunspell's own reference consumer, and the de facto community source.

Two-step lookup, matching the repo's real shape:

1. Enumerate every language folder via one recursive git-trees call
   (list_dictionary_folders()).
2. Per folder, read its own dictionaries.xcu (parse_dictionaries_xcu())
   - the authoritative source for both the real .aff/.dic filenames
   (not derivable from the locale code: German's is de_DE_frami.aff,
   not de_DE.aff) and the full list of locale codes that dictionary
   covers (Arabic's one dictionary covers 17 country variants).

Deliberately synchronous (plain urllib), not wired into the app's own
async HTTPClient/idle-download machinery yet - that integration is a
separate, later step. Every network call is a thin wrapper so the
parsing/matching logic above is independently testable without a
network connection.
"""

import json
import logging
import os
from urllib.error import HTTPError, URLError

from lxml import etree

from virtaal.support import proxy

TREE_URL = 'https://api.github.com/repos/LibreOffice/dictionaries/git/trees/master?recursive=1'
RAW_BASE = 'https://raw.githubusercontent.com/LibreOffice/dictionaries/master/'

_OOR = '{http://openoffice.org/2001/registry}'
_XCU_SUFFIX = '/dictionaries.xcu'


def list_dictionary_folders(tree_json):
    """Parse one recursive git-trees API response (already-decoded
    JSON) into {folder_path: xcu_blob_sha}, one entry per language
    folder that has its own dictionaries.xcu. Pure function, no I/O."""
    if tree_json.get('truncated'):
        logging.warning(
            'LibreOffice dictionaries tree response was truncated - '
            'some languages may be missing')
    return {
        entry['path'][:-len(_XCU_SUFFIX)]: entry.get('sha')
        for entry in tree_json.get('tree', [])
        if entry.get('path', '').endswith(_XCU_SUFFIX)
    }


def _prop_value(node, prop_name):
    for prop in node.iterfind('prop'):
        if prop.get(_OOR + 'name') == prop_name:
            value = prop.find('value')
            if value is None:
                return None
            # A string-list's <value> is usually plain space-separated
            # text, but some real files (tr_TR, zu_ZA) instead nest one
            # <it> element per item - only .text would silently return
            # nothing for those.
            items = value.findall('it')
            if items:
                return ' '.join(it.text or '' for it in items)
            return value.text
    return None


def parse_dictionaries_xcu(xml_bytes, dict_format='DICT_SPELL'):
    """Parse one folder's dictionaries.xcu into a list of
    {'files': [...], 'locales': [...]} dicts, one per node matching
    `dict_format` ('DICT_SPELL' for spelling, 'DICT_THES' for a
    thesaurus, 'DICT_HYPH' for hyphenation). 'files' are bare
    filenames (the "%origin%/" prefix stripped); 'locales' are
    underscore-normalised (enchant's own convention), not the repo's
    hyphenated BCP47 form. Pure function, no I/O.

    Matches on the Format property alone, not the node's own name
    (e.g. "HunSpellDic_xx") - pl_PL's is namespaced
    ("org.openoffice.pl.HunSpellDic_pl_PL"), so name-prefix matching
    already proved unreliable."""
    root = etree.fromstring(xml_bytes)
    result = []
    for node in root.iter('node'):
        if _prop_value(node, 'Format') != dict_format:
            continue
        locations = (_prop_value(node, 'Locations') or '').split()
        files = [
            f[len('%origin%/'):] if f.startswith('%origin%/') else f
            for f in locations
        ]
        locales = [
            loc.replace('-', '_')
            for loc in (_prop_value(node, 'Locales') or '').split()
        ]
        if files and locales:
            result.append({'files': files, 'locales': locales})
    return result


# Where a code's regions have different dictionaries (#4675), or
# Pontoon has its terminology only with a region (#5131), the region
# to use. Virtaal's pt is European Portuguese, so not CLDR's likely
# region (BR). Tried in order, each also as its bare language;
# ca@valencia falls back to Catalan, zh_HK to Traditional Chinese.
DEFAULT_REGIONS = {
    'ca': ['ca_ES'],
    'ca@valencia': ['ca_ES_valencia', 'ca_ES'],
    'de': ['de_DE'],
    'en': ['en_US'],
    'es': ['es_ES'],
    'fy': ['fy_NL'],
    'ga': ['ga_IE'],
    'gu': ['gu_IN'],
    'hy': ['hy_AM'],
    'nan': ['nan_TW'],
    'nb': ['nb_NO'],
    'ne': ['ne_NP'],
    'nn': ['nn_NO'],
    'pa': ['pa_IN'],
    'pt': ['pt_PT'],
    'sr': ['sr_RS'],
    'sr@latin': ['sr_Latn_RS'],
    'sv': ['sv_SE'],
    'zh_HK': ['zh_TW'],
}


def lookup_codes(locale_code):
    """locale_code and its DEFAULT_REGIONS, in the order to try them: a
    bare language's region first (en_US before en), otherwise the code
    itself first (zh_HK before zh_TW)."""
    code = locale_code.replace('-', '_')
    regions = DEFAULT_REGIONS.get(code, [])
    if '_' not in code and '@' not in code:
        return regions + [code]
    return [code] + regions


def candidate_folders(locale_code, known_folders):
    """Folder names worth trying first for locale_code (e.g. 'de_DE'),
    cheapest/most-specific first, given the set of real folder names
    already known from list_dictionary_folders(). Real folder naming
    isn't one consistent pattern - some are bare language codes
    covering many regions in one dictionaries.xcu ('ar', 'de'), others
    are the full underscored locale ('af_ZA') - so try the exact
    match, then the bare language part, before falling back to a full
    scan elsewhere. Doesn't guarantee a hit; the caller still needs to
    check the actual xcu content.

    A bare language code with no region of its own (just 'af', not
    'af_ZA') also gets the single folder starting with 'af_', if
    there's exactly one - some languages (af, ga, lb...) only exist
    as one region-qualified folder, with no bare fallback. Left alone
    when there's more than one such folder (en, pt, sr, zh...): no
    good way to guess the right region from a bare code alone."""
    locale_code = locale_code.replace('-', '_')
    lang = locale_code.split('_')[0]
    candidates = [c for c in (locale_code, lang) if c in known_folders]
    if not candidates:
        prefix_matches = [f for f in known_folders if f.startswith(lang + '_')]
        if len(prefix_matches) == 1:
            candidates = prefix_matches
    # Stable order, no duplicates, without needing a set (small lists).
    seen = []
    for c in candidates:
        if c not in seen:
            seen.append(c)
    return seen


def locale_covers(locale_code, entry_locales):
    """True if locale_code is covered by entry_locales (a dictionary's
    own advertised locale list, already underscore-normalised).

    Checks for an exact match first. If locale_code has no region of
    its own ("ca", not "ca_ES"), also matches any of that language's
    regional variants - some real dictionaries (e.g. "ca"'s) only ever
    list regional variants, never the bare language."""
    if locale_code in entry_locales:
        return True
    if '_' not in locale_code:
        return any(loc.startswith(locale_code + '_') for loc in entry_locales)
    return False


def folder_search_order(locale_code, folders):
    """Every folder in folders, the candidate_folders() of each of
    lookup_codes() first."""
    ordered = []
    for code in lookup_codes(locale_code):
        ordered += [f for f in candidate_folders(code, folders) if f not in ordered]
    return ordered + [f for f in folders if f not in ordered]


def covering_entry(locale_code, entries):
    """The first of entries (from parse_dictionaries_xcu()) covering
    the earliest of lookup_codes(), or None."""
    for code in lookup_codes(locale_code):
        for entry in entries:
            if locale_covers(code, entry['locales']):
                return entry
    return None


def find_dictionary(locale_code, folders, fetch_xcu, dict_format='DICT_SPELL'):
    """Find the dictionary entry (of `dict_format` - see
    parse_dictionaries_xcu()) covering locale_code.

    folders: {folder_path: sha}, from list_dictionary_folders().
    fetch_xcu: callable(folder_path) -> xcu bytes - injected so this
    is testable without real network access.

    Tries the likely candidate folders first (folder_search_order());
    falls back to every remaining folder if none of those actually
    cover this locale, since folder naming isn't fully predictable.
    Returns (folder_path, files) for the first match, or None.
    """
    for folder in folder_search_order(locale_code, folders):
        entry = covering_entry(locale_code, parse_dictionaries_xcu(fetch_xcu(folder), dict_format))
        if entry is not None:
            return folder, entry['files']
    return None


# --- Network I/O - thin, replaceable wrappers around the pure logic above ---

def _get(url):
    with proxy.urlopen(url, timeout=10) as response:
        return response.read()


def fetch_dictionary_tree():
    """The real, live git-trees listing - list_dictionary_folders()'s
    own input."""
    return json.loads(_get(TREE_URL).decode('utf-8'))


def fetch_xcu(folder):
    return _get(RAW_BASE + folder + _XCU_SUFFIX)


def dictionary_file_url_candidates(folder, filename):
    """Where a dictionary file might actually be, in the order to try.

    dictionaries.xcu's %origin% is meant to be the folder the xcu
    itself lives in, and usually is - but a handful of real packages
    (ca, ckb, fr_FR, sv_SE) nest the actual files one level deeper, in
    a 'dictionaries/' subfolder alongside other extension bits
    (scripts, images). Pure function, no I/O."""
    return [
        RAW_BASE + folder + '/' + filename,
        RAW_BASE + folder + '/dictionaries/' + filename,
    ]


def fetch_dictionary_file(folder, filename):
    candidates = dictionary_file_url_candidates(folder, filename)
    for url in candidates[:-1]:
        try:
            return _get(url)
        except HTTPError as e:
            if e.code != 404:
                raise
    return _get(candidates[-1])


# --- Where downloaded dictionaries need to end up for enchant to find them ---

def dictionary_write_dir():
    """Where enchant's hunspell backend looks for user-installed
    dictionaries.

    Confirmed against libenchant's own current source (rrthomas/enchant,
    lib/provider.vala): a provider's user dict dir is
    get_user_config_dir()/<provider's own identify string>, and the
    hunspell provider's identify() returns literally "hunspell" -
    matching enchant.get_user_config_dir() (Python) plus that name.
    """
    # Imported here: importing virtaal.common needs translate-toolkit, which
    # the asset manifest generator doesn't install.
    from virtaal.common.platform import platform

    if platform.bundles_spelling and platform.is_mac:
        # The macOS build's enchant reads them there too; so do other
        # apps.
        return os.path.join(os.path.expanduser('~'), 'Library', 'Spelling')
    import enchant
    return os.path.join(enchant.get_user_config_dir(), 'hunspell')


def download_dictionary(locale_code, target_dir=None, dict_format='DICT_SPELL'):
    """Find and download the dictionary (of `dict_format` - see
    parse_dictionaries_xcu()) covering locale_code, writing its files
    into target_dir (dictionary_write_dir() by default - only correct
    for the default 'DICT_SPELL', a caller asking for another format
    needs its own target_dir). Returns the list of local file paths
    written, or None if no dictionary covers this locale.

    Synchronous, real network I/O - not meant to be called from the
    UI thread as-is; see this module's own docstring."""
    if target_dir is None:
        target_dir = dictionary_write_dir()

    tree = fetch_dictionary_tree()
    folders = list_dictionary_folders(tree)
    match = find_dictionary(locale_code, folders, fetch_xcu, dict_format)
    if match is None:
        logging.debug('No LibreOffice dictionary found for %s', locale_code)
        return None
    folder, files = match

    os.makedirs(target_dir, exist_ok=True)
    written = []
    for filename in files:
        try:
            content = fetch_dictionary_file(folder, filename)
        except (HTTPError, URLError) as e:
            logging.warning('Could not download %s/%s: %s', folder, filename, e)
            # A dictionary needs every one of its files (e.g. .aff
            # without .dic is useless to enchant) - don't leave a
            # partial one behind for a later run to mistake as real.
            for path in written:
                os.remove(path)
            return None
        dest = os.path.join(target_dir, filename)
        with open(dest, 'wb') as f:
            f.write(content)
        written.append(dest)
    return written
