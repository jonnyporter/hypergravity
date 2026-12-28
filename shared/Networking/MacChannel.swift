import Foundation

enum MacChannelError: Error, Equatable {
    /// No connection to the Mac, or it ended before the answer was whole.
    case ended
    case timedOut
    /// The Mac does not know this phone: it was taken back there, or the code was used already or
    /// is too old. Somebody in between can pretend this, so it is never a reason to forget the keys.
    case notKnown
    /// The Mac gave up on this one request or session. Codes as for a WebSocket.
    case closed(code: Int, reason: String)
    /// More than the Mac takes at once.
    case tooLarge
    case relay(RelayProblem)
}

/// What the relay knows better than "no connection". Each is something a person can act on.
enum RelayProblem: Equatable, Sendable {
    /// The relay works, but the Mac is not there: it sleeps, has no network, or Hypergravity is closed.
    case macNotThere
    case tooManyDevices
    /// The room of the Mac has another key than this phone.
    case keyRefused
    /// An answer in one piece that is larger than what this app takes on this way.
    case replyTooLarge
}

/// One connection to the Mac for everything the app asks for at the same time: requests, answers
/// that come in pieces, and open sessions. It connects when it is needed. CHANNEL.md has the
/// whole protocol on one page.
actor MacChannel {
    static let chunk = Noise.maxPacket - Noise.tagSize - 5
    /// Binary WebSocket frame kinds, distinct from text `M`/`T`.
    static let binaryPartKind: Character = "C"
    static let binaryFinalKind: Character = "B"
    /// Ordered HTTP or WebSocket header preserving repeated names such as `Set-Cookie`.
    struct Header: Equatable, Sendable {
        let name: String
        let value: String
    }
    /// What may be on its way in one stream before the other side has taken it. Each frame counts a
    /// little more than its bytes, so many small ones cannot fill the memory either.
    static let window = 1024 * 1024
    static let frame = 256
    static let maxText = 16 * 1024 * 1024
    /// The Mac allows a few more.
    static let maxStreams = 100
    static let longestGreeting: TimeInterval = 10

    /// A phone that slept or changed its network finds out by asking.
    struct Patience: Sendable {
        var quiet: Duration = .seconds(20)
        var answer: Duration = .seconds(5)
    }

    /// One request or one open session. Only touched on the actor.
    fileprivate final class Stream: @unchecked Sendable {
        let number: UInt32
        var usesBF = false
        var frames: [(kind: UInt8, data: Data)] = []
        /// Set when the stream has ended. What came before can still be taken.
        var end: Error?
        /// The answer to the first frame has come. There is only one.
        var hasHead = false
        var maySend = MacChannel.window
        var mayCome = MacChannel.window
        var taken = 0
        var heard = ContinuousClock.now
        var reader: CheckedContinuation<Void, Never>?
        var writer: CheckedContinuation<Void, Never>?
        var isWriting = false
        var turns: [CheckedContinuation<Void, Never>] = []
        var watch: Task<Void, Never>?

        init(number: UInt32) { self.number = number }

        func wake() {
            reader?.resume()
            writer?.resume()
            (reader, writer) = (nil, nil)
        }
    }

    private let makeLine: @Sendable () -> (any MacLine)?
    private let keys: PhoneKeys
    private let about: [String: String]
    private let patience: Patience
    /// For an answer in one piece, on the way through the relay. Larger ones are taken with `start`.
    private let maxReply: Int

    private var line: (any MacLine)?
    private var noise: NoiseChannel?
    private var opening: (task: Task<Void, Error>, line: any MacLine)?
    private var heard = ContinuousClock.now
    private var asked: ContinuousClock.Instant?
    private var last: UInt32 = 0
    private var streams: [UInt32: Stream] = [:]
    private var sessions: [String: Stream] = [:]

    /// `about` is what the list of phones on the Mac shows: "name", "model" and "app".
    init(
        keys: PhoneKeys, about: [String: String], patience: Patience = Patience(), maxReply: Int = .max,
        line: @escaping @Sendable () -> (any MacLine)?
    ) {
        (self.keys, self.about, self.patience, self.maxReply, makeLine) = (keys, about, patience, maxReply, line)
    }

    deinit {
        line?.close()
        opening?.line.close()
    }

    // MARK: - The connection

    var isConnected: Bool { line != nil }

    /// Everybody who asks at the same time waits for the same attempt.
    func connect(timeout: TimeInterval) async throws {
        if line != nil { return }
        if opening == nil {
            guard let line = makeLine() else { throw MacChannelError.ended }
            opening = (Task { try await self.open(line, within: timeout) }, line)
        }
        try await opening?.task.value
        try Task.checkCancellation()
    }

    private func open(_ line: any MacLine, within timeout: TimeInterval) async throws {
        let late = Task {
            try await Task.sleep(for: .seconds(timeout))
            line.close()
        }
        defer {
            late.cancel()
            if opening?.line === line { opening = nil }
        }
        do {
            try await line.open()
            let greeting = try keys.greet()
            line.write(greeting.hello)
            let answer = try await line.read()
            if answer == Data([0]) { throw MacChannelError.notKnown }
            let noise = try greeting.finish(answer)
            guard opening?.line === line else { throw MacChannelError.ended }
            (self.line, self.noise) = (line, noise)
        } catch {
            line.close()
            throw error as? MacChannelError ?? .ended
        }
        (heard, asked, last) = (.now, nil, 0)
        put("N", 0, (try? JSONEncoder().encode(about)) ?? Data("{}".utf8))
        Task { [weak self] in
            do {
                while true {
                    // Nothing holds the channel while this waits, so it ends when nobody needs it.
                    let packet = try await line.read()
                    guard let self, await self.came(packet, on: line) else { return }
                }
            } catch {
                await self?.lost(line, error as? MacChannelError ?? .ended)
            }
        }
        Task { [weak self] in
            while let rest = await self?.rest(on: line) { try? await Task.sleep(for: rest) }
        }
    }

    /// For good, or until somebody asks for something again.
    func disconnect() {
        opening?.line.close()
        opening = nil
        if let line { lost(line) }
    }

    private func lost(_ ended: any MacLine, _ error: MacChannelError = .ended) {
        ended.close()
        guard line === ended else { return }
        (line, noise) = (nil, nil)
        for stream in Array(streams.values) { finish(stream, error) }
    }

    /// How long until the next look, or nil when the line is gone.
    private func rest(on current: any MacLine) -> Duration? {
        guard line === current else { return nil }
        let quiet = heard.duration(to: .now)
        if quiet < patience.quiet { return patience.quiet - quiet }
        if let asked, asked > heard {
            let waited = asked.duration(to: .now)
            if waited < patience.answer { return patience.answer - waited }
            lost(current)
            return nil
        }
        asked = .now
        put("P", 0)
        return patience.answer
    }

    // MARK: - Frames

    /// Sealed and written in one go, so the packets go out in the order they are counted.
    private func put(_ kind: Character, _ number: UInt32, _ data: Data = Data()) {
        guard let line, let noise else { return }
        var frame = Data(capacity: 5 + data.count)
        frame.append(kind.asciiValue ?? 0)
        withUnsafeBytes(of: number.bigEndian) { frame.append(contentsOf: $0) }
        frame.append(data)
        guard let packet = try? noise.seal(frame) else { return lost(line) }
        line.write(packet)
    }

    /// False when the line has ended.
    private func came(_ packet: Data, on current: any MacLine) -> Bool {
        guard line === current, let frame = try? noise?.open(packet), take(frame) else {
            lost(current)
            return false
        }
        return line === current
    }

    /// False for what no Mac would send.
    private func take(_ frame: Data) -> Bool {
        guard frame.count >= 5 else { return false }
        heard = .now
        var kind = frame[frame.startIndex]
        let data = Data(frame.dropFirst(5))
        let number = frame.dropFirst().prefix(4).reduce(UInt32(0)) { $0 << 8 | UInt32($1) }
        if kind == UInt8(ascii: "Q") { return true }
        if number == 0 {
            // Not known after all: somebody else was faster with the same code.
            if kind == UInt8(ascii: "X"), let line { lost(line, .notKnown) }
            return false
        }
        // Some may still be on their way when a stream has ended here.
        guard let stream = streams[number] else { return number <= last }
        stream.heard = .now
        // The helper splits binary messages into B parts and a final F. Older peers use C and B.
        if stream.usesBF {
            switch kind {
            case UInt8(ascii: "B"): kind = UInt8(ascii: "C")
            case UInt8(ascii: "F"): kind = UInt8(ascii: "B")
            case UInt8(ascii: "C"): return false
            default: break
            }
        }
        switch kind {
        case UInt8(ascii: "G"):
            guard data.count == 4 else { return false }
            stream.maySend += data.reduce(0) { $0 << 8 | Int($1) }
            stream.writer?.resume()
            stream.writer = nil
        case UInt8(ascii: "X"):
            guard data.count >= 2 else { return false }
            let code = Int(data[0]) << 8 | Int(data[1])
            finish(stream, MacChannelError.closed(code: code, reason: String(decoding: data.dropFirst(2), as: UTF8.self)))
        case UInt8(ascii: "H"), UInt8(ascii: "W"):
            guard !stream.hasHead else { return false }
            stream.hasHead = true
            stream.frames.append((kind, data))
            stream.reader?.resume()
            stream.reader = nil
        case UInt8(ascii: "D"), UInt8(ascii: "E"), UInt8(ascii: "M"), UInt8(ascii: "T"),
             UInt8(ascii: "C"), UInt8(ascii: "B"):
            stream.mayCome -= Self.frame + data.count
            guard stream.hasHead, stream.mayCome >= 0 else { return false }
            stream.frames.append((kind, data))
            if kind == UInt8(ascii: "E") { finish(stream, MacChannelError.ended) }
            stream.reader?.resume()
            stream.reader = nil
        default:
            return false
        }
        return true
    }

    // MARK: - Streams

    private func begin(_ kind: Character, _ head: Data, timeout: TimeInterval, usesBF: Bool = false) async throws -> Stream {
        guard head.count <= Self.chunk else { throw MacChannelError.tooLarge }
        // Whoever waits long for an answer does not wait as long for a Mac that is not there.
        try await connect(timeout: min(timeout, Self.longestGreeting))
        let end = ContinuousClock.now + .seconds(timeout)
        while streams.count >= Self.maxStreams {
            guard ContinuousClock.now < end else { throw MacChannelError.timedOut }
            try await Task.sleep(for: .milliseconds(20))
        }
        guard line != nil else { throw MacChannelError.ended }
        last += 1
        let stream = Stream(number: last)
        stream.usesBF = usesBF
        streams[last] = stream
        put(kind, last, head)
        return stream
    }

    private func finish(_ stream: Stream, _ error: Error) {
        guard stream.end == nil else { return }
        stream.end = error
        streams[stream.number] = nil
        stream.watch?.cancel()
        stream.wake()
    }

    /// This side does not want the rest.
    private func stop(_ stream: Stream, _ error: Error) {
        guard stream.end == nil else { return }
        put("X", stream.number, Data([0x03, 0xe8]))
        finish(stream, error)
    }

    private func next(_ stream: Stream) async throws -> (kind: UInt8, data: Data) {
        while stream.frames.isEmpty {
            if let end = stream.end { throw end }
            stream.heard = .now
            await withTaskCancellationHandler {
                await withCheckedContinuation { reader in
                    // Asked again, for something that came on the way here.
                    if stream.frames.isEmpty, stream.end == nil { stream.reader = reader } else { reader.resume() }
                }
            } onCancel: {
                Task { await self.stop(stream, CancellationError()) }
            }
        }
        let frame = stream.frames.removeFirst()
        if frame.kind != UInt8(ascii: "H"), frame.kind != UInt8(ascii: "W") { stream.taken += Self.frame + frame.data.count }
        if stream.taken >= Self.window / 4, stream.end == nil {
            // Told in larger pieces, not for every packet.
            stream.mayCome += stream.taken
            withUnsafeBytes(of: UInt32(stream.taken).bigEndian) { put("G", stream.number, Data($0)) }
            stream.taken = 0
        }
        return frame
    }

    /// In pieces, each as soon as the Mac and the line have room for it. Once it has begun it goes
    /// to its end, since the Mac could not tell half a text from a whole one.
    private func write(_ data: Data, on stream: Stream, _ part: Character, _ whole: Character) async throws {
        if stream.isWriting { await withCheckedContinuation { stream.turns.append($0) } }
        stream.isWriting = true
        defer {
            stream.isWriting = !stream.turns.isEmpty
            if stream.isWriting { stream.turns.removeFirst().resume() }
        }
        var start = data.startIndex
        repeat {
            let piece = data[start..<min(start + Self.chunk, data.endIndex)]
            while stream.maySend < Self.frame + piece.count, stream.end == nil {
                await withCheckedContinuation { stream.writer = $0 }
            }
            await line?.room()
            if let end = stream.end { throw end }
            stream.maySend -= Self.frame + piece.count
            start = piece.endIndex
            put(start == data.endIndex ? whole : part, stream.number, piece)
        } while start < data.endIndex
    }

    /// Ends a stream whose Mac says nothing for too long while somebody waits for it.
    private func watch(_ stream: Stream, _ timeout: TimeInterval) {
        stream.watch = Task { [weak self, weak stream] in
            while !Task.isCancelled, let stream, let rest = await self?.rest(of: stream, .seconds(timeout)) {
                try? await Task.sleep(for: rest)
            }
        }
    }

    private func rest(of stream: Stream, _ timeout: Duration) -> Duration? {
        guard stream.end == nil else { return nil }
        guard stream.reader != nil else { return timeout }
        let rest = timeout - stream.heard.duration(to: .now)
        if rest > .zero { return rest }
        stop(stream, MacChannelError.timedOut)
        return nil
    }

    // MARK: - Requests

    enum Body: Sendable {
        case data(Data)
        /// Read while it is sent, so it can be larger than the memory.
        case file(URL)
    }

    /// The body comes in pieces, and each only after the one before was taken. Whoever does not
    /// want the rest lets go of it.
    final class Answer: AsyncSequence, Sendable {
        typealias Element = Data
        let status: Int
        /// Names in lower case. When a header repeats, holds the last value; use `headerPairs` for all.
        let headers: [String: String]
        /// All response headers in wire order with lowercased names, preserving repeated values.
        let headerPairs: [Header]
        private let channel: MacChannel
        private let stream: Stream

        fileprivate init(_ head: Head, _ channel: MacChannel, _ stream: Stream) {
            (status, headers, headerPairs, self.channel, self.stream) = (head.status, head.headers, head.headerPairs, channel, stream)
        }

        func headerValues(_ name: String) -> [String] {
            let target = name.lowercased()
            return headerPairs.compactMap { $0.name == target ? $0.value : nil }
        }

        deinit { Task { [channel, stream] in await channel.stop(stream, CancellationError()) } }

        struct Iterator: AsyncIteratorProtocol {
            fileprivate let answer: Answer
            private var isDone = false

            fileprivate init(_ answer: Answer) { self.answer = answer }

            mutating func next() async throws -> Data? {
                if isDone { return nil }
                let frame = try await answer.channel.next(answer.stream)
                isDone = frame.kind == UInt8(ascii: "E")
                guard isDone || frame.kind == UInt8(ascii: "D") else { throw MacChannelError.ended }
                return frame.data
            }
        }

        func makeAsyncIterator() -> Iterator { Iterator(self) }
    }

    struct Head: Decodable {
        let status: Int
        let headers: [String: String]
        let headerPairs: [Header]

        private enum CodingKeys: String, CodingKey {
            case status, headers
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            status = try c.decode(Int.self, forKey: .status)
            if let pairs = try? c.decode([[String]].self, forKey: .headers) {
                var parsed: [Header] = []
                parsed.reserveCapacity(pairs.count)
                var flat: [String: String] = [:]
                for pair in pairs {
                    guard pair.count == 2 else {
                        throw DecodingError.dataCorruptedError(
                            forKey: .headers,
                            in: c,
                            debugDescription: "Header pair must contain name and value."
                        )
                    }
                    let name = pair[0].lowercased()
                    parsed.append(Header(name: name, value: pair[1]))
                    flat[name] = pair[1]
                }
                headerPairs = parsed
                headers = flat
            } else {
                let dict = try c.decode([String: String].self, forKey: .headers)
                var flat: [String: String] = [:]
                var parsed: [Header] = []
                parsed.reserveCapacity(dict.count)
                for (key, value) in dict {
                    let name = key.lowercased()
                    flat[name] = value
                    parsed.append(Header(name: name, value: value))
                }
                headers = flat
                headerPairs = parsed
            }
        }
    }

    private struct Asked: Encodable {
        let method: String
        let path: String
        let headers: [String: String]
        let body: Bool
    }

    /// `path` with its query, percent encoded. `timeout` is for the time without any news.
    func start(
        _ method: String, _ path: String, headers: [String: String] = [:], body: Body? = nil, timeout: TimeInterval
    ) async throws -> Answer {
        let head = try JSONEncoder().encode(Asked(method: method, path: path, headers: headers, body: body != nil))
        let stream = try await begin("H", head, timeout: timeout)
        watch(stream, timeout)
        if let body { Task { await self.send(body, on: stream) } }
        let first = try await next(stream)
        guard first.kind == UInt8(ascii: "H"), let head = try? JSONDecoder().decode(Head.self, from: first.data) else {
            stop(stream, MacChannelError.ended)
            throw MacChannelError.ended
        }
        return Answer(head, self, stream)
    }

    /// Beside the answer, which may come before everything was sent.
    private func send(_ body: Body, on stream: Stream) async {
        do {
            switch body {
            case let .data(data):
                try await write(data, on: stream, "D", "E")
            case let .file(url):
                let file = try FileHandle(forReadingFrom: url)
                defer { try? file.close() }
                while let piece = try file.read(upToCount: Self.chunk), !piece.isEmpty {
                    try await write(piece, on: stream, "D", "D")
                }
                try await write(Data(), on: stream, "D", "E")
            }
        } catch {
            stop(stream, error)
        }
    }

    /// The same with the whole body at once.
    func request(
        _ method: String, _ path: String, headers: [String: String] = [:], body: Data? = nil, timeout: TimeInterval
    ) async throws -> (status: Int, headers: [String: String], body: Data) {
        let answer = try await start(method, path, headers: headers, body: body.map(Body.data), timeout: timeout)
        var whole = Data()
        for try await piece in answer {
            guard whole.count + piece.count <= maxReply else { throw MacChannelError.relay(.replyTooLarge) }
            whole.append(piece)
        }
        return (answer.status, answer.headers, whole)
    }

    // MARK: - Open sessions

    static func splitPathAndQuery(_ target: String) -> (path: String, queryString: String) {
        guard let index = target.firstIndex(of: "?") else {
            return (target, "")
        }
        return (String(target[..<index]), String(target[target.index(after: index)...]))
    }

    private struct WebSocketOpen: Encodable {
        let path: String
        let headers: [[String]]
        let subprotocols: [String]
    }

    /// Encodes a WS open payload: raw UTF-8 path when no headers/subprotocols are given, JSON otherwise.
    static func encodeWebSocketOpen(
        path: String,
        headers: [Header] = [],
        subprotocols: [String] = []
    ) throws -> Data {
        guard path.hasPrefix("/") else {
            throw MacChannelError.ended
        }
        if headers.isEmpty && subprotocols.isEmpty {
            return Data(path.utf8)
        }
        let payload = WebSocketOpen(
            path: path,
            headers: headers.map { [$0.name, $0.value] },
            subprotocols: subprotocols
        )
        return try JSONEncoder().encode(payload)
    }

    /// Returns when the Mac has taken it. What it says from then on waits for `listen`.
    func openChannel(
        channelID: String,
        path: String,
        headers: [Header] = [],
        subprotocols: [String] = [],
        usesBF: Bool = false,
        timeout: TimeInterval
    ) async throws {
        let openData = try Self.encodeWebSocketOpen(path: path, headers: headers, subprotocols: subprotocols)
        let stream = try await begin("W", openData, timeout: timeout, usesBF: usesBF)
        watch(stream, timeout)
        guard try await next(stream).kind == UInt8(ascii: "W") else {
            stop(stream, MacChannelError.ended)
            throw MacChannelError.ended
        }
        // A session may be quiet for as long as it likes.
        stream.watch?.cancel()
        closeChannel(channelID: channelID)
        sessions[channelID] = stream
    }

    /// Every text goes to `onEvent` and every binary frame to `onBinary`, in arrival order, and the end to `onClose`.
    func listen(
        channelID: String,
        onEvent: @escaping @MainActor @Sendable (Data) -> Void,
        onBinary: (@MainActor @Sendable (Data) -> Void)? = nil,
        onClose: @escaping @MainActor @Sendable (Int, String) -> Void
    ) {
        guard let stream = sessions[channelID] else { return }
        Task {
            do {
                while true {
                    switch try await message(from: stream) {
                    case let .text(data):
                        await onEvent(data)
                    case let .binary(data):
                        if let onBinary { await onBinary(data) }
                    }
                }
            } catch {
                // Closed on this side, and perhaps opened again since.
                guard sessions[channelID] === stream else { return }
                sessions[channelID] = nil
                if case let .closed(code, reason)? = error as? MacChannelError {
                    await onClose(code, reason)
                } else {
                    await onClose(1006, "")
                }
            }
        }
    }

    private enum ChannelMessage {
        case text(Data)
        case binary(Data)
    }

    private func message(from stream: Stream) async throws -> ChannelMessage {
        var whole = Data()
        var isBinary: Bool?
        while true {
            let frame = try await next(stream)
            let frameIsBinary: Bool
            let isFinal: Bool
            switch frame.kind {
            case UInt8(ascii: "M"):
                (frameIsBinary, isFinal) = (false, false)
            case UInt8(ascii: "T"):
                (frameIsBinary, isFinal) = (false, true)
            case UInt8(ascii: "C"):
                (frameIsBinary, isFinal) = (true, false)
            case UInt8(ascii: "B"):
                (frameIsBinary, isFinal) = (true, true)
            default:
                stop(stream, MacChannelError.ended)
                throw MacChannelError.ended
            }
            if let current = isBinary, current != frameIsBinary {
                stop(stream, MacChannelError.ended)
                throw MacChannelError.ended
            }
            isBinary = frameIsBinary
            whole.append(frame.data)
            guard whole.count <= Self.maxText else {
                stop(stream, MacChannelError.tooLarge)
                throw MacChannelError.tooLarge
            }
            if isFinal {
                return frameIsBinary ? .binary(whole) : .text(whole)
            }
        }
    }

    func sendChannelEvent(channelID: String, payloadData: Data) async throws {
        guard let stream = sessions[channelID] else { throw MacChannelError.ended }
        guard payloadData.count <= Self.maxText else { throw MacChannelError.tooLarge }
        try await write(payloadData, on: stream, "M", "T")
    }

    func sendChannelBinary(channelID: String, payloadData: Data) async throws {
        guard let stream = sessions[channelID] else { throw MacChannelError.ended }
        guard payloadData.count <= Self.maxText else { throw MacChannelError.tooLarge }
        try await write(payloadData, on: stream, stream.usesBF ? "B" : Self.binaryPartKind,
                        stream.usesBF ? "F" : Self.binaryFinalKind)
    }

    func closeChannel(channelID: String) {
        guard let stream = sessions.removeValue(forKey: channelID) else { return }
        stop(stream, CancellationError())
    }
}
