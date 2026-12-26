import CoreSpotlight
import Foundation
import UniformTypeIdentifiers

/// Indexes the newest non-archived sessions in Spotlight and clears them on unpair.
enum SpotlightIndex {
    static let domainIdentifier = "net.oovra.hypergravity.sessions"
    static let maxItems = 200

    @MainActor private static var lastSignature: [String] = []
    @MainActor private static var revision: UInt64 = 0

    /// Returns up to `limit` non-archived sessions sorted newest first.
    static func topSessions(from sessions: [SessionSummary], limit: Int = maxItems) -> [SessionSummary] {
        guard limit > 0 else { return [] }
        return sessions
            .filter { !$0.isArchived }
            .sorted { lhs, rhs in
                let leftDate = TimestampFormatter.parse(lhs.updatedAt)
                let rightDate = TimestampFormatter.parse(rhs.updatedAt)
                switch (leftDate, rightDate) {
                case let (l?, r?) where l != r:
                    return l > r
                case (_?, nil):
                    return true
                case (nil, _?):
                    return false
                default:
                    if lhs.updatedAt != rhs.updatedAt {
                        return lhs.updatedAt > rhs.updatedAt
                    }
                    return lhs.id < rhs.id
                }
            }
            .prefix(limit)
            .map { $0 }
    }

    static func sessionURL(for sessionID: String) -> URL? {
        let trimmed = sessionID.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              trimmed != ".",
              trimmed != "..",
              !trimmed.contains("/"),
              !trimmed.contains("\\"),
              !trimmed.contains("?"),
              !trimmed.contains("#"),
              !trimmed.contains("%"),
              trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return nil
        }
        var components = URLComponents()
        components.scheme = GlanceDeepLink.scheme
        components.host = "session"
        components.path = "/\(trimmed)"
        return components.url
    }

    static func attributeDescription(for session: SessionSummary) -> String {
        let project = GlanceTimestamp.optionalCappedText(session.workspaceName, limit: GlanceSnapshot.maxProjectLength)
        let line = session.work.flatMap { GlanceTimestamp.optionalCappedText($0.line, limit: GlanceSnapshot.maxLineLength) }
        return [project, line].compactMap { $0 }.joined(separator: ", ")
    }

    static func signature(for sessions: [SessionSummary]) -> [String] {
        sessions.map { session in
            let state = session.work?.state.rawValue ?? ""
            let line = session.work?.line ?? ""
            return "\(session.id)\u{1F}\(session.title)\u{1F}\(session.updatedAt)\u{1F}\(session.workspaceName)\u{1F}\(state)\u{1F}\(line)"
        }
    }

    @MainActor
    static func update(sessions: [SessionSummary]) {
        guard CSSearchableIndex.isIndexingAvailable() else { return }
        let ranked = topSessions(from: sessions)
        let nextSignature = signature(for: ranked)
        guard nextSignature != lastSignature else { return }

        revision &+= 1
        let currentRevision = revision
        if ranked.isEmpty {
            lastSignature = []
            CSSearchableIndex.default().deleteSearchableItems(withDomainIdentifiers: [domainIdentifier])
            return
        }

        let items: [CSSearchableItem] = ranked.compactMap { session in
            guard let url = sessionURL(for: session.id) else { return nil }
            let attributes = CSSearchableItemAttributeSet(contentType: .text)
            attributes.title = GlanceTimestamp.cappedText(session.title, limit: GlanceSnapshot.maxTitleLength)
            attributes.contentDescription = attributeDescription(for: session)
            attributes.contentURL = url
            attributes.contentModificationDate = TimestampFormatter.parse(session.updatedAt)
            return CSSearchableItem(
                uniqueIdentifier: session.id,
                domainIdentifier: domainIdentifier,
                attributeSet: attributes
            )
        }

        let index = CSSearchableIndex.default()
        // Clear the domain before re-indexing so archived or deleted sessions drop out.
        index.deleteSearchableItems(withDomainIdentifiers: [domainIdentifier]) { error in
            guard error == nil else { return }
            Task { @MainActor in
                guard revision == currentRevision else { return }
                index.indexSearchableItems(items) { indexError in
                    guard indexError == nil else { return }
                    Task { @MainActor in
                        if revision == currentRevision {
                            lastSignature = nextSignature
                        }
                    }
                }
            }
        }
    }

    @MainActor
    static func clear() {
        revision &+= 1
        lastSignature = []
        guard CSSearchableIndex.isIndexingAvailable() else { return }
        CSSearchableIndex.default().deleteSearchableItems(withDomainIdentifiers: [domainIdentifier])
    }
}
