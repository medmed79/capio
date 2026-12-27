# -*- mode: python ; coding: utf-8 -*-
"""Capio reader, fast-start onedir build: main.py -> dist/CapioReader/

    pyinstaller tools/capio_reader_onedir.spec --noconfirm

Unlike the one-file build (CapioReader.exe, ~94 MB) this does not unpack
itself into %TEMP%\\_MEIxxxx on every launch. Keep the whole folder together
and point shortcuts at dist\\CapioReader\\CapioReader.exe.
"""
import sys

sys.path.insert(0, SPECPATH)  # noqa: F821  (PyInstaller global)

from capio_build import analysis, make_onedir, make_pyz

a = analysis("main.py")
exe, coll = make_onedir(make_pyz(a), a, name="CapioReader", icon="capio-reader.ico")
