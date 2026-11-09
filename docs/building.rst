
.. _building#building:

Building
********

To build Virtaal yourself, you will need a packaged archive of the Virtaal
source code, or obtain it directly from Git.

To get the source code directly from Git use this command::

  git clone https://github.com/translate/virtaal.git

.. _building#required_packages:

Required Packages
=================

- Python 3.11 or newer
- GTK3, PyGObject, and cairo - a system prerequisite, not something
  ``pip install`` provisions on its own; see
  ``.github/workflows/ci.yml`` for exactly what each platform's CI job
  installs:

  - Linux: ``python3-gi``/``gir1.2-gtk-3.0``/``libcairo2-dev`` or similar
  - macOS: Homebrew's ``pygobject3``/``gtk+3``/``cairo``
  - Windows: `gvsbuild <https://github.com/wingtk/gvsbuild>`_
- `pycairo <https://pypi.org/project/pycairo/>`_ - also needs
  installing separately (``pip install pycairo``), not part of
  ``pip install .``
- `Translate Toolkit <https://pypi.org/project/translate-toolkit/>`_, with
  its ``levenshtein`` extra (`RapidFuzz <https://pypi.org/project/RapidFuzz/>`_)
  for fast fuzzy matching
- `fluent.syntax <https://pypi.org/project/fluent.syntax/>`_ - Fluent
  (``.ftl``) files
- `lxml <https://pypi.org/project/lxml/>`_
- `PycURL <https://pypi.org/project/pycurl/>`_
- `certifi <https://pypi.org/project/certifi/>`_
- `diff_match_patch <https://pypi.org/project/diff-match-patch/>`_
- `cheroot <https://pypi.org/project/cheroot/>`_
- `Bottle <https://pypi.org/project/bottle/>`_
- `pycountry <https://pypi.org/project/pycountry/>`_
- `PyYAML <https://pypi.org/project/PyYAML/>`_
- `Babel <https://pypi.org/project/babel/>`_

The remaining Python packages above are all declared in ``pyproject.toml`` and
installed automatically by ``pip install .`` - only GTK3/PyGObject/cairo
and pycairo need installing separately first. ``pyproject.toml`` also
has two extras, ``spellcheck`` (pyenchant) and ``termbase``
(access-parser), and dependency groups for development: ``test`` (see
:doc:`testing`), ``docs`` (Sphinx), ``type-check``, ``gtk`` (PyGObject
and pycairo), ``build-app`` (PyInstaller, dmgbuild), ``lint`` and
``manifest``. ``uv.lock`` has the exact version of every package,
indirect ones included.

.. _building#optional_packages:

Optional Packages
=================

These are not build dependencies but usually improve the user experience.

- Enchant, pyenchant (``pip install .[spellcheck]``) and GtkSpell3 --
  provides all :doc:`spell checking <spell_checking>` functionality.
  The frozen Windows/macOS builds already bundle enchant + one starter
  dictionary each; only a from-source checkout needs these installed
  separately.
- GNU gettext's libgettextpo -- for the :ref:`msgfmt check
  <checks#msgfmt>`; without it, that check is left out:

  - Linux: ``libgettextpo0`` or similar
  - macOS: Homebrew's ``gettext``, already installed with ``gtk+3``
  - Windows: ``gettextpo.dll``, part of gvsbuild's GTK3 build
- access-parser (``pip install .[termbase]``) -- reads Trados Studio /
  MultiTerm termbases (.sdltb); the Windows and macOS packages, the Flatpak and
  the AppImage already include it
- iso-codes -- if you want translated language names
- glib-networking -- uses the desktop's proxy settings on Linux; usually
  installed with GTK
- The optional fts3 module for sqlite3 will be used if it is available -
  provides speedups with TM retrieval  (it is safe to just overwrite a better
  sqlite library over the one available in Python for Windows)

.. _building#unix:

UNIX
====

You should be able to run Virtaal from the source tree. If you would like to
install Virtaal::

  pip install .

To get ``uv.lock``'s versions in ``.venv`` instead, use
`uv <https://docs.astral.sh/uv/>`_::

  uv sync --extra spellcheck --extra termbase --group gtk

.. _building#distribution_packagers:

Distribution Packagers
----------------------
For users running from a tarball, we do some dependency checking when starting
Virtaal to be able to give accurate error messages in case of missing
dependencies. However, if you have all of these sorted out in your package
dependencies, there is no need for Virtaal to do this any more. In the file
``virtaal/cli.py``, uncomment the line

.. code-block:: python

   #packaged = True

by removing the hash sign. This way Virtaal can start a bit quicker with no
loss of functionality.

.. _building#flatpak:

Linux (Flatpak)
===============

Requires `flatpak and flatpak-builder
<https://docs.flatpak.org/en/latest/first-build.html>`_, plus the
``org.gnome.Platform``/``org.gnome.Sdk`` runtime at version 51::

  flatpak remote-add --if-not-exists --user flathub \
    https://dl.flathub.org/repo/flathub.flatpakrepo
  flatpak install --user flathub org.gnome.Platform//51 org.gnome.Sdk//51

  cd devsupport/packaging/flatpak
  flatpak-builder --user --install-deps-from=flathub --force-clean \
    --repo=repo build-dir io.github.translate.Virtaal.yml

This produces a local build in ``build-dir``, runnable directly with::

  flatpak-builder --run build-dir io.github.translate.Virtaal.yml virtaal

``virtaal-python-deps.yaml`` is machine-generated from
``pyproject.toml`` via flatpak-builder-tools' `flatpak-pip-generator
<https://github.com/flatpak/flatpak-builder-tools/tree/master/pip>`_
and shouldn't be hand-edited except where noted in its own comments.
Each package in it that ``pyproject.toml`` pins or ``uv.lock`` lists
must be at that version; the ``check-flatpak-deps-sync`` pre-commit
check fails otherwise.

To make the single-file bundle CI attaches to each release::

  flatpak build-bundle \
    --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo \
    repo Virtaal-linux-x86_64.flatpak io.github.translate.Virtaal

flatpak-builder builds for whatever CPU architecture it runs on - a
real aarch64 CI runner and an aarch64 ``org.gnome.Platform`` runtime
both already exist, so CI builds, smoke-tests and bundles both x86_64
and aarch64 as a matrix, rather than shipping only one.

.. _building#appimage:

Linux (AppImage)
================

The AppImage is a beta. It's a PyInstaller bundle of Virtaal, Python,
GTK and the spell checker, packed with `appimagetool
<https://github.com/AppImage/appimagetool>`_. Build it on Ubuntu 24.04:
the AppImage runs on distributions with the same or a newer glibc.
Install the packages listed at the top of
``devsupport/packaging/linux/build_appimage.sh`` and uv (the build takes
``uv.lock``'s versions of the Python packages), then::

  xvfb-run -a devsupport/packaging/linux/build_appimage.sh

(``xvfb-run`` only without a display: PyInstaller imports Virtaal's
modules, which start GTK.) This produces
``build/appimage/Virtaal-linux-<arch>.AppImage`` for the machine's
architecture.

The AppImage uses the host's spelling dictionaries (``/usr/share/hunspell``)
and the ones Virtaal downloads. When it starts, it adds its own menu entry
and icon (``virtaal-appimage`` in ``~/.local/share``), pointing at the
AppImage file and without file associations. It leaves out the libraries every desktop
already has: libxcb, the Wayland client libraries, fontconfig and
freetype.

To check it in bare distribution images (needs Docker)::

  devsupport/packaging/linux/smoke_test_distro.sh fedora:45 \
    build/appimage/Virtaal-linux-x86_64.AppImage

.. _building#windows:

Windows
=======

Requires `gvsbuild <https://github.com/wingtk/gvsbuild>`_'s GTK3
build, `Inno Setup <https://jrsoftware.org/isinfo.php>`_ and
`uv <https://docs.astral.sh/uv/>`_, in addition to the
running-from-source prerequisites above. Build with Python 3.14, as CI
does: with 3.15, the bundle can't load unicode-segmentation-rs, which
translate-toolkit needs. In a shell set up for gvsbuild and MSVC as
``ci.yml``'s ``build-windows-installer`` job does, install
``uv.lock``'s versions of the Python packages, let Python load GTK3's
DLLs (it doesn't search ``PATH`` for them), build enchant with its
hunspell and winspell (Windows' own spell checker) providers and
GtkSpell against it, and build::

  uv sync --python 3.14 --locked --no-editable --extra spellcheck --extra termbase --group gtk --group build-app
  .venv\Scripts\Activate.ps1
  Set-Content .venv\Lib\site-packages\sitecustomize.py "import os; os.add_dll_directory(r'C:\gtk\bin')"
  devsupport\packaging\windows\build_enchant.ps1 C:\enchant
  devsupport\packaging\windows\build_gtkspell.ps1 C:\gtkspell C:\enchant
  $env:PATH += ";C:\gtkspell\bin"
  $env:GI_TYPELIB_PATH += ";C:\gtkspell\lib\girepository-1.0"
  devsupport\packaging\windows\build_standalone.ps1
  devsupport\packaging\windows\build_installer.ps1

``build_standalone.ps1`` produces a frozen ``dist\virtaal\`` tree
(PyInstaller, one-dir mode - see that script's own comments for why not
``--onefile``); ``build_installer.ps1`` wraps it into a single
``virtaal-<version>-setup.exe`` via Inno Setup
(``devsupport/packaging/windows/virtaal.iss``).

.. _building#macos:

macOS
=====

Install the running-from-source prerequisites above with Homebrew
(``pygobject3 gtk+3 gtk-mac-integration``, plus ``enchant gtkspell3``
for spell checking) and `uv <https://docs.astral.sh/uv/>`_. Homebrew's
PyGObject is built for Homebrew's own Python, and a plain venv can't
see it at all: create the venv from that Python with
``--system-site-packages``, then install ``uv.lock``'s versions of the
other Python packages into it::

  brew install pygobject3 gtk+3 gtk-mac-integration enchant gtkspell3 uv
  uv venv --system-site-packages --python "$(brew --prefix)/bin/python3"
  uv sync --locked --extra spellcheck --group test
  .venv/bin/python bin/virtaal

Building a distributable ``.app``/``.dmg`` uses `PyInstaller
<https://pyinstaller.org/>`_ and `dmgbuild
<https://dmgbuild.readthedocs.io/>`_, at ``uv.lock``'s versions, on top
of the above. It builds enchant with its hunspell provider (which needs
hunspell, groff and pkg-config) and bundles Homebrew's Adwaita icon
theme with librsvg to draw it::

  brew install hunspell groff pkg-config adwaita-icon-theme librsvg
  devsupport/packaging/macos/build_standalone.sh
  devsupport/packaging/macos/codesign_app.sh
  devsupport/packaging/macos/build_dmg.sh

The first produces ``dist/Virtaal.app`` (PyInstaller, settings in
``devsupport/packaging/macos/virtaal.spec``), building in its own fresh
``build/standalone-venv`` rather than ``.venv`` (from ``.venv``'s
base Python, or ``VIRTAAL_BUILD_PYTHON``), and fails if that venv
can see packages Virtaal doesn't depend on (PyInstaller may bundle
them); the second signs it with
the hardened runtime; the third installs dmgbuild into that venv and
wraps the app into ``dist/Virtaal.dmg``
(settings in ``devsupport/packaging/macos/dmgbuild-settings.py``;
dmgbuild needs macOS 14 or later).
CI's ``build-macos-app`` job runs these same scripts and uploads the
results as workflow artifacts on pushes to ``main`` and ``v*`` tags,
on every merge-queue run, and on pull requests that change
macOS-relevant files (``macos-scope`` in ``ci.yml`` lists them).

``codesign_app.sh`` signs ad-hoc unless ``CODESIGN_IDENTITY`` names a
"Developer ID Application" certificate in your keychain, in which case
``build_dmg.sh`` signs the ``.dmg`` too. A Developer ID build can then
be notarized and stapled with an App Store Connect API key::

  APPLE_API_KEY_PATH=AuthKey_XXXXXXXXXX.p8 APPLE_API_KEY_ID=XXXXXXXXXX \
  APPLE_API_ISSUER_ID=<issuer-uuid> \
    devsupport/packaging/macos/notarize.sh dist/Virtaal.dmg

CI does all of this when the repository has the ``MACOS_CERTIFICATE``
(base64 ``.p12``), ``MACOS_CERTIFICATE_PWD``, ``APPLE_API_KEY``
(base64 ``.p8``), ``APPLE_API_KEY_ID`` and ``APPLE_API_ISSUER_ID``
secrets. Pull requests aren't notarized, and merge-queue runs are
only when the queued change touches one of those macOS-relevant files
or its files can't be listed.

This produces a single-architecture build matching whatever Python
and package manager it's built with - neither ships universal2 GTK3,
so there's no ``lipo``-style fat binary available here.
An arm64-only build won't run on an Intel Mac at all (Rosetta 2 only
translates x86_64 -> arm64, never the reverse), so CI builds both
architectures separately (a matrix job - see ``build-macos-app`` in
``ci.yml`` for the current runner labels) and uploads them as
separate artifacts (``Virtaal-macos-app-arm64``/``-x86_64`` and the
``.dmg`` equivalents) rather than one universal bundle.

MacPorts
--------

Homebrew no longer supports Intel Macs, so the Intel app is built with
MacPorts. GTK has to use Quartz, not X11, and MacPorts has no prebuilt
Quartz GTK, so the first install compiles it (under an hour on CI's
Intel runner)::

  echo "-x11 +quartz" | sudo tee -a /opt/local/etc/macports/variants.conf
  sudo port install python314 py314-gobject3 py314-cairo gtk3 \
    gtk-osx-application-gtk3 enchant2 gtkspell3 gettext-tools-libs \
    hunspell groff pkgconfig adwaita-icon-theme librsvg curl-ca-bundle uv
  sudo ln -sf /opt/local/lib/gtkmacintegration-gtk3/girepository-1.0/GtkosxApplication-1.0.typelib \
    /opt/local/lib/girepository-1.0/
  sudo ln -sf /opt/local/share/gtkmacintegration-gtk3/gir-1.0/GtkosxApplication-1.0.gir \
    /opt/local/share/gir-1.0/
  VIRTAAL_BUILD_PYTHON=/opt/local/bin/python3.14 devsupport/packaging/macos/build_standalone.sh

The links put gtk-mac-integration's typelib where PyGObject looks for
it and its ``.gir`` where PyInstaller does; without them the app has
no native menu bar.
The scripts use MacPorts when the building Python is MacPorts' one
(``VIRTAAL_MACOS_PACKAGES=macports`` or ``homebrew`` overrides that).
To run from source, create the venv with
``uv venv --system-site-packages --python /opt/local/bin/python3.14``.
CI pins the MacPorts release and ports tree (``MACPORTS_*`` in
``build-macos-app``) and caches the installed ``/opt/local``.
