import Foundation

// MARK: - Suggested folders and starters

/// A folder offered on first start from `GET /api/workspaces/suggested`.
struct SuggestedFolder: Codable, Identifiable, Equatable, Hashable, Sendable {
    enum Kind: String, Codable, Equatable, Hashable, Sendable {
        case web
        case code
        case docs
        case empty
        case other
    }

    enum Source: String, Codable, Equatable, Hashable, Sendable {
        case session
        case recent
    }

    var id: String { path }
    let path: String
    let name: String
    let shortPath: String
    let hasGit: Bool
    let openFiles: Int?
    let kind: Kind
    let updatedAt: String
    let source: Source

    enum CodingKeys: String, CodingKey {
        case path, name, kind, source
        case shortPath = "short_path"
        case hasGit = "has_git"
        case openFiles = "open_files"
        case updatedAt = "updated_at"
    }

    init(
        path: String,
        name: String? = nil,
        shortPath: String? = nil,
        hasGit: Bool = false,
        openFiles: Int? = nil,
        kind: Kind = .other,
        updatedAt: String = "",
        source: Source = .recent
    ) {
        self.path = path
        let fallbackName = PathWords.name(path)
        self.name = (name?.isEmpty == false) ? name! : fallbackName
        let fallbackShort = PathWords.short(path)
        self.shortPath = (shortPath?.isEmpty == false) ? shortPath! : fallbackShort
        self.hasGit = hasGit
        self.openFiles = openFiles
        self.kind = kind
        self.updatedAt = updatedAt
        self.source = source
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        let rawName: String? = c.kindly(.name)
        name = (rawName?.isEmpty == false) ? rawName! : PathWords.name(path)
        let rawShort: String? = c.kindly(.shortPath)
        shortPath = (rawShort?.isEmpty == false) ? rawShort! : PathWords.short(path)
        hasGit = c.kindly(.hasGit) ?? false
        openFiles = c.kindly(.openFiles)
        let rawKind: String? = c.kindly(.kind)
        kind = rawKind.flatMap(Kind.init(rawValue:)) ?? .other
        updatedAt = c.kindly(.updatedAt) ?? ""
        let rawSource: String? = c.kindly(.source)
        source = rawSource.flatMap(Source.init(rawValue:)) ?? .recent
    }
}

struct SuggestedFoldersResponse: Codable, Equatable, Sendable {
    let folders: [SuggestedFolder]
    let looking: Bool

    enum CodingKeys: String, CodingKey {
        case folders, looking
    }

    init(folders: [SuggestedFolder] = [], looking: Bool = false) {
        self.folders = folders
        self.looking = looking
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        folders = c.kindly(all: .folders)
        looking = c.kindly(.looking) ?? false
    }
}

/// One tappable starter sentence tailored to a chosen folder.
struct FolderStarter: Codable, Identifiable, Equatable, Hashable, Sendable {
    let id: String
    let label: String
    let prompt: String
    let mode: AgentMode

    enum CodingKeys: String, CodingKey {
        case id, label, prompt, mode
    }

    init(id: String, label: String, prompt: String, mode: AgentMode = .ask) {
        self.id = id
        self.label = label
        self.prompt = prompt
        self.mode = mode
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty starter id.")
        }
        let rawLabel = try c.decode(String.self, forKey: .label).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawLabel.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .label, in: c, debugDescription: "Empty starter label.")
        }
        let rawPrompt = try c.decode(String.self, forKey: .prompt).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawPrompt.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .prompt, in: c, debugDescription: "Empty starter prompt.")
        }
        id = rawID
        label = rawLabel
        prompt = rawPrompt
        let rawMode: String? = c.kindly(.mode)
        mode = rawMode == AgentMode.agent.rawValue ? .agent : .ask
    }
}

struct FolderStartersResponse: Codable, Equatable, Sendable {
    let path: String
    let hasGit: Bool
    let openFiles: Int
    let hasChecks: Bool
    let kind: SuggestedFolder.Kind
    let starters: [FolderStarter]

    enum CodingKeys: String, CodingKey {
        case path, kind, starters
        case hasGit = "has_git"
        case openFiles = "open_files"
        case hasChecks = "has_checks"
    }

    init(
        path: String = "",
        hasGit: Bool = false,
        openFiles: Int = 0,
        hasChecks: Bool = false,
        kind: SuggestedFolder.Kind = .other,
        starters: [FolderStarter] = []
    ) {
        self.path = path
        self.hasGit = hasGit
        self.openFiles = openFiles
        self.hasChecks = hasChecks
        self.kind = kind
        self.starters = starters
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = c.kindly(.path) ?? ""
        hasGit = c.kindly(.hasGit) ?? false
        openFiles = c.kindly(.openFiles) ?? 0
        hasChecks = c.kindly(.hasChecks) ?? false
        let rawKind: String? = c.kindly(.kind)
        kind = rawKind.flatMap(SuggestedFolder.Kind.init(rawValue:)) ?? .other
        starters = c.kindly(all: .starters)
    }
}

// MARK: - Download estimate

/// Pre-download size in decimal Finder GB (1e9, matching `localmodels/words.py`) and a 10 to 50 MB
/// per second time estimate shown until live download telemetry arrives.
struct DownloadEstimate: Equatable, Sendable {
    static let gigabyte: Double = 1_000_000_000
    static let slowBytesPerSecond: Double = 10_000_000
    static let fastBytesPerSecond: Double = 50_000_000

    let bytes: Int64
    let sizeText: String
    /// Nil when `bytes <= 0` or when the whole range finishes under one minute.
    let minMinutes: Int?
    let maxMinutes: Int?

    var isUnderOneMinute: Bool {
        bytes > 0 && minMinutes == nil && maxMinutes == nil
    }

    init(bytes: Int64) {
        let clamped = max(0, bytes)
        self.bytes = clamped
        self.sizeText = Self.sizeText(bytes: clamped)
        if clamped <= 0 {
            minMinutes = nil
            maxMinutes = nil
        } else {
            let fastSeconds = Double(clamped) / Self.fastBytesPerSecond
            let slowSeconds = Double(clamped) / Self.slowBytesPerSecond
            if slowSeconds < 60 {
                minMinutes = nil
                maxMinutes = nil
            } else {
                let low = max(1, Int((fastSeconds / 60).rounded()))
                let high = max(low, Int((slowSeconds / 60).rounded()))
                minMinutes = low
                maxMinutes = high
            }
        }
    }

    /// Includes `helper_bytes` because the helper fetches the model and its helper together.
    init(offer: ModelOffer) {
        self.init(bytes: offer.sizeBytes + max(0, offer.helperBytes ?? 0))
    }

    static func sizeText(bytes: Int64) -> String {
        guard bytes > 0 else { return "" }
        let value = Double(bytes) / gigabyte
        let formatted = value < 99.95
            ? value.formatted(.number.precision(.fractionLength(1...1)).locale(AppLanguage.locale))
            : value.formatted(.number.precision(.fractionLength(0...0)).locale(AppLanguage.locale))
        return Copy.Screen.labelGb("\(formatted)")
    }

    var subtitle: String { subtitle(on: .this) }

    func subtitle(on device: AgentInfo.Device) -> String {
        guard !sizeText.isEmpty else { return "" }
        if isUnderOneMinute {
            return Copy.FirstStart.suggestedModelUnderMinute(size: sizeText, on: device)
        }
        guard let minMinutes, let maxMinutes else { return "" }
        return Copy.FirstStart.suggestedModel(size: sizeText, minMinutes: minMinutes, maxMinutes: maxMinutes, on: device)
    }
}

// MARK: - Suggested model row

/// Resolved first-start row for the suggested free model on this Mac.
enum SuggestedModelRow: Equatable, Sendable {
    case offer(
        offer: ModelOffer,
        displayName: String,
        subtitle: String,
        estimate: DownloadEstimate,
        action: OfferAction?
    )
    case unavailable(line: String)

    static func make(
        offers: [ModelOffer],
        line: String? = nil,
        error: Error? = nil,
        device: AgentInfo.Device = .this
    ) -> SuggestedModelRow {
        if let first = offers.first(where: {
            $0.fit != .no && GetModelRow.defaultVariant(for: $0).fit != .no
        }) {
            let estimate = DownloadEstimate(offer: first)
            let roomLine = first.roomLine?.trimmingCharacters(in: .whitespacesAndNewlines)
            if let roomLine, !roomLine.isEmpty {
                return .offer(
                    offer: first,
                    displayName: first.displayName,
                    subtitle: roomLine,
                    estimate: estimate,
                    action: nil
                )
            }
            let variant = GetModelRow.defaultVariant(for: first)
            if first.gated {
                let gatedLine = first.gatedLine?.trimmingCharacters(in: .whitespacesAndNewlines)
                let subtitle = (gatedLine?.isEmpty == false) ? gatedLine! : Copy.Models.gatedLine
                let action = GetModelRow.pageURL(for: first, variant: variant).map { OfferAction.openPage($0) }
                return .offer(
                    offer: first,
                    displayName: first.displayName,
                    subtitle: subtitle,
                    estimate: estimate,
                    action: action
                )
            }
            let targetVariant = variant.variant.isEmpty ? nil : variant.variant
            let estimateSubtitle = estimate.subtitle(on: device)
            let subtitle = estimateSubtitle.isEmpty ? (first.note ?? "") : estimateSubtitle
            return .offer(
                offer: first,
                displayName: first.displayName,
                subtitle: subtitle,
                estimate: estimate,
                action: .get(repo: variant.repo, variant: targetVariant)
            )
        }

        if let error {
            return .unavailable(line: unavailableLine(for: error, device: device))
        }
        if let trimmed = line?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty {
            return .unavailable(line: trimmed)
        }
        return .unavailable(line: Copy.FirstStart.noSuggestedModels(on: device))
    }

    static func isLocalEngineUnavailable(_ error: Error) -> Bool {
        (error as? APIError)?.statusCode == 409
    }

    private static func unavailableLine(for error: Error, device: AgentInfo.Device) -> String {
        if let apiError = error as? APIError {
            switch apiError {
            case let .serverError(statusCode, message):
                let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty { return trimmed }
                if statusCode == 409 { return Copy.FirstStart.localModelsUnavailable(on: device) }
            case let .refused(message, _):
                let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
                return trimmed.isEmpty ? Copy.FirstStart.localModelsUnavailable(on: device) : trimmed
            default:
                break
            }
        }
        let fallback = error.localizedDescription.trimmingCharacters(in: .whitespacesAndNewlines)
        return fallback.isEmpty ? Copy.FirstStart.localModelsUnavailable(on: device) : fallback
    }
}

// MARK: - Queued start

/// Holds a first task while a selected model downloads, keeping the full draft intact across pause,
/// edits, failure, cancellation, and arrival of the real model ID.
struct QueuedStart: Equatable, Sendable {
    struct Draft: Equatable, Sendable {
        var folder: String
        var mode: AgentMode
        var text: String
        var pictures: [String]
        var ownCopy: Bool
        var repositories: SessionRepositories
        var sandbox: SandboxPolicy
        var effort: ReasoningEffort
        var contextLength: Int
        var approvesAll: Bool
        var isFast = false

        init(
            folder: String,
            mode: AgentMode = .agent,
            text: String,
            pictures: [String] = [],
            ownCopy: Bool = false,
            repositories: SessionRepositories = .init(),
            sandbox: SandboxPolicy = .workspace,
            effort: ReasoningEffort = .medium,
            contextLength: Int = 0,
            approvesAll: Bool = false,
            isFast: Bool = false
        ) {
            self.folder = folder
            self.mode = mode
            self.text = text
            self.pictures = pictures
            self.ownCopy = ownCopy
            self.repositories = repositories
            self.sandbox = sandbox
            self.effort = effort
            self.contextLength = contextLength
            self.approvesAll = approvesAll
            self.isFast = isFast
        }

        var hasContent: Bool {
            !pictures.isEmpty || !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        }
    }

    enum ArmResult: Equatable, Sendable {
        case armed(QueuedStart)
        case needsKeyReview
        case emptyDraft
        case unavailableDownload
    }

    enum Status: Equatable, Sendable {
        case waiting
        case paused
        case readyToStart(modelID: String)
        case cancelled(reason: String)
    }

    /// Empty where nobody could work yet. Then it starts with the first who can.
    let downloadID: String
    let repo: String
    let variant: String
    let modelName: String
    let draft: Draft
    private(set) var status: Status = .waiting

    var waitsForAnybody: Bool { downloadID.isEmpty }

    var isArmed: Bool {
        status == .waiting
    }

    var isPaused: Bool {
        status == .paused
    }

    var shouldKeepWatchingModels: Bool {
        status == .waiting || status == .paused
    }

    var statusLine: String {
        switch status {
        case .waiting, .readyToStart:
            return waitsForAnybody ? Copy.StartPage.startsWithAnybody : Copy.FirstStart.startsWhenReady(modelName)
        case .paused:
            return Copy.FirstStart.waitingForDownload(modelName)
        case let .cancelled(reason):
            return reason
        }
    }

    init(
        downloadID: String,
        repo: String,
        variant: String = "",
        modelName: String,
        draft: Draft,
        status: Status = .waiting
    ) {
        self.downloadID = downloadID
        self.repo = repo
        self.variant = variant
        self.modelName = modelName
        self.draft = draft
        self.status = status
    }

    /// Every mode checks the draft for keys before queuing it.
    @MainActor
    static func arm(
        download: ModelDownload,
        draft: Draft,
        keys: KeyWatch
    ) -> ArmResult {
        guard draft.hasContent, !draft.folder.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return .emptyDraft
        }
        guard download.helperOf?.isEmpty != false,
              download.state != .failed,
              download.state != .cancelled else {
            return .unavailableDownload
        }
        let initialStatus: Status = (download.state == .paused || download.state == .offline) ? .paused : .waiting
        guard keys.maySend(draft.text) else {
            return .needsKeyReview
        }
        return .armed(QueuedStart(
            downloadID: download.id,
            repo: download.repo,
            variant: download.variant,
            modelName: download.displayName,
            draft: draft,
            status: initialStatus
        ))
    }

    /// The same while nobody can work yet.
    @MainActor
    static func arm(draft: Draft, keys: KeyWatch) -> ArmResult {
        guard draft.hasContent, !draft.folder.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return .emptyDraft }
        guard keys.maySend(draft.text) else { return .needsKeyReview }
        return .armed(QueuedStart(downloadID: "", repo: "", modelName: "", draft: draft))
    }

    /// Disarms when the draft or chosen worker changes while keeping the user's edits intact.
    func shouldDisarm(draft currentDraft: Draft, selectedWorker: Worker?) -> Bool {
        if currentDraft != draft { return true }
        guard let selectedWorker, !waitsForAnybody else { return false }
        return !selectedWorker.isLocal || selectedWorker.modelID != "download:\(downloadID)"
    }

    /// Updates status against live downloads and refreshed models, refusing to start on
    /// `"download:<id>"`, empty IDs, or models that are not eligible. Once cancelled, stays
    /// cancelled across later polls.
    @discardableResult
    mutating func update(
        downloads: [ModelDownload],
        cancelledDownloadIDs: Set<String> = [],
        models: [ModelInfo],
        hasLoadedDownloads: Bool = false,
        hasLoadedModels: Bool = false
    ) -> Status {
        if case .cancelled = status {
            return status
        }
        if waitsForAnybody { return status }
        if cancelledDownloadIDs.contains(downloadID) {
            status = .cancelled(reason: Copy.FirstStart.notStartedDownloadFailed(modelName))
            return status
        }
        guard let download = downloads.first(where: { $0.id == downloadID }) else {
            if hasLoadedDownloads {
                status = .cancelled(reason: Copy.FirstStart.notStartedDownloadFailed(modelName))
            } else {
                status = .waiting
            }
            return status
        }
        switch download.state {
        case .waiting, .running, .checking:
            status = .waiting
        case .paused, .offline:
            status = .paused
        case .failed, .cancelled:
            status = .cancelled(reason: Copy.FirstStart.notStartedDownloadFailed(modelName))
        case .done:
            let trimmedID = download.modelID?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            guard !trimmedID.isEmpty else {
                if hasLoadedModels {
                    status = .cancelled(reason: Copy.FirstStart.notStartedDownloadFailed(modelName))
                } else {
                    status = .waiting
                }
                return status
            }
            guard FirstStartState.isEligibleModelID(trimmedID) else {
                status = .waiting
                return status
            }
            guard let arrivedModel = models.first(where: { $0.id == trimmedID }) else {
                status = .waiting
                return status
            }
            if FirstStartState.isEligibleLocalModel(arrivedModel) {
                status = .readyToStart(modelID: trimmedID)
            } else if arrivedModel.state == .loading || arrivedModel.state == .downloading {
                status = .waiting
            } else {
                let rawLine = arrivedModel.line?.trimmingCharacters(in: .whitespacesAndNewlines)
                let reason = (rawLine?.isEmpty == false)
                    ? rawLine!
                    : Copy.FirstStart.notStartedDownloadFailed(modelName)
                status = .cancelled(reason: reason)
            }
        }
        return status
    }

    var startWorker: Worker? {
        guard case let .readyToStart(modelID) = status,
              FirstStartState.isEligibleModelID(modelID) else {
            return nil
        }
        return Worker(modelID: modelID)
    }
}

// MARK: - Ready summary

/// Shared readiness counts for Sidebar and PairView using only ready agents and eligible models.
struct MacReadySummary: Equatable, Sendable {
    struct PairRow: Equatable, Sendable {
        let title: String
        let note: String
        let isReady: Bool
    }

    let readyAgents: [AgentInfo]
    let readyModels: [ModelInfo]

    var readyAgentCount: Int { readyAgents.count }
    var readyModelCount: Int { readyModels.count }
    var isReady: Bool { readyAgentCount > 0 || readyModelCount > 0 }

    init(agents: [AgentInfo], models: [ModelInfo]) {
        readyAgents = agents.filter { $0.state == .ready }
        readyModels = models.filter(FirstStartState.isEligibleLocalModel)
    }

    var sidebarSubtitle: String {
        switch readyAgentCount {
        case 0:
            return readyModelCount > 0
                ? Copy.FirstStart.modelsReady(readyModelCount)
                : Copy.FirstStart.noAgentOrModel
        case 1:
            return Copy.FirstStart.agentReady(readyAgents[0].name)
        default:
            return Copy.FirstStart.agentsReady(readyAgentCount)
        }
    }

    /// Below the name of the Mac while no model is loaded. Whoever works with a plan is missing nothing, so what is ready stands
    /// there. That nothing is, only once it is certain.
    func line(isCertain: Bool) -> String? { isReady || isCertain ? sidebarSubtitle : nil }

    var pairRow: PairRow {
        guard isReady else {
            return PairRow(
                title: Copy.FirstStart.pairNotReadyTitle,
                note: Copy.FirstStart.pairNotReadyNote,
                isReady: false
            )
        }
        var parts: [String] = []
        if readyAgentCount > 0 {
            parts.append(Copy.FirstStart.agentsReady(readyAgentCount))
        }
        if readyModelCount > 0 {
            parts.append(Copy.FirstStart.modelsReady(readyModelCount))
        }
        return PairRow(
            title: Copy.FirstStart.pairReadyTitle,
            note: parts.joined(separator: ", "),
            isReady: true
        )
    }
}

// MARK: - Permission hints

/// Pre-prompt sentences shown beside controls before macOS or iOS raises a permission dialog.
enum PermissionHint: CaseIterable, Equatable, Hashable, Sendable {
    case macFolders
    case macDrives
    case macLocalNetwork
    case iosCamera
    case iosLocalNetwork

    var text: String {
        switch self {
        case .macFolders:
            return Copy.FirstStart.macFoldersHint
        case .macDrives:
            return Copy.FirstStart.macDrivesHint
        case .macLocalNetwork:
            return Copy.FirstStart.macLocalNetworkHint
        case .iosCamera:
            return Copy.FirstStart.iosCameraHint
        case .iosLocalNetwork:
            return Copy.FirstStart.iosLocalNetworkHint
        }
    }
}

// MARK: - First start state rules

enum FirstStartState {
    enum Primary: Equatable {
        case agent(String), model, folder, start

        static func choose(agents: [AgentInfo], hasWorker: Bool, hasFolder: Bool) -> Self {
            if hasWorker { return hasFolder ? .start : .folder }
            if let agent = agents.first(where: { $0.state == .signedOut && $0.help() != nil }) {
                return .agent(agent.id)
            }
            return .model
        }
    }

    enum Layout: Equatable, Sendable {
        case loading
        case fullSetup
        case returning
    }

    static let agentPriority = ["claude", "codex", "antigravity"]
    static let maxFolders = 200
    static let visibleFolderCount = 3

    static func isEligibleModelID(_ id: String) -> Bool {
        !id.isEmpty && !id.hasPrefix("download:")
    }

    static func isEligibleLocalModel(_ model: ModelInfo) -> Bool {
        isEligibleModelID(model.id)
            && (model.state == .loaded || (model.state == .ready && model.fitsInMemory))
    }

    static func hasEligibleWorker(agents: [AgentInfo], models: [ModelInfo]) -> Bool {
        agents.contains(where: { $0.state == .ready })
            || models.contains(where: isEligibleLocalModel)
    }

    /// Waits for the first sessions/status response so returning users never see an empty-Mac flash.
    static func layout(
        hasLoaded: Bool,
        sessions: [SessionSummary],
        agents: [AgentInfo],
        models: [ModelInfo]
    ) -> Layout {
        guard hasLoaded else { return .loading }
        if !sessions.isEmpty && hasEligibleWorker(agents: agents, models: models) {
            return .returning
        }
        return .fullSetup
    }

    /// Unified default worker priority shared across Mac and iPhone:
    /// 1. Last session's worker if still usable
    /// 2. Currently `.loaded` local model
    /// 3. First ready agent (`claude`, `codex`, `antigravity`, then any other ready agent)
    /// 4. Default, last-used, or first `.ready` fitting local model
    /// 5. `nil`
    static func suggestedWorker(
        sessions: [SessionSummary],
        agents: [AgentInfo],
        models: [ModelInfo],
        defaultModelID: String? = nil
    ) -> Worker? {
        let eligibleModels = models.filter(isEligibleLocalModel)
        let usableModels = eligibleModels.filter { $0.state == .loaded || $0.fitsInMemory }
        let readyAgents = agents.filter { $0.state == .ready }
        let sortedSessions = sessions.sorted { $0.updatedAt > $1.updatedAt }

        if let last = sortedSessions.first?.worker {
            if last.isLocal {
                if usableModels.contains(where: { $0.id == last.modelID }) {
                    return last
                }
            } else if readyAgents.contains(where: { $0.id == last.agentID }) {
                return last
            }
        }

        if let loaded = eligibleModels.first(where: { $0.state == .loaded }) {
            return Worker(modelID: loaded.id)
        }

        for id in agentPriority {
            if let agent = readyAgents.first(where: { $0.id == id }) {
                return agent.worker
            }
        }
        if let agent = readyAgents.first {
            return agent.worker
        }

        let readyFitting = usableModels.filter { $0.state == .ready && $0.fitsInMemory }
        if let defaultModelID, !defaultModelID.isEmpty,
           let match = readyFitting.first(where: { $0.id == defaultModelID }) {
            return Worker(modelID: match.id)
        }
        for session in sortedSessions where session.worker.isLocal {
            if let match = readyFitting.first(where: { $0.id == session.modelID }) {
                return Worker(modelID: match.id)
            }
        }
        if let first = readyFitting.first {
            return Worker(modelID: first.id)
        }

        return nil
    }

    static func topFolders(_ folders: [SuggestedFolder], limit: Int = visibleFolderCount) -> [SuggestedFolder] {
        Array(folders.prefix(max(0, limit)))
    }

    static func fallbackFolders(
        from paths: [String],
        quickPaths: [QuickPath] = [],
        limit: Int = maxFolders
    ) -> [SuggestedFolder] {
        guard limit > 0 else { return [] }
        var seen: Set<String> = []
        var result: [SuggestedFolder] = []
        for raw in paths {
            let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            result.append(SuggestedFolder(path: trimmed, source: .session))
            if result.count >= limit { return result }
        }
        if result.isEmpty {
            for quick in quickPaths {
                let trimmed = quick.path.trimmingCharacters(in: .whitespacesAndNewlines)
                guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
                result.append(SuggestedFolder(path: trimmed, name: quick.name, source: .recent))
                if result.count >= limit { break }
            }
        }
        return result
    }

    static func folderSubtitle(for folder: SuggestedFolder, compact: Bool = false) -> String {
        if compact, let openFiles = folder.openFiles, openFiles > 0 {
            return Copy.FirstStart.uncommittedChanges(openFiles)
        }
        return Copy.FirstStart.folderSubtitle(shortPath: folder.shortPath, openFiles: compact ? nil : folder.openFiles)
    }

    /// Deterministic 3-starter fallback used when `/api/workspaces/starters` returns 404 or fails.
    static func fallbackStarters(
        for path: String,
        kind: SuggestedFolder.Kind = .other,
        openFiles: Int? = nil,
        hasChecks: Bool = false
    ) -> FolderStartersResponse {
        let count = max(0, openFiles ?? 0)
        let starters: [FolderStarter]
        if kind == .empty {
            starters = [
                FolderStarter(
                    id: "website",
                    label: Copy.FirstStart.starterEmptyWebsite,
                    prompt: Copy.FirstStart.starterEmptyWebsitePrompt,
                    mode: .agent
                ),
                FolderStarter(
                    id: "script",
                    label: Copy.FirstStart.starterEmptyScript,
                    prompt: Copy.FirstStart.starterEmptyScriptPrompt,
                    mode: .agent
                ),
                FolderStarter(
                    id: "project",
                    label: Copy.FirstStart.starterEmptyProject,
                    prompt: Copy.FirstStart.starterEmptyProjectPrompt,
                    mode: .agent
                ),
            ]
        } else {
            let uncommitted = count > 0
                ? FolderStarter(
                    id: "uncommitted",
                    label: Copy.FirstStart.starterUncommitted(count),
                    prompt: Copy.FirstStart.starterUncommittedPrompt(count),
                    mode: .agent
                )
                : nil

            let group: [FolderStarter]
            if kind == .web {
                group = [
                    FolderStarter(
                        id: "colors",
                        label: Copy.FirstStart.starterWebColors,
                        prompt: Copy.FirstStart.starterWebColorsPrompt,
                        mode: .agent
                    ),
                    FolderStarter(
                        id: "phone",
                        label: Copy.FirstStart.starterWebPhone,
                        prompt: Copy.FirstStart.starterWebPhonePrompt,
                        mode: .agent
                    ),
                    FolderStarter(
                        id: "overview",
                        label: Copy.FirstStart.starterWebOverview,
                        prompt: Copy.FirstStart.starterWebOverviewPrompt,
                        mode: .ask
                    ),
                ]
            } else if hasChecks {
                group = [
                    FolderStarter(
                        id: "checks",
                        label: Copy.FirstStart.starterChecksFail,
                        prompt: Copy.FirstStart.starterChecksFailPrompt,
                        mode: .ask
                    ),
                    FolderStarter(
                        id: "tests",
                        label: Copy.FirstStart.starterChecksTests,
                        prompt: Copy.FirstStart.starterChecksTestsPrompt,
                        mode: .agent
                    ),
                    FolderStarter(
                        id: "overview",
                        label: Copy.FirstStart.starterOverview,
                        prompt: Copy.FirstStart.starterOverviewPrompt,
                        mode: .ask
                    ),
                ]
            } else {
                group = [
                    FolderStarter(
                        id: "summarize",
                        label: Copy.FirstStart.starterSummarize,
                        prompt: Copy.FirstStart.starterSummarizePrompt,
                        mode: .ask
                    ),
                    FolderStarter(
                        id: "organize",
                        label: Copy.FirstStart.starterOrganize,
                        prompt: Copy.FirstStart.starterOrganizePrompt,
                        mode: .agent
                    ),
                    FolderStarter(
                        id: "overview",
                        label: Copy.FirstStart.starterOverview,
                        prompt: Copy.FirstStart.starterOverviewPrompt,
                        mode: .ask
                    ),
                ]
            }

            if let uncommitted {
                starters = [uncommitted, group[0], group[2]]
            } else {
                starters = group
            }
        }

        return FolderStartersResponse(
            path: path,
            hasGit: count > 0,
            openFiles: count,
            hasChecks: hasChecks,
            kind: kind,
            starters: starters
        )
    }
}
