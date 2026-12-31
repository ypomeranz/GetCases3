import UIKit
import WebKit

/// What is selected, and all that reader.js says of it: its styles, the
/// report's pages it is on, the notes in it, or a statute's subdivision.
struct Selection {
    let said: Record
    var text: String { said.string("text") }

    init(_ said: Record) { self.said = said }
    /// The words of a scan, of which nothing more is known.
    init(text: String) { said = Record(["text": text]) }
}

/// What a reader tells the page it is on.
@MainActor protocol ReaderEvents: AnyObject {
    /// A link to a citation was touched.
    func follow(_ kind: String, _ value: String, _ words: String)
    /// The selection is to be copied with its citation.
    func cite(_ selection: Selection)
    /// The selection is to be looked up as a citation.
    func lookUp(_ words: String)
    func textAt(_ place: String)
    /// The writing of the opinion being read is another.
    func partAt(_ id: String)
    func scanAt(_ page: Int, of pages: Int)
}

/// A view a page is read in: an opinion's text, or its scan.
@MainActor protocol Reader: UIView {
    /// Opens the phone's own bar for finding words.
    func find()
    func selected(_ then: @escaping (Selection) -> Void)
    var events: (any ReaderEvents)? { get }
}

extension Reader {
    /// The app's own two of the menu over a selection.
    func addToMenu(_ builder: any UIMenuBuilder) {
        let cite = UIAction(title: "Copy with citation") { [weak self] _ in
            self?.selected { self?.events?.cite($0) }
        }
        let open = UIAction(title: "Open citation") { [weak self] _ in
            self?.selected { self?.events?.lookUp($0.text) }
        }
        builder.insertSibling(UIMenu(title: "", options: .displayInline, children: [cite, open]),
                              afterMenu: .standardEdit)
    }
}

/// An opinion or a statute, set by the Android app's reader.js and reader.css.
/// It shows only what the app gives it: nothing in it is fetched.
final class TextReader: WKWebView, Reader {
    /// Before a page number, for a place that is one of the report's.
    static let page = "page:"
    /// Before where words of it are, as mobile_app.py's "at" says it.
    static let words = "words:"
    private static let home = "getcases-reader://app/"

    private(set) weak var events: (any ReaderEvents)?
    private let start: String
    /// Where it is being read, as the page last said.
    private var place = ""
    private var width: CGFloat = 0
    /// What is to be done once the text is there, or nil after that.
    private var waiting: [() -> Void]? = []
    /// Turns until the text is set, which the app's first takes a moment.
    private let wait = UIActivityIndicatorView(style: .large)

    /// *html* is a body made by page_html.py; *place* is where it was left,
    /// and *target* the paragraph a citation pins.
    init(html: String, size: Int, place: String, target: String, events: any ReaderEvents) {
        self.events = events
        if !target.isEmpty {
            start = "reader.go(\(toJSON(target)))"
        } else if place.hasPrefix(Self.words) {
            start = "reader.goWords(\(toJSON(String(place.dropFirst(Self.words.count)))))"
        } else if place.hasPrefix(Self.page) {
            start = "reader.goPage(\(toJSON(String(place.dropFirst(Self.page.count)))))"
        } else {
            start = place.isEmpty ? "" : "reader.restore(\(toJSON(place)))"
        }
        let settings = WKWebViewConfiguration()
        settings.websiteDataStore = .nonPersistent()
        settings.setURLSchemeHandler(ReaderFiles(html: Self.document(html, size: size)),
                                     forURLScheme: "getcases-reader")
        settings.userContentController.addUserScript(WKUserScript(source: """
            const tell = (what) => (...said) => webkit.messageHandlers.gc.postMessage([what, ...said]);
            window.Gc = { at: tell("at"), part: tell("part") };
            """, injectionTime: .atDocumentStart, forMainFrameOnly: true))
        super.init(frame: .zero, configuration: settings)
        settings.userContentController.add(Hearer(self), name: "gc")
        navigationDelegate = self
        allowsLinkPreview = false
        isFindInteractionEnabled = true
        isOpaque = false
        backgroundColor = Theme.paper
        scrollView.backgroundColor = Theme.paper
        registerForTraitChanges([UITraitUserInterfaceStyle.self]) { (reader: TextReader, _) in reader.darken() }
        wait.color = Theme.blue
        wait.translatesAutoresizingMaskIntoConstraints = false
        addSubview(wait)
        NSLayoutConstraint.activate([wait.centerXAnchor.constraint(equalTo: centerXAnchor),
                                     wait.centerYAnchor.constraint(equalTo: centerYAnchor)])
        wait.startAnimating()
        load(URLRequest(url: URL(string: Self.home + "reader")!))
    }

    required init?(coder: NSCoder) { fatalError("not made from a file") }

    private static func document(_ html: String, size: Int) -> String {
        """
        <!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
        <meta http-equiv="Content-Security-Policy"
          content="default-src 'none'; style-src getcases-reader: 'unsafe-inline'; script-src getcases-reader:">
        <meta name="viewport" content="width=device-width, initial-scale=1">
        <link rel="stylesheet" href="\(home)reader.css"><script src="\(home)reader.js"></script></head>
        <body style="font-size:\(size)px">\(html)</body></html>
        """
    }

    /// Calls *name* of the page's `reader`.
    func call(_ name: String, _ arguments: Any...) {
        evaluateJavaScript("reader.\(name)(\(arguments.map(toJSON).joined(separator: ","))); 0")
    }

    /// Puts in the links of a long opinion: *changed* is mobile_app.py's.
    func relink(_ changed: Any) {
        if waiting == nil { call("relink", changed) } else { waiting?.append { [weak self] in self?.call("relink", changed) } }
    }

    func look(size: Int) { call("look", isDark, size) }
    private var isDark: Bool { traitCollection.userInterfaceStyle == .dark }

    /// Turned on its side, its lines are others: it is put where it was.
    override func layoutSubviews() {
        super.layoutSubviews()
        if bounds.width == width || bounds.isEmpty { return }
        let turned = width > 0
        width = bounds.width
        let was = place
        guard turned, !was.isEmpty else { return }
        Task { [weak self] in
            try? await Task.sleep(for: .seconds(0.4))
            self?.call("restore", was)
        }
    }

    override func didMoveToWindow() {
        super.didMoveToWindow()
        if window != nil { darken() }
    }
    /// The page's colors are the phone's, light or dark.
    private func darken() {
        evaluateJavaScript("document.documentElement.classList.toggle('dark', \(isDark)); 0")
    }

    func find() { findInteraction?.presentFindNavigator(showingReplace: false) }

    func selected(_ then: @escaping (Selection) -> Void) {
        evaluateJavaScript("JSON.stringify(reader.selection())") { said, _ in
            guard let json = said as? String, let got = Record(json: json) else { return }
            then(Selection(got))
        }
    }

    override func buildMenu(with builder: any UIMenuBuilder) {
        super.buildMenu(with: builder)
        addToMenu(builder)
    }

    fileprivate func heard(_ said: [Any]) {
        guard let what = said.first as? String, let value = said.last as? String else { return }
        if what == "at" { place = value; events?.textAt(value) } else if what == "part" { events?.partAt(value) }
    }
}

extension TextReader: WKNavigationDelegate {
    func webView(_ web: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping @MainActor (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, action.navigationType == .linkActivated else {
            decisionHandler(action.request.url?.scheme == "getcases-reader" ? .allow : .cancel)
            return
        }
        decisionHandler(.cancel)
        guard url.scheme == "gc" else { return }
        // As urllib.parse.urlencode writes it: a space is a plus.
        let query = (url.query(percentEncoded: true) ?? "").replacing("+", with: "%20")
        let asked = URLComponents(string: "?" + query)?.queryItems ?? []
        let value = { name in asked.first { $0.name == name }?.value ?? "" }
        events?.follow(value("k"), value("v"), value("t"))
    }

    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) {
        wait.stopAnimating()
        darken()
        if !start.isEmpty { evaluateJavaScript(start + "; 0") }
        for act in waiting ?? [] { act() }
        waiting = nil
    }

    /// iOS has taken its memory back: read again, where it was.
    func webViewWebContentProcessDidTerminate(_ web: WKWebView) { reload() }
}

/// What the page's script says.  The web view holds this, not itself.
private final class Hearer: NSObject, WKScriptMessageHandler {
    private weak var reader: TextReader?
    init(_ reader: TextReader) { self.reader = reader }
    func userContentController(_ all: WKUserContentController, didReceive message: WKScriptMessage) {
        reader?.heard(message.body as? [Any] ?? [])
    }
}

/// The reader's own three files, by their address in it.
private final class ReaderFiles: NSObject, WKURLSchemeHandler {
    private let html: String
    init(html: String) { self.html = html }

    func webView(_ web: WKWebView, start task: any WKURLSchemeTask) {
        let url = task.request.url!
        let (data, type): (Data?, String) = switch url.lastPathComponent {
        case "reader": (Data(html.utf8), "text/html")
        case "reader.css": (Self.file("reader", "css"), "text/css")
        case "reader.js": (Self.file("reader", "js"), "text/javascript")
        default: (nil, "")
        }
        guard let data else { task.didFailWithError(URLError(.fileDoesNotExist)); return }
        task.didReceive(URLResponse(url: url, mimeType: type, expectedContentLength: data.count,
                                    textEncodingName: "utf-8"))
        task.didReceive(data)
        task.didFinish()
    }
    func webView(_ web: WKWebView, stop task: any WKURLSchemeTask) {}

    private static func file(_ name: String, _ kind: String) -> Data? {
        Bundle.main.url(forResource: name, withExtension: kind, subdirectory: "web").flatMap { try? Data(contentsOf: $0) }
    }
}
