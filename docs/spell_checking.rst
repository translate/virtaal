
.. _spell_checking#spell_checking:

Spell Checking
**************
Virtaal provides spell checking for translators to see possible typing and
spelling mistakes.  Where the relevant spell checkers are available, it will be
enabled for both the source and target text.  Possible misspellings will be
underlined in red, and the context menu could provide suggestions and the
ability to add it to the personal word list.

The Windows and macOS packages, the Flatpak and the AppImage include spell
checking. When there is no dictionary for the language you translate into,
Virtaal downloads one from `LibreOffice's dictionaries
<https://github.com/LibreOffice/dictionaries>`_.

.. _spell_checking#windows:

Windows
=======
The Windows package includes the English (US and UK) dictionaries. To add a
Hunspell dictionary of your own, copy its ``.aff`` and ``.dic`` files into
``%LOCALAPPDATA%\enchant\hunspell``, where Virtaal also keeps the ones it
downloads. For a language with no Hunspell dictionary there, Virtaal uses
Windows' own spell checker if it can check that language, instead of
downloading one.

.. _spell_checking#macos:

macOS
=====
The macOS package includes the English (US and UK) dictionaries. To add a
Hunspell dictionary of your own, copy its ``.aff`` and ``.dic`` files into
``~/Library/Spelling``, where Virtaal also keeps the ones it downloads.

To run Virtaal from source, install ``enchant`` and ``gtkspell3`` with
Homebrew (see :doc:`building`).

.. _spell_checking#linux:

Linux
=====
To run Virtaal from source or from your distribution's own package, you need
to have the following packages installed:

- enchant
- pyenchant
- gtkspell3 (accessed via GObject Introspection - e.g.
  ``gir1.2-gtkspell3-3.0`` on Debian/Ubuntu)
- Spell checkers for the languages that you are interested in (all checkers
  supported by your enchant installation should be usable)
