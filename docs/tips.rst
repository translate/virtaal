
.. _tips#tips_and_tricks:

Tips and Tricks
***************
This page mentions some tips and tricks to get the most out of Virtaal. Some
hidden features mentioned here might just make you a little more productive, or
help you to customise things to be exactly the way you want.

Some of these features mention how to make changes to a configuration file for
Virtaal. Depending on the version of Virtaal, you might be able to do the same
inside Virtaal in the Preferences dialog. You can use any text editor to make
these changes. These files are stored in the following directory on your
system:

+---------------+------------------------------------------------------------+
| Platform      | Location                                                   |
+===============+============================================================+
| Unix / Linux  | ``~/.virtaal/``                                            |
+---------------+------------------------------------------------------------+
| Flatpak       | ``~/.var/app/io.github.translate.Virtaal/config/virtaal/`` |
+---------------+------------------------------------------------------------+
| macOS         | ``~/Library/Application Support/Virtaal/``                 |
+---------------+------------------------------------------------------------+
| Windows       | ``%APPDATA%\Virtaal``, for example                         |
|               | ``C:\Users\%USERNAME%\AppData\Roaming\Virtaal``            |
+---------------+------------------------------------------------------------+

Most features are available via easy keyboard shortcuts - see
Help > Keyboard Shortcuts in Virtaal itself.

.. _tips#migrating_to_another_account/computer:

Migrating to Another Account/Computer
=====================================
Close Virtaal. Then find the directory with all your settings and the file
``tm.db`` (your translation memory database). Copy the contents of the whole
directory to the corresponding directory on the other account/computer.

.. _tips#recovering_unsaved_changes:

Recovering Unsaved Changes
==========================
If Virtaal crashes, or is closed from outside as described below, it reopens
the file you were translating at the same unit the next time it starts,
instead of showing the welcome screen. It also puts back the changes you
hadn't saved: after a crash a notice offers to recover or discard them,
otherwise they are restored straight away. A project bundle (a ``.zip``) or a
file you have just updated from a template reopens at the same unit, but
without the unsaved changes. If Virtaal crashes twice in a row while reopening
a file, it shows the welcome screen instead, with a notice offering to reopen
it.

Quitting Virtaal or closing the file yourself doesn't reopen it next time,
unless the notice offering to recover unsaved changes was still showing: those
changes are offered again.

On Linux and macOS, if Virtaal is closed from outside while a file has unsaved
changes (closing the terminal it was started from, ``kill``, or, on Linux,
logging out or shutting down in GNOME), it doesn't change the file. As well as restoring your
changes at the next start, it keeps a copy with them in the ``unsaved`` folder
of Virtaal's configuration directory (listed at the top of this page, for
example ``~/.virtaal/unsaved/`` on Linux). If it can't write the copy after
``kill`` or closing the terminal, it asks whether to save your changes, as
usual. Logging out of another Linux desktop ends Virtaal the way a crash does:
the next start offers the unsaved changes in the notice, and there is no copy.
This doesn't happen on Windows. Each copy is named after the time,
the target language and the file, for example
``20261123-101500-af-messages.po``, and the ``.json`` file beside it says which
file it came from. Open the copy in Virtaal and use File > Save As to save it
over the original. Virtaal never deletes
these copies: remove them yourself once you're done.

If the file came from a project bundle (a ``.zip``), the copy is the one file
inside it that ``bundle_member`` in the ``.json`` file names. Don't save the
copy over the bundle: save it under that file's name and put it back into the
bundle yourself.

.. _tips#disabling_some_functionality:

Disabling some Functionality
============================
To disable some functionality like autocorrect, go to the Preferences and
deselect it from the list of plugins.

Alternatively, you can edit ``virtaal.ini``:

.. code-block:: ini

  [plugin_state]
  autocorrect = disabled

.. _tips#updating_the_information_stored_in_the_po_header:

Updating the Information Stored in the PO Header
================================================
You can modify the information put into the PO headers using Virtaal's
Preferences window.

.. _tips#specify_a_language_for_virtaals_interface:

Specify a Language for Virtaal's Interface
==========================================
Virtaal's interface follows your system's language. To use another one,
choose it under Language on the General tab of :menuselection:`Edit -->
Preferences` (:menuselection:`Virtaal --> Settings…` on macOS), then click
:guilabel:`Restart` in the notice that follows. "System default" goes back
to the system's language.

The choice is saved as ``uilang`` under the ``[language]`` heading of
``virtaal.ini``:

.. code-block:: ini

   [language]
   uilang = fr

.. _tips#using_your_own_font_settings:

Using Your Own Font Settings
============================
You can specify your own font settings to use in the translation area. These
can be edited inside Virtaal in the Preferences.

.. _tips#receive_more_suggestions:

Receive More Suggestions
========================
If you want to receive suggestions more often, even if they are not very
similar to what you are translating, edit ``plugins.ini`` and lower the setting
for ``min_quality``.

If you want to receive more suggestions at a time, edit ``plugins.ini`` and
increase the setting for ``max_matches``.

To see translation memory suggestions exactly as the translation memory has
them, without their placeables and accelerator key adapted to your text, set
``abstract_placeables = False`` in the ``[tm]`` section of ``plugins.ini``.
Your local translation memory then also finds and scores suggestions on their
text exactly as it is.

Note that you can specify these same parameters for most of the individual
sources of TM suggestions. Try adding or editing these settings in ``tm.ini``
under a heading corresponding to the name of the plugin.
