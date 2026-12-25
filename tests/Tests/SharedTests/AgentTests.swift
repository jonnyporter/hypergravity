import Foundation
import Testing
@testable import Shared

private func session(_ id: String, agent: String? = nil, model: String = "m", updated: String, copyOf: String? = nil) throws -> SessionSummary {
    var fields: [String: Any] = [
        "id": id, "title": id, "model_id": model, "workspace_path": "/Users/sam/Developer/harbor-api", "mode": "agent",
        "reasoning_effort": "medium", "context_length": 32768, "auto_approve": false, "status": "idle",
        "created_at": updated, "updated_at": updated, "message_count": 0,
    ]
    fields["agent_id"] = agent
    fields["copy_of"] = copyOf
    return try JSONDecoder().decode(SessionSummary.self, from: JSONSerialization.data(withJSONObject: fields))
}

private func git(_ fields: [String: Any]) throws -> GitState {
    var all: [String: Any] = [
        "is_repo": true, "branch": "work", "main_branch": "main", "has_commits": true, "remote": "github.com/sam/x", "unpushed": 0,
        "ahead_of_main": 0, "behind": 0, "is_own_copy": false, "can_open_pull_request": false,
    ]
    all.merge(fields) { $1 }
    return try JSONDecoder().decode(GitState.self, from: JSONSerialization.data(withJSONObject: all))
}

struct WorkerTests {
    private let claude = AgentInfo(id: "claude", name: "Claude Code", models: [.init(id: "opus", name: "Opus"), .init(id: "quick", name: "Quick", efforts: [])])
    private let codex = AgentInfo(id: "codex", name: "Codex", state: .missing, detail: "Codex is not installed on this Mac.")

    @Test func aSessionOfAnOlderHelperWorksOnThisMac() throws {
        #expect(try session("a", updated: "2026-01-01T00:00:00Z").worker == Worker(modelID: "m"))
    }

    @Test func namesTheAgentAndItsModel() {
        let agents = [claude, codex]
        #expect(Worker(agentID: "claude", modelID: "opus").name(models: [], agents: agents) == "Claude Code, Opus")
        #expect(Worker(agentID: "claude", modelID: "opus").shortName(models: [], agents: agents) == "Opus")
        #expect(Worker(agentID: "claude", modelID: "default").name(models: [], agents: agents) == "Claude Code")
        #expect(Worker(agentID: "claude", modelID: "default").shortName(models: [], agents: agents) == "Claude Code")
        // Before the list of agents is there.
        #expect(Worker(agentID: "antigravity", modelID: "default").name(models: [], agents: []) == "Antigravity")
        #expect(Worker(modelID: "qwen/coder").name(models: [ModelInfo(id: "qwen/coder", displayName: "Coder")], agents: agents) == "Coder")
    }

    @Test func knowsWhoCanBeToldHowLongToThink() {
        #expect(Worker(agentID: "claude", modelID: "opus").takesEffort(agents: [claude]))
        #expect(!Worker(agentID: "claude", modelID: "quick").takesEffort(agents: [claude]))
        #expect(Worker(modelID: "anything").takesEffort(agents: [claude]))
    }

    @Test func suggestsWhoWorkedLast() throws {
        let sessions = [
            try session("old", updated: "2026-01-01T00:00:00Z"),
            try session("new", agent: "claude", model: "opus", updated: "2026-01-02T00:00:00Z"),
        ]
        #expect(Worker.suggested(sessions: sessions, agents: [claude], local: "m") == Worker(agentID: "claude", modelID: "opus"))
        #expect(Worker.suggested(sessions: [sessions[0]], agents: [claude], local: "m") == Worker(modelID: "m"))
        // One that is gone is not suggested again.
        #expect(Worker.suggested(sessions: sessions, agents: [codex], local: "m") == Worker(modelID: "m"))
        #expect(Worker.suggested(sessions: [], agents: [codex, claude], local: nil) == claude.worker)
        #expect(Worker.suggested(sessions: [], agents: [codex], local: nil) == nil)
    }

    @Test func aSessionInACopyIsNamedAfterItsFolder() throws {
        let fields = try session("a", updated: "2026-01-01T00:00:00Z", copyOf: "/Users/sam/Developer/fieldnotes")
        #expect(fields.workspaceName == "fieldnotes")
    }
}

struct AgentInfoTests {
    @Test func readsAnUnknownStateAsAProblem() throws {
        let data = Data(#"{"id":"x","name":"X","state":"asleep"}"#.utf8)
        let agent = try JSONDecoder().decode(AgentInfo.self, from: data)
        #expect(agent.state == .problem)
        #expect(agent.problem == "X does not answer.")
        #expect(agent.models.isEmpty)
    }

    @Test func saysHowMuchIsUsed() {
        let now = Date(timeIntervalSince1970: 1_798_200_000)
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .current
        #expect(AgentInfo.Usage(name: "Week", used: 0.836, resetsAt: nil).words(now: now) == "84 percent of the week used")
        #expect(AgentInfo.Usage(name: "Week", used: 0.5, resetsAt: 1).words(now: now) == "50 percent of the week used")
        let later = AgentInfo.Usage(name: "5 hours", used: 0.1, resetsAt: now.timeIntervalSince1970 + 3 * 86_400).words(now: now, calendar: calendar)
        #expect(later.hasPrefix("10 percent of 5 hours used, starts over on "))
    }

    @Test func itsDefaultIsTheSameAsTheModelBehindIt() {
        let agent = AgentInfo(id: "codex", name: "Codex", models: [.init(id: "big", name: "Big"), .init(id: "small", name: "Small")], defaultModel: "big")
        #expect(agent.uses(agent.models[0], for: Worker(agentID: "codex", modelID: "default")))
        #expect(!agent.uses(agent.models[1], for: Worker(agentID: "codex", modelID: "default")))
        #expect(!agent.uses(agent.models[0], for: Worker(modelID: "big")))
    }
}

struct GitWordsTests {
    @Test func saysWhatIsOnlyHere() throws {
        #expect(try git([:]).unpushedWords == nil)
        #expect(try git(["unpushed": 1]).unpushedWords == "1 commit is only on this Mac.")
        #expect(try git(["unpushed": 3]).unpushedWords == "3 commits are only on this Mac.")
        #expect(try git(["unpushed": 3, "remote": NSNull()]).unpushedWords == nil)
    }

    @Test func offersToBringBackOnlyWhatTheOriginalLacks() throws {
        #expect(try git([:]).bringsBackInto == nil)
        #expect(try git(["original_branch": "main", "ahead_of_original": 0]).bringsBackInto == nil)
        #expect(try git(["original_branch": "main", "ahead_of_original": 2]).bringsBackInto == "main")
        #expect(try git(["original_branch": NSNull(), "ahead_of_original": 2]).bringsBackInto == nil)
    }

    @Test @MainActor func namesThePlace() throws {
        #expect(GitWork.place(try git([:])) == "On work")
        #expect(GitWork.place(try git(["is_own_copy": true])) == "On work, in a copy of its own")
        #expect(GitWork.place(try git(["branch": NSNull()])) == "On no branch")
    }

    @Test func saysWhatPuttingBackDoes() {
        func words(_ back: Int, _ removed: Int) -> String {
            Restore(files: (0..<back).map { .init(path: "b\($0)", change: "back") } + (0..<removed).map { .init(path: "r\($0)", change: "removed") }).words
        }
        #expect(words(0, 0) == "The files are as they were then. There is nothing to put back.")
        #expect(words(1, 0) == "Puts 1 file back.")
        #expect(words(0, 2) == "Removes 2 files that were not there yet.")
        #expect(words(3, 1) == "Puts 3 files back and removes 1 that was not there yet.")
    }
}

struct SegmentLayoutTests {
    @Test func sharesTheRoomEqually() {
        #expect(SegmentLayout.widths([10, 20, 30], in: 120) == [40, 40, 40])
        #expect(SegmentLayout.widths([], in: 120) == [])
    }

    @Test func aLongWordTakesFromTheOthers() {
        #expect(SegmentLayout.widths([10, 60, 10], in: 120) == [30, 60, 30])
        // The second one needs more than what is left after the first.
        #expect(SegmentLayout.widths([70, 28, 5, 5], in: 120) == [70, 28, 11, 11])
    }

    @Test func nobodyGetsMoreThanThereIs() {
        #expect(SegmentLayout.widths([100, 100], in: 100) == [50, 50])
        #expect(SegmentLayout.widths([150, 50], in: 100) == [75, 25])
    }
}
