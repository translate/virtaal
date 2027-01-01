#
# Copyright (C) Virtaal contributors.
#
# This file is part of Virtaal. It is distributed under the GPL2 or
# later license. See the LICENSE file for a copy of the license and
# the AUTHORS.md file for copyright and authorship information.

"""Hear from Windows before a sign-out, restart or shutdown.

GTK 3 doesn't handle WM_QUERYENDSESSION or WM_ENDSESSION, so Windows ends
Virtaal with none of its code run. Windows sends both to every top-level
window, hidden ones too; GDK's message pump dispatches them to this one's
window procedure on the GTK thread."""

import ctypes
import logging
from functools import cache

WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016


@cache
def _api():
    from ctypes import wintypes

    lresult = ctypes.c_ssize_t
    wndproc = ctypes.WINFUNCTYPE(
        lresult, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
    )

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ('cbSize', wintypes.UINT),
            ('style', wintypes.UINT),
            ('lpfnWndProc', wndproc),
            ('cbClsExtra', ctypes.c_int),
            ('cbWndExtra', ctypes.c_int),
            ('hInstance', wintypes.HINSTANCE),
            ('hIcon', wintypes.HICON),
            ('hCursor', wintypes.HANDLE),
            ('hbrBackground', wintypes.HBRUSH),
            ('lpszMenuName', wintypes.LPCWSTR),
            ('lpszClassName', wintypes.LPCWSTR),
            ('hIconSm', wintypes.HICON),
        ]

    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.GetModuleHandleW.restype = wintypes.HMODULE
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterClassExW.restype = wintypes.ATOM
    user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
    user32.UnregisterClassW.restype = wintypes.BOOL
    user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.CreateWindowExW.argtypes = [
        wintypes.DWORD,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
        wintypes.HWND,
        wintypes.HMENU,
        wintypes.HINSTANCE,
        wintypes.LPVOID,
    ]
    user32.DestroyWindow.restype = wintypes.BOOL
    user32.DestroyWindow.argtypes = [wintypes.HWND]
    user32.DefWindowProcW.restype = lresult
    user32.DefWindowProcW.argtypes = [
        wintypes.HWND,
        wintypes.UINT,
        wintypes.WPARAM,
        wintypes.LPARAM,
    ]
    return user32, kernel32, wndproc, WNDCLASSEXW


class SessionWindow:
    """A hidden top-level window that hears the session's end.

    on_query_end: the session may end; keep the work now.
    on_end: the session is ending; quit without asking, before returning.
    on_cancel: a queried end was called off."""

    def __init__(self, on_query_end, on_end, on_cancel):
        self._on_query_end = on_query_end
        self._on_end = on_end
        self._on_cancel = on_cancel
        user32, kernel32, wndproc, wndclass = _api()
        self._user32 = user32
        self._instance = kernel32.GetModuleHandleW(None)
        # Kept referenced: Windows calls it for as long as the window lives.
        self._proc = wndproc(self._window_proc)
        self._class_name = 'VirtaalSessionWindow%x' % id(self)
        cls = wndclass(
            cbSize=ctypes.sizeof(wndclass),
            lpfnWndProc=self._proc,
            hInstance=self._instance,
            lpszClassName=self._class_name,
        )
        if not user32.RegisterClassExW(ctypes.byref(cls)):
            raise ctypes.WinError(ctypes.get_last_error())
        # A top-level window (not message-only): only those get the
        # session messages. Never shown.
        self.hwnd = user32.CreateWindowExW(
            0, self._class_name, 'Virtaal', 0, 0, 0, 0, 0, None, None, self._instance, None
        )
        if not self.hwnd:
            error = ctypes.get_last_error()
            user32.UnregisterClassW(self._class_name, self._instance)
            raise ctypes.WinError(error)

    @classmethod
    def create(cls, on_query_end, on_end, on_cancel):
        """A window, or None if Windows refused one."""
        try:
            return cls(on_query_end, on_end, on_cancel)
        except OSError:
            logging.exception('No window to hear the session end')
            return None

    def _window_proc(self, hwnd, message, wparam, lparam):
        try:
            if message in (WM_QUERYENDSESSION, WM_ENDSESSION):
                logging.info('Windows: message %#x, %d, %#x', message, wparam, lparam)
            if message == WM_QUERYENDSESSION:
                self._on_query_end()
                # Never holds up the end: the work is already kept.
                return 1
            if message == WM_ENDSESSION:
                if wparam:
                    # The process may end as soon as this returns.
                    self._on_end()
                else:
                    self._on_cancel()
                return 0
        except Exception:
            logging.exception('Session message %#x failed', message)
            return 1 if message == WM_QUERYENDSESSION else 0
        return self._user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def unregister(self):
        """Close the window, for a quit the user asked for."""
        if self.hwnd:
            self._user32.DestroyWindow(self.hwnd)
            self._user32.UnregisterClassW(self._class_name, self._instance)
            self.hwnd = None
