# -*- mode: python ; coding: utf-8 -*-
"""Capio reader: main.py -> dist/CapioReader.exe

    pyinstaller tools/capio_reader.spec --noconfirm
"""
import sys

sys.path.insert(0, SPECPATH)  # noqa: F821  (PyInstaller global)

from capio_build import analysis, make_exe, make_pyz

a = analysis("main.py")
exe = make_exe(make_pyz(a), a, name="CapioReader", icon="capio-reader.ico")
