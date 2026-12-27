import Foundation
import Testing
@testable import Shared

/// The page before the first word: who works, where, and what to begin with, without anybody having to choose.
@MainActor
@Suite struct StartPageTests {
    private func agent(
        _ id: String, _ state: AgentInfo.State, on: [String] = ["mac", "phone"], asks: Bool = false, kind: AgentInfo.Kind = .builtin
    ) -> AgentInfo {
        AgentInfo(id: id, name: AgentInfo.name(of: id, in: []), state: state,
                  install: .init(page: "https://example.com", command: "install"), signInOn: on, signInAsks: asks, kind: kind)
    }

    private func session(
        _ id: String, in folder: String, begun: String, updated: String? = nil, work: Work? = nil, _ more: [String: Any] = [:]
    ) throws -> SessionSummary {
        try Made.session(id, work: work, with: ["workspace_path": folder, "created_at": begun, "updated_at": updated ?? begun].merging(more) { $1 })
    }

    // MARK: - Who

    @Test func nobodyIsSaidOnlyOnceItIsCertain() {
        let claude = Worker(agentID: "claude", modelID: Worker.anyModel)
        #expect(StartPage.somebody(nil, agents: [], hasLoaded: false) == .looking)
        #expect(StartPage.somebody(nil, agents: [agent("claude", .checking), agent("codex", .missing)], hasLoaded: true) == .looking)
        #expect(StartPage.somebody(nil, agents: [agent("claude", .signedOut)], hasLoaded: true) == .nobody)
        #expect(StartPage.somebody(nil, agents: [], hasLoaded: true) == .nobody)
        // One is enough, even while the others are still being asked.
        #expect(StartPage.somebody(claude, agents: [agent("codex", .checking)], hasLoaded: false) == .ready(claude))
    }

    @Test func plansCarryTheNamePeopleKnow() {
        let everybody = [
            agent("grok", .missing), agent("codex", .missing), agent("claude", .missing), agent("antigravity", .signedOut),
            agent("opencode", .signedOut), agent("mine", .signedOut, kind: .acp),
        ]
        // Only a sign-in away comes first, and what is neither known nor on the Mac is not here.
        let plans = StartPage.plans(everybody)
        #expect(plans.map(\.name) == ["Google", "OpenCode", "Claude", "ChatGPT"])
        let notes = plans.map { $0.note(on: .mac) }
        #expect(notes[0] == Copy.StartPage.with("Antigravity") && notes[3] == Copy.StartPage.with("Codex"))
        #expect(!notes[1].isEmpty && !notes[1].contains("OpenCode"), "Its name stands above already")
        #expect(StartPage.plans([]).isEmpty)
    }

    @Test func aPhoneSaysWhereSigningInIsPossible() throws {
        let plans = StartPage.plans([agent("claude", .signedOut, on: ["mac"]), agent("codex", .signedOut)])
        let claude = try #require(plans.first), codex = try #require(plans.last)
        #expect(claude.note(on: .phone) == Copy.StartPage.signInOnMac("Claude Code") && claude.note(on: .mac) == Copy.StartPage.with("Claude Code"))
        #expect(codex.note(on: .phone) == codex.note(on: .mac))
    }

    @Test func whereNoButtonHelpsTheRowSaysWhatIsMissing() throws {
        // An older helper cannot install anything.
        let missing = AgentInfo(id: "codex", name: "Codex", state: .missing)
        #expect(try #require(StartPage.plans([missing]).first).note() == Copy.StartPage.notInstalled("Codex"))
        #expect(try #require(StartPage.plans([agent("codex", .missing)]).first).note() == Copy.StartPage.with("Codex"))
        #expect(try #require(StartPage.plans([agent("codex", .checking)]).first).note() == Copy.Agents.checking)
    }

    @Test func onlyWhatIsNearestIsFilled() {
        func nearest(_ agents: [AgentInfo], model: Bool = true, isComing: Bool = false) -> StartPage.Nearest? {
            StartPage.nearest(StartPage.plans(agents), canGetModel: model, isGettingModel: isComing)
        }
        let device = AgentInfo.Device.this.rawValue
        #expect(nearest([agent("claude", .missing), agent("codex", .signedOut)]) == .plan("codex"))
        #expect(nearest([agent("claude", .missing), agent("codex", .missing)]) == .model)
        #expect(nearest([agent("claude", .missing)], model: false) == .plan("claude"))
        // Where it cannot be signed in to from here, its button would lead nowhere.
        #expect(nearest([agent("claude", .signedOut, on: device == "mac" ? ["phone"] : ["mac"])]) == .model)
        #expect(nearest([agent("opencode", .signedOut, on: [], asks: true)]) == (device == "mac" ? .plan("opencode") : .model))
        #expect(nearest([], model: false) == nil)
        // What has been begun stays it. Nobody is asked to install something while a model is on its way.
        #expect(nearest([agent("claude", .missing)], model: false, isComing: true) == .model)
        #expect(nearest([agent("claude", .signedOut)], model: false, isComing: true) == .model)
        var codex = agent("codex", .signedOut)
        codex.signIn = .init(state: "waiting", on: device, link: nil, line: "")
        #expect(nearest([agent("claude", .signedOut), codex]) == .plan("codex"))
        #expect(nearest([codex], isComing: true) == .plan("codex"))
        codex.signIn = .init(state: "failed", on: device, link: nil, line: "")
        #expect(nearest([codex], isComing: true) == .model)
    }

    @Test func aModelThatIsHereAndDoesNotFitIsNotPassedOverInSilence() {
        func model(_ name: String, _ state: ModelState) -> ModelInfo { ModelInfo(id: name, displayName: name, state: state) }
        #expect(StartPage.tooLarge([]) == nil && StartPage.tooLarge([model("Bay 3B", .ready)]) == nil)
        let one = StartPage.tooLarge([model("Open Sea 72B", .tooLarge)]), two = StartPage.tooLarge([model("Open Sea 72B", .tooLarge), model("Fjord 120B", .tooLarge)])
        #expect(one?.contains("Open Sea 72B") == true && two?.contains("2") == true && two?.contains("Fjord") == false)
        // Another one is on its way, so there is nothing left to wonder about.
        #expect(StartPage.tooLarge([model("Open Sea 72B", .tooLarge), model("Bay 3B", .downloading)]) == nil)
    }

    // MARK: - Where

    @Test func theNextOneWorksWhereTheNewestWasBegun() throws {
        #expect(StartPage.folder([]) == WithoutProject.folder)
        let old = try session("old", in: "/Users/sam/Harbor", begun: "2026-12-01T10:00:00Z", updated: "2026-12-27T10:00:00Z")
        let new = try session("new", in: "/Users/sam/Shop", begun: "2026-12-20T10:00:00Z")
        // An agent that is still busy elsewhere does not move it.
        #expect(StartPage.folder([old, new]) == "/Users/sam/Shop")
        let copy = try session("copy", in: "/Users/sam/.copies/1", begun: "2026-12-21T10:00:00Z", ["copy_of": "/Users/sam/Harbor"])
        #expect(StartPage.folder([old, copy, new]) == "/Users/sam/Harbor")
        let letter = try session("letter", in: "/Users/sam/Hypergravity/Letter", begun: "2026-12-22T10:00:00Z", ["without_project": true])
        #expect(StartPage.folder([old, copy, new, letter]) == WithoutProject.folder)
        let phone = try session("phone", in: "/phone", begun: "2026-12-23T10:00:00Z", ["agent_id": "phone"])
        #expect(StartPage.folder([new, phone]) == "/Users/sam/Shop")
    }

    // MARK: - What

    @Test func withoutAProjectThereIsSomethingForEverybody() {
        let points = StartPage.points(in: WithoutProject.folder, starters: [FolderStarter(id: "checks", label: "Checks", prompt: "Run", mode: .ask)], sessions: [])
        #expect(points.count == 5 && Set(points.map(\.id)).count == 5)
        // Whoever opens the page the first time learns from it that an agent can use apps.
        #expect(StartPage.Offer(points)?.points.map(\.id) == ["document", "table", "app"])
        #expect(!points.contains { $0.id == "checks" })
        var asksForFolder = 0
        for point in points {
            switch point.does {
            // The person goes on writing behind it.
            case let .write(words): #expect(words.hasSuffix(" ") && words.count > 5)
            case let .writeInFolder(words): #expect(!words.isEmpty); asksForFolder += 1
            case .open: Issue.record("There is nothing yet to go back to")
            }
        }
        #expect(asksForFolder == 1)
    }

    @Test func aProjectBeginsWithWhatWaitsInIt() throws {
        let folder = "/Users/sam/Harbor"
        let starters = [FolderStarter(id: "uncommitted", label: "Continue with my 3 uncommitted changes", prompt: "Review my 3 uncommitted changes", mode: .agent)]
        func work(_ state: String, _ why: String, _ line: String, order: Int) throws -> Work { try Made.work(state, why, line, ["order": order]) }
        let failed = try session("failed", in: folder, begun: "2026-12-01T10:00:00Z", work: work("needs_you", "checks_failed", "`pytest` failed", order: 1))
        let ready = try session("ready", in: folder, begun: "2026-12-02T10:00:00Z", work: work("ready", "changed", "2 files changed", order: 5))
        let busy = try session("busy", in: folder, begun: "2026-12-03T10:00:00Z", work: work("working", "waiting", "Running", order: 0))
        let elsewhere = try session("else", in: "/Users/sam/Shop", begun: "2026-12-04T10:00:00Z", work: work("needs_you", "question", "Which one?", order: 0))
        let points = StartPage.points(in: folder, starters: starters, sessions: [ready, busy, elsewhere, failed])
        try #require(points.map(\.id) == ["open", "uncommitted"])
        #expect(points[0].does == .open("failed") && points[0].label == failed.title && points[0].note == "pytest failed")
        #expect(points[1].does == .write("Review my 3 uncommitted changes") && points[1].note == nil)
        #expect(StartPage.points(in: folder, starters: starters, sessions: [busy, elsewhere]).map(\.id) == ["uncommitted"])
        // Put away is put away.
        let away = try session("away", in: folder, begun: "2026-12-05T10:00:00Z", work: work("needs_you", "failed", "Failed", order: 0),
                               ["archived_at": "2026-12-06T10:00:00Z"])
        #expect(StartPage.points(in: folder, starters: [], sessions: [away]).isEmpty)
    }

    @Test func onlyAFewStandUnderOneHeading() throws {
        func point(_ id: String) -> StartPage.Point { StartPage.Point(id: id, label: id, does: .write(id)) }
        // What goes on already comes alone. Ideas would only stand in its way.
        let going = try #require(StartPage.Offer(["open", "uncommitted", "checks", "overview"].map(point)))
        #expect(going.points.map(\.id) == ["open", "uncommitted"] && going.title == Copy.StartPage.goingOn)
        let ideas = try #require(StartPage.Offer(["checks", "overview", "tests", "web_colors"].map(point)))
        #expect(ideas.points.map(\.id) == ["checks", "overview", "tests"] && ideas.title == Copy.StartPage.ideas)
        #expect(StartPage.Offer([]) == nil)
    }

    @Test func anEmptyFolderOffersWhatAnybodyCanMake() {
        let empty = StartPage.starters(FirstStartState.fallbackStarters(for: "/Users/sam/Wedding", kind: .empty))
        #expect(empty.map(\.id) == ["document", "table", "plan", "website"])
        #expect(!empty.contains { $0.label.contains("Python") })
        // A folder with something in it is asked about what is in it.
        let docs = FirstStartState.fallbackStarters(for: "/Users/sam/Letters", kind: .docs)
        #expect(StartPage.starters(docs) == docs.starters && !docs.starters.isEmpty)
    }

    @Test func whatCanBeBegunWithCarriesASign() {
        let points = StartPage.points(in: WithoutProject.folder, starters: [], sessions: [])
        #expect(points.map(\.icon) == [.document, .table, .mac, .folder, .plan])
        // What the helper offers in a project, and what a newer one may add.
        let offered = [
            "uncommitted", "checks", "tests", "overview", "summarize", "organize", "web_colors", "web_mobile", "web_overview",
            "empty_web", "empty_python", "empty_project",
        ].map { StartPage.Point(id: $0, label: $0, does: .write($0)).icon }
        #expect(!offered.contains(.edit))
        #expect(StartPage.Point(id: "a_new_one", label: "New", does: .write("New")).icon == .edit)
    }

    @Test func aStartingPointNeverTakesSomebodysOwnWords() {
        let points = StartPage.points(in: WithoutProject.folder, starters: [], sessions: [])
        #expect(StartPage.mayFill("", with: points))
        // Trying one after the other goes on until something of their own stands there.
        for point in points {
            guard case let .write(words) = point.does else { continue }
            #expect(StartPage.mayFill(words, with: points))
            #expect(!StartPage.mayFill(words + "my garden", with: points))
        }
        #expect(!StartPage.mayFill("Dear Sir or Madam", with: points))
        #expect(!StartPage.mayFill("Dear Sir or Madam", with: []))
    }

    @Test func aConversationThatStandsEmptyIsOnlyOfferedWords() throws {
        let starters = [FolderStarter(id: "tests", label: "Run the tests", prompt: "Run the tests", mode: .agent)]
        let inProject = try session("blank", in: "/Users/sam/Harbor", begun: "2026-12-03T10:00:00Z")
        #expect(StartPage.points(for: inProject, starters: starters).map(\.does) == [.write("Run the tests")])
        // Its folder stands already, so it doesn't ask for another one, and nothing speaks of a project.
        let alone = try session("alone", in: "/Users/sam/Hypergravity/2026-12-03 New", begun: "2026-12-03T10:00:00Z", ["without_project": true])
        #expect(StartPage.points(for: alone, starters: starters).map(\.id) == ["document", "table", "app", "plan"])
    }

    // MARK: - Waiting

    @Test func aMessageWaitsForWhoeverIsReadyFirst() throws {
        let draft = QueuedStart.Draft(folder: WithoutProject.folder, mode: .auto, text: "A letter to my landlord")
        let keys = KeyWatch()
        guard case var .armed(queued) = QueuedStart.arm(draft: draft, keys: keys) else { return #expect(Bool(false), "It has to wait") }
        #expect(queued.waitsForAnybody && queued.isArmed && queued.statusLine == Copy.StartPage.startsWithAnybody)
        // What becomes of a download is said in its row, and somebody can still sign in.
        let failed = ModelDownload(id: "d1", repo: "org/model", displayName: "Model", state: .failed)
        #expect(queued.update(downloads: [failed], cancelledDownloadIDs: ["", "d1"], models: [], hasLoadedDownloads: true, hasLoadedModels: true) == .waiting)
        #expect(!queued.shouldDisarm(draft: draft, selectedWorker: Worker(modelID: "download:d1")))
        #expect(!queued.shouldDisarm(draft: draft, selectedWorker: nil))
        // Words that are being changed do not start by themselves.
        var changed = draft
        changed.text += " and the neighbors"
        #expect(queued.shouldDisarm(draft: changed, selectedWorker: nil))
        #expect(QueuedStart.arm(draft: QueuedStart.Draft(folder: "", text: "Hello"), keys: keys) == .emptyDraft)
        #expect(QueuedStart.arm(draft: QueuedStart.Draft(folder: "/a", text: "  "), keys: keys) == .emptyDraft)
        #expect(QueuedStart.arm(draft: QueuedStart.Draft(folder: "/a", text: "Use sk_test_1234567890abcdefghij"), keys: keys) == .needsKeyReview)
    }

    @Test func oneThatWaitsForItsDownloadStillDoes() throws {
        let queued = QueuedStart(downloadID: "d1", repo: "org/model", modelName: "Model", draft: .init(folder: "/a", text: "Hello"))
        #expect(!queued.waitsForAnybody && queued.statusLine == Copy.FirstStart.startsWhenReady("Model"))
        #expect(queued.shouldDisarm(draft: queued.draft, selectedWorker: Worker(agentID: "claude", modelID: Worker.anyModel)))
    }
}
