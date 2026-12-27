import AppKit
import SwiftUI
import XCTest

/// Run through picture-book.sh. All fixture text is local to this test.
@MainActor final class PictureBookTests: XCTestCase {
    private final class RecordedChecks: ChecksHelper {
        func fetchChecks(sessionID: String) async throws -> CheckList {
            CheckList(checks: [
                Check(id: "days", name: "DeliveryTests", command: "swift test", isChosen: true,
                      result: .init(state: .failed, passed: 83, failed: 1, seconds: 12,
                                    firstFailure: "Expected Friday in Boise, got Saturday",
                                    failures: ["testFridayCutoff"], output: "DeliveryTests.swift:57: testFridayCutoff failed")),
                Check(id: "format", name: "Formatting", command: "swift format lint", isChosen: true,
                      result: .init(state: .passed, passed: 21, seconds: 2))
            ], byItself: true)
        }

        func runChecks(sessionID: String, only check: String?) async throws -> Work? { nil }
        func stopChecks(sessionID: String) async throws -> Work? { nil }
        func chooseChecks(sessionID: String, _ checks: [ChosenCheck]) async throws -> Work? { nil }
        func setChecksByItself(_ isOn: Bool, project path: String) async throws {}
        func setCheckRounds(_ rounds: Int, project path: String) async throws {}
    }

    func testOpenCheckAction() {
        let fix = Work.Step(.fixChecks, "Fix")
        let actions = ListRowActions.work(.init(next: fix, also: [], note: nil, showsStop: false))
        XCTAssertTrue(SessionRow.hasControls(actions, problem: nil))
        XCTAssertFalse(SessionRow.hasControls(actions, problem: nil, isOpen: true))
        XCTAssertTrue(SessionRow.hasControls(actions, problem: "Busy", isOpen: true))
    }

    func testPages() async throws {
        guard let destination = ProcessInfo.processInfo.environment["HG_PICTURE_BOOK"] else { return }
        let output = URL(fileURLWithPath: destination)
        let defaults = try TestDefaults.make(in: self)
        let app = AppModel(preferences: Preferences(defaults: defaults), login: LoginItem(keeper:
            LoginItem.Keeper(read: { .off }, add: {}, remove: {}, openSettings: {})))
        let client = APIClient(config: ConnectionConfig(macName: "Studio", lanURL: "http://127.0.0.1:1", token: "test"))
        app.setClientForTesting(client)
        let rows = [
            ("Harbor", "Delivery dates across time zones", "needs_you", "checks_failed", "One check failed"),
            ("Harbor", "Track returned parcels", "working", "writing", "Editing Returns.swift"),
            ("Windward", "Fix the chart legend on compact screens", "ready", "checked", "32 checks passed"),
            ("Field Notes", "Import historic station records", "needs_you", "clash", "Changes overlap in Import.swift"),
            ("Windward", "Forecast accuracy by region", "done", "in_main", "Merged into main"),
            ("Field Notes", "Compare hourly measurements", "working", "checking", "Running tests"),
            ("Harbor", "Export a customs manifest", "ready", "changed", "3 files changed"),
            ("Windward", "Rename weather stations", "done", "answered", "Answered"),
            ("Field Notes", "Redraw the map when zooming", "ready", "unchecked", "Not checked yet")
        ]
        var sessions: [SessionSummary] = []
        for (index, row) in rows.enumerated() {
            let base = #"{"id":"\#(index)","title":"\#(row.1)","workspace_path":"/example/\#(row.0)","model_id":"local","created_at":"2026-12-25T12:00:00Z","updated_at":"2026-12-25T19:00:00Z","message_count":12,"agent_mode":"agent","sandbox_policy":"workspace","auto_approve":false,"reasoning_effort":"medium","context_length":32768,"plan_steps":[]}"#
            var session = try JSONDecoder().decode(SessionSummary.self, from: Data(base.utf8))
            let status = #"{"state":"\#(row.2)","why":"\#(row.3)","line":"\#(row.4)"}"#
            session.work = try JSONDecoder().decode(Work.self, from: Data(status.utf8))
            sessions.append(session)
        }
        let failed = try JSONDecoder().decode(Work.self, from: Data(#"{"state":"needs_you","why":"checks_failed","line":"One check failed","checks":{"state":"failed","name":"DeliveryTests","passed":83,"failed":1,"first_failure":"Expected Friday in Boise, got Saturday"},"next":{"do":"fix_checks","title":"Fix the failed check"}}"#.utf8))
        sessions[0].work = failed
        let plan = [PlanStep(title: "Find the local cutoff", status: .done),
                    PlanStep(title: "Adjust the calculation", status: .done), PlanStep(title: "Verify weekend delivery")]
        sessions[0].planSteps = plan
        app.preferences.listOrder = .project
        app.take(sessions, PendingWork(), archivedCount: 0)
        let window = WindowModel()
        window.show("0")
        let c = try XCTUnwrap(app.conversation("0"))
        let keymap = KeymapStore(fileURL: URL(fileURLWithPath: "/example/keybindings.json"), loadImmediately: false)
        let checks = ChecksWork(socket: c.socket, client: RecordedChecks())
        await checks.look()
        let answer = """
        I compared three destinations for an order placed just before midnight.

        | Destination | Before | After |
        | --- | --- | --- |
        | Boise | Saturday | Friday |
        | London | Friday | Friday |
        | Sydney | Monday | Monday |

        The cutoff now follows the **destination's calendar**.

        ```swift
        var local = Calendar.current
        local.timeZone = destination
        let day = local.startOfDay(for: date)
        ```

        One weekend case still fails in DeliveryTests.
        """
        let questions = ["Where do we calculate arrival dates?", "What happens near midnight?", "Test all three cities.",
                         "Show me the local cutoff.", "Compare the weekend cases.", "Change it and run the checks."]
        let replies = ["Shipping/Delivery.swift calculates dates in deliveryDay.", "The cutoff uses the Mac's time zone.",
                       "Boise is a day late. London and Sydney pass.", "The cutoff is 5 PM in the destination city.",
                       "A parcel shipped on Friday can slip to Saturday.", answer]
        for (index, question) in questions.enumerated() {
            c.socket.messages.append(ChatMessage(id: "q\(index)", sessionID: "0", role: .user, content: question))
            c.socket.messages.append(ChatMessage(id: "a\(index)", sessionID: "0", role: .assistant, content: replies[index]))
        }
        let steps = [TranscriptStep(id: "read", tools: [ToolCallItem(id: "file", name: "read_file",
            argumentsJSON: #"{"path":"Shipping/Delivery.swift"}"#, status: .completed, diffPreview: nil, output: "Calendar.current")]),
            TranscriptStep(id: "test", tools: [ToolCallItem(id: "run", name: "run_command",
            argumentsJSON: #"{"command":"swift test"}"#, status: .error, diffPreview: nil, output: "One test failed")])]
        let diff = FileDiff("""
        @@ -24,3 +24,4 @@
         func deliveryDay(_ date: Date) -> Date {
        -    let local = Calendar.current
        +    var local = Calendar.current
        +    local.timeZone = destination
             return local.startOfDay(for: date)
        @@ -56,3 +57,3 @@
         func cutoff() -> Int {
        -    return 18
        +    return 17
         }
        """ + "\n")
        let conflict = ClashWords.Place(id: 1, above: [], below: [],
            base: [DiffLine(id: 1, kind: .removed, text: "return 18", number: 57)],
            ours: .init(lines: [DiffLine(id: 2, kind: .added, text: "return 17", number: 57)], words: nil),
            theirs: .init(lines: [DiffLine(id: 3, kind: .added, text: "return 16", number: 57)], words: nil))
        let limits = PlanLimits(agents: [
            AgentInfo(id: "codex", name: "Codex", usage: [.init(name: "5 hours", used: 0.42, resetsAt: nil), .init(name: "Week", used: 0.8, resetsAt: nil)]),
            AgentInfo(id: "claude", name: "Claude Code", usage: [.init(name: "Week", used: 0.92, resetsAt: nil)])
        ], now: Date())
        let models = [ModelInfo(id: "bay", displayName: "Bay 8B", sizeBytes: 5_000_000_000, fitsInMemory: true),
                      ModelInfo(id: "cape", displayName: "Cape Vision 12B", sizeBytes: 8_000_000_000, isVision: true, fitsInMemory: true),
                      ModelInfo(id: "sea", displayName: "Open Sea 72B", sizeBytes: 42_000_000_000, fitsInMemory: false)]
        app.setOverviewForTesting(models: models, agents: [AgentInfo(id: "codex", name: "Codex")])
        func panel<Body: View>(@ViewBuilder _ content: () -> Body) -> AnyView {
            AnyView(VStack(alignment: .leading, spacing: 16, content: content)
                .frame(maxWidth: 700, alignment: .leading).padding(20)
                .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .top))
        }
        var shared: [(String, AnyView)] = [
            ("answer", panel {
                WorkHead(title: questions.last!)
                StepList(steps: steps)
                MessageText(text: answer)
            }),
            ("changes", panel {
                WorkHead(title: "Harbor", note: "Two changes")
                DiffView(path: "Shipping/Delivery.swift", diff: diff)
                WorkHead(title: "Another change on main")
                ClashPlace(place: conflict, ourName: "Delivery dates", otherName: "main")
            }),
            ("checks", panel {
                WorkHead(title: rows[0].1)
                PlanStrip(progress: PlanProgress(steps: plan, focus: nil, isWorking: false)!)
                ChecksView(checks: checks, work: failed, project: "Harbor", path: sessions[0].workspacePath, onStep: { _ in })
            }),
            ("models", panel {
                WorkHead(title: "Plan limits")
                PlanLimitsTable(limits: limits, text: .body, note: .label, isNarrow: true)
                WorkHead(title: "Local models")
                ForEach(models, id: \.id) { model in ModelListRow(model: model, onOpen: {}, onOffer: { _ in }) }
            })
        ]
        for danger in [true, false] {
            let facts = Sure(title: danger ? "Discard these changes?" : "Merge into main?",
                action: danger ? "Discard" : "Merge", facts: ["Harbor", rows[0].1, "2 files, 13 additions and 4 deletions"],
                undo: danger ? "This cannot be undone." : "You can undo this merge.",
                reversible: !danger, destructive: danger, warning: danger ? "One check failed." : nil)
            let prompt = SurePrompt(facts)
            await prompt.arm()
            shared.append((danger ? "discard" : "merge", AnyView(SureSheet(prompt: prompt).frame(maxWidth: 480))))
        }
        var desktop = [("conversation", AnyView(MainWindow(window: window))),
                       ("home", AnyView(MainWindow(window: WindowModel()))),
                       ("welcome", AnyView(WelcomeView(onDone: { _ in })))]
        for page in [SettingsPage.general, .colors, .keyboard] {
            let store = try TestDefaults.make(in: self)
            store.set(page.rawValue, forKey: SettingsPage.key)
            desktop.append((page.rawValue, AnyView(SettingsView().defaultAppStorage(store))))
        }
        for width in [390, 1000, 1440] {
            let height = width == 390 ? 844 : (width == 1000 ? 640 : 900)
            let groups = width == 390 ? [("shared", shared)] : [("shared", shared), ("mac", desktop)]
            for (group, pages) in groups {
                let columns = width == 390 ? 3 : 2
                let w = width == 390 ? 315 : 615
                let h = w * height / width
                let lines = (pages.count + columns - 1) / columns
                let sheet = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: w * columns,
                    pixelsHigh: h * lines, bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                    isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
                for (i, pair) in pages.enumerated() {
                    let (name, page) = pair
                    let content = page.environment(app).environment(window).environment(keymap)
                        .defaultAppStorage(defaults).environment(\.colorScheme, .dark)
                        .frame(width: CGFloat(width), height: CGFloat(height)).background(HG.background)
                    let host = NSHostingView(rootView: content)
                    host.appearance = NSAppearance(named: .darkAqua)
                    host.frame = NSRect(x: 0, y: 0, width: width, height: height)
                    host.layoutSubtreeIfNeeded()
                    let rep = try XCTUnwrap(host.bitmapImageRepForCachingDisplay(in: host.bounds))
                    host.cacheDisplay(in: host.bounds, to: rep)
                    let data = try XCTUnwrap(rep.representation(using: .png, properties: [:]))
                    try data.write(to: output.appendingPathComponent("\(name)-\(width).png"))
                    NSGraphicsContext.saveGraphicsState()
                    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: sheet)
                    rep.draw(in: NSRect(x: i % columns * w, y: (lines - 1 - i / columns) * h,
                                        width: w - 2, height: h - 2))
                    NSGraphicsContext.restoreGraphicsState()
                }
                let png = try XCTUnwrap(sheet.representation(using: .png, properties: [:]))
                try png.write(to: output.appendingPathComponent("sheet-\(group)-\(width).png"))
            }
        }
    }
}
