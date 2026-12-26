import DeckelCore
import Foundation

extension Engine {
    /// Reconciles merged and held stretches for modes or exact hunks left out by a merge,
    /// rename-blind merge conflict verdicts, and false alarms on newly written lines that arrived.
    func reconcileArrival(_ facts: inout FolderFacts, rangePaths: Set<String>?, deadline: Date) async throws {
        guard facts.arrival.isComplete, let targetTip = facts.targetTip, !facts.stretches.isEmpty else { return }
        guard facts.arrival.state != .open, facts.arrival.state != .nothing else { return }
        let verifier = LandedVerifier(runner: await core.runner, directory: URL(fileURLWithPath: facts.root), deadline: deadline)
        facts.arrival = try await verifier.reconcile(facts, targetTip: targetTip, rangePaths: rangePaths)
    }

    /// Checks whether a piece tip has any ignorant merge on its path to the target within the deadline.
    func hasIgnorantMerge(in root: String, from tip: String, to targetTip: String, deadline: Date) async throws -> Bool {
        let verifier = LandedVerifier(runner: await core.runner, directory: URL(fileURLWithPath: root), deadline: deadline)
        return try await verifier.hasIgnorantMerge(from: tip, to: targetTip)
    }

    /// Runs git with cancellation support, an ActiveProcessHandle, and a shared deadline.
    static func runBudgetedGit(
        _ runner: CommandRunner,
        _ arguments: [String],
        in directory: URL,
        deadline: Date,
        extraEnvironment: [String: String] = [:],
        maxOutputBytes: Int = 64 * 1024 * 1024
    ) async throws -> CommandResult {
        try Task.checkCancellation()
        let remaining = deadline.timeIntervalSinceNow
        if remaining <= 0 { throw CheckStop.timeLimit }
        let handle = ActiveProcessHandle()
        let fullArgs = CommandRunner.safeGitPrefixArgs + ["--literal-pathspecs"] + arguments
        let env = runner.safeGitEnvironment(extra: extraEnvironment)
        let result = try await runner.run(
            executable: ToolResolver.shared.gitPath,
            arguments: fullArgs,
            workingDirectory: directory,
            environment: env,
            timeoutSeconds: max(0.1, remaining),
            maxOutputBytes: maxOutputBytes,
            handle: handle
        )
        if result.cancelled { throw CancellationError() }
        if result.timedOut { throw CheckStop.timeLimit }
        return result
    }
}

enum CheckStop: Error {
    case timeLimit
    case tooLarge
}

private actor LandedVerifier {
    struct RawFile: Sendable {
        var path: String
        var oldPath: String?
        var oldMode: String
        var newMode: String
        var oldOID: String
        var newOID: String

        var isAdded: Bool { oldMode == "000000" }
        var isDeleted: Bool { newMode == "000000" }
        var isSubmodule: Bool { oldMode == "160000" || newMode == "160000" }
    }

    struct Step: Sendable {
        var oid: String
        var from: String
        var others: [String]
    }

    struct Route: Sendable {
        var steps: [Step]
        var members: Set<String>
        var allParents: [String: [String]]
    }

    struct FileState: Sendable {
        var path: String
        var mode: String
        var oid: String
    }

    private enum LineFate {
        case present
        case editedLater
        case lost(commitOID: String, isRevert: Bool, isMerge: Bool)
        case unclear(commitOID: String, reason: String)
    }

    let runner: CommandRunner
    let directory: URL
    let deadline: Date

    private static let maxTextBytes = 2 * 1024 * 1024
    private static let maxFilesPerSegment = 4000
    private static let pathBatch = 300
    private static let shownLines = 200
    private static let maxCachedBlobs = 256

    private var emptyTreeOID: String?
    private var routeCache: [String: Route?] = [:]
    private var rawCache: [String: [RawFile]] = [:]
    private var blobCache: [String: [String]?] = [:]
    private var treeCache: [String: FileState?] = [:]
    private var commitCache: [String: LandedCommit?] = [:]
    private var messageCache: [String: (subject: String, body: String)?] = [:]
    private var refsCache: [(tip: String, name: String)]?

    init(runner: CommandRunner, directory: URL, deadline: Date) {
        self.runner = runner
        self.directory = directory
        self.deadline = deadline
    }

    private func checkBudget() throws {
        try Task.checkCancellation()
        if Date() >= deadline { throw CheckStop.timeLimit }
    }

    func hasIgnorantMerge(from tip: String, to targetTip: String) async throws -> Bool {
        guard tip != targetTip else { return false }
        let start: String
        if try await isAncestor(tip, of: targetTip) {
            start = tip
        } else if let mb = try await gitLine(["merge-base", tip, targetTip]), mb != targetTip {
            start = mb
        } else {
            return false
        }
        guard let route = try await route(from: start, to: targetTip) else { return false }
        return route.allParents.contains { _, parents in
            parents.count > 1 && parents.contains { !route.members.contains($0) }
        }
    }

    func reconcile(_ facts: FolderFacts, targetTip: String, rangePaths: Set<String>?) async throws -> Arrival {
        var arrival = facts.arrival
        do {
            let empty = try await emptyTree()
            let endTip = facts.stretches[0].tip
            var later: Set<String> = []
            var didChange = false
            var addedUnclear = false
            if try await normalizePureRenameFindings(&arrival, facts: facts, empty: empty) {
                didChange = true
            }
            var pendingLeftOut: [(
                base: String, tip: String, routeStart: String, isHeld: Bool, changes: [RawFile],
                route: Route, ignorantOIDs: Set<String>, endTip: String?, later: Set<String>
            )] = []

            for (stretchIndex, stretch) in facts.stretches.enumerated() {
                try checkBudget()
                let base = stretch.base ?? empty
                if base != stretch.tip {
                    let routeStart: String?
                    let isHeld: Bool
                    if let held = stretch.heldBy {
                        if held != base, held != stretch.tip, try await isAncestor(held, of: targetTip) {
                            routeStart = held
                            isHeld = true
                        } else {
                            routeStart = nil
                            isHeld = false
                        }
                    } else if try await isAncestor(stretch.tip, of: targetTip) {
                        routeStart = stretch.tip
                        isHeld = false
                    } else {
                        routeStart = nil
                        isHeld = false
                    }

                    if let routeStart, let route = try await route(from: routeStart, to: targetTip) {
                        var ignorantMergeByOID: [String: Step] = [:]
                        for (oid, parents) in route.allParents where parents.count > 1 && !later.contains(oid) {
                            guard parents.contains(where: { !route.members.contains($0) }),
                                  let fromIndex = parents.firstIndex(where: route.members.contains) else { continue }
                            var others = parents
                            others.remove(at: fromIndex)
                            ignorantMergeByOID[oid] = Step(oid: oid, from: parents[fromIndex], others: others)
                        }
                        if !ignorantMergeByOID.isEmpty {
                            let ignorantOIDs = Set(ignorantMergeByOID.keys)
                            let allChanges = try await rawDiff(base, stretch.tip)
                            if allChanges.count > Self.maxFilesPerSegment { throw CheckStop.tooLarge }
                            let changes = allChanges.filter { change in
                                guard let rangePaths else { return true }
                                return rangePaths.contains(change.path) || change.oldPath.map(rangePaths.contains) == true
                            }

                            let hasLaterStretch: Bool
                            if !isHeld, stretchIndex > 0 {
                                hasLaterStretch = try await isAncestor(stretch.tip, of: endTip)
                            } else {
                                hasLaterStretch = false
                            }

                            if !isHeld {
                                // Pass 1: Clear false alarms where a newly written distinctive line arrived verbatim
                                // in the merge, no ignorant parent had it, and no later loss undid it.
                                let pass1 = try await clearFalseAlarms(
                                    &arrival, stretchTip: stretch.tip, targetTip: targetTip, changes: changes,
                                    route: route, ignorantMergeByOID: ignorantMergeByOID
                                )
                                if pass1.changed { didChange = true }
                                if pass1.addedUnclear { addedUnclear = true }

                                // Pass 2: Re-check merge conflict findings where a rename hid the other parent's file.
                                if try await recheckRenamedMergeFindings(
                                    &arrival, routeStart: routeStart, changes: changes,
                                    route: route, ignorantMergeByOID: ignorantMergeByOID
                                ) {
                                    didChange = true
                                }
                            }

                            // Pass 2b: Re-check deleted imports that an ignorant merge kept from another parent.
                            let pass2b = try await recheckRestoredImports(
                                &arrival, tip: stretch.tip, routeStart: routeStart, isHeld: isHeld,
                                changes: changes, route: route, ignorantMergeByOID: ignorantMergeByOID
                            )
                            if pass2b.changed { didChange = true }
                            if pass2b.addedUnclear { addedUnclear = true }

                            // Run Pass 3 after all stretches finish Pass 1, 2, and 2b so moved-line credits reflect settled findings.
                            pendingLeftOut.append((
                                base: base, tip: stretch.tip, routeStart: routeStart, isHeld: isHeld,
                                changes: changes, route: route, ignorantOIDs: ignorantOIDs,
                                endTip: hasLaterStretch ? endTip : nil, later: later
                            ))
                        }
                    }
                }
                if stretchIndex + 1 < facts.stretches.count, !stretch.isWithin {
                    let since = stretch.base.map { ["^\($0)"] } ?? []
                    later.formUnion(try await gitLines(["rev-list", "--max-count=5000", stretch.tip] + since + ["--"]))
                }
            }

            // Pass 3: Catch modes and exact hunks left out by an ignorant merge.
            var fullLinesByID = try await reconstructTruncatedFindings(arrival, stretches: facts.stretches, empty: empty)
            var skippedRemovedCredits: [String: [MoveKey: Int]] = [:]
            var nextLeftOutID = arrival.findings.count
            for item in pendingLeftOut {
                let pass3 = try await addLeftOutLosses(
                    &arrival, sourceName: facts.branch ?? "work", root: facts.root, base: item.base, tip: item.tip,
                    routeStart: item.routeStart, isHeld: item.isHeld, changes: item.changes, route: item.route,
                    ignorantOIDs: item.ignorantOIDs, endTip: item.endTip, later: item.later,
                    fullLinesByID: &fullLinesByID, skippedRemovedCredits: &skippedRemovedCredits, nextLeftOutID: &nextLeftOutID
                )
                if pass3.changed { didChange = true }
                if pass3.addedUnclear { addedUnclear = true }
            }

            if deduplicateMovedFindings(&arrival, fullLinesByID: fullLinesByID, skippedRemovedCredits: skippedRemovedCredits) {
                didChange = true
            }
            if didChange { recomputeArrival(&arrival, addedUnclear: addedUnclear) }
        } catch CheckStop.timeLimit {
            arrival.isComplete = false
            if arrival.state == .arrived { arrival.state = .unclear }
        } catch CheckStop.tooLarge {
            arrival.isComplete = false
            if arrival.state == .arrived { arrival.state = .unclear }
        }
        return arrival
    }

    private func normalizePureRenameFindings(_ arrival: inout Arrival, facts: FolderFacts, empty: String) async throws -> Bool {
        let pureRenames: [String: String] = Dictionary(
            facts.files.compactMap { file -> (String, String)? in
                guard file.kind == .renamed, file.added == 0, file.removed == 0, let oldPath = file.oldPath else { return nil }
                return (file.path, oldPath)
            },
            uniquingKeysWith: { first, _ in first }
        )
        guard !pureRenames.isEmpty,
              arrival.findings.contains(where: { $0.isGone && $0.kind == .newFile && pureRenames[$0.path] != nil }) else {
            return false
        }

        // DeckelCore runs diff-tree -M without -B, so moving a file and writing a new file at its old path
        // leaves the destination as .newFile with all original lines counted as added.
        var verified: Set<String> = []
        for stretch in facts.stretches {
            try checkBudget()
            let base = stretch.base ?? empty
            guard base != stretch.tip else { continue }
            let changes = try await rawDiff(base, stretch.tip)
            if changes.count > Self.maxFilesPerSegment { throw CheckStop.tooLarge }
            let byPath = Dictionary(changes.map { ($0.path, $0) }, uniquingKeysWith: { first, _ in first })
            for (path, oldPath) in pureRenames where !verified.contains(path) {
                guard let added = byPath[path], added.isAdded, !added.isSubmodule,
                      let replaced = byPath[oldPath], !replaced.isAdded, !replaced.isDeleted, !replaced.isSubmodule,
                      replaced.oldOID == added.newOID else { continue }
                verified.insert(path)
            }
        }
        guard !verified.isEmpty else { return false }

        var existingRenames = Set(arrival.findings.filter { $0.isGone && $0.kind == .rename }.map(\.path))
        var updated: [LandedFinding] = []
        updated.reserveCapacity(arrival.findings.count)
        var changed = false
        for finding in arrival.findings {
            if finding.isGone, finding.kind == .newFile, verified.contains(finding.path), let oldPath = pureRenames[finding.path] {
                changed = true
                guard existingRenames.insert(finding.path).inserted else { continue }
                updated.append(LandedFinding(
                    id: finding.id, status: finding.status, sourceID: finding.sourceID, sourceName: finding.sourceName,
                    agent: finding.agent, worktreePath: finding.worktreePath, path: finding.path, kind: .rename,
                    header: "renamed from \(oldPath)", lines: [], omittedLines: 0, reason: finding.reason,
                    lastSeen: finding.lastSeen, lastSeenCommit: finding.lastSeenCommit, laterCommit: finding.laterCommit,
                    alsoIn: finding.alsoIn, count: 0, isTakenBack: finding.isTakenBack
                ))
            } else {
                updated.append(finding)
            }
        }
        if changed { arrival.findings = updated }
        return changed
    }

    // MARK: - Pass 1: False alarms on newly added lines that arrived verbatim

    private func clearFalseAlarms(
        _ arrival: inout Arrival, stretchTip: String, targetTip: String,
        changes: [RawFile], route: Route, ignorantMergeByOID: [String: Step]
    ) async throws -> (changed: Bool, addedUnclear: Bool) {
        let changeByPath = Dictionary(changes.map { ($0.path, $0) }, uniquingKeysWith: { first, _ in first })
        var updated: [LandedFinding] = []
        var changed = false
        var addedUnclear = false

        for finding in arrival.findings {
            try checkBudget()
            guard finding.status == .missing, finding.isTakenBack != true, !finding.lines.isEmpty,
                  !finding.reason.contains("old order"),
                  finding.lines.contains(where: { $0.isMissing && $0.kind == .added && Self.isSignificant(Self.canonical($0.text)) }),
                  let mergeOID = finding.laterCommit?.oid, let mergeStep = ignorantMergeByOID[mergeOID],
                  let change = changeByPath[finding.path], !change.isDeleted, !change.isSubmodule,
                  let tipLines = try await blobLines(change.newOID) else {
                updated.append(finding)
                continue
            }
            let baseLines = change.isAdded ? [] : (try await blobLines(change.oldOID) ?? [])
            let tipState = FileState(path: change.path, mode: change.newMode, oid: change.newOID)
            let mergeState: FileState?
            if let mergeIndex = route.steps.firstIndex(where: { $0.oid == mergeOID }),
               let states = try await traceStates(path: change.path, oid: change.newOID, mode: change.newMode, along: route.steps) {
                mergeState = states[mergeIndex]
            } else if let toMerge = try await self.route(from: stretchTip, to: mergeOID),
                      let states = try await traceStates(path: change.path, oid: change.newOID, mode: change.newMode, along: toMerge.steps) {
                mergeState = states.last ?? nil
            } else {
                mergeState = nil
            }
            guard let mergeState, let mergeLines = try await blobLines(mergeState.oid) else {
                updated.append(finding)
                continue
            }

            // Collect the other parents' file contents at the merge so lines independently added by main are never claimed.
            let pathAtMerge = mergeState.path
            var otherParentLines: [[String]] = []
            var preWorkOIDs: Set<String> = change.isAdded ? [] : [change.oldOID]
            var otherReadable = true
            for other in mergeStep.others where !route.members.contains(other) {
                let otherRaw = try await rawDiff(other, mergeStep.oid).first { $0.path == pathAtMerge && !$0.isDeleted }
                let otherPath = otherRaw?.oldPath ?? pathAtMerge
                if let otherState = try await fileState(at: otherPath, in: other) {
                    preWorkOIDs.insert(otherState.oid)
                    guard let lines = try await blobLines(otherState.oid) else {
                        otherReadable = false
                        break
                    }
                    otherParentLines.append(lines)
                }
            }
            guard otherReadable else {
                updated.append(finding)
                continue
            }

            var newLines = finding.lines
            var cleared = 0
            var editedLaterCount = 0
            var droppedInMergeCount = 0
            var laterLoss: (oid: String, isRevert: Bool, isMerge: Bool)?
            var laterUnclear: (oid: String, reason: String)?

            for index in newLines.indices {
                try checkBudget()
                let line = newLines[index]
                guard line.isMissing, line.kind == .added else { continue }
                let key = Self.canonical(line.text), letters = Self.letters(line.text)
                if !Self.isSignificant(key) { continue }
                guard Self.isDistinctive(key) else { droppedInMergeCount += 1; continue }
                // Require the line to be genuinely novel (absent from base and from every ignorant parent)
                // and preserved with exact non-whitespace characters (including punctuation and quotes) in the merge.
                guard Self.countCanonical(key, in: baseLines) == 0 else { droppedInMergeCount += 1; continue }
                guard otherParentLines.allSatisfy({ Self.countCanonical(key, in: $0) == 0 }) else { droppedInMergeCount += 1; continue }
                let inTip = Self.countLetters(letters, in: tipLines)
                guard inTip > 0, Self.countLetters(letters, in: mergeLines) >= inTip else { droppedInMergeCount += 1; continue }

                // Follow every commit after the merge, recursing into side branches that descend from the merge.
                let fate = try await followLineAfter(
                    startOID: mergeOID, startState: mergeState, to: targetTip,
                    key: key, letters: letters, needed: inTip,
                    preWorkOIDs: preWorkOIDs, stretchTip: stretchTip, tipState: tipState,
                    rootMembers: route.members
                )
                switch fate {
                case .present:
                    newLines[index] = LandedLine(kind: line.kind, text: line.text, isMissing: false)
                    cleared += 1
                case .editedLater:
                    newLines[index] = LandedLine(kind: line.kind, text: line.text, isMissing: false)
                    cleared += 1
                    editedLaterCount += 1
                case .lost(let commitOID, let isRevert, let isMerge):
                    if laterLoss == nil { laterLoss = (commitOID, isRevert, isMerge) }
                case .unclear(let commitOID, let reason):
                    if laterUnclear == nil { laterUnclear = (commitOID, reason) }
                }
            }

            if cleared > 0, !newLines.contains(where: { $0.isMissing && $0.kind == .added && Self.isSignificant(Self.canonical($0.text)) }) {
                for index in newLines.indices where newLines[index].isMissing && newLines[index].kind == .added {
                    newLines[index] = LandedLine(kind: newLines[index].kind, text: newLines[index].text, isMissing: false)
                    cleared += 1
                }
            }

            if cleared == 0 {
                // If every missing line actually arrived in the merge and was lost or obscured later, blame that later commit.
                if droppedInMergeCount == 0, let loss = laterLoss, let commit = try await commitSummary(loss.oid) {
                    var blamed = finding
                    blamed.laterCommit = commit
                    if loss.isRevert {
                        blamed.isTakenBack = true
                        blamed.reason = "Commit \(commit.short) took it back."
                    } else if loss.isMerge {
                        blamed.reason = "Merge \(commit.short) dropped these lines."
                    } else {
                        blamed.reason = "Commit \(commit.short) put the old version back."
                    }
                    updated.append(blamed)
                    changed = true
                } else if droppedInMergeCount == 0, let unclear = laterUnclear, let commit = try await commitSummary(unclear.oid) {
                    var doubtful = finding
                    doubtful.status = .unclear
                    doubtful.laterCommit = commit
                    doubtful.reason = unclear.reason
                    updated.append(doubtful)
                    changed = true
                    addedUnclear = true
                } else {
                    updated.append(finding)
                }
                continue
            }

            let remaining = newLines.count(where: \.isMissing)
            if remaining == 0, finding.omittedLines > 0 {
                // Do not leave a truncated text finding with zero visible missing lines.
                updated.append(finding)
                continue
            }
            changed = true
            arrival.changed += editedLaterCount
            if remaining == 0 { continue }
            var nextStatus = finding.status
            var nextReason = finding.reason
            var nextCommit = finding.laterCommit
            var nextTakenBack = finding.isTakenBack
            if droppedInMergeCount == 0, let loss = laterLoss, let commit = try await commitSummary(loss.oid) {
                nextCommit = commit
                if loss.isRevert {
                    nextTakenBack = true
                    nextReason = "Commit \(commit.short) took it back."
                } else if loss.isMerge {
                    nextReason = "Merge \(commit.short) dropped these lines."
                } else {
                    nextReason = "Commit \(commit.short) put the old version back."
                }
            } else if droppedInMergeCount == 0, laterLoss == nil, let unclear = laterUnclear, let commit = try await commitSummary(unclear.oid) {
                nextStatus = .unclear
                nextCommit = commit
                nextReason = unclear.reason
                addedUnclear = true
            }
            updated.append(LandedFinding(
                id: finding.id, status: nextStatus, sourceID: finding.sourceID, sourceName: finding.sourceName,
                agent: finding.agent, worktreePath: finding.worktreePath, path: finding.path, kind: finding.kind,
                header: finding.header, lines: newLines, omittedLines: finding.omittedLines, reason: nextReason,
                lastSeen: finding.lastSeen, lastSeenCommit: finding.lastSeenCommit, laterCommit: nextCommit,
                alsoIn: finding.alsoIn, count: max(1, finding.count - cleared), isTakenBack: nextTakenBack
            ))
        }

        if changed { arrival.findings = updated }
        return (changed, addedUnclear)
    }

    private func followLineAfter(
        startOID: String, startState: FileState, to endOID: String,
        key: [UInt8], letters: [UInt8], needed: Int,
        preWorkOIDs: Set<String>, stretchTip: String, tipState: FileState,
        rootMembers: Set<String>, initialCanonical: Bool = false, depth: Int = 0
    ) async throws -> LineFate {
        guard depth < 20 else {
            return .unclear(commitOID: endOID, reason: "History was too deep to verify this line.")
        }
        guard let subRoute = try await route(from: startOID, to: endOID) else {
            return .unclear(commitOID: endOID, reason: "History could not be followed.")
        }
        if subRoute.steps.isEmpty { return .present }
        guard let states = try await traceStates(path: startState.path, oid: startState.oid, mode: startState.mode, along: subRoute.steps) else {
            return .unclear(commitOID: endOID, reason: "File history could not be followed.")
        }

        var fate: LineFate = .present
        var trackCanonicalOnly = initialCanonical

        for (stepIndex, step) in subRoute.steps.enumerated() {
            try checkBudget()
            let stateAfter = states[stepIndex]
            let linesAfter: [String]
            if let stateAfter {
                guard let text = try await blobLines(stateAfter.oid) else {
                    if case .present = fate {
                        let label = step.others.isEmpty ? "Commit" : "Merge"
                        fate = .unclear(
                            commitOID: step.oid,
                            reason: "\(label) \(String(step.oid.prefix(8))) made this file too large to compare, or no text."
                        )
                    }
                    continue
                }
                linesAfter = text
            } else {
                linesAfter = []
            }

            let countNow = trackCanonicalOnly ? Self.countCanonical(key, in: linesAfter) : Self.countLetters(letters, in: linesAfter)
            if countNow >= needed {
                fate = .present
                continue
            }
            if !trackCanonicalOnly, Self.countCanonical(key, in: linesAfter) >= needed, step.others.isEmpty {
                // A formatter changed punctuation or quotes on top of the arrived line; keep following canonically.
                trackCanonicalOnly = true
                fate = .present
                continue
            }

            guard case .present = fate else { continue }

            if !step.others.isEmpty {
                var sideLoss: LineFate?
                var sideUnclear: LineFate?
                var hasIgnorantOther = false
                for other in step.others {
                    if subRoute.members.contains(other) {
                        let otherFate = try await followLineAfter(
                            startOID: startOID, startState: startState, to: other,
                            key: key, letters: letters, needed: needed,
                            preWorkOIDs: preWorkOIDs, stretchTip: stretchTip, tipState: tipState,
                            rootMembers: rootMembers, initialCanonical: initialCanonical, depth: depth + 1
                        )
                        switch otherFate {
                        case .lost:
                            if sideLoss == nil { sideLoss = otherFate }
                        case .unclear:
                            if sideUnclear == nil { sideUnclear = otherFate }
                        case .present, .editedLater:
                            break
                        }
                    } else if rootMembers.contains(other) {
                        let otherFate = try await followLineAfter(
                            startOID: stretchTip, startState: tipState, to: other,
                            key: key, letters: letters, needed: needed,
                            preWorkOIDs: preWorkOIDs, stretchTip: stretchTip, tipState: tipState,
                            rootMembers: rootMembers, initialCanonical: false, depth: depth + 1
                        )
                        switch otherFate {
                        case .lost:
                            if sideLoss == nil { sideLoss = otherFate }
                        case .unclear:
                            if sideUnclear == nil { sideUnclear = otherFate }
                        case .present, .editedLater:
                            break
                        }
                    } else {
                        hasIgnorantOther = true
                    }
                }
                if let sideLoss {
                    fate = sideLoss
                } else if hasIgnorantOther {
                    fate = .lost(commitOID: step.oid, isRevert: false, isMerge: true)
                } else if let sideUnclear {
                    fate = sideUnclear
                } else {
                    fate = .editedLater
                }
            } else if try await isRevertCommit(step.oid) {
                fate = .lost(commitOID: step.oid, isRevert: true, isMerge: false)
            } else if let stateAfter, try await isStaleBranchBlob(stateAfter.oid, at: stateAfter.path, step: step, stretchTip: stretchTip) {
                fate = .lost(commitOID: step.oid, isRevert: false, isMerge: false)
            } else if let stateAfter, preWorkOIDs.contains(stateAfter.oid), !(try await announcesRemoval(step.oid)) {
                let touchedCount = try await rawDiff(step.from, step.oid).count
                if touchedCount > 1 {
                    fate = .lost(commitOID: step.oid, isRevert: false, isMerge: false)
                } else {
                    fate = .unclear(commitOID: step.oid, reason: "Commit \(String(step.oid.prefix(8))) put the exact old version back.")
                }
            } else {
                fate = .editedLater
            }
        }
        return fate
    }

    // MARK: - Pass 2: Rename-blind merge conflict verdicts

    private func recheckRenamedMergeFindings(
        _ arrival: inout Arrival, routeStart: String, changes: [RawFile],
        route: Route, ignorantMergeByOID: [String: Step]
    ) async throws -> Bool {
        let changeByPath = Dictionary(changes.map { ($0.path, $0) }, uniquingKeysWith: { first, _ in first })
        var changed = false

        for index in arrival.findings.indices {
            try checkBudget()
            var finding = arrival.findings[index]
            guard finding.status == .changedLater || finding.status == .unclear,
                  !DiffParser.isLockfile(path: finding.path),
                  finding.reason.contains("wrote both versions into one") || finding.reason.contains("neither side had"),
                  let mergeOID = finding.laterCommit?.oid, let step = ignorantMergeByOID[mergeOID] else { continue }

            // Trace the file's path along the route to the merge so earlier renames before the merge are followed.
            let pathBeforeMerge: String
            let mergePath: String
            if let change = changeByPath[finding.path] {
                if let mergeIndex = route.steps.firstIndex(where: { $0.oid == mergeOID }),
                   let states = try await traceStates(path: change.path, oid: change.newOID, mode: change.newMode, along: route.steps) {
                    pathBeforeMerge = mergeIndex > 0 ? (states[mergeIndex - 1]?.path ?? finding.path) : finding.path
                    mergePath = states[mergeIndex]?.path ?? pathBeforeMerge
                } else if let toMerge = try await self.route(from: routeStart, to: mergeOID),
                          let states = try await traceStates(path: change.path, oid: change.newOID, mode: change.newMode, along: toMerge.steps),
                          !states.isEmpty {
                    pathBeforeMerge = states.count > 1 ? (states[states.count - 2]?.path ?? finding.path) : finding.path
                    mergePath = states.last.flatMap { $0 }?.path ?? pathBeforeMerge
                } else {
                    pathBeforeMerge = finding.path
                    mergePath = try await rawDiff(step.from, step.oid).first(where: { $0.oldPath == finding.path })?.path ?? finding.path
                }
            } else {
                pathBeforeMerge = finding.path
                mergePath = try await rawDiff(step.from, step.oid).first(where: { $0.oldPath == finding.path })?.path ?? finding.path
            }

            let fromDiff = try await rawDiff(step.from, step.oid)
            var renamedOther: RawFile?
            for other in step.others where !route.members.contains(other) {
                if let raw = try await rawDiff(other, step.oid).first(where: { $0.path == mergePath && $0.oldPath != nil }) {
                    renamedOther = raw
                    break
                }
            }
            guard let renamedOther else { continue }

            let ownFile = fromDiff.first(where: { $0.path == mergePath && !$0.isDeleted })
            guard let ownFile, let fromLines = try await blobLines(ownFile.oldOID),
                  let otherLines = try await blobLines(renamedOther.oldOID) else { continue }
            var known = Set(fromLines.map(Self.canonical))
            known.formUnion(otherLines.map(Self.canonical))
            for other in step.others where !route.members.contains(other) {
                if let mb = try await gitLine(["merge-base", step.from, other]) {
                    let basePath = try await rawDiff(mb, step.from).first(where: { $0.path == pathBeforeMerge && !$0.isDeleted })?.oldPath ?? pathBeforeMerge
                    if let baseState = try await fileState(at: basePath, in: mb), let baseLines = try await blobLines(baseState.oid) {
                        known.formUnion(baseLines.map(Self.canonical))
                    }
                }
            }
            let empty = try await emptyTree()
            let diffData = try await gitData([
                "-c", "core.quotePath=false", "-c", "core.attributesFile=/dev/null",
                "diff", "-U0", "--no-ext-diff", "--no-textconv", "--no-color",
                "--full-index", "--src-prefix=a/", "--dst-prefix=b/", ownFile.oldOID, ownFile.newOID,
            ], extraEnvironment: ["GIT_ATTR_SOURCE": empty])
            let parsed = DiffParser.parseUnifiedDiff(diffData, layer: .working, worktreeID: "", approvals: [])
            let wanted = Set(finding.lines.filter(\.isMissing).map { Self.canonical($0.text) })
            let hunks = parsed.flatMap(\.hunks).filter { hunk in
                hunk.lines.contains { $0.kind == .deletion && wanted.contains(Self.canonical($0.text)) }
            }
            guard !hunks.isEmpty else { continue }
            let addedKeys = hunks.flatMap(\.lines).filter { $0.kind == .addition }.map { Self.canonical($0.text) }.filter(Self.isSignificant)
            guard addedKeys.allSatisfy(known.contains) else { continue }

            if finding.status == .changedLater, finding.kind != .deletedLines {
                let counted = max(finding.count, finding.lines.count { $0.isMissing && $0.kind == .added })
                arrival.changed = max(0, arrival.changed - counted)
            }
            finding.status = .missing
            finding.reason = "Merge \(finding.laterCommit?.short ?? "") dropped these lines."
            arrival.findings[index] = finding
            changed = true
        }
        return changed
    }

    // MARK: - Pass 2b: Deleted imports kept untouched from an ignorant parent

    private func recheckRestoredImports(
        _ arrival: inout Arrival, tip: String, routeStart: String, isHeld: Bool,
        changes: [RawFile], route: Route, ignorantMergeByOID: [String: Step]
    ) async throws -> (changed: Bool, addedUnclear: Bool) {
        let changeByPath = Dictionary(changes.map { ($0.path, $0) }, uniquingKeysWith: { first, _ in first })
        let empty = try await emptyTree()
        var changed = false
        var addedUnclear = false

        for index in arrival.findings.indices {
            try checkBudget()
            var finding = arrival.findings[index]
            guard finding.status == .changedLater,
                  finding.reason.contains("added these lines again."),
                  let mergeOID = finding.laterCommit?.oid, let step = ignorantMergeByOID[mergeOID],
                  let change = changeByPath[finding.path], !change.isDeleted, !change.isSubmodule else { continue }

            let missingRemovedIndices = finding.lines.indices.filter {
                finding.lines[$0].isMissing && finding.lines[$0].kind == .removed
            }
            let importIndices = missingRemovedIndices.filter { Self.isImport(finding.lines[$0].text) }
            guard !importIndices.isEmpty else { continue }

            let startState: FileState
            if isHeld {
                guard let held = try await heldFileState(for: change, tip: tip, held: routeStart) else { continue }
                startState = held
            } else {
                startState = FileState(path: change.path, mode: change.newMode, oid: change.newOID)
            }

            let stateBefore: FileState?
            let mergeState: FileState?
            if let mergeIndex = route.steps.firstIndex(where: { $0.oid == mergeOID }),
               let states = try await traceStates(path: startState.path, oid: startState.oid, mode: startState.mode, along: route.steps) {
                stateBefore = mergeIndex > 0 ? states[mergeIndex - 1] : startState
                mergeState = states[mergeIndex]
            } else if let toMerge = try await self.route(from: routeStart, to: mergeOID),
                      let states = try await traceStates(path: startState.path, oid: startState.oid, mode: startState.mode, along: toMerge.steps),
                      !states.isEmpty {
                stateBefore = states.count > 1 ? states[states.count - 2] : startState
                mergeState = states.last.flatMap { $0 }
            } else {
                stateBefore = nil
                mergeState = nil
            }
            guard let stateBefore, let mergeState, let mergeLines = try await blobLines(mergeState.oid) else { continue }

            let fromToMergeHunks = try await blobDiffHunks(from: stateBefore.oid, to: mergeState.oid, empty: empty)
            var otherHunksList: [[DiffHunk]] = []
            for other in step.others where !route.members.contains(other) {
                let otherRaw = try await rawDiff(other, step.oid).first { $0.path == mergeState.path && !$0.isDeleted }
                let otherPath = otherRaw?.oldPath ?? mergeState.path
                guard let otherState = try await fileState(at: otherPath, in: other) else { continue }
                otherHunksList.append(try await blobDiffHunks(from: otherState.oid, to: mergeState.oid, empty: empty))
            }
            guard !otherHunksList.isEmpty else { continue }

            var restoredFromOtherIndices: Set<Int> = []
            for lineIdx in importIndices {
                let key = Self.canonical(finding.lines[lineIdx].text)
                let restoredFromOther = mergeLines.enumerated().contains { offset, text in
                    guard Self.canonical(text) == key else { return false }
                    let lineNum = offset + 1
                    guard !Self.mapsBackUntouched(lineNum, in: fromToMergeHunks) else { return false }
                    return otherHunksList.contains { Self.mapsBackUntouched(lineNum, in: $0) }
                }
                if restoredFromOther { restoredFromOtherIndices.insert(lineIdx) }
            }
            guard !restoredFromOtherIndices.isEmpty else { continue }

            let isLockfile = DiffParser.isLockfile(path: finding.path)
            let newStatus: LandedStatus = isLockfile ? .unclear : .missing
            let short = finding.laterCommit?.short ?? String(mergeOID.prefix(8))
            let newReason = isLockfile
                ? "Merge \(short) brought back lines that this change had removed. This is a lock file that tools rewrite, so it may still be right."
                : "Merge \(short) brought back lines that this change had removed."

            if restoredFromOtherIndices.count == missingRemovedIndices.count {
                finding.status = newStatus
                finding.reason = newReason
                arrival.findings[index] = finding
            } else {
                let updatedLines = finding.lines.enumerated().map { idx, line in
                    if line.isMissing, line.kind == .removed, !restoredFromOtherIndices.contains(idx) {
                        return LandedLine(kind: line.kind, text: line.text, isMissing: false)
                    }
                    return line
                }
                arrival.findings[index] = LandedFinding(
                    id: finding.id, status: newStatus, sourceID: finding.sourceID, sourceName: finding.sourceName,
                    agent: finding.agent, worktreePath: finding.worktreePath, path: finding.path, kind: finding.kind,
                    header: finding.header, lines: updatedLines, omittedLines: finding.omittedLines, reason: newReason,
                    lastSeen: finding.lastSeen, lastSeenCommit: finding.lastSeenCommit, laterCommit: finding.laterCommit,
                    alsoIn: finding.alsoIn, count: restoredFromOtherIndices.count, isTakenBack: finding.isTakenBack
                )
            }
            changed = true
            if isLockfile { addedUnclear = true }
        }
        return (changed, addedUnclear)
    }

    // MARK: - Pass 3: Modes and exact old blocks left out by a merge

    private func addLeftOutLosses(
        _ arrival: inout Arrival, sourceName: String, root: String, base: String, tip: String,
        routeStart: String, isHeld: Bool, changes: [RawFile], route: Route,
        ignorantOIDs: Set<String>, endTip: String?, later: Set<String>,
        fullLinesByID: inout [String: FindingLines],
        skippedRemovedCredits: inout [String: [MoveKey: Int]],
        nextLeftOutID: inout Int
    ) async throws -> (changed: Bool, addedUnclear: Bool) {
        var added = false
        var addedUnclear = false
        let empty = try await emptyTree()

        // 3a: Mode changes dropped by an ignorant merge (including after renames and squashes).
        for change in changes where !change.isAdded && !change.isDeleted && !change.isSubmodule
            && change.oldMode != change.newMode && change.oldMode.prefix(3) == change.newMode.prefix(3) {
            try checkBudget()
            if arrival.findings.contains(where: { $0.isGone && $0.path == change.path && $0.kind == .mode }) { continue }
            if let endTip,
               try await modeUndoneByOwnBranch(
                   path: change.path, oid: change.newOID, newMode: change.newMode,
                   from: tip, to: endTip, later: later
               ) { continue }

            let startState: FileState
            if isHeld {
                guard let held = try await heldFileState(for: change, tip: tip, held: routeStart), held.mode == change.newMode else { continue }
                startState = held
            } else {
                startState = FileState(path: change.path, mode: change.newMode, oid: change.newOID)
            }
            guard let drop = try await findModeDrop(
                startState: startState, oldMode: change.oldMode, newMode: change.newMode,
                from: routeStart, route: route, ignorantOIDs: ignorantOIDs
            ) else { continue }
            let pathAtMerge = drop.state?.path ?? startState.path
            var otherHadOldMode = false
            for other in drop.step.others where !drop.members.contains(other) {
                let otherRaw = try await rawDiff(other, drop.step.oid).first { $0.path == pathAtMerge && !$0.isDeleted }
                let otherPath = otherRaw?.oldPath ?? pathAtMerge
                if let otherState = try await fileState(at: otherPath, in: other), otherState.mode == change.oldMode {
                    otherHadOldMode = true
                    break
                }
            }
            guard otherHadOldMode else { continue }
            let commit = try await commitSummary(drop.step.oid)
            arrival.findings.append(LandedFinding(
                id: "mode:\(arrival.findings.count):\(change.path)", status: .missing,
                sourceID: "work", sourceName: sourceName, agent: nil, worktreePath: root,
                path: change.path, kind: .mode,
                header: "permissions \(change.oldMode.suffix(3)) to \(change.newMode.suffix(3))",
                lines: [], omittedLines: 0, reason: "Merge \(commit?.short ?? "") put the old permissions back.",
                lastSeen: sourceName, lastSeenCommit: nil, laterCommit: commit, count: 0
            ))
            added = true
        }

        // 3b: Exact hunks (with context and BOF/EOF anchors) left out to the letter by an ignorant merge.
        let textChanges = changes.filter {
            !$0.isAdded && !$0.isDeleted && !$0.isSubmodule
                && $0.oldMode.hasPrefix("100") && $0.newMode.hasPrefix("100") && $0.oldOID != $0.newOID
        }
        guard !textChanges.isEmpty else { return (added, addedUnclear) }

        let patchPaths = Array(Set(textChanges.flatMap { [$0.path] + ($0.oldPath.map { [$0] } ?? []) })).sorted()
        var patches: [String: DiffFile] = [:]
        for start in stride(from: 0, to: patchPaths.count, by: Self.pathBatch) {
            try checkBudget()
            let batch = Array(patchPaths[start..<min(start + Self.pathBatch, patchPaths.count)])
            let patchData = try await gitData(
                ["-c", "core.quotePath=false", "-c", "diff.renameLimit=1000", "-c", "core.attributesFile=/dev/null",
                 "diff-tree", "-r", "-p", "--no-ext-diff", "--no-textconv", "--no-color", "--full-index",
                 "--src-prefix=a/", "--dst-prefix=b/", "--inter-hunk-context=0", "-U0", "-M", base, tip, "--"] + batch,
                extraEnvironment: ["GIT_ATTR_SOURCE": empty]
            )
            for file in DiffParser.parseUnifiedDiff(patchData, layer: .working, worktreeID: "", approvals: []) where patches[file.path] == nil {
                patches[file.path] = file
            }
        }

        for change in textChanges {
            try checkBudget()
            let isLockfile = DiffParser.isLockfile(path: change.path)
            if isLockfile, arrival.findings.contains(where: { $0.path == change.path && $0.status == .unclear }) { continue }
            guard let patch = patches[change.path], !patch.isBinary, !patch.hunks.isEmpty else { continue }
            guard let rawBase = try await blobLines(change.oldOID), let rawTip = try await blobLines(change.newOID) else { continue }

            let startState: FileState
            let startAnchored: [String]
            if isHeld {
                guard let held = try await heldFileState(for: change, tip: tip, held: routeStart),
                      let rawHeld = try await blobLines(held.oid) else { continue }
                startState = held
                startAnchored = Self.anchored(rawHeld)
            } else {
                startState = FileState(path: change.path, mode: change.newMode, oid: change.newOID)
                startAnchored = Self.anchored(rawTip)
            }

            guard let states = try await traceStates(path: startState.path, oid: startState.oid, mode: startState.mode, along: route.steps),
                  let finalState = states.last ?? nil, let rawTarget = try await blobLines(finalState.oid) else { continue }

            let baseAnchored = Self.anchored(rawBase)
            let tipAnchored = Self.anchored(rawTip)
            let targetAnchored = Self.anchored(rawTarget)

            // Run addition hunks before pure-deletion hunks so a moved line's addition registers before its origin deletion.
            let orderedHunks = patch.hunks.filter { $0.lines.contains { $0.kind == .addition } }
                + patch.hunks.filter { !$0.lines.contains { $0.kind == .addition } }
            for hunk in orderedHunks {
                try checkBudget()
                let addedDiffLines = hunk.lines.filter { $0.kind == .addition }
                let removedDiffLines = hunk.lines.filter { $0.kind == .deletion }
                guard !addedDiffLines.isEmpty || !removedDiffLines.isEmpty else { continue }
                // After a squash + take-in, silent-only hunks (blank lines / lone brackets) are intentionally ignored.
                let isSilent = !addedDiffLines.contains(where: { Self.isSignificant(Self.canonical($0.text)) })
                    && !removedDiffLines.contains(where: { Self.isSignificant(Self.canonical($0.text)) })
                if isHeld, isSilent { continue }

                guard let (oldBlock, newBlock, oldInBase, _, newInTip) = Self.anchoredBlocks(
                    of: hunk, baseAnchored: baseAnchored, tipAnchored: tipAnchored
                ) else { continue }
                if isHeld {
                    guard Self.countSubarray(newBlock, in: startAnchored) >= newInTip,
                          Self.countSubarray(oldBlock, in: startAnchored) < oldInBase else { continue }
                }
                guard Self.countSubarray(oldBlock, in: targetAnchored) >= oldInBase,
                      Self.countSubarray(newBlock, in: targetAnchored) < newInTip else { continue }

                if let endTip,
                   try await hunkUndoneByOwnBranch(
                       path: change.path, oid: change.newOID, mode: change.newMode,
                       oldBlock: oldBlock, newBlock: newBlock, oldInBase: oldInBase, newInTip: newInTip,
                       tipAnchored: tipAnchored, from: tip, to: endTip, later: later
                   ) {
                    continue
                }

                guard let drop = try await findHunkDrop(
                    startState: startState, startAnchored: startAnchored,
                    oldBlock: oldBlock, newBlock: newBlock, oldInBase: oldInBase, newInTip: newInTip,
                    from: routeStart, route: route, precomputedStates: states, ignorantOIDs: ignorantOIDs
                ) else { continue }

                // Confirm an ignorant parent of drop.step held oldBlock, and collect other parents' lines.
                let pathAtMerge = drop.state?.path ?? startState.path
                var otherHadOld = false
                var otherParentLines: [[String]] = []
                for other in drop.step.others where !drop.members.contains(other) {
                    let otherRaw = try await rawDiff(other, drop.step.oid).first { $0.path == pathAtMerge && !$0.isDeleted }
                    let otherPath = otherRaw?.oldPath ?? pathAtMerge
                    if let otherState = try await fileState(at: otherPath, in: other),
                       let otherRawLines = try await blobLines(otherState.oid) {
                        otherParentLines.append(otherRawLines)
                        if Self.countSubarray(oldBlock, in: Self.anchored(otherRawLines)) >= oldInBase {
                            otherHadOld = true
                        }
                    }
                }
                guard otherHadOld else { continue }

                // If every newly added significant line of this hunk (whether short or distinctive) survived verbatim
                // in the merge commit beyond what ignorant parents already had, the merge reordered them rather than
                // leaving the hunk out.
                let newlyAddedSignificant = addedDiffLines.compactMap { line -> (letters: [UInt8], inBase: Int, inTip: Int)? in
                    let key = Self.canonical(line.text)
                    guard Self.isSignificant(key) else { return nil }
                    let letters = Self.letters(line.text)
                    let inBase = Self.countLetters(letters, in: rawBase)
                    let inTip = Self.countLetters(letters, in: rawTip)
                    return inTip > inBase ? (letters, inBase, inTip) : nil
                }
                if !newlyAddedSignificant.isEmpty,
                   let mergeState = drop.state, let mergeRawLines = try await blobLines(mergeState.oid) {
                    let allMovedIntact = newlyAddedSignificant.allSatisfy { item in
                        let maxInOther = otherParentLines.map { Self.countLetters(item.letters, in: $0) }.max() ?? item.inBase
                        let needed = max(item.inTip, maxInOther + (item.inTip - item.inBase))
                        return Self.countLetters(item.letters, in: mergeRawLines) >= needed
                    }
                    if allMovedIntact { continue }
                }

                // Match against existing gone findings for this file so moved lines, partial overlaps, and truncated findings are not counted twice.
                let allInFile = arrival.findings.filter {
                    $0.isGone && $0.path == change.path && [.text, .deletedLines, .newFile].contains($0.kind)
                }
                let isPureDeletion = addedDiffLines.isEmpty
                guard let uncovered = Self.uncoveredLines(
                    hunk: hunk, isPureDeletion: isPureDeletion,
                    existing: allInFile, fullLinesByID: fullLinesByID, commitOID: drop.step.oid,
                    rawBase: rawBase, rawTip: rawTip,
                    skippedRemoved: &skippedRemovedCredits[change.path, default: [:]]
                ) else { continue }

                // Remove any weaker (.changedLater / .unclear) finding at the same commit for these exact lines,
                // adjusting arrival.changed when a non-deletion .changedLater finding is replaced.
                let targetTexts = Set(uncovered.missingIndices.map { hunk.lines[$0].text })
                if !isLockfile {
                    arrival.findings.removeAll { existing in
                        guard !existing.isGone, existing.path == change.path, existing.laterCommit?.oid == drop.step.oid else { return false }
                        let missingTexts = Set(existing.lines.filter(\.isMissing).map(\.text))
                        guard !missingTexts.isEmpty && missingTexts.isSubset(of: targetTexts) else { return false }
                        if existing.status == .changedLater, existing.kind != .deletedLines {
                            let counted = max(existing.count, existing.lines.count { $0.isMissing && $0.kind == .added })
                            arrival.changed = max(0, arrival.changed - counted)
                        }
                        return true
                    }
                }

                let fullLandedLines: [LandedLine] = hunk.lines.enumerated().compactMap { offset, line in
                    switch line.kind {
                    case .noNewline: return nil
                    case .context: return LandedLine(kind: .context, text: line.text, isMissing: false)
                    case .addition: return LandedLine(kind: .added, text: line.text, isMissing: !isPureDeletion && uncovered.missingIndices.contains(offset))
                    case .deletion: return LandedLine(kind: .removed, text: line.text, isMissing: isPureDeletion && uncovered.missingIndices.contains(offset))
                    }
                }
                var landedLines = fullLandedLines
                var omitted = 0
                if landedLines.count > Self.shownLines {
                    let first = max(0, (landedLines.firstIndex(where: \.isMissing) ?? 0) - 3)
                    omitted = landedLines.count - min(Self.shownLines, landedLines.count - first)
                    landedLines = Array(landedLines[first..<min(first + Self.shownLines, landedLines.count)])
                }
                let missingCount = uncovered.count
                let commit = try await commitSummary(drop.step.oid)
                let status: LandedStatus = isLockfile ? .unclear : .missing
                let reason = isLockfile
                    ? "Merge \(commit?.short ?? "") left this change out. This is a lock file that tools rewrite, so it may still be right."
                    : "Merge \(commit?.short ?? "") left this change out."
                let newID = "leftout:\(nextLeftOutID):\(change.path)"
                nextLeftOutID += 1
                fullLinesByID[newID] = Self.summarizeFindingLines(fullLandedLines, header: hunk.header, isComplete: true)
                arrival.findings.append(LandedFinding(
                    id: newID, status: status,
                    sourceID: "work", sourceName: sourceName, agent: nil, worktreePath: root,
                    path: change.path, kind: isPureDeletion ? .deletedLines : .text, header: hunk.header,
                    lines: landedLines, omittedLines: omitted,
                    reason: reason,
                    lastSeen: sourceName, lastSeenCommit: nil, laterCommit: commit, count: missingCount
                ))
                added = true
                if status == .unclear { addedUnclear = true }
            }
        }
        return (added, addedUnclear)
    }

    private func findModeDrop(
        startState: FileState, oldMode: String, newMode: String,
        from routeStart: String, route: Route, ignorantOIDs: Set<String>, depth: Int = 0
    ) async throws -> (step: Step, state: FileState?, members: Set<String>)? {
        guard depth < 20,
              let states = try await traceStates(path: startState.path, oid: startState.oid, mode: startState.mode, along: route.steps),
              let finalState = states.last ?? nil, finalState.mode == oldMode else { return nil }

        // Track the latest transition from newMode so a later repair followed by an intentional change is not flagged.
        var previousMode = newMode
        var found: (step: Step, state: FileState?, members: Set<String>)?
        for (stepIndex, step) in route.steps.enumerated() {
            let modeNow = states[stepIndex]?.mode ?? previousMode
            if previousMode == newMode, modeNow != newMode {
                if modeNow == oldMode, ignorantOIDs.contains(step.oid) {
                    found = (step, states[stepIndex], route.members)
                } else if modeNow == oldMode, !step.others.isEmpty {
                    let pathNow = states[stepIndex]?.path ?? startState.path
                    var nested: (step: Step, state: FileState?, members: Set<String>)?
                    for other in step.others where route.members.contains(other) {
                        let otherRaw = try await rawDiff(other, step.oid).first { $0.path == pathNow && !$0.isDeleted }
                        let otherPath = otherRaw?.oldPath ?? pathNow
                        if let otherState = try await fileState(at: otherPath, in: other), otherState.mode == oldMode,
                           let subRoute = try await self.route(from: routeStart, to: other),
                           let subDrop = try await findModeDrop(
                               startState: startState, oldMode: oldMode, newMode: newMode,
                               from: routeStart, route: subRoute, ignorantOIDs: ignorantOIDs, depth: depth + 1
                           ) {
                            nested = subDrop
                            break
                        }
                    }
                    found = nested
                } else {
                    found = nil
                }
            } else if modeNow == newMode {
                found = nil
            }
            previousMode = modeNow
        }
        return found
    }

    private func findHunkDrop(
        startState: FileState, startAnchored: [String],
        oldBlock: [String], newBlock: [String], oldInBase: Int, newInTip: Int,
        from routeStart: String, route: Route, precomputedStates: [FileState?]? = nil,
        ignorantOIDs: Set<String>, depth: Int = 0
    ) async throws -> (step: Step, state: FileState?, members: Set<String>)? {
        guard depth < 20 else { return nil }
        let states: [FileState?]
        if let precomputedStates {
            states = precomputedStates
        } else if let traced = try await traceStates(path: startState.path, oid: startState.oid, mode: startState.mode, along: route.steps) {
            states = traced
        } else {
            return nil
        }

        // Walk the full route without breaking on the first drop so a later repair followed by an
        // intentional ordinary edit clears the earlier drop.
        var prevLines = startAnchored
        var found: (step: Step, state: FileState?, members: Set<String>)?
        for (stepIndex, step) in route.steps.enumerated() {
            try checkBudget()
            guard let state = states[stepIndex], let raw = try await blobLines(state.oid) else {
                found = nil
                break
            }
            let current = Self.anchored(raw)
            let hadNew = Self.countSubarray(newBlock, in: prevLines) >= newInTip
            let hasNew = Self.countSubarray(newBlock, in: current) >= newInTip
            let hasOld = Self.countSubarray(oldBlock, in: current) >= oldInBase
            if hadNew, !hasNew {
                if hasOld, ignorantOIDs.contains(step.oid) {
                    found = (step, state, route.members)
                } else if hasOld, !step.others.isEmpty {
                    let pathNow = state.path
                    var nested: (step: Step, state: FileState?, members: Set<String>)?
                    for other in step.others where route.members.contains(other) {
                        let otherRaw = try await rawDiff(other, step.oid).first { $0.path == pathNow && !$0.isDeleted }
                        let otherPath = otherRaw?.oldPath ?? pathNow
                        if let otherState = try await fileState(at: otherPath, in: other),
                           let otherRawLines = try await blobLines(otherState.oid),
                           Self.countSubarray(newBlock, in: Self.anchored(otherRawLines)) < newInTip,
                           let subRoute = try await self.route(from: routeStart, to: other),
                           let subDrop = try await findHunkDrop(
                               startState: startState, startAnchored: startAnchored,
                               oldBlock: oldBlock, newBlock: newBlock, oldInBase: oldInBase, newInTip: newInTip,
                               from: routeStart, route: subRoute, ignorantOIDs: ignorantOIDs, depth: depth + 1
                           ) {
                            nested = subDrop
                            break
                        }
                    }
                    found = nested
                } else {
                    found = nil
                }
            } else if hasNew {
                found = nil
            }
            prevLines = current
        }
        return found
    }

    private func heldFileState(for change: RawFile, tip: String, held: String) async throws -> FileState? {
        if let direct = try await fileState(at: change.path, in: held) { return direct }
        let diff = try await rawDiff(tip, held)
        if let renamed = diff.first(where: { $0.oldPath == change.path && !$0.isDeleted }) {
            return FileState(path: renamed.path, mode: renamed.newMode, oid: renamed.newOID)
        }
        return nil
    }

    private func modeUndoneByOwnBranch(
        path: String, oid: String, newMode: String,
        from startOID: String, to endOID: String, later: Set<String>, depth: Int = 0
    ) async throws -> Bool {
        guard depth < 20, let subRoute = try await route(from: startOID, to: endOID) else { return false }
        guard let endStates = try await traceStates(path: path, oid: oid, mode: newMode, along: subRoute.steps),
              let finalEnd = endStates.last ?? nil, finalEnd.mode != newMode else { return false }
        var prevMode = newMode
        var undoneByOwn = false
        for (idx, step) in subRoute.steps.enumerated() {
            let nowMode = endStates[idx]?.mode ?? prevMode
            if prevMode == newMode, nowMode != newMode {
                if !later.contains(step.oid) {
                    undoneByOwn = false
                } else if step.others.isEmpty {
                    undoneByOwn = true
                } else {
                    let pathNow = endStates[idx]?.path ?? path
                    var carriedFromOutsideLater = false
                    var carriedFromOwnLater = false
                    for other in step.others {
                        let otherRaw = try await rawDiff(other, step.oid).first { $0.path == pathNow && !$0.isDeleted }
                        let otherPath = otherRaw?.oldPath ?? pathNow
                        guard let otherState = try await fileState(at: otherPath, in: other), otherState.mode == nowMode else { continue }
                        if subRoute.members.contains(other) {
                            if try await modeUndoneByOwnBranch(
                                path: path, oid: oid, newMode: newMode,
                                from: startOID, to: other, later: later, depth: depth + 1
                            ) {
                                carriedFromOwnLater = true
                            } else {
                                carriedFromOutsideLater = true
                            }
                        } else {
                            carriedFromOutsideLater = true
                        }
                    }
                    undoneByOwn = carriedFromOwnLater || !carriedFromOutsideLater
                }
            } else if nowMode == newMode {
                undoneByOwn = false
            }
            prevMode = nowMode
        }
        return undoneByOwn
    }

    private func hunkUndoneByOwnBranch(
        path: String, oid: String, mode: String,
        oldBlock: [String], newBlock: [String], oldInBase: Int, newInTip: Int,
        tipAnchored: [String], from startOID: String, to endOID: String, later: Set<String>, depth: Int = 0
    ) async throws -> Bool {
        guard depth < 20, let subRoute = try await route(from: startOID, to: endOID) else { return false }
        guard let endStates = try await traceStates(path: path, oid: oid, mode: mode, along: subRoute.steps),
              let finalEnd = endStates.last ?? nil, let rawEnd = try await blobLines(finalEnd.oid) else { return false }
        let endAnchored = Self.anchored(rawEnd)
        guard Self.countSubarray(newBlock, in: endAnchored) < newInTip else { return false }
        var prevLines = tipAnchored
        var undoneByOwn = false
        for (idx, step) in subRoute.steps.enumerated() {
            guard let state = endStates[idx], let raw = try await blobLines(state.oid) else { return false }
            let current = Self.anchored(raw)
            let hadNew = Self.countSubarray(newBlock, in: prevLines) >= newInTip
            let hasNew = Self.countSubarray(newBlock, in: current) >= newInTip
            if hadNew, !hasNew {
                if !later.contains(step.oid) {
                    undoneByOwn = false
                } else if step.others.isEmpty {
                    undoneByOwn = true
                } else {
                    let pathNow = state.path
                    var carriedFromOutsideLater = false
                    var carriedFromOwnLater = false
                    for other in step.others {
                        let otherRaw = try await rawDiff(other, step.oid).first { $0.path == pathNow && !$0.isDeleted }
                        let otherPath = otherRaw?.oldPath ?? pathNow
                        guard let otherState = try await fileState(at: otherPath, in: other),
                              let otherRawLines = try await blobLines(otherState.oid) else { continue }
                        let otherAnchored = Self.anchored(otherRawLines)
                        guard Self.countSubarray(newBlock, in: otherAnchored) < newInTip else { continue }
                        if subRoute.members.contains(other) {
                            if try await hunkUndoneByOwnBranch(
                                path: path, oid: oid, mode: mode,
                                oldBlock: oldBlock, newBlock: newBlock, oldInBase: oldInBase, newInTip: newInTip,
                                tipAnchored: tipAnchored, from: startOID, to: other, later: later, depth: depth + 1
                            ) {
                                carriedFromOwnLater = true
                            } else {
                                carriedFromOutsideLater = true
                            }
                        } else if Self.countSubarray(oldBlock, in: otherAnchored) >= oldInBase {
                            carriedFromOutsideLater = true
                        }
                    }
                    undoneByOwn = carriedFromOwnLater || !carriedFromOutsideLater
                }
            } else if hasNew {
                undoneByOwn = false
            }
            prevLines = current
        }
        return undoneByOwn
    }

    private func blobDiffHunks(from oldOID: String, to newOID: String, empty: String) async throws -> [DiffHunk] {
        guard oldOID != newOID else { return [] }
        let diffData = try await gitData([
            "-c", "core.quotePath=false", "-c", "core.attributesFile=/dev/null",
            "diff", "-U0", "--no-ext-diff", "--no-textconv", "--no-color",
            "--full-index", "--src-prefix=a/", "--dst-prefix=b/", oldOID, newOID,
        ], extraEnvironment: ["GIT_ATTR_SOURCE": empty])
        return DiffParser.parseUnifiedDiff(diffData, layer: .working, worktreeID: "", approvals: []).flatMap(\.hunks)
    }

    private static func mapsBackUntouched(_ lineNumber: Int, in hunks: [DiffHunk]) -> Bool {
        for hunk in hunks {
            let newStart = hunk.newCount == 0 ? hunk.newStart + 1 : hunk.newStart
            if lineNumber < newStart { return true }
            if lineNumber < newStart + hunk.newCount { return false }
        }
        return true
    }

    private static func isImport(_ line: String) -> Bool {
        line.trimmingCharacters(in: .whitespaces).firstMatch(
            of: /^(@\w+ +)?(import|#include|#import|using|use|require|from \S+ import)\b/
        ) != nil
    }

    private static func hunkRanges(of header: String) -> (old: Range<Int>, new: Range<Int>)? {
        guard let match = header.firstMatch(of: /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/),
              let oStart = Int(match.1), let nStart = Int(match.3) else { return nil }
        let oCount = match.2.flatMap { Int($0) } ?? 1
        let nCount = match.4.flatMap { Int($0) } ?? 1
        return (oStart..<(oStart + max(1, oCount)), nStart..<(nStart + max(1, nCount)))
    }

    private static func changedRanges(of finding: LandedFinding) -> (old: Range<Int>?, new: Range<Int>?)? {
        guard let headerRanges = hunkRanges(of: finding.header) else { return nil }
        guard finding.omittedLines == 0, !finding.lines.isEmpty else {
            return (headerRanges.old, headerRanges.new)
        }
        var oLine = headerRanges.old.lowerBound
        var nLine = headerRanges.new.lowerBound
        var oldLo: Int?, oldHi: Int?, newLo: Int?, newHi: Int?
        for line in finding.lines {
            switch line.kind {
            case .context:
                oLine += 1
                nLine += 1
            case .removed:
                oldLo = oldLo ?? oLine
                oldHi = oLine + 1
                oLine += 1
            case .added:
                newLo = newLo ?? nLine
                newHi = nLine + 1
                nLine += 1
            }
        }
        return (oldLo.map { $0..<(oldHi!) }, newLo.map { $0..<(newHi!) })
    }

    private static func overlaps(_ finding: LandedFinding, _ hunk: DiffHunk) -> Bool {
        guard let existing = changedRanges(of: finding) else { return true }
        let oldNums = hunk.lines.compactMap { $0.kind == .deletion ? $0.oldLineNumber : nil }
        let newNums = hunk.lines.compactMap { $0.kind == .addition ? $0.newLineNumber : nil }
        let oldRange: Range<Int>? = if let lo = oldNums.min(), let hi = oldNums.max() {
            lo..<(hi + 1)
        } else {
            hunk.oldCount > 0 ? hunk.oldStart..<(hunk.oldStart + hunk.oldCount) : nil
        }
        let newRange: Range<Int>? = if let lo = newNums.min(), let hi = newNums.max() {
            lo..<(hi + 1)
        } else {
            hunk.newCount > 0 ? hunk.newStart..<(hunk.newStart + hunk.newCount) : nil
        }
        let oldOverlaps = existing.old.flatMap { e in oldRange.map { e.overlaps($0) } } ?? false
        let newOverlaps = existing.new.flatMap { e in newRange.map { e.overlaps($0) } } ?? false
        return oldOverlaps || newOverlaps
    }

    private enum MoveKey: Hashable {
        case significant([UInt8])
        case silent(String)
    }

    private struct FindingLines: Sendable {
        var added: [MoveKey: Int] = [:]
        var unmatchedAdded: [MoveKey: Int] = [:]
        var removed: [MoveKey: Int] = [:]
        var addedByLine: [Int: MoveKey]?
        var removedByLine: [Int: MoveKey]?
        var isComplete: Bool
    }

    /// Cross-group move matching preserves punctuation so an edit like `(1)` to `(1,)` never matches a separate `(1)`.
    private static func moveKey(_ text: String) -> MoveKey {
        isSignificant(canonical(text)) ? .significant(letters(text)) : .silent(text)
    }

    /// Same-group pairing folds formatting and punctuation so an in-place edit never grants move credit.
    private static func groupPairKey(_ text: String) -> MoveKey {
        let key = canonical(text)
        return isSignificant(key) ? .significant(key) : .silent(text)
    }

    private static func summarizeFindingLines(_ lines: [LandedLine], header: String, isComplete: Bool) -> FindingLines {
        var summary = FindingLines(isComplete: isComplete)
        var groupRemovedAll: [MoveKey: Int] = [:]
        var groupAddedMissing: [LandedLine] = []
        let ranges = isComplete ? hunkRanges(of: header) : nil
        var oLine = ranges?.old.lowerBound ?? 0
        var nLine = ranges?.new.lowerBound ?? 0
        var addedByLine: [Int: MoveKey]? = ranges == nil ? nil : [:]
        var removedByLine: [Int: MoveKey]? = ranges == nil ? nil : [:]

        func flushGroup() {
            for line in groupAddedMissing {
                let mKey = moveKey(line.text)
                let pKey = groupPairKey(line.text)
                summary.added[mKey, default: 0] += 1
                if let left = groupRemovedAll[pKey], left > 0 {
                    groupRemovedAll[pKey] = left - 1
                } else {
                    summary.unmatchedAdded[mKey, default: 0] += 1
                }
            }
            groupRemovedAll.removeAll(keepingCapacity: true)
            groupAddedMissing.removeAll(keepingCapacity: true)
        }

        for line in lines {
            switch line.kind {
            case .context:
                flushGroup()
                oLine += 1
                nLine += 1
            case .removed:
                groupRemovedAll[groupPairKey(line.text), default: 0] += 1
                if line.isMissing {
                    let key = moveKey(line.text)
                    summary.removed[key, default: 0] += 1
                    removedByLine?[oLine] = key
                }
                oLine += 1
            case .added:
                if line.isMissing {
                    groupAddedMissing.append(line)
                    addedByLine?[nLine] = moveKey(line.text)
                }
                nLine += 1
            }
        }
        flushGroup()
        summary.addedByLine = addedByLine
        summary.removedByLine = removedByLine
        return summary
    }

    /// Reconstructs pre-truncation missing-line summaries for truncated gone findings from their `-U3` diff hunks.
    private func reconstructTruncatedFindings(
        _ arrival: Arrival, stretches: [FolderFacts.Stretch], empty: String
    ) async throws -> [String: FindingLines] {
        let truncated = arrival.findings.filter {
            $0.isGone && $0.omittedLines > 0 && [.text, .deletedLines, .newFile].contains($0.kind)
        }
        guard !truncated.isEmpty else { return [:] }
        var remaining = Dictionary(uniqueKeysWithValues: truncated.map { ($0.id, $0) })
        var result: [String: FindingLines] = [:]

        for stretch in stretches where !remaining.isEmpty {
            try checkBudget()
            let base = stretch.base ?? empty
            guard base != stretch.tip else { continue }
            let paths = Array(Set(remaining.values.map(\.path))).sorted()
            var patches: [String: DiffFile] = [:]
            for start in stride(from: 0, to: paths.count, by: Self.pathBatch) {
                try checkBudget()
                let batch = Array(paths[start..<min(start + Self.pathBatch, paths.count)])
                let patchData = try await gitData(
                    ["-c", "core.quotePath=false", "-c", "diff.renameLimit=1000", "-c", "core.attributesFile=/dev/null",
                     "diff-tree", "-r", "-p", "--no-ext-diff", "--no-textconv", "--no-color", "--full-index",
                     "--src-prefix=a/", "--dst-prefix=b/", "--inter-hunk-context=0", "-U3", "-M", base, stretch.tip, "--"] + batch,
                    extraEnvironment: ["GIT_ATTR_SOURCE": empty]
                )
                for file in DiffParser.parseUnifiedDiff(patchData, layer: .working, worktreeID: "", approvals: []) where patches[file.path] == nil {
                    patches[file.path] = file
                }
            }
            for (id, finding) in Array(remaining) {
                guard let patch = patches[finding.path], !patch.isBinary,
                      let hunk = patch.hunks.first(where: { $0.header == finding.header }),
                      let full = Self.reconstructHunkLines(for: finding, from: hunk) else { continue }
                result[id] = Self.summarizeFindingLines(full, header: finding.header, isComplete: true)
                remaining.removeValue(forKey: id)
            }
        }
        return result
    }

    private static func reconstructHunkLines(for finding: LandedFinding, from hunk: DiffHunk) -> [LandedLine]? {
        let fullDiff = hunk.lines.filter { $0.kind != .noNewline }
        guard fullDiff.count == finding.lines.count + finding.omittedLines,
              let sliceStart = findSlice(finding.lines, in: fullDiff) else { return nil }
        let sliceEnd = sliceStart + finding.lines.count
        let visibleMissing = finding.lines.count(where: \.isMissing)

        // Exact case 1: every missing line of the finding is already visible, so no omitted line is missing.
        if visibleMissing == finding.count {
            return fullDiff.enumerated().map { index, line in
                let kind: LandedLine.Kind = line.kind == .context ? .context : line.kind == .addition ? .added : .removed
                let isMissing = index >= sliceStart && index < sliceEnd ? finding.lines[index - sliceStart].isMissing : false
                return LandedLine(kind: kind, text: line.text, isMissing: isMissing)
            }
        }

        // Exact case 2: every contiguous change group in the hunk matches finding.count, so every group is missing.
        var groups: [Range<Int>] = []
        var groupStart: Int?
        for index in fullDiff.indices {
            if fullDiff[index].kind == .context {
                if let start = groupStart { groups.append(start..<index); groupStart = nil }
            } else if groupStart == nil {
                groupStart = index
            }
        }
        if let start = groupStart { groups.append(start..<fullDiff.count) }

        var missingIndices: Set<Int> = []
        var totalCount = 0
        for group in groups {
            let adds = group.filter { fullDiff[$0].kind == .addition }
            let dels = group.filter { fullDiff[$0].kind == .deletion }
            if !adds.isEmpty {
                totalCount += adds.count
                missingIndices.formUnion(adds)
            } else if !dels.isEmpty {
                totalCount += dels.count
                missingIndices.formUnion(dels)
            }
        }
        guard totalCount == finding.count else { return nil }
        let reconstructed = fullDiff.enumerated().map { index, line in
            let kind: LandedLine.Kind = line.kind == .context ? .context : line.kind == .addition ? .added : .removed
            return LandedLine(kind: kind, text: line.text, isMissing: missingIndices.contains(index))
        }
        guard (sliceStart..<sliceEnd).allSatisfy({ reconstructed[$0].isMissing == finding.lines[$0 - sliceStart].isMissing }) else {
            return nil
        }
        return reconstructed
    }

    private static func findSlice(_ needle: [LandedLine], in haystack: [DiffLine]) -> Int? {
        guard !needle.isEmpty, haystack.count >= needle.count else { return nil }
        for start in 0...(haystack.count - needle.count) {
            let matches = needle.indices.allSatisfy { offset in
                let target = haystack[start + offset]
                let expected: DiffLineKind = switch needle[offset].kind {
                case .context: .context
                case .added: .addition
                case .removed: .deletion
                }
                return target.kind == expected && target.text == needle[offset].text
            }
            if matches { return start }
        }
        return nil
    }

    private static func hunkOldRange(of hunk: DiffHunk) -> Range<Int>? {
        let oldNums = hunk.lines.compactMap { $0.kind == .deletion ? $0.oldLineNumber : nil }
        if let lo = oldNums.min(), let hi = oldNums.max() { return lo..<(hi + 1) }
        return hunk.oldCount > 0 ? hunk.oldStart..<(hunk.oldStart + hunk.oldCount) : nil
    }

    private static func hunkNewRange(of hunk: DiffHunk) -> Range<Int>? {
        let newNums = hunk.lines.compactMap { $0.kind == .addition ? $0.newLineNumber : nil }
        if let lo = newNums.min(), let hi = newNums.max() { return lo..<(hi + 1) }
        return hunk.newCount > 0 ? hunk.newStart..<(hunk.newStart + hunk.newCount) : nil
    }

    private static func oldRangeCovers(_ finding: LandedFinding, _ hunk: DiffHunk) -> Bool {
        guard let existing = hunkRanges(of: finding.header), let targetOld = hunkOldRange(of: hunk) else {
            return overlaps(finding, hunk)
        }
        return existing.old.lowerBound <= targetOld.lowerBound && targetOld.upperBound <= existing.old.upperBound
    }

    private static func newRangeCovers(_ finding: LandedFinding, _ hunk: DiffHunk) -> Bool {
        guard let existing = hunkRanges(of: finding.header), let targetNew = hunkNewRange(of: hunk) else {
            return overlaps(finding, hunk)
        }
        return existing.new.lowerBound <= targetNew.lowerBound && targetNew.upperBound <= existing.new.upperBound
    }

    private static func uncoveredLines(
        hunk: DiffHunk, isPureDeletion: Bool,
        existing: [LandedFinding], fullLinesByID: [String: FindingLines],
        commitOID: String, rawBase: [String], rawTip: [String],
        skippedRemoved: inout [MoveKey: Int]
    ) -> (missingIndices: Set<Int>, count: Int)? {
        let overlapping = existing.filter { overlaps($0, hunk) }
        let targetKind: DiffLineKind = isPureDeletion ? .deletion : .addition
        let targetIndices = hunk.lines.indices.filter { hunk.lines[$0].kind == targetKind }
        guard !targetIndices.isEmpty else { return nil }

        let sigIndices = targetIndices.filter { isSignificant(canonical(hunk.lines[$0].text)) }
        let silentIndices = targetIndices.filter { !isSignificant(canonical(hunk.lines[$0].text)) }
        let checked = sigIndices.isEmpty ? targetIndices : sigIndices

        func summary(for finding: LandedFinding) -> FindingLines {
            fullLinesByID[finding.id] ?? summarizeFindingLines(finding.lines, header: finding.header, isComplete: finding.omittedLines == 0)
        }

        if !isPureDeletion {
            if overlapping.contains(where: {
                $0.omittedLines > 0 && !(fullLinesByID[$0.id]?.isComplete ?? false)
                    && $0.kind != .deletedLines && $0.laterCommit?.oid == commitOID && newRangeCovers($0, hunk)
            }) {
                return nil
            }
            var covered: [MoveKey: Int] = [:]
            let targetNew = hunkNewRange(of: hunk)
            for finding in existing {
                let info = summary(for: finding)
                if let byLine = info.addedByLine, let targetNew {
                    for (lineNum, key) in byLine where targetNew.contains(lineNum) {
                        covered[key, default: 0] += 1
                    }
                } else if overlaps(finding, hunk) {
                    for (key, count) in info.added {
                        covered[key, default: 0] += count
                    }
                }
            }
            var uncovered: Set<Int> = []
            for index in checked {
                let key = moveKey(hunk.lines[index].text)
                if let left = covered[key], left > 0 {
                    covered[key] = left - 1
                } else {
                    uncovered.insert(index)
                }
            }
            guard !uncovered.isEmpty else { return nil }
            if !sigIndices.isEmpty, uncovered.count == sigIndices.count {
                return (Set(targetIndices), targetIndices.count)
            }
            return (uncovered, uncovered.count)
        }

        if overlapping.contains(where: {
            $0.omittedLines > 0 && !(fullLinesByID[$0.id]?.isComplete ?? false)
                && $0.laterCommit?.oid == commitOID && oldRangeCovers($0, hunk)
        }) {
            return nil
        }
        var covered: [MoveKey: Int] = [:]
        let targetOld = hunkOldRange(of: hunk)
        for finding in existing {
            let info = summary(for: finding)
            if let byLine = info.removedByLine, let targetOld {
                for (lineNum, key) in byLine where targetOld.contains(lineNum) {
                    covered[key, default: 0] += 1
                }
            } else if overlaps(finding, hunk) {
                for (key, count) in info.removed {
                    covered[key, default: 0] += count
                }
            }
        }
        // Only unmatched added lines grant move credit so an in-place edit never swallows a separate deletion.
        var addedInFile: [MoveKey: Int] = [:]
        var removedInFile: [MoveKey: Int] = [:]
        for finding in existing {
            let info = summary(for: finding)
            for (key, count) in info.unmatchedAdded {
                addedInFile[key, default: 0] += count
            }
            for (key, count) in info.removed {
                removedInFile[key, default: 0] += count
            }
        }
        var availableMove: [MoveKey: Int] = [:]
        for (key, count) in addedInFile {
            let avail = count - (removedInFile[key] ?? 0) - (skippedRemoved[key] ?? 0)
            if avail > 0 { availableMove[key] = avail }
        }
        var uncovered: Set<Int> = []
        var newlySkipped: [MoveKey: Int] = [:]
        for index in checked {
            let key = moveKey(hunk.lines[index].text)
            if let left = covered[key], left > 0 {
                covered[key] = left - 1
            } else if let avail = availableMove[key], avail > 0 {
                availableMove[key] = avail - 1
                newlySkipped[key, default: 0] += 1
            } else {
                uncovered.insert(index)
            }
        }
        if !sigIndices.isEmpty, uncovered.count == sigIndices.count {
            return (Set(targetIndices), targetIndices.count)
        }
        // When dropping or partially trimming a mixed pure-deletion hunk, claim silent lines' credits too
        // so a separate deleted blank line elsewhere in the file is not swallowed, and keep silent lines
        // that have no move credit when the file genuinely lost copies of that line.
        if !sigIndices.isEmpty {
            var newlyUncovered: [MoveKey: Int] = [:]
            for index in silentIndices {
                let text = hunk.lines[index].text
                let key = moveKey(text)
                if let left = covered[key], left > 0 {
                    covered[key] = left - 1
                } else if let avail = availableMove[key], avail > 0 {
                    availableMove[key] = avail - 1
                    newlySkipped[key, default: 0] += 1
                } else if (addedInFile[key] ?? 0) > 0, (removedInFile[key] ?? 0) > 0 {
                    uncovered.insert(index)
                    newlyUncovered[key, default: 0] += 1
                } else {
                    let netDeleted = max(0, rawBase.count { $0 == text } - rawTip.count { $0 == text })
                    if (removedInFile[key] ?? 0) + (newlyUncovered[key] ?? 0) < netDeleted {
                        uncovered.insert(index)
                        newlyUncovered[key, default: 0] += 1
                    }
                }
            }
        }
        for (key, count) in newlySkipped { skippedRemoved[key, default: 0] += count }
        guard !uncovered.isEmpty else { return nil }
        return (uncovered, uncovered.count)
    }

    private func deduplicateMovedFindings(
        _ arrival: inout Arrival,
        fullLinesByID: [String: FindingLines],
        skippedRemovedCredits: [String: [MoveKey: Int]]
    ) -> Bool {
        var addedCredits: [String: [MoveKey: Int]] = [:]
        for finding in arrival.findings where finding.isGone && [.text, .deletedLines, .newFile].contains(finding.kind) {
            let info = fullLinesByID[finding.id] ?? Self.summarizeFindingLines(finding.lines, header: finding.header, isComplete: finding.omittedLines == 0)
            for (key, count) in info.unmatchedAdded {
                addedCredits[finding.path, default: [:]][key, default: 0] += count
            }
        }
        for (path, skipped) in skippedRemovedCredits {
            guard var credits = addedCredits[path] else { continue }
            for (key, used) in skipped {
                let left = (credits[key] ?? 0) - used
                credits[key] = left > 0 ? left : nil
            }
            addedCredits[path] = credits.isEmpty ? nil : credits
        }
        guard !addedCredits.isEmpty else { return false }

        // Prefer dropping Pass 3b duplicates before findings produced earlier.
        let order = arrival.findings.indices.sorted { first, second in
            let firstIsLeftOut = arrival.findings[first].id.hasPrefix("leftout:")
            let secondIsLeftOut = arrival.findings[second].id.hasPrefix("leftout:")
            if firstIsLeftOut != secondIsLeftOut { return firstIsLeftOut }
            return first < second
        }

        var updated = arrival.findings
        var dropIndices: Set<Int> = []
        var changed = false
        for index in order {
            let finding = updated[index]
            guard finding.isGone, [.text, .deletedLines, .newFile].contains(finding.kind),
                  var credits = addedCredits[finding.path] else { continue }
            let full = fullLinesByID[finding.id]
            var newLines = finding.lines
            var dropped = 0
            if let full, full.isComplete {
                var droppedByKey: [MoveKey: Int] = [:]
                for (key, remCount) in full.removed {
                    guard let available = credits[key], available > 0 else { continue }
                    let take = min(remCount, available)
                    credits[key] = available - take
                    droppedByKey[key] = take
                    dropped += take
                }
                guard dropped > 0 else { continue }
                var clearLeft = droppedByKey
                for lineIndex in newLines.indices {
                    let line = newLines[lineIndex]
                    guard line.isMissing, line.kind == .removed else { continue }
                    let key = Self.moveKey(line.text)
                    guard let left = clearLeft[key], left > 0 else { continue }
                    clearLeft[key] = left - 1
                    newLines[lineIndex] = LandedLine(kind: line.kind, text: line.text, isMissing: false)
                }
                addedCredits[finding.path] = credits
                changed = true
                let remainingAdded = full.added.values.reduce(0, +)
                let remainingRemoved = full.removed.values.reduce(0, +) - dropped
                if remainingAdded == 0, remainingRemoved == 0 {
                    dropIndices.insert(index)
                    continue
                }
                let nextCount = max(remainingAdded, finding.count - dropped)
                updated[index] = LandedFinding(
                    id: finding.id, status: finding.status, sourceID: finding.sourceID, sourceName: finding.sourceName,
                    agent: finding.agent, worktreePath: finding.worktreePath, path: finding.path, kind: finding.kind,
                    header: finding.header, lines: newLines, omittedLines: finding.omittedLines, reason: finding.reason,
                    lastSeen: finding.lastSeen, lastSeenCommit: finding.lastSeenCommit, laterCommit: finding.laterCommit,
                    alsoIn: finding.alsoIn, count: nextCount, isTakenBack: finding.isTakenBack
                )
                continue
            }

            for lineIndex in newLines.indices {
                let line = newLines[lineIndex]
                guard line.isMissing, line.kind == .removed else { continue }
                let key = Self.moveKey(line.text)
                guard let available = credits[key], available > 0 else { continue }
                credits[key] = available - 1
                newLines[lineIndex] = LandedLine(kind: line.kind, text: line.text, isMissing: false)
                dropped += 1
            }
            guard dropped > 0 else { continue }
            addedCredits[finding.path] = credits
            changed = true
            let remainingAdded = newLines.count { $0.isMissing && $0.kind == .added }
            let remainingRemoved = newLines.count { $0.isMissing && $0.kind == .removed }
            if remainingAdded == 0, remainingRemoved == 0, finding.omittedLines == 0 {
                dropIndices.insert(index)
                continue
            }
            let nextCount = finding.omittedLines == 0
                ? max(remainingAdded, finding.count - dropped)
                : max(1, finding.count - dropped)
            updated[index] = LandedFinding(
                id: finding.id, status: finding.status, sourceID: finding.sourceID, sourceName: finding.sourceName,
                agent: finding.agent, worktreePath: finding.worktreePath, path: finding.path, kind: finding.kind,
                header: finding.header, lines: newLines, omittedLines: finding.omittedLines, reason: finding.reason,
                lastSeen: finding.lastSeen, lastSeenCommit: finding.lastSeenCommit, laterCommit: finding.laterCommit,
                alsoIn: finding.alsoIn, count: nextCount, isTakenBack: finding.isTakenBack
            )
        }
        guard changed else { return false }
        if !dropIndices.isEmpty {
            updated = updated.enumerated().filter { !dropIndices.contains($0.offset) }.map(\.element)
        }
        arrival.findings = updated
        return true
    }

    private func recomputeArrival(_ arrival: inout Arrival, addedUnclear: Bool) {
        let gone = arrival.findings.filter(\.isGone)
        var missing = 0
        var perCommit: [String: Int] = [:]
        for finding in gone {
            let count = max(1, finding.count)
            missing += count
            if let commit = finding.laterCommit { perCommit[commit.oid, default: 0] += count }
        }
        arrival.missing = missing
        let worst = perCommit.max { ($0.value, $1.key) < ($1.value, $0.key) }?.key
        arrival.lostIn = gone.first { $0.laterCommit?.oid == worst && worst != nil }?.laterCommit
        if !gone.isEmpty {
            arrival.state = .lost
        } else if addedUnclear {
            arrival.state = .unclear
        } else if arrival.state == .lost {
            arrival.state = arrival.findings.contains { $0.status == .unclear } ? .unclear : .arrived
        }
    }

    // MARK: - Tracing and Git helpers

    private func traceStates(path: String, oid: String, mode: String, along steps: [Step]) async throws -> [FileState?]? {
        var current: FileState? = FileState(path: path, mode: mode, oid: oid)
        var states: [FileState?] = []
        states.reserveCapacity(steps.count)
        for step in steps {
            try checkBudget()
            guard let now = current else {
                states.append(nil)
                continue
            }
            let changes = try await rawDiff(step.from, step.oid)
            if let renamed = changes.first(where: { $0.oldPath == now.path && !$0.isDeleted }) {
                current = FileState(path: renamed.path, mode: renamed.newMode, oid: renamed.newOID)
            } else if let direct = changes.first(where: { $0.path == now.path && !$0.isDeleted && !$0.isAdded }) {
                current = FileState(path: direct.path, mode: direct.newMode, oid: direct.newOID)
            } else if changes.contains(where: { $0.path == now.path && $0.isDeleted }) {
                let loose = try await rawDiff(step.from, step.oid, renameFlag: "-M25%")
                if let renamed = loose.first(where: { $0.oldPath == now.path && !$0.isDeleted }) {
                    current = FileState(path: renamed.path, mode: renamed.newMode, oid: renamed.newOID)
                } else {
                    current = nil
                }
            }
            states.append(current)
        }
        return states
    }

    private func isStaleBranchBlob(_ blobOID: String, at path: String, step: Step, stretchTip: String) async throws -> Bool {
        guard !blobOID.allSatisfy({ $0 == "0" }), !path.contains("\n") else { return false }
        if refsCache == nil {
            refsCache = try await gitLines(["for-each-ref", "--format=%(objectname) %(refname:short)", "refs/heads", "refs/remotes"]).compactMap { line in
                let fields = line.split(separator: " ", maxSplits: 1).map(String.init)
                return fields.count == 2 ? (fields[0], fields[1]) : nil
            }
        }
        for ref in refsCache ?? [] {
            try checkBudget()
            guard let state = try await fileState(at: path, in: ref.tip), state.oid == blobOID else { continue }
            guard !(try await isAncestor(stretchTip, of: ref.tip)), !(try await isAncestor(step.oid, of: ref.tip)) else { continue }
            if let mb = try await gitLine(["merge-base", ref.tip, step.from]),
               try await fileState(at: path, in: mb)?.oid != blobOID {
                return true
            }
        }
        return false
    }

    private func route(from start: String, to end: String) async throws -> Route? {
        let key = "\(start) \(end)"
        if let cached = routeCache[key] { return cached }
        if start == end {
            let empty = Route(steps: [], members: [start], allParents: [:])
            routeCache[key] = .some(empty)
            return empty
        }
        let out = try await gitLines(["rev-list", "--ancestry-path", "--parents", "\(start)..\(end)", "--"])
        var parents: [String: [String]] = [:]
        for line in out {
            let fields = line.split(separator: " ").map(String.init)
            guard let oid = fields.first else { continue }
            parents[oid] = Array(fields.dropFirst())
        }
        var members = Set(parents.keys)
        members.insert(start)
        var steps: [Step] = []
        var current = end
        while current != start {
            try checkBudget()
            guard let all = parents[current], let index = all.firstIndex(where: members.contains) else {
                routeCache[key] = .some(nil)
                return nil
            }
            var others = all
            others.remove(at: index)
            steps.append(Step(oid: current, from: all[index], others: others))
            current = all[index]
        }
        steps.reverse()
        let result = Route(steps: steps, members: members, allParents: parents)
        routeCache[key] = .some(result)
        return result
    }

    private func emptyTree() async throws -> String {
        if let emptyTreeOID { return emptyTreeOID }
        let found = try await gitLine(["hash-object", "-t", "tree", "/dev/null"]) ?? "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
        emptyTreeOID = found
        return found
    }

    private func runGit(_ arguments: [String], extraEnvironment: [String: String] = [:], maxOutputBytes: Int = 64 * 1024 * 1024) async throws -> CommandResult {
        try await Engine.runBudgetedGit(runner, arguments, in: directory, deadline: deadline, extraEnvironment: extraEnvironment, maxOutputBytes: maxOutputBytes)
    }

    private func isAncestor(_ first: String, of second: String) async throws -> Bool {
        try await runGit(["merge-base", "--is-ancestor", first, second]).succeeded
    }

    private func rawDiff(_ old: String, _ new: String, renameFlag: String = "-M") async throws -> [RawFile] {
        let key = "\(old) \(new) \(renameFlag)"
        if let cached = rawCache[key] { return cached }
        let data = try await gitData(["-c", "core.quotePath=false", "-c", "diff.renameLimit=1000", "diff-tree", "-r", renameFlag, "-z", "--raw", old, new])
        let fields = data.split(separator: 0, omittingEmptySubsequences: true).map { String(decoding: $0, as: UTF8.self) }
        var result: [RawFile] = []
        var position = 0
        while position + 1 < fields.count {
            let columns = fields[position].dropFirst().split(separator: " ").map(String.init)
            guard fields[position].hasPrefix(":"), columns.count == 5 else { position += 1; continue }
            let isPair = columns[4].hasPrefix("R") || columns[4].hasPrefix("C")
            guard !isPair || position + 2 < fields.count else { break }
            result.append(RawFile(
                path: fields[position + (isPair ? 2 : 1)],
                oldPath: columns[4].hasPrefix("R") ? fields[position + 1] : nil,
                oldMode: columns[0], newMode: columns[1], oldOID: columns[2], newOID: columns[3]
            ))
            position += isPair ? 3 : 2
        }
        rawCache[key] = result
        return result
    }

    private func fileState(at path: String, in commit: String) async throws -> FileState? {
        let key = "\(commit)\0\(path)"
        if let cached = treeCache[key] { return cached }
        let result = try await runGit(["-c", "core.quotePath=false", "ls-tree", "-z", commit, "--", path])
        guard result.succeeded, !result.stdout.isEmpty else {
            treeCache[key] = .some(nil)
            return nil
        }
        let line = String(decoding: result.stdout.prefix { $0 != 0 }, as: UTF8.self)
        guard let tab = line.firstIndex(of: "\t") else {
            treeCache[key] = .some(nil)
            return nil
        }
        let fields = line[..<tab].split(separator: " ").map(String.init)
        guard fields.count == 3, fields[1] == "blob" else {
            treeCache[key] = .some(nil)
            return nil
        }
        let state = FileState(path: path, mode: fields[0], oid: fields[2])
        treeCache[key] = .some(state)
        return state
    }

    private func blobLines(_ oid: String) async throws -> [String]? {
        if let cached = blobCache[oid] { return cached }
        guard !oid.allSatisfy({ $0 == "0" }) else {
            blobCache[oid] = .some(nil)
            return nil
        }
        let result = try await runGit(["cat-file", "blob", oid], maxOutputBytes: Self.maxTextBytes + 1)
        if result.outputTruncated || result.stdout.count > Self.maxTextBytes {
            if blobCache.count < Self.maxCachedBlobs { blobCache[oid] = .some(nil) }
            return nil
        }
        guard result.succeeded, !result.stdout.prefix(8000).contains(0) else {
            if blobCache.count < Self.maxCachedBlobs { blobCache[oid] = .some(nil) }
            return nil
        }
        var chunks = result.stdout.split(separator: 0x0A, omittingEmptySubsequences: false)
        if chunks.last?.isEmpty == true { chunks.removeLast() }
        let lines = chunks.map { DiffParser.text($0) }
        if blobCache.count < Self.maxCachedBlobs { blobCache[oid] = .some(lines) }
        return lines
    }

    private func commitSummary(_ oid: String) async throws -> LandedCommit? {
        if let cached = commitCache[oid] { return cached }
        let result = try await runGit(["log", "-1", "--no-patch", "--format=%H%x00%s%x00%an%x00%ct", oid, "--"])
        guard result.succeeded else {
            commitCache[oid] = .some(nil)
            return nil
        }
        let fields = result.stdout.split(separator: 0, omittingEmptySubsequences: false).map {
            String(decoding: $0, as: UTF8.self).trimmingCharacters(in: .newlines)
        }
        guard fields.count >= 4, let seconds = Double(fields[3]) else {
            commitCache[oid] = .some(nil)
            return nil
        }
        let summary = LandedCommit(oid: fields[0], subject: fields[1], author: fields[2], date: Date(timeIntervalSince1970: seconds))
        commitCache[oid] = .some(summary)
        return summary
    }

    private func commitMessage(_ oid: String) async throws -> (subject: String, body: String)? {
        if let cached = messageCache[oid] { return cached }
        let result = try await runGit(["log", "-1", "--no-patch", "--format=%s%x00%b", oid, "--"])
        guard result.succeeded else {
            messageCache[oid] = .some(nil)
            return nil
        }
        let fields = result.stdout.split(separator: 0, omittingEmptySubsequences: false).map { String(decoding: $0, as: UTF8.self) }
        let message = (subject: fields.first ?? "", body: fields.count > 1 ? fields[1] : "")
        messageCache[oid] = .some(message)
        return message
    }

    private func isRevertCommit(_ oid: String) async throws -> Bool {
        guard let message = try await commitMessage(oid) else { return false }
        return message.subject.lowercased().hasPrefix("revert") || message.body.contains("This reverts commit")
    }

    private func announcesRemoval(_ oid: String) async throws -> Bool {
        guard let message = try await commitMessage(oid) else { return false }
        if message.subject.lowercased().hasPrefix("revert") || message.body.contains("This reverts commit") { return true }
        let lower = message.subject.lowercased()
        return ["remove ", "delete ", "drop ", "undo ", "roll back", "rollback", "back out", "backout"].contains { lower.contains($0) }
    }

    private func gitLine(_ arguments: [String]) async throws -> String? {
        let result = try await runGit(arguments)
        if result.outputTruncated { throw CheckStop.tooLarge }
        guard result.succeeded else { return nil }
        let text = result.stdoutString.trimmingCharacters(in: .whitespacesAndNewlines)
        return text.isEmpty ? nil : text
    }

    private func gitLines(_ arguments: [String]) async throws -> [String] {
        let result = try await runGit(arguments)
        if result.outputTruncated { throw CheckStop.tooLarge }
        guard result.succeeded else { return [] }
        return result.stdoutString.split(separator: "\n").map(String.init)
    }

    private func gitData(_ arguments: [String], extraEnvironment: [String: String] = [:]) async throws -> Data {
        let result = try await runGit(arguments, extraEnvironment: extraEnvironment)
        if result.outputTruncated { throw CheckStop.tooLarge }
        guard result.succeeded else { return Data() }
        return result.stdout
    }

    // MARK: - Text matching helpers

    private static let bof = "\0BOF"
    private static let eof = "\0EOF"

    private static func anchored(_ lines: [String]) -> [String] {
        [bof] + lines + [eof]
    }

    /// Slices the hunk out of `baseAnchored` and `tipAnchored`, expanding shared context up to 4 lines
    /// so duplicate blank or noise lines still distinguish the old block from the new block.
    private static func anchoredBlocks(
        of hunk: DiffHunk, baseAnchored: [String], tipAnchored: [String]
    ) -> (old: [String], new: [String], oldInBase: Int, oldInTip: Int, newInTip: Int)? {
        var oLo = hunk.oldCount == 0 ? hunk.oldStart + 1 : hunk.oldStart
        var oHi = oLo + hunk.oldCount
        var nLo = hunk.newCount == 0 ? hunk.newStart + 1 : hunk.newStart
        var nHi = nLo + hunk.newCount
        guard oLo >= 0, oHi <= baseAnchored.count, nLo >= 0, nHi <= tipAnchored.count else { return nil }

        for step in 0...4 {
            let oldBlock = Array(baseAnchored[oLo..<oHi])
            let newBlock = Array(tipAnchored[nLo..<nHi])
            if oldBlock != newBlock, !oldBlock.isEmpty, !newBlock.isEmpty {
                let oldInBase = countSubarray(oldBlock, in: baseAnchored)
                let oldInTip = countSubarray(oldBlock, in: tipAnchored)
                let newInTip = countSubarray(newBlock, in: tipAnchored)
                let newInBase = countSubarray(newBlock, in: baseAnchored)
                if oldInBase > oldInTip, newInTip > newInBase, (oldInBase == 1 || step == 4) {
                    return (oldBlock, newBlock, oldInBase, oldInTip, newInTip)
                }
            }
            var grew = false
            if oLo > 0, nLo > 0, baseAnchored[oLo - 1] == tipAnchored[nLo - 1] {
                oLo -= 1
                nLo -= 1
                grew = true
            }
            if oHi < baseAnchored.count, nHi < tipAnchored.count, baseAnchored[oHi] == tipAnchored[nHi] {
                oHi += 1
                nHi += 1
                grew = true
            }
            if !grew {
                let oldBlock = Array(baseAnchored[oLo..<oHi])
                let newBlock = Array(tipAnchored[nLo..<nHi])
                let oldInBase = countSubarray(oldBlock, in: baseAnchored)
                let oldInTip = countSubarray(oldBlock, in: tipAnchored)
                let newInTip = countSubarray(newBlock, in: tipAnchored)
                let newInBase = countSubarray(newBlock, in: baseAnchored)
                if oldBlock != newBlock, oldInBase > oldInTip, newInTip > newInBase {
                    return (oldBlock, newBlock, oldInBase, oldInTip, newInTip)
                }
                return nil
            }
        }
        return nil
    }

    private static func countSubarray(_ needle: [String], in haystack: [String]) -> Int {
        guard !needle.isEmpty, haystack.count >= needle.count else { return 0 }
        var count = 0
        for start in 0...(haystack.count - needle.count) {
            if haystack[start..<(start + needle.count)].elementsEqual(needle) { count += 1 }
        }
        return count
    }

    private static func canonical(_ text: String) -> [UInt8] {
        var result: [UInt8] = []
        result.reserveCapacity(text.utf8.count)
        for byte in text.utf8 {
            switch byte {
            case 0x20, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, UInt8(ascii: ","), UInt8(ascii: ";"): continue
            case UInt8(ascii: "'"), UInt8(ascii: "`"): result.append(UInt8(ascii: "\""))
            default: result.append(byte)
            }
        }
        return result
    }

    private static func letters(_ text: String) -> [UInt8] {
        text.utf8.filter { !($0 == 0x20 || (0x09...0x0D).contains($0)) }
    }

    private static func countCanonical(_ target: [UInt8], in lines: [String]) -> Int {
        lines.count { canonical($0) == target }
    }

    private static func countLetters(_ target: [UInt8], in lines: [String]) -> Int {
        lines.count { letters($0) == target }
    }

    private static func isSignificant(_ key: [UInt8]) -> Bool {
        key.contains { byte in
            (UInt8(ascii: "a")...UInt8(ascii: "z")).contains(byte)
                || (UInt8(ascii: "A")...UInt8(ascii: "Z")).contains(byte)
                || (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(byte)
                || byte == UInt8(ascii: "_") || byte >= 0x80
        }
    }

    private static func isDistinctive(_ key: [UInt8]) -> Bool {
        key.count >= 8 && !genericLines.contains(key)
    }

    private static let genericLines: Set<[UInt8]> = Set([
        "else", "else{", "}else{", "else:", "end", "endif", "#endif", "#else", "fi", "done", "do", "do{", "then", "try", "try{", "try:",
        "finally{", "finally:", "}finally{", "return", "return}", "returnnil", "returnnull", "returntrue", "returnfalse", "returnNone",
        "returnTrue", "returnFalse", "return0", "return1", "break", "continue", "pass", "default:", "begin", "{return}", "});", "})",
        "*/", "/*", "/**", "///", "//", "#", "\"\"\"",
    ].map(canonical))
}
