#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""SessionWindow with real window messages."""

import ctypes
import sys
import time

import pytest
from gi.repository import GLib

from virtaal.support.winsession import WM_ENDSESSION, WM_QUERYENDSESSION, SessionWindow

pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows messages')

ENDSESSION_LOGOFF = 0x80000000


@pytest.fixture
def window():
    events = []
    window = SessionWindow(
        lambda: events.append('query-end'),
        lambda: events.append('end'),
        lambda: events.append('cancel'),
    )
    window.events = events
    yield window
    window.unregister()


def _send(window, message, wparam, lparam=ENDSESSION_LOGOFF):
    user32 = ctypes.WinDLL('user32')
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    ]
    return user32.SendMessageW(window.hwnd, message, wparam, lparam)


def test_a_queried_end_keeps_the_work_and_allows_it(window):
    assert _send(window, WM_QUERYENDSESSION, 0) == 1
    assert window.events == ['query-end']


def test_the_end_quits_and_a_cancelled_end_says_so(window):
    _send(window, WM_ENDSESSION, 1)
    _send(window, WM_ENDSESSION, 0)

    assert window.events == ['end', 'cancel']


def test_the_main_loop_delivers_posted_messages(window):
    # As GDK's message pump does for a real sign-out's messages.
    import gi

    gi.require_version('Gtk', '3.0')
    # Importing it opens GDK's display, whose source pumps the messages.
    from gi.repository import Gtk  # noqa: F401

    user32 = ctypes.WinDLL('user32')
    user32.PostMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_ssize_t,
    ]
    assert user32.PostMessageW(window.hwnd, WM_QUERYENDSESSION, 0, ENDSESSION_LOGOFF)

    context = GLib.MainContext.default()
    deadline = time.monotonic() + 5
    while not window.events and time.monotonic() < deadline:
        context.iteration(False)
        time.sleep(0.01)

    assert window.events == ['query-end']


def test_other_messages_go_to_the_default_procedure(window):
    WM_GETTEXTLENGTH = 0x000E

    assert _send(window, WM_GETTEXTLENGTH, 0, 0) == len('Virtaal')
    assert window.events == []


def test_two_windows_each_get_their_own_class():
    first = SessionWindow(None, None, None)
    second = SessionWindow(None, None, None)
    try:
        assert first.hwnd and second.hwnd and first.hwnd != second.hwnd
    finally:
        first.unregister()
        second.unregister()
