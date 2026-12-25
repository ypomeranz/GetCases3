# GetCases Citation Links (Chrome extension)

Links the case, statute, regulation and rule citations on the web pages and PDFs
you read in Chrome. Click one and:

- **with GetCases running**, it opens in GetCases, just as a citation in one of
  the app's own windows does (a case opens on its scanned pages, a statute in
  the statute viewer, and so on);
- **without GetCases**, it opens the web page for that citation on the web:
  a case on its scanned report when the citation says where that is and the
  scan is there — the official U.S. Reports at the Library of Congress or
  GovInfo for the Supreme Court (the early reporters too: "1 Cranch 137" is
  5 U.S. 137), the Caselaw Access Project's scan for any other reporter —
  and otherwise Google Scholar's search of case law; a federal court's
  unpublished opinion (cited by Westlaw or LEXIS number, or by docket) on
  CourtListener's search of its RECAP archive, by docket, court and date
  (dated by its year alone, the search of its dockets);
  uscode.house.gov for the U.S. Code, eCFR for the C.F.R., Cornell LII for
  the federal rules, the Library of Congress for the Constitution, GovInfo
  for the Statutes at Large and the Federal Register. An unpublished opinion
  RECAP can't find is not linked — a state court's, with no archive of
  state dockets to find it in, or one cited by its Westlaw or LEXIS number
  with no docket or court to look it up by.

It also works in Chrome, Edge, Brave and other Chromium browsers.

## Installing

The extension is not in the Chrome Web Store; you load it from this folder.

1. Open `chrome://extensions` in Chrome (`edge://extensions` in Edge).
2. Turn on **Developer mode** (top right in Chrome; in the left-hand column
   in Edge).
3. Click **Load unpacked** and choose this `browser_extension` folder.
4. Optional: to link citations in PDF files on your own computer (`file://`
   addresses), click **Details** on the extension and turn on **Allow access to
   file URLs**.

GetCases finds the extension in Chrome or Edge, in whichever profile you
loaded it into, and opens the pages it needs a check passed on there (below).

After **Settings → Check for Updates…** updates GetCases, click the reload
arrow on the extension's card in `chrome://extensions` to pick up any changes.

## Using it

- Citations get a dotted underline: blue for cases, green for statutes, rules
  and regulations, amber for the Constitution. Point at one to see what it
  cites. The Constitution is linked where a page cites it (`U.S. Const. art.
  I, § 3`, `Article I, Section 3`), the first time it cites each provision;
  "the First Amendment" in a sentence is not a link.
- **Click** a citation to open it (in GetCases if it is running, otherwise on
  the web, in a new tab). **Ctrl/Cmd-click** or **middle-click** always opens
  the web page instead, in a tab behind this one. A case's scan takes a
  moment to find: the Caselaw Access Project has only some of each
  reporter's cases, so the extension asks before opening one.
- **Links a page already has** to a case or statute (a Justia or CourtListener
  opinion, a section on Cornell or uscode.house.gov, a link whose text is a
  citation) open in GetCases too while it is running. Without GetCases they
  work as they always did.
- **Select any text**, right-click and choose **Look up "…" in GetCases**: a
  citation opens directly; anything else (a case name, say) opens in GetCases's
  Spotlight search.
- **PDFs** that Chrome opens are shown in the extension's own viewer, with
  their citations linked the same way. **Chrome viewer** on its toolbar opens
  the PDF in Chrome's own viewer instead (to print, fill in or annotate it).
  To open a linked PDF in the viewer by hand, right-click the link and choose
  **Open PDF with citation links**.

- **English Reports scans from CommonLII.** CommonLII is behind a CloudFlare
  "Just a moment…" check that GetCases can't pass by itself, and it can't read
  Chrome's or Edge's cookies either. When GetCases asks for the check, click
  **Open in Chrome** (or **Open in Edge**): the case's page opens in the
  browser the extension is in — out of sight (below) — the check is passed
  there, by itself or by you, and the extension hands CommonLII's cookies to
  GetCases, which then loads the scan, and the ones after it, in the app.
  Settings → Open Citations Clicked in Chrome Here has to be on in GetCases
  for this.
- **Google Scholar's CAPTCHA.** When Google stops answering GetCases ("unusual
  traffic"), GetCases opens the page it wanted in the browser the extension is
  in, out of sight. If Google shows a CAPTCHA, answer it there (often it
  doesn't: your own browser is trusted where GetCases isn't); the extension
  hands the page to GetCases, the window closes by itself, and the case opens
  in the app. GetCases's own requests then go out with the CAPTCHA exemption
  Google gave your browser. This needs Settings → Open Citations Clicked in
  Chrome Here too. When Google blocks your network outright, with no CAPTCHA to
  answer, the page is closed unseen and GetCases tells you instead (from 1.5.5
  on: reload an older copy of the extension, which brings that page up).

**Out of sight.** A page GetCases opens in your browser for one of these checks
opens in an inactive tab when a browser window is already available, or in a
minimized window otherwise. When the browser isn't running, GetCases starts
it on a blank window and minimizes that as it appears; the window stays
there, minimized, so the browser doesn't quit and have to start again for the
next page. Results are handed back and the tab closes without changing your
active tab; the browser's last tab is never closed, but left blank and
minimized. Google's CAPTCHA or consent page brings the tab forward, and once
you've answered it a window that was minimized before goes back down; a slow
Scholar result handoff stays in the background. CommonLII checks still come
forward after about ten seconds. Close the tab to give up on that page. While
GetCases runs, the extension keeps a request open to it, waiting for such a
page; when the browser had put the extension to sleep, it looks in again
within half a minute. A copy of the extension from before 1.5.3 can still
open Scholar pages in sight when the browser wasn't running — reload the
extension after updating GetCases (1.5.3 also asks for the "scripting"
permission, to read a Scholar page that loaded before it was running).

**GetCases's startup search.** As it starts (unless Settings → Warm Up Google
Scholar at Startup is off), GetCases searches Google Scholar once to learn
which of its browsers gets Scholar's pages, so your first search goes
straight to one that does. When it asks Chrome or Edge, the search opens out
of sight as above, but never comes forward: should Google want a CAPTCHA
answered, the tab just closes, and GetCases tries its next browser first
until that one fails. This needs the extension from 1.5.4 on; an older copy
is never sent the search (reload the extension after updating GetCases).

The toolbar button shows whether GetCases is running ("on" on the icon), how
many citations are linked on the page, and these settings:

| Setting | What it does |
| --- | --- |
| Link citations on web pages | Turns the extension's links off everywhere |
| …on *this site* | Turns them off on the site you are on (adds it to the sites left alone) |
| Sites left alone | The sites the extension stays out of — see below |
| Open PDFs with citation links | Off: PDFs open in Chrome's viewer as usual |
| Open pages' own links … in GetCases | Off: a page's existing links always go where they point |
| Connection → GetCases port | Only if you changed GetCases's port (below) |

### Sites left alone

On the sites in this list, and their subdomains, the extension links no
citations, leaves the pages' own links as they are, and lets their PDFs open
in Chrome's viewer. It starts with the research services, which link their
own citations and whose pages are applications the links would only get in
the way of: Westlaw, Lexis and LexisNexis, Bloomberg Law, vLex and Fastcase.
A site reached through a library's proxy (`next-westlaw-com.ezproxy.…`)
counts as the site itself.

Open **Sites left alone** in the popup to see the list: **×** takes a site off
it, and the box below adds one — type a domain (`example.com`) or paste an
address from the browser. **Add the research services back** restores any of
the starting ones you have removed. The list is kept with your Chrome
settings, so with Chrome sync on it follows you to your other computers.

## How it reads citations

When GetCases is running, the extension sends the text of the page to it and
GetCases reads the citations with its own detector: the same one that links
citations in its opinion reader and in briefs, so everything GetCases can open
is linked, including short forms ("410 U.S. at 164"), case names, state
statutes, legislative history and more.

When GetCases is not running, the extension reads the page itself, with a copy
of GetCases's own citation patterns (`src/patterns.js`), and links cases, the
U.S. Code, the C.F.R., the federal rules, the Constitution, the Statutes at
Large, the Federal Register, federal courts' unpublished opinions, the English
Reports and the SEC's reports. (For
the last two, GetCases's own index names the exact page; without it the link
opens a search of CommonLII, or HathiTrust's catalogue record.) A citation
to the original reports the English Reports reprint ("2 Russ. & M. 639", "6
Mod. 16") is linked when it stands beside the reprint's own ("…, 39 Eng.
Rep. 538"), and opens the same case; GetCases reads them wherever they
stand. If you start GetCases later, the page is read again GetCases's way
the next time you come back to its tab.

## Privacy

The extension talks to GetCases on your own computer
(`http://127.0.0.1:21983`). Page text goes to GetCases only while it is
running, and never leaves your computer; nothing is sent anywhere else. When
you click a citation without GetCases, the web page for it opens like any link
— and, for a case, the extension first asks the sites its scan would be at
(the Library of Congress, GovInfo, the Caselaw Access Project) whether they
have that one file: a request for its address alone, without cookies.

The extension reads two sites' cookies, and only while GetCases is running:

- **CommonLII's** (`commonlii.org`). When a CommonLII page has loaded past
  CloudFlare's check, the extension gives GetCases those cookies and the
  headers the browser sent with them (its User-Agent, client hints and
  languages), so that GetCases can fetch the English Reports' scans as the
  browser would. GetCases keeps them in
  `~/.config/courtlistener/browser_clearances.json` until CloudFlare stops
  accepting them.
- **Google's, for Scholar**, and of those only Google's anti-abuse and
  preference cookies: `GOOGLE_ABUSE_EXEMPTION`, `AEC`, `NID`, `__Secure-ENID`,
  `GSP`, `SOCS` and `CONSENT`. Never the cookies that keep you signed in to
  Google. They go to GetCases, with the same headers, when a Scholar page
  loads. When GetCases itself opened a Scholar page for you to answer
  Google's CAPTCHA, the extension also gives it that page, then closes the
  tab.

They go only to GetCases on your computer. No other site's cookies are read.

GetCases answers only the extension: its door takes requests only with the
extension's header, refuses anything a web page sends, and is reachable only
from this computer.

## Settings in GetCases

- **Settings → Open Citations Clicked in Chrome Here** turns the connection off
  (and on) in the app.
- The port is 21983. To use another, add `"browser_bridge_port": <number>` to
  GetCases's `~/.config/courtlistener/config.json`, restart GetCases, and set the
  same number under **Connection** in the extension's popup.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| Clicks open the web, though GetCases is running | Check the extension's popup says GetCases is running. If not: is **Settings → Open Citations Clicked in Chrome Here** ticked in GetCases, and do the ports match? A second copy of GetCases takes the connection over from the first. |
| A statute opens in the browser although GetCases is running | GetCases couldn't reach its source (uscode.house.gov, eCFR, Cornell) and says so in a message; the web page opened instead. Try again later, or check your connection. |
| A GetCases window opened behind Chrome | Click its icon in the taskbar or Dock; GetCases brings the first window of each click forward, but some systems refuse. |
| Links look wrong on some site | Untick **…on this site** in the popup, or add it under **Sites left alone**. |
| No links on Westlaw, Lexis, … | They are among the **Sites left alone**; take one off the list to link it. |
| A PDF says it can't be opened | Use **Open it in Chrome's viewer instead**. For PDFs on your computer, allow file access (step 4 above). |
| A PDF has no links | It may be a scan with no text layer; the button on the viewer's toolbar says "No text to read". |
| GetCases asks for CommonLII's check again after you passed it in Chrome | Check the popup says GetCases is running, and reload the extension in `chrome://extensions` if it is older than 1.3 (it needs the cookie permission). If it still asks, CloudFlare is turning GetCases away with Chrome's cookies: use **Open in Firefox**, or open the case in the browser instead. |
| A Scholar page opened in the browser but the case never opened in GetCases | Reload the extension if it is older than 1.4. The page has to load past Google's CAPTCHA within five minutes; after that GetCases stops waiting, and won't open another for ten. |

## For developers

- `src/patterns.js` is generated from the app's Python regular expressions:
  run `python export_extension_patterns.py` (in the GetCases folder) after
  changing any of them.
  `test_browser_extension.py` fails while it is out of date, and (with Node
  installed) checks that each pattern matches the same text in JavaScript as in
  Python and that the extension opens the same web pages as the app.
- `vendor/pdfjs/` is Mozilla's pdf.js (Apache 2.0), unmodified apart from the
  source-map comment; see `vendor/pdfjs/VERSION.txt`.
- The app's side is `browser_bridge.py` (the local server) and
  `browser_links.py` (where each kind of citation opens on the web).
