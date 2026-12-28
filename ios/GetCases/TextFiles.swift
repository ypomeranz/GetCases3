import SwiftUI
import WebKit

/// What a text can be written out as.
enum TextFormat: String, CaseIterable, Identifiable {
    case pdf = "PDF", word = "Word document"
    var id: String { rawValue }
    var ending: String { self == .pdf ? "pdf" : "docx" }
    var symbol: String { self == .pdf ? "doc.richtext" : "doc.text" }
}

/// A text to be written out: *html*, a reader's, under *title*.
struct TextToSend {
    let html, title: String
}

/// A file to be passed on, in the phone's own sheet for that.
struct Outgoing: Identifiable {
    let file: URL
    var id: URL { file }

    /// Where a file is put for that, named for what it is.  Only the last one
    /// is kept.
    static func place(_ title: String, _ ending: String) throws -> URL {
        let folder = URL.temporaryDirectory.appending(path: "shared")
        try? FileManager.default.removeItem(at: folder)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        var name = String(title.replacing(#/[\\/:*?"<>|\s]+/#, with: " ").trimmingCharacters(in: .whitespaces).prefix(120))
        while name.hasSuffix(".") { name.removeLast() }
        return folder.appending(path: "\(name).\(ending)")
    }
}

struct ShareSheet: UIViewControllerRepresentable {
    let file: URL
    func makeUIViewController(context: Context) -> UIActivityViewController {
        UIActivityViewController(activityItems: [file], applicationActivities: nil)
    }
    func updateUIViewController(_ sheet: UIActivityViewController, context: Context) {}
}

extension TextToSend {
    /// Writes it out, and says where; nil when it cannot be.
    @MainActor func write(as format: TextFormat) async -> URL? {
        guard let file = try? Outgoing.place(title, format.ending) else { return nil }
        switch format {
        case .word: return await Engine.shared.wordDocument(html, title, to: file) ? file : nil
        case .pdf:
            guard let data = await Printing().pdf(of: self) else { return nil }
            return (try? data.write(to: file)) == nil ? nil : file
        }
    }
}

/// An opinion as the phone would print it, by a web view never shown.
@MainActor private final class Printing: NSObject, WKNavigationDelegate {
    private var loaded: CheckedContinuation<Bool, Never>?

    func pdf(of text: TextToSend) async -> Data? {
        let css = ["reader", "print"].compactMap {
            Bundle.main.url(forResource: $0, withExtension: "css", subdirectory: "web")
                .flatMap { try? String(contentsOf: $0, encoding: .utf8) }
        }.joined(separator: "\n")
        // Links only this app can follow are the words alone.
        let html = text.html.replacing(#/(?s)<a class="c" href="[^"]*">(.*?)<\/a>/#) { $0.1 }
        let title = text.title.replacing("&", with: "&amp;").replacing("<", with: "&lt;")
        let paper = Paper()

        let settings = WKWebViewConfiguration()
        settings.defaultWebpagePreferences.allowsContentJavaScript = false
        settings.websiteDataStore = .nonPersistent()
        let web = WKWebView(frame: CGRect(origin: .zero, size: paper.printableRect.size), configuration: settings)
        web.navigationDelegate = self
        web.overrideUserInterfaceStyle = .light
        let good = await withCheckedContinuation { waiting in
            loaded = waiting
            // The margins are the paper's here, and its page numbers too.
            web.loadHTMLString("""
                <!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
                <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
                <title>\(title)</title><style>\(css) @page { margin: 0; }</style></head>
                <body><h1>\(title)</h1>\(html)</body></html>
                """, baseURL: nil)
        }
        if !good { return nil }
        paper.addPrintFormatter(web.viewPrintFormatter(), startingAtPageAt: 0)
        let data = NSMutableData()
        UIGraphicsBeginPDFContextToData(data, paper.paperRect, [kCGPDFContextTitle as String: text.title])
        let pages = paper.numberOfPages
        paper.prepare(forDrawingPages: NSRange(location: 0, length: pages))
        for page in 0..<pages {
            UIGraphicsBeginPDFPage()
            paper.drawPage(at: page, in: UIGraphicsGetPDFContextBounds())
        }
        UIGraphicsEndPDFContext()
        return pages > 0 ? data as Data : nil
    }

    private func end(_ good: Bool) {
        loaded?.resume(returning: good)
        loaded = nil
    }
    func webView(_ web: WKWebView, didFinish navigation: WKNavigation!) { end(true) }
    func webView(_ web: WKWebView, didFail navigation: WKNavigation!, withError error: any Error) { end(false) }
    func webView(_ web: WKWebView, didFailProvisionalNavigation navigation: WKNavigation!, withError error: any Error) { end(false) }
    func webViewWebContentProcessDidTerminate(_ web: WKWebView) { end(false) }
}

/// A sheet of paper, an inch let be around what is on it, with its number.
private final class Paper: UIPrintPageRenderer {
    private let sheet: CGSize = {
        // As big as the paper of the country the phone is set to.
        let letter = ["US", "CA", "MX", "PH"].contains(Locale.current.region?.identifier ?? "US")
        return letter ? CGSize(width: 612, height: 792) : CGSize(width: 595, height: 842)
    }()
    override var paperRect: CGRect { CGRect(origin: .zero, size: sheet) }
    override var printableRect: CGRect { paperRect.insetBy(dx: 72, dy: 72) }

    override func drawPage(at index: Int, in rect: CGRect) {
        super.drawPage(at: index, in: rect)
        let number = "\(index + 1)" as NSString
        let look: [NSAttributedString.Key: Any] = [.font: UIFont(name: "Charter-Roman", size: 10) ?? .systemFont(ofSize: 10)]
        number.draw(at: CGPoint(x: (sheet.width - number.size(withAttributes: look).width) / 2, y: sheet.height - 50),
                    withAttributes: look)
    }
}
