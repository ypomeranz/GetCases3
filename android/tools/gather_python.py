"""Collect the desktop app's modules that the Android app runs.

    python gather_python.py REPO ANDROID_PYTHON OUT

The Android app keeps no copy of the code that finds and reads cases: at each
build this follows the imports of the modules in ANDROID_PYTHON through the
repository's root and copies what they reach to OUT, with the index files
(*.tsv.gz) those modules name.  A fix made for the desktop app is therefore in
the next Android build too.

A module of the same name in ANDROID_PYTHON stands in for the desktop's.
Nothing that needs a desktop window may be reached at import: that stops the
build, and names the way it was reached.  An import inside a function is
followed too, but left out where it leads to one: those are the desktop
windows' own.
"""

from __future__ import annotations

import ast
import re
import shutil
import sys
from pathlib import Path

DESKTOP = {"tkinter", "customtkinter", "PySide6", "pystray"}
INDEX_RE = re.compile(r"""["'](\w+\.tsv\.gz)["']""")
#: Big indexes of what the Android app opens in the browser instead.
LEFT_OUT = {"crecb_index.tsv.gz", "debates_index.tsv.gz"}


def _names(node) -> set:
    if isinstance(node, ast.Import):
        return {alias.name.split(".")[0] for alias in node.names}
    if isinstance(node, ast.ImportFrom) and node.module and not node.level:
        return {node.module.split(".")[0]}
    return set()


def _imports(source: str) -> "tuple[set, set]":
    """The modules imported as *source* is, and those imported later on."""
    tree = ast.parse(source)
    first: set = set()

    def walk(body) -> None:
        for node in body:
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(
                    node.test):
                continue
            first.update(_names(node))
            for field in ("body", "orelse", "finalbody"):
                if not isinstance(node, (ast.FunctionDef, ast.ClassDef,
                                         ast.AsyncFunctionDef)):
                    walk(getattr(node, field, []) or [])
            for handler in getattr(node, "handlers", []):
                walk(handler.body)

    walk(tree.body)
    every = set().union(*(_names(node) for node in ast.walk(tree)))
    return first, every - first


class Modules:
    def __init__(self, repo: Path, own: Path) -> None:
        self.repo, self.own = repo, own
        self._read: dict = {}

    def path(self, name: str) -> "Path | None":
        for folder in (self.own, self.repo):
            if (folder / f"{name}.py").is_file():
                return folder / f"{name}.py"
        return None

    def imports(self, name: str) -> "tuple[set, set]":
        if name not in self._read:
            self._read[name] = _imports(
                self.path(name).read_text(encoding="utf-8"))
        return self._read[name]

    def desktop_way(self, name: str) -> list:
        """How importing *name* reaches a desktop window's toolkit, or []."""
        seen, queue = {name}, [[name]]
        while queue:
            way = queue.pop(0)
            for other in sorted(self.imports(way[-1])[0]):
                if other in DESKTOP:
                    return [*way, other]
                if other not in seen and self.path(other):
                    seen.add(other)
                    queue.append([*way, other])
        return []

    def reached(self, roots) -> set:
        found: set = set()
        waiting = list(roots)
        while waiting:
            name = waiting.pop()
            if name in found:
                continue
            found.add(name)
            first, later = self.imports(name)
            waiting += [m for m in first if self.path(m)]
            waiting += [m for m in later
                        if self.path(m) and not self.desktop_way(m)]
        return found


def main(repo: Path, own: Path, out: Path) -> None:
    modules = Modules(repo, own)
    roots = sorted(p.stem for p in own.glob("*.py"))
    for root in roots:
        way = modules.desktop_way(root)
        if way:
            sys.exit("The Android app cannot run a desktop window's code, "
                     "which is now reached by: " + " -> ".join(way))
    found = modules.reached(roots)
    wanted: dict = {}
    for name in found:
        path = modules.path(name)
        if path.parent != own:
            wanted[path.name] = path
        for index in INDEX_RE.findall(path.read_text(encoding="utf-8")):
            if index not in LEFT_OUT and (repo / index).is_file():
                wanted[index] = repo / index
    out.mkdir(parents=True, exist_ok=True)
    for old in out.iterdir():
        if old.name not in wanted and old.is_file():
            old.unlink()
    for name, path in wanted.items():
        copy = out / name
        if not copy.exists() or copy.read_bytes() != path.read_bytes():
            shutil.copyfile(path, copy)
    print(f"{len(wanted)} files from the desktop app")


if __name__ == "__main__":
    main(*(Path(arg).resolve() for arg in sys.argv[1:4]))
