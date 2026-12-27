import CoreSpotlight
import Foundation
import UniformTypeIdentifiers

@MainActor
enum MacSpotlightIndex {
    private static let domain = "net.oovra.hypergravity.mac.sessions"
    private static var latest: [Entry]?
    private static var writing = false

    struct Entry: Equatable {
        let id: String
        let title: String
        let project: String
        let date: Date?
    }

    static func entries(_ sessions: [SessionSummary]) -> [Entry] {
        sessions.compactMap { session -> Entry? in
            guard !session.isArchived,
                  case let .session(id, nil, nil) = GlanceDeepLink.parse("hypergravity://session/" + session.id),
                  id == session.id, KeyFinder.keys(in: session.title).isEmpty,
                  KeyFinder.keys(in: session.workspaceName).isEmpty else { return nil }
            return Entry(id: id, title: String(session.title.prefix(GlanceSnapshot.maxTitleLength)),
                         project: String((session.projectName ?? "").prefix(GlanceSnapshot.maxProjectLength)),
                         date: TimestampFormatter.parse(session.updatedAt))
        }.sorted {
            if $0.date == $1.date { return $0.id < $1.id }
            return ($0.date ?? .distantPast) > ($1.date ?? .distantPast)
        }.prefix(200).map { $0 }
    }

    static func update(_ sessions: [SessionSummary]) {
        guard Bundle.main.bundleIdentifier == "net.oovra.hypergravity.mac",
              CSSearchableIndex.isIndexingAvailable() else { return }
        let next = entries(sessions)
        guard next != latest else { return }
        latest = next
        guard !writing else { return }
        writing = true
        Task {
            defer { writing = false }
            let index = CSSearchableIndex.default()
            while let pending = latest {
                do {
                    try await index.deleteSearchableItems(withDomainIdentifiers: [domain])
                    if latest != pending { continue }
                    if !pending.isEmpty {
                        let items = pending.map { entry in
                            let attributes = CSSearchableItemAttributeSet(contentType: .text)
                            attributes.title = entry.title
                            attributes.contentDescription = entry.project
                            attributes.contentModificationDate = entry.date
                            return CSSearchableItem(uniqueIdentifier: entry.id, domainIdentifier: domain, attributeSet: attributes)
                        }
                        try await index.indexSearchableItems(items)
                    }
                    if latest == pending { return }
                } catch {
                    if latest == pending { latest = nil; return }
                }
            }
        }
    }
}
