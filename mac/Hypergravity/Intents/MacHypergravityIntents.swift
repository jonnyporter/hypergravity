import AppIntents
import AppKit
import SwiftUI

private struct ShortcutProblem: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

private extension AppIntent {
    @MainActor func helper() async throws -> APIClient {
        let app = Desk.shared.app
        for _ in 0..<100 {
            if let client = app.client, app.isConnected { return client }
            try await Task.sleep(for: .milliseconds(100))
        }
        throw ShortcutProblem(GlanceCopy.intentRequestFailed)
    }

    func confirm(_ text: String) async throws {
        let dialog = IntentDialog(stringLiteral: text)
        if #available(macOS 15, *) {
            try await requestConfirmation(actionName: .continue, dialog: dialog)
        } else {
            try await requestConfirmation(result: .result(dialog: dialog))
        }
    }
}

struct GetStatusIntent: AppIntent {
    static var title: LocalizedStringResource = "Check work" // words: draft
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication

    @MainActor func perform() async throws -> some IntentResult & ProvidesDialog & ShowsSnippetView {
        let store = GlanceSnapshotStore()
        let snapshot: GlanceSnapshot
        var prefix = ""
        do {
            snapshot = try await helper().send(method: "GET", path: "/api/glance", timeout: 8)
        } catch {
            guard let stored = store.load(), let date = stored.updatedDate else { throw ShortcutProblem(GlanceCopy.intentRequestFailed) }
            snapshot = stored
            prefix = GlanceCopy.asOf(GlanceSnapshot.defaultTimeString(date)) + ". "
        }
        let counts = snapshot.counts
        let summary = GlanceCopy.countsSummary(needsYou: counts.needsYou, working: counts.working, ready: counts.ready)
        let limits = snapshot.limits.prefix(2).map { $0.name + " " + $0.usageWords() }
        let line = prefix + ([summary] + limits).joined(separator: ". ")
        return .result(dialog: IntentDialog(stringLiteral: line)) {
            VStack(alignment: .leading, spacing: 6) {
                Text(line).type(.macRowStrong)
                if let top = snapshot.top, KeyFinder.keys(in: top.title).isEmpty {
                    Text(top.title).type(.macBody).lineLimit(2)
                }
            }.padding()
        }
    }
}

enum ShortcutMode: String, AppEnum {
    case ask, plan, agent
    static var typeDisplayRepresentation: TypeDisplayRepresentation = "Mode" // words: draft
    static var caseDisplayRepresentations: [Self: DisplayRepresentation] = [
        .ask: "Ask", .plan: "Plan", .agent: "Confirm" // words: draft
    ]
}

struct StartSessionIntent: AppIntent {
    static var title: LocalizedStringResource = "Start a session" // words: draft
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication
    @Parameter(title: "Project") var project: String? // words: draft
    @Parameter(title: "Message") var prompt: String // words: draft
    @Parameter(title: "Mode", default: .agent) var mode: ShortcutMode // words: draft

    private struct Message: Encodable {
        let content: String
        let images: [String] = []
    }
    private struct Acknowledgement: Decodable { let status: String }

    @MainActor func perform() async throws -> some IntentResult & ProvidesDialog {
        let client = try await helper()
        let app = Desk.shared.app
        let generation = app.connectionGeneration
        app.refresh(all: true)
        await app.prepareStart(client)
        try Task.checkCancellation()
        let named = project?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard let path = try await app.shortcutFolder(named, client: client),
              case let .success(request) = IntentPolicy.validateStart(project: path, prompt: prompt, mode: mode.rawValue),
              let selected = AgentMode(rawValue: request.mode.rawValue), selected.wire != .auto,
              KeyFinder.keys(in: request.prompt).isEmpty, KeyFinder.keys(in: path).isEmpty else { throw ShortcutProblem(GlanceCopy.intentNeedsScreen) }
        guard generation == app.connectionGeneration, app.isConnected else { throw ShortcutProblem(GlanceCopy.intentRequestFailed) }
        guard let worker = app.suggestedWorker, AppModel.isWorkerStartable(worker, models: app.models, agents: app.agents)
        else { throw ShortcutProblem(GlanceCopy.intentNoAgent) }
        let isAlone = WithoutProject.covers(path)
        try await confirm("\(isAlone ? GlanceCopy.noFolder : request.project)\n\(mode.rawValue) · \(app.name(worker))\n\(request.prompt)")
        guard generation == app.connectionGeneration, client === app.client, app.isConnected else { throw ShortcutProblem(GlanceCopy.intentRequestFailed) }
        let session = try await client.createSession(.init(
            title: nil, workspacePath: path, agentID: worker.agentID, ownCopy: false,
            modelID: worker.modelID, reasoningEffort: .medium, agentMode: selected,
            sandboxPolicy: .workspace, contextLength: 0, autoApprove: false, firstWords: request.prompt
        ))
        do {
            do {
                let _: Acknowledgement = try await client.send(
                    method: "POST", path: "/api/sessions/\(session.id)/messages",
                    body: Message(content: request.prompt), timeout: 20
                )
            } catch let error as APIError where error.statusCode == 404 || error.statusCode == 405 {
                let socket = SessionSocket(sessionID: session.id, apiClient: client)
                socket.start()
                defer { socket.disconnect() }
                for _ in 0..<60 where !socket.connectionState.isConnected {
                    try await Task.sleep(for: .milliseconds(100))
                }
                guard socket.connectionState.isConnected,
                      await socket.sendMessage(content: request.prompt, images: []) else { throw error }
                for _ in 0..<100 where !socket.messages.contains(where: { $0.role == .user }) {
                    try await Task.sleep(for: .milliseconds(100))
                }
                guard socket.messages.contains(where: { $0.role == .user }) else { throw error }
            }
        } catch {
            throw ShortcutProblem(GlanceCopy.intentCreateOnly(session.id))
        }
        let started = isAlone ? GlanceCopy.intentStartedAlone(session.title) : GlanceCopy.intentStarted(session.title, path)
        return .result(dialog: IntentDialog(stringLiteral: started))
    }
}

struct ShortcutAnswer: Equatable {
    let target: DecisionDispatchTarget
    let prompt: String

    init?(_ item: DecisionItem, answer: String, approval: ApprovalRequest?) {
        guard item.canDecide, KeyFinder.keys(in: answer).isEmpty else { return nil }
        let proof: String
        if item.isQuestion {
            guard case let .accepted(value) = IntentPolicy.validateQuestionAnswer(
                answer, options: item.options, allowCustom: item.allowCustom
            ) else { return nil }
            target = DecisionQueue.dispatchQuestion(for: item, answer: value, isCustom: !item.options.contains(value))
            proof = item.line
        } else {
            guard case let .proceed(action) = IntentPolicy.checkAction(answer, canDecide: item.canDecide),
                  ["allow", "deny", "refuse"].contains(action) else { return nil }
            target = DecisionQueue.dispatch(action: action, for: item)
            if item.isRuleStep {
                guard case .ruleStepDecide = target else { return nil }
                proof = item.proof.text
            } else {
                guard case .sessionDo = target, item.why == "approval",
                      let approval, approval.id == item.asks?.id, approval.sessionID == item.sessionID,
                      item.asks?.fitsBanner == true, item.asks?.atStake == false,
                      approval.toolName == "run_command", approval.sandboxed == true,
                      !approval.isHook, approval.diffPreview?.isEmpty != false,
                      ApprovalText(approval).canApproveFromCard(approval),
                      let command = approval.command, !command.isEmpty else { return nil }
                proof = command
            }
        }
        guard target.method == "POST" else { return nil }
        prompt = [item.project, item.title, proof, answer].joined(separator: "\n")
        guard KeyFinder.keys(in: prompt).isEmpty else { return nil }
    }
}

struct AnswerSessionIntent: AppIntent {
    static var title: LocalizedStringResource = "Answer a waiting decision" // words: draft
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication
    static var openAppWhenRun = true
    @Parameter(title: "Session ID") var sessionID: String? // words: draft
    @Parameter(title: "Answer") var answer: String? // words: draft

    @MainActor private func next(_ client: APIClient) async throws -> DecisionItem? {
        let response = try await DecisionsModel.load(client)
        return DecisionQueue(response: response, sessionIDs: sessionID.map { Set([$0]) }).current
    }

    @MainActor private func prepare(_ item: DecisionItem, _ value: String, _ client: APIClient) async throws -> ShortcutAnswer? {
        var approval: ApprovalRequest?
        if !item.isRuleStep, item.why == "approval", let id = item.sessionID,
           case .sessionDo = DecisionQueue.dispatch(action: value, for: item) {
            let detail = try await client.fetchSessionDetail(id: id)
            approval = detail.pendingApprovals.first { $0.id == item.asks?.id }
        }
        return ShortcutAnswer(item, answer: value, approval: approval)
    }

    @MainActor func perform() async throws -> some IntentResult & ProvidesDialog {
        let client = try await helper()
        let generation = Desk.shared.app.connectionGeneration
        guard let item = try await next(client) else { throw ShortcutProblem(GlanceCopy.intentAlreadyAnswered) }
        func review() -> ShortcutProblem {
            Desk.shared.openMain().showDecisions(sessionIDs: item.sessionID.map { Set([$0]) })
            return ShortcutProblem(GlanceCopy.intentNeedsScreen)
        }
        guard item.canDecide, item.isQuestion || item.isRuleStep || item.why == "approval",
              KeyFinder.keys(in: ([item.line] + item.options).joined(separator: "\n")).isEmpty else { throw review() }
        let value: String
        if let answer {
            value = answer
        } else if item.isQuestion && !item.options.isEmpty {
            value = try await $answer.requestDisambiguation(among: item.options, dialog: IntentDialog(stringLiteral: item.line))
        } else {
            value = try await $answer.requestValue(IntentDialog(stringLiteral: item.line))
        }
        guard let request = try await prepare(item, value, client) else { throw review() }
        try await confirm(request.prompt)
        guard try await next(client) == item,
              try await prepare(item, value, client) == request,
              generation == Desk.shared.app.connectionGeneration, client === Desk.shared.app.client else { throw ShortcutProblem(GlanceCopy.intentAlreadyAnswered) }
        do {
            try await DecisionsModel.execute(request.target, client: client)
        } catch let error as APIError where error.statusCode == 409 {
            throw ShortcutProblem(GlanceCopy.intentAlreadyAnswered)
        }
        return .result(dialog: "Answered.") // words: draft
    }
}

struct OpenSessionIntent: AppIntent {
    static var title: LocalizedStringResource = "Open a session" // words: draft
    static var authenticationPolicy: IntentAuthenticationPolicy = .requiresAuthentication
    static var openAppWhenRun = true
    @Parameter(title: "Session ID") var sessionID: String // words: draft

    @MainActor func perform() async throws -> some IntentResult {
        guard case let .session(id, nil, nil) = GlanceDeepLink.parse("hypergravity://session/" + sessionID),
              id == sessionID else { throw ShortcutProblem(GlanceCopy.linkInvalid) }
        await Desk.shared.follow(.session(id: id))
        return .result()
    }
}

struct MacShortcuts: AppShortcutsProvider {
    static var appShortcuts: [AppShortcut] {
        AppShortcut(intent: GetStatusIntent(), phrases: ["Check work in \(.applicationName)"], // words: draft
                    shortTitle: "Check work", systemImageName: "list.bullet") // words: draft
        AppShortcut(intent: StartSessionIntent(), phrases: ["Start a session in \(.applicationName)"], // words: draft
                    shortTitle: "Start session", systemImageName: "plus") // words: draft
        AppShortcut(intent: AnswerSessionIntent(), phrases: ["Answer in \(.applicationName)"], // words: draft
                    shortTitle: "Answer", systemImageName: "checkmark") // words: draft
        AppShortcut(intent: OpenSessionIntent(), phrases: ["Open a session in \(.applicationName)"], // words: draft
                    shortTitle: "Open session", systemImageName: "arrow.up.right") // words: draft
    }
}
