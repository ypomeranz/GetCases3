import Network
import SwiftUI
import UniformTypeIdentifiers

enum Tab: String, CaseIterable, Identifiable {
    case search = "Search", court = "Supreme Court", bookmarks = "Bookmarks", history = "History"
    var id: String { rawValue }
}

/// Said at the foot of the screen for a moment, with something to do about it.
struct Notice: Identifiable {
    let id = UUID()
    let text: String
    var action = ""
    var act: () -> Void = {}
}

/// Everything the screens show, and what touching them does.
@MainActor @Observable
final class AppState {
    let library: Library
    let choices: Choices
    @ObservationIgnored private(set) lazy var search = SearchState(self)
    @ObservationIgnored private(set) lazy var court = CourtState(self)

    var tab = Tab.search
    /// What is open in each tab, one on top of another.
    private(set) var pages: [Tab: [Page]] = [:]
    var showSettings = false
    var notice: Notice?
    /// A file made to be saved or shared.
    var outgoing: Outgoing?
    /// A citation that several cases answer to, while one is chosen.
    var choosing: Record?
    let commonLii = CommonLii()
    /// Whether the names of the cases have been read.
    private(set) var warm = false
    /// Why the app's own code could not be started, which nothing mends.
    private(set) var broken = ""
    var hasToken = true
    /// Whether states' cases are cited by the numbers their courts gave them.
    var stateNumbers = false

    @ObservationIgnored private let network = NWPathMonitor()
    /// What the phone was last connected by.
    @ObservationIgnored private var interfaces: [NWInterface.InterfaceType]?
    /// How many readers are kept as they are, to be come back to.
    private static let livePages = 6

    init(library: Library, choices: Choices) {
        self.library = library
        self.choices = choices
    }

    func start() {
        Task {
            let recent = library.history.filter { $0.target.string("type") == "case" }.prefix(60)
                .map { $0.target.record("ref") }
            do { try await Engine.shared.warm(Array(recent)) } catch { broken = error.localizedDescription }
            warm = true
            hasToken = await Engine.shared.hasToken()
            stateNumbers = await Engine.shared.citesByStateNumbers()
        }
        network.pathUpdateHandler = { path in
            guard path.status == .satisfied else { return }
            let now = path.availableInterfaces.map(\.type)
            Task { @MainActor in
                let last = self.interfaces
                self.interfaces = now
                if let last, last != now { await Engine.shared.networkChanged() }
            }
        }
        network.start(queue: .main)
    }

    // -- Opening things ----------------------------------------------------

    func pages(in tab: Tab) -> Binding<[Page]> {
        Binding { self.pages[tab] ?? [] } set: { self.set($0, in: tab) }
    }

    private func set(_ now: [Page], in tab: Tab) {
        let gone = (pages[tab] ?? []).filter { !now.contains($0) }
        pages[tab] = now
        for page in gone { page.close() }
        if !gone.isEmpty { library.saveMoves() }
        // The readers furthest back are made again when come back to.
        for old in now.dropLast(Self.livePages) { old.dropReaders() }
    }

    private func push(_ page: Page) { set((pages[tab] ?? []) + [page], in: tab) }

    /// The cases citing the one *page* shows.
    func openCiting(_ page: CasePage) {
        push(CitingPage(self, ref: page.target.record("ref"), of: page.title))
    }

    /// Shows what a *target* of mobile_app.py's names.
    func open(_ target: Record, mode: String = "") {
        if let page = page(for: target, mode: mode) { push(page) }
        else if target.string("type") == "browse" { browse(target.string("url")) }
        else if target.string("type") == "choose" { choosing = target }
        else {
            let said = [target.string("message"), target.string("error")].first { !$0.isEmpty }
            say(said ?? "There is nowhere to open that.")
        }
    }

    private func page(for target: Record, mode: String) -> Page? {
        switch target.string("type") {
        case "case": CasePage(self, target.record("ref"), mode: mode)
        case "statute": StatutePage(self, kind: target.string("kind"), spec: target.string("spec"),
                                    label: target.string("label"))
        case "unit": UnitPage(self, address: target.string("address"), here: target.string("here"),
                              label: target.string("label"))
        case "pdf": PdfPage(self, url: target.string("url"), title: target.string("title"),
                            note: target.string("note"))
        case "engrep":
            PdfPage(self, url: target.record("case").string("url"), title: target.record("case").string("name"),
                    case: target.record("case"))
        case "lookup": LookUpPage(self, kind: target.string("kind"), value: target.string("value"))
        default: nil
        }
    }

    /// As it was last read: its text or its PDF.
    func open(_ entry: Kept) { open(entry.target, mode: library.lastRead(entry.key)?.mode ?? entry.mode) }

    func follow(_ kind: String, _ value: String, _ words: String) {
        if kind == "unit-entry" {
            push(UnitPage(self, address: value, here: "", label: "Contents"))
            return
        }
        Task { open(await Engine.shared.follow(kind, value, words)) }
    }

    /// Opens the citation in *words*, or searches for them.
    func lookUp(_ words: String) {
        let asked = words.split(whereSeparator: \.isWhitespace).joined(separator: " ")
        if asked.isEmpty { return }
        Task {
            if let target = await Engine.shared.resolve(asked) { open(target); return }
            set([], in: .search)
            tab = .search
            search.type(String(asked.prefix(200)))
            search.go()
        }
    }

    /// Opens *target* where *page* was, unless that has been closed since.
    func replace(_ page: Page, with target: Record) {
        guard let (tab, open) = pages.first(where: { $0.value.contains(page) }) else { return }
        if let next = self.page(for: target, mode: "") {
            set(open.map { $0 === page ? next : $0 }, in: tab)
        } else {
            set(open.filter { $0 !== page }, in: tab)
            self.open(target)
        }
    }

    /// getcases://open?q=…, as from a shortcut: a citation, or words to find.
    func open(_ url: URL) {
        let asked = URLComponents(url: url, resolvingAgainstBaseURL: false)?.queryItems
        if let words = asked?.first(where: { $0.name == "q" })?.value { lookUp(String(words.prefix(500))) }
    }

    /// The text is to be set anew, larger or in other colors.
    func look() { for page in pages.values.joined() { page.look() } }

    // -- What is done with them ----------------------------------------------

    func toggleBookmark(_ page: ReadPage) {
        if page.key.isEmpty { return }
        let was = library.isBookmarked(page.key)
        library.toggleBookmark(page.kept)
        say(was ? "Bookmark removed" : "Bookmarked")
    }

    func removeBookmark(_ entry: Kept) {
        let index = library.bookmarks.firstIndex(of: entry) ?? 0
        library.toggleBookmark(entry)
        say("Bookmark removed", action: "Undo") { self.library.restoreBookmark(entry, at: index) }
    }

    func copy(_ text: String) {
        UIPasteboard.general.string = text
        say("Copied")
    }

    /// Copies the citation of what *cited* describes, after the *selection*
    /// in it if there is one: the name in italics, where what it is pasted
    /// into has them.
    func copy(_ cited: Record, of selection: Selection?) {
        Task {
            let made = await Engine.shared.copied(cited, selection?.said)
            if made.has("error") { say(made.string("error")); return }
            UIPasteboard.general.setItems([Self.copied(made)])
            say("Copied")
        }
    }

    /// What goes on the clipboard of passages.py's: each app takes the kind
    /// it knows.
    static func copied(_ made: Record) -> [String: Any] {
        [UTType.utf8PlainText.identifier: made.string("plain"),
         UTType.rtf.identifier: Data(made.string("rtf").utf8),
         // Without its encoding said, it is read as another's.
         UTType.html.identifier: Data("<meta charset=\"utf-8\">\(made.string("html"))".utf8)]
    }

    /// Writes a text out as the kind of file chosen, to be saved or shared.
    func send(_ text: TextToSend, as format: TextFormat) {
        say("Making the \(format.rawValue)…", for: 120)
        Task {
            let file = await text.write(as: format)
            notice = nil
            if let file { outgoing = Outgoing(file: file) } else { say("The \(format.rawValue) could not be made.") }
        }
    }

    func browse(_ address: String) {
        guard let url = URL(string: address), ["http", "https"].contains(url.scheme) else { return }
        UIApplication.shared.open(url)
    }

    func say(_ text: String, action: String = "", for seconds: Double? = nil, act: @escaping () -> Void = {}) {
        let mine = Notice(text: text, action: action, act: act)
        notice = mine
        Task {
            try? await Task.sleep(for: .seconds(seconds ?? (action.isEmpty ? 2 : 5)))
            if notice?.id == mine.id { notice = nil }
        }
    }
}

/// The line typed and the cases it finds.
@MainActor @Observable
final class SearchState {
    @ObservationIgnored private unowned let app: AppState
    private(set) var query = ""
    /// What the line, still being typed, most likely means.
    private(set) var suggestions: [Record] = []
    /// What the line opens when it is a citation.
    private(set) var cited: Record?
    /// The cases found for ``asked``, or nil before a search.
    private(set) var results: [Record]?
    private(set) var asked = ""
    private(set) var searching = false
    private(set) var note = ""
    @ObservationIgnored private var typing: Task<Void, Never>?
    @ObservationIgnored private var turn = 0

    init(_ app: AppState) { self.app = app }

    func type(_ text: String) {
        if text == query { return }     // a field says so again when left
        query = text
        results = nil
        note = ""
        turn += 1
        searching = false
        typing?.cancel()
        let line = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if line.isEmpty {
            suggestions = []
            cited = nil
            return
        }
        typing = Task {
            try? await Task.sleep(for: .milliseconds(60))
            if Task.isCancelled { return }
            let found = await Engine.shared.suggest(line)
            if Task.isCancelled { return }
            suggestions = found
            let target = await Engine.shared.resolve(line)
            if !Task.isCancelled { cited = target }
        }
    }

    /// The line is entered: opens the citation it is, or searches.
    func go() {
        let line = query.trimmingCharacters(in: .whitespacesAndNewlines)
        if line.isEmpty { return }
        typing?.cancel()
        turn += 1
        let mine = turn
        Task {
            let target = await Engine.shared.resolve(line)
            if mine != turn { return }
            cited = target
            if let target { app.open(target); return }
            asked = line
            results = []
            searching = true
            note = ""
            do {
                try await Engine.shared.search(line) { what, said in
                    guard mine == self.turn, let text = said.first as? String else { return }
                    if what == "rows" { self.results = Record.list(json: text) } else { self.note = text }
                }
            } catch {
                if mine == turn { note = "The search went wrong: \(error.localizedDescription)" }
            }
            if mine == turn { searching = false }
        }
    }
}

/// The Supreme Court's latest opinions, or those of a term.
@MainActor @Observable
final class CourtState {
    @ObservationIgnored private unowned let app: AppState
    private(set) var opinions: [Record] = []
    private(set) var orders: [Record] = []
    private(set) var loading = false
    private(set) var error = ""
    /// The term shown, in two digits; 0 for the latest of them all.
    private(set) var term = 0
    private(set) var thisTerm = 0
    @ObservationIgnored private var at = Date.distantPast

    init(_ app: AppState) { self.app = app }

    /// The tab is come to: read again if it has been a while.
    func shown() async { if !loading && at.timeIntervalSinceNow < -15 * 60 { await load() } }

    func choose(_ term: Int) {
        if term == self.term { return }
        self.term = term
        opinions = []
        orders = []
        Task { await load() }
    }

    func load() async {
        let wanted = term
        loading = true
        error = ""
        if thisTerm == 0 { thisTerm = await Engine.shared.currentTerm() }
        if wanted == 0, opinions.isEmpty, let kept = await Engine.shared.keptOpinions(), wanted == term {
            take(kept)
        }
        let got = wanted == 0 ? await Engine.shared.recentOpinions() : await Engine.shared.termOpinions(wanted)
        if wanted != term { return }
        loading = false
        if got.has("error") { error = got.string("error") } else { take(got); at = .now }
    }

    private func take(_ got: Record) {
        opinions = got.records("opinions")
        orders = got.records("orders")
    }
}
