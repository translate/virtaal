
.. _suggestions:

Suggestions: translation memory, machine translation and terminology
********************************************************************

While you translate, Virtaal shows suggestions under the unit. Press
:kbd:`Ctrl+1` (:kbd:`Cmd+1` on macOS) to use the first, :kbd:`Ctrl+2` for the
second and so on, or double-click one. Terms Virtaal knows are highlighted in
the original text (see :ref:`using_virtaal#copy_a_term_to_the_target`).

Suggestions come in two kinds:

- **Translation memory (TM):** translations people made before, of the same or
  similar text. Each shows a match percentage: 100% is the same text.
- **Machine translation (MT):** made by a machine for this text, and shown with
  a question mark instead of a percentage. It can be wrong, so always check it.

.. _suggestions#turning_a_source_on:

Turning a Source On or Off
==========================
Open :menuselection:`Edit --> Preferences` (:menuselection:`Virtaal -->
Settings…` on macOS) and go to the :guilabel:`Plug-ins` tab. Select
:guilabel:`Translation Memory` or :guilabel:`Terminology Help`, click its
:guilabel:`Configure…` button, and tick or untick sources in the list.

A source with settings, such as an API key, has a :guilabel:`Configure…`
button of its own in the list. After you tick a source, close the list and
open it again to see that button.

.. _suggestions#privacy:

Privacy
=======
A source that looks up your text online sends it to the service. Don't use
one for confidential work, or for text you aren't allowed to share.

- amaGama, Apertium, Google Translate, DeepL and Microsoft Translator send it
  to the company or project that runs them.
- Moses and a TM server send it to the server you set.
- Mozilla Pontoon and Microsoft Terminology only download a file of terms for
  your language, sending none of your text.

Virtaal never uploads your translations. To share them, contribute them to the
project you translated.

.. _suggestions#current_file:

The Current File
================
Translations of similar text elsewhere in the file you are translating. On by
default.

.. _suggestions#local_tm:

Your Local Translation Memory
=============================
The translations you save, and files you import into it, kept on your
computer. On by default. See :ref:`using_virtaal#virtaals_local_tm`.

.. _suggestions#tm_server:

A TM Server
===========
A translation memory your team shares on a server. Tick
:guilabel:`Remote Server`, and enter its host, port and token with its
:guilabel:`Configure…` button. Virtaal's own TM server
(``python -m virtaal.support.tmserver`` in the source code) prints the token
when it starts.

.. _suggestions#amagama:

amaGama
=======
Translations from Free and Open Source Software projects, from `amaGama
<https://amagama.translatehouse.org/>`_. On by default. Where the server
supports it, Virtaal sends your text with each placeable (a variable, tag, URL,
e-mail address, file name or number) replaced by a marker, so those never
leave your computer, and amaGama also finds translations whose placeables
differ from yours. The text goes as it is to a server without a matching API
v2 (an older one, or one using another abstraction version, as amaGama's does
for now), for text that is only placeables, and with ``abstract_placeables =
False`` (see :ref:`tips#tips_and_tricks`).

.. _suggestions#apertium:

Apertium
========
Free machine translation from `Apertium <https://www.apertium.org/>`_. It
covers some language pairs only, many of them between related languages. No
key needed.
Apertium leaves your :doc:`placeables <placeables>` untranslated, though it
keeps each where it is in your text, even when the words around it move.

.. _suggestions#google_translate:

Google Translate
================
Machine translation from Google Cloud's Translation API. You need an API key
from your Google Cloud account: enter it with Google Translate's
:guilabel:`Configure…` button.
Google Translate is asked to leave your :doc:`placeables <placeables>`
untranslated.

.. _suggestions#deepl:

DeepL
=====
Machine translation from `DeepL <https://www.deepl.com/>`_. Enter your DeepL
API key, Free or Pro, with DeepL's :guilabel:`Configure…` button.

.. _suggestions#microsoft_translator:

Microsoft Translator
====================
Machine translation from Microsoft Azure's Translator service. With Microsoft
Translator's :guilabel:`Configure…` button, enter your Translator resource's
key, and choose its region, unless the resource is Global.

.. _suggestions#moses:

Moses
=====
Machine translation from a `Moses <https://www.statmt.org/moses/>`_ server you
run, trained on a collection of translations. Moses has no
:guilabel:`Configure…` button: add each language pair's server to ``tm.ini``
in Virtaal's :ref:`settings folder <tips#tips_and_tricks>`, under
``[moses]``, for example ``fr->en = http://localhost:8080``.

.. _suggestions#local_glossaries:

Local Files
===========
Terminology files on your computer, in any format Virtaal can open, and
MultiTerm and Trados termbases (see :ref:`using_virtaal#trados`). On by
default. Add files with :menuselection:`Edit --> Terminology Files…`, and
add a term with :menuselection:`Edit --> Add Term…`.

.. _suggestions#pontoon:

Mozilla Pontoon
===============
Terminology from Mozilla's localisation community, from `Pontoon
<https://pontoon.mozilla.org/terminology/>`_, when you translate from English.
On by default. Virtaal downloads your language's file and checks every few
days for a newer one.

.. _suggestions#microsoft_terminology:

Microsoft Terminology
=====================
The terms Microsoft uses in its software, from the `Microsoft Terminology
Collection
<https://learn.microsoft.com/globalization/reference/microsoft-terminology>`_,
when you translate from English. Tick it in :guilabel:`Terminology Help`'s
list of sources to turn it on. Virtaal then downloads only your language's
file (up to a few megabytes) and checks once a week for a newer one.
