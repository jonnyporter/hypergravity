import DeckelCore
import Foundation
import Testing

/// What the check said about one scenario, compared with the known answer.
struct LandedOutcome: Sendable {
    enum Grade: String, Sendable {
        case right
        /// Lost work was shown, but only as "not certain" or under another label.
        case weak
        case missed
        case falseAlarm = "false alarm"
    }

    var grade: Grade
    var detail: String

    static func judge(_ report: LandedReport, _ scenario: LandedScenario) -> LandedOutcome {
        func list(_ findings: [LandedFinding]) -> String { findings.map { "\($0.status.rawValue) \($0.path) [\($0.sourceName)]" }.joined(separator: "; ") }
        let outstanding = report.findings.filter(\.status.isOutstanding)
        switch scenario.truth {
        case .notLost:
            if !outstanding.isEmpty { return LandedOutcome(grade: .falseAlarm, detail: list(outstanding)) }
            let unclear = report.findings.filter { $0.status == .unclear }
            return LandedOutcome(grade: unclear.count > scenario.allowedUnclear ? .weak : .right, detail: list(report.findings))
        case .lost(let status, let path, let text):
            func matches(_ finding: LandedFinding) -> Bool {
                finding.path == path && (text.isEmpty || finding.lines.contains { $0.isMissing && $0.text.contains(text) })
            }
            guard let hit = report.findings.first(where: matches) else { return LandedOutcome(grade: .missed, detail: list(report.findings)) }
            let others = outstanding.filter { $0.path != path }
            if !others.isEmpty { return LandedOutcome(grade: .falseAlarm, detail: "also " + list(others)) }
            return LandedOutcome(grade: hit.status == status ? .right : .weak, detail: list(report.findings))
        }
    }
}

@Suite("Landed check: scenario matrix")
struct LandedMatrixTests {
    @Test("Every scenario gets the known answer", arguments: LandedScenario.all)
    func scenario(_ scenario: LandedScenario) async throws {
        let fixture = try ShellFixture("landed")
        defer { fixture.cleanup() }
        let coordinator = try DeckelCoordinator(baseDirectoryURL: fixture.store)
        let repository = try await scenario.build(in: fixture, coordinator: coordinator)
        let workspace = try await coordinator.git.resolveWorktree(at: repository.path).workspace
        let report = try await coordinator.landed.check(workspace: workspace, options: LandedOptions(target: "main"))
        let outcome = LandedOutcome.judge(report, scenario)
        if ProcessInfo.processInfo.environment["LANDED_TABLE"] != nil {
            print("ROW|\(outcome.grade.rawValue)|\(scenario.name)|\(outcome.detail)|\(report.findings.map(\.reason).joined(separator: " / "))|\(report.notes.joined(separator: " "))\(report.sources.compactMap(\.note).joined(separator: " "))")
        }
        #expect(outcome.grade == (scenario.isKnownWeak ? .weak : .right), "\(outcome.grade.rawValue): \(outcome.detail)")
        if case .lost = scenario.truth { #expect(!report.everythingLanded || report.counts.unclear > 0) }
    }
}
