# GetCases as a Mac app

```bash
mac/build.sh
```

makes `~/Library/Caches/GetCases-mac/dist/GetCases.app` and says how to show it
in Finder; drag it to **Applications**. The first build downloads its packages,
to the same folder. It needs Python from
[python.org](https://www.python.org/downloads/macos/) and Apple's command line
tools (`xcode-select --install`).

It is not made in `dist` because this folder may be in iCloud Drive (as
Documents often is), which would upload it all. iCloud also moves files that
have not been used lately off the Mac; the script fetches those back first.
Without that, a build stops for minutes at each one.

Nothing outside this folder is changed. `GetCases-mac.spec` goes through the
`GetCases.spec` above it, starting the program at `mac_app.py` instead.

**The app carries the opinions saved in `data/opinions.jsonl`**, as every build
does: whoever is given it has them. It copies them to
`~/Library/Application Support/GetCases` the first time and keeps its own from
then on. Settings and bookmarks are shared with GetCases run from its source.

Signed with GetCases' key, which `mac/build.sh` does where the Mac has it, it is
what a GetCases already out takes for its next version: see [The key it is
signed with](../BUILDING.md#the-key-it-is-signed-with).

## Starting it

It starts in the background with no window (but for Set Up GetCases, until that
is done with). **Ctrl+Space** opens the search; clicking its icon in the Dock
opens the main window; **Cmd+Q** quits. To have it always there, add it under
**System Settings → General → Login Items**.

## Ctrl+Space

It needs **no permission**: not Accessibility, not Input Monitoring. Any old
GetCases listed there can be removed.

The builds before this used pynput, which watches the whole keyboard. macOS
allows that by the app's signature, and an app without a certificate is signed
with a hash of that one build. After the next build the switch still shows as
on, but it is for the build before; pynput starts as usual and hears nothing.
`mac_hotkey.py` has macOS itself listen for the one shortcut instead.

If Ctrl+Space still does nothing, something else has it. Look in **System
Settings → Keyboard → Keyboard Shortcuts → Input Sources** for *Select the
previous input source*, which is Ctrl+Space on a Mac with several keyboard
layouts, and turn it off; or choose other keys in GetCases under **Settings →
Spotlight Shortcut…**. They work at once.

## Spotlight by itself

Ctrl+Space brings up the search and nothing else: GetCases' other windows stay
where they are. Tk would bring them all to the front with it, so
`mac_panel.py`, in the folder above, changes how Tk does this as the app
starts. Written on Windows from Tk's source, it has **not yet been tried on a
Mac**. If a line beginning `[spotlight] the app will come up with it` is
printed (start `GetCases.app/Contents/MacOS/GetCases` in Terminal to see it),
this Tk could not be changed, and says why.

## Tests

```bash
~/Library/Caches/GetCases-mac/venv/bin/python -m unittest discover -s mac
```
