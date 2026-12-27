import CryptoKit
import Foundation
import Testing
@testable import Shared

struct TerminalWorkTests {
    // MARK: - Models and kind decoding

    @Test func terminalTabDecodesKindlyAndTruncatesTitles() throws {
        let full = try Made.decode(TerminalTab.self, [
            "id": "term-1",
            "session_id": "s1",
            "title": "development-server-long-name",
            "cwd": "/Users/sam/harbor-api-3f2a1c",
            "status": "running",
            "exit_code": NSNull(),
            "port": 5173,
            "is_history": false,
            "cols": 120,
            "rows": 32,
        ])
        #expect(full.isLive)
        #expect(!full.isEnded)
        #expect(full.displayTitle().count == 18)
        #expect(full.displayTitle().hasSuffix("…"))
        #expect(full.tabLabel(index: 2) == "2 development-serve… (5173)")

        let older = try Made.decode(TerminalTab.self, [
            "id": "term-2",
            "status": "future_state",
            "is_history": true,
            "cols": 0,
            "rows": -5,
        ])
        #expect(older.status == .unknown)
        #expect(!older.isLive)
        #expect(older.isEnded)
        #expect(older.cols == 1)
        #expect(older.rows == 1)
        #expect(older.displayTitle() == "shell")
    }

    @Test func terminalTabsTrackSelectionCapAndHistoryFolding() {
        var tabs = TerminalTabs()
        for i in 1...12 {
            tabs.add(TerminalTab(id: "live-\(i)", title: "zsh", status: .running))
        }
        #expect(tabs.activeCount == 12)
        #expect(!tabs.canOpenNewTab)
        #expect(tabs.selectedID == "live-12")
        #expect(tabs.needsCloseConfirmation(id: "live-1"))

        tabs.markExited(id: "live-1", code: 0)
        #expect(tabs.activeCount == 11)
        #expect(tabs.canOpenNewTab)
        #expect(!tabs.needsCloseConfirmation(id: "live-1"))

        var mixed = TerminalTabs()
        for i in 1...10 {
            mixed.add(TerminalTab(id: "hist-\(i)", title: "old-\(i)", status: .history, isHistory: true), select: false)
        }
        mixed.add(TerminalTab(id: "cur-1", title: "zsh", status: .running))
        let visible = mixed.visibleTabs(showAllHistory: false)
        #expect(visible.count == 8)
        #expect(visible.contains(where: { $0.id == "cur-1" }))
        #expect(visible.contains(where: { $0.id == "hist-10" }))
        #expect(!visible.contains(where: { $0.id == "hist-1" }))
        #expect(mixed.hiddenHistoryCount(showAllHistory: false) == 3)
        #expect(mixed.visibleTabs(showAllHistory: true).count == 11)

        mixed.remove(id: "cur-1")
        #expect(mixed.selectedID == "hist-10")
    }

    @Test func terminalSocketPathsEncodeSegmentsAndRejectSeparators() throws {
        #expect(try TerminalPath.terminalSocket("term-1") == "/ws/terminal/term-1")
        #expect(try TerminalPath.terminalSocket("term 1") == "/ws/terminal/term%201")
        #expect(try TerminalPath.terminalSocket("a?x=1") == "/ws/terminal/a%3Fx%3D1")
        #expect(try TerminalPath.terminalSocket("a#x") == "/ws/terminal/a%23x")
        #expect(try TerminalPath.terminalSocket("term-é") == "/ws/terminal/term-%C3%A9")
        #expect(try TerminalPath.terminalSocket("a%2Fb") == "/ws/terminal/a%252Fb")

        for invalid in ["", ".", "..", "a/b", "a\\b"] {
            #expect(throws: APIError.self) {
                _ = try TerminalPath.terminalSocket(invalid)
            }
        }
    }

    @Test func terminalFramesRoundTripBase64JSONAndIgnoreUnknownServerTypes() throws {
        let rawInput = Data([0x1b, 0x5b, 0x41, 0x03])
        let inputData = try TerminalClientFrame.input(rawInput).encodeData()
        let inputObject = try JSONSerialization.jsonObject(with: inputData) as? [String: Any]
        #expect(inputObject?["type"] as? String == "input")
        #expect(inputObject?["data"] as? String == rawInput.base64EncodedString())
        #expect(try TerminalClientFrame.decode(inputData) == .input(rawInput))

        let resizeData = try TerminalClientFrame.resize(cols: 120, rows: 32).encodeData()
        let resizeObject = try JSONSerialization.jsonObject(with: resizeData) as? [String: Any]
        #expect(resizeObject?["type"] as? String == "resize")
        #expect(resizeObject?["cols"] as? Int == 120)
        #expect(resizeObject?["rows"] as? Int == 32)
        #expect(try TerminalClientFrame.decode(resizeData) == .resize(cols: 120, rows: 32))

        let outBytes = Data("VITE v6.1.0\r\n".utf8)
        let outJSON = Data("{\"type\":\"output\",\"data\":\"\(outBytes.base64EncodedString())\"}".utf8)
        #expect(TerminalServerFrame.decode(outJSON) == .output(outBytes))
        #expect(TerminalServerFrame.decode(Data("{\"type\":\"ready\",\"is_history\":true}".utf8)) == .ready(isHistory: true))
        #expect(TerminalServerFrame.decode(Data("{\"type\":\"exit\",\"code\":0}".utf8)) == .exit(code: 0))
        #expect(TerminalServerFrame.decode(Data("{\"type\":\"future_event\"}".utf8)) == .unknown(type: "future_event"))
        #expect(TerminalServerFrame.decode(Data("{\"type\":\"output\",\"data\":\"%%%not-base64%%%\"}".utf8)) == nil)
    }

    @Test func terminalSocketCarriesBase64JSONAndVerifiesOpenPathOverMacChannel() async throws {
        let server = FakeMacTerminalServer()
        let channel = MacChannel(keys: server.makePhoneKeys(), about: ["name": "iPhone", "model": "iPhone17,1", "app": "1.0"]) {
            server.makeLine()
        }
        let socket = TerminalSocket(terminalID: "term-é") { path in
            try await TerminalSocket.openChannel(channel, path: path, timeout: 5)
        }
        let stream = await socket.events()
        let waitReady = Task {
            for await event in stream {
                if case .ready(isHistory: false) = event { return }
            }
        }

        await socket.connect()
        #expect(await server.openedPaths() == ["/ws/terminal/term-%C3%A9"])

        // Input must be rejected while still waiting for ready.
        do {
            try await socket.sendInput("early\n")
            Issue.record("Expected input while connecting to be rejected")
        } catch let error as APIError {
            #expect(error.statusCode == nil)
        }

        try await socket.sendResize(cols: 120, rows: 32)
        await server.push(Data("{\"type\":\"ready\",\"is_history\":false}".utf8))
        await waitReady.value

        try await socket.sendInput("echo hi\n")
        await server.waitForTwoFrames()

        let received = await server.receivedPayloads()
        #expect(received.count == 2)
        #expect(try TerminalClientFrame.decode(received[0]) == .resize(cols: 120, rows: 32))
        #expect(try TerminalClientFrame.decode(received[1]) == .input(Data("echo hi\n".utf8)))

        let waitExit = Task { () -> [TerminalSocketEvent] in
            var seen: [TerminalSocketEvent] = []
            for await event in stream {
                seen.append(event)
                if case .exit = event { break }
            }
            return seen
        }
        await server.push(Data("{\"type\":\"output\",\"data\":\"\(Data("hi\n".utf8).base64EncodedString())\"}".utf8))
        await server.push(Data("{\"type\":\"exit\",\"code\":0}".utf8))
        let exitEvents = await waitExit.value
        #expect(exitEvents.contains(.output(Data("hi\n".utf8))))
        #expect(exitEvents.contains(.exit(code: 0)))
        #expect(await socket.currentState() == .exited(code: 0))

        // Post-exit frames must not overwrite exited state.
        await server.push(Data("{\"type\":\"ready\",\"is_history\":false}".utf8))
        await server.push(Data("{\"type\":\"output\",\"data\":\"\(Data("late\n".utf8).base64EncodedString())\"}".utf8))
        await Task.yield()
        #expect(await socket.currentState() == .exited(code: 0))
    }

    @Test func terminalSocketRejectsNonASCIIPathEarlyAndHandlesHistoryAndCloseCodes() async throws {
        let dummyServer = FakeMacTerminalServer()
        let dummyChannel = MacChannel(keys: dummyServer.makePhoneKeys(), about: ["name": "iPhone"]) {
            dummyServer.makeLine()
        }
        do {
            _ = try await TerminalSocket.openChannel(dummyChannel, path: "/ws/terminal/term-é", timeout: 5)
            Issue.record("Expected non-ASCII openChannel path to be rejected")
        } catch let error as APIError {
            if case .invalidURL = error {
                // Expected.
            } else {
                Issue.record("Expected invalidURL, got \(error)")
            }
        }
        #expect(await dummyServer.openedPaths().isEmpty)

        let deniedServer = FakeMacTerminalServer(closeImmediatelyWithCode: 4403, reason: "Terminal access isn’t enabled for this device.")
        let deniedChannel = MacChannel(keys: deniedServer.makePhoneKeys(), about: ["name": "iPhone"]) {
            deniedServer.makeLine()
        }
        let deniedSocket = TerminalSocket(terminalID: "t1") { path in
            try await TerminalSocket.openChannel(deniedChannel, path: path, timeout: 5)
        }
        await deniedSocket.connect()
        #expect(await deniedSocket.currentState() == .phoneNotAllowed("Terminal access isn’t enabled for this device."))
        #expect(await deniedServer.openedPaths() == ["/ws/terminal/t1"])

        let missingRouteServer = FakeMacTerminalServer(closeImmediatelyWithCode: 4404, reason: "Not Found")
        let missingRouteChannel = MacChannel(keys: missingRouteServer.makePhoneKeys(), about: ["name": "iPhone"]) {
            missingRouteServer.makeLine()
        }
        let missingRouteSocket = TerminalSocket(terminalID: "t1") { path in
            try await TerminalSocket.openChannel(missingRouteChannel, path: path, timeout: 5)
        }
        await missingRouteSocket.connect()
        #expect(await missingRouteSocket.currentState() == .unavailable)

        let missingTermServer = FakeMacTerminalServer(closeImmediatelyWithCode: 4404, reason: "Terminal not found")
        let missingTermChannel = MacChannel(keys: missingTermServer.makePhoneKeys(), about: ["name": "iPhone"]) {
            missingTermServer.makeLine()
        }
        let missingTermSocket = TerminalSocket(terminalID: "t1") { path in
            try await TerminalSocket.openChannel(missingTermChannel, path: path, timeout: 5)
        }
        await missingTermSocket.connect()
        #expect(await missingTermSocket.currentState() == .failed("Terminal not found"))

        // Early output before ready(isHistory: true) must keep state .connecting until ready arrives.
        let historyServer = FakeMacTerminalServer()
        let historyChannel = MacChannel(keys: historyServer.makePhoneKeys(), about: ["name": "iPhone"]) {
            historyServer.makeLine()
        }
        let historySocket = TerminalSocket(terminalID: "t2") { path in
            try await TerminalSocket.openChannel(historyChannel, path: path, timeout: 5)
        }
        let historyStream = await historySocket.events()
        let waitEarlyOutput = Task {
            for await event in historyStream {
                if case .output = event { return }
            }
        }
        await historySocket.connect()
        await historyServer.push(Data("{\"type\":\"output\",\"data\":\"\(Data("saved".utf8).base64EncodedString())\"}".utf8))
        await waitEarlyOutput.value
        #expect(await historySocket.currentState() == .connecting)

        let waitReady = Task {
            for await event in historyStream {
                if case .ready(isHistory: true) = event { return }
            }
        }
        await historyServer.push(Data("{\"type\":\"ready\",\"is_history\":true}".utf8))
        await waitReady.value
        #expect(await historySocket.currentState() == .connected(isHistory: true))
        do {
            try await historySocket.sendInput("ls\n")
            Issue.record("Expected history terminal to refuse input")
        } catch let error as APIError {
            #expect(error.statusCode == 409)
        }

        // Clean closes (1000 and 1001) without an exit frame must report .disconnected.
        for code in [1000, 1001] {
            let cleanServer = FakeMacTerminalServer()
            let cleanChannel = MacChannel(keys: cleanServer.makePhoneKeys(), about: ["name": "iPhone"]) {
                cleanServer.makeLine()
            }
            let cleanSocket = TerminalSocket(terminalID: "t-clean") { path in
                try await TerminalSocket.openChannel(cleanChannel, path: path, timeout: 5)
            }
            let cleanStream = await cleanSocket.events()
            let waitCleanClose = Task { () -> TerminalSocket.State in
                for await event in cleanStream {
                    if case let .state(state) = event, state == .disconnected || state != .connecting && state != .connected(isHistory: false) {
                        return state
                    }
                }
                return .failed("stream ended")
            }
            await cleanSocket.connect()
            await cleanServer.push(Data("{\"type\":\"ready\",\"is_history\":false}".utf8))
            await cleanServer.pushClose(code: code)
            #expect(await waitCleanClose.value == .disconnected)
        }
    }

    @Test func terminalSocketCoalescesConcurrentConnectsAndClosesWhenDropped() async {
        final class OpenTracker: @unchecked Sendable {
            private let lock = NSLock()
            private var openCount = 0
            private var closeCount = 0
            private var startWaiters: [CheckedContinuation<Void, Never>] = []
            private var openContinuation: CheckedContinuation<TerminalLine, Error>?
            private var closeWaiters: [CheckedContinuation<Void, Never>] = []

            func recordOpen() async throws -> TerminalLine {
                await withCheckedContinuation { (started: CheckedContinuation<Void, Never>) in
                    lock.lock()
                    openCount += 1
                    let waiters = startWaiters
                    startWaiters = []
                    lock.unlock()
                    waiters.forEach { $0.resume() }
                    started.resume()
                }
                return try await withCheckedThrowingContinuation { continuation in
                    lock.lock()
                    openContinuation = continuation
                    lock.unlock()
                }
            }

            func waitForOpenStart() async {
                await withCheckedContinuation { continuation in
                    lock.lock()
                    if openCount > 0 {
                        lock.unlock()
                        continuation.resume()
                    } else {
                        startWaiters.append(continuation)
                        lock.unlock()
                    }
                }
            }

            func finishOpen(_ line: TerminalLine) {
                lock.lock()
                let pending = openContinuation
                openContinuation = nil
                lock.unlock()
                pending?.resume(returning: line)
            }

            func markClosed() {
                lock.lock()
                closeCount += 1
                let waiters = closeWaiters
                closeWaiters = []
                lock.unlock()
                waiters.forEach { $0.resume() }
            }

            func waitForClose() async {
                await withCheckedContinuation { continuation in
                    lock.lock()
                    if closeCount > 0 {
                        lock.unlock()
                        continuation.resume()
                    } else {
                        closeWaiters.append(continuation)
                        lock.unlock()
                    }
                }
            }

            func count() -> Int {
                lock.lock()
                defer { lock.unlock() }
                return openCount
            }
        }

        let tracker = OpenTracker()
        let (stream, cont) = AsyncThrowingStream<Data, any Error>.makeStream()
        let line = TerminalLine(
            received: stream,
            send: { _ in },
            close: {
                cont.finish()
                tracker.markClosed()
            }
        )
        do {
            let activeSocket = TerminalSocket(terminalID: "t-coalesce") { _ in
                try await tracker.recordOpen()
            }

            let first = Task { await activeSocket.connect() }
            await tracker.waitForOpenStart()
            let second = Task { await activeSocket.connect() }
            await Task.yield()
            tracker.finishOpen(line)
            await first.value
            await second.value
            #expect(tracker.count() == 1)
        }
        await tracker.waitForClose()
    }

    @Test func terminalSocketFailsOverPastPrepareErrorsAndNotKnown() async throws {
        final class AttemptLog: @unchecked Sendable {
            private let lock = NSLock()
            var prepared: [ActiveRoute] = []
            var connected: [ActiveRoute] = []

            func recordPrepare(_ route: ActiveRoute) {
                lock.lock()
                prepared.append(route)
                lock.unlock()
            }

            func recordConnect(_ route: ActiveRoute) {
                lock.lock()
                connected.append(route)
                lock.unlock()
            }
        }

        let dummyServer = FakeMacTerminalServer()
        let dummyChannel = MacChannel(keys: dummyServer.makePhoneKeys(), about: ["name": "iPhone"]) {
            dummyServer.makeLine()
        }
        let (okStream, okCont) = AsyncThrowingStream<Data, any Error>.makeStream()
        let okLine = TerminalLine(received: okStream, send: { _ in }, close: { okCont.finish() })

        // Unauthenticated prepareTransport failures (notKnown/untrustedServer) must keep failing over.
        let prepareLog = AttemptLog()
        _ = try await TerminalSocket.open(
            routes: [.lan, .tailscale, .wormhole],
            prepare: { route in
                prepareLog.recordPrepare(route)
                switch route {
                case .lan:
                    throw APIError.unauthorized
                case .tailscale:
                    throw APIError.untrustedServer("Hotel Wi-Fi captive portal.")
                case .wormhole:
                    return .channel(dummyChannel)
                }
            },
            connectDirect: { _ in throw APIError.networkError("unused") },
            connectChannel: { _ in okLine }
        )
        #expect(prepareLog.prepared == [.lan, .tailscale, .wormhole])

        // Spoofable MacChannelError.notKnown during openChannel must also fail over.
        let notKnownLog = AttemptLog()
        _ = try await TerminalSocket.open(
            routes: [.lan, .wormhole],
            prepare: { _ in .channel(dummyChannel) },
            connectDirect: { _ in throw APIError.networkError("unused") },
            connectChannel: { _ in
                let route: ActiveRoute = notKnownLog.connected.isEmpty ? .lan : .wormhole
                notKnownLog.recordConnect(route)
                if route == .lan { throw MacChannelError.notKnown }
                return okLine
            }
        )
        #expect(notKnownLog.connected == [.lan, .wormhole])

        // Authenticated 4403 rejection stops failover immediately.
        let forbiddenLog = AttemptLog()
        do {
            _ = try await TerminalSocket.open(
                routes: [.lan, .wormhole],
                prepare: { _ in .channel(dummyChannel) },
                connectDirect: { _ in throw APIError.networkError("unused") },
                connectChannel: { _ in
                    let route: ActiveRoute = forbiddenLog.connected.isEmpty ? .lan : .wormhole
                    forbiddenLog.recordConnect(route)
                    throw APIError.forbidden("Terminal access isn’t enabled for this device.")
                }
            )
            Issue.record("Expected authenticated 403 to stop failover")
        } catch let error as APIError {
            #expect(error.statusCode == 403)
        }
        #expect(forbiddenLog.connected == [.lan])

        // When every route fails, APIClient.worst selects the most actionable error.
        do {
            _ = try await TerminalSocket.open(
                routes: [.lan, .wormhole],
                prepare: { route in
                    switch route {
                    case .lan: throw APIError.networkError("Timed out")
                    case .wormhole: throw APIError.unauthorized
                    case .tailscale: return nil
                    }
                },
                connectDirect: { _ in throw APIError.networkError("unused") },
                connectChannel: { _ in okLine }
            )
            Issue.record("Expected failure when all routes fail")
        } catch let error as APIError {
            if case .unauthorized = error {
                // Expected.
            } else {
                Issue.record("Expected worst error .unauthorized, got \(error)")
            }
        }
    }

    @Test func terminalSocketMapsDirectCloseCodesAndPreUpgradeHTTP() async {
        let upgradeResponse = HTTPURLResponse(
            url: URL(string: "http://127.0.0.1:8000/ws/terminal/t1")!,
            statusCode: 101,
            httpVersion: nil,
            headerFields: nil
        )
        let fallback = APIError.networkError("Socket dropped.")

        #expect(TerminalSocket.directCloseOutcome(closeCode: 1000, closeReason: nil, response: upgradeResponse, fallback: fallback) == nil)
        #expect(TerminalSocket.directCloseOutcome(closeCode: 1001, closeReason: nil, response: upgradeResponse, fallback: fallback) == nil)

        if let auth = TerminalSocket.directCloseOutcome(closeCode: 4401, closeReason: nil, response: upgradeResponse, fallback: fallback) as? APIError,
           case .unauthorized = auth {
            // Expected.
        } else {
            Issue.record("Expected 4401 to map to .unauthorized")
        }

        let deniedErr = TerminalSocket.directCloseOutcome(
            closeCode: 4403,
            closeReason: Data("Phone off".utf8),
            response: upgradeResponse,
            fallback: fallback
        ) as? APIError
        if case let .forbidden(reason) = deniedErr {
            #expect(reason == "Phone off")
        } else {
            Issue.record("Expected 4403 to map to .forbidden(Phone off)")
        }

        let missingRoute = TerminalSocket.directCloseOutcome(
            closeCode: 4404,
            closeReason: Data("Not Found".utf8),
            response: upgradeResponse,
            fallback: fallback
        ) as? APIError
        #expect(missingRoute?.isMissingRoute == true)

        let missingTerm = TerminalSocket.directCloseOutcome(
            closeCode: 4404,
            closeReason: Data("Terminal not found".utf8),
            response: upgradeResponse,
            fallback: fallback
        ) as? APIError
        #expect(missingTerm?.statusCode == 404)
        #expect(missingTerm?.isMissingRoute == false)

        for (status, expected) in [(401, 401), (403, 403), (404, 404)] {
            let http = HTTPURLResponse(
                url: URL(string: "http://127.0.0.1:8000/ws/terminal/t1")!,
                statusCode: status,
                httpVersion: nil,
                headerFields: nil
            )
            let mapped = TerminalSocket.directCloseOutcome(closeCode: 0, closeReason: nil, response: http, fallback: fallback) as? APIError
            #expect(mapped?.statusCode == expected)
        }

        let rawFallback = TerminalSocket.directCloseOutcome(closeCode: 0, closeReason: nil, response: upgradeResponse, fallback: fallback) as? APIError
        #expect(rawFallback?.statusCode == nil)

        // Verify socket states when streams finish with directCloseOutcome results.
        let (cleanStream, cleanCont) = AsyncThrowingStream<Data, any Error>.makeStream()
        let cleanSocket = TerminalSocket(terminalID: "t-clean-direct") { _ in
            TerminalLine(received: cleanStream, send: { _ in }, close: { cleanCont.finish() })
        }
        let cleanEvents = await cleanSocket.events()
        let waitClean = Task { () -> TerminalSocket.State in
            for await event in cleanEvents {
                if case .state(.disconnected) = event { return .disconnected }
            }
            return .failed("ended")
        }
        await cleanSocket.connect()
        cleanCont.finish()
        #expect(await waitClean.value == .disconnected)

        let deniedError = TerminalSocket.directCloseOutcome(
            closeCode: 4403,
            closeReason: Data("Phone off".utf8),
            response: upgradeResponse,
            fallback: fallback
        )!
        let deniedSocket = TerminalSocket(terminalID: "t-denied-direct") { _ in
            let (s, c) = AsyncThrowingStream<Data, any Error>.makeStream()
            c.finish(throwing: deniedError)
            return TerminalLine(received: s, send: { _ in }, close: {})
        }
        let deniedEvents = await deniedSocket.events()
        let waitDenied = Task { () -> TerminalSocket.State in
            for await event in deniedEvents {
                if case let .state(state) = event, case .phoneNotAllowed = state { return state }
            }
            return .disconnected
        }
        await deniedSocket.connect()
        #expect(await waitDenied.value == .phoneNotAllowed("Phone off"))
    }

    @Test func terminalSocketRecoversWhenCancelledConnectResolvesAndHonorsPreCancelledCaller() async {
        final class RaceTracker: @unchecked Sendable {
            private let lock = NSLock()
            var openCount = 0
            var closedFirst = false
            private var firstStarted: CheckedContinuation<Void, Never>?
            private var firstCancelled: CheckedContinuation<Void, Never>?
            private var firstResolve: CheckedContinuation<TerminalLine, Error>?
            private var didStart = false
            private var didCancel = false
            private var closeWaiter: CheckedContinuation<Void, Never>?

            func waitForFirstStart() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if didStart {
                        lock.unlock()
                        cont.resume()
                    } else {
                        firstStarted = cont
                        lock.unlock()
                    }
                }
            }

            func waitForFirstCancel() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if didCancel {
                        lock.unlock()
                        cont.resume()
                    } else {
                        firstCancelled = cont
                        lock.unlock()
                    }
                }
            }

            func open(firstLine: TerminalLine, secondLine: TerminalLine) async throws -> TerminalLine {
                let attempt: Int
                lock.lock()
                openCount += 1
                attempt = openCount
                if attempt == 1 {
                    didStart = true
                    let startCont = firstStarted
                    firstStarted = nil
                    lock.unlock()
                    startCont?.resume()
                } else {
                    lock.unlock()
                    return secondLine
                }

                return try await withTaskCancellationHandler {
                    try await withCheckedThrowingContinuation { cont in
                        lock.lock()
                        firstResolve = cont
                        lock.unlock()
                    }
                } onCancel: {
                    self.lock.lock()
                    self.didCancel = true
                    let cancelCont = self.firstCancelled
                    self.firstCancelled = nil
                    self.lock.unlock()
                    cancelCont?.resume()
                }
            }

            func resolveFirst(_ line: TerminalLine) {
                lock.lock()
                let pending = firstResolve
                firstResolve = nil
                lock.unlock()
                pending?.resume(returning: line)
            }

            func markFirstClosed() {
                lock.lock()
                closedFirst = true
                let waiter = closeWaiter
                closeWaiter = nil
                lock.unlock()
                waiter?.resume()
            }

            func waitFirstClosed() async {
                await withCheckedContinuation { cont in
                    lock.lock()
                    if closedFirst {
                        lock.unlock()
                        cont.resume()
                    } else {
                        closeWaiter = cont
                        lock.unlock()
                    }
                }
            }

            func count() -> Int {
                lock.lock()
                defer { lock.unlock() }
                return openCount
            }
        }

        let tracker = RaceTracker()
        let (s1, c1) = AsyncThrowingStream<Data, any Error>.makeStream()
        let line1 = TerminalLine(received: s1, send: { _ in }, close: {
            c1.finish()
            tracker.markFirstClosed()
        })
        let (s2, c2) = AsyncThrowingStream<Data, any Error>.makeStream()
        let line2 = TerminalLine(received: s2, send: { _ in }, close: { c2.finish() })

        let socket = TerminalSocket(terminalID: "t-cancel-race") { _ in
            try await tracker.open(firstLine: line1, secondLine: line2)
        }

        // Already-cancelled callers must not start openLine.
        let preCancelled = Task {
            withUnsafeCurrentTask { $0?.cancel() }
            await socket.connect()
        }
        await preCancelled.value
        #expect(tracker.count() == 0)
        #expect(await socket.currentState() == .disconnected)

        // Cancel caller A while openLine is running, let caller B arrive during unwind, then resolve line1.
        let first = Task { await socket.connect() }
        await tracker.waitForFirstStart()
        first.cancel()
        await tracker.waitForFirstCancel()

        let events = await socket.events()
        let waitReady = Task {
            for await event in events {
                if case .ready(isHistory: false) = event { return }
            }
        }
        let second = Task { await socket.connect() }
        await Task.yield()
        tracker.resolveFirst(line1)

        await first.value
        await tracker.waitFirstClosed()
        await second.value
        c2.yield(Data("{\"type\":\"ready\",\"is_history\":false}".utf8))
        await waitReady.value

        #expect(tracker.count() == 2)
        #expect(await socket.currentState() == .connected(isHistory: false))
    }

    @Test func terminalSocketFinishesEventStreamsOnDeinit() async {
        let stream: AsyncStream<TerminalSocketEvent>
        do {
            let socket = TerminalSocket(terminalID: "t-deinit") { _ in
                throw CancellationError()
            }
            stream = await socket.events()
        }
        var count = 0
        for await _ in stream {
            count += 1
        }
        #expect(count == 0)
    }

    @Test func broughtFoldersCanBeDismissed() throws {
        var strip = SetupStripState()
        let ready = try Made.decode(SetupStatus.self, ["state": "ready", "line": "Brought over node_modules."])
        strip.update(ready)
        #expect(strip.isVisible)
        #expect(strip.message == "Brought over node_modules.")
        #expect(!strip.canRetry)
        strip.dismiss()
        strip.update(ready)
        #expect(!strip.isVisible)
    }

    @Test func setupStripShowsRunningAndFailedAndDismissesUntilChanged() throws {
        var strip = SetupStripState()
        #expect(!strip.isVisible)

        let running = try Made.decode(SetupStatus.self, [
            "state": "running",
            "step": "pnpm install",
            "terminal_id": "term-setup",
        ])
        strip.update(running)
        #expect(strip.isVisible)
        #expect(strip.message == "Setting up copy, running pnpm install")
        #expect(strip.canOpenOutput)
        #expect(!strip.canRetry)

        // Dismissing a running strip must survive re-polling the same status.
        strip.dismiss()
        #expect(!strip.isVisible)
        strip.update(running)
        #expect(!strip.isVisible)

        // Moving to a new step shows the strip again.
        let nextStep = try Made.decode(SetupStatus.self, [
            "state": "running",
            "step": "pip install",
            "terminal_id": "term-setup",
        ])
        strip.update(nextStep)
        #expect(strip.isVisible)

        let failed = try Made.decode(SetupStatus.self, [
            "state": "failed",
            "step": "pnpm install",
            "missing": ["pnpm"],
            "terminal_id": "term-setup",
            "updated_at": "2026-12-26T01:00:00Z",
        ])
        strip.update(failed)
        #expect(strip.isVisible)
        #expect(strip.message == "Setup failed: pnpm. Copy is ready.")
        #expect(strip.canRetry)

        strip.dismiss()
        #expect(!strip.isVisible)

        var newFailure = failed
        newFailure.missing = ["node"]
        strip.update(newFailure)
        #expect(strip.isVisible)

        // Ready clears dismissal so a later identical running run shows again.
        strip.update(try Made.decode(SetupStatus.self, ["state": "ready"]))
        #expect(!strip.isVisible)
        strip.update(running)
        #expect(strip.isVisible)

        strip.update(failed)
        strip.markUnsupported()
        #expect(!strip.isVisible)

        let badState = try Made.decode(SetupStatus.self, ["state": 123])
        #expect(badState.state == .unknown)
    }

    @Test func projectActionsGateTrustValidatePreviewAndFilter() throws {
        let untrusted = try Made.decode(ProjectAction.self, [
            "id": "dev",
            "name": "Dev",
            "command": "pnpm dev",
            "source": "t3.json",
            "trust_hash": "hash-1",
            "async": true,
            "stop_on_settle": true,
            "preview_url": "http://localhost:5173",
            "running": ["pid": 48210, "started_at": "2026-12-26T01:40:12Z", "ports": [5173], "seconds": 1080],
        ])
        #expect(!untrusted.trusted)
        #expect(untrusted.isAsync)
        #expect(untrusted.stopOnSettle)
        #expect(untrusted.isRunning)
        #expect(untrusted.safePreviewURL?.absoluteString == "http://localhost:5173")
        #expect(untrusted.trustGate() == .confirm(trustHash: "hash-1"))
        #expect(untrusted.trustGate(approvedHash: "hash-2") == .confirm(trustHash: "hash-1"))
        #expect(untrusted.trustGate(approvedHash: "hash-1") == .runDirectly)

        let autoBody = untrusted.runRequest(path: "/Users/sam/harbor-api")
        let encodedAuto = try JSONSerialization.jsonObject(with: JSONEncoder().encode(autoBody)) as? [String: Any]
        #expect(encodedAuto?["trust_hash"] == nil)

        let createBody = ProjectActionCreateRequest(
            path: "/Users/sam/harbor-api",
            name: "Test",
            command: "pytest",
            previewURL: nil
        )
        let encodedCreate = try JSONSerialization.jsonObject(with: JSONEncoder().encode(createBody)) as? [String: Any]
        #expect(encodedCreate?["trusted"] == nil)
        #expect(encodedCreate?["trust_hash"] == nil)

        #expect(ProjectAction.validatedPreviewURL("javascript:alert(1)") == nil)
        #expect(ProjectAction.validatedPreviewURL("file:///etc/passwd") == nil)
        #expect(ProjectAction.validatedPreviewURL("http://user:pass@localhost:5173") == nil)
        #expect(ProjectAction.validatedPreviewURL("http://localhost:5173\\@evil.com") == nil)
        #expect(ProjectAction.validatedPreviewURL("https://example.com:8443/app") != nil)

        let missingHash = ProjectAction(id: "x", name: "X", command: "echo x", trusted: true, trustHash: "")
        #expect(missingHash.trustGate() == .missingHash)

        let manyActions = (1...14).map { ProjectAction(id: "a\($0)", name: "Task \($0)", command: "cmd \($0)") }
        let response = ProjectActionsResponse(source: .t3JSON, actions: manyActions, defaultEnvMode: .folder)
        #expect(response.sourceLabel == "From t3.json")
        #expect(response.showsSearch)
        #expect(response.filtered(query: "task 12").map(\.id) == ["a12"])
        #expect(ProjectEnvMode.resolved(explicit: .copy, projectDefault: response.defaultEnvMode) == .copy)
        #expect(ProjectEnvMode.resolved(explicit: nil, projectDefault: response.defaultEnvMode) == .folder)
        #expect(ProjectEnvMode.resolved(explicit: nil, projectDefault: nil) == .copy)
    }

    @Test func projectSpaceFormatsDecimalGBFoldsTopTenAndDropsInvalidDeleteTargets() throws {
        var folders: [[String: Any]] = (1...200).map { i in
            ["copy": "copy-\(i)", "path": "node_modules", "bytes": i * 100_000_000, "safe": i % 2 == 0]
        }
        folders[0]["safe"] = false
        let space = try Made.decode(ProjectSpace.self, [
            "copy_count": 4,
            "total_bytes": 11_200_000_000,
            "clearable_bytes": 6_400_000_000,
            "folders": folders,
        ])
        #expect(space.summaryLine == "4 copies use 11.2 GB")
        #expect(space.clearableLine == "6.4 GB in package and build folders, work stays safe")
        #expect(space.clearConfirmationTitle == "Clear 6.4 GB from 4 copies?")
        #expect(space.topFolders.count == 10)
        #expect(space.topFolders.first?.copy == "copy-200")
        #expect(space.moreFoldersLine == "and 190 more")
        #expect(space.clearRequest(path: "/Users/sam/harbor-api", confirmed: false) == nil)
        let req = space.clearRequest(path: "/Users/sam/harbor-api", confirmed: true)
        #expect(req?.confirm == true)
        #expect(req?.folders.count == 100)
        #expect(req?.folders.contains("copy-1/node_modules") == false)
        #expect(req?.folders.contains("copy-2/node_modules") == true)

        // Malformed folders must be dropped when decoding and skipped by clearRequest.
        let badDecoded = try Made.decode(ProjectSpace.self, [
            "copy_count": 1,
            "total_bytes": 2_000_000_000,
            "clearable_bytes": 1_000_000_000,
            "folders": [
                ["copy": "harbor-api-3f2a1c", "bytes": 1_000_000_000, "safe": true],
                ["copy": "harbor-api-3f2a1c", "path": "", "bytes": 1_000_000_000, "safe": true],
                ["copy": "harbor-api-3f2a1c", "path": "   ", "bytes": 1_000_000_000, "safe": true],
                ["copy": "harbor-api-3f2a1c", "path": ".", "bytes": 1_000_000_000, "safe": true],
                ["copy": "harbor-api-3f2a1c", "path": "..", "bytes": 1_000_000_000, "safe": true],
                ["copy": "harbor-api-3f2a1c", "path": "a/../b", "bytes": 1_000_000_000, "safe": true],
                ["copy": "", "path": "/etc/passwd", "bytes": 1_000_000_000, "safe": true],
                ["copy": "copy-1", "path": "/Users/sam/.ssh", "bytes": 1_000_000_000, "safe": true],
                ["path": "node_modules", "bytes": 1_000_000_000, "safe": true],
                ["copy": "a/b", "path": "node_modules", "bytes": 1_000_000_000, "safe": true],
                ["copy": "bad..copy", "path": "node_modules", "bytes": 1_000_000_000, "safe": true],
                ["copy": "harbor-api-3f2a1c", "path": "node_modules", "bytes": 1_000_000_000, "safe": true],
            ],
        ])
        #expect(badDecoded.folders.map(\.id) == ["harbor-api-3f2a1c/node_modules"])
        #expect(badDecoded.clearRequest(path: "/Users/sam/harbor-api", confirmed: true)?.folders == ["harbor-api-3f2a1c/node_modules"])

        let manualBad = ProjectSpace(copyCount: 1, folders: [
            ProjectSpaceFolder(copy: "copy-1", path: "", safe: true),
            ProjectSpaceFolder(copy: "copy-1", path: ".", safe: true),
            ProjectSpaceFolder(copy: "copy-1", path: "..", safe: true),
            ProjectSpaceFolder(copy: "", path: "/etc/passwd", safe: true),
            ProjectSpaceFolder(copy: "copy-1", path: "/Users/sam/.ssh", safe: true),
            ProjectSpaceFolder(copy: "", path: "node_modules", safe: true),
            ProjectSpaceFolder(copy: "a/b", path: "node_modules", safe: true),
            ProjectSpaceFolder(copy: "a\\b", path: "node_modules", safe: true),
            ProjectSpaceFolder(copy: "a..b", path: "node_modules", safe: true),
        ])
        #expect(manualBad.clearRequest(path: "/Users/sam/harbor-api", confirmed: true) == nil)

        let one = ProjectSpace(copyCount: 1, totalBytes: 2_800_000_000)
        #expect(one.summaryLine == "1 copy uses 2.8 GB")
        #expect(ProjectSpace().summaryLine == "No extra copies on disk")
        #expect(ProjectSpace.formatDecimalSize(50_000_000) == "50 MB")
        #expect(ProjectSpace.formatDecimalSize(0) == "0 GB")

        let clearResult = try Made.decode(ProjectSpaceClearResponse.self, [
            "freed_bytes": 100,
            "cleared": ["copy-1/node_modules"],
            "refused": [
                ["folder": "copy-2/node_modules", "reason": "Folder contains tracked or uncommitted files."],
                123,
            ],
        ])
        #expect(clearResult.freedBytes == 100)
        #expect(clearResult.cleared == ["copy-1/node_modules"])
        #expect(clearResult.refused == [
            .init(folder: "copy-2/node_modules", reason: "Folder contains tracked or uncommitted files."),
        ])
        #expect(clearResult.skipped.isEmpty)
        #expect(clearResult.line == "")
    }

    @Test func stickyKeyBarModifiersApplyOnceAndReset() {
        var bar = TerminalKeyBarModel()
        #expect(bar.press(.escape) == .send(Data([0x1b])))
        #expect(bar.press(.tab) == .send(Data([0x09])))
        #expect(bar.press(.ctrlC) == .send(Data([0x03])))
        #expect(bar.press(.ctrlD) == .send(Data([0x04])))
        #expect(bar.press(.ctrlZ) == .send(Data([0x1a])))
        #expect(bar.press(.up) == .send(Data("\u{1b}[A".utf8)))
        #expect(bar.press(.down) == .send(Data("\u{1b}[B".utf8)))
        #expect(bar.press(.right) == .send(Data("\u{1b}[C".utf8)))
        #expect(bar.press(.left) == .send(Data("\u{1b}[D".utf8)))

        #expect(bar.press(.ctrl) == .none)
        #expect(bar.ctrlArmed)
        #expect(bar.press(.keyboard) == .toggleKeyboard)
        #expect(bar.ctrlArmed)
        #expect(bar.applyModifiers(to: "c") == Data([0x03]))
        #expect(!bar.ctrlArmed)
        #expect(bar.applyModifiers(to: "c") == Data("c".utf8))

        #expect(bar.press(.alt) == .none)
        #expect(bar.applyModifiers(to: "f") == Data([0x1b, UInt8(ascii: "f")]))
        #expect(!bar.altArmed)

        #expect(bar.press(.ctrl) == .none)
        #expect(bar.press(.alt) == .none)
        #expect(bar.applyModifiers(to: "x") == Data([0x1b, 0x18]))
        #expect(!bar.ctrlArmed && !bar.altArmed)

        #expect(bar.press(.ctrl) == .none)
        #expect(bar.press(.ctrl) == .none)
        #expect(!bar.ctrlArmed)

        #expect(bar.press(.alt) == .none)
        #expect(bar.press(.slash) == .send(Data([0x1b, UInt8(ascii: "/")])))
        #expect(!bar.altArmed)
    }

    @Test func excerptPreparesSelectionOrTailCapsLengthAndNeverSends() {
        let lines = (1...60).map { "line \($0)" }.joined(separator: "\n") + "\n"
        let tail = TerminalExcerpt.lastLines(from: lines)
        #expect(tail.hasPrefix("line 21\n"))
        #expect(tail.hasSuffix("line 60"))

        let selected = TerminalExcerpt.prepare(selection: "error here", scrollback: lines)
        #expect(selected == "error here")

        let huge = String(repeating: "a", count: 20_000)
        let capped = TerminalExcerpt.prepare(selection: huge, scrollback: "")
        #expect(capped.count == TerminalExcerpt.maxCharacters)

        // Excerpt request bodies must stay untruncated so the server scrubs secrets before capping.
        let secret = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
        let prefixSelection = String(repeating: "x", count: 16_374) + secret + " trailing"
        let selectionBody = TerminalExcerpt.requestBody(selection: prefixSelection, scrollback: "")
        #expect(selectionBody.text == prefixSelection)
        #expect(selectionBody.text?.contains(secret) == true)

        let longPrefix = String(repeating: "y", count: 16_374)
        let longScrollback = (1...39).map { "line \($0)" }.joined(separator: "\n") + "\n" + secret + longPrefix
        let tailBody = TerminalExcerpt.requestBody(selection: nil, scrollback: longScrollback, lines: 40)
        #expect(tailBody.text?.hasPrefix("line 1\n") == true)
        #expect(tailBody.text?.contains(secret) == true)

        let body = TerminalExcerpt.requestBody(selection: "  ", scrollback: "")
        #expect(body.text == nil)
        #expect(body.lines == 40)

        #expect(TerminalExcerpt.insertIntoDraft(existing: "", excerpt: "<terminal_output>hi</terminal_output>") == "<terminal_output>hi</terminal_output>")
        #expect(TerminalExcerpt.insertIntoDraft(existing: "Why did this fail?", excerpt: "<terminal_output>err</terminal_output>") == "Why did this fail?\n\n<terminal_output>err</terminal_output>")
    }

    @Test func callsVerifyRoutesQueriesBodiesAnd404Degradation() async throws {
        let sender = FakeTerminalSender()
        let root = "/Users/sam/harbor-api"

        try await sender.enqueueJSON(["terminals": [["id": "t1", "title": "zsh", "status": "running"]]])
        let list = try await sender.fetchTerminals(sessionID: "s1")
        #expect(list.map(\.id) == ["t1"])

        try await sender.enqueueJSON(["id": "t2", "title": "dev", "status": "running"])
        _ = try await sender.createTerminal(TerminalCreateRequest(sessionID: "s1", title: "dev", cols: 100, rows: 30))

        try await sender.enqueueJSON(["text": "hello", "is_history": true])
        _ = try await sender.fetchTerminalLog(id: "t1", tailBytes: 1024)

        try await sender.enqueueJSON(["text": "<terminal_output>err</terminal_output>"])
        let excerpt = try await sender.makeTerminalExcerpt(id: "t1", request: TerminalExcerptRequest(text: "err", lines: 40))
        #expect(excerpt == "<terminal_output>err</terminal_output>")

        await sender.enqueueStatus(statusCode: 204, data: Data())
        try await sender.closeTerminal(id: "t1", keepLog: true)

        try await sender.enqueueJSON(["source": "t3.json", "actions": []])
        _ = try await sender.fetchProjectActions(path: root)

        try await sender.enqueueJSON(["default_env_mode": "folder"])
        let defaults = try await sender.fetchProjectEnvDefaults(path: root)
        #expect(defaults.defaultEnvMode == .folder)

        try await sender.enqueueJSON(["id": "test", "name": "Test", "command": "pytest", "source": "t3.json"])
        _ = try await sender.addProjectAction(ProjectActionCreateRequest(path: root, name: "Test", command: "pytest"))

        try await sender.enqueueJSON(["line": "Started"])
        _ = try await sender.runProjectAction(id: "dev", ProjectActionRunRequest(path: root, sessionID: "s1", trustHash: "h1"))

        try await sender.enqueueJSON(["state": "ready"])
        _ = try await sender.fetchSessionSetup(sessionID: "s1")

        try await sender.enqueueJSON(["state": "running", "step": "pnpm install"])
        _ = try await sender.retrySessionSetup(sessionID: "s1", trustHashes: ["h1"])

        try await sender.enqueueJSON(["copy_count": 0, "total_bytes": 0, "clearable_bytes": 0, "folders": []])
        _ = try await sender.fetchProjectSpace(path: root)

        try await sender.enqueueJSON(["freed_bytes": 100, "cleared": ["c1/node_modules"], "skipped": [], "line": "Cleared"])
        _ = try await sender.clearProjectSpace(ProjectSpaceClearRequest(path: root, folders: ["c1/node_modules"], confirm: true))

        let calls = await sender.recordedCalls()
        #expect(calls.count == 13)
        #expect(calls[0].summary == "GET /api/terminals?session=s1")
        #expect(calls[1].summary == "POST /api/terminals")
        #expect(calls[1].bodyDictionary()?["session_id"] as? String == "s1")
        #expect(calls[1].bodyDictionary()?["title"] as? String == "dev")
        #expect(calls[1].bodyDictionary()?["cols"] as? Int == 100)
        #expect(calls[1].bodyDictionary()?["rows"] as? Int == 30)
        #expect(calls[2].summary == "GET /api/terminals/t1/log?tail_bytes=1024")
        #expect(calls[3].summary == "POST /api/terminals/t1/excerpt")
        #expect(calls[3].bodyDictionary()?["text"] as? String == "err")
        #expect(calls[3].bodyDictionary()?["lines"] as? Int == 40)
        #expect(calls[4].summary == "DELETE /api/terminals/t1?keep_log=true")
        #expect(calls[5].summary == "GET /api/project/actions?path=\(root)")
        #expect(calls[6].summary == "GET /api/project?path=\(root)")
        #expect(calls[7].summary == "POST /api/project/actions")
        #expect(calls[7].bodyDictionary()?["name"] as? String == "Test")
        #expect(calls[7].bodyDictionary()?["command"] as? String == "pytest")
        #expect(calls[7].bodyDictionary()?["trusted"] == nil)
        #expect(calls[7].bodyDictionary()?["trust_hash"] == nil)
        #expect(calls[8].summary == "POST /api/project/actions/dev/run")
        #expect(calls[8].bodyDictionary()?["path"] as? String == root)
        #expect(calls[8].bodyDictionary()?["session_id"] as? String == "s1")
        #expect(calls[8].bodyDictionary()?["trust_hash"] as? String == "h1")
        #expect(calls[9].summary == "GET /api/sessions/s1/setup")
        #expect(calls[10].summary == "POST /api/sessions/s1/setup/retry")
        #expect(calls[10].bodyDictionary()?["trust_hashes"] as? [String] == ["h1"])
        #expect(calls[11].summary == "GET /api/project/space?path=\(root)")
        #expect(calls[12].summary == "POST /api/project/space/clear")
        #expect(calls[12].bodyDictionary()?["folders"] as? [String] == ["c1/node_modules"])
        #expect(calls[12].bodyDictionary()?["confirm"] as? Bool == true)

        await sender.enqueueError(APIError.serverError(statusCode: 404, message: "Not Found"))
        #expect(try await sender.fetchTerminalList(sessionID: "s1") == TerminalListResult(terminals: [], isSupported: false))

        await sender.enqueueError(APIError.serverError(statusCode: 404, message: ""))
        #expect(try await sender.fetchProjectActionsStatus(path: root) == ProjectActionsResult(response: nil, isSupported: false))

        await sender.enqueueError(APIError.serverError(statusCode: 404, message: "Not Found"))
        #expect(try await sender.fetchProjectSpaceStatus(path: root) == ProjectSpaceResult(space: nil, isSupported: false))

        await sender.enqueueError(APIError.serverError(statusCode: 404, message: "Not Found"))
        #expect(try await sender.fetchSessionSetupStatus(sessionID: "s1") == SetupStatusResult(status: nil, isSupported: false))

        await sender.enqueueStatus(statusCode: 200, data: Data())
        try await sender.closeTerminal(id: "t-empty", keepLog: false)

        await sender.enqueueStatus(statusCode: 200, data: Data("null".utf8))
        try await sender.closeTerminal(id: "t-null", keepLog: false)

        await sender.enqueueStatus(statusCode: 200, data: Data("{}".utf8))
        try await sender.closeTerminal(id: "t-object", keepLog: false)

        await sender.enqueueStatus(statusCode: 200, data: Data("not-json".utf8))
        do {
            try await sender.closeTerminal(id: "t-bad", keepLog: false)
            Issue.record("Expected invalid delete body to throw decodingError")
        } catch let error as APIError {
            if case .decodingError = error {
                // Expected.
            } else {
                Issue.record("Expected decodingError, got \(error)")
            }
        }

        await sender.enqueueStatus(statusCode: 404, data: Data("{\"detail\":\"Terminal not found\"}".utf8))
        do {
            try await sender.closeTerminal(id: "t-missing", keepLog: false)
            Issue.record("Expected 404 delete reply to throw")
        } catch let error as APIError {
            #expect(error.statusCode == 404)
        }

        await sender.enqueueError(APIError.forbidden("Terminal access isn’t enabled for this device."))
        do {
            _ = try await sender.fetchTerminalList(sessionID: "s1")
            Issue.record("Expected 403 to propagate")
        } catch let error as APIError {
            #expect(error.statusCode == 403)
        }

        let texts = [
            Copy.Terminal.title, Copy.Terminal.newTab, Copy.Terminal.close, Copy.Terminal.askAbout,
            Copy.Terminal.opening, Copy.Terminal.previousOutput, Copy.Terminal.startShell,
            Copy.Terminal.endShellAsk, Copy.Terminal.phoneOff, Copy.Terminal.allowPhone,
            Copy.Terminal.allowPhoneNote, Copy.Terminal.updateMac,
            Copy.Actions.title, Copy.Actions.fromT3, Copy.Actions.suggested, Copy.Actions.empty,
            Copy.Actions.run, Copy.Actions.stop, Copy.Actions.open, Copy.Actions.add,
            Copy.Actions.addTitle, Copy.Actions.addSave, Copy.Actions.addNote,
            Copy.Actions.trustAsk("Dev"), Copy.Actions.trustNote, Copy.Actions.trustRun,
            Copy.Setup.running("pnpm install"), Copy.Setup.failed("missing pnpm"),
            Copy.Setup.openOutput, Copy.Setup.retry,
            Copy.Space.title, Copy.Space.clearCaches, Copy.Space.summary(4, "11.2 GB"),
            Copy.Space.summary(1, "2.8 GB"), Copy.Space.clearable("6.4 GB"),
            Copy.Space.clearAsk("6.4 GB", 4), Copy.Space.clearNote, Copy.Space.empty,
            Copy.Space.andMore(190),
        ]
        for text in texts {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}

// MARK: - Test doubles

private actor FakeTerminalSender: TerminalSender, TerminalHelper {
    struct RecordedCall: Sendable {
        let method: String
        let path: String
        let queryItems: [URLQueryItem]
        let bodyData: Data?

        var summary: String {
            let query = queryItems.map { "\($0.name)=\($0.value ?? "")" }.joined(separator: "&")
            return query.isEmpty ? "\(method) \(path)" : "\(method) \(path)?\(query)"
        }

        func bodyDictionary() -> [String: Any]? {
            guard let bodyData else { return nil }
            return (try? JSONSerialization.jsonObject(with: bodyData)) as? [String: Any]
        }
    }

    private var responses: [Result<Data, Error>] = []
    private var statusResponses: [Result<(statusCode: Int, data: Data), Error>] = []
    private var calls: [RecordedCall] = []

    func enqueueError(_ error: Error) {
        responses.append(.failure(error))
    }

    func enqueueJSON(_ object: [String: Any]) throws {
        responses.append(.success(try JSONSerialization.data(withJSONObject: object)))
    }

    func enqueueStatus(statusCode: Int, data: Data) {
        statusResponses.append(.success((statusCode: statusCode, data: data)))
    }

    func recordedCalls() -> [RecordedCall] {
        calls
    }

    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response {
        calls.append(RecordedCall(method: method, path: path, queryItems: queryItems, bodyData: nil))
        let next = responses.removeFirst()
        return try JSONDecoder().decode(Response.self, from: try next.get())
    }

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response {
        let encoded = try JSONEncoder().encode(body)
        calls.append(RecordedCall(method: method, path: path, queryItems: queryItems, bodyData: encoded))
        let next = responses.removeFirst()
        return try JSONDecoder().decode(Response.self, from: try next.get())
    }

    func sendStatus<Body: Encodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> (statusCode: Int, data: Data) {
        let encoded = try JSONEncoder().encode(body)
        calls.append(RecordedCall(method: method, path: path, queryItems: queryItems, bodyData: encoded))
        let next = statusResponses.removeFirst()
        return try next.get()
    }
}

/// Minimal Noise_IKpsk2 responder implementing just enough of `MacChannel` for terminal frames.
private actor FakeMacTerminalServer {
    private let macKey = Noise.PrivateKey()
    private let inviteSecret = Data((0..<32).map { UInt8($0) })
    private let closeImmediatelyWithCode: Int?
    private let closeReason: String
    private var noise: NoiseChannel?
    private var inbound: [Data] = []
    private var outbound: [Data] = []
    private var opens: [String] = []
    private var readWaiter: CheckedContinuation<Data, Error>?
    private var frameWaiters: [CheckedContinuation<Void, Never>] = []
    private var streamNumber: UInt32 = 0
    private var closed = false

    init(closeImmediatelyWithCode: Int? = nil, reason: String = "") {
        self.closeImmediatelyWithCode = closeImmediatelyWithCode
        self.closeReason = reason
    }

    nonisolated func makePhoneKeys() -> PhoneKeys {
        PhoneKeys(
            mac: macKey.publicKey.rawRepresentation,
            secret: inviteSecret,
            own: Noise.PrivateKey().rawRepresentation
        )!
    }

    nonisolated func makeLine() -> MacLine {
        LoopbackLine(server: self)
    }

    func openedPaths() -> [String] {
        opens
    }

    func waitForTwoFrames() async {
        while inbound.count < 2 {
            await withCheckedContinuation { continuation in
                frameWaiters.append(continuation)
            }
        }
    }

    func receivedPayloads() -> [Data] {
        inbound
    }

    func push(_ payload: Data) {
        guard let noise, streamNumber > 0 else { return }
        var frame = Data([UInt8(ascii: "T")])
        withUnsafeBytes(of: streamNumber.bigEndian) { frame.append(contentsOf: $0) }
        frame.append(payload)
        if let sealed = try? noise.seal(frame) {
            emit(sealed)
        }
    }

    func pushClose(code: Int, reason: String = "") {
        guard let noise, streamNumber > 0 else { return }
        var closeFrame = Data([UInt8(ascii: "X")])
        withUnsafeBytes(of: streamNumber.bigEndian) { closeFrame.append(contentsOf: $0) }
        closeFrame.append(UInt8((code >> 8) & 0xff))
        closeFrame.append(UInt8(code & 0xff))
        closeFrame.append(Data(reason.utf8))
        if let sealed = try? noise.seal(closeFrame) {
            emit(sealed)
        }
    }

    fileprivate func handleWrite(_ packet: Data) {
        guard !closed else { return }
        if noise == nil {
            guard let (answer, channel) = try? respondHandshake(packet) else {
                close()
                return
            }
            noise = channel
            emit(answer)
            return
        }
        guard let plain = try? noise?.open(packet), plain.count >= 5 else {
            close()
            return
        }
        let kind = plain[plain.startIndex]
        let number = plain.dropFirst().prefix(4).reduce(UInt32(0)) { $0 << 8 | UInt32($1) }
        let body = Data(plain.dropFirst(5))
        switch kind {
        case UInt8(ascii: "W"):
            streamNumber = number
            opens.append(String(decoding: body, as: UTF8.self))
            if let code = closeImmediatelyWithCode {
                pushClose(code: code, reason: closeReason)
            } else {
                var accept = Data([UInt8(ascii: "W")])
                withUnsafeBytes(of: number.bigEndian) { accept.append(contentsOf: $0) }
                if let sealed = try? noise?.seal(accept) { emit(sealed) }
            }
        case UInt8(ascii: "T"):
            inbound.append(body)
            let waiters = frameWaiters
            frameWaiters = []
            waiters.forEach { $0.resume() }
        default:
            break
        }
    }

    fileprivate func nextPacket() async throws -> Data {
        if !outbound.isEmpty { return outbound.removeFirst() }
        if closed { throw LineEnded() }
        return try await withCheckedThrowingContinuation { continuation in
            readWaiter = continuation
        }
    }

    fileprivate func close() {
        closed = true
        if let waiter = readWaiter {
            readWaiter = nil
            waiter.resume(throwing: LineEnded())
        }
    }

    private func emit(_ packet: Data) {
        if let waiter = readWaiter {
            readWaiter = nil
            waiter.resume(returning: packet)
        } else {
            outbound.append(packet)
        }
    }

    private func respondHandshake(_ hello: Data) throws -> (Data, NoiseChannel) {
        let msg = Data(hello.dropFirst(PhoneKeys.version.count))
        let macPub = macKey.publicKey.rawRepresentation
        var hash = Data(SHA256.hash(data: Noise.name + PhoneKeys.version))
        hash = Data(SHA256.hash(data: hash + macPub))
        var chain = Noise.name

        func hkdf(_ material: Data, parts: Int) -> [Data] {
            let made = HKDF<SHA256>.deriveKey(
                inputKeyMaterial: SymmetricKey(data: material),
                salt: chain,
                info: Data(),
                outputByteCount: parts * Noise.keySize
            ).withUnsafeBytes { Data($0) }
            return (0..<parts).map { made.subdata(in: $0 * Noise.keySize..<($0 + 1) * Noise.keySize) }
        }

        func mixKey(_ material: Data) -> SymmetricKey {
            let out = hkdf(material, parts: 2)
            chain = out[0]
            return SymmetricKey(data: out[1])
        }

        func decrypt(_ box: Data, key: SymmetricKey) throws -> Data {
            let sealed = try AES.GCM.SealedBox(
                nonce: try AES.GCM.Nonce(data: Data(count: 12)),
                ciphertext: box.dropLast(Noise.tagSize),
                tag: box.suffix(Noise.tagSize)
            )
            let plain = try AES.GCM.open(sealed, using: key, authenticating: hash)
            hash = Data(SHA256.hash(data: hash + box))
            return plain
        }

        let initE = Data(msg.subdata(in: 0..<32))
        let initSBox = Data(msg.subdata(in: 32..<80))
        let payloadBox = Data(msg.subdata(in: 80..<112))
        let initEPub = try Noise.PublicKey(rawRepresentation: initE)

        hash = Data(SHA256.hash(data: hash + initE))
        _ = mixKey(initE)
        let dh1 = try macKey.sharedSecretFromKeyAgreement(with: initEPub).withUnsafeBytes { Data($0) }
        let k1 = mixKey(dh1)
        let initS = try decrypt(initSBox, key: k1)
        let initSPub = try Noise.PublicKey(rawRepresentation: initS)
        let dh2 = try macKey.sharedSecretFromKeyAgreement(with: initSPub).withUnsafeBytes { Data($0) }
        let k2 = mixKey(dh2)
        _ = try decrypt(payloadBox, key: k2)

        let respE = Noise.PrivateKey()
        let respEPub = respE.publicKey.rawRepresentation
        hash = Data(SHA256.hash(data: hash + respEPub))
        _ = mixKey(respEPub)
        let dh3 = try respE.sharedSecretFromKeyAgreement(with: initEPub).withUnsafeBytes { Data($0) }
        _ = mixKey(dh3)
        let dh4 = try respE.sharedSecretFromKeyAgreement(with: initSPub).withUnsafeBytes { Data($0) }
        _ = mixKey(dh4)
        let pskParts = hkdf(inviteSecret, parts: 3)
        chain = pskParts[0]
        hash = Data(SHA256.hash(data: hash + pskParts[1]))
        let kFinal = SymmetricKey(data: pskParts[2])
        let box = try AES.GCM.seal(
            macPub,
            using: kFinal,
            nonce: try AES.GCM.Nonce(data: Data(count: 12)),
            authenticating: hash
        )
        let answer = respEPub + box.ciphertext + box.tag
        let keys = hkdf(Data(), parts: 2)
        return (answer, NoiseChannel(send: keys[1], receive: keys[0]))
    }

    private final class LoopbackLine: MacLine, @unchecked Sendable {
        private let server: FakeMacTerminalServer
        private let lock = NSLock()
        private var queue: [Data] = []
        private var isDraining = false

        init(server: FakeMacTerminalServer) {
            self.server = server
        }

        func open() async throws {}
        func read() async throws -> Data { try await server.nextPacket() }
        func write(_ packet: Data) {
            lock.lock()
            queue.append(packet)
            let shouldStart = !isDraining
            isDraining = true
            lock.unlock()
            guard shouldStart else { return }
            Task { [weak self] in
                await self?.drain()
            }
        }
        func room() async {}
        func close() { Task { await server.close() } }

        private func drain() async {
            while true {
                lock.lock()
                if queue.isEmpty {
                    isDraining = false
                    lock.unlock()
                    return
                }
                let next = queue.removeFirst()
                lock.unlock()
                await server.handleWrite(next)
            }
        }
    }
}
