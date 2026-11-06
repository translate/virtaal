#!/bin/bash
# Builds dist/Virtaal.app as a real, self-contained bundle: Python, GTK3/
# PyGObject's dylibs, and every dependency vendored inside Contents/ via
# PyInstaller - unlike build.sh's dist/Virtaal.app, this one runs on a
# machine that never had this checkout, Homebrew, MacPorts or GTK3 set up.
#
# This is deliberately a separate script from build.sh, not a replacement
# for it: build.sh is fast (no build step, just wraps this checkout's
# .venv) and useful for quick local iteration; this one is slow
# (PyInstaller has to trace and copy the whole dependency tree) and is
# the one that actually matters for distribution. This also fixes the
# "Python" branding limitation build.sh's bundle still has: PyInstaller
# produces a compiled native bootloader that embeds the interpreter
# directly, never invoking a Framework Python's own launcher, so the
# self-relaunch-into-Resources/Python.app mechanism that blocks the
# launcher-script approach never gets a chance to fire.
set -eu
cd "$(git rev-parse --show-toplevel)"

# A fresh venv, not .venv: PyInstaller bundles whatever an import trace
# reaches, so a stray package can ship a native library that shadows
# GTK's (#3871). Only the package manager's PyGObject and pycairo are
# linked in, not its whole site-packages, which can hold anything
# (GitHub's runners ship pydantic and cryptography there).
BASE_PYTHON="${VIRTAAL_BUILD_PYTHON:-}"
if [ -z "$BASE_PYTHON" ]; then
    probe="$PWD/.venv/bin/python3"
    [ -x "$probe" ] || probe="python3"
    BASE_PYTHON="$("$probe" -c 'import os, sys; print(os.path.join(sys.base_prefix, "bin", "python%d.%d" % sys.version_info[:2]))')"
fi
VENV="$PWD/build/standalone-venv"
rm -rf "$VENV"
"$BASE_PYTHON" -m venv "$VENV"
PYTHON="$VENV/bin/python3"
"$BASE_PYTHON" - "$("$PYTHON" -c 'import sysconfig; print(sysconfig.get_path("purelib"))')" <<'EOF'
import os, sys
import cairo, gi
for mod, dist in ((gi, "PyGObject"), (cairo, "pycairo")):
    site = os.path.dirname(mod.__path__[0])
    # Wheel builds (MacPorts) name it pygobject-*.dist-info.
    meta = [
        os.path.join(site, name)
        for name in os.listdir(site)
        if name.lower().startswith(dist.lower() + "-") and name.endswith(".dist-info")
    ]
    for src in [mod.__path__[0], *meta]:
        os.symlink(src, os.path.join(sys.argv[1], os.path.basename(src)))
EOF
# uv.lock's versions. setup.py imports translate-toolkit to compile .mo
# files, so it has to be present before virtaal's own install.
CONSTRAINTS="$PWD/build/constraints.txt"
devsupport/packaging/export_constraints.sh "$CONSTRAINTS"
"$PYTHON" -m pip install -q -c "$CONSTRAINTS" setuptools wheel pyinstaller translate-toolkit
"$PYTHON" -m pip install -q -c "$CONSTRAINTS" --no-build-isolation ".[spellcheck,termbase]"
"$PYTHON" devsupport/packaging/macos/check_build_venv.py

# setup.py's mo-compile step runs unconditionally as a side effect of
# *any* setup.py invocation (see setup.py's own module docstring) - this
# is the documented way to trigger it without going through pip/build.
"$PYTHON" setup.py --version >/dev/null

# enchant with a hunspell provider, and the dictionaries bundled: en_US
# (the usual source language) and en_GB (checks.po's target language).
# The rest are downloaded (dictionary_source.py).
BUILD_PYTHON="$BASE_PYTHON" devsupport/packaging/macos/build_enchant.sh "$PWD/build/enchant-macos"
rm -rf build/dictionaries/bundled
"$PYTHON" devsupport/packaging/fetch_dictionaries.py build/dictionaries/bundled en_US en_GB

rm -rf build/virtaal dist/Virtaal.app

# See virtaal/__version__.py's build_commit docstring: a frozen build has
# no .git directory or git binary to ask "which commit is this", so write
# the answer down now, while both are still available, for
# Virtaal.app --version (and anything scripted checking it) to read back
# later. Not checked into git (see .gitignore) - virtaal.spec's own
# sys.path.insert(0, ROOT) (repo root first) means this local-tree file
# wins over any installed site-packages copy of virtaal when
# collect_submodules("virtaal") picks it up below.
#
# $VIRTAAL_BUILD_COMMIT lets CI override this: `git rev-parse HEAD` on
# a pull_request-triggered runner is GitHub's own ephemeral
# preview-merge commit, not the branch's real head - fetchable nowhere,
# so useless for a human comparing a downloaded build against their own
# checkout. CI passes the real head SHA explicitly instead.
commit="${VIRTAAL_BUILD_COMMIT:-$(git rev-parse HEAD)}"
echo "commit = \"$commit\"" > virtaal/_build_info.py
echo "Building from commit $commit"

"$PYTHON" -m PyInstaller -y devsupport/packaging/macos/virtaal.spec

# PyInstaller's macOS BUNDLE step relocates data files (share/) into
# Contents/Resources/ (proper Apple convention), but translate-toolkit's
# frozen-mode data lookup (file_discovery.py) only checks next to the
# executable (Contents/MacOS/) - a Windows/PyInstaller-flat-layout
# assumption that doesn't hold for a macOS .app's split layout. A
# symlink is the fix, not patching an external dependency.
ln -sf ../Resources/share dist/Virtaal.app/Contents/MacOS/share

echo "Built dist/Virtaal.app (self-contained)"
