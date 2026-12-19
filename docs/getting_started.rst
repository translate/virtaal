.. _getting_started#getting_started:

Getting Started
***************

.. _getting_started#install:

Install
=======
Download Virtaal from the `Releases page
<https://github.com/translate/virtaal/releases>`_:

- **Windows:** run ``virtaal-<version>-setup.exe``. It needs no admin rights.
  To open translation files from Explorer, tick the option to associate
  Virtaal with them.
- **macOS:** open ``Virtaal-macos-arm64.dmg`` (Apple Silicon) or
  ``Virtaal-macos-x86_64.dmg`` (Intel) and drag Virtaal to Applications. You
  need macOS 15 (Sequoia) or later.
- **Linux, Flatpak:** install the ``.flatpak`` file with ``flatpak install
  --user`` (:ref:`details <getting_started#flatpak>`).
- **Linux, AppImage (beta):** make the file executable and run it
  (:ref:`details <getting_started#appimage>`).

To build Virtaal yourself, see :doc:`building`.

.. _getting_started#first_start:

First Start
===========
Virtaal opens on a start page: :guilabel:`Open`, your recent files, and a
short :guilabel:`Tutorial` to practise on. It asks for nothing up front:

- **Languages** come from the file you open. If the file doesn't say,
  Virtaal uses the pair you used last; the first time, that's English and
  your system's language. The pair shows at the bottom right of the window:
  click it to choose another. If the two are the same, a bar at the top
  offers to change them.
- **Your name and e-mail address:** the first time you save a PO file,
  Virtaal asks for them, and for your team if you like, to put in the file's
  header. It remembers them; to change them, open
  :menuselection:`Edit --> Preferences` (:menuselection:`Virtaal -->
  Settings…` on macOS).

.. _getting_started#translate_a_file:

Translate a File
================
#. Open a file with :menuselection:`File --> Open` (:kbd:`Ctrl+O`;
   :kbd:`Cmd+O` on macOS). Virtaal opens PO, XLIFF, Qt ``.ts``, TMX and
   :ref:`other formats <features#wide_format_support>`.
#. Type the translation in the box under the source text.
#. Press :kbd:`Enter` to go to the next unit.
#. Save with :menuselection:`File --> Save` (:kbd:`Ctrl+S`; :kbd:`Cmd+S` on
   macOS).

.. _getting_started#five_keys_worth_knowing:

Five Keys Worth Knowing
=======================

.. list-table::
   :header-rows: 1

   * - Windows and Linux
     - macOS
     - What it does
   * - :kbd:`Enter`
     - :kbd:`Return`
     - Go to the next unit
   * - :kbd:`Ctrl+Enter`
     - :kbd:`Control+Return`
     - Change the unit's state one step, for example from Needs work to
       Translated, and go to the next unit
   * - :kbd:`Ctrl+Up`, :kbd:`Ctrl+Down`
     - :kbd:`Cmd+Up`, :kbd:`Cmd+Down`
     - Go to the previous or next unit
   * - :kbd:`Ctrl+1`
     - :kbd:`Cmd+1`
     - Use the first suggestion shown under the unit
   * - :kbd:`Alt+Down`
     - :kbd:`Option+Down`
     - Insert the selected :doc:`placeable <placeables>`: a number, tag or
       variable from the source

:menuselection:`Help --> Keyboard Shortcuts` (:kbd:`Ctrl+?`; :kbd:`Cmd+/` on
macOS) lists them all.

.. _getting_started#where_to_go_next:

Where to Go Next
================
- :doc:`using_virtaal`: navigation modes, search, suggestions and the other
  time savers.
- :doc:`suggestions`: where suggestions come from, and how to turn on more.
- :doc:`checks` and :doc:`placeables`.
- :doc:`tips`: where your settings are, and how to recover unsaved changes.

.. _getting_started#installing_on_linux:

Installing on Linux
===================

.. _getting_started#flatpak:

Flatpak
-------
Pick the ``.flatpak`` for your machine (``x86_64`` or ``aarch64``) and install
it, for example::

  flatpak install --user Virtaal-linux-x86_64.flatpak

This also installs the GNOME runtime from Flathub if it's missing. The bundle
doesn't update itself: install each new release the same way.

If you run Virtaal in a language your desktop isn't set to, GTK's own labels
(Save, Close, Quit, Properties and parts of some dialogs) stay in English.
Flatpak downloads GTK's translations only for the desktop's languages. Add the
language you want and update, for example for Afrikaans::

  flatpak config --user --set extra-languages af
  flatpak update --user

``--set`` replaces the whole value, so run ``flatpak config --user`` first to
see the current settings, and to add a language keep the existing ones in the
``;``-separated list (``de;af``). If ``languages`` is set, ``extra-languages``
is ignored: add the language to that list instead, for example ``flatpak
config --user --set languages "en;af"``. For a system-wide install, use
``--system`` instead of ``--user`` (needs admin rights).

.. _getting_started#appimage:

AppImage (Beta)
---------------
Pick the one for your machine (``x86_64`` or ``aarch64``); it needs Ubuntu
24.04's glibc or a newer one. It runs from wherever you save it: make it
executable and run it, for example::

  chmod +x Virtaal-linux-x86_64.AppImage
  ./Virtaal-linux-x86_64.AppImage

It adds itself to your applications menu.
