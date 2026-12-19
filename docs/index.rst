
.. _index#virtaal:

Virtaal
*******

.. image::  /_static/virtaal_logo.png
   :alt: Virtaal logo
   :align: right

Virtaal is a graphical translation tool. It is meant to be easy to use and
powerful at the same time. Although the initial focus is on software
translation (localisation or l10n), we definitely intend it to be useful for
several purposes.

Virtaal is built on the powerful API of the `Translate Toolkit
<https://docs.translatehouse.org/projects/translate-toolkit/>`_. "Virtaal" is
an Afrikaans play on words meaning "For Language", but also refers to
translation.

Read more about the :doc:`features <features>` in Virtaal, or view the
:doc:`screenshots <screenshots>`.

Learn more about :doc:`using Virtaal <using_virtaal>` and some extra
:doc:`tips and tricks <tips>` for people who want to customise their
installation. Keyboard shortcuts are available from Virtaal's own
Help menu.

.. toctree::
   :maxdepth: 1
   :hidden:

   using_virtaal
   features
   screenshots
   tips
   cli_options
   priority_files
   releases/index

.. _index#installation:

Installation
============
Download the latest release (Windows installer, macOS ``.dmg``, Linux
Flatpak or AppImage) from the `Releases page <https://github.com/translate/virtaal/releases>`_.
The macOS builds need macOS 15 (Sequoia) or later.
On Linux, pick the ``.flatpak`` for your machine (``x86_64`` or
``aarch64``) and install it with::

  flatpak install --user Virtaal-linux-x86_64.flatpak

This also installs the GNOME runtime from Flathub if it's missing. The
bundle doesn't update itself: install each new release the same way.

If you run Virtaal in a language your desktop isn't set to, GTK's own
labels (Save, Close, Quit, Properties and parts of some dialogs) stay in
English. Flatpak downloads GTK's translations only for the desktop's
languages. Add the language you want and update, for example for
Afrikaans::

  flatpak config --user --set extra-languages af
  flatpak update --user

``--set`` replaces the whole value, so run ``flatpak config --user``
first to see the current settings, and to add a language keep the
existing ones in the ``;``-separated list (``de;af``). If ``languages``
is set, ``extra-languages`` is ignored: add the language to that list
instead, for example ``flatpak config --user --set languages "en;af"``.
For a system-wide install, use ``--system`` instead of ``--user`` (needs
admin rights).

The AppImage is a beta. Pick the one for your machine (``x86_64`` or
``aarch64``); it needs Ubuntu 24.04's glibc or a newer one. It runs from
wherever you save it: make it executable and run it, for example::

  chmod +x Virtaal-linux-x86_64.AppImage
  ./Virtaal-linux-x86_64.AppImage

It adds itself to your applications menu.

To build from source, see :doc:`building`.

.. _index#contact:

Contact
=======
- `Report bugs <https://github.com/translate/virtaal/issues/new?template=bug_report.yml>`_
- `Suggest a feature <https://github.com/translate/virtaal/issues/new?template=feature_request.yml>`_

.. _index#contributing:

Contributing
============
There are many ways of contributing to Virtaal - sharing it with people,
writing documentation, packaging for more platforms, or contributing code
via `GitHub <https://github.com/translate/virtaal>`_ (see
`CONTRIBUTING.md <https://github.com/translate/virtaal/blob/main/CONTRIBUTING.md>`_).

If you would like to contribute to the Virtaal software, you can start by
reading the instructions on the following pages:

.. toctree::
   :maxdepth: 1

   localising_virtaal
   building
   testing
   development
   development_plans
