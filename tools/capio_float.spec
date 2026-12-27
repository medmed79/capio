# -*- mode: python ; coding: utf-8 -*-
"""Floating translator: main_02.py -> dist/CapioFloat.exe

    pyinstaller tools/capio_float.spec --noconfirm
"""
import sys

sys.path.insert(0, SPECPATH)  # noqa: F821  (PyInstaller global)

from capio_build import analysis, make_exe, make_pyz

a = analysis("main_02.py")
exe = make_exe(make_pyz(a), a, name="CapioFloat", icon="capio-float.ico")
