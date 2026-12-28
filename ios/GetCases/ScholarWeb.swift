import Observation
import WebKit

/// Google Scholar's pages, loaded by an ordinary web view out of sight, for
/// mobile_scholar.py.  A page that asks whether the reader is a person is
/// never answered by the app: it is shown to the reader, and only where the
/// lookup is worth it (`solve`).
@MainActor @Observable
final class ScholarWeb: NSObject, WKNavigationDelegate {
    /// Whether the web view has something for the reader to answer.
    private(set) var asking = false
    @ObservationIgnored private(set) lazy var web: WKWebView = {
        // Never on screen, it has no size of its own to lay a page out in.
        let web = WKWebView(frame: CGRect(x: 0, y: 0, width: 390, height: 760))
        web.navigationDelegate = self
        return web
    }()
    /// Whether the page asked for, or where it led, has begun to show.
    @ObservationIgnored private var begun = false
    @ObservationIgnored private var closed = false
    /// One page at a time.
    @ObservationIgnored nonisolated private let turn = NSLock()

    private enum Wait {
        static let page = 25.0
        static let reader = 300.0
    }

    /// The reader closes the page they were asked about.
    func close() { (closed, asking) = (true, false) }

    /// Python's, on its own thread: waits for the page at *url*, and answers
    /// with what came of it as `{"state", "html"}`.
    nonisolated func fetch(_ url: String, solve: Bool) -> String {
        turn.withLock {
            guard let address = URL(string: url) else { return #"{"state": "blocked", "html": ""}"# }
            onMain {
                (self.closed, self.begun) = (false, false)
                self.web.load(URLRequest(url: address))
            }
            defer { onMain { self.asking = false } }
            var until = Date.now + Wait.page
            var state = "wait", html = "", asked = false
            while Date.now < until {
                Thread.sleep(forTimeInterval: asked ? 0.7 : 0.25)
                let (begun, closed) = onMain { (self.begun, self.closed) }
                if closed { break }
                guard begun, let shown = shown() else { continue }
                html = shown.html
                state = Engine.shared.pageState(requested: url, url: shown.address, html: html)
                let consent = state == "blocked" && shown.address.hasPrefix("https://consent.google.")
                if state == "wait" { continue }
                if solve, state == "challenge" || consent {
                    if !asked {
                        asked = true
                        until = .now + Wait.reader
                        onMain { self.asking = true }
                    }
                    continue
                }
                // Sent elsewhere once the reader had answered: on its way.
                if state == "blocked", asked { continue }
                break
            }
            return toJSON(["state": state, "html": state == "page" ? html : ""])
        }
    }

    /// The address and the source of the page now shown.
    nonisolated private func shown() -> (address: String, html: String)? {
        let done = DispatchSemaphore(value: 0)
        nonisolated(unsafe) var got: [String]?
        DispatchQueue.main.async {
            self.web.evaluateJavaScript("[location.href, document.documentElement.outerHTML]") { said, _ in
                got = said as? [String]
                done.signal()
            }
        }
        guard done.wait(timeout: .now() + 5) == .success, let got, got.count == 2 else { return nil }
        return (got[0], got[1])
    }

    nonisolated private func onMain<T>(_ act: @MainActor () -> T) -> T {
        DispatchQueue.main.sync { MainActor.assumeIsolated(act) }
    }

    func webView(_ web: WKWebView, didCommit navigation: WKNavigation!) { begun = true }
    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) { begun = true }
    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        // A frame of the page's own may begin empty (about:blank).
        let main = action.targetFrame?.isMainFrame ?? true
        decisionHandler(!main || action.request.url?.scheme == "https" ? .allow : .cancel)
    }
}
