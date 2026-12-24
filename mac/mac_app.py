"""GetCases as a Mac app: the same program, started with what a Mac needs.

    python mac/mac_app.py

runs it from its source; GetCases-mac.spec makes an app of it.  Nothing of the
program itself is changed: its hotkey is replaced before it is imported (see
mac_hotkey), it starts with no window, waiting for the keys, and the Dock and
Cmd+Q are answered.
"""

from __future__ import annotations

import sys
from pathlib import Path

if __name__ == "__main__" and getattr(sys, "frozen", False):
    # Started by itself as the background browser: that and nothing else.
    from multiprocessing import freeze_support
    freeze_support()

if not getattr(sys, "frozen", False):
    # The program is in the folder above.
    sys.path.insert(1, str(Path(__file__).resolve().parent.parent))

if __name__ == "__main__" and sys.argv[1:2] == ["--getcases-scan-worker"]:
    # Or as the helper that reads citations (scan_process).
    import scan_process
    scan_process.serve()
    sys.exit(0)


def main() -> None:
    import mac_hotkey
    mac_hotkey.take_over()
    import courtlistener_gui
    from window_front import give_focus_back

    class MacGetCases(courtlistener_gui.CourtListenerGUI):

        def __init__(self, root) -> None:
            super().__init__(root)
            if self.hotkey.live:
                # Wait out of sight, as on Windows, where the scales in the
                # taskbar bring the window back; here the Dock does.  Without
                # the keys, the window is left up to be found.
                root.withdraw()
                self.root_hidden = True
            # Its icon clicked in the Dock with no window showing: closing
            # the window only hides it.
            root.createcommand("::tk::mac::ReopenApplication", self._reopen)
            # Cmd+Q.  Tk's own way out skips what main() closes behind it, the
            # Firefox used for Google Scholar among them.
            root.createcommand("::tk::mac::Quit", root.destroy)

        def greet(self) -> None:
            super().greet()
            # Starting it put it in front.  With nothing to show (Set Up
            # GetCases is, the first time), the keyboard goes back to the
            # program that was.
            give_focus_back(self.root)

        def _reopen(self) -> None:
            if not self._anything_on_screen():
                self.show_main_window()

    courtlistener_gui.CourtListenerGUI = MacGetCases
    courtlistener_gui.main()


if __name__ == "__main__":
    main()
