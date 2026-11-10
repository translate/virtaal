
.. _localising_virtaal#localising_virtaal:

Localising Virtaal
******************
The Virtaal project not only tries to help people with doing localisation work,
we also believe that Virtaal itself should be well localised. With this
localisation, you should not only refer to the user interface localisation, but
a complete adaptation of the functional aspects of Virtaal for your language as
well.

Very few of these customisations are required to use Virtaal, but better
customisation for your language should help users with a better user
experience, better productivity and higher quality translations.

.. _localising_virtaal#enabling_your_language:

Enabling your Language
======================

.. _localising_virtaal#display:

Display
-------
Since Virtaal uses Unicode, all languages in Unicode with an appropriate font
should display correctly. If it doesn't display correctly by default on your
system, let us know what font settings were required in Virtaal to fix it, and
some details about your platform and fonts. On GNOME Virtaal will try to use
font settings from the GNOME configuration.

.. _localising_virtaal#input:

Input
-----
Your platform input method should work correctly in Virtaal. If necessary,
select the required input method from the context menu (right click).

.. _localising_virtaal#plural_information:

Plural Information
------------------
It is important (although not strictly required) to know the plural information
for your language so that it is easily selectable as a source or target
language. For more information, see the :wiki:`plurals page
<l10n/pluralforms>`.

.. _localising_virtaal#word_level_features:

Word Level Features
===================

.. _localising_virtaal#spell_checking:

Spell Checking
--------------
On Linux, Virtaal uses the system spell checkers as provided by Enchant for
doing :doc:`spell checking <spell_checking>`.

When Enchant has no dictionary for the language you translate into, Virtaal
downloads one from LibreOffice's dictionaries. If this is not working for your
language, let us know about available spell checkers and their quality and
license for the developers to consider providing to Virtaal users.

.. _localising_virtaal#autocorrect:

Autocorrect
-----------
Virtaal uses LibreOffice's autocorrect files, downloading the one for your
language. If you don't yet have such a file set, we can easily help you to
create it. An easy start is a spreadsheet with a list of common errors and
their respective corrections.

If you are interested in a more powerful solution, feel free to provide some
code.

.. _localising_virtaal#autocomplete:

Autocomplete
------------
Automatic completion currently uses a very simple approach of offering the
words in the current segment's source and target, and after two characters, the
source's placeables and the translations of its terms. Only basic word
segmentation is used. Feel free to contribute something more advanced as needed
for your language.

Numbers from the source are suggested with the separators CLDR gives your
language, in the digits of its default numbering system in CLDR, and then in
your language's native digits where CLDR's default is another set and the
native ones are decimal digits (Chinese numerals aren't). If translations into
your language use other digits than CLDR's default (Latin digits where CLDR has
native ones, or the other way round), let us know.

.. _localising_virtaal#search:

Search
------
Searching is done using the code from :ref:`pogrep <toolkit:pogrep>`. It
supports case (in)sensitive searches, regular expressions, and Unicode
normalisation. Some languages might benefit from language specific
normalisation.

.. _localising_virtaal#quality_checks:

Quality Checks
==============

Virtaal provides access to the quality checks of :ref:`pofilter
<toolkit:pofilter>`. Several customisations are possible for your language,
like disabling some tests, customising the behaviour, or language specific
checks.

.. _localising_virtaal#more:

More
====
If you are interested in any other useful functionality that can enhance
Virtaal for use with your language, let us look at how to integrate it. Adding
extra terminology sources, translation memory services, machine translation
services is usually very simple.

Check if your language is already supported with :doc:`automatic terminology
assistance <autoterm>` and talk to the Virtaal developers about adding support
for your language.

.. _localising_virtaal#user_interface_localisation:

User Interface Localisation
===========================

Here we give some pointers to help localisers of the Virtaal interface.

Some instructions:

- Translate level 1 first: what everyone sees, from the welcome screen and
  menus to editing a file. Virtaal ships a language once its level 1 is
  translated: every core message (the welcome screen and menus), and all
  but three of the rest. Level 2 is settings and screens seen once, level 3
  everything else; ``po/virtaal.priorities.yaml`` gives each message its
  level.
  `Translate Virtaal <https://virtaal.translatehouse.org/translate.html>`_
  shows where each language stands, and has a translation pack for each
  language: its ``-level1.po`` files hold level 1, its ``-level2.po`` files
  levels 1 and 2. In Virtaal, the :ref:`Priority mode
  <using_virtaal#priority_mode>` moves between a level's untranslated
  messages.
- Check `po/ <https://github.com/translate/virtaal/tree/main/po>`_ for
  whether your language already has a ``.po`` file - if so, that's
  your starting point rather than a blank one.
- Otherwise, get the `latest POT file
  <https://github.com/translate/virtaal/raw/main/po/virtaal.pot>`_ and
  start a new translation from it (any PO editor works - including
  Virtaal itself).
- Be very familiar with all the :doc:`features <features>` of Virtaal,
  especially :doc:`placeables <placeables>`.
- To see your translation in Virtaal, run Virtaal from a checkout (see
  :doc:`building`) with ``bin/virtaal --lang <code>``: it compiles
  ``po/<code>.po`` whenever that has changed. Merge a pack into
  ``po/<code>.po`` first, with
  ``po/level-pack.py --merge <code> <code>-level1.po``. Here are some issues
  you might want to give specific attention to:

  - Check for clashes of access keys that should be accessible in the main
    application window.  These are all the main menu items, all the items in
    the search navigation, and all the access keys in the editing area.
  - Check for the strings that have limited space to show. These should be
    marked in the PO file for your attention.  They are usually the
    descriptions of the TM backends.  Try to get suggestions from these to see
    how much space is available.  It is usually around 11 characters in the
    worst case.

- Submit your translated ``.po`` file as a `pull request
  <https://github.com/translate/virtaal/pulls>`_ (see `CONTRIBUTING.md
  <https://github.com/translate/virtaal/blob/main/CONTRIBUTING.md>`_)
  - or, if you're not comfortable with git, zip it and send it with the
  `Translation update
  <https://github.com/translate/virtaal/issues/new?template=translation_update.yml>`_
  form instead.
- We currently use the InnoSetup installer for building our Windows installers.
  You might want to check that the localisation for your language is there and
  an official translation.
- For translators with non-Latin scripts, you can customise the image on the
  welcome screen. Send us the text and your desired font to start the process.
  If you prefer to edit it yourself, get in contact with us and ensure you are
  working on the SVG, not the PNG.
