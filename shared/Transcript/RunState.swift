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
    static let goOn = "Go on with what is still open."

    /// - Parameters:
    ///   - run: what the Mac wrote down. Helpers before it did that say nothing, so the
    ///     messages have to tell.
    ///   - messages: the conversation, where it is at hand.
    init(run: LastRun?, steps: [PlanStep], messages: [ChatMessage]? = nil, updatedAt: String? = nil) {
        let open = steps.filter { $0.status == .inProgress || $0.status == .pending }.count
        let left = open == 0 ? nil : "\(open) of \(steps.count) \(steps.count == 1 ? "step" : "steps") still open"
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
                title = "Done"
                short = steps.isEmpty ? "done" : "plan done"
            } else {
                kind = .unfinished
                title = ended("It stopped")
                short = ended("stopped")
            }
        case .empty:
            kind = .unfinished
            title = ended("It stopped without an answer")
            short = ended("stopped without an answer")
        case .cutOff:
            kind = .unfinished
            title = "Its answer got too long and was cut off"
            short = "answer cut off"
        case .stopped:
            kind = .unfinished
            title = ended("You stopped it")
            short = ended("you stopped it")
        case .turnLimit:
            kind = .unfinished
            title = ended("It reached its limit of \(run?.detail ?? "25") turns")
            short = ended("reached its limit")
        case .interrupted:
            kind = .unfinished
            title = ended("It was cut off when Hypergravity closed on the Mac")
            short = ended("cut off")
        case .error:
            kind = .failed
            title = "Something went wrong"
            detail = run?.detail
            short = "something went wrong"
        }
    }

    private static func guess(from messages: [ChatMessage]?) -> RunOutcome {
        guard let last = messages?.last(where: { $0.role != .tool }) else { return .completed }
        // Your message is the last one: nothing came back.
        if last.role != .assistant { return .interrupted }
        return last.content.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? .empty : .completed
    }

    /// "7:49, after 2 min 10 s"
    var when: String? {
        guard let endedAt else { return nil }
        let time = TimestampFormatter.short(endedAt)
        return seconds.map { "\(time), after \(DurationFormatter.short(seconds: $0))" } ?? time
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
        case .idle, .waitingApproval, .waitingAnswer, .runningTool: return "Working"
        case .loadingModel: return "Loading the model"
        case .thinking: return "Thinking"
        case .streaming: return "Writing"
        }
    }

    /// With what the Mac says about it, such as "Reading 42K tokens" or "Writing main.swift,
    /// 120 lines". Older helpers say only what the state says already, with dots.
    func workWords(detail: String?, messages: [ChatMessage] = []) -> String {
        if self == .runningTool, let tool = messages.last(where: { $0.role == .assistant })?
            .toolCalls.last(where: { $0.status == .running }) {
            return StepWords.describe(tool).plain
        }
        guard self == .thinking || self == .streaming else { return workWords }
        guard let detail = detail?.trimmingCharacters(in: .whitespacesAndNewlines),
              !detail.isEmpty, !detail.hasSuffix("...") else { return workWords }
        return detail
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

/// The line above the message field that always says what is going on, with the one thing to do
/// about it: stop it, or let it go on.
struct RunLine: View {
    let state: RunState
    /// Off while the Mac does not answer. What it does is not known then, and nothing here
    /// moves or counts.
    var isInReach = true
    var onStop: (() -> Void)?
    var onGoOn: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        if state != .fresh {
            let layout = typeSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
                : AnyLayout(HStackLayout(spacing: 12))
            layout {
                HStack(spacing: 10) {
                    mark
                    VStack(alignment: .leading, spacing: 1) {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(title)
                                .type(.smallStrong)
                                .foregroundStyle(titleColor)
                                .fixedSize(horizontal: false, vertical: true)
                            if isInReach, case let .working(_, since?) = state { RunningClock(since: since, color: HG.muted) }
                        }
                        if let note {
                            Text(note)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .accessibilityElement(children: .combine)
                button
            }
            .frame(minHeight: 44)
        }
    }

    @ViewBuilder
    private var button: some View {
        switch state {
        case .working, .waiting:
            if let onStop {
                Button("Stop", action: onStop)
                    .buttonStyle(.quiet(HG.bad, .smallStrong, alignment: .trailing))
                    .fixedSize()
                    .accessibilityLabel("Stop it")
                    .disabled(!isInReach)
            }
        case let .ended(ending):
            if ending.offersToGoOn, let onGoOn {
                Button("Go on", action: onGoOn)
                    .buttonStyle(.quiet(HG.accentText, .smallStrong, alignment: .trailing))
                    .fixedSize()
                    .accessibilityHint("Asks it to finish what is still open")
                    .disabled(!isInReach)
            }
        case .fresh:
            EmptyView()
        }
    }

    @ViewBuilder
    private var mark: some View {
        switch state {
        case .working: isInReach ? StatusMark(kind: .working, size: 16) : StatusMark(kind: .unfinished, size: 16)
        case .waiting: StatusMark(kind: .waiting, size: 16)
        case let .ended(ending): StatusMark(kind: ending.kind == .done ? .done : .unfinished, size: 16)
        case .fresh: EmptyView()
        }
    }

    private var title: String {
        switch state {
        case .fresh: return ""
        case let .working(words, _): return isInReach ? words : "It was working when the Mac stopped answering"
        case .waiting(.approval): return "Waiting for your approval"
        case .waiting(.answer): return "Waiting for your answer"
        case let .ended(ending): return ending.title
        }
    }

    private var titleColor: Color {
        if case let .ended(ending) = state {
            switch ending.kind {
            case .done: return HG.muted
            case .unfinished: return HG.ink
            case .failed: return HG.bad
            }
        }
        return HG.ink
    }

    private var note: String? {
        guard case let .ended(ending) = state else { return nil }
        let parts = [ending.detail, ending.when].compactMap { $0 }.filter { !$0.isEmpty }
        return parts.isEmpty ? nil : parts.joined(separator: "\n")
    }
}
