
.. _features#virtaal_features:

Virtaal Features
****************
Virtaal has many features for beginners and advanced users.

.. _features#ideal_for_beginners:

Ideal for Beginners
===================
.. toctree::
   :maxdepth: 1
   :hidden:

   checks
   weblookups

Virtaal is perfect for the new member on your team:

- Simple and intuitive layout
- Colour highlighting
- :doc:`Quality checks <checks>`
- Displays comments from programmers and previous translators
- Displays context (like msgctxt in PO)
- Easy way to :doc:`look-up <weblookups>` selected text on the web
- Tutorial and :wiki:`guide <guide/start>` for localisation available from the
  Help menu

.. _features#productive_environment:

Productive Environment
======================
Virtaal will make you more productive

.. toctree::
   :maxdepth: 1
   :hidden:

   placeables
   autoterm
   amagama

- Fast and easy navigation within the file
- Auto-correction of common mistakes
- Auto-completion of long words
- Automatic sensing of the initial cursor position
- Copying original string to target string taking your language's punctuation
  rules into account
- Highlighting and copying :doc:`placeables <placeables>` from the source text
- Easily find your work by moving between the units that are untranslated or
  fuzzy
- Translate the most important messages first, with a project's
  :doc:`priority file <priority_files>`
- Automatically update the PO header when saving
- Terminology help. Suggestions can come from:

  - Local files on your computer
  - `Mozilla Pontoon <https://pontoon.mozilla.org/terminology/>`_,
    for any language it covers
  - :ref:`Microsoft Terminology <autoterm#microsoft>`, for the languages
    Microsoft translates its software into

- Reuse existing translations. Suggestions can come from:

  - The current file
  - Alternative translations (previous msgid in PO, or alt-trans in XLIFF)
  - Your :ref:`local TM <using_virtaal#virtaals_local_tm>`: the translations
    you save, and files you import into it (TMX, PO, XLIFF and more). Its
    window lists them by file, removes them and exports them as TMX.
  - A team / office TM server
  - :doc:`amaGama <amagama>`

- Machine translation

  - :doc:`Google Translate <google>`
  - DeepL
  - Microsoft Translator
  - :doc:`Apertium <apertium>`
  - :doc:`Moses <moses>`

  Turn them on in the list of translation memory sources: open
  :menuselection:`Edit --> Preferences` (:menuselection:`Virtaal -->
  Settings…` on macOS), select Translation Memory on the
  :guilabel:`Plug-ins` tab and click its :guilabel:`Configure…` button.
  Google Translate, DeepL and Microsoft Translator need an API key of your
  own: once the source is ticked, close the list and open it again, then
  enter the key with the source's own :guilabel:`Configure…` button. DeepL
  takes a Free or a Pro key. For Microsoft Translator, also choose your
  Azure Translator resource's region, unless the resource is Global.

.. toctree::
   :maxdepth: 1
   :hidden:

   google
   apertium
   moses


.. _features#wide_format_support:

Wide Format Support
===================
Virtaal supports many file formats:

- Gettext (.po and .mo)
- XLIFF (.xlf)
- TMX
- TBX
- WordFast TM (.txt)
- Qt Linguist (.ts)
- Qt Phrase Book (.qph)
- OmegaT glossary (.tab and .utf8)
- Trados Studio bilingual files (.sdlxliff), usually a unit per Trados segment
  with its Trados status (see :ref:`using_virtaal#trados`)

Translation memories and termbases from Trados can be used without
opening them (see :ref:`using_virtaal#trados`):

- Trados Studio translation memories (.sdltm)
- Trados Translator's Workbench text exports (.txt)
- MultiTerm XML termbase exports (.xml)
- Trados Studio and MultiTerm termbases (.sdltb)

.. _features#more:

More
====
.. toctree::
   :maxdepth: 1
   :hidden:

   spell_checking

- Search and replace with regular expressions and Unicode normalisation
- :doc:`Spell checking <spell_checking>` for translation and original text
- Word and string based translation statistics in file properties
- Uses language codes from :wp:`ISO 639-1 <ISO_639-1>` if available, or
  otherwise from :wp:`ISO 639-3 <ISO_639-3>`. Arbitrary IETF language tags as
  described in :wp:`BCP 47 <BCP_47>` can be used.
- Export .po files to .mo
- Support for inverse colour schemes for accessibility.
- Designed to also work well on small screens.
- Debug compiled application translations by opening .mo and .qm files directly
- Platform independence means you can run Virtaal on Windows, Linux, macOS
  and probably other systems as well.
- Native file dialogs on Windows and macOS
