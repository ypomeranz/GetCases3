"""Windows shortcuts, and the folders they go in.

Asked of Windows itself: a desktop kept in OneDrive is not where one is
usually found, and a name in letters the system's old code page lacks is lost
by the simpler ways of making a shortcut.  Nothing here on other systems.
"""

from __future__ import annotations

import sys
import uuid
from pathlib import Path

#: The folders, by what Windows calls them (KNOWNFOLDERID).
DESKTOP = "B4BFCC3A-DB2C-424C-B029-7FE99A87C641"
START_MENU = "A77F5D77-2E2B-44C3-A6A2-ABA601054A51"
AT_SIGN_IN = "B97D20BB-F46A-4C97-BA10-5E3608430854"

_SHELL_LINK = "00021401-0000-0000-C000-000000000046"
_ISHELLLINKW = "000214F9-0000-0000-C000-000000000046"
_IPERSISTFILE = "0000010B-0000-0000-C000-000000000046"

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _shell32 = ctypes.WinDLL("shell32")
    _ole32 = ctypes.WinDLL("ole32")

    class _GUID(ctypes.Structure):
        _fields_ = [("raw", ctypes.c_ubyte * 16)]

        def __init__(self, text: str) -> None:
            super().__init__((ctypes.c_ubyte * 16)(
                *uuid.UUID(text).bytes_le))

    _shell32.SHGetKnownFolderPath.argtypes = [
        ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE,
        ctypes.POINTER(ctypes.c_void_p)]
    _shell32.SHGetKnownFolderPath.restype = ctypes.c_long
    _ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    _ole32.CoTaskMemFree.restype = None
    _ole32.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _ole32.CoInitializeEx.restype = ctypes.c_long
    _ole32.CoUninitialize.restype = None
    _ole32.CoCreateInstance.argtypes = [
        ctypes.POINTER(_GUID), ctypes.c_void_p, wintypes.DWORD,
        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p)]
    _ole32.CoCreateInstance.restype = ctypes.c_long

    def _call(pointer, index: int, *args) -> int:
        """Call the method *index* of the COM object at *pointer*; each of
        *args* is (its type, its value)."""
        table = ctypes.cast(pointer, ctypes.POINTER(
            ctypes.POINTER(ctypes.c_void_p)))[0]
        method = ctypes.WINFUNCTYPE(
            ctypes.c_long, ctypes.c_void_p, *(kind for kind, _ in args))(
                table[index])
        return method(pointer, *(value for _, value in args))

    def _must(result: int, what: str) -> None:
        if result < 0:
            raise OSError(f"{what} failed (0x{result & 0xFFFFFFFF:08X})")


def folder(which: str) -> Path:
    """The folder *which* (DESKTOP, START_MENU, AT_SIGN_IN) of this
    user's."""
    path = ctypes.c_void_p()
    _must(_shell32.SHGetKnownFolderPath(
        ctypes.byref(_GUID(which)), 0, None, ctypes.byref(path)),
        "finding the folder")
    try:
        return Path(ctypes.wstring_at(path.value))
    finally:
        _ole32.CoTaskMemFree(path)


def make_shortcut(link: Path, program: Path, arguments: str = "",
                  description: str = "") -> None:
    """Write the shortcut *link* (a .lnk) to *program*, over any there."""
    text = wintypes.LPCWSTR
    started = _ole32.CoInitializeEx(None, 2)
    try:
        shortcut, file = ctypes.c_void_p(), ctypes.c_void_p()
        _must(_ole32.CoCreateInstance(
            ctypes.byref(_GUID(_SHELL_LINK)), None, 1,
            ctypes.byref(_GUID(_ISHELLLINKW)), ctypes.byref(shortcut)),
            "making a shortcut")
        try:
            # IShellLinkW: SetPath, SetWorkingDirectory, SetArguments,
            # SetDescription.
            for index, value in ((20, str(program)), (9, str(program.parent)),
                                 (11, arguments), (7, description)):
                _must(_call(shortcut, index, (text, value)),
                      "filling in the shortcut")
            as_file = _GUID(_IPERSISTFILE)
            _must(_call(shortcut, 0,
                        (ctypes.POINTER(_GUID), ctypes.pointer(as_file)),
                        (ctypes.POINTER(ctypes.c_void_p),
                         ctypes.pointer(file))), "saving the shortcut")
            try:                    # IPersistFile: Save
                _must(_call(file, 6, (text, str(link)),
                            (wintypes.BOOL, True)), "saving the shortcut")
            finally:
                _call(file, 2)
        finally:
            _call(shortcut, 2)
    finally:
        if started >= 0:
            _ole32.CoUninitialize()
