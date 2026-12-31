import SwiftUI

/// One case in a list: its name, then where it is reported.
struct CaseRow: View {
    let title: String
    let detail: String
    var snippet = ""
    var snippetLines = 2
    let open: () -> Void

    var body: some View {
        Button(action: open) {
            VStack(alignment: .leading, spacing: 3) {
                Text(title).font(.caseName).foregroundStyle(.ink).lineLimit(3)
                if !detail.isEmpty { Text(detail).font(.subheadline).foregroundStyle(.faint) }
                if !snippet.isEmpty {
                    Text(snippet).font(.footnote).foregroundStyle(.ink).lineLimit(snippetLines).padding(.top, 2)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 4)
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        .onPaper()
    }
}

/// A row of mobile_app.py's.
private struct FoundRow: View {
    @Environment(AppState.self) private var app
    let row: Record
    var snippetLines = 2
    var dated = false

    var body: some View {
        let court = [row.bool("scotus") ? "" : row.string("court"), row.string("year")]
        let end = dated ? "" : court.filter { !$0.isEmpty }.joined(separator: " ")
        CaseRow(title: row.string("name"),
                detail: [row.string("detail"), end].filter { !$0.isEmpty }.joined(separator: "  ·  "),
                snippet: row.string("snippet"), snippetLines: snippetLines) {
            app.open(Record(["type": "case", "ref": row.record("ref").fields]))
        }
    }
}

private struct KeptRow: View {
    @Environment(AppState.self) private var app
    let entry: Kept
    var body: some View { CaseRow(title: entry.title, detail: entry.detail) { app.open(entry) } }
}

private struct Hint: View {
    let text: String
    var body: some View { Text(text).foregroundStyle(.faint).listRowSeparator(.hidden).onPaper() }
}

private struct Empty: View {
    let title: String, symbol: String, text: String
    var body: some View {
        ContentUnavailableView(title, systemImage: symbol, description: Text(text)).background(.paper)
    }
}

private extension View {
    func onPaper() -> some View { listRowBackground(Color(Theme.paper)).listRowSeparatorTint(Color(Theme.rule)) }
    func paperList() -> some View {
        listStyle(.plain).scrollContentBackground(.hidden).background(.paper)
    }
}

/// The rows of a list by their keys, each once.
private func distinct(_ rows: [Record]) -> [(id: String, row: Record)] {
    var seen: Set<String> = []
    return rows.map { ($0.string("key"), $0) }.filter { seen.insert($0.0).inserted }
}

// ---------------------------------------------------------------------------

struct SearchScreen: View {
    @Environment(AppState.self) private var app

    var body: some View {
        let search = app.search
        List {
            if search.query.allSatisfy(\.isWhitespace) {
                let recent = app.library.history.prefix(12)
                if recent.isEmpty { Welcome() } else {
                    Section { ForEach(recent) { KeptRow(entry: $0) } } header: { SectionTitle(text: "Lately opened") }
                }
            } else {
                if let cited = search.cited { OpenRow(target: cited) }
                if let results = search.results {
                    ForEach(distinct(results), id: \.id) { FoundRow(row: $0.row) }
                    if search.searching {
                        HStack(spacing: 12) { ProgressView(); Text("Searching…").foregroundStyle(.faint) }
                            .listRowSeparator(.hidden).onPaper()
                    } else if results.isEmpty {
                        Hint(text: "No cases were found for “\(search.asked)”.")
                    }
                    if !search.note.isEmpty { Hint(text: search.note) }
                } else {
                    ForEach(distinct(search.suggestions), id: \.id) { FoundRow(row: $0.row) }
                    if !app.warm { Hint(text: "Reading the list of cases…") }
                    Button(action: search.go) {
                        Label("Search for “\(search.query)”", systemImage: "magnifyingglass").foregroundStyle(.accent)
                    }
                    .onPaper()
                }
            }
        }
        .paperList()
        .scrollDismissesKeyboard(.immediately)
        .navigationTitle("GetCases")
        .searchable(text: Binding { search.query } set: { search.type($0) },
                    placement: .navigationBarDrawer(displayMode: .always),
                    prompt: "Case name, citation or statute")
        .onSubmit(of: .search, search.go)
        .autocorrectionDisabled()
        .textInputAutocapitalization(.never)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Button("Settings", systemImage: "gearshape") { app.showSettings = true }
            }
        }
    }
}

private struct SectionTitle: View {
    let text: String
    var body: some View {
        Text(text).font(.subheadline.weight(.semibold)).foregroundStyle(.accent).textCase(nil)
    }
}

/// What the line typed opens, when it is a citation.
private struct OpenRow: View {
    @Environment(AppState.self) private var app
    let target: Record

    private var label: String {
        let ref = target.record("ref"), pin = ref.string("pin")
        return switch target.string("type") {
        case "case": [ref.string("name"), ref.string("cite")].filter { !$0.isEmpty }.joined(separator: ", ")
            + (pin.isEmpty ? "" : ", at \(pin)")
        case "statute", "unit": target.string("label")
        case "engrep": target.record("case").string("before")
        case "choose": "one of \(target.records("choices").count) cases cited so"
        case "pdf": target.string("title")
        case "browse": host(target.string("url"))
        case "lookup": target.string("label").isEmpty ? "this case" : target.string("label")
        default: ""
        }
    }

    var body: some View {
        if !label.isEmpty {
            Button { app.open(target) } label: {
                Label("Open \(label)", systemImage: "arrow.right").fontWeight(.medium).foregroundStyle(.accent)
            }
            .onPaper()
        }
    }
}

private struct Welcome: View {
    @Environment(AppState.self) private var app
    private static let lines = ["Marbury v. Madison", "410 U.S. 113", "42 U.S.C. § 1983", "29 C.F.R. § 1614.105",
                                "Fed. R. Evid. 404(b)", "U.S. Const. amend. XIV"]

    var body: some View {
        Hint(text: "Type a case’s name, or a citation:")
        ForEach(Self.lines, id: \.self) { line in
            Button { app.search.type(line) } label: { Text(line).font(.caseName).foregroundStyle(.accent) }
                .listRowSeparator(.hidden).onPaper()
        }
    }
}

// ---------------------------------------------------------------------------

struct CourtScreen: View {
    @Environment(AppState.self) private var app
    @State private var orders = false

    var body: some View {
        let court = app.court
        let rows = orders && court.term == 0 ? court.orders : court.opinions
        VStack(spacing: 0) {
            if court.term == 0 {
                Picker("Which opinions", selection: $orders) {
                    Text("Opinions of the Court").tag(false)
                    Text("Relating to orders").tag(true)
                }
                .pickerStyle(.segmented).padding(.horizontal).padding(.vertical, 8)
            }
            if !rows.isEmpty {
                List {
                    if !court.error.isEmpty { Hint(text: "\(court.error) These are the opinions last read.") }
                    ForEach(distinct(rows), id: \.id) { FoundRow(row: $0.row, snippetLines: 5, dated: true) }
                }
                .paperList()
                .refreshable { await court.load() }
            } else if !court.error.isEmpty {
                Trouble(text: court.error) { Task { await court.load() } }
            } else if court.loading {
                Loading()
            } else {
                Empty(title: "No opinions yet", symbol: "building.columns",
                      text: "The Court has issued none this term.")
            }
        }
        .background(.paper)
        .navigationTitle(Self.name(court.term))
        .navigationBarTitleDisplayMode(.inline)
        .toolbar {
            ToolbarItem(placement: .topBarTrailing) {
                Menu("Choose a term", systemImage: "calendar") {
                    Picker("Term", selection: Binding { court.term } set: { court.choose($0) }) {
                        // The Court's site has each term's slip opinions from 2017 on.
                        ForEach([0] + (17...max(17, court.thisTerm)).reversed(), id: \.self) {
                            Text(Self.name($0)).tag($0)
                        }
                    }
                }
            }
        }
        .task { await court.shown() }
    }

    private static func name(_ term: Int) -> String {
        term == 0 ? "Latest opinions" : "October Term \(String(2000 + term))"
    }
}

// ---------------------------------------------------------------------------

private extension [Kept] {
    /// Those with every word of *wanted* in their name or citation.
    func matching(_ wanted: String) -> [Kept] {
        let words = wanted.lowercased().split(separator: " ")
        return filter { entry in
            let said = "\(entry.title) \(entry.detail)".lowercased()
            return words.allSatisfy { said.contains($0) }
        }
    }
}

struct BookmarksScreen: View {
    @Environment(AppState.self) private var app
    @State private var wanted = ""

    var body: some View {
        let all = app.library.bookmarks
        Group {
            if all.isEmpty {
                Empty(title: "No bookmarks yet", symbol: "bookmark",
                      text: "Touch the bookmark at the top of a case or a statute to keep it here.")
            } else {
                List(all.matching(wanted)) { entry in
                    KeptRow(entry: entry).swipeActions {
                        Button("Remove", systemImage: "bookmark.slash", role: .destructive) { app.removeBookmark(entry) }
                    }
                }
                .paperList()
                .searchable(text: $wanted, prompt: "Find a bookmark")
            }
        }
        .navigationTitle("Bookmarks")
    }
}

struct HistoryScreen: View {
    @Environment(AppState.self) private var app
    @State private var wanted = ""
    @State private var clearing = false

    var body: some View {
        let all = app.library.history
        Group {
            if all.isEmpty {
                Empty(title: "Nothing opened yet", symbol: "clock.arrow.circlepath",
                      text: "The cases and statutes you open are listed here.")
            } else {
                List {
                    ForEach(Self.days(all.matching(wanted)), id: \.day) { day, entries in
                        Section {
                            ForEach(entries) { entry in
                                KeptRow(entry: entry).swipeActions {
                                    Button("Remove", systemImage: "trash", role: .destructive) {
                                        app.library.forget(entry.key)
                                    }
                                }
                            }
                        } header: { SectionTitle(text: day) }
                    }
                }
                .paperList()
                .searchable(text: $wanted, prompt: "Find in the history")
                .toolbar {
                    ToolbarItem(placement: .topBarTrailing) {
                        Button("Clear the history", systemImage: "trash") { clearing = true }
                    }
                }
            }
        }
        .navigationTitle("History")
        .alert("Clear the history?", isPresented: $clearing) {
            Button("Clear", role: .destructive) { app.library.clearHistory() }
            Button("Cancel", role: .cancel) {}
        } message: { Text("Your bookmarks are kept.") }
    }

    /// The entries of each day, which are the latest first.
    private static func days(_ entries: [Kept]) -> [(day: String, entries: [Kept])] {
        var days: [(day: String, entries: [Kept])] = []
        for entry in entries {
            let day = Calendar.current.isDateInToday(entry.at) ? "Today"
                : Calendar.current.isDateInYesterday(entry.at) ? "Yesterday"
                : entry.at.formatted(date: .long, time: .omitted)
            if days.last?.day == day { days[days.count - 1].entries.append(entry) } else { days.append((day, [entry])) }
        }
        return days
    }
}
