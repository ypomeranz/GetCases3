import Observation
import WebKit

/// The English Reports' scans, from CommonLII, which lets people in and not
/// programs: its CloudFlare check is shown to the reader, who passes it as in
/// any browser, and never answered here.  The scan is then fetched by the
/// case's own page, in the web view that was let in; what lets it in is kept
/// there, so that the check is not met again until CloudFlare asks.
@MainActor @Observable
final class CommonLii: NSObject, WKNavigationDelegate, WKScriptMessageHandler {
    /// Whether the web view has something for the reader to answer.
    private(set) var asking = false
    @ObservationIgnored private(set) lazy var web: WKWebView = {
        let settings = WKWebViewConfiguration()
        // Heard from this app's own scripts alone, and none of the page's.
        settings.userContentController.add(self, contentWorld: .defaultClient, name: "gcScan")
        // Never on screen till it asks, it has no size of its own.
        let web = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 760), configuration: settings)
        web.navigationDelegate = self
        return web
    }()
    /// What is told when the page asked for has come to something: "" once
    /// there, or why it cannot be had.
    @ObservationIgnored private var arrived: CheckedContinuation<String, Never>?
    @ObservationIgnored private var status = 0
    @ObservationIgnored private var out: FileHandle?
    @ObservationIgnored private var telling: Telling?
    /// One scan at a time.
    @ObservationIgnored private var last: Task<Record, Never>?

    private enum Wait {
        static let page = 40.0, reader = 300.0
    }
    private static let slow = "CommonLII took too long to answer. Try again in a moment."
    private static let most = 200_000_000

    /// The reader closes the page they were asked about.
    func close() { arrive("CommonLII gives its scans to people only, and its check was closed.") }

    /// The scan of *case*, as mobile_app.py names one: its path, or an error.
    func scan(_ case: Record, telling: @escaping Telling) async -> Record {
        let before = last
        let mine = Task {
            _ = await before?.value
            return await get(`case`, telling)
        }
        last = mine
        return await mine.value
    }

    private func get(_ case: Record, _ told: @escaping Telling) async -> Record {
        let pdf = `case`.string("pdf")
        let kept = await Engine.shared.keptScan(pdf)
        if !kept.isEmpty { return Record(["path": kept]) }
        telling = told
        defer { (asking, telling) = (false, nil) }
        told("step", ["Opening the case on CommonLII…"])
        var trouble = await open(`case`.string("url"))
        let part = URL.temporaryDirectory.appending(path: "engrep.part")
        if trouble.isEmpty {
            told("step", ["Getting the scan…"])
            trouble = await fetch(pdf, to: part)
        }
        if !trouble.isEmpty { return Record(["error": trouble]) }
        let path = await Engine.shared.keepScan(pdf, part.path)
        return Record(path.isEmpty ? ["error": "CommonLII sent something that is not a scan."] : ["path": path])
    }

    /// Goes to the case's page: "" once there.
    private func open(_ address: String) async -> String {
        guard let url = URL(string: address) else { return "CommonLII has no page for this case." }
        let late = Task {
            try? await Task.sleep(for: .seconds(Wait.page))
            // The reader, once asked, may take their time.
            if asking { try? await Task.sleep(for: .seconds(Wait.reader)) }
            if !Task.isCancelled { arrive(Self.slow) }
        }
        defer { late.cancel() }
        return await withCheckedContinuation { waiting in
            arrived = waiting
            web.load(URLRequest(url: url))
        }
    }

    private func arrive(_ what: String) {
        asking = false
        arrived?.resume(returning: what)
        arrived = nil
    }

    /// Has the page fetch its own scan, and writes it to *file*.
    private func fetch(_ address: String, to file: URL) async -> String {
        FileManager.default.createFile(atPath: file.path, contents: nil)
        out = try? FileHandle(forWritingTo: file)
        defer { try? out?.close(); out = nil }
        do {
            let said = try await web.callAsyncJavaScript("""
                const stop = new AbortController();
                setTimeout(() => stop.abort(), 180000);
                const got = await fetch(address, { credentials: "same-origin", signal: stop.signal });
                if (!got.ok) return String(got.status);
                const total = Number(got.headers.get("content-length")) || 0;
                if (total > most) return "it is too large";
                const all = new Uint8Array(await got.arrayBuffer());
                if (all.length > most) return "it is too large";
                for (let at = 0; at < all.length; at += 196608) {
                    let piece = "";
                    for (let i = at; i < Math.min(at + 196608, all.length); i += 8192) {
                        piece += String.fromCharCode(...all.subarray(i, Math.min(i + 8192, at + 196608)));
                    }
                    webkit.messageHandlers.gcScan.postMessage([btoa(piece), Math.min(at + 196608, all.length), all.length]);
                }
                return "";
                """, arguments: ["address": address, "most": Self.most], in: nil, contentWorld: .defaultClient) as? String
            return switch said {
            case "": out == nil ? "The phone is full." : ""
            case "404": "CommonLII has no scan of this case."
            default: "CommonLII did not send the scan (\(said ?? "no answer"))."
            }
        } catch {
            return Self.slow
        }
    }

    func userContentController(_ all: WKUserContentController, didReceive message: WKScriptMessage) {
        guard let said = message.body as? [Any], said.count == 3, let piece = said[0] as? String,
              let data = Data(base64Encoded: piece) else { return }
        do { try out?.write(contentsOf: data) } catch { out = nil }
        telling?("received", Array(said.dropFirst()))
    }

    // -- The page it goes to -------------------------------------------------

    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        let main = action.targetFrame?.isMainFrame ?? true
        decisionHandler(!main || action.request.url?.scheme == "https" ? .allow : .cancel)
    }

    func webView(_ web: WKWebView, decidePolicyFor response: WKNavigationResponse,
                 decisionHandler: @escaping @MainActor (WKNavigationResponsePolicy) -> Void) {
        if response.isForMainFrame, let came = response.response as? HTTPURLResponse {
            status = came.value(forHTTPHeaderField: "cf-mitigated") == "challenge" ? -1 : came.statusCode
        }
        decisionHandler(.allow)
    }

    /// A page is there: is it the case's, or CloudFlare asking for a person?
    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        guard web.url?.host()?.hasSuffix("commonlii.org") == true, arrived != nil else { return }
        web.evaluateJavaScript("""
            !!(window._cf_chl_opt || document.querySelector("#challenge-form, #challenge-error-text"))
            """) { said, _ in
            if self.status < 0 || said as? Bool == true {
                self.telling?("step", ["CommonLII wants to know that a person is asking."])
                self.asking = true
            } else if self.status == 404 {
                self.arrive("CommonLII has no page for this case.")
            } else if self.status >= 400 {
                self.arrive("CommonLII did not let this phone in (HTTP \(self.status)).")
            } else {
                self.arrive("")
            }
        }
    }

    func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: any Error) {
        // Sent elsewhere before it was there: another page is on its way.
        if (error as? URLError)?.code == .cancelled { return }
        arrive("CommonLII could not be reached. Check your internet connection.")
    }
}
