# GetCases for Android

A small companion to the desktop app: find a case by name or citation, read it
as text or as its PDF, and go on to what it cites.

- **Search** — cases are suggested as a name is typed, from the lists that come
  with the app; entering the line searches Google Scholar and CourtListener
  too. A citation, a statute, a regulation, a rule or a provision of the
  Constitution opens at once, at the page or paragraph cited.
- **Read** — each case as text (its citations are links, its footnotes open
  where they are called for) or as a PDF with its margins trimmed. Both can be
  searched, and both open where you left them. A menu names the opinion being
  read, by its writer and in the color of its kind, and goes to the others.
- **How the Justices voted** — a Supreme Court case shows its vote under the
  title, where [Oyez](https://www.oyez.org/) has it. Touch it for who was in
  the majority and who dissented, and for Oyez's summary of the case.
- **Supreme Court dockets:** **⋮** has a link to the Court's own docket of a
  Supreme Court case and to SCOTUSblog's page on it, for each that exists. The
  Court's begin with the 2000 Term.
- **Congress's debates** — a page cited of the Congressional Record, the
  Congressional Globe, the Register of Debates or the Annals of Congress opens
  at that page, cut out of the scan with a few around it.
- **Citing cases** — touch it under the title for the cases that cite this one,
  each with the passage where it does, by relevance or newest first, and of
  the years or courts you choose. Touch one to open its text at that
  passage. Over them stand the warnings: the citing
  cases that say this one was overruled, abrogated, superseded or not
  followed, and by what. As on the desktop, **this is not a citator**: finding
  no warning does not show that a case is still good law. A list is kept for
  a week; one of an earlier day says so, and *Look again* asks anew.
- **Copy** — select words as anywhere on the phone. Beside *Copy* there is
  *Copy with citation*, which adds the case and the page the words are on
  (the subdivision, for a statute), and *Look up*, in the ⋮ of the same menu.
  The case's name is in italics, and the citation says what the desktop's does:
  the notes the words are from, whose dissent or concurrence, that it was per
  curiam, en banc or only a plurality's, that a footnote was left out.
- **Save or share** — an opinion's text or a statute's as a PDF or a Word
  document (with the opinion's own footnotes and the report's page numbers),
  and any scan as it is.
- **Where it is from** — the line over a text or a PDF names the site it came
  from. Hold it to copy its address there, or to open it in the browser.
- **Supreme Court** — the latest opinions, those relating to orders, and each
  Term's since 2017.
- **Bookmarks** and **History**, kept on the phone.
- **The English Reports** — a citation opens the scan from CommonLII, at the
  page cited. CommonLII may check that a person is asking; its check is shown,
  never answered by the app.
- **Statutes** — the U.S. Code, the C.F.R., the federal rules and the
  Constitution, with the section before and after and the tables of contents
  above; those states' statutes the desktop app reads.
- Text shared to GetCases from another app is looked up.

What was last read opens without a connection: the last 1,600 texts are kept,
compressed, and what CourtListener said of a case is not asked of it again for
a month (a day, for a recent case), so that it does not count against what
your token may ask. The app also remembers Google Scholar's own number for each
case an opinion or a list has linked to, some 10,000 citations of them, and
opens such a case without searching for it. *Delete saved copies*, in
Settings, forgets it all.

## Installing it

On the phone, download **GetCases.apk** from the
[latest release](https://github.com/ypomeranz/GetCases3/releases/latest) and
open it; Android asks once to allow installing from the browser. It needs
Android 8 or later. To update, open a newer one: it goes over the one you have
and keeps your token, bookmarks and history.

A free CourtListener token (Settings) is not required, but adds its cases to
the search and its texts to those that can be read. Without one, a case cited
to a reporter that static.case.law did not scan (N.Y.S.2d, the first N.E.) is
found there, and on Google Scholar, by its other citation, from a list the app
carries. The Supreme Court's recent cases, which others do not yet have by
their pages of the U.S. Reports, are found by name and by the day they were
decided.

A case Google Scholar has listed is opened there, by its own link, before
anyone else is asked for its text.

## Building it

It needs JDK 17, the Android SDK (platform 36, build-tools 36.0.0) and
Python 3.14, the version the app carries.

```powershell
$env:JAVA_HOME = "C:\Users\you\Android\jdk17"
```

```powershell
$env:ANDROID_HOME = "C:\Users\you\Android\sdk"
```

```powershell
.\gradlew.bat :app:assembleRelease
```

If `python` is not 3.14, name the right one in `GETCASES_PYTHON`. The app is
written to `app/build/outputs/apk/release/`.

```powershell
python android\tests\test_mobile.py
```

GitHub builds it too, when something in this folder changes or when asked to
(*Actions ▸ Android ▸ Run workflow*), and keeps it under the run's *Artifacts*
for two weeks. A release's tag builds it too, and publishes it with the Windows
and Mac programs (see [BUILDING.md](../BUILDING.md#publishing-it)).

### One key for every build

Android installs a build over the last one, keeping the CourtListener token
and everything else, only if both were signed with the same key. That key is
the file `.android\debug.keystore` in your user folder, which each computer
makes for itself. To sign everywhere with one:

- **On GitHub:** *Settings ▸ Secrets and variables ▸ Actions ▸ New repository
  secret*, named `ANDROID_KEYSTORE`, its value the file in base64. Without it
  each build there has a key of its own.
- **On a computer:** put the file at `C:\Users\you\.android\debug.keystore`
  before building. If one is there already, keep it under another name: other
  apps built on that computer are signed with it.

Keep a copy where only you can get at it, and never in this repository, which
is public: whoever has the file can sign an app that installs over this one.
To make the base64:

```powershell
[Convert]::ToBase64String([IO.File]::ReadAllBytes("$HOME\.android\debug.keystore")) | Set-Clipboard
```

This is a debug key: good for installing by hand, not for a store.

## How it is made

The finding and reading of cases is the desktop app's own code. At each build
`tools/gather_python.py` copies the modules it needs from the repository's
root, so a fix made there is in the next Android build; no copy is kept here.
[Chaquopy](https://chaquo.com/chaquopy/) runs them on the phone.

The [iPhone app](../ios/README.md) takes this app's Python and `reader.*` as
they are: a change to those changes both.

| | |
|---|---|
| `app/src/main/python/mobile_app.py` | what the screens ask of the desktop's code |
| `app/src/main/python/page_html.py` | opinions and statutes as HTML |
| `app/src/main/python/passages.py` | what is copied, and its citation |
| `app/src/main/python/mobile_citing.py` | the cases citing a case, and their warnings |
| `app/src/main/python/mobile_oyez.py` | the Justices' votes and Oyez's summaries |
| `app/src/main/python/word_file.py` | that HTML as a Word document |
| `app/src/main/python/mobile_scholar.py` | Google Scholar, through a web view |
| `app/src/main/java/com/getcases/android/` | the screens (Kotlin, Compose) |
| `app/src/main/assets/web/` | the readers; `pdfjs/` is Mozilla's pdf.js 4.10.38 (Apache 2.0) |

A module that would need a desktop window stops the build and is named; a
stand-in of the same name in `app/src/main/python` takes its place.

## What it leaves out

- The brief checker, the browser extension and the desktop's windows.
- Supreme Court opinions that exist only inside a bound volume's PDF, which the
  desktop cuts out with PDFium.
- SEC decisions and California's statutes (whose site refuses the app) open in
  the browser.
- Google Scholar may ask whether a person is there. The app never answers for
  you: it shows you the question when nothing else has the case. While Google
  refuses a network altogether, the app says so and uses its other sources.
