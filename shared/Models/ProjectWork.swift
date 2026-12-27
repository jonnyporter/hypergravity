import Foundation

/// View-independent state and actions for one project page.
@MainActor
final class ProjectWork: ObservableObject {
    enum MainButton: Equatable, Sendable {
        case startGit
        case showMissingLines(pieceID: String)
        case merge(sessionIDs: [String], branch: String)
    }

    struct LandingFailure: Equatable, Identifiable, Sendable {
        let sessionID: String
        let title: String
        let line: String

        var id: String { sessionID }
    }

    enum CheckpointPhase: Equatable, Sendable {
        case idle
        case previewing
        case ready(ProjectCheckpointPreview)
        case restoring
        case restored(ProjectCheckpointRestore)
        case undone
        case failed(String)
    }

    nonisolated static let pollInterval = Duration.milliseconds(1500)

    let path: String
    private let client: any ProjectHelper

    @Published private(set) var picture: ProjectPicture?
    @Published private(set) var capabilities = ProjectCapabilities()
    @Published private(set) var isLoading = false
    @Published private(set) var isFolderMissing = false
    @Published private(set) var connectionError: Error?
    @Published private(set) var lastRefreshedAt: Date?
    @Published var problem: String?

    @Published private(set) var isStartingGit = false
    @Published private(set) var removingCopySessionIDs: Set<String> = []
    @Published private(set) var stoppingProgramIDs: Set<String> = []
    @Published private(set) var forceStopProgramIDs: Set<String> = []
    @Published private(set) var programNotices: [String: String] = [:]
    @Published private(set) var isSavingChecksByItself = false
    @Published private(set) var isSavingChecks = false
    @Published private(set) var isSavingFolders = false
    @Published private(set) var isSavingLandsBy = false
    @Published private(set) var removingAllowedCommands: Set<String> = []

    @Published private(set) var landingSessionIDs: Set<String> = []
    @Published private(set) var landingFailures: [LandingFailure] = []

    @Published private(set) var selectedPieceID: String?
    @Published private(set) var selectedPiece: WorkPiece?
    @Published private(set) var isLoadingPiece = false
    @Published private(set) var pieceProblem: String?

    @Published private(set) var checkpoints: [ProjectCheckpoint] = []
    @Published private(set) var isSavingCheckpoint = false
    @Published private(set) var activeCheckpoint: ProjectCheckpoint?
    @Published private(set) var checkpointPhase: CheckpointPhase = .idle
    @Published private(set) var checkpointPreview: ProjectCheckpointPreview?
    @Published private(set) var selectedCheckpointFiles: Set<String> = []
    @Published private(set) var lastRestore: ProjectCheckpointRestore?
    @Published var checkpointProblem: String?

    private var loadGeneration = 0
    private var pieceGeneration = 0
    private var checkpointGeneration = 0
    private var refreshFailed = false
    private var pendingChecksByItself: Bool?
    private var pendingLandsBy: ProjectPicture.LandsBy?
    private var landingTitles: [String: String] = [:]
    private var awaitingSendIDs: Set<String> = []

    init(path: String, client: any ProjectHelper) {
        self.path = path
        self.client = client
    }

    var isMerging: Bool { !landingSessionIDs.isEmpty }

    var landingProblem: String? {
        guard !landingFailures.isEmpty else { return nil }
        return landingFailures.map { "\($0.title): \($0.line)" }.joined(separator: "\n")
    }

    var canRestoreCheckpoint: Bool {
        guard case let .ready(preview) = checkpointPhase else { return false }
        return preview.changes.contains { selectedCheckpointFiles.contains($0.path) }
    }

    var canUndoRestore: Bool {
        guard let lastRestore, lastRestore.before != nil else { return false }
        return !Self.undoPaths(for: lastRestore).isEmpty
    }

    // MARK: - Selection rules

    static func projectPath(of session: SessionSummary) -> String {
        session.copyOf ?? session.workspacePath
    }

    static func isReadyToLand(_ session: SessionSummary) -> Bool {
        guard let work = session.work else { return false }
        return work.state == .ready && work.next?.action == .land
    }

    static func readySessions(in sessions: [SessionSummary], project path: String) -> [SessionSummary] {
        let target = normalizedPath(path)
        return sessions.filter { normalizedPath(projectPath(of: $0)) == target && isReadyToLand($0) }
    }

    private var canonicalPath: String { picture?.path ?? path }

    func mainButton(sessions: [SessionSummary]) -> MainButton? {
        guard let picture else { return nil }
        if !picture.hasGit {
            return capabilities.initGit ? .startGit : nil
        }
        if let lost = picture.pieces.first(where: { $0.stage == .lost }) {
            return .showMissingLines(pieceID: lost.id)
        }
        guard picture.mergeQueue == nil else { return nil }
        let ready = Self.readySessions(in: sessions, project: canonicalPath)
        guard !ready.isEmpty else { return nil }
        return .merge(sessionIDs: ready.map(\.id), branch: picture.target ?? "main")
    }

    static func undoPaths(for restore: ProjectCheckpointRestore) -> [String] {
        var seen: Set<String> = []
        var result: [String] = []
        for path in restore.files + restore.movedAside {
            if seen.insert(path).inserted {
                result.append(path)
            }
        }
        return result
    }

    static func restoreFilesArgument(selected: Set<String>, preview: ProjectCheckpointPreview?) -> [String]? {
        guard let preview else { return nil }
        let ordered = preview.changes.map(\.path)
        let subset = ordered.filter { selected.contains($0) }
        if subset.count == ordered.count { return nil }
        return subset
    }

    private static func normalizedPath(_ raw: String) -> String {
        var value = raw
        while value.count > 1 && value.hasSuffix("/") {
            value.removeLast()
        }
        return value
    }

    private static func isConnectionError(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        switch apiError {
        case .networkError, .untrustedServer, .unauthorized:
            return true
        case let .relay(problem):
            return problem != .replyTooLarge
        default:
            return false
        }
    }

    private func applyingPendingPreferences(to value: ProjectPicture) -> ProjectPicture {
        var adjusted = value
        if let pendingChecksByItself { adjusted.checksByItself = pendingChecksByItself }
        if let pendingLandsBy { adjusted.landsBy = pendingLandsBy }
        if !removingAllowedCommands.isEmpty {
            adjusted.alwaysAllowed.removeAll { removingAllowedCommands.contains($0) }
        }
        return adjusted
    }

    // MARK: - Loading and polling

    func load() async {
        await refresh(includeCheckpoints: true)
    }

    func refresh(includeCheckpoints: Bool = false) async {
        loadGeneration += 1
        let generation = loadGeneration
        if picture == nil { isLoading = true }
        defer {
            if loadGeneration == generation { isLoading = false }
        }
        do {
            let fetched = try await client.fetchProject(path: path)
            guard loadGeneration == generation else { return }
            picture = applyingPendingPreferences(to: fetched)
            capabilities.projects = true
            isFolderMissing = false
            connectionError = nil
            refreshFailed = false
            problem = nil
            lastRefreshedAt = Date()
            if fetched.hasGit, includeCheckpoints, capabilities.checkpoints {
                await loadCheckpoints()
            } else if !fetched.hasGit {
                checkpoints = []
            }
        } catch {
            guard loadGeneration == generation, !error.isCancellation else { return }
            refreshFailed = true
            if let apiError = error as? APIError, apiError.isMissingRoute {
                capabilities.projects = false
                isFolderMissing = false
                connectionError = nil
                problem = nil
            } else if let apiError = error as? APIError, apiError.statusCode == 404 {
                isFolderMissing = true
                connectionError = nil
                problem = error.localizedDescription
            } else if Self.isConnectionError(error) {
                connectionError = error
                problem = error.localizedDescription
            } else {
                connectionError = nil
                problem = error.localizedDescription
            }
        }
    }

    func pollIfLooking() async {
        while !Task.isCancelled,
              picture?.isLooking == true,
              capabilities.projects,
              !isFolderMissing,
              connectionError == nil,
              !refreshFailed {
            try? await Task.sleep(for: Self.pollInterval)
            guard !Task.isCancelled else { return }
            await refresh()
        }
    }

    // MARK: - Merging and landing tracking

    func mergeReady(sessions: [SessionSummary]) async {
        await enqueueLanding(Self.readySessions(in: sessions, project: canonicalPath))
    }

    func mergeSession(_ session: SessionSummary) async {
        guard Self.isReadyToLand(session) else { return }
        await enqueueLanding([session])
    }

    private func enqueueLanding(_ targets: [SessionSummary]) async {
        guard !isMerging, !targets.isEmpty else { return }
        landingFailures = []
        // Mark all targets before the first request so early live updates cannot clear unsent ones.
        for session in targets {
            landingSessionIDs.insert(session.id)
            awaitingSendIDs.insert(session.id)
            landingTitles[session.id] = session.title
        }
        var didFinishAny = false
        for session in targets {
            do {
                let updated = try await client.carryOut(.land, sessionID: session.id, shown: session.work, message: nil)
                awaitingSendIDs.remove(session.id)
                if let updated {
                    if updated.landing != nil {
                        landingSessionIDs.insert(session.id)
                        landingTitles[session.id] = session.title
                    } else {
                        landingSessionIDs.remove(session.id)
                        landingTitles.removeValue(forKey: session.id)
                        if updated.state == .needsYou {
                            recordLandingFailure(sessionID: session.id, title: session.title, line: updated.line)
                        }
                        didFinishAny = true
                    }
                } else {
                    landingSessionIDs.insert(session.id)
                    landingTitles[session.id] = session.title
                }
            } catch {
                awaitingSendIDs.remove(session.id)
                if error.isCancellation {
                    for pending in targets.map(\.id) where awaitingSendIDs.contains(pending) || pending == session.id {
                        awaitingSendIDs.remove(pending)
                        landingSessionIDs.remove(pending)
                        landingTitles.removeValue(forKey: pending)
                    }
                    return
                }
                landingSessionIDs.remove(session.id)
                landingTitles.removeValue(forKey: session.id)
                let line: String
                if case let .refused(message, updated)? = error as? APIError {
                    line = updated.line.isEmpty ? (message.isEmpty ? Copy.Row.changedMeanwhile : message) : updated.line
                } else {
                    line = error.localizedDescription
                }
                recordLandingFailure(sessionID: session.id, title: session.title, line: line)
                didFinishAny = true
            }
        }
        if didFinishAny {
            await refresh()
        }
    }

    /// Reconciles tracked landing session IDs against live session updates.
    /// Returns true if at least one tracked session finished or disappeared.
    @discardableResult
    func observeSessions(_ sessions: [SessionSummary]) -> Bool {
        let tracked = landingSessionIDs.subtracting(awaitingSendIDs)
        guard !tracked.isEmpty else { return false }
        let byID = Dictionary(sessions.map { ($0.id, $0) }, uniquingKeysWith: { _, latest in latest })
        var didFinish = false
        for id in tracked {
            guard let session = byID[id], let work = session.work else {
                landingSessionIDs.remove(id)
                landingTitles.removeValue(forKey: id)
                didFinish = true
                continue
            }
            if work.landing != nil {
                continue
            }
            landingSessionIDs.remove(id)
            let title = landingTitles.removeValue(forKey: id) ?? session.title
            if work.state == .needsYou {
                recordLandingFailure(sessionID: id, title: title, line: work.line)
            }
            didFinish = true
        }
        return didFinish
    }

    func syncSessions(_ sessions: [SessionSummary]) {
        if observeSessions(sessions) {
            Task { await refresh() }
        }
    }

    private func recordLandingFailure(sessionID: String, title: String, line: String) {
        landingFailures.removeAll { $0.sessionID == sessionID }
        landingFailures.append(LandingFailure(sessionID: sessionID, title: title, line: line))
    }

    // MARK: - Project actions

    func startGit() async {
        guard capabilities.initGit, !isStartingGit else { return }
        isStartingGit = true
        defer { isStartingGit = false }
        do {
            let updated = try await client.initProjectGit(path: path)
            loadGeneration += 1
            isLoading = false
            refreshFailed = false
            picture = applyingPendingPreferences(to: updated)
            problem = nil
            lastRefreshedAt = Date()
            if updated.hasGit, capabilities.checkpoints {
                await loadCheckpoints()
            }
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                capabilities.initGit = false
                problem = nil
            } else {
                problem = error.localizedDescription
            }
        }
    }

    func removeCopy(sessionID: String) async {
        guard !removingCopySessionIDs.contains(sessionID) else { return }
        removingCopySessionIDs.insert(sessionID)
        defer { removingCopySessionIDs.remove(sessionID) }
        do {
            _ = try await client.cleanUpSession(id: sessionID)
            problem = nil
            await refresh()
        } catch {
            guard !error.isCancellation else { return }
            problem = error.localizedDescription
        }
    }

    func stopProgram(_ program: ProjectProgram, force: Bool = false) async {
        let key = program.id
        guard !stoppingProgramIDs.contains(key) else { return }
        stoppingProgramIDs.insert(key)
        defer { stoppingProgramIDs.remove(key) }
        do {
            let stopped = try await client.stopProgram(pid: program.pid, startedAt: program.startedAt, force: force)
            programNotices[key] = stopped.line
            problem = nil
            if stopped.hasEnded {
                forceStopProgramIDs.remove(key)
                await refresh()
            } else {
                forceStopProgramIDs.insert(key)
            }
        } catch {
            guard !error.isCancellation else { return }
            problem = error.localizedDescription
        }
    }

    func setChecksByItself(_ isOn: Bool) async {
        guard !isSavingChecksByItself else { return }
        let previous = picture?.checksByItself
        pendingChecksByItself = isOn
        picture?.checksByItself = isOn
        isSavingChecksByItself = true
        defer { isSavingChecksByItself = false }
        do {
            try await client.setChecksByItself(isOn, project: path)
            pendingChecksByItself = nil
            loadGeneration += 1
            problem = nil
        } catch {
            pendingChecksByItself = nil
            if let previous { picture?.checksByItself = previous }
            if !error.isCancellation {
                problem = error.localizedDescription
            }
        }
    }

    func chooseFolders(_ names: [String]) async -> Bool {
        guard !isSavingFolders else { return false }
        isSavingFolders = true
        defer { isSavingFolders = false }
        do {
            var change = ProjectChange()
            change.copyFolders = names
            let updated = try await client.changeProject(change, path: path)
            loadGeneration += 1
            isLoading = false
            picture = applyingPendingPreferences(to: updated)
            problem = nil
            lastRefreshedAt = Date()
            return updated.copyFolders == names
        } catch {
            if !error.isCancellation { problem = error.localizedDescription }
            return false
        }
    }

    func chooseChecks(_ checks: [ChosenCheck]) async {
        guard !isSavingChecks else { return }
        isSavingChecks = true
        defer { isSavingChecks = false }
        do {
            let updated = try await client.changeProject(ProjectChange(checks: checks), path: path)
            loadGeneration += 1
            isLoading = false
            picture = applyingPendingPreferences(to: updated)
            problem = nil
            lastRefreshedAt = Date()
        } catch {
            guard !error.isCancellation else { return }
            problem = error.localizedDescription
        }
    }

    func setLandsBy(_ landsBy: ProjectPicture.LandsBy) async {
        guard !isSavingLandsBy else { return }
        let previous = picture?.landsBy
        pendingLandsBy = landsBy
        picture?.landsBy = landsBy
        isSavingLandsBy = true
        defer { isSavingLandsBy = false }
        do {
            let updated = try await client.changeProject(ProjectChange(landsBy: landsBy), path: path)
            pendingLandsBy = nil
            loadGeneration += 1
            isLoading = false
            picture = applyingPendingPreferences(to: updated)
            problem = nil
            lastRefreshedAt = Date()
        } catch {
            pendingLandsBy = nil
            if let previous { picture?.landsBy = previous }
            if !error.isCancellation {
                problem = error.localizedDescription
            }
        }
    }

    func removeAllowedCommand(_ command: String) async {
        guard !removingAllowedCommands.contains(command) else { return }
        let originalIndex = picture?.alwaysAllowed.firstIndex(of: command)
        picture?.alwaysAllowed.removeAll { $0 == command }
        removingAllowedCommands.insert(command)
        defer { removingAllowedCommands.remove(command) }
        do {
            let updated = try await client.changeProject(ProjectChange(noLongerAllowed: [command]), path: path)
            removingAllowedCommands.remove(command)
            loadGeneration += 1
            isLoading = false
            picture = applyingPendingPreferences(to: updated)
            problem = nil
            lastRefreshedAt = Date()
        } catch {
            removingAllowedCommands.remove(command)
            if let originalIndex, picture != nil, picture?.alwaysAllowed.contains(command) == false {
                picture?.alwaysAllowed.insert(command, at: min(originalIndex, picture!.alwaysAllowed.count))
            }
            if !error.isCancellation {
                problem = error.localizedDescription
            }
        }
    }

    // MARK: - Piece detail

    func loadPiece(id: String) async {
        pieceGeneration += 1
        let generation = pieceGeneration
        selectedPieceID = id
        selectedPiece = nil
        pieceProblem = nil
        isLoadingPiece = true
        defer {
            if pieceGeneration == generation { isLoadingPiece = false }
        }
        do {
            let fetched = try await client.fetchPiece(id, project: path)
            guard pieceGeneration == generation, selectedPieceID == id else { return }
            selectedPiece = fetched
            pieceProblem = nil
        } catch {
            guard pieceGeneration == generation, !error.isCancellation else { return }
            pieceProblem = error.localizedDescription
        }
    }

    func closePiece() {
        pieceGeneration += 1
        selectedPieceID = nil
        selectedPiece = nil
        pieceProblem = nil
        isLoadingPiece = false
    }

    // MARK: - Checkpoints

    func loadCheckpoints() async {
        guard capabilities.checkpoints else { return }
        do {
            checkpoints = try await client.fetchCheckpoints(path: path)
            capabilities.checkpoints = true
            checkpointProblem = nil
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                capabilities.checkpoints = false
                checkpoints = []
                checkpointProblem = nil
            } else {
                checkpointProblem = error.localizedDescription
            }
        }
    }

    @discardableResult
    func saveCheckpoint(label: String?, ignored: [String]? = nil) async -> ProjectCheckpoint? {
        guard capabilities.checkpoints, !isSavingCheckpoint else { return nil }
        isSavingCheckpoint = true
        defer { isSavingCheckpoint = false }
        let trimmed = label?.trimmingCharacters(in: .whitespacesAndNewlines)
        let normalized = (trimmed?.isEmpty == false) ? trimmed : nil
        do {
            let saved = try await client.saveCheckpoint(label: normalized, path: path, ignored: ignored)
            if let ignored { picture?.checkpointIgnored = ignored }
            prependCheckpoint(saved)
            checkpointProblem = nil
            return saved
        } catch {
            guard !error.isCancellation else { return nil }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                capabilities.checkpoints = false
                checkpoints = []
                checkpointProblem = nil
            } else {
                checkpointProblem = error.localizedDescription
            }
            return nil
        }
    }

    func openCheckpoint(_ checkpoint: ProjectCheckpoint) async {
        guard capabilities.checkpoints, checkpointPhase != .restoring else { return }
        checkpointGeneration += 1
        let generation = checkpointGeneration
        activeCheckpoint = checkpoint
        checkpointPhase = .previewing
        checkpointPreview = nil
        selectedCheckpointFiles = []
        lastRestore = nil
        checkpointProblem = nil
        do {
            let preview = try await client.previewCheckpoint(id: checkpoint.id, files: nil, path: path)
            guard checkpointGeneration == generation else { return }
            checkpointPreview = preview
            selectedCheckpointFiles = Set(preview.changes.map(\.path))
            checkpointPhase = .ready(preview)
        } catch {
            guard checkpointGeneration == generation, !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                capabilities.checkpoints = false
                checkpoints = []
                closeCheckpoint()
            } else {
                checkpointPhase = .failed(error.localizedDescription)
                checkpointProblem = error.localizedDescription
            }
        }
    }

    func toggleCheckpointFile(_ filePath: String) {
        guard case let .ready(preview) = checkpointPhase,
              preview.changes.contains(where: { $0.path == filePath }) else {
            return
        }
        if selectedCheckpointFiles.contains(filePath) {
            selectedCheckpointFiles.remove(filePath)
        } else {
            selectedCheckpointFiles.insert(filePath)
        }
    }

    func setAllCheckpointFilesSelected(_ isSelected: Bool) {
        guard case let .ready(preview) = checkpointPhase else { return }
        selectedCheckpointFiles = isSelected ? Set(preview.changes.map(\.path)) : []
    }

    func restoreSelectedCheckpoint() async {
        guard let checkpoint = activeCheckpoint,
              case let .ready(preview) = checkpointPhase,
              !selectedCheckpointFiles.isEmpty else {
            return
        }
        let filesArgument = Self.restoreFilesArgument(selected: selectedCheckpointFiles, preview: preview)
        guard filesArgument?.isEmpty != true else {
            return
        }
        let generation = checkpointGeneration
        checkpointPhase = .restoring
        checkpointProblem = nil
        do {
            let result = try await client.restoreCheckpoint(id: checkpoint.id, files: filesArgument, isUndo: false, path: path)
            if let before = result.before { prependCheckpoint(before) }
            if checkpointGeneration == generation {
                lastRestore = result
                checkpointPhase = .restored(result)
            }
            await refresh()
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                capabilities.checkpoints = false
                checkpoints = []
                if checkpointGeneration == generation { closeCheckpoint() }
            } else if checkpointGeneration == generation {
                checkpointPhase = .failed(error.localizedDescription)
                checkpointProblem = error.localizedDescription
            }
        }
    }

    func undoLastRestore() async {
        guard let restored = lastRestore,
              let before = restored.before,
              checkpointPhase != .restoring else {
            return
        }
        let paths = Self.undoPaths(for: restored)
        guard !paths.isEmpty else { return }
        let generation = checkpointGeneration
        checkpointPhase = .restoring
        checkpointProblem = nil
        do {
            let result = try await client.restoreCheckpoint(id: before.id, files: paths, isUndo: true, path: path)
            if let undoBefore = result.before { prependCheckpoint(undoBefore) }
            if checkpointGeneration == generation {
                lastRestore = nil
                checkpointPhase = .undone
            }
            await refresh()
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                capabilities.checkpoints = false
                checkpoints = []
                if checkpointGeneration == generation { closeCheckpoint() }
            } else if checkpointGeneration == generation {
                checkpointPhase = .failed(error.localizedDescription)
                checkpointProblem = error.localizedDescription
            }
        }
    }

    func closeCheckpoint() {
        checkpointGeneration += 1
        activeCheckpoint = nil
        checkpointPhase = .idle
        checkpointPreview = nil
        selectedCheckpointFiles = []
        lastRestore = nil
        checkpointProblem = nil
    }

    private func prependCheckpoint(_ checkpoint: ProjectCheckpoint) {
        checkpoints.removeAll { $0.id == checkpoint.id }
        checkpoints.insert(checkpoint, at: 0)
    }
}
