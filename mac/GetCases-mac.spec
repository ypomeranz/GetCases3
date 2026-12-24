# -*- mode: python ; coding: utf-8 -*-
"""GetCases.app, with the Mac's own hotkey: run mac/build.sh.

This is GetCases.spec, in the folder above, gone through as it stands but for
where the program starts (mac_app.py), so that whatever is added there is in
the Mac app too.
"""
from pathlib import Path

from PyInstaller.utils.hooks import collect_submodules

MAC = Path(SPECPATH)
RECIPE = MAC.parent / "GetCases.spec"


def mac_analysis(_scripts, *, pathex, excludes, hiddenimports=(), **rest):
    return Analysis(
        [str(MAC / "mac_app.py")], pathex=[*pathex, str(MAC)],
        # Selenium finds its Firefox driver by name, as it is asked for,
        # which PyInstaller cannot see.
        hiddenimports=[*hiddenimports,
                       *collect_submodules("selenium.webdriver.firefox")],
        # pynput's part is mac_hotkey's here, and only Windows has a splash.
        excludes=[*excludes, "pynput", "pyi_splash"], **rest)


exec(compile(RECIPE.read_text(encoding="utf-8"), str(RECIPE), "exec"),
     {**globals(), "SPECPATH": str(MAC.parent), "Analysis": mac_analysis})
