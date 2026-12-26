import Foundation

/// On this socket the helper tells what happens to files that are open. There is one for each
/// Mac, as long as anything is open. When it breaks it comes back by itself, and then everybody
/// hears that something may have happened meanwhile.
actor FilesSocket {
    static let path = "/ws/files"
    /// The helper takes no more than this.
    private static let mostWatched = 100

    private let api: APIClient
    private let session = URLSession(configuration: .default, delegate: StrictRedirectDelegate(), delegateQueue: nil)
    private var watched: [FileKey: String] = [:]
    private var listeners: [UUID: AsyncStream<FilesNews>.Continuation] = [:]
    private var running: Task<Void, Never>?
    private var pause: Task<Void, Never>?
    private var line: Line?
    private var wasConnected = false

    /// One open line, through the network or over the relay.
    private struct Line: Sendable {
        let id = UUID()
        let received: AsyncThrowingStream<Data, any Error>
        let send: @Sendable (Data) async throws -> Void
        let close: @Sendable () -> Void
    }

    init(_ api: APIClient) { self.api = api }

    deinit {
        running?.cancel()
        line?.close()
        session.invalidateAndCancel()
    }

    func news() -> AsyncStream<FilesNews> {
        let id = UUID()
        let (stream, continuation) = AsyncStream<FilesNews>.makeStream()
        continuation.onTermination = { [weak self] _ in Task { await self?.leave(id) } }
        listeners[id] = continuation
        return stream
    }

    private func leave(_ id: UUID) { listeners[id] = nil }

    private func tell(_ news: FilesNews) { for listener in listeners.values { listener.yield(news) } }

    /// The files that are open, each with the version that is shown.
    func watch(_ files: [FileKey: String]) async {
        guard files != watched else { return }
        watched = files
        guard !files.isEmpty else {
            running?.cancel()
            pause?.cancel()
            line?.close()
            (running, pause, line, wasConnected) = (nil, nil, nil, false)
            return
        }
        if let line { try? await line.send(list()) } else if running == nil { running = Task { [weak self] in await self?.run() } }
    }

    /// There may be a connection again, so don't wait any longer.
    func wake() { pause?.cancel() }

    // MARK: - Staying connected

    private func run() async {
        var failures = 0
        while !Task.isCancelled {
            do {
                let line = try await open()
                defer { line.close() }
                try Task.checkCancellation()
                try await line.send(list())
                self.line = line
                let beat = beat(line)
                defer { beat.cancel() }
                if wasConnected { tell(.connected) }
                wasConnected = true
                for try await data in line.received {
                    failures = 0
                    if let (key, news) = Self.read(data) { tell(.about(key, news)) }
                }
            } catch {
                // Somebody has to pair again, or this Mac's helper has no such socket.
                if (error as? APIError)?.isTerminalAuthOrNotFound == true { failures = max(failures, 5) }
            }
            // Who was told to stop has nothing to say about a line that came after it.
            guard !Task.isCancelled else { return }
            line = nil
            failures += 1
            let wait = Task<Void, Never> { try? await Task.sleep(for: .seconds(min(1 << min(failures - 1, 5), 30))) }
            pause = wait
            await withTaskCancellationHandler { await wait.value } onCancel: { wait.cancel() }
        }
    }

    private func open() async throws -> Line {
        var last: any Error = APIError.notConfigured
        for route in await api.sessionFailoverRoutes() {
            do {
                switch try await api.prepareTransport(for: route, path: Self.path) {
                case .directWebSocket(let request): return try await Self.open(request, session)
                case .channel(let client): return try await Self.open(client)
                case nil: continue
                }
            } catch {
                try Task.checkCancellation()
                last = APIError.from(error)
            }
        }
        throw last
    }

    private static func open(_ request: URLRequest, _ session: URLSession) async throws -> Line {
        let task = session.webSocketTask(with: request)
        task.maximumMessageSize = 16 * 1024 * 1024
        task.resume()
        // Only an answer shows that the other side is there.
        try await ping(task)
        let (stream, continuation) = AsyncThrowingStream<Data, any Error>.makeStream()
        let reading = Task {
            do {
                while true {
                    switch try await task.receive() {
                    case .data(let data): continuation.yield(data)
                    case .string(let text): continuation.yield(Data(text.utf8))
                    @unknown default: break
                    }
                }
            } catch { continuation.finish(throwing: error) }
        }
        return Line(received: stream) { try await task.send(.string(String(decoding: $0, as: UTF8.self))) } close: {
            reading.cancel()
            task.cancel(with: .goingAway, reason: nil)
        }
    }

    private static func ping(_ task: URLSessionWebSocketTask) async throws {
        try await withThrowingTaskGroup(of: Void.self) { group in
            group.addTask {
                try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, any Error>) in
                    task.sendPing { error in if let error { done.resume(throwing: error) } else { done.resume() } }
                }
            }
            group.addTask {
                try await Task.sleep(for: .seconds(8))
                // Only this lets the ping above end.
                task.cancel()
                throw APIError.networkError("No answer to a ping.")
            }
            defer { group.cancelAll() }
            try await group.next()
        }
    }

    private static func open(_ client: MacChannel) async throws -> Line {
        let id = UUID().uuidString
        try await client.openChannel(channelID: id, path: path, timeout: 8)
        let (stream, continuation) = AsyncThrowingStream<Data, any Error>.makeStream()
        await client.listen(channelID: id) { data in
            continuation.yield(data)
        } onClose: { code, reason in
            continuation.finish(throwing: APIError.from(MacChannelError.closed(code: code, reason: reason)))
        }
        return Line(received: stream) { try await client.sendChannelEvent(channelID: id, payloadData: $0) } close: {
            Task { await client.closeChannel(channelID: id) }
        }
    }

    /// A line that is dead without a word is found out within half a minute.
    private func beat(_ line: Line) -> Task<Void, Never> {
        Task { [weak self] in
            while !Task.isCancelled {
                try? await Task.sleep(for: .seconds(20))
                guard !Task.isCancelled, let self else { return }
                do { try await line.send(await self.list()) } catch { return line.close() }
            }
        }
    }

    // MARK: - What is said

    private struct Watched: Encodable {
        var session: String?
        var project: String?
        let path: String
        let version: String
    }

    private func list() -> Data {
        let files = watched.prefix(Self.mostWatched).map { key, version in
            switch key.place {
            case .session(let id): return Watched(session: id, path: key.path, version: version)
            case .project(let folder): return Watched(project: folder, path: key.path, version: version)
            }
        }
        return (try? JSONEncoder().encode(["watch": files])) ?? Data()
    }

    private struct Message: Decodable {
        let type: String
        let session, project, path: String?
        let from, version, who, to, branch, id: String?
        let changes: [LineChange]?
        let marks: [LineMark]?
        let lines: [String]?
    }

    static func read(_ data: Data) -> (FileKey, FileNews)? {
        guard let message = try? JSONDecoder().decode(Message.self, from: data), let path = message.path,
              let place = message.session.map(FilePlace.session) ?? message.project.map(FilePlace.project) else { return nil }
        let key = FileKey(place: place, path: path)
        switch message.type {
        case "changed":
            guard let version = message.version else { return nil }
            return (key, .changed(from: message.from, version: version, changes: message.changes, marks: message.marks ?? [], who: message.who))
        case "gone": return (key, .gone(to: message.to))
        case "branch": return (key, .branch(message.branch ?? ""))
        case "dropped": return message.id.map { (key, .dropped(DroppedLines(id: $0, path: path, lines: message.lines ?? [], who: message.who))) }
        default: return nil
        }
    }
}
