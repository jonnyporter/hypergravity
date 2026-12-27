import Foundation

/// Talks to the checks endpoints. `ChecksWork` depends only on this protocol so tests can supply
/// a fake helper.
protocol ChecksHelper: AnyObject, Sendable {
    func fetchChecks(sessionID: String) async throws -> CheckList
    func runChecks(sessionID: String, only check: String?) async throws -> Work?
    func stopChecks(sessionID: String) async throws -> Work?
    func chooseChecks(sessionID: String, _ checks: [ChosenCheck]) async throws -> Work?
    func setChecksByItself(_ isOn: Bool, project path: String) async throws
    func setCheckRounds(_ rounds: Int, project path: String) async throws
}

/// The checks of one session, for the page that shows them.
@MainActor
final class ChecksWork: ObservableObject {
    @Published private(set) var list: CheckList?
    @Published private(set) var isSending = false
    @Published var problem: String?
    /// Ticked by the person who is choosing right now. `nil` while nobody does.
    @Published var ticked: Set<String>?
    /// A command of their own, as they type it.
    @Published var own = ""

    let socket: SessionSocket
    private let client: any ChecksHelper
    private var roundsClock: UInt64 = 0
    private var confirmedRounds: Int?
    private var confirmedRoundsClock: UInt64 = 0

    init(socket: SessionSocket, client: any ChecksHelper) {
        self.socket = socket
        self.client = client
    }

    func look() async {
        let started = roundsClock
        do {
            let new = try await client.fetchChecks(sessionID: socket.sessionID)
            if new != list { list = new }
            if started == roundsClock {
                confirmedRounds = new.rounds
                confirmedRoundsClock = started
            }
            problem = nil
        } catch {
            if !error.isCancellation { problem = error.localizedDescription }
        }
    }

    /// Runs one, or all that are chosen.
    func run(only check: String? = nil) async {
        await send { try await $0.runChecks(sessionID: $1, only: check) }
    }

    func stop() async { await send { try await $0.stopChecks(sessionID: $1) } }

    func startChoosing() { ticked = Set(list?.chosen.map(\.id) ?? []) }

    func stopChoosing() { (ticked, own) = (nil, "") }

    var hasChoice: Bool { ticked?.isEmpty == false || !own.asCommand.isEmpty }

    /// These count for the whole project from now on, and run at once.
    func choose() async {
        guard let list else { return }
        // In the order they stand in, so that the quick ones stay first.
        let known = list.checks.map(\.id).filter { ticked?.contains($0) == true }.map(ChosenCheck.known)
        let typed = own.asCommand
        let all = known + (typed.isEmpty ? [] : [.own(typed)])
        if await send({ try await $0.chooseChecks(sessionID: $1, all) }) { stopChoosing() }
    }

    func runByThemselves(_ isOn: Bool, project: String) async {
        let old = list?.byItself
        list?.byItself = isOn
        do {
            try await client.setChecksByItself(isOn, project: project)
        } catch {
            guard !error.isCancellation else { return }
            if let old { list?.byItself = old }
            problem = error.localizedDescription
        }
    }

    func setRounds(_ rounds: Int, project: String) async {
        let clamped = min(max(rounds, 0), 3)
        if confirmedRounds == nil { confirmedRounds = list?.rounds }
        roundsClock &+= 1
        let started = roundsClock
        list?.rounds = clamped
        do {
            try await client.setCheckRounds(clamped, project: project)
            if started >= confirmedRoundsClock {
                confirmedRoundsClock = started
                confirmedRounds = clamped
            }
            if started == roundsClock { problem = nil }
        } catch {
            guard started == roundsClock else { return }
            if let confirmedRounds { list?.rounds = confirmedRounds }
            if !error.isCancellation { problem = error.localizedDescription }
        }
    }

    @discardableResult
    private func send(_ work: (any ChecksHelper, String) async throws -> Work?) async -> Bool {
        guard !isSending else { return false }
        isSending = true
        defer { isSending = false }
        do {
            if let new = try await work(client, socket.sessionID) { socket.take(new) }
            problem = nil
        } catch {
            if case let .refused(_, new)? = error as? APIError { socket.take(new) }
            if !error.isCancellation { problem = error.localizedDescription }
            return false
        }
        await look()
        return true
    }
}

/// What the page of the checks says.
struct ChecksWords: Equatable, Sendable {
    enum Stage: Sendable {
        case looking
        /// Nothing in this project looks like a check.
        case nothing
        /// There are some, but nobody has said yet that they may run.
        case choose
        case notRun, old, waiting, running, stopped, failed, passed

        // ChecksView switches exhaustively on Stage and is outside this piece, so blocked aliases
        // failed until ChecksView handles a distinct case.
        static let blocked: Stage = .failed

        var isUnderWay: Bool { self == .waiting || self == .running }
    }

    let stage: Stage
    var isBlocked = false
    private(set) var title: String
    var note: String?
    /// The first failure of all, with the name of its check.
    var firstFailure: (check: String, text: String)?
    var proof: ProofSummary?
    var hasProof = false
    var proofStale = false

    static func == (a: ChecksWords, b: ChecksWords) -> Bool {
        a.stage == b.stage && a.isBlocked == b.isBlocked && a.title == b.title && a.note == b.note
            && a.firstFailure?.check == b.firstFailure?.check && a.firstFailure?.text == b.firstFailure?.text
            && a.proof == b.proof && a.hasProof == b.hasProof && a.proofStale == b.proofStale
    }

    /// - Parameters:
    ///   - list: what the Mac said about each of them.
    ///   - work: how they stand as a whole, which arrives sooner.
    init(_ list: CheckList?, work: Work.Checks?, project: String) {
        proof = list?.proof
        if let summary = list?.proof {
            hasProof = summary.hasAnyArtifact
            proofStale = summary.isStale
        } else {
            hasProof = work?.hasProof ?? false
            proofStale = work?.proofStale ?? false
        }
        guard let list else {
            (stage, title) = (.looking, Copy.Checks.looking)
            return
        }
        let chosen = list.chosen
        let results = chosen.compactMap(\.result)
        let current = chosen.first { $0.result?.state == .running }
        let isWaiting = work?.state == .waiting || (work == nil && current == nil && results.contains { $0.state == .waiting })
        let isRunning = work?.state == .running || current != nil
        let isOld = work?.state == .old || results.contains(where: \.isOld)
        let clearFindings = list.guardFindings.filter(\.clear)
        let blockedCount = max(clearFindings.count, work?.guardBlocked ?? 0)
        // Cached guard findings from an older tree must not hide stale results.
        if !isWaiting, !isRunning, !(isOld && (work?.guardBlocked ?? 0) == 0), blockedCount > 0 {
            stage = .blocked
            isBlocked = true
            title = Copy.Checks.blocked(blockedCount)
            note = clearFindings.first.flatMap { $0.fact.isEmpty ? nil : $0.fact }
            return
        }
        guard !list.checks.isEmpty else {
            (stage, title, note) = (.nothing, Copy.Checks.nothing, Copy.Checks.nothingNote(project))
            return
        }
        guard !chosen.isEmpty else {
            (stage, title, note) = (.choose, Copy.Checks.choose, Copy.Checks.chooseNote(project))
            return
        }
        if isWaiting {
            (stage, title, note) = (.waiting, Copy.Checks.waiting, Copy.Checks.waitingNote)
            return
        }
        if isRunning {
            (stage, title) = (.running, (current?.name ?? work?.name).map(Copy.Checks.running) ?? Copy.Checks.runningSome)
            note = Self.place(current?.result?.place ?? work?.place, isOver: false)
            return
        }
        guard !results.isEmpty else {
            (stage, title, note) = (.notRun, Copy.Checks.notRun, Copy.Checks.notRunNote(chosen.map(\.name), project))
            return
        }
        let sum = Self.sum(chosen)
        let last = results.compactMap(\.at).max().map { TimestampFormatter.short($0) }
        if isOld {
            (stage, title, note) = (.old, Copy.Checks.old, Copy.Checks.oldNote(sum, last))
            return
        }
        if work?.state == .stopped || results.contains(where: { $0.state == .stopped }) {
            (stage, title) = (.stopped, Copy.Checks.stopped)
            return
        }
        (stage, title) = (results.contains { $0.state == .failed } ? .failed : .passed, sum)
        let seconds = results.compactMap(\.seconds).reduce(0, +)
        let time = last.map { seconds > 0 ? Copy.Row.ended($0, after: DurationFormatter.short(seconds: seconds)) : $0 }
        note = [Self.place(results.first?.place, isOver: true), time.map { "\($0)." }].compactMap { $0 }.joined(separator: " ")
        if stage == .passed {
            if !list.guardFindings.isEmpty || (work?.guardWarned ?? 0) > 0 {
                title = Copy.Changes.guardFindings
                note = list.guardFindings.first?.fact
                return
            }
            note = [note, Copy.Checks.secretChanges].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
        }
        firstFailure = chosen.lazy.compactMap { check in
            guard check.result?.state == .failed, let text = check.result?.firstFailure, !text.isEmpty else { return nil }
            return (check.name, text)
        }.first
    }

    /// "32 passed, 2 failed", or the names where the output has no numbers.
    static func sum(_ checks: [Check]) -> String {
        let results = checks.compactMap(\.result)
        let passed = results.reduce(0) { $0 + $1.passed }
        let failed = results.reduce(0) { $0 + $1.failed }
        let bad = checks.filter { $0.result?.state == .failed }
        // A build that fails has no numbers, so the ones of the tests before it would hide it.
        if bad.contains(where: { $0.result?.failed == 0 }) {
            return bad.count == 1 ? bad[0].result?.explanation ?? Copy.Checks.failed(bad[0].name) : Copy.Checks.someFailed(bad.count, of: checks.count)
        }
        if passed + failed > 0 { return Copy.Checks.numbers(passed: passed, failed: failed) }
        return checks.count == 1 ? Copy.Checks.passed(checks[0].name) : Copy.Checks.allPassed(checks.count)
    }

    private static func place(_ place: String?, isOver: Bool) -> String? {
        switch place {
        case "copy": return isOver ? Copy.Checks.wasInCopy : Copy.Checks.inCopy
        case "folder": return isOver ? Copy.Checks.wasInFolder : Copy.Checks.inFolder
        default: return nil
        }
    }
}

extension String {
    /// A typed command without what a phone's keyboard makes of quotes and dashes.
    var asCommand: String {
        [("\u{201C}", "\""), ("\u{201D}", "\""), ("\u{2018}", "'"), ("\u{2019}", "'"), ("\u{2014}", "--"), ("\u{2013}", "--"), ("\u{2026}", "...")]
            .reduce(trimmingCharacters(in: .whitespacesAndNewlines)) { $0.replacingOccurrences(of: $1.0, with: $1.1) }
    }
}

extension Check {
    /// How it went, for the end of its row.
    var outcome: String? {
        guard let result else { return nil }
        switch result.state {
        case .passed: return Copy.Checks.rowPassed(result.passed)
        case .failed: return Copy.Checks.rowFailed(result.failed)
        case .stopped: return Copy.Checks.rowStopped
        default: return nil
        }
    }

    var mark: StatusMark.Kind {
        switch result?.state {
        case .running?: return .working
        case .passed?: return result?.isOld == true ? .done : .arrived
        case .failed?: return result?.isOld == true ? .done : .failed
        case .stopped?: return .unfinished
        default: return .done
        }
    }

    /// The command, and where it runs if that is not the top of the project.
    var words: String { folder.map { Copy.Checks.command(command, in: $0) } ?? command }
}
