import SwiftUI

/// A citing case (mobile_citing.py's row).
struct CitingCase: Identifiable {
    let id = UUID()
    let name: String
    /// Its citation, court and date.
    let place: String
    let note: String
    /// Google Scholar's bars, 0 to 3, for how much it discusses the case.
    let depth: Int
    /// What it says became of the case, "" for nothing.
    let warning: String
    /// Where it cites the case, the words that name it in bold.
    let passage: AttributedString
    /// What opens it, or nil where there is nothing to open it by.
    let target: Record?

    init(_ said: Record) {
        (name, place, note) = (said.string("name"), said.string("where"), said.string("note"))
        depth = min(3, max(0, said.int("depth")))
        warning = said.string("warning")
        passage = (said.fields["passage"] as? [[Any]] ?? []).reduce(into: AttributedString()) { all, run in
            var words = AttributedString(run.first as? String ?? "")
            if (run.last as? NSNumber)?.boolValue == true { words.font = Font.footnote.bold() }
            all += words
        }
        let target = said.record("target")
        self.target = target.fields.isEmpty ? nil : target
    }
}

/// The cases citing the case *ref* names, and what they say became of it.
@MainActor @Observable
final class CitingPage: Page {
    override var title: String { "Citing cases" }
    /// The case they cite.
    let of: String
    private let ref: Record
    private(set) var rows: [CitingCase] = []
    /// What they say between them (mobile_citing.py's said), and those saying it.
    private(set) var warnings: Record?
    private(set) var warning: [CitingCase] = []
    /// Whether all the cases that warn of something are listed.
    var everyWarning = false
    /// Where the list is from and how many are on it; what there is to know of
    /// that; and why there are none.
    private(set) var heading = ""
    private(set) var note = ""
    private(set) var none = ""
    /// Why it goes no further, when it should.
    private(set) var failure = ""
    /// What can be done about it: what each says, and is called.
    private(set) var actions: [[String]] = []
    private(set) var more = false
    private(set) var loading = false
    private(set) var newest = false
    /// The courts it can be narrowed to: what each is called here, and its name.
    private(set) var courts = [["", "Every court"]]
    /// Those of the last so many years, or 0 for them all.
    private(set) var years = 0
    private(set) var court = ""
    /// The order asked for, or nil for the list's own.
    @ObservationIgnored private var ordered: Bool?
    @ObservationIgnored private var index = 0
    @ObservationIgnored private var asked = 0

    init(_ app: AppState, ref: Record, of: String) {
        (self.ref, self.of) = (ref, of)
        super.init(app)
        load(0)
    }

    func order(newest: Bool) {
        if newest == self.newest { return }
        ordered = newest
        load(0)
    }
    func narrow(years: Int) {
        if years == self.years { return }
        self.years = years
        load(0)
    }
    func narrow(court: String) {
        if court == self.court { return }
        self.court = court
        load(0)
    }
    func next() { if !loading { load(index + 1) } }
    /// One of the ``actions``: the page that failed again, or another list.
    func act(_ first: String) {
        load(first.isEmpty && !failure.isEmpty && !rows.isEmpty ? index + 1 : 0, first: first)
    }

    private func load(_ wanted: Int, first: String = "") {
        asked += 1
        let mine = asked
        loading = true
        (failure, actions) = ("", [])
        if wanted == 0 { (rows, note, none, more) = ([], "", "", false) }
        var asking: [String: Any] = ["index": wanted, "first": first, "years": years, "court": court]
        if let ordered { asking["newest"] = ordered }
        Task {
            let got = await Engine.shared.citingCases(ref, Record(asking))
            if mine != asked { return }     // the reader has asked for another since
            loading = false
            if got.has("error") || got.bool("failed") {
                failure = got.has("error") ? got.string("error") : got.string("note")
                actions = got.fields["actions"] as? [[String]] ?? [["Try again", ""]]
            } else {
                index = wanted
                rows += got.records("rows").map(CitingCase.init)
                (heading, note, none) = (got.string("heading"), got.string("note"), got.string("none"))
                (more, newest) = (got.bool("more"), got.bool("newest"))
                actions = got.fields["actions"] as? [[String]] ?? []
                courts = got.fields["courts"] as? [[String]] ?? courts
            }
            // After the list, which they would hold up.
            lookForWarnings()
        }
    }

    func lookForWarnings(again: Bool = false) {
        Task {
            await Engine.shared.citingWarnings(ref, again: again) { [weak self] said in
                self?.warnings = said
                self?.warning = said.records("rows").map(CitingCase.init)
            }
        }
    }
}

/// The way from a case to those citing it.
struct CitingButton: View {
    let open: () -> Void

    var body: some View {
        Button(action: open) {
            HStack(spacing: 4) {
                Text("Citing cases").font(.subheadline.weight(.medium)).foregroundStyle(.ink)
                Image(systemName: "chevron.right").font(.caption.weight(.semibold)).foregroundStyle(.faint)
            }
            .lineLimit(1).fixedSize()
            .padding(.leading, 14).padding(.trailing, 10).frame(minHeight: 32)
            .background(.raised, in: .capsule)
            .contentShape(.rect.inset(by: -6))
        }
        .buttonStyle(.plain)
    }
}

struct CitingScreen: View {
    let page: CitingPage

    var body: some View {
        ScrollView {
            LazyVStack(alignment: .leading, spacing: 0) {
                if let said = page.warnings {
                    Warned(page: page, said: said)
                    let shown = page.everyWarning ? page.warning.count : said.int("shown")
                    ForEach(page.warning.prefix(shown)) { CitingRow(citing: $0) }
                    if page.warning.count > shown {
                        Button("Show all \(page.warning.count)") { page.everyWarning = true }.padding(.vertical, 12)
                    }
                }
                ListHead(page: page)
                ForEach(page.rows) { CitingRow(citing: $0) }
                ListFoot(page: page)
            }
            .padding(.horizontal, 20)
        }
        .background(.paper)
        .navigationTitle(page.title)
        .navigationBarTitleDisplayMode(.inline)
        .toolbar(.hidden, for: .tabBar)
        .toolbar {
            ToolbarItem(placement: .principal) {
                VStack(spacing: 0) {
                    Text(page.title).font(.custom("Charter-Bold", size: 16, relativeTo: .headline))
                    if !page.of.isEmpty { Text(page.of).font(.caption).foregroundStyle(.faint) }
                }
                .lineLimit(1)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(.isHeader)
            }
        }
    }
}

/// What the citing cases say between them of the case.
private struct Warned: View {
    @Environment(AppState.self) private var app
    let page: CitingPage
    let said: Record

    var body: some View {
        let red = Theme.kind("dissent")
        let grave = said.bool("grave")
        let line = said.string("line"), cause = said.string("cause"), according = said.string("according")
        VStack(alignment: .leading, spacing: 6) {
            if !line.isEmpty {
                Text((grave ? "⚠︎ " : "") + line + (!cause.isEmpty && according.isEmpty ? " by" : ""))
                    .font(.headline).foregroundStyle(grave ? red : .ink).accessibilityAddTraits(.isHeader)
                if !cause.isEmpty {
                    let words = according.isEmpty ? cause : "by \(cause), \(according)"
                    let target = said.record("cause_target")
                    if target.fields.isEmpty { Text(words).font(.caseName).foregroundStyle(red) } else {
                        Button { app.open(target) } label: {
                            Text(words).font(.caseName).multilineTextAlignment(.leading).foregroundStyle(.accent)
                        }
                    }
                }
                if !said.string("exceptions").isEmpty { Text(said.string("exceptions")).font(.subheadline) }
            }
            ForEach(["nobody", "asking", "trouble"], id: \.self) { note in
                if !said.string(note).isEmpty { Faint(text: said.string(note)) }
            }
            if said.bool("again") {
                Button("Look for warnings again") { page.lookForWarnings(again: true) }.buttonStyle(.bordered)
            }
            if !said.string("caveat").isEmpty { Faint(text: said.string("caveat")) }
        }
        .padding(.top, 14).padding(.bottom, 4)
    }
}

/// Where the list is from, and what orders and narrows it.
private struct ListHead: View {
    let page: CitingPage
    private static let spans = [(0, "Any year"), (1, "The last year"), (5, "The last 5 years"),
                                (10, "The last 10 years"), (25, "The last 25 years")]

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(page.heading.isEmpty ? "The cases citing it" : page.heading)
                .font(.subheadline.weight(.semibold)).accessibilityAddTraits(.isHeader)
            if !page.note.isEmpty { Faint(text: page.note) }
            if page.failure.isEmpty { Actions(page: page) }
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    Choice(label: "Order", chosen: page.newest, on: page.newest,
                           choices: [(false, "By relevance"), (true, "Newest first")]) { page.order(newest: $0) }
                    Choice(label: "Years", chosen: page.years, on: page.years != 0,
                           choices: Self.spans) { page.narrow(years: $0) }
                    Choice(label: "Courts", chosen: page.court, on: !page.court.isEmpty,
                           choices: page.courts.filter { $0.count == 2 }.map { ($0[0], $0[1]) }) {
                        page.narrow(court: $0)
                    }
                }
            }
            Color(Theme.rule).frame(height: 0.5)
        }
        .padding(.top, 14)
    }
}

/// One of the *choices*, on a button that lists the others.
private struct Choice<Value: Hashable>: View {
    let label: String
    let chosen: Value
    /// Whether it narrows or reorders the list.
    let on: Bool
    let choices: [(Value, String)]
    let choose: (Value) -> Void

    var body: some View {
        Menu {
            Picker(label, selection: Binding { chosen } set: { choose($0) }) {
                ForEach(choices, id: \.0) { Text($0.1).tag($0.0) }
            }
        } label: {
            HStack(spacing: 5) {
                Text(choices.first { $0.0 == chosen }?.1 ?? "")
                Image(systemName: "chevron.down").imageScale(.small)
            }
            .font(.subheadline)
        }
        .buttonStyle(.bordered).tint(on ? .accent : .faint)
    }
}

/// What comes after the cases read so far.
private struct ListFoot: View {
    let page: CitingPage

    var body: some View {
        VStack(spacing: 10) {
            if page.loading {
                ProgressView()
                if page.rows.isEmpty { Faint(text: "Looking for the cases citing this one…") }
            } else if !page.failure.isEmpty {
                Text(page.failure).multilineTextAlignment(.center)
                Actions(page: page)
            } else if !page.none.isEmpty {
                Faint(text: page.none)
            } else if page.more {
                Button("More citing cases", action: page.next).buttonStyle(.bordered)
            }
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 20)
    }
}

private struct Actions: View {
    let page: CitingPage
    var body: some View {
        ForEach(page.actions, id: \.self) { action in
            Button(action.first ?? "") { page.act(action.last ?? "") }
        }
    }
}

private struct CitingRow: View {
    @Environment(AppState.self) private var app
    let citing: CitingCase

    var body: some View {
        Button { if let target = citing.target { app.open(target) } } label: {
            VStack(alignment: .leading, spacing: 3) {
                Text(citing.name).font(.caseName).foregroundStyle(.ink)
                if !citing.place.isEmpty { Text(citing.place).font(.subheadline).foregroundStyle(.faint) }
                if !citing.warning.isEmpty {
                    Text("⚠︎ \(citing.warning)").font(.subheadline.weight(.medium))
                        .foregroundStyle(Theme.kind("dissent"))
                }
                if citing.depth > 0 || !citing.note.isEmpty {
                    HStack(spacing: 6) {
                        // What the bars mean is in the note.
                        if citing.depth > 0 {
                            Text(String(repeating: "▮", count: citing.depth)
                                 + String(repeating: "▯", count: 3 - citing.depth))
                                .font(.footnote).foregroundStyle(.accent).accessibilityHidden(true)
                        }
                        Faint(text: citing.note)
                    }
                }
                if !citing.passage.characters.isEmpty {
                    Text(citing.passage).font(.footnote).foregroundStyle(.ink).padding(.top, 2)
                }
            }
            .multilineTextAlignment(.leading)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.vertical, 12)
            .contentShape(.rect)
        }
        .buttonStyle(.plain)
        // Not .disabled(), which would fade what it says.
        .allowsHitTesting(citing.target != nil)
        Color(Theme.rule).frame(height: 0.5)
    }
}

private struct Faint: View {
    let text: String
    var body: some View { Text(text).font(.footnote).foregroundStyle(.faint) }
}
