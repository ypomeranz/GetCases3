# -*- mode: python ; coding: utf-8 -*-
"""One file to hand to anyone: GetCases with everything it needs inside.

    python -m pip install -r requirements.txt pyinstaller
    python -m PyInstaller --noconfirm GetCases.spec

builds dist/GetCases.exe (dist/GetCases.app on a Mac; see BUILDING.md).  PyInstaller packs only
what is installed where it runs, and says nothing of what is not, so this
stops with the names of any packages missing.
"""
import importlib.util
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(SPECPATH)
WORK = Path(workpath)
WORK.mkdir(parents=True, exist_ok=True)

# -- what must be there --------------------------------------------------------

NEEDED = {
    "requests": "requests", "bs4": "beautifulsoup4",
    "customtkinter": "customtkinter", "pypdfium2": "pypdfium2",
    "PIL": "Pillow", "pynput": "pynput", "curl_cffi": "curl_cffi",
    "browser_cookie3": "browser_cookie3", "lz4": "lz4",
    "PySide6": "PySide6", "selenium": "selenium",
}
missing = [pip for module, pip in NEEDED.items()
           if importlib.util.find_spec(module) is None]
if missing:
    raise SystemExit(
        "\nThese packages are not installed, so GetCases would be built "
        "without them:\n    " + ", ".join(missing) + "\n\nInstall them, then "
        "build again:\n    python -m pip install " + " ".join(missing) + "\n")

# Every index the program reads, and the browser extension, which a reader
# who wants it is helped to install (see app_files).
datas = [(str(path), ".") for path in sorted(HERE.glob("*.tsv.gz"))]
datas += [(str(HERE / "firefox_handoff.js"), "."),
          (str(HERE / "data" / "opinions.jsonl"), "data"),
          (str(HERE / "browser_extension"), "browser_extension")]

# -- which GetCases this is ----------------------------------------------------


def git(*args):
    try:
        return subprocess.run(["git", "-C", str(HERE), *args],
                              capture_output=True, text=True,
                              timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


now = time.gmtime()
version = f"{now.tm_year}.{now.tm_mon}.{now.tm_mday}"
(WORK / "build_info.json").write_text(json.dumps({
    "version": version, "commit": git("rev-parse", "HEAD"),
    "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", now)}), encoding="utf-8")
datas.append((str(WORK / "build_info.json"), "."))

# -- how it looks --------------------------------------------------------------

from PIL import Image, ImageDraw, ImageFont

ICON = HERE / "browser_extension" / "icons" / "icon128.png"
icon = WORK / ("GetCases.icns" if sys.platform == "darwin"
               else "GetCases.ico")
drawn = Image.open(ICON).convert("RGBA")
drawn.resize((256, 256), Image.LANCZOS).save(icon)


def splash_picture():
    """What is on screen while the one file unpacks itself, which takes some
    seconds with nothing else to see."""
    picture = Image.new("RGB", (420, 150), "#ffffff")
    draw = ImageDraw.Draw(picture)
    draw.rectangle((0, 0, 419, 149), outline="#c9ced6")
    mark = drawn.resize((72, 72), Image.LANCZOS)
    picture.paste(mark, (28, 39), mark)

    def font(name, size):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            return ImageFont.load_default(size)

    draw.text((124, 42), "GetCases", "#1c2430", font("segoeuib.ttf", 28))
    draw.text((125, 84), "Starting. This takes a few seconds…", "#5c6675",
              font("segoeui.ttf", 15))
    path = WORK / "splash.png"
    picture.save(path)
    return str(path)


version_file = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo,
        VarStruct, VSVersionInfo)

    numbers = (now.tm_year, now.tm_mon, now.tm_mday, 0)
    version_file = VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers),
        kids=[StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", "GetCases"),
            StringStruct("FileVersion", version),
            StringStruct("InternalName", "GetCases"),
            StringStruct("OriginalFilename", "GetCases.exe"),
            StringStruct("ProductName", "GetCases"),
            StringStruct("ProductVersion", version)])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])])])

# -- the build -----------------------------------------------------------------

a = Analysis(
    [str(HERE / "courtlistener_gui.py")],
    pathex=[str(HERE)],
    datas=datas,
    # Not the program's: what other packages use if it happens to be here.
    excludes=["numpy", "pandas", "matplotlib", "scipy", "IPython", "pytest",
              "lxml", "PyInstaller", "setuptools", "pip"],
)


def unused(name):
    """Whether the file *name* is a part of a package that GetCases has no
    use for: some 180 MB, to be downloaded and unpacked at every start."""
    name = name.replace("\\", "/")
    return bool(
        re.search(r"PySide6/.*\.debug\.(pak|bin)$", name)
        or re.search(r"PySide6/(Qt/)?(qml|translations)/", name)
        and not name.endswith("qtwebengine_locales/en-US.pak")
        or re.search(r"selenium/webdriver/common/(linux|macos|windows)/", name)
        and {"win32": "windows", "darwin": "macos"}.get(
            sys.platform, "linux") not in name.split("/"))


def wanted_libraries(binaries):
    """*binaries* less the Qt libraries that only the parts left out used:
    those no library that stays asks for."""
    if sys.platform != "win32":
        return binaries
    import pefile

    def asks_for(path):
        with pefile.PE(path, fast_load=True) as file:
            file.parse_data_directories([
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]])
            return {entry.dll.decode().lower() for table in (
                "DIRECTORY_ENTRY_IMPORT", "DIRECTORY_ENTRY_DELAY_IMPORT")
                for entry in getattr(file, table, ())}

    qt = {Path(name).name.lower(): path for name, path, _kind in binaries
          if re.match(r"PySide6[\\/]Qt6\w*\.dll$", name)}
    to_read = [path for name, path, _kind in binaries
               if "PySide6" in name and Path(name).name.lower() not in qt]
    kept = set()
    while to_read:
        for library in asks_for(to_read.pop()) & qt.keys() - kept:
            kept.add(library)
            to_read.append(qt[library])
    return [entry for entry in binaries
            if Path(entry[0]).name.lower() not in qt.keys() - kept]


a.datas = [entry for entry in a.datas if not unused(entry[0])]
a.binaries = wanted_libraries(
    [entry for entry in a.binaries if not unused(entry[0])])

pyz = PYZ(a.pure)
# Packed Qt libraries do not load, and packed programs alarm antivirus: no
# UPX.
LOOKS = dict(icon=str(icon), version=version_file, console=False, upx=False)
splash = []
if sys.platform == "win32":
    # What Set Up GetCases installs, beside the files the one file unpacks:
    # it starts without unpacking anything (see installation).
    installed = EXE(pyz, a.scripts, [], exclude_binaries=True,
                    name="GetCases-installed", **LOOKS)
    a.datas.append(("GetCases-installed.exe", installed.name, "DATA"))
    screen = Splash(splash_picture(), binaries=a.binaries, datas=a.datas,
                    always_on_top=False)
    splash = [screen, screen.binaries]

if sys.platform == "darwin":
    # An app is a folder already: its files go in it unpacked, so that it
    # starts at once.
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="GetCases",
              **LOOKS)
    app = BUNDLE(
        COLLECT(exe, a.binaries, a.datas, name="GetCases", upx=False),
        name="GetCases.app", icon=str(icon), version=version,
        bundle_identifier="org.getcases.GetCases",
        info_plist={"NSHighResolutionCapable": True,
                    "CFBundleDisplayName": "GetCases"})
else:
    exe = EXE(pyz, a.scripts, *splash, a.binaries, a.datas, [],
              name="GetCases", **LOOKS)
