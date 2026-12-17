import os
import sys
from pathlib import Path

DOWNLOADS_FOLDER_ID = "{374DE290-123F-4565-9164-39C4925E467B}"


def _windows_downloads_dir():
    try:
        import ctypes
        import uuid
        from ctypes import wintypes

        class GUID(ctypes.Structure):
            _fields_ = [
                ("Data1", wintypes.DWORD),
                ("Data2", wintypes.WORD),
                ("Data3", wintypes.WORD),
                ("Data4", ctypes.c_ubyte * 8),
            ]

        folder_id = GUID()
        ctypes.memmove(
            ctypes.byref(folder_id),
            uuid.UUID(DOWNLOADS_FOLDER_ID).bytes_le,
            ctypes.sizeof(folder_id),
        )
        path_ptr = ctypes.c_wchar_p()
        result = ctypes.windll.shell32.SHGetKnownFolderPath(
            ctypes.byref(folder_id), 0, None, ctypes.byref(path_ptr)
        )
        if result != 0 or not path_ptr.value:
            return None
        try:
            return Path(path_ptr.value)
        finally:
            ctypes.windll.ole32.CoTaskMemFree(path_ptr)
    except Exception:
        return None


def _registry_downloads_dir():
    try:
        import winreg

        key_path = (
            r"Software\Microsoft\Windows\CurrentVersion"
            r"\Explorer\User Shell Folders"
        )
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            value, _ = winreg.QueryValueEx(key, DOWNLOADS_FOLDER_ID)
        expanded = Path(os.path.expandvars(value)).expanduser()
        return expanded if str(expanded) else None
    except Exception:
        return None


def downloads_dir():
    if sys.platform == "win32":
        located = _windows_downloads_dir() or _registry_downloads_dir()
        if located is not None:
            return located
    return Path.home() / "Downloads"


def default_receive_dir():
    return downloads_dir() / "DirectP2P"
