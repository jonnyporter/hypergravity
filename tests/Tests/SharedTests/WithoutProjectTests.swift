import Foundation
import Testing
@testable import Shared

/// Work that belongs to no project: it can write, it has no name to show, and an older Mac is not asked for more than it can.
@Suite struct WithoutProjectTests {
    private func status(_ more: [String: Any] = [:]) throws -> ServerStatus {
        try JSONDecoder().decode(ServerStatus.self, from: JSONSerialization.data(withJSONObject: more))
    }

    private func own(_ id: String = "s1", work: Work? = nil, with more: [String: Any] = [:]) throws -> SessionSummary {
        try Made.session(id, work: work, with: [
            "workspace_path": "/Users/sam/Hypergravity/2026-12-27 Letter to my landlord", "without_project": true,
        ].merging(more) { $1 })
    }

    @Test func aNewMacWorksInEveryModeAndAnOlderOneOnlyAnswers() throws {
        let new = try status(["work_without_project": true]), old = try status()
        for mode in AgentMode.allCases {
            let start = WithoutProject.start(WithoutProject.folder, mode: mode, on: new)
            #expect(start.path == WithoutProject.folder && start.mode == mode)
            for before in [old, nil] {
                let question = WithoutProject.start(WithoutProject.folder, mode: mode, on: before)
                #expect(question.path == ConversationDisplay.questionFolder && question.mode == .ask)
            }
            // A project is what it is, on any Mac.
            let project = WithoutProject.start("/Users/sam/Harbor", mode: mode, on: old)
            #expect(project.path == "/Users/sam/Harbor" && project.mode == mode)
        }
        #expect(!WithoutProject.onlyAsks(WithoutProject.folder, on: new) && WithoutProject.onlyAsks(WithoutProject.folder, on: old))
        #expect(!WithoutProject.onlyAsks("/Users/sam/Harbor", on: old) && !WithoutProject.onlyAsks(nil, on: old))
        // Nothing on the page is held back and let go again while the Mac is being asked.
        #expect(!WithoutProject.onlyAsks(WithoutProject.folder, on: nil))
        #expect(WithoutProject.note(on: new) != WithoutProject.note(on: old))
    }

    @Test func onlyTheFirstWordsOfWorkWithoutAProjectAreSent() throws {
        func sent(_ path: String, _ words: String?) throws -> [String: Any] {
            let request = CreateSessionRequest(
                title: nil, workspacePath: path, modelID: "m", reasoningEffort: .medium, agentMode: .auto, contextLength: 0,
                autoApprove: false, firstWords: words
            )
            return try #require(JSONSerialization.jsonObject(with: JSONEncoder().encode(request)) as? [String: Any])
        }
        #expect(try sent(WithoutProject.folder, "A letter")["first_words"] as? String == "A letter")
        #expect((try sent(WithoutProject.folder, String(repeating: "a", count: 9_000))["first_words"] as? String)?.count == 400)
        #expect(try sent("/Users/sam/Harbor", "A letter")["first_words"] == nil)
        #expect(try sent(WithoutProject.folder, nil)["first_words"] == nil)
    }

    @Test func aSessionSaysWhetherItHasAProject() throws {
        let letter = try own(), harbor = try Made.session()
        #expect(letter.hasNoProject && letter.projectName == nil && letter.workspaceName == Copy.Screen.labelNoFolder)
        #expect(!harbor.hasNoProject && harbor.projectName == "fieldnotes" && !harbor.withoutProject)
        // One from before, whose folder is called after a number nobody can read.
        let question = try Made.session(with: ["workspace_path": "/Users/sam/.hypergravity/Questions/\(UUID().uuidString)"])
        #expect(question.hasNoProject && question.workspaceName == Copy.Screen.labelNoFolder)
        // It survives being saved, and an older helper says nothing.
        let again = try JSONDecoder().decode(SessionSummary.self, from: JSONEncoder().encode(letter))
        #expect(again.withoutProject && again == letter)
        #expect(try Made.session(with: ["without_project": "yes"]).withoutProject == false)
    }

    @Test func theListPutsThemTogether() throws {
        let sessions = [
            try own("a", work: Made.work("checked")),
            try own("b", with: ["workspace_path": "/Users/sam/Hypergravity/2026-12-26 Packing list"]),
            try Made.session("c"),
        ]
        let groups = SessionGroups(sessions, order: .project).groups
        #expect(groups.map(\.title).sorted() == ["No folder", "fieldnotes"])
        let alone = try #require(groups.first { $0.title == Copy.Screen.labelNoFolder })
        #expect(Set(alone.sessions.map(\.id)) == ["a", "b"] && alone.kind == .project(WithoutProject.folder))
    }

    @Test func linesDoNotNameWhatIsNotThere() throws {
        let ended: [String: Any] = ["last_run": ["outcome": "completed", "ended_at": "2026-12-27T10:00:00Z", "seconds": 3]]
        let alone = SessionLine(try own(with: ended)), inProject = SessionLine(try Made.session(with: ended))
        #expect(inProject.reason.hasPrefix("fieldnotes, "))
        #expect(alone.reason == inProject.reason.dropFirst("fieldnotes, ".count).capitalized(with: nil) && alone.folder == nil)
        #expect(SessionLine(try own(with: ["message_count": 0])).reason == Copy.Summary.notStartedAlone)
        #expect(SessionLine(try own(work: Made.work("checked"))).folder == nil)
        #expect(MultiRepoHeaderText.alone(workerName: "Codex") == "Codex")
        #expect(MultiRepoHeaderText.alone(workerName: "Codex", fast: true) == "Codex · " + Copy.Agents.speedFast)
    }
}
