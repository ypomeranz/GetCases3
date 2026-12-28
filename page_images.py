"""The page images on screen, and deleting them only on the main thread.

Tcl/Tk may only be touched from the thread running the Tcl interpreter —
the main thread.  The PDF panes honor that (workers hand results to the
main thread via ``after``), but Python's *cyclic* garbage collector runs
finalizers on whichever thread happens to trigger a collection, and
``ImageTk.PhotoImage.__del__`` calls Tcl's ``image delete``.  So a page
image that dies inside a reference cycle (a closed viewer window, say) can
fire a Tcl call from a PDF-scanning worker thread.  That call blocks the
worker — while it holds ``PDFIUM_LOCK`` — until the main loop services it;
if the main thread is itself waiting on ``PDFIUM_LOCK`` to render a page,
the app deadlocks, and the tangle ends in
``Fatal Python error: PyEval_RestoreThread``.

Two rules keep it safe:
  • page images are :func:`make_safe_photo` instances, whose finalizer
    never calls Tcl off the main thread — it just parks the Tcl image name
    in :data:`TK_IMAGE_GRAVEYARD` (a plain list append) for the main
    thread to delete later;
  • the pane frees images deterministically on the main thread (page
    scrolled away, re-render, pane destroyed) via :func:`dispose_photo`,
    so images normally never reach the garbage collector at all.
``main()`` additionally disables automatic GC and collects on a main-thread
timer, which protects every other Tcl-calling finalizer (``Variable``,
``font.Font``, …) the same way.
"""

from __future__ import annotations

import threading


TK_IMAGE_GRAVEYARD: list = []   # [(tkapp, image_name), …] pending `image delete`
SAFE_PHOTO_CLS = None           # built lazily — PIL may not be installed


def flush_tk_image_graveyard() -> None:
    """Delete the Tcl images parked by finalizers that ran off the main
    thread.  Main thread only; cheap when nothing is parked."""
    while TK_IMAGE_GRAVEYARD:
        try:
            tkapp, name = TK_IMAGE_GRAVEYARD.pop()
        except IndexError:
            break
        try:
            tkapp.call("image", "delete", name)
        except Exception:
            pass


def make_safe_photo(img, master=None):
    """An ``ImageTk.PhotoImage`` of ``img`` whose finalizer is safe on any
    thread (see the lifecycle note above)."""
    global SAFE_PHOTO_CLS
    if SAFE_PHOTO_CLS is None:
        from PIL import ImageTk

        class _SafePhotoImage(ImageTk.PhotoImage):
            def __del__(self) -> None:
                if threading.current_thread() is threading.main_thread():
                    super().__del__()
                    return
                # Off the main thread (cyclic GC): no Tcl calls allowed.
                # Park the name for the main thread and disarm the inner
                # tkinter.PhotoImage's own Tcl-calling __del__.
                inner = getattr(self, "_PhotoImage__photo", None)
                name = getattr(inner, "name", None)
                tkapp = getattr(inner, "tk", None)
                if inner is not None:
                    inner.name = None
                if name and tkapp is not None:
                    TK_IMAGE_GRAVEYARD.append((tkapp, name))

        SAFE_PHOTO_CLS = _SafePhotoImage
    return SAFE_PHOTO_CLS(img, **({"master": master} if master else {}))


def dispose_photo(photo) -> None:
    """Free a page PhotoImage now — main thread only — and disarm its
    finalizers, so whenever (and on whatever thread) the garbage collector
    eventually finds the husk there is nothing left to do."""
    if photo is None:
        return
    inner = getattr(photo, "_PhotoImage__photo", None)
    try:
        # PIL's PhotoImage.__del__ starts with `self.__photo.name`; with the
        # attribute gone it returns immediately, calling no Tcl.
        del photo._PhotoImage__photo
    except AttributeError:
        pass
    if inner is None:
        return
    name = getattr(inner, "name", None)
    inner.name = None               # tkinter.Image.__del__ → no-op
    if name:
        try:
            inner.tk.call("image", "delete", name)
        except Exception:
            pass
