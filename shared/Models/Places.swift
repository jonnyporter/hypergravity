import Foundation

// MARK: - Device rights and policy

/// Access level bound to a caller on the helper.
/// Unknown values fail closed and never grant elevated rights.
enum DeviceRights: String, Codable, Equatable, Hashable, Sendable {
    case look
    case answer
    case all
    case macOnly = "mac_only"
    case guest
    case unknown

    /// Levels a person may assign when pairing a device or changing its rights on the Mac.
    static let assignable: [DeviceRights] = [.look, .answer, .all]

    init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        self = DeviceRights(rawValue: raw) ?? .unknown
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        try c.encode(rawValue)
    }

    var label: String {
        switch self {
        case .look: return Copy.Places.rightsLookOnly
        case .answer: return Copy.Places.rightsAnswer
        case .all: return Copy.Places.rightsAll
        case .macOnly: return Copy.Places.rightsMacOnly
        case .guest: return Copy.Places.rightsGuest
        case .unknown: return Copy.Places.rightsUnknown
        }
    }

    var note: String {
        switch self {
        case .look: return Copy.Places.rightsLookOnlyNote
        case .unknown: return Copy.Places.rightsUnknownNote
        case .answer: return Copy.Places.rightsAnswerNote
        case .all: return Copy.Places.rightsAllNote
        case .macOnly: return Copy.Places.rightsAllNote
        case .guest: return Copy.Places.guestPrivacyNote
        }
    }

    var rank: Int {
        switch self {
        case .unknown, .guest: return 0
        case .look: return 1
        case .answer: return 2
        case .all: return 3
        case .macOnly: return 4
        }
    }
}

/// Fail-closed checks mirroring the route scope registry in `docs/plan/places.md`.
enum RightsPolicy {
    enum Scope: String, CaseIterable, Sendable {
        case `public`
        case guest
        case look
        case answer
        case all
        case macOnly = "mac_only"
    }

    static func allows(_ rights: DeviceRights, scope: Scope) -> Bool {
        switch scope {
        case .public:
            return true
        case .guest:
            return rights == .guest
        case .look:
            return rights == .look || rights == .answer || rights == .all || rights == .macOnly
        case .answer:
            return rights == .answer || rights == .all || rights == .macOnly
        case .all:
            return rights == .all || rights == .macOnly
        case .macOnly:
            return rights == .macOnly
        }
    }

    static func isValidAssignment(_ rights: DeviceRights) -> Bool {
        DeviceRights.assignable.contains(rights)
    }

    static func canViewKeys(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .all)
    }

    static func canAnswer(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .answer)
    }

    static func canApproveAlways(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .all)
    }

    static func canDecide(_ decision: ApprovalDecision, rights: DeviceRights) -> Bool {
        switch decision {
        case .approve, .reject:
            return allows(rights, scope: .answer)
        case .approveSession, .approveAlways, .approveHook, .allowSite:
            return allows(rights, scope: .all)
        }
    }

    static func canAllow(_ action: Work.Action, rights: DeviceRights) -> Bool {
        switch action {
        case .showChanges, .showChecks, .showClash, .showLost, .openRequest:
            return allows(rights, scope: .look)
        case .allow, .refuse, .stop, .answer:
            return allows(rights, scope: .answer)
        case .alwaysAllow, .allowSite, .land, .switch, .cleanSwitch, .wait, .retry, .check, .commit, .push,
             .fixClash, .fixChecks, .chooseChecks, .goOn, .goBack, .pullRequest, .cleanUp,
             .keepRace, .removeLoser, .splitPlan, .startGroup, .landGroup, .undoMerge, .pushAll:
            return allows(rights, scope: .all)
        }
    }

    static func canSend(_ event: ClientEvent, rights: DeviceRights) -> Bool {
        switch event {
        case .ping:
            return allows(rights, scope: .look)
        case let .approvalDecision(_, decision):
            return canDecide(decision, rights: rights)
        case .questionAnswer, .stopGeneration:
            return allows(rights, scope: .answer)
        case .sendMessage, .steer, .cancelSteer, .loadModel, .setMode, .previewAttached, .previewDetached:
            return allows(rights, scope: .all)
        }
    }

    static func canDismissSuggestion(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .answer)
    }

    static func canAcceptSuggestion(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .all)
    }

    static func canManageGuests(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .all)
    }

    static func canMoveSession(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .all)
    }

    static func canForwardPort(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .all)
    }

    static func canChangeRights(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .macOnly)
    }

    static func canManagePlaces(_ rights: DeviceRights) -> Bool {
        allows(rights, scope: .macOnly)
    }

    static func canUseTerminal(_ rights: DeviceRights, allowTerminal: Bool) -> Bool {
        if rights == .macOnly { return true }
        return allows(rights, scope: .all) && allowTerminal
    }
}

// MARK: - Devices

enum DeviceKind: String, Codable, Equatable, Hashable, Sendable {
    case phone
    case mac
    case guest
    case unknown

    static let pairable: [DeviceKind] = [.phone, .mac]

    init(from decoder: Decoder) throws {
        let raw = try decoder.singleValueContainer().decode(String.self)
            .trimmingCharacters(in: .whitespacesAndNewlines)
        self = DeviceKind(rawValue: raw) ?? .unknown
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.singleValueContainer()
        try c.encode(rawValue)
    }

    var label: String {
        switch self {
        case .phone: return Copy.Places.kindPhone
        case .mac: return Copy.Places.kindMac
        case .guest: return Copy.Places.kindGuest
        case .unknown: return Copy.Places.kindDevice
        }
    }
}

/// Calling device details returned by `GET /api/devices/me`.
struct DeviceIdentity: Codable, Equatable, Identifiable, Sendable {
    let id: String
    let kind: DeviceKind
    let rights: DeviceRights
    let route: String?
    let allowTerminal: Bool

    enum CodingKeys: String, CodingKey {
        case id, kind, rights, route
        case allowTerminal = "allow_terminal"
    }

    init(
        id: String,
        kind: DeviceKind = .phone,
        rights: DeviceRights = .look,
        route: String? = nil,
        allowTerminal: Bool = false
    ) {
        self.id = id
        self.kind = kind
        self.rights = rights
        let trimmedRoute = route?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.route = (trimmedRoute?.isEmpty == false) ? trimmedRoute : nil
        self.allowTerminal = allowTerminal
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = c.kindly(.id) ?? "me"
        kind = c.kindly(.kind) ?? .phone
        rights = c.kindly(.rights) ?? .unknown
        let rawRoute: String? = c.kindly(.route)
        let trimmedRoute = rawRoute?.trimmingCharacters(in: .whitespacesAndNewlines)
        route = (trimmedRoute?.isEmpty == false) ? trimmedRoute : nil
        allowTerminal = c.kindly(.allowTerminal) ?? false
    }

    /// Older helpers lack `/api/devices/me` and predated device rights, so phones keep full control.
    static func legacyDefault(id: String = "me") -> DeviceIdentity {
        DeviceIdentity(id: id, kind: .phone, rights: .all, route: nil, allowTerminal: false)
    }

    var routeLabel: String? {
        route.map(Copy.Places.routeLabel)
    }
}

/// Paired device entry from `GET /api/devices` (Mac only).
struct PlaceDevice: Codable, Equatable, Identifiable, Sendable {
    let id: String
    let name: String
    let kind: DeviceKind
    let model: String
    let app: String
    let pairedAt: String
    let lastSeen: String
    let connected: Bool
    let route: String?
    let hasPush: Bool
    let rights: DeviceRights
    let allowTerminal: Bool

    enum CodingKeys: String, CodingKey {
        case id, name, kind, model, app, connected, route, rights
        case pairedAt = "paired_at"
        case lastSeen = "last_seen"
        case hasPush = "has_push"
        case allowTerminal = "allow_terminal"
    }

    init(
        id: String,
        name: String,
        kind: DeviceKind = .phone,
        model: String = "",
        app: String = "",
        pairedAt: String = "",
        lastSeen: String = "",
        connected: Bool = false,
        route: String? = nil,
        hasPush: Bool = false,
        rights: DeviceRights = .all,
        allowTerminal: Bool = false
    ) {
        self.id = id
        self.name = name
        self.kind = kind
        self.model = model
        self.app = app
        self.pairedAt = pairedAt
        self.lastSeen = lastSeen
        self.connected = connected
        let trimmedRoute = route?.trimmingCharacters(in: .whitespacesAndNewlines)
        self.route = (trimmedRoute?.isEmpty == false) ? trimmedRoute : nil
        self.hasPush = hasPush
        self.rights = rights
        self.allowTerminal = allowTerminal
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.kindly(.name) ?? id
        kind = c.kindly(.kind) ?? .phone
        model = c.kindly(.model) ?? ""
        app = c.kindly(.app) ?? ""
        pairedAt = c.kindly(.pairedAt) ?? ""
        lastSeen = c.kindly(.lastSeen) ?? ""
        connected = c.kindly(.connected) ?? false
        let rawRoute: String? = c.kindly(.route)
        let trimmedRoute = rawRoute?.trimmingCharacters(in: .whitespacesAndNewlines)
        route = (trimmedRoute?.isEmpty == false) ? trimmedRoute : nil
        hasPush = c.kindly(.hasPush) ?? false
        // Legacy paired phones saved before rights existed migrate to full control.
        let hasRights = c.contains(.rights) && !((try? c.decodeNil(forKey: .rights)) ?? true)
        rights = hasRights ? (c.kindly(.rights) ?? .unknown) : .all
        allowTerminal = c.kindly(.allowTerminal) ?? false
    }

    var stateLabel: String {
        guard connected else { return Copy.Places.offline }
        if let route { return Copy.Places.routeLabel(route) }
        return Copy.Places.connected
    }
}

struct DevicesListResponse: Codable, Equatable, Sendable {
    let devices: [PlaceDevice]
    let pairedBefore: Bool
    let oldPhoneHere: Bool

    enum CodingKeys: String, CodingKey {
        case devices
        case pairedBefore = "paired_before"
        case oldPhoneHere = "old_phone_here"
    }

    init(devices: [PlaceDevice] = [], pairedBefore: Bool = false, oldPhoneHere: Bool = false) {
        self.devices = devices
        self.pairedBefore = pairedBefore
        self.oldPhoneHere = oldPhoneHere
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        devices = c.kindly(all: .devices)
        pairedBefore = c.kindly(.pairedBefore) ?? false
        oldPhoneHere = c.kindly(.oldPhoneHere) ?? false
    }
}

// MARK: - Canonical Git remote

/// Normalizes Git remote URLs so projects match across Macs and SSH hosts.
enum CanonicalRemote {
    static func normalize(_ raw: String?) -> String? {
        guard var text = raw?.trimmingCharacters(in: .whitespacesAndNewlines),
              !text.isEmpty,
              text.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !text.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return nil
        }

        // Drop query and fragment so URL tokens never survive in a normalized remote key.
        if let cut = text.firstIndex(where: { $0 == "?" || $0 == "#" }) {
            text = String(text[..<cut])
        }
        guard !text.isEmpty else { return nil }

        let host: String
        let path: String

        if let schemeRange = text.range(of: "://") {
            let scheme = text[..<schemeRange.lowerBound].lowercased()
            guard !scheme.isEmpty, scheme != "file" else { return nil }
            let rest = String(text[schemeRange.upperBound...])
            guard let slash = rest.firstIndex(of: "/") else { return nil }
            let authority = String(rest[..<slash])
            path = String(rest[slash...])
            guard let parsedHost = normalizedAuthorityHost(authority) else { return nil }
            host = parsedHost
        } else {
            // SCP-like syntax: git@host:owner/repo.git (no scheme, colon separates host from path).
            if text.hasPrefix("/") || text.hasPrefix("./") || text.hasPrefix("../") {
                return nil
            }
            guard let split = scpSplit(text) else { return nil }
            guard let parsedHost = normalizedAuthorityHost(split.authority, stripDefaultPorts: true) else {
                return nil
            }
            host = parsedHost
            path = split.path
        }

        var cleanPath = path.replacingOccurrences(of: "\\", with: "/")
        while cleanPath.contains("//") {
            cleanPath = cleanPath.replacingOccurrences(of: "//", with: "/")
        }
        cleanPath = cleanPath.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        if cleanPath.lowercased().hasSuffix(".git") {
            cleanPath = String(cleanPath.dropLast(4))
        }
        cleanPath = cleanPath.trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard !cleanPath.isEmpty else { return nil }

        return "\(host)/\(cleanPath)"
    }

    static func matches(_ lhs: String?, _ rhs: String?) -> Bool {
        guard let left = normalize(lhs), let right = normalize(rhs) else { return false }
        return left == right
    }

    private static func scpSplit(_ raw: String) -> (authority: String, path: String)? {
        let hostStart: String.Index
        if let at = raw.lastIndex(of: "@") {
            hostStart = raw.index(after: at)
        } else {
            hostStart = raw.startIndex
        }
        let colonSearchStart: String.Index
        if hostStart < raw.endIndex, raw[hostStart] == "[" {
            guard let closeBracket = raw[hostStart...].firstIndex(of: "]") else { return nil }
            colonSearchStart = raw.index(after: closeBracket)
        } else {
            colonSearchStart = hostStart
        }
        guard let colon = raw[colonSearchStart...].firstIndex(of: ":") else { return nil }
        let authority = String(raw[..<colon])
        let path = String(raw[raw.index(after: colon)...])
        guard !authority.isEmpty,
              !path.isEmpty,
              !authority.contains("/"),
              !authority.contains("\\") else {
            return nil
        }
        // Reject Windows drive-letter paths such as C:\repo or C:/repo.
        if authority.count == 1,
           let letter = authority.first,
           letter.isASCII,
           letter.isLetter,
           path.hasPrefix("/") || path.hasPrefix("\\") {
            return nil
        }
        return (authority, path)
    }

    private static func normalizedAuthorityHost(_ raw: String, stripDefaultPorts: Bool = true) -> String? {
        let hostPort: String
        if let at = raw.lastIndex(of: "@") {
            hostPort = String(raw[raw.index(after: at)...])
        } else {
            hostPort = raw
        }
        guard !hostPort.isEmpty, !hostPort.contains("/"), !hostPort.contains("\\") else { return nil }

        if hostPort.hasPrefix("[") {
            guard let close = hostPort.firstIndex(of: "]") else { return nil }
            let ipv6 = hostPort[...close].lowercased()
            let after = String(hostPort[hostPort.index(after: close)...])
            if after.isEmpty { return ipv6 }
            guard after.hasPrefix(":") else { return nil }
            let portString = String(after.dropFirst())
            guard let port = Int(portString), (1...65535).contains(port) else { return nil }
            if stripDefaultPorts && (port == 22 || port == 443) { return ipv6 }
            return "\(ipv6):\(port)"
        }

        let parts = hostPort.split(separator: ":", omittingEmptySubsequences: false)
        if parts.count == 1 {
            let host = String(parts[0]).lowercased()
            return host.isEmpty ? nil : host
        }
        if parts.count == 2 {
            let host = String(parts[0]).lowercased()
            guard !host.isEmpty, let port = Int(parts[1]), (1...65535).contains(port) else { return nil }
            if stripDefaultPorts && (port == 22 || port == 443) { return host }
            return "\(host):\(port)"
        }
        return nil
    }
}

// MARK: - Places and remote models

/// Model entry reported under a place by `GET /api/places`.
struct PlaceModel: Codable, Equatable, Identifiable, Sendable {
    let id: String
    let name: String
    let loaded: Bool
    let state: String?
    let placeID: String
    let placeName: String
    let sizeBytes: Int64?
    let isVision: Bool
    let borrowed: ModelInfo?

    enum CodingKeys: String, CodingKey {
        case id, name, loaded, state, borrowed
        case displayName = "display_name"
        case placeID = "place_id"
        case placeName = "place_name"
        case sizeBytes = "size_bytes"
        case isVision = "is_vision"
    }

    init(
        id: String,
        name: String,
        loaded: Bool = false,
        state: String? = nil,
        placeID: String = "",
        placeName: String = "",
        sizeBytes: Int64? = nil,
        isVision: Bool = false,
        borrowed: ModelInfo? = nil
    ) {
        self.id = id
        self.name = name
        self.loaded = loaded
        self.state = state
        self.placeID = placeID
        self.placeName = placeName
        self.sizeBytes = sizeBytes
        self.isVision = isVision
        self.borrowed = borrowed
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        name = c.kindly(.name) ?? c.kindly(.displayName) ?? id
        state = c.kindly(.state)
        loaded = c.kindly(.loaded) ?? (state == "loaded")
        placeID = c.kindly(.placeID) ?? ""
        placeName = c.kindly(.placeName) ?? ""
        sizeBytes = c.kindly(.sizeBytes)
        isVision = c.kindly(.isVision) ?? false
        borrowed = c.kindly(.borrowed)
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        try c.encode(name, forKey: .name)
        try c.encode(loaded, forKey: .loaded)
        try c.encodeIfPresent(state, forKey: .state)
        if !placeID.isEmpty { try c.encode(placeID, forKey: .placeID) }
        if !placeName.isEmpty { try c.encode(placeName, forKey: .placeName) }
        try c.encodeIfPresent(sizeBytes, forKey: .sizeBytes)
        try c.encode(isVision, forKey: .isVision)
        try c.encodeIfPresent(borrowed, forKey: .borrowed)
    }

    var isLoaded: Bool { loaded || state == "loaded" }

    var displayLabel: String {
        guard !placeName.isEmpty, placeID != PlaceInfo.localID else { return name }
        return Copy.Places.remoteModelLabel(model: name, place: placeName)
    }

    fileprivate func tagged(placeID: String, placeName: String) -> PlaceModel {
        PlaceModel(
            id: id,
            name: name,
            loaded: loaded,
            state: state,
            placeID: self.placeID.isEmpty ? placeID : self.placeID,
            placeName: self.placeName.isEmpty ? placeName : self.placeName,
            sizeBytes: sizeBytes,
            isVision: isVision,
            borrowed: borrowed
        )
    }
}

extension Array where Element == PlaceInfo {
    var borrowedModels: [ModelInfo] {
        flatMap { place in
            place.models.compactMap { model -> ModelInfo? in
                guard var choice = model.borrowed, choice.computer != nil else { return nil }
                choice.computerOS = place.os
                // Older helpers can omit the state of the computer.
                if !place.isReady && place.state != .unknown {
                    choice.loaded = false
                    choice.state = .unsupported
                    choice.line = place.state.label
                }
                return choice
            }
        }
    }
}

/// Environment check results returned by `GET /api/places/{id}`.
struct PlacePreflight: Codable, Equatable, Sendable {
    let os: String?
    let arch: String?
    let pythonVersion: String?
    let gitVersion: String?
    let freeDiskGB: Double?
    let hasEngine: Bool?
    let missing: [String]

    enum CodingKeys: String, CodingKey {
        case os, arch, missing
        case pythonVersion = "python_version"
        case gitVersion = "git_version"
        case freeDiskGB = "free_disk_gb"
        case hasEngine = "has_engine"
    }

    init(
        os: String? = nil,
        arch: String? = nil,
        pythonVersion: String? = nil,
        gitVersion: String? = nil,
        freeDiskGB: Double? = nil,
        hasEngine: Bool? = nil,
        missing: [String] = []
    ) {
        self.os = os
        self.arch = arch
        self.pythonVersion = pythonVersion
        self.gitVersion = gitVersion
        self.freeDiskGB = freeDiskGB
        self.hasEngine = hasEngine
        self.missing = missing
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        os = c.kindly(.os)
        arch = c.kindly(.arch)
        pythonVersion = c.kindly(.pythonVersion)
        gitVersion = c.kindly(.gitVersion)
        freeDiskGB = c.kindly(.freeDiskGB)
        hasEngine = c.kindly(.hasEngine)
        missing = c.kindly(all: .missing)
    }
}

/// Project folder matched across places via Git remote.
struct PlaceProjectMatch: Codable, Equatable, Identifiable, Sendable {
    var id: String { "\(remote ?? path)::\(path)" }
    let name: String
    let path: String
    let remote: String?
    let localPath: String?

    enum CodingKeys: String, CodingKey {
        case name, path, remote
        case localPath = "local_path"
    }

    init(name: String? = nil, path: String, remote: String? = nil, localPath: String? = nil) {
        self.path = path
        self.name = name ?? PathWords.name(path)
        self.remote = remote
        self.localPath = localPath
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        name = c.kindly(.name) ?? PathWords.name(path)
        remote = c.kindly(.remote)
        localPath = c.kindly(.localPath)
    }

    var canonicalRemote: String? {
        CanonicalRemote.normalize(remote)
    }
}

/// One computer that can run or show work: this Mac, a paired Mac, or an SSH host.
struct PlaceInfo: Codable, Equatable, Identifiable, Sendable {
    static let localID = "local"

    enum Kind: String, Codable, Equatable, Hashable, Sendable {
        case local
        case mac
        case ssh
        case unknown

        init(from decoder: Decoder) throws {
            let raw = try decoder.singleValueContainer().decode(String.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            switch raw {
            case "local", "this_mac": self = .local
            case "mac", "paired_mac": self = .mac
            case "ssh": self = .ssh
            default: self = .unknown
            }
        }

        func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            try c.encode(rawValue)
        }

        var label: String {
            switch self {
            case .local: return Copy.Places.thisMac
            case .mac: return Copy.Places.pairedComputer
            case .ssh: return Copy.Places.ssh
            case .unknown: return Copy.Places.computer
            }
        }
    }

    enum State: String, Codable, Equatable, Hashable, Sendable {
        case ready
        case checking
        case helperMissing = "helper_missing"
        case offline
        case needsRemoval = "needs_removal"
        case error
        case unknown

        init(from decoder: Decoder) throws {
            let raw = try decoder.singleValueContainer().decode(String.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            self = State(rawValue: raw) ?? .unknown
        }

        func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            try c.encode(rawValue)
        }

        var label: String? {
            switch self {
            case .ready: return nil
            case .checking: return Copy.Places.checkingComputer
            case .helperMissing: return Copy.Places.helperMissing
            case .offline: return Copy.Places.offline
            case .needsRemoval: return Copy.Places.needsRemoval
            case .error, .unknown: return Copy.Places.offline
            }
        }
    }

    let id: String
    let name: String
    let kind: Kind
    let state: State
    let route: String?
    let host: String?
    let os: String?
    let arch: String?
    let helperVersion: String?
    let missing: [String]
    let models: [PlaceModel]
    let agents: [AgentInfo]
    let preflight: PlacePreflight?
    let projects: [PlaceProjectMatch]
    let detail: String?
    let freeDiskGB: Double?
    let checkedAt: String?

    enum CodingKeys: String, CodingKey {
        case id, name, kind, state, route, host, os, arch, missing, models, agents, preflight, projects, detail
        case helperVersion = "helper_version"
        case freeDiskGB = "free_disk_gb"
        case checkedAt = "checked_at"
    }

    init(
        id: String,
        name: String,
        kind: Kind = .mac,
        state: State = .ready,
        route: String? = nil,
        host: String? = nil,
        os: String? = nil,
        arch: String? = nil,
        helperVersion: String? = nil,
        missing: [String] = [],
        models: [PlaceModel] = [],
        agents: [AgentInfo] = [],
        preflight: PlacePreflight? = nil,
        projects: [PlaceProjectMatch] = [],
        detail: String? = nil,
        freeDiskGB: Double? = nil,
        checkedAt: String? = nil
    ) {
        self.id = id
        self.name = name
        self.kind = kind
        self.state = state
        self.route = route
        self.host = host
        self.os = os
        self.arch = arch
        self.helperVersion = helperVersion
        self.missing = missing
        self.models = models.map { $0.tagged(placeID: id, placeName: name) }
        self.agents = agents.map { Self.tagAgent($0, placeID: id, placeName: name) }
        self.preflight = preflight
        self.projects = projects
        self.detail = detail
        self.freeDiskGB = freeDiskGB ?? preflight?.freeDiskGB
        self.checkedAt = checkedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedID = try c.decode(String.self, forKey: .id)
        let decodedName = c.kindly(.name) ?? decodedID
        id = decodedID
        name = decodedName
        kind = c.kindly(.kind) ?? (decodedID == Self.localID ? .local : .unknown)
        state = c.kindly(.state) ?? .unknown
        let rawRoute: String? = c.kindly(.route)
        let trimmedRoute = rawRoute?.trimmingCharacters(in: .whitespacesAndNewlines)
        route = (trimmedRoute?.isEmpty == false) ? trimmedRoute : nil
        let rawHost: String? = c.kindly(.host)
        let trimmedHost = rawHost?.trimmingCharacters(in: .whitespacesAndNewlines)
        host = (trimmedHost?.isEmpty == false) ? trimmedHost : nil
        let rawPreflight: PlacePreflight? = c.kindly(.preflight)
        preflight = rawPreflight
        os = c.kindly(.os) ?? rawPreflight?.os
        arch = c.kindly(.arch) ?? rawPreflight?.arch
        helperVersion = c.kindly(.helperVersion)
        let topMissing: [String] = c.kindly(all: .missing)
        missing = !topMissing.isEmpty ? topMissing : (rawPreflight?.missing ?? [])
        let rawModels: [PlaceModel] = c.kindly(all: .models)
        models = rawModels.map { $0.tagged(placeID: decodedID, placeName: decodedName) }
        let rawAgents: [AgentInfo] = c.kindly(all: .agents)
        agents = rawAgents.map { Self.tagAgent($0, placeID: decodedID, placeName: decodedName) }
        projects = c.kindly(all: .projects)
        detail = c.kindly(.detail)
        freeDiskGB = c.kindly(.freeDiskGB) ?? rawPreflight?.freeDiskGB
        checkedAt = c.kindly(.checkedAt)
    }

    private static func tagAgent(_ agent: AgentInfo, placeID: String, placeName: String) -> AgentInfo {
        var copy = agent
        if copy.placeID == nil { copy.placeID = placeID }
        if copy.placeName == nil { copy.placeName = placeName }
        return copy
    }

    var isLocal: Bool { kind == .local || id == Self.localID }

    var isReady: Bool { state == .ready }

    var isWindows: Bool { os?.lowercased() == "windows" }

    var computerLabel: String {
        if isWindows { return Copy.Places.windowsPC }
        if kind == .mac, let os, ["darwin", "macos"].contains(os.lowercased()) { return Copy.Places.pairedMac }
        return kind.label
    }

    var routeSummary: String {
        if isLocal { return Copy.Places.here }
        if kind == .ssh {
            let platform = [os, arch].compactMap { $0 }.filter { !$0.isEmpty }.joined(separator: " ")
            if !platform.isEmpty { return "\(kind.label), \(platform)" }
            return kind.label
        }
        if let route {
            return "\(computerLabel), \(Copy.Places.routeLabel(route))"
        }
        return isWindows ? computerLabel : state.label ?? computerLabel
    }

    var disabledReason: String? {
        guard !isReady else { return nil }
        if !missing.isEmpty {
            return missing.joined(separator: ", ")
        }
        if let detail, !detail.isEmpty { return detail }
        return state.label
    }
}

struct PlacesResponse: Codable, Equatable, Sendable {
    let places: [PlaceInfo]

    enum CodingKeys: String, CodingKey {
        case places
    }

    init(places: [PlaceInfo] = []) {
        self.places = places
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        places = c.kindly(all: .places)
    }
}

struct PlacesResult: Equatable, Sendable {
    var places: [PlaceInfo]
    var isSupported: Bool
}

// MARK: - Single-port preview forwarding

struct PlaceTunnel: Codable, Equatable, Identifiable, Sendable {
    static let portRange = 1024...65535
    static let maxTunnelsPerPlace = 4

    let id: String
    let placeID: String
    let remotePort: Int
    let localPort: Int
    let localURL: String

    enum CodingKeys: String, CodingKey {
        case id
        case placeID = "place_id"
        case remotePort = "remote_port"
        case port
        case localPort = "local_port"
        case localURL = "local_url"
    }

    init(id: String, placeID: String = "", remotePort: Int, localPort: Int, localURL: String) {
        self.id = id
        self.placeID = placeID
        self.remotePort = remotePort
        self.localPort = localPort
        self.localURL = localURL
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let decodedURL = try c.decode(String.self, forKey: .localURL)
        guard Self.isLoopbackHTTPURL(decodedURL) else {
            throw DecodingError.dataCorruptedError(
                forKey: .localURL,
                in: c,
                debugDescription: "Tunnel local_url must use http:// on loopback."
            )
        }
        id = c.kindly(.id) ?? ""
        placeID = c.kindly(.placeID) ?? ""
        remotePort = c.kindly(.remotePort) ?? c.kindly(.port) ?? 0
        localPort = c.kindly(.localPort) ?? URLComponents(string: decodedURL)?.port ?? 0
        localURL = decodedURL
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(id, forKey: .id)
        if !placeID.isEmpty { try c.encode(placeID, forKey: .placeID) }
        try c.encode(remotePort, forKey: .remotePort)
        try c.encode(localPort, forKey: .localPort)
        try c.encode(localURL, forKey: .localURL)
    }

    static func isValidForwardPort(_ port: Int, helperPort: Int? = nil) -> Bool {
        guard portRange.contains(port) else { return false }
        if let helperPort, port == helperPort { return false }
        return true
    }

    static func isLoopbackHTTPURL(_ raw: String) -> Bool {
        guard let components = URLComponents(string: raw.trimmingCharacters(in: .whitespacesAndNewlines)),
              components.scheme?.lowercased() == "http",
              components.user == nil,
              components.password == nil,
              let host = components.host else {
            return false
        }
        return ConnectionConfig.isLoopbackHost(host)
    }
}

// MARK: - Fenced session moves

struct SessionMove: Codable, Equatable, Hashable, Sendable {
    enum State: String, Codable, Equatable, Hashable, Sendable {
        case idle
        case preparing
        case transferring
        case verifying
        case awaitingFinalize = "awaiting_finalize"
        case committed
        case rolledBack = "rolled_back"
        case moved
        case unknown

        init(from decoder: Decoder) throws {
            let raw = try decoder.singleValueContainer().decode(String.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            self = State(rawValue: raw) ?? .unknown
        }

        func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            try c.encode(rawValue)
        }

        var isInFlight: Bool {
            switch self {
            case .preparing, .transferring, .verifying, .awaitingFinalize, .unknown:
                return true
            default:
                return false
            }
        }

        var locksWrites: Bool {
            switch self {
            case .transferring, .verifying, .awaitingFinalize, .committed, .moved, .unknown:
                return true
            default:
                return false
            }
        }
    }

    let sessionID: String?
    let heldBy: String?
    let targetID: String?
    let targetName: String?
    let epoch: Int
    let moveID: String?
    let moveState: State
    let missingEnvKeys: [String]
    let blockedSecretFiles: [String]
    let detail: String?

    enum CodingKeys: String, CodingKey {
        case epoch, detail
        case sessionID = "session_id"
        case heldBy = "held_by"
        case targetID = "target_id"
        case targetName = "target_name"
        case moveID = "move_id"
        case moveState = "move_state"
        case missingEnvKeys = "missing_env_keys"
        case blockedSecretFiles = "blocked_secret_files"
    }

    init(
        sessionID: String? = nil,
        heldBy: String? = nil,
        targetID: String? = nil,
        targetName: String? = nil,
        epoch: Int = 0,
        moveID: String? = nil,
        moveState: State = .idle,
        missingEnvKeys: [String] = [],
        blockedSecretFiles: [String] = [],
        detail: String? = nil
    ) {
        self.sessionID = sessionID
        self.heldBy = heldBy
        self.targetID = targetID
        self.targetName = targetName
        self.epoch = epoch
        self.moveID = moveID
        self.moveState = moveState
        self.missingEnvKeys = missingEnvKeys
        self.blockedSecretFiles = blockedSecretFiles
        self.detail = detail
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sessionID = c.kindly(.sessionID)
        heldBy = c.kindly(.heldBy)
        targetID = c.kindly(.targetID)
        targetName = c.kindly(.targetName)
        epoch = max(0, c.kindly(.epoch) ?? 0)
        moveID = c.kindly(.moveID)
        let hasMoveState = c.contains(.moveState) && !((try? c.decodeNil(forKey: .moveState)) ?? false)
        moveState = hasMoveState ? (c.kindly(.moveState) ?? .unknown) : .idle
        missingEnvKeys = c.kindly(all: .missingEnvKeys)
        blockedSecretFiles = c.kindly(all: .blockedSecretFiles)
        detail = c.kindly(.detail)
    }

    static func fromFlatContainer(
        sessionID: String,
        heldBy: String?,
        targetID: String?,
        targetName: String?,
        epoch: Int?,
        moveID: String?,
        moveState: String?,
        missingEnvKeys: [String],
        blockedSecretFiles: [String],
        hasMoveState: Bool = false
    ) -> SessionMove {
        let parsedState: State
        if hasMoveState || moveState != nil {
            let trimmed = moveState?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
            parsedState = State(rawValue: trimmed) ?? .unknown
        } else {
            parsedState = .idle
        }
        return SessionMove(
            sessionID: sessionID,
            heldBy: heldBy,
            targetID: targetID,
            targetName: targetName,
            epoch: max(0, epoch ?? 0),
            moveID: moveID,
            moveState: parsedState,
            missingEnvKeys: missingEnvKeys,
            blockedSecretFiles: blockedSecretFiles
        )
    }

    func isWritable(on placeID: String = PlaceInfo.localID) -> Bool {
        guard !moveState.locksWrites else { return false }
        return heldBy == nil || heldBy == placeID
    }

    var canForkHere: Bool {
        moveState == .awaitingFinalize || moveState == .committed || moveState == .moved
    }
}

struct MoveSessionResponse: Codable, Equatable, Sendable {
    let sessionID: String?
    let newSessionID: String?
    let moveID: String?
    let moveState: SessionMove.State
    let heldBy: String?
    let targetName: String?
    let epoch: Int
    let missingEnvKeys: [String]
    let blockedSecretFiles: [String]
    let detail: String?

    enum CodingKeys: String, CodingKey {
        case epoch, detail
        case sessionID = "session_id"
        case newSessionID = "new_session_id"
        case moveID = "move_id"
        case moveState = "move_state"
        case heldBy = "held_by"
        case targetName = "target_name"
        case missingEnvKeys = "missing_env_keys"
        case blockedSecretFiles = "blocked_secret_files"
    }

    init(
        sessionID: String? = nil,
        newSessionID: String? = nil,
        moveID: String? = nil,
        moveState: SessionMove.State = .idle,
        heldBy: String? = nil,
        targetName: String? = nil,
        epoch: Int = 0,
        missingEnvKeys: [String] = [],
        blockedSecretFiles: [String] = [],
        detail: String? = nil
    ) {
        self.sessionID = sessionID
        self.newSessionID = newSessionID
        self.moveID = moveID
        self.moveState = moveState
        self.heldBy = heldBy
        self.targetName = targetName
        self.epoch = epoch
        self.missingEnvKeys = missingEnvKeys
        self.blockedSecretFiles = blockedSecretFiles
        self.detail = detail
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        sessionID = c.kindly(.sessionID)
        newSessionID = c.kindly(.newSessionID)
        moveID = c.kindly(.moveID)
        let hasMoveState = c.contains(.moveState) && !((try? c.decodeNil(forKey: .moveState)) ?? false)
        moveState = hasMoveState ? (c.kindly(.moveState) ?? .unknown) : .idle
        heldBy = c.kindly(.heldBy)
        targetName = c.kindly(.targetName)
        epoch = max(0, c.kindly(.epoch) ?? 0)
        missingEnvKeys = c.kindly(all: .missingEnvKeys)
        blockedSecretFiles = c.kindly(all: .blockedSecretFiles)
        detail = c.kindly(.detail)
    }

    var isBlockedBySecrets: Bool { !blockedSecretFiles.isEmpty }

    var statusNote: String? {
        if !blockedSecretFiles.isEmpty {
            return Copy.Places.moveBlockedSecrets(blockedSecretFiles)
        }
        if !missingEnvKeys.isEmpty, let place = targetName ?? heldBy, !place.isEmpty {
            return Copy.Places.moveMissingEnv(keys: missingEnvKeys, place: place)
        }
        return detail
    }
}

// MARK: - Guest links and suggestions

enum GuestTTL: String, Codable, CaseIterable, Identifiable, Equatable, Sendable {
    case day
    case week

    var id: String { rawValue }

    var label: String {
        switch self {
        case .day: return Copy.Places.ttlOneDay
        case .week: return Copy.Places.ttlSevenDays
        }
    }
}

/// Guest link metadata from `GET /api/guests`. Contains no link secret or PSK.
struct GuestLink: Codable, Equatable, Identifiable, Sendable {
    let id: String
    let sessionID: String
    let sessionTitle: String
    let label: String
    let createdAt: String
    let expiresAt: String
    let revokedAt: String?
    let waitingSuggestions: Int

    enum CodingKeys: String, CodingKey {
        case id, label
        case sessionID = "session_id"
        case sessionTitle = "session_title"
        case createdAt = "created_at"
        case expiresAt = "expires_at"
        case revokedAt = "revoked_at"
        case waitingSuggestions = "waiting_suggestions"
    }

    init(
        id: String,
        sessionID: String = "",
        sessionTitle: String = "",
        label: String = "",
        createdAt: String = "",
        expiresAt: String = "",
        revokedAt: String? = nil,
        waitingSuggestions: Int = 0
    ) {
        self.id = id
        self.sessionID = sessionID
        self.sessionTitle = sessionTitle
        self.label = label
        self.createdAt = createdAt
        self.expiresAt = expiresAt
        self.revokedAt = revokedAt
        self.waitingSuggestions = max(0, waitingSuggestions)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sessionID = c.kindly(.sessionID) ?? ""
        sessionTitle = c.kindly(.sessionTitle) ?? ""
        label = c.kindly(.label) ?? ""
        createdAt = c.kindly(.createdAt) ?? ""
        expiresAt = c.kindly(.expiresAt) ?? ""
        let rawRevoked: String? = c.kindly(.revokedAt)
        let trimmedRevoked = rawRevoked?.trimmingCharacters(in: .whitespacesAndNewlines)
        revokedAt = (trimmedRevoked?.isEmpty == false) ? trimmedRevoked : nil
        enum Other: String, CodingKey { case pending = "pending_suggestions" }
        let other = try decoder.container(keyedBy: Other.self)
        waitingSuggestions = max(0, c.kindly(.waitingSuggestions) ?? other.kindly(.pending) ?? 0)
    }

    var isRevoked: Bool { revokedAt != nil }

    func isExpired(now: Date = Date()) -> Bool {
        guard let expiry = TimestampFormatter.parse(expiresAt) else { return false }
        return expiry <= now
    }

    func expiryText(now: Date = Date()) -> String {
        if isRevoked { return Copy.Places.revoked }
        guard let expiry = TimestampFormatter.parse(expiresAt) else { return "" }
        let remaining = expiry.timeIntervalSince(now)
        if remaining <= 0 { return Copy.Places.expired }
        let days = Int(remaining / 86_400)
        if days >= 1 {
            return Copy.Places.expiresIn(trPlural("CountWords.day", days, "{1} day", "{1} days", CountWords.number(days)))
        }
        let hours = Int(remaining / 3_600)
        if hours >= 1 {
            return Copy.Places.expiresIn(trPlural("CountWords.hour", hours, "{1} hour", "{1} hours", CountWords.number(hours)))
        }
        let minutes = max(1, Int((remaining / 60).rounded()))
        return Copy.Places.expiresIn(trPlural("CountWords.minute", minutes, "{1} minute", "{1} minutes", CountWords.number(minutes)))
    }
}

struct GuestLinksResponse: Codable, Equatable, Sendable {
    let links: [GuestLink]

    enum CodingKeys: String, CodingKey {
        case links
    }

    init(links: [GuestLink] = []) {
        self.links = links
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        links = c.kindly(all: .links)
    }
}

struct GuestsResult: Equatable, Sendable {
    var links: [GuestLink]
    var isSupported: Bool
}

/// One-time answer from `POST /api/guests`. Redacts the fragment URL in logs and mirrors.
struct CreatedGuestLink: Decodable, Equatable, Sendable {
    let link: GuestLink
    let url: String

    enum CodingKeys: String, CodingKey {
        case url, link
    }

    init(link: GuestLink, url: String) {
        self.link = link
        self.url = url
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawURL = try (c.decodeIfPresent(String.self, forKey: .url) ?? c.decode(String.self, forKey: .link))
            .trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawURL.isEmpty else {
            throw DecodingError.dataCorruptedError(
                forKey: .url,
                in: c,
                debugDescription: "Guest link URL is empty."
            )
        }
        url = rawURL
        link = try GuestLink(from: decoder)
    }
}

extension CreatedGuestLink: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String {
        "CreatedGuestLink(id: \(link.id), sessionID: \(link.sessionID), url: redacted)"
    }

    var debugDescription: String { description }

    var customMirror: Mirror {
        let children: [Mirror.Child] = [
            (label: "link", value: link),
            (label: "url", value: "redacted"),
        ]
        return Mirror(self, children: children)
    }
}

enum SuggestionAction: String, Codable, Equatable, Sendable {
    case accept
    case dismiss
}

struct GuestSuggestion: Codable, Equatable, Identifiable, Sendable {
    static let maxTextLength = 4_000

    enum Status: String, Codable, Equatable, Hashable, Sendable {
        case pending
        case accepted
        case dismissed
        case unknown

        init(from decoder: Decoder) throws {
            let raw = try decoder.singleValueContainer().decode(String.self)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            self = Status(rawValue: raw) ?? .unknown
        }

        func encode(to encoder: Encoder) throws {
            var c = encoder.singleValueContainer()
            try c.encode(rawValue)
        }
    }

    let id: String
    let sessionID: String
    let guestID: String?
    let label: String
    let text: String
    let status: Status
    let createdAt: String
    let resolvedAt: String?

    enum CodingKeys: String, CodingKey {
        case id, label, text, status
        case sessionID = "session_id"
        case guestID = "guest_id"
        case createdAt = "created_at"
        case resolvedAt = "resolved_at"
    }

    init(
        id: String,
        sessionID: String = "",
        guestID: String? = nil,
        label: String = Copy.Places.guestFallback,
        text: String,
        status: Status = .pending,
        createdAt: String = "",
        resolvedAt: String? = nil
    ) {
        self.id = id
        self.sessionID = sessionID
        self.guestID = guestID
        let trimmedLabel = label.trimmingCharacters(in: .whitespacesAndNewlines)
        self.label = trimmedLabel.isEmpty ? Copy.Places.guestFallback : trimmedLabel
        self.text = text
        self.status = status
        self.createdAt = createdAt
        self.resolvedAt = resolvedAt
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        sessionID = c.kindly(.sessionID) ?? ""
        guestID = c.kindly(.guestID)
        let rawLabel: String? = c.kindly(.label)
        let trimmedLabel = rawLabel?.trimmingCharacters(in: .whitespacesAndNewlines)
        label = (trimmedLabel?.isEmpty == false) ? trimmedLabel! : Copy.Places.guestFallback
        text = c.kindly(.text) ?? ""
        status = c.kindly(.status) ?? .pending
        createdAt = c.kindly(.createdAt) ?? ""
        resolvedAt = c.kindly(.resolvedAt)
    }

    var isPending: Bool { status == .pending }

    static func isValidText(_ text: String) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return !trimmed.isEmpty && text.count <= maxTextLength
    }

    func canAccept(rights: DeviceRights) -> Bool {
        isPending && RightsPolicy.canAcceptSuggestion(rights)
    }

    func canDismiss(rights: DeviceRights) -> Bool {
        isPending && RightsPolicy.canDismissSuggestion(rights)
    }
}

// MARK: - Folding and place picker decisions

/// Folds long lists (such as 200 places or devices) past `limit` while keeping selected rows visible.
struct ListFold<Item: Identifiable & Equatable>: Equatable {
    static var defaultLimit: Int { 8 }

    let items: [Item]
    let limit: Int
    let isExpanded: Bool
    let keepIDs: Set<Item.ID>

    init(
        items: [Item],
        limit: Int = Self.defaultLimit,
        isExpanded: Bool = false,
        keepIDs: Set<Item.ID> = []
    ) {
        self.items = items
        self.limit = max(0, limit)
        self.isExpanded = isExpanded
        self.keepIDs = keepIDs
    }

    var visible: [Item] {
        guard !isExpanded, items.count > limit else { return items }
        var shown = Array(items.prefix(limit))
        if !keepIDs.isEmpty {
            var seen = Set(shown.map(\.id))
            for item in items.dropFirst(limit) where keepIDs.contains(item.id) && seen.insert(item.id).inserted {
                shown.append(item)
            }
        }
        return shown
    }

    var totalCount: Int { items.count }

    var hiddenCount: Int { max(0, items.count - visible.count) }

    var canToggle: Bool {
        items.dropFirst(limit).contains { !keepIDs.contains($0.id) }
    }

    var toggleTitle: String? {
        guard canToggle else { return nil }
        return isExpanded ? Copy.Places.showFewer : Copy.Places.showAll(items.count)
    }
}

/// Pure presentation model for picking a place, its models, and its agents on Mac and iPhone.
/// Adds search above 6 places and folds rows past 8 until expanded.
struct PlacePickerModel: Equatable, Sendable {
    static let searchThreshold = 6
    static let foldLimit = 8

    let places: [PlaceInfo]
    let device: AgentInfo.Device
    var query: String
    var selectedPlaceID: String?
    var isExpanded: Bool

    init(
        places: [PlaceInfo],
        device: AgentInfo.Device = .this,
        query: String = "",
        selectedPlaceID: String? = nil,
        isExpanded: Bool = false
    ) {
        self.places = places
        self.device = device
        self.query = query
        self.selectedPlaceID = selectedPlaceID
        self.isExpanded = isExpanded
    }

    var totalCount: Int { places.count }

    /// Based on unfiltered totalCount so narrowing results never hides the search field.
    var showsSearch: Bool { totalCount > Self.searchThreshold || !query.isEmpty }

    var trimmedQuery: String { query.trimmingCharacters(in: .whitespacesAndNewlines) }

    var matchingPlaces: [PlaceInfo] {
        let needle = trimmedQuery
        guard !needle.isEmpty else { return places }
        return places.filter { placeMatches($0, needle: needle) }
    }

    var fold: ListFold<PlaceInfo> {
        let keep: Set<String> = selectedPlaceID.map { [$0] } ?? []
        return ListFold(
            items: matchingPlaces,
            limit: Self.foldLimit,
            isExpanded: isExpanded,
            keepIDs: keep
        )
    }

    var visiblePlaces: [PlaceInfo] { fold.visible }

    var isEmpty: Bool { matchingPlaces.isEmpty }

    func canSelect(place: PlaceInfo) -> Bool {
        place.isReady
    }

    func disabledReason(for place: PlaceInfo) -> String? {
        place.disabledReason
    }

    func canSelect(agent: AgentInfo, on place: PlaceInfo) -> Bool {
        place.isReady && agent.state == .ready
    }

    func problem(for agent: AgentInfo, on place: PlaceInfo) -> String? {
        if agent.state == .missing && !place.isLocal {
            return Copy.Places.missingAgent(agent: agent.displayName, place: place.name)
        }
        return agent.problem
    }

    func models(for placeID: String) -> [PlaceModel] {
        guard let place = places.first(where: { $0.id == placeID }) else { return [] }
        let needle = trimmedQuery
        guard !needle.isEmpty, !placeMetadataMatches(place, needle: needle) else {
            return place.models
        }
        return place.models.filter { modelMatches($0, needle: needle) }
    }

    func agents(for placeID: String) -> [AgentInfo] {
        guard let place = places.first(where: { $0.id == placeID }) else { return [] }
        let needle = trimmedQuery
        guard !needle.isEmpty, !placeMetadataMatches(place, needle: needle) else {
            return place.agents
        }
        return place.agents.filter { agentMatches($0, needle: needle) }
    }

    var matchingModels: [PlaceModel] {
        let needle = trimmedQuery
        let source: [PlaceInfo]
        if needle.isEmpty,
           let selectedPlaceID,
           let selected = matchingPlaces.first(where: { $0.id == selectedPlaceID }) {
            source = [selected]
        } else {
            source = matchingPlaces
        }
        return source.flatMap { place in
            guard !needle.isEmpty, !placeMetadataMatches(place, needle: needle) else {
                return place.models
            }
            return place.models.filter { modelMatches($0, needle: needle) }
        }
    }

    private func placeMatches(_ place: PlaceInfo, needle: String) -> Bool {
        if placeMetadataMatches(place, needle: needle) { return true }
        if place.models.contains(where: { modelMatches($0, needle: needle) }) { return true }
        return place.agents.contains(where: { agentMatches($0, needle: needle) })
    }

    private func placeMetadataMatches(_ place: PlaceInfo, needle: String) -> Bool {
        let fields: [String?] = [place.name, place.id, place.host, place.computerLabel, place.os, place.arch]
        return fields.contains(where: { $0?.localizedStandardContains(needle) == true })
    }

    private func modelMatches(_ model: PlaceModel, needle: String) -> Bool {
        [model.name, model.id, model.displayLabel]
            .contains(where: { $0.localizedStandardContains(needle) })
    }

    private func agentMatches(_ agent: AgentInfo, needle: String) -> Bool {
        let fields: [String?] = [agent.displayName, agent.name, agent.id, agent.label]
        if fields.contains(where: { $0?.localizedStandardContains(needle) == true }) {
            return true
        }
        return agent.models.contains(where: {
            $0.name.localizedStandardContains(needle) || $0.id.localizedStandardContains(needle)
        })
    }
}
