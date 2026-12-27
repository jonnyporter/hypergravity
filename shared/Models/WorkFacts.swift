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
        case .checking, .checksFailed, .testsBent, .roundsExhausted: return .checks
        case .clash: return .clash
        default: return nil
        }
    }

    /// What the page about a place offers. `others` stand on the screen already, in the row above
    /// the message box, and nothing stands there twice.
    func steps(on place: WorkPlace, besides others: Set<Action> = []) -> [Step] {
        let own: Set<Action>
        switch place {
        case .changes: own = [.pushAll]
        case .checks: own = [.fixChecks]
        case .clash: own = [.fixClash]
        // What stands in the way belongs here as well, so that nobody has to look for the next step.
        case .main: own = [.land, .stop, .pullRequest, .openRequest, .push, .pushAll, .undoMerge, .cleanUp, .fixClash, .showClash, .fixChecks, .showChecks]
        }
        return steps.filter { step in step.action.map { own.contains($0) && !others.contains($0) } ?? false }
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
    /// All of it, where a name was too long for the line.
    var inFull: String?
    /// Nobody knows yet, it is being found out.
    var isOpen = false

    /// A session that changed nothing has none.
    static func all(_ work: Work) -> [WorkFact] {
        let changes: Work.Changes?
        if let direct = work.changes {
            changes = direct
        } else if work.isMultiRepo, let repos = work.repos {
            let combined = MultiRepo.combinedChanges(in: repos)
            changes = (combined.files > 0 || combined.commits > 0) ? combined : nil
        } else {
            changes = nil
        }
        guard let changes, changes.files > 0 || changes.commits > 0 else { return [] }
        let checkSource = work.checks ?? (work.isMultiRepo ? work.repos.flatMap(MultiRepo.weakestChecks) : nil)
        let mainSource = work.main ?? (work.isMultiRepo ? work.repos.flatMap(MultiRepo.weakestRepo)?.main : nil)
        let participatingCount = work.isMultiRepo ? (work.repos.map(MultiRepo.participatingRepos)?.count ?? 0) : 0
        let facts = [
            Self.changes(changes),
            checkSource.map(Self.checks),
            clash(work, main: mainSource),
            mainSource.map { main($0, participatingCount: participatingCount) },
        ].compactMap { $0 }
        // It takes a moment to find these out. One by one they would need a second line on a
        // phone, and give it back right after.
        guard facts.filter(\.isOpen).count > 1 else { return facts }
        return facts.filter { !$0.isOpen } + [WorkFact(id: "rest", words: .text(Copy.Fact.looksAtTheRest), isOpen: true)]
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
        if checks.guardBlocked > 0, ![.waiting, .running, .looking, .old].contains(checks.state) {
            return fact(Copy.Fact.guardBlocked(checks.guardBlocked), .bad)
        }
        switch checks.state {
        case .none: return fact(Copy.Fact.noChecks)
        case .looking: return WorkFact(id: "checks", words: .text(Copy.Fact.looksForChecks), opens: .checks, isOpen: true)
        case .waiting: return fact(Copy.Fact.checksWait)
        case .running: return fact(Copy.Fact.checksRun)
        case .old: return fact(Copy.Fact.notChecked)
        case .stopped: return fact(Copy.Fact.checksStopped)
        case .passed where checks.guardWarned > 0: return fact(Copy.Changes.guardFindings, .bad)
        case .passed: return fact(checks.passed > 0 ? Copy.Fact.passed(checks.passed) : Copy.Fact.checksPassed, .strong)
        case .failed: return fact(checks.failed > 0 ? Copy.Fact.failed(checks.failed) : Copy.Fact.checksFailed, .bad)
        }
    }

    private static func clash(_ work: Work, main: Work.Main?) -> WorkFact? {
        // What has arrived has nothing left to clash with.
        let clash = work.clash ?? (work.isMultiRepo ? work.repos.flatMap(MultiRepo.weakestClash) : nil)
        guard let clash, main?.state != .inMain else { return nil }
        func fact(_ tone: Tone, _ words: (String) -> String, orElse nameless: String) -> WorkFact {
            guard let other = clash.first(clash.state) else { return WorkFact(id: "clash", words: .text(nameless), tone: tone, opens: .clash) }
            let name = other.isMain ? main?.branch ?? other.title : other.title
            let short = name.cut(to: 24)
            return WorkFact(id: "clash", words: .text(words(short)), tone: tone, opens: .clash, inFull: short == name ? nil : words(name))
        }
        switch clash.state {
        case .none where (work.checks?.guardWarned ?? 0) > 0: return nil
        case .none: return WorkFact(id: "clash", words: .text(Copy.Fact.noClash))
        case .looking: return WorkFact(id: "clash", words: .text(Copy.Fact.looksForClashes), isOpen: true)
        // With other work nobody has to do anything yet. Whoever is merged second takes it in.
        case .lines: return fact(clash.first(.lines)?.isMain == false ? .strong : .bad, Copy.Fact.clash, orElse: Copy.Fact.someClash)
        case .sameFile: return fact(.quiet, Copy.Fact.sameFile, orElse: Copy.Fact.someFile)
        }
    }

    private static func main(_ main: Work.Main, participatingCount: Int) -> WorkFact {
        func fact(_ text: String, _ tone: Tone = .quiet) -> WorkFact {
            WorkFact(id: "main", words: .text(text), tone: tone, opens: .main)
        }
        switch main.state {
        case .open:
            let text = participatingCount >= 2 ? Copy.Multi.notInCount(main.branch, count: participatingCount) : Copy.Fact.notIn(main.branch)
            return fact(text)
        case .inMain: return fact(Copy.Fact.isIn(main.branch), .strong)
        case .lost: return fact(Copy.Fact.lost(main.missing), .bad)
        case .unclear: return fact(Copy.Fact.notFound(main.missing))
        case .looking: return WorkFact(id: "main", words: .text(Copy.Fact.looksIn(main.branch)), opens: .main, isOpen: true)
        }
    }
}

extension Work.Clash {
    /// The one that matters most: main first, then other work.
    func first(_ kind: State) -> Other? {
        with.first { $0.isMain && $0.kind == kind } ?? with.first { $0.kind == kind }
    }
}
