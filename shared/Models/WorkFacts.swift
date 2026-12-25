import Foundation

// MARK: - The line under the title

/// What a fact is about, and what a tap on it opens.
enum WorkPlace: String, Hashable, Sendable {
    case changes, checks, clash, main
}

extension Work {
    /// The page that says more than the one sentence, where there is one.
    var opens: WorkPlace? {
        switch reason {
        case .landing, .lost, .notLanded: return .main
        case .checking, .checksFailed: return .checks
        case .clash: return .clash
        default: return nil
        }
    }
}

/// One of the four facts about the work of a session.
struct WorkFact: Equatable, Identifiable, Sendable {
    enum Tone: Sendable { case strong, quiet, bad }

    enum Words: Equatable, Sendable {
        case lines(added: Int, removed: Int)
        case text(String)
    }

    let id: String
    let words: Words
    var tone: Tone = .quiet
    /// `nil` where there is nothing more to see.
    var opens: WorkPlace?

    /// A session that changed nothing has none.
    static func all(_ work: Work) -> [WorkFact] {
        guard let changes = work.changes, changes.files > 0 || changes.commits > 0 else { return [] }
        return [Self.changes(changes), work.checks.map(checks), clash(work), work.main.map(main)].compactMap { $0 }
    }

    /// For helpers that only know how many lines there are.
    static func lines(added: Int, removed: Int) -> WorkFact {
        WorkFact(id: "changes", words: .lines(added: added, removed: removed), opens: .changes)
    }

    private static func changes(_ changes: Work.Changes) -> WorkFact {
        guard changes.added == 0, changes.removed == 0 else { return lines(added: changes.added, removed: changes.removed) }
        return WorkFact(id: "changes", words: .text(CountWords.files(changes.files)), tone: .strong, opens: .changes)
    }

    private static func checks(_ checks: Work.Checks) -> WorkFact {
        func fact(_ text: String, _ tone: Tone = .quiet) -> WorkFact {
            WorkFact(id: "checks", words: .text(text), tone: tone, opens: .checks)
        }
        switch checks.state {
        case .none: return fact(Copy.Fact.noChecks)
        case .looking: return fact(Copy.Fact.looksForChecks)
        case .waiting: return fact(Copy.Fact.checksWait)
        case .running: return fact(Copy.Fact.checksRun)
        case .old: return fact(Copy.Fact.notChecked)
        case .stopped: return fact(Copy.Fact.checksStopped)
        case .passed: return fact(checks.passed > 0 ? Copy.Fact.passed(checks.passed) : Copy.Fact.checksPassed, .strong)
        case .failed: return fact(checks.failed > 0 ? Copy.Fact.failed(checks.failed) : Copy.Fact.checksFailed, .bad)
        }
    }

    private static func clash(_ work: Work) -> WorkFact? {
        // What has arrived has nothing left to clash with.
        guard let clash = work.clash, work.main?.state != .inMain else { return nil }
        func fact(_ text: String, _ tone: Tone = .quiet, _ opens: WorkPlace? = .clash) -> WorkFact {
            WorkFact(id: "clash", words: .text(text), tone: tone, opens: opens)
        }
        switch clash.state {
        case .none: return fact(Copy.Fact.noClash, .quiet, nil)
        case .looking: return fact(Copy.Fact.looksForClashes, .quiet, nil)
        case .lines:
            let other = clash.first(.lines)
            return fact(other.map { Copy.Fact.clash($0.isMain ? work.main?.branch ?? $0.title : $0.title) } ?? Copy.Fact.someClash, .bad)
        case .sameFile:
            let other = clash.first(.sameFile)
            return fact(other.map { Copy.Fact.sameFile($0.isMain ? work.main?.branch ?? $0.title : $0.title) } ?? Copy.Fact.someFile)
        }
    }

    private static func main(_ main: Work.Main) -> WorkFact {
        func fact(_ text: String, _ tone: Tone = .quiet) -> WorkFact {
            WorkFact(id: "main", words: .text(text), tone: tone, opens: .main)
        }
        switch main.state {
        case .open: return fact(Copy.Fact.notIn(main.branch))
        case .inMain: return fact(Copy.Fact.isIn(main.branch), .strong)
        case .lost: return fact(Copy.Fact.lost(main.missing), .bad)
        case .unclear: return fact(Copy.Fact.notFound(main.missing))
        case .looking: return fact(Copy.Fact.looksIn(main.branch))
        }
    }
}

extension Work.Clash {
    /// The one that matters most: main first, then other work.
    func first(_ kind: State) -> Other? {
        with.first { $0.isMain && $0.kind == kind } ?? with.first { $0.kind == kind }
    }
}
