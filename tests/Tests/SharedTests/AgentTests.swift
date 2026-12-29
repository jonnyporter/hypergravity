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
    private let codex = AgentInfo(id: "codex", name: "Codex", state: .missing, detail: "Codex isn’t installed on your Mac.")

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
        #expect(agent.problem == "X isn’t responding.")
        #expect(agent.models.isEmpty)
    }

    @Test func saysHowMuchIsUsed() {
        let now = Date(timeIntervalSince1970: 1_798_200_000)
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = .current
        #expect(AgentInfo.Usage(name: "Week", used: 0.836, resetsAt: nil).words(now: now) == "Week: 84% used")
        #expect(AgentInfo.Usage(name: "Week", used: 0.5, resetsAt: 1).words(now: now) == "Week: limit reset, not checked yet")
        #expect(AgentInfo.Usage(name: "Limit", used: 0.5, resetsAt: nil).words(now: now) == "Limit: 50% used")
        #expect(AgentInfo.Usage(name: "seven day opus", used: 0.5, resetsAt: nil).words(now: now) == "Week, Opus: 50% used")
        let later = AgentInfo.Usage(name: "5 hours", used: 0.1, resetsAt: now.timeIntervalSince1970 + 3 * 86_400).words(now: now, calendar: calendar)
        #expect(later.hasPrefix("5 hours: 10% used, resets "))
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
        #expect(try git(["unpushed": 1]).unpushedWords == "1 commit is only on your computer.")
        #expect(try git(["unpushed": 3]).unpushedWords == "3 commits are only on your computer.")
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
        #expect(GitWork.place(try git(["is_own_copy": true])) == "On work, in a separate copy")
        #expect(GitWork.place(try git(["branch": NSNull()])) == "No branch")
    }

    @Test func saysWhatPuttingBackDoes() {
        func words(_ back: Int, _ removed: Int) -> String {
            Restore(files: (0..<back).map { .init(path: "b\($0)", change: "back") } + (0..<removed).map { .init(path: "r\($0)", change: "removed") }).words
        }
        #expect(words(0, 0) == "Files already match that point. Nothing to restore.")
        #expect(words(1, 0) == "Restores 1 file.")
        #expect(words(0, 2) == "Removes 2 files that were created later.")
        #expect(words(3, 1) == "Restores 3 files and removes 1 that was created later.")
    }
}

struct SegmentLayoutTests {
    @Test func sharesTheRoomEqually() {
        #expect(SegmentLayout.widths([10, 20, 30], in: 120) == [40, 40, 40])
        #expect(SegmentLayout.widths([], in: 120) == [])
    }

    @Test func besideALongWordAllHaveTheSameRoom() {
        #expect(SegmentLayout.widths([10, 70, 10], in: 120) == [20, 80, 20])
        #expect(SegmentLayout.widths([70, 28, 5, 5], in: 120) == [73, 31, 8, 8])
        // It would just fit, but its words would touch those beside it.
        #expect(SegmentLayout.widths([38, 20, 26], in: 120) == [50, 32, 38])
    }

    @Test func nobodyGetsMoreThanThereIs() {
        #expect(SegmentLayout.widths([100, 100], in: 100) == [50, 50])
        #expect(SegmentLayout.widths([150, 50], in: 100) == [75, 25])
    }
}

struct AgentSetupTests {
    private func agent(_ fields: [String: Any]) throws -> AgentInfo {
        let all = ["id": "codex", "name": "Codex", "sign_in_on": [String]()].merging(fields) { $1 }
        return try JSONDecoder().decode(AgentInfo.self, from: JSONSerialization.data(withJSONObject: all))
    }

    @Test func aReadyOneSaysItsPlanAndWhereItWasFound() throws {
        #expect(try agent(["state": "ready"]).standing == Copy.Agents.ready)
        #expect(try agent(["state": "ready", "plan": "Plus", "found_in": "ChatGPT"]).standing
            == "\(Copy.Agents.ready("Plus")), \(Copy.Agents.inside("ChatGPT"))")
        #expect(try agent(["state": "checking"]).standing == Copy.Agents.checking)
        #expect(try agent(["state": "ready", "command": "codex login"]).help(on: .mac) == nil)
    }

    @Test func offersOneThingAndOnlyWhereItWorks() throws {
        let signedOut = try agent(["state": "signed_out", "sign_in_on": ["mac", "phone"], "command": "codex login"])
        #expect(signedOut.help(on: .mac) == .signIn)
        #expect(signedOut.help(on: .phone) == .signIn)
        // From an older helper there is only the command for Terminal, and that is on the Mac.
        let inTerminal = try agent(["state": "signed_out", "command": "claude auth login"])
        #expect(inTerminal.help(on: .mac) == .copy("claude auth login"))
        #expect(inTerminal.help(on: .phone) == nil)
        let missing = try agent(["state": "missing", "install": ["page": "https://example.com/get", "command": "curl"]])
        #expect(missing.help(on: .mac) == .get(URL(string: "https://example.com/get")!))
        #expect(missing.help(on: .phone) == nil)
        #expect(try agent(["state": "missing", "install": ["page": "file:///etc"]]).help(on: .mac) == nil)
        let old = try agent(["state": "too_old", "command": "codex update", "install": ["page": "https://example.com/get"]])
        #expect(old.state == .tooOld)
        #expect(old.help(on: .mac) == .copy("codex update"))
        #expect(try agent(["state": "too_old", "install": ["page": "https://example.com/get"]]).help(on: .mac) == .get(URL(string: "https://example.com/get")!))
        #expect(try agent(["state": "problem", "command": "codex login"]).help(on: .mac) == nil)
    }

    @Test func oneThatAsksQuestionsIsAnsweredOnThisMac() throws {
        let fields: [String: Any] = [
            "id": "opencode", "name": "OpenCode", "state": "signed_out", "sign_in_asks": true, "command": "opencode auth login",
            "detail": "OpenCode isn’t signed in. Run `opencode auth login` in Terminal.",
        ]
        let asks = try agent(fields)
        #expect(asks.help(on: .mac) == .answer && asks.canSignIn(on: .mac))
        #expect(asks.help(on: .phone) == nil && !asks.canSignIn(on: .phone))
        // With a button for it nobody is sent to Terminal.
        #expect(asks.setupProblem == Copy.Screen.labelIsnTSignedInOnYourMac("OpenCode"))
        // Its program runs on another Mac there, where nobody can answer it from here.
        #expect(try agent(fields.merging(["place_id": "studio"]) { $1 }).help(on: .mac) == .copy("opencode auth login"))
        #expect(try agent(["state": "ready", "sign_in_asks": true]).help(on: .mac) == nil)
    }

    @Test func saysHowFarSigningInIs() throws {
        let waiting = try agent(["state": "signed_out", "sign_in": ["state": "waiting", "on": "phone", "link": "https://example.com", "code": "ABCD-1234", "line": "Type this code."]])
        #expect(waiting.signIn == .init(state: "waiting", on: "phone", link: "https://example.com", code: "ABCD-1234", line: "Type this code."))
        #expect(waiting.signIn?.hasFailed == false)
        #expect(try agent(["state": "signed_out", "sign_in": ["state": "failed", "line": "The code ran out."]]).signIn?.hasFailed == true)
        // The sentence is about a code that only the phone shows.
        #expect(waiting.signInWords(on: .phone) == "Type this code.")
        #expect(waiting.signInWords(on: .mac) == Copy.Agents.elsewhere(from: .mac))
        #expect(Copy.Agents.elsewhere(from: .mac).contains("iPhone") && Copy.Agents.elsewhere(from: .phone).contains("computer"))
        // Why it failed is worth knowing on both.
        let failed = try agent(["state": "signed_out", "sign_in": ["state": "failed", "on": "phone", "line": "The code ran out."]])
        #expect(failed.signInWords(on: .mac) == "The code ran out.")
        #expect(try agent(["state": "signed_out"]).signInWords() == nil)
    }

    @Test func readsAnOlderHelperAndANewerOne() throws {
        let older = try JSONDecoder().decode(AgentInfo.self, from: Data(#"{"id": "codex", "name": "Codex", "state": "signed_out", "detail": "Run codex login."}"#.utf8))
        #expect(!older.looksByItself)
        #expect(older.help(on: .mac) == nil)
        #expect(older.problem == "Run codex login.")
        // What it does not know shows its sentence and never stops the list from being read.
        let newer = try agent(["state": "tired", "detail": "It rests.", "sign_in_on": ["watch"], "sign_in": "soon", "notes": 3, "plan": ["a"]])
        #expect(newer.state == .problem)
        #expect(newer.problem == "It rests.")
        #expect(newer.looksByItself)
        #expect(newer.help(on: .mac) == nil)
        #expect(newer.signIn == nil)
        #expect(newer.notes.isEmpty)
    }
}

struct AskedTests {
    private func message(_ text: String, role: MessageRole = .user, asked: Asked? = nil) -> ChatMessage {
        var message = ChatMessage(id: "m", sessionID: "s", role: role, content: text)
        message.asked = asked
        return message
    }

    @Test func aMessageOfAButtonIsNotThePersonsOwn() throws {
        #expect(message("Fix the login").wasAsked == nil)
        #expect(message("Whatever the helper writes", asked: Asked(step: "fix_checks")).wasAsked?.line == Copy.Asked.fixChecks)
        #expect(message("x", asked: Asked(step: "fix_clash", branch: "develop")).wasAsked?.line == Copy.Asked.fixClash("develop"))
        #expect(message("x", asked: Asked(step: "tidy")).wasAsked?.line == Copy.Asked.something)
        #expect(message("x", asked: Asked(step: Asked.help, by: "Claude Code")).wasAsked?.line == Copy.Asked.help("Claude Code"))
        #expect(message("These checks failed:\n\n- `x`", role: .assistant).wasAsked == nil)
    }

    @Test func findsThoseThatAreNotMarked() {
        #expect(message("These checks failed:\n\n- `pytest`: 1 of 12 failed\n\nFind out why.").wasAsked?.line == Copy.Asked.fixChecks)
        #expect(message(RunEnding.goOn).wasAsked?.line == Copy.Asked.goOn)
        // What the button wrote until December 2026. Those stay in their conversations.
        #expect(message("Go on with what is still open.").wasAsked?.line == Copy.Asked.goOn)
        #expect(message("Main has changed the same lines as you. It is being merged into your branch now, and these files need a decision.").wasAsked
            == Asked(step: "fix_clash", branch: "main"))
        #expect(message("Release/2 has changed the same lines as you. It is being merged into your branch right now, and you have to decide.").wasAsked
            == Asked(step: "fix_clash", branch: "release/2"))
        #expect(message("I think main has changed the same lines as you. It is being merged into your branch, or not?").wasAsked == nil)
        #expect(message("These checks failed again, please look").wasAsked == nil)
    }

    @Test func readsTheMarkOfTheHelper() throws {
        let marked = try JSONDecoder().decode(ChatMessage.self, from: Data(#"{"id": "m", "role": "user", "content": "x", "asked": {"do": "fix_clash", "branch": "main"}}"#.utf8))
        #expect(marked.asked == Asked(step: "fix_clash", branch: "main"))
        let strange = try JSONDecoder().decode(ChatMessage.self, from: Data(#"{"id": "m", "role": "user", "content": "x", "asked": 7}"#.utf8))
        #expect(strange.asked == nil && strange.content == "x")
    }

    @Test func neverSaysTheNameOfATool() {
        for name in ["write_file", "edit_file", "read_file", "list_dir", "run_command", "search_files"] {
            let words = AgentState.runningTool.workWords(detail: "Running \(name)...")
            #expect(!words.contains("_") && words != "Working", "\(name): \(words)")
        }
        #expect(AgentState.runningTool.workWords(detail: "Running...") == "Working")
        #expect(AgentState.runningTool.workWords(detail: nil) == "Working")
    }
}

struct AgentProblemTests {
    @Test func withoutASentenceTheStateSaysIt() {
        func problem(_ state: AgentInfo.State, _ detail: String? = nil) -> String? { AgentInfo(id: "x", name: "Codex", state: state, detail: detail).problem }
        let all = [problem(.missing), problem(.signedOut), problem(.tooOld), problem(.problem)].compactMap { $0 }
        #expect(Set(all).count == 4)
        #expect(all.allSatisfy { $0.contains("Codex") })
        #expect(problem(.missing) == problem(.missing, ""))
        #expect(problem(.missing, "Get it first.") == "Get it first.")
        #expect(problem(.ready) == nil)
    }
}

struct GitStepTests {
    private func state(
        remote: String? = "github.com/a/b", branch: String = "work", unpushed: Int = 0, ahead: Int = 0,
        original: String? = nil, aheadOfOriginal: Int? = nil, canOpen: Bool = true, request: GitState.PullRequest? = nil
    ) -> GitState {
        GitState(
            isRepo: true, branch: branch, mainBranch: "main", hasCommits: true, remote: remote, unpushed: unpushed, aheadOfMain: ahead,
            behind: 0, lastCommit: nil, isOwnCopy: original != nil, originalBranch: original, aheadOfOriginal: aheadOfOriginal,
            canOpenPullRequest: canOpen, pullRequest: request
        )
    }
    private let request = GitState.PullRequest(url: "https://github.com/a/b/pull/7", number: 7, state: "open", title: "x")

    @Test func oneThingComesNext() {
        #expect(state().next(hasChanges: true) == .commit)
        #expect(state().next(hasChanges: false) == .nothing)
        #expect(state(unpushed: 2, ahead: 2).next(hasChanges: false) == .pullRequest)
        #expect(state(unpushed: 2, ahead: 2, request: request).next(hasChanges: false) == .push)
        #expect(state(unpushed: 1, canOpen: false).next(hasChanges: false) == .push)
    }

    @Test func aCopyWithoutARemoteIsMergedAndNotPushed() {
        let copy = state(remote: nil, unpushed: 3, ahead: 3, original: "develop", aheadOfOriginal: 3, canOpen: false)
        #expect(copy.next(hasChanges: false) == .bringBack(into: "develop"))
        #expect(state(remote: nil, unpushed: 3, canOpen: false).next(hasChanges: false) == .nothing)
    }

    @Test func aPullRequestFromMainNeedsABranchFirst() {
        #expect(state(branch: "main").next(hasChanges: true, isForRequest: true) == .branch)
        #expect(state(branch: "main").next(hasChanges: true) == .commit)
        #expect(state().next(hasChanges: true, isForRequest: true) == .commit)
    }
}

struct RestoreTests {
    private func restore(_ files: [(String, String)]) -> Restore { Restore(files: files.map { .init(path: $0.0, change: $0.1) }) }

    @Test func onlyAsksWhenThereIsSomethingToAsk() {
        #expect(!RestoreWords(.looking).title.hasSuffix("?"))
        #expect(!RestoreWords(.ready(restore([]))).title.hasSuffix("?"))
        #expect(RestoreWords(.ready(restore([]))).close == RestoreWords(.undone).close)
        #expect(RestoreWords(.ready(restore([("a", "back")]))).title.hasSuffix("?"))
        #expect(RestoreWords(.working).close == nil)
    }

    @Test func anIncompleteRestoreNamesTheRepositoryAndKeepsUndoAvailable() throws {
        let data = Data(#"""
        {"files":[{"path":"api/note","change":"back"}],
         "repos":[{"repo_id":"api","name":"api","error":null},
                  {"repo_id":"app","name":"app","error":"Disk full."}]}
        """#.utf8)
        let partial = try JSONDecoder().decode(Restore.self, from: data)
        let result = RestoreWork.Phase(partial, after: .goingBack)
        #expect(result == .done(partial))
        let words = RestoreWords(result)
        #expect(RestoreWork.Phase(partial, after: .looking) == .failed(.looking, words.note))
        #expect(RestoreWork.Phase(partial, after: .undoing) == .failed(.undoing, words.note))
        let blocked = Restore(files: [], repos: partial.repos)
        #expect(RestoreWork.Phase(blocked, after: .goingBack) == .failed(.goingBack, words.note))
        #expect(RestoreWork.Phase(restore([]), after: .undoing) == .undone)
        #expect(words.title != Copy.Restore.done)
        #expect(words.note.contains("app"))
        #expect(words.note.contains("Disk full."))
        #expect(partial.files.map(\.path) == ["api/note"])
        let older = try JSONDecoder().decode(Restore.self, from: Data(#"{"files":[]}"#.utf8))
        #expect(RestoreWords(.done(older)).title == Copy.Restore.done)
    }

    @Test func saysWhatDidNotWork() {
        let titles = [RestoreWork.Attempt.looking, .goingBack, .undoing].map { RestoreWords(.failed($0, "The disk is full.")) }
        #expect(Set(titles.map(\.title)).count == 3)
        #expect(titles.allSatisfy { $0.note == "The disk is full." && $0.close != nil })
    }

    @Test func theButtonCountsWithCommas() {
        #expect(restore((0..<1_200).map { ("f\($0)", "back") }).action == "Restore 1,200 files")
    }
}


@Test func agentManagementRequiresAnExplicitCapability() throws {
    let decoder = JSONDecoder()
    let old = try decoder.decode(AgentsResponse.self, from: Data(#"{"agents":[]}"#.utf8))
    #expect(old.supportsManagement == nil)
    let current = try decoder.decode(AgentsResponse.self, from: Data(#"{"agents":[],"supports_management":true}"#.utf8))
    #expect(current.supportsManagement == true)
}
