import Foundation

// MARK: - Default environment mode

/// Preferred starting location for new sessions, exposed as `default_env_mode`.
enum ProjectEnvMode: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case copy
    case folder

    /// Resolves the initial mode for a new session. An explicit toggle always wins.
    static func resolved(
        explicit: ProjectEnvMode?,
        projectDefault: ProjectEnvMode?,
        fallback: ProjectEnvMode = .copy
    ) -> ProjectEnvMode {
        explicit ?? projectDefault ?? fallback
    }

    var usesOwnCopy: Bool {
        self == .copy
    }
}

/// Decodes `default_env_mode` kindly from `GET /api/project` payloads.
struct ProjectEnvDefaults: Decodable, Equatable, Sendable {
    var defaultEnvMode: ProjectEnvMode?

    enum CodingKeys: String, CodingKey {
        case defaultEnvMode = "default_env_mode"
    }

    init(defaultEnvMode: ProjectEnvMode? = nil) {
        self.defaultEnvMode = defaultEnvMode
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        defaultEnvMode = c.kindly(.defaultEnvMode)
    }
}

// MARK: - Project actions

/// Action entry from `t3.json` or read-only project file suggestions.
struct ProjectAction: Codable, Equatable, Identifiable, Sendable {
    enum Source: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case t3JSON = "t3.json"
        case packageJSON = "package.json"
        case makefile = "Makefile"
        case pyprojectTOML = "pyproject.toml"
        case packageSwift = "Package.swift"
        case unknown

        init(from decoder: Decoder) throws {
            let raw = (try? decoder.singleValueContainer().decode(String.self)) ?? ""
            self = Source(rawValue: raw) ?? .unknown
        }
    }

    struct Running: Codable, Equatable, Identifiable, Sendable {
        var pid: Int
        var startedAt: String
        var ports: [Int]
        var seconds: Int

        var id: String { "\(pid):\(startedAt)" }

        enum CodingKeys: String, CodingKey {
            case pid, ports, seconds
            case startedAt = "started_at"
        }

        init(pid: Int, startedAt: String = "", ports: [Int] = [], seconds: Int = 0) {
            self.pid = pid
            self.startedAt = startedAt
            self.ports = ports
            self.seconds = max(0, seconds)
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            pid = try c.decode(Int.self, forKey: .pid)
            startedAt = c.kindly(.startedAt) ?? ""
            ports = c.kindly(all: .ports)
            seconds = max(0, c.kindly(.seconds) ?? 0)
        }
    }

    enum TrustGate: Equatable, Sendable {
        case runDirectly
        case confirm(trustHash: String)
        case missingHash
    }

    let id: String
    var name: String
    var command: String
    var source: Source
    var trusted: Bool
    var trustHash: String
    var runOnCreate: Bool
    var isAsync: Bool
    var stopOnSettle: Bool
    var runOnSettle: Bool
    var previewURL: String?
    var autoOpenPreview: Bool
    var running: Running?

    enum CodingKeys: String, CodingKey {
        case id, name, command, source, trusted, running
        case trustHash = "trust_hash"
        case runOnCreate = "run_on_create"
        case isAsync = "async"
        case stopOnSettle = "stop_on_settle"
        case runOnSettle = "run_on_settle"
        case previewURL = "preview_url"
        case autoOpenPreview = "auto_open_preview"
    }

    init(
        id: String,
        name: String,
        command: String,
        source: Source = .t3JSON,
        trusted: Bool = false,
        trustHash: String = "",
        runOnCreate: Bool = false,
        isAsync: Bool = false,
        stopOnSettle: Bool = false,
        runOnSettle: Bool = false,
        previewURL: String? = nil,
        autoOpenPreview: Bool = false,
        running: Running? = nil
    ) {
        self.id = id
        self.name = name
        self.command = command
        self.source = source
        self.trusted = trusted
        self.trustHash = trustHash
        self.runOnCreate = runOnCreate
        self.isAsync = isAsync
        self.stopOnSettle = stopOnSettle
        self.runOnSettle = runOnSettle
        self.previewURL = Self.validatedPreviewURL(previewURL)?.absoluteString
        self.autoOpenPreview = autoOpenPreview
        self.running = running
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.kindly(.name) ?? id
        command = c.kindly(.command) ?? ""
        source = c.kindly(.source) ?? .unknown
        // Fail closed when trust state is absent or malformed.
        trusted = c.kindly(.trusted) ?? false
        trustHash = c.kindly(.trustHash) ?? ""
        runOnCreate = c.kindly(.runOnCreate) ?? false
        isAsync = c.kindly(.isAsync) ?? false
        stopOnSettle = c.kindly(.stopOnSettle) ?? false
        runOnSettle = c.kindly(.runOnSettle) ?? false
        let rawPreview: String? = c.kindly(.previewURL)
        previewURL = Self.validatedPreviewURL(rawPreview)?.absoluteString
        autoOpenPreview = c.kindly(.autoOpenPreview) ?? false
        running = c.kindly(.running)
    }

    var safePreviewURL: URL? {
        Self.validatedPreviewURL(previewURL)
    }

    var isRunning: Bool {
        running != nil
    }

    func requiresTrustConfirmation(approvedHash: String? = nil) -> Bool {
        guard !trustHash.isEmpty else { return true }
        if let approvedHash { return approvedHash != trustHash }
        return !trusted
    }

    func trustGate(approvedHash: String? = nil) -> TrustGate {
        guard !trustHash.isEmpty else { return .missingHash }
        return requiresTrustConfirmation(approvedHash: approvedHash)
            ? .confirm(trustHash: trustHash)
            : .runDirectly
    }

    /// Builds a run request without approving `trustHash` implicitly.
    func runRequest(
        path: String,
        sessionID: String? = nil,
        approvedTrustHash: String? = nil
    ) -> ProjectActionRunRequest {
        ProjectActionRunRequest(path: path, sessionID: sessionID, trustHash: approvedTrustHash)
    }

    /// Accepts only http:// or https:// URLs with a host, no credentials, no backslashes in
    /// the authority, and no whitespace or control characters.
    static func validatedPreviewURL(_ raw: String?) -> URL? {
        guard let raw else { return nil }
        let cleaned = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !cleaned.isEmpty,
              !cleaned.unicodeScalars.contains(where: {
                  $0.value < 0x20 || $0.value == 0x7f || CharacterSet.whitespacesAndNewlines.contains($0)
              }),
              let schemeRange = cleaned.range(of: "://") else {
            return nil
        }
        let afterScheme = cleaned[schemeRange.upperBound...]
        let authorityEnd = afterScheme.firstIndex(where: { $0 == "/" || $0 == "?" || $0 == "#" }) ?? afterScheme.endIndex
        let authority = afterScheme[..<authorityEnd]
        guard !authority.contains("\\"),
              let components = URLComponents(string: cleaned),
              let scheme = components.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = components.host,
              !host.isEmpty,
              components.user == nil,
              components.password == nil,
              let url = components.url else {
            return nil
        }
        if let port = components.port, !(1...65535).contains(port) {
            return nil
        }
        return url
    }
}

/// Answer from `GET /api/project/actions?path=`.
struct ProjectActionsResponse: Decodable, Equatable, Sendable {
    enum Source: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case t3JSON = "t3.json"
        case suggested
        case unknown

        init(from decoder: Decoder) throws {
            let raw = (try? decoder.singleValueContainer().decode(String.self)) ?? ""
            self = Source(rawValue: raw) ?? .unknown
        }
    }

    static let maxActions = 50
    static let searchThreshold = 12

    var source: Source
    var actions: [ProjectAction]
    var warnings: [String]
    var defaultEnvMode: ProjectEnvMode?

    enum CodingKeys: String, CodingKey {
        case source, actions, warnings
        case defaultEnvMode = "default_env_mode"
    }

    init(
        source: Source = .suggested,
        actions: [ProjectAction] = [],
        warnings: [String] = [],
        defaultEnvMode: ProjectEnvMode? = nil
    ) {
        self.source = source
        self.actions = Array(actions.prefix(Self.maxActions))
        self.warnings = warnings
        self.defaultEnvMode = defaultEnvMode
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        source = c.kindly(.source) ?? .suggested
        actions = Array(c.kindly(all: .actions).prefix(Self.maxActions))
        warnings = c.kindly(all: .warnings)
        defaultEnvMode = c.kindly(.defaultEnvMode)
    }

    var sourceLabel: String {
        source == .t3JSON ? Copy.Actions.fromT3 : Copy.Actions.suggested
    }

    var showsSearch: Bool {
        actions.count > Self.searchThreshold
    }

    func filtered(query: String) -> [ProjectAction] {
        let trimmed = query.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return actions }
        return actions.filter {
            $0.name.localizedCaseInsensitiveContains(trimmed)
                || $0.command.localizedCaseInsensitiveContains(trimmed)
        }
    }
}

/// Result of loading project actions while handling older helpers (404).
struct ProjectActionsResult: Equatable, Sendable {
    var response: ProjectActionsResponse?
    var isSupported: Bool
}

/// Body sent to `POST /api/project/actions` (Mac only). Writes `t3.json` without trusting.
struct ProjectActionCreateRequest: Encodable, Equatable, Sendable {
    var path: String
    var name: String
    var command: String
    var previewURL: String?
    var runOnCreate: Bool
    var isAsync: Bool
    var stopOnSettle: Bool
    var runOnSettle: Bool

    enum CodingKeys: String, CodingKey {
        case path, name, command
        case previewURL = "preview_url"
        case runOnCreate = "run_on_create"
        case isAsync = "async"
        case stopOnSettle = "stop_on_settle"
        case runOnSettle = "run_on_settle"
    }

    init(
        path: String,
        name: String,
        command: String,
        previewURL: String? = nil,
        runOnCreate: Bool = false,
        isAsync: Bool = false,
        stopOnSettle: Bool = false,
        runOnSettle: Bool = false
    ) {
        self.path = path
        self.name = name
        self.command = command
        self.previewURL = previewURL
        self.runOnCreate = runOnCreate
        self.isAsync = isAsync
        self.stopOnSettle = stopOnSettle
        self.runOnSettle = runOnSettle
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(path, forKey: .path)
        try c.encode(name, forKey: .name)
        try c.encode(command, forKey: .command)
        try c.encodeIfPresent(previewURL, forKey: .previewURL)
        try c.encode(runOnCreate, forKey: .runOnCreate)
        try c.encode(isAsync, forKey: .isAsync)
        try c.encode(stopOnSettle, forKey: .stopOnSettle)
        try c.encode(runOnSettle, forKey: .runOnSettle)
    }
}

/// Body sent to `POST /api/project/actions/{id}/run`.
struct ProjectActionRunRequest: Encodable, Equatable, Sendable {
    var path: String
    var sessionID: String?
    var trustHash: String?

    enum CodingKeys: String, CodingKey {
        case path
        case sessionID = "session_id"
        case trustHash = "trust_hash"
    }

    init(path: String, sessionID: String? = nil, trustHash: String? = nil) {
        self.path = path
        self.sessionID = sessionID
        self.trustHash = trustHash
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(path, forKey: .path)
        try c.encodeIfPresent(sessionID, forKey: .sessionID)
        try c.encodeIfPresent(trustHash, forKey: .trustHash)
    }
}

/// Response from `POST /api/project/actions/{id}/run`.
struct ProjectActionRunResponse: Decodable, Equatable, Sendable {
    var action: ProjectAction?
    var running: ProjectAction.Running?
    var terminalID: String?
    var exitCode: Int?
    var line: String

    enum CodingKeys: String, CodingKey {
        case action, running, line, output
        case terminalID = "terminal_id"
        case exitCode = "exit_code"
    }

    init(
        action: ProjectAction? = nil,
        running: ProjectAction.Running? = nil,
        terminalID: String? = nil,
        exitCode: Int? = nil,
        line: String = ""
    ) {
        self.action = action
        self.running = running
        self.terminalID = terminalID
        self.exitCode = exitCode
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        action = c.kindly(.action)
        running = c.kindly(.running)
        terminalID = c.kindly(.terminalID)
        exitCode = c.kindly(.exitCode)
        line = c.kindly(.line) ?? c.kindly(.output) ?? ""
    }
}

// MARK: - Disk space

/// One package or build folder reported by `GET /api/project/space?path=`.
struct ProjectSpaceFolder: Codable, Equatable, Identifiable, Sendable {
    var copy: String
    var path: String
    var bytes: Int64
    var safe: Bool

    /// Identifier scoped to its copy folder for cache-clearing requests.
    var id: String {
        copy.isEmpty ? path : "\(copy)/\(path)"
    }

    var isValidClearTarget: Bool {
        Self.isValidPath(path) && Self.isValidCopyName(copy)
    }

    enum CodingKeys: CodingKey { case copy, path, bytes, safe }

    init(copy: String, path: String, bytes: Int64 = 0, safe: Bool = false) {
        self.copy = copy
        self.path = path
        self.bytes = max(0, bytes)
        self.safe = safe
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawPath = try c.decode(String.self, forKey: .path)
        guard Self.isValidPath(rawPath) else {
            throw DecodingError.dataCorruptedError(
                forKey: .path,
                in: c,
                debugDescription: "Space folder path must be relative and must not be empty, '.', or '..'."
            )
        }
        let rawCopy = c.kindly(.copy) ?? ""
        guard Self.isValidCopyName(rawCopy) else {
            throw DecodingError.dataCorruptedError(
                forKey: .copy,
                in: c,
                debugDescription: "Space folder requires a valid copy name."
            )
        }
        copy = rawCopy
        path = rawPath
        bytes = max(0, c.kindly(.bytes) ?? 0)
        // Fail closed when safety flag is omitted.
        safe = c.kindly(.safe) ?? false
    }

    static func isValidPath(_ path: String) -> Bool {
        let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              !path.hasPrefix("/"),
              !trimmed.hasPrefix("/"),
              trimmed != ".",
              trimmed != "..",
              !path.contains("\\"),
              !path.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7f }) else {
            return false
        }
        let segments = path.split(separator: "/", omittingEmptySubsequences: false)
        guard segments.contains(where: { !$0.isEmpty }) else { return false }
        return !segments.contains(where: { $0 == "." || $0 == ".." })
    }

    static func isValidCopyName(_ copy: String) -> Bool {
        let trimmed = copy.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty
            && trimmed != "."
            && trimmed != ".."
            && !copy.contains("/")
            && !copy.contains("\\")
            && !copy.contains("..")
            && !copy.unicodeScalars.contains(where: { $0.value < 0x20 || $0.value == 0x7f })
    }

    var formattedSize: String {
        ProjectSpace.formatDecimalSize(bytes)
    }
}

/// Disk space summary for a project's session copies from `GET /api/project/space?path=`.
struct ProjectSpace: Decodable, Equatable, Sendable {
    static let topFolderLimit = 10

    var copyCount: Int
    var totalBytes: Int64
    var clearableBytes: Int64
    var folders: [ProjectSpaceFolder]

    enum CodingKeys: String, CodingKey {
        case folders
        case copyCount = "copy_count"
        case totalBytes = "total_bytes"
        case clearableBytes = "clearable_bytes"
    }

    init(copyCount: Int = 0, totalBytes: Int64 = 0, clearableBytes: Int64 = 0, folders: [ProjectSpaceFolder] = []) {
        self.copyCount = max(0, copyCount)
        self.totalBytes = max(0, totalBytes)
        self.clearableBytes = max(0, clearableBytes)
        self.folders = folders
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        copyCount = max(0, c.kindly(.copyCount) ?? 0)
        totalBytes = max(0, c.kindly(.totalBytes) ?? 0)
        clearableBytes = max(0, c.kindly(.clearableBytes) ?? 0)
        folders = c.kindly(all: .folders)
    }

    /// Formats byte counts in decimal GB/MB (base 1,000,000,000), matching Finder.
    static func formatDecimalSize(_ bytes: Int64) -> String {
        let clamped = max(0, bytes)
        guard clamped > 0 else { return Copy.Screen.labelGb2 }
        let gb = Double(clamped) / 1_000_000_000.0
        if gb >= 0.1 {
            return MemoryWords.gigabytes(gb)
        }
        let mb = Double(clamped) / 1_000_000.0
        if mb >= 1 {
            return Copy.Screen.labelMb("\(MemoryWords.number(mb))")
        }
        return Copy.Screen.labelMb2
    }

    var formattedTotal: String {
        Self.formatDecimalSize(totalBytes)
    }

    var formattedClearable: String {
        Self.formatDecimalSize(clearableBytes)
    }

    var summaryLine: String {
        copyCount == 0 ? Copy.Space.empty : Copy.Space.summary(copyCount, formattedTotal)
    }

    var clearableLine: String? {
        clearableBytes > 0 ? Copy.Space.clearable(formattedClearable) : nil
    }

    var clearConfirmationTitle: String {
        Copy.Space.clearAsk(formattedClearable, copyCount)
    }

    var safeFolders: [ProjectSpaceFolder] {
        folders.filter(\.safe)
    }

    var sortedFolders: [ProjectSpaceFolder] {
        folders.sorted { lhs, rhs in
            if lhs.bytes != rhs.bytes { return lhs.bytes > rhs.bytes }
            return lhs.id < rhs.id
        }
    }

    var topFolders: [ProjectSpaceFolder] {
        Array(sortedFolders.prefix(Self.topFolderLimit))
    }

    var extraFolderCount: Int {
        max(0, folders.count - Self.topFolderLimit)
    }

    var moreFoldersLine: String? {
        extraFolderCount > 0 ? Copy.Space.andMore(extraFolderCount) : nil
    }

    /// Returns a clear request only after explicit confirmation and only for valid folders marked safe.
    func clearRequest(path: String, confirmed: Bool) -> ProjectSpaceClearRequest? {
        guard confirmed else { return nil }
        let targets = safeFolders.filter(\.isValidClearTarget).map(\.id)
        guard !targets.isEmpty else { return nil }
        return ProjectSpaceClearRequest(path: path, folders: targets, confirm: true)
    }
}

/// Result of loading copy space while handling older helpers (404).
struct ProjectSpaceResult: Equatable, Sendable {
    var space: ProjectSpace?
    var isSupported: Bool
}

/// Body sent to `POST /api/project/space/clear`.
struct ProjectSpaceClearRequest: Encodable, Equatable, Sendable {
    var path: String
    var folders: [String]
    var confirm: Bool

    init(path: String, folders: [String], confirm: Bool) {
        self.path = path
        self.folders = folders
        self.confirm = confirm
    }
}

/// Response from `POST /api/project/space/clear`.
struct ProjectSpaceClearResponse: Decodable, Equatable, Sendable {
    struct RefusedFolder: Decodable, Equatable, Sendable {
        var folder: String
        var reason: String

        enum CodingKeys: CodingKey { case folder, reason }

        init(folder: String, reason: String) {
            self.folder = folder
            self.reason = reason
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            folder = c.kindly(.folder) ?? ""
            reason = c.kindly(.reason) ?? ""
        }
    }

    var freedBytes: Int64
    var cleared: [String]
    var refused: [RefusedFolder]
    var skipped: [String]
    var line: String

    enum CodingKeys: String, CodingKey {
        case cleared, refused, skipped, line
        case freedBytes = "freed_bytes"
    }

    init(
        freedBytes: Int64 = 0,
        cleared: [String] = [],
        refused: [RefusedFolder] = [],
        skipped: [String] = [],
        line: String = ""
    ) {
        self.freedBytes = max(0, freedBytes)
        self.cleared = cleared
        self.refused = refused
        self.skipped = skipped
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        freedBytes = max(0, c.kindly(.freedBytes) ?? 0)
        cleared = c.kindly(all: .cleared)
        refused = c.kindly(all: .refused)
        skipped = c.kindly(all: .skipped)
        line = c.kindly(.line) ?? ""
    }

    var formattedFreed: String {
        ProjectSpace.formatDecimalSize(freedBytes)
    }
}
