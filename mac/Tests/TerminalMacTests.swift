import XCTest

@MainActor
final class TerminalMacTests: XCTestCase {
    func testFoldingHistoryKeepsSelectedOutputAndLiveShell() {
        let terminal = MacTerminal()
        terminal.drawer.tabs.add(TerminalTab(id: "shell"))
        for index in 1...12 {
            terminal.drawer.tabs.add(TerminalTab(id: String(index), status: .history))
        }
        terminal.drawer.isLoadingSaved = true
        terminal.select("1")
        XCTAssertFalse(terminal.drawer.isLoadingSaved)
        let visible = terminal.drawer.tabs.visibleTabs().map(\.id)
        XCTAssertTrue(visible.contains("1"))
        XCTAssertTrue(visible.contains("shell"))
        XCTAssertTrue(visible.contains("12"))
        XCTAssertEqual(visible.count, TerminalTabs.foldThreshold)
    }

    func testClosingATerminalAsksThroughTheClient() {
        let question = Sure.draft(method: "DELETE", path: "/api/terminals/shell", body: Data("{}".utf8))
        XCTAssertEqual(question?.action, Copy.Sure.terminal)
    }

    func testDrawerKeyAndTabLifetime() {
        XCTAssertEqual(AppCommand.terminal.shortcut.key, "`")
        XCTAssertEqual(AppCommand.terminal.shortcut.modifiers, [.control])
        let terminal = MacTerminal()
        terminal.toggle()
        terminal.drawer.tabs.add(TerminalTab(id: "one"))
        terminal.receive(.ready(isHistory: false), id: "one")
        XCTAssertFalse(terminal.drawer.isReadOnly)
        terminal.receive(.output(Data("abc".utf8)), id: "one")
        terminal.selection = "abc"
        terminal.drawer.tabs.add(TerminalTab(id: "two"), select: false)
        terminal.select("two")
        terminal.receive(.output(Data("late".utf8)), id: "one")
        XCTAssertTrue(terminal.drawer.output.isEmpty)
        XCTAssertNil(terminal.selection)
        terminal.receive(.ready(isHistory: true), id: "two")
        XCTAssertTrue(terminal.drawer.isReadOnly)
        terminal.receive(.exit(code: 3), id: "two")
        XCTAssertEqual(terminal.drawer.tabs.selectedTab?.exitCode, 3)
        terminal.toggle()
        XCTAssertFalse(terminal.visible)
        XCTAssertEqual(terminal.drawer.tabs.activeCount, 1)
    }

    func testSocketSendsOnlyToSelectedTabAndDetaches() async throws {
        let terminal = MacTerminal()
        terminal.toggle()
        terminal.drawer.tabs.add(TerminalTab(id: "one"))
        let (stream, feed) = AsyncThrowingStream<Data, any Error>.makeStream()
        let (sent, sink) = AsyncStream<Data>.makeStream()
        let line = TerminalSocket(terminalID: "one") { _ in
            TerminalLine(received: stream, send: { sink.yield($0) }, close: { feed.finish(); sink.finish() })
        }
        let reader = Task { await terminal.attach(line) }
        defer { reader.cancel() }
        feed.yield(try TerminalServerFrame.ready(isHistory: false).encodeData())
        feed.yield(try TerminalServerFrame.output(Data([65])).encodeData())
        for _ in 0..<100 where terminal.drawer.output.isEmpty {
            try await Task.sleep(for: .milliseconds(10))
        }
        XCTAssertEqual(terminal.drawer.output, Data([65]))
        terminal.send(.input("wrong tab"), tab: "two")
        terminal.send(.resize(cols: 90, rows: 20), tab: "one")
        terminal.send(.input("pwd"), tab: "one")
        let received = Task {
            var frames: [TerminalClientFrame] = []
            for await data in sent {
                frames.append(try TerminalClientFrame.decode(data))
                if frames.count == 2 { break }
            }
            return frames
        }
        let timeout = Task {
            try await Task.sleep(for: .seconds(2))
            sink.finish()
        }
        defer { timeout.cancel() }
        let frames = try await received.value
        XCTAssertEqual(frames, [.resize(cols: 90, rows: 20), .input("pwd")])
        terminal.toggle()
        reader.cancel()
        await reader.value
        let state = await line.currentState()
        XCTAssertEqual(state, .disconnected)
        XCTAssertEqual(terminal.drawer.tabs.activeCount, 1)
    }

    func testBoundedReplayAndDisconnect() {
        let terminal = MacTerminal()
        terminal.drawer.tabs.add(TerminalTab(id: "one"))
        terminal.receive(.output(Data(repeating: 65, count: 2 * 1024 * 1024)), id: "one")
        terminal.receive(.output(Data([66])), id: "one")
        XCTAssertEqual(terminal.drawer.outputOffset, 1)
        XCTAssertEqual(terminal.drawer.output.last, 66)
        terminal.receive(.state(.disconnected), id: "one")
        XCTAssertTrue(terminal.drawer.isDisconnected)
        XCTAssertEqual(terminal.drawer.output.count, 2 * 1024 * 1024)
    }

    func testApprovalIsBoundToReviewedText() throws {
        let raw = #"{"pending_commands":[{"command":"echo 'a  b'","trust_hash":"abc"}],"copy_path":"/copy","state":"ready"}"#
        let status = try JSONDecoder().decode(SetupStatus.self, from: Data(raw.utf8))
        XCTAssertEqual(status.copyPath, "/copy")
        XCTAssertEqual(status.pending?.first?.command, "echo 'a  b'")
        XCTAssertEqual(status.pending?.first?.trustHash, "abc")
        let terminal = MacTerminal()
        let action = ProjectAction(id: "a", name: "build", command: "make", trustHash: "new")
        terminal.actions = .init(actions: [action])
        XCTAssertFalse(terminal.pick("/build later"))
        XCTAssertTrue(terminal.pick("/build"))
        XCTAssertEqual(terminal.choice?.trustGate(approvedHash: "old"), .confirm(trustHash: "new"))
        terminal.actions = .init(actions: [ProjectAction(id: "b", name: "Stop", command: "make")])
        XCTAssertFalse(terminal.pick("/stop"))
        XCTAssertTrue(terminal.pick("/stop-2"))
        terminal.actions = .init(actions: [action, action])
        XCTAssertFalse(terminal.pick("/build"))
    }
}
