import Foundation
import Observation

@MainActor @Observable
final class DecisionsModel {
    private(set) var queue: DecisionQueue
    private(set) var busy = false
    private(set) var ready = false
    private(set) var listening = false
    private(set) var reading = false
    private(set) var confirmation: String?
    private(set) var problem: String?
    var answer = ""
    private var revision = 0
    private var audioID = 0
    private var input: SpeechInput?
    private var output: SpeechOutput?
    private var timeout: Task<Void, Never>?
    private let fetch: () async throws -> DecisionsResponse
    private var preview: ((DecisionDispatchTarget) async throws -> Sure.Decision?)?
    private var spoken: Sure.Decision?
    private let send: (DecisionDispatchTarget) async throws -> Void
    private let review: (DecisionReviewTarget) -> Void
    private let authenticate: () async throws -> Bool

    init(
        sessionIDs: Set<String>? = nil,
        fetch: @escaping () async throws -> DecisionsResponse,
        send: @escaping (DecisionDispatchTarget) async throws -> Void,
        review: @escaping (DecisionReviewTarget) -> Void,
        authenticate: @escaping () async throws -> Bool
    ) {
        queue = DecisionQueue(sessionIDs: sessionIDs)
        self.fetch = fetch
        self.send = send
        self.review = review
        self.authenticate = authenticate
    }

    convenience init(
        client: APIClient, sessionIDs: Set<String>?,
        isCurrent: @escaping () -> Bool,
        review: @escaping (DecisionReviewTarget) -> Void,
        authenticate: @escaping () async throws -> Bool
    ) {
        self.init(sessionIDs: sessionIDs, fetch: {
            guard isCurrent() else { throw APIError.notConfigured }
            return try await Self.load(client)
        }, send: { target in
            guard isCurrent() else { throw APIError.notConfigured }
            try await Self.execute(target, client: client)
        }, review: review, authenticate: authenticate)
        self.preview = { target in
            guard isCurrent() else { throw APIError.notConfigured }
            guard case let .sessionDo(id, action, why, asks) = target else { return nil }
            let body = ["do": action, "why": why, "asks": asks].compactMapValues { $0 }
            return try await client.prepare(path: "/api/sessions/\(id)/do", body: body)
        }
    }

    static func load(_ client: APIClient) async throws -> DecisionsResponse {
        if let result = try await client.fetchDecisions(as: DecisionsResponse.self) { return result }
        let fallback = try await DecisionQueue.fallback(
            sessions: client.fetchSessions(), pending: client.fetchPending()
        )
        return DecisionsResponse(items: fallback.items)
    }

    static func execute(_ target: DecisionDispatchTarget, client: APIClient) async throws {
        switch target {
        case let .sessionDo(id, action, why, asks):
            let body = ["do": action, "why": why, "asks": asks].compactMapValues { $0 }
            let _: WorkAnswer = try await client.send(
                method: "POST", path: "/api/sessions/\(id)/do", body: body, timeout: 900
            )
        case let .question(id, answer):
            _ = try await client.submitQuestionAnswer(questionID: id, answer: answer)
        case let .sessionLater(id, later):
            _ = try await client.updateSession(id: id, request: .init(later: later))
        case let .ruleStepDecide(rule, step, decision, hash):
            guard let choice = RuleDecision(rawValue: decision) else { throw APIError.notConfigured }
            _ = try await client.decideRuleStep(
                ruleID: rule, stepRunID: step, .init(decision: choice, payloadSHA256: hash)
            )
        case .openReview, .rejected: throw APIError.notConfigured
        }
    }

    func close() {
        revision += 1
        ready = false
        busy = false
        silence()
    }

    func refresh() async {
        guard !busy else { return }
        close()
        let current = revision
        busy = true
        problem = nil
        do {
            let response = try await fetch()
            guard revision == current else { return }
            queue.refresh(with: response)
            changed()
        } catch {
            guard revision == current else { return }
            busy = false
            problem = error.localizedDescription
        }
    }

    private func changed() {
        close()
        answer = ""
        let current = revision
        Task { [weak self] in
            try await Task.sleep(for: ApprovalGuard.delay)
            guard let self, self.revision == current else { return }
            self.ready = self.queue.current != nil
        }
    }

    func move(back: Bool = false) {
        guard ready, !busy, queue.count > 1 else { return }
        problem = nil
        if back { queue.goBack() } else { queue.putAside() }
        changed()
    }

    func choose(_ action: String, on item: DecisionItem) {
        submit(DecisionQueue.dispatch(action: action, for: item), on: item)
    }

    func reply(_ text: String, on item: DecisionItem, custom: Bool = false) {
        guard item.canDecide, !custom || item.allowCustom else { return }
        submit(DecisionQueue.dispatchQuestion(for: item, answer: text, isCustom: custom), on: item)
    }

    private func submit(_ target: DecisionDispatchTarget, on item: DecisionItem, verify: Bool = false, approved: Sure.Decision? = nil) {
        guard ready, !busy, item == queue.current else { return }
        silence()
        problem = nil
        switch target {
        case let .openReview(destination): review(destination)
        case .rejected: problem = Copy.Decisions.voiceMustReview
        default:
            busy = true
            let current = revision
            Task {
                defer { if revision == current { busy = false } }
                do {
                    if verify {
                        guard try await authenticate() else { return }
                    }
                    guard current == revision else { return }
                    try await Sure.$approval.withValue(approved) { try await send(target) }
                    guard current == revision else { return }
                    queue.remove(id: item.id)
                    changed()
                } catch {
                    guard current == revision else { return }
                    if let api = error as? APIError, api.statusCode == 409 {
                        busy = false
                        await refresh()
                        if problem == nil { problem = Copy.Decisions.staleError }
                    } else {
                        problem = error.localizedDescription
                    }
                }
            }
        }
    }

    func silence() {
        audioID += 1
        timeout?.cancel()
        timeout = nil
        input?.onFinal = nil
        input?.cancelListening()
        input = nil
        output?.onFinished = nil
        output?.stop()
        output = nil
        listening = false
        reading = false
        confirmation = nil
        spoken = nil
    }

    func read() {
        guard ready, !busy, let item = queue.current else { return }
        let stop = reading
        silence()
        if stop { return }
        let text = [item.projectLabel, item.title, item.line, item.proof.text, item.mustReadReason ?? ""]
            + item.options + item.actions.map(\.title)
        speak(text.filter { !$0.isEmpty }.joined(separator: ". "), on: item)
    }

    private func speak(_ text: String, on item: DecisionItem, then pending: PendingVoiceConfirmation? = nil) {
        let player = SpeechOutput()
        output = player
        reading = true
        confirmation = pending?.prompt
        let token = audioID
        player.onFinished = { [weak self] finished in
            guard let self, self.audioID == token else { return }
            self.reading = false
            if finished, let pending {
                self.listen(on: item, pending: pending)
            } else {
                self.silence()
            }
        }
        if !player.speakPlain(pending == nil ? SpeechScript.answer(text) : text) {
            problem = player.error?.message ?? Copy.Decisions.voiceFallback
            silence()
        }
    }

    func voice() {
        guard ready, !busy, let item = queue.current else { return }
        if listening {
            input?.stopListening()
            return
        }
        silence()
        problem = nil
        listen(on: item)
    }

    private func listen(on item: DecisionItem, pending: PendingVoiceConfirmation? = nil) {
        guard Bundle.main.object(forInfoDictionaryKey: "NSMicrophoneUsageDescription") != nil,
              Bundle.main.object(forInfoDictionaryKey: "NSSpeechRecognitionUsageDescription") != nil else {
            problem = Copy.Speaking.dictationFailed
            silence()
            return
        }
        let token = audioID
        let mic = SpeechInput()
        input = mic
        listening = true
        let started = ProcessInfo.processInfo.systemUptime
        mic.onFinal = { [weak self] text in
            guard let self, self.audioID == token, self.queue.current == item else { return }
            let approved = self.spoken
            self.silence()
            if let pending {
                let elapsed = ProcessInfo.processInfo.systemUptime - started
                switch VoiceDecisionParser.parseConfirmation(text, pending: pending, elapsed: elapsed) {
                case .confirmed where pending.itemID == item.id:
                    self.submit(DecisionQueue.dispatch(action: pending.actionName, for: item), on: item, verify: true, approved: approved)
                case .unmatched(let message): self.problem = message
                default: break
                }
                return
            }
            self.heard(text, on: item)
        }
        timeout = Task { [weak self] in
            do { try await Task.sleep(for: .seconds(pending == nil ? 30 : 8)) } catch { return }
            guard let self, self.audioID == token else { return }
            self.problem = self.input?.error?.message ?? Copy.Decisions.voiceFallback
            self.silence()
        }
        Task { [weak self] in
            guard self?.audioID == token else { return }
            let active = await mic.startListening(origin: .userVoiceAnswer)
            guard let self, self.audioID == token else { mic.cancelListening(); return }
            if !active {
                self.problem = mic.error?.message ?? Copy.Decisions.voiceFallback
                self.silence()
            }
        }
    }

    private func heard(_ text: String, on item: DecisionItem) {
        switch VoiceDecisionParser.parse(text, for: item) {
        case .action(let name, _): choose(name, on: item)
        case .answer(let answer, let custom): reply(answer, on: item, custom: custom)
        case .blockedRequiresReview(let message), .unmatched(let message): problem = message
        case .needsConfirmation(let pending):
            let token = audioID
            Task {
                do {
                    let target = DecisionQueue.dispatch(action: pending.actionName, for: item)
                    let read = try await preview?(target)
                    guard audioID == token, item == queue.current else { return }
                    spoken = read
                    let text = [read?.facts.spoken, pending.prompt].compactMap { $0 }.joined(separator: " ")
                    speak(text, on: item, then: pending)
                } catch {
                    if audioID == token { problem = Copy.Sure.unavailable }
                }
            }
        case .later: choose("later", on: item)
        case .putAside: move()
        case .previous: move(back: true)
        case .openReview: choose("review", on: item)
        case .readAloud: read()
        }
    }
}
