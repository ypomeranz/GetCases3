"""The iPhone app's Python: what it needs before a build, and what goes in it.

    python3.14 ios/tools/python_for_ios.py fetch
    python3.14 ios/tools/python_for_ios.py bundle APP

``fetch``, once, downloads Python itself for iOS (BeeWare's Python-Apple-
support, checked against the sum below) and the two packages the app uses, to
ios/build.nosync.  ``bundle`` is run by each build: it puts the desktop app's modules
(android/tools/gather_python.py), the Android app's and this app's own into
the app at APP, with the reader's script and styles.
"""

from __future__ import annotations

import compileall
import hashlib
import py_compile
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

IOS = Path(__file__).resolve().parents[1]
REPO = IOS.parent
ANDROID = REPO / "android" / "app" / "src" / "main"
#: iCloud, which a Documents folder may be kept in, leaves such a name alone.
BUILD = IOS / "build.nosync"

VERSION = (3, 14)
SUPPORT = ("https://github.com/beeware/Python-Apple-support/releases/download/"
           "3.14-b16/Python-3.14-iOS-support.b16.tar.gz")
SHA256 = "6325ff19b7ec06d0d90b882903d24000ff6935f1e8936674a100c6115cca26f2"
#: And what they need, all of it plain Python.
PACKAGES = ["requests==2.33.1", "beautifulsoup4==4.14.3"]
#: What of Python's own library no app of this kind runs.
UNUSED = ["test", "idlelib", "tkinter", "turtledemo", "turtle.py", "ensurepip",
          "pydoc_data", "_pyrepl", "venv", "unittest",
          *(f"lib-dynload/{name}*" for name in (
              "_test", "_ctypes_test", "_xx", "xx", "_interp", "_lsprof",
              "_remote_debugging", "_dbm"))]


def fetch() -> None:
    BUILD.mkdir(exist_ok=True)
    framework = BUILD / "Python.xcframework"
    if not framework.is_dir():
        print("Downloading Python for iOS…")
        packed = BUILD / "python.tar.gz"
        # Not urllib: python.org's Python has no certificates of its own.
        subprocess.run(["curl", "--fail", "--location", "--silent",
                        "--show-error", "--output", str(packed), SUPPORT],
                       check=True)
        if hashlib.sha256(packed.read_bytes()).hexdigest() != SHA256:
            sys.exit("What was downloaded is not the Python expected.")
        with tarfile.open(packed) as tar:
            tar.extractall(BUILD, filter="tar", members=[
                m for m in tar if m.name.lstrip("./").startswith(
                    "Python.xcframework/")])
        packed.unlink()
    packages = BUILD / "app_packages"
    shutil.rmtree(packages, ignore_errors=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet",
                    "--disable-pip-version-check", "--target", str(packages),
                    "--only-binary=:all:", "--platform", "any",
                    "--implementation", "py", "--abi", "none",
                    *PACKAGES], check=True)
    print(f"Ready in {BUILD}")


def _compiled(folder: Path) -> None:
    """Compiled here: the phone may not write beside the modules, and would
    compile them again each time it is started."""
    if not compileall.compile_dir(
            folder, quiet=1, workers=0, stripdir=str(folder),
            invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH):
        sys.exit(f"Some of {folder} could not be compiled.")


def bundle(app: Path) -> None:
    modules, packages, web = (app / name for name in
                              ("app", "app_packages", "web"))
    for folder in (modules, packages, web):
        shutil.rmtree(folder, ignore_errors=True)
    subprocess.run([sys.executable, "-X", "utf8",
                    str(REPO / "android" / "tools" / "gather_python.py"),
                    str(REPO), str(ANDROID / "python"), str(modules)],
                   check=True)
    for own in (ANDROID / "python", IOS / "python"):
        for module in own.glob("*.py"):
            shutil.copy(module, modules)
    shutil.copytree(BUILD / "app_packages", packages,
                    ignore=shutil.ignore_patterns("__pycache__", "bin"))
    web.mkdir()
    for name in ("reader.css", "reader.js", "print.css"):
        shutil.copy(ANDROID / "assets" / "web" / name, web)
    _compiled(modules)
    _compiled(packages)
    library = app / "python" / "lib" / "python{}.{}".format(*VERSION)
    if library.is_dir():
        for path in [path for name in UNUSED for path in library.glob(name)]:
            shutil.rmtree(path) if path.is_dir() else path.unlink()
        _compiled(library)


if __name__ == "__main__":
    if sys.version_info[:2] != VERSION:
        sys.exit("The app carries Python {}.{}, and is built with the "
                 "same.".format(*VERSION))
    if sys.argv[1:] == ["fetch"]:
        fetch()
    elif len(sys.argv) == 3 and sys.argv[1] == "bundle":
        bundle(Path(sys.argv[2]).resolve())
    else:
        sys.exit(__doc__)
