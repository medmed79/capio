# -*- mode: python ; coding: utf-8 -*-
"""Legacy alias: floating translator -> dist/CapioFloat.exe

Kept so `pyinstaller tools/capio.spec` keeps working. New builds should use
`tools/build_exes.ps1` (both executables) or `tools/capio_float.spec`.
"""
import sys

sys.path.insert(0, SPECPATH)  # noqa: F821  (PyInstaller global)

from capio_build import analysis, make_exe, make_pyz

a = analysis("main_02.py")
exe = make_exe(make_pyz(a), a, name="CapioFloat", icon="capio-float.ico")
