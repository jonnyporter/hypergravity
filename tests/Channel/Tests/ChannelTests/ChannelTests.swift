import XCTest
@testable import Channel

/// The phone's side against the real side of the Mac, at home and through a relay.
final class ChannelTests: XCTestCase {
    private var mac: RealMac!

    override func setUpWithError() throws {
        continueAfterFailure = false
        mac = try RealMac()
    }

    override func tearDown() {
        mac?.end()
        mac = nil
    }

    private func fails(
        _ expected: MacChannelError, within seconds: Double = 2, line: UInt = #line, _ work: () async throws -> Void
    ) async {
        let start = ContinuousClock.now
        do {
            try await work()
            XCTFail("It worked", line: line)
        } catch {
            XCTAssertEqual(error as? MacChannelError, expected, "\(error)", line: line)
        }
        XCTAssertLessThan(start.duration(to: .now), .seconds(seconds), line: line)
    }

    private func works(_ phone: MacChannel, line: UInt = #line) async throws {
        let answer = try await phone.request("POST", "/echo", body: Data("still here".utf8), timeout: 5)
        XCTAssertEqual(String(decoding: answer.body, as: UTF8.self), "still here", line: line)
    }

    private func until(_ seconds: Double = 2, line: UInt = #line, _ isSo: () async -> Bool) async {
        let start = ContinuousClock.now
        while await !isSo() {
            guard start.duration(to: .now) < .seconds(seconds) else { return XCTFail("It did not happen", line: line) }
            try? await Task.sleep(for: .milliseconds(5))
        }
    }

    // MARK: Requests

    func testRequests() async throws {
        for way in Way.allCases {
            let phone = mac.phone(way)
            for size in [0, 1, MacChannel.chunk - 1, MacChannel.chunk, MacChannel.chunk + 1, 300_000, 5_000_000] {
                let body = pattern(size)
                let answer = try await phone.request(
                    "POST", "/echo?x=1", headers: ["Content-Type": "image/png"], body: body, timeout: 20
                )
                XCTAssertEqual(answer.status, 201)
                XCTAssertEqual(answer.headers["x-kind"], "image/png")
                XCTAssertTrue(answer.body == body, "\(way) \(size)")
            }
            await phone.disconnect()
        }
        let phones = mac.phones
        XCTAssertEqual(phones.map { $0["name"] as? String }, ["Phone of a test", "Phone of a test"])
        XCTAssertEqual(phones[0]["model"] as? String, "iPhone17,1")
    }

    func testManyAtOnce() async throws {
        for way in Way.allCases {
            let phone = mac.phone(way)
            try await withThrowingTaskGroup(of: Void.self) { group in
                for number in 0..<300 {
                    group.addTask {
                        let body = pattern(number.isMultiple(of: 10) ? 200_000 + number : number)
                        let answer = try await phone.request("POST", "/echo", body: body, timeout: 20)
                        XCTAssertTrue(answer.body == body)
                    }
                }
                try await group.waitForAll()
            }
            await phone.disconnect()
        }
    }

    func testAHundredMegabytesWithLittleMemory() async throws {
        let size = 100_000_000
        let file = URL(fileURLWithPath: ProcessInfo.processInfo.environment["TMPDIR"] ?? NSTemporaryDirectory())
            .appendingPathComponent("hg-\(UUID().uuidString)")
        try pattern(size).write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        for way in Way.allCases {
            let phone = mac.phone(way)
            try await works(phone)
            let before = memory()
            var most = 0
            var start = ContinuousClock.now
            let answer = try await phone.start("GET", "/large?\(size)", timeout: 20)
            var came = 0
            for try await piece in answer {
                XCTAssertEqual(piece.first, UInt8(truncatingIfNeeded: came))
                came += piece.count
                if came % 50 == 0 { most = max(most, memory()) }
            }
            XCTAssertEqual(came, size)
            print("MEASURED \(way) down \(start.duration(to: .now)), \((most - before) / 1_000_000) MB more memory")
            XCTAssertLessThan(most - before, 30_000_000)
            start = .now
            let sent = try await phone.start("POST", "/size", body: .file(file), timeout: 20)
            var told = Data()
            for try await piece in sent { told.append(piece) }
            XCTAssertEqual(String(decoding: told, as: UTF8.self), "\(size)")
            most = max(most, memory())
            print("MEASURED \(way) up \(start.duration(to: .now)), \((most - before) / 1_000_000) MB more memory")
            XCTAssertLessThan(most - before, 30_000_000)
            await phone.disconnect()
        }
    }

    func testAnAnswerThatComesBeforeEverythingWasSent() async throws {
        let phone = mac.phone()
        for _ in 0..<5 {
            let answer = try await phone.request("PUT", "/refuse", body: pattern(20_000_000), timeout: 5)
            XCTAssertEqual(answer.status, 413)
        }
        try await works(phone)
    }

    func testHalfAnAnswerIsNoAnswer() async throws {
        let phone = mac.phone()
        await fails(.closed(code: 1011, reason: "")) { _ = try await phone.request("GET", "/half", timeout: 5) }
        try await works(phone)
    }

    func testTooMuchForOnePiece() async throws {
        let phone = mac.phone(.relay, maxReply: 3_000_000)
        let answer = try await phone.request("GET", "/large?3000000", timeout: 5)
        XCTAssertEqual(answer.body.count, 3_000_000)
        await fails(.relay(.replyTooLarge)) { _ = try await phone.request("GET", "/large?3000001", timeout: 5) }
        try await works(phone)
    }

    func testCancelling() async throws {
        let phone = mac.phone()
        try await works(phone)
        let task = Task { _ = try await phone.request("GET", "/never", timeout: 60) }
        await until { self.mac.seen.contains("GET /never") }
        task.cancel()
        do {
            try await task.value
            XCTFail("It worked")
        } catch {
            XCTAssertTrue(error is CancellationError)
        }
        await until { self.mac.seen.contains("left") }
        try await works(phone)
    }

    func testLettingGoOfAnAnswer() async throws {
        let phone = mac.phone()
        for _ in 0..<150 {
            let answer = try await phone.start("GET", "/large?90000000", timeout: 5)
            for try await piece in answer { XCTAssertFalse(piece.isEmpty); break }
        }
        try await works(phone)
    }

    func testNoNewsForTooLong() async throws {
        let phone = mac.phone()
        try await works(phone)
        await fails(.timedOut) { _ = try await phone.request("GET", "/never", timeout: 0.3) }
        await until { self.mac.seen.contains("left") }
        // Somebody who takes long to read is not a Mac that says nothing.
        let answer = try await phone.start("GET", "/large?3000000", timeout: 0.3)
        var came = 0
        for try await piece in answer {
            if came == 0 { try await Task.sleep(for: .seconds(1)) }
            came += piece.count
        }
        XCTAssertEqual(came, 3_000_000)
    }

    // MARK: Sessions

    @MainActor private final class Heard {
        var texts: [Data] = []
        var end: (Int, String)?
        var numbers: [Int] { texts.compactMap { Int(String(decoding: $0, as: UTF8.self)) } }
    }

    private func open(
        _ name: String, on phone: MacChannel, timeout: Double = 5, wait: Double = 0
    ) async throws -> Heard {
        let heard = await Heard()
        try await phone.openChannel(channelID: name, path: "/ws/sessions/\(name)", timeout: timeout)
        if wait > 0 { try await Task.sleep(for: .seconds(wait)) }
        await phone.listen(channelID: name, onEvent: { heard.texts.append($0) }, onClose: { heard.end = ($0, $1) })
        return heard
    }

    func testSessions() async throws {
        for way in Way.allCases {
            let phone = mac.phone(way)
            let echo = try await open("echo", on: phone), flood = try await open("flood", on: phone)
            for number in 0..<2000 {
                try await phone.sendChannelEvent(channelID: "echo", payloadData: Data("\(number)".utf8))
            }
            await until(10) { await echo.texts.count == 2000 }
            let numbers = await echo.numbers
            XCTAssertEqual(numbers, Array(0..<2000))
            // The end comes after everything that was said before it.
            await until(10) { await flood.end != nil }
            let (all, end) = await (flood.numbers, flood.end)
            XCTAssertEqual(all, Array(0..<5000))
            XCTAssertEqual(end?.0, 1000)
            XCTAssertEqual(end?.1, "That was all")
            await fails(.closed(code: 4404, reason: "No such session")) { _ = try await self.open("none", on: phone) }
            _ = mac.seen
            await phone.closeChannel(channelID: "echo")
            await until { self.mac.seen.contains("closed 1000") }
            await fails(.ended) { try await phone.sendChannelEvent(channelID: "echo", payloadData: Data("x".utf8)) }
            let silent = await echo.end
            XCTAssertNil(silent, "It was closed here, so there is nothing to say")
            await phone.disconnect()
        }
    }

    func testAQuietSessionStaysOpen() async throws {
        let phone = mac.phone()
        let echo = try await open("echo", on: phone, timeout: 0.3)
        try await Task.sleep(for: .seconds(1))
        try await phone.sendChannelEvent(channelID: "echo", payloadData: Data("still here".utf8))
        await until { await echo.texts.count == 1 }
        let end = await echo.end
        XCTAssertNil(end)
        // What the Mac says before somebody listens is not lost, not even the end.
        let flood = try await open("flood", on: phone, wait: 0.5)
        await until(5) { await flood.end?.0 == 1000 }
        let numbers = await flood.numbers
        XCTAssertEqual(numbers, Array(0..<5000))
    }

    func testASessionOpenedAgainUnderTheSameName() async throws {
        let phone = mac.phone()
        let first = try await open("echo", on: phone)
        await phone.closeChannel(channelID: "echo")
        let second = try await open("echo", on: phone)
        // And once more without closing it. The one before is over then as well.
        let third = try await open("echo", on: phone)
        var closed = 0
        await until {
            closed += self.mac.seen.filter { $0 == "closed 1000" }.count
            return closed == 2
        }
        try await phone.sendChannelEvent(channelID: "echo", payloadData: Data("1".utf8))
        await until { await third.numbers == [1] }
        for session in [first, second, third] {
            let end = await session.end
            XCTAssertNil(end)
        }
    }

    func testLongTextsAtTheSameTimeStayWhole() async throws {
        let phone = mac.phone()
        let echo = try await open("echo", on: phone)
        let texts = (0..<12).map { Data(repeating: UInt8(ascii: "a") + $0, count: $0.isMultiple(of: 2) ? 3_000_000 : 10) }
        try await withThrowingTaskGroup(of: Void.self) { group in
            for text in texts {
                group.addTask { try await phone.sendChannelEvent(channelID: "echo", payloadData: text) }
            }
            try await group.waitForAll()
        }
        await until(20) { await echo.texts.count == texts.count }
        let came = await echo.texts
        XCTAssertEqual(Set(came), Set(texts))
        await fails(.tooLarge) {
            try await phone.sendChannelEvent(channelID: "echo", payloadData: Data(count: MacChannel.maxText + 1))
        }
    }

    // MARK: Who may come in

    func testAPhoneThatIsTakenBack() async throws {
        for way in Way.allCases {
            let phone = mac.phone(way)
            let echo = try await open("echo", on: phone)
            XCTAssertEqual(mac.phones.first?["route"] as? String, way == .home ? nil : "relay")
            XCTAssertEqual(mac.ask("remove \(mac.phones[0]["id"]!)") as? Bool, true)
            await until { await echo.end?.0 == 1006 }
            await fails(.notKnown) { _ = try await phone.request("GET", "/echo", timeout: 5) }
            await phone.disconnect()
        }
        XCTAssertTrue(mac.phones.isEmpty)
    }

    func testACodeIsForOnePhone() async throws {
        let code = mac.code()
        try await works(mac.phone(code: code))
        // The same phone again, as after an answer that got lost.
        try await works(mac.phone(code: code))
        XCTAssertEqual(mac.phones.count, 1)
        let mine = PhoneKeys.forCode(mac: code["mac"]!, invite: code["invite"]!)!
        let other = MacChannel(
            keys: PhoneKeys(mac: mine.mac, secret: mine.secret, own: Noise.PrivateKey().rawRepresentation)!, about: [:]
        ) { Way.home.line(code) }
        await fails(.notKnown) { try await other.connect(timeout: 2) }
        // Somebody else in the place of the Mac: right address, wrong key.
        let wrong = MacChannel(
            keys: PhoneKeys(mac: Noise.PrivateKey().publicKey.rawRepresentation, secret: mine.secret, own: mine.own)!, about: [:]
        ) { Way.home.line(code) }
        await fails(.ended) { try await wrong.connect(timeout: 2) }
        XCTAssertEqual(mac.phones.count, 1)
    }

    // MARK: Lines that end

    func testTheMacIsNotThere() async throws {
        let codes = Way.allCases.map { _ in mac.code() }
        mac.crash()
        for (way, code) in zip(Way.allCases, codes) {
            let phone = mac.phone(way, code: code)
            await fails(.ended, within: 1) { try await phone.connect(timeout: 3) }
        }
        // The relay went with the Mac here. What it says when it stays has a test of its own.
        // An address where nobody answers at all.
        let nowhere = MacChannel(keys: PhoneKeys.forCode(mac: codes[0]["mac"]!, invite: codes[0]["invite"]!)!, about: [:]) {
            HomeLine(base: "http://192.0.2.1:9")
        }
        await fails(.ended, within: 1) { try await nowhere.connect(timeout: 0.5) }
    }

    func testWhatTheRelayKnows() async throws {
        let code = mac.code()
        var other = code
        other["proof"] = Base64URL.encodeNoPad(Data(repeating: 1, count: 32))
        let refused = mac.phone(.relay, code: other)
        await fails(.relay(.keyRefused)) { try await refused.connect(timeout: 3) }

        _ = mac.ask("full")
        let phone = mac.phone(.relay, code: code)
        await fails(.relay(.tooManyDevices)) { try await phone.connect(timeout: 3) }
        _ = mac.ask("free")
        try await works(phone)

        // The Mac leaves in the middle, and is not there for the next one.
        let task = Task { _ = try await phone.request("GET", "/never", timeout: 60) }
        await until { self.mac.seen.contains("GET /never") }
        _ = mac.ask("away")
        await fails(.relay(.macNotThere)) { try await task.value }
        await fails(.relay(.macNotThere)) { try await phone.connect(timeout: 3) }
        _ = mac.ask("back")
        await until { (try? await phone.connect(timeout: 3)) != nil }
        try await works(phone)
    }

    func testTheMacCrashes() async throws {
        let phone = mac.phone()
        let echo = try await open("echo", on: phone)
        let task = Task { _ = try await phone.request("GET", "/never", timeout: 60) }
        await until { self.mac.seen.contains("GET /never") }
        mac.crash()
        await fails(.ended) { try await task.value }
        await until { await echo.end?.0 == 1006 }
        let isConnected = await phone.isConnected
        XCTAssertFalse(isConnected)
    }

    func testAMacThatSaysNothingAnyMore() async throws {
        for way in Way.allCases {
            let phone = mac.phone(way, patience: .init(quiet: .milliseconds(200), answer: .milliseconds(300)))
            try await works(phone)
            // Asked again and again, and always answered.
            try await Task.sleep(for: .seconds(1))
            let isConnected = await phone.isConnected
            XCTAssertTrue(isConnected)
            mac.freeze(true)
            await fails(.ended, within: 1) { _ = try await phone.request("GET", "/never", timeout: 60) }
            mac.freeze(false)
            try await works(phone)
            await phone.disconnect()
        }
    }

    func testDisconnecting() async throws {
        let phone = mac.phone()
        try await works(phone)
        for _ in 0..<20 {
            let tasks = (0..<20).map { _ in Task { _ = try await phone.request("GET", "/large?5000000", timeout: 10) } }
            try await Task.sleep(for: .milliseconds(.random(in: 0...20)))
            await phone.disconnect()
            for task in tasks {
                do { try await task.value } catch { XCTAssertEqual(error as? MacChannelError, .ended) }
            }
        }
        try await works(phone)
    }

    func testAChannelThatNobodyHoldsEndsItsLine() async throws {
        for way in Way.allCases {
            var phone: MacChannel? = mac.phone(way)
            try await works(phone!)
            XCTAssertEqual(mac.phones.filter { $0["connected"] as? Bool == true }.count, 1)
            phone = nil
            await until { !self.mac.phones.contains { $0["connected"] as? Bool == true } }
        }
    }

    func testWhatNoMacWouldSend() async throws {
        let phone = mac.phone()
        let head = Data(#"{"status":200,"headers":{}}"#.utf8).hex
        for frames in [
            ["? 1 "], ["N 0 "], ["D 2 00"], ["D 1 00"], ["G 1 0000000000000001"], ["G 1 00"], ["X 1 03"],
            ["H 1 \(head)", "H 1 \(head)"],
        ] {
            let task = Task { _ = try await phone.request("GET", "/never", timeout: 60) }
            await until { self.mac.seen.contains("GET /never") }
            for frame in frames { _ = mac.ask("put \(frame)") }
            await fails(.ended) { try await task.value }
        }
        try await works(phone)
    }

    // MARK: A phone that was paired before version 3

    func testTheMacFromBefore() async throws {
        func call(_ address: String, _ token: String = "the key of an old phone") async -> MacBefore.Version? {
            await MacBefore(name: "Mac", address: address, token: token).call(within: 1)
        }
        let home = mac.code()["lan"]!
        let stranger = await call(home, "another key")
        XCTAssertEqual(stranger, .today)
        XCTAssertEqual(mac.ask("old phone") as? Bool, false)
        let known = await call(home)
        XCTAssertEqual(known, .today)
        XCTAssertEqual(mac.ask("old phone") as? Bool, true)

        let health = #"{"status":"ok","app":"Hypergravity","server_id":"mac-1","hostname":"Mac","version":"2.0.0"}"#
        let old = await call(mac.other(
            saying: "HTTP/1.1 200 OK\r\nserver: uvicorn\r\ncontent-length: \(health.count)\r\nconnection: close\r\n\r\n\(health)"
        ))
        XCTAssertEqual(old, .before)
        // Something else in the network, something that says nothing, and nobody.
        for address in [mac.other(saying: "HTTP/1.1 404 Not Found\r\n\r\n"), mac.other(saying: ""), "http://127.0.0.1:9", ""] {
            let start = ContinuousClock.now
            let nobody = await call(address)
            XCTAssertNil(nobody, address)
            XCTAssertLessThan(start.duration(to: .now), .seconds(1.5), address)
        }
    }

    // MARK: Somebody in between

    /// Does one thing to one packet, or to everything from there on.
    private final class Liar: MacLine, @unchecked Sendable {
        enum Trick: CaseIterable { case drop, twice, swap, change, cut, longer, reflect, old, silence }

        private let inner: any MacLine
        private let trick: Trick, isFromMac: Bool, at: Int
        private var random: SystemRandomNumberGenerator = .init()
        private let lock = NSLock()
        private var count = 0
        private var waiting: [Data] = []
        private var first: Data?
        private(set) var didIt = false

        init(_ inner: any MacLine, _ trick: Trick, isFromMac: Bool, at: Int) {
            (self.inner, self.trick, self.isFromMac, self.at) = (inner, trick, isFromMac, at)
        }

        func open() async throws { try await inner.open() }
        func room() async { await inner.room() }
        func close() { inner.close() }

        /// What comes out for a packet that went in.
        private func lie(_ packet: Data) -> [Data] {
            lock.lock()
            defer { lock.unlock(); count += 1 }
            if first == nil { first = packet }
            if trick == .silence, count >= at { didIt = true; return [] }
            if trick == .swap, count == at { waiting = [packet]; didIt = true; return [] }
            if !waiting.isEmpty { defer { waiting = [] }; return [packet] + waiting }
            guard count == at else { return [packet] }
            didIt = true
            switch trick {
            case .drop: return []
            case .twice: return [packet, packet]
            case .change:
                var changed = packet
                changed[changed.startIndex + Int.random(in: 0..<packet.count)] ^= UInt8(1) << Int.random(in: 0..<8)
                return [changed]
            case .cut: return [packet.dropLast(.random(in: 1...packet.count))]
            case .longer: return [packet.count < Noise.maxPacket ? packet + Data([7]) : packet.dropLast()]
            case .old: return [first!, packet]
            case .reflect, .swap, .silence: return []
            }
        }

        private var ready: [Data] = []

        func read() async throws -> Data {
            while ready.isEmpty {
                let packet = try await inner.read()
                guard isFromMac else { return packet }
                let isNow = count == at
                ready = lie(packet)
                if trick == .reflect, isNow { inner.write(packet) }
            }
            return ready.removeFirst()
        }

        func write(_ packet: Data) {
            guard !isFromMac else { return inner.write(packet) }
            for one in lie(packet) { inner.write(one) }
        }
    }

    func testOnlyTheRightDataOrTheEnd() async throws {
        var right = 0, ended = 0
        for run in 0..<Int(ProcessInfo.processInfo.environment["HYPERGRAVITY_ATTACK_RUNS"] ?? "400")! {
            let trick = Liar.Trick.allCases[run % Liar.Trick.allCases.count]
            let isFromMac = Bool.random(), at = Int.random(in: 0...12)
            let phone = mac.phone(patience: .init(quiet: .milliseconds(60), answer: .milliseconds(100))) {
                Liar($0, trick, isFromMac: isFromMac, at: at)
            }
            for size in [3, 200_000, 0] {
                let body = pattern(size)
                do {
                    let answer = try await phone.request("POST", "/echo", body: body, timeout: 0.4)
                    XCTAssertEqual(answer.status, 201)
                    XCTAssertTrue(answer.body == body, "\(trick) \(isFromMac) \(at)")
                    right += 1
                } catch {
                    XCTAssertNotNil(error as? MacChannelError, "\(error)")
                    ended += 1
                }
            }
            await phone.disconnect()
            for row in mac.phones { _ = mac.ask("remove \(row["id"]!)") }
        }
        print("MEASURED \(right) right, \(ended) ended")
        XCTAssertGreaterThan(right, 100)
        XCTAssertGreaterThan(ended, 100)
    }
}
