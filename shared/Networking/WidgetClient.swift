import Darwin
import Foundation
import Network

enum WidgetClientError: LocalizedError, Equatable, Sendable {
    case notPaired
    case invalidSessionID
    case unauthorized
    case forbidden(String)
    case serverError(statusCode: Int, message: String)
    case networkError(String)
    case decodingError

    var statusCode: Int? {
        switch self {
        case .unauthorized: return 401
        case .forbidden: return 403
        case let .serverError(statusCode, _): return statusCode
        default: return nil
        }
    }

    var errorDescription: String? {
        switch self {
        case .notPaired:
            return GlanceCopy.intentNotPaired
        case .invalidSessionID:
            return GlanceCopy.linkInvalid
        case .unauthorized:
            return GlanceCopy.pairFirst
        case let .forbidden(message):
            return message.isEmpty ? GlanceCopy.intentRequestFailed : message
        case let .serverError(_, message):
            return message.isEmpty ? GlanceCopy.intentRequestFailed : message
        case let .networkError(message):
            return message.isEmpty ? GlanceCopy.intentRequestFailed : message
        case .decodingError:
            return GlanceCopy.intentRequestFailed
        }
    }
}

struct WidgetHTTPResponse: Equatable, Sendable {
    let statusCode: Int
    let body: Data
}

protocol WidgetTransport: Sendable {
    func send(
        method: String,
        path: String,
        body: Data?,
        credentials: WidgetConnectionCredentials,
        timeout: TimeInterval
    ) async throws -> WidgetHTTPResponse
}

/// Lightweight client for widget extensions (`GET /api/glance`, legacy `GET /api/sessions`, and
/// `PATCH /api/sessions/{id}` for `Later` and `Pin`) without pulling in `APIClient.swift` or `Copy.swift`.
struct WidgetClient: Sendable {
    static let maxResponseBytes = 1024 * 1024

    let credentialsStore: any WidgetConnectionReading
    let snapshotStore: GlanceSnapshotStore?
    let transport: any WidgetTransport
    let timeout: TimeInterval
    let now: @Sendable () -> Date

    init(
        credentialsStore: any WidgetConnectionReading = WidgetConnectionStore.shared,
        snapshotStore: GlanceSnapshotStore? = nil,
        transport: any WidgetTransport = DefaultWidgetTransport(),
        timeout: TimeInterval = 8,
        now: @escaping @Sendable () -> Date = Date.init
    ) {
        self.credentialsStore = credentialsStore
        self.snapshotStore = snapshotStore
        self.transport = transport
        self.timeout = timeout
        self.now = now
    }

    func fetchGlance() async throws -> GlanceSnapshot {
        let credentials = try loadCredentials()
        do {
            let response = try await transport.send(
                method: "GET",
                path: "/api/glance",
                body: nil,
                credentials: credentials,
                timeout: timeout
            )
            if response.statusCode == 404 {
                return try await fetchLegacyGlance(credentials: credentials)
            }
            try Self.checkStatus(response)
            guard Self.isValidGlancePayload(response.body),
                  var snapshot = try? JSONDecoder().decode(GlanceSnapshot.self, from: response.body) else {
                throw WidgetClientError.decodingError
            }
            if !Self.hasExplicitSupportsPinLater(in: response.body) {
                // `GET /api/glance` only exists on helpers that also support `pinned` and `later`.
                snapshot.supportsPinLater = true
            }
            if snapshot.updatedAt <= 0 {
                snapshot.updatedAt = now().timeIntervalSince1970
            }
            snapshot.lastFailedAt = nil
            snapshotStore?.save(snapshot)
            return snapshot
        } catch {
            if Self.shouldRecordFailure(for: error, isMutation: false) {
                snapshotStore?.recordFailure(at: now())
            }
            throw Self.wrapError(error)
        }
    }

    func pinSession(id: String, pinned: Bool) async throws {
        struct Body: Encodable {
            let pinned: Bool
        }
        let cleanID = try Self.safeSessionID(id)
        let credentials = try loadCredentials()
        let path = try Self.sessionPath(for: cleanID)
        let body = try JSONEncoder().encode(Body(pinned: pinned))
        do {
            let response = try await transport.send(
                method: "PATCH",
                path: path,
                body: body,
                credentials: credentials,
                timeout: timeout
            )
            try Self.checkStatus(response)
            if let snapshotStore, var snapshot = snapshotStore.load(), snapshot.top?.sessionID == cleanID {
                snapshot.top?.pinned = pinned
                snapshotStore.save(snapshot)
            }
        } catch {
            if Self.shouldRecordFailure(for: error, isMutation: true) {
                snapshotStore?.recordFailure(at: now())
            }
            throw Self.wrapError(error)
        }
    }

    func snoozeSession(id: String, later: String) async throws {
        struct Body: Encodable {
            let later: String
        }
        let cleanID = try Self.safeSessionID(id)
        let credentials = try loadCredentials()
        let path = try Self.sessionPath(for: cleanID)
        let body = try JSONEncoder().encode(Body(later: later))
        do {
            let response = try await transport.send(
                method: "PATCH",
                path: path,
                body: body,
                credentials: credentials,
                timeout: timeout
            )
            try Self.checkStatus(response)
        } catch {
            if Self.shouldRecordFailure(for: error, isMutation: true) {
                snapshotStore?.recordFailure(at: now())
            }
            throw Self.wrapError(error)
        }
    }

    func snoozeSessionOneHour(id: String, from date: Date? = nil) async throws {
        let target = (date ?? now()).addingTimeInterval(3600)
        try await snoozeSession(id: id, later: GlanceTimestamp.formatISO8601(target))
    }

    func unsnoozeSession(id: String) async throws {
        try await snoozeSession(id: id, later: "off")
    }

    /// Validates a session identifier before interpolating it into a request path.
    static func safeSessionID(_ raw: String) throws -> String {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              trimmed != ".",
              trimmed != "..",
              !trimmed.contains("/"),
              !trimmed.contains("\\"),
              !trimmed.contains("?"),
              !trimmed.contains("#"),
              !trimmed.contains("%"),
              trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            throw WidgetClientError.invalidSessionID
        }
        return trimmed
    }

    /// Builds a fallback snapshot from `GET /api/sessions` for older helpers lacking `GET /api/glance`.
    static func legacySnapshot(from data: Data, now: Date) throws -> GlanceSnapshot {
        struct LegacyResponse: Decodable {
            let sessions: [LegacySession]
            let archivedCount: Int?

            enum CodingKeys: String, CodingKey {
                case sessions
                case archivedCount = "archived_count"
            }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                sessions = try c.decode([LossyLegacySession].self, forKey: .sessions).compactMap(\.value)
                archivedCount = (try? c.decodeIfPresent(Int.self, forKey: .archivedCount)) ?? nil
            }
        }

        struct LossyLegacySession: Decodable {
            let value: LegacySession?
            init(from decoder: Decoder) throws {
                value = try? LegacySession(from: decoder)
            }
        }

        struct LegacySession: Decodable {
            let id: String
            let title: String
            let workspacePath: String
            let copyOf: String?
            let updatedAt: String
            let activeStartedAt: String?
            let isActive: Bool
            let hasPendingApproval: Bool
            let hasPendingQuestion: Bool
            let pinned: Bool
            let laterUntil: String?
            let archivedAt: String?
            let work: LegacyWork?

            enum CodingKeys: String, CodingKey {
                case id, title, pinned, work
                case workspacePath = "workspace_path"
                case copyOf = "copy_of"
                case updatedAt = "updated_at"
                case activeStartedAt = "active_started_at"
                case isActive = "is_active"
                case hasPendingApproval = "has_pending_approval"
                case hasPendingQuestion = "has_pending_question"
                case laterUntil = "later_until"
                case archivedAt = "archived_at"
            }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                id = try c.decode(String.self, forKey: .id)
                title = (try? c.decodeIfPresent(String.self, forKey: .title)) ?? id
                workspacePath = (try? c.decodeIfPresent(String.self, forKey: .workspacePath)) ?? ""
                copyOf = try? c.decodeIfPresent(String.self, forKey: .copyOf)
                updatedAt = (try? c.decodeIfPresent(String.self, forKey: .updatedAt)) ?? ""
                activeStartedAt = try? c.decodeIfPresent(String.self, forKey: .activeStartedAt)
                isActive = (try? c.decodeIfPresent(Bool.self, forKey: .isActive)) ?? false
                hasPendingApproval = (try? c.decodeIfPresent(Bool.self, forKey: .hasPendingApproval)) ?? false
                hasPendingQuestion = (try? c.decodeIfPresent(Bool.self, forKey: .hasPendingQuestion)) ?? false
                pinned = (try? c.decodeIfPresent(Bool.self, forKey: .pinned)) ?? false
                laterUntil = try? c.decodeIfPresent(String.self, forKey: .laterUntil)
                archivedAt = try? c.decodeIfPresent(String.self, forKey: .archivedAt)
                work = try? c.decodeIfPresent(LegacyWork.self, forKey: .work)
            }
        }

        struct LegacyWork: Decodable {
            let state: String
            let why: String
            let line: String
            let order: Int?
            let asks: LegacyAsks?

            enum CodingKeys: String, CodingKey {
                case state
                case why
                case line
                case order
                case asks
            }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                state = try c.decode(String.self, forKey: .state)
                why = (try? c.decodeIfPresent(String.self, forKey: .why)) ?? ""
                line = (try? c.decodeIfPresent(String.self, forKey: .line)) ?? ""
                order = try? c.decodeIfPresent(Int.self, forKey: .order)
                asks = try? c.decodeIfPresent(LegacyAsks.self, forKey: .asks)
            }
        }

        struct LegacyAsks: Decodable {
            let atStake: Bool
            let fitsBanner: Bool

            enum CodingKeys: String, CodingKey {
                case atStake = "at_stake"
                case fitsBanner = "fits_banner"
            }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                atStake = (try? c.decodeIfPresent(Bool.self, forKey: .atStake)) ?? true
                fitsBanner = (try? c.decodeIfPresent(Bool.self, forKey: .fitsBanner)) ?? false
            }
        }

        guard let decoded = try? JSONDecoder().decode(LegacyResponse.self, from: data) else {
            throw WidgetClientError.decodingError
        }

        var needsYou = 0
        var working = 0
        var ready = 0
        var ranked: [(rank: Int, order: Int, session: LegacySession, state: String)] = []

        for session in decoded.sessions {
            if let archived = session.archivedAt?.trimmingCharacters(in: .whitespacesAndNewlines), !archived.isEmpty {
                continue
            }
            if isSnoozed(laterUntil: session.laterUntil, now: now) {
                continue
            }
            let state: String
            if let workState = session.work?.state {
                state = workState
            } else if session.hasPendingApproval || session.hasPendingQuestion {
                state = "needs_you"
            } else {
                state = session.isActive ? "working" : "done"
            }
            let rank: Int
            switch state {
            case "needs_you":
                needsYou += 1
                rank = 0
            case "working":
                working += 1
                rank = 1
            case "ready":
                ready += 1
                rank = 2
            default:
                continue
            }
            ranked.append((rank, session.work?.order ?? Int.max, session, state))
        }

        let topEntry = ranked.min { lhs, rhs in
            if lhs.rank != rhs.rank { return lhs.rank < rhs.rank }
            if lhs.order != rhs.order { return lhs.order < rhs.order }
            if lhs.session.updatedAt != rhs.session.updatedAt { return lhs.session.updatedAt > rhs.session.updatedAt }
            return lhs.session.id < rhs.session.id
        }

        let topSession: GlanceTopSession? = topEntry.map { entry in
            let session = entry.session
            let rawCopy = session.copyOf?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            let rawWorkspace = session.workspacePath.trimmingCharacters(in: .whitespacesAndNewlines)
            let projectPath = !rawCopy.isEmpty ? rawCopy : rawWorkspace
            let projectName: String?
            if projectPath.isEmpty {
                projectName = nil
            } else {
                let last = URL(fileURLWithPath: projectPath).lastPathComponent
                projectName = last.isEmpty || last == "/" ? nil : last
            }
            return GlanceTopSession(
                sessionID: session.id,
                title: session.title,
                project: projectName,
                line: session.work?.line ?? "",
                state: entry.state,
                why: session.work?.why,
                pinned: session.pinned,
                atStake: session.work?.asks?.atStake ?? true,
                fitsBanner: session.work?.asks?.fitsBanner ?? false,
                startedAt: session.activeStartedAt.flatMap(GlanceTimestamp.parseISO8601)?.timeIntervalSince1970
            )
        }

        let earliestStart = ranked
            .filter { $0.state == "needs_you" || $0.state == "working" }
            .compactMap { $0.session.activeStartedAt.flatMap(GlanceTimestamp.parseISO8601)?.timeIntervalSince1970 }
            .min()

        let counts = GlanceCounts(needsYou: needsYou, working: working, ready: ready)
        return GlanceSnapshot(
            updatedAt: now.timeIntervalSince1970,
            lastFailedAt: nil,
            counts: counts,
            phase: counts.phase,
            startedAt: earliestStart,
            top: topSession,
            limits: [],
            widgets: [],
            supportsPinLater: decoded.archivedCount != nil
        )
    }

    private func fetchLegacyGlance(
        credentials: WidgetConnectionCredentials
    ) async throws -> GlanceSnapshot {
        let response = try await transport.send(
            method: "GET",
            path: "/api/sessions",
            body: nil,
            credentials: credentials,
            timeout: timeout
        )
        try Self.checkStatus(response)
        let snapshot = try Self.legacySnapshot(from: response.body, now: now())
        snapshotStore?.save(snapshot)
        return snapshot
    }

    private static func isValidGlancePayload(_ data: Data) -> Bool {
        struct Probe: Decodable {
            let counts: GlanceCounts?
            let hasUpdatedAt: Bool

            enum CodingKeys: String, CodingKey {
                case counts
                case updatedAt = "updated_at"
            }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                counts = try c.decodeIfPresent(GlanceCounts.self, forKey: .counts)
                hasUpdatedAt = GlanceTimestamp.decode(c, forKey: .updatedAt) != nil
            }
        }
        guard let probe = try? JSONDecoder().decode(Probe.self, from: data) else {
            return false
        }
        return probe.counts != nil || probe.hasUpdatedAt
    }

    private static func shouldRecordFailure(for error: Error, isMutation: Bool) -> Bool {
        if error is CancellationError {
            return false
        }
        if isMutation,
           let status = (error as? WidgetClientError)?.statusCode,
           (400...499).contains(status),
           status != 401,
           status != 403 {
            return false
        }
        return true
    }

    private func loadCredentials() throws -> WidgetConnectionCredentials {
        guard let credentials = credentialsStore.load(), credentials.isConfigured else {
            throw WidgetClientError.notPaired
        }
        return credentials
    }

    private static func sessionPath(for cleanID: String) throws -> String {
        var components = URLComponents()
        components.path = "/api/sessions/\(cleanID)"
        guard let path = components.string, path.hasPrefix("/api/sessions/") else {
            throw WidgetClientError.invalidSessionID
        }
        return path
    }

    private static func hasExplicitSupportsPinLater(in data: Data) -> Bool {
        struct Probe: Decodable {
            let supportsPinLater: Bool?
            enum CodingKeys: String, CodingKey {
                case supportsPinLater = "supports_pin_later"
            }
        }
        return (try? JSONDecoder().decode(Probe.self, from: data).supportsPinLater) != nil
    }

    private static func isSnoozed(laterUntil: String?, now: Date) -> Bool {
        guard let raw = laterUntil?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return false
        }
        if raw == "needs_you" {
            return true
        }
        guard let wakeDate = GlanceTimestamp.parseISO8601(raw) else {
            return false
        }
        return wakeDate > now
    }

    private static func checkStatus(_ response: WidgetHTTPResponse) throws {
        switch response.statusCode {
        case 200...299:
            return
        case 401:
            throw WidgetClientError.unauthorized
        case 403:
            throw WidgetClientError.forbidden(extractErrorMessage(from: response.body))
        default:
            throw WidgetClientError.serverError(
                statusCode: response.statusCode,
                message: extractErrorMessage(from: response.body)
            )
        }
    }

    private static func extractErrorMessage(from data: Data) -> String {
        guard !data.isEmpty,
              let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return ""
        }
        if let detail = object["detail"] as? String { return detail }
        if let inner = object["detail"] as? [String: Any], let message = inner["message"] as? String {
            return message
        }
        if let message = object["message"] as? String { return message }
        if let error = object["error"] as? String { return error }
        return ""
    }

    private static func wrapError(_ error: Error) -> Error {
        if let widgetError = error as? WidgetClientError { return widgetError }
        if error is CancellationError { return error }
        return WidgetClientError.networkError(error.localizedDescription)
    }
}

// MARK: - Default Noise + Loopback Transport

/// Talks directly to the paired Mac over Noise_IKpsk2 (TCP for LAN/Tailscale, WebSocket for relay)
/// or loopback HTTP on macOS, keeping one short-lived stream in memory at a time.
struct DefaultWidgetTransport: WidgetTransport {
    private static let frameHeaderBytes = 5
    private static let flowWindow = 1024 * 1024
    private static let frameOverhead = 256
    private static let chunkSize = Noise.maxPacket - Noise.tagSize - frameHeaderBytes

    /// Matches `APIClient.about` so widget connections never overwrite the paired device record on the Mac.
    static let defaultAbout: [String: String] = {
        var system = utsname()
        uname(&system)
        let machine = withUnsafeBytes(of: &system.machine) { String(decoding: $0.prefix { $0 != 0 }, as: UTF8.self) }
        let model = ProcessInfo.processInfo.environment["SIMULATOR_MODEL_IDENTIFIER"] ?? machine
        let version = Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String
        return ["name": String(model.prefix { $0.isLetter }), "model": model, "app": version ?? ""]
    }()

    static func encodedIntro(about: [String: String] = defaultAbout) throws -> Data {
        try JSONEncoder().encode(about)
    }

    /// Caps non-final LAN and Tailscale probes so away-from-home intents reach the relay quickly.
    static func routeTimeout(for route: WidgetRoute, isLast: Bool, timeout: TimeInterval) -> TimeInterval {
        switch route {
        case .wormhole:
            return max(timeout, 6)
        case .lan:
            return isLast ? timeout : min(timeout, 1.8)
        case .tailscale:
            return isLast ? timeout : min(timeout, 2.0)
        }
    }

    func send(
        method: String,
        path: String,
        body: Data?,
        credentials: WidgetConnectionCredentials,
        timeout: TimeInterval
    ) async throws -> WidgetHTTPResponse {
        if credentials.isThisMac {
            return try await sendLoopback(
                method: method,
                path: path,
                body: body,
                credentials: credentials,
                timeout: timeout
            )
        }

        guard let keys = credentials.keys else {
            throw WidgetClientError.notPaired
        }
        let routes = credentials.availableRoutes
        guard !routes.isEmpty else {
            throw WidgetClientError.notPaired
        }

        let isSafeRead = method.uppercased() == "GET" || method.uppercased() == "HEAD"
        var failures: [WidgetClientError] = []

        for route in routes {
            let routeTimeout = Self.routeTimeout(for: route, isLast: route == routes.last, timeout: timeout)
            do {
                return try await performNoiseRequest(
                    route: route,
                    method: method,
                    path: path,
                    body: body,
                    credentials: credentials,
                    keys: keys,
                    timeout: routeTimeout
                )
            } catch is CancellationError {
                throw CancellationError()
            } catch let failure as WidgetRouteFailure {
                if failure.didSendRequest && !isSafeRead {
                    throw failure.error
                }
                failures.append(failure.error)
            } catch let error as WidgetClientError {
                failures.append(error)
            } catch {
                failures.append(.networkError(error.localizedDescription))
            }
        }

        throw Self.worst(failures)
    }

    private func sendLoopback(
        method: String,
        path: String,
        body: Data?,
        credentials: WidgetConnectionCredentials,
        timeout: TimeInterval
    ) async throws -> WidgetHTTPResponse {
        guard let baseURL = credentials.effectiveLoopbackURL,
              path.hasPrefix("/"),
              let url = URL(string: baseURL + path) else {
            throw WidgetClientError.networkError(GlanceCopy.invalidLoopbackAddress)
        }

        let config = URLSessionConfiguration.ephemeral
        config.waitsForConnectivity = false
        config.timeoutIntervalForRequest = timeout
        config.timeoutIntervalForResource = timeout
        let session = URLSession(configuration: config, delegate: WidgetNoRedirectDelegate(), delegateQueue: nil)
        defer { session.finishTasksAndInvalidate() }

        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: timeout)
        request.httpMethod = method
        if method != "GET" { request.setValue("1", forHTTPHeaderField: "X-Hypergravity-Sure") }
        request.httpBody = body
        request.setValue(AppLanguage.current, forHTTPHeaderField: "Accept-Language")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        request.setValue("Bearer \(credentials.token)", forHTTPHeaderField: "Authorization")
        if body != nil {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }

        let (data, response): (Data, URLResponse)
        do {
            (data, response) = try await session.data(for: request)
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            throw WidgetClientError.networkError(error.localizedDescription)
        }
        guard let http = response as? HTTPURLResponse else {
            throw WidgetClientError.networkError(GlanceCopy.invalidResponse)
        }
        if (300...399).contains(http.statusCode) {
            throw WidgetClientError.networkError(GlanceCopy.unexpectedRedirect)
        }
        guard data.count <= WidgetClient.maxResponseBytes else {
            throw WidgetClientError.serverError(statusCode: 413, message: "")
        }
        return WidgetHTTPResponse(statusCode: http.statusCode, body: data)
    }

    private func performNoiseRequest(
        route: WidgetRoute,
        method: String,
        path: String,
        body: Data?,
        credentials: WidgetConnectionCredentials,
        keys: PhoneKeys,
        timeout: TimeInterval
    ) async throws -> WidgetHTTPResponse {
        guard let line = makeLine(route: route, credentials: credentials) else {
            throw WidgetRouteFailure(error: .networkError(GlanceCopy.routeIsNotConfigured), didSendRequest: false)
        }
        let sentFlag = WidgetAtomicFlag()

        return try await withTaskCancellationHandler {
            try await withThrowingTaskGroup(of: WidgetHTTPResponse.self) { group in
                group.addTask {
                    defer { line.close() }
                    do {
                        return try await Self.exchange(
                            line: line,
                            keys: keys,
                            method: method,
                            path: path,
                            body: body,
                            sentFlag: sentFlag
                        )
                    } catch let error as WidgetClientError {
                        throw WidgetRouteFailure(error: error, didSendRequest: sentFlag.get())
                    } catch let failure as WidgetRouteFailure {
                        throw failure
                    } catch {
                        throw WidgetRouteFailure(
                            error: .networkError(error.localizedDescription),
                            didSendRequest: sentFlag.get()
                        )
                    }
                }
                group.addTask {
                    try await Task.sleep(for: .seconds(timeout))
                    line.close()
                    throw WidgetRouteFailure(
                        error: .networkError(GlanceCopy.timedOut),
                        didSendRequest: sentFlag.get()
                    )
                }
                guard let result = try await group.next() else {
                    throw WidgetRouteFailure(error: .networkError(GlanceCopy.endedEarly), didSendRequest: sentFlag.get())
                }
                group.cancelAll()
                return result
            }
        } onCancel: {
            line.close()
        }
    }

    private static func exchange(
        line: any WidgetLine,
        keys: PhoneKeys,
        method: String,
        path: String,
        body: Data?,
        sentFlag: WidgetAtomicFlag
    ) async throws -> WidgetHTTPResponse {
        struct HeadFrame: Encodable {
            let method: String
            let path: String
            let headers: [String: String]
            let body: Bool
        }
        struct ResponseHead: Decodable {
            let status: Int
        }

        try await line.open()
        let greeting = try keys.greet()
        line.write(greeting.hello)
        let answer = try await line.read()
        if answer == Data([0]) {
            throw WidgetClientError.unauthorized
        }
        let noise = try greeting.finish(answer)

        let intro = try Self.encodedIntro()
        line.write(try sealFrame(kind: "N", stream: 0, payload: intro, noise: noise))

        var headers = ["Accept": "application/json", "Accept-Language": AppLanguage.current]
        if method != "GET" { headers["X-Hypergravity-Sure"] = "1" }
        if body != nil {
            headers["Content-Type"] = "application/json"
        }
        let headData = try JSONEncoder().encode(
            HeadFrame(method: method, path: path, headers: headers, body: body != nil)
        )
        guard headData.count <= chunkSize else {
            throw WidgetClientError.serverError(statusCode: 413, message: "")
        }

        sentFlag.set()
        line.write(try sealFrame(kind: "H", stream: 1, payload: headData, noise: noise))
        if let body {
            if body.isEmpty {
                line.write(try sealFrame(kind: "E", stream: 1, payload: Data(), noise: noise))
            } else {
                var offset = body.startIndex
                while offset < body.endIndex {
                    let end = min(offset + chunkSize, body.endIndex)
                    let slice = Data(body[offset..<end])
                    let kind: Character = end == body.endIndex ? "E" : "D"
                    line.write(try sealFrame(kind: kind, stream: 1, payload: slice, noise: noise))
                    offset = end
                }
            }
        }

        var hasHead = false
        var status = 0
        var whole = Data()
        var taken = 0

        while true {
            let packet = try await line.read()
            let frame = try noise.open(packet)
            guard frame.count >= frameHeaderBytes else {
                throw WidgetClientError.networkError(GlanceCopy.invalidFrame)
            }
            let kind = frame[frame.startIndex]
            let streamNumber = frame.dropFirst().prefix(4).reduce(UInt32(0)) { $0 << 8 | UInt32($1) }
            let payload = Data(frame.dropFirst(frameHeaderBytes))

            if kind == UInt8(ascii: "Q") {
                continue
            }
            if streamNumber == 0 {
                if kind == UInt8(ascii: "X") {
                    throw WidgetClientError.unauthorized
                }
                throw WidgetClientError.networkError(GlanceCopy.unexpectedControlFrame)
            }
            guard streamNumber == 1 else {
                continue
            }

            switch kind {
            case UInt8(ascii: "H"):
                guard !hasHead,
                      let decoded = try? JSONDecoder().decode(ResponseHead.self, from: payload) else {
                    throw WidgetClientError.networkError(GlanceCopy.invalidResponseHeader)
                }
                status = decoded.status
                hasHead = true
            case UInt8(ascii: "D"), UInt8(ascii: "E"):
                guard hasHead else {
                    throw WidgetClientError.networkError(GlanceCopy.missingResponseHeader)
                }
                guard whole.count + payload.count <= WidgetClient.maxResponseBytes else {
                    throw WidgetClientError.serverError(statusCode: 413, message: "")
                }
                whole.append(payload)
                if kind == UInt8(ascii: "E") {
                    return WidgetHTTPResponse(statusCode: status, body: whole)
                }
                taken += frameOverhead + payload.count
                if taken >= flowWindow / 4 {
                    let credit = withUnsafeBytes(of: UInt32(taken).bigEndian) { Data($0) }
                    line.write(try sealFrame(kind: "G", stream: 1, payload: credit, noise: noise))
                    taken = 0
                }
            case UInt8(ascii: "X"):
                let code = payload.count >= 2 ? (Int(payload[0]) << 8 | Int(payload[1])) : 1006
                let reason = payload.count > 2 ? String(decoding: payload.dropFirst(2), as: UTF8.self) : ""
                switch code {
                case 4401: throw WidgetClientError.unauthorized
                case 4403: throw WidgetClientError.forbidden(reason)
                case 4404: throw WidgetClientError.serverError(statusCode: 404, message: reason)
                default: throw WidgetClientError.networkError(reason)
                }
            default:
                throw WidgetClientError.networkError(GlanceCopy.unexpectedFrameKind)
            }
        }
    }

    private static func sealFrame(
        kind: Character,
        stream: UInt32,
        payload: Data,
        noise: NoiseChannel
    ) throws -> Data {
        var frame = Data(capacity: frameHeaderBytes + payload.count)
        frame.append(kind.asciiValue ?? 0)
        withUnsafeBytes(of: stream.bigEndian) { frame.append(contentsOf: $0) }
        frame.append(payload)
        return try noise.seal(frame)
    }

    private func makeLine(route: WidgetRoute, credentials: WidgetConnectionCredentials) -> (any WidgetLine)? {
        switch route {
        case .lan:
            return WidgetTCPLine(base: credentials.lanURL)
        case .tailscale:
            return credentials.tailscaleURL.flatMap(WidgetTCPLine.init(base:))
        case .wormhole:
            guard let relay = credentials.wormholeURL,
                  let room = credentials.wormholeRoomID,
                  let proof = credentials.wormholeKey else {
                return nil
            }
            return WidgetRelayLine(relay: relay, room: room, proof: proof)
        }
    }

    private static func worst(_ failures: [WidgetClientError]) -> WidgetClientError {
        failures.first(where: { $0 == .unauthorized })
            ?? failures.first(where: {
                if case .networkError = $0 { return true }
                return false
            })
            ?? failures.last
            ?? .notPaired
    }
}

private struct WidgetRouteFailure: Error {
    let error: WidgetClientError
    let didSendRequest: Bool
}

private final class WidgetAtomicFlag: @unchecked Sendable {
    private let lock = NSLock()
    private var value = false

    func get() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        return value
    }

    func set() {
        lock.lock()
        value = true
        lock.unlock()
    }
}

private protocol WidgetLine: AnyObject, Sendable {
    func open() async throws
    func read() async throws -> Data
    func write(_ packet: Data)
    func close()
}

private final class WidgetNoRedirectDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession,
        task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse,
        newRequest request: URLRequest,
        completionHandler: @escaping (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}

private final class WidgetOnce: @unchecked Sendable {
    private let lock = NSLock()
    private var continuation: CheckedContinuation<Void, Error>?
    private var result: Result<Void, Error>?

    func wait() async throws {
        try await withCheckedThrowingContinuation { continuation in
            lock.lock()
            let known = result
            if known == nil { self.continuation = continuation }
            lock.unlock()
            if let known { continuation.resume(with: known) }
        }
    }

    func end(with result: Result<Void, Error>) {
        lock.lock()
        let waiting = continuation
        continuation = nil
        if self.result == nil { self.result = result }
        lock.unlock()
        waiting?.resume(with: result)
    }
}

private final class WidgetTCPLine: WidgetLine, @unchecked Sendable {
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "net.oovra.hypergravity.widget.line", qos: .userInitiated)
    private let ready = WidgetOnce()
    private var buffer = Data()
    private var offset = 0

    init?(base: String) {
        guard let normalized = WidgetConnectionCredentials.validatedBaseURL(base),
              let parts = URLComponents(string: normalized),
              let host = parts.host,
              !host.isEmpty,
              let port = UInt16(exactly: parts.port ?? 80).flatMap(NWEndpoint.Port.init(rawValue:)) else {
            return nil
        }
        let tcp = NWProtocolTCP.Options()
        tcp.noDelay = true
        let parameters = NWParameters(tls: nil, tcp: tcp)
        parameters.preferNoProxies = true
        if Self.isAtHome(host) {
            parameters.prohibitedInterfaceTypes = [.cellular]
        }
        let cleanHost = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        connection = NWConnection(host: NWEndpoint.Host(cleanHost), port: port, using: parameters)
    }

    private static func isAtHome(_ host: String) -> Bool {
        if host.lowercased().hasSuffix(".local") { return true }
        guard let address = IPv4Address(host)?.rawValue else { return false }
        switch (address[0], address[1]) {
        case (10, _), (192, 168), (169, 254): return true
        case (172, let second): return (16...31).contains(second)
        default: return false
        }
    }

    func open() async throws {
        connection.stateUpdateHandler = { [weak self] state in
            switch state {
            case .ready:
                self?.ready.end(with: .success(()))
            case let .waiting(error), let .failed(error):
                self?.ready.end(with: .failure(WidgetClientError.networkError(error.localizedDescription)))
                self?.close()
            default:
                break
            }
        }
        connection.start(queue: queue)
        try await ready.wait()
    }

    func read() async throws -> Data {
        while true {
            if buffer.count - offset >= 2 {
                let bodyStart = offset + 2
                let bodyEnd = bodyStart + (Int(buffer[offset]) << 8) + Int(buffer[offset + 1])
                if buffer.count >= bodyEnd {
                    let packet = Data(buffer.subdata(in: bodyStart..<bodyEnd))
                    offset = bodyEnd
                    return packet
                }
            }
            if offset > 0 {
                buffer.removeSubrange(0..<offset)
                offset = 0
            }
            buffer.append(try await receiveMore())
        }
    }

    private func receiveMore() async throws -> Data {
        try await withCheckedThrowingContinuation { continuation in
            connection.receive(minimumIncompleteLength: 1, maximumLength: 128 * 1024) { data, _, _, error in
                if let data, !data.isEmpty {
                    continuation.resume(returning: data)
                } else {
                    let message = error?.localizedDescription ?? GlanceCopy.connectionClosed
                    continuation.resume(throwing: WidgetClientError.networkError(message))
                }
            }
        }
    }

    func write(_ packet: Data) {
        guard packet.count <= Noise.maxPacket else { return }
        var framed = Data(capacity: 2 + packet.count)
        framed.append(UInt8(packet.count >> 8))
        framed.append(UInt8(packet.count & 0xff))
        framed.append(packet)
        connection.send(content: framed, completion: .contentProcessed { _ in })
    }

    func close() {
        ready.end(with: .failure(WidgetClientError.networkError(GlanceCopy.connectionClosed)))
        connection.cancel()
    }
}

private final class WidgetRelayLine: WidgetLine, @unchecked Sendable {
    private let session: URLSession
    private let task: URLSessionWebSocketTask
    private let lock = NSLock()
    private var queue: [String] = []
    private var isSending = false

    init?(relay: String, room: String, proof: String) {
        guard let normalized = WidgetConnectionCredentials.validatedWormholeRelayURL(relay),
              normalized.hasPrefix("http"),
              WidgetConnectionCredentials.isValidWormholeRoomID(room),
              WidgetConnectionCredentials.isValidWormholeKey(proof),
              let url = URL(string: "ws\(normalized.dropFirst(4))/v1/wormhole/\(room)") else {
            return nil
        }
        var request = URLRequest(url: url)
        request.setValue(AppLanguage.current, forHTTPHeaderField: "Accept-Language")
        request.setValue("client", forHTTPHeaderField: "X-Wormhole-Role")
        request.setValue(proof, forHTTPHeaderField: "X-Wormhole-Auth")
        let config = URLSessionConfiguration.ephemeral
        config.waitsForConnectivity = false
        session = URLSession(configuration: config, delegate: WidgetNoRedirectDelegate(), delegateQueue: nil)
        task = session.webSocketTask(with: request)
        task.maximumMessageSize = 90_000
    }

    func open() async throws {
        task.resume()
    }

    private struct ControlFrame: Decodable {
        let online: Bool?
    }

    private var refusal: WidgetClientError? {
        switch (task.response as? HTTPURLResponse)?.statusCode {
        case 401, 403: return .unauthorized
        case 429: return .networkError(GlanceCopy.tooManyDevicesAreConnectedTo)
        case 503: return .networkError(GlanceCopy.yourMacIsntConnectedToThe)
        default: return nil
        }
    }

    func read() async throws -> Data {
        while true {
            let message: URLSessionWebSocketTask.Message
            do {
                message = try await task.receive()
            } catch {
                throw refusal ?? WidgetClientError.networkError(error.localizedDescription)
            }
            guard case let .string(text) = message else {
                throw WidgetClientError.networkError(GlanceCopy.connectionClosed)
            }
            if text.utf8.first == UInt8(ascii: "{") {
                if (try? JSONDecoder().decode(ControlFrame.self, from: Data(text.utf8)))?.online == false {
                    throw WidgetClientError.networkError(GlanceCopy.yourMacIsntConnectedToThe)
                }
                continue
            }
            guard !text.isEmpty, let packet = Data(base64Encoded: text) else {
                throw WidgetClientError.networkError(GlanceCopy.connectionClosed)
            }
            return packet
        }
    }

    func write(_ packet: Data) {
        let text = packet.base64EncodedString()
        lock.lock()
        queue.append(text)
        let shouldStart = !isSending
        isSending = true
        lock.unlock()
        if shouldStart {
            sendNext()
        }
    }

    private func sendNext() {
        lock.lock()
        let text = queue.isEmpty ? nil : queue.removeFirst()
        isSending = text != nil
        lock.unlock()
        guard let text else { return }
        task.send(.string(text)) { [weak self] error in
            guard let self else { return }
            if error == nil {
                self.sendNext()
            } else {
                self.close()
            }
        }
    }

    func close() {
        task.cancel(with: .goingAway, reason: nil)
        session.finishTasksAndInvalidate()
    }
}
