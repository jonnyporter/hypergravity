import Foundation
import Testing
@testable import Shared

private let now = Date(timeIntervalSince1970: 1_798_000_000)
private let at = now.timeIntervalSince1970
private var utc: Calendar {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "UTC")!
    return calendar
}

private func usage(_ name: String, _ used: Double, _ resets: Double? = nil) -> AgentInfo.Usage {
    AgentInfo.Usage(name: name, used: used, resetsAt: resets)
}

struct PlanLimitsTests {
    @Test func oneRowForEachSignedInPlanInTheGivenOrder() {
        let limits = PlanLimits(agents: [
            AgentInfo(id: "codex", name: "Codex", usage: [usage("5 hours", 0.12, at + 100), usage("Week", 0.03, at + 1000)]),
            AgentInfo(id: "claude", name: "Claude Code", state: .signedOut),
            AgentInfo(id: "work", name: "Claude Code", usage: [usage("Week", 0.8)], kind: .account, parentID: "claude", label: "Work"),
            AgentInfo(id: "mine", name: "Endpoint", kind: .api),
            AgentInfo(id: "grok", name: "Grok"),
            AgentInfo(id: "antigravity", name: "Gemini"),
        ], now: now)
        #expect(limits.rows.map(\.id) == ["codex", "work", "antigravity"])
        #expect(limits.rows[0].main.amount == .used(3))
        #expect(limits.rows[0].others.map(\.name) == ["5 hours"])
        #expect(limits.rows[1].name == "Claude Code, Work")
        #expect(limits.rows[2].main.amount == .noNumbers)
    }

    @Test func noPlanNoTable() {
        #expect(PlanLimits(agents: [AgentInfo(id: "mine", name: "Endpoint", kind: .api)], now: now).isEmpty)
    }

    @Test func withoutAWeekTheLongestSpanStandsInTheColumn() {
        let limits = PlanLimits(agents: [AgentInfo(id: "codex", name: "Codex", usage: [usage("5 hours", 0.5), usage("Month", 0.2)])], now: now)
        #expect(limits.rows[0].main.name == "Month")
        #expect(PlanLimits.column(limits.rows[0].main) == "Month: 20%")
    }

    @Test func aPassedTimeNeverShowsTheOldNumber() {
        let row = PlanLimits(agents: [AgentInfo(id: "claude", name: "Claude", usage: [usage("Week", 0.8, at - 1)])], now: now).rows[0]
        #expect(row.main == PlanLimits.Span(name: "Week", amount: .startedOver))
        #expect(PlanLimits.notes(row, now: now) == ["Not checked again yet"])
    }

    @Test func numbersTheHelperDroppedCountAsStartedOver() {
        let entry = WorkerEntry(id: "claude", name: "Claude", outlook: WorkerOutlook(left: 1, resetsAt: at + 500, seenAt: at - 9000))
        let row = PlanLimits(agents: [AgentInfo(id: "claude", name: "Claude")], workers: [entry], now: now).rows[0]
        #expect(row.main.amount == .startedOver)
        #expect(row.asOf == nil)
    }

    @Test func oldNumbersSayFromWhenAndAShortPaceSaysUntilWhen() {
        let entry = WorkerEntry(id: "claude", name: "Claude", outlook: WorkerOutlook(left: 0.2, resetsAt: at + 9000, runsOutAt: at + 3000, seenAt: at - 901))
        let row = PlanLimits(agents: [AgentInfo(id: "claude", name: "Claude", usage: [usage("Week", 0.8, at + 9000)])], workers: [entry], now: now).rows[0]
        #expect(row.asOf == at - 901)
        #expect(row.lastsUntil == at + 3000)
    }

    @Test func onlyAFullPlanIsUsedUp() {
        let rows = PlanLimits(agents: [
            AgentInfo(id: "codex", name: "Codex", usage: [usage("Week", 1)]),
            AgentInfo(id: "claude", name: "Claude", usage: [usage("Week", 0.996)]),
        ], now: now).rows
        #expect(rows.map(\.main.amount) == [.usedUp, .used(99)])
    }

    @Test func todayAndTomorrowGoByName() {
        let locale = Locale(identifier: "en_US")
        func words(_ offset: Double) -> String {
            PlanLimits.moment(at + offset, now: now, calendar: utc, locale: locale).replacingOccurrences(of: "\u{202f}", with: " ")
        }
        #expect(words(0).hasPrefix("Today, "))
        #expect(words(86_400).hasPrefix("Tomorrow, "))
        #expect(!words(3 * 86_400).contains(" at "))
    }
}
