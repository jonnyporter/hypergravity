import Foundation

// MARK: - Requests and one-time pairing answer

struct PairingRequest: Encodable, Equatable, Sendable {
    var kind: DeviceKind?
    var rights: DeviceRights?

    init(kind: DeviceKind? = nil, rights: DeviceRights? = nil) {
        self.kind = kind
        self.rights = rights
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        if let kind {
            guard DeviceKind.pairable.contains(kind) else {
                throw EncodingError.invalidValue(
                    kind,
                    EncodingError.Context(
                        codingPath: encoder.codingPath + [CodingKeys.kind],
                        debugDescription: "Pairing kind must be phone or mac."
                    )
                )
            }
            try c.encode(kind, forKey: .kind)
        }
        if let rights {
            guard RightsPolicy.isValidAssignment(rights) else {
                throw EncodingError.invalidValue(
                    rights,
                    EncodingError.Context(
                        codingPath: encoder.codingPath + [CodingKeys.rights],
                        debugDescription: "Pairing rights must be look, answer, or all."
                    )
                )
            }
            try c.encode(rights, forKey: .rights)
        }
    }

    private enum CodingKeys: String, CodingKey {
        case kind, rights
    }
}

/// Pairing code returned by `POST /api/pairing` when bound to a kind and rights level.
/// Redacts the URI so pairing secrets never appear in logs or debug mirrors.
struct PlacesPairingCode: Decodable, Equatable, Sendable {
    let link: String
    let seconds: Int
    let kind: DeviceKind?
    let rights: DeviceRights?

    enum CodingKeys: String, CodingKey {
        case seconds, kind, rights
        case link = "pairing_uri"
    }

    init(link: String, seconds: Int, kind: DeviceKind? = nil, rights: DeviceRights? = nil) {
        self.link = link
        self.seconds = seconds
        self.kind = kind
        self.rights = rights
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        link = try c.decode(String.self, forKey: .link)
        seconds = c.kindly(.seconds) ?? 600
        kind = c.kindly(.kind)
        rights = c.kindly(.rights)
    }
}

extension PlacesPairingCode: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String {
        "PlacesPairingCode(seconds: \(seconds), kind: \(kind?.rawValue ?? "none"), rights: \(rights?.rawValue ?? "none"), link: redacted)"
    }

    var debugDescription: String { description }

    var customMirror: Mirror {
        let children: [Mirror.Child] = [
            (label: "link", value: "redacted"),
            (label: "seconds", value: seconds),
            (label: "kind", value: kind?.rawValue ?? "none"),
            (label: "rights", value: rights?.rawValue ?? "none"),
        ]
        return Mirror(self, children: children)
    }
}

struct DeviceRightsUpdate: Encodable, Equatable, Sendable {
    var rights: DeviceRights?
    var allowTerminal: Bool?

    enum CodingKeys: String, CodingKey {
        case rights
        case allowTerminal = "allow_terminal"
    }

    init(rights: DeviceRights? = nil, allowTerminal: Bool? = nil) {
        self.rights = rights
        self.allowTerminal = allowTerminal
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        if let rights {
            guard RightsPolicy.isValidAssignment(rights) else {
                throw EncodingError.invalidValue(
                    rights,
                    EncodingError.Context(
                        codingPath: encoder.codingPath + [CodingKeys.rights],
                        debugDescription: "Device rights must be look, answer, or all."
                    )
                )
            }
            try c.encode(rights, forKey: .rights)
        }
        try c.encodeIfPresent(allowTerminal, forKey: .allowTerminal)
    }
}

struct AddSSHPlaceRequest: Encodable, Equatable, Sendable {
    let host: String
    var name: String?

    init(host: String, name: String? = nil) {
        self.host = host.trimmingCharacters(in: .whitespacesAndNewlines)
        let trimmedName = name?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.name = (trimmedName?.isEmpty == false) ? trimmedName : nil
    }
}

struct InstallHelperRequest: Encodable, Equatable, Sendable {
    let confirm: Bool
    enum CodingKeys: String, CodingKey { case confirm = "confirmed" }
}

struct ForwardPortRequest: Encodable, Equatable, Sendable {
    let port: Int
}

struct MoveSessionRequest: Encodable, Equatable, Sendable {
    let targetPlaceID: String
    let confirm: Bool
    var stripSecrets: Bool?

    enum CodingKeys: String, CodingKey {
        case confirm
        case targetPlaceID = "target_place_id"
        case stripSecrets = "strip_secrets"
    }

    init(targetPlaceID: String, confirm: Bool, stripSecrets: Bool? = nil) {
        self.targetPlaceID = targetPlaceID
        self.confirm = confirm
        self.stripSecrets = stripSecrets
    }
}

struct ReclaimSessionRequest: Encodable, Equatable, Sendable {
    let fork: Bool

    init(fork: Bool = true) {
        self.fork = fork
    }
}

struct CreateGuestLinkRequest: Encodable, Equatable, Sendable {
    let sessionID: String
    let ttl: GuestTTL
    var label: String?

    enum CodingKeys: String, CodingKey {
        case ttl, label
        case sessionID = "session_id"
    }

    init(sessionID: String, ttl: GuestTTL, label: String? = nil) {
        self.sessionID = sessionID
        self.ttl = ttl
        let trimmed = label?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.label = (trimmed?.isEmpty == false) ? trimmed : nil
    }
}

struct SuggestionDecisionRequest: Encodable, Equatable, Sendable {
    let action: SuggestionAction
}

// MARK: - Path validation

/// Builds single-segment paths without pre-encoding so `APIClient.transfer` encodes once.
enum PlacesPath {
    static func device(_ id: String) throws -> String {
        "/api/devices/\(try ProjectPath.segment(id))"
    }

    static func place(_ id: String) throws -> String {
        "/api/places/\(try ProjectPath.segment(id))"
    }

    static func placeInstall(_ id: String) throws -> String {
        "\(try place(id))/install"
    }

    static func placeHelper(_ id: String) throws -> String {
        "\(try place(id))/helper"
    }

    static func placePorts(_ id: String) throws -> String {
        "\(try place(id))/ports"
    }

    static func placePort(_ id: String, tunnelID: String) throws -> String {
        "\(try placePorts(id))/\(try ProjectPath.segment(tunnelID))"
    }

    static func sessionMove(_ sessionID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/move"
    }

    static func sessionMoveReclaim(_ sessionID: String) throws -> String {
        "\(try sessionMove(sessionID))/reclaim"
    }

    static func sessionSuggestion(sessionID: String, suggestionID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/suggestions/\(try ProjectPath.segment(suggestionID))"
    }

    static func guest(_ id: String) throws -> String {
        "/api/guests/\(try ProjectPath.segment(id))"
    }
}

// MARK: - Helper protocol and transport seam

/// Places, device rights, move, tunnel, and guest link routes on the Mac helper.
protocol PlacesHelper: AnyObject, Sendable {
    func fetchDeviceIdentity() async throws -> DeviceIdentity
    func fetchPairedDevices() async throws -> DevicesListResponse
    func updateDeviceRights(id: String, _ update: DeviceRightsUpdate) async throws -> PlaceDevice
    func makePairingCode(kind: DeviceKind, rights: DeviceRights) async throws -> PlacesPairingCode
    func fetchPlaces() async throws -> [PlaceInfo]
    func fetchPlace(id: String) async throws -> PlaceInfo
    func addSSHPlace(_ request: AddSSHPlaceRequest) async throws -> PlaceInfo
    func installPlaceHelper(id: String, confirmed: Bool) async throws -> PlaceInfo
    func removePlaceHelper(id: String) async throws -> PlaceInfo
    func forgetPlace(id: String) async throws
    func openPlacePort(placeID: String, port: Int, helperPort: Int?) async throws -> PlaceTunnel
    func closePlacePort(placeID: String, tunnelID: String) async throws
    func moveSession(id: String, _ request: MoveSessionRequest) async throws -> MoveSessionResponse
    func reclaimSession(id: String) async throws -> MoveSessionResponse
    func fetchGuestLinks() async throws -> [GuestLink]
    func createGuestLink(_ request: CreateGuestLinkRequest) async throws -> CreatedGuestLink
    func revokeGuestLink(id: String) async throws
    func decideSuggestion(sessionID: String, suggestionID: String, action: SuggestionAction) async throws -> GuestSuggestion
}

/// Transport seam shared by `APIClient` and offline tests for Places routes.
protocol PlacesSender: AnyObject, Sendable {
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

    func sendEmpty(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws
}

enum PlacesResponseValidation {
    /// Accepts 204, empty bodies, JSON null, and JSON objects for 2xx delete replies.
    static func acceptEmptyBody(statusCode: Int, data: Data) throws {
        if statusCode == 204 { return }
        let trimmed = String(decoding: data, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed.isEmpty || trimmed == "null" { return }
        if let parsed = try? JSONSerialization.jsonObject(with: data),
           parsed is [String: Any] || parsed is NSNull {
            return
        }
        throw APIError.decodingError("Expected an empty reply or JSON object.")
    }
}

private struct EmptyPlacesBody: Encodable {}

private struct SuggestionReply: Decodable {
    let item: GuestSuggestion

    enum CodingKeys: CodingKey { case suggestion }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        item = try c.decodeIfPresent(GuestSuggestion.self, forKey: .suggestion) ?? GuestSuggestion(from: decoder)
    }
}

extension PlacesHelper {
    /// Returns legacy full rights when talking to an older helper without `/api/devices/me`.
    func fetchDeviceIdentityOrLegacy() async throws -> DeviceIdentity {
        do {
            return try await fetchDeviceIdentity()
        } catch let error as APIError where error.isMissingRoute {
            return .legacyDefault()
        }
    }

    /// Distinguishes an older helper (404) from an empty places list.
    func fetchPlacesStatus() async throws -> PlacesResult {
        do {
            return PlacesResult(places: try await fetchPlaces(), isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return PlacesResult(places: [], isSupported: false)
        }
    }

    /// Distinguishes an older helper (404) from an empty guest links list.
    func fetchGuestLinksStatus() async throws -> GuestsResult {
        do {
            return GuestsResult(links: try await fetchGuestLinks(), isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return GuestsResult(links: [], isSupported: false)
        }
    }

    func openPlacePort(placeID: String, port: Int) async throws -> PlaceTunnel {
        try await openPlacePort(placeID: placeID, port: port, helperPort: nil)
    }
}

extension PlacesHelper where Self: PlacesSender {
    func fetchDeviceIdentity() async throws -> DeviceIdentity {
        try await send(method: "GET", path: "/api/devices/me", queryItems: [], timeout: 10)
    }

    func fetchPairedDevices() async throws -> DevicesListResponse {
        try await send(method: "GET", path: "/api/devices", queryItems: [], timeout: 10)
    }

    func updateDeviceRights(id: String, _ update: DeviceRightsUpdate) async throws -> PlaceDevice {
        if let rights = update.rights, !RightsPolicy.isValidAssignment(rights) {
            throw APIError.forbidden(Copy.Validation.deviceRightsMustBeLookAnswer)
        }
        return try await send(
            method: "PATCH",
            path: try PlacesPath.device(id),
            queryItems: [],
            body: update,
            timeout: 15
        )
    }

    func makePairingCode(kind: DeviceKind, rights: DeviceRights) async throws -> PlacesPairingCode {
        guard DeviceKind.pairable.contains(kind) else {
            throw APIError.forbidden(Copy.Validation.pairingKindMustBePhoneOr)
        }
        guard RightsPolicy.isValidAssignment(rights) else {
            throw APIError.forbidden(Copy.Validation.pairingRightsMustBeLookAnswer)
        }
        return try await send(
            method: "POST",
            path: "/api/pairing",
            queryItems: [],
            body: PairingRequest(kind: kind, rights: rights),
            timeout: 15
        )
    }

    func fetchPlaces() async throws -> [PlaceInfo] {
        let answer: PlacesResponse = try await send(method: "GET", path: "/api/places", queryItems: [], timeout: 15)
        return answer.places
    }

    func fetchPlace(id: String) async throws -> PlaceInfo {
        try await send(method: "GET", path: try PlacesPath.place(id), queryItems: [], timeout: 20)
    }

    func addSSHPlace(_ request: AddSSHPlaceRequest) async throws -> PlaceInfo {
        guard !request.host.isEmpty else {
            throw APIError.invalidURL("ssh host")
        }
        return try await send(method: "POST", path: "/api/places/ssh", queryItems: [], body: request, timeout: 40)
    }

    func installPlaceHelper(id: String, confirmed: Bool) async throws -> PlaceInfo {
        guard confirmed else {
            throw APIError.forbidden(Copy.Validation.installingTheRemoteHelperRequiresConfirmation)
        }
        return try await send(
            method: "POST",
            path: try PlacesPath.placeInstall(id),
            queryItems: [],
            body: InstallHelperRequest(confirm: true),
            timeout: 300
        )
    }

    func removePlaceHelper(id: String) async throws -> PlaceInfo {
        try await send(method: "DELETE", path: try PlacesPath.placeHelper(id), queryItems: [URLQueryItem(name: "confirmed", value: "true")], timeout: 60)
    }

    func forgetPlace(id: String) async throws {
        try await sendEmpty(method: "DELETE", path: try PlacesPath.place(id), queryItems: [], timeout: 20)
    }

    func openPlacePort(placeID: String, port: Int, helperPort: Int? = nil) async throws -> PlaceTunnel {
        guard PlaceTunnel.isValidForwardPort(port, helperPort: helperPort) else {
            throw APIError.invalidURL("port \(port)")
        }
        return try await send(
            method: "POST",
            path: try PlacesPath.placePorts(placeID),
            queryItems: [],
            body: ForwardPortRequest(port: port),
            timeout: 20
        )
    }

    func closePlacePort(placeID: String, tunnelID: String) async throws {
        try await sendEmpty(
            method: "DELETE",
            path: try PlacesPath.placePort(placeID, tunnelID: tunnelID),
            queryItems: [],
            timeout: 15
        )
    }

    func moveSession(id: String, _ request: MoveSessionRequest) async throws -> MoveSessionResponse {
        guard request.confirm else {
            throw APIError.forbidden(Copy.Validation.movingASessionRequiresConfirmation)
        }
        guard !request.targetPlaceID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw APIError.invalidURL("target_place_id")
        }
        return try await send(
            method: "POST",
            path: try PlacesPath.sessionMove(id),
            queryItems: [],
            body: request,
            timeout: 300
        )
    }

    func reclaimSession(id: String) async throws -> MoveSessionResponse {
        try await send(
            method: "POST",
            path: try PlacesPath.sessionMoveReclaim(id),
            queryItems: [],
            body: ReclaimSessionRequest(fork: true),
            timeout: 60
        )
    }

    func fetchGuestLinks() async throws -> [GuestLink] {
        let answer: GuestLinksResponse = try await send(method: "GET", path: "/api/guests", queryItems: [], timeout: 15)
        return answer.links
    }

    func createGuestLink(_ request: CreateGuestLinkRequest) async throws -> CreatedGuestLink {
        guard !request.sessionID.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            throw APIError.invalidURL("session_id")
        }
        return try await send(method: "POST", path: "/api/guests", queryItems: [], body: request, timeout: 20)
    }

    func revokeGuestLink(id: String) async throws {
        try await sendEmpty(method: "DELETE", path: try PlacesPath.guest(id), queryItems: [], timeout: 15)
    }

    func decideSuggestion(
        sessionID: String,
        suggestionID: String,
        action: SuggestionAction
    ) async throws -> GuestSuggestion {
        let reply: SuggestionReply = try await send(
            method: "POST",
            path: try PlacesPath.sessionSuggestion(sessionID: sessionID, suggestionID: suggestionID),
            queryItems: [],
            body: SuggestionDecisionRequest(action: action),
            timeout: 20
        )
        return reply.item
    }
}

extension APIClient {
    // Reuses sendStatus because APIClient.swift is outside this piece's file list.
    func sendEmpty(
        method: String,
        path: String,
        queryItems: [URLQueryItem],
        timeout: TimeInterval
    ) async throws {
        let (statusCode, data) = try await sendStatus(
            method: method,
            path: path,
            queryItems: queryItems,
            body: EmptyPlacesBody(),
            timeout: timeout
        )
        guard (200...299).contains(statusCode) else { throw failure(statusCode, data) }
        try PlacesResponseValidation.acceptEmptyBody(statusCode: statusCode, data: data)
    }
}

extension APIClient: PlacesSender, PlacesHelper {}

extension APIClient {
    /// For the window that says what the device may do and lets nobody in before the code is used. That
    /// window is the question, so its answer goes along and no second one is asked.
    func makeShownPairingCode(kind: DeviceKind, rights: DeviceRights) async throws -> PlacesPairingCode {
        let answer = try await prepare(path: "/api/pairing", body: PairingRequest(kind: kind, rights: rights))
        return try await Sure.$approval.withValue(answer) {
            try await makePairingCode(kind: kind, rights: rights)
        }
    }
}
