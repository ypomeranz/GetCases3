# Building GetCases for other people

This makes one program that someone can download and open with nothing else
installed. Build on the kind of computer it is for: Windows makes the Windows
program, and a Mac makes the Mac one. GitHub has both and can do it for you: see
[Publishing it](#publishing-it).

Both use the same recipe, [GetCases.spec](GetCases.spec). It puts Python, every
package, the indexes, the saved opinions (`data/opinions.jsonl`) and the browser
extension inside. **Whatever opinions your copy has saved go to everyone who
downloads it.** If a package is missing, the build stops and names it.

- [Windows](#windows)
- [Mac](#mac)
- [Publishing it](#publishing-it)
- [How it works, for whoever changes it](#how-it-works-for-whoever-changes-it)

## Windows

Tested on Windows 11 with Python 3.14 and PyInstaller 6.22.

1. Open PowerShell in the GetCases folder.
2. Once, install what it needs:

   ```powershell
   python -m pip install -r requirements.txt pyinstaller
   ```

3. Build:

   ```powershell
   python -m PyInstaller --noconfirm GetCases.spec
   ```

It takes three to five minutes and makes `dist\GetCases.exe`, about 270 MB. It
replaces the one from the last build, and leaves a `data` or `US Reports` folder
in `dist` alone.

The program is not signed, so Windows shows **Windows protected your PC** to
anyone who downloads it: they click **More info**, then **Run anyway**. Avoiding
that takes a code-signing certificate from a certificate authority. It is for the
first GetCases only: **Settings → Check for Updates…** downloads each later one,
checks it against the SHA-256 GitHub gives for it and has it take this one's
place, which Windows does not ask about (`windows_update.py`).

## Mac

**Not yet tried on a Mac.** The steps follow PyInstaller's documentation; note
anything that goes differently here.

1. Install Python from [python.org](https://www.python.org/downloads/macos/). It
   comes with the Tk that GetCases needs. (Homebrew's Python needs
   `brew install python-tk` too.)
2. Open Terminal and get GetCases:

   ```bash
   git clone https://github.com/ypomeranz/GetCases3.git
   cd GetCases3
   ```

   If macOS offers to install the command line developer tools, accept: Git is
   one of them, and so is the `codesign` that PyInstaller uses.
3. Make a place for its packages and install them:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt pyinstaller
   ```

   In a new Terminal window, run the `source` line again before building.
4. Check that GetCases runs from its source. Its setup window should open; close
   it, and press Ctrl+C in Terminal to quit:

   ```bash
   python courtlistener_gui.py
   ```

5. Build:

   ```bash
   python -m PyInstaller --noconfirm GetCases.spec
   ```

   That makes `dist/GetCases.app`. (`dist/GetCases`, beside it, is a step on the
   way and can be deleted.)
6. Open it from Finder. To see what it prints if it does not start:

   ```bash
   dist/GetCases.app/Contents/MacOS/GetCases
   ```

7. Pack it to share. Use this and not Finder's own Compress or `zip`, which can
   spoil the links and signature inside an app:

   ```bash
   ditto -c -k --keepParent dist/GetCases.app GetCases-mac-$(uname -m).zip
   ```

### Which Macs it runs on

The app is for the processor of the Mac that built it: `arm64` is Apple silicon
(M1 and later), `x86_64` is Intel. For both, build once on each and publish both
files; the name above says which is which.

### What the person who downloads it does

1. Open the zip, and drag **GetCases** to **Applications**.
2. Open it. macOS says that it can't check the app, because it isn't signed by a
   registered Apple developer. Open **System Settings → Privacy & Security**,
   scroll down, click **Open Anyway**, and open it again.
3. For **Ctrl+Space** from any program, allow GetCases under **System Settings →
   Privacy & Security → Accessibility** and **Input Monitoring**, then quit and
   reopen it. A new build may have to be allowed again.

Step 2 is for the first GetCases only: **Settings → Check for Updates…**
downloads each later one and puts it in this one's place, which macOS does not
ask about. That takes a GetCases in **Applications**, or another folder its
reader can write to, and new versions signed with the same key (next). Where it
can't, it opens the page to download the new one, and step 2 comes again.

To avoid step 2 for new readers too, join the Apple Developer Program (paid each
year), then sign the app with a Developer ID certificate and have Apple notarize
it.

### The key it is signed with

A GetCases installs a new version by itself only if that is signed with
GetCases' own key, wherever it was built. The key is one file of text,
`MAC_SIGNING_KEY.txt`:

- **On GitHub:** *Settings ▸ Secrets and variables ▸ Actions ▸ New repository
  secret*, named `MAC_SIGNING_KEY`, its value all the text in the file.
- **On a Mac that builds it:** with the file in Downloads, in Terminal:

  ```bash
  mkdir -p ~/.getcases && mv ~/Downloads/MAC_SIGNING_KEY.txt ~/.getcases/
  ```

`mac/build.sh` then says *Signed with GetCases' key*. Without the key a build
still works, but copies already out won't install it by themselves.

Keep a copy where only you can get at it, and never in this repository, which is
public: whoever has it, and can publish a release here, can put a program on
your readers' Macs. If it is lost, make another (`mac/make_key.sh`) and put the
number that prints in `mac_update.py`, as `CERTIFICATE`; everyone then downloads
the next version by hand, once.

### What to check on the first Mac build

- Set Up GetCases opens, and notices a token that is copied.
- A case opens as text and as a scan.
- Google Scholar works in the background (it uses the browser inside PySide6).
- The extension's folder is in `~/Library/Application Support/GetCases`, and
  Chrome or Edge loads it from there. Finder hides `Library`: in the folder
  dialog, press **Cmd+Shift+G** and paste the address.
- Saved opinions are still there after quitting and reopening.
- On a Mac without LaTeX, **Install LaTeX** in the setup's fourth step works, and
  an opinion's text then prints as a typeset PDF.

## Publishing it

### By a tag

Push a tag of `v` and today's date in UTC, without extra zeros:

```bash
git tag v2026.12.24
git push origin v2026.12.24
```

Or, on GitHub, **Releases → Draft a new release**, give it that tag and publish
it with no files: they are added when they are built, in about a quarter of an
hour.

GitHub builds the Windows program, both Mac ones and the Android app, opens each
of the computers' to see that it starts, and publishes them together as that
release (`.github/workflows/build.yml`). If anything fails, nothing is published; the
**Actions** page says what. Tag at most one release a day: packaged programs
compare the tag with the date they were built.

A push that changes how they are built tries the build without publishing it. The
programs, and a picture of each just after it started, are under that run's
**Artifacts**.

Mac programs built without the `MAC_SIGNING_KEY` secret are published all the
same, with a warning on the run's page (see [The key it is signed
with](#the-key-it-is-signed-with)). The Android app is not: without the
`ANDROID_KEYSTORE` secret nothing is published, for phones could not install it
over the last (see [One key for every
build](android/README.md#one-key-for-every-build)).

### By hand

1. On GitHub, open the project and choose **Releases → Draft a new release**.
2. Give it the tag `v` and the build's date, without extra zeros: `v2026.12.24`,
   `v2027.1.5`. Packaged programs compare this with their own date.
3. Drag in `dist\GetCases.exe`, the Mac zip or zips, and the Android app, renamed
   `GetCases.apk`, or those of them you have. Keep the endings:
   Windows programs look for an `.exe`, Mac ones for a `.zip` or `.dmg`. Keep the
   whole names too: a program installs by itself only `GetCases.exe`, or the zip
   named for its Mac's kind of processor.
4. Publish.

The README's download link then works, and **Settings → Check for Updates…** in
packaged programs offers the new one. Put every file on the *same* release: only
the latest is looked at. Copies run from source update from `main` instead.

## How it works, for whoever changes it

- **A new package** goes in `requirements.txt`, in `dependencies.py` and in
  `NEEDED` in `GetCases.spec`. A new index named `*.tsv.gz` is taken in by
  itself; any other new file goes in `datas`. `test_app_parts.py` checks these.
- **Left out on purpose:** Qt's QML, translations and debug files, the Qt
  libraries only those use, and Selenium's helpers for other systems. That cut
  the unpacked size from 709 to 493 MB. If the background browser stops working
  after a PySide6 update, look first at `unused` and `wanted_libraries`.
- **Not packed with UPX:** packed Qt libraries don't load, and packed programs
  set off antivirus warnings.
- **On Windows the one file unpacks itself at every start**, about 15 seconds.
  Inside it is a second program, `GetCases-installed.exe`. **Set Up GetCases**
  installs that beside files already unpacked, and it opens in about 5 seconds
  (`installation.py`). A Mac app is never packed, so there is nothing to install.
- **Where a packaged GetCases keeps things** (`app_files.py`): saved opinions, U.S.
  Reports volumes and the extension go in `%LOCALAPPDATA%\GetCases` or
  `~/Library/Application Support/GetCases`; settings and bookmarks go in
  `.config/courtlistener` in the home folder.
- **LaTeX is not in the build.** Readers who want it get it from
  `latex_install.py`, which names one release of TinyTeX with its size and
  SHA-256. An old release goes on working. To move to a newer one, change all of
  those, from
  [its releases](https://github.com/rstudio/tinytex-releases/releases), and try
  the install on both systems.
- **To try a build as a new user** without touching your own settings, on
  Windows, point these at an empty folder for one PowerShell window:

  ```powershell
  $new = "$env:TEMP\newuser"; New-Item -ItemType Directory -Force "$new\Local\Temp", "$new\Roaming" | Out-Null
  $env:USERPROFILE = $new; $env:LOCALAPPDATA = "$new\Local"; $env:APPDATA = "$new\Roaming"; $env:TEMP = "$new\Local\Temp"
  .\dist\GetCases.exe
  ```

  The desktop and Start menu are still your own, so **Finish** in the setup would
  put its shortcuts there.
- **To build without replacing `dist`,** add `--distpath` and `--workpath` with
  folders of your choice.
