# GetCases for iPhone

The [Android app](../android/README.md), on an iPhone or iPad: it finds the
same cases, reads them the same way, and is laid out alike. What follows is
only what differs.

- **Copy** — select words as anywhere on the phone. The menu over them has
  *Copy with citation*, which adds the case and the page the words are on (the
  subdivision, for a statute), and *Open citation*.
- **PDFs** are shown by the phone's own viewer, with their margins trimmed.
- **Save or share** opens the phone's own sheet, for a text as a PDF or a Word
  document as for a scan: *Save to Files* is on it, with the apps to send to.
- **Bookmarks** and **History** are taken away by swiping them to the left.
- Text cannot be shared to GetCases from another app, as it can on Android:
  copy it, and paste it in the search line. A shortcut can open
  `getcases://open?q=` followed by a citation.

## Putting it on your iPhone

It needs a Mac with Xcode 26 and Python 3.14 (from python.org), and an iPhone
with iOS 17.4 or later.

1. Once, from the repository's folder, fetch Python for iOS (140 MB):

   ```bash
   python3.14 ios/tools/python_for_ios.py fetch
   ```

2. Open `ios/GetCases.xcodeproj` in Xcode. In **Xcode › Settings › Accounts**,
   add your Apple Account; a free one will do.
3. Select the project at the top of the list on the left, then the target
   *GetCases*, then **Signing & Capabilities**, and choose your name under
   *Team*. If Xcode says that the bundle identifier is taken, change it to
   one of your own.
4. Connect the iPhone with a cable, and unlock it. On the phone, turn on
   **Settings › Privacy & Security › Developer Mode**, which restarts it.
5. Choose the phone at the top of Xcode's window, and press ▶.
6. The first time, the phone will not open it until you trust it: **Settings ›
   General › VPN & Device Management**, then your account.

With a free account the app opens for seven days. Then connect the phone and
press ▶ again: what the app has kept stays on it. The paid Apple Developer
Program makes that a year, and is what TestFlight and the App Store need.

## Testing it

```bash
xcodebuild test -project ios/GetCases.xcodeproj -scheme GetCases -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```

The Python has its own tests, `android/tests/test_mobile.py`.

## How it is made

The finding and reading of cases is the desktop app's own code, as in the
Android app, by the same way: at each build `android/tools/gather_python.py`
copies the modules it needs. No copy is kept here, nor of what the two phones
share, which is in the Android app's folder:

| | |
|---|---|
| `android/app/src/main/python/` | what the screens ask of the desktop's code, and pages as HTML |
| `android/app/src/main/assets/web/reader.*`, `print.css` | the reader of opinions and statutes, and its look on paper |
| `python/ios_bridge.py`, `GetCases/Python/` | how Swift calls that Python |
| `GetCases/` | the screens (Swift, SwiftUI) |
| `tools/python_for_ios.py` | what a build needs, and the build step that bundles it |
| `build.nosync/` | Python for iOS, by [BeeWare](https://github.com/beeware/Python-Apple-support); not tracked |

The project lists no files: whatever is in `GetCases/` is built.

A change to `mobile_app.py`, `page_html.py`, `word_file.py`, `reader.*` or
`print.css` changes both apps.
What the Android app leaves out, this one does too.
