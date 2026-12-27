import Foundation

/// What stands above the message box: how the session stands, in one sentence, and what can be
/// done about it. The same for every case and in both apps.
struct WorkRow: Equatable, Sendable {
    /// One of its buttons.
    enum Choice: Equatable, Identifiable, Sendable {
        case step(Work.Step)
        /// The whole of an approval, where not all of it is in sight.
        case look
        /// All who could go on, instead of the one that is offered.
        case others

        var id: String {
            switch self {
            case let .step(step): return step.name
            case .look: return "look"
            case .others: return "others"
            }
        }

        var title: String {
            switch self {
            case let .step(step): return step.title
            case .look: return Copy.Row.look
            case .others: return Copy.Chooser.someoneElse
            }
        }

        var action: Work.Action? {
            if case let .step(step) = self { return step.action }
            return nil
        }
    }

    var mark: StatusMark.Kind
    /// Code stands between backticks.
    var line: String
    /// The same without the step of the plan, for a narrow screen. The plan above says it too.
    var short: String?
    /// One more sentence, about the next step or what went wrong.
    var note: String?
    /// When it ended and how long it took. The first thing to go where there is no room.
    var when: String?
    /// Since when it has been at it.
    var since: Date?
    var next: Choice?
    /// Plain words beside it. The first one belongs next to the button.
    var also: [Choice] = []

    /// The one filled button of the screen, where this row has it.
    var filled: Choice? {
        switch next {
        case let .step(step): return step.isQuiet || step.action == .stop ? nil : next
        case .look: return next
        case .others, nil: return nil
        }
    }

    /// It is at something, so the row keeps to one line and its height.
    var isWorking: Bool { mark == .working }

    /// What it offers right now.
    var actions: Set<Work.Action> { Set(([next].compactMap { $0 } + also).compactMap(\.action)) }

    /// Leaves out what only leads to a page that is open already.
    mutating func leaveOut(_ place: WorkPlace, of work: Work?) {
        func leads(_ choice: Choice) -> Bool {
            guard case let .step(step) = choice else { return false }
            return WorkSteps.place(of: step, in: work) == .work(place)
        }
        if let next, leads(next) { (self.next, note) = (nil, nil) }
        also.removeAll(where: leads)
    }
}

extension WorkRow {
    /// What the live connection knows, which is a moment ahead of `Work`.
    struct Now {
        var run: RunState
        var approval: ApprovalRequest?
        var question: UserQuestion?
        var steps: [PlanStep] = []
        var isInReach = true
        /// All of the approval is in sight, so it can be answered right here.
        var isInSight = false
        /// It has just stopped, and what comes next is not said yet.
        var isSettling = false
    }

    /// `nil` where there is nothing to say yet.
    init?(_ work: Work?, now: Now) {
        if let approval = now.approval {
            self.init(work, asks: approval, isInSight: now.isInSight)
        } else if let question = now.question {
            let known = work?.reason == .question ? work?.offers(.answer) : nil
            let next = question.onlyAnswer.map { Work.Step(.answer, $0) } ?? known
            self.init(
                mark: .waiting, line: question.question.inOneLine, next: .step(next ?? Work.Step(.answer, Copy.Row.answer)),
                // Nobody has to answer to get out of it.
                also: [.step(Work.Step(.stop, Copy.Row.stop))]
            )
        } else {
            switch now.run {
            case let .working(words, since):
                self.init(mark: .working, line: Self.live(words, work, now.steps), since: since, next: .step(Work.Step(.stop, Copy.Row.stop)))
                short = Self.withoutStep(line, now.steps)
            case .waiting:
                // What it asks is still on its way, and nothing can be answered before that.
                let isKnown = work?.reason == .approval || work?.reason == .question
                self.init(mark: .waiting, line: isKnown ? work?.line ?? "" : Copy.Row.waits)
            case .fresh:
                guard let work, work.reason != .new, !work.isAboutTheRun else { return nil }
                self.init(work, ending: nil)
            case let .ended(ending):
                if let work, work.isAboutTheRun {
                    if now.isSettling { self.init(mark: .working, line: work.line) } else { self.init(ending) }
                } else if let work {
                    self.init(work, ending: ending)
                } else {
                    self.init(ending)
                }
            }
        }
        if !now.isInReach, isWorking {
            mark = .unfinished
            line = Copy.Row.lostTouch
            (short, since) = (nil, nil)
        }
    }

    private init(_ work: Work?, asks approval: ApprovalRequest, isInSight: Bool) {
        // Only what was said about this very approval counts.
        let known = work.flatMap { $0.reason == .approval && ($0.asks == nil || $0.asks?.id == approval.id) ? $0 : nil }
        let allow = known?.offers(.allow) ?? Work.Step(.allow, Copy.Row.allow)
        var also = [known?.offers(.refuse) ?? Work.Step(.refuse, Copy.Row.refuse)]
        if isInSight, let always = known?.offers(.alwaysAllow) { also.append(always) }
        let line = known?.line ?? ""
        self.init(
            mark: .waiting, line: line.isEmpty ? ApprovalText(approval).line : line, note: allow.note,
            next: isInSight ? .step(allow) : .look, also: also.map(Choice.step)
        )
    }

    /// From a helper that does not know `Work`, or before it has said what comes next.
    private init(_ ending: RunEnding) {
        self.init(
            mark: ending.kind == .done ? .done : .unfinished, line: ending.title, note: ending.detail, when: ending.when,
            next: ending.offersToGoOn ? .step(Work.Step(.goOn, Copy.Row.goOn)) : nil
        )
    }

    private init(_ work: Work, ending: RunEnding?) {
        let next = work.next.flatMap { $0.action == nil ? nil : $0 }
        self.init(
            mark: work.reason == .testsBent ? .failed : work.mark, line: work.line,
            // Sometimes the sentence has room for it.
            note: next?.note.flatMap { work.line.contains($0) ? nil : $0 }, next: next.map(Choice.step),
            also: work.also.filter { $0.action != nil }.map(Choice.step)
        )
        switch work.reason {
        case .answered:
            // Whoever sees this row is reading it.
            (mark, line, when) = (.done, Copy.Row.answered, ending?.when)
        case .changed, .stopped, .failed, .unchecked, .noChecks:
            when = ending?.when
        case .checked, .checksFailed:
            when = work.checks.flatMap(Self.when)
        case .inMain:
            when = work.main?.at.map { TimestampFormatter.short($0) }
        case .checking:
            since = work.checks?.at.flatMap(TimestampFormatter.parse)
        case .landing:
            since = work.landing?.at.flatMap(TimestampFormatter.parse)
        case .limit where next?.action == .switch:
            // The one that is offered is not the only one. To begin afresh with a summary is there as well.
            also.removeAll { $0.action == .cleanSwitch }
            also.insert(.others, at: 0)
        case .guard?:
            if line.isEmpty, let guardLine = work.guard?.line, !guardLine.isEmpty { line = guardLine }
            when = work.guard?.at.flatMap { TimestampFormatter.parse($0) != nil ? TimestampFormatter.short($0) : nil } ?? ending?.when
            if work.guard?.saved != true {
                if self.next?.action == .goBack {
                    self.next = nil
                    note = Copy.Workers.noSnapshotNote
                }
                also.removeAll { $0.action == .goBack }
                if note == nil { note = Copy.Workers.noSnapshotNote }
            }
        default:
            break
        }
    }

    private static func when(_ checks: Work.Checks) -> String? {
        guard let at = checks.at else { return nil }
        let time = TimestampFormatter.short(at)
        return checks.seconds.map { Copy.Row.ended(time, after: DurationFormatter.short(seconds: $0)) } ?? time
    }

    /// What it does right now. The connection knows it first, but sometimes only that it
    /// thinks or writes, and then the Mac's own sentence says more.
    private static func live(_ words: String, _ work: Work?, _ steps: [PlanStep]) -> String {
        let says = [AgentState.runningTool, .thinking, .streaming].contains { $0.workWords == words } ? nil : words
        let line = says ?? (work?.reason == .writing && work?.line.isEmpty == false ? work!.line : words)
        guard !line.contains("step "), let index = steps.firstIndex(where: { $0.status == .inProgress }) else { return line }
        return Copy.Row.step(line, index + 1, of: steps.count)
    }

    private static func withoutStep(_ line: String, _ steps: [PlanStep]) -> String? {
        guard let index = steps.firstIndex(where: { $0.status == .inProgress }) else { return nil }
        let step = Copy.Row.step("", index + 1, of: steps.count)
        return line.hasSuffix(step) && line.count > step.count ? String(line.dropLast(step.count)) : nil
    }
}

extension Work {
    var mark: StatusMark.Kind {
        switch state {
        case .needsYou: return .waiting
        case .ready: return .ready
        case .working: return .working
        case .done: return reason == .inMain ? .arrived : .done
        }
    }
}

extension String {
    /// Line breaks and long gaps become one space.
    var inOneLine: String { split(whereSeparator: \.isWhitespace).joined(separator: " ") }

    /// A sentence of the Mac without the marks around its code.
    var withoutMarks: String { replacingOccurrences(of: "`", with: "") }
}
