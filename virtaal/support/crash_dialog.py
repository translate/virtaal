#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Shows a dialog with the traceback on any uncaught exception, with a
button to open a pre-filled bug report (see FEATURE-CRASH-REPORTING.md).
Covers exceptions from GTK/GLib callbacks too - PyGObject already
routes those through sys.excepthook rather than crashing outright."""

import logging
import sys
import traceback
from urllib.parse import quote_plus

# The traceback's length once percent-encoded, leaving room under
# GitHub's 8 KB URL limit for the other prefilled fields; the full
# traceback is always in the log file regardless.
MAX_ENCODED_TRACEBACK_CHARS = 6000
_TRUNCATED_NOTE = "(truncated - see the full log)\n...\n"

_showing_dialog = False
# Errors already shown this session, by type and stack - not message,
# which can vary between repeats (a key, an index, an address).
_shown_errors = set()


def install():
    sys.excepthook = _on_uncaught_exception


def _on_uncaught_exception(exc_type, exc_value, tb):
    global _showing_dialog

    if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
        sys.__excepthook__(exc_type, exc_value, tb)
        return

    key = _error_key(exc_type, tb)
    if key in _shown_errors:
        # Typically raised again on every repaint, including the one
        # triggered by closing the dialog - showing it again would loop.
        logging.error("Uncaught exception repeated: %s: %s", exc_type.__name__, exc_value)
        return

    full_text = "".join(traceback.format_exception(exc_type, exc_value, tb))
    logging.error("Uncaught exception:\n%s", full_text)

    if _showing_dialog:
        # The dialog itself raised - don't recurse into it again.
        return

    _shown_errors.add(key)

    try:
        _showing_dialog = True
        _show_dialog(full_text)
    except Exception:
        logging.exception("Failed to show the crash dialog")
    finally:
        _showing_dialog = False


# Errors already shown this session, by type and stack - not message,
# which can vary between repeats (a key, an index, an address).
_shown_errors = set()


def _error_key(exc_type, tb):
    frames = tuple((f.filename, f.lineno, f.name) for f in traceback.extract_tb(tb))
    return (exc_type, frames)


def _encoded_len(text):
    return len(quote_plus(text))


def truncate_for_report(text, limit=MAX_ENCODED_TRACEBACK_CHARS):
    """Keep the tail of a traceback - that's where the actual exception
    is - so that it is at most `limit` characters percent-encoded,
    noting that it was cut if so."""
    if _encoded_len(text) <= limit:
        return text
    # The longest tail that fits.
    shortest, longest = 0, len(text)
    while shortest < longest:
        middle = (shortest + longest + 1) // 2
        if _encoded_len(_TRUNCATED_NOTE + text[-middle:]) <= limit:
            shortest = middle
        else:
            longest = middle - 1
    return _TRUNCATED_NOTE + text[len(text) - shortest :]


def build_report_url(full_text):
    from virtaal.support.bug_report import build_bug_report_url

    return build_bug_report_url(
        extra_fields={
            'logs': truncate_for_report(full_text),
            # Every report from here has a real traceback, unlike the
            # generic Help > Report a Bug path - label it as such.
            'labels': 'bug,traceback',
        }
    )


def _show_dialog(full_text):
    from gi.repository import Gtk

    from virtaal.support import openmailto
    from virtaal.views.direction import fix_expander_direction

    dialog = Gtk.MessageDialog(
        None,
        Gtk.DialogFlags.MODAL,
        Gtk.MessageType.ERROR,
        Gtk.ButtonsType.NONE,
        _("Virtaal hit an unexpected error"),
    )
    dialog.format_secondary_text(
        _(
            "This might not affect your current work, but if it keeps happening, "
            "reporting it helps get it fixed."
        )
    )

    expander = Gtk.Expander(label=_("Details"))
    fix_expander_direction(expander)
    textview = Gtk.TextView(editable=False, monospace=True)
    textview.get_buffer().set_text(full_text)
    scrolled = Gtk.ScrolledWindow()
    scrolled.set_size_request(480, 200)
    scrolled.add(textview)
    expander.add(scrolled)
    dialog.get_content_area().pack_start(expander, True, True, 0)
    expander.show_all()

    dialog.add_button(_("Close"), Gtk.ResponseType.CLOSE)
    dialog.add_button(_("Report This Bug…"), Gtk.ResponseType.ACCEPT)
    dialog.set_default_response(Gtk.ResponseType.ACCEPT)

    # present() only raises/focuses an already-realized window -
    # show() explicitly first, run() alone doesn't guarantee that.
    dialog.show()
    dialog.present()
    response = dialog.run()
    dialog.destroy()
    if response == Gtk.ResponseType.ACCEPT:
        openmailto.open(build_report_url(full_text))
