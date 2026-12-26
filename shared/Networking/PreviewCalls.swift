import Foundation

/// Distinguishes an older helper returning 404/405 from a valid empty preview, simulator, or proof state.
struct PreviewSupportResult<Value: Equatable & Sendable>: Equatable, Sendable {
    var value: Value?
    var isSupported: Bool
}

extension APIError {
    /// True when a preview, simulator, or proof route is missing (404) or unimplemented (405) on an older helper.
    var isPreviewRouteUnsupported: Bool {
        if isMissingRoute { return true }
        if case let .serverError(statusCode, _) = self, statusCode == 405 { return true }
        return false
    }
}

/// Body sent to `POST /api/sessions/{id}/browser/result`.
struct BrowserResultRequest: Encodable, Equatable, Sendable {
    let requestID: String
    let ok: Bool
    let payload: JSONValue

    enum CodingKeys: String, CodingKey {
        case requestID = "request_id"
        case ok, payload
    }

    init(requestID: String, ok: Bool, payload: JSONValue = .null) {
        self.requestID = requestID
        self.ok = ok
        self.payload = payload
    }
}

/// Response from `POST /api/sessions/{id}/browser/result` or `POST /api/simulators/{udid}/tap`.
struct PreviewAckResponse: Decodable, Equatable, Sendable {
    var ok: Bool

    enum CodingKeys: String, CodingKey { case ok }

    init(ok: Bool = true) {
        self.ok = ok
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        ok = c.kindly(.ok) ?? true
    }
}

/// Body sent to `POST /api/simulators/boot`.
struct SimulatorBootRequest: Encodable, Equatable, Sendable {
    var udid: String?
    var confirmSecond: Bool?

    enum CodingKeys: String, CodingKey {
        case udid
        case confirmSecond = "confirm_second"
    }

    init(udid: String? = nil, confirmSecond: Bool? = nil) {
        self.udid = udid
        self.confirmSecond = confirmSecond
    }
}

/// Answer from `POST /api/simulators/boot`.
struct SimulatorBootResponse: Decodable, Equatable, Sendable {
    var reused: Bool
    var simulator: SimulatorInfo?
    var udid: String?
    var line: String?

    enum CodingKeys: String, CodingKey {
        case reused, simulator, udid, line
    }

    init(reused: Bool = false, simulator: SimulatorInfo? = nil, udid: String? = nil, line: String? = nil) {
        self.reused = reused
        self.simulator = simulator
        self.udid = udid ?? simulator?.udid
        self.line = line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        reused = c.kindly(.reused) ?? false
        simulator = c.kindly(.simulator)
        udid = c.kindly(.udid) ?? simulator?.udid
        line = c.kindly(.line)
    }
}

/// Body sent to `POST /api/simulators/{udid}/tap`. Coordinates are normalized to `0...1`.
struct SimulatorTapRequest: Encodable, Equatable, Sendable {
    var x: Double
    var y: Double
    var text: String?

    init(x: Double, y: Double, text: String? = nil) {
        self.x = Self.unit(x)
        self.y = Self.unit(y)
        self.text = text
    }

    private static func unit(_ raw: Double) -> Double {
        guard raw.isFinite else { return 0 }
        return min(max(raw, 0), 1)
    }
}

/// Body sent to `POST /api/preview/sign-in`. Stores origin flags only, never cookies or browser names.
struct PreviewSignInRequest: Encodable, Equatable, Sendable {
    let project: String
    let sessionID: String
    let origin: String
    let active: Bool

    enum CodingKeys: String, CodingKey {
        case project, origin, active
        case sessionID = "session_id"
    }

    init(project: String, sessionID: String, origin: String, active: Bool) {
        self.project = project
        self.sessionID = sessionID
        self.origin = origin
        self.active = active
    }
}

/// Answer from `POST /api/preview/sign-in`.
struct PreviewSignInResponse: Decodable, Equatable, Sendable {
    var active: Bool
    var origins: [String]

    enum CodingKeys: String, CodingKey {
        case active, origins
    }

    init(active: Bool = false, origins: [String] = []) {
        self.active = active
        self.origins = origins
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        active = c.kindly(.active) ?? false
        origins = (c.kindly(all: .origins) as [String]).filter { !$0.isEmpty }
    }
}

/// Body sent to `POST /api/sessions/{id}/proof`.
struct ProofCaptureRequest: Encodable, Equatable, Sendable {
    enum Kind: String, Codable, Sendable {
        case before
        case after
        case recording
    }

    let kind: Kind
    let tree: String
    var dataURL: String?
    var source: String?
    var hadSignIn: Bool

    enum CodingKeys: String, CodingKey {
        case kind, tree, source
        case dataURL = "data_url"
        case hadSignIn = "had_sign_in"
    }

    init(
        kind: Kind,
        tree: String,
        dataURL: String? = nil,
        source: String? = nil,
        hadSignIn: Bool = false
    ) {
        self.kind = kind
        self.tree = tree
        self.dataURL = dataURL
        self.source = source
        self.hadSignIn = hadSignIn
    }
}

/// Validates single-segment path parameters before `APIClient.transfer` encodes them once.
enum PreviewPath {
    static func preview(sessionID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/preview"
    }

    static func browserResult(sessionID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/browser/result"
    }

    static func simulatorTap(udid: String) throws -> String {
        "/api/simulators/\(try ProjectPath.segment(udid))/tap"
    }

    static func proof(sessionID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/proof"
    }

    static func proofArtifact(sessionID: String, artifactID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/proof/\(try ProjectPath.segment(artifactID))"
    }
}

/// Preview, simulator, sign-in, and proof routes on the Mac helper.
protocol PreviewHelper: AnyObject, Sendable {
    func fetchPreview(sessionID: String) async throws -> PreviewInfo
    func submitBrowserResult(sessionID: String, _ request: BrowserResultRequest) async throws -> PreviewAckResponse
    func fetchSimulators() async throws -> [SimulatorInfo]
    func bootSimulator(_ request: SimulatorBootRequest) async throws -> SimulatorBootResponse
    func tapSimulator(udid: String, _ request: SimulatorTapRequest) async throws -> PreviewAckResponse
    func updatePreviewSignIn(_ request: PreviewSignInRequest) async throws -> PreviewSignInResponse
    func fetchProof(sessionID: String) async throws -> ProofSummary
    func captureProof(sessionID: String, _ request: ProofCaptureRequest) async throws -> ProofSummary
}

/// Transport seam shared by `APIClient` and offline unit tests for Preview routes.
protocol PreviewSender: AnyObject, Sendable {
    func send<Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws -> Response

    func send<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response
}

extension PreviewHelper {
    /// Treats missing-route 404/405 from `/api/sessions/{id}/preview` as an older helper.
    func fetchPreviewStatus(sessionID: String) async throws -> PreviewSupportResult<PreviewInfo> {
        do {
            return PreviewSupportResult(value: try await fetchPreview(sessionID: sessionID), isSupported: true)
        } catch let error as APIError where error.isPreviewRouteUnsupported {
            return PreviewSupportResult(value: nil, isSupported: false)
        }
    }

    /// Treats missing-route 404/405 from `/api/simulators` as an older helper.
    func fetchSimulatorsStatus() async throws -> PreviewSupportResult<[SimulatorInfo]> {
        do {
            return PreviewSupportResult(value: try await fetchSimulators(), isSupported: true)
        } catch let error as APIError where error.isPreviewRouteUnsupported {
            return PreviewSupportResult(value: nil, isSupported: false)
        }
    }

    /// Treats missing-route 404/405 from `/api/sessions/{id}/proof` as an older helper.
    func fetchProofStatus(sessionID: String) async throws -> PreviewSupportResult<ProofSummary> {
        do {
            return PreviewSupportResult(value: try await fetchProof(sessionID: sessionID), isSupported: true)
        } catch let error as APIError where error.isPreviewRouteUnsupported {
            return PreviewSupportResult(value: nil, isSupported: false)
        }
    }
}

extension PreviewHelper where Self: PreviewSender {
    func fetchPreview(sessionID: String) async throws -> PreviewInfo {
        try await send(method: "GET", path: try PreviewPath.preview(sessionID: sessionID), queryItems: [], timeout: 20)
    }

    func submitBrowserResult(sessionID: String, _ request: BrowserResultRequest) async throws -> PreviewAckResponse {
        try await send(
            method: "POST",
            path: try PreviewPath.browserResult(sessionID: sessionID),
            queryItems: [],
            body: request,
            timeout: 20
        )
    }

    func fetchSimulators() async throws -> [SimulatorInfo] {
        let answer: SimulatorsResponse = try await send(method: "GET", path: "/api/simulators", queryItems: [], timeout: 20)
        return answer.simulators
    }

    func bootSimulator(_ request: SimulatorBootRequest) async throws -> SimulatorBootResponse {
        try await send(method: "POST", path: "/api/simulators/boot", queryItems: [], body: request, timeout: 60)
    }

    func tapSimulator(udid: String, _ request: SimulatorTapRequest) async throws -> PreviewAckResponse {
        try await send(
            method: "POST",
            path: try PreviewPath.simulatorTap(udid: udid),
            queryItems: [],
            body: request,
            timeout: 20
        )
    }

    func updatePreviewSignIn(_ request: PreviewSignInRequest) async throws -> PreviewSignInResponse {
        guard let origin = PreviewOrigin.normalized(request.origin) else {
            throw APIError.invalidURL(request.origin)
        }
        let normalized = PreviewSignInRequest(
            project: request.project,
            sessionID: request.sessionID,
            origin: origin,
            active: request.active
        )
        return try await send(method: "POST", path: "/api/preview/sign-in", queryItems: [], body: normalized, timeout: 20)
    }

    func fetchProof(sessionID: String) async throws -> ProofSummary {
        try await send(method: "GET", path: try PreviewPath.proof(sessionID: sessionID), queryItems: [], timeout: 20)
    }

    func captureProof(sessionID: String, _ request: ProofCaptureRequest) async throws -> ProofSummary {
        try await send(
            method: "POST",
            path: try PreviewPath.proof(sessionID: sessionID),
            queryItems: [],
            body: request,
            timeout: 60
        )
    }
}

extension APIClient: PreviewSender, PreviewHelper {}

extension APIClient {
    /// Fetches the pictures and the recording of a proof for `ProofView`.
    nonisolated func proofMediaLoader() -> ProofMediaLoader {
        ProofMediaLoader { path in
            let file = try await self.downloadFile(path: path, maxBytes: Int64(ProofMedia.maxMediaBytes))
            defer { try? FileManager.default.removeItem(at: file) }
            return try Data(contentsOf: file)
        }
    }
}
