import Foundation
import Observation

/// The helper's own settings, which only this Mac may read and change.
struct HelperSettings: Codable, Equatable, Sendable {
    let version: String
    let startedBy: String?
    let port: Int
    let defaultWorkspace: String
    let defaultModel: String
    let lmStudioURL: String
    let relayEnabled: Bool
    let relayConnected: Bool
    /// `nil` with an older helper.
    var checkFinishedWork: String? = nil

    enum CodingKeys: String, CodingKey {
        case version, port
        case startedBy = "started_by"
        case defaultWorkspace = "default_workspace"
        case defaultModel = "default_model"
        case lmStudioURL = "lm_studio_url"
        case relayEnabled = "relay_enabled"
        case relayConnected = "relay_connected"
        case checkFinishedWork = "check_finished_work"
    }
}

/// Only what is set is changed.
struct HelperSettingsChange: Encodable, Sendable {
    var defaultWorkspace: String?
    var defaultModel: String?
    var lmStudioURL: String?
    var relayEnabled: Bool?
    var checkFinishedWork: String? = nil

    enum CodingKeys: String, CodingKey {
        case defaultWorkspace = "default_workspace"
        case defaultModel = "default_model"
        case lmStudioURL = "lm_studio_url"
        case relayEnabled = "relay_enabled"
        case checkFinishedWork = "check_finished_work"
    }
}

struct PresenceUpdate: Encodable, Equatable, Sendable {
    let active: Bool
    let sessionID: String?
    let idleSeconds: Double?

    enum CodingKeys: String, CodingKey {
        case active
        case sessionID = "session_id"
        case idleSeconds = "idle_seconds"
    }

    init(active: Bool, sessionID: String? = nil, idleSeconds: Double? = nil) {
        self.active = active
        self.sessionID = sessionID
        self.idleSeconds = idleSeconds.map { max(0, $0) }
    }
}

struct PresenceResponse: Decodable, Equatable, Sendable {
    let ok: Bool
    let ttlSeconds: Int

    enum CodingKeys: String, CodingKey {
        case ok
        case ttlSeconds = "ttl_seconds"
    }
}

struct ModelLoading: Decodable, Equatable, Sendable {
    let modelID: String
    let progress: Double

    enum CodingKeys: String, CodingKey {
        case progress
        case modelID = "model_id"
    }
}

/// How starting LM Studio's server went.
enum LMStudioStart: String, Decodable, Sendable {
    case running, started, remote, missing, failed
}

/// Request body for `PATCH /api/devices/{id}` when toggling terminal access on this Mac.
struct PhoneTerminalChange: Encodable, Equatable, Sendable {
    let allowTerminal: Bool

    enum CodingKeys: String, CodingKey {
        case allowTerminal = "allow_terminal"
    }
}

/// Form state and validation for adding an action to `t3.json` without trusting it.
struct ProjectActionDraft: Equatable, Sendable {
    enum ValidationError: Error, Equatable, Sendable {
        case nameRequired
        case commandRequired
        case invalidPreviewURL

        var message: String {
            switch self {
            case .nameRequired: return Copy.Actions.nameRequired
            case .commandRequired: return Copy.Actions.commandRequired
            case .invalidPreviewURL: return Copy.Actions.invalidPreviewURL
            }
        }
    }

    var name = ""
    var command = ""
    var previewURL = ""
    var runOnCreate = false
    var isAsync = false
    var stopOnSettle = false
    var runOnSettle = false

    func makeRequest(path: String) -> Result<ProjectActionCreateRequest, ValidationError> {
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedName.isEmpty else { return .failure(.nameRequired) }
        let trimmedCommand = command.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedCommand.isEmpty else { return .failure(.commandRequired) }
        let trimmedPreview = previewURL.trimmingCharacters(in: .whitespacesAndNewlines)
        let validatedPreview: String?
        if trimmedPreview.isEmpty {
            validatedPreview = nil
        } else {
            guard let url = ProjectAction.validatedPreviewURL(trimmedPreview) else {
                return .failure(.invalidPreviewURL)
            }
            validatedPreview = url.absoluteString
        }
        return .success(ProjectActionCreateRequest(
            path: path,
            name: trimmedName,
            command: trimmedCommand,
            previewURL: validatedPreview,
            runOnCreate: runOnCreate,
            isAsync: isAsync,
            stopOnSettle: stopOnSettle,
            runOnSettle: runOnSettle
        ))
    }
}

/// View-independent state and actions for project `Actions` and `Disk space` on Mac.
@MainActor
@Observable
final class ProjectExtrasWork {
    struct PendingTrust: Equatable, Identifiable, Sendable {
        let action: ProjectAction
        let trustHash: String

        var id: String { "\(action.id):\(trustHash)" }
    }

    let path: String
    @ObservationIgnored private let terminal: any TerminalHelper
    @ObservationIgnored private let project: any ProjectHelper
    @ObservationIgnored var onProgramsChanged: (() -> Void)?

    private(set) var actionsResponse: ProjectActionsResponse?
    private(set) var actionsSupported = true
    private(set) var hasLoadedActions = false
    private(set) var isLoadingActions = false
    private(set) var actionsProblem: String?
    private(set) var startingActionIDs: Set<String> = []
    private(set) var stoppingActionIDs: Set<String> = []
    /// Keyed by running process ID (`"\(pid):\(startedAt)"`) so restarted actions start fresh.
    @ObservationIgnored private var forceStopRunIDs: Set<String> = []
    @ObservationIgnored private var noticeByRunID: [String: String] = [:]
    @ObservationIgnored private var endedNoticeByActionID: [String: String] = [:]
    private var noticeRevision = 0

    var forceStopActionIDs: Set<String> {
        _ = noticeRevision
        guard let actions = actionsResponse?.actions else { return [] }
        return Set(actions.compactMap { action in
            guard let runID = action.running?.id, forceStopRunIDs.contains(runID) else { return nil }
            return action.id
        })
    }

    var actionNotices: [String: String] {
        _ = noticeRevision
        guard let actions = actionsResponse?.actions else { return [:] }
        var result: [String: String] = [:]
        for action in actions {
            if let runID = action.running?.id {
                if let notice = noticeByRunID[runID] { result[action.id] = notice }
            } else if let notice = endedNoticeByActionID[action.id] {
                result[action.id] = notice
            }
        }
        return result
    }

    var isAddFormOpen = false
    var actionDraft = ProjectActionDraft()
    private(set) var isSavingAction = false
    var addActionProblem: String?

    var pendingTrust: PendingTrust?

    private(set) var space: ProjectSpace?
    private(set) var spaceSupported = true
    private(set) var hasLoadedSpace = false
    private(set) var isLoadingSpace = false
    private(set) var isClearingSpace = false
    private(set) var spaceProblem: String?
    private(set) var spaceNotice: String?
    var pendingClearSpace: ProjectSpace?

    @ObservationIgnored private var actionsGeneration = 0
    @ObservationIgnored private var spaceGeneration = 0

    init(path: String, terminal: any TerminalHelper, project: any ProjectHelper) {
        self.path = path
        self.terminal = terminal
        self.project = project
    }

    var showsActionsSection: Bool {
        actionsSupported && (actionsResponse != nil || actionsProblem != nil)
    }

    var showsSpaceSection: Bool {
        spaceSupported && (isLoadingSpace || space != nil || spaceProblem != nil)
    }

    var hasVisibleContent: Bool {
        showsActionsSection || showsSpaceSection
    }

    var needsReloadOnReconnect: Bool {
        actionsProblem != nil
            || spaceProblem != nil
            || (actionsSupported && !hasLoadedActions && !isLoadingActions)
            || (spaceSupported && !hasLoadedSpace && !isLoadingSpace)
    }

    var spaceSectionState: ProjectSpaceSectionState {
        spaceSectionState(isReadOnly: false)
    }

    func spaceSectionState(isReadOnly: Bool) -> ProjectSpaceSectionState {
        ProjectSpaceSectionState(
            space: space,
            isMeasuring: isLoadingSpace,
            isClearing: isClearingSpace,
            isReadOnly: isReadOnly,
            problem: spaceProblem
        )
    }

    func load() async {
        async let actionsLoad: Void = loadActions()
        async let spaceLoad: Void = loadSpace()
        _ = await (actionsLoad, spaceLoad)
    }

    func loadActions(preservingProblem: Bool = false) async {
        actionsGeneration += 1
        let generation = actionsGeneration
        isLoadingActions = true
        defer {
            if actionsGeneration == generation { isLoadingActions = false }
        }
        do {
            let result = try await terminal.fetchProjectActionsStatus(path: path)
            guard actionsGeneration == generation else { return }
            hasLoadedActions = true
            if result.isSupported {
                actionsSupported = true
                actionsResponse = result.response
                pruneActionTracking(for: result.response?.actions ?? [])
                if !preservingProblem {
                    actionsProblem = nil
                }
            } else {
                actionsSupported = false
                actionsResponse = nil
                actionsProblem = nil
                pendingTrust = nil
                isAddFormOpen = false
                addActionProblem = nil
                clearActionTracking()
            }
        } catch {
            guard actionsGeneration == generation, !error.isCancellation else { return }
            hasLoadedActions = true
            actionsProblem = Self.errorMessage(for: error)
        }
    }

    private func pruneActionTracking(for actions: [ProjectAction]) {
        let liveRunIDs = Set(actions.compactMap { $0.running?.id })
        let stoppedIDs = Set(actions.compactMap { $0.running == nil ? $0.id : nil })
        forceStopRunIDs.formIntersection(liveRunIDs)
        noticeByRunID = noticeByRunID.filter { liveRunIDs.contains($0.key) }
        endedNoticeByActionID = endedNoticeByActionID.filter { stoppedIDs.contains($0.key) }
        noticeRevision &+= 1
    }

    private func clearActionTracking() {
        forceStopRunIDs.removeAll()
        noticeByRunID.removeAll()
        endedNoticeByActionID.removeAll()
        noticeRevision &+= 1
    }

    func loadSpace() async {
        spaceGeneration += 1
        let generation = spaceGeneration
        isLoadingSpace = true
        defer {
            if spaceGeneration == generation { isLoadingSpace = false }
        }
        do {
            let result = try await terminal.fetchProjectSpaceStatus(path: path)
            guard spaceGeneration == generation else { return }
            hasLoadedSpace = true
            if result.isSupported {
                spaceSupported = true
                space = result.space
                spaceProblem = nil
            } else {
                spaceSupported = false
                space = nil
                spaceProblem = nil
                pendingClearSpace = nil
            }
        } catch {
            guard spaceGeneration == generation, !error.isCancellation else { return }
            hasLoadedSpace = true
            spaceProblem = Self.errorMessage(for: error)
        }
    }

    func openAddForm() {
        guard actionsSupported else { return }
        addActionProblem = nil
        isAddFormOpen = true
    }

    func cancelAddForm() {
        guard !isSavingAction else { return }
        addActionProblem = nil
        actionDraft = ProjectActionDraft()
        isAddFormOpen = false
    }

    @discardableResult
    func saveAction() async -> Bool {
        guard actionsSupported, !isSavingAction else { return false }
        let request: ProjectActionCreateRequest
        switch actionDraft.makeRequest(path: path) {
        case let .success(valid): request = valid
        case let .failure(validation):
            addActionProblem = validation.message
            return false
        }
        isSavingAction = true
        addActionProblem = nil
        defer { isSavingAction = false }
        do {
            _ = try await terminal.addProjectAction(request)
            actionDraft = ProjectActionDraft()
            isAddFormOpen = false
            await loadActions()
            return true
        } catch {
            guard !error.isCancellation else { return false }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                actionsSupported = false
                actionsResponse = nil
                isAddFormOpen = false
                addActionProblem = nil
            } else if case let APIError.serverError(409, message)? = error as? APIError {
                let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
                addActionProblem = trimmed.isEmpty ? Copy.Actions.badT3JSON : trimmed
            } else {
                addActionProblem = Self.errorMessage(for: error)
            }
            return false
        }
    }

    func requestRun(_ action: ProjectAction) {
        guard actionsSupported, !startingActionIDs.contains(action.id) else { return }
        switch action.trustGate() {
        case .runDirectly:
            _ = triggerRun(action)
        case let .confirm(trustHash):
            pendingTrust = PendingTrust(action: action, trustHash: trustHash)
        case .missingHash:
            actionsProblem = Copy.Actions.needsApproval
        }
    }

    @discardableResult
    func triggerRun(_ action: ProjectAction) -> Task<Void, Never>? {
        guard actionsSupported, !startingActionIDs.contains(action.id) else { return nil }
        startingActionIDs.insert(action.id)
        actionsProblem = nil
        return Task { await self.performRun(action, approvedTrustHash: nil) }
    }

    func cancelTrust() {
        pendingTrust = nil
    }

    @discardableResult
    func triggerTrustAndRun() -> Task<Void, Never>? {
        guard let pending = pendingTrust, actionsSupported, !startingActionIDs.contains(pending.action.id) else {
            return nil
        }
        // Clear pending synchronously so sheet dismissal cannot race the queued task.
        pendingTrust = nil
        startingActionIDs.insert(pending.action.id)
        actionsProblem = nil
        return Task { await self.performRun(pending.action, approvedTrustHash: pending.trustHash) }
    }

    func confirmTrustAndRun() async {
        await triggerTrustAndRun()?.value
    }

    func runAction(_ action: ProjectAction, approvedTrustHash: String?) async {
        guard actionsSupported, !startingActionIDs.contains(action.id) else { return }
        startingActionIDs.insert(action.id)
        actionsProblem = nil
        await performRun(action, approvedTrustHash: approvedTrustHash)
    }

    private func performRun(_ action: ProjectAction, approvedTrustHash: String?) async {
        defer { startingActionIDs.remove(action.id) }
        do {
            let request = action.runRequest(path: path, approvedTrustHash: approvedTrustHash)
            let answer = try await terminal.runProjectAction(id: action.id, request)
            if let running = answer.running {
                endedNoticeByActionID.removeValue(forKey: action.id)
                forceStopRunIDs.remove(running.id)
                if !answer.line.isEmpty {
                    noticeByRunID[running.id] = answer.line
                }
            } else if !answer.line.isEmpty {
                endedNoticeByActionID[action.id] = answer.line
            }
            noticeRevision &+= 1
            await loadActions()
            if answer.running != nil {
                onProgramsChanged?()
            }
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                actionsSupported = false
                actionsResponse = nil
                actionsProblem = nil
                clearActionTracking()
            } else {
                actionsProblem = Self.errorMessage(for: error)
                if (error as? APIError)?.statusCode == 403 {
                    await loadActions(preservingProblem: true)
                }
            }
        }
    }

    @discardableResult
    func triggerStop(_ action: ProjectAction, force: Bool = false) -> Task<Void, Never>? {
        guard let running = action.running, !stoppingActionIDs.contains(action.id) else { return nil }
        stoppingActionIDs.insert(action.id)
        actionsProblem = nil
        return Task { await self.performStop(action, running: running, force: force) }
    }

    func stopAction(_ action: ProjectAction, force: Bool = false) async {
        guard let running = action.running, !stoppingActionIDs.contains(action.id) else { return }
        stoppingActionIDs.insert(action.id)
        actionsProblem = nil
        await performStop(action, running: running, force: force)
    }

    private func performStop(_ action: ProjectAction, running: ProjectAction.Running, force: Bool) async {
        defer { stoppingActionIDs.remove(action.id) }
        do {
            let stopped = try await project.stopProgram(pid: running.pid, startedAt: running.startedAt, force: force)
            if stopped.hasEnded {
                forceStopRunIDs.remove(running.id)
                noticeByRunID.removeValue(forKey: running.id)
                if !stopped.line.isEmpty {
                    endedNoticeByActionID[action.id] = stopped.line
                }
                noticeRevision &+= 1
                await loadActions()
                onProgramsChanged?()
            } else {
                forceStopRunIDs.insert(running.id)
                if !stopped.line.isEmpty {
                    noticeByRunID[running.id] = stopped.line
                }
                noticeRevision &+= 1
            }
        } catch {
            guard !error.isCancellation else { return }
            actionsProblem = Self.errorMessage(for: error)
        }
    }

    func requestClearCaches() {
        guard spaceSupported,
              !isClearingSpace,
              let space,
              space.clearRequest(path: path, confirmed: true) != nil else {
            return
        }
        pendingClearSpace = space
    }

    func cancelClearCaches() {
        pendingClearSpace = nil
    }

    @discardableResult
    func triggerClearCaches() -> Task<Void, Never>? {
        guard let pending = pendingClearSpace, spaceSupported, !isClearingSpace else { return nil }
        // Clear pending synchronously so sheet dismissal cannot race the queued task.
        pendingClearSpace = nil
        guard let request = pending.clearRequest(path: path, confirmed: true) else { return nil }
        isClearingSpace = true
        spaceProblem = nil
        spaceNotice = nil
        return Task { await self.performClearSpace(request) }
    }

    func confirmClearCaches() async {
        await triggerClearCaches()?.value
    }

    private func performClearSpace(_ request: ProjectSpaceClearRequest) async {
        defer { isClearingSpace = false }
        do {
            let answer = try await terminal.clearProjectSpace(request)
            spaceNotice = answer.line.isEmpty ? nil : answer.line
            await loadSpace()
        } catch {
            guard !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isMissingRoute {
                spaceSupported = false
                space = nil
                spaceProblem = nil
            } else {
                spaceProblem = Self.errorMessage(for: error)
            }
        }
    }

    func dismissSpaceNotice() {
        spaceNotice = nil
    }

    static func errorMessage(for error: Error) -> String {
        if case let APIError.serverError(_, message)? = error as? APIError {
            let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        if case let APIError.forbidden(message)? = error as? APIError {
            let trimmed = message.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty { return trimmed }
        }
        return error.localizedDescription
    }
}

private struct Answer<Value: Decodable>: Decodable { let status: Value }

extension APIClient {
    /// Ensures the helper actually processed `allow_terminal` rather than silently ignoring it.
    static func validatedPhoneTerminalReply(_ updated: PairedPhone) throws -> PairedPhone {
        guard updated.supportsTerminal else {
            throw APIError.serverError(statusCode: 501, message: Copy.Terminal.updateMac)
        }
        return updated
    }
    func reportPresence(_ update: PresenceUpdate, timeout: TimeInterval = 10) async throws -> PresenceResponse {
        try await send(method: "POST", path: "/api/presence", body: update, timeout: timeout)
    }

    func fetchHelperSettings() async throws -> HelperSettings {
        try await send(method: "GET", path: "/api/settings", timeout: 10)
    }

    func changeHelperSettings(_ change: HelperSettingsChange) async throws -> HelperSettings {
        try await send(method: "PATCH", path: "/api/settings", body: change, timeout: 15)
    }

    func fetchPhones() async throws -> PairedPhones {
        try await send(method: "GET", path: "/api/devices", timeout: 10)
    }

    /// Its connections have ended when this returns, and it cannot come back without a new code.
    func removePhone(id: String) async throws {
        let _: Answer<String> = try await send(method: "DELETE", path: "/api/devices/\(id)", timeout: 10)
    }

    /// Changes whether one paired phone may open terminals on this Mac.
    func setPhoneTerminal(id: String, allowed: Bool) async throws -> PairedPhone {
        let updated: PairedPhone = try await send(
            method: "PATCH",
            path: "/api/devices/\(try ProjectPath.segment(id))",
            body: PhoneTerminalChange(allowTerminal: allowed),
            timeout: 10
        )
        return try Self.validatedPhoneTerminalReply(updated)
    }

    /// For one phone. Codes from before stay good until they are used or their time is over.
    func makePairingCode() async throws -> PairingCode {
        try await send(method: "POST", path: "/api/pairing", timeout: 15)
    }

    /// Codes that nobody has used are good for nothing any more.
    func forgetPairingCodes() async throws {
        let _: Answer<String> = try await send(method: "DELETE", path: "/api/pairing", timeout: 10)
    }

    /// Starts over: every phone, every code and the key of this app stop working. The new one is in
    /// the settings file, not in the answer.
    func endAllPairings() async throws {
        let _: Answer<String> = try await send(method: "POST", path: "/api/pairing/rotate", timeout: 20)
    }

    func startLMStudio() async throws -> LMStudioStart {
        let answer: Answer<LMStudioStart> = try await send(method: "POST", path: "/api/lmstudio/start", timeout: 30)
        return answer.status
    }

    func fetchLoading() async throws -> ModelLoading? {
        struct Loading: Decodable { let loading: ModelLoading? }
        let answer: Loading = try await send(method: "GET", path: "/api/models/loading", timeout: 10)
        return answer.loading
    }

    func cancelLoading() async throws {
        struct Stopped: Decodable { let stopped: Bool }
        let _: Stopped = try await send(method: "POST", path: "/api/models/load/cancel", timeout: 10)
    }
}
