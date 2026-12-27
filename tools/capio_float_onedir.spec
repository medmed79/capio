# -*- mode: python ; coding: utf-8 -*-
"""Capio floating translator, fast-start onedir build: main_02.py -> dist/CapioFloat/

    pyinstaller tools/capio_float_onedir.spec --noconfirm

Unlike the one-file build (CapioFloat.exe, ~94 MB) this does not unpack
itself into %TEMP%\\_MEIxxxx on every launch. Keep the whole folder together
and point shortcuts at dist\\CapioFloat\\CapioFloat.exe. The reader is found
in the sibling dist\\CapioReader\\ folder when a document is dropped on the
button (see _open_in_reader in main_02.py).
"""
import sys

sys.path.insert(0, SPECPATH)  # noqa: F821  (PyInstaller global)

from capio_build import analysis, make_onedir, make_pyz

a = analysis("main_02.py")
exe, coll = make_onedir(make_pyz(a), a, name="CapioFloat", icon="capio-float.ico")
