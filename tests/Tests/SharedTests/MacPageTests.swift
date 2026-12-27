import Testing
@testable import Shared

/// The iPhone's page about the Mac.
@Suite struct MacPageTests {
    private func agent(_ state: AgentInfo.State, problem: String? = nil) -> AgentInfo {
        AgentInfo(id: "codex", name: "Codex", state: state, detail: problem)
    }

    @Test func agentsThatAreNotThereAreSetApart() {
        let all = [agent(.ready), agent(.missing), agent(.signedOut)]
        #expect(MacPageAgents.present(all).map(\.state) == [.ready, .signedOut])
        #expect(MacPageAgents.addable(all).map(\.state) == [.missing])
    }

    @Test func aRowNeverShowsACommandOrAPath() {
        let command = agent(.problem, problem: "Run `codex login` in Terminal.")
        let path = agent(.problem, problem: "/usr/local/bin/codex did not answer.")
        let plain = agent(.problem, problem: "The program stopped.")
        #expect(MacPageAgents.line(for: command, advice: nil, isInPlanTable: false) == nil)
        #expect(MacPageAgents.line(for: path, advice: nil, isInPlanTable: false) == nil)
        #expect(MacPageAgents.line(for: plain, advice: nil, isInPlanTable: false) == "The program stopped.")
        #expect(MacPageAgents.line(for: agent(.signedOut, problem: "Not signed in."), advice: nil, isInPlanTable: false) == nil)
    }

    @Test func aPlanWithoutAnyNumberIsLeftOut() {
        let limits = PlanLimits(agents: [AgentInfo(id: "claude", name: "Claude Code")])
        #expect(limits.rows.map(\.main.amount) == [.noNumbers])
        #expect(limits.leavingOutUnknown().rows.isEmpty)
    }
}
