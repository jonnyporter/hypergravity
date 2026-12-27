import SwiftUI

struct ForkLink: Codable, Equatable, Identifiable, Sendable {
    let sessionID: String
    let messageID: String?
    let targetID: String?
    let title: String
    let parent: Bool
    let saved: Bool

    var id: String { sessionID }
    var symbol: String { parent ? "arrow.uturn.backward" : "arrow.triangle.branch" }

    enum CodingKeys: String, CodingKey {
        case sessionID = "session_id", messageID = "message_id", targetID = "target_id"
        case title, parent, saved
    }
}

struct BranchRequest: Encodable, Equatable, Sendable {
    let messageID: String
    let lastID: String?
    let files: Bool

    enum CodingKeys: String, CodingKey {
        case messageID = "message_id", lastID = "last_id", files
    }

    struct Result: Decodable, Sendable {
        let forkID: String

        enum CodingKeys: String, CodingKey { case forkID = "fork_id" }
    }
}

/// A response to an older read can arrive after going back. Keep only live
/// messages received since the new read started when the ending changed.
enum HistoryChange: Equatable {
    case stale, merge, replace

    static func decide(current: Int, incoming: Int?) -> Self {
        let version = incoming ?? 0
        if version < current { return .stale }
        return version > current ? .replace : .merge
    }
}

struct BranchMenu: View {
    @ObservedObject var socket: SessionSocket
    let messageID: String
    var allowed = true
    let open: (String, String?) -> Void

    var body: some View {
        if allowed, socket.forks != nil, let last = socket.messages.last?.id {
            Section {
                Button(Copy.Screen.forkAfter) { choose(nil) }
                Button(Copy.Screen.rewindBefore) { choose(last) }
                Button(Copy.Screen.rewindFiles) { choose(last, files: true) }
            }
            .disabled(socket.changingHistory)
        }
    }

    private func choose(_ last: String?, files: Bool = false) {
        let request = BranchRequest(messageID: messageID, lastID: last, files: files)
        Task {
            if let id = await socket.branch(request) { open(id, nil) }
        }
    }
}

struct ActivityBranches: View {
    let socket: SessionSocket
    let activity: TranscriptActivity
    let allowed: Bool
    let open: (String, String?) -> Void

    var body: some View {
        if allowed, socket.forks != nil {
            let ids = Set(activity.steps.flatMap(\.sourceMessageIDs))
            let rows = socket.messages.enumerated().filter { ids.contains($0.element.id) }
            ForEach(rows, id: \.element.id) { index, message in
                Menu(Copy.Screen.messageNumber(index + 1)) {
                    BranchMenu(socket: socket, messageID: message.id, open: open)
                }
            }
        }
    }
}

struct ForkLinks: View {
    let links: [ForkLink]?
    let open: (String, String?) -> Void

    static func positions(_ links: [ForkLink]?, in items: [TranscriptItem]) -> [String: [ForkLink]] {
        guard let links, !links.isEmpty else { return [:] }
        var places: [String: String] = [:]
        for item in items {
            switch item {
            case .message(let message): places[message.id] = item.id
            case .activity(let activity):
                for step in activity.steps {
                    for id in step.sourceMessageIDs where places[id] == nil { places[id] = item.id }
                }
            }
        }
        return Dictionary(grouping: links) { $0.messageID.flatMap { places[$0] } ?? "" }
    }

    var body: some View {
        if let links {
            ForEach(links) { link in
                Button { open(link.sessionID, link.targetID) } label: {
                    Label(link.title, systemImage: link.symbol)
                        .lineLimit(1)
                }
                .buttonStyle(.quiet(HG.accentText, .label))
            }
        }
    }
}
