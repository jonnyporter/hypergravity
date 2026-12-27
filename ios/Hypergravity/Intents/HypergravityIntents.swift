import AppIntents
import Foundation
import SwiftUI
import UIKit
import WidgetKit

// MARK: - Shared credential and snapshot coordination

extension ConnectionConfig {
    /// Converts the main app's pairing record into the minimal payload mirrored for widgets.
    var widgetCredentials: WidgetConnectionCredentials {
        let widgetRoute: WidgetRoute
        switch activeRoute {
        case .lan: widgetRoute = .lan
        case .tailscale: widgetRoute = .tailscale
        case .wormhole: widgetRoute = .wormhole
        }
        return WidgetConnectionCredentials(
            macName: macName,
            lanURL: normalizedLANURL,
            tailscaleURL: normalizedTailscaleURL,
            wormholeURL: normalizedWormholeURL,
            wormholeRoomID: wormholeRoomID,
            wormholeKey: wormholeKey,
            token: token,
            activeRoute: widgetRoute,
            serverID: serverID
        )
    }
}

/// Serializes `GlanceSnapshotStore` reads and writes across the app, NSE, and widget extension.
enum GlanceSnapshotCoordinator {
    private static let lock = NSLock()
    private static let lockURL: URL = {
        let base = FileManager.default.containerURL(
            forSecurityApplicationGroupIdentifier: GlanceSnapshotStore.defaultAppGroup
        ) ?? FileManager.default.temporaryDirectory
        return base.appendingPathComponent("glance.snapshot.lock")
    }()

    static func withLock<T>(_ body: () -> T) -> T {
        lock.lock()
        defer { lock.unlock() }
        var coordError: NSError?
        var result: T?
        let coordinator = NSFileCoordinator(filePresenter: nil)
        coordinator.coordinate(writingItemAt: lockURL, options: [], error: &coordError) { _ in
            result = body()
        }
        if let result {
            return result
        }
        return body()
    }

    static func save(_ snapshot: GlanceSnapshot, store: GlanceSnapshotStore = GlanceSnapshotStore()) {
        withLock { store.save(snapshot) }
    }

    static func clear(store: GlanceSnapshotStore = GlanceSnapshotStore()) {
        withLock { store.clear() }
    }

    /// True when visible widget content changed, avoiding unnecessary reloads for timestamp-only polls.
    static func hasVisibleChange(from old: GlanceSnapshot?, to new: GlanceSnapshot) -> Bool {
        guard let old else { return true }
        return old.counts != new.counts
            || old.phase != new.phase
            || old.top != new.top
            || old.limits != new.limits
            || old.widgets != new.widgets
            || old.supportsPinLater != new.supportsPinLater
            || (old.lastFailedAt != nil) != (new.lastFailedAt != nil)
    }
}

// MARK: - Glance, widget, message, and decision API calls

enum GlanceFetchResult: Equatable, Sendable {
    case loaded(GlanceSnapshot)
    case unsupported(fallback: GlanceSnapshot)
}

enum WidgetsFetchResult: Equatable, Sendable {
    case loaded([AgentWidget])
    case unsupported
}

enum GlanceSnapshotBuilder {
    static func isSnoozed(laterUntil: String?, now: Date = Date()) -> Bool {
        guard let raw = laterUntil?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return false
        }
        if raw == "needs_you" {
            return true
        }
        guard let wake = GlanceTimestamp.parseISO8601(raw) else {
            return false
        }
        return wake > now
    }

    /// Fallback snapshot for older helpers without `GET /api/glance` (limits and custom widgets hidden).
    static func fromSessions(
        _ sessions: [SessionSummary],
        supportsPinLater: Bool,
        now: Date = Date()
    ) -> GlanceSnapshot {
        var needsYou = 0
        var working = 0
        var ready = 0
        var ranked: [(rank: Int, order: Int, session: SessionSummary, state: Work.State)] = []

        for session in sessions {
            if session.isArchived || isSnoozed(laterUntil: session.laterUntil, now: now) {
                continue
            }
            let state = WorkNotifications.effectiveState(of: session)
            let rank: Int
            switch state {
            case .needsYou:
                needsYou += 1
                rank = 0
            case .working:
                working += 1
                rank = 1
            case .ready:
                ready += 1
                rank = 2
            case .done:
                continue
            }
            ranked.append((rank, session.work?.order ?? Int.max, session, state))
        }

        let topEntry = ranked.min { lhs, rhs in
            if lhs.rank != rhs.rank { return lhs.rank < rhs.rank }
            if lhs.order != rhs.order { return lhs.order < rhs.order }
            if lhs.session.updatedAt != rhs.session.updatedAt { return lhs.session.updatedAt > rhs.session.updatedAt }
            return lhs.session.id < rhs.session.id
        }

        let top = topEntry.map { entry in
            let session = entry.session
            let projectName = session.workspaceName == "/" ? nil : session.projectName
            return GlanceTopSession(
                sessionID: session.id,
                title: session.title,
                project: projectName,
                line: session.work?.line ?? "",
                state: entry.state.rawValue,
                why: session.work?.why,
                pinned: session.pinned,
                atStake: session.work?.asks?.atStake ?? true,
                fitsBanner: session.work?.asks?.fitsBanner ?? false,
                startedAt: session.activeStartedAt.flatMap(GlanceTimestamp.parseISO8601)?.timeIntervalSince1970
            )
        }

        let earliestStart = ranked
            .filter { $0.state == .needsYou || $0.state == .working }
            .compactMap { $0.session.activeStartedAt.flatMap(GlanceTimestamp.parseISO8601)?.timeIntervalSince1970 }
            .min()

        let counts = GlanceCounts(needsYou: needsYou, working: working, ready: ready)
        return GlanceSnapshot(
            updatedAt: now.timeIntervalSince1970,
            lastFailedAt: nil,
            counts: counts,
            phase: counts.phase,
            startedAt: earliestStart,
            top: top,
            limits: [],
            widgets: [],
            supportsPinLater: supportsPinLater
        )
    }
}

extension AppIntent {
    /// Asks before anything is started, allowed or sent. iOS 17 has only the older call.
    func confirmFirst(_ action: ConfirmationActionName, _ dialog: IntentDialog) async throws {
        if #available(iOS 18.0, *) {
            try await requestConfirmation(actionName: action, dialog: dialog)
        } else {
            try await requestConfirmation(result: .result(dialog: dialog), confirmationActionName: action)
        }
    }
}

extension APIClient {
    private struct SessionsMetaResponse: Decodable {
        let sessions: [SessionSummary]
        let archivedCount: Int?

        enum CodingKeys: String, CodingKey {
            case sessions
            case archivedCount = "archived_count"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            sessions = c.kindly(all: .sessions)
            archivedCount = c.kindly(.archivedCount)
        }
    }

    private struct SendMessageBody: Encodable {
        let content: String
        let images: [String]
    }

    private struct EmptyReply: Decodable {}

    private struct RawGlanceProbe: Decodable {
        let hasKnownField: Bool
        let hasExplicitSupportsPinLater: Bool
        let snapshot: GlanceSnapshot

        enum CodingKeys: String, CodingKey {
            case counts
            case updatedAt = "updated_at"
            case supportsPinLater = "supports_pin_later"
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            let counts = try c.decodeIfPresent(GlanceCounts.self, forKey: .counts)
            let hasUpdated = GlanceTimestamp.decode(c, forKey: .updatedAt) != nil
            hasKnownField = counts != nil || hasUpdated
            hasExplicitSupportsPinLater = (try? c.decodeIfPresent(Bool.self, forKey: .supportsPinLater)) != nil
            snapshot = try GlanceSnapshot(from: decoder)
        }
    }

    func fetchGlanceExact(now: Date = Date(), timeout: TimeInterval = 12) async throws -> GlanceFetchResult {
        do {
            let probe: RawGlanceProbe = try await send(method: "GET", path: "/api/glance", timeout: timeout)
            guard probe.hasKnownField else {
                throw APIError.decodingError(GlanceCopy.missingGlanceFields)
            }
            var snapshot = probe.snapshot
            if !probe.hasExplicitSupportsPinLater {
                snapshot.supportsPinLater = true
            }
            if snapshot.updatedAt <= 0 {
                snapshot.updatedAt = now.timeIntervalSince1970
            }
            snapshot.lastFailedAt = nil
            return .loaded(snapshot)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            let meta: SessionsMetaResponse = try await send(method: "GET", path: "/api/sessions", timeout: timeout)
            let fallback = GlanceSnapshotBuilder.fromSessions(
                meta.sessions,
                supportsPinLater: meta.archivedCount != nil,
                now: now
            )
            return .unsupported(fallback: fallback)
        }
    }

    func fetchGlanceSnapshot(now: Date = Date(), timeout: TimeInterval = 12) async throws -> GlanceSnapshot {
        switch try await fetchGlanceExact(now: now, timeout: timeout) {
        case let .loaded(snapshot): return snapshot
        case let .unsupported(fallback): return fallback
        }
    }

    func fetchWidgetsExact(timeout: TimeInterval = 12) async throws -> WidgetsFetchResult {
        do {
            let response: AgentWidgetsResponse = try await send(method: "GET", path: "/api/widgets", timeout: timeout)
            return .loaded(response.widgets)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return .unsupported
        }
    }

    /// Returns `true` when deleted on the helper, `false` when the helper returned 404 (ignored).
    @discardableResult
    func deleteAgentWidget(slot: String, timeout: TimeInterval = 15) async throws -> Bool {
        guard AgentWidget.isValidSlotID(slot) else {
            throw APIError.invalidURL("/api/widgets/\(slot)")
        }
        do {
            let _: EmptyReply = try await send(method: "DELETE", path: "/api/widgets/\(slot)", timeout: timeout)
            return true
        } catch let error as APIError where error.statusCode == 404 {
            return false
        }
    }

    /// Returns `true` when sent over HTTP (`POST /api/sessions/{id}/messages`), or `false` on 404.
    func sendSessionMessageHTTP(sessionID: String, content: String, timeout: TimeInterval = 20) async throws -> Bool {
        let session = try ProjectPath.segment(sessionID)
        do {
            let _: EmptyReply = try await send(
                method: "POST",
                path: "/api/sessions/\(session)/messages",
                body: SendMessageBody(content: content, images: []),
                timeout: timeout
            )
            return true
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            return false
        }
    }

    func fetchDecisionsQueue(timeout: TimeInterval = 15) async throws -> DecisionQueue {
        do {
            let response: DecisionsResponse = try await send(method: "GET", path: "/api/decisions", timeout: timeout)
            return DecisionQueue(response: response)
        } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
            async let sessionsTask = fetchSessions()
            async let pendingTask = fetchPending()
            let (sessions, pending) = try await (sessionsTask, pendingTask)
            return DecisionQueue.fallback(sessions: sessions, pending: pending)
        }
    }
}

/// Sends a new session prompt over HTTP, falling back to `/ws/sessions/{id}` on older helpers.
enum IntentMessageSender {
    static func send(client: APIClient, sessionID: String, content: String) async throws {
        if try await client.sendSessionMessageHTTP(sessionID: sessionID, content: content) {
            return
        }
        try await sendViaSocket(client: client, sessionID: sessionID, content: content)
    }

    @MainActor
    private static func sendViaSocket(client: APIClient, sessionID: String, content: String) async throws {
        let trimmed = content.trimmingCharacters(in: .whitespacesAndNewlines)
        let socket = SessionSocket(sessionID: sessionID, apiClient: client)
        socket.start()
        defer { socket.disconnect() }

        let connectDeadline = Date().addingTimeInterval(6)
        while !socket.connectionState.isConnected {
            if socket.needsManualRetry || Date() >= connectDeadline {
                throw IntentActionError(message: GlanceCopy.intentCreateOnly(sessionID))
            }
            try await Task.sleep(for: .milliseconds(100))
        }

        let sent = await socket.sendMessage(content: trimmed, images: [])
        guard sent else {
            throw IntentActionError(message: GlanceCopy.intentCreateOnly(sessionID))
        }

        let ackDeadline = Date().addingTimeInterval(10)
        while Date() < ackDeadline {
            if socket.messages.contains(where: {
                $0.role == .user && $0.content.trimmingCharacters(in: .whitespacesAndNewlines) == trimmed
            }) {
                return
            }
            if let error = socket.lastError, !error.isEmpty {
                throw IntentActionError(message: error)
            }
            try await Task.sleep(for: .milliseconds(100))
        }
        throw IntentActionError(message: GlanceCopy.intentCreateOnly(sessionID))
    }
}

// MARK: - Foreground navigation handoff

enum IntentReviewDestination: Equatable, Sendable {
    case ruleDetail(String)
    case approval(sessionID: String, asksID: String, requiresFaceID: Bool)
    case question(sessionID: String, questionID: String)
    case secret(sessionID: String)
    case session(sessionID: String)
    case sessionList
}

@MainActor
enum IntentNavigationBridge {
    static func deliver(_ destination: IntentReviewDestination) {
        switch destination {
        case let .ruleDetail(ruleID):
            guard DecisionQueue.isSafePathSegment(ruleID) else { return }
            PushDelegate.deliverRuleDetailFromIntent(ruleID)
        case let .approval(sessionID, asksID, requiresFaceID):
            guard DecisionQueue.isSafePathSegment(sessionID), DecisionQueue.isSafePathSegment(asksID) else { return }
            PushDelegate.deliverFromIntent(.approvalByID(
                sessionID: sessionID,
                asksID: asksID,
                requiresFaceID: requiresFaceID
            ))
        case let .question(sessionID, questionID):
            guard DecisionQueue.isSafePathSegment(sessionID), DecisionQueue.isSafePathSegment(questionID) else { return }
            PushDelegate.deliverFromIntent(.chatQuestion(sessionID: sessionID, questionID: questionID))
        case let .secret(sessionID):
            guard DecisionQueue.isSafePathSegment(sessionID) else { return }
            PushDelegate.deliverFromIntent(.chatEnv(sessionID: sessionID))
        case let .session(sessionID):
            guard let url = SpotlightIndex.sessionURL(for: sessionID),
                  GlanceDeepLink.parse(url) != nil else { return }
            UIApplication.shared.open(url)
        case .sessionList:
            if let url = URL(string: "hypergravity://session") {
                UIApplication.shared.open(url)
            }
        }
    }
}

/// Internal foreground-opening intent used on iOS 17 instead of iOS 18's `OpenURLIntent`.
struct OpenHypergravityReviewIntent: AppIntent {
    static var title: LocalizedStringResource = "Open in Hypergravity" // words: draft
    static var openAppWhenRun = true
    static var isDiscoverable = false

    @Parameter(title: "Kind") // words: draft
    var kind: String

    @Parameter(title: "Session ID") // words: draft
    var sessionID: String

    @Parameter(title: "Target ID") // words: draft
    var targetID: String

    @Parameter(title: "Requires Face ID") // words: draft
    var requiresFaceID: Bool

    init() {
        kind = "list"
        sessionID = ""
        targetID = ""
        requiresFaceID = false
    }

    init(destination: IntentReviewDestination) {
        switch destination {
        case let .ruleDetail(ruleID):
            kind = "rule"
            sessionID = ""
            targetID = ruleID
            requiresFaceID = true
        case let .approval(sid, asksID, faceID):
            kind = "approval"
            sessionID = sid
            targetID = asksID
            requiresFaceID = faceID
        case let .question(sid, questionID):
            kind = "question"
            sessionID = sid
            targetID = questionID
            requiresFaceID = false
        case let .secret(sid):
            kind = "secret"
            sessionID = sid
            targetID = ""
            requiresFaceID = false
        case let .session(sid):
            kind = "session"
            sessionID = sid
            targetID = ""
            requiresFaceID = false
        case .sessionList:
            kind = "list"
            sessionID = ""
            targetID = ""
            requiresFaceID = false
        }
    }

    func perform() async throws -> some IntentResult {
        await MainActor.run {
            IntentNavigationBridge.deliver(destination)
        }
        return .result()
    }

    private var destination: IntentReviewDestination {
        switch kind {
        case "rule":
            return .ruleDetail(targetID)
        case "approval":
            return .approval(sessionID: sessionID, asksID: targetID, requiresFaceID: requiresFaceID)
        case "question":
            return .question(sessionID: sessionID, questionID: targetID)
        case "secret":
            return .secret(sessionID: sessionID)
        case "session":
            return .session(sessionID: sessionID)
        default:
            return .sessionList
        }
    }
}

// MARK: - App Intents enums and error wrapper

/// Start modes permitted from Shortcuts and Siri. `auto` is excluded on purpose.
enum StartModeEnum: String, AppEnum {
    case ask
    case plan
    case agent

    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Mode" // words: draft

    static var caseDisplayRepresentations: [StartModeEnum: DisplayRepresentation] = [
        .ask: "Ask", // words: draft
        .plan: "Plan", // words: draft
        .agent: "Agent", // words: draft
    ]

    var agentMode: AgentMode {
        switch self {
        case .ask: return .ask
        case .plan: return .plan
        case .agent: return .agent
        }
    }
}

/// Decisions permitted from Shortcuts and Siri. `always_allow` is excluded on purpose.
enum IntentDecisionEnum: String, AppEnum {
    case allow
    case deny

    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Decision" // words: draft

    static var caseDisplayRepresentations: [IntentDecisionEnum: DisplayRepresentation] = [
        .allow: "Allow", // words: draft
        .deny: "Deny", // words: draft
    ]

    var actionWord: String {
        switch self {
        case .allow: return "allow"
        case .deny: return "refuse"
        }
    }
}

struct IntentActionError: LocalizedError, Sendable {
    let message: String
    var errorDescription: String? { message }
}

private func makeIntentClient() throws -> APIClient {
    guard let config = ConnectionConfigStore.load(), config.isConfigured else {
        throw IntentActionError(message: GlanceCopy.intentNotPaired)
    }
    return APIClient(config: config)
}

private func refreshSnapshotBestEffort(with client: APIClient) async {
    guard let snapshot = try? await client.fetchGlanceSnapshot() else { return }
    GlanceSnapshotCoordinator.save(snapshot)
    WidgetCenter.shared.reloadAllTimelines()
}

// MARK: - GetStatusIntent

struct GetStatusIntent: AppIntent {
    static var title: LocalizedStringResource = "Check Hypergravity status" // words: draft
    static var description = IntentDescription("Check what needs you, what’s running, and plan limits.") // words: draft
    static var openAppWhenRun = false

    init() {}

    func perform() async throws -> some IntentResult & ProvidesDialog & ShowsSnippetView {
        let store = GlanceSnapshotStore()
        var snapshot: GlanceSnapshot?
        if let config = ConnectionConfigStore.load(), config.isConfigured {
            let client = APIClient(config: config)
            defer { Task { await client.disconnect() } }
            if let live = try? await client.fetchGlanceSnapshot() {
                GlanceSnapshotCoordinator.save(live, store: store)
                WidgetCenter.shared.reloadAllTimelines()
                snapshot = live
            }
        }
        let resolved = snapshot ?? store.load()
        guard let resolved else {
            return .result(
                dialog: IntentDialog(stringLiteral: GlanceCopy.intentNotPaired),
                view: StatusIntentSnippet(snapshot: nil)
            )
        }
        let now = Date()
        let timeLine = resolved.statusTimeLine(now: now)
        let spoken = timeLine.isEmpty
            ? resolved.counts.summaryLine
            : "\(resolved.counts.summaryLine). \(timeLine)."
        return .result(
            dialog: IntentDialog(stringLiteral: spoken),
            view: StatusIntentSnippet(snapshot: resolved, now: now)
        )
    }
}

private struct StatusIntentSnippet: View {
    let snapshot: GlanceSnapshot?
    var now: Date = Date()

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            if let snapshot {
                HStack(spacing: 8) {
                    StatusMark(kind: markKind(for: snapshot.phase), size: 12)
                    Text(snapshot.counts.summaryLine)
                        .type(.label)
                        .foregroundStyle(HG.ink)
                }
                if let top = snapshot.top, !top.line.isEmpty {
                    Text(top.title)
                        .type(.rowStrong)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                    Text.marked(top.line, code: .monoSmall, HG.muted)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .lineLimit(2)
                }
                if !snapshot.limits.isEmpty {
                    HStack(spacing: 12) {
                        ForEach(snapshot.limits.prefix(2)) { limit in
                            Text(Copy.Phrase.limitRemaining("\(limit.name)", "\(limit.usageWords())"))
                                .type(.monoSmall)
                                .foregroundStyle(HG.muted)
                        }
                    }
                }
                let timeLine = snapshot.statusTimeLine(now: now)
                if !timeLine.isEmpty {
                    Text(timeLine)
                        .type(.monoSmall)
                        .foregroundStyle(snapshot.lastFailedAt != nil ? HG.bad : HG.dim)
                }
            } else {
                Text(GlanceCopy.intentNotPaired)
                    .type(.label)
                    .foregroundStyle(HG.muted)
            }
        }
        .padding(14)
        .frame(maxWidth: .infinity, alignment: .leading)
        .background(HG.background)
    }

    private func markKind(for phase: LiveState.Phase) -> StatusMark.Kind {
        switch phase {
        case .needsYou: return .waiting
        case .ready: return .ready
        case .working: return .working
        case .idle: return .done
        }
    }
}

// MARK: - StartSessionIntent

struct StartSessionIntent: AppIntent {
    static var title: LocalizedStringResource = "Start a session" // words: draft
    static var description = IntentDescription("Start a new Hypergravity session after confirmation.") // words: draft
    static var openAppWhenRun = false
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @Parameter(title: "Project") // words: draft
    var project: String?

    @Parameter(title: "Prompt") // words: draft
    var prompt: String?

    @Parameter(title: "Mode", default: .agent) // words: draft
    var mode: StartModeEnum

    init() {
        mode = .agent
    }

    func perform() async throws -> IntentResultContainer<Never, Never, Never, IntentDialog> {
        let client = try makeIntentClient()
        defer { Task { await client.disconnect() } }

        let projectsResult = try await client.fetchProjectList()
        let projects = projectsResult.projects
        let resolvedProject: String
        if let raw = project?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty {
            if let match = projects.first(where: { $0.path == raw || $0.name.caseInsensitiveCompare(raw) == .orderedSame }) {
                resolvedProject = match.path
            } else if raw.hasPrefix("/") {
                resolvedProject = raw
            } else {
                throw IntentActionError(message: GlanceCopy.linkUnknownProject(raw))
            }
        } else if projects.count == 1 {
            resolvedProject = projects[0].path
        } else if projects.isEmpty, (try? await client.fetchStatus())?.workWithoutProject == true {
            resolvedProject = WithoutProject.folder
        } else if !projects.isEmpty {
            let names = projects.map(\.name)
            let picked = try await $project.requestDisambiguation(
                among: names,
                dialog: IntentDialog(stringLiteral: GlanceCopy.chooseAProject) // words: draft
            )
            resolvedProject = projects.first(where: { $0.name == picked })?.path ?? picked
        } else {
            resolvedProject = try await $project.requestValue(
                IntentDialog(stringLiteral: GlanceCopy.whichProjectFolder) // words: draft
            )
        }

        let resolvedPrompt: String
        if let existing = prompt?.trimmingCharacters(in: .whitespacesAndNewlines), !existing.isEmpty {
            resolvedPrompt = existing
        } else {
            resolvedPrompt = try await $prompt.requestValue(
                IntentDialog(stringLiteral: GlanceCopy.whatShouldTheAgentDo) // words: draft
            )
        }

        let validated: IntentPolicy.StartRequest
        switch IntentPolicy.validateStart(project: resolvedProject, prompt: resolvedPrompt, mode: mode.rawValue) {
        case let .success(request):
            validated = request
        case .failure(.missingProject):
            throw IntentActionError(message: GlanceCopy.chooseAProjectFirst) // words: draft
        case .failure(.missingPrompt):
            throw IntentActionError(message: GlanceCopy.enterAPromptFirst) // words: draft
        case .failure(.disallowedMode):
            throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
        }

        guard let worker = try await pickReadyWorker(client: client) else {
            throw IntentActionError(message: GlanceCopy.intentNoAgent)
        }

        let resolvedAgentMode: AgentMode
        switch validated.mode {
        case .ask: resolvedAgentMode = .ask
        case .plan: resolvedAgentMode = .plan
        case .agent: resolvedAgentMode = .agent
        }
        let projectName = WithoutProject.covers(validated.project) ? nil : PathWords.name(validated.project)
        let confirmText = projectName.map { GlanceCopy.startIn($0, validated.mode.rawValue, validated.prompt) }
            ?? GlanceCopy.startAlone(validated.mode.rawValue, validated.prompt)
        try await confirmFirst(
            .start,
            IntentDialog(stringLiteral: confirmText)
        )

        let createRequest = CreateSessionRequest(
            title: nil,
            workspacePath: validated.project,
            agentID: worker.agentID,
            ownCopy: false,
            modelID: worker.modelID,
            reasoningEffort: .medium,
            agentMode: resolvedAgentMode,
            sandboxPolicy: .workspace,
            contextLength: 0,
            autoApprove: false,
            firstWords: validated.prompt
        )
        let created = try await client.createSession(createRequest)

        do {
            try await IntentMessageSender.send(client: client, sessionID: created.id, content: validated.prompt)
        } catch {
            // Delete the empty session when the initial message fails; report its ID if cleanup fails.
            let deleted = (try? await client.deleteSession(id: created.id))?.deleted ?? false
            if deleted {
                throw IntentActionError(message: GlanceCopy.intentRequestFailed)
            }
            throw IntentActionError(message: GlanceCopy.intentCreateOnly(created.id))
        }

        await refreshSnapshotBestEffort(with: client)
        let started = projectName.map { GlanceCopy.intentStarted(created.title, $0) } ?? GlanceCopy.intentStartedAlone(created.title)
        return .result(dialog: IntentDialog(stringLiteral: started))
    }

    private func pickReadyWorker(client: APIClient) async throws -> Worker? {
        let agents: [AgentInfo]
        switch try await client.fetchAgentsExact() {
        case let .loaded(found): agents = found
        case .unsupported: agents = []
        }
        let models = (try? await client.fetchModels()) ?? []
        let localID = models.first(where: { $0.fitsInMemory && ($0.state == .loaded || $0.loaded) })?.id
            ?? models.first(where: { $0.fitsInMemory })?.id
        let sessions = (try? await client.fetchSessions()) ?? []
        return Worker.suggested(sessions: sessions, agents: agents, local: localID)
    }
}

// MARK: - AnswerSessionIntent

struct AnswerSessionIntent: ForegroundContinuableIntent {
    static var title: LocalizedStringResource = "Answer Hypergravity" // words: draft
    static var description = IntentDescription("Answer a waiting approval or question with confirmation.") // words: draft
    static var openAppWhenRun = false
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @Parameter(title: "Session ID") // words: draft
    var sessionID: String?

    @Parameter(title: "Decision") // words: draft
    var decision: IntentDecisionEnum?

    @Parameter(title: "Answer") // words: draft
    var answer: String?

    init() {}

    func perform() async throws -> IntentResultContainer<Never, Never, Never, IntentDialog> {
        let client = try makeIntentClient()
        defer { Task { await client.disconnect() } }

        let targetSessionID = sessionID?.trimmingCharacters(in: .whitespacesAndNewlines)
        let hasSessionFilter = targetSessionID?.isEmpty == false

        let queue = try await client.fetchDecisionsQueue()
        let selected: DecisionItem
        if let sid = targetSessionID, !sid.isEmpty {
            if let match = queue.items.first(where: { $0.sessionID == sid }) {
                selected = match
            } else {
                selected = try await loadLiveItem(forSessionID: sid, client: client)
            }
        } else if let current = queue.current {
            selected = current
        } else {
            throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
        }

        // Route held rule steps exclusively to `/api/rules/{rule_id}/steps/{step_run_id}/decide` or `Route.ruleDetail`.
        if selected.isRuleStep {
            return try await handleRuleStep(selected, client: client)
        }

        if selected.why.lowercased() == "question" {
            return try await handleQuestion(selected, client: client)
        }

        if selected.why.lowercased() == "approval" {
            return try await handleApproval(selected, hasSessionFilter: hasSessionFilter, client: client)
        }

        if selected.why.lowercased() == "secret", let sid = selected.sessionID {
            return try await openInForeground(.secret(sessionID: sid))
        }

        if let sid = selected.sessionID {
            return try await openInForeground(.session(sessionID: sid))
        }
        throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
    }

    private func openInForeground(
        _ destination: IntentReviewDestination
    ) async throws -> IntentResultContainer<Never, Never, Never, IntentDialog> {
        try await requestToContinueInForeground(IntentDialog(stringLiteral: GlanceCopy.intentNeedsScreen))
        await MainActor.run {
            IntentNavigationBridge.deliver(destination)
        }
        return .result(dialog: IntentDialog(stringLiteral: GlanceCopy.intentNeedsScreen))
    }

    private func loadLiveItem(forSessionID sessionID: String, client: APIClient) async throws -> DecisionItem {
        let detail: SessionDetail
        do {
            detail = try await client.fetchSessionDetail(id: sessionID)
        } catch let error as APIError where error.statusCode == 404 {
            throw IntentActionError(message: GlanceCopy.linkSessionGone)
        }
        let pending = PendingWork(
            approvals: detail.pendingApprovals,
            questions: detail.pendingQuestions
        )
        let queue = DecisionQueue.fallback(sessions: [detail.session], pending: pending)
        guard let item = queue.current else {
            throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
        }
        return item
    }

    private func handleRuleStep(
        _ item: DecisionItem,
        client: APIClient
    ) async throws -> IntentResultContainer<Never, Never, Never, IntentDialog> {
        guard let ruleID = item.ruleID, DecisionQueue.isSafePathSegment(ruleID) else {
            throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
        }

        let chosenDecision: IntentDecisionEnum
        if let decision {
            chosenDecision = decision
        } else if item.canDecide {
            chosenDecision = try await $decision.requestDisambiguation(
                among: [.allow, .deny],
                dialog: IntentDialog(stringLiteral: GlanceCopy.label("\(item.title)", "\(item.line)"))
            )
        } else {
            return try await openInForeground(.ruleDetail(ruleID))
        }

        let actionWord = chosenDecision.actionWord
        if case .forbiddenAlwaysAllow = IntentPolicy.checkAction(actionWord, canDecide: item.canDecide) {
            throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
        }

        let dispatchTarget = DecisionQueue.dispatch(action: actionWord, for: item)
        switch dispatchTarget {
        case let .ruleStepDecide(resolvedRuleID, stepRunID, decisionWord, sha):
            guard let ruleDecision = RuleDecision(rawValue: decisionWord) else {
                throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
            }
            let summary = item.proof.text.isEmpty ? item.line : item.proof.text
            let verb = ruleDecision == .allow ? GlanceCopy.allow : GlanceCopy.deny // words: draft
            try await confirmFirst(
                .continue,
                IntentDialog(
                    stringLiteral: GlanceCopy.labelIn("\(verb)", "\(summary)", "\(item.title)") // words: draft
                )
            )
            do {
                _ = try await client.decideRuleStep(
                    ruleID: resolvedRuleID,
                    stepRunID: stepRunID,
                    RuleDecideRequest(decision: ruleDecision, payloadSHA256: sha)
                )
            } catch let error as APIError where error.statusCode == 409 {
                throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
            }
            await refreshSnapshotBestEffort(with: client)
            let spoken = ruleDecision == .allow
                ? GlanceCopy.intentAllowed(summary, item.title)
                : GlanceCopy.deniedIn("\(item.title)") // words: draft
            return .result(dialog: IntentDialog(stringLiteral: spoken))

        case let .openReview(.ruleDetail(targetRuleID, _, _)):
            return try await openInForeground(.ruleDetail(targetRuleID))

        case .openReview, .rejected, .sessionDo, .question, .sessionLater:
            return try await openInForeground(.ruleDetail(ruleID))
        }
    }

    private func handleQuestion(
        _ item: DecisionItem,
        client: APIClient
    ) async throws -> IntentResultContainer<Never, Never, Never, IntentDialog> {
        guard let sid = item.sessionID else {
            throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
        }
        let detail = try await client.fetchSessionDetail(id: sid)
        let matchedQuestion: UserQuestion?
        if let qid = item.questionID {
            matchedQuestion = detail.pendingQuestions.first(where: { $0.id == qid })
        } else {
            matchedQuestion = detail.pendingQuestions.first
        }
        guard let liveQuestion = matchedQuestion else {
            throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
        }

        let liveItem = DecisionItem(
            sessionID: sid,
            title: detail.session.title,
            project: detail.session.projectName ?? "",
            why: "question",
            line: liveQuestion.question,
            asks: detail.session.work?.asks?.id == liveQuestion.id ? detail.session.work?.asks : nil,
            questionID: liveQuestion.id,
            options: liveQuestion.options,
            allowCustom: liveQuestion.allowCustom,
            canDecide: true,
            proof: .init(kind: "question", text: liveQuestion.question)
        )

        let rawAnswer: String
        if let provided = answer?.trimmingCharacters(in: .whitespacesAndNewlines), !provided.isEmpty {
            rawAnswer = provided
        } else if !liveQuestion.options.isEmpty {
            rawAnswer = try await $answer.requestDisambiguation(
                among: liveQuestion.options,
                dialog: IntentDialog(stringLiteral: liveQuestion.question)
            )
        } else if liveQuestion.allowCustom {
            rawAnswer = try await $answer.requestValue(
                IntentDialog(stringLiteral: liveQuestion.question)
            )
        } else {
            return try await openInForeground(.question(sessionID: sid, questionID: liveQuestion.id))
        }

        let accepted: String
        switch IntentPolicy.validateQuestionAnswer(
            rawAnswer,
            options: liveQuestion.options,
            allowCustom: liveQuestion.allowCustom
        ) {
        case let .accepted(value):
            accepted = value
        case .missingAnswer, .customNotAllowed:
            return try await openInForeground(.question(sessionID: sid, questionID: liveQuestion.id))
        }

        let isCustom = !liveQuestion.options.contains(accepted)
        guard case let .question(questionID, finalAnswer) = DecisionQueue.dispatchQuestion(
            for: liveItem,
            answer: accepted,
            isCustom: isCustom
        ) else {
            return try await openInForeground(.question(sessionID: sid, questionID: liveQuestion.id))
        }

        try await confirmFirst(
            .send,
            IntentDialog(
                stringLiteral: "Send “\(finalAnswer)” to \(detail.session.title)?" // words: draft
            )
        )
        do {
            _ = try await client.submitQuestionAnswer(questionID: questionID, answer: finalAnswer)
        } catch let error as APIError where error.statusCode == 409 {
            throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
        }
        await refreshSnapshotBestEffort(with: client)
        return .result(dialog: IntentDialog(stringLiteral: GlanceCopy.answered("\(detail.session.title)"))) // words: draft
    }

    private func handleApproval(
        _ item: DecisionItem,
        hasSessionFilter: Bool,
        client: APIClient
    ) async throws -> IntentResultContainer<Never, Never, Never, IntentDialog> {
        guard let sid = item.sessionID else {
            throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
        }
        let detail = try await client.fetchSessionDetail(id: sid)
        let liveApproval: ApprovalRequest?
        if let asksID = item.asks?.id {
            liveApproval = detail.pendingApprovals.first(where: { $0.id == asksID })
        } else if !hasSessionFilter {
            liveApproval = nil
        } else {
            liveApproval = detail.pendingApprovals.first
        }
        guard let approval = liveApproval else {
            throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
        }

        let queue = DecisionQueue.fallback(
            sessions: [detail.session],
            pending: PendingWork(approvals: [approval])
        )
        guard let liveItem = queue.current else {
            throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
        }

        let chosenDecision: IntentDecisionEnum
        if let decision {
            chosenDecision = decision
        } else if liveItem.canDecide {
            chosenDecision = try await $decision.requestDisambiguation(
                among: [.allow, .deny],
                dialog: IntentDialog(stringLiteral: GlanceCopy.label("\(liveItem.title)", "\(liveItem.line)"))
            )
        } else {
            return try await openInForeground(.approval(
                sessionID: sid,
                asksID: approval.id,
                requiresFaceID: liveItem.isAtStake
            ))
        }

        let actionWord = chosenDecision.actionWord
        if case .forbiddenAlwaysAllow = IntentPolicy.checkAction(actionWord, canDecide: liveItem.canDecide) {
            throw IntentActionError(message: GlanceCopy.intentNeedsScreen)
        }

        let dispatchTarget = DecisionQueue.dispatch(action: actionWord, for: liveItem)
        switch dispatchTarget {
        case let .sessionDo(resolvedSessionID, action, why, asksID):
            guard let resolvedAsksID = asksID else {
                return try await openInForeground(.approval(
                    sessionID: resolvedSessionID,
                    asksID: approval.id,
                    requiresFaceID: liveItem.isAtStake
                ))
            }
            let commandText = liveItem.proof.text.isEmpty ? liveItem.line : liveItem.proof.text
            let verb = action == "allow" ? GlanceCopy.allow : GlanceCopy.deny // words: draft
            try await confirmFirst(
                .continue,
                IntentDialog(
                    stringLiteral: GlanceCopy.labelInOther("\(verb)", "\(commandText)", "\(liveItem.title)") // words: draft
                )
            )
            do {
                _ = try await client.decideNotificationStep(
                    action,
                    sessionID: resolvedSessionID,
                    asksID: resolvedAsksID,
                    why: why
                )
            } catch let error as APIError where error.statusCode == 409 {
                throw IntentActionError(message: GlanceCopy.intentAlreadyAnswered)
            }
            await refreshSnapshotBestEffort(with: client)
            let spoken = action == "allow"
                ? GlanceCopy.intentAllowed(commandText, liveItem.title)
                : GlanceCopy.deniedInOther("\(commandText)", "\(liveItem.title)") // words: draft
            return .result(dialog: IntentDialog(stringLiteral: spoken))

        case let .openReview(.sessionApproval(resolvedSessionID, asksID, requiresFaceID)):
            return try await openInForeground(.approval(
                sessionID: resolvedSessionID,
                asksID: asksID ?? approval.id,
                requiresFaceID: requiresFaceID
            ))

        case let .openReview(.ruleDetail(ruleID, _, _)):
            return try await openInForeground(.ruleDetail(ruleID))

        case .openReview, .rejected, .ruleStepDecide, .question, .sessionLater:
            return try await openInForeground(.approval(
                sessionID: sid,
                asksID: approval.id,
                requiresFaceID: liveItem.isAtStake
            ))
        }
    }
}

// MARK: - OpenSessionIntent

struct OpenSessionIntent: AppIntent {
    static var title: LocalizedStringResource = "Open a session" // words: draft
    static var description = IntentDescription("Open a session in Hypergravity.") // words: draft
    static var openAppWhenRun = true

    @Parameter(title: "Session ID") // words: draft
    var sessionID: String?

    init() {}

    @MainActor
    func perform() async throws -> some IntentResult {
        guard let raw = sessionID?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            IntentNavigationBridge.deliver(.sessionList)
            return .result()
        }
        guard let url = SpotlightIndex.sessionURL(for: raw),
              GlanceDeepLink.parse(url) != nil else {
            throw IntentActionError(message: GlanceCopy.linkInvalid)
        }
        _ = await UIApplication.shared.open(url)
        return .result()
    }
}

// MARK: - App Shortcuts

struct HypergravityAppShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(
            intent: GetStatusIntent(),
            phrases: [
                "Ask \(.applicationName) how things stand",
                "Check \(.applicationName) status",
            ],
            shortTitle: "Ask Hypergravity how things stand", // words: draft
            systemImageName: "circle.dotted"
        )
        AppShortcut(
            intent: StartSessionIntent(),
            phrases: [
                "Start a session in \(.applicationName)",
            ],
            shortTitle: "Start a session in Hypergravity", // words: draft
            systemImageName: "plus.circle"
        )
        AppShortcut(
            intent: AnswerSessionIntent(),
            phrases: [
                "Answer \(.applicationName)",
            ],
            shortTitle: "Answer Hypergravity", // words: draft
            systemImageName: "checkmark.circle"
        )
        AppShortcut(
            intent: OpenSessionIntent(),
            phrases: [
                "Open a session in \(.applicationName)",
            ],
            shortTitle: "Open a session in Hypergravity", // words: draft
            systemImageName: "arrow.up.forward.app"
        )
    }
}
