# Run PyInstaller with this spec from the repo root:
#   pyinstaller -y devsupport/packaging/macos/virtaal.spec
# (or via devsupport/packaging/macos/build_standalone.sh, which also
# handles the mo-compile prerequisite - see that script's header for why
# this exists alongside build.sh rather than replacing it.)
#
# The parts shared with the Windows spec are in
# devsupport/packaging/pyinstaller_common.py.
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(os.getcwd())
PACKAGING = ROOT / "devsupport" / "packaging" / "macos"

sys.path.insert(0, str(ROOT))
from virtaal.__version__ import ver as virtaal_version  # noqa: E402
from virtaal.support.libi18n.lite import bundle_languages  # noqa: E402

sys.path.insert(0, str(PACKAGING))
from generate_info_plist import bundle_localizations, bundle_version, document_types  # noqa: E402
from minimum_macos import minimum_macos  # noqa: E402
from package_prefix import Packages  # noqa: E402

sys.path.insert(0, str(ROOT / "devsupport" / "packaging"))
import pyinstaller_common as common  # noqa: E402

LANGUAGES = common.languages(ROOT)
mo_files = common.mo_files(ROOT)
# Homebrew or MacPorts.
PACKAGES = Packages()


# gtkosx_application_init() (gtk-mac-integration's own C code) rebinds
# its gettext domain to <bundle>/Contents/Resources/share/locale
# whenever it detects real bundle identity - true for every frozen
# build - so without its own locale files landing there too, the
# "Hide"/"Quit"/"Services"/"Show All"/"About %s" strings it builds
# itself always fall back to English, regardless of UI language.
_gtkmac_locale_dir = PACKAGES.gtkmac_locale_dir()
# libgettextpo, for the msgfmt check (virtaal/support/gettextpo.py). Loaded
# with ctypes, so nothing else pulls it in.
GETTEXTPO = PACKAGES.prefix("gettext") / "lib" / "libgettextpo.0.dylib"
if not GETTEXTPO.is_file():
    raise SystemExit("libgettextpo not found: %s" % GETTEXTPO)
# And the package manager's libraries it links, which it looks for at the top of
# Frameworks/. On Intel nothing else puts these there: pycurl's own
# libunistring goes in its .dylibs/, and the libintl there is an older one
# (without gl_get_setlocale_null_lock) unless it's this one.
GETTEXTPO_DEPS = [
    Path(line.split()[0])
    for line in subprocess.run(
        ["otool", "-L", str(GETTEXTPO)],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()[2:]
    if line.split()[0].startswith(PACKAGES.library_roots)
]

# Adwaita, as a run from source has (not its cursors: GTK uses macOS's).
# Its icons are SVG, so they need librsvg's GdkPixbuf loader too.
ADWAITA = PACKAGES.prefix("adwaita-icon-theme") / "share" / "icons" / "Adwaita"
ADWAITA_PARTS = ["index.theme", "symbolic", "scalable", "16x16"]
SVG_LOADER = PACKAGES.svg_loader()
for _required in [ADWAITA / part for part in ADWAITA_PARTS] + [SVG_LOADER]:
    if not _required.exists():
        raise SystemExit(
            "Not found (%s): %s"
            % (PACKAGES.install_hint("adwaita-icon-theme", "librsvg"), _required)
        )

gtkmac_mo_files = [
    (str(p), str(Path("share", "locale") / p.relative_to(_gtkmac_locale_dir).parent))
    for p in (_gtkmac_locale_dir.rglob("*.mo") if _gtkmac_locale_dir.is_dir() else [])
    if p.relative_to(_gtkmac_locale_dir).parts[0] in bundle_languages(LANGUAGES)
]

# build_standalone.sh builds this enchant, with its hunspell provider,
# and fetches the dictionaries. It replaces the package manager's
# libenchant, which
# GtkSpell links; pyi_rth_spelling.py points pyenchant at it.
ENCHANT_PREFIX = ROOT / "build" / "enchant-macos" / "opt" / "virtaal-enchant"
ENCHANT_LIBRARY = ENCHANT_PREFIX / "lib" / "libenchant-2.2.dylib"
ENCHANT_PROVIDERS = [
    ENCHANT_PREFIX / "lib" / "enchant-2" / name for name in ("enchant_hunspell.so",)
]
DICTIONARIES = ROOT / "build" / "dictionaries" / "bundled"
for _required in [ENCHANT_LIBRARY] + ENCHANT_PROVIDERS:
    if not _required.is_file():
        raise SystemExit("Not found (run build_standalone.sh): %s" % _required)

datas = common.datas(ROOT) + [
    # CFBundleTypeIconFile below (via document_types()) names this
    # file directly, but PyInstaller's BUNDLE step only auto-copies
    # the icon passed to EXE/BUNDLE's own icon= argument - anything
    # referenced solely from info_plist needs its own datas entry to
    # actually land in Contents/Resources.
    (str(ROOT / "devsupport" / "mac-bundle" / "VirtaalDocument.icns"), "."),
]
datas += [
    (
        str(ADWAITA / part),
        "share/icons/Adwaita" if part == "index.theme" else "share/icons/Adwaita/" + part,
    )
    for part in ADWAITA_PARTS
]
datas += mo_files + gtkmac_mo_files
datas += [(str(p), "share/hunspell") for p in sorted(DICTIONARIES.iterdir())]

a = Analysis(  # noqa: F821
    [str(ROOT / "bin" / "virtaal")],
    pathex=[str(ROOT)],
    binaries=(
        [(str(GETTEXTPO), ".")]
        + [(str(dep), ".") for dep in GETTEXTPO_DEPS]
        + [(str(SVG_LOADER), "lib/gdk-pixbuf/loaders")]
        + [(str(ENCHANT_LIBRARY), ".")]
        + [(str(p), "libenchant/lib/enchant-2") for p in ENCHANT_PROVIDERS]
    ),
    datas=datas,
    hiddenimports=common.hiddenimports(),
    hooksconfig=common.hooksconfig(
        LANGUAGES,
        # Optional native macOS menu-bar integration (mainview.py's
        # try/except-gated GtkosxApplication block) - statically imported,
        # so the gi hook would bundle it regardless; declared to match the
        # gi.require_version() call rather than whatever the hook guesses.
        module_versions={"GtkosxApplication": "1.0", "GtkSpell": "3.0"},
        # Not every theme in the package manager's share/icons: Adwaita is
        # bundled above, without its cursors.
        icons=["hicolor"],
    ),
    hookspath=[str(ROOT / "devsupport" / "packaging" / "pyinstaller-hooks")],
    runtime_hooks=[str(PACKAGING / "pyi_rth_spelling.py")],
    excludes=common.EXCLUDES,
    noarchive=False,
)
a.datas = common.trim(a.datas, ROOT)

# The GdkPixbuf hook's loader cache lists gdk-pixbuf's own loaders only;
# add the SVG one, at the path the hook uses for the rest.
_LOADER_CACHE = next(src for dest, src, _kind in a.datas if dest == "lib/gdk-pixbuf/loaders.cache")
_svg_entry = subprocess.run(
    [str(PACKAGES.query_loaders()), str(SVG_LOADER)],
    capture_output=True,
    text=True,
    check=True,
).stdout.replace('"' + str(SVG_LOADER.parent.parent), '"@executable_path/lib/gdk-pixbuf')
with open(_LOADER_CACHE, "a", encoding="utf-8") as _cache:
    _cache.write(
        "\n"
        + "\n".join(line for line in _svg_entry.splitlines() if not line.startswith("#"))
        + "\n"
    )

# One enchant, ours: GtkSpell's dependency on the package manager's
# resolves to the same name.
a.binaries = [
    (dest, str(ENCHANT_LIBRARY) if dest == ENCHANT_LIBRARY.name else src, kind)
    for dest, src, kind in a.binaries
]
_spelling = sorted(
    (dest, os.path.realpath(src))
    for dest, src, _kind in a.binaries
    if "enchant" in os.path.basename(dest) or "aspell" in os.path.basename(dest)
)
_expected = sorted(
    [(ENCHANT_LIBRARY.name, str(ENCHANT_LIBRARY.resolve()))]
    + [("libenchant/lib/enchant-2/" + p.name, str(p.resolve())) for p in ENCHANT_PROVIDERS]
)
if _spelling != _expected:
    raise SystemExit("Bundled the wrong enchant: %r" % _spelling)
# The Toolkit's spelling check imports enchant.checker.
if "enchant.checker" not in {entry[0] for entry in a.pure}:
    raise SystemExit("enchant.checker isn't bundled")
# The spell checker plugin needs GtkSpell's typelib.
if not any(dest.endswith("GtkSpell-3.0.typelib") for dest, _src, _kind in a.datas + a.binaries):
    raise SystemExit("GtkSpell-3.0.typelib isn't bundled")

# Nothing from another package manager's libraries: a machine can have
# Homebrew and MacPorts both.
_allowed = PACKAGES.library_roots + (str(ROOT) + "/", "/usr/lib/", "/System/")
_foreign = sorted(
    {
        os.path.realpath(src)
        for _dest, src, _kind in a.binaries
        if not os.path.realpath(src).startswith(_allowed)
    }
)
if _foreign:
    raise SystemExit("Bundled libraries from outside %s: %r" % (PACKAGES.name, _foreign))

# gtkmac_mo_files are among the copies Virtaal's own catalogs must beat.
common.check_catalogs(a.datas, mo_files, LANGUAGES)

pyz = PYZ(a.pure, a.zipped_data)  # noqa: F821

exe = EXE(  # noqa: F821
    pyz,
    a.scripts,
    icon=str(ROOT / "devsupport" / "virtaal.icns"),
    **common.EXE_OPTIONS,
)

coll = COLLECT(exe, a.binaries, a.zipfiles, a.datas, **common.COLLECT_OPTIONS)  # noqa: F821

app = BUNDLE(  # noqa: F821
    coll,
    name="Virtaal.app",
    icon=str(ROOT / "devsupport" / "virtaal.icns"),
    bundle_identifier="org.translatehouse.virtaal",
    version=virtaal_version,
    info_plist={
        "CFBundleDisplayName": "Virtaal",
        "CFBundleName": "Virtaal",
        # User-visible, so it keeps the pre-release label (as Firefox does);
        # CFBundleVersion is the machine-comparable one.
        "CFBundleShortVersionString": virtaal_version,
        "CFBundleVersion": bundle_version(virtaal_version),
        "NSHumanReadableCopyright": common.COPYRIGHT,
        # Homebrew's and MacPorts' binaries target the build machine's macOS (#4369).
        "LSMinimumSystemVersion": minimum_macos(src for _dest, src, _kind in a.binaries),
        "LSApplicationCategoryType": "public.app-category.productivity",
        "NSHighResolutionCapable": True,
        "NSPrincipalClass": "NSApplication",
        "CFBundleDocumentTypes": document_types(),
        "CFBundleLocalizations": bundle_localizations(LANGUAGES),
    },
)
