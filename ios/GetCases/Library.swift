import Foundation
import Observation

/// Something kept to be opened again: a case, a section or a PDF.
struct Kept: Identifiable, Equatable {
    var key: String
    var title: String
    var detail: String
    /// What opens it (see mobile_app.py's targets).
    var target: Record
    var at = Date.now
    /// Where the reader was: "text" or "scan", and the place in each.
    var mode = ""
    var textPlace = ""
    var scanPage = -1

    var id: String { key }

    init(key: String, title: String, detail: String, target: Record,
         mode: String = "", textPlace: String = "", scanPage: Int = -1) {
        (self.key, self.title, self.detail, self.target) = (key, title, detail, target)
        (self.mode, self.textPlace, self.scanPage) = (mode, textPlace, scanPage)
    }

    /// As the Android app writes it.
    init?(_ said: Record) {
        guard said.has("key"), said.has("target") else { return nil }
        self.init(key: said.string("key"), title: said.string("title"), detail: said.string("detail"),
                  target: said.record("target"), mode: said.string("mode"),
                  textPlace: said.string("textPlace"),
                  scanPage: said.has("scanPage") ? said.int("scanPage") : -1)
        at = Date(timeIntervalSince1970: Double(said.int("at")) / 1000)
    }
    var fields: [String: Any] {
        ["key": key, "title": title, "detail": detail, "target": target.fields,
         "at": Int(at.timeIntervalSince1970 * 1000), "mode": mode, "textPlace": textPlace,
         "scanPage": scanPage]
    }
}

/// The reader's bookmarks and history, each the latest first, kept in the
/// app's own files.  Changed on the main thread, written behind it.
@MainActor @Observable
final class Library {
    private(set) var bookmarks: [Kept] = []
    private(set) var history: [Kept] = []
    @ObservationIgnored private var moves = false
    private let folder: URL
    private let writer = DispatchQueue(label: "library")
    private static let mostHistory = 1000

    init(folder: URL = .applicationSupportDirectory.appending(path: "library")) {
        self.folder = folder
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        bookmarks = read("bookmarks")
        history = read("history")
    }

    func isBookmarked(_ key: String) -> Bool { bookmarks.contains { $0.key == key } }

    func toggleBookmark(_ entry: Kept) {
        if isBookmarked(entry.key) {
            bookmarks.removeAll { $0.key == entry.key }
        } else {
            var entry = entry
            entry.at = .now
            bookmarks.insert(entry, at: 0)
        }
        write("bookmarks", bookmarks)
    }

    func restoreBookmark(_ entry: Kept, at index: Int) {
        if isBookmarked(entry.key) { return }
        bookmarks.insert(entry, at: min(max(index, 0), bookmarks.count))
        write("bookmarks", bookmarks)
    }

    /// What was last read of *key*, to go back to its place.
    func lastRead(_ key: String) -> Kept? { history.first { $0.key == key } }

    func opened(_ entry: Kept) {
        let before = lastRead(entry.key)
        var now = entry
        now.at = .now
        if now.textPlace.isEmpty { now.textPlace = before?.textPlace ?? "" }
        if now.scanPage < 0 { now.scanPage = before?.scanPage ?? -1 }
        history = Array(([now] + history.filter { $0.key != entry.key }).prefix(Self.mostHistory))
        write("history", history)
    }

    /// The place in *key* has changed: kept at the next ``saveMoves()``.
    func moved(_ key: String, _ change: (inout Kept) -> Void) {
        guard let index = history.firstIndex(where: { $0.key == key }) else { return }
        var now = history[index]
        change(&now)
        if now == history[index] { return }
        history[index] = now
        moves = true
    }

    /// The app is left, or a page closed: where each was is written down.
    func saveMoves() {
        if moves { write("history", history) }
        moves = false
    }

    func forget(_ key: String) {
        history.removeAll { $0.key == key }
        write("history", history)
    }

    func clearHistory() {
        history = []
        write("history", history)
    }

    private func file(_ name: String) -> URL { folder.appending(path: "\(name).json") }

    private func read(_ name: String) -> [Kept] {
        guard let data = try? Data(contentsOf: file(name)) else { return [] }
        guard let said = try? JSONSerialization.jsonObject(with: data) as? [[String: Any]] else {
            // Set aside, not written over: it is the reader's.
            try? FileManager.default.moveItem(at: file(name), to: folder.appending(path: "\(name).unread.json"))
            return []
        }
        return said.compactMap { Kept(Record($0)) }
    }

    private func write(_ name: String, _ entries: [Kept]) {
        let file = file(name)
        writer.async {
            try? Data(toJSON(entries.map(\.fields)).utf8).write(to: file, options: .atomic)
        }
    }

    /// Waits for what is being written.
    func finishWriting() { writer.sync {} }
}

/// What the reader has set.
@MainActor @Observable
final class Choices {
    @ObservationIgnored private let kept: UserDefaults
    var textSize: Int { didSet { kept.set(textSize, forKey: "textSize") } }
    /// "", "light" or "dark": the phone's own when "".
    var theme: String { didSet { kept.set(theme, forKey: "theme") } }
    /// Whether a case opens as its scan rather than its text.
    var scanFirst: Bool { didSet { kept.set(scanFirst, forKey: "scanFirst") } }

    init(_ kept: UserDefaults = .standard) {
        self.kept = kept
        textSize = kept.object(forKey: "textSize") as? Int ?? 18
        theme = kept.string(forKey: "theme") ?? ""
        scanFirst = kept.bool(forKey: "scanFirst")
    }
}
