import Foundation
import Testing
@testable import Shared

/// The five stops: what a person reads and types, and what the wire keeps.
@Suite struct ModeTests {
    @Test func theThirdStopIsCalledConfirmAndKeepsItsValue() throws {
        #expect(AgentMode.allCases.map(\.label) == ["Ask", "Plan", "Confirm", "Auto", "Bypass"])
        #expect(AgentMode.offered(bypass: false).map(\.word) == ["ask", "plan", "confirm", "auto"])
        #expect(AgentMode.agent.rawValue == "agent")
        #expect(try JSONEncoder().encode([AgentMode.agent]) == Data(#"["agent"]"#.utf8))
        #expect(try JSONDecoder().decode([AgentMode].self, from: Data(#"["agent"]"#.utf8)) == [.agent])
    }

    @Test func bothWordsCanBeTyped() {
        for word in ["confirm", "Confirm", "agent", "AGENT"] { #expect(AgentMode.typed(word) == .agent, "\(word)") }
        for mode in AgentMode.allCases { #expect(AgentMode.typed(mode.word) == mode && AgentMode.typed(mode.label) == mode) }
        #expect(AgentMode.typed("careful") == nil && AgentMode.typed("") == nil)
    }

    @Test func aWrongWordIsAnsweredWithTheOnesThatWork() {
        for bypass in [true, false] {
            let line = Copy.Freely.unknown("careful", bypass: bypass)
            for mode in AgentMode.offered(bypass: bypass) { #expect(line.contains(mode.label), "\(mode)") }
            #expect(!line.contains("Agent") && line.contains("Bypass") == bypass)
        }
    }
}
