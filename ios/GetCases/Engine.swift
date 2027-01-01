import Foundation

/// An object of mobile_app.py's: kept whole, to be handed back to it.
struct Record: Equatable {
    var fields: [String: Any] = [:]

    init(_ fields: [String: Any] = [:]) { self.fields = fields }
    init?(json: String) {
        guard let read = try? JSONSerialization.jsonObject(with: Data(json.utf8)) as? [String: Any]
        else { return nil }
        fields = read
    }

    /// "" for one that is not there, or null.
    func string(_ name: String) -> String {
        switch fields[name] {
        case let text as String: text
        case let number as NSNumber: number.stringValue
        default: ""
        }
    }
    func int(_ name: String) -> Int { (fields[name] as? NSNumber)?.intValue ?? 0 }
    func bool(_ name: String) -> Bool { (fields[name] as? NSNumber)?.boolValue ?? false }
    func has(_ name: String) -> Bool { fields[name] != nil }
    func record(_ name: String) -> Record { Record(fields[name] as? [String: Any] ?? [:]) }
    func records(_ name: String) -> [Record] { Self.list(fields[name]) }
    var json: String { toJSON(fields) }

    static func list(_ value: Any?) -> [Record] {
        (value as? [[String: Any]] ?? []).map { Record($0) }
    }
    static func list(json: String) -> [Record] {
        list(try? JSONSerialization.jsonObject(with: Data(json.utf8)))
    }
    static func == (a: Record, b: Record) -> Bool {
        (a.fields as NSDictionary).isEqual(to: b.fields)
    }
}

func toJSON(_ value: Any) -> String {
    guard let data = try? JSONSerialization.data(withJSONObject: value, options: [.fragmentsAllowed])
    else { return "null" }
    return String(decoding: data, as: UTF8.self)
}

/// What a load says it is doing.
typealias Telling = @MainActor (_ what: String, _ said: [Any]) -> Void

struct EngineError: LocalizedError {
    let errorDescription: String?
}

/// The desktop app's own code, through the Android app's mobile_app.py.
final class Engine: NSObject, PythonHost {
    static let shared = Engine()
    /// Google Scholar's pages (ScholarWeb.swift), for Python to wait on.
    var scholar: ((_ url: String, _ solve: Bool) -> String)?

    private let lock = NSLock()
    private var telling: [Int: Telling] = [:]
    private var lastToken = 0
    /// Python, started; everything asked of it waits for this.
    private var started: Task<Void, Error>?
    /// Suggestions are asked for one at a time, behind each other.
    @MainActor private var typing: Task<Any?, Never>?

    /// Starts Python, from the folders the build puts in the app.
    func start() {
        let bundle = Bundle.main.resourceURL!
        start(library: bundle.appending(path: "python"),
              paths: ["app", "app_packages"].map { bundle.appending(path: $0) },
              home: URL.applicationSupportDirectory.appending(path: "python"))
    }

    func start(library: URL, paths: [URL], home: URL) {
        started = Task {
            try await Self.onThread {
                var home = home
                try FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
                // All of it can be fetched again, but for the CourtListener
                // token, which is not to leave this phone.
                var kept = URLResourceValues()
                kept.isExcludedFromBackup = true
                try? home.setResourceValues(kept)
                if let wrong = PythonBridge.start(withLibrary: library.path, paths: paths.map(\.path),
                                                  home: home.path, host: self) {
                    throw EngineError(errorDescription: wrong)
                }
                _ = try self.call("start", [], 0)
            }
        }
    }

    // -- Calling Python ----------------------------------------------------

    /// On a thread of its own: Python waits there for as long as it must, and
    /// reads pages nested deeper than a queue's threads have room for.
    private static func onThread<T>(_ act: @escaping () throws -> T) async throws -> T {
        try await withCheckedThrowingContinuation { waiting in
            let thread = Thread { autoreleasepool { waiting.resume(with: Result(catching: act)) } }
            thread.stackSize = 16 << 20
            thread.qualityOfService = .userInitiated
            thread.start()
        }
    }

    private func call(_ name: String, _ arguments: [Any], _ token: Int) throws -> Any? {
        let answer = Record(json: PythonBridge.call(name, arguments: toJSON(arguments), token: token))
        guard let answer, !answer.has("error") else {
            throw EngineError(errorDescription: answer?.string("error") ?? "No answer")
        }
        return answer.fields["value"]
    }

    private func ask(_ name: String, _ arguments: [Any] = [], telling told: Telling? = nil) async throws -> Any? {
        try await started?.value
        let token = told.map(listen) ?? 0
        defer { if token != 0 { lock.withLock { telling[token] = nil } } }
        return try await Self.onThread { try self.call(name, arguments, token) }
    }

    private func listen(_ told: @escaping Telling) -> Int {
        lock.withLock {
            lastToken += 1
            telling[lastToken] = told
            return lastToken
        }
    }

    func tell(_ token: Int, what: String, json: String) {
        guard let told = lock.withLock({ telling[token] }) else { return }
        let said = (try? JSONSerialization.jsonObject(with: Data(json.utf8))) as? [Any] ?? []
        DispatchQueue.main.async { told(what, said) }
    }

    func fetch(_ url: String, solve: Bool) -> String {
        scholar?(url, solve) ?? #"{"state": "blocked", "html": ""}"#
    }

    /// What *name* answers, or an "error" to show in its place.
    private func answer(_ name: String, _ arguments: [Any] = [], telling told: Telling? = nil) async -> Record {
        do {
            return Record(json: try await ask(name, arguments, telling: told) as? String ?? "") ?? Record()
        } catch {
            return Record(["error": "Something went wrong: \(error.localizedDescription)"])
        }
    }

    /// *name*, once what was asked before it has answered.
    @MainActor private func typed(_ name: String, _ text: String) async -> String {
        let before = typing
        let mine = Task { () -> Any? in
            _ = await before?.value
            return try? await self.ask(name, [text])
        }
        typing = mine
        return await mine.value as? String ?? ""
    }

    // -- What is asked of it -------------------------------------------------

    func warm(_ recent: [Record]) async throws { _ = try await ask("warm", [toJSON(recent.map(\.fields))]) }
    func suggest(_ text: String) async -> [Record] { Record.list(json: await typed("suggest", text)) }
    /// What *text* opens when it is a citation, else nil.
    func resolve(_ text: String) async -> Record? { Record(json: await typed("resolve", text)) }
    func search(_ query: String, telling: @escaping Telling) async throws {
        _ = try await ask("search", [query], telling: telling)
    }

    func follow(_ kind: String, _ value: String, _ words: String) async -> Record {
        await answer("follow", [kind, value, words])
    }
    func lookUp(_ kind: String, _ value: String) async -> Record { await answer("look_up", [kind, value]) }
    func caseText(_ ref: Record, again: Bool, telling: @escaping Telling) async -> Record {
        await answer("case_text", [ref.json, again], telling: telling)
    }
    /// The links of a long opinion, found after it is shown.
    func caseLinks(_ links: String) async -> Record { await answer("case_links", [links]) }
    func caseScan(_ ref: Record, telling: @escaping Telling) async -> Record {
        await answer("case_scan", [ref.json], telling: telling)
    }
    func pdf(_ url: String, telling: @escaping Telling) async -> Record {
        await answer("pdf", [url], telling: telling)
    }
    /// The citation of what *cited* describes, with the *passage* it is of, to
    /// be copied: "plain", "html" and "rtf".
    func copied(_ cited: Record, _ passage: Record?) async -> Record {
        await answer("copied", [cited.json, passage?.json ?? ""])
    }
    /// Writes what a reader shows as a Word document; says whether it could.
    func wordDocument(_ html: String, _ title: String, to file: URL) async -> Bool {
        (try? await ask("word_document", [html, title, file.path])) != nil
    }
    /// The path of the scan from *url* that ``keepScan`` was given, or "".
    func keptScan(_ url: String) async -> String { (try? await ask("kept_scan", [url])) as? String ?? "" }
    func keepScan(_ url: String, _ path: String) async -> String {
        (try? await ask("keep_scan", [url, path])) as? String ?? ""
    }
    /// What Oyez has of a Supreme Court case, or nil.
    func oyez(_ ref: Record, again: Bool) async -> Record? {
        let got = await answer("case_oyez", [ref.json, again])
        return got.has("url") ? got : nil
    }
    /// The pages there are on a Supreme Court case's docket: each a "label" and a "url".
    func docket(_ ref: Record, again: Bool) async -> [Record] {
        await answer("case_docket", [ref.json, again]).records("links")
    }
    /// A page of the cases citing a case, as *asked* for.
    func citingCases(_ ref: Record, _ asked: Record) async -> Record {
        await answer("citing_cases", [ref.json, asked.json])
    }
    /// What those cases say became of it, told as each source answers.
    func citingWarnings(_ ref: Record, again: Bool, told: @escaping @MainActor (Record) -> Void) async {
        _ = await answer("citing_warnings", [ref.json, again]) { what, said in
            if what == "rows", let said = Record(json: said.first as? String ?? "") { told(said) }
        }
    }
    /// The file of a Justice's picture, or nil.
    func portrait(_ url: String) async -> String? {
        let path = try? await ask("portrait", [url]) as? String
        return path?.isEmpty == false ? path : nil
    }
    func statute(_ kind: String, _ spec: String) async -> Record { await answer("statute", [kind, spec]) }
    /// The sections before and after, "" where there is none.
    func neighbors(_ kind: String, _ spec: String) async -> [String] {
        let said = (try? await ask("neighbors", [kind, spec])) as? String ?? ""
        let pair = (try? JSONSerialization.jsonObject(with: Data(said.utf8))) as? [String] ?? []
        return pair.count == 2 ? pair : ["", ""]
    }
    func unit(_ address: String, here: String) async -> Record { await answer("unit", [address, here]) }

    /// The latest opinions as they were when last asked for, or nil.
    func keptOpinions() async -> Record? {
        Record(json: (try? await ask("recent_opinions", [true])) as? String ?? "")
    }
    func recentOpinions() async -> Record { await answer("recent_opinions") }
    func termOpinions(_ term: Int) async -> Record { await answer("term_opinions", [term]) }
    func currentTerm() async -> Int { ((try? await ask("current_term")) as? NSNumber)?.intValue ?? 26 }

    func hasToken() async -> Bool { ((try? await ask("has_token")) as? NSNumber)?.boolValue ?? false }
    /// "" once *token* is kept, else what is wrong with it.
    func setToken(_ token: String) async -> String {
        do { return try await ask("set_token", [token]) as? String ?? "" }
        catch { return error.localizedDescription }
    }
    func citesByStateNumbers() async -> Bool {
        ((try? await ask("cites_by_state_numbers")) as? NSNumber)?.boolValue ?? false
    }
    func citeByStateNumbers(_ on: Bool) async { _ = try? await ask("cite_by_state_numbers", [on]) }
    func networkChanged() async { _ = try? await ask("network_changed") }
    func clearKept() async { _ = try? await ask("clear_kept") }

    /// For ScholarWeb, on Python's own thread: what a page is.
    func pageState(requested: String, url: String, html: String) -> String {
        (try? call("page_state", [requested, url, html], 0)) as? String ?? "wait"
    }
}
