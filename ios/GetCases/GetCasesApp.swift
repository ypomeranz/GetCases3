import SwiftUI
import WebKit

@main
struct GetCasesApp: App {
    @State private var app: AppState
    @State private var scholar: ScholarWeb
    @Environment(\.scenePhase) private var phase

    init() {
        Theme.setTitles()
        let scholar = ScholarWeb()
        Engine.shared.scholar = scholar.fetch
        Engine.shared.start()
        let app = AppState(library: Library(), choices: Choices())
        app.start()
        _app = State(initialValue: app)
        _scholar = State(initialValue: scholar)
    }

    var body: some Scene {
        WindowGroup {
            Main()
                .environment(app)
                .environment(scholar)
                .onOpenURL(perform: app.open)
        }
        .onChange(of: phase) { if phase != .active { app.library.saveMoves() } }
    }
}

struct Main: View {
    @Environment(AppState.self) private var app
    @Environment(ScholarWeb.self) private var scholar

    var body: some View {
        @Bindable var app = app
        TabView(selection: $app.tab) {
            ForEach(Tab.allCases) { tab in
                NavigationStack(path: app.pages(in: tab)) {
                    TabScreen(tab: tab)
                        .navigationDestination(for: Page.self) { PageScreen(page: $0).id(ObjectIdentifier($0)) }
                }
                .tabItem { Label(tab.rawValue, systemImage: tab.symbol) }
                .tag(tab)
            }
        }
        .tint(.accent)
        .foregroundStyle(.ink)
        .overlay(alignment: .bottom) { NoticeView() }
        .sheet(isPresented: $app.showSettings) { SettingsScreen() }
        .sheet(isPresented: Binding { scholar.asking } set: { if !$0 { scholar.close() } }) {
            PersonAsked(web: scholar.web, name: "Google Scholar", why: "Google wants to know that a person is asking. "
                + "Answer it to get the case from Google Scholar, or close this to go without.", close: scholar.close)
        }
        .sheet(isPresented: Binding { app.commonLii.asking } set: { if !$0 { app.commonLii.close() } }) {
            PersonAsked(web: app.commonLii.web, name: "CommonLII", why: "The English Reports are on CommonLII, which wants "
                + "to know that a person is asking. Answer it and the case opens here.", close: app.commonLii.close)
        }
        .sheet(isPresented: Binding { app.choosing != nil } set: { if !$0 { app.choosing = nil } }) {
            if let asked = app.choosing { Choosing(asked: asked) }
        }
        .sheet(item: $app.outgoing) { ShareSheet(file: $0.file).presentationDetents([.medium, .large]) }
        .preferredColorScheme(["light": .light, "dark": .dark][app.choices.theme])
        .alert("GetCases could not start", isPresented: .constant(!app.broken.isEmpty)) {} message: {
            Text(app.broken)
        }
    }
}

extension Tab {
    var symbol: String {
        switch self {
        case .search: "magnifyingglass"
        case .court: "building.columns"
        case .bookmarks: "bookmark"
        case .history: "clock.arrow.circlepath"
        }
    }
}

private struct TabScreen: View {
    let tab: Tab

    var body: some View {
        switch tab {
        case .search: SearchScreen()
        case .court: CourtScreen()
        case .bookmarks: BookmarksScreen()
        case .history: HistoryScreen()
        }
    }
}

private struct PageScreen: View {
    let page: Page

    var body: some View {
        switch page {
        case let page as CasePage: CaseScreen(page: page)
        case let page as StatutePage: StatuteScreen(page: page)
        case let page as UnitPage: UnitScreen(page: page)
        case let page as PdfPage: PdfScreen(page: page)
        case let page as CitingPage: CitingScreen(page: page)
        default: Loading().navigationTitle(page.title).navigationBarTitleDisplayMode(.inline)
        }
    }
}

/// What has just been done, over the foot of the screen.
private struct NoticeView: View {
    @Environment(AppState.self) private var app

    var body: some View {
        ZStack {
            if let notice = app.notice {
                HStack(spacing: 16) {
                    Text(notice.text).foregroundStyle(Color(Theme.paper))
                    if !notice.action.isEmpty {
                        Button(notice.action) { notice.act(); app.notice = nil }.bold()
                            .tint(Color(red: 0.62, green: 0.76, blue: 0.96))
                    }
                }
                .font(.subheadline)
                .padding(.horizontal, 18).padding(.vertical, 12)
                .background(Color(Theme.ink), in: .capsule)
                .padding(.bottom, 64)
                .transition(.opacity)
                .onAppear { UIAccessibility.post(notification: .announcement, argument: notice.text) }
                .id(notice.id)
            }
        }
        .animation(.easeOut(duration: 0.2), value: app.notice?.id)
    }
}

/// A site's page, when it wants to know that a person is asking.
private struct PersonAsked: View {
    let web: WKWebView
    let name: String
    let why: String
    let close: () -> Void

    var body: some View {
        NavigationStack {
            VStack(alignment: .leading, spacing: 0) {
                Text(why).font(.footnote).foregroundStyle(.faint).padding()
                Holder(view: web)
            }
            .navigationTitle(name)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Close", action: close) } }
        }
        .interactiveDismissDisabled()
    }
}

/// Which of several cases a citation is to.
private struct Choosing: View {
    @Environment(AppState.self) private var app
    let asked: Record

    var body: some View {
        NavigationStack {
            List(asked.records("choices").indices, id: \.self) { i in
                let choice = asked.records("choices")[i]
                Button { app.choosing = nil; app.open(choice.record("target")) } label: {
                    Text(choice.string("label")).font(.caseName).foregroundStyle(.accent)
                }
                .listRowBackground(Color(Theme.paper))
            }
            .listStyle(.plain)
            .background(.paper)
            .navigationTitle(asked.string("title"))
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { app.choosing = nil } } }
        }
        .presentationDetents([.medium, .large])
        .tint(.accent)
    }
}

/// A view that outlives the screen it is shown on.
struct Holder: UIViewRepresentable {
    let view: UIView?

    func makeUIView(context: Context) -> UIView { UIView() }
    func updateUIView(_ holder: UIView, context: Context) {
        if let view, view.superview !== holder {
            holder.subviews.forEach { $0.removeFromSuperview() }
            view.frame = holder.bounds
            view.autoresizingMask = [.flexibleWidth, .flexibleHeight]
            holder.addSubview(view)
        }
    }
}

// ---------------------------------------------------------------------------
// Pieces the screens share
// ---------------------------------------------------------------------------

struct Loading: View {
    var step = ""
    var progress: Double?

    var body: some View {
        VStack(spacing: 20) {
            if let progress { ProgressView(value: progress).frame(maxWidth: 240) }
            else { ProgressView().controlSize(.large) }
            if !step.isEmpty { Text(step).foregroundStyle(.faint).multilineTextAlignment(.center) }
        }
        .padding(40)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.paper)
    }
}

/// What is said where there is nothing to show, and what can be done.
struct Trouble: View {
    let text: String
    var other = ""
    var onOther: () -> Void = {}
    let again: () -> Void

    var body: some View {
        VStack(spacing: 14) {
            Text(text).multilineTextAlignment(.center).padding(.bottom, 6)
            if !other.isEmpty { Button(other, action: onOther).buttonStyle(.borderedProminent).foregroundStyle(.paper) }
            Button("Try again", action: again).buttonStyle(.bordered)
        }
        .padding(36)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .background(.paper)
    }
}
