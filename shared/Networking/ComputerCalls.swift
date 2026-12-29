import Foundation

// The routes of the work in other apps. `docs/plan/computer.md` lists them.

struct ComputerActivity: Decodable, Equatable, Sendable {
    let session: String
    let name: String
    let now: String
}

struct ComputerActive: Decodable, Sendable {
    let active: [ComputerActivity]
}

struct ComputerGrant: Decodable, Identifiable, Sendable {
    let owner: String
    let project: String
    let title: String
    let allowed: ComputerAllowed
    var id: [String] { [owner, allowed.until, allowed.what] }
}

struct ComputerGrants: Decodable, Sendable {
    let grants: [ComputerGrant]
}

struct LearnedTask: Decodable, Identifiable, Sendable {
    let id: String
    let app: String
    let saved: TimeInterval?
    let steps: [String]
}

struct LearnedTasks: Decodable, Sendable {
    let learned: [LearnedTask]
}

struct ComputerFront: Encodable {
    let app: String?
    let live: Bool
    let strict: Bool?
    enum CodingKeys: String, CodingKey { case app, live, strict }

    init(app: String?, live: Bool, strict: Bool? = nil) {
        self.app = app
        self.live = live
        self.strict = strict
    }

    func encode(to encoder: Encoder) throws {
        var body = encoder.container(keyedBy: CodingKeys.self)
        try body.encode(app, forKey: .app)
        if app != nil && live {
            try body.encode(true, forKey: .live)
            if let strict { try body.encode(strict, forKey: .strict) }
        }
    }
}

struct LiveStart: Encodable, Sendable {
    let ticket: UUID
    let session: CreateSessionRequest
    let content: String
    let liveTimes: LiveTimes
    let strict: Bool?

    init(ticket: UUID, session: CreateSessionRequest, content: String, liveTimes: LiveTimes, strict: Bool? = nil) {
        self.ticket = ticket
        self.session = session
        self.content = content
        self.liveTimes = liveTimes
        self.strict = strict
    }

    enum CodingKeys: String, CodingKey {
        case ticket, session, content, strict
        case liveTimes = "live_times"
    }
}

extension APIClient {
    func startLive(_ start: LiveStart) async throws -> SessionSummary {
        try await send(method: "POST", path: "/api/slingshot", body: start)
    }

    func cancelLiveStart(_ ticket: UUID) async throws {
        let _: [String: Bool] = try await send(method: "DELETE", path: "/api/slingshot/\(ticket.uuidString)")
    }

    func learnedTasks() async throws -> LearnedTasks? {
        try await unlessOlder {
            try await send(method: "GET", path: "/api/computer/learned")
        }
    }

    func forgetTask(_ id: String) async throws -> LearnedTasks {
        try await send(method: "DELETE", path: "/api/computer/learned/\(id)")
    }

    func activeComputer(wait: Bool) async throws -> ComputerActive? {
        try await unlessOlder {
            try await send(method: "GET", path: "/api/computer/active",
                           queryItems: wait ? [URLQueryItem(name: "wait", value: "true")] : [], timeout: 12)
        }
    }

    @discardableResult
    func takeOver(_ session: String, front: String?, live: Bool = false, strict: Bool? = nil) async throws -> ComputerState {
        try await send(method: "POST", path: "/api/sessions/\(session)/computer/front",
                       body: ComputerFront(app: front, live: live, strict: strict))
    }

    func stopComputer() async throws -> ComputerActive {
        try await send(method: "POST", path: "/api/computer/stop")
    }

    func computerGrants() async throws -> ComputerGrants? {
        try await unlessOlder {
            try await send(method: "GET", path: "/api/computer/grants")
        }
    }

    func revokeComputer(_ grant: ComputerGrant) async throws -> ComputerGrants {
        try await send(method: "POST", path: "/api/computer/revoke",
                       body: ["owner": grant.owner, "until": grant.allowed.until, "what": grant.allowed.what])
    }


    /// `nil` from a helper that does not know the work in other apps yet.
    func fetchComputerAbout(need: String? = nil) async throws -> ComputerAbout? {
        let queryItems = need.map { [URLQueryItem(name: "need", value: $0)] } ?? []
        return try await unlessOlder {
            try await send(method: "GET", path: "/api/computer", queryItems: queryItems, timeout: 30)
        }
    }

    /// For the whole Mac. Off ends all work in apps at once.
    func setComputer(isOn: Bool) async throws -> ComputerAbout {
        try await send(method: "PATCH", path: "/api/computer", body: ["is_on": isOn])
    }

    /// How much agents ask, for the whole Mac. Asking less is confirmed on a screen of its own.
    func setComputer(asks: ComputerAsks) async throws -> ComputerAbout {
        try await send(method: "PATCH", path: "/api/computer", body: ["asks": asks.rawValue])
    }

    /// Brings up the question of macOS. Only from the Mac itself.
    func askForComputerPermission(_ name: String) async throws -> ComputerAbout {
        try await send(method: "POST", path: "/api/computer/permissions", body: ["ask": name], timeout: 40)
    }

    func fetchComputerApps(search: String = "") async throws -> ComputerApps {
        try await send(method: "GET", path: "/api/computer/apps",
                       queryItems: search.isEmpty ? [] : [URLQueryItem(name: "search", value: search)])
    }

    func fetchComputer(sessionID: String, last: Int = 200) async throws -> ComputerState? {
        return try await unlessOlder {
            try await send(method: "GET", path: "/api/sessions/\(sessionID)/computer", queryItems: [URLQueryItem(name: "last", value: String(last))])
        }
    }

    func setComputer(sessionID: String, isOn: Bool) async throws -> ComputerState {
        try await send(method: "PATCH", path: "/api/sessions/\(sessionID)/computer", body: ["is_on": isOn])
    }

    func setComputer(sessionID: String, strict: Bool) async throws -> ComputerState {
        try await send(method: "PATCH", path: "/api/sessions/\(sessionID)/computer", body: ["strict": strict])
    }

    /// Allows an app before anybody asks. `until` is "session" or "project".
    func allowComputer(sessionID: String, app: String, until: String) async throws -> ComputerState {
        return try await send(method: "PUT", path: "/api/sessions/\(sessionID)/computer/allowed/\(app)", body: ["until": until])
    }

    /// Takes a yes back, however long it was meant for.
    func forbidComputer(sessionID: String, what: String) async throws -> ComputerState {
        // A site's name has slashes, and the route takes all of the path.
        try await send(method: "DELETE", path: "/api/sessions/\(sessionID)/computer/allowed/\(what)")
    }

    /// A picture of a step or of a question, held in memory only. `nil` when it is not there.
    func computerPicture(sessionID: String, name: String) async throws -> Data? {
        let file = name.hasPrefix("pictures/") ? String(name.dropFirst("pictures/".count)) : name
        return try await unlessGone {
            try await fetchByteRange(path: "/api/sessions/\(sessionID)/computer/pictures/\(file)", start: 0, length: 4 * 1024 * 1024)
        }
    }

    /// The window the agent works in, as it is at this moment. `nil` when it works in none.
    func computerPictureNow(sessionID: String) async throws -> Data? {
        try await unlessGone {
            try await fetchByteRange(path: "/api/sessions/\(sessionID)/computer/picture", start: 0, length: 4 * 1024 * 1024)
        }
    }

    private func unlessGone(_ call: () async throws -> RawByteRange) async throws -> Data? {
        do {
            return try await call().data
        } catch APIError.serverError(statusCode: 404, message: _), APIError.serverError(statusCode: 409, message: _) {
            return nil
        }
    }

    private func unlessOlder<T>(_ call: () async throws -> T) async throws -> T? {
        do {
            return try await call()
        } catch APIError.serverError(statusCode: 404, message: "Not Found") {
            return nil
        }
    }
}

/// The pictures of windows are private: loaded when they are looked at, kept in memory only, and gone
/// with the session on screen. Nothing writes them to a file.
@MainActor
final class ComputerPictures {
    private var held: [String: Data] = [:]
    private var order: [String] = []
    private let limit = 30

    func picture(_ name: String, sessionID: String, with client: APIClient) async -> Data? {
        let key = "\(sessionID)/\(name)"
        if let data = held[key] { return data }
        guard let data = try? await client.computerPicture(sessionID: sessionID, name: name) else { return nil }
        held[key] = data
        order.append(key)
        if order.count > limit { held[order.removeFirst()] = nil }
        return data
    }

    func forget() {
        held = [:]
        order = []
    }
}
