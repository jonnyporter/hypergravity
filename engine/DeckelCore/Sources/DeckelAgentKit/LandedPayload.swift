import DeckelCore
import Foundation

public struct LandedChangePayload: Codable, Sendable, Equatable {
    public let status: LandedStatus
    public let path: String
    public let kind: LandedChangeKind
    /// Branch, worktree or checkpoint that has the change.
    public let source: String
    public let sourceKind: LandedSourceKind
    public let agent: String?
    public let worktreePath: String?
    public let reason: String
    public let lastSeen: String
    public let lastSeenCommit: LandedCommit?
    public let laterCommit: LandedCommit?
    public let alsoIn: [String]
    /// The change as a patch would show it.
    public let hunk: String
    /// The lines of the hunk that the result is about.
    public let missingLines: [String]
    public let omittedLines: Int
}

public struct LandedPayload: Codable, Sendable, Equatable {
    /// True only when every change was compared and all of them are accounted for.
    public let everythingLanded: Bool
    /// False when a limit or missing history kept something from being compared.
    public let isComplete: Bool
    public let repositoryPath: String
    public let target: String
    public let targetCommit: LandedCommit
    public let checkedAt: Date
    public let durationSeconds: Double
    public let notes: [String]
    public let counts: LandedCounts
    public let sources: [LandedSource]
    public let changes: [LandedChangePayload]
    public let omittedChanges: Int

    init(report: LandedReport, limit: Int) {
        everythingLanded = report.exitCode == .success
        isComplete = report.isComplete
        repositoryPath = report.repositoryPath
        target = report.target
        targetCommit = report.targetCommit
        checkedAt = report.checkedAt
        durationSeconds = (report.durationSeconds * 1000).rounded() / 1000
        notes = report.notes
        counts = report.counts
        sources = report.sources
        let kinds = Dictionary(report.sources.map { ($0.id, $0.kind) }, uniquingKeysWith: { first, _ in first })
        changes = report.findings.prefix(limit).map { finding in
            LandedChangePayload(
                status: finding.status, path: finding.path, kind: finding.kind, source: finding.sourceName, sourceKind: kinds[finding.sourceID] ?? .branch,
                agent: finding.agent?.rawValue, worktreePath: finding.worktreePath, reason: finding.reason, lastSeen: finding.lastSeen,
                lastSeenCommit: finding.lastSeenCommit, laterCommit: finding.laterCommit, alsoIn: finding.alsoIn,
                hunk: ([finding.header] + finding.lines.map { $0.marker + $0.text }).joined(separator: "\n"),
                missingLines: finding.lines.filter(\.isMissing).map(\.text), omittedLines: finding.omittedLines
            )
        }
        omittedChanges = max(0, report.findings.count - limit)
    }
}

extension LandedReport {
    /// A script that cleans up after this check must never take a partial or doubtful result for a yes.
    var exitCode: DeckelExitCode {
        if counts.outstanding > 0 { return .findingsDetected }
        return isComplete && counts.unclear == 0 ? .success : .notCertain
    }

    /// Text for a terminal, the most urgent part first.
    func text(showAll: Bool, limit: Int) -> String {
        var lines: [String] = []
        switch exitCode {
        case .success: lines.append(counts.total == 0 ? "No work to compare with \(target)." : "All finished work is in \(target).")
        case .notCertain: lines.append("Nothing is known to be missing from \(target), but Deckel is not certain.")
        default: lines.append("Not all work is in \(target).")
        }
        let summary = LandedStatus.allCases.filter { counts[$0] > 0 }.map { "\(counts[$0]) \($0.label(target: target).lowercasedFirst)" }
        if !summary.isEmpty { lines.append("  " + summary.joined(separator: ", ")) }
        lines.append("  Compared with \(targetCommit.short) \"\(targetCommit.subject)\" in \(String(format: "%.1f", durationSeconds)) seconds.")
        lines += notes.map { "  Note: \($0)" }
        lines += sources.compactMap { source in source.isComplete ? nil : "  Note: \(source.name) was only partly compared. \(source.note ?? "")" }

        let shown = findings.filter { showAll || $0.status != .changedLater }
        var previous: LandedStatus?
        for finding in shown.prefix(limit) {
            if finding.status != previous { lines += ["", finding.status.label(target: target)] }
            previous = finding.status
            let agent = finding.agent.map { " (\($0.rawValue))" } ?? ""
            lines.append("  \(finding.path)  from \(finding.sourceName)\(agent)")
            lines.append("    \(finding.reason)")
            lines.append("    Last seen: \(finding.lastSeen)")
            if !finding.alsoIn.isEmpty { lines.append("    Also in: \(finding.alsoIn.joined(separator: ", "))") }
            if !finding.header.isEmpty { lines.append("    \(finding.header)") }
            let relevant = finding.lines.filter { $0.kind != .context }
            lines += relevant.prefix(12).map { "    \($0.isMissing || $0.kind == .removed ? $0.marker : " ") \($0.text.prefix(160))" }
            let hidden = max(0, relevant.count - 12) + finding.omittedLines
            if hidden > 0 { lines.append("    ... \(hidden) more line\(hidden == 1 ? "" : "s")") }
        }
        if shown.count > limit { lines += ["", "\(shown.count - limit) more not shown. Use --limit or --json."] }
        if !showAll, counts.changedLater > 0 { lines += ["", "\(counts.changedLater) landed and changed later. Use --all to see them."] }
        // Commit messages and file names come from the repository and must not control the terminal.
        return lines.map { line in String(line.unicodeScalars.map { $0.properties.generalCategory == .control ? "?" : Character($0) }) }.joined(separator: "\n") + "\n"
    }
}

private extension String {
    var lowercasedFirst: String { prefix(1).lowercased() + dropFirst() }
}
