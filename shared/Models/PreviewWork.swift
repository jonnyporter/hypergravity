import CoreGraphics
import Darwin
import Foundation

/// A DOM element or simulator region pointed at inside Preview and attached to a message.
struct PreviewPin: Codable, Equatable, Hashable, Identifiable, Sendable {
    enum Kind: String, Codable, Hashable, Sendable {
        case dom
        case simulator
    }

    static let maxPerMessage = 8
    static let maxLabelLength = 60

    let id: String
    var kind: Kind
    var label: String
    var sourceFile: String?
    var sourceLine: Int?
    var selector: String?
    var role: String?
    var text: String?
    var rect: [Double]?
    var imageDataURL: String?

    enum CodingKeys: String, CodingKey {
        case id, kind, label, selector, role, text, rect
        case sourceFile = "source_file"
        case sourceLine = "source_line"
        case imageDataURL = "image_data_url"
    }

    init(
        id: String,
        kind: Kind = .dom,
        label: String = "",
        sourceFile: String? = nil,
        sourceLine: Int? = nil,
        selector: String? = nil,
        role: String? = nil,
        text: String? = nil,
        rect: [Double]? = nil,
        imageDataURL: String? = nil
    ) {
        self.id = id
        self.kind = kind
        self.label = label
        self.sourceFile = Self.nonEmpty(sourceFile)
        self.sourceLine = sourceLine.flatMap { $0 > 0 ? $0 : nil }
        self.selector = Self.nonEmpty(selector)
        self.role = Self.nonEmpty(role)
        self.text = Self.nonEmpty(text)
        self.rect = Self.validRect(rect)
        self.imageDataURL = Self.nonEmpty(imageDataURL)
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawID = try c.decode(String.self, forKey: .id).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .id, in: c, debugDescription: "Empty pin ID.")
        }
        id = rawID
        if let rawKind: String = c.kindly(.kind) {
            kind = Kind(rawValue: rawKind) ?? .dom
        } else {
            kind = .dom
        }
        label = (c.kindly(.label) ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        sourceFile = Self.nonEmpty(c.kindly(.sourceFile))
        let rawLine: Int? = c.kindly(.sourceLine)
        sourceLine = rawLine.flatMap { $0 > 0 ? $0 : nil }
        selector = Self.nonEmpty(c.kindly(.selector))
        role = Self.nonEmpty(c.kindly(.role))
        text = Self.nonEmpty(c.kindly(.text))
        rect = Self.validRect(c.kindly(.rect))
        imageDataURL = Self.nonEmpty(c.kindly(.imageDataURL))
    }

    /// Short file and line reference such as `Checkout.tsx:41`.
    var sourceSpot: String? {
        guard let sourceFile else { return nil }
        let file = (sourceFile as NSString).lastPathComponent
        guard !file.isEmpty else { return nil }
        if let sourceLine { return "\(file):\(sourceLine)" }
        return file
    }

    /// Full label for `.help` and VoiceOver, falling back to role, text, and size when unnamed.
    var displayLabel: String {
        if !label.isEmpty { return label }
        let roleWord = role ?? "element"
        let textWord = text ?? ""
        if let rect,
           let w = Int(exactly: rect[2].rounded()),
           let h = Int(exactly: rect[3].rounded()),
           w > 0, h > 0 {
            let base = Copy.Preview.pinFallback(roleWord, textWord, w, h)
            return sourceSpot.map { "\(base), \($0)" } ?? base
        }
        let base = textWord.isEmpty ? roleWord : "\(roleWord) “\(textWord)”"
        return sourceSpot.map { "\(base), \($0)" } ?? base
    }

    /// Truncates to `limit` characters while keeping the file and line tail visible.
    func truncatedLabel(limit: Int = Self.maxLabelLength) -> String {
        let full = displayLabel
        guard limit > 0 else { return "" }
        guard full.count > limit else { return full }
        if let spot = sourceSpot, spot.count + 3 < limit {
            let suffix = ", \(spot)"
            let head = full.hasSuffix(suffix) ? String(full.dropLast(suffix.count)) : full
            let headBudget = limit - suffix.count
            if headBudget >= 2 {
                return "\(head.prefix(headBudget - 1))…\(suffix)"
            }
        }
        guard limit > 1 else { return "…" }
        return "\(full.prefix(limit - 1))…"
    }

    private static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    private static func validRect(_ raw: [Double]?) -> [Double]? {
        let maxCoord = Double(Int32.max)
        guard let raw,
              raw.count == 4,
              raw.allSatisfy(\.isFinite),
              abs(raw[0]) <= maxCoord,
              abs(raw[1]) <= maxCoord,
              raw[2] >= 0, raw[2] <= maxCoord,
              raw[3] >= 0, raw[3] <= maxCoord else {
            return nil
        }
        return raw
    }
}

/// Summary flag emitted on `Work.proof`, including non-Git folders where `Work.checks` is absent.
struct ProofStatus: Codable, Equatable, Hashable, Sendable {
    var hasProof: Bool
    var proofStale: Bool
    var hadSignIn: Bool

    enum CodingKeys: String, CodingKey {
        case hasProof = "has_proof"
        case proofStale = "proof_stale"
        case hadSignIn = "had_sign_in"
    }

    init(hasProof: Bool = false, proofStale: Bool = false, hadSignIn: Bool = false) {
        self.hasProof = hasProof
        self.proofStale = proofStale
        self.hadSignIn = hadSignIn
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hasProof = c.kindly(.hasProof) ?? false
        proofStale = c.kindly(.proofStale) ?? false
        hadSignIn = c.kindly(.hadSignIn) ?? false
    }
}

/// Before-and-after proof artifacts attached to `CheckList.proof` and `GET /api/sessions/{id}/proof`.
struct ProofSummary: Codable, Equatable, Hashable, Sendable {
    var beforeURL: String?
    var afterURL: String?
    var recordingURL: String?
    var beforeTree: String?
    var afterTree: String?
    var isStale: Bool
    var capturedAt: String?
    var hadSignIn: Bool

    enum CodingKeys: String, CodingKey {
        case beforeURL = "before_url"
        case afterURL = "after_url"
        case recordingURL = "recording_url"
        case beforeTree = "before_tree"
        case afterTree = "after_tree"
        case isStale = "is_stale"
        case capturedAt = "captured_at"
        case hadSignIn = "had_sign_in"
    }

    init(
        beforeURL: String? = nil,
        afterURL: String? = nil,
        recordingURL: String? = nil,
        beforeTree: String? = nil,
        afterTree: String? = nil,
        isStale: Bool = false,
        capturedAt: String? = nil,
        hadSignIn: Bool = false
    ) {
        self.beforeURL = Self.nonEmpty(beforeURL)
        self.afterURL = Self.nonEmpty(afterURL)
        self.recordingURL = Self.nonEmpty(recordingURL)
        self.beforeTree = Self.nonEmpty(beforeTree)
        self.afterTree = Self.nonEmpty(afterTree)
        self.isStale = isStale
        self.capturedAt = Self.nonEmpty(capturedAt)
        self.hadSignIn = hadSignIn
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        beforeURL = Self.nonEmpty(c.kindly(.beforeURL))
        afterURL = Self.nonEmpty(c.kindly(.afterURL))
        recordingURL = Self.nonEmpty(c.kindly(.recordingURL))
        beforeTree = Self.nonEmpty(c.kindly(.beforeTree))
        afterTree = Self.nonEmpty(c.kindly(.afterTree))
        isStale = c.kindly(.isStale) ?? false
        capturedAt = Self.nonEmpty(c.kindly(.capturedAt))
        hadSignIn = c.kindly(.hadSignIn) ?? false
    }

    var hasAnyArtifact: Bool {
        beforeURL != nil || afterURL != nil || recordingURL != nil
    }

    private static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}

/// Preview state returned by `GET /api/sessions/{id}/preview`.
struct PreviewInfo: Codable, Equatable, Hashable, Sendable {
    var port: Int?
    var url: String?
    var projectPorts: [Int]
    var allowedOrigins: [String]
    var simulatorUDID: String?
    var hasMacView: Bool

    enum CodingKeys: String, CodingKey {
        case port, url
        case projectPorts = "project_ports"
        case allowedOrigins = "allowed_origins"
        case simulatorUDID = "simulator_udid"
        case hasMacView = "has_mac_view"
    }

    init(
        port: Int? = nil,
        url: String? = nil,
        projectPorts: [Int] = [],
        allowedOrigins: [String] = [],
        simulatorUDID: String? = nil,
        hasMacView: Bool = false
    ) {
        self.port = port.flatMap { (1...65535).contains($0) ? $0 : nil }
        self.url = Self.nonEmpty(url)
        self.projectPorts = projectPorts.filter { (1...65535).contains($0) }
        self.allowedOrigins = allowedOrigins.compactMap(PreviewOrigin.normalized)
        self.simulatorUDID = Self.nonEmpty(simulatorUDID)
        self.hasMacView = hasMacView
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawPort: Int? = c.kindly(.port)
        port = rawPort.flatMap { (1...65535).contains($0) ? $0 : nil }
        url = Self.nonEmpty(c.kindly(.url))
        projectPorts = (c.kindly(all: .projectPorts) as [Int]).filter { (1...65535).contains($0) }
        allowedOrigins = (c.kindly(all: .allowedOrigins) as [String]).compactMap(PreviewOrigin.normalized)
        simulatorUDID = Self.nonEmpty(c.kindly(.simulatorUDID))
        hasMacView = c.kindly(.hasMacView) ?? false
    }

    func allowsPort(_ candidate: Int) -> Bool {
        projectPorts.contains(candidate)
    }

    private static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}

/// An iOS simulator entry returned by `GET /api/simulators`.
struct SimulatorInfo: Codable, Equatable, Hashable, Identifiable, Sendable {
    let udid: String
    var name: String
    var runtime: String
    var state: String
    var inUseBySession: String?
    var isFree: Bool

    var id: String { udid }
    func available(to session: String) -> Bool {
        isFree || inUseBySession == session
    }

    var isBooted: Bool { state.lowercased() == "booted" }

    enum CodingKeys: String, CodingKey {
        case udid, name, runtime, state
        case inUseBySession = "in_use_by_session"
        case isFree = "is_free"
    }

    init(
        udid: String,
        name: String = "",
        runtime: String = "",
        state: String = "Shutdown",
        inUseBySession: String? = nil,
        isFree: Bool = false
    ) {
        self.udid = udid
        self.name = name
        self.runtime = runtime
        self.state = state
        self.inUseBySession = Self.nonEmpty(inUseBySession)
        self.isFree = isFree
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let rawUDID = try c.decode(String.self, forKey: .udid).trimmingCharacters(in: .whitespacesAndNewlines)
        guard !rawUDID.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .udid, in: c, debugDescription: "Empty simulator UDID.")
        }
        udid = rawUDID
        name = c.kindly(.name) ?? rawUDID
        runtime = c.kindly(.runtime) ?? ""
        state = c.kindly(.state) ?? "Shutdown"
        inUseBySession = Self.nonEmpty(c.kindly(.inUseBySession))
        isFree = c.kindly(.isFree) ?? false
    }

    private static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}

/// Response wrapper for `GET /api/simulators`.
struct SimulatorsResponse: Codable, Equatable, Sendable {
    static let listCap = 200
    static let searchThreshold = 6

    var simulators: [SimulatorInfo]

    enum CodingKeys: String, CodingKey { case simulators }

    init(simulators: [SimulatorInfo] = []) {
        self.simulators = simulators
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        simulators = c.kindly(all: .simulators)
    }
}

/// Viewport preset options for Mac and iPhone Preview.
enum PreviewSize: String, CaseIterable, Identifiable, Sendable {
    case window
    case tablet
    case phone
    case fit
    case desktop

    var id: String { rawValue }

    var label: String {
        switch self {
        case .window: return Copy.Preview.window
        case .tablet: return Copy.Preview.tablet
        case .phone: return Copy.Preview.phone
        case .fit: return Copy.Preview.fit
        case .desktop: return Copy.Preview.desktop
        }
    }

    var viewportSize: CGSize? {
        switch self {
        case .tablet: return CGSize(width: 768, height: 1024)
        case .phone: return CGSize(width: 390, height: 844)
        case .window, .fit, .desktop: return nil
        }
    }
}

/// Zoom stops for the Preview viewport.
enum PreviewZoom: Int, CaseIterable, Identifiable, Sendable {
    case p75 = 75
    case p100 = 100
    case p125 = 125
    case p150 = 150

    var id: Int { rawValue }
    var scale: Double { Double(rawValue) / 100.0 }
    var label: String { "\(rawValue)%" }
}

/// Origin validator accepting exact `https://` origins or loopback `http://` origins without wildcards.
enum PreviewOrigin {
    private static let disallowedHostChars = CharacterSet(charactersIn: "*/\\@?#")

    static func normalized(_ raw: String) -> String? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              !trimmed.contains("*"),
              trimmed.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !trimmed.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }),
              let parts = URLComponents(string: trimmed),
              let scheme = parts.scheme?.lowercased(),
              parts.user == nil,
              parts.password == nil,
              parts.query == nil,
              parts.fragment == nil,
              parts.path.isEmpty || parts.path == "/",
              parts.percentEncodedHost?.contains("%") != true,
              let rawHost = parts.host,
              !rawHost.isEmpty else {
            return nil
        }
        let host: String
        if rawHost.hasPrefix("[") || rawHost.hasSuffix("]") {
            guard rawHost.hasPrefix("["), rawHost.hasSuffix("]") else { return nil }
            host = String(rawHost.dropFirst().dropLast()).lowercased()
        } else {
            host = rawHost.lowercased()
        }
        guard !host.isEmpty,
              !host.contains("["),
              !host.contains("]"),
              host.rangeOfCharacter(from: disallowedHostChars) == nil,
              host.rangeOfCharacter(from: .whitespacesAndNewlines) == nil else {
            return nil
        }
        if host.contains(":") {
            guard isValidIPv6(host) else { return nil }
        }
        let isLoopback = ConnectionConfig.isLoopbackHost(host)
        guard scheme == "https" || (scheme == "http" && isLoopback) else { return nil }
        if let port = parts.port, !(1...65535).contains(port) { return nil }
        let formattedHost = host.contains(":") ? "[\(host)]" : host
        let defaultPort = scheme == "https" ? 443 : 80
        if let port = parts.port, port != defaultPort {
            return "\(scheme)://\(formattedHost):\(port)"
        }
        return "\(scheme)://\(formattedHost)"
    }

    static func isProjectLoopbackOrigin(_ raw: String, ports: [Int]) -> Bool {
        guard let normalized = normalized(raw),
              let parts = URLComponents(string: normalized),
              parts.scheme?.lowercased() == "http",
              let host = parts.host,
              ConnectionConfig.isLoopbackHost(host) else {
            return false
        }
        let port = parts.port ?? 80
        return ports.contains(port)
    }

    private static func isValidIPv6(_ host: String) -> Bool {
        var addr = in6_addr()
        return host.withCString { inet_pton(AF_INET6, $0, &addr) == 1 }
    }
}

/// Arbitrary JSON value for browser RPC arguments and results.
enum JSONValue: Codable, Equatable, Hashable, Sendable {
    case string(String)
    case int(Int)
    case double(Double)
    case bool(Bool)
    case array([JSONValue])
    case object([String: JSONValue])
    case null

    var stringValue: String? {
        if case let .string(value) = self { return value }
        return nil
    }

    var intValue: Int? {
        if case let .int(value) = self { return value }
        return nil
    }

    var doubleValue: Double? {
        switch self {
        case let .double(value): return value
        case let .int(value): return Double(value)
        default: return nil
        }
    }

    var boolValue: Bool? {
        if case let .bool(value) = self { return value }
        return nil
    }

    init(from decoder: Decoder) throws {
        let container = try decoder.singleValueContainer()
        if container.decodeNil() {
            self = .null
        } else if let value = try? container.decode(Bool.self) {
            self = .bool(value)
        } else if let value = try? container.decode(Int.self) {
            self = .int(value)
        } else if let value = try? container.decode(Double.self) {
            self = .double(value)
        } else if let value = try? container.decode(String.self) {
            self = .string(value)
        } else if let value = try? container.decode([JSONValue].self) {
            self = .array(value)
        } else if let value = try? container.decode([String: JSONValue].self) {
            self = .object(value)
        } else {
            throw DecodingError.dataCorruptedError(in: container, debugDescription: "Unsupported JSON value.")
        }
    }

    func encode(to encoder: Encoder) throws {
        var container = encoder.singleValueContainer()
        switch self {
        case let .string(value): try container.encode(value)
        case let .int(value): try container.encode(value)
        case let .double(value): try container.encode(value)
        case let .bool(value): try container.encode(value)
        case let .array(value): try container.encode(value)
        case let .object(value): try container.encode(value)
        case .null: try container.encodeNil()
        }
    }
}

struct PhoneConsole {
    private(set) var count = 0
    private(set) var recent: [String] = []

    mutating func record(_ text: String) {
        guard !text.isEmpty, text.utf8.count <= 4096 else { return }
        count += 1
        if recent.count == 100 { recent.removeFirst() }
        recent.append(KeyFinder.keys(in: text).isEmpty ? text : Copy.Screen.labelApiKey)
    }
}
