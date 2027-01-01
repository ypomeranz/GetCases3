import SwiftUI

/// One of the things opened in a tab, one on top of another.
@MainActor @Observable
class Page: Hashable {
    @ObservationIgnored unowned let app: AppState
    var title: String { "" }

    init(_ app: AppState) { self.app = app }

    /// Lets go of what it shows, which it can show again.
    func dropReaders() {}
    /// The text size or the colors have changed.
    func look() {}
    /// It is no longer open.
    func close() { dropReaders() }

    nonisolated static func == (a: Page, b: Page) -> Bool { a === b }
    nonisolated func hash(into hasher: inout Hasher) { hasher.combine(ObjectIdentifier(self)) }
}

/// A link whose place is asked for before it can be opened.
final class LookUpPage: Page {
    override var title: String { "Looking it up…" }

    init(_ app: AppState, kind: String, value: String) {
        super.init(app)
        Task { app.replace(self, with: await Engine.shared.lookUp(kind, value)) }
    }
}

/// A page read in a reader: it can be searched, kept and shared.
@MainActor @Observable
class ReadPage: Page, ReaderEvents {
    fileprivate(set) var step = ""
    /// How much has come of what is being fetched, 0 to 1, or nil.
    fileprivate(set) var progress: Double?
    fileprivate(set) var error = ""
    /// How often it has come on screen: its reader may have been let go of
    /// since it last was.
    private(set) var shown = 0
    func appeared() { shown += 1 }

    /// What it is kept under; "" until known.
    var key: String { "" }
    var detail: String { "" }
    /// What opens it again.
    var target: Record { Record() }
    /// Its page on the web.
    var url: String { "" }
    var loading: Bool { false }
    var kept: Kept { Kept(key: key, title: title, detail: detail, target: target) }
    /// The view on screen, made if need be, or nil with nothing to show.
    func reader() -> (any Reader)? { nil }
    func again() {}
    func citation(_ path: String = "") -> String { title }
    /// What passages.py words the citation from that is copied, of the
    /// *selection* or by itself.
    func cited(_ selection: Selection?) -> Record { Record(["line": citation(selection?.said.string("path") ?? "")]) }

    fileprivate func telling(_ what: String, _ said: [Any]) {
        if what == "step" {
            step = said.first as? String ?? ""
            progress = nil
        } else if what == "received", let done = said.first as? Double, let total = said.last as? Double {
            progress = total > 0 ? min(1, done / total) : nil
        }
    }

    func find() { reader()?.find() }
    /// What is shared of it: its citation and its page on the web.
    var sharedText: String { [citation(), url].filter { !$0.isEmpty }.joined(separator: "\n") }

    func follow(_ kind: String, _ value: String, _ words: String) { app.follow(kind, value, words) }
    func lookUp(_ words: String) { app.lookUp(words) }
    func cite(_ selection: Selection) { app.copy(cited(selection), of: selection) }
    func copyCitation() { app.copy(cited(nil), of: nil) }
    func textAt(_ place: String) {}
    func partAt(_ id: String) {}
    func scanAt(_ page: Int, of pages: Int) {}
}

/// A writing in an opinion: the Court's, a dissent.
struct Part: Identifiable, Equatable {
    let id, kind, writer, role: String
    /// Who wrote it, or what it is where nobody is named.
    var name: String { writer.isEmpty ? role : writer }
}

@MainActor @Observable
final class CasePage: ReadPage {
    private var ref: Record
    private var text: Record?
    private var scan: Record?
    private var described = Record()
    /// "text" or "scan".
    private(set) var mode: String
    private(set) var parts: [Part] = []
    private var partRead = ""
    /// The writing being read; over the caption, the first.
    var part: Part? { parts.first { $0.id == partRead } ?? parts.first }
    /// What Oyez has of it, once it has answered.
    private(set) var oyez: Oyez?
    /// The pages on its docket, the Court's and SCOTUSblog's, once they are found.
    private(set) var docket: [Record] = []
    @ObservationIgnored private var oyezAsked = false
    /// The page of the scan now shown, and of how many.
    private(set) var scanPage = (at: 0, of: 0)
    @ObservationIgnored private var place = ""
    @ObservationIgnored private var textReader: TextReader?
    @ObservationIgnored private var scanReader: ScanReader?
    private var scanDocument: ScanDocument?
    @ObservationIgnored private var loads: [String: Task<Void, Never>] = [:]
    private var foundKey = ""

    init(_ app: AppState, _ ref: Record, mode: String) {
        self.ref = ref
        // A slip opinion is the Court's own PDF until a report has it.  Only
        // the text can be opened at the words that cite another case.
        let scanFirst = app.choices.scanFirst && !ref.has("citing")
        self.mode = !mode.isEmpty ? mode : scanFirst || ref.has("pdf") ? "scan" : "text"
        super.init(app)
        load()
    }

    override var key: String { foundKey }
    /// What is known of the one on screen: a scan goes by the report it is of,
    /// and a text by the one whose pages it gives.
    private var onShow: Record { (onScan ? scan : text) ?? described }
    private var whole: String {
        let title = onShow.string("title")
        if !title.isEmpty { return title }
        return [ref.string("name"), ref.string("cite")].filter { !$0.isEmpty }.joined(separator: ", ")
    }
    /// Its name, and where it is reported.
    private var halves: (String, String) {
        guard let found = whole.wholeMatch(of: #/(.*?), (\d.*|No\. .*)/#) else { return (whole, "") }
        return (String(found.1), String(found.2))
    }
    override var title: String { halves.0 }
    override var detail: String { halves.1 }
    /// Without the page a citation gave, or the case it was opened from: come
    /// back to, it opens where it was left.
    override var target: Record {
        var fields = ref.fields
        fields["pin"] = nil
        fields["citing"] = nil
        return Record(["type": "case", "ref": fields])
    }
    override var url: String { (onScan ? scan : text)?.string("url") ?? "" }
    var onScan: Bool { mode == "scan" }
    override var loading: Bool { error.isEmpty && (onScan ? scanDocument == nil : text == nil) }
    /// Where what is on screen is from.
    var source: String { onScan ? host(scan?.string("url") ?? "") : text?.string("source") ?? "" }
    /// The scan as a file named for its case.
    var sharedScan: SharedScan? {
        guard onScan, let path = scan?.string("path") else { return nil }
        return SharedScan(path: path, title: citation())
    }
    override var kept: Kept {
        Kept(key: key, title: title, detail: detail, target: target, mode: mode, textPlace: place,
             scanPage: scanPage.of > 0 ? scanPage.at : -1)
    }

    func show(_ wanted: String) {
        if wanted == mode { return }
        mode = wanted
        error = ""
        load()
        if !key.isEmpty { app.library.moved(key) { $0.mode = wanted } }
    }

    override func again() {
        error = ""
        if onScan { (scan, scanDocument, scanReader) = (nil, nil, nil) } else { (text, textReader) = (nil, nil) }
        load(again: true)
    }

    private func load(again: Bool = false) {
        let wanted = mode
        if (wanted == "scan" ? scan : text) != nil || loads[wanted] != nil { return }
        step = ""
        progress = nil
        loads[wanted] = Task {
            defer { loads[wanted] = nil }
            // Each load says what it is doing only while it is the one shown.
            let told: Telling = { [weak self] what, said in
                if self?.mode == wanted { self?.telling(what, said) }
            }
            let answer = wanted == "scan" ? await Engine.shared.caseScan(ref, telling: told)
                : await Engine.shared.caseText(ref, again: again, telling: told)
            var document: ScanDocument?
            if wanted == "scan", !answer.has("error") {
                document = await ScanDocument.read(answer.string("path"))
            }
            if answer.has("error") || (wanted == "scan" && document == nil) {
                let why = answer.string("error")
                if mode == wanted { error = why.isEmpty ? "This scan could not be shown." : why }
                return
            }
            learn(answer, again: again)
            let last = app.library.lastRead(key)
            if let document {
                let pinned = (ref.has("pin") || ref.has("citing")) && answer.int("page") > 0
                let at = pinned || last == nil || last!.scanPage < 0 ? answer.int("page") : last!.scanPage
                scanPage = (min(at, document.pages - 1), document.pages)
                scan = answer
                scanDocument = document
            } else {
                let pin = ref.string("pin").prefix(while: \.isNumber)
                place = answer.has("at") ? TextReader.words + answer.string("at")
                    : !pin.isEmpty && answer.bool("cited_pages") ? TextReader.page + pin : last?.textPlace ?? ""
                parts = answer.records("sections").filter { $0.string("kind") != "header" }.map {
                    Part(id: $0.string("id"), kind: $0.string("kind"), writer: $0.string("writer"),
                         role: $0.string("role").isEmpty ? $0.string("label") : $0.string("role"))
                }
                text = answer
                if answer.has("links") { putInLinks(answer) }
            }
        }
    }

    /// A long opinion is shown before its citations are read: here they come.
    private func putInLinks(_ answer: Record) {
        Task {
            let got = await Engine.shared.caseLinks(answer.string("links"))
            guard text == answer, got.has("html"), let changed = got.fields["changed"] else { return }
            text = Record(answer.fields.merging(["html": got.string("html")]) { _, now in now })
            textReader?.relink(changed)
        }
    }

    /// What is saved or shared of the text on screen.
    var toSend: TextToSend? {
        onScan ? nil : text.map { TextToSend(html: $0.string("html"), title: citation()) }
    }

    /// Takes what *answer* says of the case, with the page the citation gave.
    private func learn(_ answer: Record, again: Bool) {
        described = answer
        ref = Record(ref.fields.merging(answer.record("ref").fields) { _, now in now })
        if key.isEmpty {
            foundKey = answer.string("key")
            app.library.opened(kept)
        }
        if !oyezAsked || again {
            oyezAsked = true
            Task { if let got = await Engine.shared.oyez(ref, again: again) { oyez = Oyez(got) } }
            Task { docket = await Engine.shared.docket(ref, again: again) }
        }
    }

    override func reader() -> (any Reader)? {
        if onScan {
            if scanReader == nil, let scanDocument {
                scanReader = ScanReader(scanDocument, at: scanPage.at, events: self)
            }
            return scanReader
        }
        if textReader == nil, let text {
            textReader = TextReader(html: text.string("html"), size: app.choices.textSize, place: place,
                                    target: "", events: self)
        }
        return textReader
    }

    override func dropReaders() {
        textReader?.removeFromSuperview()
        scanReader?.removeFromSuperview()
        (textReader, scanReader) = (nil, nil)
    }
    override func look() { textReader?.look(size: app.choices.textSize) }

    func go(to part: Part) { textReader?.call("go", part.id) }

    override func textAt(_ place: String) {
        if place.isEmpty { return }
        self.place = place
        app.library.moved(key) { $0.textPlace = place }
    }
    override func partAt(_ id: String) { partRead = id }
    override func scanAt(_ page: Int, of pages: Int) {
        scanPage = (page, pages)
        app.library.moved(key) { $0.scanPage = page }
    }

    /// The case's citation, as plain words.
    override func citation(_ path: String = "") -> String {
        let before = onShow.string("before"), after = onShow.string("after")
        return [before.isEmpty ? whole : before, after].filter { !$0.isEmpty }.joined(separator: " ")
    }

    /// The text's before its scan's.
    override func cited(_ selection: Selection?) -> Record {
        let said = (text ?? scan)?.record("cited") ?? Record()
        return said.fields.isEmpty ? super.cited(selection) : said
    }
}

func host(_ address: String) -> String {
    let host = URL(string: address)?.host() ?? ""
    return host.hasPrefix("www.") ? String(host.dropFirst(4)) : host
}

/// A unit that a section, or another unit, is in.
struct Crumb: Identifiable, Equatable {
    let id, label: String

    static func list(_ answer: Record?) -> [Crumb] {
        (answer?.fields["crumbs"] as? [[String]] ?? []).filter { $0.count == 2 }
            .map { Crumb(id: $0[0], label: $0[1]) }
    }
}

@MainActor @Observable
final class StatutePage: ReadPage {
    let kind: String
    private(set) var spec: String
    private var answer: Record?
    private var label: String
    /// The sections on either side, "" where there is none.
    private(set) var around = ["", ""]
    /// Where it is looked for on the web, when it cannot be shown here.
    private(set) var browse = ""
    @ObservationIgnored private var place = ""
    @ObservationIgnored private var textReader: TextReader?

    init(_ app: AppState, kind: String, spec: String, label: String) {
        (self.kind, self.spec, self.label) = (kind, spec, label)
        super.init(app)
        load()
    }

    override var key: String { answer?.string("key") ?? "" }
    override var title: String { answer?.string("label") ?? label }
    override var detail: String {
        var heading = answer?.string("heading") ?? ""
        while heading.hasSuffix(".") { heading.removeLast() }
        return heading.replacing(#/^(\[?§+\s*\S+|Rule \S+)\s*/#, with: "")
    }
    override var target: Record {
        Record(["type": "statute", "kind": kind, "spec": answer?.string("spec") ?? spec, "label": title])
    }
    override var url: String { answer?.string("url") ?? "" }
    override var loading: Bool { answer == nil && error.isEmpty }
    var note: String { answer?.string("source_note") ?? "" }
    var toSend: TextToSend? { answer.map { TextToSend(html: $0.string("html"), title: citation()) } }
    /// The units it is in, the largest first.
    var crumbs: [Crumb] { Crumb.list(answer) }
    /// Its number alone.
    var section: String {
        let rest = spec.split(separator: ":", maxSplits: 1).last ?? ""
        return String(rest[..<(rest.lastIndex(of: ":") ?? rest.endIndex)])
    }
    override var kept: Kept {
        Kept(key: key, title: title, detail: detail, target: target, textPlace: place)
    }

    override func again() { error = ""; load() }

    /// The section before or after, in this one's place.
    func turn(to other: String) {
        if other.isEmpty { return }
        dropReaders()
        (spec, label, answer, around, place, error) = (other, "…", nil, ["", ""], "", "")
        load()
    }

    private func load() {
        let asked = spec
        Task {
            let got = await Engine.shared.statute(kind, asked)
            if asked != spec { return }
            if got.has("error") {
                (error, browse) = (got.string("error"), got.string("browse"))
                return
            }
            if got.string("target").isEmpty { place = app.library.lastRead(got.string("key"))?.textPlace ?? "" }
            answer = got
            app.library.opened(kept)
            let pair = await Engine.shared.neighbors(kind, asked)
            if asked == spec { around = pair }
        }
    }

    override func reader() -> (any Reader)? {
        if textReader == nil, let answer {
            textReader = TextReader(html: answer.string("html"), size: app.choices.textSize, place: place,
                                    target: answer.string("target"), events: self)
        }
        return textReader
    }
    override func dropReaders() {
        textReader?.removeFromSuperview()
        textReader = nil
    }
    override func look() { textReader?.look(size: app.choices.textSize) }

    override func textAt(_ place: String) {
        if place.isEmpty { return }
        self.place = place
        app.library.moved(key) { $0.textPlace = place }
    }

    /// Its citation, to the subdivision *path*: "29 C.F.R. § 1614.105(a) (2026)".
    override func citation(_ path: String = "") -> String {
        let cite = answer?.string("cite") ?? ""
        let whole = cite.isEmpty ? title : cite
        guard let dated = whole.wholeMatch(of: #/(.*?)( \([^()]*\))/#) else { return whole + path }
        return dated.1 + path + dated.2
    }
}

/// A table of contents: a title of the Code, a part of the C.F.R., a set of rules.
@MainActor @Observable
final class UnitPage: ReadPage {
    private let address: String
    private let here: String
    private let label: String
    private var answer: Record?
    @ObservationIgnored private var place = ""
    @ObservationIgnored private var textReader: TextReader?

    init(_ app: AppState, address: String, here: String, label: String) {
        (self.address, self.here, self.label) = (address, here, label)
        super.init(app)
        load()
    }

    override var title: String {
        let found = answer?.string("label") ?? ""
        return found.isEmpty ? label : found
    }
    override var detail: String { answer?.string("heading") ?? "" }
    override var url: String { answer?.string("url") ?? "" }
    override var loading: Bool { answer == nil && error.isEmpty }
    var crumbs: [Crumb] { Crumb.list(answer) }

    override func again() { error = ""; load() }

    private func load() {
        Task {
            let got = await Engine.shared.unit(address, here: here)
            if got.has("error") { error = got.string("error") } else { answer = got }
        }
    }

    override func reader() -> (any Reader)? {
        if textReader == nil, let answer {
            textReader = TextReader(html: answer.string("html"), size: app.choices.textSize, place: place,
                                    target: place.isEmpty ? "here" : "", events: self)
        }
        return textReader
    }
    override func dropReaders() {
        textReader?.removeFromSuperview()
        textReader = nil
    }
    override func look() { textReader?.look(size: app.choices.textSize) }
    override func textAt(_ place: String) { self.place = place }
    override func cite(_ selection: Selection) { app.copy(selection.text) }
}

/// A PDF of the web's: the Statutes at Large, the Federal Register, or a
/// *case* in the English Reports, as mobile_app.py names one.
@MainActor @Observable
final class PdfPage: ReadPage {
    private let address: String
    private let name: String
    private let `case`: Record?
    /// What to know of it: that it is another printing than the one cited.
    let note: String
    private var path = ""
    private var document: ScanDocument?
    /// The page now shown, and of how many.
    private(set) var at = (page: 0, of: 0)
    @ObservationIgnored private var scanReader: ScanReader?

    init(_ app: AppState, url: String, title: String, case: Record? = nil, note: String = "") {
        (address, name, self.case, self.note) = (url, title, `case`, note)
        super.init(app)
        load()
    }

    override var key: String { "pdf:\(address)" }
    override var title: String { name }
    override var url: String { address }
    var source: String { host(address) }
    override var detail: String { `case`?.string("detail") ?? "" }
    /// Without the page a citation gave: come back to, it opens where it was left.
    override var target: Record {
        guard let `case` else { return Record(["type": "pdf", "url": address, "title": name, "note": note]) }
        return Record(["type": "engrep", "case": `case`.fields.merging(["page": 0, "mark": ""]) { _, now in now }])
    }
    var isCase: Bool { `case` != nil }
    override func citation(_ path: String = "") -> String {
        `case`.map { "\($0.string("before")) \($0.string("after"))" } ?? name
    }
    override func cited(_ selection: Selection?) -> Record {
        if let `case` { return `case` }
        return super.cited(selection)
    }
    override var loading: Bool { document == nil && error.isEmpty }
    var sharedScan: SharedScan? { document == nil ? nil : SharedScan(path: path, title: citation()) }
    override var kept: Kept {
        Kept(key: key, title: title, detail: detail, target: target, scanPage: at.of > 0 ? at.page : -1)
    }

    override func again() { error = ""; load() }

    private func load() {
        Task {
            let told: Telling = { [weak self] in self?.telling($0, $1) }
            let got = if let `case` { await app.commonLii.scan(`case`, telling: told) }
                else { await Engine.shared.pdf(address, telling: told) }
            if got.has("error") { error = got.string("error"); return }
            path = got.string("path")
            guard let read = await ScanDocument.read(path) else { error = "This file could not be shown."; return }
            let last = app.library.lastRead(key)?.scanPage ?? -1
            var cited = (`case` ?? got).int("page")
            if let mark = Int(`case`?.string("mark") ?? "") { cited = await read.page(marked: mark) ?? 0 }
            at = (min(last >= 0 && (`case` == nil || cited == 0) ? last : cited, read.pages - 1), read.pages)
            app.library.opened(kept)
            document = read
        }
    }

    override func reader() -> (any Reader)? {
        if scanReader == nil, let document { scanReader = ScanReader(document, at: at.page, events: self) }
        return scanReader
    }
    override func dropReaders() {
        scanReader?.removeFromSuperview()
        scanReader = nil
    }
    override func scanAt(_ page: Int, of pages: Int) {
        at = (page, pages)
        app.library.moved(key) { $0.scanPage = page }
    }
}
