"""Window and taskbar icon shared by both entry points.

Windows draws the taskbar button from the window's icon (`WM_SETICON`), not
from the .exe resource alone, so every entry point has to call
`apply_window_icon()`.

Taskbar identity is a separate problem: without an explicit AppUserModelID
the shell groups the button under the *process image*, which for a
source/venv launch is pythonw.exe — hence a Python icon in the taskbar no
matter what window icon the app sets (and pinning then pins Python).
`apply_app_user_model_id()` fixes that with a Capio-specific ID, but only
when setup has registered a shortcut carrying the same ID in the Start
menu: on current Windows 11 builds an AppUserModelID with no registered
shortcut makes the taskbar button disappear entirely (verified against a
minimal Qt window). Setup creates those shortcuts before first launch;
launches that never went through setup simply keep the default identity.

The .ico files live in `assets/`. A frozen build carries them inside the
PyInstaller bundle; when an `assets/` folder sits next to the .exe it wins, so
the icon can be replaced without rebuilding.
"""
from __future__ import annotations

import sys
from pathlib import Path

ICON_READER = "capio-reader.ico"
ICON_FLOAT = "capio-float.ico"


def _search_roots() -> list[Path]:
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).resolve().parent)      # next to the .exe
        bundle = getattr(sys, "_MEIPASS", None)
        if bundle:
            roots.append(Path(bundle))                            # bundled data
    else:
        roots.append(Path(__file__).resolve().parent.parent)      # project root
    return roots


def icon_file(name: str) -> Path | None:
    """Absolute path to a bundled .ico, or None when it is missing."""
    for root in _search_roots():
        candidate = root / "assets" / name
        if candidate.is_file():
            return candidate
    return None


def load_icon(name: str):
    """QIcon for `name`, or None if the file is missing/unreadable."""
    path = icon_file(name)
    if path is None:
        return None
    from PySide6.QtGui import QIcon

    icon = QIcon(str(path))
    return None if icon.isNull() else icon


def apply_window_icon(app, name: str = ICON_READER) -> bool:
    """Use the packaged .ico for every window/taskbar button of this process."""
    icon = load_icon(name)
    if icon is None:
        return False
    app.setWindowIcon(icon)
    return True


AUMID_READER = "Capio.Reader"
AUMID_FLOAT = "Capio.Float"

# Start-menu shortcut basenames setup creates alongside the AUMID.
_SHORTCUT_NAMES = {
    AUMID_READER: "Capio Reader.lnk",
    AUMID_FLOAT: "Capio Float.lnk",
}


def _registered_shortcut_exists(aumid: str) -> bool:
    name = _SHORTCUT_NAMES.get(aumid)
    appdata = __import__("os").environ.get("APPDATA", "")
    if not name or not appdata:
        return False
    marker = (
        Path(appdata)
        / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Capio"
        / name
    )
    return marker.is_file()


def apply_app_user_model_id(aumid: str) -> bool:
    """Give this process the Capio taskbar identity, when registered.

    Returns False (leaving the default identity untouched) on non-Windows
    or when setup has not created the matching Start-menu shortcut, so a
    bare `python main.py` launch can never lose its taskbar button.
    """
    if sys.platform != "win32" or not _registered_shortcut_exists(aumid):
        return False
    try:
        import ctypes

        result = ctypes.windll.shell32.SHSetCurrentProcessExplicitAppUserModelID(
            aumid
        )
        return result == 0
    except Exception:
        return False
