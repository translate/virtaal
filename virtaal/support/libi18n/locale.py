#
# Copyright (C) 2007-2008 Dieter Verfaillie <dieterv@optionexplicit.be>
# Copyright 2009-2010 Zuza Software Foundation
# Copyright 2013-2014,2016 F Wolff
#
# (NOTE: LGPL)
# This library is free software; you can redistribute it and/or
# modify it under the terms of the GNU Lesser General Public
# License as published by the Free Software Foundation; either
# version 2 of the License, or (at your option) any later version.
#
# This library is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
# Lesser General Public License for more details.
#
# You should have received a copy of the GNU Lesser General Public
# License along with this library; If not, see <http://www.gnu.org/licenses/>.
#
# Later modifications: Copyright (C) Virtaal contributors. See the
# AUTHORS.md file for copyright and authorship information.


import os
import sys
from functools import cache

from virtaal.common.platform import platform


def _isofromlangid(langid):
    # ISO 639-1
    #    http://www.loc.gov/standards/iso639-2/
    # The original mui-pack and known-id's pages this table was built
    # from (globaldev/reference/*.mspx) are long gone. The current
    # Microsoft reference for language identifiers is:
    #    https://learn.microsoft.com/en-us/windows/win32/intl/language-identifier-constants-and-strings

    lcid = {1078:    'af',    # Afrikaans - South Africa
            1052:    'sq',    # Albanian - Albania
           #1156:    'gsw',   # Alsatian
            1118:    'am',    # Amharic - Ethiopia
            1025:    'ar',    # Arabic - Saudi Arabia
            5121:    'ar',    # Arabic - Algeria
            15361:   'ar',    # Arabic - Bahrain
            3073:    'ar',    # Arabic - Egypt
            2049:    'ar',    # Arabic - Iraq
            11265:   'ar',    # Arabic - Jordan
            13313:   'ar',    # Arabic - Kuwait
            12289:   'ar',    # Arabic - Lebanon
            4097:    'ar',    # Arabic - Libya
            6145:    'ar',    # Arabic - Morocco
            8193:    'ar',    # Arabic - Oman
            16385:   'ar',    # Arabic - Qatar
            10241:   'ar',    # Arabic - Syria
            7169:    'ar',    # Arabic - Tunisia
            14337:   'ar',    # Arabic - U.A.E.
            9217:    'ar',    # Arabic - Yemen
            1067:    'hy',    # Armenian - Armenia
            1101:    'as',    # Assamese
            2092:    'az',    # Azeri (Cyrillic)
            1068:    'az',    # Azeri (Latin)
            1133:    'ba',    # Bashkir
            1069:    'eu',    # Basque
            1059:    'be',    # Belarusian
            1093:    'bn_IN', # Bengali (India)
            2117:    'bn',    # Bengali (Bangladesh)
            5146:    'bs',    # Bosnian (Bosnia/Herzegovina)
            1150:    'br',    # Breton
            1026:    'bg',    # Bulgarian
            1109:    'my',    # Burmese
            1027:    'ca',    # Catalan
            1116:    'chr',   # Cherokee - United States
            2052:    'zh_CN', # Chinese - People's Republic of China
            4100:    'zh',    # Chinese - Singapore
            1028:    'zh_TW', # Chinese - Taiwan
            3076:    'zh_HK', # Chinese - Hong Kong SAR
            5124:    'zh',    # Chinese - Macao SAR
            1155:    'co',    # Corsican
            1050:    'hr',    # Croatian
            4122:    'hr',    # Croatian (Bosnia/Herzegovina)
            1029:    'cs',    # Czech
            1030:    'da',    # Danish
           #1164:    'fa_AF'  # Dari
            1125:    'dv',    # Divehi
            1043:    'nl',    # Dutch - Netherlands
            2067:    'nl',    # Dutch - Belgium
            1126:    'bin',   # Edo
            1033:    'en',    # English - United States
            2057:    'en_GB', # English - United Kingdom
            3081:    'en',    # English - Australia
            10249:   'en',    # English - Belize
            4105:    'en_CA', # English - Canada
            9225:    'en',    # English - Caribbean
            15369:   'en',    # English - Hong Kong SAR
            16393:   'en',    # English - India
            14345:   'en',    # English - Indonesia
            6153:    'en',    # English - Ireland
            8201:    'en',    # English - Jamaica
            17417:   'en',    # English - Malaysia
            5129:    'en',    # English - New Zealand
            13321:   'en',    # English - Philippines
            18441:   'en',    # English - Singapore
            7177:    'en_ZA', # English - South Africa
            11273:   'en',    # English - Trinidad
            12297:   'en',    # English - Zimbabwe
            1061:    'et',    # Estonian
            1080:    'fo',    # Faroese
            1065:    'fa',    # Persian
            1124:    'fil',   # Filipino #XXX: GTK uses Tagalog (tl)
            1035:    'fi',    # Finnish
            1036:    'fr',    # French - France
            2060:    'fr',    # French - Belgium
            11276:   'fr',    # French - Cameroon
            3084:    'fr',    # French - Canada
            9228:    'fr',    # French - Democratic Rep. of Congo
            12300:   'fr',    # French - Cote d'Ivoire
            15372:   'fr',    # French - Haiti
            5132:    'fr',    # French - Luxembourg
            13324:   'fr',    # French - Mali
            6156:    'fr',    # French - Monaco
            14348:   'fr',    # French - Morocco
            58380:   'fr',    # French - North Africa
            8204:    'fr',    # French - Reunion
            10252:   'fr',    # French - Senegal
            4108:    'fr',    # French - Switzerland
            7180:    'fr',    # French - West Indies
            1122:    'fy',    # Frisian - Netherlands
            1127:    'ff',    # Fulfulde - Nigeria
            1071:    'mk',    # FYRO Macedonian
            2108:    'ga',    # Gaelic (Ireland)
            1084:    'gd',    # Gaelic (Scotland)
            1110:    'gl',    # Galician
            1079:    'ka',    # Georgian
            1031:    'de',    # German - Germany
            3079:    'de',    # German - Austria
            5127:    'de',    # German - Liechtenstein
            4103:    'de',    # German - Luxembourg
            2055:    'de',    # German - Switzerland
            1032:    'el',    # Greek
            1135:    'kl',    # Greenlandic
            1140:    'gn',    # Guarani - Paraguay
            1095:    'gu',    # Gujarati
            1128:    'ha',    # Hausa - Nigeria
            1141:    'haw',   # Hawaiian - United States
            1037:    'he',    # Hebrew
            1081:    'hi',    # Hindi
            1038:    'hu',    # Hungarian
            1129:    'ibb',   # Ibibio - Nigeria
            1039:    'is',    # Icelandic
            1136:    'ig',    # Igbo - Nigeria
            1057:    'id',    # Indonesian
            1117:    'iu',    # Inuktitut
            1040:    'it',    # Italian - Italy
            2064:    'it',    # Italian - Switzerland
            1041:    'ja',    # Japanese
            1158:    'quc',   # K'iche
            1099:    'kn',    # Kannada
            1137:    'kr',    # Kanuri - Nigeria
            2144:    'ks',    # Kashmiri
            1120:    'ks',    # Kashmiri (Arabic)
            1087:    'kk',    # Kazakh
            1107:    'km',    # Khmer
            1159:    'rw',    # Kinyarwanda
            1111:    'knn',   # Konkani
            1042:    'ko',    # Korean
            1088:    'ky',    # Kyrgyz (Cyrillic)
            1108:    'lo',    # Lao
            1142:    'la',    # Latin
            1062:    'lv',    # Latvian
            1063:    'lt',    # Lithuanian
            1134:    'lb',    # Luxembourgish
            1086:    'ms',    # Malay - Malaysia
            2110:    'ms',    # Malay - Brunei Darussalam
            1100:    'ml',    # Malayalam
            1082:    'mt',    # Maltese
            1112:    'mni',   # Manipuri
            1153:    'mi',    # Maori - New Zealand
            1146:    'arn',   # Mapudungun
            1102:    'mr',    # Marathi
            1148:    'moh',   # Mohawk
            1104:    'mn',    # Mongolian (Cyrillic)
            2128:    'mn',    # Mongolian (Mongolian)
            1121:    'ne',    # Nepali
            2145:    'ne',    # Nepali - India
            1044:    'no',    # Norwegian (Bokmￃﾥl)
            2068:    'no',    # Norwegian (Nynorsk)
            1154:    'oc',    # Occitan
            1096:    'or',    # Oriya
            1138:    'om',    # Oromo
            1145:    'pap',   # Papiamentu
            1123:    'ps',    # Pashto
            1045:    'pl',    # Polish
            1046:    'pt_BR', # Portuguese - Brazil
            2070:    'pt',    # Portuguese - Portugal
            1094:    'pa',    # Punjabi
            2118:    'pa',    # Punjabi (Pakistan)
            1131:    'qu',    # Quecha - Bolivia
            2155:    'qu',    # Quecha - Ecuador
            3179:    'qu',    # Quecha - Peru
            1047:    'rm',    # Rhaeto-Romanic
            1048:    'ro',    # Romanian
            2072:    'ro',    # Romanian - Moldava
            1049:    'ru',    # Russian
            2073:    'ru',    # Russian - Moldava
            1083:    None,    # Sami (Lappish)
            1103:    'sa',    # Sanskrit
            1132:    'nso',   # Northern Sotho
            3098:    'sr',    # Serbian (Cyrillic)
            2074:    'sr@latin',# Serbian (Latin)
            1113:    'sd',    # Sindhi - India
            2137:    'sd',    # Sindhi - Pakistan
            1115:    'si',    # Sinhalese - Sri Lanka
            1051:    'sk',    # Slovak
            1060:    'sl',    # Slovenian
            1143:    'so',    # Somali
            1070:    None,    # Sorbian
            3082:    'es',    # Spanish - Spain (Modern Sort)
            1034:    'es',    # Spanish - Spain (Traditional Sort)
            11274:   'es',    # Spanish - Argentina
            16394:   'es',    # Spanish - Bolivia
            13322:   'es',    # Spanish - Chile
            9226:    'es',    # Spanish - Colombia
            5130:    'es',    # Spanish - Costa Rica
            7178:    'es',    # Spanish - Dominican Republic
            12298:   'es',    # Spanish - Ecuador
            17418:   'es',    # Spanish - El Salvador
            4106:    'es',    # Spanish - Guatemala
            18442:   'es',    # Spanish - Honduras
            58378:   'es',    # Spanish - Latin America
            2058:    'es',    # Spanish - Mexico
            19466:   'es',    # Spanish - Nicaragua
            6154:    'es',    # Spanish - Panama
            15370:   'es',    # Spanish - Paraguay
            10250:   'es',    # Spanish - Peru
            20490:   'es',    # Spanish - Puerto Rico
            21514:   'es',    # Spanish - United States
            14346:   'es',    # Spanish - Uruguay
            8202:    'es',    # Spanish - Venezuela
            1072:    'st',    # Sutu
            1089:    'sw',    # Swahili
            1053:    'sv',    # Swedish
            2077:    'sv',    # Swedish - Finland
            1114:    'syc',   # Syriac
            1064:    'tg',    # Tajik
            1119:    None,    # Tamazight (Arabic)
            2143:    None,    # Tamazight (Latin)
            1097:    'ta',    # Tamil
            1092:    'tt',    # Tatar
            1098:    'te',    # Telugu
            1054:    'th',    # Thai
            2129:    'bo',    # Tibetan - Bhutan
            1105:    'bo',    # Tibetan - People's Republic of China
            2163:    'ti',    # Tigrigna - Eritrea
            1139:    'ti',    # Tigrigna - Ethiopia
            1073:    'ts',    # Tsonga
            1074:    'tn',    # Tswana
            1055:    'tr',    # Turkish
            1090:    'tk',    # Turkmen
            1152:    'ug',    # Uighur - China
            1058:    'uk',    # Ukrainian
            1056:    'ur',    # Urdu
            2080:    'ur',    # Urdu - India
            2115:    'uz@cyrillic',    # Uzbek (Cyrillic)
            1091:    'uz',    # Uzbek (Latin)
            1075:    've',    # Venda
            1066:    'vi',    # Vietnamese
            1106:    'cy',    # Welsh
            1160:    'wo',    # Wolof
            1076:    'xh',    # Xhosa
            1157:    'sah',   # Yakut
            1144:    'ii',    # Yi
            1085:    'yi',    # Yiddish
            1130:    'yo',    # Yoruba
            1077:    'zu',    # Zulu
    }

    return lcid.get(langid, None)


def get_win32_lang(system_ui=False):
    """Return the locale for the user (default) or the system UI."""
    # This supports windows MUI language packs and will return
    # the windows installation language if not available or
    # if the language has not been changed by the user.
    # Works on win2k and up.
    from ctypes import windll
    if system_ui:
        #Windows UI language
        langid = windll.kernel32.GetUserDefaultUILanguage()
    else:
        #User's locale
        langid = windll.kernel32.GetUserDefaultLangID()
    if not langid == 0:
        lang = _isofromlangid(langid) or 'C'
    else:
        lang = 'C'

    return lang


def _getlang():
    # Environment always overrides this for debugging purposes.
    lang = os.getenv('LANG') or get_win32_lang()
    return lang


def _putenv(name, value):
    # From python 2.4 on, os.environ changes only
    # work within python and no longer apply to low level
    # C stuff on win32. Let's force LANG so it works with
    # gtk+ etc
    from ctypes import windll
    kernel32 = windll.kernel32
    result = kernel32.SetEnvironmentVariableW(name, value)
    del kernel32
    if result == 0:
        from ctypes import WinError
        raise WinError()

    from ctypes import cdll
    msvcrt = cdll.msvcrt
    result = msvcrt._putenv('%s=%s' % (name, value))
    del msvcrt


def get_macos_preferred_languages():
    """The user's preferred languages, as macOS's BCP 47 codes ("de-DE",
        "zh-Hans"), most preferred first."""
    import ctypes
    import ctypes.util
    cf = ctypes.CDLL(ctypes.util.find_library('CoreFoundation'))
    cf.CFLocaleCopyPreferredLanguages.restype = ctypes.c_void_p
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    kCFStringEncodingUTF8 = 0x08000100
    languages = cf.CFLocaleCopyPreferredLanguages()
    if not languages:
        return []
    try:
        codes = []
        for i in range(cf.CFArrayGetCount(languages)):
            buf = ctypes.create_string_buffer(64)
            if cf.CFStringGetCString(cf.CFArrayGetValueAtIndex(languages, i), buf, len(buf), kCFStringEncodingUTF8):
                codes.append(buf.value.decode('utf-8'))
        return codes
    finally:
        cf.CFRelease(languages)


# Script and variant subtags with a POSIX equivalent; others are dropped.
_MACOS_SUBTAGS = {
    ('zh', 'Hans'): 'zh_CN',
    ('zh', 'Hant'): 'zh_TW',
    ('sr', 'Latn'): 'sr@latin',
    ('ca', 'valencia'): 'ca@valencia',
}


def macos_to_posix(code):
    """A macOS BCP 47 language code as a POSIX one: "pt-BR" -> "pt_BR"."""
    parts = code.split('-')
    language, rest = parts[0], parts[1:]
    for subtag in rest:
        if (language, subtag) in _MACOS_SUBTAGS:
            return _MACOS_SUBTAGS[language, subtag]
    regions = [subtag for subtag in rest if len(subtag) == 2 or subtag.isdigit()]
    return '%s_%s' % (language, regions[0]) if regions else language


def _macos_locale(languages):
    """The first of C{languages} with a UTF-8 locale on this Mac, as a
        LANG value, or None."""
    import locale
    saved = locale.setlocale(locale.LC_ALL)
    try:
        for language in languages:
            language = language.split('@')[0]
            # Then the language alone: macOS has no es_419 locale, but es_ES.
            for candidate in (language, language.split('_')[0]):
                name = locale.normalize(candidate).split('.')[0] + '.UTF-8'
                try:
                    locale.setlocale(locale.LC_ALL, name)
                except locale.Error:
                    continue
                return name
        return None
    finally:
        locale.setlocale(locale.LC_ALL, saved)


def _fix_macos_locale(lang):
    """An app started from Finder gets no LANG, so gettext would only find
        English and libintl, under the C locale, ignores LANGUAGE: use the
        user's preferred languages instead."""
    if any(os.environ.get(name) for name in ('LC_ALL', 'LC_MESSAGES', 'LANG')):
        return
    if not lang:
        # Only the first: gettext would take each string missing from its
        # catalog from the next language's.
        preferred = get_macos_preferred_languages()
        if not preferred:
            return
        lang = macos_to_posix(preferred[0])
        os.environ['LANGUAGE'] = lang
    name = _macos_locale([lang])
    if name:
        os.environ['LANG'] = name


def fix_locale(lang=None):
    """This fixes some strange issues to ensure locale and gettext works
    correctly, also within GtkBuilder, even with a non-default locale passed as
    parameter."""
    if platform.is_mac:
        _fix_macos_locale(lang)
    if platform.is_windows:
        lang = lang or _getlang()

        _putenv('LANGUAGE', lang)

        os.environ['LANG'] = lang
        _putenv('LANG', lang)

        os.environ['LC_ALL'] = lang
        _putenv('LC_ALL', lang)
    if lang:
        # This is to support a non-locale UI language:
        os.environ['LANGUAGE'] = lang


def fix_libintl(main_dir):
    """Bind gettext in the libintl since the gettext package doesn't."""
    # See https://bugzilla.gnome.org/show_bug.cgi?id=574520
    from ctypes import cdll
    libintl = cdll.intl
    locale_dir = os.path.join(main_dir, "share", "locale")
    # ctypes needs every argument here as bytes, not str: with no
    # argtypes declared, ctypes marshals a plain str as a wide
    # (wchar_t*) string, which bindtextdomain (a narrow char* function)
    # then reads only up to its first embedded null byte - "virtaal"
    # arrives there as just "v".
    locale_dir = locale_dir.encode(sys.getfilesystemencoding())
    # libgettextpo (the msgfmt check) never binds its own domain.
    for domain in (b"virtaal", b"gettext-tools"):
        libintl.bindtextdomain(domain, locale_dir)
        libintl.bind_textdomain_codeset(domain, b"UTF-8")
    del libintl


def _bundled_macos_libintl(bundle_dir):
    """The frozen macOS .app's own copy of libintl, in Contents/
    Frameworks/ (a sibling of Contents/MacOS/, where bundle_dir
    points) - a separate loaded image from any system copy (e.g.
    Homebrew's), with its own independent gettext state.
    ctypes.util.find_library() only searches system paths, so on a
    machine that also has a system libintl installed, it resolves to
    that wrong instance: GTK's own dgettext() calls, linked against
    the bundled copy, never see anything bound there. None if
    bundle_dir doesn't point at one."""
    frameworks_dir = os.path.join(os.path.dirname(bundle_dir), 'Frameworks')
    for name in ('libintl.8.dylib', 'libintl.dylib'):
        path = os.path.join(frameworks_dir, name)
        if os.path.isfile(path):
            return path
    return None


# GTK's, GLib's and libgettextpo's own gettext domains. Outside Windows
# GTK and GLib bind theirs to their own locale directory (GTK on macOS:
# the main bundle's, Python.app's in a dev checkout), never Virtaal's;
# libgettextpo binds none.
LIBRARY_DOMAINS = (b"gtk30", b"glib20", b"gettext-tools")

# Each library's own binding, restored when Virtaal has no catalog.
_library_default_dirs = {}


def _bind_library_domains(libintl, locale_dir):
    """Point each of LIBRARY_DOMAINS at locale_dir when it holds that
    domain's catalog for the current language, otherwise back at the
    library's own default."""
    import gi
    gi.require_version('Gtk', '3.0')
    from gi.repository import GLib, Gtk  # noqa: F401
    # Each library binds its own domain on first use, overwriting ours:
    # GTK on import, GLib on its first translated message (format_size()
    # translates anything over 1000 bytes).
    GLib.format_size(2000)

    for domain in LIBRARY_DOMAINS:
        _bind_library_domain(libintl, domain, locale_dir)


def _bind_library_domain(libintl, domain, locale_dir):
    import ctypes
    import gettext

    libintl.bindtextdomain.restype = ctypes.c_char_p
    if domain not in _library_default_dirs:
        _library_default_dirs[domain] = libintl.bindtextdomain(domain, None)
    # Same LANGUAGE/LC_ALL/LC_MESSAGES/LANG lookup libintl does.
    if gettext.find(domain.decode(), locale_dir):
        dirname = locale_dir.encode(sys.getfilesystemencoding())
    else:
        dirname = _library_default_dirs[domain]
    if dirname:
        libintl.bindtextdomain(domain, dirname)
        libintl.bind_textdomain_codeset(domain, b"UTF-8")


@cache
def _posix_libintl():
    # find_library() runs ldconfig, gcc and ld on Linux, about 3 ms.
    import ctypes
    import ctypes.util
    libname = None
    if platform.is_mac and platform.is_frozen and platform.bundle_dir:
        libname = _bundled_macos_libintl(platform.bundle_dir)
    if libname is None:
        libname = ctypes.util.find_library('intl')
    return ctypes.CDLL(libname) if libname else ctypes.CDLL(None)


def rebind_library_domain(domain):
    """Bind a library's gettext domain as _bind_library_domains() does,
    again - for a library that binds it itself after startup, as
    gtkspell does for every checker it creates. POSIX only, best-effort."""
    if platform.is_windows:
        return
    try:
        _bind_library_domain(_posix_libintl(), domain, platform.locale_dir)
    except (OSError, AttributeError):
        pass


def bind_libintl_posix(locale_dir):
    """The POSIX equivalent of fix_libintl() above (same underlying
    reason, bugzilla.gnome.org/574520): Gtk.Builder's translatable
    strings go through real C-level gettext, independent of Python's
    own gettext module - without this they keep using whatever locale
    directory the system's default search path points at. Also binds
    GTK's and GLib's own domains (see _bind_library_domains).

    Best-effort and silent on failure.
    """
    try:
        libintl = _posix_libintl()
        libintl.bindtextdomain(b"virtaal", locale_dir.encode(sys.getfilesystemencoding()))
        libintl.bind_textdomain_codeset(b"virtaal", b"UTF-8")
        _bind_library_domains(libintl, locale_dir)
    except (OSError, AttributeError, ImportError, ValueError):
        pass
