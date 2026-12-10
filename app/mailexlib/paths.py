"""Where things live: the app folder, the settings file and the default save folder."""
from __future__ import annotations

import json
import os
import sys

APP = "Mailex"
VERSION = "2.2.0"
SETTINGS_NAME = "mailex-settings.json"
AI_NAME = "mailex-ai.json"


def app_dir() -> str:
    """Folder the app lives in: beside the exe, or beside the .app bundle on macOS."""
    if getattr(sys, "frozen", False):
        exe = os.path.abspath(sys.executable)
        parts = exe.split(os.sep)
        for i, p in enumerate(parts):
            if p.endswith(".app"):
                return os.sep.join(parts[:i]) or os.sep
        return os.path.dirname(exe)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_dir() -> str:
    """Bundled resources (PyInstaller unpacks them under sys._MEIPASS)."""
    return getattr(sys, "_MEIPASS", app_dir())


def settings_path() -> str:
    return os.path.join(app_dir(), SETTINGS_NAME)


def ai_path() -> str:
    """The optional AI's own settings file (its on/off switch and the API key)."""
    return os.path.join(app_dir(), AI_NAME)


def load_settings() -> dict:
    try:
        with open(settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
            return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def save_settings(settings: dict) -> None:
    try:
        with open(settings_path(), "w", encoding="utf-8") as fh:
            json.dump(settings, fh, indent=1)
    except Exception:  # noqa: BLE001
        pass


def downloads_dir() -> str:
    home = os.path.expanduser("~")
    if sys.platform.startswith("win"):
        try:
            import ctypes
            from ctypes import wintypes

            class GUID(ctypes.Structure):
                _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                            ("Data4", wintypes.BYTE * 8)]

            folderid = GUID(0x374DE290, 0x123F, 0x4565,
                            (wintypes.BYTE * 8)(0x91, 0x64, 0x39, 0xC4, 0x92, 0x5E, 0x46, 0x7B))
            path_ptr = ctypes.c_wchar_p()
            shell32 = ctypes.windll.shell32
            if shell32.SHGetKnownFolderPath(ctypes.byref(folderid), 0, None, ctypes.byref(path_ptr)) == 0:
                path = path_ptr.value
                ctypes.windll.ole32.CoTaskMemFree(path_ptr)
                if path and os.path.isdir(path):
                    return path
        except Exception:  # noqa: BLE001
            pass
    cand = os.path.join(home, "Downloads")
    return cand if os.path.isdir(cand) else home


def default_save_dir(settings: dict | None = None) -> str:
    settings = settings if settings is not None else load_settings()
    d = settings.get("save_dir")
    if d and os.path.isdir(d):
        return d
    return downloads_dir()
