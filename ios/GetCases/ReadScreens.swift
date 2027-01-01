import SwiftUI

/// What every reader's screen has: what is read and its citation over it, and
/// a menu of what can be done with it.
private struct ReadFrame<Actions: View>: ViewModifier {
    @Environment(AppState.self) private var app
    let page: ReadPage
    @ViewBuilder let actions: Actions

    func body(content: Content) -> some View {
        content
            .frame(maxWidth: .infinity, maxHeight: .infinity)
            .background(.paper)
            .navigationTitle(page.title)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar(.hidden, for: .tabBar)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    VStack(spacing: 0) {
                        Text(page.title).font(.custom("Charter-Bold", size: 16, relativeTo: .headline))
                        if !page.detail.isEmpty { Text(page.detail).font(.caption).foregroundStyle(.faint) }
                    }
                    .lineLimit(1)
                    .accessibilityElement(children: .combine)
                    .accessibilityAddTraits(.isHeader)
                }
                ToolbarItemGroup(placement: .topBarTrailing) {
                    if !page.key.isEmpty {
                        let on = app.library.isBookmarked(page.key)
                        Button(on ? "Remove the bookmark" : "Bookmark",
                               systemImage: on ? "bookmark.fill" : "bookmark") { app.toggleBookmark(page) }
                    }
                    Menu("More", systemImage: "ellipsis.circle") {
                        actions
                        if !page.url.isEmpty {
                            Button("Open in browser", systemImage: "safari") { app.browse(page.url) }
                        }
                    }
                }
            }
            .onAppear(perform: page.appeared)
    }
}

private extension View {
    func reading(_ page: ReadPage, @ViewBuilder actions: () -> some View) -> some View {
        modifier(ReadFrame(page: page, actions: actions))
    }
}

private struct FindButton: View {
    let page: ReadPage
    let label: String
    var body: some View {
        if !page.loading, page.error.isEmpty { Button(label, systemImage: "text.magnifyingglass", action: page.find) }
    }
}

private struct CitationButtons: View {
    let page: ReadPage
    var body: some View {
        Button("Copy citation", systemImage: "quote.opening", action: page.copyCitation)
        ShareLink("Share citation", item: page.sharedText)
    }
}

private struct ShareScan: View {
    let scan: SharedScan?
    var body: some View {
        if let scan {
            ShareLink(item: scan, preview: SharePreview(scan.title)) { Label("Save or share PDF", systemImage: "doc") }
        }
    }
}

private struct SendText: View {
    @Environment(AppState.self) private var app
    let text: TextToSend?
    var body: some View {
        if let text {
            Menu("Save or share text", systemImage: "doc") {
                ForEach(TextFormat.allCases) { format in
                    Button("As a \(format.rawValue)", systemImage: format.symbol) { app.send(text, as: format) }
                }
            }
        }
    }
}

/// The page's reader, which outlives this: it is kept as long as the page
/// is, to be come back to as it was.
private struct ReaderView: UIViewRepresentable {
    let page: ReadPage
    /// Another when the reader may be.
    let showing: String

    func makeUIView(context: Context) -> UIView { UIView() }
    func updateUIView(_ holder: UIView, context: Context) {
        guard let reader = page.reader(), reader.superview !== holder else { return }
        holder.subviews.forEach { $0.removeFromSuperview() }
        reader.frame = holder.bounds
        reader.autoresizingMask = [.flexibleWidth, .flexibleHeight]
        holder.addSubview(reader)
    }
}

/// What is read, or why it is not there yet.
private struct Reading: View {
    let page: ReadPage
    var showing = ""
    var other = ""
    var onOther: () -> Void = {}

    var body: some View {
        if !page.error.isEmpty {
            Trouble(text: page.error, other: other, onOther: onOther, again: page.again)
        } else if page.loading {
            Loading(step: page.step, progress: page.progress)
        } else {
            ReaderView(page: page, showing: "\(showing) \(page.shown)").ignoresSafeArea(edges: .bottom)
        }
    }
}

private struct Rule: View {
    var body: some View { Color(Theme.rule).frame(height: 0.5) }
}

// ---------------------------------------------------------------------------

struct CaseScreen: View {
    @Environment(AppState.self) private var app
    @Bindable var page: CasePage
    @State private var showOyez = false
    @Environment(\.verticalSizeClass) private var height
    /// On its side, a phone has room for one row over the text.
    private var low: Bool { height == .compact }

    private var source: some View {
        Source(name: page.source, url: page.url)
    }
    /// The way to the cases citing it and, in a Supreme Court case, how the
    /// Justices voted.
    @ViewBuilder private var buttons: some View {
        if !page.key.isEmpty { CitingButton { app.openCiting(page) } }
        if let oyez = page.oyez { VoteButton(oyez: oyez) { showOyez = true } }
    }

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Picker("Read it as", selection: Binding { page.mode } set: { page.show($0) }) {
                    Text("Text").tag("text")
                    Text("PDF").tag("scan")
                }
                .pickerStyle(.segmented).fixedSize()
                if low { source.padding(.leading, 8) }
                Spacer(minLength: 12)
                if low { HStack(spacing: 8) { buttons }.padding(.trailing, 8) }
                if page.onScan { PageNumber(at: page.scanPage.at, of: page.scanPage.of) }
                else if page.parts.count > 1 { PartsMenu(page: page) }
            }
            .frame(minHeight: 36)
            .padding(.horizontal, 16).padding(.vertical, low ? 4 : 0).padding(.top, low ? 0 : 6)
            if !low {
                HStack {
                    source
                    Spacer(minLength: 8)
                    buttons
                }
                // Room for the buttons before they come, so that the text does not move then.
                .frame(minHeight: 44)
                .padding(.horizontal, 16)
            }
            Rule()
            Reading(page: page, showing: page.mode, other: page.onScan ? "Read its text" : "See the PDF") {
                page.show(page.onScan ? "text" : "scan")
            }
        }
        .reading(page) {
            FindButton(page: page, label: page.onScan ? "Find in PDF" : "Find in text")
            CitationButtons(page: page)
            ShareScan(scan: page.sharedScan)
            if page.error.isEmpty { SendText(text: page.toSend) }
            ForEach(page.docket, id: \.json) { found in
                Button(found.string("label"), systemImage: "building.columns") { app.browse(found.string("url")) }
            }
            if !page.loading { Button("Get it again", systemImage: "arrow.clockwise", action: page.again) }
        }
        .sheet(isPresented: $showOyez) { if let oyez = page.oyez { OyezSheet(oyez: oyez) } }
    }
}

/// Where what is read is from: held, it offers its address there.
private struct Source: View {
    @Environment(AppState.self) private var app
    let name: String
    let url: String

    var body: some View {
        let text = Text(name).font(.caption).foregroundStyle(.faint).lineLimit(1)
        if url.isEmpty {
            text
        } else {
            text.padding(.vertical, 8)
                .contentShape(.rect)
                .contextMenu {
                    Button("Copy original link", systemImage: "link") { app.copy(url) }
                    Button("Open in browser", systemImage: "safari") { app.browse(url) }
                }
        }
    }
}

private struct PageNumber: View {
    let at: Int, of: Int
    var body: some View {
        if of > 0 { Text("Page \(at + 1) of \(of)").font(.subheadline).monospacedDigit().foregroundStyle(.faint) }
    }
}

/// The writings of the opinion, to go to; it names the one being read.
private struct PartsMenu: View {
    let page: CasePage

    var body: some View {
        if let reading = page.part {
            Menu {
                ForEach(page.parts) { part in
                    Button { page.go(to: part) } label: {
                        Text(part.name)
                        if !part.writer.isEmpty { Text(part.role) }
                        Image(uiImage: dot(part.kind, chosen: part == reading))
                    }
                }
            } label: {
                HStack(spacing: 7) {
                    Circle().frame(width: 9, height: 9)
                    Text(reading.name).lineLimit(1)
                    Image(systemName: "chevron.down").imageScale(.small)
                }
                .font(.subheadline.weight(.semibold))
                .foregroundStyle(Theme.kind(reading.kind))
                .frame(minHeight: 36)
                .contentShape(.rect)
            }
            .accessibilityLabel("Reading \(reading.writer), \(reading.role). \(page.parts.count) opinions")
        }
    }

    /// A menu draws its own symbols in one color, but not a picture's.
    private func dot(_ kind: String, chosen: Bool) -> UIImage {
        UIImage(systemName: chosen ? "checkmark.circle.fill" : "circle.fill")!
            .withTintColor(UIColor(Theme.kind(kind)), renderingMode: .alwaysOriginal)
    }
}

// ---------------------------------------------------------------------------

/// The units a section is in, each a way to its table of contents.
private struct Crumbs: View {
    @Environment(AppState.self) private var app
    let crumbs: [Crumb]
    let here: String

    var body: some View {
        if !crumbs.isEmpty {
            ScrollView(.horizontal, showsIndicators: false) {
                HStack(spacing: 8) {
                    ForEach(crumbs) { crumb in
                        if crumb != crumbs.first { Text("›").foregroundStyle(.faint) }
                        Button(crumb.label) {
                            app.open(Record(["type": "unit", "address": crumb.id, "here": here,
                                             "label": crumb.label]))
                        }
                        .foregroundStyle(.accent).frame(minHeight: 40)
                    }
                }
                .font(.subheadline).padding(.horizontal, 16)
            }
            Rule()
        }
    }
}

struct StatuteScreen: View {
    @Environment(AppState.self) private var app
    let page: StatutePage

    var body: some View {
        VStack(spacing: 0) {
            Crumbs(crumbs: page.crumbs, here: page.section)
            Reading(page: page, showing: page.spec, other: page.browse.isEmpty ? "" : "Open in browser") {
                app.browse(page.browse)
            }
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if page.around != ["", ""] {
                HStack {
                    turn("The section before", "chevron.left", page.around[0])
                    Text(page.note).font(.caption).foregroundStyle(.faint).multilineTextAlignment(.center)
                        .lineLimit(2).frame(maxWidth: .infinity)
                    turn("The next section", "chevron.right", page.around[1])
                }
                .padding(.horizontal, 8)
                .background { Color(Theme.paper).ignoresSafeArea() }
                .overlay(alignment: .top) { Rule() }
            }
        }
        .reading(page) {
            FindButton(page: page, label: "Find in text")
            CitationButtons(page: page)
            if page.error.isEmpty { SendText(text: page.toSend) }
        }
    }

    private func turn(_ label: String, _ symbol: String, _ spec: String) -> some View {
        Button { page.turn(to: spec) } label: {
            Label(label, systemImage: symbol).labelStyle(.iconOnly).frame(width: 48, height: 48)
        }
        .disabled(spec.isEmpty)
    }
}

struct UnitScreen: View {
    let page: UnitPage

    var body: some View {
        VStack(spacing: 0) {
            Crumbs(crumbs: page.crumbs, here: "")
            Reading(page: page)
        }
        .reading(page) { FindButton(page: page, label: "Find in contents") }
    }
}

struct PdfScreen: View {
    @Environment(AppState.self) private var app
    let page: PdfPage

    var body: some View {
        VStack(spacing: 0) {
            HStack {
                Source(name: page.source, url: page.url)
                Spacer(minLength: 12)
                PageNumber(at: page.at.page, of: page.at.of)
            }
            .padding(.horizontal, 16)
            if !page.note.isEmpty {
                Text(page.note).font(.caption)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, 16).padding(.bottom, 8)
            }
            Rule()
            Reading(page: page, other: "Open in browser") { app.browse(page.url) }
        }
        .reading(page) {
            FindButton(page: page, label: "Find in PDF")
            if page.isCase { CitationButtons(page: page) }
            ShareScan(scan: page.sharedScan)
        }
    }
}
