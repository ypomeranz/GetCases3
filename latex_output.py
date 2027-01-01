"""An opinion as LaTeX: typeset to PDF here, or saved as .tex to typeset
elsewhere.

The writer works from a formatting-preserving dump of the reader's Tk Text
widget (dump_export_paragraphs) that mirrors rtf_output.dump_to_rtf's tag
handling: on-screen justification fragments are dropped, the hidden
hyphenation originals are kept.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from citations import starred_page

if TYPE_CHECKING:
    import tkinter as tk


# Marker opening a footnote body, e.g. "[4] …" or "* …" (fallback when the
# parser found no footnote anchor ids)
FN_BODY_MARK_RE = re.compile(r"^\s*(?:\[([^\]\s]{1,6})\]|(\*{1,3}|†|‡))(?=\s|$)")


@dataclass
class ExpRun:
    """One styled run of exported opinion text."""

    text: str
    italic: bool = False
    bold: bool = False
    small: bool = False
    sup: bool = False
    underline: bool = False
    pagenum: bool = False   # reporter star-pagination marker, e.g. "*123"
    fnref: str = ""         # footnote anchor id of an in-text reference
    fndef: str = ""         # footnote anchor id opening a footnote body

    def same_style(self, other: "ExpRun") -> bool:
        return (
            self.italic, self.bold, self.small, self.sup, self.underline,
            self.pagenum, self.fnref, self.fndef,
        ) == (
            other.italic, other.bold, other.small, other.sup,
            other.underline, other.pagenum, other.fnref, other.fndef,
        )


@dataclass
class ExpPara:
    """One paragraph of exported opinion text."""

    kind: str = "para"      # para | center | blockquote | heading | fnhead
    runs: list = field(default_factory=list)


def tk_ix(index: str) -> tuple[int, int]:
    """A Tk Text index string ("line.char") as a comparable tuple."""
    line, _, char = index.partition(".")
    return int(line), int(char)


def dump_export_paragraphs(
    txt: tk.Text,
    ranges: list[tuple[str, str]],
    fn_links: dict[str, tuple[str, str]],
) -> list[ExpPara]:
    """Convert Tk Text ranges (with the Scholar window's tags) into styled
    paragraphs — the source the LaTeX export is written from."""
    paras: list[ExpPara] = []
    for start, end in ranges:
        active: set[str] = set(txt.tag_names(start))
        active.discard("sel")
        cur: Optional[ExpPara] = None

        def para_kind() -> str:
            for k in ("fnhead", "center", "blockquote", "heading"):
                if k in active:
                    return k
            return "para"

        def styled(seg: str) -> ExpRun:
            r = ExpRun(text=seg)
            for t in active:
                if len(t) == 8 and t[:4] in ("fnt_", "fna_"):
                    r.italic, r.bold, r.small, r.sup = (
                        c == "1" for c in t[4:]
                    )
                elif t == "underline":
                    r.underline = True
                elif t == "pagenum":
                    r.pagenum = True
                elif t in fn_links:
                    side, fid = fn_links[t]
                    if side == "fnref":
                        r.fnref = fid
                    else:
                        r.fndef = fid
            return r

        for key, value, _index in txt.dump(start, end, text=True, tag=True):
            if key == "tagon":
                active.add(value)
            elif key == "tagoff":
                active.discard(value)
            elif key == "text":
                if "justify-pad" in active:
                    continue
                for i, seg in enumerate(value.split("\n")):
                    if i and cur is not None:
                        paras.append(cur)
                        cur = None
                    if seg:
                        if cur is None:
                            cur = ExpPara(kind=para_kind())
                        run = styled(seg)
                        if cur.runs and cur.runs[-1].same_style(run):
                            cur.runs[-1].text += seg
                        else:
                            cur.runs.append(run)
        if cur is not None:
            paras.append(cur)
    return paras


def strip_note_marker(paras: list[ExpPara]) -> tuple[str, str]:
    """Remove the leading footnote marker from a note body's paragraphs.
    Returns (anchor id, marker text) — either may be empty."""
    if not paras or not paras[0].runs:
        return "", ""
    runs = paras[0].runs
    for j, r in enumerate(runs[:2]):
        if r.fndef:
            disp = r.text.strip()
            del runs[j]
            if j < len(runs):
                runs[j].text = runs[j].text.lstrip()
            return r.fndef, disp
    t = runs[0].text
    m = FN_BODY_MARK_RE.match(t)
    if m:
        runs[0].text = t[m.end():].lstrip()
        return "", (m.group(1) or m.group(2) or "").strip()
    return "", ""


def section_body_ranges(
    sec_start: str, sec_end: str, notes: list
) -> list[tuple[str, str]]:
    """The section's text ranges with its footnotes, each of which begins
    with where it starts and ends, cut out."""
    ranges: list[tuple[str, str]] = []
    cur = sec_start
    for rs, rend, *_rest in notes:
        if tk_ix(rs) > tk_ix(cur):
            ranges.append((cur, rs))
        if tk_ix(rend) > tk_ix(cur):
            cur = rend
    if tk_ix(sec_end) > tk_ix(cur):
        ranges.append((cur, sec_end))
    return ranges


# LaTeX escapes: specials, plus TeX idioms for the typographic characters
# opinions use constantly (quotes, dashes, §, ¶) so every engine renders
# them with proper kerning.
LATEX_CHAR_MAP = {
    "\\": r"\textbackslash{}", "{": r"\{", "}": r"\}", "$": r"\$",
    "&": r"\&", "#": r"\#", "_": r"\_", "%": r"\%",
    "~": r"\textasciitilde{}", "^": r"\textasciicircum{}",
    " ": "~",  # non-breaking space
    "‘": "`", "’": "'",
    "“": "``", "”": "''",
    "–": "--", "—": "---",
    "…": r"\ldots{}", "•": r"\textbullet{}",
    "§": r"\S{}", "¶": r"\P{}",
    "†": r"\dag{}", "‡": r"\ddag{}",
}


def latex_escape(s: str) -> str:
    return "".join(LATEX_CHAR_MAP.get(ch, ch) for ch in s)


def latex_run(
    run: ExpRun,
    notes: Optional[dict[str, tuple[str, str]]],
    used: Optional[set[str]],
    marks: bool = True,
    has_prior_text: bool = False,
) -> str:
    """One styled run as LaTeX.  `notes` maps footnote anchor ids to
    (label, body-latex); the first reference to a note replaces its marker
    with a real \\footnote so it lands at the bottom of that page."""
    if run.pagenum:
        text = run.text
        lead = text[: len(text) - len(text.lstrip())]
        trail = text[len(text.rstrip()):]
        disp = latex_escape(text.strip())
        page = starred_page(text)
        if marks and page is not None:
            return (
                lead
                + "\\starpage{%s}{%s}{%d}"
                % (page, disp, 1 if has_prior_text else 0)
                + trail
            )
        return lead + "\\starpagetext{%s}" % disp + trail
    if run.fnref:
        if notes and used is not None and run.fnref in notes \
                and run.fnref not in used:
            used.add(run.fnref)
            label, body = notes[run.fnref]
            return "\\opfootnote{%s}{%s}" % (latex_escape(label), body)
        # A repeated reference (or one whose body wasn't found): keep the
        # superscript marker.
        return "\\textsuperscript{%s}" % latex_escape(run.text.strip())
    if run.fndef:
        return "\\textsuperscript{%s}" % latex_escape(run.text.strip())
    out = latex_escape(run.text)
    if run.underline:
        out = "\\opuline{" + out + "}"
    if run.bold:
        out = "\\textbf{" + out + "}"
    if run.italic:
        out = "\\textit{" + out + "}"
    if run.sup:
        out = "\\textsuperscript{" + out + "}"
    elif run.small:
        # \small{} rather than "\small ": a control word would eat the
        # run's own leading space ("…an {\small  inside}" → "aninside").
        out = "{\\small{}" + out + "}"
    return out


# A section marker standing alone on its own (usually centered) line — the
# way Supreme Court opinions head their parts: a bare roman numeral ("II"),
# capital letter ("A") or number ("1"), optionally compounded ("II-B"), with
# an optional trailing period.  Star-pagination markers may precede it.
BARE_HEADING_RE = re.compile(
    r"^(?:[IVXLCDM]+|[A-Z]|\d{1,2})"
    r"(?:\s*[-–—.]\s*(?:[IVXLCDM]+|[A-Z]|\d{1,2}))?\s*\.?$"
)


def para_plain_text(p: ExpPara) -> str:
    """The paragraph's prose, page markers and footnote anchors dropped."""
    return "".join(
        r.text for r in p.runs if not (r.pagenum or r.fnref or r.fndef)
    ).strip()


def heading_like(p: ExpPara) -> bool:
    """True when the paragraph acts as a section heading for page-break
    purposes: an explicit heading block, or a centered section marker —
    Supreme Court opinions head their parts with a bare "II" / "A" / "1" on
    its own centered line, other courts with a short bold centered title."""
    if p.kind == "heading":
        return True
    if p.kind != "center":
        return False
    text = re.sub(r"\s+", " ", para_plain_text(p))
    text = re.sub(r"^(?:\*\d+\s*)+", "", text).strip()  # leading page markers
    if not text:
        return False
    if BARE_HEADING_RE.match(text):
        return True
    # A short, all-bold centered line mid-opinion is an explanatory heading
    # ("I. BACKGROUND").  " v. " keeps centered case-caption lines out.
    styled = [r for r in p.runs
              if r.text.strip() and not (r.pagenum or r.fnref or r.fndef)]
    return (len(text) <= 80 and " v. " not in text
            and bool(styled) and all(r.bold for r in styled))


def latex_paragraphs(
    paras: list[ExpPara],
    notes: Optional[dict[str, tuple[str, str]]] = None,
    used: Optional[set[str]] = None,
    title_block: bool = False,
) -> str:
    """Paragraphs as LaTeX body text.  With `title_block`, a leading centered
    paragraph (the case caption) is set large and bold.

    Headings — explicit heading blocks and the bare centered section markers
    Supreme Court opinions use ("II", "A", "1") — are glued to what follows
    with \\nopagebreak so a heading (or a run of headings) can never be left
    at the bottom of a page while its text starts on the next: TeX then has
    no legal break point between the heading and the second line of the
    following paragraph (\\clubpenalty already guards the first), so the
    whole group moves to the fresh page instead."""
    # Pass 1: typeset each paragraph, in order (footnote placement depends on
    # first-reference order), remembering which ones behave as headings.
    items: list[tuple[ExpPara, str, bool]] = []  # (para, latex, is_title)
    title_pending = title_block
    for p in paras:
        if p.kind == "fnhead":
            continue  # "Footnotes" label: notes are typeset at page bottoms
        pieces: list[str] = []
        seen_text = False
        for r in p.runs:
            pieces.append(latex_run(
                r, notes, used, has_prior_text=seen_text))
            if (not r.pagenum and not r.fnref and not r.fndef
                    and r.text.strip()):
                seen_text = True
        body = "".join(pieces).strip()
        if not body:
            continue
        items.append((p, body, title_pending and p.kind == "center"))
        title_pending = False

    # Pass 2: assemble, keeping headings attached to their following text.
    out: list[str] = []
    quote_open = False

    def close_quote() -> None:
        nonlocal quote_open
        if quote_open:
            out.append("\\end{quote}\n\n")
            quote_open = False

    for i, (p, body, is_title) in enumerate(items):
        if p.kind == "blockquote":
            if not quote_open:
                out.append("\\begin{quote}\n")
                quote_open = True
            out.append(body + "\n\n")
            continue
        close_quote()
        # \nopagebreak only helps when something follows in this section.
        heading = not is_title and heading_like(p)
        glue = "\\nopagebreak" if heading and i + 1 < len(items) else ""
        if p.kind == "center":
            if is_title:
                body = "{\\large\\bfseries " + body + "}"
            if heading:
                # Not a center environment: its surrounding list glue would
                # reopen a legal page-break point after the \nopagebreak.
                out.append("\\medskip{\\centering " + body + "\\par}"
                           + glue + "\\medskip\n\n")
            else:
                out.append("\\begin{center}\n" + body + "\n\\end{center}\n\n")
        elif p.kind == "heading":
            out.append("\\medskip\\noindent\\textbf{" + body + "}\\par"
                       + glue + "\n\n")
        else:
            out.append(body + "\n\n")
    close_quote()
    return "".join(out)


def latex_footnote_body(paras: list[ExpPara]) -> str:
    """A footnote's paragraphs as the argument of \\footnote (page markers
    inside a note stay visible but don't feed the running head)."""
    chunks: list[str] = []
    for p in paras:
        if p.kind == "fnhead":
            continue
        body = "".join(
            latex_run(r, None, None, marks=False) for r in p.runs
        ).strip()
        if body:
            chunks.append(body)
    return "\\par ".join(chunks)


# Two columns, justified (LaTeX's default), first-line paragraph indents,
# widow/orphan control — the layout of a printed reporter.  The narrower
# margins and the wider stretch keep the columns from going loose: a line
# there holds about half the words of a single column's.  The face is
# Century Schoolbook (the Supreme Court's own), falling back to Palatino,
# then Times, then Computer Modern, whichever the local TeX carries.
LATEX_PREAMBLE = r"""\documentclass[11pt,twocolumn]{article}
\usepackage{iftex}
\ifPDFTeX
  \usepackage[T1]{fontenc}
  \usepackage[utf8]{inputenc}
  \usepackage{textcomp}
  \IfFileExists{tgschola.sty}{\usepackage{tgschola}}{%
    \IfFileExists{tgpagella.sty}{\usepackage{tgpagella}}{%
      \IfFileExists{mathptmx.sty}{\usepackage{mathptmx}}{}}}
\else
  \usepackage{fontspec}
  \IfFontExistsTF{TeX Gyre Schola}{\setmainfont{TeX Gyre Schola}}{%
    \IfFontExistsTF{TeX Gyre Pagella}{\setmainfont{TeX Gyre Pagella}}{}}
\fi
\IfFileExists{microtype.sty}{\usepackage{microtype}}{}
\usepackage{graphicx}
\IfFileExists{ulem.sty}{\usepackage[normalem]{ulem}%
  \newcommand{\opuline}[1]{\uline{#1}}}{%
  \newcommand{\opuline}[1]{\underline{#1}}}
\usepackage[letterpaper,margin=0.8in,headheight=15pt,footskip=0.55in]{geometry}
\setlength{\columnsep}{0.3in}
\usepackage{fancyhdr}
\setlength{\parindent}{1.4em}
\setlength{\parskip}{0pt plus 1pt}
\setlength{\emergencystretch}{3em}
\clubpenalty=10000 \widowpenalty=10000
\raggedbottom
\setlength{\footnotesep}{0.85\baselineskip}
\addtolength{\skip\footins}{0.4\baselineskip}
% Star pagination: an inline reporter page marker that also feeds the
% running head's page range through TeX's mark mechanism.  Marks store
% {last reporter page visible}{first reporter page visible}.  A marker
% such as *23 marks the break from reporter page 22 to 23, so a sheet that
% contains actual text before that marker reports 22--23.  If the marker is
% the first actual text on the sheet, the sheet begins on 23.
\newcount\opfirstreporterpage
\opfirstreporterpage=1
\newcommand{\opfirstvisiblepage}[1]{%
  \ifnum#1>\opfirstreporterpage
    \number\numexpr#1-1\relax
  \else
    #1%
  \fi}
\newcommand{\starpage}[3]{%
  \ifnum#3>0
    \markboth{#1}{\opfirstvisiblepage{#1}}%
  \else
    \ifdim\pagetotal>0pt
      \markboth{#1}{\opfirstvisiblepage{#1}}%
    \else
      \markboth{#1}{#1}%
    \fi
  \fi
  {\bfseries\footnotesize #2}}
\newcommand{\starpagetext}[1]{{\bfseries\footnotesize #1}}
% A footnote carrying the reporter's own number (or symbol).
\newcommand{\opfootnote}[2]{\begingroup
  \renewcommand{\thefootnote}{#1}\footnote{#2}\endgroup}
% Reporter pages visible on the current sheet: first mark--last mark.
\makeatletter
\newcommand{\reporterrange}{%
  \begingroup
  \edef\rr@first{\rightmark}\edef\rr@last{\leftmark}%
  \ifx\rr@first\rr@last \rr@first\else\rr@first--\rr@last\fi
  \endgroup}
\makeatother
\newcommand{\opinionhead}{}
\newcommand{\reporterhead}{}
\newlength{\opheadavail}
% The header line is assembled by hand so the case line on the left can
% never collide with the reporter page range on the right: both are
% measured, and when the case line would intrude on the range (kept at
% its natural width) it is scaled down just enough to fit beside it.
\newcommand{\opheadline}{%
  \sbox0{\small\opinionhead}%
  \sbox1{\small\reporterhead}%
  \setlength{\opheadavail}{\headwidth}%
  \ifdim\wd1>0pt
    \addtolength{\opheadavail}{-\wd1}%
    \addtolength{\opheadavail}{-1.5em}%
  \fi
  \ifdim\wd0>\opheadavail
    \resizebox{\opheadavail}{!}{\usebox0}%
  \else
    \usebox0%
  \fi
  \hfill\usebox1}
\pagestyle{fancy}
\fancyhf{}
\fancyhead[L]{\opheadline}
\fancyfoot[C]{\small\thepage}
\renewcommand{\headrulewidth}{0.4pt}
\fancypagestyle{plain}{\fancyhf{}\fancyfoot[C]{\small\thepage}%
  \renewcommand{\headrulewidth}{0pt}}
"""


LATEX_ENGINE_NAMES = ("pdflatex", "xelatex", "lualatex", "tectonic")


def is_executable_file(path: str) -> bool:
    return bool(path and os.path.isfile(path) and os.access(path, os.X_OK))


def tinytex_folder() -> Path:
    """Where TinyTeX goes, there or not: the folder its own installer uses.
    On Windows some of LaTeX fails in a folder with a space or an accented
    letter in its name, as one named for the user may have."""
    if sys.platform == "win32":
        roaming = os.environ.get("APPDATA", "")
        if not re.fullmatch(r"[!-~]+", roaming):
            roaming = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
        return Path(roaming) / "TinyTeX"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "TinyTeX"
    return Path.home() / ".TinyTeX"


def _program_folders(folder: Path) -> list[str]:
    """Where a TeX Live in *folder* has its programs: bin/windows, or
    bin/universal-darwin."""
    try:
        return [str(path) for path in sorted(folder.glob("bin/*"))
                if path.is_dir()]
    except OSError:
        return []


def latex_engine_in(folder: Path) -> Optional[tuple[str, str]]:
    """The engine of the TeX Live in *folder*, as (name, executable path)."""
    where = os.pathsep.join(_program_folders(folder))
    for name in LATEX_ENGINE_NAMES if where else ():
        exe = shutil.which(name, path=where)
        if exe:
            return name, exe
    return None


def windows_latex_search_paths() -> list[str]:
    """Where LaTeX is put on Windows.  A program already running when it was
    installed does not have it on its PATH."""
    paths = []
    for base, below in (("LOCALAPPDATA", "Programs"), ("PROGRAMFILES", "")):
        if os.environ.get(base):
            paths.append(str(Path(os.environ[base]) / below / "MiKTeX"
                             / "miktex" / "bin" / "x64"))
    drive = os.environ.get("SYSTEMDRIVE", "C:") + os.sep
    for year in sorted(Path(drive, "texlive").glob("20*"), reverse=True):
        paths += _program_folders(year)
    return paths


def latex_search_paths() -> list[str]:
    """Where to look for LaTeX besides the PATH."""
    paths = (windows_latex_search_paths() if sys.platform == "win32"
             else mac_latex_search_paths())
    return paths + _program_folders(tinytex_folder())


def mac_latex_search_paths() -> list[str]:
    """Common TeX/MiKTeX locations missed by GUI-launched macOS apps."""
    if sys.platform != "darwin":
        return []
    home = str(Path.home())
    paths = [
        "/Library/TeX/texbin",
        "/usr/local/bin",
        "/opt/homebrew/bin",
        "/usr/texbin",
        os.path.join(home, "bin"),
        os.path.join(home, ".local", "bin"),
        "/Applications/MiKTeX Console.app/Contents/bin",
        "/Applications/MiKTeX Console.app/Contents/MacOS",
        os.path.join(home, "Applications", "MiKTeX Console.app",
                     "Contents", "bin"),
        os.path.join(home, "Applications", "MiKTeX Console.app",
                     "Contents", "MacOS"),
    ]
    for parent in (
        Path(home) / "Library" / "Application Support" / "MiKTeX"
        / "texmfs" / "install" / "miktex" / "bin",
        Path("/Library/Application Support/MiKTeX/texmfs/install/miktex/bin"),
    ):
        try:
            paths.extend(str(p) for p in parent.glob("*-darwin") if p.is_dir())
        except OSError:
            pass
    return paths


def which_from_login_shell(name: str) -> Optional[str]:
    """Find TeX binaries from the user's login shell on macOS."""
    if sys.platform != "darwin":
        return None
    shells = [
        os.environ.get("SHELL", ""),
        "/bin/zsh",
        "/bin/bash",
    ]
    seen: set[str] = set()
    for shell in shells:
        if not shell or shell in seen or not os.path.exists(shell):
            continue
        seen.add(shell)
        try:
            proc = subprocess.run(
                [shell, "-lc", f"command -v {name}"],
                capture_output=True, text=True, errors="replace", timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        for line in (proc.stdout or "").splitlines():
            path = line.strip()
            if os.path.isabs(path) and is_executable_file(path):
                return path
    return None


def find_latex_engine() -> Optional[tuple[str, str]]:
    """The first available LaTeX→PDF engine, as (name, executable path)."""
    extra_path = os.pathsep.join(latex_search_paths())
    for name in LATEX_ENGINE_NAMES:
        exe = shutil.which(name)
        if exe:
            return name, exe
        if extra_path:
            exe = shutil.which(name, path=extra_path)
            if exe:
                return name, exe
        exe = which_from_login_shell(name)
        if exe:
            return name, exe
    return None


def compile_latex(
    tex: str, engine: tuple[str, str], out_pdf: str
) -> tuple[bool, str]:
    """Typeset *tex* with *engine* in a scratch directory and copy the PDF
    to *out_pdf*.  Returns (ok, log tail when not ok)."""
    name, exe = engine
    with tempfile.TemporaryDirectory(prefix="opinion_tex_") as td:
        src = os.path.join(td, "opinion.tex")
        with open(src, "w", encoding="utf-8") as f:
            f.write(tex)
        if name == "tectonic":
            cmd = [exe, "--outdir", td, src]
        else:
            # nonstopmode without -halt-on-error: a stray glyph the font
            # lacks shouldn't sink the whole export.
            cmd = [exe, "-interaction=nonstopmode", "opinion.tex"]
        try:
            proc = subprocess.run(
                cmd, cwd=td, capture_output=True, text=True,
                errors="replace", timeout=300, stdin=subprocess.DEVNULL,
                # No console window from a program that has none of its own.
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return False, str(exc)
        pdf = os.path.join(td, "opinion.pdf")
        if os.path.exists(pdf):
            try:
                shutil.copyfile(pdf, out_pdf)
            except OSError as exc:
                return False, str(exc)
            return True, ""
        log = ""
        log_path = os.path.join(td, "opinion.log")
        if os.path.exists(log_path):
            try:
                with open(log_path, encoding="utf-8", errors="replace") as f:
                    log = f.read()
            except OSError:
                pass
        if not log:
            log = (proc.stdout or "") + (proc.stderr or "")
        lines = [ln for ln in log.splitlines() if ln.strip()]
        return False, "\n".join(lines[-15:])
