#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

import ctypes
import ctypes.util
import sys

import pytest

from virtaal.support import macsession
from virtaal.support.macsession import SessionEndWatch


def _watch(monkeypatch, reason=None, powered_off_ago=None, now=1000.0):
    monkeypatch.setattr(macsession, 'quit_reason', lambda: reason)
    monkeypatch.setattr(macsession.time, 'monotonic', lambda: now)
    watch = SessionEndWatch.__new__(SessionEndWatch)
    watch.powered_off_at = None if powered_off_ago is None else now - powered_off_ago
    return watch


def test_cmd_q_is_not_the_sessions_end(monkeypatch):
    assert not _watch(monkeypatch).ending()


@pytest.mark.parametrize('code', [b'logo', b'rlgo', b'rrst', b'rsdn', b'rest', b'shut'])
def test_a_logout_restart_or_shutdown_quit_event_is(monkeypatch, code):
    assert _watch(monkeypatch, reason=int.from_bytes(code, 'big')).ending()


def test_a_quit_soon_after_the_power_off_notice_is(monkeypatch):
    assert _watch(monkeypatch, powered_off_ago=5).ending()


def test_the_power_off_notice_counts_for_one_quit_only(monkeypatch):
    # The logout was cancelled after Virtaal stayed open (a dialog
    # cancelled): the next quit asks as usual.
    watch = _watch(monkeypatch, powered_off_ago=5)

    assert watch.ending()
    assert not watch.ending()


def test_a_quit_long_after_a_cancelled_logout_is_not(monkeypatch):
    # Another app cancelled the logout; a later Cmd+Q asks as usual.
    assert not _watch(monkeypatch, powered_off_ago=macsession.POWER_OFF_WINDOW + 1).ending()


@pytest.mark.skipif(sys.platform == 'darwin', reason='not macOS')
def test_elsewhere_nothing_is_watched():
    watch = SessionEndWatch()

    assert watch._observer is None
    assert watch not in macsession._watches


@pytest.mark.skipif(sys.platform != 'darwin', reason='AppKit')
def test_the_power_off_notification_reaches_the_watch():
    from virtaal.views import mainview

    watch = SessionEndWatch()
    try:
        appkit = ctypes.CDLL(ctypes.util.find_library('AppKit'))
        name = ctypes.c_void_p.in_dll(appkit, 'NSWorkspaceWillPowerOffNotification').value
        workspace = mainview._objc_send(mainview._objc_class('NSWorkspace'), 'sharedWorkspace')
        center = mainview._objc_send(workspace, 'notificationCenter')

        mainview._objc_send(center, 'postNotificationName:object:', name, None, restype=None)

        assert watch.powered_off_at is not None
        # No quit Apple event is being handled.
        assert macsession.quit_reason() is None
    finally:
        macsession._watches.remove(watch)
