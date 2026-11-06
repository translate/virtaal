.. _cli_options#cli_options:

Command Line Options
*********************

.. program:: virtaal

Besides opening a file by clicking on it, Virtaal can be launched directly
from the command line::

  virtaal [options] [filename]

``filename`` is optional, and is the translation file to open on startup (see
:ref:`Opening a File <using_virtaal#opening_a_file>`).

.. option:: -h, --help

   Show a summary of these options and exit.

.. option:: -v, --version

   Print Virtaal's version and exit.

.. option:: -l <filename>, --log <filename>

   Turn on logging, storing the result to the supplied filename. Use ``-``
   or ``STDOUT`` to log to the console instead of a file.

.. option:: -c <filename>, --config <filename>

   Use the configuration file given by the supplied filename, instead of
   Virtaal's default configuration location.

.. option:: -D, --debug

   Enable debugging features, and turn on debug-level logging (see
   :option:`--log`).

.. option:: --lang <language>

   Override the UI language for this run, without changing the saved
   Preferences setting. Mutually exclusive with the pseudo-translation
   options. ``<language>`` is one of:

   - a language code (e.g. ``fr``) - Virtaal must have a translation for it
     (see :doc:`localising_virtaal`).
   - ``en`` - Virtaal's own untranslated source strings.
   - ``system`` - the OS's own default locale, ignoring the saved
     Preferences setting.
   - a colon-separated list, as in the ``LANGUAGE`` environment variable
     (e.g. ``zu:af``) - Virtaal uses the first language it has a translation
     for, and takes strings missing from it from the ones after it. ``en``
     ends the list; ``system`` and anything that isn't a language code are
     skipped with a warning. If none has a translation, and the list doesn't
     end in ``en``, Virtaal stops as it does for an unknown language.
     Restarting for a UI language chosen in Preferences keeps the rest of
     the list after it (``zu:af``, then German chosen: ``de:af``).

Developer options
=================

These are for developing Virtaal itself, so :option:`--help` doesn't list
them.

.. option:: --pseudo-translation

   Wrap every translatable UI string in brackets (e.g. ``[Save]``), using a
   synthetic pseudo-translation rather than a real one. Useful for spotting
   hardcoded strings and layout truncation. Mutually exclusive with
   :option:`--pseudo-translation-bidi` and :option:`--lang`.

.. option:: --pseudo-translation-bidi

   Like :option:`--pseudo-translation`, but also wraps every string in
   Unicode right-to-left isolate marks, simulating a right-to-left UI layout
   while keeping the text itself readable. Mutually exclusive with
   :option:`--pseudo-translation` and :option:`--lang`.

.. option:: --pseudo-translation-source

   Prefix every UI string with the catalog it comes from: ``vt:`` for
   Virtaal's own, ``gtk:`` for GTK's, ``glib:`` for GLib's and ``iso:``
   for language and country names (e.g. ``gtk:_Open``). A string with no prefix isn't translatable. Mutually
   exclusive with the other pseudo-translation options and :option:`--lang`.

.. option:: --pseudo-translation-priority

   Prefix every UI string with its translation priority from
   ``po/virtaal.priorities.yaml`` (see ``po/README.md``): ``1:`` for the
   core of level 1, ``1~:`` for the rest of it, ``2:``, ``3:``, ``x:`` for
   one translators are never asked for, and ``?:`` for one the file
   doesn't list (e.g. ``1:_Open``). Mutually exclusive with the other
   pseudo-translation options and :option:`--lang`.

.. option:: --priorities <filename>

   The priority file :option:`--pseudo-translation-priority` reads, instead
   of ``po/virtaal.priorities.yaml`` - for checking one before it's
   committed.

.. option:: -P <filename>, --profile <filename>

   Perform profiling, storing the result to the supplied filename in
   KCacheGrind format. Only available in a development checkout, not in a
   packaged build.
