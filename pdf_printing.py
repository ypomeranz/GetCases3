"""Writing the file a PDF is saved or printed as, and sending it to a printer.

There is no one way to raise the operating system's own print dialog for a
file.  macOS has one and will show it on request; Windows' shell "print" verb
goes straight to the default printer with no chooser; Linux has no external
hook into a print dialog at all.  So the printer is chosen where the OS lets
us — Preview's real dialog on a Mac — and elsewhere the printers are listed
here for the app's own small dialog to offer, along with a way into the
printer's *own* settings, where duplex, paper and quality live.  If none of
that works the document opens in the system viewer, which always leaves the
reader a way to print.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser

from pdfium_lock import PDFIUM_LOCK

try:
    import winreg
except ImportError:          # not Windows
    winreg = None


def write_output_pdf(path: str, data: bytes, shown, *,
                     whiten: bool = False, header: str = "",
                     clean_borders: bool = False,
                     black_and_white: bool = False) -> bool:
    """Write the document cropped to its content the way the viewer shows it.

    Two ways of doing that, and the first is much the better one.  Tightening
    the page boxes crops *losslessly*: the pages keep their own resolution and,
    crucially, their text — a scan's OCR layer included.  That matters beyond
    being able to search the file afterwards: handed a PDF with no text in it
    at all, a reader is entitled to conclude there is text to be recovered, and
    older Acrobat duly runs its own OCR over the pages and then prints the
    "suspect word" highlighting it produces, all over the opinion.

    The second way re-renders the pages as images, which is needed only when
    the pixels themselves must change: erasing a redacted case.law scan's black
    bars and re-lettering the running head they took the citation from.

    Both saving and printing come through here, so the file that comes off Save
    is the file that would come off the printer.  *shown* is what the viewer
    shows (see pdf_output.ShownPages); *data*, the document as it was fetched,
    is written when there is no viewer, or when both routes fail, and that is
    answered False.  A long scan takes half a minute: not for the Tk thread
    (see output_jobs).

    ``clean_borders``: a scan's black border painted out (see
    :func:`pdf_pages.scan_border_mask`) — every scan but the U.S. Reports',
    which are clean.  ``black_and_white``: its paper made white and its print
    black (see :func:`pdf_pages.ink_on_white`)."""
    if shown is not None:
        try:
            shown.export_cropped_pdf(path, whiten_redactions=whiten,
                                     header_cite=header,
                                     clean_borders=clean_borders,
                                     black_and_white=black_and_white)
            return True
        except Exception as exc:
            print(f"[pdf] the lossless crop failed ({exc}); rendering instead")
    try:
        if shown is not None:
            shown.export_pdf(path, whiten_redactions=whiten,
                             header_cite=header, clean_borders=clean_borders,
                             black_and_white=black_and_white)
            return True
    except Exception as exc:
        print(f"[pdf] rendering the page for output failed: {exc}")
    with open(path, "wb") as fh:
        fh.write(data)
    return False


PRINT_TIMEOUT = 8      # seconds to wait on a printer-listing command


def run_text(cmd: list[str], timeout: int = PRINT_TIMEOUT) -> str:
    """*cmd*'s standard output, or "" if it cannot be run."""
    try:
        done = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, check=False)
    except Exception as exc:
        print(f"[print] {cmd[0]}: {exc}")
        return ""
    return done.stdout or ""


def first_line(text: str) -> str:
    """The first non-blank line of *text* — a printer name is one line, and a
    command that answers with more than that has told us something else."""
    for line in (text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def system_printers() -> tuple[list[str], str]:
    """(printer names this machine knows about, the default one).

    Best effort: an empty list means we could not find out, and the caller
    falls back to opening the document in the system viewer."""
    names: list[str] = []
    default = ""
    if sys.platform.startswith("win"):
        out = run_text([
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "Get-Printer | Select-Object -ExpandProperty Name",
        ])
        names = [line.strip() for line in out.splitlines() if line.strip()]
        if not names:       # older Windows without the Get-Printer cmdlet
            out = run_text(["wmic", "printer", "get", "name"])
            names = [line.strip() for line in out.splitlines()[1:]
                     if line.strip()]
        default = first_line(run_text([
            "powershell", "-NoProfile", "-NonInteractive", "-Command",
            "(Get-CimInstance Win32_Printer -Filter 'Default=True')"
            ".Name",
        ]))
    else:
        # CUPS: "printer NAME is idle.  enabled since …"
        for line in run_text(["lpstat", "-a"]).splitlines():
            first = line.split()
            if first:
                names.append(first[0])
        if not names:
            for line in run_text(["lpstat", "-p"]).splitlines():
                parts = line.split()
                if len(parts) >= 2 and parts[0] == "printer":
                    names.append(parts[1])
        shown = first_line(run_text(["lpstat", "-d"]))
        match = re.search(r":\s*(\S+)$", shown)
        if match:
            default = match.group(1)
    seen: set[str] = set()
    ordered = [n for n in names if not (n in seen or seen.add(n))]
    if default and default not in ordered:
        ordered.insert(0, default)
    return ordered, (default or (ordered[0] if ordered else ""))


def open_printer_settings(printer: str) -> bool:
    """Open *printer*'s own settings — the dialog carrying duplex, paper size
    and quality, which is the OS's to draw, not ours."""
    if not printer:
        return False
    try:
        if sys.platform.startswith("win"):
            # Printing Preferences for this queue.
            subprocess.Popen(["rundll32", "printui.dll,PrintUIEntry",
                              "/e", "/n", printer])
            return True
        if sys.platform == "darwin":
            subprocess.Popen(["open", "/System/Library/PreferencePanes/"
                                      "PrintAndScan.prefPane"])
            return True
        # Linux: the desktop's printer tool if it is installed, else the CUPS
        # page for this queue, which is the same settings by another door.
        if shutil.which("system-config-printer"):
            subprocess.Popen(["system-config-printer",
                              "--show-printer", printer])
            return True
        from urllib.parse import quote
        return bool(webbrowser.open(
            f"http://localhost:631/printers/{quote(printer)}"))
    except Exception as exc:
        print(f"[print] opening printer settings failed: {exc}")
        return False


def two_sided_supported() -> bool:
    """Whether we can ask for double-sided ourselves.

    Through CUPS we can (``-o sides=…``), and on Windows when GetCases prints
    the pages itself (:func:`windows_print_pdf`), which asks the printer for
    duplex with the rest of its settings.  Elsewhere duplex is set in the
    printer's own settings, which the dialog links to."""
    if sys.platform.startswith("win"):
        return windows_pdf_printing_available()
    return bool(shutil.which("lp"))


#: PDF readers that will print to a named printer from the command line, and
#: how each wants to be asked.  Windows has no general way to do this — the
#: shell's "printto" verb only works if the program that owns PDFs registers
#: it, and the one that owns them by default (Edge) does not — so a reader
#: that does is worth looking for.
WINDOWS_PDF_PRINTERS: tuple = (
    ("SumatraPDF.exe",
     lambda exe, path, printer: [exe, "-print-to", printer, "-silent", path]),
    ("AcroRd32.exe",
     lambda exe, path, printer: [exe, "/n", "/t", path, printer]),
    ("Acrobat.exe",
     lambda exe, path, printer: [exe, "/n", "/t", path, printer]),
    ("FoxitPDFReader.exe",
     lambda exe, path, printer: [exe, "/t", path, printer]),
    ("FoxitReader.exe",
     lambda exe, path, printer: [exe, "/t", path, printer]),
    ("PDFXEdit.exe",
     lambda exe, path, printer: [exe, "/print", f"/printername:{printer}",
                                 path]),
)


def windows_program_path(exe: str) -> str:
    """Where *exe* is installed, from PATH or the registry's App Paths — the
    key a program registers so it can be launched by bare name."""
    found = shutil.which(exe)
    if found:
        return found
    if winreg is None:
        return ""
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(
                root,
                r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\\" + exe,
            ) as key:
                value = winreg.QueryValueEx(key, "")[0]
        except OSError:
            continue
        if value and os.path.exists(value):
            return str(value)
    return ""


class PrintCancelled(Exception):
    """The reader called printing off in a dialog the printer itself put up
    (the Save As of "Microsoft Print to PDF"): nothing to report, and no
    other way to be tried."""


def windows_pdf_printing_available() -> bool:
    """Whether :func:`windows_print_pdf` can run here: Windows, and a pdfium
    that draws on a device context (FPDF_RenderPage is Windows-only)."""
    if not sys.platform.startswith("win"):
        return False
    try:
        import pypdfium2.raw as pdfium_c
        return hasattr(pdfium_c, "FPDF_RenderPage")
    except Exception:
        return False


def windows_print_pdf(path: str, printer: str, two_sided: bool = False,
                      output: str = "") -> bool:
    """Print *path* to the Windows printer named *printer*, the pages drawn
    by pdfium straight on to the printer — any printer, not just the default.

    Windows has no command that prints a PDF to a chosen printer (the shell's
    "printto" works only if the program owning PDFs registers it, and Edge
    does not), but it opens any printer by name for a program to draw on, and
    pdfium — Chrome's PDF engine, which prints the same way — draws a page on
    it (FPDF_RenderPage) at the printer's own resolution, so text stays sharp.
    The printer's own settings are the starting point (paper, quality, what
    "Printer Settings…" set); *two_sided* asks for long-edge duplex on top.
    Each page is fitted to the printable area and centred, a landscape page
    turned to suit a portrait sheet.  *output* names a file for a printer
    that writes one ("Microsoft Print to PDF"), in place of its Save dialog.

    True when the document was handed to the spooler, False when it could
    not be (the caller then tries the other ways); :class:`PrintCancelled`
    when the reader cancelled a dialog the printer put up."""
    if not windows_pdf_printing_available():
        return False
    import ctypes
    from ctypes import wintypes

    import pypdfium2 as pdfium
    import pypdfium2.raw as pdfium_c

    winspool = ctypes.WinDLL("winspool.drv", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

    class _DevModeHead(ctypes.Structure):
        # DEVMODEW as far as dmDuplex: the printer half of its union.
        _fields_ = [
            ("dmDeviceName", wintypes.WCHAR * 32),
            ("dmSpecVersion", wintypes.WORD),
            ("dmDriverVersion", wintypes.WORD),
            ("dmSize", wintypes.WORD),
            ("dmDriverExtra", wintypes.WORD),
            ("dmFields", wintypes.DWORD),
            ("dmOrientation", ctypes.c_short),
            ("dmPaperSize", ctypes.c_short),
            ("dmPaperLength", ctypes.c_short),
            ("dmPaperWidth", ctypes.c_short),
            ("dmScale", ctypes.c_short),
            ("dmCopies", ctypes.c_short),
            ("dmDefaultSource", ctypes.c_short),
            ("dmPrintQuality", ctypes.c_short),
            ("dmColor", ctypes.c_short),
            ("dmDuplex", ctypes.c_short),
        ]

    class _DocInfo(ctypes.Structure):
        _fields_ = [
            ("cbSize", ctypes.c_int),
            ("lpszDocName", wintypes.LPCWSTR),
            ("lpszOutput", wintypes.LPCWSTR),
            ("lpszDatatype", wintypes.LPCWSTR),
            ("fwType", wintypes.DWORD),
        ]

    winspool.OpenPrinterW.argtypes = [wintypes.LPCWSTR,
                                      ctypes.POINTER(wintypes.HANDLE),
                                      ctypes.c_void_p]
    winspool.DocumentPropertiesW.argtypes = [
        wintypes.HWND, wintypes.HANDLE, wintypes.LPCWSTR,
        ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD]
    winspool.DocumentPropertiesW.restype = ctypes.c_long
    winspool.ClosePrinter.argtypes = [wintypes.HANDLE]
    gdi32.CreateDCW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR,
                                wintypes.LPCWSTR, ctypes.c_void_p]
    gdi32.CreateDCW.restype = wintypes.HDC
    gdi32.GetDeviceCaps.argtypes = [wintypes.HDC, ctypes.c_int]
    gdi32.StartDocW.argtypes = [wintypes.HDC, ctypes.POINTER(_DocInfo)]
    for name in ("StartPage", "EndPage", "EndDoc", "AbortDoc", "DeleteDC"):
        getattr(gdi32, name).argtypes = [wintypes.HDC]

    DM_OUT_BUFFER, DM_IN_BUFFER = 2, 8
    DM_DUPLEX, DMDUP_VERTICAL = 0x1000, 2       # long edge, portrait
    HORZRES, VERTRES = 8, 10
    PHYSICALWIDTH, PHYSICALHEIGHT = 110, 111
    PHYSICALOFFSETX, PHYSICALOFFSETY = 112, 113
    ERROR_CANCELLED = 1223

    # The printer's own settings, with duplex asked for on top.
    devmode = None
    handle = wintypes.HANDLE()
    if winspool.OpenPrinterW(printer, ctypes.byref(handle), None):
        try:
            size = winspool.DocumentPropertiesW(None, handle, printer,
                                                None, None, 0)
            if size > 0:
                devmode = ctypes.create_string_buffer(size)
                if winspool.DocumentPropertiesW(
                        None, handle, printer, devmode, None,
                        DM_OUT_BUFFER) < 0:
                    devmode = None
                elif two_sided:
                    head = ctypes.cast(devmode,
                                       ctypes.POINTER(_DevModeHead)).contents
                    head.dmFields |= DM_DUPLEX
                    head.dmDuplex = DMDUP_VERTICAL
                    winspool.DocumentPropertiesW(
                        None, handle, printer, devmode, devmode,
                        DM_IN_BUFFER | DM_OUT_BUFFER)
        finally:
            winspool.ClosePrinter(handle)
    else:
        print(f"[print] Windows has no printer {printer!r}")
        return False

    hdc = gdi32.CreateDCW("WINSPOOL", printer, None, devmode)
    if not hdc:
        print(f"[print] could not open {printer!r} to draw on "
              f"(error {ctypes.get_last_error()})")
        return False
    started = False
    try:
        paper_w = gdi32.GetDeviceCaps(hdc, PHYSICALWIDTH)
        paper_h = gdi32.GetDeviceCaps(hdc, PHYSICALHEIGHT)
        off_x = gdi32.GetDeviceCaps(hdc, PHYSICALOFFSETX)
        off_y = gdi32.GetDeviceCaps(hdc, PHYSICALOFFSETY)
        area_w = gdi32.GetDeviceCaps(hdc, HORZRES)
        area_h = gdi32.GetDeviceCaps(hdc, VERTRES)
        if area_w <= 0 or area_h <= 0:
            return False
        info = _DocInfo(ctypes.sizeof(_DocInfo), os.path.basename(path),
                        output or None, None, 0)
        if gdi32.StartDocW(hdc, ctypes.byref(info)) <= 0:
            if ctypes.get_last_error() == ERROR_CANCELLED:
                raise PrintCancelled()
            print(f"[print] {printer!r} would not start the document "
                  f"(error {ctypes.get_last_error()})")
            return False
        started = True
        with PDFIUM_LOCK:
            doc = pdfium.PdfDocument(path)
            try:
                for i in range(len(doc)):
                    PDFIUM_LOCK.give_way()
                    page = doc[i]
                    try:
                        w_pt, h_pt = page.get_size()
                        # A landscape page on a portrait sheet (or the other
                        # way round) is turned a quarter to fit it.
                        turn = (w_pt > h_pt) != (paper_w > paper_h)
                        if turn:
                            w_pt, h_pt = h_pt, w_pt
                        scale = min(area_w / w_pt, area_h / h_pt)
                        draw_w = int(w_pt * scale)
                        draw_h = int(h_pt * scale)
                        # Centred on the sheet, in the printable area's
                        # coordinates (its origin is the printer's margin).
                        x = max(0, (paper_w - draw_w) // 2 - off_x)
                        y = max(0, (paper_h - draw_h) // 2 - off_y)
                        x = min(x, max(0, area_w - draw_w))
                        y = min(y, max(0, area_h - draw_h))
                        if gdi32.StartPage(hdc) <= 0:
                            raise OSError(f"page {i + 1} would not start")
                        pdfium_c.FPDF_RenderPage(
                            hdc, page.raw, x, y, draw_w, draw_h,
                            1 if turn else 0,
                            pdfium_c.FPDF_ANNOT | pdfium_c.FPDF_PRINTING)
                        if gdi32.EndPage(hdc) <= 0:
                            raise OSError(f"page {i + 1} would not finish")
                    finally:
                        page.close()
            finally:
                doc.close()
        if gdi32.EndDoc(hdc) <= 0:
            started = False
            print(f"[print] {printer!r} would not finish the document")
            return False
        started = False
        print(f"[print] printed {os.path.basename(path)} to {printer!r}")
        return True
    except PrintCancelled:
        raise
    except Exception as exc:
        print(f"[print] drawing on {printer!r} failed: {exc}")
        return False
    finally:
        if started:
            gdi32.AbortDoc(hdc)
        gdi32.DeleteDC(hdc)


def windows_print_via_reader(path: str, printer: str) -> bool:
    """Print through a PDF reader that takes a printer on its command line."""
    for exe, build in WINDOWS_PDF_PRINTERS:
        program = windows_program_path(exe)
        if not program:
            continue
        try:
            subprocess.Popen(build(program, path, printer))
            print(f"[print] printed through {exe}")
            return True
        except Exception as exc:
            print(f"[print] {exe} would not print: {exc}")
    return False


def send_pdf_to_printer(path: str, printer: str,
                        two_sided: bool = False) -> bool:
    """Hand *path* to *printer*.  False when it could not be done.

    Unix hands it to CUPS, which takes both the queue and the options.
    Windows has no equivalent, so GetCases prints the pages itself — pdfium
    drawing them on the printer chosen, double-sided if asked (see
    :func:`windows_print_pdf`).  Should that fail, three things are tried in
    turn: the shell's "printto" verb, which works when the program owning
    PDFs registers it; a PDF reader that prints to a named printer from the
    command line; and finally the plain "print" verb, which prints to the
    *default* printer and so is only used when that is the printer asked for.
    :class:`PrintCancelled` passes through: the reader called it off."""
    if not sys.platform.startswith("win"):
        try:
            cmd = ["lp", "-d", printer]
            if two_sided:
                cmd += ["-o", "sides=two-sided-long-edge"]
            done = subprocess.run(cmd + [path], capture_output=True, text=True,
                                  timeout=PRINT_TIMEOUT, check=False)
            return done.returncode == 0
        except Exception as exc:
            print(f"[print] sending to {printer!r} failed: {exc}")
            return False
    if windows_print_pdf(path, printer, two_sided):
        return True
    try:
        os.startfile(path, "printto", f'"{printer}"')  # type: ignore[attr-defined]
        return True
    except OSError as exc:
        # 1155 is "no application is associated with this file for this
        # operation" — the PDF handler has no printto verb, not a missing file.
        print(f"[print] the PDF app does not print to a named printer "
              f"({exc}); looking for one that does")
    if windows_print_via_reader(path, printer):
        return True
    # Last resort: the ordinary Print verb, which goes to whatever printer is
    # the default.  Only honest when that is the one that was asked for.
    _names, default = system_printers()
    if default and default.strip().lower() != printer.strip().lower():
        print(f"[print] cannot target {printer!r} from here; "
              f"{default!r} is the default")
        return False
    try:
        os.startfile(path, "print")  # type: ignore[attr-defined]
        return True
    except OSError as exc:
        print(f"[print] the PDF app will not print at all ({exc})")
        return False


def macos_print_dialog(path: str) -> bool:
    """Show the system print dialog for *path* — the real one, which macOS
    will raise on request through Preview."""
    script = (
        'tell application "Preview"\n'
        ' activate\n'
        f' open POSIX file {json.dumps(path)}\n'
        ' print document 1 with print dialog\n'
        'end tell'
    )
    try:
        done = subprocess.run(["osascript", "-e", script],
                              capture_output=True, text=True,
                              timeout=30, check=False)
        return done.returncode == 0
    except Exception as exc:
        print(f"[print] the system print dialog failed: {exc}")
        return False


def open_pdf_externally(path: str) -> bool:
    """Open *path* in whatever the system uses for PDFs."""
    try:
        if sys.platform.startswith("win"):
            os.startfile(path)  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", path])
        else:
            subprocess.Popen(["xdg-open", path])
        return True
    except Exception:
        try:
            return bool(webbrowser.open("file://" + path))
        except Exception as exc:
            print(f"[print] opening the PDF to print: {exc}")
            return False
