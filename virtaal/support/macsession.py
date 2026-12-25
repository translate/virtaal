#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Tell a logout, restart or shutdown from Cmd+Q on macOS.

GtkosxApplication sends both to NSApplicationBlockTermination. macOS
posts NSWorkspaceWillPowerOffNotification when the session is about to
end, and its quit Apple event then carries the reason."""

import ctypes
import ctypes.util
import logging
import sys
import time


def _fourcc(code):
    return int.from_bytes(code, 'big')


# kAEQuitReason, and the reasons that mean the session is ending:
# kAELogOut, kAEReallyLogOut, kAEShowRestartDialog,
# kAEShowShutdownDialog, kAERestart, kAEShutDown.
_QUIT_REASON = _fourcc(b'why?')
_ENDING_REASONS = {_fourcc(code) for code in (b'logo', b'rlgo', b'rrst', b'rsdn', b'rest', b'shut')}

# How long after the notification the next quit still counts as the
# session's end, if its Apple event gives no reason: a logout another app
# cancels shouldn't skip a later Cmd+Q's dialog.
POWER_OFF_WINDOW = 30

_IMP = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)
_OBSERVER_CLASS = b'VirtaalPowerOffObserver'
_SELECTOR = 'virtaalWillPowerOff:'


def _objc():
    from virtaal.views import mainview

    return mainview


def quit_reason():
    """The current quit Apple event's reason code, or None (Cmd+Q, the
    Dock's Quit)."""
    objc = _objc()
    manager = objc._objc_send(objc._objc_class('NSAppleEventManager'), 'sharedAppleEventManager')
    event = objc._objc_send(manager, 'currentAppleEvent')
    if not event:
        return None
    descriptor = objc._objc_send(
        event, 'attributeDescriptorForKeyword:', _QUIT_REASON, argtypes=[ctypes.c_uint32]
    )
    if not descriptor:
        return None
    return objc._objc_send(descriptor, 'enumCodeValue', restype=ctypes.c_uint32)


class SessionEndWatch:
    """Whether macOS is ending the session, from either sign."""

    def __init__(self):
        self.powered_off_at = None
        self._observer = None
        if sys.platform != 'darwin':
            return
        try:
            self._observe()
        except (AttributeError, OSError, TypeError, ValueError):
            logging.warning('Not watching for the session to end', exc_info=True)

    def _observe(self):
        objc = _objc()
        runtime = objc._objc_runtime()
        cls = objc._objc_class(_OBSERVER_CLASS.decode())
        if not cls:
            runtime.objc_allocateClassPair.restype = ctypes.c_void_p
            runtime.objc_allocateClassPair.argtypes = [
                ctypes.c_void_p,
                ctypes.c_char_p,
                ctypes.c_size_t,
            ]
            runtime.class_addMethod.restype = ctypes.c_bool
            runtime.class_addMethod.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_char_p,
            ]
            runtime.objc_registerClassPair.restype = None
            runtime.objc_registerClassPair.argtypes = [ctypes.c_void_p]
            cls = runtime.objc_allocateClassPair(objc._objc_class('NSObject'), _OBSERVER_CLASS, 0)
            runtime.class_addMethod(
                cls, objc._objc_sel(_SELECTOR), ctypes.cast(_dispatch, ctypes.c_void_p), b'v@:@'
            )
            runtime.objc_registerClassPair(cls)
        self._observer = objc._objc_send(objc._objc_send(cls, 'alloc'), 'init')
        appkit = ctypes.CDLL(ctypes.util.find_library('AppKit'))
        name = ctypes.c_void_p.in_dll(appkit, 'NSWorkspaceWillPowerOffNotification').value
        workspace = objc._objc_send(objc._objc_class('NSWorkspace'), 'sharedWorkspace')
        center = objc._objc_send(workspace, 'notificationCenter')
        _watches.append(self)
        objc._objc_send(
            center,
            'addObserver:selector:name:object:',
            self._observer,
            objc._objc_sel(_SELECTOR),
            name,
            None,
            restype=None,
        )

    def on_power_off(self):
        self.powered_off_at = time.monotonic()
        logging.info('macOS: NSWorkspaceWillPowerOffNotification')

    def ending(self):
        """Whether the quit being asked for is the session's end."""
        try:
            reason = quit_reason()
        except (AttributeError, OSError, TypeError, ValueError):
            logging.warning('No quit reason', exc_info=True)
            reason = None
        logging.info(
            'macOS: quit asked; Apple event reason %r, power-off notice %s',
            reason and reason.to_bytes(4, 'big'),
            'none' if self.powered_off_at is None else 'seen',
        )
        powered_off_at, self.powered_off_at = self.powered_off_at, None
        if reason in _ENDING_REASONS:
            return True
        return powered_off_at is not None and time.monotonic() - powered_off_at < POWER_OFF_WINDOW


_watches = []


@_IMP
def _dispatch(_observer, _cmd, _notification):
    try:
        for watch in _watches:
            watch.on_power_off()
    except Exception:
        logging.exception('Power-off notification')
