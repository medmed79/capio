"""Shared PyInstaller analysis for the two Capio executables.

The specs import this module so the reader and the floating translator are
built from one dependency list instead of drifting apart.

Notes that matter (each one cost a failed build before):

* `pathex` is required. The app puts its own folder on sys.path at runtime
  (main.py / main_02.py bootstrap), but PyInstaller's analysis never executes
  that code, so `config`, `popup`, `reader`, `translators`, `ocr_providers`,
  `ui` would otherwise be "missing".
* `pymupdf` ships a C extension plus its own .pyd/.dll set.
* `PIL` resolves its plugins at runtime through a loader, so submodules must be
  collected explicitly.
* `mss` (screen capture for the floating tool) loads a native helper.
* `edge_tts` (read-aloud) needs certifi's CA bundle.
* `langdetect` reads profile data files from its package directory.
* OneOCR's dll/onemodel are NOT bundled: they stay Microsoft property and are
  located on the user's own machine at runtime (see ocr_providers/oneocr_backend).
"""
from __future__ import annotations

from pathlib import Path

from PyInstaller.building.api import COLLECT, EXE, PYZ
from PyInstaller.building.build_main import Analysis

APP_DIR = Path(__file__).resolve().parent.parent          # project root
ASSETS = APP_DIR / "assets"

HIDDEN = [
    # first-party packages found through the runtime sys.path insert
    "config", "popup", "reader", "translators", "ocr_providers", "ui",
    "main",  # dynamically opened as the document reader by the floating tool
    "config.app_log", "config.console", "config.settings", "config.version",
    "config.app_icon",
    # imported inside functions / threads, invisible to the entry point
    "translators.ocr", "translators.chain", "translators.probe",
    "translators.chat", "translators.fallback", "translators.gemini",
    "translators.mymemory", "translators.openai_compat", "translators.registry",
    "translators.usage", "translators.verify", "translators.vision",
    "translators.prompt", "translators.http_client",
    "ocr_providers.oneocr_backend", "ocr_providers.manager",
    "popup.translate_popup", "popup.math_render", "popup.speech_worker",
    "popup.speech_voices",
    "popup.speech_temp", "popup.speech_trace", "popup.audio_stream",
    "popup.chat_worker", "popup.worker",
    "reader.pdf_utils", "reader.thumbnails", "reader.document_import",
    "reader.pdf_process", "reader.bookview", "reader.continuous", "reader.bookmarks",
    "ui.settings_dialog", "ui.chat_panel", "ui.float_language_dialog",
    # third-party
    "pymupdf", "mammoth", "mss", "mss.windows", "PIL", "PIL.Image",
    "PIL.PngImagePlugin", "PIL.ImageOps", "edge_tts", "certifi", "langdetect",
]

EXCLUDES = ["tkinter", "matplotlib", "pytest", "notebook", "IPython"]


def analysis(entry: str) -> Analysis:
    """Analyse one entry point and return the Analysis object."""
    from PyInstaller.utils.hooks import collect_all, collect_dynamic_libs

    datas, binaries, hidden = [], [], list(HIDDEN)

    for package in ("pymupdf", "mammoth", "PIL", "certifi", "edge_tts", "langdetect"):
        try:
            _datas, _binaries, _hidden = collect_all(package)
            datas += _datas
            binaries += _binaries
            hidden += _hidden
        except Exception:
            pass

    try:
        binaries += collect_dynamic_libs("mss")
        binaries += collect_dynamic_libs("pymupdf")
    except Exception:
        pass

    # Window/taskbar icons: Qt reads them from the bundle at runtime.
    for icon in ("capio-reader.ico", "capio-float.ico"):
        path = ASSETS / icon
        if path.is_file():
            datas.append((str(path), "assets"))

    return Analysis(
        [str(APP_DIR / entry)],   # spec-relative paths would look in tools\
        pathex=[str(APP_DIR)],
        binaries=binaries,
        datas=datas,
        hiddenimports=sorted(set(hidden)),
        hookspath=[],
        runtime_hooks=[],
        excludes=EXCLUDES,
        noarchive=False,
    )


def make_pyz(a) -> PYZ:
    return PYZ(a.pure, a.zipped_data, cipher=None)


def make_onedir(pyz: PYZ, a, name: str, icon: str):
    """Onedir build: dist/<name>/<name>.exe + _internal\\ beside it.

    A one-file build re-extracts ~94 MB into %TEMP%\\_MEIxxxx on every launch
    (measured ~6 s to the first window for CapioReader.exe). Shipping the
    extracted tree as-is removes that unpacking from startup entirely.
    """
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=name,
        icon=str(ASSETS / icon),
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,          # both are GUI apps
        disable_windowed_traceback=False,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name=name,
    )
    return exe, coll


def make_exe(pyz: PYZ, a, name: str, icon: str) -> EXE:
    """Single-file EXE definition (one .exe, nothing to install beside it)."""
    return EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=name,
        icon=str(ASSETS / icon),
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        runtime_tmpdir=None,
        console=False,          # both are GUI apps
        disable_windowed_traceback=False,
    )
