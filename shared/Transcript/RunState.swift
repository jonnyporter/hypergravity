import SwiftUI

/// How a run ended, in words that leave nothing to guess.
struct RunEnding: Equatable, Sendable {
    enum Kind: Sendable {
        case done
        /// It stopped before the work was over.
        case unfinished
        case failed
    }

    let kind: Kind
    /// For the session itself.
    let title: String
    /// What went wrong, where the Mac said so.
    var detail: String?
    /// For a list, after the folder's name.
    let short: String
    var endedAt: Date?
    var seconds: Double?

    var offersToGoOn: Bool { kind != .done }

    /// What is sent when someone asks it to go on.
    static let goOn = "Continue with the remaining work."

    /// - Parameters:
    ///   - run: what the Mac wrote down. Helpers before it did that say nothing, so the
    ///     messages have to tell.
    ///   - messages: the conversation, where it is at hand.
    init(run: LastRun?, steps: [PlanStep], messages: [ChatMessage]? = nil, updatedAt: String? = nil) {
        let open = steps.filter { $0.status == .inProgress || $0.status == .pending }.count
        let left = open == 0 ? nil : Copy.Transcript.remaining(open, steps.count)
        let outcome = run?.outcome ?? Self.guess(from: messages)
        endedAt = (run?.endedAt ?? updatedAt).flatMap(TimestampFormatter.parse)
        if let start = run?.startedAt.flatMap(TimestampFormatter.parse), let end = run?.endedAt.flatMap(TimestampFormatter.parse), end > start {
            seconds = end.timeIntervalSince(start)
        }

        func ended(_ words: String) -> String { left.map { "\(words), \($0)" } ?? words }

        switch outcome {
        case .completed:
            if left == nil {
                kind = .done
                title = Copy.Screen.labelDone
                short = steps.isEmpty ? Copy.Transcript.labelDone : Copy.Transcript.labelPlanDone
            } else {
                kind = .unfinished
                title = ended(Copy.Transcript.labelStopped)
                short = ended(Copy.Transcript.labelStopped2)
            }
        case .empty:
            kind = .unfinished
            title = ended(Copy.Transcript.labelStoppedWithoutAnAnswer)
            short = ended(Copy.Transcript.labelStoppedWithoutAnAnswer2)
        case .cutOff:
            kind = .unfinished
            title = Copy.Screen.labelAnswerCutOffTooLong
            short = Copy.Transcript.labelAnswerCutOff
        case .stopped:
            kind = .unfinished
            title = ended(Copy.Transcript.labelStoppedByYou)
            short = ended(Copy.Transcript.labelStoppedByYou2)
        case .turnLimit:
            kind = .unfinished
            let steps = run?.detail ?? ""
            title = ended(steps.isEmpty ? Copy.Transcript.labelReachedOwnStepLimit : Copy.Transcript.labelReachedLimitOfTurns(steps))
            short = ended(Copy.Transcript.labelReachedTurnLimit)
        case .interrupted:
            kind = .unfinished
            title = ended(Copy.Transcript.labelCutOffWhenHypergravityClosedOnYour)
            short = ended(Copy.Transcript.labelCutOff)
        case .error:
            kind = .failed
            title = Copy.Screen.labelStoppedWithAnError
            detail = run?.detail
            short = Copy.Transcript.labelFailed
        }
    }

    private static func guess(from messages: [ChatMessage]?) -> RunOutcome {
        guard let last = messages?.last(where: { $0.role != .tool }) else { return .completed }
        // Your message is the last one: nothing came back.
        if last.role != .assistant { return .interrupted }
        return last.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? .empty : .completed
    }

    /// "7:49, took 2 min 10 s"
    var when: String? {
        guard let endedAt else { return nil }
        let time = TimestampFormatter.short(endedAt)
        return seconds.map { Copy.Row.ended(time, after: DurationFormatter.short(seconds: $0)) } ?? time
    }
}

/// What a session does at this moment. Every screen that shows one says it in these words.
enum RunState: Equatable, Sendable {
    /// Nothing was asked yet.
    case fresh
    case working(words: String, since: Date?)
    case waiting(WaitingFor)
    case ended(RunEnding)

    enum WaitingFor: Equatable, Sendable { case approval, answer }

    var isWorking: Bool {
        if case .working = self { return true }
        return false
    }
}

extension AgentState {
    /// What it is doing, where no better words are at hand.
    var workWords: String {
        switch self {
        case .idle, .waitingApproval, .waitingAnswer, .runningTool: return Copy.Screen.labelWorking
        case .loadingModel: return Copy.Screen.labelLoadingModel
        case .thinking: return Copy.Screen.labelThinking
        case .streaming: return Copy.Screen.labelWriting
        }
    }

    /// With what the Mac says about it, such as "Reading 42K tokens" or "Writing main.swift,
    /// 120 lines". Older helpers say only what the state says already, with dots.
    func workWords(detail: String?, messages: [ChatMessage] = []) -> String {
        if self == .runningTool, let tool = Self.tool(messages, detail) { return StepWords.describe(tool).plain }
        guard self == .thinking || self == .streaming else { return workWords }
        guard let detail = detail?.trimmingCharacters(in: .whitespacesAndNewlines),
              !detail.isEmpty, !detail.hasSuffix("...") else { return workWords }
        return detail
    }
}

private extension AgentState {
    /// What runs. Before the step itself is there, the Mac says only its name: "Running write_file..."
    static func tool(_ messages: [ChatMessage], _ detail: String?) -> ToolCallItem? {
        let calls = messages.last { $0.role == .assistant }?.toolCalls ?? []
        if let running = calls.last(where: { $0.status == .running }) { return running }
        guard let detail, detail.hasPrefix("Running "), detail.hasSuffix("...") else { return nil }
        let name = detail.dropFirst(8).dropLast(3)
        guard !name.isEmpty, name.allSatisfy({ $0 == "_" || $0.isLowercase }) else { return nil }
        return calls.last { $0.name == name } ?? ToolCallItem(id: "", name: String(name), argumentsJSON: "{}", status: .running)
    }
}

extension RunState {
    /// For an open session.
    ///
    /// - Parameter workWords: what it is doing, if the caller knows more than the state says.
    init(
        state: AgentState, startedAt: Date?, workWords: String? = nil,
        run: LastRun?, steps: [PlanStep], messages: [ChatMessage], updatedAt: String?
    ) {
        switch state {
        case .waitingApproval: self = .waiting(.approval)
        case .waitingAnswer: self = .waiting(.answer)
        case .loadingModel, .thinking, .streaming, .runningTool:
            self = .working(words: workWords ?? state.workWords, since: startedAt)
        case .idle:
            self = messages.isEmpty
                ? .fresh
                : .ended(RunEnding(run: run, steps: steps, messages: messages, updatedAt: updatedAt))
        }
    }

    /// For a session in a list.
    init(session: SessionSummary) {
        if session.hasPendingApproval || session.activeState == .waitingApproval {
            self = .waiting(.approval)
        } else if session.hasPendingQuestion || session.activeState == .waitingAnswer {
            self = .waiting(.answer)
        } else if session.isActive {
            self = .working(
                words: session.activeState.workWords,
                since: session.activeStartedAt.flatMap(TimestampFormatter.parse)
            )
        } else if session.messageCount == 0 {
            self = .fresh
        } else {
            self = .ended(RunEnding(run: session.lastRun, steps: session.planSteps, updatedAt: session.updatedAt))
        }
    }
}
