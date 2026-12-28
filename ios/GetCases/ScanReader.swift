import CoreTransferable
import PDFKit
import UIKit

/// A scan read from its file, its margins left out.
final class ScanDocument: @unchecked Sendable {
    let document: PDFDocument
    var pages: Int { document.pageCount }

    private init(_ document: PDFDocument) { self.document = document }

    /// The scan at *path*, or nil for a file that is none.
    static func read(_ path: String) async -> ScanDocument? {
        await Task.detached(priority: .userInitiated) {
            guard let document = PDFDocument(url: URL(filePath: path)), document.pageCount > 0,
                  !document.isLocked else { return nil }
            ScanMargins.trim(document)
            return ScanDocument(document)
        }.value
    }

    /// The page of the scan on which page *wanted* of the original report
    /// begins, or nil: a reprint marks where each does, "[354]".  Where the
    /// scan's words have lost that mark, it is placed between the nearest
    /// either side (as eng_rep_pdf.pin_page does).
    func page(marked wanted: Int) async -> Int? {
        await Task.detached(priority: .userInitiated) { [self] in
            var below: (mark: Int, page: Int)?, above: (mark: Int, page: Int)?
            for page in 0..<pages {
                for found in (document.page(at: page)?.string ?? "").matches(of: #/\[\s*(\d{1,5})\s*\]/#) {
                    let mark = Int(found.1)!
                    if mark == wanted { return page }
                    if mark < wanted, mark >= wanted - 10, below == nil || mark >= below!.mark { below = (mark, page) }
                    if mark > wanted, mark <= wanted + 10, above == nil || mark < above!.mark { above = (mark, page) }
                }
            }
            guard let below else { return nil }
            guard let above else { return below.page }
            let part = Double(wanted - below.mark) / Double(above.mark - below.mark)
            return below.page + Int((part * Double(above.page - below.page)).rounded())
        }.value
    }
}

/// A scan, in the phone's own viewer of PDFs.
final class ScanReader: PDFView, Reader {
    private(set) weak var events: (any ReaderEvents)?
    /// The page to open at, until there is room to show it in.
    private var start: Int?
    private var width: CGFloat = 0

    init(_ scan: ScanDocument, at page: Int, events: any ReaderEvents) {
        self.events = events
        start = page
        super.init(frame: .zero)
        displayMode = .singlePageContinuous
        displayBox = .cropBox
        pageBreakMargins = UIEdgeInsets(top: 4, left: 0, bottom: 4, right: 0)
        backgroundColor = Theme.desk
        isFindInteractionEnabled = true
        document = scan.document
        NotificationCenter.default.addObserver(self, selector: #selector(turned),
                                               name: .PDFViewPageChanged, object: self)
    }

    required init?(coder: NSCoder) { fatalError("not made from a file") }

    override func layoutSubviews() {
        super.layoutSubviews()
        if bounds.width == width || bounds.isEmpty { return }
        // First shown, or turned on its side: as wide as the window.
        let at = start.flatMap { document?.page(at: $0) } ?? currentPage
        width = bounds.width
        let fit = scaleFactorForSizeToFit
        minScaleFactor = fit
        maxScaleFactor = fit * 6
        scaleFactor = fit
        if let at { go(to: CGRect(x: 0, y: at.bounds(for: .cropBox).maxY, width: 1, height: 1), on: at) }
        start = nil
        turned()
    }

    @objc private func turned() {
        guard start == nil, let document, let currentPage else { return }
        events?.scanAt(document.index(for: currentPage), of: document.pageCount)
    }

    func find() { findInteraction.presentFindNavigator(showingReplace: false) }

    func selected(_ then: @escaping (Selection) -> Void) {
        let text = Self.cleaned(currentSelection?.string ?? "")
        if !text.isEmpty { then(Selection(text: text)) }
    }

    override func copy(_ sender: Any?) {
        selected { UIPasteboard.general.string = $0.text }
    }

    override func buildMenu(with builder: any UIMenuBuilder) {
        super.buildMenu(with: builder)
        addToMenu(builder)
    }

    /// The words of a scan without its lines' ends, a word divided between
    /// two of them put together.
    static func cleaned(_ text: String) -> String {
        text.replacing(#/(\p{Ll})[-\u{ad}]\s*\n\s*(\p{Ll})/#) { "\($0.1)\($0.2)" }
            .split(whereSeparator: \.isWhitespace).joined(separator: " ")
    }
}

/// A scan sent to another app, as a file named for its case.
struct SharedScan: Transferable, Equatable {
    let path: String
    let title: String

    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(exportedContentType: .pdf) { scan in
            let copy = try Outgoing.place(scan.title, "pdf")
            try FileManager.default.copyItem(at: URL(filePath: scan.path), to: copy)
            return SentTransferredFile(copy)
        }
    }
}
