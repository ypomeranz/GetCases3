"""Putting a window of the app in front of other programs' windows.

GetCases is usually in the background when it is called on, by a hotkey or a
click in the browser, and Windows and macOS each keep a background program
from coming forward by itself.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk


def bring_to_front(window: tk.Misc) -> None:
    try:
        if not window.winfo_exists():
            return
        window.lift()
        force_foreground(window)
        if sys.platform == "darwin":
            activate_app()
        window.focus_force()
    except tk.TclError:
        pass


def activate_app(allow_osascript: bool = True) -> bool:
    """Bring this Python process to the foreground on macOS.

    Tk's ``focus_force`` moves focus only between this app's own windows;
    when the spotlight hotkey fires while another application is frontmost,
    macOS keeps sending keystrokes to that application until ours is
    activated.  An app may always activate *itself*, so no extra privacy
    permission is needed for the AppKit path.  pynput's macOS backend
    already depends on PyObjC, so AppKit is normally importable whenever
    the global hotkey works; the osascript fallback (which may prompt for
    Automation permission once) covers the rest."""
    try:
        from AppKit import (
            NSApplicationActivateIgnoringOtherApps,
            NSRunningApplication,
        )
        NSRunningApplication.currentApplication().activateWithOptions_(
            NSApplicationActivateIgnoringOtherApps
        )
        return True
    except Exception:
        pass
    if not allow_osascript:
        return False
    try:
        subprocess.Popen(
            ["osascript", "-e",
             'tell application "System Events" to set frontmost of '
             f"the first process whose unix id is {os.getpid()} to true"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return True
    except Exception:
        return False


def give_focus_back(root: tk.Misc) -> None:
    """macOS: after the spotlight (or its not-found toast) closes with
    no other window showing, hide the app so the previous application
    becomes frontmost again.  The popup activated this app to type
    into; cancelling it would otherwise leave a window-less app
    holding the keyboard, and hiding also takes any window the Aqua
    compositor left behind off the screen.  No-op on other platforms,
    or while any of this app's windows is visible."""
    if sys.platform != "darwin":
        return
    stack = [root]
    while stack:
        w = stack.pop()
        try:
            if (isinstance(w, (tk.Tk, tk.Toplevel))
                    and w.state() == "normal"):
                return
            stack.extend(w.winfo_children())
        except tk.TclError:
            continue
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().hide_(None)
    except Exception:
        pass


def force_foreground(window: tk.Misc) -> bool:
    """Force *window* to the foreground on Windows, defeating the
    foreground-lock that stops a background process from stealing focus.  Does nothing elsewhere.

    Returns True if the window became the foreground window.  Several
    Win32 quirks are handled here that the naive approach gets wrong:

      * 64-bit window handles must be passed through ``wintypes.HWND``
        argtypes or ctypes truncates them to 32 bits, corrupting the
        handle so ``SetForegroundWindow`` silently fails.
      * the real OS top-level window is obtained with ``GetAncestor``
        from ``winfo_id`` (``wm_frame`` is unreliable on Windows).
      * the system foreground-lock timeout is temporarily set to 0 so
        the call is honored even though we're not the active app.
    """
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        from ctypes import wintypes
    except Exception:
        return False

    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        # Signatures — critical so 64-bit HWNDs survive the call.
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.AttachThreadInput.argtypes = [
            wintypes.DWORD, wintypes.DWORD, wintypes.BOOL
        ]
        user32.AttachThreadInput.restype = wintypes.BOOL
        user32.BringWindowToTop.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.argtypes = [wintypes.HWND]
        user32.SetForegroundWindow.restype = wintypes.BOOL
        user32.SetActiveWindow.argtypes = [wintypes.HWND]
        user32.SetActiveWindow.restype = wintypes.HWND
        user32.SetFocus.argtypes = [wintypes.HWND]
        user32.SetFocus.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        user32.GetAncestor.restype = wintypes.HWND
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.IsIconic.argtypes = [wintypes.HWND]
        user32.SystemParametersInfoW.argtypes = [
            wintypes.UINT, wintypes.UINT, ctypes.c_void_p, wintypes.UINT
        ]
        user32.SystemParametersInfoW.restype = wintypes.BOOL

        GA_ROOT = 2
        SW_SHOW, SW_RESTORE = 5, 9
        SPI_GETFGLOCK, SPI_SETFGLOCK = 0x2000, 0x2001
        SPIF_SENDCHANGE = 0x0002

        # winfo_id() can be a child wrapper; GetAncestor gives the
        # actual OS top-level window SetForegroundWindow expects.
        hwnd = user32.GetAncestor(wintypes.HWND(window.winfo_id()), GA_ROOT)
        if not hwnd:
            hwnd = window.winfo_id()

        user32.ShowWindow(
            hwnd, SW_RESTORE if user32.IsIconic(hwnd) else SW_SHOW
        )

        # Clear the foreground-lock timeout for the duration of the call.
        old_timeout = wintypes.DWORD(0)
        user32.SystemParametersInfoW(
            SPI_GETFGLOCK, 0, ctypes.byref(old_timeout), 0
        )
        user32.SystemParametersInfoW(
            SPI_SETFGLOCK, 0, ctypes.c_void_p(0), SPIF_SENDCHANGE
        )

        fg_win = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(fg_win, None)
        our_thread = kernel32.GetCurrentThreadId()

        attached = False
        if fg_thread and fg_thread != our_thread:
            attached = bool(
                user32.AttachThreadInput(fg_thread, our_thread, True)
            )
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetActiveWindow(hwnd)
        user32.SetFocus(hwnd)
        if attached:
            user32.AttachThreadInput(fg_thread, our_thread, False)

        # Restore the user's original foreground-lock timeout.
        user32.SystemParametersInfoW(
            SPI_SETFGLOCK, 0,
            ctypes.c_void_p(old_timeout.value), SPIF_SENDCHANGE,
        )
        return bool(user32.GetForegroundWindow() == hwnd)
    except Exception:
        return False
