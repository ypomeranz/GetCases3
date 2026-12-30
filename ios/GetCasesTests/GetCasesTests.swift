import PDFKit
import XCTest
@testable import GetCases

/// What is copied of a passage and its citation (passages.py's tests are the
/// Android app's).
@MainActor
final class CitingTests: XCTestCase {
    func testTheNameIsCopiedInItalics() async throws {
        let roe = Record(["name": "Roe v. Wade", "before": "Roe v. Wade, 410 U.S. 113", "after": "(1973)"])
        let made = await Engine.shared.copied(roe, Selection(text: "the “right” to").said)
        XCTAssertEqual(made.string("plain"), "“the ‘right’ to” Roe v. Wade, 410 U.S. 113 (1973).")
        let items = AppState.copied(made)
        let rtf = try XCTUnwrap(items["public.rtf"] as? Data)
        let read = try NSAttributedString(data: rtf, options: [.documentType: NSAttributedString.DocumentType.rtf],
                                          documentAttributes: nil)
        let at = (read.string as NSString).range(of: "Roe v. Wade")
        let font = try XCTUnwrap(read.attribute(.font, at: at.location, effectiveRange: nil) as? UIFont)
        XCTAssertTrue(font.fontDescriptor.symbolicTraits.contains(.traitItalic))
    }

    func testAWordDividedBetweenTheLinesOfAScanIsPutTogether() {
        XCTAssertEqual(ScanReader.cleaned("consti-\ntutional  law\nand Smith-\nJones"),
                       "constitutional law and Smith- Jones")
    }

    func testAHostIsNamedWithoutItsWww() {
        XCTAssertEqual(host("https://www.govinfo.gov/content/a.pdf#page=3"), "govinfo.gov")
        XCTAssertEqual(host(""), "")
    }
}

final class RecordTests: XCTestCase {
    func testARecordIsReadLeniently() throws {
        let said = try XCTUnwrap(Record(json: #"{"name": "Roe", "year": 1973, "scotus": true, "none": null}"#))
        XCTAssertEqual(said.string("name"), "Roe")
        XCTAssertEqual(said.string("year"), "1973")
        XCTAssertTrue(said.bool("scotus"))
        XCTAssertEqual(said.string("none"), "")
        XCTAssertEqual(said.string("missing"), "")
        XCTAssertNil(Record(json: ""))
    }

    func testACitingCaseIsRead() throws {
        let said = try XCTUnwrap(Record(json: #"{"name": "A v. B", "where": "Cal.", "depth": 9, "warning": "","#
            + #" "passage": [["Roe", true], [", 410 U.S.", false]], "target": null}"#))
        let citing = CitingCase(said)
        XCTAssertEqual(String(citing.passage.characters), "Roe, 410 U.S.")
        XCTAssertEqual(citing.depth, 3)
        XCTAssertNil(citing.target)
    }

    func testDividedVotesAreNotGivenAsOne() {
        let vote = { (majority: [String], dissent: [String]) -> [String: Any] in
            let side = { (names: [String]) in names.map { ["name": $0, "last": $0] } }
            return ["split": "\(majority.count)–\(dissent.count)", "majority": side(majority),
                    "dissent": side(dissent), "other": [Any]()]
        }
        let alike = Oyez(Record(["votes": [vote(["A", "B"], ["C"]), vote(["B", "A"], ["C"])]]))
        XCTAssertEqual(alike.vote?.split, "2–1")
        let divided = Oyez(Record(["votes": [vote(["A", "B"], ["C"]), vote(["A", "C"], ["B"])]]))
        XCTAssertNil(divided.vote)
        XCTAssertEqual(divided.votes.count, 2)
    }
}

@MainActor
final class LibraryTests: XCTestCase {
    private var folder: URL!

    override func setUp() async throws {
        folder = .temporaryDirectory.appending(path: UUID().uuidString)
    }
    override func tearDown() async throws { try? FileManager.default.removeItem(at: folder) }

    private func entry(_ key: String, place: String = "", page: Int = -1) -> Kept {
        Kept(key: key, title: key, detail: "1 U.S. 1", target: Record(["type": "case", "ref": ["name": key]]),
             textPlace: place, scanPage: page)
    }

    func testWhatIsKeptIsThereTheNextTime() {
        let library = Library(folder: folder)
        library.toggleBookmark(entry("a"))
        library.opened(entry("b", place: "4:0.5"))
        library.finishWriting()
        let again = Library(folder: folder)
        XCTAssertEqual(again.bookmarks.map(\.key), ["a"])
        XCTAssertEqual(again.history.first?.textPlace, "4:0.5")
        XCTAssertEqual(again.history.first?.target.record("ref").string("name"), "b")
    }

    func testOpenedAgainItIsWhereItWasLeft() {
        let library = Library(folder: folder)
        library.opened(entry("a", place: "9:0.1", page: 3))
        library.opened(entry("b"))
        library.opened(entry("a"))
        XCTAssertEqual(library.history.map(\.key), ["a", "b"])
        XCTAssertEqual(library.lastRead("a")?.textPlace, "9:0.1")
        XCTAssertEqual(library.lastRead("a")?.scanPage, 3)
    }

    func testABookmarkTakenAwayIsPutBackInItsPlace() {
        let library = Library(folder: folder)
        for key in ["c", "b", "a"] { library.toggleBookmark(entry(key)) }
        let taken = library.bookmarks[1]
        library.toggleBookmark(taken)
        library.restoreBookmark(taken, at: 1)
        XCTAssertEqual(library.bookmarks.map(\.key), ["a", "b", "c"])
    }

    func testAFileThatCannotBeReadIsSetAside() throws {
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        try Data("not json".utf8).write(to: folder.appending(path: "history.json"))
        XCTAssertTrue(Library(folder: folder).history.isEmpty)
        XCTAssertTrue(FileManager.default.fileExists(atPath: folder.appending(path: "history.unread.json").path))
    }
}

/// The app's Python, as it runs in it.  Nothing here needs the network.
@MainActor
final class EngineTests: XCTestCase {
    func testACitationIsKnownForOne() async throws {
        let target = await Engine.shared.resolve("410 U.S. 113, 153")
        XCTAssertEqual(target?.string("type"), "case")
        XCTAssertEqual(target?.record("ref").string("pin"), "153")
        let statute = await Engine.shared.resolve("42 U.S.C. § 1983")
        XCTAssertEqual(statute?.string("type"), "statute")
        let words = await Engine.shared.resolve("fundamental right to marry")
        XCTAssertNil(words)
    }

    func testACaseIsSuggestedByItsName() async throws {
        try await Engine.shared.warm([])
        let found = await Engine.shared.suggest("obergefell v hod")
        XCTAssertEqual(found.first?.string("name"), "Obergefell v. Hodges")
    }

    func testWhatGoesWrongInPythonIsSaid() async throws {
        let said = await Engine.shared.statute("no such kind", "1:1:")
        XCTAssertTrue(said.string("error").hasPrefix("Something went wrong"))
    }
}

/// A scan's margins.
final class ScanTests: XCTestCase {
    /// Each page's words are a little to one side of the last's, as in a
    /// scan, and the last page has only its number.
    private func scan(note: UIColor? = nil) async throws -> ScanDocument {
        let data = UIGraphicsPDFRenderer(bounds: CGRect(x: 0, y: 0, width: 612, height: 792)).pdfData { made in
            for page in 0..<7 {
                made.beginPage()
                let words = page == 6 ? "7" : String(repeating: "The judicial power of the United States. ", count: 40)
                (words as NSString).draw(in: CGRect(x: 120 + 12 * page, y: 200, width: 300, height: 400),
                                         withAttributes: [.font: UIFont.systemFont(ofSize: 12)])
                if let note {
                    ("Unit: $U82" as NSString).draw(at: CGPoint(x: 150, y: 10), withAttributes: [.foregroundColor: note])
                }
            }
        }
        let file = URL.temporaryDirectory.appending(path: "\(UUID().uuidString).pdf")
        try data.write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        let read = await ScanDocument.read(file.path)
        return try XCTUnwrap(read)
    }

    func testEachPageIsCutAboutItsOwnWords() async throws {
        let scan = try await scan()
        XCTAssertEqual(scan.pages, 7)
        let pages = (0..<6).compactMap(scan.document.page(at:))
        for page in pages {
            let shown = page.bounds(for: .cropBox)
            XCTAssertEqual(shown.width, pages[0].bounds(for: .cropBox).width, accuracy: 0.5)
            XCTAssertLessThan(shown.width, 360)
            XCTAssertLessThan(shown.height, 500)
            XCTAssertTrue(shown.contains(try XCTUnwrap(ScanMargins.words(page))))
        }
    }

    private func shown(_ scan: ScanDocument, _ page: Int) throws -> CGRect {
        try XCTUnwrap(scan.document.page(at: page)).bounds(for: .cropBox)
    }

    func testAPageWithoutWordsHasRoomForAnyOfThem() async throws {
        let last = try shown(await scan(), 6)
        XCTAssertLessThan(last.minX, 121)
        XCTAssertGreaterThan(last.maxX, 460)
        XCTAssertEqual(last.height, 792)
    }

    func testWordsThatDoNotShowTakeNoRoom() async throws {
        let unseen = try shown(await scan(note: .white), 0)
        XCTAssertLessThan(unseen.height, 500)
        let seen = try shown(await scan(note: .black), 0)
        XCTAssertGreaterThan(seen.height, 550)
    }

    func testThePageAReprintMarksIsFound() async throws {
        let data = UIGraphicsPDFRenderer(bounds: CGRect(x: 0, y: 0, width: 612, height: 792)).pdfData { made in
            for words in ["Hadley v Baxendale", "said [342] that", "the loss of [344] profits", "and so on", "[348] Judgment"] {
                made.beginPage()
                (words as NSString).draw(at: CGPoint(x: 100, y: 100), withAttributes: [.font: UIFont.systemFont(ofSize: 12)])
            }
        }
        let file = URL.temporaryDirectory.appending(path: "\(UUID().uuidString).pdf")
        try data.write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        let scan = await ScanDocument.read(file.path)
        let read = try XCTUnwrap(scan)
        var found = [Int?]()
        // Marked; its mark lost; and not in this case at all.
        for page in [344, 346, 900] { found.append(await read.page(marked: page)) }
        XCTAssertEqual(found, [2, 3, nil])
    }

    func testAFileThatIsNotThereIsNoScan() async {
        let none = await ScanDocument.read("/nowhere.pdf")
        XCTAssertNil(none)
    }
}

/// Texts written out, to be saved or shared.
@MainActor
final class TextFileTests: XCTestCase {
    private let text = TextToSend(
        html: "<div class=\"part\"><p>We <i>granted</i> certiorari. <a class=\"c\" href=\"gc://go?k=cite\">410 U.S. 113</a></p>"
            + String(repeating: "<p>\(String(repeating: "The judicial power of the United States. ", count: 30))</p>", count: 12)
            + "<p>So ordered.</p></div>",
        title: "Smith & Co. v. Jones, 1 U.S. 2 (1790).")

    func testATextIsWrittenAsPagesOfPaper() async throws {
        let made = await text.write(as: .pdf)
        let file = try XCTUnwrap(made)
        XCTAssertEqual(file.lastPathComponent, "Smith & Co. v. Jones, 1 U.S. 2 (1790).pdf")
        let pdf = try XCTUnwrap(PDFDocument(url: file))
        XCTAssertGreaterThan(pdf.pageCount, 1)
        let first = try XCTUnwrap(pdf.page(at: 0))
        XCTAssertGreaterThan(first.bounds(for: .mediaBox).width, 590)
        XCTAssertTrue(try XCTUnwrap(first.string).contains("Smith & Co. v. Jones"))
        let words = try XCTUnwrap(ScanMargins.words(first))
        XCTAssertGreaterThan(words.minX, 65)
        XCTAssertLessThan(words.maxX, first.bounds(for: .mediaBox).width - 65)
        XCTAssertTrue(try XCTUnwrap(pdf.string).contains("So ordered."))
        XCTAssertTrue(first.annotations.isEmpty)
    }

    func testATextIsWrittenForWord() async throws {
        let made = await text.write(as: .word)
        let file = try XCTUnwrap(made)
        XCTAssertEqual(file.pathExtension, "docx")
        XCTAssertEqual(try Data(contentsOf: file).prefix(2), Data("PK".utf8))
    }
}
