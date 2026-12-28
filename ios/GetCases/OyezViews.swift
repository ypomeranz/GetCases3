import SwiftUI

/// A Justice in a vote; *wrote* is the kind of opinion, "" for none.
struct Justice: Identifiable, Equatable {
    let name, last, wrote, portrait: String
    var id: String { name }

    init(_ said: Record) {
        (name, last) = (said.string("name"), said.string("last"))
        (wrote, portrait) = (said.string("wrote"), said.string("portrait"))
    }
}

/// How the Justices voted on one of the questions a case decided.
struct Vote: Equatable {
    let holding, split, type, winner: String
    let majority, dissent, other: [Justice]
    /// Who was on which side.
    var sides: [Set<String>] { [majority, dissent].map { Set($0.map(\.name)) } }

    init(_ said: Record) {
        (holding, split) = (said.string("holding"), said.string("split"))
        (type, winner) = (said.string("type"), said.string("winner"))
        majority = said.records("majority").map(Justice.init)
        dissent = said.records("dissent").map(Justice.init)
        other = said.records("other").map(Justice.init)
    }
}

/// What Oyez has of a case (mobile_oyez.py's record).
struct Oyez: Equatable {
    let name, detail, url: String
    let votes: [Vote]
    /// The vote, when the Justices divided alike on all there was to decide.
    let vote: Vote?
    let authors: [Record]
    /// The summary: each part's heading and its text.
    let summary: [[String]]
    let argued: Bool

    init(_ said: Record) {
        (name, url) = (said.string("name"), said.string("url"))
        detail = [said.string("citation"), said.string("court")].filter { !$0.isEmpty }.joined(separator: " · ")
        votes = said.records("votes").map(Vote.init)
        vote = Set(votes.map(\.sides)).count == 1 ? votes.first : nil
        authors = said.records("authors")
        summary = [("In brief", "about"), ("Facts", "facts"), ("Question", "question"), ("Conclusion", "conclusion")]
            .map { [$0.0, said.string($0.1)] }.filter { !$0[1].isEmpty }
        argued = !(said.fields["arguments"] as? [Any] ?? []).isEmpty
    }
}

/// The vote, "5–4", to be touched for who was on each side and what Oyez says
/// of the case.
struct VoteButton: View {
    let oyez: Oyez
    let open: () -> Void

    private var said: String {
        guard let vote = oyez.vote else {
            return oyez.votes.isEmpty ? "Case summary" : "The votes on \(oyez.votes.count) issues"
        }
        let sides = [("Majority", vote.majority), ("Dissent", vote.dissent)].filter { !$0.1.isEmpty }
            .map { "\($0.0): \($0.1.map(\.last).joined(separator: ", "))" }
        return "Vote \(vote.split). " + sides.joined(separator: ". ")
    }

    var body: some View {
        Button(action: open) {
            HStack(spacing: 4) {
                Text(oyez.vote?.split ?? (oyez.votes.isEmpty ? "Case summary" : "Votes on \(oyez.votes.count) issues"))
                    .font(.subheadline.weight(.medium)).foregroundStyle(.ink)
                Image(systemName: "chevron.right").font(.caption.weight(.semibold)).foregroundStyle(.faint)
            }
            .padding(.leading, 14).padding(.trailing, 10).frame(minHeight: 32)
            .background(.raised, in: .capsule)
            .contentShape(.rect.inset(by: -6))
        }
        .buttonStyle(.plain)
        .accessibilityLabel(said)
    }
}

/// Who voted how, and Oyez's summary of the case.
struct OyezSheet: View {
    @Environment(AppState.self) private var app
    @Environment(\.dismiss) private var dismiss
    let oyez: Oyez

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                Text(oyez.name).font(.custom("Charter-Bold", size: 20, relativeTo: .title3))
                if !oyez.detail.isEmpty { Faint(text: oyez.detail) }
                if !oyez.votes.isEmpty { Votes(votes: oyez.votes) }
                else if !oyez.authors.isEmpty { Authors(authors: oyez.authors) }
                ForEach(oyez.summary, id: \.self) { part in
                    Heading(text: part[0])
                    Text(part[1]).font(.prose).lineSpacing(4).textSelection(.enabled)
                }
                Button(oyez.argued ? "Hear the oral argument on Oyez" : "See the case on Oyez") { app.browse(oyez.url) }
                    .padding(.vertical, 18)
                Faint(text: "Votes, pictures and summary from Oyez (oyez.org)")
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 20).padding(.bottom, 20)
        }
        // Nothing passes under the handle it is pulled by.
        .padding(.top, 28)
        .foregroundStyle(.ink)
        .background(.paper)
        .presentationDetents([.medium, .large])
        .presentationDragIndicator(.visible)
        .tint(.accent)
    }
}

private struct Faint: View {
    let text: String
    var body: some View { Text(text).font(.footnote).foregroundStyle(.faint) }
}

private struct Heading: View {
    let text: String
    var color = Color(Theme.faint)
    var body: some View {
        Text(text).font(.subheadline.weight(.semibold)).foregroundStyle(color)
            .padding(.top, 20).padding(.bottom, 6).accessibilityAddTraits(.isHeader)
    }
}

/// The votes of a case, one at a time where it decided several questions.
private struct Votes: View {
    let votes: [Vote]
    @State private var at = 0

    var body: some View {
        let vote = votes[at]
        if votes.count > 1 {
            Heading(text: "The Court voted on \(votes.count) issues")
            ScrollView(.horizontal, showsIndicators: false) {
                HStack {
                    ForEach(votes.indices, id: \.self) { i in
                        Button("\(i + 1):  \(votes[i].split)") { at = i }
                            .buttonStyle(.bordered).tint(i == at ? .accent : .faint)
                            .accessibilityAddTraits(i == at ? .isSelected : [])
                    }
                }
            }
            if !vote.holding.isEmpty { Text(vote.holding).font(.prose).padding(.top, 8) }
        }
        HStack(spacing: 12) {
            Text(vote.split).font(.serif(30))
            Faint(text: result(vote))
        }
        .padding(.top, 12)
        Side(heading: "Majority", kind: "majority", justices: vote.majority)
        Side(heading: "Dissent", kind: "dissent", justices: vote.dissent)
        Side(heading: "Did not participate", kind: "", justices: vote.other)
    }

    private func result(_ vote: Vote) -> String {
        let said = [vote.type, vote.winner.isEmpty ? "" : "in favor of \(vote.winner)"]
            .filter { !$0.isEmpty }.joined(separator: ", ")
        return said.prefix(1).uppercased() + said.dropFirst()
    }
}

private struct Side: View {
    let heading: String
    let kind: String
    let justices: [Justice]
    @Environment(\.dynamicTypeSize) private var type

    var body: some View {
        if !justices.isEmpty {
            // Fewer to a row where the phone's type is set large, for their names.
            let across = type >= .xxLarge ? 4 : 5
            Heading(text: "\(heading) · \(justices.count)", color: Theme.kind(kind))
            LazyVGrid(columns: Array(repeating: GridItem(.flexible(), spacing: 4, alignment: .top), count: across),
                      spacing: 10) {
                ForEach(justices) { justice in
                    VStack(spacing: 2) {
                        Portrait(justice: justice, ring: Theme.kind(kind))
                        Text(justice.last).font(.caption.weight(.medium)).padding(.top, 2)
                        if !justice.wrote.isEmpty {
                            // "Majority" under a Justice in the majority would say nothing.
                            Text(justice.wrote == "majority" ? "opinion" : justice.wrote)
                                .font(.caption2).foregroundStyle(Theme.kind(justice.wrote))
                        }
                    }
                    .lineLimit(1).minimumScaleFactor(0.8)
                    .accessibilityElement(children: .combine)
                }
            }
        }
    }
}

/// A Justice's picture, or the first letter of the name until there is one.
private struct Portrait: View {
    let justice: Justice
    let ring: Color
    @State private var picture: UIImage?
    @MainActor private static var kept: [String: UIImage] = [:]

    var body: some View {
        ZStack {
            ring.opacity(0.14)
            if let picture { Image(uiImage: picture).resizable().scaledToFill() }
            else { Text(justice.last.prefix(1)).font(.serif(22)).foregroundStyle(ring) }
        }
        .frame(width: 56, height: 56)
        .clipShape(.circle)
        .overlay(Circle().strokeBorder(ring, lineWidth: 2))
        .accessibilityHidden(true)
        .task(id: justice.portrait) {
            picture = Self.kept[justice.portrait]
            if picture != nil || justice.portrait.isEmpty { return }
            guard let path = await Engine.shared.portrait(justice.portrait),
                  let read = UIImage(contentsOfFile: path) else { return }
            Self.kept[justice.portrait] = read
            picture = read
        }
    }
}

/// Who wrote, where Oyez has not recorded who joined them.
private struct Authors: View {
    let authors: [Record]

    var body: some View {
        ForEach([["majority", "Opinion of the Court"], ["concurrence", "Concurring"], ["dissent", "Dissenting"]],
                id: \.self) { kind in
            let names = authors.filter { $0.string("kind") == kind[0] }.map { $0.string("last") }
            if !names.isEmpty {
                Heading(text: kind[1], color: Theme.kind(kind[0]))
                Text(names.joined(separator: ", "))
            }
        }
        Faint(text: "Oyez has not recorded how each Justice voted.").padding(.top, 8)
    }
}
