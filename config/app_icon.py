"""Window and taskbar icon shared by both entry points.

Windows draws the taskbar button from the window's icon (`WM_SETICON`), not
from the .exe resource alone, so every entry point has to call
`apply_window_icon()`.

Deliberately no `SetCurrentProcessExplicitAppUserModelID()` here: on current
Windows 11 builds, setting an AppUserModelID that has no registered shortcut
makes the taskbar button disappear entirely (verified against a minimal Qt
window). Each .exe already gets its own taskbar group from its executable path.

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
