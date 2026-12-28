import AppKit
import SwiftUI
import XCTest

/// The page before the first word: where things stand on it, whose words go where, and a message that waits.
@MainActor final class StartPageTests: XCTestCase {
    private let claude = AgentInfo(id: "claude", name: "Claude Code", state: .ready)

    /// What a test before this one left in the box without a project would come back.
    override func setUp() async throws { MessageDrafts.shared.put(MessageDrafts.project(WithoutProject.folder), "") }

    override func tearDown() async throws {
        MessageDrafts.shared.put(MessageDrafts.project(WithoutProject.folder), "")
        await MessageDrafts.shared.finish()
    }

    /// As it is before anything has answered.
    private func newApp() throws -> AppModel {
        let keeper = LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})
        return AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)), login: LoginItem(keeper: keeper))
    }

    private func makeApp(_ sessions: [SessionSummary] = [], agents: [AgentInfo] = [], models: [ModelInfo] = []) throws -> AppModel {
        let app = try newApp()
        app.take(sessions, PendingWork(), archivedCount: 0)
        app.setOverviewForTesting(models: models, agents: agents)
        return app
    }

    private func session(_ id: String, _ title: String, in folder: String, begun: String, work: String? = nil, branch: String? = nil, withoutProject: Bool = false) throws -> SessionSummary {
        let more = (branch.map { #","branch":"\#($0)""# } ?? "") + (withoutProject ? #","without_project":true"# : "")
        let base = #"{"id":"\#(id)","title":"\#(title)","workspace_path":"\#(folder)","model_id":"local","created_at":"\#(begun)","updated_at":"\#(begun)","message_count":4,"agent_mode":"auto","sandbox_policy":"workspace","auto_approve":false,"reasoning_effort":"medium","context_length":32768,"plan_steps":[]\#(more)}"#
        var session = try JSONDecoder().decode(SessionSummary.self, from: Data(base.utf8))
        if let work { session.work = try JSONDecoder().decode(Work.self, from: Data(work.utf8)) }
        return session
    }

    // MARK: - Places

    func testTheBoxStandsInTheMiddleAndNothingIsCutOff() {
        for room in stride(from: CGFloat(300), through: 1300, by: 100) {
            for below in [0, 60, 180, 320, 560] as [CGFloat] {
                for box in [104, 190, 330] as [CGFloat] {
                    let places = StartPlaces(room: room, box: box, below: below), which = "\(room) \(below) \(box)"
                    XCTAssertTrue(places.below == 0 || places.box + box + StartPlaces.gap + places.below <= room, which)
                    // The box gives way first. Only when it stands at the very top the rest scrolls.
                    XCTAssertTrue(places.below == below || places.box == StartPlaces.top, which)
                    XCTAssertGreaterThanOrEqual(places.box - (places.hole > 0 ? places.hole + StartPlaces.aboveBox : 0), 8)
                    XCTAssertTrue(places.hole == 0 || StartPlaces.holes.contains(places.hole))
                }
            }
        }
        // The line that is being written stays where it is while the text grows.
        let one = StartPlaces(room: 860, box: 104, below: 180), many = StartPlaces(room: 860, box: 260, below: 180)
        XCTAssertEqual(one.box, many.box)
        XCTAssertEqual(one.box + 52, 860 * 0.46, accuracy: 1)
        // It arrives where the box of a conversation stands.
        XCTAssertEqual(one.box(moved: 0, height: 104), one.box)
        XCTAssertEqual(one.box(moved: 1, height: 104), 860 - 24 - 104)
    }

    // MARK: - Where

    func testWordsGoAlongToAnotherFolderAndTheOnesThereAreNotLost() {
        let a = "/start/" + UUID().uuidString, b = "/start/" + UUID().uuidString
        defer { for folder in [a, b] { MessageDrafts.shared.put(MessageDrafts.project(folder), "") } }
        let window = WindowModel()
        window.work(in: a)
        window.new.text = "A letter to my landlord"
        window.new.pictures = ["photo"]
        window.work(in: b)
        XCTAssertEqual(window.new.folder, b)
        XCTAssertEqual(window.new.text, "A letter to my landlord")
        XCTAssertEqual(window.new.pictures, ["photo"])
        // Something was begun for the other one before: it waits, and comes back.
        MessageDrafts.shared.put(MessageDrafts.project(a), "Add a dark mode")
        window.work(in: a)
        XCTAssertEqual(window.new.text, "A letter to my landlord")
        XCTAssertEqual(MessageDrafts.shared[MessageDrafts.project(b)]?.text, "Add a dark mode")
        // An empty box shows what was begun there.
        window.new.text = ""
        window.new.pictures = []
        window.work(in: b)
        XCTAssertEqual(window.new.text, "Add a dark mode")
    }

    func testCloudKeepsTheDraftAndRejectsAttachments() throws {
        let app = try makeApp()
        let window = WindowModel()
        let start = window.cloudStart
        start.project = CloudProject(repository: "a/b", branch: "main", available: true, agreed: false,
                                     sessions: [], pushed: true, commits: 0, files: 0)
        window.new.text = "Check the calendar"
        window.new.pictures = ["picture"]
        start.choose()
        window.send(now: false, app)
        XCTAssertEqual(start.problem, Copy.Cloud.textOnly)
        XCTAssertNil(start.question)
        XCTAssertFalse(start.canSend(window.new.text))
        start.choose()
        XCTAssertFalse(start.chosen)
        XCTAssertEqual(window.new.text, "Check the calendar")
        XCTAssertEqual(window.new.pictures, ["picture"])
    }

    func testANewOneWorksWhereTheLastWasBegun() throws {
        XCTAssertEqual(try makeApp().startFolder, WithoutProject.folder)
        let app = try makeApp([
            session("a", "Older", in: "/Users/sam/Harbor", begun: "2026-12-20T10:00:00Z"),
            session("b", "Newer", in: "/Users/sam/Shop", begun: "2026-12-21T10:00:00Z")
        ])
        XCTAssertEqual(app.startFolder, "/Users/sam/Shop")
        XCTAssertFalse(app.knowsGit)
        XCTAssertTrue(try makeApp([session("c", "With Git", in: "/Users/sam/Shop", begun: "2026-12-21T10:00:00Z", branch: "main")]).knowsGit)
    }

    // MARK: - Waiting

    func testAMessageCanBeSentBeforeAnybodyCanWork() throws {
        let app = try makeApp(agents: [AgentInfo(id: "claude", name: "Claude Code", state: .signedOut)])
        let window = WindowModel()
        window.new.folder = WithoutProject.folder
        XCTAssertFalse(window.canWait(app), "There is nothing to send yet")
        window.new.text = "A letter to my landlord"
        XCTAssertFalse(window.canSendFromStart(app: app))
        XCTAssertTrue(window.canWait(app))
        window.send(now: false, app)
        XCTAssertEqual(window.queuedStart?.waitsForAnybody, true)
        XCTAssertNil(app.problem)
        XCTAssertFalse(window.canWait(app), "It waits already")
        // Nobody can work yet, so nothing begins.
        window.advanceQueuedStart(app)
        XCTAssertNotNil(window.queuedStart)
        XCTAssertFalse(window.isStarting)
        // Somebody signed in.
        app.setOverviewForTesting(models: [], agents: [claude])
        window.advanceQueuedStart(app)
        XCTAssertNil(window.queuedStart)
        XCTAssertTrue(window.isStarting)
        XCTAssertEqual(window.new.text, "A letter to my landlord", "It is let go only once the session is there")
    }

    func testItAlsoWaitsForHypergravityItself() throws {
        let app = try makeApp(agents: [claude])
        app.setConnectedForTesting(false)
        let window = WindowModel()
        window.new.folder = WithoutProject.folder
        window.new.text = "A letter to my landlord"
        XCTAssertTrue(window.canWait(app))
        window.send(now: false, app)
        window.advanceQueuedStart(app)
        XCTAssertNotNil(window.queuedStart, "Nothing answers yet")
        app.setConnectedForTesting(true)
        window.advanceQueuedStart(app)
        XCTAssertNil(window.queuedStart)
    }

    func testChangingTheWordsLetsItGoAndNothingStarts() throws {
        let app = try makeApp()
        let window = WindowModel()
        window.new.folder = WithoutProject.folder
        window.new.text = "A letter to my landlord"
        window.send(now: false, app)
        XCTAssertNotNil(window.queuedStart)
        // A model that is being fetched in the meantime changes nothing about the words.
        window.new.worker = Worker(modelID: "download:d1")
        window.disarmQueuedStartIfNeeded(fallbackFolder: WithoutProject.folder)
        XCTAssertNotNil(window.queuedStart)
        window.new.text += " about the heating"
        window.disarmQueuedStartIfNeeded(fallbackFolder: WithoutProject.folder)
        XCTAssertNil(window.queuedStart)
        XCTAssertEqual(window.new.text, "A letter to my landlord about the heating")
    }

    func testAKeyInTheTextIsShownBeforeItWaits() throws {
        let app = try makeApp()
        let window = WindowModel()
        window.new.folder = WithoutProject.folder
        window.new.text = "Use sk_test_1234567890abcdefghij"
        window.send(now: false, app)
        XCTAssertNil(window.queuedStart)
        window.keys.leave(window.new.text)
        window.send(now: false, app)
        XCTAssertNotNil(window.queuedStart)
    }

    // MARK: - Git

    func testChangesAreOnlyNamedWhereThereIsGit() throws {
        let harbor = try session("1", "Track returned parcels", in: "/Users/sam/Developer/Harbor", begun: "2026-12-26T12:00:00Z")
        let letter = try session("2", "Letter to my landlord", in: "/Users/sam/Hypergravity/Letter", begun: "2026-12-27T12:00:00Z", withoutProject: true)
        let git = WorkspaceChangesResponse(isGitRepo: true), none = WorkspaceChangesResponse(isGitRepo: false)
        XCTAssertTrue(WindowModel.Side.hasChanges(nil, in: harbor), "Until the Mac has answered nothing jumps")
        XCTAssertTrue(WindowModel.Side.hasChanges(git, in: harbor))
        XCTAssertFalse(WindowModel.Side.hasChanges(none, in: harbor))
        XCTAssertFalse(WindowModel.Side.hasChanges(nil, in: letter))
        XCTAssertTrue(WindowModel.Side.hasChanges(git, in: letter), "Whoever works may have made a repository there")
        XCTAssertEqual(WindowModel.Side.tabs(open: .files, hasPlan: false, hasChecks: false, hasChanges: false), [.files, .env])
        XCTAssertTrue(WindowModel.Side.tabs(open: .changes, hasPlan: false, hasChecks: false, hasChanges: false).contains(.changes))
    }

    // MARK: - Pictures

    /// Every state of the page, drawn without a window through `picture-book.sh --start`.
    func testPictures() throws {
        guard let destination = ProcessInfo.processInfo.environment["HG_START_PAGES"] else { return }
        let output = URL(fileURLWithPath: destination)
        try PictureBookTests.registerFonts()
        PictureBookTests.drawHoles(with: try XCTUnwrap(ProcessInfo.processInfo.environment["HG_BOOK_LIBRARY"]))
        defer {
            BlackHoleView.bookPicture = nil
            BlackHoleView.bookLibrary = nil
        }
        let sizes: [(String, Int, Int)] = [("820", 820, 600), ("1000", 1000, 640), ("1440", 1440, 900), ("1600", 1600, 1000)]
        let looks: [(String, ColorScheme, DynamicTypeSize)] = [
            ("", .dark, .large), ("-light", .light, .large), ("-large", .dark, .accessibility1)
        ]
        // HG_BOOK_SCALE=2 shows small things as sharp as on a Retina display.
        let detail = max(1, Int(ProcessInfo.processInfo.environment["HG_BOOK_SCALE"] ?? "") ?? 1)
        let wanted = ProcessInfo.processInfo.environment["HG_START_ONLY"].map { Set($0.split(separator: ",").map(String.init)) }
        let keymap = KeymapStore(fileURL: URL(fileURLWithPath: "/example/keybindings.json"), loadImmediately: false)
        for (name, app, window) in try states() where wanted?.contains(name) != false {
            // Only what this one has begun stands in the box.
            MessageDrafts.shared.put(MessageDrafts.project(window.new.folder ?? app.startFolder), window.new.text)
            for (look, scheme, type) in looks {
                for (label, width, height) in sizes where look.isEmpty || label == "1000" {
                    let page = MainWindow(window: window).environment(app).environment(keymap)
                        .environment(\.colorScheme, scheme).dynamicTypeSize(type)
                        .frame(width: CGFloat(width), height: CGFloat(height)).background(HG.background)
                    let host = NSHostingView(rootView: page)
                    host.appearance = NSAppearance(named: scheme == .light ? .aqua : .darkAqua)
                    host.frame = NSRect(x: 0, y: 0, width: width, height: height)
                    host.layoutSubtreeIfNeeded()
                    // What was made is asked for once the page is there.
                    RunLoop.main.run(until: Date().addingTimeInterval(name == "made" || name.hasPrefix("document") ? 0.6 : 0.05))
                    host.layoutSubtreeIfNeeded()
                    let rep = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: width * detail, pixelsHigh: height * detail, bitsPerSample: 8,
                        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
                    rep.size = host.bounds.size
                    host.cacheDisplay(in: host.bounds, to: rep)
                    try XCTUnwrap(rep.representation(using: .png, properties: [:]))
                        .write(to: output.appendingPathComponent("\(name)\(look)-\(label).png"))
                }
            }
        }
    }

    private func states() throws -> [(String, AppModel, WindowModel)] {
        func missing(_ id: String, _ name: String) -> AgentInfo {
            AgentInfo(id: id, name: name, state: .missing, install: .init(page: "https://example.com", command: "install"))
        }
        let signedOut = AgentInfo(id: "claude", name: "Claude Code", state: .signedOut, command: "claude auth login", signInOn: ["mac"])
        let codex = AgentInfo(id: "codex", name: "Codex", state: .ready)
        let antigravity = AgentInfo(id: "antigravity", name: "Antigravity", state: .ready)
        let nobody = [missing("claude", "Claude Code"), missing("codex", "Codex"), missing("antigravity", "Antigravity")]
        let client = APIClient(config: ConnectionConfig(macName: "Studio", lanURL: "http://127.0.0.1:1", token: "test"))
        func app(_ sessions: [SessionSummary] = [], _ agents: [AgentInfo], _ models: [ModelInfo] = [], offers: Bool = true) throws -> AppModel {
            let app = try makeApp(sessions, agents: agents, models: models)
            app.setClientForTesting(client)
            app.setStatusForTesting(try JSONDecoder().decode(ServerStatus.self, from: Data(#"{"work_without_project":true,"bypass_modes":true}"#.utf8)))
            if offers { app.setOffersForTesting() }
            return app
        }
        let harbor = "/Users/sam/Developer/Harbor"
        let failed = #"{"state":"needs_you","why":"checks_failed","line":"1 of 84 checks failed","order":1}"#
        let ready = #"{"state":"ready","why":"changed","line":"3 files changed","order":4}"#
        let done = #"{"state":"done","why":"answered","line":"Answered","order":9}"#
        let sessions = try [
            session("0", "Delivery dates across time zones", in: harbor, begun: "2026-12-26T19:00:00Z", work: failed, branch: "main"),
            session("1", "Track returned parcels", in: harbor, begun: "2026-12-26T12:00:00Z", work: done),
            session("2", "Fix the chart legend", in: "/Users/sam/Developer/Windward", begun: "2026-12-25T12:00:00Z", work: ready),
            session("3", "Import station records", in: "/Users/sam/Developer/Field Notes", begun: "2026-12-24T12:00:00Z", work: done),
            session("4", "Season dates", in: "/Users/sam/Documents/Winter schedule", begun: "2026-12-23T12:00:00Z", work: done)
        ]
        var states: [(String, AppModel, WindowModel)] = []
        func add(_ name: String, _ app: AppModel, _ change: (WindowModel) -> Void = { _ in }) {
            let window = WindowModel()
            change(window)
            states.append((name, app, window))
        }
        add("nothing", try app([], nobody))
        add("signed-out", try app([], [signedOut] + nobody.dropFirst()))
        add("too-large", try app([], nobody, [ModelInfo(id: "sea", displayName: "Open Sea 72B", sizeBytes: 42_000_000_000, fitsInMemory: false)]))
        add("codex", try app([], [nobody[0], codex, nobody[2]]))
        add("asks", try app([], [AgentInfo(id: "opencode", name: "OpenCode", state: .signedOut, signInOn: [], signInAsks: true)] + nobody))
        var signingIn = signedOut
        signingIn.signIn = .init(state: "waiting", on: "mac", link: "https://claude.ai/login", line: "Sign in on the Anthropic page that opened in your browser.")
        let waiting = try app([], [signingIn] + nobody.dropFirst())
        add("waiting", waiting) { window in
            window.new.folder = WithoutProject.folder
            window.new.text = "Write a letter to my landlord about the heating"
            window.send(now: false, waiting)
        }
        let fetching = try app([], nobody)
        fetching.modelsWork?.take(ModelDownload(
            id: "d1", repo: "sample/Bay", displayName: "Bay 3B", state: .running, line: "0.9 of 2.2 GB, 2 min left",
            doneBytes: 900_000_000, totalBytes: 2_200_000_000, progress: 0.41
        ))
        add("downloading", fetching) { window in
            window.new.folder = WithoutProject.folder
            window.new.text = "Write a letter to my landlord about the heating"
            window.send(now: false, fetching)
        }
        add("ready", try app([], [claudeWithPlan(), codex]))
        add("projects", try app(sessions, [claudeWithPlan(), codex, antigravity]))
        let long = "/Users/sam/Developer/Reconcile delivery windows for international orders across time zones and holiday calendars"
        add("long", try app([session("9", "Reconcile delivery windows for international orders across time zones and holiday calendars", in: long, begun: "2026-12-27T12:00:00Z", work: failed, branch: "main")] + sessions, [claudeWithPlan()])) { window in
            window.new.folder = long
            window.new.text = "Read the last three invoices and tell me which ones were paid late.\nThen write a friendly reminder for each of them, one page at most, and keep the tone of the last letter.\nPut everything into one folder."
        }
        let starting = try newApp()
        starting.supervisor.showForTesting(.starting, step: .launching)
        add("starting", starting)
        let failing = try app([], [], offers: false)
        failing.setConnectedForTesting(false)
        failing.supervisor.showForTesting(.portTaken(port: 8765, free: 8766), step: .checking)
        add("broken", failing)
        add("moving", try app(sessions, [claudeWithPlan()])) { window in
            window.new.text = "Check the cutoff for Boise"
            window.isStarting = true
        }
        // Documents that go along: one is there, one on its way, and one that this Mac can't take.
        let desk = URL.temporaryDirectory.appendingPathComponent("given-\(UUID().uuidString)")
        addTeardownBlock { try? FileManager.default.removeItem(at: desk) }
        try FileManager.default.createDirectory(at: desk, withIntermediateDirectories: true)
        func given(_ name: String, _ bytes: Int, _ way: MadeUpMac.Way) throws -> GivenFile {
            let url = desk.appendingPathComponent(name), mac = MadeUpMac(way)
            try Data(count: bytes).write(to: url)
            let file = GivenFiles.shared.keep(url)
            GivenFiles.shared.begin([file], through: mac)
            addTeardownBlock { @MainActor in GivenFiles.shared.remove(file) }
            return file
        }
        let contract = try given("Rental contract Harbor Street 12, signed copy from the agency.pdf", 1_240_000, .all)
        add("document", try app([], [claudeWithPlan()])) { window in
            window.new.folder = WithoutProject.folder
            window.new.text = PastedDraft.add([contract], to: "Read this contract and tell me what I sign")
        }
        let several = try [contract, given("Costs.xlsx", 640_000, .half), given("Film of the flat.mov", 900, .none("Film of the flat.mov needs 9.2 GB, and this Mac has 4.1 GB free"))]
        add("documents", try app(sessions, [claudeWithPlan()])) { $0.new.text = PastedDraft.add(several, to: "") }
        let handed = try app(sessions, [claudeWithPlan()])
        try XCTUnwrap(handed.conversation("1")).socket.says(PastedDraft.add(Array(several.prefix(2)), to: "Read both and tell me what I sign"), pictures: [], audio: nil)
        add("document-sent", handed) { $0.show("1") }
        // The same words right after it, before the Mac has told anything about them.
        let sent = try app(sessions, [claudeWithPlan()])
        let latest = try XCTUnwrap(sessions.first)
        try XCTUnwrap(sent.conversation(latest.id)).socket.says("Check the cutoff for Boise", pictures: [], audio: nil)
        add("sent", sent) { $0.show(latest.id) }
        // The end of a conversation without a project.
        let own = "/Users/sam/Hypergravity/2026-12-27 Letter to my landlord"
        let answered = #"{"state":"ready","why":"answered","line":"Answered","order":4}"#
        let made = try app([session("8", "Letter to my landlord", in: own, begun: "2026-12-27T12:00:00Z", work: answered, withoutProject: true)], [claudeWithPlan()])
        func file(_ name: String, _ size: Int) -> (FileKey, MadeUpFiles.File) {
            (FileKey(place: .session("8"), path: name), MadeUpFiles.file(String(repeating: "x", count: size)))
        }
        made.setFilesForTesting(OpenFiles(MadeUpFiles(Dictionary(uniqueKeysWithValues: [
            file("Letter to my landlord.docx", 24_000), file("Days without heat.xlsx", 9_000), file("make_letter.py", 1_200)
        ])), MadeUpEnv()) { _ in CodeLook.of("a.txt", ColorStore.shared.palette) })
        let conversation = try XCTUnwrap(made.conversation("8"))
        conversation.socket.messages = [
            ChatMessage(id: "q", sessionID: "8", role: .user, content: "Write a letter to my landlord about the heating"),
            ChatMessage(id: "a", sessionID: "8", role: .assistant, content: "The letter is ready. It names the days without heat, asks for a repair within 14 days, and leaves room for your signature.\n\nThe days also stand in a small table, in case you need them later.")
        ]
        add("made", made) { $0.show("8") }
        // One that was begun in the terminal, and nothing was said in it.
        let empty = try app([session("9", "New session", in: own, begun: "2026-12-27T12:00:00Z", withoutProject: true)], [claudeWithPlan()])
        try XCTUnwrap(empty.conversation("9")).socket.setHistoryForTesting()
        add("empty", empty) { $0.show("9") }
        return states
    }

    private func claudeWithPlan() -> AgentInfo {
        AgentInfo(id: "claude", name: "Claude Code", state: .ready)
    }
}
