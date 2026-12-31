import AppKit
import SwiftUI
import XCTest

@MainActor
final class SlingshotTests: XCTestCase {
    private final class Helper: SlingshotService {
        var requests: [NewSession] = []
        var operations: [String] = []
        var timings: [LiveTimes] = []
        var pauseCreation: (() -> Void)?
        var pauseGrant: (() -> Void)?
        var beforePost: (() async -> Void)?
        var available = true
        var startsLive = false
        var launch: UUID?

        func startLive(_ request: NewSession, readyID: String, ticket: UUID, times: LiveTimes) async throws -> String {
            launch = ticket
            operations.append("start " + request.text)
            pauseCreation?()
            if fail { throw SlingshotProblem(line: "Try again") }
            return "room"
        }

        func cancelStart(_ ticket: UUID) async {
            XCTAssertEqual(ticket, launch)
            operations.append("cancel")
        }
        var fail = false

        func create(_ request: NewSession, readyID: String) async throws -> String {
            XCTAssertFalse(readyID.isEmpty)
            requests.append(request)
            pauseCreation?()
            return "room"
        }
        func front(_ id: String, app: String?) async throws -> Bool {
            XCTAssertEqual(id, "room")
            operations.append(app == nil ? "release" : "live")
            if app != nil { pauseGrant?() }
            return app != nil && available
        }
        func post(_ text: String, to id: String, interrupt: Bool, times: LiveTimes) async throws {
            XCTAssertEqual(id, "room")
            timings.append(times)
            await beforePost?()
            try Task.checkCancellation()
            if fail { throw SlingshotProblem(line: "Try again") }
            operations.append((interrupt ? "interrupt " : "send ") + text)
        }
        func stopRun(_ id: String) async { operations.append("stop") }
        func setStrict(_ id: String, strict: Bool) async throws {
            operations.append("strict \(strict)")
            if fail { throw SlingshotProblem(line: "Try again") }
        }
    }

    private func make(
        _ mic: TestMicrophone, _ helper: Helper, listen: Bool = true,
        openMain: @escaping @MainActor () -> Void = { XCTFail("Unexpected window request") }
    ) throws -> Slingshot {
        let preferences = Preferences(defaults: try TestDefaults.make(in: self))
        preferences.listensSlingshot = listen
        let app = AppModel(preferences: preferences)
        let sling = Slingshot(app: app, input: mic, service: helper, openMain: openMain, now: { mic.time })
        sling.begin(connected: true)
        return sling
    }

    func testFrontWireAndOldState() throws {
        let body = ComputerFront(app: "", live: true)
        let sent = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(body)) as? [String: Any])
        XCTAssertEqual(sent["live"] as? Bool, true)
        XCTAssertEqual(sent["app"] as? String, "")
        let off = try JSONEncoder().encode(ComputerFront(app: nil, live: false))
        XCTAssertEqual(String(decoding: off, as: UTF8.self), #"{"app":null}"#)
        for (json, expected) in [(#"{"live":true}"#, true), (#"{"live":false}"#, false), ("{}", nil)] {
            XCTAssertEqual(try JSONDecoder().decode(ComputerState.self, from: Data(json.utf8)).live, expected)
        }
    }

    private actor Early: ReadyClient {
        private(set) var calls: [ComingMessage] = []
        func getModelReady(for message: ComingMessage) async throws -> String {
            calls.append(message)
            return "ready"
        }
    }

    func testOnlyStandaloneNativeRequestsMatchOurWindow() {
        for text in [
            "Go back to Hypergravity.", "switch back to the Hypergravity app", "return to my Hyper Gravity window",
            "Back to Hypergravity", "Take me back to Hypergravity, please!", "please bring me back to hyper-gravity",
            "Open Hypergravity", "Bring Hypergravity to the front", "  FOCUS  on  HyperGravity  ",
        ] {
            XCTAssertTrue(Slingshot.opensMainWindow(text), text)
        }
        for text in [
            "go back", "go back to Mail", "go back to Hypergravity?", "How do I go back to Hypergravity?",
            "don't go back to Hypergravity", "never switch back to Hypergravity", "go back to Hypergravity if it's open",
            "switch back to the Hypergravity tab", "Go back to Hypergravity in Chrome", "Open Hypergravity on GitHub",
            "go back to the Hypergravity repo", "open hypergravity.com", "open https://github.com/Hypergravity",
            "go back to Hypergravity and open Settings", "go back to Hypergravity, actually Mail",
            "go back to Hypergravity\nclose Chrome", "go back to\nHypergravity", "Type go back to Hypergravity",
        ] {
            XCTAssertFalse(Slingshot.opensMainWindow(text), text)
        }
    }

    func testEndSlingshotIsLocalEvenDuringAQuestion() async throws {
        for phrase in ["Stop.", "End!", "End Slingshot.", "And Slingshot.", "Close Sling Shot",
                       "Clothesling Shot", "Closling Shot", "Please stop listening.",
                       "Slingshot, stop.", "Hey, can you close Slingshot please?", "Turn off Slingshot"] {
            let helper = Helper(), mic = TestMicrophone()
            let sling = try make(mic, helper)
            await mic.ready(sling.ear)
            sling.text = "Open Chrome"
            sling.submit()
            await sling.session.settled()
            sling.show(nil, isStarting: true, question: ApprovalRequest(id: "1", sessionID: "room", toolCallID: "2",
                       toolName: "app_press", summary: "Send?", argumentsJSON: "{}"))
            let late = mic.onSegment
            mic.onSegment?(phrase, true)
            await sling.session.settled()
            XCTAssertFalse(sling.active || sling.session.live || sling.ear.isOn || mic.isListening, phrase)
            XCTAssertNil(sling.session.id, phrase)
            late?("Click it", true)
            mic.pause(1)
            await sling.session.settled()
            XCTAssertEqual(helper.operations, ["live", "send Open Chrome", "stop", "release"], phrase)
            sling.stop()
        }
    }

    /// Opt-in foreground test. The speech segment and agent are local fixtures.
    /// Only activate the two already running applications. Never read a browser tab.
    func testReturnWithRunningChromeAndHypergravity() async throws {
        guard ProcessInfo.processInfo.environment["HG_TEST_CHROME_RETURN"] == "1" else { return }
        let workspace = NSWorkspace.shared
        let original = workspace.frontmostApplication
        let host = try XCTUnwrap(NSRunningApplication.runningApplications(withBundleIdentifier: "net.oovra.hypergravity.mac")
            .first { $0.bundleURL?.path == "/Applications/Hypergravity.app" })
        let chrome = try XCTUnwrap(NSRunningApplication.runningApplications(withBundleIdentifier: "com.google.Chrome").first)
        defer { _ = original?.activate() }
        func verifyFront(_ target: NSRunningApplication) async throws {
            for _ in 0..<80 {
                if workspace.frontmostApplication?.processIdentifier == target.processIdentifier { return }
                try await Task.sleep(for: .milliseconds(50))
            }
            XCTFail("The expected app did not take focus")
        }
        let helper = Helper(), mic = TestMicrophone()
        let sling = try make(mic, helper) { _ = host.activate() }
        defer { sling.stop() }
        await mic.ready(sling.ear)
        _ = host.activate()
        try await verifyFront(host)
        sling.text = "Open Chrome"
        sling.submit()
        await sling.session.settled()
        _ = chrome.activate()
        try await verifyFront(chrome)
        mic.onSegment?("Go back to Hypergravity.", true)
        mic.pause(0.8)
        await sling.session.settled()
        try await verifyFront(host)
        XCTAssertEqual(helper.operations, ["live", "send Open Chrome", "stop", "release"])
        mic.onSegment?("Close Slingshot.", true)
        await sling.session.settled()
        XCTAssertFalse(sling.active || mic.isListening)
    }

    /// Replay recognition results, never microphone input. Each row contains a
    /// case name, expected intent and the final words from the recognizer.
    func testRecordedSpeechCommandsWhenProvided() async throws {
        guard let path = ProcessInfo.processInfo.environment["HG_COMMAND_REPLAY"] else { return }
        let cases = try JSONDecoder().decode([[String]].self, from: Data(contentsOf: URL(fileURLWithPath: path)))
        XCTAssertFalse(cases.isEmpty)
        for row in cases {
            guard row.count == 3 else { return XCTFail("Expected three fields") }
            let name = row[0], intent = row[1], text = row[2]
            if intent == "ignore" {
                XCTAssertFalse(SlingshotPause.isStop(SlingshotPause.words(text), language: "en"), name)
                continue
            }
            let helper = Helper(), mic = TestMicrophone()
            var opened = 0
            let sling = try make(mic, helper) { opened += 1 }
            await mic.ready(sling.ear)
            sling.focused(ProcessInfo.processInfo.processIdentifier)
            sling.focused(201)
            mic.onSegment?(text, true)
            mic.pause(0.9)
            await sling.session.settled()
            XCTAssertEqual(sling.active, intent != "end", name)
            XCTAssertEqual(opened, intent == "return" ? 1 : 0, name)
            if intent == "other" {
                XCTAssertTrue(helper.operations.last?.hasSuffix(" " + text) == true, name)
            } else {
                XCTAssertEqual(helper.operations, [], name)
            }
            sling.stop()
            await sling.session.settled()
        }
    }

    func testSpokenEndCancelsStartingTurn() async throws {
        let helper = Helper(), mic = TestMicrophone()
        helper.startsLive = true
        let sling = try make(mic, helper)
        await mic.ready(sling.ear)
        helper.pauseCreation = { mic.onSegment?("End Slingshot.", true) }
        sling.text = "Open Chrome"
        sling.submit()
        await sling.session.settled()
        await sling.session.settled()
        XCTAssertFalse(sling.active || mic.isListening)
        XCTAssertEqual(helper.operations, ["start Open Chrome", "cancel"])
        XCTAssertFalse(SlingshotPause.endsSession("and", spoken: true))
        for typed in ["and slingshot", "closling shot", "clothesling shot"] {
            XCTAssertFalse(SlingshotPause.endsSession(typed))
            XCTAssertFalse(SlingshotPause.isStop(typed, language: "en", spoken: false))
        }
    }

    func testSpokenReturnCorrectionsDoNotSendAnythingElseToChrome() async throws {
        let helper = Helper(), mic = TestMicrophone()
        var openings = 0
        let sling = try make(mic, helper) { openings += 1 }
        await mic.ready(sling.ear)
        sling.text = "Open Chrome"
        sling.submit()
        await sling.session.settled()
        sling.show(nil, isStarting: true)
        for phrase in ["The bat Hypergravity.", "Go back.", "Hypergravity."] {
            mic.onSegment?(phrase, true)
            mic.pause(0.8)
            await sling.session.settled()
        }
        XCTAssertGreaterThanOrEqual(openings, 1)
        XCTAssertEqual(helper.operations, ["live", "send Open Chrome", "stop", "release"])
        XCTAssertTrue(sling.active && mic.isListening)
        XCTAssertFalse(sling.session.live)
        mic.onSegment?("End Slingshot.", true)
        mic.pause(1)
        await sling.session.settled()
        XCTAssertFalse(sling.active)
        XCTAssertFalse(helper.operations.contains { $0.contains("Slingshot") })
        sling.stop()
    }

    func testVoiceExitDoesNotConsumeLongerInstructions() async throws {
        let helper = Helper(), mic = TestMicrophone()
        let sling = try make(mic, helper)
        await mic.ready(sling.ear)
        for phrase in ["Stop recording", "End the call", "Don't close Slingshot", "Type stop", "Close this tab",
                       "How do I end Slingshot?", "Stop Slingshot from reading aloud", "Open Hypergravity on GitHub",
                       "Go back to the Hypergravity tab", "And Slingshot can do this too"] {
            mic.onSegment?(phrase, true)
            mic.pause(0.9)
            await sling.session.settled()
            XCTAssertTrue(mic.isListening && sling.active, phrase)
            XCTAssertTrue(helper.operations.last?.hasSuffix(" " + phrase) == true, phrase)
        }
        sling.stop()
    }

    func testSteerTheChatNeverAsksTheDesktopAgentToFindAChat() async throws {
        let helper = Helper(), mic = TestMicrophone()
        var opened = 0
        let sling = try make(mic, helper) { opened += 1 }
        sling.chatTarget = { nil }
        await mic.ready(sling.ear)
        mic.onSegment?("Steer the chat", true)
        mic.pause(0.9)
        await sling.session.settled()
        XCTAssertTrue(helper.operations.isEmpty)
        XCTAssertEqual(opened, 1)
        XCTAssertEqual(sling.notice, Copy.Slingshot.selectSession)
        sling.stop()
    }

    func testVoiceSteeringStaysInTheSelectedSession() async throws {
        let helper = Helper(), mic = TestMicrophone()
        var opened = 0
        let sling = try make(mic, helper) { opened += 1 }
        var selected = "cat", sent: [String] = []
        sling.chatTarget = {
            .init(id: selected, title: "Cat page") { text in sent.append(text); return true }
        }
        await mic.ready(sling.ear)
        mic.onSegment?("Steer the chat", true)
        mic.pause(0.9)
        XCTAssertEqual(sling.waitingForChat, "cat")
        XCTAssertTrue(sent.isEmpty)
        XCTAssertEqual(sling.notice, Copy.Slingshot.askSession("Cat page"))
        mic.onSegment?("Work with Gemini Helium and fix the CSS.", true)
        mic.pause(0.9)
        await sling.sendingToChat?.value
        XCTAssertEqual(sent, ["Work with Gemini Helium and fix the CSS."])
        XCTAssertNil(sling.waitingForChat)
        XCTAssertEqual(sling.notice, Copy.Slingshot.sentSession("Cat page"))
        sling.text = "Steer this session: Keep the README.md file."
        sling.submit()
        await sling.sendingToChat?.value
        XCTAssertEqual(sent.last, "Keep the README.md file.")
        sling.text = "steer the chat"
        sling.submit()
        selected = "other"
        sling.text = "Don't send this"
        sling.submit()
        await sling.sendingToChat?.value
        XCTAssertEqual(sent.count, 2)
        XCTAssertEqual(sling.drafts, ["Don't send this"])
        XCTAssertTrue(helper.operations.isEmpty)
        XCTAssertGreaterThan(opened, 0)
        sling.stop()
    }

    func testSteeringReplyExpiresAndPreservesLiteralText() async throws {
        let helper = Helper(), mic = TestMicrophone()
        let sling = try make(mic, helper) {}
        var sent: [String] = []
        sling.chatTarget = { .init(id: "a", title: "A") { sent.append($0); return true } }
        func submit(_ words: String) {
            sling.text = words
            sling.submit()
        }
        submit("Steer the chat")
        submit("Ask the agent to explain the result.")
        await sling.sendingToChat?.value
        submit("Steer the chat")
        mic.time += 60
        submit("Late reply")
        submit("Steer the chat")
        sling.focused(9001)
        submit("Other app")
        submit("Steer the chat")
        submit("Never mind")
        XCTAssertNil(sling.waitingForChat)
        XCTAssertEqual(sent, ["Ask the agent to explain the result."])
        XCTAssertEqual(sling.drafts, ["Late reply", "Other app"])
        XCTAssertTrue(helper.operations.isEmpty)
        sling.stop()
    }

    func testSessionSteeringDeclinesUnrelatedCommandsAndKeepsFailures() async throws {
        for text in ["Open Chrome", "Search for steer the chat", "Tell the chat in Slack to check", "Don't steer the chat"] {
            XCTAssertNil(Slingshot.chatCommand(text))
        }
        XCTAssertEqual(Slingshot.chatCommand("Please steer the Hypergravity chat, say Fix it."), "Fix it.")
        let helper = Helper(), mic = TestMicrophone()
        let sling = try make(mic, helper) {}
        sling.chatTarget = { .init(id: "cat", title: "Cat") { _ in false } }
        sling.text = "Steer the chat: Fix the slider."
        sling.submit()
        await sling.sendingToChat?.value
        XCTAssertEqual(sling.drafts, ["Fix the slider."])
        sling.text = "Steer the chat"
        sling.submit()
        sling.text = "Never mind"
        sling.submit()
        XCTAssertNil(sling.waitingForChat)
        XCTAssertTrue(helper.operations.isEmpty)
        sling.stop()
    }

    func testSpokenReturnAfterOpeningChromeUsesOurWindowAndProtectsTheNextClose() async throws {
        let helper = Helper()
        let mic = TestMicrophone()
        var openings = 0
        let sling = try make(mic, helper) { openings += 1 }
        await mic.ready(sling.ear)
        sling.text = "Open Chrome"
        sling.submit()
        await sling.session.settled()
        sling.text = "Keep my draft"
        mic.onSegment?("Go back to Hypergravity.", false)
        XCTAssertEqual(openings, 0)
        mic.onSegment?("Go back to Hypergravity.", true)
        mic.pause(0.8)
        await sling.session.settled()
        XCTAssertEqual(openings, 1)
        XCTAssertEqual(sling.text, "Keep my draft")
        XCTAssertTrue(mic.isListening && sling.active)
        XCTAssertEqual(sling.session.id, "room")
        XCTAssertFalse(sling.session.live)
        for close in ["close", "Please close it.", "could you quit that app for me?", "exit the last app I opened"] {
            sling.text = close
            sling.submit()
            XCTAssertEqual(sling.notice, Copy.Slingshot.nameAppToClose)
        }
        await sling.session.settled()
        XCTAssertEqual(helper.operations, ["live", "send Open Chrome", "stop", "release"])
        sling.text = "Close Chrome"
        sling.submit()
        await sling.session.settled()
        XCTAssertNil(sling.notice)
        XCTAssertEqual(helper.operations.suffix(2), ["live", "send Close Chrome"])
        sling.stop()
        await sling.session.settled()
    }

    func testNativeNavigationRespectsQuestionsAndLockAndLeavesTabsToTheHelper() async throws {
        let helper = Helper()
        let mic = TestMicrophone()
        var openings = 0
        let sling = try make(mic, helper) { openings += 1 }
        await mic.ready(sling.ear)
        sling.text = "Switch back to Hypergravity"
        for body in [
            #"{"is_there":true,"is_on":false}"#,
            #"{"is_there":true,"is_on":true,"permissions":[{"name":"accessibility","is_needed":true,"is_given":false}]}"#,
        ] {
            sling.show(try JSONDecoder().decode(ComputerAbout.self, from: Data(body.utf8)))
            sling.submit()
            XCTAssertEqual(openings, 0)
            XCTAssertEqual(sling.text, "Switch back to Hypergravity")
        }
        sling.show(nil, question: ApprovalRequest(id: "1", sessionID: "room", toolCallID: "2",
                   toolName: "app_press", summary: "Send?", argumentsJSON: "{}"))
        sling.submit()
        mic.onSegment?("Go back to Hypergravity.", true)
        mic.pause(0.8)
        XCTAssertEqual(openings, 0)
        XCTAssertNotNil(sling.approval)
        XCTAssertEqual(sling.text, "Switch back to Hypergravity")
        sling.show(nil)
        sling.screen(locked: true)
        sling.submit()
        XCTAssertEqual(openings, 0)
        sling.screen(locked: false)
        sling.submit()
        XCTAssertEqual(openings, 1)
        XCTAssertNil(sling.session.id)
        XCTAssertTrue(helper.operations.isEmpty)
        sling.text = "Go back to the Hypergravity tab in Chrome"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(openings, 1)
        XCTAssertEqual(helper.operations, ["live", "send Go back to the Hypergravity tab in Chrome"])
        sling.stop()
        await sling.session.settled()
    }

    func testOnlyTheFirstTaskPreparesTheModelWhileSpeaking() async throws {
        let mic = TestMicrophone()
        let early = Early()
        let app = AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)))
        let sling = Slingshot(app: app, input: mic, service: Helper(), readyClient: early, now: { mic.time })
        sling.worker = Worker(modelID: "local-model")
        sling.begin(connected: true)
        await mic.ready(sling.ear)
        mic.pause(90)
        mic.onSegment?("Wait", true)
        try await Task.sleep(for: .milliseconds(350))
        let idle = await early.calls
        XCTAssertTrue(idle.isEmpty)
        mic.onSegment?("Open", false)
        try await Task.sleep(for: .milliseconds(400))
        let first = await early.calls
        XCTAssertEqual(first.map(\.modelID), ["local-model"])
        XCTAssertNil(sling.session.id)
        mic.onSegment?("Open Notes", true)
        mic.pause(0.8)
        await sling.session.settled()
        mic.onSegment?("Next", true)
        try await Task.sleep(for: .milliseconds(350))
        let next = await early.calls
        XCTAssertEqual(next, first)
        sling.stop()
        await sling.session.settled()
    }

    func testFirstMessageCorrectionsAndSpokenStop() async throws {
        let helper = Helper()
        let mic = TestMicrophone()
        let sling = try make(mic, helper)
        await mic.ready(sling.ear)
        mic.onSegment?("Open Notes", true)
        mic.pause(0.8)
        sling.text = "Make it blue"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(helper.requests.count, 1)
        XCTAssertEqual(helper.requests.first?.folder, WithoutProject.folder)
        XCTAssertEqual(helper.operations, ["live", "send Open Notes", "interrupt Make it blue"])
        let first = try XCTUnwrap(helper.timings.first)
        XCTAssertEqual(first.submitted - (try XCTUnwrap(first.speech)), 0.8, accuracy: 0.05)
        XCTAssertNotNil(first.session)
        XCTAssertNil(helper.timings.last?.speech)
        XCTAssertNil(helper.timings.last?.session)
        sling.show(nil, isStarting: true)
        mic.onSegment?("Make it green", true)
        mic.pause(0.8)
        await sling.session.settled()
        XCTAssertEqual(helper.operations.last, "interrupt Make it green")
        mic.onSegment?("Cancel", true)
        await sling.session.settled()
        XCTAssertEqual(helper.operations.last, "stop")
        XCTAssertTrue(sling.active && sling.session.live && mic.isListening)
        sling.show(nil)
        mic.onSegment?("Next task", true)
        mic.pause(1)
        await sling.session.settled()
        XCTAssertEqual(helper.operations.last, "send Next task")
        XCTAssertEqual(helper.requests.count, 1)
        sling.toggle()
        await sling.session.settled()
        XCTAssertFalse(mic.isListening || sling.active || sling.session.live)
        XCTAssertEqual(helper.operations.suffix(2), ["stop", "release"])
    }

    func testSleepLockAndHelperRestartDoNotReplayWords() async throws {
        let mic = TestMicrophone()
        let helper = Helper()
        let sling = try make(mic, helper)
        await mic.ready(sling.ear)
        sling.text = "First"
        sling.submit()
        await sling.session.settled()
        let late = mic.onSegment
        sling.screen(asleep: true)
        await sling.session.settled()
        XCTAssertEqual(helper.operations.suffix(2), ["stop", "release"])
        XCTAssertFalse(mic.isListening)
        sling.screen(locked: true)
        sling.screen(asleep: false)
        late?("Do not send", true)
        mic.pause(5)
        sling.text = "Blocked"
        sling.submit()
        await sling.session.settled()
        XCTAssertFalse(mic.isListening)
        XCTAssertEqual(helper.operations.count, 4)
        sling.screen(locked: false)
        for _ in 0..<100 where !mic.isListening { await Task.yield() }
        XCTAssertTrue(mic.isListening)
        sling.text = "Second"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(helper.operations.suffix(2), ["live", "send Second"])
        mic.onSegment?("partial", false)
        sling.helper(connected: false)
        await sling.session.settled()
        XCTAssertFalse(mic.isListening)
        XCTAssertTrue(sling.ear.partial.isEmpty)
        sling.helper(connected: true)
        for _ in 0..<100 where !mic.isListening { await Task.yield() }
        mic.pause(2)
        XCTAssertEqual(helper.operations.suffix(2), ["stop", "release"])
        mic.onSegment?("Third", true)
        mic.pause(1)
        await sling.session.settled()
        XCTAssertEqual(helper.operations.suffix(2), ["live", "send Third"])
        XCTAssertEqual(helper.requests.count, 1)
        XCTAssertTrue(sling.active)
        sling.stop()
        await sling.session.settled()
    }

    func testSocketStreamsWorkAndSpeechThenStopsOnTheWindowMark() async throws {
        let app = AppModel(preferences: Preferences(defaults: try TestDefaults.make(in: self)))
        let mic = TestMicrophone()
        let output = SpeakingMacTests.FakeSpeechOutput()
        let helper = Helper()
        let sling = Slingshot(app: app, input: mic, service: helper, playback: SpeechPlayback(output: output), now: { mic.time })
        sling.begin(connected: true)
        await mic.ready(sling.ear)
        sling.text = "Find the report"
        sling.submit()
        await sling.session.settled()

        let client = APIClient(config: ConnectionConfig(macName: "Example", lanURL: "http://127.0.0.1:1", token: "fixture"))
        let conversation = Conversation(id: "room", client: client, startedAt: nil)
        let socket = conversation.socket
        socket.setConnectedForTesting()
        sling.observe(conversation)
        func event(_ json: String) { socket.handleIncomingData(Data(json.utf8)) }
        XCTAssertEqual(sling.session.pending, "Find the report")
        XCTAssertTrue(sling.isWorking)
        event(#"{"type":"message_created","message":{"id":"u","session_id":"room","role":"user","content":"Find the report"}}"#)
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(sling.session.pending, "")
        XCTAssertEqual(sling.messages.last?.content, "Find the report")
        event(#"{"type":"status","state":"streaming"}"#)
        event(#"{"type":"computer_changed","computer":{"live":true,"now":"Searching"}}"#)
        event(#"{"type":"message_created","message":{"id":"m","session_id":"room","role":"assistant","content":"Looking"}}"#)
        event(#"{"type":"content_delta","message_id":"m","delta":" for it. Next"}"#)
        event(#"{"type":"status","state":"thinking"}"#)
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(sling.action, "Searching")
        XCTAssertEqual(sling.messages.last?.content, "Looking for it. Next")
        XCTAssertTrue(sling.working && output.isSpeaking)
        XCTAssertEqual(output.spokenTexts, ["Looking for it."])

        sling.text = "The newest one"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(sling.session.pending, "The newest one")
        event(#"{"type":"steer_applied","steer_id":"s","message":{"id":"s","session_id":"room","role":"steer","content":"The newest one"}}"#)
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(sling.session.pending, "")
        XCTAssertEqual(sling.messages.last { $0.isFromPerson }?.content, "The newest one")

        socket.disconnect()
        try await Task.sleep(for: .milliseconds(30))
        await sling.session.settled()
        XCTAssertTrue(sling.active && sling.paused)
        XCTAssertFalse(output.isSpeaking || mic.isListening)
        socket.setConnectedForTesting()
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertTrue(sling.active && mic.isListening)
        XCTAssertFalse(sling.paused)
        sling.text = "Keep going"
        sling.submit()
        await sling.session.settled()
        event(#"{"type":"computer_changed","computer":{"live":true}}"#)
        try await Task.sleep(for: .milliseconds(30))
        event(#"{"type":"computer_changed","computer":{"live":false}}"#)
        try await Task.sleep(for: .milliseconds(30))
        await sling.session.settled()
        XCTAssertFalse(sling.active || mic.isListening)
        XCTAssertEqual(helper.operations.suffix(2), ["stop", "release"])
    }

    func testWakeSignalsCannotUndoAnIndependentLockOrSleep() {
        var screen = ScreenActivity()
        screen.update(ScreenActivity.lock)
        screen.update(NSWorkspace.sessionDidResignActiveNotification)
        screen.update(NSWorkspace.willSleepNotification)
        screen.update(NSWorkspace.screensDidSleepNotification)
        screen.update(NSWorkspace.didWakeNotification)
        screen.update(NSWorkspace.sessionDidBecomeActiveNotification)
        XCTAssertTrue(screen.asleep && screen.locked)
        screen.update(NSWorkspace.screensDidWakeNotification)
        XCTAssertTrue(screen.locked)
        screen.update(ScreenActivity.unlock)
        XCTAssertFalse(screen.asleep || screen.locked)
    }

    func testLockCancelsTheConnectingMessageAndQueuedCorrection() async throws {
        let helper = Helper()
        let sling = try make(TestMicrophone(), helper, listen: false)
        var resume: CheckedContinuation<Void, Never>?
        helper.beforePost = { await withCheckedContinuation { resume = $0 } }
        sling.text = "First"
        sling.submit()
        for _ in 0..<100 where resume == nil { await Task.yield() }
        let pending = try XCTUnwrap(resume)
        sling.text = "Correction"
        sling.submit()
        sling.screen(locked: true)
        pending.resume()
        await sling.session.settled()
        XCTAssertEqual(helper.operations, ["live", "stop", "release"])
        XCTAssertFalse(sling.session.sending)
        sling.stop()
        await sling.session.settled()
    }

    func testOneStartWithAnImmediateCorrectionAndStopDuringCreation() async throws {
        for stop in [false, true] {
            let helper = Helper()
            helper.startsLive = true
            let sling = try make(TestMicrophone(), helper, listen: false)
            if stop { helper.pauseCreation = { [weak sling] in sling?.stop() } }
            sling.text = "First"
            sling.submit()
            sling.text = "Correction"
            sling.submit()
            await sling.session.settled()
            await sling.session.settled()
            XCTAssertEqual(helper.operations, ["start First", stop ? "cancel" : "interrupt Correction"])
            XCTAssertEqual(sling.session.live, !stop)
            sling.stop()
            await sling.session.settled()
        }
    }

    func testTypedAndSpokenTaskCancellationLeavesTheSessionAvailableUntilStop() async throws {
        let helper = Helper()
        let mic = TestMicrophone()
        let sling = try make(mic, helper)
        await mic.ready(sling.ear)
        sling.text = "Draft a note"
        sling.submit()
        await sling.session.settled()
        sling.show(nil, isStarting: true)
        sling.text = "Stop this task."
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(helper.operations, ["live", "send Draft a note", "stop"])
        mic.onSegment?("Wait", true)
        await sling.session.settled()
        XCTAssertEqual(helper.operations.suffix(2), ["stop", "stop"])
        XCTAssertTrue(mic.isListening && sling.active && sling.session.live)
        sling.show(nil)
        sling.text = "Stop recording tomorrow"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(helper.operations.last, "send Stop recording tomorrow")
        sling.text = "Stop."
        sling.submit()
        await sling.session.settled()
        XCTAssertFalse(sling.active || mic.isListening || sling.session.live)
        XCTAssertEqual(helper.operations.suffix(2), ["stop", "release"])
    }

    func testPreviousAppOnlyChangesWhenTheForegroundAppChanges() async throws {
        let helper = Helper(), mic = TestMicrophone()
        var openings = 0
        let sling = try make(mic, helper) { openings += 1 }
        await mic.ready(sling.ear)
        sling.focused(ProcessInfo.processInfo.processIdentifier)
        sling.focused(201)
        sling.focused(201)
        mic.onSegment?("Go back.", true)
        mic.pause(0.8)
        XCTAssertEqual(openings, 1)
        XCTAssertTrue(helper.operations.isEmpty)
        mic.onSegment?("Go back to high gravity.", true)
        mic.pause(0.8)
        XCTAssertEqual(openings, 2)
        mic.onSegment?("Go back one page in Chrome", true)
        mic.pause(0.8)
        await sling.session.settled()
        XCTAssertEqual(helper.operations.last, "send Go back one page in Chrome")
        sling.focused(202)
        mic.onSegment?("Go back.", true)
        mic.pause(0.8)
        await sling.session.settled()
        XCTAssertEqual(openings, 2)
        XCTAssertTrue(helper.operations.last?.hasSuffix(" Go back.") == true)
        sling.stop()
    }

    func testInstalledVocabularyStaysWithinTheApplicationFolders() throws {
        XCTAssertEqual(Slingshot.spokenNames(for: "Claude Duet"), ["Claude Duet", "Duet"])
        XCTAssertEqual(Slingshot.spokenNames(for: "Google Chrome"), ["Google Chrome", "Chrome"])
        XCTAssertEqual(Slingshot.spokenNames(for: "Google Chrome Canary"), ["Google Chrome Canary"])
        XCTAssertEqual(Slingshot.spokenNames(for: "Duet"), ["Duet"])
        let fm = FileManager.default
        let folder = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: folder) }
        for path in ["Halox.app", "Utilities/Calculator.app", "Utilities/More/Hidden.app", ".private/Private.app"] {
            try fm.createDirectory(at: folder.appendingPathComponent(path), withIntermediateDirectories: true)
        }
        XCTAssertEqual(Slingshot.applicationNames(in: [folder.path]).sorted(), ["Calculator", "Halox"])
    }

    func testFailedLiveStartCancelsItsTicketAndRestoresTheWords() async throws {
        let helper = Helper()
        helper.startsLive = true
        helper.fail = true
        let sling = try make(TestMicrophone(), helper, listen: false)
        sling.text = "Try"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(helper.operations, ["start Try", "cancel"])
        XCTAssertEqual(sling.text, "Try")
        XCTAssertFalse(sling.isWorking)
        sling.stop()
    }

    func testVoiceLossDoesNotEraseTypingOrSilentlyResend() async throws {
        let mic = TestMicrophone()
        let helper = Helper()
        let sling = try make(mic, helper)
        await mic.ready(sling.ear)
        sling.text = "Typed separately"
        mic.onSegment?("Open Notes", false)
        mic.onSegment?("", true)
        mic.pause(1)
        XCTAssertEqual(sling.drafts, ["Open Notes"])
        XCTAssertEqual(sling.text, "Typed separately")
        XCTAssertTrue(helper.operations.isEmpty)
        helper.fail = true
        mic.onSegment?("Open Maps", true)
        mic.pause(1)
        await sling.session.settled()
        XCTAssertEqual(sling.text, "Typed separately")
        XCTAssertEqual(sling.drafts, ["Open Notes", "Open Maps"])
        XCTAssertFalse(sling.isWorking)
        sling.openDraft("Open Notes")
        XCTAssertEqual(sling.text, "Open Notes")
        XCTAssertEqual(sling.drafts, ["Typed separately", "Open Maps"])
        XCTAssertEqual(helper.operations, ["live"])
        sling.stop()
        await sling.session.settled()
    }

    func testFailureWhileTypingKeepsBothDraftsUntilStop() async throws {
        for live in [false, true] {
            let helper = Helper()
            helper.startsLive = live
            helper.fail = true
            let sling = try make(TestMicrophone(), helper, listen: false)
            helper.pauseCreation = { [weak sling] in sling?.text = "Correction" }
            sling.text = "First"
            sling.submit()
            await sling.session.settled()
            XCTAssertEqual(sling.text, "Correction")
            XCTAssertEqual(sling.drafts, ["First"])
            let operations = helper.operations
            sling.openDraft("First")
            XCTAssertEqual(sling.text, "First")
            XCTAssertEqual(sling.drafts, ["Correction"])
            sling.openDraft("Correction")
            XCTAssertEqual(sling.text, "Correction")
            XCTAssertEqual(sling.drafts, ["First"])
            XCTAssertEqual(helper.operations, operations)
            if !live {
                sling.dismissDraft("First")
                XCTAssertTrue(sling.drafts.isEmpty)
                XCTAssertEqual(sling.text, "Correction")
            }
            sling.stop()
            await sling.session.settled()
            XCTAssertTrue(sling.drafts.isEmpty && sling.text.isEmpty)
        }
    }

    func testNoLateMessageOnStopDuringStart() async throws {
        for atGrant in [true, false] {
            let helper = Helper()
            let mic = TestMicrophone()
            let sling = try make(mic, helper)
            let stop = { [weak sling] in sling?.stop() }
            if atGrant { helper.pauseGrant = { stop() } }
            else { helper.pauseCreation = { stop() } }
            sling.text = "Start"
            sling.submit()
            await sling.session.settled()
            await sling.session.settled()
            XCTAssertFalse(sling.active)
            XCTAssertFalse(helper.operations.contains("send Start"))
            if atGrant { XCTAssertEqual(helper.operations.last, "release") }
        }
    }

    func testFailureAndOldHelperKeepModeButDoNotGiveUpPointer() async throws {
        let mic = TestMicrophone()
        let helper = Helper()
        let sling = try make(mic, helper)
        helper.available = false
        sling.text = "Start"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(helper.operations, ["live", "release"])
        XCTAssertEqual(sling.session.problem, Copy.Slingshot.needsUpdate)
        XCTAssertEqual(sling.text, "Start")
        helper.available = true
        helper.fail = true
        sling.text = "Try"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(sling.session.problem, "Try again")
        XCTAssertEqual(sling.text, "Try")
        XCTAssertFalse(sling.isWorking)
        helper.fail = false
        sling.text = "Again"
        sling.submit()
        await sling.session.settled()
        XCTAssertNil(sling.session.problem)
        XCTAssertEqual(helper.operations.last, "send Again")
        XCTAssertTrue(sling.active)
        sling.stop()
        await sling.session.settled()
    }

    func testStartMutedAndRemainMutedAfterUnlock() async throws {
        let mic = TestMicrophone()
        let helper = Helper()
        let sling = try make(mic, helper, listen: false)
        XCTAssertFalse(sling.ear.isOn)
        sling.toggleMic()
        for _ in 0..<100 where !mic.isListening { await Task.yield() }
        XCTAssertTrue(mic.isListening)
        sling.toggleMic()
        XCTAssertFalse(mic.isListening)
        sling.screen(locked: true)
        sling.screen(locked: false)
        XCTAssertFalse(sling.ear.isOn)
        sling.text = "Typed"
        sling.submit()
        await sling.session.settled()
        XCTAssertEqual(helper.operations, ["live", "send Typed"])
        sling.stop()
        await sling.session.settled()
    }

    func testSpeechCannotApproveSeriousStepsOrLastingRights() throws {
        for kind in ["app", "site", "files", "clipboard", "typing", "script", "step", "future"] {
            let question = try XCTUnwrap(ComputerQuestion(json: """
            {"kind":"\(kind)","title":"Use Notes?","choices":[{"decision":"approve_always","words":"Always"},
            {"decision":"approve_session","words":"Allow"},{"decision":"reject","words":"No"}]}
            """))
            for (tag, list) in Copy.Slingshot.spoken {
                let answer = Slingshot.spokenDecision(list.yes, question: question, language: tag)
                XCTAssertEqual(answer, kind == "app" ? .approveSession : nil)
                XCTAssertEqual(Slingshot.spokenDecision(list.no, question: question, language: tag), kind == "app" ? .reject : nil)
            }
            for text in ["Maybe", "Yes?", "Yes no", "Yes always", "Allow"] {
                XCTAssertNil(Slingshot.spokenDecision(text, question: question, language: "en"))
            }
        }
    }

    func testAgentSetupAndAnUnsentDraft() throws {
        let sling = try make(TestMicrophone(), Helper(), listen: false)
        defer { sling.stop() }
        let loading = ModelInfo(id: "local", displayName: "Harbor", state: .loading)
        XCTAssertNil(sling.setup)
        sling.app.setOverviewForTesting(models: [], agents: [])
        XCTAssertEqual(sling.setup, .choose)
        sling.app.setOverviewForTesting(models: [loading], agents: [])
        XCTAssertEqual(sling.setup, .loading(loading))
        sling.app.setOverviewForTesting(models: [ModelInfo(id: "local", displayName: "Harbor", loaded: true)], agents: [])
        XCTAssertNil(sling.setup)
        sling.text = "  "
        XCTAssertFalse(sling.canSend)
        sling.text = "Check the amount"
        XCTAssertTrue(sling.canSend)
        sling.show(nil, question: ApprovalRequest(id: "1", sessionID: "room", toolCallID: "2",
                   toolName: "app_press", summary: "Send?", argumentsJSON: "{}"))
        XCTAssertFalse(sling.canSend)
        sling.submit()
        XCTAssertEqual(sling.text, "Check the amount")
        XCTAssertFalse(sling.session.sending)
    }

    func testPreferencesAndStopKeys() throws {
        let defaults = try TestDefaults.make(in: self)
        let prefs = Preferences(defaults: defaults)
        XCTAssertTrue(prefs.listensSlingshot && prefs.readsSlingshot)
        prefs.listensSlingshot = false
        prefs.readsSlingshot = false
        let saved = Preferences(defaults: defaults)
        XCTAssertFalse(saved.listensSlingshot || saved.readsSlingshot)
        var keys = SlingshotEscape()
        for time in [0, 0.5, 2, 2.2] { XCTAssertFalse(keys.press(at: time, control: false)) }
        XCTAssertTrue(keys.press(at: 2.4, control: false))
        XCTAssertTrue(keys.press(at: 8, control: true))
    }

    func testReturningFromSystemSettingsRecoversMicrophone() async throws {
        let mic = TestMicrophone()
        mic.error = .microphoneDenied
        let sling = try make(mic, Helper(), listen: true)
        defer { sling.stop() }
        for _ in 0..<100 where sling.ear.error == nil { try await Task.sleep(for: .milliseconds(5)) }
        XCTAssertEqual(sling.ear.error, .microphoneDenied)
        XCTAssertFalse(mic.isListening)

        mic.error = nil
        NotificationCenter.default.post(name: NSApplication.didBecomeActiveNotification, object: nil)
        for _ in 0..<100 where !mic.isListening { try await Task.sleep(for: .milliseconds(5)) }
        XCTAssertTrue(mic.isListening)
        XCTAssertNil(sling.ear.error)
    }

    func testLookUntilReadyWaitsBeforeStartingMicClearsPollingErrorAndOpensSettingsOnFirstAllow() async throws {
        let port = 19541
        let config = URLSessionConfiguration.ephemeral
        config.protocolClasses = [SlingshotStubURLProtocol.self]
        let lock = NSLock()
        var getCalls = 0
        var askCalls = 0
        let missingJSON = Data("""
        {"is_there":true,"is_on":true,"asks":"each","text":"","permissions":[
            {"name":"accessibility","is_given":false,"is_needed":true,"title":"Accessibility","text":"Needed"}
        ]}
        """.utf8)
        let readyJSON = Data("""
        {"is_there":true,"is_on":true,"asks":"each","text":"","permissions":[
            {"name":"accessibility","is_given":true,"is_needed":true,"title":"Accessibility","text":"Needed"}
        ]}
        """.utf8)
        SlingshotStubURLProtocol.register(port: port) { request in
            lock.lock()
            defer { lock.unlock() }
            if request.url?.path == "/health" {
                return (200, Data(#"{"status":"ok","app":"Hypergravity","hostname":"Test","version":"1.0"}"#.utf8))
            }
            if request.url?.path == "/api/computer" {
                getCalls += 1
                if getCalls == 1 { return (503, Data(#"{"detail":"The hands stopped by itself."}"#.utf8)) }
                if getCalls == 2 { return (200, missingJSON) }
                return (200, readyJSON)
            }
            if request.url?.path == "/api/computer/permissions" {
                askCalls += 1
                return (200, missingJSON)
            }
            return (404, Data(#"{"detail":"Not found"}"#.utf8))
        }
        defer { SlingshotStubURLProtocol.unregister(port: port) }

        let preferences = Preferences(defaults: try TestDefaults.make(in: self))
        preferences.listensSlingshot = true
        let app = AppModel(preferences: preferences)
        app.setClientForTesting(APIClient(
            config: ConnectionConfig(macName: "Test", lanURL: "http://127.0.0.1:\(port)", token: "t"),
            urlSessionConfiguration: config
        ))
        let mic = TestMicrophone()
        var opened: [String] = []
        let sling = Slingshot(app: app, input: mic, service: Helper(), openPermission: { opened.append($0) }, now: { mic.time })
        defer { sling.stop() }

        sling.begin(connected: true)
        // Must wait for fetchComputerAbout() before starting mic while client != nil && about == nil.
        XCTAssertEqual(mic.starts, 0)

        // First poll fails with 503 and sets session.problem.
        for _ in 0..<200 where sling.session.problem == nil { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertNotNil(sling.session.problem)
        XCTAssertEqual(mic.starts, 0)

        // Second poll succeeds with missing accessibility and clears the stale polling error.
        for _ in 0..<200 where sling.about == nil { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertNil(sling.session.problem)
        XCTAssertNotNil(sling.missing)
        XCTAssertEqual(mic.starts, 0)

        // Very first click on Allow asks macOS and immediately opens System Settings if still !isGiven.
        let perm = try XCTUnwrap(sling.missing)
        sling.allow(perm)
        for _ in 0..<200 where opened.isEmpty { try await Task.sleep(for: .milliseconds(10)) }
        XCTAssertEqual(opened, ["accessibility"])
        lock.lock()
        let askedCount = askCalls
        lock.unlock()
        XCTAssertEqual(askedCount, 1)

        // Third poll returns ready and starts the microphone.
        for _ in 0..<200 where !mic.isListening { try await Task.sleep(for: .milliseconds(20)) }
        XCTAssertTrue(sling.ready)
        XCTAssertNil(sling.session.problem)
        XCTAssertTrue(mic.isListening)
    }

    func testThinkingLineAndLiveStatusBarReflectActiveWork() async throws {
        let reasoningMessage = ChatMessage(
            id: "r1", sessionID: "room", role: .assistant, content: "",
            reasoningContent: "<plan>\nFirst check the window.\n**Adjusting** `exposure` and contrast now"
        )
        XCTAssertEqual(Slingshot.thinkingLine(for: reasoningMessage), "Adjusting exposure and contrast now")

        let toolMessage = ChatMessage(
            id: "t1", sessionID: "room", role: .assistant, content: "",
            reasoningContent: "Checking controls",
            toolCalls: [ToolCallItem(id: "c1", name: "app_look", argumentsJSON: #"{"app":"Photos"}"#, status: .running)]
        )
        XCTAssertFalse(Slingshot.thinkingLine(for: toolMessage).isEmpty)
        XCTAssertNotEqual(Slingshot.thinkingLine(for: toolMessage), "Checking controls")

        let mic = TestMicrophone()
        let sling = try make(mic, Helper(), listen: false)
        defer { sling.stop() }
        let client = APIClient(config: ConnectionConfig(macName: "Example", lanURL: "http://127.0.0.1:1", token: "fixture"))
        let conversation = Conversation(id: "room", client: client, startedAt: nil)
        let socket = conversation.socket
        socket.setConnectedForTesting()
        sling.observe(conversation)

        socket.handleIncomingData(Data(#"{"type":"status","state":"thinking"}"#.utf8))
        socket.handleIncomingData(Data(#"{"type":"message_created","message":{"id":"m1","session_id":"room","role":"assistant","content":"","reasoning_content":"Looking at the image exposure"}}"#.utf8))
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertTrue(sling.working)
        XCTAssertEqual(sling.thinking, "Looking at the image exposure")

        // When action arrives from Computer, action takes precedence and thinking clears.
        socket.handleIncomingData(Data(#"{"type":"computer_changed","computer":{"live":true,"now":"Works in Photos"}}"#.utf8))
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertEqual(sling.action, "Works in Photos")
        XCTAssertEqual(sling.thinking, "")

        // Render live status bar in a real panel and verify its accessibility label.
        _ = NSApplication.shared
        sling.show(nil, isStarting: true, thinking: "Adjusting exposure and contrast")
        let host = NSHostingController(rootView: SlingshotView(sling: sling, still: true)
            .environment(sling.app).environment(sling.window).appLanguage()
            .environment(\.accessibilityEnabled, true))
        let panel = SlingshotPanel(contentViewController: host)
        defer { panel.contentViewController = nil }
        panel.setContentSize(host.view.fittingSize)
        host.view.layoutSubtreeIfNeeded()
        try await Task.sleep(for: .milliseconds(30))
        var labels: Set<String> = []
        var seen = Set<ObjectIdentifier>()
        func visit(_ item: AnyObject) {
            guard seen.insert(ObjectIdentifier(item)).inserted else { return }
            if let object = item as? NSObject {
                for key in ["accessibilityLabel", "accessibilityValue"] where object.responds(to: NSSelectorFromString(key)) {
                    let value = object.value(forKey: key)
                    if let label = (value as? NSAttributedString)?.string ?? value as? String, !label.isEmpty {
                        labels.insert(label)
                    }
                }
            }
            for child in item.accessibilityChildren?() ?? [] { visit(child as AnyObject) }
        }
        for item in host.view.accessibilityChildrenInNavigationOrder() ?? [] { visit(item) }
        XCTAssertTrue(labels.contains("Adjusting exposure and contrast"), "Found labels: \(labels)")
    }
}

extension SlingshotTests {
    private func draw(_ view: NSView) throws -> NSBitmapImageRep {
        view.layoutSubtreeIfNeeded()
        let size = view.bounds.size
        let image = try XCTUnwrap(NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: Int(size.width * 2),
            pixelsHigh: Int(size.height * 2), bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
            isPlanar: false, colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
        image.size = size
        view.cacheDisplay(in: view.bounds, to: image)
        return image
    }

    /// An unsupported AppKit view in ImageRenderer leaves a yellow line along the clip.
    private func checkRim(_ image: NSBitmapImageRep, file: StaticString = #filePath, line: UInt = #line) throws {
        let w = image.pixelsWide, h = image.pixelsHigh
        let corner = Int(2 * SlingshotPanel.radius) + 2
        var peak: CGFloat = 0
        for y in 0..<h {
            let dy = min(y, h - 1 - y)
            let width = dy < 2 ? w / 2 : (dy < corner ? corner : 2)
            for offset in 0..<width {
                for x in [offset, w - 1 - offset] {
                    let color = try XCTUnwrap(image.colorAt(x: x, y: y)?.usingColorSpace(.sRGB))
                    if min(offset, dy) >= 2 && color.alphaComponent == 1 { continue }
                    let yellow = min(color.redComponent, color.greenComponent) - color.blueComponent
                    peak = max(peak, yellow * color.alphaComponent)
                }
            }
        }
        XCTAssertLessThanOrEqual(peak * 255, 3, "Yellow at the panel edge", file: file, line: line)
    }

    func testRealPanelHasNoPaintBehindTheCorners() async throws {
        _ = NSApplication.shared
        let sling = try make(TestMicrophone(), Helper(), listen: false)
        let panel = sling.makePanel()
        let view = try XCTUnwrap(panel.contentView)
        defer { panel.contentViewController = nil; sling.stop() }
        XCTAssertTrue(panel.styleMask.contains(.nonactivatingPanel))
        XCTAssertTrue(panel.becomesKeyOnlyIfNeeded)
        XCTAssertTrue(panel.hasShadow)
        var heights = Set<Int>()
        for count in [0, 3, 20] {
            sling.show(nil, messages: (0..<count).map { index in
                ChatMessage(id: String(index), sessionID: "panel", role: index.isMultiple(of: 2) ? .user : .assistant,
                            content: "Turn number \(index)")
            })
            await Task.yield()
            panel.setContentSize(view.fittingSize)
            view.layoutSubtreeIfNeeded()
            try await Task.sleep(for: .milliseconds(40))
            XCTAssertFalse(panel.isVisible)
            XCTAssertFalse(panel.isOpaque)
            XCTAssertEqual(panel.backgroundColor.alphaComponent, 0)
            XCTAssertEqual(view.layer?.cornerRadius, 26)
            let image = try draw(view)
            try checkRim(image)
            if let path = ProcessInfo.processInfo.environment["X_SLINGSHOT_PANELS"] {
                let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
                try data.write(to: URL(fileURLWithPath: path).appending(path: "panel-\(count).png"))
            }
            heights.insert(image.pixelsHigh)
            XCTAssertEqual(image.pixelsHigh, Int(panel.frame.height * 2))
            XCTAssertEqual(image.pixelsWide, 680)
            for x in [0, image.pixelsWide - 1] {
                for y in [0, image.pixelsHigh - 1] {
                    XCTAssertEqual(try XCTUnwrap(image.colorAt(x: x, y: y)).alphaComponent, 0)
                }
            }
            XCTAssertGreaterThan(try XCTUnwrap(image.colorAt(x: 340, y: image.pixelsHigh / 2)).alphaComponent, 0.95)
        }
        XCTAssertEqual(heights.count, 3)
    }

    func testStopIsNamedAndReachableAtTheLargestTypeSize() async throws {
        _ = NSApplication.shared
        let sling = try make(TestMicrophone(), Helper(), listen: false)
        let screen = NSRect(x: 0, y: 0, width: 360, height: 380)
        sling.app.setOverviewForTesting(models: [], agents: [AgentInfo(id: "codex", name: "Codex", state: .ready)])
        sling.size(in: screen)
        sling.show(nil, messages: (0..<80).map { index in
            ChatMessage(id: String(index), sessionID: "panel", role: .assistant, content: "Line \(index)")
        })
        let host = NSHostingController(rootView: SlingshotView(sling: sling)
            .environment(sling.app).environment(sling.window).appLanguage()
            .environment(\.accessibilityEnabled, true).dynamicTypeSize(.accessibility5))
        let panel = SlingshotPanel(contentViewController: host)
        defer { panel.contentViewController = nil; sling.stop() }
        panel.setContentSize(host.view.fittingSize)
        host.view.layoutSubtreeIfNeeded()
        try await Task.sleep(for: .milliseconds(40))
        XCTAssertFalse(panel.isVisible)
        XCTAssertLessThanOrEqual(panel.frame.height, screen.height)
        XCTAssertLessThanOrEqual(panel.frame.width, screen.width)
        var seen = Set<ObjectIdentifier>()
        var buttons: [String: CGRect] = [:]
        func visit(_ item: AnyObject) {
            guard seen.insert(ObjectIdentifier(item)).inserted else { return }
            if item.accessibilityRole?() == .button, let node = item as? NSAccessibilityElementProtocol,
               let object = item as? NSObject {
                for key in ["accessibilityLabel", "accessibilityTitle"] where object.responds(to: NSSelectorFromString(key)) {
                    let value = object.value(forKey: key)
                    if let label = (value as? NSAttributedString)?.string ?? value as? String, !label.isEmpty {
                        buttons[label] = node.accessibilityFrame()
                    }
                }
            }
            for child in item.accessibilityChildren?() ?? [] { visit(child as AnyObject) }
        }
        for item in host.view.accessibilityChildrenInNavigationOrder() ?? [] { visit(item) }
        for name in [Copy.Slingshot.stop, Copy.Slingshot.micOn, Copy.Box.worker] {
            let frame = try XCTUnwrap(buttons[name], name)
            XCTAssertGreaterThanOrEqual(frame.height, 44)
            XCTAssertGreaterThanOrEqual(frame.width, 44)
            XCTAssertTrue(panel.frame.insetBy(dx: -1, dy: -1).contains(frame))
        }
    }

    func testReviewKeepsTheQuestionAndChoicesOnScreen() async throws {
        _ = NSApplication.shared
        let host = NSHostingController(rootView: Driver.slingshot(.smallSend, still: false, narrow: true)
            .environment(\.accessibilityEnabled, true))
        let panel = SlingshotPanel(contentViewController: host)
        defer { panel.contentViewController = nil }
        panel.setContentSize(host.view.fittingSize)
        host.view.layoutSubtreeIfNeeded()
        try await Task.sleep(for: .milliseconds(50))
        XCTAssertFalse(panel.isVisible)
        XCTAssertLessThanOrEqual(panel.frame.height, 380)
        XCTAssertEqual(panel.frame.width, 300)
        var frames: [String: CGRect] = [:]
        var seen = Set<ObjectIdentifier>()
        func visit(_ item: AnyObject) {
            guard seen.insert(ObjectIdentifier(item)).inserted else { return }
            if let node = item as? NSAccessibilityElementProtocol, let object = item as? NSObject {
                for key in ["accessibilityLabel", "accessibilityTitle", "accessibilityValue"]
                    where object.responds(to: NSSelectorFromString(key)) {
                    let value = object.value(forKey: key)
                    if let label = (value as? NSAttributedString)?.string ?? value as? String {
                        frames[label] = node.accessibilityFrame()
                    }
                }
            }
            for child in item.accessibilityChildren?() ?? [] { visit(child as AnyObject) }
        }
        for item in host.view.accessibilityChildrenInNavigationOrder() ?? [] { visit(item) }
        for label in ["Press Send in Mail?", "Go ahead", "Don't", Copy.Slingshot.stop] {
            let frame = try XCTUnwrap(frames[label], label)
            XCTAssertFalse(frame.isEmpty)
            XCTAssertTrue(panel.frame.insetBy(dx: -1, dy: -1).contains(frame), label)
        }
        XCTAssertEqual(ImageRenderer(content: Driver.slingshot(.smallSend)).cgImage?.width, 340)
    }

    func testPanelStaysInTheVisibleFrame() {
        let screen = NSRect(x: -640, y: 25, width: 640, height: 380)
        let size = NSSize(width: 340, height: 340)
        for point in [NSPoint.zero, NSPoint(x: 600, y: 600), NSPoint(x: -800, y: -400)] {
            let origin = Slingshot.fit(point, size: size, in: screen)
            XCTAssertTrue(screen.contains(NSRect(origin: origin, size: size)))
        }
    }

    func testPanelWhenStarting() async throws {
        guard let path = ProcessInfo.processInfo.environment["X_SLINGSHOT_PANELS"] else { return }
        try PictureBookTests.registerFonts()
        let disk = try OpeningDisk()
        BlackHoleView.bookPicture = { _, size in
            do { return try disk.picture(Int(size * 2)).resizable() }
            catch { XCTFail(String(describing: error)); return Image(systemName: "xmark") }
        }
        defer { BlackHoleView.bookPicture = nil }
        let model = ModelInfo(id: "local", displayName: "Harbor 14B", state: .loading, progress: 0.42)
        let agent = AgentInfo(id: "codex", name: "Codex", state: .ready)
        for large in [false, true] {
            for state in ["empty", "loading", "denied", "ready", "reply", "settings", "drafts"] {
                let mic = TestMicrophone()
                if state == "denied" { mic.error = .microphoneDenied }
                let helper = Helper()
                let sling = try make(mic, helper, listen: state == "denied")
                defer { sling.stop() }
                sling.app.setOverviewForTesting(models: state == "loading" ? [model] : [],
                    agents: ["empty", "loading"].contains(state) ? [] : [agent])
                if state == "denied" {
                    for _ in 0..<100 where sling.ear.error == nil { try await Task.sleep(for: .milliseconds(5)) }
                    sling.session.problem = "Couldn’t start the session. Try again."
                }
                if state == "reply" {
                    let reply = String(repeating: "TrackingNumber", count: 90) + "\nThe last receipt arrived."
                    sling.show(nil, messages: [ChatMessage(id: "1", sessionID: "room", role: .assistant, content: reply)])
                }
                if state == "drafts" {
                    helper.fail = true
                    helper.startsLive = true
                    helper.pauseCreation = { [weak sling] in sling?.text = "Use the later date" }
                    sling.text = "Look up the calendar invite."
                    sling.submit()
                    await sling.session.settled()
                    XCTAssertEqual(sling.text, "Use the later date")
                }
                sling.app.preferences.hasSlingshot = true
                let page = Group {
                    if state == "settings" {
                        SlingshotSettings().padding(28).frame(width: 609).background(HG.background)
                    } else {
                        SlingshotView(sling: sling)
                    }
                }.environment(sling.app).environment(sling.window).environment(\.colorScheme, .dark).environment(\.displayScale, 2)
                    .dynamicTypeSize(large ? .accessibility5 : .large)
                let view = NSHostingView(rootView: page)
                view.appearance = NSAppearance(named: .darkAqua)
                view.frame.size = view.fittingSize
                view.layoutSubtreeIfNeeded()
                if state == "drafts" {
                    // The text field reports its wrapped height after layout.
                    try await Task.sleep(for: .milliseconds(40))
                    view.frame.size = view.fittingSize
                    view.layoutSubtreeIfNeeded()
                }
                let image = try draw(view)
                XCTAssertLessThanOrEqual(image.pixelsHigh, 1120)
                let name = state + (large ? "-large" : "") + ".png"
                let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
                try data.write(to: URL(fileURLWithPath: path).appending(path: name))
            }
        }
    }

    func testSideChatPictures() async throws {
        guard let path = ProcessInfo.processInfo.environment["X_SLINGSHOT_PICTURES"] else { return }
        try PictureBookTests.registerFonts()
        let disk = try OpeningDisk()
        BlackHoleView.bookPicture = { _, size in
            do { return try disk.picture(Int(size * 2)).resizable() }
            catch { XCTFail(String(describing: error)); return Image(systemName: "xmark") }
        }
        defer { BlackHoleView.bookPicture = nil }
        for scene in Driver.SideChat.allCases {
            let renderer = ImageRenderer(content: Driver.slingshot(scene).environment(\.displayScale, 2))
            renderer.scale = 2
            let image = NSBitmapImageRep(cgImage: try XCTUnwrap(renderer.cgImage))
            XCTAssertEqual(image.pixelsWide, 680)
            XCTAssertLessThanOrEqual(image.pixelsHigh, 1120)
            try checkRim(image)
            let data = try XCTUnwrap(image.representation(using: .png, properties: [:]))
            try data.write(to: URL(fileURLWithPath: path).appending(path: scene.rawValue + ".png"))
        }
    }

    func testStrictFailureStopsTheSessionAndExplainsWhy() async throws {
        let helper = Helper()
        let sling = try make(TestMicrophone(), helper, listen: false)
        sling.text = "Open Notes"
        sling.submit()
        await sling.session.settled()
        helper.fail = true
        sling.toggleStrict()
        await sling.session.settled()
        XCTAssertFalse(sling.session.live)
        XCTAssertEqual(sling.session.problem, "Try again")
        XCTAssertTrue(helper.operations.contains("release"))
        XCTAssertTrue(sling.isStrict)
        sling.stop()
    }

    func testStrictToggleAndMuteControlOnSlingshot() async throws {
        let helper = Helper()
        let mic = TestMicrophone()
        let output = SpeakingMacTests.FakeSpeechOutput()
        let preferences = Preferences(defaults: try TestDefaults.make(in: self))
        let app = AppModel(preferences: preferences)
        let sling = Slingshot(app: app, input: mic, service: helper, playback: SpeechPlayback(output: output), now: { mic.time })

        // Proactive mode is the default (Strict off), sound is on by default.
        XCTAssertFalse(sling.isStrict)
        XCTAssertFalse(sling.isMuted)

        sling.begin(connected: true)
        await mic.ready(sling.ear)
        sling.text = "Open Notes"
        sling.submit()
        await sling.session.settled()

        // Toggling Strict persists preference and notifies active live session immediately.
        sling.toggleStrict()
        XCTAssertTrue(sling.isStrict)
        XCTAssertTrue(preferences.slingshotStrict)
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertTrue(helper.operations.contains("strict true"))

        sling.toggleStrict()
        XCTAssertFalse(sling.isStrict)
        try await Task.sleep(for: .milliseconds(30))
        XCTAssertTrue(helper.operations.contains("strict false"))

        // Toggling Mute disables read-aloud immediately and refreshes mic audio mode when idle.
        let startsBeforeMute = mic.starts
        sling.toggleMute()
        XCTAssertTrue(sling.isMuted)
        XCTAssertFalse(preferences.readsSlingshot)
        for _ in 0..<100 where mic.starts == startsBeforeMute { try? await Task.sleep(for: .milliseconds(5)) }
        XCTAssertGreaterThan(mic.starts, startsBeforeMute)

        // ComputerFront encodes strict only when live and explicitly provided.
        let strictFront = try JSONEncoder().encode(ComputerFront(app: "", live: true, strict: false))
        let strictObj = try XCTUnwrap(JSONSerialization.jsonObject(with: strictFront) as? [String: Any])
        XCTAssertEqual(strictObj["live"] as? Bool, true)
        XCTAssertEqual(strictObj["strict"] as? Bool, false)

        sling.stop()
        await sling.session.settled()
    }
}

private final class SlingshotStubURLProtocol: URLProtocol, @unchecked Sendable {
    nonisolated(unsafe) private static var handlers: [Int: (URLRequest) -> (Int, Data)] = [:]
    private static let lock = NSLock()

    static func register(port: Int, handler: @escaping (URLRequest) -> (Int, Data)) {
        lock.lock()
        handlers[port] = handler
        lock.unlock()
    }

    static func unregister(port: Int) {
        lock.lock()
        handlers.removeValue(forKey: port)
        lock.unlock()
    }

    override class func canInit(with request: URLRequest) -> Bool { true }
    override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }

    override func startLoading() {
        guard let url = request.url, let port = url.port else {
            client?.urlProtocol(self, didFailWithError: URLError(.badURL))
            return
        }
        Self.lock.lock()
        let handler = Self.handlers[port]
        Self.lock.unlock()
        guard let handler else {
            client?.urlProtocol(self, didFailWithError: URLError(.cannotConnectToHost))
            return
        }
        let (status, data) = handler(request)
        let response = HTTPURLResponse(url: url, statusCode: status, httpVersion: "HTTP/1.1", headerFields: ["Content-Type": "application/json"])!
        client?.urlProtocol(self, didReceive: response, cacheStoragePolicy: .notAllowed)
        client?.urlProtocol(self, didLoad: data)
        client?.urlProtocolDidFinishLoading(self)
    }

    override func stopLoading() {}
}
