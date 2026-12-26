import Foundation
import Observation

/// Words about a session that a view has no room for.
enum SessionWords {
    /// Looks in titles, folders and what is under way, without regard to case or accents.
    static func matches(_ session: SessionSummary, _ search: String) -> Bool {
        let words = search.split(whereSeparator: \.isWhitespace)
        let text = [session.title, session.workspaceName, session.currentFocus ?? ""].joined(separator: " ")
        return words.allSatisfy { text.localizedStandardContains($0) }
    }
}

/// One match inside a session returned by `GET /api/sessions/search`.
struct SessionSearchMatch: Codable, Equatable, Hashable, Sendable {
    enum Field: RawRepresentable, Codable, Equatable, Hashable, Sendable {
        case title
        case branch
        case file
        case pr
        case project
        case message
        case other(String)

        var rawValue: String {
            switch self {
            case .title: return "title"
            case .branch: return "branch"
            case .file: return "file"
            case .pr: return "pr"
            case .project: return "project"
            case .message: return "message"
            case let .other(raw): return raw
            }
        }

        init(rawValue: String) {
            switch rawValue {
            case "title": self = .title
            case "branch": self = .branch
            case "file": self = .file
            case "pr": self = .pr
            case "project": self = .project
            case "message": self = .message
            default: self = .other(rawValue)
            }
        }

        init(from decoder: Decoder) throws {
            let raw = try decoder.singleValueContainer().decode(String.self)
            self.init(rawValue: raw)
        }

        func encode(to encoder: Encoder) throws {
            var container = encoder.singleValueContainer()
            try container.encode(rawValue)
        }
    }

    /// Clamped UTF-16 offset and length within `text`.
    struct UTF16Range: Equatable, Hashable, Sendable {
        let location: Int
        let length: Int

        var isEmpty: Bool { length == 0 }
        var upperBound: Int { location + length }
        var nsRange: NSRange { NSRange(location: location, length: length) }
    }

    let field: Field
    let text: String
    /// Raw UTF-16 `[offset, length]` reported by the helper.
    let at: [Int]
    let messageID: String?

    enum CodingKeys: String, CodingKey {
        case field = "in"
        case text
        case at
        case messageID = "message_id"
    }

    init(field: Field, text: String, at: [Int] = [], messageID: String? = nil) {
        self.field = field
        self.text = text
        self.at = at
        self.messageID = messageID
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        field = c.kindly(.field) ?? .other("")
        text = c.kindly(.text) ?? ""
        // Decode strictly so a malformed first element cannot shift length into offset.
        at = c.kindly(.at) ?? []
        let rawMessageID: String? = c.kindly(.messageID)
        messageID = (rawMessageID?.isEmpty == false) ? rawMessageID : nil
    }

    /// Clamped UTF-16 highlight range for `text`, or `nil` when absent or empty after clamping.
    var clampedRange: UTF16Range? {
        Self.clamp(at, in: text)
    }

    var clampedNSRange: NSRange? {
        clampedRange?.nsRange
    }

    var stringRange: Range<String.Index>? {
        guard let clamped = clampedRange else { return nil }
        let utf16 = text.utf16
        guard let startUTF16 = utf16.index(utf16.startIndex, offsetBy: clamped.location, limitedBy: utf16.endIndex),
              let endUTF16 = utf16.index(startUTF16, offsetBy: clamped.length, limitedBy: utf16.endIndex),
              startUTF16 < endUTF16 else {
            return nil
        }
        var lastUTF16 = utf16.index(before: endUTF16)
        if UTF16.isTrailSurrogate(utf16[lastUTF16]), lastUTF16 > utf16.startIndex {
            let prev = utf16.index(before: lastUTF16)
            if UTF16.isLeadSurrogate(utf16[prev]) {
                lastUTF16 = prev
            }
        }
        let scalars = text.unicodeScalars
        guard let startScalar = startUTF16.samePosition(in: scalars),
              let lastScalar = lastUTF16.samePosition(in: scalars) else {
            return nil
        }
        // Snap to enclosing Swift Character boundaries so multi-scalar clusters keep their highlight.
        let start = Self.characterBounds(for: startScalar, in: text).lowerBound
        let end = Self.characterBounds(for: lastScalar, in: text).upperBound
        guard start < end else { return nil }
        return start..<end
    }

    /// Returns the enclosing Swift `Character` range for a valid Unicode scalar index.
    private static func characterBounds(for scalarIndex: String.Index, in text: String) -> Range<String.Index> {
        var start = scalarIndex
        while start > text.startIndex, start.samePosition(in: text) == nil {
            start = text.unicodeScalars.index(before: start)
        }
        return start..<text.index(after: start)
    }

    /// Intersects `[offset, offset + length]` with `0...text.utf16.count` without overflowing
    /// `Int` or splitting a UTF-16 surrogate pair.
    static func clamp(_ at: [Int], in text: String) -> UTF16Range? {
        guard at.count >= 2 else { return nil }
        let total = text.utf16.count
        guard total > 0 else { return nil }
        let rawStart = at[0]
        let rawLength = at[1]
        guard rawLength > 0, rawStart < total else { return nil }

        let (sum, overflow) = rawStart.addingReportingOverflow(rawLength)
        let rawEnd = overflow ? total : sum
        var start = max(0, min(rawStart, total))
        var end = max(start, min(rawEnd, total))
        guard start < end else { return nil }

        let utf16 = text.utf16
        var startIndex = utf16.index(utf16.startIndex, offsetBy: start)
        var endIndex = utf16.index(utf16.startIndex, offsetBy: end)
        if UTF16.isTrailSurrogate(utf16[startIndex]), startIndex > utf16.startIndex {
            let prev = utf16.index(before: startIndex)
            if UTF16.isLeadSurrogate(utf16[prev]) {
                startIndex = prev
            }
        }
        if endIndex < utf16.endIndex, UTF16.isTrailSurrogate(utf16[endIndex]) {
            let prev = utf16.index(before: endIndex)
            if UTF16.isLeadSurrogate(utf16[prev]) {
                endIndex = utf16.index(after: endIndex)
            }
        }
        start = utf16.distance(from: utf16.startIndex, to: startIndex)
        end = utf16.distance(from: utf16.startIndex, to: endIndex)
        guard start < end else { return nil }
        return UTF16Range(location: start, length: end - start)
    }
}

/// One search hit (local or from the helper) shown in the search panel or screen.
struct SessionSearchHit: Codable, Equatable, Identifiable, Sendable {
    let session: SessionSummary
    let match: SessionSearchMatch?
    /// True when the hit came from `GET /api/sessions/search`, false when matched locally.
    let isRemote: Bool

    var id: String { session.id }
    var isArchived: Bool { session.isArchived }
    var archivedLabel: String? { session.isArchived ? Copy.List.archived : nil }
    var messageID: String? { match?.field == .message ? match?.messageID : nil }

    enum CodingKeys: String, CodingKey {
        case session
        case match
    }

    init(session: SessionSummary, match: SessionSearchMatch? = nil, isRemote: Bool = true) {
        self.session = session
        self.match = match
        self.isRemote = isRemote
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        session = try c.decode(SessionSummary.self, forKey: .session)
        match = c.kindly(.match)
        isRemote = true
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(session, forKey: .session)
        try c.encodeIfPresent(match, forKey: .match)
    }
}

/// Response from `GET /api/sessions/search`.
struct SessionSearchResponse: Decodable, Equatable, Sendable {
    let results: [SessionSearchHit]
    let hasMore: Bool
    let isIndexing: Bool

    enum CodingKeys: String, CodingKey {
        case results
        case hasMore = "has_more"
        case isIndexing = "is_indexing"
    }

    init(results: [SessionSearchHit] = [], hasMore: Bool = false, isIndexing: Bool = false) {
        self.results = results
        self.hasMore = hasMore
        self.isIndexing = isIndexing
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        results = c.kindly(all: .results)
        hasMore = c.kindly(.hasMore) ?? false
        isIndexing = c.kindly(.isIndexing) ?? false
    }
}

/// Search route on the Mac helper. `SessionSearch` calls through this protocol so tests can
/// supply a fake helper without a network.
protocol SessionSearchHelper: AnyObject, Sendable {
    func searchSessions(
        query: String,
        project: String?,
        includeArchived: Bool,
        limit: Int
    ) async throws -> SessionSearchResponse
}

extension SessionSearchHelper {
    func searchSessions(query: String) async throws -> SessionSearchResponse {
        try await searchSessions(
            query: query,
            project: nil,
            includeArchived: true,
            limit: SessionSearch.defaultLimit
        )
    }
}

extension APIClient: SessionSearchHelper {
    func searchSessions(
        query: String,
        project: String? = nil,
        includeArchived: Bool = true,
        limit: Int = SessionSearch.defaultLimit
    ) async throws -> SessionSearchResponse {
        let boundedLimit = min(max(limit, 1), 100)
        var items = [
            URLQueryItem(name: "q", value: SessionSearch.clampedQuery(query)),
            URLQueryItem(name: "include_archived", value: includeArchived ? "true" : "false"),
            URLQueryItem(name: "limit", value: String(boundedLimit)),
        ]
        if let project, !project.isEmpty {
            items.append(URLQueryItem(name: "project", value: project))
        }
        return try await send(method: "GET", path: "/api/sessions/search", queryItems: items, timeout: 15)
    }
}

/// Combines instant local `SessionWords.matches` hits with 120 ms debounced full-text results
/// from `GET /api/sessions/search`, falling back to local search on HTTP 404.
@MainActor
@Observable
final class SessionSearch {
    nonisolated static let debounceDelay = Duration.milliseconds(120)
    nonisolated static let searchingDelay = Duration.milliseconds(200)
    nonisolated static let defaultLimit = 40
    nonisolated static let maxQueryLength = 500

    private(set) var query = ""
    private(set) var results: [SessionSearchHit] = []
    private(set) var hasMore = false
    private(set) var isIndexing = false
    private(set) var isLocalOnly = false
    private(set) var isSearching = false
    /// Becomes true only when a remote search takes longer than `searchingDelay`.
    private(set) var showsSearching = false
    private(set) var error: String?

    var notice: String? {
        if isLocalOnly { return Copy.List.searchLocalOnly }
        if isIndexing { return Copy.List.searchIndexing }
        return nil
    }

    @ObservationIgnored private var helper: (any SessionSearchHelper)?
    @ObservationIgnored private let debounceDelay: Duration
    @ObservationIgnored private let searchingDelay: Duration
    @ObservationIgnored private let limit: Int
    @ObservationIgnored private var sessions: [SessionSummary] = []
    @ObservationIgnored private var project: String?
    @ObservationIgnored private var includeArchived = true
    @ObservationIgnored private var remoteResults: [SessionSearchHit] = []
    @ObservationIgnored private var searchTask: Task<Void, Never>?
    @ObservationIgnored private var indicatorTask: Task<Void, Never>?
    @ObservationIgnored private var generation: UInt64 = 0

    init(
        helper: (any SessionSearchHelper)? = nil,
        debounceDelay: Duration = SessionSearch.debounceDelay,
        searchingDelay: Duration = SessionSearch.searchingDelay,
        limit: Int = SessionSearch.defaultLimit
    ) {
        self.helper = helper
        self.debounceDelay = debounceDelay
        self.searchingDelay = searchingDelay
        self.limit = min(max(limit, 1), 100)
    }

    deinit {
        searchTask?.cancel()
        indicatorTask?.cancel()
    }

    func setHelper(_ newHelper: (any SessionSearchHelper)?) {
        guard helper !== newHelper else { return }
        helper = newHelper
        resetFallback()
    }

    /// Clears cached 404 fallback, indexing, error, and in-flight state, such as after
    /// reconnecting or updating a reused `APIClient`.
    func resetFallback() {
        cancel()
        remoteResults = []
        hasMore = false
        isIndexing = false
        isLocalOnly = false
        error = nil
        results = currentLocalHits()
    }

    func search(
        _ query: String,
        in sessions: [SessionSummary],
        project: String? = nil,
        includeArchived: Bool = true,
        immediate: Bool = false
    ) {
        self.query = query
        self.sessions = sessions
        self.project = project
        self.includeArchived = includeArchived

        generation &+= 1
        let currentGeneration = generation
        searchTask?.cancel()
        searchTask = nil
        indicatorTask?.cancel()
        indicatorTask = nil
        showsSearching = false
        remoteResults = []
        hasMore = false
        error = nil

        let local = currentLocalHits()
        results = local

        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            isSearching = false
            isIndexing = false
            return
        }

        guard let searchHelper = helper, !isLocalOnly else {
            isSearching = false
            isIndexing = false
            return
        }

        isSearching = true
        let delay = immediate ? Duration.zero : debounceDelay
        let searchProject = project
        let searchIncludeArchived = includeArchived
        let searchLimit = limit

        searchTask = Task { [weak self, searchingDelay] in
            if delay > .zero {
                do {
                    try await Task.sleep(for: delay)
                } catch {
                    return
                }
            }
            // Scope the weak upgrade to its own closure so Debug builds drop `self` before the await.
            let shouldStart = { [weak self] in
                self?.beginRequest(for: currentGeneration, after: searchingDelay) == true
            }()
            guard !Task.isCancelled, shouldStart else {
                return
            }
            // Do not retain `self` across the remote call so `deinit` can cancel hung requests.
            do {
                let response = try await searchHelper.searchSessions(
                    query: trimmed,
                    project: searchProject,
                    includeArchived: searchIncludeArchived,
                    limit: searchLimit
                )
                guard !Task.isCancelled else { return }
                self?.finishRequest(with: .success(response), for: currentGeneration)
            } catch {
                guard !Task.isCancelled else { return }
                self?.finishRequest(with: .failure(error), for: currentGeneration)
            }
        }
    }

    func updateSessions(_ sessions: [SessionSummary]) {
        self.sessions = sessions
        let refreshed = Dictionary(sessions.map { ($0.id, $0) }, uniquingKeysWith: { first, _ in first })
        let targetProject = project.flatMap { $0.isEmpty ? nil : Self.normalizedProjectPath($0) }
        var updatedRemote: [SessionSearchHit] = []
        updatedRemote.reserveCapacity(remoteResults.count)
        for hit in remoteResults {
            guard let fresh = refreshed[hit.session.id] else {
                // Keep remote hits absent from the active list (for example archived sessions).
                updatedRemote.append(hit)
                continue
            }
            if !includeArchived, fresh.isArchived { continue }
            if let targetProject, Self.normalizedProjectPath(fresh.effectiveProjectPath) != targetProject { continue }
            updatedRemote.append(SessionSearchHit(session: fresh, match: hit.match, isRemote: true))
        }
        remoteResults = updatedRemote
        results = Self.merge(local: currentLocalHits(), remote: remoteResults)
    }

    func cancel() {
        generation &+= 1
        searchTask?.cancel()
        searchTask = nil
        indicatorTask?.cancel()
        indicatorTask = nil
        isSearching = false
        showsSearching = false
    }

    nonisolated static func localHits(
        in sessions: [SessionSummary],
        query: String,
        project: String? = nil,
        includeArchived: Bool = true
    ) -> [SessionSearchHit] {
        let targetProject = project.flatMap { $0.isEmpty ? nil : normalizedProjectPath($0) }
        var seen = Set<String>()
        var hits: [SessionSearchHit] = []
        for session in sessions {
            if !includeArchived, session.isArchived { continue }
            if let targetProject, normalizedProjectPath(session.effectiveProjectPath) != targetProject { continue }
            guard SessionWords.matches(session, query) else { continue }
            guard seen.insert(session.id).inserted else { continue }
            hits.append(SessionSearchHit(session: session, match: nil, isRemote: false))
        }
        return hits
    }

    /// Places remote hits first in helper relevance order, then appends local-only hits without duplicates.
    nonisolated static func merge(local: [SessionSearchHit], remote: [SessionSearchHit]) -> [SessionSearchHit] {
        var seen = Set<String>()
        var merged: [SessionSearchHit] = []
        merged.reserveCapacity(remote.count + local.count)
        for hit in remote where seen.insert(hit.session.id).inserted {
            merged.append(hit)
        }
        for hit in local where seen.insert(hit.session.id).inserted {
            merged.append(hit)
        }
        return merged
    }

    private func currentLocalHits() -> [SessionSearchHit] {
        Self.localHits(in: sessions, query: query, project: project, includeArchived: includeArchived)
    }

    /// Truncates to at most `maxScalars` Unicode scalars without splitting a grapheme cluster
    /// unless a single cluster exceeds the cap.
    nonisolated static func clampedQuery(_ query: String, maxScalars: Int = maxQueryLength) -> String {
        guard maxScalars > 0 else { return "" }
        var result = ""
        var count = 0
        for character in query {
            let scalarCount = character.unicodeScalars.count
            guard count + scalarCount <= maxScalars else { break }
            result.append(character)
            count += scalarCount
        }
        if result.isEmpty, !query.isEmpty {
            var scalars = String.UnicodeScalarView()
            scalars.append(contentsOf: query.unicodeScalars.prefix(maxScalars))
            return String(scalars)
        }
        return result
    }

    private func beginRequest(for currentGeneration: UInt64, after delay: Duration) -> Bool {
        guard generation == currentGeneration else { return false }
        startIndicator(for: currentGeneration, after: delay)
        return true
    }

    private func finishRequest(with outcome: Result<SessionSearchResponse, Error>, for currentGeneration: UInt64) {
        guard generation == currentGeneration else { return }
        indicatorTask?.cancel()
        indicatorTask = nil
        showsSearching = false
        isSearching = false
        searchTask = nil
        switch outcome {
        case let .success(response):
            remoteResults = response.results
            hasMore = response.hasMore
            isIndexing = response.isIndexing
            isLocalOnly = false
            error = nil
            results = Self.merge(local: currentLocalHits(), remote: response.results)
        case let .failure(failure):
            guard !failure.isCancellation else { return }
            // Older helpers lack the search route and return 404 (either "Not Found" or
            // "Session not found" from matching /api/sessions/{session_id}).
            if let apiError = failure as? APIError, apiError.statusCode == 404 {
                isLocalOnly = true
                isIndexing = false
                hasMore = false
                error = nil
                remoteResults = []
                results = currentLocalHits()
            } else {
                isIndexing = false
                hasMore = false
                error = failure.localizedDescription
                results = currentLocalHits()
            }
        }
    }

    private func showSearchingIndicator(for currentGeneration: UInt64) {
        guard generation == currentGeneration, isSearching else { return }
        showsSearching = true
    }

    private func startIndicator(for currentGeneration: UInt64, after delay: Duration) {
        indicatorTask?.cancel()
        indicatorTask = Task { [weak self] in
            do {
                try await Task.sleep(for: delay)
            } catch {
                return
            }
            guard !Task.isCancelled else { return }
            self?.showSearchingIndicator(for: currentGeneration)
        }
    }

    private nonisolated static func normalizedProjectPath(_ path: String) -> String {
        var trimmed = path
        while trimmed.count > 1, trimmed.hasSuffix("/") {
            trimmed.removeLast()
        }
        return trimmed.isEmpty ? "/" : trimmed
    }
}
