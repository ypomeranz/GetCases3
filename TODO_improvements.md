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
| Slowest keystroke in Spotlight | about 10 ms | about 50 ms |

## Stage 2: use the index in more places

- Name and date a Supreme Court case from the index wherever the app now
  builds the name from CourtListener's caption (reader title, copied
  citations, history, bookmarks). First compare the two over
  `data/opinions.jsonl` and read the differences.
- Check a typed or detected U.S. citation against its name, and say so when
  they disagree ("410 U.S. 113 is Roe v. Wade").
- Suggest cases from the opinion database and History beside the Supreme
  Court's, so any case opened before is also offered while typing.
- Make a keystroke cheaper by reusing the suggestion rows instead of
  rebuilding them.

## Stage 3: break up `courtlistener_gui.py` (48,000 lines)

34 of the 113 test files read this file's source, so each move changes tests
as well. Move code without changing it, one commit each, in this order:

1. the citation and Bluebook functions that use no window (525 module-level
   functions, 13,800 lines);
2. the PDF panes and windows (`_PdfPane`, `_FloatingPdfWindow`, `_PdfWindow`);
3. Spotlight, splitting the 1,255-line `_show_spotlight_dropdown` into the
   searches, the ordering of results, and the display;
4. the reader, `_ScholarTextWindow` (11,000 lines), by feature: side panel,
   copying, find, footnotes;
5. the source fetching in `_CaseOpenRace` and `_resolve_pdf_url`.

While moving, look at each of the 340 `except …: pass` handlers: keep those
that guard a closed window, and log the rest.

## Stage 4: more from CourtListener

- Meaning-based search (`semantic=true`) as a choice in the main window.
- Show how much of the account's allowance is used (`api-usage/`).
- Ask for only the fields used (`fields=`) in the calls that still fetch whole
  records: 0.22 s against 1.06 s for one long opinion.

## Stage 5: a wider index

- The federal courts of appeals from the same Harvard lists, if Stage 2 shows
  the suggestions are useful. Much larger, so measure size and load time first.

## Upkeep

- Each summer, delete `_scotus_build/raw/court-*.json`, then run
  `python tools/build_scotus_index.py crawl` and `… build`. The app adds
  opinions newer than the index by itself.
- `.git` is about 6 GB, nearly all of it old copies of `data/opinions.jsonl`
  (68 MB, 132 versions). `git gc` should shrink it. Keeping that file out of
  git would stop the growth, but it is also how the database is shared.
