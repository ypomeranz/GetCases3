"""Files are made without holding up the windows: on a thread of their own,
and giving way to the windows whenever they draw a page."""

import gc
import inspect
import threading
import time
import tkinter as tk
import unittest
from unittest import mock

import brief_windows
import cited_scan
import output_jobs
import pdf_window
import print_dialog
import scan_view
import slip_opinion_window
from pdfium_lock import PdfiumLock


class _TkCase(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest("no display") from exc
        self.root.withdraw()
        self.addCleanup(self._let_go)

    def _let_go(self):
        # Here, and not whenever a later test's worker happens to: Tcl ends
        # the program when another thread lets go of an interpreter.
        self.root.destroy()
        self.root = None
        gc.collect()

    def wait(self, until):
        # A worker can only reach a window whose main loop is running.
        ends = time.monotonic() + 10

        def look():
            if until() or time.monotonic() > ends:
                self.root.quit()
            else:
                self.root.after(5, look)

        look()
        self.root.mainloop()
        self.assertTrue(until(), "it never came")


class StartTests(_TkCase):
    def test_the_work_is_elsewhere_and_the_answer_comes_here(self):
        threads, said = [], []

        def work():
            threads.append(threading.current_thread())
            return "a file"

        output_jobs.start(
            self.root, work,
            lambda answer: said.append((answer, threading.current_thread())),
            self.fail)
        self.wait(lambda: said)
        here = threading.current_thread()
        self.assertEqual(said, [("a file", here)])
        self.assertIsNot(threads[0], here)
        # The program waits for it before it ends.
        self.assertFalse(threads[0].daemon)

    def test_the_windows_go_on_meanwhile(self):
        release, done = threading.Event(), []
        output_jobs.start(self.root, lambda: release.wait(10), done.append,
                          self.fail)
        beats = []
        self.root.after(10, lambda: beats.append(1))
        self.wait(lambda: beats)
        self.assertEqual(done, [])
        release.set()
        self.wait(lambda: done)

    def test_what_goes_wrong_is_told_here_too(self):
        failed = []
        output_jobs.start(self.root, lambda: 1 / 0, self.fail, failed.append)
        self.wait(lambda: failed)
        self.assertIsInstance(failed[0], ZeroDivisionError)

    def test_the_window_it_was_asked_in_may_close(self):
        window, done = tk.Toplevel(self.root), []
        window.withdraw()
        release = threading.Event()
        output_jobs.start(window, lambda: release.wait(10), done.append,
                          self.fail)
        window.destroy()
        release.set()
        self.wait(lambda: done)
        self.assertIs(output_jobs.still_open(window), self.root)


class SavePdfTests(_TkCase):
    def save(self, path, write):
        said = []
        with mock.patch.object(output_jobs.filedialog, "asksaveasfilename",
                               return_value=path), \
                mock.patch.object(output_jobs.messagebox,
                                  "showerror") as error:
            output_jobs.save_pdf(self.root, "Roe", write, said.append)
            if path:
                self.wait(lambda: len(said) > 1)
        return said, error

    def test_saved(self):
        written = []
        said, error = self.save("out.pdf", written.append)
        self.assertEqual(written, ["out.pdf"])
        self.assertEqual(said, ["Saving the PDF…", "Saved PDF to out.pdf"])
        error.assert_not_called()

    def test_not_saved(self):
        said, error = self.save("out.pdf", mock.Mock(
            side_effect=OSError("disk full")))
        self.assertEqual(said[-1], "The PDF could not be saved.")
        self.assertEqual(error.call_args.args, ("Download PDF", "disk full"))

    def test_thought_better_of(self):
        write = mock.Mock()
        self.assertEqual(self.save("", write)[0], [])
        write.assert_not_called()

    def test_every_window_with_a_pdf_saves_this_way(self):
        for method in (scan_view.ScanView.save, cited_scan.CitedScan.save,
                       pdf_window.PdfWindow._download,
                       slip_opinion_window.SlipOpinionWindow._download,
                       brief_windows):
            self.assertIn("output_jobs.save_pdf(", inspect.getsource(method))


class PrintTests(_TkCase):
    def test_the_pages_are_made_and_then_printed(self):
        said, printed = [], []
        with mock.patch.object(print_dialog, "named_temp_pdf_path",
                               return_value=__file__ + ".tmp"), \
                mock.patch.object(print_dialog, "open", create=True), \
                mock.patch.object(
                    print_dialog, "print_pdf_file",
                    lambda parent, path, say: printed.append(
                        (path, threading.current_thread()))):
            wrote = []
            print_dialog.print_pdf(
                self.root, "Roe",
                lambda path: wrote.append(threading.current_thread()),
                said.append)
            self.wait(lambda: printed)
        here = threading.current_thread()
        self.assertEqual(printed, [(__file__ + ".tmp", here)])
        self.assertIsNot(wrote[0], here)
        self.assertEqual(said, ["Preparing the pages to print…"])


class LockTests(unittest.TestCase):
    """The windows are drawn by the main thread, which goes first."""

    def setUp(self):
        self.lock = PdfiumLock()
        self.threads = []
        self.addCleanup(lambda: [t.join(10) for t in self.threads])

    def worker(self, work):
        thread = threading.Thread(target=work, daemon=True)
        self.threads.append(thread)
        thread.start()

    def test_one_at_a_time(self):
        inside, most = [], []

        def work():
            for _ in range(50):
                with self.lock:
                    inside.append(1)
                    most.append(len(inside))
                    inside.pop()

        for _ in range(4):
            self.worker(work)
        for _ in range(50):
            with self.lock:
                most.append(len(inside) + 1)
        for thread in self.threads:
            thread.join(10)
        self.assertEqual(set(most), {1})

    def test_a_thread_that_has_it_can_take_it_again(self):
        with self.lock, self.lock:
            pass
        taken = threading.Event()

        def work():
            with self.lock:
                taken.set()

        self.worker(work)
        self.assertTrue(taken.wait(10))

    def test_a_long_job_gives_way_between_pages(self):
        started, stop, pages = threading.Event(), threading.Event(), []

        def work():
            with self.lock:
                started.set()
                while not stop.is_set():
                    time.sleep(.002)
                    pages.append(1)
                    self.lock.give_way()

        self.worker(work)
        self.assertTrue(started.wait(10))
        with self.lock:         # though the job never ends by itself
            so_far = len(pages)
            time.sleep(.05)
            self.assertEqual(len(pages), so_far)
        stop.set()

    def test_it_does_not_in_the_middle_of_a_page(self):
        started, stop, held = threading.Event(), threading.Event(), []

        def work():
            with self.lock:
                with self.lock:
                    started.set()
                    for _ in range(20):
                        held.append(1)
                        self.lock.give_way()
                        time.sleep(.002)

        self.worker(work)
        self.assertTrue(started.wait(10))
        with self.lock:
            self.assertEqual(len(held), 20)
        stop.set()


if __name__ == "__main__":
    unittest.main()
