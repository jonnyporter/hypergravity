import Foundation

/// External coding tool that a past conversation was imported from.
enum ImportSource: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case claude
    case codex
    case pi
    case t3code
    case unknown

    static let knownCases: [ImportSource] = [.claude, .codex, .pi, .t3code]

    var displayName: String {
        switch self {
        case .claude: return Copy.MovingIn.importSourceClaude
        case .codex: return Copy.MovingIn.importSourceCodex
        case .pi: return Copy.MovingIn.importSourcePi
        case .t3code: return Copy.MovingIn.importSourceT3Code
        case .unknown: return Copy.MovingIn.importSourceOther
        }
    }

    init(from decoder: Decoder) throws {
        let raw = (try? decoder.singleValueContainer().decode(String.self))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased() ?? ""
        self = ImportSource(rawValue: raw) ?? .unknown
    }
}

/// How continuing an imported conversation opens a session.
enum ImportResumeKind: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case native
    case summary
    case unknown

    init(from decoder: Decoder) throws {
        let raw = (try? decoder.singleValueContainer().decode(String.self))?
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .lowercased() ?? ""
        self = ImportResumeKind(rawValue: raw) ?? .unknown
    }
}

/// Per-source scan count and optional error from `GET /api/imports`.
struct ImportSourceStatus: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var count: Int
    var error: String?

    var kind: ImportSource { ImportSource(rawValue: id.lowercased()) ?? .unknown }
    var hasError: Bool { error != nil }

    var displayName: String {
        kind == .unknown ? id : kind.displayName
    }

    enum CodingKeys: String, CodingKey {
        case id, count, error
    }

    init(id: String, count: Int = 0, error: String? = nil) {
        self.id = id.trimmingCharacters(in: .whitespacesAndNewlines)
        self.count = max(0, count)
        self.error = ImportedWorkFormat.nonEmpty(error)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = (c.kindly(.id) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty import source ID.")
        }
        id = rawID
        count = max(0, c.kindly(.count) ?? 0)
        error = ImportedWorkFormat.nonEmpty(c.kindly(.error))
    }
}

/// One redacted conversation returned by `GET /api/imports`.
struct ImportedConversation: Codable, Equatable, Hashable, Identifiable, Sendable {
    let id: String
    var source: ImportSource
    var sourceKey: String
    var sourceID: String
    var title: String
    var project: String
    var projectName: String
    var updatedAt: String?
    var messageCount: Int
    var resumeKind: ImportResumeKind
    var summary: String
    var existingSessionID: String?
    var sourcePath: String?

    var isAlreadyImported: Bool { existingSessionID != nil }
    var canNativeResume: Bool {
        !isAlreadyImported
            && resumeKind == .native
            && resumeCommand != nil
            && !(project.isEmpty && projectName.isEmpty)
    }

    var sourceDisplayName: String {
        source == .unknown && !sourceKey.isEmpty ? sourceKey : source.displayName
    }

    var resumeLabel: String {
        if isAlreadyImported { return Copy.MovingIn.importAlreadyImported }
        return canNativeResume ? Copy.MovingIn.importNativeResume : Copy.MovingIn.importSummaryResume
    }

    var actionTitle: String {
        isAlreadyImported ? Copy.MovingIn.importOpenSession : Copy.MovingIn.importContinue
    }

    var safeSourceFileURL: URL? {
        guard let sourcePath, sourcePath.hasPrefix("/") else { return nil }
        return URL(fileURLWithPath: sourcePath)
    }

    var resumeCommand: String? {
        switch source {
        case .claude:
            return sourceID.isEmpty ? "claude --resume" : "claude --resume \(sourceID)"
        case .codex:
            return "thread/resume"
        case .pi, .t3code, .unknown:
            return nil
        }
    }

    func selectedLine() -> String {
        Copy.MovingIn.importSelected(title: title, messages: messageCount, source: sourceDisplayName)
    }

    /// Explains how continuing behaves, including copy-mode fallback where Claude `--resume` is skipped.
    func footerNote(inCopy: Bool = false) -> String {
        if isAlreadyImported {
            return Copy.MovingIn.importAlreadyImported
        }
        if inCopy {
            return Copy.MovingIn.importFooterCopy
        }
        guard canNativeResume, let command = resumeCommand else {
            return Copy.MovingIn.importFooterSummary
        }
        let folder = project.isEmpty ? projectName : PathWords.short(project)
        let base = Copy.MovingIn.importFooterNative(folder: folder, command: command)
        if source == .codex {
            return "\(base) \(Copy.MovingIn.importFooterCodexNote)"
        }
        return base
    }

    enum CodingKeys: String, CodingKey {
        case id, source, title, project, summary
        case sourceID = "source_id"
        case projectName = "project_name"
        case updatedAt = "updated_at"
        case messageCount = "message_count"
        case resumeKind = "resume_kind"
        case existingSessionID = "existing_session_id"
        case sourcePath = "source_path"
    }

    init(
        id: String,
        source: ImportSource,
        sourceKey: String? = nil,
        sourceID: String = "",
        title: String,
        project: String = "",
        projectName: String? = nil,
        updatedAt: String? = nil,
        messageCount: Int = 0,
        resumeKind: ImportResumeKind = .summary,
        summary: String = "",
        existingSessionID: String? = nil,
        sourcePath: String? = nil
    ) {
        self.id = id
        self.source = source
        self.sourceKey = ImportedWorkFormat.nonEmpty(sourceKey) ?? source.rawValue
        self.sourceID = sourceID.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanTitle = title.trimmingCharacters(in: .whitespacesAndNewlines)
        self.title = cleanTitle.isEmpty ? (self.sourceID.isEmpty ? id : self.sourceID) : cleanTitle
        self.project = project.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanName = ImportedWorkFormat.nonEmpty(projectName)
        self.projectName = cleanName ?? (self.project.isEmpty ? "" : PathWords.name(self.project))
        self.updatedAt = ImportedWorkFormat.nonEmpty(updatedAt)
        self.messageCount = max(0, messageCount)
        self.resumeKind = resumeKind
        self.summary = summary.trimmingCharacters(in: .whitespacesAndNewlines)
        self.existingSessionID = ImportedWorkFormat.nonEmpty(existingSessionID)
        self.sourcePath = ImportedWorkFormat.nonEmpty(sourcePath)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = (c.kindly(.id) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty import ID.")
        }
        id = rawID
        let rawSource = (c.kindly(.source) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        source = ImportSource(rawValue: rawSource.lowercased()) ?? .unknown
        sourceKey = rawSource.isEmpty ? ImportSource.unknown.rawValue : rawSource
        sourceID = (c.kindly(.sourceID) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let rawTitle = (c.kindly(.title) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        title = rawTitle.isEmpty ? (sourceID.isEmpty ? rawID : sourceID) : rawTitle
        project = (c.kindly(.project) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let rawProjectName = ImportedWorkFormat.nonEmpty(c.kindly(.projectName))
        projectName = rawProjectName ?? (project.isEmpty ? "" : PathWords.name(project))
        updatedAt = ImportedWorkFormat.nonEmpty(c.kindly(.updatedAt))
        messageCount = max(0, c.kindly(.messageCount) ?? 0)
        if let rawResume: String = c.kindly(.resumeKind) {
            resumeKind = ImportResumeKind(rawValue: rawResume.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()) ?? .unknown
        } else {
            resumeKind = .summary
        }
        summary = (c.kindly(.summary) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        existingSessionID = ImportedWorkFormat.nonEmpty(c.kindly(.existingSessionID))
        sourcePath = ImportedWorkFormat.nonEmpty(c.kindly(.sourcePath))
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(sourceKey, forKey: .source)
        try c.encode(sourceID, forKey: .sourceID)
        try c.encode(title, forKey: .title)
        try c.encode(project, forKey: .project)
        try c.encode(projectName, forKey: .projectName)
        try c.encodeIfPresent(updatedAt, forKey: .updatedAt)
        try c.encode(messageCount, forKey: .messageCount)
        try c.encode(resumeKind, forKey: .resumeKind)
        try c.encode(summary, forKey: .summary)
        try c.encodeIfPresent(existingSessionID, forKey: .existingSessionID)
        try c.encodeIfPresent(sourcePath, forKey: .sourcePath)
    }

    func inheriting(project groupProject: String, name groupName: String) -> ImportedConversation {
        var copy = self
        if copy.project.isEmpty { copy.project = groupProject }
        if copy.projectName.isEmpty {
            copy.projectName = groupName.isEmpty ? PathWords.name(copy.project) : groupName
        }
        return copy
    }
}

/// Project-grouped slice of conversations from `GET /api/imports`.
struct ImportedProjectGroup: Codable, Equatable, Hashable, Identifiable, Sendable {
    let project: String
    var name: String
    var items: [ImportedConversation]
    var totalCount: Int?

    var id: String { project.isEmpty ? name : project }
    var displayCount: Int { max(items.count, totalCount ?? items.count) }

    enum CodingKeys: String, CodingKey {
        case project, name, items, count, total
    }

    init(project: String, name: String? = nil, items: [ImportedConversation] = [], totalCount: Int? = nil) {
        let cleanProject = project.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanName = ImportedWorkFormat.nonEmpty(name) ?? (cleanProject.isEmpty ? "" : PathWords.name(cleanProject))
        self.project = cleanProject
        self.name = cleanName
        self.items = items.map { $0.inheriting(project: cleanProject, name: cleanName) }
        self.totalCount = totalCount.map { max(0, $0) }
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let cleanProject = (c.kindly(.project) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let cleanName = ImportedWorkFormat.nonEmpty(c.kindly(.name)) ?? (cleanProject.isEmpty ? "" : PathWords.name(cleanProject))
        project = cleanProject
        name = cleanName
        let decodedItems: [ImportedConversation] = c.kindly(all: .items)
        items = decodedItems.map { $0.inheriting(project: cleanProject, name: cleanName) }
        let rawCount: Int? = c.kindly(.count) ?? c.kindly(.total)
        totalCount = rawCount.map { max(0, $0) }
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(project, forKey: .project)
        try c.encode(name, forKey: .name)
        try c.encode(items, forKey: .items)
        try c.encodeIfPresent(totalCount, forKey: .count)
    }
}

/// Response payload from `GET /api/imports` and `POST /api/imports/scan`.
struct ImportsSnapshot: Codable, Equatable, Sendable {
    var total: Int
    var scannedAt: String?
    var isScanning: Bool
    var sources: [ImportSourceStatus]
    var groups: [ImportedProjectGroup]
    var hasMore: Bool
    var offset: Int
    var limit: Int
    /// Distinguishes an explicit wire `has_more` flag from one inferred using `offset` and `total`.
    let explicitHasMore: Bool?

    var items: [ImportedConversation] { groups.flatMap(\.items) }
    var hasBeenScanned: Bool { scannedAt != nil || total > 0 || !groups.isEmpty }
    var sourceErrors: [ImportSourceStatus] { sources.filter(\.hasError) }

    func canLoadMore(loadedCount: Int? = nil) -> Bool {
        if items.isEmpty { return false }
        if let explicitHasMore { return explicitHasMore }
        if let loadedCount { return loadedCount < total }
        return hasMore
    }

    enum CodingKeys: String, CodingKey {
        case total, sources, groups, offset, limit
        case scannedAt = "scanned_at"
        case isScanning = "is_scanning"
        case hasMore = "has_more"
    }

    init(
        total: Int? = nil,
        scannedAt: String? = nil,
        isScanning: Bool = false,
        sources: [ImportSourceStatus] = [],
        groups: [ImportedProjectGroup] = [],
        hasMore: Bool? = nil,
        offset: Int = 0,
        limit: Int = 50
    ) {
        let itemCount = groups.reduce(0) { $0 + $1.items.count }
        let clampedTotal = max(0, total ?? itemCount)
        let clampedOffset = max(0, offset)
        self.total = clampedTotal
        self.scannedAt = ImportedWorkFormat.nonEmpty(scannedAt)
        self.isScanning = isScanning
        self.sources = sources
        self.groups = groups
        self.explicitHasMore = hasMore
        self.offset = clampedOffset
        self.limit = max(1, limit)
        self.hasMore = itemCount > 0 && (hasMore ?? (clampedOffset + itemCount < clampedTotal))
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedGroups: [ImportedProjectGroup] = c.kindly(all: .groups)
        let itemCount = decodedGroups.reduce(0) { $0 + $1.items.count }
        let clampedTotal = max(0, c.kindly(.total) ?? itemCount)
        let clampedOffset = max(0, c.kindly(.offset) ?? 0)
        groups = decodedGroups
        total = clampedTotal
        scannedAt = ImportedWorkFormat.nonEmpty(c.kindly(.scannedAt))
        isScanning = c.kindly(.isScanning) ?? false
        sources = c.kindly(all: .sources)
        offset = clampedOffset
        limit = max(1, c.kindly(.limit) ?? 50)
        let decodedHasMore: Bool? = c.kindly(.hasMore)
        explicitHasMore = decodedHasMore
        hasMore = itemCount > 0 && (decodedHasMore ?? (clampedOffset + itemCount < clampedTotal))
    }

    static func == (lhs: ImportsSnapshot, rhs: ImportsSnapshot) -> Bool {
        lhs.total == rhs.total
            && lhs.scannedAt == rhs.scannedAt
            && lhs.isScanning == rhs.isScanning
            && lhs.sources == rhs.sources
            && lhs.groups == rhs.groups
            && lhs.hasMore == rhs.hasMore
            && lhs.offset == rhs.offset
            && lhs.limit == rhs.limit
    }
}

/// Response payload from `POST /api/imports/{id}/continue`.
struct ImportContinueResponse: Decodable, Equatable, Sendable {
    var session: SessionSummary?
    var sessionID: String?
    var alreadyExisted: Bool
    var resumeKind: ImportResumeKind?
    var fallbackNote: String?

    enum CodingKeys: String, CodingKey {
        case session
        case sessionID = "session_id"
        case alreadyExisted = "already_existed"
        case resumeKind = "resume_kind"
        case fallbackNote = "fallback_note"
    }

    init(
        session: SessionSummary? = nil,
        sessionID: String? = nil,
        alreadyExisted: Bool = false,
        resumeKind: ImportResumeKind? = nil,
        fallbackNote: String? = nil
    ) {
        self.session = session
        self.sessionID = ImportedWorkFormat.nonEmpty(sessionID) ?? session?.id
        self.alreadyExisted = alreadyExisted
        self.resumeKind = resumeKind
        self.fallbackNote = ImportedWorkFormat.nonEmpty(fallbackNote)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedSession: SessionSummary? = c.kindly(.session)
        let wrapperSessionID = ImportedWorkFormat.nonEmpty(c.kindly(.sessionID))
        let resolvedSession: SessionSummary?
        if let decodedSession {
            resolvedSession = decodedSession
        } else if wrapperSessionID == nil {
            resolvedSession = try? SessionSummary(from: decoder)
        } else {
            resolvedSession = nil
        }
        session = resolvedSession
        sessionID = wrapperSessionID ?? resolvedSession?.id
        alreadyExisted = c.kindly(.alreadyExisted) ?? false
        resumeKind = c.kindly(.resumeKind)
        fallbackNote = ImportedWorkFormat.nonEmpty(c.kindly(.fallbackNote))
    }
}

/// Response payload from `DELETE /api/imports/index`.
struct ImportClearResponse: Decodable, Equatable, Sendable {
    var cleared: Bool
    var deletedCount: Int

    enum CodingKeys: String, CodingKey {
        case cleared
        case deletedCount = "deleted_count"
    }

    init(cleared: Bool = false, deletedCount: Int = 0) {
        self.cleared = cleared
        self.deletedCount = max(0, deletedCount)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        cleared = c.kindly(.cleared) ?? false
        deletedCount = max(0, c.kindly(.deletedCount) ?? 0)
    }
}

/// View-independent filtering, grouping, pagination, and selection for imported conversations.
struct ImportListModel: Equatable, Sendable {
    enum State: Equatable, Sendable {
        case unreachable
        case scanning
        case empty
        case noMatch
        case ready
    }

    struct Capabilities: Equatable, Sendable {
        let canScan: Bool
        let canClearIndex: Bool
        let canContinue: Bool
        let macOnlyNote: String?

        static func forDevice(_ device: AgentInfo.Device, isReachable: Bool = true) -> Capabilities {
            guard isReachable else {
                return Capabilities(canScan: false, canClearIndex: false, canContinue: false, macOnlyNote: nil)
            }
            let isMac = device == .mac
            return Capabilities(
                canScan: isMac,
                canClearIndex: isMac,
                canContinue: true,
                macOnlyNote: isMac ? nil : Copy.MovingIn.macOnly
            )
        }
    }

    var items: [ImportedConversation] {
        didSet {
            if !isUpdating { rebuildCache() }
        }
    }
    var sources: [ImportSourceStatus]
    var total: Int
    var scannedAt: String?
    var isScanning: Bool
    var query: String {
        didSet {
            if !isUpdating { rebuildCache() }
        }
    }
    var sourceFilter: ImportSource? {
        didSet {
            if !isUpdating { rebuildCache() }
        }
    }
    var selectedID: String?
    var pageSize: Int {
        didSet {
            if !isUpdating { rebuildVisibleCache() }
        }
    }
    var visibleLimit: Int {
        didSet {
            if !isUpdating { rebuildVisibleCache() }
        }
    }
    var serverHasMore: Bool
    private(set) var serverQuery: String
    private(set) var serverSourceFilter: ImportSource?
    private(set) var groupTotalCounts: [String: Int] {
        didSet {
            if !isUpdating { rebuildCache() }
        }
    }

    private var isUpdating = false
    private var parsedDatesByTimestamp: [String: Date?] = [:]
    private var cachedFilteredItems: [ImportedConversation] = []
    private var cachedGroups: [ImportedProjectGroup] = []
    private var cachedGroupedDisplayItems: [ImportedConversation] = []
    private var cachedVisibleItems: [ImportedConversation] = []
    private var cachedVisibleGroups: [ImportedProjectGroup] = []

    init(
        snapshot: ImportsSnapshot = ImportsSnapshot(),
        query: String = "",
        sourceFilter: ImportSource? = nil,
        selectedID: String? = nil,
        pageSize: Int = 50
    ) {
        let clampedPageSize = max(1, pageSize)
        let unique = Self.deduplicated(snapshot.items)
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        self.items = unique
        self.sources = snapshot.sources
        self.total = max(snapshot.total, unique.count)
        self.scannedAt = snapshot.scannedAt
        self.isScanning = snapshot.isScanning
        self.query = query
        self.sourceFilter = sourceFilter
        self.pageSize = clampedPageSize
        self.visibleLimit = clampedPageSize
        self.serverQuery = trimmed
        self.serverSourceFilter = sourceFilter
        self.groupTotalCounts = Self.extractGroupCounts(from: snapshot.groups)
        if unique.isEmpty {
            self.serverHasMore = false
        } else if let explicit = snapshot.explicitHasMore {
            self.serverHasMore = explicit
        } else {
            self.serverHasMore = snapshot.hasMore && unique.count < self.total
        }
        self.selectedID = selectedID
        rebuildCache()
        reconcileSelection()
    }

    init(
        items: [ImportedConversation],
        sources: [ImportSourceStatus] = [],
        total: Int? = nil,
        scannedAt: String? = nil,
        isScanning: Bool = false,
        query: String = "",
        sourceFilter: ImportSource? = nil,
        selectedID: String? = nil,
        pageSize: Int = 50
    ) {
        let clampedPageSize = max(1, pageSize)
        let unique = Self.deduplicated(items)
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        self.items = unique
        self.sources = sources
        self.total = max(0, total ?? unique.count)
        self.scannedAt = ImportedWorkFormat.nonEmpty(scannedAt)
        self.isScanning = isScanning
        self.query = query
        self.sourceFilter = sourceFilter
        self.pageSize = clampedPageSize
        self.visibleLimit = clampedPageSize
        self.serverQuery = trimmed
        self.serverSourceFilter = sourceFilter
        self.groupTotalCounts = [:]
        self.serverHasMore = !unique.isEmpty && unique.count < self.total
        self.selectedID = selectedID
        rebuildCache()
        reconcileSelection()
    }

    var trimmedQuery: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }
    var isFiltering: Bool { sourceFilter != nil || !trimmedQuery.isEmpty }
    var matchesServerFilter: Bool { trimmedQuery == serverQuery && sourceFilter == serverSourceFilter }
    var availableSources: [ImportSource] { ImportSource.knownCases }
    var sourceErrors: [ImportSourceStatus] { sources.filter(\.hasError) }

    var filteredItems: [ImportedConversation] { cachedFilteredItems }
    var groups: [ImportedProjectGroup] { cachedGroups }
    var groupedDisplayItems: [ImportedConversation] { cachedGroupedDisplayItems }
    var visibleItems: [ImportedConversation] { cachedVisibleItems }
    var visibleGroups: [ImportedProjectGroup] { cachedVisibleGroups }

    var hasMoreLocal: Bool { cachedVisibleItems.count < cachedFilteredItems.count }
    var hasMoreFromHelper: Bool { matchesServerFilter && serverHasMore }
    var hasMore: Bool { hasMoreLocal || hasMoreFromHelper }

    var selectedItem: ImportedConversation? {
        guard let selectedID else { return nil }
        return cachedFilteredItems.first { $0.id == selectedID }
    }

    func state(isReachable: Bool = true) -> State {
        if !isReachable && items.isEmpty { return .unreachable }
        if isScanning && items.isEmpty { return .scanning }
        if items.isEmpty { return .empty }
        if cachedFilteredItems.isEmpty { return .noMatch }
        return .ready
    }

    mutating func setQuery(_ newQuery: String) {
        isUpdating = true
        query = newQuery
        visibleLimit = pageSize
        isUpdating = false
        rebuildCache()
        reconcileSelection()
    }

    mutating func setSourceFilter(_ filter: ImportSource?) {
        isUpdating = true
        sourceFilter = filter
        visibleLimit = pageSize
        isUpdating = false
        rebuildCache()
        reconcileSelection()
    }

    mutating func select(_ id: String?) {
        guard let id else {
            selectedID = nil
            return
        }
        selectedID = cachedFilteredItems.contains(where: { $0.id == id }) ? id : nil
    }

    mutating func moveSelection(offset: Int) {
        let ordered = cachedVisibleItems
        guard !ordered.isEmpty else {
            selectedID = nil
            return
        }
        guard let selectedID, let index = ordered.firstIndex(where: { $0.id == selectedID }) else {
            self.selectedID = offset >= 0 ? ordered.first?.id : ordered.last?.id
            return
        }
        let target = min(max(index + offset, 0), ordered.count - 1)
        self.selectedID = ordered[target].id
    }

    mutating func showMore() {
        visibleLimit += pageSize
    }

    mutating func mergePage(
        _ snapshot: ImportsSnapshot,
        replacing: Bool,
        query pageQuery: String? = nil,
        sourceFilter pageSourceFilter: ImportSource?? = nil
    ) {
        isUpdating = true
        if replacing {
            items = Self.deduplicated(snapshot.items)
            groupTotalCounts = Self.extractGroupCounts(from: snapshot.groups)
            serverQuery = (pageQuery ?? query).trimmingCharacters(in: .whitespacesAndNewlines)
            serverSourceFilter = pageSourceFilter ?? sourceFilter
        } else {
            var merged = items
            var indexByID: [String: Int] = [:]
            for (index, item) in merged.enumerated() {
                indexByID[item.id] = index
            }
            for item in snapshot.items {
                if let existing = indexByID[item.id] {
                    merged[existing] = item
                } else {
                    indexByID[item.id] = merged.count
                    merged.append(item)
                }
            }
            items = merged
            for (key, count) in Self.extractGroupCounts(from: snapshot.groups) {
                groupTotalCounts[key] = count
            }
            if let pageQuery {
                serverQuery = pageQuery.trimmingCharacters(in: .whitespacesAndNewlines)
            }
            if let pageSourceFilter {
                serverSourceFilter = pageSourceFilter
            }
        }
        total = max(snapshot.total, items.count)
        scannedAt = snapshot.scannedAt
        isScanning = snapshot.isScanning
        if !snapshot.sources.isEmpty || replacing {
            sources = snapshot.sources
        }
        if snapshot.items.isEmpty {
            serverHasMore = false
        } else if let explicit = snapshot.explicitHasMore {
            serverHasMore = explicit
        } else if items.count >= total {
            serverHasMore = false
        } else {
            serverHasMore = snapshot.hasMore
        }
        isUpdating = false
        rebuildCache()
        reconcileSelection()
    }

    mutating func markContinued(importID: String, sessionID: String) {
        guard let index = items.firstIndex(where: { $0.id == importID }) else { return }
        items[index].existingSessionID = ImportedWorkFormat.nonEmpty(sessionID)
    }

    mutating func clearIndex() {
        isUpdating = true
        items = []
        sources = []
        total = 0
        scannedAt = nil
        isScanning = false
        selectedID = nil
        serverHasMore = false
        serverQuery = ""
        serverSourceFilter = nil
        groupTotalCounts = [:]
        parsedDatesByTimestamp = [:]
        visibleLimit = pageSize
        isUpdating = false
        rebuildCache()
    }

    static func == (lhs: ImportListModel, rhs: ImportListModel) -> Bool {
        lhs.items == rhs.items
            && lhs.sources == rhs.sources
            && lhs.total == rhs.total
            && lhs.scannedAt == rhs.scannedAt
            && lhs.isScanning == rhs.isScanning
            && lhs.query == rhs.query
            && lhs.sourceFilter == rhs.sourceFilter
            && lhs.selectedID == rhs.selectedID
            && lhs.pageSize == rhs.pageSize
            && lhs.visibleLimit == rhs.visibleLimit
            && lhs.serverHasMore == rhs.serverHasMore
            && lhs.serverQuery == rhs.serverQuery
            && lhs.serverSourceFilter == rhs.serverSourceFilter
            && lhs.groupTotalCounts == rhs.groupTotalCounts
    }

    private mutating func reconcileSelection() {
        guard let current = selectedID else { return }
        if !cachedFilteredItems.contains(where: { $0.id == current }) {
            selectedID = nil
        }
    }

    private mutating func parsedDate(for raw: String?) -> Date? {
        guard let raw else { return nil }
        if let cached = parsedDatesByTimestamp[raw] {
            return cached
        }
        let parsed = TimestampFormatter.parse(raw)
        parsedDatesByTimestamp.updateValue(parsed, forKey: raw)
        return parsed
    }

    private mutating func rebuildCache() {
        let tokens = trimmedQuery
            .split(whereSeparator: \.isWhitespace)
            .map(String.init)
        var decorated: [(item: ImportedConversation, date: Date?)] = []
        decorated.reserveCapacity(items.count)
        for item in items {
            if let sourceFilter, item.source != sourceFilter {
                continue
            }
            if !tokens.isEmpty {
                let fields = [
                    item.title,
                    item.projectName,
                    item.project,
                    item.summary,
                    item.sourceDisplayName,
                    item.sourceID,
                ]
                let allMatch = tokens.allSatisfy { token in
                    fields.contains { $0.localizedStandardContains(token) }
                }
                if !allMatch { continue }
            }
            decorated.append((item, parsedDate(for: item.updatedAt)))
        }
        decorated.sort { lhs, rhs in
            if let comparison = Self.compareDatesDescending(lhs.date, rhs.date) {
                return comparison
            }
            let titleOrder = lhs.item.title.localizedCaseInsensitiveCompare(rhs.item.title)
            if titleOrder != .orderedSame { return titleOrder == .orderedAscending }
            return lhs.item.id < rhs.item.id
        }
        cachedFilteredItems = decorated.map(\.item)
        let serverCounts = isFiltering ? [:] : groupTotalCounts
        cachedGroups = Self.grouped(decorated, totalCounts: serverCounts)
        cachedGroupedDisplayItems = cachedGroups.flatMap(\.items)
        rebuildVisibleCache()
    }

    private mutating func rebuildVisibleCache() {
        let limit = max(pageSize, visibleLimit)
        cachedVisibleItems = Array(cachedGroupedDisplayItems.prefix(limit))
        cachedVisibleGroups = Self.sliceGroups(cachedGroups, limit: limit)
    }

    private static func groupKey(project: String, name: String) -> String {
        project.isEmpty ? "name:\(name)" : "path:\(project)"
    }

    private static func extractGroupCounts(from groups: [ImportedProjectGroup]) -> [String: Int] {
        var counts: [String: Int] = [:]
        for group in groups {
            if let totalCount = group.totalCount {
                counts[groupKey(project: group.project, name: group.name)] = totalCount
            }
        }
        return counts
    }

    private static func deduplicated(_ list: [ImportedConversation]) -> [ImportedConversation] {
        var result: [ImportedConversation] = []
        var indexByID: [String: Int] = [:]
        for item in list {
            if let existing = indexByID[item.id] {
                result[existing] = item
            } else {
                indexByID[item.id] = result.count
                result.append(item)
            }
        }
        return result
    }

    private static func grouped(
        _ sortedEntries: [(item: ImportedConversation, date: Date?)],
        totalCounts: [String: Int]
    ) -> [ImportedProjectGroup] {
        var bucketOrder: [String] = []
        var buckets: [String: [ImportedConversation]] = [:]
        var projects: [String: String] = [:]
        var names: [String: String] = [:]
        var newestDate: [String: Date] = [:]

        for entry in sortedEntries {
            let item = entry.item
            let key = groupKey(project: item.project, name: item.projectName)
            if buckets[key] == nil {
                bucketOrder.append(key)
                buckets[key] = []
                projects[key] = item.project
                names[key] = item.projectName
            }
            buckets[key, default: []].append(item)
            if let parsed = entry.date {
                if let current = newestDate[key] {
                    if parsed > current { newestDate[key] = parsed }
                } else {
                    newestDate[key] = parsed
                }
            }
        }

        return bucketOrder.sorted { lhs, rhs in
            if let comparison = compareDatesDescending(newestDate[lhs], newestDate[rhs]) {
                return comparison
            }
            let leftName = names[lhs] ?? lhs
            let rightName = names[rhs] ?? rhs
            let nameOrder = leftName.localizedCaseInsensitiveCompare(rightName)
            if nameOrder != .orderedSame { return nameOrder == .orderedAscending }
            return lhs < rhs
        }.map { key in
            ImportedProjectGroup(
                project: projects[key] ?? "",
                name: names[key],
                items: buckets[key] ?? [],
                totalCount: totalCounts[key]
            )
        }
    }

    private static func sliceGroups(_ groups: [ImportedProjectGroup], limit: Int) -> [ImportedProjectGroup] {
        guard limit > 0 else { return [] }
        var remaining = limit
        var result: [ImportedProjectGroup] = []
        for group in groups {
            guard remaining > 0 else { break }
            if group.items.count <= remaining {
                result.append(group)
                remaining -= group.items.count
            } else {
                result.append(ImportedProjectGroup(
                    project: group.project,
                    name: group.name,
                    items: Array(group.items.prefix(remaining)),
                    totalCount: group.totalCount
                ))
                remaining = 0
            }
        }
        return result
    }

    private static func compareDatesDescending(_ lhs: Date?, _ rhs: Date?) -> Bool? {
        switch (lhs, rhs) {
        case let (l?, r?):
            return l == r ? nil : l > r
        case (_?, nil):
            return true
        case (nil, _?):
            return false
        case (nil, nil):
            return nil
        }
    }
}

private enum ImportedWorkFormat {
    static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}
