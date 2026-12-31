"""The browser extension and the app's end of it.

The GetCases extension for Chrome (``browser_extension/``) links the
citations on web pages and in PDFs.  While the app runs, a click opens the
citation in it, through a small server the app keeps on this machine
(``browser_bridge``); when it does not, the click goes to the web page the
app itself would open (``browser_links``).  These tests hold the pieces to
that:

* the server answers the extension and nothing else — not a web page, not a
  page reached by DNS rebinding;
* it reads a page's citations with the app's own detector, and counts its
  offsets the way JavaScript does;
* the extension's own reader, for when the app is not running, uses the
  app's regular expressions (exported by ``export_extension_patterns.py``)
  and opens the same web pages the app does;
* the app opens what the extension sends it as its own links open, and
  brings the window to the front.

The JavaScript half runs in Node when Node is installed, and is skipped
otherwise.
"""

import json
import os
import queue
import re
import shutil
import socket
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from unittest.mock import Mock, patch

import citation_opener
import browser_bridge
import browser_clicks
import browser_links
import case_law_files
import cite_forms
import citations
import eng_rep
import eng_rep_pdf
import scholar_extension
import typed_lookup

ROOT = Path(__file__).resolve().parent
EXTENSION = ROOT / "browser_extension"
import export_extension_patterns as export_patterns
import us_code
import us_reports_scans

os.environ.setdefault("GETCASES_SKIP_DEPENDENCY_PROMPT", "1")

try:
    import tkinter  # noqa: F401
    HAVE_TK = True
except ImportError:  # pragma: no cover - depends on the environment
    HAVE_TK = False

NODE = shutil.which("node")

#: Text with a citation of every kind the extension reads by itself.
SAMPLE = (
    "The Court relied on Roe v. Wade, 410 U.S. 113, 153 (1973), and later "
    "on 410 U.S. at 164.  See also 42 U.S.C. § 1983(a); Fed. R. Civ. P. "
    "56(a); 29 C.F.R. § 1614.105(a)(1); U.S. Const. amend. XIV, § 1; 88 "
    "Stat. 1932; 88 Fed. Reg. 382; Hadley v. Baxendale, 156 Eng. Rep. 145 "
    "(1854); 8 S.E.C. 893, 915; Anderson v. Liberty Lobby, Inc., 477 U.S. "
    "242, 248 (1986); 2022 WL 2373418, at *12; Marbury v. Madison, 5 U.S. "
    "(1 Cranch) 137 (1803); the Fifth Amendment; Article III, § 2; "
    "Rule 404 of the Federal Rules of Evidence; 574 F.3d 1098, 1101 (9th "
    "Cir. 2009); 125 Yale L.J. 946 (2016)."
)


def run_node(script: str, payload) -> object:
    """Run *script* in Node with the extension's patterns.js and citations.js
    loaded and *payload* (JSON) on stdin; its stdout is JSON."""
    prelude = (
        "require(%r); require(%r);\n"
        "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
        % (str(EXTENSION / "src" / "patterns.js"),
           str(EXTENSION / "src" / "citations.js")))
    done = subprocess.run(
        [NODE, "-e", prelude + script], input=json.dumps(payload),
        capture_output=True, text=True, timeout=60, check=False)
    if done.returncode:
        raise AssertionError(f"node failed: {done.stderr}")
    return json.loads(done.stdout)


# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------

class _Bridge:
    """A bridge on a free port, and the requests it has handed on."""

    def __init__(self, port=0):
        self.opened = []
        self.bridge = browser_bridge.BrowserBridge(self.opened.append,
                                                   port=port)
        self.bridge.start()
        if not self.bridge.wait_bound(10):
            raise AssertionError("the bridge never bound its port")

    @property
    def port(self):
        return self.bridge.port

    def request(self, path, body=None, *, method=None, headers=None,
                host=None):
        """(status, parsed JSON or raw bytes, response headers)."""
        h = {"X-GetCases": "1"}
        h.update(headers or {})
        if host is not None:
            h["Host"] = host
        data = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}", data=data, headers=h,
            method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=30) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw), dict(resp.headers)
        except urllib.error.HTTPError as err:
            return err.code, err.read(), dict(err.headers)

    def close(self):
        self.bridge.close()


class BridgeSecurityTests(unittest.TestCase):
    """Only the extension may use the server."""

    @classmethod
    def setUpClass(cls):
        cls.b = _Bridge()

    @classmethod
    def tearDownClass(cls):
        cls.b.close()

    def test_the_extension_is_answered(self):
        status, body, _ = self.b.request("/status")
        self.assertEqual(status, 200)
        self.assertEqual(body["app"], "GetCases")
        self.assertEqual(body["api"], browser_bridge.API_VERSION)

    def test_an_extension_origin_is_answered(self):
        for origin in ("chrome-extension://abcdef", "moz-extension://1234"):
            status, _body, _ = self.b.request("/status",
                                              headers={"Origin": origin})
            self.assertEqual(status, 200, origin)

    def test_a_request_without_the_header_is_refused(self):
        status, _body, _ = self.b.request("/status",
                                          headers={"X-GetCases": ""})
        self.assertEqual(status, 403)
        status, _body, _ = self.b.request(
            "/open", {"text": "42 U.S.C. § 1983"}, headers={"X-GetCases": "0"})
        self.assertEqual(status, 403)
        self.assertEqual(self.b.opened, [])

    def test_a_refusal_arrives_however_much_body_came_with_it(self):
        # Answered over a body left unread, the refusal was often lost on
        # Windows: the connection was reset as it closed, and the client saw
        # "connection aborted" instead.  So the body is read first.
        body = {"text": "42 U.S.C. § 1983. " * 600}
        for _ in range(25):
            self.assertEqual(self.b.request(
                "/open", body, headers={"X-GetCases": "0"})[0], 403)
            self.assertEqual(self.b.request("/nothing", body)[0], 404)
        self.assertEqual(self.b.opened, [])

    def test_a_web_page_is_refused(self):
        # A page can send the header only after a CORS preflight, which is
        # refused below; and a request that says it comes from a page is
        # refused outright.
        status, _body, _ = self.b.request(
            "/open", {"text": "42 U.S.C. § 1983"},
            headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertEqual(self.b.opened, [])

    def test_the_preflight_is_refused_without_cors_headers(self):
        status, _body, headers = self.b.request("/open", method="OPTIONS")
        self.assertEqual(status, 403)
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_no_answer_carries_cors_headers(self):
        _status, _body, headers = self.b.request("/status")
        self.assertNotIn("Access-Control-Allow-Origin", headers)

    def test_dns_rebinding_is_refused(self):
        # evil.example resolved to 127.0.0.1: its page is "same-origin" with
        # the server, but its requests name evil.example as their host.
        status, _body, _ = self.b.request(
            "/status", host=f"evil.example:{self.b.port}")
        self.assertEqual(status, 403)
        status, _body, _ = self.b.request(
            "/status", host=f"localhost:{self.b.port}")
        self.assertEqual(status, 200)

    def test_unknown_paths_and_bad_bodies(self):
        self.assertEqual(self.b.request("/nothing")[0], 404)
        self.assertEqual(self.b.request("/open", [1, 2])[0], 400)
        self.assertEqual(self.b.request("/open", {})[0], 400)
        self.assertEqual(self.b.request("/detect", {"text": 5})[0], 400)


class BridgeOpenTests(unittest.TestCase):
    def setUp(self):
        self.b = _Bridge()

    def tearDown(self):
        self.b.close()

    def test_a_link_the_app_detected_comes_back_as_its_action(self):
        status, body, _ = self.b.request("/open", {
            "kind": "cite", "value": "410 U.S. 113@153",
            "text": "Roe v. Wade, 410 U.S. 113, 153 (1973)"})
        self.assertEqual((status, body), (200, {"ok": True}))
        self.assertEqual(self.b.opened, [{
            "kind": "cite", "value": "410 U.S. 113@153",
            "text": "Roe v. Wade, 410 U.S. 113, 153 (1973)"}])

    def test_text_alone_is_enough(self):
        self.b.request("/open", {"text": "Roe v. Wade"})
        self.assertEqual(self.b.opened, [{"text": "Roe v. Wade"}])

    def test_a_second_app_takes_the_port_once_the_first_lets_go(self):
        # A newer GetCases starts while the older still holds the port; the
        # older steps back (single_instance), and the newer gets it.
        newer = browser_bridge.BrowserBridge(Mock(), port=self.b.port)
        newer.start()
        try:
            self.assertFalse(newer.wait_bound(0.6))
            self.b.close()
            self.assertTrue(newer.wait_bound(10))
        finally:
            newer.close()


class BridgeErrandTests(unittest.TestCase):
    """Pages the app asks the extension to open out of the reader's sight:
    the extension waits for one (GET /errand), and says how it went (POST
    /errand)."""

    def setUp(self):
        p = patch.object(browser_bridge, "ERRAND_POLL", 0.3)
        p.start()
        self.addCleanup(p.stop)
        self.b = _Bridge()
        self.addCleanup(self.b.close)
        self.bridge = self.b.bridge

    def ask(self, browser="Edge"):
        status, body, _ = self.b.request(f"/errand?browser={browser}")
        self.assertEqual(status, 200)
        return body["errand"]

    def test_none_comes_back_empty_after_a_while(self):
        started = time.monotonic()
        self.assertIsNone(self.ask())
        self.assertGreaterEqual(time.monotonic() - started, 0.25)

    def test_an_errand_waiting_is_taken_at_once(self):
        errand = self.bridge.errand("https://scholar.google.com/x", "Edge")
        self.assertEqual(self.ask(), {"id": errand.id,
                                      "url": "https://scholar.google.com/x"})
        self.assertEqual((errand.state, errand.taken_by), ("taken", "Edge"))
        self.assertIsNone(self.ask())               # taken once only

    def test_one_asked_for_while_the_extension_waits(self):
        got = []
        asking = threading.Thread(target=lambda: got.append(self.ask()))
        with patch.object(browser_bridge, "ERRAND_POLL", 5.0):
            asking.start()
            time.sleep(0.2)
            self.assertEqual(self.bridge.listening(), ["Edge"])
            errand = self.bridge.errand("https://example.com/", "Edge")
            asking.join(5)
        self.assertEqual(got, [{"id": errand.id, "url": "https://example.com/"}])

    def test_only_the_browser_it_is_for_takes_it(self):
        errand = self.bridge.errand("https://example.com/", "Chrome")
        self.assertIsNone(self.ask("Edge"))
        self.assertEqual(self.ask("Chrome")["id"], errand.id)
        anyone = self.bridge.errand("https://example.com/")
        self.assertEqual(self.ask("Edge")["id"], anyone.id)

    def test_what_the_extension_reports(self):
        events = []
        errand = self.bridge.errand("https://example.com/", "Edge",
                                    on_event=events.append)
        self.ask()
        with patch.object(browser_bridge, "allow_foreground") as allow:
            for event in ("opened", "show", "done"):
                status, body, _ = self.b.request(
                    "/errand", {"id": errand.id, "event": event})
                self.assertEqual((status, body), (200, {"ok": True}))
        # Before the browser comes to the front, the app lets it.
        allow.assert_called_once_with()
        self.assertEqual(events, ["taken", "opened", "shown", "done"])
        self.assertEqual(errand.state, "done")
        # Finished, it stays so.
        self.b.request("/errand", {"id": errand.id, "event": "closed"})
        self.assertEqual(errand.state, "done")

    def test_closed_by_the_reader(self):
        errand = self.bridge.errand("https://example.com/", "Edge")
        self.ask()
        self.b.request("/errand", {"id": errand.id, "event": "closed"})
        self.assertEqual(errand.state, "closed")
        self.assertTrue(errand.wait_until(("done",), 0) is False)

    def test_bad_reports(self):
        self.assertEqual(self.b.request(
            "/errand", {"id": "nope", "event": "done"})[1], {"ok": False})
        self.assertEqual(self.b.request(
            "/errand", {"id": "nope", "event": "explode"})[0], 400)

    def hang_up_while_held(self, browser="Chrome"):
        """Ask for an errand as the extension does, and hang up while the
        request is held -- as a browser quitting does."""
        sock = socket.create_connection(("127.0.0.1", self.b.port), timeout=5)
        sock.sendall((f"GET /errand?browser={browser} HTTP/1.1\r\n"
                      f"Host: 127.0.0.1:{self.b.port}\r\n"
                      "X-GetCases: 1\r\n\r\n").encode("ascii"))
        for _ in range(100):
            if self.bridge.listening() == [browser]:
                break
            time.sleep(0.02)
        self.assertEqual(self.bridge.listening(), [browser])
        sock.close()

    def test_a_request_hung_up_on_takes_no_errand(self):
        with patch.object(browser_bridge, "ERRAND_POLL", 5.0):
            self.hang_up_while_held()
            time.sleep(browser_bridge._ALIVE_CHECK + 0.3)
            errand = self.bridge.errand("https://scholar.google.com/x", "Chrome")
            time.sleep(browser_bridge._ALIVE_CHECK + 0.3)
            self.assertEqual(errand.state, "queued")
            # The extension, asking again, gets it.
            self.assertEqual(self.ask("Chrome")["id"], errand.id)
        self.assertEqual(errand.state, "taken")

    def test_one_hung_up_on_is_no_longer_waiting(self):
        with patch.object(browser_bridge, "ERRAND_POLL", 5.0):
            self.hang_up_while_held()
            deadline = time.monotonic() + 3
            while (self.bridge._polling.get("Chrome") and
                   time.monotonic() < deadline):
                time.sleep(0.05)
            self.assertEqual(self.bridge._polling.get("Chrome"), 0)

    def test_one_taken_but_not_sent_goes_back_for_another(self):
        events = []
        errand = self.bridge.errand("https://scholar.google.com/x", "Chrome",
                                    on_event=events.append)
        self.ask("Chrome")
        self.bridge._untake(errand)
        self.assertEqual((errand.state, errand.taken_by), ("queued", ""))
        self.assertEqual(self.ask("Chrome")["id"], errand.id)
        self.assertEqual(events, ["taken", "queued", "taken"])
        # Only a taken one goes back.
        self.b.request("/errand", {"id": errand.id, "event": "opened"})
        self.bridge._untake(errand)
        self.assertEqual(errand.state, "opened")

    def test_withdrawn_only_while_no_extension_has_it(self):
        waiting = self.bridge.errand("https://example.com/a", "Chrome")
        self.assertTrue(self.bridge.cancel(waiting))
        self.assertEqual(waiting.state, "cancelled")
        self.assertIsNone(self.ask("Chrome"))
        taken = self.bridge.errand("https://example.com/b", "Chrome")
        self.ask("Chrome")
        self.assertFalse(self.bridge.cancel(taken))
        self.assertEqual(taken.state, "taken")

    def test_listening_only_while_it_asks(self):
        self.assertEqual(self.bridge.listening(), [])
        self.ask("Chrome")
        self.assertEqual(self.bridge.listening(), ["Chrome"])
        with patch.object(browser_bridge, "_LISTENING_GRACE", 0.0):
            self.assertEqual(self.bridge.listening(), [])

    def test_closing_the_bridge_answers_the_waiting_extension(self):
        got = []
        with patch.object(browser_bridge, "ERRAND_POLL", 30.0):
            asking = threading.Thread(target=lambda: got.append(
                self.bridge._take_errand("Edge", 30.0)))
            asking.start()
            time.sleep(0.2)
            started = time.monotonic()
            self.bridge.close()
            asking.join(5)
        self.assertEqual(got, [None])
        self.assertLess(time.monotonic() - started, 3)

    def test_only_the_extension_may_wait_for_one(self):
        status, _body, _ = self.b.request("/errand?browser=Edge",
                                          headers={"X-GetCases": ""})
        self.assertEqual(status, 403)
        status, _body, _ = self.b.request(
            "/errand?browser=Edge", headers={"Origin": "https://evil.example"})
        self.assertEqual(status, 403)


class BridgeDetectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b = _Bridge()

    @classmethod
    def tearDownClass(cls):
        cls.b.close()

    def detect(self, text, italic=None):
        status, body, _ = self.b.request("/detect",
                                         {"text": text, "italic": italic})
        self.assertEqual(status, 200)
        return body["links"]

    def test_it_reads_with_the_apps_detector(self):
        links = self.detect(SAMPLE)
        got = [(l["kind"], l["value"]) for l in links]
        want = [a for _s, _e, a in citations.detect_links(SAMPLE)]
        self.assertEqual(got, [tuple(a) for a in want])
        roe = links[0]
        self.assertEqual(SAMPLE[roe["start"]:roe["end"]],
                         "Roe v. Wade, 410 U.S. 113, 153 (1973)")
        self.assertEqual(roe["category"], "case")
        self.assertEqual(roe["label"], "410 U.S. 113, 153")
        self.assertEqual(roe["url"], browser_links.browser_url(
            ("cite", "410 U.S. 113@153")))

    def test_offsets_count_as_javascript_does(self):
        # An emoji is one character to Python and two to JavaScript.
        text = "😀😀 See 42 U.S.C. § 1983."
        (link,) = self.detect(text)
        utf16 = text.encode("utf-16-le")
        self.assertEqual(
            utf16[link["start"] * 2:link["end"] * 2].decode("utf-16-le"),
            "42 U.S.C. § 1983")

    def test_italics_say_where_a_case_name_is(self):
        text = "The rule in Smith v. Jones, 306 Md. 556, 560 (1986) holds."
        start = text.index("Smith")
        end = text.index(",", start)
        (link,) = self.detect(text, italic=[[start, end]])
        self.assertEqual(text[link["start"]:link["end"]],
                         "Smith v. Jones, 306 Md. 556, 560 (1986)")

    def test_labels(self):
        labels = [l["label"] for l in self.detect(SAMPLE)]
        for want in ("42 U.S.C. § 1983(a)", "29 C.F.R. § 1614.105(a)(1)",
                     "U.S. Const. amend. XIV, § 1",
                     "U.S. Const. art. III, § 2", "Fed. R. Civ. P. 56(a)",
                     "8 S.E.C. 893, 915 (1941)"):
            self.assertIn(want, labels)
        # "the Fifth Amendment" is prose, not a citation of it.
        self.assertNotIn("U.S. Const. amend. V", labels)

    def test_an_english_citation_names_the_case_it_opens(self):
        # The original report's citation does not say the English Reports
        # is where it goes: its label does.
        text = ("Wellesley v. Duke of Beaufort [1831] 2 Russ. & M. 639, 39 "
                "Eng. Rep. 538 (Ch).")
        links = self.detect(text)
        self.assertEqual(
            [(l["kind"], text[l["start"]:l["end"]]) for l in links],
            [("engrep", "2 Russ. & M. 639"), ("engrep", "39 Eng. Rep. 538")])
        for link in links:
            self.assertIn("Wellesley", link["label"])
            self.assertTrue(link["label"].endswith("39 E.R. 538"))


class Utf16Tests(unittest.TestCase):
    def test_round_trip(self):
        text = "a😀b𝒜c"
        offsets = browser_bridge.utf16_offsets(text)
        self.assertEqual(offsets, [0, 1, 3, 4, 6, 7])
        for i in range(len(text) + 1):
            self.assertEqual(browser_bridge._from_utf16(offsets, offsets[i]), i)

    def test_plain_text_needs_no_table(self):
        self.assertIsNone(browser_bridge.utf16_offsets("§ 1983 — ¶ 4"))


# ---------------------------------------------------------------------------
# Web pages
# ---------------------------------------------------------------------------

class BrowserUrlTests(unittest.TestCase):
    """Where a citation opens when GetCases is not running."""

    def url(self, kind, value, text=""):
        return browser_links.browser_url((kind, value), text)

    def test_a_supreme_court_case_goes_to_its_official_scan(self):
        self.assertEqual(
            self.url("cite", "410 U.S. 113@153"),
            "https://tile.loc.gov/storage-services/service/ll/usrep/"
            "usrep410/usrep410113/usrep410113.pdf")
        self.assertEqual(
            self.url("cite", "550 U.S. 544"),
            "https://www.govinfo.gov/content/pkg/USREPORTS-550/pdf/"
            "USREPORTS-550-544.pdf")
        # The early reporters are the U.S. Reports' first volumes.
        self.assertEqual(self.url("cite", "1 Cranch 137"),
                         self.url("cite", "5 U.S. 137"))

    def test_other_cases_go_to_google_scholar_s_case_law(self):
        # Without as_sdt Scholar searches articles, and finds law reviews.
        for cite in ("574 F.3d 1098@1101", "600 U.S. 1", "2022 WL 2373418@12"):
            with self.subTest(cite=cite):
                url = self.url("cite", cite)
                self.assertTrue(url.startswith(
                    "https://scholar.google.com/scholar?hl=en&as_sdt=2006&q="),
                    url)
        self.assertTrue(self.url("cite", "574 F.3d 1098@1101").endswith(
            "q=%22574%20F.3d%201098%22"))

    def test_statutes_go_to_their_official_pages(self):
        self.assertEqual(
            self.url("usc", "42:1983:a"),
            "https://uscode.house.gov/us/usc/t42/s1983/")
        self.assertEqual(self.url("cfr", "29:1614.105:a,1"),
                         "https://www.ecfr.gov/current/title-29/"
                         "section-1614.105")
        self.assertEqual(self.url("rule", "fre:404:b"),
                         "https://www.law.cornell.edu/rules/fre/rule_404")
        self.assertEqual(self.url("const", "amend:14:1"),
                         "https://constitution.congress.gov/constitution/"
                         "amendment-14/")
        self.assertEqual(self.url("const", "art:3:2"),
                         "https://constitution.congress.gov/constitution/"
                         "article-3/")
        self.assertEqual(self.url("const", "pmbl:0:"),
                         "https://constitution.congress.gov/constitution/"
                         "preamble/")
        self.assertTrue(self.url("statestat", "ca-pen:187:").startswith(
            "https://leginfo.legislature.ca.gov/"))

    def test_link_outs_keep_their_address(self):
        for kind in ("browse", "statpdf", "frpdf"):
            self.assertEqual(self.url(kind, "https://example.gov/x"),
                             "https://example.gov/x")

    def test_the_rest_as_the_app_right_click_had_them(self):
        spec = json.dumps({"docket": "26A139", "date": "2026-08-24"})
        self.assertEqual(
            self.url("scotus", spec),
            "https://www.supremecourt.gov/docket/docketfiles/html/public/"
            "26A139.html")
        recap = self.url("recap", json.dumps(
            {"docket": "12-6371", "court": "njd", "date": "2024-03-28"}))
        self.assertIn("docket_number=12-6371", recap)
        self.assertIn("court=njd", recap)
        self.assertTrue(self.url("engrep", "156:145@151").startswith(
            "https://www.commonlii.org/uk/cases/EngR/"))
        self.assertTrue(self.url("mystery", "x", "some text").startswith(
            "https://www.google.com/search?q=some%20text"))

    @unittest.skipUnless(HAVE_TK, "tkinter not installed")
    def test_the_apps_right_click_opens_the_same_page(self):
        import open_links
        with patch.object(webbrowser, "open") as browse:
            open_links.open_citation_in_browser(("usc", "42:1983:"))
        browse.assert_called_once_with(self.url("usc", "42:1983:"))


class CaseScanTests(unittest.TestCase):
    """Where a case's scan is, from its citation alone: the pages a click
    tries, in order, before Google Scholar (browser_links.case_urls)."""

    LOC = ("https://tile.loc.gov/storage-services/service/ll/usrep/"
           "usrep{0:03d}/usrep{0:03d}{1:03d}/usrep{0:03d}{1:03d}.pdf")
    GPO = ("https://www.govinfo.gov/content/pkg/USREPORTS-{0}/pdf/"
           "USREPORTS-{0}-{1}.pdf")

    def scans(self, cite):
        urls = browser_links.case_urls(cite)
        self.assertEqual(urls[-1], browser_links.scholar_case_url(cite))
        return urls[:-1]

    def test_the_us_reports_as_the_app_routes_them(self):
        # The Library's scan first through 501, GPO's after, the Library's
        # as a second through 542; volume 1 is the Library's alone.
        self.assertEqual(self.scans("410 U.S. 113@153"),
                         [self.LOC.format(410, 113), self.GPO.format(410, 113)])
        self.assertEqual(self.scans("520 U.S. 1"),
                         [self.GPO.format(520, 1), self.LOC.format(520, 1)])
        self.assertEqual(self.scans("550 U.S. 544"), [self.GPO.format(550, 544)])
        self.assertEqual(self.scans("1 U.S. 1"), [self.LOC.format(1, 1)])
        # Past the volumes GovInfo is known to have, still worth asking.
        self.assertEqual(self.scans("600 U.S. 1"), [self.GPO.format(600, 1)])

    def test_the_early_reporters_by_their_us_volumes(self):
        for cite, vol in (("1 Cranch 137", 5), ("3 Dall. 386", 3),
                          ("4 Wheat. 316", 17), ("18 How. 272", 59),
                          ("2 Black 635", 67), ("21 Wall. 162", 88),
                          ("1 Otto 1", 91)):
            with self.subTest(cite=cite):
                page = int(cite.rsplit(" ", 1)[1])
                self.assertEqual(self.scans(cite)[0],
                                 self.LOC.format(vol, page))
        # A volume past the reporter's run is no U.S. Reports volume.
        self.assertFalse(self.scans("25 How. 1")[0].startswith(
            "https://tile.loc.gov/"))

    def test_other_reporters_at_the_caselaw_access_project(self):
        cap = "https://static.case.law/{}/{}/case-pdfs/{:04d}-01.pdf".format
        self.assertEqual(self.scans("201 F. 20@24"), [cap("f", 201, 20)])
        self.assertEqual(self.scans("253 Mass. 122@129"),
                         [cap("mass", 253, 122)])
        self.assertEqual(self.scans("100 F. Supp. 2d 8"),
                         [cap("f-supp-2d", 100, 8)])
        # CAP's own name for the New York Reports' second series.
        self.assertEqual(self.scans("10 N.Y.2d 100"), [cap("ny-2d", 10, 100)])
        # A state's reporter renumbered into its official series is filed
        # under the series.
        self.assertEqual(self.scans("19 Pick. 234")[0], cap("mass", 36, 234))

    def test_no_scan_for_an_online_database_number(self):
        self.assertEqual(self.scans("2022 WL 2373418@12"), [])
        self.assertEqual(self.scans("2019 U.S. Dist. LEXIS 1234"), [])

    @unittest.skipUnless(HAVE_TK, "tkinter not installed")
    def test_the_same_scans_the_app_opens(self):
        for rep in ("F.", "F.2d", "F. Supp. 2d", "F. App'x", "N.E.2d",
                    "N. E.", "Cal. App. 4th", "So. 2d", "N.Y.2d", "Wash. 2d",
                    "Johns. Ch.", "Pa.", "Okla. Crim.", "Ct. Cl."):
            with self.subTest(rep=rep):
                self.assertEqual(browser_links.case_law_slug(rep),
                                 case_law_files.slugify_reporter(rep))
        for cite in ("1 Cranch 137", "18 How. 272", "21 Wall. 162",
                     "1 Otto 1", "3 Dall. 386"):
            with self.subTest(cite=cite):
                m = re.fullmatch(r"(\d+) (.+) (\d+)", cite)
                vol = browser_links.us_reports_volume(int(m[1]), m[2])
                self.assertEqual(f"{vol} U.S. {m[3]}",
                                 cite_forms.us_reports_cite(cite))
        for vol, page in ((5, 137), (410, 113), (542, 692), (550, 544)):
            cite = f"{vol} U.S. {page}"
            app = [us_reports_scans.us_reports_loc_url(cite),
                   (us_reports_scans.us_reports_govinfo_url(cite) or (None, None))[1]]
            with self.subTest(cite=cite):
                # The same files: the Library's under its CDN's other name.
                ours = {u.split("/usrep/")[-1] if "loc.gov" in u else u
                        for u in browser_links.us_reports_pdf_urls(vol, page)}
                self.assertEqual(
                    ours, {u.split("/usrep/")[-1] if "loc.gov" in u else u
                           for u in app if u})


# ---------------------------------------------------------------------------
# The patterns the extension reads with when the app is not running
# ---------------------------------------------------------------------------

class PatternExportTests(unittest.TestCase):
    def test_patterns_js_is_up_to_date(self):
        on_disk = export_patterns.OUTPUT.read_text(encoding="utf-8")
        self.assertEqual(
            on_disk, export_patterns.render(),
            "browser_extension/src/patterns.js is out of date: run "
            "python export_extension_patterns.py")

    def test_named_groups_and_verbose_mode(self):
        source, flags = export_patterns.to_js(
            r"""(?P<vol> \d+ )   # the volume
                \s+ [ ]? (?P=vol)""", re.VERBOSE | re.IGNORECASE)
        self.assertEqual(source, r"(?<vol>\d+)\s+[ ]?\k<vol>")
        self.assertEqual(flags, "i")

    def test_a_case_sensitive_group_in_a_case_blind_pattern(self):
        # JavaScript before Chrome 125 (and Node 22) has no (?-i:…): the
        # pattern loses its i flag and spells its other letters both ways.
        source, flags = export_patterns.to_js(r"amend\.?\s*(?-i:[IVX]+)",
                                              re.IGNORECASE)
        self.assertEqual(flags, "")
        self.assertEqual(source,
                         r"[aA][mM][eE][nN][dD]\.?\s*(?:[IVX]+)")

    def test_python_only_syntax(self):
        self.assertEqual(export_patterns.to_js(r"\Aa{,3}\Z", 0),
                         ("^a{0,3}$", ""))

    @unittest.skipUnless(NODE, "node not installed")
    def test_each_pattern_matches_what_it_matches_in_python(self):
        corpus = SAMPLE + "\n" + "\n".join(
            p.read_text(encoding="utf-8", errors="replace")
            for p in sorted((ROOT / "test_data").glob("*.html")))
        want = {name: [[m.start(), m.end()] for m in rx.finditer(corpus)]
                for name, rx in export_patterns.patterns().items()}
        got = run_node(
            "const out = {};\n"
            "for (const [k, v] of Object.entries(GetCasesPatterns.patterns)) {\n"
            "  const re = new RegExp(v.source, v.flags + 'g');\n"
            "  out[k] = [...input.matchAll(re)].map(m => [m.index, m.index + m[0].length]);\n"
            "}\nprocess.stdout.write(JSON.stringify(out));", corpus)
        # The corpus is all Basic Multilingual Plane, where Python's and
        # JavaScript's offsets agree.
        self.assertTrue(all(ord(c) <= 0xFFFF for c in corpus))
        for name in want:
            self.assertEqual(got[name], want[name], name)
        self.assertGreater(len(want["caseCite"]), 100)


@unittest.skipUnless(NODE, "node not installed")
class FallbackReaderTests(unittest.TestCase):
    """citations.js: the extension reading a page without the app."""

    @classmethod
    def setUpClass(cls):
        cls.links = run_node(
            "process.stdout.write(JSON.stringify(GetCasesCitations.detect(input)));",
            SAMPLE)

    def found(self):
        return [(SAMPLE[l["start"]:l["end"]], l["kind"], l["value"])
                for l in self.links]

    def test_what_it_links(self):
        found = self.found()
        for want in [
            ("410 U.S. 113, 153 (1973)", "cite", "410 U.S. 113@153"),
            ("410 U.S. at 164", "cite", "410 U.S. 113@164"),
            ("42 U.S.C. § 1983(a)", "usc", "42:1983:a"),
            ("Fed. R. Civ. P. 56(a)", "rule", "frcp:56:a"),
            ("29 C.F.R. § 1614.105(a)(1)", "cfr", "29:1614.105:a,1"),
            ("U.S. Const. amend. XIV, § 1", "const", "amend:14:1"),
            ("88 Stat. 1932", "statpdf",
             "https://www.govinfo.gov/link/statute/88/1932"),
            ("88 Fed. Reg. 382", "frpdf",
             "https://www.govinfo.gov/link/fr/88/382?link-type=pdf"),
            ("156 Eng. Rep. 145", "engrep", "156:145"),
            ("8 S.E.C. 893, 915", "sec", '{"page":893,"pin":915,"vol":8}'),
            ("5 U.S. (1 Cranch) 137 (1803)", "cite", "5 U.S. 137"),
            ("Article III, § 2", "const", "art:3:2"),
            ("Rule 404 of the Federal Rules of Evidence", "rule", "fre:404:"),
            ("574 F.3d 1098, 1101 (9th Cir. 2009)", "cite",
             "574 F.3d 1098@1101"),
        ]:
            self.assertIn(want, found)
        # A law review is cited like a reporter, but is none.
        self.assertFalse(any("Yale" in text for text, _k, _v in found))
        # "the Fifth Amendment" names a provision; it does not cite it.
        self.assertFalse(any("Fifth" in text for text, _k, _v in found))
        # A WL number with neither docket nor court: nothing finds it.
        self.assertFalse(any("WL" in text for text, _k, _v in found))

    def test_citations_with_no_reporter_or_no_periods(self):
        text = ("See People v. Johnson, 2021 IL 125738, ¶ 28; State v. Sax, "
                "2015-Ohio-77; Bruno v. Milwaukee County, 2003 WI 28, ¶ 6, "
                "260 Wis. 2d 633; Roe v. Doe, 2005 S.D. 10; 340 Or 551; "
                "5 OR 6; affd 87 NY2d 530.")
        links = run_node(
            "process.stdout.write(JSON.stringify("
            "GetCasesCitations.detect(input)));", text)
        found = [(text[l["start"]:l["end"]], l["value"]) for l in links]
        self.assertEqual(found, [
            ("2021 IL 125738", "2021 IL 125738"),
            ("2015-Ohio-77", "2015 Ohio 77"),
            ("2003 WI 28", "260 Wis. 2d 633"),
            ("260 Wis. 2d 633", "260 Wis. 2d 633"),
            ("2005 S.D. 10", "2005 S.D. 10"),
            ("340 Or 551", "340 Or 551"),
            ("87 NY2d 530", "87 NY2d 530")])
        self.assertNotIn("case.law", links[1]["url"])

    def test_the_same_actions_as_the_app(self):
        # Where both read a citation, they mean the same thing by it: the
        # app opens a link the extension found exactly as one it found.
        app = {tuple(a) for _s, _e, a in citations.detect_links(SAMPLE)}
        for _text, kind, value in self.found():
            if kind == "sec":
                continue        # the app pins it through its page index
            self.assertIn((kind, value), app)

    def test_the_same_web_pages_as_the_app(self):
        for link in self.links:
            if link["kind"] in ("sec", "engrep"):
                continue        # the app's index names the exact page
            self.assertEqual(
                link["url"],
                browser_links.browser_url((link["kind"], link["value"]),
                                          SAMPLE[link["start"]:link["end"]]),
                link)

    def test_pages_without_citations_are_not_read(self):
        self.assertEqual(run_node(
            "process.stdout.write(JSON.stringify([\n"
            "  GetCasesCitations.mightHaveCitations(input[0]),\n"
            "  GetCasesCitations.mightHaveCitations(input[1])]));",
            ["Lunch at noon; the meeting moved to room 12.", SAMPLE]),
            [False, True])

    def test_links_to_legal_sites(self):
        urls = [
            "https://supreme.justia.com/cases/federal/us/410/113/",
            "https://www.courtlistener.com/c/F.%203d/574/1098/",
            "https://www.law.cornell.edu/supremecourt/text/347/483",
            "https://www.law.cornell.edu/uscode/text/42/1983",
            "https://www.law.cornell.edu/cfr/text/29/1614.105",
            "https://www.law.cornell.edu/rules/frcp/rule_56",
            "https://www.law.cornell.edu/constitution/amendmentxiv",
            "https://uscode.house.gov/view.xhtml?req=granuleid:"
            "USC-prelim-title18-section922&num=0&edition=prelim",
            "https://uscode.house.gov/us/usc/t42/s2000e-2/",
            "https://www.ecfr.gov/current/title-40/chapter-I/"
            "subchapter-I/part-261/section-261.4",
            "https://www.govinfo.gov/link/statute/88/1932",
            "https://cite.case.law/f3d/574/1098/",
            "https://tile.loc.gov/storage-services/service/ll/usrep/"
            "usrep410/usrep410113/usrep410113.pdf",
            "https://en.wikipedia.org/wiki/Roe_v._Wade",
            "https://example.com/42/1983",
        ]
        got = run_node(
            "process.stdout.write(JSON.stringify(input.map(u => {\n"
            "  const a = GetCasesCitations.actionForUrl(u);\n"
            "  return a && [a.kind, a.value]; })));", urls)
        self.assertEqual(got, [
            ["cite", "410 U.S. 113"],
            ["cite", "574 F.3d 1098"],
            ["cite", "347 U.S. 483"],
            ["usc", "42:1983:"],
            ["cfr", "29:1614.105:"],
            ["rule", "frcp:56:"],
            ["const", "amend:14:"],
            ["usc", "18:922:"],
            ["usc", "42:2000e-2:"],
            ["cfr", "40:261.4:"],
            ["statpdf", "https://www.govinfo.gov/link/statute/88/1932"],
            ["cite", "574 F.3d 1098"],
            ["cite", "410 U.S. 113"],
            None,
            None,
        ])


@unittest.skipUnless(NODE, "node not installed")
class FallbackCaseAndEnglishTests(unittest.TestCase):
    """citations.js without the app: a case's scans, and the original
    reports' citations beside the English Reports'."""

    def test_the_scans_a_click_tries_are_the_apps(self):
        cites = ["410 U.S. 113@153", "550 U.S. 544", "600 U.S. 1",
                 "1 Cranch 137", "18 How. 272", "25 How. 1", "201 F. 20@24",
                 "19 Pick. 234", "1 Sneed 5", "10 N.Y.2d 100",
                 "100 F. Supp. 2d 8", "2022 WL 2373418@12", "93 S. Ct. 705"]
        got = run_node(
            "process.stdout.write(JSON.stringify(input.map(c => "
            "[GetCasesCitations.caseUrls(c), "
            "GetCasesCitations.browserUrl('cite', c)])));", cites)
        self.assertEqual(
            got, [[browser_links.case_urls(c),
                   browser_links.browser_url(("cite", c))] for c in cites])

    def test_a_state_court_s_unpublished_opinion_is_not_linked(self):
        text = (
            "Smith v. Jones, No. A-1234-19, 2021 WL 123456, at *3 (N.J. Super. "
            "Ct. App. Div. Mar. 3, 2021); Smith, 2021 WL 123456, at *4; Kelly "
            "v. State, 2019 Tex. App. LEXIS 555 (Tex. App. Jan. 5, 2019); Moe "
            "v. Zoe, 2018 WL 999999 (N.D. Apr. 1, 2018); Hoe v. Poe, No. "
            "1:19-cv-1, 2020 U.S. Dist. LEXIS 1234 (N.D. Cal. Jan. 2, 2020); "
            "Care One, 2024 WL 1327972, at *7 (D.N.J. Mar. 28, 2024).")
        links = run_node(
            "process.stdout.write(JSON.stringify("
            "GetCasesCitations.detect(input)));", text)
        # Nor is a federal court's that names neither its docket nor its
        # whole caption ("Care One", a short form's party): RECAP has
        # nothing to find it by.
        self.assertEqual(
            [(l["kind"], json.loads(l["value"]).get("court")
              if l["kind"] == "recap" else l["value"]) for l in links],
            [("recap", "cand")])

    def test_a_year_alone_opens_the_docket(self):
        # The app's spec and the same search of RECAP's dockets.
        text = ("Foxtons, Inc. v. Cirri Germain Realty, No. 05-cv-1234, 2008 "
                "WL 465653, at *2 (D.N.J. 2008); Foxtons, 2008 WL 465653, at "
                "*3; Doe v. Roe, 2019 WL 123456 (S.D.N.Y. 2019).")
        links = run_node(
            "process.stdout.write(JSON.stringify("
            "GetCasesCitations.detect(input)));", text)
        self.assertEqual(
            [(l["kind"], l["value"]) for l in links],
            [a for _s, _e, a in citations.detect_links(text)])
        self.assertEqual([l["kind"] for l in links], ["recap", "recap"])
        for link in links:
            self.assertEqual(
                link["url"],
                browser_links.browser_url((link["kind"], link["value"])))
            self.assertIn("type=r&", link["url"])
            self.assertIn("docket_number=05-cv-1234", link["url"])
            self.assertIn("court=njd", link["url"])

    def test_a_federal_unpublished_opinion_opens_its_recap_search(self):
        # The app's RECAP spec, character for character, and the same
        # CourtListener search: by docket, by name where none is printed,
        # and a slip opinion cited by docket alone.
        import test_opening_brief_citations as briefs
        texts = [
            briefs.UnpublishedOpinionTests.STRING,
            briefs.UnpublishedOpinionTests.PROSE,
            "See Peninsula Pathology Assocs. v. Am. Int'l Indus., No. 23-1971 "
            "(4th Cir. Feb. 12, 2024); Pecos River Talc LLC v. Emory, 2025 WL "
            "1249947 (E.D. Va. Apr. 30, 2025).",
            "TABLE OF AUTHORITIES\nFederal Cases\nBarnes v. E-Systems, Inc., "
            "No. 4:90-cv-1, 1991 WL 11111 (S.D. Tex. Feb. 1, 1991) ..... 3",
            # A bankruptcy court's, in its own forms of docket and caption.
            briefs.BankruptcyCourtTests.BRIEF,
        ]
        got = run_node(
            "process.stdout.write(JSON.stringify(input.map(t => "
            "GetCasesCitations.detect(t).filter(l => l.kind === 'recap')"
            ".map(l => [l.value, l.url]))));", texts)
        want = [[[a[1], browser_links.browser_url(a, t[s:e])]
                 for s, e, a in citations.detect_links(t) if a[0] == "recap"]
                for t in texts]
        self.assertEqual(got, want)
        self.assertEqual(sum(map(len, want)), 18)

    def test_the_original_reports_open_the_reprint_s_case(self):
        # Bray, Prosecuting Contempt, nn. 16, 142, 149 and 176.
        text = ("Wellesley v. The Duke of Beaufort [1831] 2 Russ. & M. 639, "
                "39 Eng. Rep. 538 (Ch). Holderstaffe v. Saunders (1703) 6 "
                "Mod. 16, 90 Eng. Rep. 974 (KB). Rex v. Almon (1765) Wilm. "
                "243, 97 Eng. Rep. 94. Wellesley, 2 Russ. & M. at 655, 39 Eng. "
                "Rep. at 544. Hadley v. Baxendale (1854) 156 Eng. Rep. 145, "
                "151; 9 Ex. 341, 354; 8 S.E.C. 893.")
        links = run_node(
            "process.stdout.write(JSON.stringify("
            "GetCasesCitations.detect(input)));", text)
        found = [(text[l["start"]:l["end"]], l["kind"], l["value"])
                 for l in links]
        for want in [
            ("2 Russ. & M. 639", "engrep", "39:538"),
            ("6 Mod. 16", "engrep", "90:974"),
            ("Wilm. 243", "engrep", "97:94"),
            ("2 Russ. & M. at 655", "engrep", "39:538@544"),
            ("39 Eng. Rep. at 544", "engrep", "39:538@544"),
            ("156 Eng. Rep. 145, 151", "engrep", "156:145@151"),
            ("9 Ex. 341, 354", "engrep", "156:145@151"),
        ]:
            self.assertIn(want, found)
        # A string cite's next authority is not the English case.
        self.assertFalse(any(kind == "engrep" and "S.E.C." in t
                             for t, kind, _v in found))
        label = next(l["label"] for l in links
                     if text[l["start"]:l["end"]] == "2 Russ. & M. 639")
        self.assertEqual(label, "39 Eng. Rep. 538")
        # The same parallel citations the app reads.
        app = eng_rep.parallel_cites(text, [
            (s, e, spec) for s, e, spec in eng_rep.iter_cites(text)
            if not spec.startswith("n:") and "Eng" in text[s:e]])
        for s, e, spec in app:
            self.assertIn((text[s:e], "engrep", spec), found)


def us_code_missing():
    import us_code
    return us_code.SectionNotFound("uscode.house.gov: no such section")


# ---------------------------------------------------------------------------
# The U.S. Code, however a page writes it
# ---------------------------------------------------------------------------

#: How web pages write a U.S. Code citation, and the action each must open.
US_CODE_FORMS = [
    ("42 U.S.C. § 1983", "42:1983:"),
    ("42 U.S.C. §1983(a)", "42:1983:a"),
    ("42 U.S.C. § 1983", "42:1983:"),
    ("42 U.S.C.A. § 1983", "42:1983:"),
    ("42 U.S.C.S. § 1983", "42:1983:"),
    ("42 USC § 1983", "42:1983:"),
    ("5 USC 552(b)(6)", "5:552:b,6"),
    ("42 U.S. Code § 1983", "42:1983:"),
    ("42 U.S.C. 1983", "42:1983:"),
    ("42 U.S.C. sec. 1983", "42:1983:"),
    ("42 U.S.C. Section 1983", "42:1983:"),
    ("42 U.S.C. Sec. 1985(3)", "42:1985:3"),
    ("42 U. S. C. § 1983", "42:1983:"),
    ("26 U.S.C. § 5000A", "26:5000A:"),
]


class UsCodeFormsTests(unittest.TestCase):
    """Every way a page writes the Code opens the section — never a case
    lookup ("42 U.S.C. Section 1983" has a reporter's shape) and never
    nothing ("42 USC § 1983", "42 U.S. Code § 1983")."""

    def test_the_app_reads_them(self):
        for written, spec in US_CODE_FORMS:
            text = f"See {written}."
            with self.subTest(written=written):
                self.assertEqual(
                    [(text[s:e], a) for s, e, a in citations.detect_links(text)],
                    [(text[4:-1], ("usc", spec))])

    @unittest.skipUnless(NODE, "node not installed")
    def test_the_extension_reads_them_too(self):
        got = run_node(
            "process.stdout.write(JSON.stringify(input.map(t => {\n"
            "  const t2 = 'See ' + t + '.';\n"
            "  return GetCasesCitations.detect(t2).map(l => [t2.slice(l.start, l.end), l.kind, l.value]);\n"
            "})));", [w for w, _s in US_CODE_FORMS])
        for (written, spec), links in zip(US_CODE_FORMS, got):
            with self.subTest(written=written):
                self.assertEqual(links, [[written, "usc", spec]])

    def test_not_the_university_or_the_immigration_service(self):
        for text in ("USC 24, UCLA 21", "the 12 USCIS 400 forms",
                     "Doe v. USC, 123 F.3d 456 (9th Cir. 1997)"):
            with self.subTest(text=text):
                self.assertFalse(any(a[0] == "usc" for _s, _e, a
                                     in citations.detect_links(text)))


# ---------------------------------------------------------------------------
# The app's side
# ---------------------------------------------------------------------------

@unittest.skipUnless(HAVE_TK, "tkinter not installed")
class AppOpensWhatTheBrowserSendsTests(unittest.TestCase):
    def app(self):
        """The app's parts that a click opens something with."""
        app = Mock(spotlight=Mock(popup=None))
        app.typed_lookup = typed_lookup.TypedLookup(app)
        app.browser_clicks = browser_clicks.BrowserClicks(app)
        return app

    def test_a_detected_link_opens_as_a_brief_link_does(self):
        win = self.app()
        with patch.object(citation_opener, "follow_citation") as follow:
            win.browser_clicks.open({"kind": "cite", "value": "410 U.S. 113@153",
                                    "text": "Roe v. Wade,\n410 U.S. 113, 153"})
        follow.assert_called_once_with(
            win, win.root, ("cite", "410 U.S. 113@153"),
            win._status_var.set, snippet="Roe v. Wade, 410 U.S. 113, 153")
        self.assertGreater(win.browser_clicks._raise_until, time.monotonic())

    def test_only_the_kinds_of_link_the_app_has(self):
        win = self.app()
        with patch.object(citation_opener, "follow_citation") as follow:
            win.browser_clicks.open({"kind": "shell", "value": "rm -rf"})
            # A link-out opens a web page, never a file or a program.
            win.browser_clicks.open({"kind": "browse",
                                    "value": "file:///C:/Windows/calc.exe"})
            win.browser_clicks.open({"kind": "statpdf",
                                    "value": "javascript:alert(1)"})
        follow.assert_not_called()

    def test_a_citation_as_text_opens_as_typed_into_spotlight(self):
        win = self.app()
        with patch.object(win.typed_lookup, "open",
                          return_value=True) as lookup:
            win.browser_clicks.open({"text": "42 U.S.C. § 1983"})
        lookup.assert_called_once_with("42 U.S.C. § 1983")
        win.spotlight.search.assert_not_called()

    def test_other_text_is_searched_for_in_spotlight(self):
        win = self.app()
        with patch.object(win.typed_lookup, "open",
                          return_value=False):
            win.browser_clicks.open({"text": "Roe v. Wade"})
        win.spotlight.search.assert_called_once_with("Roe v. Wade")

    def test_the_lookup_reads_statutes_and_leaves_names(self):
        win = self.app()
        before = Mock()
        with patch.object(citation_opener, "open_statute_action") as opened:
            self.assertTrue(win.typed_lookup.open("42 USC 1983",
                                                   before_open=before))
        before.assert_called_once_with()
        self.assertEqual(opened.call_args[0][1], ("usc", "42:1983:"))
        with patch.object(typed_lookup, "only_case_cited",
                          return_value=None), \
                patch.object(typed_lookup, "parse_citation_line",
                             return_value=None):
            self.assertFalse(win.typed_lookup.open("Roe v. Wade"))

    def test_a_statute_says_why_it_cannot_open_and_falls_back_to_the_web(self):
        # The main window is usually hidden: a statute GetCases can't open
        # used to fail without a word, so the click seemed to do nothing.
        win = self.app()
        with patch.object(citation_opener, "open_statute_action") as opened, \
                patch.object(citation_opener, "follow_citation") as follow:
            win.browser_clicks.open({"kind": "usc", "value": "42:1983:",
                                    "text": "42 U.S.C. § 1983"})
        follow.assert_not_called()
        args, kwargs = opened.call_args
        self.assertEqual(args[1], ("usc", "42:1983:"))
        self.assertEqual(kwargs["on_missing"], win.tell_not_found)
        # uscode.house.gov didn't answer the app: its page opens instead.
        with patch.object(webbrowser, "open") as browse:
            kwargs["on_unreachable"]("Couldn't open 42 U.S.C. § 1983: "
                                     "uscode.house.gov: timed out")
        browse.assert_called_once_with(
            browser_links.browser_url(("usc", "42:1983:")))
        self.assertEqual(win.tell_not_found.call_args.args[0],
                         "GetCases couldn't reach uscode.house.gov for 42 "
                         "U.S.C. § 1983, so it is open in your browser "
                         "instead.")

    def test_a_missing_section_is_told_and_a_dead_source_reported(self):
        # fetch_statute_window: "no such section" goes to on_missing; the
        # source failing goes to on_unreachable when there is one.
        calls = []

        class Parent:
            def after(self, _ms, fn, *args):
                fn(*args)

        class Sync:
            def __init__(self, target, daemon=None):
                self.target = target

            def start(self):
                self.target()

        for exc, want in ((us_code_missing(), "missing"),
                          (RuntimeError("uscode.house.gov: timed out"),
                           "unreachable")):
            calls.clear()
            with patch.object(us_code, "load_section",
                              side_effect=exc), \
                    patch.object(threading, "Thread", Sync):
                citation_opener.fetch_statute_window(
                    Parent(), "usc", "42:99999:",
                    on_missing=lambda m: calls.append(("missing", m)),
                    on_unreachable=lambda m: calls.append(("unreachable", m)))
            self.assertEqual([k for k, _m in calls], [want])

    def test_requests_queued_off_the_tk_thread_open_on_it(self):
        clicks = self.app().browser_clicks
        clicks._requests = queue.SimpleQueue()
        clicks._requests.put({"text": "a"})
        clicks._requests.put({"text": "b"})
        with patch.object(clicks, "open") as opened:
            clicks._take_requests()
        self.assertEqual([c.args[0] for c in opened.call_args_list],
                         [{"text": "a"}, {"text": "b"}])
        clicks._app.root.after.assert_called_once_with(
            100, clicks._take_requests)


@unittest.skipUnless(HAVE_TK, "tkinter not installed")
class WindowComesForwardTests(unittest.TestCase):
    """A window opened from Chrome comes in front of it."""

    @classmethod
    def setUpClass(cls):
        try:
            cls.root = tkinter.Tk()
        except tkinter.TclError as exc:  # pragma: no cover - no display
            raise unittest.SkipTest(f"no display: {exc}")
        cls.root.withdraw()

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def app(self):
        return browser_clicks.BrowserClicks(
            Mock(root=self.root, spotlight=Mock(popup=None)))

    def mapped(self, win, top):
        with patch.object(browser_clicks, "bring_to_front") as front:
            win._window_opened(Mock(widget=top))
            self.root.update()
        return front

    def test_the_first_window_after_a_click(self):
        win = self.app()
        win._raise_until = time.monotonic() + 30
        top = tkinter.Toplevel(self.root)
        try:
            front = self.mapped(win, top)
            front.assert_called_once_with(top)
            # Only the first: the next window the reader opens is theirs.
            front = self.mapped(win, tkinter.Toplevel(self.root))
            front.assert_not_called()
        finally:
            top.destroy()

    def test_not_once_the_time_is_up(self):
        win = self.app()
        win._raise_until = time.monotonic() - 1
        top = tkinter.Toplevel(self.root)
        try:
            self.mapped(win, top).assert_not_called()
            self.assertEqual(win._raise_until, 0.0)
        finally:
            top.destroy()

    def test_not_without_a_click(self):
        win = self.app()
        top = tkinter.Toplevel(self.root)
        try:
            self.mapped(win, top).assert_not_called()
        finally:
            top.destroy()


@unittest.skipUnless(HAVE_TK, "tkinter not installed")
class BridgeLifetimeTests(unittest.TestCase):
    def app(self):
        return browser_clicks.BrowserClicks(
            Mock(hotkey=Mock(given_up=False)))

    def test_turned_off_in_settings(self):
        win = self.app()
        with patch.object(browser_clicks, "load_config",
                          return_value={"browser_extension": False}), \
                patch.object(browser_bridge, "BrowserBridge") as bridge:
            win.start()
        self.assertIsNone(win.bridge)
        bridge.assert_not_called()

    def test_on_by_default_on_the_configured_port(self):
        win = self.app()
        extension = scholar_extension
        with patch.object(browser_clicks, "load_config",
                          return_value={"browser_bridge_port": 31999}), \
                patch.object(browser_bridge, "BrowserBridge") as bridge, \
                patch.object(extension, "bridge", None), \
                patch.object(extension, "on_answered", None):
            win.start()
            self.assertIs(win.bridge, bridge.return_value)
            # Scholar's CAPTCHA can be put to the reader in their browser.
            self.assertIs(extension.bridge, bridge.return_value)
            win.stop()
            self.assertIsNone(extension.bridge)
        self.assertEqual(bridge.call_args.kwargs["port"], 31999)
        bridge.return_value.start.assert_called_once_with()
        # It takes what the extension hands over from a check passed in the
        # browser too.
        self.assertIs(bridge.call_args.kwargs["on_clearance"],
                      browser_clicks.take_clearance)
        self.assertIs(bridge.call_args.kwargs["on_page"],
                      extension.deliver_page)

    def test_what_the_extension_hands_over_goes_to_its_site_s_module(self):
        with patch.object(scholar_extension, "accept_clearance",
                          return_value={"ok": True}) as scholar, \
                patch.object(eng_rep_pdf, "accept_browser_clearance",
                             return_value=True) as commonlii:
            browser_clicks.take_clearance(
                {"url": "https://scholar.google.com/scholar?q=x"})
            browser_clicks.take_clearance(
                {"url": "https://www.commonlii.org/uk/cases/EngR/1854/296.html"})
        self.assertEqual(scholar.call_count, 1)
        self.assertEqual(commonlii.call_count, 1)

    def test_a_newer_getcases_gets_the_port(self):
        win = self.app()
        closing = threading.Event()
        bridge = Mock()
        bridge.close.side_effect = closing.set
        win.bridge = bridge
        win.stop()
        self.assertTrue(closing.wait(5))
        self.assertIsNone(win.bridge)
        # And, having stepped back, it does not take the port again.
        win._app.hotkey.given_up = True
        with patch.object(browser_bridge, "BrowserBridge") as made:
            win.start()
        self.assertIsNone(win.bridge)
        made.assert_not_called()


class ManifestTests(unittest.TestCase):
    def test_every_file_the_manifest_names_exists(self):
        manifest = json.loads((EXTENSION / "manifest.json").read_text(
            encoding="utf-8"))
        named = list(manifest["icons"].values())
        named += list(manifest["action"]["default_icon"].values())
        named.append(manifest["action"]["default_popup"])
        named.append(manifest["background"]["service_worker"])
        for script in manifest["content_scripts"]:
            named += script["js"] + script.get("css", [])
        for path in named:
            self.assertTrue((EXTENSION / path).is_file(), path)
        # The service worker loads the reader alongside itself.
        worker = (EXTENSION / manifest["background"]["service_worker"])
        for name in re.findall(r'"([\w.]+\.js)"', re.search(
                r"importScripts\(([^)]*)\)", worker.read_text()).group(1)):
            self.assertTrue((worker.parent / name).is_file(), name)

    def test_the_settings_load_before_whatever_reads_them(self):
        manifest = json.loads((EXTENSION / "manifest.json").read_text(
            encoding="utf-8"))
        (scripts,) = manifest["content_scripts"]
        self.assertEqual(scripts["js"][0], "src/settings.js")
        worker = (EXTENSION / "src" / "background.js").read_text(
            encoding="utf-8")
        self.assertIn('importScripts("settings.js"', worker)
        popup = (EXTENSION / "popup" / "popup.html").read_text(
            encoding="utf-8")
        self.assertLess(popup.index('src="../src/settings.js"'),
                        popup.index('src="popup.js"'))

    def test_the_default_port_is_the_apps(self):
        settings = (EXTENSION / "src" / "settings.js").read_text(
            encoding="utf-8")
        self.assertIn(f"port: {browser_bridge.DEFAULT_PORT}", settings)

    def test_chrome_will_read_every_file_as_utf_8(self):
        # Chrome refused the extension — "Could not load file
        # 'src/citations.js' for content script. It isn't UTF-8 encoded." —
        # over a U+FFFE and a U+FFFF written into its regular expressions as
        # the characters themselves: valid UTF-8 to Python, but Unicode
        # noncharacters, which Chrome's check turns away.  Written as escapes
        # ("￾") they mean the same and pass.
        nonchar = re.compile("[﷐-﷯￾￿]")
        for path in sorted(EXTENSION.rglob("*")):
            if (path.suffix not in (".js", ".mjs", ".json", ".html", ".css")
                    or "vendor" in path.parts):
                continue
            with self.subTest(path=str(path.relative_to(EXTENSION))):
                text = path.read_bytes().decode("utf-8")   # raises if not
                found = nonchar.search(text)
                self.assertIsNone(
                    found, found and f"U+{ord(found.group()):04X} at line "
                    f"{text.count(chr(10), 0, found.start()) + 1}")

    def test_the_pdf_viewer_may_run_its_image_decoders(self):
        # pdf.js decodes a scan's JBIG2 and CCITT images (the Library of
        # Congress's U.S. Reports, static.case.law's reports) with
        # WebAssembly, which an extension page may not run unless its policy
        # says so: the scans opened as blank pages over their OCR text.
        manifest = json.loads((EXTENSION / "manifest.json").read_text(
            encoding="utf-8"))
        policy = manifest["content_security_policy"]["extension_pages"]
        self.assertIn("'wasm-unsafe-eval'", policy)
        self.assertIn("script-src 'self'", policy)
        wasm = EXTENSION / "vendor" / "pdfjs" / "wasm"
        for decoder in ("jbig2.wasm", "openjpeg.wasm", "qcms_bg.wasm"):
            self.assertTrue((wasm / decoder).is_file(), decoder)
        viewer = (EXTENSION / "pdf" / "viewer.js").read_text(encoding="utf-8")
        self.assertIn('wasmUrl: VENDOR + "wasm/"', viewer)


@unittest.skipUnless(NODE, "node not installed")
class SitesLeftAloneTests(unittest.TestCase):
    """src/settings.js: the sites the extension leaves alone."""

    def run_settings(self, script, payload):
        done = subprocess.run(
            [NODE, "-e",
             "require(%r);\n"
             "const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));\n"
             "const S = GetCasesSettings;\n" % str(EXTENSION / "src" / "settings.js")
             + script],
            input=json.dumps(payload), capture_output=True, text=True,
            timeout=60, check=False)
        if done.returncode:
            raise AssertionError(f"node failed: {done.stderr}")
        return json.loads(done.stdout)

    def test_the_research_services_by_default(self):
        hosts = {
            "1.next.westlaw.com": True, "www.westlaw.com": True,
            "advance.lexis.com": True, "www.bloomberglaw.com": True,
            "app.vlex.com": True, "www.fastcase.com": True,
            # Through a library's proxy, either way it writes the address.
            "1-next-westlaw-com.ezproxy.law.example.edu": True,
            "advance.lexis.com.proxy.example.edu": True,
            "plexis.com": False, "notwestlaw.com": False,
            "law.cornell.edu": False, "www.courtlistener.com": False,
            "scholar.google.com": False,
        }
        got = self.run_settings(
            "process.stdout.write(JSON.stringify(input.map("
            "h => S.siteExcluded(h, S.DEFAULTS.disabledSites))));",
            list(hosts))
        self.assertEqual(dict(zip(hosts, got)), hosts)

    def test_what_the_reader_types(self):
        typed = {
            "  Example.COM ": "example.com",
            "https://www.example.com:8443/path?q=1": "example.com",
            "*.example.com": "example.com",
            "foo": "", "not a site": "", "": "",
        }
        got = self.run_settings(
            "process.stdout.write(JSON.stringify(input.map(S.normalizeSite)));",
            list(typed))
        self.assertEqual(dict(zip(typed, got)), typed)


if __name__ == "__main__":
    unittest.main()
