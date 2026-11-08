
.. _placeables#placeables:

Placeables
**********

Placeables are special parts of the text that can be automatically highlighted
and easily inserted into the translation. By using placeables, a translator can
avoid certain errors, such as retyping numbers or acronyms incorrectly, or
perhaps introducing an error when retyping some program codes, such as XML.
Virtaal will help you to insert these placeables easily, and save you time
because you don't have to type them.

You can choose which placeables Virtaal should recognise in the preferences.
Virtaal will visually highlight the placeables that it recognises in the text.

.. image:: /_static/xml-placeable.png

Some examples of placeables that Virtaal can help you with:

- Numbers
- Acronyms
- XML
- E-mail addresses and URLs
- Variables used in software localisation
- Inline tags in XLIFF files

Placeholders that are plain text in most files, such as ``{name}``,
``%{name}`` or ``$HOME``, are placeables only in units whose gettext flags say
so (``python-brace-format``, ``perl-brace-format``, ``csharp-format``,
``ruby-format``, ``sh-format`` or ``objc-format``). Apple's ``%@`` and .NET's
``{0:N2}`` are placeables everywhere.

.. _placeables#selecting_and_inserting:

Selecting and Inserting
=======================
The first placeable is selected when you start a unit. Press :kbd:`Alt+Down`
to insert the selected placeable; the next one is then selected, so you can keep
pressing :kbd:`Alt+Down`. To choose a different placeable, press
:kbd:`Alt+Right` or :kbd:`Alt+Left`. The selection stops at the first and last
placeable.
