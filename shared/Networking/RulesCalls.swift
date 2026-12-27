import Foundation
import Observation

// MARK: - Additional response and request types

/// Result of `GET /api/rules`, distinguishing an older helper (404/405) from an empty list.
struct RulesOverviewResult: Equatable, Sendable {
    var overview: RulesOverviewResponse?
    var isSupported: Bool
}

/// Answer from `POST /api/rules/pause-all`.
struct RulePauseAllResponse: Decodable, Equatable, Sendable {
    var pausedAll: Bool
    var diskPaused: Bool

    enum CodingKeys: String, CodingKey {
        case pausedAll = "paused_all"
        case diskPaused = "disk_paused"
        case paused
    }

    init(pausedAll: Bool, diskPaused: Bool = false) {
        self.pausedAll = pausedAll
        self.diskPaused = diskPaused
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        pausedAll = (c.kindly(.pausedAll) as Bool?) ?? (c.kindly(.paused) as Bool?) ?? false
        diskPaused = c.kindly(.diskPaused) ?? false
    }
}

private struct CreatedRuleSuggestion: Decodable {
    let suggestion: RuleSuggestion

    init(from decoder: Decoder) throws {
        enum Key: CodingKey { case suggestion }
        let fields = try decoder.container(keyedBy: Key.self)
        suggestion = try fields.decodeIfPresent(RuleSuggestion.self, forKey: .suggestion)
            ?? RuleSuggestion(from: decoder)
    }
}

/// Body for `POST /api/rules/suggestions`.
struct RuleSuggestionCreateRequest: Encodable, Equatable, Sendable {
    var source: RuleSuggestionSource
    var projectPath: String
    var fingerprint: String?
    var target: RuleSuggestionTarget
    var sentence: String
    var draftContent: String
    var evidence: [RuleSuggestion.Evidence]

    enum CodingKeys: String, CodingKey {
        case source, fingerprint, target, sentence, evidence
        case projectPath = "project_path"
        case draftContent = "draft_content"
    }

    init(
        source: RuleSuggestionSource = .agent,
        projectPath: String,
        fingerprint: String? = nil,
        target: RuleSuggestionTarget = .rule,
        sentence: String,
        draftContent: String = "",
        evidence: [RuleSuggestion.Evidence] = []
    ) {
        self.source = source
        self.projectPath = projectPath
        self.fingerprint = fingerprint
        self.target = target
        self.sentence = sentence
        self.draftContent = draftContent
        self.evidence = evidence
    }
}

/// Answer from suggestion mutations (`accept`, `snooze`, `never`, `DELETE`).
struct RuleSuggestionActionResponse: Decodable, Equatable, Sendable {
    var ok: Bool
    var status: RuleSuggestionStatus?
    var suggestion: RuleSuggestion?
    var rule: RuleDetail?
    var filePath: String?
    var currentHash: String?

    enum CodingKeys: String, CodingKey {
        case ok, status, suggestion, rule
        case filePath = "file_path"
        case currentHash = "current_hash"
    }

    init(
        ok: Bool = true,
        status: RuleSuggestionStatus? = nil,
        suggestion: RuleSuggestion? = nil,
        rule: RuleDetail? = nil,
        filePath: String? = nil,
        currentHash: String? = nil
    ) {
        self.ok = ok
        self.status = status
        self.suggestion = suggestion
        self.rule = rule
        self.filePath = filePath
        self.currentHash = currentHash
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = c.kindly(.ok) ?? true
        status = (c.kindly(.status) as String?).flatMap { RuleSuggestionStatus(rawValue: $0) ?? .unknown }
        suggestion = c.kindly(.suggestion)
        rule = c.kindly(.rule)
        filePath = c.kindly(.filePath)
        currentHash = c.kindly(.currentHash)
    }
}

/// Answer from `DELETE /api/rules/{id}`.
struct RuleDeleteResponse: Decodable, Equatable, Sendable {
    var deleted: Bool
    var removedFile: Bool

    enum CodingKeys: String, CodingKey {
        case deleted
        case removedFile = "removed_file"
    }

    init(deleted: Bool = true, removedFile: Bool = false) {
        self.deleted = deleted
        self.removedFile = removedFile
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        deleted = c.kindly(.deleted) ?? true
        removedFile = c.kindly(.removedFile) ?? false
    }
}

/// Answer from `POST /api/rules/{id}/run`.
struct RuleRunStartResponse: Decodable, Equatable, Sendable {
    var run: RuleRun?
    var runID: String?
    var state: RuleRunState?

    enum CodingKeys: String, CodingKey {
        case run, state
        case runID = "run_id"
    }

    init(run: RuleRun? = nil, runID: String? = nil, state: RuleRunState? = nil) {
        self.run = run
        self.runID = runID ?? run?.runID
        self.state = state ?? run?.state
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        if let nested: RuleRun = c.kindly(.run) {
            self.init(run: nested)
            return
        }
        if let flat = try? RuleRun(from: decoder) {
            self.init(run: flat)
            return
        }
        self.init(
            run: nil,
            runID: c.kindly(.runID),
            state: (c.kindly(.state) as String?).flatMap { RuleRunState(rawValue: $0) ?? .unknown }
        )
    }
}

/// Answer from `POST /api/rules/{id}/steps/{step_run_id}/decide`.
struct RuleDecideResponse: Decodable, Equatable, Sendable {
    var ok: Bool
    var state: RuleStepState?
    var step: RuleStepRun?
    var run: RuleRun?
    var rule: RuleDetail?
    var error: String?

    enum CodingKeys: String, CodingKey {
        case ok, state, step, run, rule, error
    }

    init(
        ok: Bool = true,
        state: RuleStepState? = nil,
        step: RuleStepRun? = nil,
        run: RuleRun? = nil,
        rule: RuleDetail? = nil,
        error: String? = nil
    ) {
        self.ok = ok
        self.state = state ?? step?.state
        self.step = step
        self.run = run
        self.rule = rule
        self.error = error
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = c.kindly(.ok) ?? true
        let decodedStep: RuleStepRun? = c.kindly(.step)
        let decodedState = (c.kindly(.state) as String?).flatMap { RuleStepState(rawValue: $0) ?? .unknown }
        step = decodedStep
        state = decodedState ?? decodedStep?.state
        run = c.kindly(.run)
        rule = c.kindly(.rule)
        error = c.kindly(.error)
    }
}

/// Redacts a one-time signing secret so logs, dumps, and debug descriptions never reveal it.
struct RuleHookSecretBanner: Equatable, Sendable, CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    let hookURL: String?
    let secret: String

    var description: String { "RuleHookSecretBanner(hasURL: \(hookURL != nil), hasSecret: true)" }
    var debugDescription: String { description }
    var customMirror: Mirror {
        Mirror(self, children: ["hookURL": hookURL as Any, "hasSecret": true])
    }
}

// MARK: - Paths

/// Builds single-segment paths without pre-encoding so `URLComponents.path` encodes once.
enum RulesPath {
    static let root = "/api/rules"
    static let pauseAll = "/api/rules/pause-all"
    static let preview = "/api/rules/preview"
    static let suggestions = "/api/rules/suggestions"

    static func suggestion(_ id: String) throws -> String {
        "\(suggestions)/\(try ProjectPath.segment(id))"
    }

    static func suggestionAccept(_ id: String) throws -> String {
        "\(try suggestion(id))/accept"
    }

    static func suggestionSnooze(_ id: String) throws -> String {
        "\(try suggestion(id))/snooze"
    }

    static func suggestionNever(_ id: String) throws -> String {
        "\(try suggestion(id))/never"
    }

    static func rule(_ id: String) throws -> String {
        "\(root)/\(try ProjectPath.segment(id))"
    }

    static func enable(_ id: String) throws -> String {
        "\(try rule(id))/enable"
    }

    static func run(_ id: String) throws -> String {
        "\(try rule(id))/run"
    }

    static func runs(_ id: String) throws -> String {
        "\(try rule(id))/runs"
    }

    static func decideStep(ruleID: String, stepRunID: String) throws -> String {
        "\(try rule(ruleID))/steps/\(try ProjectPath.segment(stepRunID))/decide"
    }

    static func rotateHook(_ id: String) throws -> String {
        "\(try rule(id))/hook/rotate"
    }
}

// MARK: - Error mapping and hold decisions

enum RulesError {
    static func isOverviewMissing(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        return apiError.statusCode == 404 || apiError.statusCode == 405
    }

    static func isRouteMissing(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        return apiError.isMissingRoute || apiError.statusCode == 405
    }

    static func isFileMissing(_ error: Error) -> Bool {
        guard case let APIError.serverError(statusCode, message) = error, statusCode == 404 else {
            return false
        }
        return message.localizedCaseInsensitiveContains("file")
            || message.localizedCaseInsensitiveContains("not found")
    }

    static func isUnreachable(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        switch apiError {
        case .networkError, .relay: return true
        default: return false
        }
    }

    static func message(for error: Error, fallback: String? = nil, confirmFilesSafe: Bool = false) -> String? {
        if error is CancellationError { return nil }
        if isRouteMissing(error) {
            return Copy.Rules.updateMac
        }
        let core: String
        if let apiError = error as? APIError {
            switch apiError {
            case let .serverError(statusCode, text):
                let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty {
                    core = trimmed
                } else if statusCode == 409 {
                    core = Copy.Rules.stateChangedError
                } else if statusCode == 422 {
                    core = Copy.Rules.validationError
                } else if statusCode == 503 {
                    core = Copy.Rules.keyUnavailable
                } else {
                    core = apiError.errorDescription ?? fallback ?? Copy.Rules.validationError
                }
            case let .forbidden(text):
                let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
                core = trimmed.isEmpty ? Copy.Rules.agentRefused : trimmed
            default:
                core = apiError.errorDescription ?? fallback ?? Copy.Rules.validationError
            }
        } else {
            core = fallback ?? error.localizedDescription
        }
        guard confirmFilesSafe,
              !core.localizedCaseInsensitiveContains("file") else {
            return core
        }
        let withPeriod = core.hasSuffix(".") || core.hasSuffix("?") ? core : "\(core)."
        return "\(withPeriod) \(Copy.Rules.filesSafeNote)"
    }
}

enum RuleHoldError: Error, Equatable, Sendable {
    case missingPayloadHash
    case unreachable
    case invalidID

    var message: String {
        switch self {
        case .missingPayloadHash: return Copy.Rules.payloadMissingError
        case .unreachable: return Copy.Rules.macNotReachable
        case .invalidID: return Copy.Rules.validationError
        }
    }
}

/// Pure validation for `POST /api/rules/{id}/steps/{step_run_id}/decide` bound to `payload_sha256`.
struct RuleHoldDecision: Equatable, Sendable {
    let ruleID: String
    let stepRunID: String
    let request: RuleDecideRequest
    let requiresFreshAuth: Bool

    static func prepare(
        ruleID: String,
        stepRunID: String,
        decision: RuleDecision,
        effect: RuleStepEffect,
        isUncertain: Bool = false,
        payloadSHA256: String?,
        capabilities: RulesCapabilities
    ) -> Result<RuleHoldDecision, RuleHoldError> {
        guard capabilities.canApproveExternalOnce || capabilities.canPauseAll else {
            return .failure(.unreachable)
        }
        guard (try? ProjectPath.segment(ruleID)) != nil,
              (try? ProjectPath.segment(stepRunID)) != nil else {
            return .failure(.invalidID)
        }
        let trimmedHash = payloadSHA256?.trimmingCharacters(in: .whitespacesAndNewlines)
        let hash = (trimmedHash?.isEmpty == false) ? trimmedHash : nil
        // Fail closed on allow so no held action executes without an exact payload binding.
        if decision == .allow && hash == nil {
            return .failure(.missingPayloadHash)
        }
        let needsAuth: Bool
        switch decision {
        case .allow, .markDone:
            needsAuth = capabilities.requiresFreshAuthFor(effect: effect, isUncertain: isUncertain)
        case .deny, .cancel:
            needsAuth = false
        }
        return .success(RuleHoldDecision(
            ruleID: ruleID,
            stepRunID: stepRunID,
            request: RuleDecideRequest(decision: decision, payloadSHA256: hash),
            requiresFreshAuth: needsAuth
        ))
    }
}

private extension RulesCapabilities {
    func requiresFreshAuthFor(effect: RuleStepEffect, isUncertain: Bool) -> Bool {
        requiresFaceIDForExternalOnce && (isUncertain || effect.requiresFreshAuth)
    }
}

/// Checks which rule draft changes require a Mac instead of a paired phone.
enum RulePermissionScope {
    static func requiresMac(from old: RuleSpec?, to new: RuleSpec) -> Bool {
        if let old {
            if RuleDraftValidation.widensPermissions(from: old, to: new) { return true }
            if new.mayDo.commands != old.mayDo.commands { return true }
            if new.mayDo.paths != old.mayDo.paths { return true }
            let oldCommands = old.steps.filter { $0.kind == .command }
            let newCommands = new.steps.filter { $0.kind == .command }
            if newCommands != oldCommands { return true }
            return false
        }
        if new.place.projectRel != "." { return true }
        if !new.place.copy { return true }
        if new.mayDo.mode != .ask { return true }
        if !new.mayDo.commands.isEmpty { return true }
        if !new.mayDo.paths.isEmpty { return true }
        if new.stop.maxMinutes > RuleLimits.defaultMaxMinutes { return true }
        if new.stop.maxTokens > RuleLimits.defaultMaxTokens { return true }
        if new.stop.maxRunsPerDay > RuleLimits.defaultMaxRunsPerDay { return true }
        if new.stop.maxConsecutiveFailures > RuleLimits.defaultMaxConsecutiveFailures { return true }
        if new.steps.contains(where: { $0.kind == .command || $0.kind == .unknown || $0.effect != .readOnly }) {
            return true
        }
        return false
    }
}

// MARK: - Helper and transport protocols

protocol RulesSender: AnyObject, Sendable {
    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response
}

protocol RulesHelper: AnyObject, Sendable {
    func fetchRules() async throws -> RulesOverviewResponse
    func pauseAllRules(paused: Bool) async throws -> RulePauseAllResponse
    func previewRule(_ request: RulePreviewRequest) async throws -> RulePreviewResponse
    func fetchRuleSuggestions(path: String?) async throws -> [RuleSuggestion]
    func createRuleSuggestion(_ request: RuleSuggestionCreateRequest) async throws -> RuleSuggestion
    func acceptRuleSuggestion(id: String, _ request: RuleSuggestionAcceptRequest) async throws -> RuleSuggestionActionResponse
    func snoozeRuleSuggestion(id: String) async throws -> RuleSuggestionActionResponse
    func neverRuleSuggestion(id: String) async throws -> RuleSuggestionActionResponse
    func dismissRuleSuggestion(id: String) async throws -> RuleSuggestionActionResponse
    func createRule(_ request: RuleCreateRequest) async throws -> RuleMutationResponse
    func fetchRule(id: String) async throws -> RuleDetail
    func updateRule(id: String, _ request: RuleUpdateRequest) async throws -> RuleMutationResponse
    func deleteRule(id: String, _ request: RuleDeleteRequest) async throws -> RuleDeleteResponse
    func setRuleEnabled(id: String, _ request: RuleEnableRequest) async throws -> RuleMutationResponse
    func runRule(id: String, _ request: RuleRunRequest) async throws -> RuleRunStartResponse
    func fetchRuleRuns(id: String, limit: Int, offset: Int) async throws -> RuleRunsResponse
    func decideRuleStep(ruleID: String, stepRunID: String, _ request: RuleDecideRequest) async throws -> RuleDecideResponse
    func rotateRuleHookSecret(id: String) async throws -> RuleHookRotateResponse
}

extension RulesHelper {
    /// Treats 404/405 on `GET /api/rules` as an older helper so entry rows hide cleanly.
    func fetchRulesStatus() async throws -> RulesOverviewResult {
        do {
            return RulesOverviewResult(overview: try await fetchRules(), isSupported: true)
        } catch let error where RulesError.isOverviewMissing(error) {
            return RulesOverviewResult(overview: nil, isSupported: false)
        }
    }

    func fetchRuleRuns(id: String) async throws -> RuleRunsResponse {
        try await fetchRuleRuns(id: id, limit: RuleLimits.historyPageSize, offset: 0)
    }

    func fetchRuleSuggestions() async throws -> [RuleSuggestion] {
        try await fetchRuleSuggestions(path: nil)
    }

    func executeHoldDecision(_ prepared: RuleHoldDecision) async throws -> RuleDecideResponse {
        try await decideRuleStep(
            ruleID: prepared.ruleID,
            stepRunID: prepared.stepRunID,
            prepared.request
        )
    }
}

private struct EmptyRulesBody: Encodable {}

extension RulesHelper where Self: RulesSender {
    func fetchRules() async throws -> RulesOverviewResponse {
        try await send(method: "GET", path: RulesPath.root, queryItems: [], timeout: 20)
    }

    func pauseAllRules(paused: Bool) async throws -> RulePauseAllResponse {
        try await send(
            method: "POST",
            path: RulesPath.pauseAll,
            queryItems: [],
            body: RulePauseAllRequest(paused: paused),
            timeout: 20
        )
    }

    func previewRule(_ request: RulePreviewRequest) async throws -> RulePreviewResponse {
        try await send(method: "POST", path: RulesPath.preview, queryItems: [], body: request, timeout: 30)
    }

    func fetchRuleSuggestions(path: String?) async throws -> [RuleSuggestion] {
        var query: [URLQueryItem] = []
        if let path, !path.isEmpty {
            query.append(URLQueryItem(name: "path", value: path))
        }
        let response: RuleSuggestionsResponse = try await send(
            method: "GET",
            path: RulesPath.suggestions,
            queryItems: query,
            timeout: 20
        )
        return response.suggestions
    }

    func createRuleSuggestion(_ request: RuleSuggestionCreateRequest) async throws -> RuleSuggestion {
        let result: CreatedRuleSuggestion = try await send(
            method: "POST", path: RulesPath.suggestions, queryItems: [], body: request, timeout: 20
        )
        return result.suggestion
    }

    func acceptRuleSuggestion(id: String, _ request: RuleSuggestionAcceptRequest) async throws -> RuleSuggestionActionResponse {
        try await send(
            method: "POST",
            path: try RulesPath.suggestionAccept(id),
            queryItems: [],
            body: request,
            timeout: 30
        )
    }

    func snoozeRuleSuggestion(id: String) async throws -> RuleSuggestionActionResponse {
        try await send(
            method: "POST",
            path: try RulesPath.suggestionSnooze(id),
            queryItems: [],
            body: EmptyRulesBody(),
            timeout: 20
        )
    }

    func neverRuleSuggestion(id: String) async throws -> RuleSuggestionActionResponse {
        try await send(
            method: "POST",
            path: try RulesPath.suggestionNever(id),
            queryItems: [],
            body: EmptyRulesBody(),
            timeout: 20
        )
    }

    func dismissRuleSuggestion(id: String) async throws -> RuleSuggestionActionResponse {
        try await send(method: "DELETE", path: try RulesPath.suggestion(id), queryItems: [], timeout: 20)
    }

    func createRule(_ request: RuleCreateRequest) async throws -> RuleMutationResponse {
        try await send(method: "POST", path: RulesPath.root, queryItems: [], body: request, timeout: 30)
    }

    func fetchRule(id: String) async throws -> RuleDetail {
        try await send(method: "GET", path: try RulesPath.rule(id), queryItems: [], timeout: 20)
    }

    func updateRule(id: String, _ request: RuleUpdateRequest) async throws -> RuleMutationResponse {
        try await send(method: "PATCH", path: try RulesPath.rule(id), queryItems: [], body: request, timeout: 30)
    }

    func deleteRule(id: String, _ request: RuleDeleteRequest) async throws -> RuleDeleteResponse {
        try await send(method: "DELETE", path: try RulesPath.rule(id), queryItems: [], body: request, timeout: 30)
    }

    func setRuleEnabled(id: String, _ request: RuleEnableRequest) async throws -> RuleMutationResponse {
        try await send(method: "POST", path: try RulesPath.enable(id), queryItems: [], body: request, timeout: 20)
    }

    func runRule(id: String, _ request: RuleRunRequest) async throws -> RuleRunStartResponse {
        try await send(method: "POST", path: try RulesPath.run(id), queryItems: [], body: request, timeout: 30)
    }

    func fetchRuleRuns(id: String, limit: Int, offset: Int) async throws -> RuleRunsResponse {
        let query = [
            URLQueryItem(name: "limit", value: String(max(1, min(limit, RuleLimits.historyPageSize)))),
            URLQueryItem(name: "offset", value: String(max(0, offset))),
        ]
        return try await send(method: "GET", path: try RulesPath.runs(id), queryItems: query, timeout: 20)
    }

    func decideRuleStep(ruleID: String, stepRunID: String, _ request: RuleDecideRequest) async throws -> RuleDecideResponse {
        try await send(
            method: "POST",
            path: try RulesPath.decideStep(ruleID: ruleID, stepRunID: stepRunID),
            queryItems: [],
            body: request,
            timeout: 30
        )
    }

    func rotateRuleHookSecret(id: String) async throws -> RuleHookRotateResponse {
        try await send(
            method: "POST",
            path: try RulesPath.rotateHook(id),
            queryItems: [],
            body: EmptyRulesBody(),
            timeout: 20
        )
    }
}

extension APIClient: RulesSender, RulesHelper {}

// MARK: - View-independent state models

@MainActor
@Observable
final class RulesListModel {
    private(set) var response: RulesOverviewResponse
    private(set) var isSupported = true
    private(set) var hasLoaded = false
    private(set) var isReachable = true
    private(set) var isLoading = false
    private(set) var isTogglingAll = false
    private(set) var togglingRuleIDs: Set<String> = []
    private(set) var busySuggestionIDs: Set<String> = []
    private(set) var problem: String?
    private(set) var problemFilePath: String?
    var query = ""
    var activeExpanded = false
    var pausedExpanded = false

    let device: AgentInfo.Device
    @ObservationIgnored private let client: any RulesHelper
    @ObservationIgnored private var generation: UInt64 = 0
    @ObservationIgnored private var activeLoadToken: UInt64 = 0
    @ObservationIgnored private var loadSequence: UInt64 = 0

    init(
        client: any RulesHelper,
        device: AgentInfo.Device = .this,
        cached: RulesOverviewResponse = RulesOverviewResponse()
    ) {
        self.client = client
        self.device = device
        self.response = cached
        if !cached.rules.isEmpty || !cached.waiting.isEmpty || !cached.suggestions.isEmpty {
            self.hasLoaded = true
        }
    }

    func overview(isAccessibilitySize: Bool = false) -> RulesOverview {
        RulesOverview.make(
            response: response,
            query: query,
            activeExpanded: activeExpanded,
            pausedExpanded: pausedExpanded,
            hasLoaded: hasLoaded,
            isReachable: isReachable,
            problem: problem,
            device: device,
            isAccessibilitySize: isAccessibilitySize
        )
    }

    func load() async {
        generation &+= 1
        activeLoadToken &+= 1
        let token = generation
        let loadToken = activeLoadToken
        isLoading = true
        defer { if loadToken == activeLoadToken { isLoading = false } }
        do {
            let result = try await client.fetchRulesStatus()
            guard token == generation else {
                // Keep newer mutation state, but finish initial loading so the UI never stalls.
                if !hasLoaded {
                    isSupported = result.isSupported
                    isReachable = true
                    hasLoaded = true
                }
                return
            }
            loadSequence &+= 1
            isSupported = result.isSupported
            isReachable = true
            hasLoaded = true
            if let overview = result.overview {
                response = overview
                problem = nil
                problemFilePath = nil
            } else {
                problem = Copy.Rules.updateMac
                problemFilePath = nil
            }
        } catch is CancellationError {
            return
        } catch {
            guard token == generation else { return }
            if RulesError.isUnreachable(error) {
                isReachable = false
                problem = Copy.Rules.macNotReachable
            } else {
                isReachable = true
                problem = RulesError.message(for: error, confirmFilesSafe: true)
            }
        }
    }

    func setPausedAll(_ paused: Bool) async {
        guard isSupported, isReachable, !isTogglingAll else { return }
        generation &+= 1
        let seq = loadSequence
        let previous = response.pausedAll
        response.pausedAll = paused
        isTogglingAll = true
        problem = nil
        problemFilePath = nil
        defer { isTogglingAll = false }
        do {
            let answer = try await client.pauseAllRules(paused: paused)
            guard seq == loadSequence else { return }
            response.pausedAll = answer.pausedAll
            response.diskPaused = answer.diskPaused
        } catch is CancellationError {
            if seq == loadSequence { response.pausedAll = previous }
        } catch {
            guard seq == loadSequence else { return }
            response.pausedAll = previous
            if RulesError.isUnreachable(error) {
                isReachable = false
            }
            problem = RulesError.message(for: error, confirmFilesSafe: true)
        }
    }

    /// Returns `true` when the caller should open the rule's `file_changed` diff review.
    @discardableResult
    func setRuleEnabled(id: String, enabled: Bool) async -> Bool {
        guard isSupported, isReachable, !togglingRuleIDs.contains(id),
              let index = response.rules.firstIndex(where: { $0.id == id }) else {
            return false
        }
        let rule = response.rules[index]
        let capabilities = RulesCapabilities.forDevice(device, isReachable: isReachable)
        if enabled && !capabilities.canEnable(rule) {
            if rule.isFileChanged { return true }
            problem = Copy.Rules.finishOnMac
            return false
        }
        generation &+= 1
        let seq = loadSequence
        let previous = rule
        response.rules[index].enabled = enabled
        if enabled { response.rules[index].pausedReason = nil }
        response.counts = RuleCounts(rules: response.rules, waiting: response.waiting, suggestions: response.suggestions)
        togglingRuleIDs.insert(id)
        problem = nil
        problemFilePath = nil
        defer { togglingRuleIDs.remove(id) }
        do {
            let expectedHash = rule.currentHash ?? rule.enabledHash
            let answer = try await client.setRuleEnabled(
                id: id,
                RuleEnableRequest(enabled: enabled, expectedHash: expectedHash)
            )
            guard seq == loadSequence else { return false }
            applyDetail(answer.rule, at: id)
            return answer.rule.isFileChanged
        } catch is CancellationError {
            if seq == loadSequence { restoreRule(previous) }
            return false
        } catch {
            guard seq == loadSequence else { return false }
            restoreRule(previous)
            if RulesError.isUnreachable(error) {
                isReachable = false
            }
            problem = RulesError.message(for: error, confirmFilesSafe: true)
            problemFilePath = previous.filePath
            return previous.isFileChanged
        }
    }

    func snoozeSuggestion(id: String) async {
        await updateSuggestion(id: id) { try await self.client.snoozeRuleSuggestion(id: id) }
    }

    func neverSuggestion(id: String) async {
        await updateSuggestion(id: id) { try await self.client.neverRuleSuggestion(id: id) }
    }

    func dismissSuggestion(id: String) async {
        await updateSuggestion(id: id) { try await self.client.dismissRuleSuggestion(id: id) }
    }

    func acceptSuggestion(
        id: String,
        expectedHash: String?,
        sentence: String? = nil
    ) async -> RuleSuggestionActionResponse? {
        guard isSupported, isReachable, !busySuggestionIDs.contains(id),
              let suggestion = response.suggestions.first(where: { $0.id == id }) else {
            return nil
        }
        if suggestion.isMacOnlyToAccept && device != .mac {
            problem = Copy.Rules.finishOnMac
            return nil
        }
        generation &+= 1
        let seq = loadSequence
        busySuggestionIDs.insert(id)
        problem = nil
        defer { busySuggestionIDs.remove(id) }
        do {
            let answer = try await client.acceptRuleSuggestion(
                id: id,
                RuleSuggestionAcceptRequest(confirm: true, expectedHash: expectedHash, sentence: sentence, enable: false)
            )
            guard seq == loadSequence else { return answer }
            response.suggestions.removeAll { $0.id == id }
            if let rule = answer.rule {
                applyDetail(rule, at: rule.id)
            }
            response.counts = RuleCounts(rules: response.rules, waiting: response.waiting, suggestions: response.suggestions)
            return answer
        } catch is CancellationError {
            return nil
        } catch {
            if seq == loadSequence {
                problem = RulesError.message(for: error, confirmFilesSafe: true)
            }
            return nil
        }
    }

    private func updateSuggestion(id: String, work: @escaping () async throws -> RuleSuggestionActionResponse) async {
        guard isSupported, isReachable, !busySuggestionIDs.contains(id),
              let index = response.suggestions.firstIndex(where: { $0.id == id }) else {
            return
        }
        generation &+= 1
        let seq = loadSequence
        let removed = response.suggestions.remove(at: index)
        response.counts = RuleCounts(rules: response.rules, waiting: response.waiting, suggestions: response.suggestions)
        busySuggestionIDs.insert(id)
        problem = nil
        defer { busySuggestionIDs.remove(id) }
        do {
            _ = try await work()
        } catch is CancellationError {
            if seq == loadSequence, !response.suggestions.contains(where: { $0.id == removed.id }) {
                response.suggestions.insert(removed, at: min(index, response.suggestions.count))
                response.counts = RuleCounts(rules: response.rules, waiting: response.waiting, suggestions: response.suggestions)
            }
        } catch {
            guard seq == loadSequence else { return }
            if !response.suggestions.contains(where: { $0.id == removed.id }) {
                response.suggestions.insert(removed, at: min(index, response.suggestions.count))
                response.counts = RuleCounts(rules: response.rules, waiting: response.waiting, suggestions: response.suggestions)
            }
            problem = RulesError.message(for: error, confirmFilesSafe: true)
        }
    }

    private func restoreRule(_ previous: RuleSummary) {
        if let index = response.rules.firstIndex(where: { $0.id == previous.id }) {
            response.rules[index] = previous
            response.counts = RuleCounts(rules: response.rules, waiting: response.waiting, suggestions: response.suggestions)
        }
    }

    private func applyDetail(_ detail: RuleDetail, at id: String) {
        if let index = response.rules.firstIndex(where: { $0.id == id }) {
            response.rules[index].enabled = detail.enabled
            response.rules[index].enabledHash = detail.enabledHash
            response.rules[index].currentHash = detail.currentHash
            response.rules[index].pausedReason = detail.pausedReason
            response.rules[index].consecutiveFailures = detail.consecutiveFailures
            response.rules[index].alertedStop = detail.alertedStop
            response.rules[index].nextDueAt = detail.nextDueAt
            response.rules[index].updatedAt = detail.updatedAt
        } else {
            response.rules.append(RuleSummary(
                id: detail.id,
                name: detail.spec?.name,
                sentence: detail.spec?.sentence ?? "",
                projectPath: detail.projectPath,
                filePath: detail.filePath,
                enabled: detail.enabled,
                enabledHash: detail.enabledHash,
                currentHash: detail.currentHash,
                pausedReason: detail.pausedReason,
                consecutiveFailures: detail.consecutiveFailures,
                alertedStop: detail.alertedStop,
                nextDueAt: detail.nextDueAt,
                triggerKind: detail.spec?.when.kind,
                waitingCount: detail.heldSteps.count,
                hasWebhook: detail.hookURL != nil || detail.spec?.when.kind == .webhook,
                updatedAt: detail.updatedAt
            ))
        }
        response.counts = RuleCounts(rules: response.rules, waiting: response.waiting, suggestions: response.suggestions)
    }
}

@MainActor
@Observable
final class RuleEditorModel {
    var sentence: String
    var projectPath: String
    var draft: RuleSpec
    let editingRuleID: String?
    let originalSpec: RuleSpec?
    let expectedHash: String?
    let isRuleEnabled: Bool
    let device: AgentInfo.Device

    private(set) var lastThreeRuns: [String] = []
    private(set) var dstNote: String?
    private(set) var parseSource: String?
    private(set) var parseNote: String?
    private(set) var isPreviewing = false
    private(set) var isSaving = false
    private(set) var validationErrors: [RuleDraftValidation.ValidationError] = []
    private(set) var problem: String?

    @ObservationIgnored private let client: any RulesHelper

    init(
        client: any RulesHelper,
        projectPath: String,
        editing: RuleDetail? = nil,
        prefilledSentence: String? = nil,
        device: AgentInfo.Device = .this
    ) {
        self.client = client
        self.device = device
        let baseSpec = editing?.spec ?? RuleSpec(
            sentence: prefilledSentence ?? "",
            place: RuleWhere(projectPath: projectPath)
        )
        self.editingRuleID = editing?.id
        self.originalSpec = editing?.spec
        self.expectedHash = editing?.currentHash ?? editing?.enabledHash
        self.isRuleEnabled = editing?.enabled ?? false
        self.projectPath = editing?.projectPath.isEmpty == false ? editing!.projectPath : projectPath
        self.sentence = prefilledSentence ?? baseSpec.sentence
        self.draft = baseSpec
    }

    var isEditing: Bool { editingRuleID != nil }
    var canEditRestrictedFields: Bool { device == .mac }

    var willPauseForWidening: Bool {
        guard isRuleEnabled, let originalSpec else { return false }
        return RuleDraftValidation.widensPermissions(from: originalSpec, to: draft)
    }

    var formattedLastThreeRuns: String? {
        RuleFormatting.lastThreeRuns(lastThreeRuns, zoneIdentifier: draft.when.zone)
    }

    var formattedDSTNote: String? {
        RuleFormatting.dstNote(for: dstNote)
            ?? (draft.when.kind == .schedule
                ? RuleFormatting.dstNote(days: draft.when.days, time: draft.when.time, zoneIdentifier: draft.when.zone)
                : nil)
    }

    func setMode(_ mode: RulePermissionMode) {
        draft.mayDo.mode = mode
        if mode != .ask {
            draft.place.copy = true
            return
        }
        for index in draft.steps.indices where draft.steps[index].kind == .agent && draft.steps[index].effect == .localCopy {
            draft.steps[index].effect = .readOnly
        }
    }

    func removeStep(at index: Int) {
        guard draft.steps.indices.contains(index) else { return }
        draft.steps.remove(at: index)
    }

    @discardableResult
    func preview() async -> Bool {
        let trimmed = sentence.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, !isPreviewing else { return false }
        isPreviewing = true
        parseNote = nil
        problem = nil
        defer { isPreviewing = false }
        do {
            let zone = draft.when.zone.isEmpty ? TimeZone.current.identifier : draft.when.zone
            let answer = try await client.previewRule(
                RulePreviewRequest(sentence: trimmed, projectPath: projectPath, zone: zone)
            )
            var didUpdateDraft = false
            if var parts = answer.parts {
                parts.place.projectPath = nil
                if let editingRuleID {
                    // When editing, merge trigger changes without clobbering saved ID or permissions.
                    var merged = draft
                    merged.id = editingRuleID
                    merged.sentence = trimmed
                    merged.when = parts.when
                    merged.place.projectPath = nil
                    if merged.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && !parts.name.isEmpty {
                        merged.name = parts.name
                    }
                    draft = merged
                } else {
                    if parts.sentence.isEmpty { parts.sentence = trimmed }
                    draft = parts
                }
                didUpdateDraft = true
            }
            lastThreeRuns = answer.lastThreeRuns
            dstNote = answer.dstNote
            parseSource = answer.source
            parseNote = answer.parseNote
            validationErrors = []
            return didUpdateDraft
        } catch is CancellationError {
            return false
        } catch {
            // Keep the typed sentence so the person can adjust fields by hand.
            parseNote = RulesError.message(for: error, fallback: Copy.Rules.previewFallbackNote)
            return false
        }
    }

    func save() async -> RuleMutationResponse? {
        guard !isSaving else { return nil }
        var spec = draft
        spec.sentence = sentence.trimmingCharacters(in: .whitespacesAndNewlines)
        if let editingRuleID {
            spec.id = editingRuleID
        } else if spec.id.isEmpty {
            spec.id = RuleDraftValidation.slug(from: spec.name)
        }
        // `where.project_path` is rejected by rules_file.py; project path rides at top level.
        spec.place.projectPath = nil
        if device != .mac && RulePermissionScope.requiresMac(from: originalSpec, to: spec) {
            problem = Copy.Rules.finishOnMac
            return nil
        }
        if spec.steps.isEmpty {
            let prompt = spec.sentence.isEmpty ? spec.name.trimmingCharacters(in: .whitespacesAndNewlines) : spec.sentence
            let effect: RuleStepEffect = (spec.mayDo.mode == .ask || spec.mayDo.mode == .plan) ? .readOnly : .localCopy
            spec.steps = [RuleStep(id: "run", kind: .agent, effect: effect, prompt: prompt, when: .always, retries: 0, timeoutSeconds: 180)]
        }
        var errors = RuleDraftValidation.validate(spec, requireSteps: true)
        if spec.id.isEmpty && !spec.name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            errors.append(.init(field: .slug, message: Copy.Rules.slugInvalidError))
        }
        if spec.mayDo.mode == .ask && spec.steps.contains(where: { $0.kind == .command || $0.effect == .localCopy }) {
            errors.append(.init(field: .steps, message: Copy.Rules.askModeStepError))
        }
        validationErrors = errors
        guard errors.isEmpty else {
            problem = errors.first?.message ?? Copy.Rules.validationError
            return nil
        }
        draft = spec
        isSaving = true
        problem = nil
        defer { isSaving = false }
        do {
            if let editingRuleID {
                return try await client.updateRule(
                    id: editingRuleID,
                    RuleUpdateRequest(spec: spec, expectedHash: expectedHash, confirm: true)
                )
            }
            return try await client.createRule(
                RuleCreateRequest(projectPath: projectPath, spec: spec, confirm: true)
            )
        } catch is CancellationError {
            return nil
        } catch {
            problem = RulesError.message(for: error, confirmFilesSafe: true)
            return nil
        }
    }
}

@MainActor
@Observable
final class RuleDetailModel {
    private(set) var rule: RuleDetail?
    private(set) var runs: [RuleRun] = []
    private(set) var runsTotal = 0
    private(set) var runsOffset = 0
    private(set) var runsHasMore = false
    private(set) var isSupported = true
    private(set) var isReachable = true
    private(set) var hasLoaded = false
    private(set) var isLoading = false
    private(set) var isLoadingRuns = false
    private(set) var isBusy = false
    private(set) var isFileMissing = false
    private(set) var problem: String?
    private(set) var oneTimeSecret: RuleHookSecretBanner?

    let ruleID: String
    let device: AgentInfo.Device
    @ObservationIgnored private let client: any RulesHelper
    @ObservationIgnored private var generation: UInt64 = 0
    @ObservationIgnored private var activeLoadToken: UInt64 = 0
    @ObservationIgnored private var loadSequence: UInt64 = 0

    init(
        client: any RulesHelper,
        ruleID: String,
        device: AgentInfo.Device = .this,
        initialDetail: RuleDetail? = nil,
        oneTimeSecret: RuleHookSecretBanner? = nil
    ) {
        self.client = client
        self.ruleID = ruleID
        self.device = device
        self.rule = initialDetail
        self.oneTimeSecret = device == .mac ? oneTimeSecret : nil
    }

    var heldSteps: [RuleStepRun] {
        var seen: Set<String> = []
        var result: [RuleStepRun] = []
        let candidates = (rule?.heldSteps ?? []) + (rule?.activeRun?.steps.filter(\.isHeld) ?? [])
        for step in candidates where seen.insert(step.stepRunID).inserted {
            result.append(step)
        }
        return result
    }

    var canRunNow: Bool {
        guard isReachable, isSupported, !isBusy, let rule else { return false }
        return rule.enabled && !rule.isFileChanged && !rule.isDiskLow && rule.pausedReasonKind == nil && rule.activeRun == nil
    }

    func presentOneTimeSecret(hookURL: String?, secret: String?) {
        guard device == .mac, let secret, !secret.isEmpty else { return }
        oneTimeSecret = RuleHookSecretBanner(hookURL: hookURL, secret: secret)
    }

    func clearOneTimeSecret() {
        oneTimeSecret = nil
    }

    func load() async {
        generation &+= 1
        let token = generation
        isLoading = true
        problem = nil
        defer { if token == generation { isLoading = false } }
        do {
            let detail = try await client.fetchRule(id: ruleID)
            guard token == generation else { return }
            rule = detail
            isSupported = true
            isReachable = true
            isFileMissing = false
            hasLoaded = true
            await loadRuns(reset: true, token: token)
        } catch is CancellationError {
            return
        } catch {
            guard token == generation else { return }
            hasLoaded = true
            if RulesError.isRouteMissing(error) {
                isSupported = false
                problem = Copy.Rules.updateMac
            } else if RulesError.isUnreachable(error) {
                isReachable = false
                problem = Copy.Rules.macNotReachable
            } else {
                isFileMissing = RulesError.isFileMissing(error)
                problem = RulesError.message(for: error, confirmFilesSafe: true)
            }
        }
    }

    func loadMoreRuns() async {
        guard runsHasMore, !isLoadingRuns, isReachable else { return }
        await loadRuns(reset: false, token: generation)
    }

    func setEnabled(_ enabled: Bool) async -> Bool {
        guard let current = rule, isReachable, !isBusy else { return false }
        let summary = RuleSummary(
            id: current.id,
            enabled: current.enabled,
            enabledHash: current.enabledHash,
            currentHash: current.currentHash,
            pausedReason: current.pausedReason
        )
        let capabilities = RulesCapabilities.forDevice(device, isReachable: isReachable)
        if enabled && !capabilities.canEnable(summary) {
            problem = Copy.Rules.finishOnMac
            return false
        }
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let answer = try await client.setRuleEnabled(
                id: current.id,
                RuleEnableRequest(enabled: enabled, expectedHash: current.currentHash ?? current.enabledHash)
            )
            rule = answer.rule
            return true
        } catch is CancellationError {
            return false
        } catch {
            problem = RulesError.message(for: error, confirmFilesSafe: true)
            return false
        }
    }

    func runNow() async -> RuleRunStartResponse? {
        guard isReachable, !isBusy, let current = rule else { return nil }
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let answer = try await client.runRule(id: current.id, RuleRunRequest(confirm: true))
            if let started = answer.run {
                rule?.activeRun = started
            }
            return answer
        } catch is CancellationError {
            return nil
        } catch {
            problem = RulesError.message(for: error, confirmFilesSafe: true)
            return nil
        }
    }

    @discardableResult
    func decide(
        step: RuleStepRun,
        decision: RuleDecision,
        requireFreshAuth: (() async -> Bool)? = nil
    ) async -> Bool {
        await submitDecision(
            stepRunID: step.stepRunID,
            decision: decision,
            effect: step.effect,
            isUncertain: step.isUncertain,
            payloadSHA256: step.payloadSHA256,
            requireFreshAuth: requireFreshAuth
        )
    }

    @discardableResult
    func decide(
        waiting: RuleWaitingItem,
        decision: RuleDecision,
        requireFreshAuth: (() async -> Bool)? = nil
    ) async -> Bool {
        guard let stepRunID = waiting.stepRunID, !stepRunID.isEmpty else {
            problem = Copy.Rules.validationError
            return false
        }
        return await submitDecision(
            stepRunID: stepRunID,
            decision: decision,
            effect: waiting.effect,
            isUncertain: waiting.kind == .uncertain,
            payloadSHA256: waiting.payloadSHA256,
            requireFreshAuth: requireFreshAuth
        )
    }

    func rotateHookSecret() async -> Bool {
        guard device == .mac else {
            problem = Copy.Rules.macOnlyHook
            return false
        }
        guard isReachable, !isBusy else { return false }
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let answer = try await client.rotateRuleHookSecret(id: ruleID)
            if let url = answer.hookURL { rule?.hookURL = url }
            if let secret = answer.webhookSecret, !secret.isEmpty {
                oneTimeSecret = RuleHookSecretBanner(hookURL: answer.hookURL ?? rule?.hookURL, secret: secret)
            }
            return true
        } catch is CancellationError {
            return false
        } catch {
            problem = RulesError.message(for: error, confirmFilesSafe: true)
            return false
        }
    }

    func deleteRule(removeFile: Bool) async -> Bool {
        guard isReachable, !isBusy else { return false }
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let answer = try await client.deleteRule(
                id: ruleID,
                RuleDeleteRequest(removeFile: removeFile, confirm: true)
            )
            return answer.deleted
        } catch is CancellationError {
            return false
        } catch {
            problem = RulesError.message(for: error, confirmFilesSafe: true)
            return false
        }
    }

    private func submitDecision(
        stepRunID: String,
        decision: RuleDecision,
        effect: RuleStepEffect,
        isUncertain: Bool,
        payloadSHA256: String?,
        requireFreshAuth: (() async -> Bool)?
    ) async -> Bool {
        guard !isBusy else { return false }
        let capabilities = RulesCapabilities.forDevice(device, isReachable: isReachable)
        let prepared: RuleHoldDecision
        switch RuleHoldDecision.prepare(
            ruleID: ruleID,
            stepRunID: stepRunID,
            decision: decision,
            effect: effect,
            isUncertain: isUncertain,
            payloadSHA256: payloadSHA256,
            capabilities: capabilities
        ) {
        case let .success(value): prepared = value
        case let .failure(error):
            problem = error.message
            return false
        }
        isBusy = true
        problem = nil
        defer { isBusy = false }
        if prepared.requiresFreshAuth {
            guard let requireFreshAuth else {
                problem = Copy.Rules.finishOnMac
                return false
            }
            guard await requireFreshAuth() else { return false }
        }
        do {
            let answer = try await client.executeHoldDecision(prepared)
            if let updatedRule = answer.rule {
                rule = updatedRule
            } else if answer.ok {
                rule?.heldSteps.removeAll { $0.stepRunID == stepRunID }
                if let idx = rule?.activeRun?.steps.firstIndex(where: { $0.stepRunID == stepRunID }) {
                    if let updatedStep = answer.step {
                        rule?.activeRun?.steps[idx] = updatedStep
                    } else if let newState = answer.state {
                        rule?.activeRun?.steps[idx].state = newState
                    }
                }
            }
            if answer.ok || answer.rule != nil, let updatedRun = answer.run {
                rule?.activeRun = updatedRun
            }
            if !answer.ok {
                problem = answer.error ?? Copy.Rules.validationError
            }
            return answer.ok
        } catch is CancellationError {
            return false
        } catch {
            problem = RulesError.message(for: error, confirmFilesSafe: true)
            return false
        }
    }

    private func loadRuns(reset: Bool, token: UInt64) async {
        isLoadingRuns = true
        defer { if token == generation { isLoadingRuns = false } }
        let offset = reset ? 0 : runsOffset + runs.count
        do {
            let page = try await client.fetchRuleRuns(id: ruleID, limit: RuleLimits.historyPageSize, offset: offset)
            guard token == generation else { return }
            if reset {
                runs = page.runs
                runsOffset = page.offset
            } else {
                let existing = Set(runs.map(\.runID))
                runs.append(contentsOf: page.runs.filter { !existing.contains($0.runID) })
            }
            runsTotal = page.total
            runsHasMore = page.hasMore
        } catch is CancellationError {
            return
        } catch {
            guard token == generation else { return }
            if !RulesError.isRouteMissing(error) {
                problem = RulesError.message(for: error, confirmFilesSafe: true)
            }
        }
    }
}
