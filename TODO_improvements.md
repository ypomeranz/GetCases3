# To-do: improving GetCases, in stages (begun 2026-12-23)

The aim: faster lookups, right use of CourtListener's current API, and code
that is pleasant to work in. Each stage stands alone, leaves the test suite
passing, and can be committed by itself.

## Stage 1: Supreme Court index, type-ahead, API client (done)

- `scotus_index.py` / `scotus_index.tsv.gz`: about 29,000 opinions with
  Bluebook names, parallel citations, dockets and dates. Suggestions as you
  type (`spotlight_suggest.py`), and S. Ct. / L. Ed. citations turned into
  U.S. ones without asking CourtListener.
- `courtlistener.py`: one request path, answers kept for ten minutes, the
  rate limit understood and shown, calls the API no longer supports removed.
- About 900 lines nothing called removed.

Measured on this machine, with Google Scholar switched off:

| | Before | After |
| --- | --- | --- |
| S. Ct. citation to its U.S. citation | 200–800 ms, online | under 1 ms |
| A Supreme Court case by name | after Enter | while typing |
| Slowest keystroke in Spotlight | about 10 ms | about 65 ms |

## Stage 2: use the index in more places (done)

The reader's citations were first compared with the index over the 1,201
Supreme Court cases saved in `data/opinions.jsonl` that it lists singly:

- **Years: the index was better.** The reader takes them from it, so the 100
  or so early cases whose page gives no year have one at once (1,088 agreed
  before, 1,200 now).
- **Names: the reader was usually better**, so it keeps its own, and the
  index is now built from full captions the same way (1,077 agreed before,
  1,138 of 1,200 now; most of the rest are matters of style). A case whose
  page has no name takes the index's.
- Found on the way and fixed for every court: "Comm'r of Internal Revenue" is
  "Comm'r", "Assn." is "Ass'n", and "United States, by and through …" no
  longer becomes "States".
- Cases of other courts opened before are suggested too (`saved_cases.py`).
- "Roe v. Wade, 410 U.S. 179" suggests both the case at the page and the one
  named. Still to do: the same check on citations in a document being read.
- A keystroke takes 16 ms in the median and under 40 ms nine times in ten.
  Drawing the rows is a small part of it, so they are not reused.

## Stage 3: break up `courtlistener_gui.py` (done: 48,700 lines, now 750)

About 30 of the 116 test files read this file's source, so each move changes
tests as well: they read it through `app_source.py`, whose list of files a new
window module must be added to. Move code without changing it, one commit each, in this order:

1. what uses no window. Done: `pdf_pages.py` and `pdf_text.py` (a PDF's pages
   and text layer), `app_settings.py` (the config file), `reading_cache.py`
   (briefs and bookmarks kept on disk), `cite_forms.py` (choosing and spelling
   citations), `court_hints.py` (which court some words name),
   `case_matching.py` (whether a case found is the one asked for),
   `search_ranking.py` (what a search shows first), `case_search.py` (finding
   a case on CourtListener), `web_session.py` (the session other sites are
   asked through), `load_watch.py` (what a load reports, and when it waits for
   the window), `pdf_fetch.py` (downloading a PDF once), `case_law_files.py`
   (static.case.law), `us_reports_scans.py` (the Library of Congress and
   GovInfo), `us_reports_cites.py` (a case's U.S. cite, from its other ones),
   `case_text.py` (a CourtListener case's text), `text_links.py` (the citation
   links in a text), `bylines.py` (who wrote an opinion),
   `front_matter.py` (what is printed ahead of one), `rtf_output.py` (copies
   and RTF files), `latex_output.py` (typesetting), `scan_names.py` (which
   reporter a scan prints, and its file name), `typed_citations.py` (a
   citation as typed), `source_texts.py` (a case's text from anywhere but
   Google Scholar), `scholar_cases.py` (whether Scholar's case is the one
   asked for), `case_records.py` (a case's court, docket and other
   citations), `print_citation.py` (the citation printed on a scan whose
   heading was blacked out), `running_head.py` (lettering it there) and
   `pdf_printing.py` (writing the file and sending it to a printer; the Print
   dialog stays with the windows). What is left, about 700 lines, is small
   helpers that go with the windows below;
2. the PDF panes and windows — done: `widgets.py` (the shared buttons, labels,
   frames and windows), `window_menus.py`, `strip_icons.py`, `reader_keys.py`
   (scrolling, paging and find keys), `text_find.py`, `page_images.py` (page
   pictures, freed on the main thread only), `part_rail.py` (the strip of an
   opinion's parts), `pdf_pane.py` (the pages themselves), `floating_pdf.py`
   (the window they are read in), `pdf_window.py` (fetching a PDF and finding
   its text), `load_window.py` (the window a slow load shows),
   `print_dialog.py`, `view_hosts.py`, `leghist_window.py`,
   `eng_rep_window.py` and `open_links.py`. These know nothing of the reader:
   they ask the app for it (`open_text_reader`, `follow_citation`);
3. Spotlight's results — done: `spotlight_search.py` (asking each source),
   `spotlight_rows.py` (which cases are shown, and where), `spotlight_view.py`
   (the dropdown, its keys and the pointer), `spotlight_list.py` (the rows as
   drawn) and `saved_opinion_search.py`. They replace a 1,205-line method of
   31 nested functions; their tests run them against `spotlight_fakes.py`
   instead of reading their source. The search field itself, about 500 lines,
   is still in the window's class;
4. the reader (11,000 lines, now 2,000 in `reader_window.py`), by feature —
   done: `text_justify.py` (justified text), `reader_margins.py` (the page
   numbers and the parts beside the text), `reader_popups.py` (a footnote or
   a copy shown for a moment) and the side panel: `side_panel.py` (the panel
   itself), `panel_views.py`, `citing_view.py` and `outline_view.py` (what it
   can be set to), `panel_lines.py` (what they say), `panel_room.py` (widening
   the window for it) and `court_picker.py`. Each is a class the reader owns
   and hands what it needs. Copying and export are out too: `opinion_notes.py`
   (where the footnotes on screen are), `pin_cites.py` (a passage's pages and
   notes), `case_citation.py` (the citation's wording), `opinion_copy.py`,
   `opinion_export.py` (the Rich Text and LaTeX documents) and
   `export_dialogs.py`. So is how the case is cited: `case_facts.py` (what an
   opinion's own pages say of it), `opinion_citation.py` (the citation as it
   is found out, and the reader's edit of it), `citation_lookup.py` (what is
   asked of others), `opinion_writers.py` (who wrote each part) and
   `citation_dialog.py`. And the links in the text: `citation_reader.py`
   (what each citation opens), `opinion_links.py` (where the links lie),
   `link_follower.py` (what a click on a case does) and `pin_jumps.py` (going
   to the page or note a pin names). The text's source: `opinion_copies.py`
   (each site's copy of the opinion) and `copy_finder.py` (asking for them).
   And the scan: `case_scan.py` (finding the case's scan), `scan_view.py`
   (showing, saving and printing it), `scan_reading.py` (what its pages say),
   `saved_pages.py` (their numbers, kept between sessions), `text_places.py`
   and `scan_places.py` (the same place in the text and on the pages);
5. opening a case — done: `case_lookup.py` (from a citation to its scan),
   `case_race.py` (every source asked at once), `scan_finder.py` (the places a
   scan may be, in order), `cited_scan.py` (the window it opens in) and
   `text_ahead.py` (the text fetched behind it).

The GUI file went from 48,700 lines on `main` to 750. It holds the app itself,
`CourtListenerGUI`: the parts it is made of, the windows documents open in, and
what the parts ask of it (`open_cited_text`, `reporter_open_case`,
`scholar_fetcher`, `tell_not_found`). Its parts, each a class it owns or a
module it calls:

- the main window (`main_window.py`, `main_menu.py`, `case_download.py`);
- the opening of a case: out of a list (`case_opener.py`), as typed or clicked
  in Chrome (`typed_lookup.py`), and by the text its citation names
  (`cited_text.py`);
- Spotlight's window (`spotlight_window.py`, `case_suggestions.py`,
  `window_front.py`) and its shortcut (`spotlight_hotkey.py`);
- the bookmarks (`bookmarks.py`, `bookmarks_menu.py`, `bookmark_organizer.py`),
  the history (`case_history.py`, `latest_opinions_menu.py`) and the reopening
  of what either lists (`saved_documents.py`);
- the menus' dialogs (`settings_dialogs.py`, `lookup_dialogs.py`,
  `stored_opinions.py`), the briefs (`brief_files.py`) and the list of open
  windows (`open_windows.py`);
- the opening of what a citation names (`citation_opener.py`,
  `case_chooser.py`) and the windows it opens (`statute_window.py`,
  `slip_opinion_window.py`, `brief_windows.py`, `cited_cases_download.py`);
- what runs behind it: the saved opinions (`opinion_store.py`), Google Scholar
  (`scholar_access.py`), getting ready for a lookup (`warm_up.py`), the
  taskbar icon (`app_tray.py`), the browser extension (`browser_clicks.py`),
  updates (`app_updates.py`), the packages needed (`dependencies.py`) and
  staying awake on a Mac (`mac_awake.py`).

What the first moves taught:

- After a move, `test_defined_names.py` says whether a class still asks itself
  for something that went. The rest of the suite can pass with that wrong:
  exporting an opinion was broken so, and only a real window showed it.
- Before dropping a leading underscore, look for a local variable, a class
  attribute or a saved dictionary key of the same name (`docket_cite`,
  `_FED_APPX_RE` and `_us_reports_cite` were each one).
- An imported name can hide a wrapper: the citation scan must go through
  `scan_process`, not straight to `citations`, or scrolling stalls.
- A test that replaces the config file must patch `app_settings.CONFIG_PATH`,
  or it writes to the real one.
- A function that tests replace is called through its module
  (`case_law_files.case_law_metadata(…)`), so one replacement reaches every
  caller. Test helpers that lift code should use the real modules' names.
- The app starts without Google Scholar's libraries, so a new module imports
  `google_scholar` inside the function that uses it.
- A stub of a name the GUI file still imports can stop reaching code that has
  moved, and the test passes all the same: point it at the new module.
- A script that opens the app's windows without `main()` must do as it does
  (`gc.disable()`, `gc_timer.start_gc_timer(root, …)`), or a worker thread collecting a
  Tk font while it holds the PDFium lock now and then hangs the window.
- A script that hides CustomTkinter to see the plain look must set
  `GETCASES_SKIP_DEPENDENCY_PROMPT=1`, or the app asks to install it.
- Compare the old and new code on real data: every saved opinion's citation,
  and one scan's links and saved PDF.

The `except` handlers that said nothing have been read. Those left guard a
closing window, one character of a PDF, or a nicety; the rest print what
failed, and Spotlight says when CourtListener did not answer.
`test_defined_names.py` also checks that the app has every part and method the
modules ask it for.

## Asked for: recently opened cases in Spotlight's suggestions — done

Asked for on 2026-12-23. `recent_cases.py` keeps the last 200 cases opened, as
text or as a scan and from any source, in `recent_cases.json` beside the
settings. An opened Supreme Court case comes before others that fit what is
typed equally well, and right after the best one when it fits less well; an
opened case of another court comes before the other saved ones, two at most,
below the Court's. Each is marked "Opened before".

## Stage 4: more from CourtListener — done

- **By meaning** in the main window (`semantic=true`). A case's name or
  citation is searched for by its words all the same: by meaning, "Monroe v.
  Pape" finds Glossip v. Oklahoma.
- **Settings ▸ CourtListener Allowance…** (`allowance_dialog.py`, from
  `api-usage/`, which counts against no limit; a new token is checked with it
  too).
- A case's opinions are asked for together (`cluster_opinions`) and beside its
  record, not one after another: Furman v. Georgia's eleven take one request
  and 0.5 s, not eleven and 3.2 s; 33 cases took half the time in all.
- Every call that takes `fields=` already named them. Search takes none, and
  the citation lookup answers `fields=` with empty records.
- A 502, 503 or 504 is asked once more, and its web page is no longer shown as
  the error's message.

## Stage 5: a wider index — done

`appeals_index.py` / `appeals_index.tsv.gz`: 443,000 published opinions of the
federal courts of appeals, F. to 184 F.4th (8.4 MB; read in 2.5 s on a thread
of its own as the app warms up, 70 MB of memory, 5–50 ms a keystroke).

- Suggested as you type, after the Supreme Court's cases and those opened
  before, always with one line at least when any fits. "International Shoe"
  finds "Int'l Shoe Co.".
- A search shows a case at once when three or fewer have the name typed
  (United States v. Carroll Towing Co. in 0.4 s; CourtListener took 1.5).
- "US v. Nixon" now suggests United States v. Nixon, in both indexes.
- Checked against the 130 appeals cases among the saved opinions: all are in
  it, with the right court, and 129 with the same year.

## After the stages (asked for on 2026-12-24) — done

- **No window waits for a file.** Saving, cleaning up, printing and typesetting
  run on a thread of their own (`output_jobs.py`), on a document of their own
  (`pdf_output.ShownPages`), and `PDFIUM_LOCK` lets the windows go first. A
  118-page scan held every window for 22 s; now the longest hold is 24 ms. The
  files are the same as before in size, text and every pixel.
- **A text is not measured before it has a width** (`ReaderMargins`). Tk
  wrapped an opinion one letter to a line, and showing the text of a short
  recent opinion froze the program for 11 to 44 s; it takes 0.4 s.
- **Slip opinion pages.** A passage of a Supreme Court opinion no report has
  numbered is cited "No. 25-459, slip op. at 6 (U.S. Dec. 9, 2026)", with the
  writer or "(syllabus)". The numbers are read off the PDF's running heads
  (`slip_opinion.slip_pages`), as each opinion in it starts again at 1. Once
  the U.S. Reports have the case, their pages are used as before.
- Text read off the Court's own PDF has its broken words whole ("defend ant").
- **Pages begin at their own first word.** Where a text's pages come from
  matching it to a scan, a page began at its first long run of matching words,
  so a passage in its first lines could be cited to the page before. Now the
  page's own first words are looked for, past its running head
  (`opinion_location._PageTops`). Against 755 pages whose starts are known from
  the text's own star pages, 95% are exact to the word (81% before). Most of
  those still off are the front matter of F.3d cases (captions, counsel).

- **Warnings in Citing cases.** The citing cases that say the case was
  overruled, abrogated, superseded, reversed or vacated come first, with their
  passages and what did it. `treatment_search.py` asks Google Scholar (two
  searches within its list) and CourtListener (at most five requests) at the
  same time, first for what the courts that could overrule the case say;
  `case_treatment.py` reads what they say; `citing_warnings.py` writes them in
  the panel. On 27 overruled cases and 13 good ones, the two together flagged
  all 27, CourtListener alone 25 and Scholar alone 24, with no false alarm.
  On 26 state cases overruled or disapproved and 12 good ones, CourtListener
  alone flagged 24 of the 26 and one good one (Tarasoff, "superseded by
  statute"); of the 13 that Scholar was asked about before it wanted a
  CAPTCHA, it flagged 12 and the two together all 13.
  Scholar is asked without showing a CAPTCHA (`quiet`). It never calls a case
  good law. Weakest: cases only criticized or not followed.

- **Packaging and first run (2026-12-24):** `GetCases.spec` builds one
  GetCases.exe with every package, index and the browser extension inside, and
  leaves out the parts of Qt that nothing uses. On its first start
  `setup_window.py` walks through the CourtListener token (`token_entry.py`
  notices it being copied), the extension (`app_files.py` keeps a copy of it
  where it lasts) and installing (`installation.py`). The one file unpacks
  itself at every start; what it installs is already unpacked. Packaged
  programs find updates in GitHub's releases (`app_updates.py`). Not tried: the
  Mac build. The extension would be one click to add if it were published in
  the Chrome Web Store and Edge Add-ons.

- **Brief checker (2026-12-24):** `brief_quotes.py` finds a brief's quotations
  and the citation each belongs to; `brief_library.py` finds what each citation
  is and its text (a copy kept from Scholar, static.case.law, CourtListener,
  the U.S. Reports scan, then Scholar unseen); `quote_match.py` compares the
  words; `brief_check.py` decides what to say; `brief_report.py` words it;
  `brief_check_window.py` shows it. Everything works without Scholar. Tried on
  filed Supreme Court briefs. With mistakes planted in five of them, it caught
  189 of 195 altered quotations, 43 of 43 wrong pages, 31 of 31 wrong names,
  50 of 52 wrong years and 41 of 45 made-up citations (the rest were mostly
  "could not be looked up"). In the briefs as filed it finds 0 to 6 slips
  each, nearly all real. Weakest: the pages of cases since 2018 that no free
  copy shows, quotations with no citation close by, and law reviews, books and
  the record, which it does not look at.
- **Overruled cases in a brief (2026-12-24):** `brief_treatment.py` asks of
  each case cited what `treatment_search.py` asks for Citing Cases, on
  CourtListener alone (so many Scholar searches would bring its CAPTCHA);
  `brief_later.py` is the button and the warning. About 3.6 requests a case,
  at most 45 a minute and three quarters of what the account may make. Not
  asked about: cases with only common names (United States v. Virginia).
- **Pluralities (2026-12-24):** `pluralities.py` reads which Parts are the
  court's from the opinion's opening, and places a passage by the headings.
  The brief checker and copying from an opinion both use it. Where a heading
  was lost from a scanned text it says nothing. Tried on 46 Supreme Court
  opinions and 23 filed briefs. CourtListener's texts sometimes lack the
  opening (Barr v. AAPC, 591 U.S. 610), and then nothing is known. A case
  after about 2012 that is cited and not quoted is not looked at, which would
  take more requests.

## State cases as you type (asked for on 2026-12-24) — done

`states_index.py` / `states_index.tsv.gz`: 510,000 of the states' 3.9 million
opinions (11.2 MB; read in 1.2 s off the window's thread, 75 MB of memory, and
10–30 ms a keystroke, 60 for a citation). `name_index.py` is the search it
shares with the appeals index.

- 430,000 are the highest courts', 80,000 other courts'. Chosen by citations,
  place in their own decade, and length: by citations alone Katko v. Briney
  and Varnum v. Brien were left out.
- Suggested after the Supreme Court's cases and those opened before, in turn
  with the courts of appeals', the closest names first.
- Only a quarter have a second citation in Harvard's data, so "162 N.E. 99"
  does not suggest Palsgraf; Return still finds it online. CourtListener's
  list of parallel citations would fill the gap.
- "N.J." was read as New Jersey's old Court of Errors and Appeals, not its
  Supreme Court, also when looking for warnings. Fixed.

## Fewer requests to CourtListener (asked for on 2026-12-24) — done

`printed_record.py` says what a case is from the Supreme Court index and
static.case.law, and gives Spotlight its previews; `kept_answers.py` keeps
CourtListener's answers between sessions. Requests, with Google Scholar off:

| | Before | After |
| --- | --- | --- |
| Open a Supreme Court or federal case's scan | 2 | 0 |
| Open Palsgraf's (248 N.Y. 339) | 2 | 1 |
| Type a citation in Spotlight, the case opening | 5 | 0 |
| Search Spotlight for "palsgraf v. long island" | 6 | 4 |
| Search Spotlight for "carroll towing" | 6 | 3 |

- A case cited only to a state's own reports is still asked about: static.case.law
  often lacks its second citation (162 N.E. 99 for Palsgraf).
- The two or three requests left in a name search are the searches themselves.
- After about 2019 static.case.law has nothing, so those cases cost what they
  did, but only once a month.

## Upkeep

- To publish an update: build it, then add `dist\GetCases.exe` to a new release
  on GitHub. Packaged programs offer it; those run from source follow `main`.

- Each summer, delete `_scotus_build/raw/court-*.json`, then run
  `python tools/build_scotus_index.py crawl` and `… build`. The app adds
  opinions newer than the index by itself.
- Now and then, delete the last few `_appeals_build/raw/cl-*-F.4th.json`, then
  run `python tools/build_appeals_index.py recent` and `… build`: the app does
  not add newer appeals cases to that index by itself.
- The states' cases come from the Caselaw Access Project, which stopped about
  2018–2020 and adds nothing, so `states_index.tsv.gz` needs no upkeep. Newer
  cases would have to come from CourtListener.
- `.git` is about 6 GB, nearly all of it old copies of `data/opinions.jsonl`
  (68 MB, 132 versions). `git gc` should shrink it. Keeping that file out of
  git would stop the growth, but it is also how the database is shared.
