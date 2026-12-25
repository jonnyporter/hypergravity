import Foundation

/// A piece of work on its way into the main branch, in full, for the page that shows it.
@MainActor
final class MainWork: ObservableObject {
    @Published private(set) var piece: WorkPiece?
    @Published private(set) var problem: String?
    private let client: APIClient
    private var asked: Work.Main?

    init(client: APIClient) { self.client = client }

    /// Asks again only when it stands differently.
    func look(_ main: Work.Main?, project: String) async {
        guard let main, main != asked else { return }
        guard let id = main.piece else {
            (asked, piece) = (main, nil)
            return
        }
        asked = main
        do {
            piece = try await client.fetchPiece(id, project: project)
            problem = nil
        } catch {
            asked = nil
            guard !error.isCancellation else { return }
            // What is known without it still stands on the page. A helper that has no more to say
            // about it is not a problem.
            let isUnknown = (error as? APIError)?.statusCode == 404
            problem = main.state == .lost && !isUnknown ? error.localizedDescription : nil
        }
    }
}

/// What the page about the main branch says.
struct MainWords: Equatable, Sendable {
    /// One of the steps of merging.
    struct Step: Equatable, Identifiable, Sendable {
        let step: Work.Landing.Step
        let title: String
        /// `nil` before anything has begun.
        var mark: StatusMark.Kind?

        var id: Work.Landing.Step { step }
    }

    struct Fact: Equatable, Identifiable, Sendable {
        let title: String
        let value: String

        var id: String { title }
    }

    let title: String
    /// In this order below the title.
    var notes: [String] = []
    /// Since when it has been on its way.
    var since: Date?
    var steps: [Step] = []
    var facts: [Fact] = []

    /// - Parameter isOwnCopy: whether the work has a folder of its own.
    init(_ work: Work, piece: WorkPiece? = nil, isOwnCopy: Bool = false) {
        let main = work.main
        let branch = main?.branch ?? "main"
        if let landing = work.landing, work.state == .working {
            title = Copy.Main.landing(branch)
            // Whom it waits for, or what it does in this step.
            notes = [landing.line].filter { !$0.isEmpty }
            since = landing.at.flatMap(TimestampFormatter.parse)
            // It looks at both sides first, but what is not committed yet does not take part.
            let isOpen = landing.known == .compare && (work.changes?.openFiles ?? 0) > 0
            steps = Self.steps(work, branch, at: isOpen ? .commit : landing.known, isWaiting: landing.place > 1)
            return
        }
        switch main?.state {
        case .inMain?:
            title = Copy.Main.isIn(main?.lines ?? 0, branch)
            if let at = main?.at ?? piece?.landedBy?.at { facts.append(Fact(title: Copy.Main.merged, value: TimestampFormatter.short(at))) }
            if let checks = work.checks, checks.state == .passed {
                facts.append(Fact(title: Copy.Main.checked, value: Copy.Main.checkedValue(checks.passed)))
            }
            if let changed = main?.changed, changed > 0 { facts.append(Fact(title: Copy.Main.changedLater, value: CountWords.lines(changed))) }
            if isOwnCopy {
                facts.append(Fact(title: Copy.Main.leftOver, value: work.offers(.cleanUp) == nil ? Copy.Main.nothingLeft : Copy.Main.copyLeft))
            }
        case .lost?:
            title = Copy.Main.lost(main?.missing ?? 0, branch)
            let missing = main?.missing ?? 0
            notes = [piece?.lost.isEmpty == false ? Copy.Main.lostNoteWithLines(missing) : Copy.Main.lostNote(missing)]
        case .unclear?:
            title = Copy.Main.unclear(main?.missing ?? 0, branch)
            notes = [Copy.Main.unclearNote(main?.missing ?? 0)]
        case .looking?:
            title = Copy.Main.looking(branch)
        case .open?, nil:
            title = Copy.Main.open(branch)
            // Something stands in the way. With a clash or a failed check, that comes first, and merging
            // only after it.
            if [.notLanded, .clash, .checksFailed].contains(work.reason) {
                notes = [Self.reason(work.line, after: title), Copy.Main.unchangedNote(branch)].filter { !$0.isEmpty }
                guard work.reason == .notLanded else { return }
            } else {
                let changes = work.changes
                notes = [Copy.Main.openNote(commits: changes?.commits ?? main?.ahead ?? 0, files: changes?.openFiles ?? 0, branch)]
                if let behind = main?.behind, behind > 0 { notes.append(Copy.Main.behindNote(behind, branch)) }
                notes = notes.filter { !$0.isEmpty }
            }
            steps = Self.steps(work, branch, at: nil, isWaiting: true)
        }
    }

    /// The steps as they stand while it is at one of them, or without marks before it begins.
    private static func steps(_ work: Work, _ branch: String, at current: Work.Landing.Step?, isWaiting: Bool) -> [Step] {
        let isUnderWay = work.landing != nil && work.state == .working
        let all = Work.Landing.Step.allCases.filter { step in
            switch step {
            // Nothing is said about checks where none are chosen.
            case .check: return work.checks.map { $0.state != .none } ?? false
            case .commit: return isUnderWay || (work.changes?.openFiles ?? 0) > 0
            default: return true
            }
        }
        let index = current.flatMap { all.firstIndex(of: $0) }
        return all.enumerated().map { position, step in
            let mark: StatusMark.Kind?
            if !isUnderWay {
                mark = nil
            } else if let index, !isWaiting {
                mark = position < index ? .arrived : position == index ? .working : .done
            } else {
                mark = .done
            }
            return Step(step: step, title: title(step, branch), mark: mark)
        }
    }

    private static func title(_ step: Work.Landing.Step, _ branch: String) -> String {
        switch step {
        case .commit: return Copy.Main.commit
        case .compare: return Copy.Main.compare(branch)
        case .takeIn: return Copy.Main.takeIn
        case .check: return Copy.Main.check
        case .merge: return Copy.Main.merge(branch)
        case .prove: return Copy.Main.prove(branch)
        }
    }

    /// The Mac says "Not merged into main, commit router.ts first" in one line. Below a title
    /// that says the first half already, only the second is worth reading.
    static func reason(_ line: String, after title: String) -> String {
        // Older Macs put a colon there.
        let cut = [", ", ": "].compactMap { line.range(of: $0) }.first {
            line[..<$0.lowerBound].withoutMarks.caseInsensitiveCompare(title) == .orderedSame
        }
        guard let cut else { return line }
        let rest = line[cut.upperBound...]
        return rest.prefix(1).uppercased() + rest.dropFirst() + (rest.hasSuffix(".") || rest.hasSuffix("…") ? "" : ".")
    }
}

private extension Substring {
    var withoutMarks: String { String(self).withoutMarks }
}
