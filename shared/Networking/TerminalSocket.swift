import Foundation

/// One open line carrying UTF-8 JSON text frames, either directly or over `MacChannel`.
struct TerminalLine: Sendable {
    let received: AsyncThrowingStream<Data, any Error>
    let send: @Sendable (Data) async throws -> Void
    let close: @Sendable () -> Void
}

enum TerminalSocketEvent: Equatable, Sendable {
    case state(TerminalSocket.State)
    case output(Data)
    case ready(isHistory: Bool)
    case exit(code: Int?)
}

/// Carries base64 JSON terminal frames for one `/ws/terminal/{id}` session over direct WebSocket
/// on this Mac or over the existing `MacChannel` `W`/`M`/`T` stream on paired phones.
actor TerminalSocket {
    enum State: Equatable, Sendable {
        case disconnected
        case connecting
        case connected(isHistory: Bool)
        case exited(code: Int?)
        case phoneNotAllowed(String)
        case unavailable
        case failed(String)
    }

    private static let maxWebSocketBytes = 16 * 1024 * 1024

    let terminalID: String
    private let openLine: @Sendable (String) async throws -> TerminalLine
    private let session: URLSession?
    private var listeners: [UUID: AsyncStream<TerminalSocketEvent>.Continuation] = [:]
    private var line: TerminalLine?
    private var connectTask: Task<Void, Never>?
    private var connectWaiters = 0
    private var receiveTask: Task<Void, Never>?
    private var state: State = .disconnected
    private var generation = 0
    private var didExit = false

    init(terminalID: String, api: APIClient) {
        let urlSession = URLSession(configuration: .default, delegate: StrictRedirectDelegate(), delegateQueue: nil)
        self.terminalID = terminalID
        self.session = urlSession
        self.openLine = { path in
            try await Self.open(via: api, session: urlSession, path: path)
        }
    }

    init(terminalID: String, openLine: @escaping @Sendable (String) async throws -> TerminalLine) {
        self.terminalID = terminalID
        self.session = nil
        self.openLine = openLine
    }

    deinit {
        connectTask?.cancel()
        receiveTask?.cancel()
        line?.close()
        session?.invalidateAndCancel()
        for continuation in listeners.values {
            continuation.finish()
        }
        listeners.removeAll()
    }

    func events() -> AsyncStream<TerminalSocketEvent> {
        let id = UUID()
        let (stream, continuation) = AsyncStream<TerminalSocketEvent>.makeStream()
        continuation.onTermination = { [weak self] _ in
            Task { await self?.leave(id) }
        }
        listeners[id] = continuation
        return stream
    }

    func currentState() -> State {
        state
    }

    func connect() async {
        guard !Task.isCancelled else { return }
        if line != nil { return }
        if let existing = connectTask {
            if !existing.isCancelled {
                let activeGeneration = generation
                connectWaiters += 1
                await withTaskCancellationHandler {
                    await existing.value
                } onCancel: { [weak self] in
                    Task { await self?.releaseConnectWaiter(generation: activeGeneration) }
                }
                return
            }
            await existing.value
            guard !Task.isCancelled, line == nil else { return }
            await connect()
            return
        }
        receiveTask?.cancel()
        receiveTask = nil
        generation += 1
        let activeGeneration = generation
        didExit = false
        setState(.connecting)

        let path: String
        do {
            path = try TerminalPath.terminalSocket(terminalID)
        } catch {
            setState(.failed(error.localizedDescription))
            return
        }

        let openLine = self.openLine
        let task = Task { [weak self] in
            do {
                let opened = try await openLine(path)
                guard let self else {
                    opened.close()
                    return
                }
                if Task.isCancelled {
                    opened.close()
                    await self.failConnect(CancellationError(), generation: activeGeneration)
                    return
                }
                await self.finishConnect(opened, generation: activeGeneration)
            } catch {
                guard let self else { return }
                await self.failConnect(error, generation: activeGeneration)
            }
        }
        connectTask = task
        connectWaiters = 1
        await withTaskCancellationHandler {
            await task.value
        } onCancel: { [weak self] in
            Task { await self?.releaseConnectWaiter(generation: activeGeneration) }
        }
    }

    private func finishConnect(_ opened: TerminalLine, generation activeGeneration: Int) {
        guard generation == activeGeneration, !Task.isCancelled else {
            opened.close()
            if generation == activeGeneration {
                connectTask = nil
                connectWaiters = 0
                setState(.disconnected)
            }
            return
        }
        connectTask = nil
        connectWaiters = 0
        line = opened
        startReading(opened, generation: activeGeneration)
    }

    private func failConnect(_ error: Error, generation activeGeneration: Int) {
        guard generation == activeGeneration else { return }
        connectTask = nil
        connectWaiters = 0
        if error is CancellationError || Task.isCancelled {
            setState(.disconnected)
        } else {
            setState(Self.terminalFailureState(for: error))
        }
    }

    private func releaseConnectWaiter(generation activeGeneration: Int) {
        guard generation == activeGeneration, let connectTask else { return }
        connectWaiters = max(0, connectWaiters - 1)
        if connectWaiters == 0 {
            connectTask.cancel()
        }
    }

    func disconnect() {
        generation += 1
        connectTask?.cancel()
        connectTask = nil
        connectWaiters = 0
        receiveTask?.cancel()
        receiveTask = nil
        let active = line
        line = nil
        active?.close()
        setState(.disconnected)
    }

    func sendInput(_ text: String) async throws {
        try await sendInput(Data(text.utf8))
    }

    func sendInput(_ data: Data) async throws {
        switch state {
        case .connected(isHistory: false):
            try await sendFrame(.input(data))
        case .connected(isHistory: true), .exited:
            throw APIError.serverError(statusCode: 409, message: Copy.Terminal.previousOutput)
        default:
            throw APIError.networkError("Terminal isn’t connected.")
        }
    }

    func sendResize(cols: Int, rows: Int) async throws {
        try await sendFrame(.resize(cols: cols, rows: rows))
    }

    private func sendFrame(_ frame: TerminalClientFrame) async throws {
        guard let line else {
            throw APIError.networkError("Terminal isn’t connected.")
        }
        let payload = try frame.encodeData()
        do {
            try await line.send(payload)
        } catch {
            throw APIError.from(error)
        }
    }

    private func startReading(_ active: TerminalLine, generation activeGeneration: Int) {
        let received = active.received
        receiveTask = Task { [weak self] in
            do {
                for try await data in received {
                    guard !Task.isCancelled else { return }
                    guard let socket = self else {
                        active.close()
                        return
                    }
                    await socket.handleFrame(data, active: active, generation: activeGeneration)
                }
                guard !Task.isCancelled else { return }
                await self?.handleStreamEnd(active, generation: activeGeneration, error: nil)
            } catch {
                guard !Task.isCancelled else { return }
                await self?.handleStreamEnd(active, generation: activeGeneration, error: error)
            }
        }
    }

    private func handleFrame(_ data: Data, active: TerminalLine, generation activeGeneration: Int) {
        guard generation == activeGeneration, !didExit, let frame = TerminalServerFrame.decode(data) else {
            return
        }
        switch frame {
        case let .output(bytes):
            tell(.output(bytes))
        case let .ready(isHistory):
            setState(.connected(isHistory: isHistory))
            tell(.ready(isHistory: isHistory))
        case let .exit(code):
            didExit = true
            generation += 1
            closeLocal(active)
            setState(.exited(code: code))
            tell(.exit(code: code))
        case .unknown:
            break
        }
    }

    private func handleStreamEnd(_ active: TerminalLine, generation activeGeneration: Int, error: Error?) {
        guard generation == activeGeneration else { return }
        closeLocal(active)
        guard !didExit else { return }
        if let error {
            if error is CancellationError || Task.isCancelled {
                setState(.disconnected)
            } else {
                setState(Self.terminalFailureState(for: error))
            }
        } else {
            setState(.disconnected)
        }
    }

    private func closeLocal(_ active: TerminalLine) {
        active.close()
        line = nil
        receiveTask = nil
    }

    private func leave(_ id: UUID) {
        listeners[id] = nil
    }

    private func setState(_ newState: State) {
        guard state != newState else { return }
        state = newState
        tell(.state(newState))
    }

    private func tell(_ event: TerminalSocketEvent) {
        for listener in listeners.values {
            listener.yield(event)
        }
    }

    private static func terminalFailureState(for error: Error) -> State {
        if let apiError = error as? APIError {
            switch apiError {
            case let .forbidden(reason):
                return .phoneNotAllowed(reason.isEmpty ? Copy.Terminal.phoneOff : reason)
            case _ where apiError.isMissingRoute:
                return .unavailable
            default:
                return .failed(apiError.localizedDescription)
            }
        }
        return .failed(error.localizedDescription)
    }

    // MARK: - Transports

    private static func isAuthenticatedTerminalError(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        switch apiError {
        case .unauthorized, .forbidden:
            return true
        case let .serverError(statusCode, _):
            return statusCode == 401 || statusCode == 403 || statusCode == 404
        default:
            return false
        }
    }

    private static func open(via api: APIClient, session: URLSession, path: String) async throws -> TerminalLine {
        let routes = await api.sessionFailoverRoutes()
        return try await open(
            routes: routes,
            prepare: { route in
                try await api.prepareTransport(for: route, path: path, timeout: route == .wormhole ? 8 : 5)
            },
            connectDirect: { request in
                try await openDirect(request, session: session)
            },
            connectChannel: { client in
                try await openChannelRaw(client, path: path, timeout: 8)
            }
        )
    }

    /// Tries routes in order, continuing past unauthenticated `prepareTransport` errors and
    /// spoofable `notKnown` replies; stops early only on authenticated 401/403/404 rejections.
    static func open(
        routes: [ActiveRoute],
        prepare: @Sendable (ActiveRoute) async throws -> SessionTransportTarget?,
        connectDirect: @Sendable (URLRequest) async throws -> TerminalLine,
        connectChannel: @Sendable (MacChannel) async throws -> TerminalLine
    ) async throws -> TerminalLine {
        var failures: [Error] = []
        for route in routes {
            let transport: SessionTransportTarget
            do {
                guard let prepared = try await prepare(route) else { continue }
                transport = prepared
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                failures.append(APIError.from(error))
                continue
            }

            do {
                switch transport {
                case let .directWebSocket(request):
                    return try await connectDirect(request)
                case let .channel(client):
                    return try await connectChannel(client)
                }
            } catch is CancellationError {
                throw CancellationError()
            } catch {
                let mayBeFalse = (error as? MacChannelError) == .notKnown
                let mapped = APIError.from(error)
                if !mayBeFalse, isAuthenticatedTerminalError(mapped) {
                    throw mapped
                }
                failures.append(mapped)
            }
        }
        try Task.checkCancellation()
        throw failures.isEmpty ? APIError.notConfigured : APIClient.worst(failures)
    }

    /// Maps a direct WebSocket close frame or pre-upgrade HTTP error. Returns `nil` for clean closes.
    static func directCloseOutcome(
        closeCode: Int,
        closeReason: Data?,
        response: URLResponse?,
        fallback: Error
    ) -> Error? {
        if closeCode == 1000 || closeCode == 1001 {
            return nil
        }
        if closeCode != 0 {
            let reason = closeReason.map { String(decoding: $0, as: UTF8.self) } ?? ""
            return APIError.from(MacChannelError.closed(code: closeCode, reason: reason))
        }
        if let http = response as? HTTPURLResponse {
            if http.statusCode == 401 { return APIError.unauthorized }
            if http.statusCode == 403 { return APIError.forbidden("") }
            if http.statusCode == 404 { return APIError.serverError(statusCode: 404, message: "") }
        }
        return fallback
    }

    static func openDirect(_ request: URLRequest, session: URLSession) async throws -> TerminalLine {
        let task = session.webSocketTask(with: request)
        task.maximumMessageSize = maxWebSocketBytes
        task.resume()
        do {
            try await ping(task)
        } catch {
            let closeCode = task.closeCode.rawValue
            let closeReason = task.closeReason
            let response = task.response
            task.cancel(with: .abnormalClosure, reason: nil)
            if error is CancellationError || Task.isCancelled {
                throw CancellationError()
            }
            if let mapped = Self.directCloseOutcome(
                closeCode: closeCode,
                closeReason: closeReason,
                response: response,
                fallback: APIError.networkError(error.localizedDescription)
            ) {
                throw mapped
            }
            let (stream, continuation) = AsyncThrowingStream<Data, any Error>.makeStream()
            continuation.finish()
            return TerminalLine(
                received: stream,
                send: { _ in throw APIError.networkError("Terminal isn’t connected.") },
                close: {}
            )
        }
        let (stream, continuation) = AsyncThrowingStream<Data, any Error>.makeStream()
        let reading = Task {
            do {
                while true {
                    switch try await task.receive() {
                    case let .data(data):
                        continuation.yield(data)
                    case let .string(text):
                        continuation.yield(Data(text.utf8))
                    @unknown default:
                        break
                    }
                }
            } catch {
                if error is CancellationError || Task.isCancelled {
                    continuation.finish()
                    return
                }
                if let mapped = Self.directCloseOutcome(
                    closeCode: task.closeCode.rawValue,
                    closeReason: task.closeReason,
                    response: task.response,
                    fallback: error
                ) {
                    continuation.finish(throwing: mapped)
                } else {
                    continuation.finish()
                }
            }
        }
        return TerminalLine(
            received: stream,
            send: { payload in
                try await task.send(.string(String(decoding: payload, as: UTF8.self)))
            },
            close: {
                reading.cancel()
                task.cancel(with: .goingAway, reason: nil)
            }
        )
    }

    static func openChannel(_ channel: MacChannel, path: String, timeout: TimeInterval = 8) async throws -> TerminalLine {
        do {
            return try await openChannelRaw(channel, path: path, timeout: timeout)
        } catch {
            throw APIError.from(error)
        }
    }

    private static func openChannelRaw(_ channel: MacChannel, path: String, timeout: TimeInterval = 8) async throws -> TerminalLine {
        guard path.hasPrefix("/"),
              path.utf8.allSatisfy({ $0 >= 0x21 && $0 <= 0x7e }) else {
            throw APIError.invalidURL(path)
        }
        let id = UUID().uuidString.lowercased()
        try await channel.openChannel(channelID: id, path: path, timeout: timeout)
        let (stream, continuation) = AsyncThrowingStream<Data, any Error>.makeStream()
        await channel.listen(channelID: id) { data in
            continuation.yield(data)
        } onClose: { code, reason in
            if code == 1000 || code == 1001 {
                continuation.finish()
            } else {
                continuation.finish(throwing: APIError.from(MacChannelError.closed(code: code, reason: reason)))
            }
        }
        return TerminalLine(
            received: stream,
            send: { payload in
                try await channel.sendChannelEvent(channelID: id, payloadData: payload)
            },
            close: {
                Task { await channel.closeChannel(channelID: id) }
            }
        )
    }

    private static func ping(_ task: URLSessionWebSocketTask) async throws {
        try await withTaskCancellationHandler {
            try await withThrowingTaskGroup(of: Void.self) { group in
                group.addTask {
                    try await withCheckedThrowingContinuation { (done: CheckedContinuation<Void, any Error>) in
                        task.sendPing { error in
                            if let error { done.resume(throwing: error) } else { done.resume() }
                        }
                    }
                }
                group.addTask {
                    try await Task.sleep(for: .seconds(8))
                    task.cancel()
                    throw APIError.networkError("No answer to a ping.")
                }
                defer { group.cancelAll() }
                try await group.next()
            }
        } onCancel: {
            task.cancel()
        }
    }
}
