import Foundation

struct MacFacts: Decodable, Sendable {
    struct Waiting: Decodable, Sendable {
        let session: String
        let agent: String
        let why: String
    }

    let locked, battery, lidClosed, question, recording, accessibility, lowDisk, busy: Bool?
    let waiting: [Waiting]?
    let mode: String?
    let prepared: Bool?

    enum CodingKeys: String, CodingKey {
        case locked, battery, lidClosed = "lid_closed", question, recording, accessibility
        case lowDisk = "low_disk", busy, waiting, mode, prepared
    }

    var canSee: Bool {
        prepared != false && locked == false && recording == true && (mode == "see" || mode == "control")
    }

    var offersRetry: Bool { !canSee && !canPrepare && locked != true }

    var allClear: Bool {
        canSee && hint == nil && waiting?.isEmpty == true && question == false &&
            battery == false && lidClosed == false && lowDisk == false
    }

    var canControl: Bool { canSee && accessibility == true && mode == "control" }

    func allows(_ request: String) -> Bool {
        switch request {
        case "see": canSee
        case "control": canControl
        default: false
        }
    }

    var canPrepare: Bool { locked == false && prepared != true }

    var hint: String? {
        guard locked == false else { return nil }
        if canPrepare { return ScreenWords.setup }
        if mode == "off" { return ScreenWords.setupMac }
        if recording != true { return ScreenWords.record }
        if mode == "control" && accessibility != true { return ScreenWords.access }
        return nil
    }

    var lockLine: String {
        locked.map { $0 ? ScreenWords.locked : ScreenWords.unlocked } ?? ScreenWords.unknown
    }

    var lines: [String] {
        [
            lockLine,
            question == true ? ScreenWords.question : nil,
            battery == true ? ScreenWords.battery : nil,
            lidClosed == true ? ScreenWords.shut : nil,
            lowDisk == true ? ScreenWords.low : nil,
        ].compactMap { $0 }
    }
}

extension APIClient {
    func checkMac() async throws -> MacFacts {
        try await send(method: "GET", path: "/api/screen/check", timeout: 8)
    }
}

struct ScreenDecision: Codable, Equatable, Sendable {
    let device: String
    let mode: String
    let key: Data
    let when: Int
    let epoch: String
}

struct ScreenAccess: Decodable, Sendable {
    let decision: ScreenDecision?
    let prepared: Bool?
    let mode: String?

    enum Step { case phone, choose, checking, recording, input, viewOnly, control, unavailable }

    /// A saved grant doesn't by itself tell us whether the computer can supply input or pictures.
    func setup(granted: Set<String>?) -> Step {
        guard prepared == true else { return .phone }
        guard mode != "off" else { return .choose }
        guard mode == "see" || mode == "control" else { return .unavailable }
        guard let granted else { return .checking }
        guard granted.contains("screen") else { return .recording }
        if mode == "see" { return .viewOnly }
        return granted.contains("accessibility") ? .control : .input
    }
}

extension DeviceIdentity {
    var canPrepareScreen: Bool {
        kind == .phone && rights == .all && id != "me" && !id.isEmpty
    }
}

extension APIClient {
    func offerScreenKey(_ key: Data) async throws -> ScreenAccess {
        try await send(method: "POST", path: "/api/screen/key", body: ["key": key.base64EncodedString()])
    }

    func screenAccess(device phoneID: String) async throws -> ScreenAccess {
        try await send(method: "GET", path: "/api/screen/\(phoneID)")
    }

    func setScreenAccess(device phoneID: String, mode: String) async throws -> ScreenAccess {
        try await send(method: "PATCH", path: "/api/screen/\(phoneID)", body: ["mode": mode])
    }

    #if os(macOS)
    func prepareScreenAccess(device: String, mode: String) async throws -> Sure.Decision {
        guard mode == "see" || mode == "control",
              let review = try await prepare(method: "PATCH", path: "/api/screen/\(device)", body: ["mode": mode]),
              review.facts.code?.isEmpty == false else { throw APIError.notConfigured }
        return review
    }

    func applyScreenAccess(_ review: Sure.Decision, device: String, mode: String) async throws -> ScreenAccess {
        guard mode == "see" || mode == "control", review.facts.code?.isEmpty == false else {
            throw APIError.notConfigured
        }
        // The transport checks the client, connection epoch, method, path and payload.
        let result = try await Sure.$approval.withValue(review) {
            try await setScreenAccess(device: device, mode: mode)
        }
        guard result.prepared == true, result.mode == mode, result.decision?.device == device,
              result.decision?.mode == mode else { throw APIError.notConfigured }
        return result
    }
    #endif

    func restoreScreen(_ decision: ScreenDecision) async throws -> Bool {
        struct Reply: Decodable { let kept: Bool }
        let reply: Reply = try await send(method: "POST", path: "/api/screen/restore", body: decision)
        return reply.kept
    }

    func openScreen(_ id: String) async throws -> MacChannel {
        let path = "/ws/screen"
        for route in await sessionFailoverRoutes() {
            try Task.checkCancellation()
            guard case let .channel(channel)? = try? await prepareTransport(for: route, path: path) else { continue }
            do {
                try await channel.openChannel(channelID: id, path: path, usesBF: true, timeout: 8)
                return channel
            } catch let MacChannelError.closed(code, reason) {
                throw MacChannelError.closed(code: code, reason: reason)
            } catch {
                await channel.closeChannel(channelID: id)
            }
        }
        throw MacChannelError.ended
    }
}
