import AppKit
import AVFoundation
import CoreGraphics
import CoreVideo
import CryptoKit
import Darwin
import Foundation
import ImageIO
import Observation
import UniformTypeIdentifiers
import WebKit
import Vision

// MARK: - Navigation allowlist and WebKit content rules

/// Enforces project-port and exact-origin allowlisting across loads, redirects, iframes, and subresources.
struct PreviewNavigationPolicy: Hashable, Sendable {
    static let defaultHelperPort = SavedSettings.defaultPort
    static let defaultLMStudioPort = 1234

    var projectPorts: Set<Int>
    var allowedOrigins: Set<String>
    var signInAllowedOrigins: Set<String>
    var helperPort: Int?
    var lmStudioPort: Int?
    var permissionBridgePorts: Set<Int>
    var isHelperUnsupported: Bool

    init(
        projectPorts: Set<Int> = [],
        allowedOrigins: Set<String> = [],
        signInAllowedOrigins: Set<String> = [],
        helperPort: Int? = Self.defaultHelperPort,
        lmStudioPort: Int? = Self.defaultLMStudioPort,
        permissionBridgePorts: Set<Int> = [],
        isHelperUnsupported: Bool = false
    ) {
        self.projectPorts = Set(projectPorts.filter { (1...65535).contains($0) })
        self.allowedOrigins = Set(allowedOrigins.compactMap(PreviewOrigin.normalized))
        self.signInAllowedOrigins = Set(signInAllowedOrigins.compactMap(PreviewOrigin.normalized))
        self.helperPort = helperPort.flatMap { (1...65535).contains($0) ? $0 : nil }
        self.lmStudioPort = lmStudioPort.flatMap { (1...65535).contains($0) ? $0 : nil }
        self.permissionBridgePorts = Set(permissionBridgePorts.filter { (1...65535).contains($0) })
        self.isHelperUnsupported = isHelperUnsupported
    }

    var blockedPorts: Set<Int> {
        var ports = permissionBridgePorts.union([Self.defaultHelperPort, Self.defaultLMStudioPort])
        if let helperPort { ports.insert(helperPort) }
        if let lmStudioPort { ports.insert(lmStudioPort) }
        return ports
    }

    /// True for loopback hosts, wildcard addresses, and IPv4-mapped loopback aliases.
    static func isAnyLoopbackHost(_ rawHost: String) -> Bool {
        var host = rawHost.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if host.hasPrefix("[") && host.hasSuffix("]") {
            host = String(host.dropFirst().dropLast())
        }
        while host.hasSuffix(".") { host.removeLast() }
        if host == "localhost" || host.hasSuffix(".localhost") || host == "0.0.0.0" || host == "::" {
            return true
        }
        var v4 = in_addr()
        if host.withCString({ inet_pton(AF_INET, $0, &v4) }) == 1 {
            let first = withUnsafeBytes(of: v4.s_addr) { $0[0] }
            return first == 127 || first == 0
        }
        var v6 = in6_addr()
        if host.withCString({ inet_pton(AF_INET6, $0, &v6) }) == 1 {
            let bytes = withUnsafeBytes(of: v6) { Array($0) }
            guard bytes.count == 16 else { return false }
            if bytes.allSatisfy({ $0 == 0 }) { return true }
            if bytes[0..<15].allSatisfy({ $0 == 0 }) && bytes[15] == 1 { return true }
            let isV4Mapped = bytes[0..<10].allSatisfy({ $0 == 0 }) && bytes[10] == 0xff && bytes[11] == 0xff
            return isV4Mapped && (bytes[12] == 127 || bytes[12] == 0)
        }
        return false
    }

    func allows(url: URL, isMainFrame: Bool = true) -> Bool {
        let raw = url.absoluteString.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !raw.isEmpty,
              !raw.contains("\\"),
              !raw.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return false
        }
        if raw.lowercased() == "about:blank" {
            return true
        }
        guard let parts = URLComponents(url: url, resolvingAgainstBaseURL: true),
              let scheme = parts.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              parts.user == nil,
              parts.password == nil,
              parts.percentEncodedHost?.contains("%") != true,
              let rawHost = parts.host,
              !rawHost.isEmpty else {
            return false
        }
        _ = isMainFrame
        let bareHost = rawHost.hasPrefix("[") && rawHost.hasSuffix("]")
            ? String(rawHost.dropFirst().dropLast()).lowercased()
            : rawHost.lowercased()
        let defaultPort = scheme == "https" ? 443 : 80
        let port = parts.port ?? defaultPort
        guard (1...65535).contains(port) else { return false }

        if blockedPorts.contains(port) {
            return false
        }

        if scheme == "http" && ConnectionConfig.isLoopbackHost(bareHost) {
            if projectPorts.contains(port) {
                return true
            }
            return false
        }

        guard scheme == "https", Self.externalHost(bareHost) else { return false }
        let formattedHost = bareHost.contains(":") ? "[\(bareHost)]" : bareHost
        let candidate = port == defaultPort
            ? "\(scheme)://\(formattedHost)"
            : "\(scheme)://\(formattedHost):\(port)"
        guard let normalized = PreviewOrigin.normalized(candidate) else { return false }
        return allowedOrigins.contains(normalized) || signInAllowedOrigins.contains(normalized)
    }

    func allowsNavigation(to rawURL: String) -> Bool {
        guard let url = URL(string: rawURL.trimmingCharacters(in: .whitespacesAndNewlines)) else {
            return false
        }
        return allows(url: url, isMainFrame: true)
    }

    /// WebKit accepts a subset of regular expressions without alternation.
    /// Canonical network URLs have a slash after their authority.
    func contentRuleListJSON() -> String {
        var rules: [[String: Any]] = []
        func add(_ filter: String, _ type: String = "block") {
            rules.append(["trigger": ["url-filter": filter], "action": ["type": type]])
        }
        add(".*")
        for port in projectPorts.subtracting(blockedPorts).sorted() {
            for host in ["127\\.0\\.0\\.1", "localhost", "\\[::1\\]"] {
                for scheme in ["http", "ws"] {
                    let suffix = port == 80 ? "(:80)?" : ":\(port)"
                    add("^\(scheme)://\(host)\(suffix)/", "ignore-previous-rules")
                }
            }
        }
        for origin in allowedOrigins.union(signInAllowedOrigins).sorted() {
            for filter in Self.contentRuleFilters(for: origin, blockedPorts: blockedPorts) {
                add(filter, "ignore-previous-rules")
            }
        }
        for port in blockedPorts.sorted() {
            add("^[a-z]+://[^/]+:\(port)/")
        }
        guard let data = try? JSONSerialization.data(withJSONObject: rules, options: [.sortedKeys]) else {
            return #"[{"trigger":{"url-filter":".*"},"action":{"type":"block"}}]"#
        }
        return String(decoding: data, as: UTF8.self)
    }

    static func externalHost(_ host: String) -> Bool {
        guard !isAnyLoopbackHost(host), host.contains("."), !host.hasSuffix("."),
              host.last?.isLetter == true, !host.hasSuffix(".local") else { return false }
        return host.utf8.allSatisfy { (97...122).contains($0) || (48...57).contains($0) || $0 == 45 || $0 == 46 }
    }

    static func contentRuleFilters(for origin: String, blockedPorts: Set<Int>) -> [String] {
        guard let normalized = PreviewOrigin.normalized(origin), let parts = URLComponents(string: normalized),
              parts.scheme == "https", let host = parts.host, externalHost(host),
              !blockedPorts.contains(parts.port ?? 443) else { return [] }
        let suffix = parts.port.map { ":\($0)" } ?? "(:443)?"
        let pattern = host.replacingOccurrences(of: ".", with: "\\.")
        return ["https", "wss"].map { "^\($0)://\(pattern)\(suffix)/" }
    }

    static func parsePort(from urlString: String?) -> Int? {
        guard let urlString,
              let parts = URLComponents(string: urlString.trimmingCharacters(in: .whitespacesAndNewlines)),
              let scheme = parts.scheme?.lowercased(),
              scheme == "http" || scheme == "https" else {
            return nil
        }
        let port = parts.port ?? (scheme == "https" ? 443 : 80)
        return (1...65535).contains(port) ? port : nil
    }


}

// MARK: - Per-project WKWebsiteDataStore and origin-only cookie sync

/// Maps a cookie snapshot to normalized origins only, dropping cookie names, paths, and values immediately.
struct PreviewCookieRecord: Equatable, Sendable {
    let domain: String
    let isSecure: Bool
    let ports: [Int]

    init(domain: String, isSecure: Bool, ports: [Int] = []) {
        self.domain = domain
        self.isSecure = isSecure
        self.ports = ports
    }

    init(cookie: HTTPCookie) {
        self.domain = cookie.domain
        self.isSecure = cookie.isSecure
        self.ports = cookie.portList?.map(\.intValue) ?? []
    }
}

enum PreviewCookieOriginSync {
    /// Deterministic identifier so a project reuses one isolated `WKWebsiteDataStore` across restarts.
    static func storeIdentifier(for projectPath: String) -> UUID {
        var normalized = projectPath.trimmingCharacters(in: .whitespacesAndNewlines)
        while normalized.count > 1, normalized.hasSuffix("/") { normalized.removeLast() }
        let digest = Array(SHA256.hash(data: Data("hypergravity.preview.store.v1:\(normalized)".utf8)))
        var bytes: uuid_t = (
            digest[0], digest[1], digest[2], digest[3],
            digest[4], digest[5], digest[6], digest[7],
            digest[8], digest[9], digest[10], digest[11],
            digest[12], digest[13], digest[14], digest[15]
        )
        bytes.6 = (bytes.6 & 0x0F) | 0x50
        bytes.8 = (bytes.8 & 0x3F) | 0x80
        return UUID(uuid: bytes)
    }

    /// Extracts exact origins only; never keeps or forwards cookie names or values.
    static func origins(
        from cookies: [PreviewCookieRecord],
        projectPorts: Set<Int> = [],
        knownOrigins: Set<String> = []
    ) -> Set<String> {
        var result: Set<String> = []
        for cookie in cookies {
            for origin in origins(for: cookie, projectPorts: projectPorts, knownOrigins: knownOrigins) {
                result.insert(origin)
            }
        }
        return result
    }

    static func origins(
        for cookie: PreviewCookieRecord,
        projectPorts: Set<Int> = [],
        knownOrigins: Set<String> = []
    ) -> [String] {
        var host = cookie.domain.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        while host.hasPrefix(".") { host.removeFirst() }
        while host.hasSuffix(".") { host.removeLast() }
        guard !host.isEmpty,
              !host.contains("*"),
              !host.contains("/"),
              !host.contains("\\"),
              !host.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }) else {
            return []
        }

        let formattedHost = host.contains(":") && !host.hasPrefix("[") ? "[\(host)]" : host
        let isLoopback = ConnectionConfig.isLoopbackHost(host)
        let validPorts = cookie.ports.filter { (1...65535).contains($0) }

        if isLoopback {
            let scheme = cookie.isSecure ? "https" : "http"
            var candidates: [String] = []
            if !validPorts.isEmpty {
                for port in validPorts {
                    if let normalized = PreviewOrigin.normalized("\(scheme)://\(formattedHost):\(port)") {
                        candidates.append(normalized)
                    }
                }
            } else {
                for port in projectPorts.sorted() where (1...65535).contains(port) {
                    if let normalized = PreviewOrigin.normalized("\(scheme)://\(formattedHost):\(port)") {
                        candidates.append(normalized)
                    }
                }
                for known in knownOrigins {
                    guard let parts = URLComponents(string: known),
                          let knownHost = parts.host?.lowercased(),
                          bareHost(knownHost) == bareHost(host) else {
                        continue
                    }
                    candidates.append(known)
                }
            }
            return Array(Set(candidates)).sorted()
        }

        // Non-loopback sign-ins always normalize to exact https:// origins so guards stay strict.
        if !validPorts.isEmpty {
            return validPorts.compactMap { port in
                PreviewOrigin.normalized("https://\(formattedHost):\(port)")
            }
        }
        var matches = knownOrigins.filter { cookieMatches(cookie, origin: $0) }
        if let origin = PreviewOrigin.normalized("https://\(formattedHost)") { matches.insert(origin) }
        return matches.sorted()
    }

    static func cookieMatches(_ cookie: PreviewCookieRecord, origin: String) -> Bool {
        guard let normalized = PreviewOrigin.normalized(origin),
              let parts = URLComponents(string: normalized),
              let rawOriginHost = parts.host else {
            return false
        }
        let originHost = bareHost(rawOriginHost)
        var cookieHost = bareHost(cookie.domain)
        while cookieHost.hasPrefix(".") { cookieHost.removeFirst() }
        guard !cookieHost.isEmpty else { return false }
        let hostMatches = cookieHost == originHost || originHost.hasSuffix("." + cookieHost)
        guard hostMatches else { return false }
        let originPort = parts.port ?? (parts.scheme?.lowercased() == "https" ? 443 : 80)
        let validPorts = cookie.ports.filter { (1...65535).contains($0) }
        if !validPorts.isEmpty {
            return validPorts.contains(originPort)
        }
        return true
    }

    static func recordMatches(_ displayName: String, origin: String) -> Bool {
        guard let normalized = PreviewOrigin.normalized(origin),
              let parts = URLComponents(string: normalized),
              let rawOriginHost = parts.host else {
            return false
        }
        let originHost = bareHost(rawOriginHost)
        let recordHost = bareHost(displayName)
        guard !recordHost.isEmpty, recordHost.contains(".") || ConnectionConfig.isLoopbackHost(recordHost) else {
            return false
        }
        return recordHost == originHost || originHost.hasSuffix("." + recordHost)
    }

    private static func bareHost(_ raw: String) -> String {
        var host = raw.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if host.hasPrefix("[") && host.hasSuffix("]") {
            host = String(host.dropFirst().dropLast())
        }
        while host.hasSuffix(".") { host.removeLast() }
        return host
    }
}

enum PreviewStoreError: LocalizedError, Equatable, Sendable {
    case invalidOrigin
    case dataStillPresent

    var errorDescription: String? {
        switch self {
        case .invalidOrigin: return Copy.Preview.signInInvalidOrigin
        case .dataStillPresent: return Copy.Preview.signInBlocked
        }
    }
}

@MainActor
protocol PreviewDataStoreManaging: AnyObject {
    var identifier: UUID { get }
    func cookieOrigins(projectPorts: Set<Int>, knownOrigins: Set<String>) async -> Set<String>
    func deleteData(forOrigin origin: String) async throws
}

@MainActor
final class WebKitPreviewDataStore: PreviewDataStoreManaging {
    let identifier: UUID
    let store: WKWebsiteDataStore

    init(projectPath: String) {
        let id = PreviewCookieOriginSync.storeIdentifier(for: projectPath)
        self.identifier = id
        self.store = WKWebsiteDataStore(forIdentifier: id)
    }

    func cookieOrigins(projectPorts: Set<Int>, knownOrigins: Set<String>) async -> Set<String> {
        let cookies = await fetchCookies()
        // Convert straight to origin strings without persisting or logging cookie objects.
        let records = cookies.map(PreviewCookieRecord.init(cookie:))
        return PreviewCookieOriginSync.origins(
            from: records,
            projectPorts: projectPorts,
            knownOrigins: knownOrigins
        )
    }

    func deleteData(forOrigin rawOrigin: String) async throws {
        guard let origin = PreviewOrigin.normalized(rawOrigin) else {
            throw PreviewStoreError.invalidOrigin
        }
        let cookies = await fetchCookies()
        for cookie in cookies where PreviewCookieOriginSync.cookieMatches(PreviewCookieRecord(cookie: cookie), origin: origin) {
            await deleteCookie(cookie)
        }
        let types = WKWebsiteDataStore.allWebsiteDataTypes()
        let records = await fetchDataRecords(ofTypes: types)
        let matching = records.filter { PreviewCookieOriginSync.recordMatches($0.displayName, origin: origin) }
        if !matching.isEmpty {
            await removeData(ofTypes: types, for: matching)
        }
        let remaining = await fetchCookies()
        if remaining.contains(where: { PreviewCookieOriginSync.cookieMatches(PreviewCookieRecord(cookie: $0), origin: origin) }) {
            throw PreviewStoreError.dataStillPresent
        }
    }

    private func fetchCookies() async -> [HTTPCookie] {
        await withCheckedContinuation { continuation in
            store.httpCookieStore.getAllCookies { cookies in
                continuation.resume(returning: cookies)
            }
        }
    }

    private func deleteCookie(_ cookie: HTTPCookie) async {
        await withCheckedContinuation { continuation in
            store.httpCookieStore.delete(cookie) {
                continuation.resume()
            }
        }
    }

    private func fetchDataRecords(ofTypes types: Set<String>) async -> [WKWebsiteDataRecord] {
        await withCheckedContinuation { continuation in
            store.fetchDataRecords(ofTypes: types) { records in
                continuation.resume(returning: records)
            }
        }
    }

    private func removeData(ofTypes types: Set<String>, for records: [WKWebsiteDataRecord]) async {
        await withCheckedContinuation { continuation in
            store.removeData(ofTypes: types, for: records) {
                continuation.resume()
            }
        }
    }
}

// MARK: - 200-entry console and network buffers (up to 1,000 retained)

struct PreviewConsoleEntry: Equatable, Identifiable, Sendable {
    let id: UUID
    let level: String
    let text: String
    let timestamp: Date

    init(id: UUID = UUID(), level: String, text: String, timestamp: Date = Date()) {
        self.id = id
        self.level = level
        self.text = PreviewHeaderScrubber.stripInvisibleUnicode(text)
        self.timestamp = timestamp
    }

    var isError: Bool { level == "error" }

    var jsonValue: JSONValue {
        .object([
            "level": .string(level),
            "text": .string(text),
            "timestamp": .string(TimestampFormatter.iso(timestamp)),
        ])
    }
}

struct PreviewNetworkEntry: Equatable, Identifiable, Sendable {
    let id: UUID
    let method: String
    let url: String
    let status: Int?
    let ok: Bool
    let durationMs: Double?
    let error: String?
    let headers: [String: String]
    let timestamp: Date

    init(
        id: UUID = UUID(),
        method: String,
        url: String,
        status: Int? = nil,
        ok: Bool = true,
        durationMs: Double? = nil,
        error: String? = nil,
        headers: [String: String] = [:],
        timestamp: Date = Date()
    ) {
        self.id = id
        self.method = method
        self.url = PreviewHeaderScrubber.stripInvisibleUnicode(url, keepNewlines: false)
        self.status = status
        self.ok = ok
        self.durationMs = durationMs
        self.error = error.map { PreviewHeaderScrubber.stripInvisibleUnicode($0, keepNewlines: false) }
        self.headers = PreviewHeaderScrubber.stripHeaders(headers)
        self.timestamp = timestamp
    }

    var isFailure: Bool {
        !ok || (status ?? 0) >= 400 || error != nil
    }

    var jsonValue: JSONValue {
        var obj: [String: JSONValue] = [
            "method": .string(method),
            "url": .string(url),
            "ok": .bool(ok),
            "timestamp": .string(TimestampFormatter.iso(timestamp)),
        ]
        if let status { obj["status"] = .int(status) }
        if let durationMs { obj["duration_ms"] = .double(durationMs) }
        if let error { obj["error"] = .string(error) }
        let safeHeaders = PreviewHeaderScrubber.stripHeaders(headers)
        if !safeHeaders.isEmpty {
            obj["headers"] = .object(safeHeaders.mapValues(JSONValue.string))
        }
        return .object(obj)
    }
}

struct PreviewEntryBuffer<Entry: Equatable & Sendable>: Equatable, Sendable {
    static var defaultCap: Int { 200 }
    static var maxRetained: Int { 1000 }

    private var storage: [Entry] = []
    var showOlder = false

    var totalCount: Int { storage.count }
    var hiddenOlderCount: Int { max(0, storage.count - Self.defaultCap) }

    var visible: [Entry] {
        if showOlder || storage.count <= Self.defaultCap {
            return storage
        }
        return Array(storage.suffix(Self.defaultCap))
    }

    func recent(limit: Int = Self.defaultCap) -> [Entry] {
        guard limit > 0 else { return [] }
        return Array(storage.suffix(limit))
    }

    mutating func append(_ entry: Entry) {
        storage.append(entry)
        if storage.count > Self.maxRetained {
            storage.removeFirst(storage.count - Self.maxRetained)
        }
    }

    mutating func clear() {
        storage.removeAll(keepingCapacity: false)
        showOlder = false
    }
}

// MARK: - Debounced auto-reload scheduler

/// Debounces agent writes (500 ms) and manual saves (10 s), skipping reload when HMR already ran.
@MainActor
final class PreviewReloadScheduler {
    enum ChangeSource: Equatable, Sendable {
        case agent
        case manual
    }

    nonisolated static let defaultAgentDelay: Duration = .milliseconds(500)
    nonisolated static let defaultManualDelay: Duration = .seconds(10)

    var autoReload = true {
        didSet {
            if !autoReload { cancel() }
        }
    }

    private let agentDelay: Duration
    private let manualDelay: Duration
    private let now: @MainActor () -> ContinuousClock.Instant
    private let sleep: @Sendable (Duration) async -> Void
    private var pendingTask: Task<Void, Never>?
    private var pendingDeadline: ContinuousClock.Instant?
    private var pendingChangeAt: ContinuousClock.Instant?
    private var lastHMRAt: ContinuousClock.Instant?
    private var generation: UInt64 = 0

    var onReload: (@MainActor () -> Void)?

    init(
        agentDelay: Duration = PreviewReloadScheduler.defaultAgentDelay,
        manualDelay: Duration = PreviewReloadScheduler.defaultManualDelay,
        now: @escaping @MainActor () -> ContinuousClock.Instant = { .now },
        sleep: @escaping @Sendable (Duration) async -> Void = { duration in
            try? await Task.sleep(for: duration)
        }
    ) {
        self.agentDelay = agentDelay
        self.manualDelay = manualDelay
        self.now = now
        self.sleep = sleep
    }

    func noteHMRUpdate() {
        lastHMRAt = now()
    }

    func noteFileChanged(source: ChangeSource) {
        guard autoReload else { return }
        let current = now()
        let delay = source == .agent ? agentDelay : manualDelay
        let deadline = current + delay
        if let existing = pendingDeadline, source == .manual, existing < deadline {
            // Keep an earlier agent reload deadline when a manual save arrives behind it.
            return
        }
        pendingTask?.cancel()
        generation &+= 1
        let token = generation
        pendingDeadline = deadline
        pendingChangeAt = current
        pendingTask = Task { [weak self] in
            await self?.waitAndReload(delay: delay, token: token)
        }
    }

    func cancel() {
        generation &+= 1
        pendingTask?.cancel()
        pendingTask = nil
        pendingDeadline = nil
        pendingChangeAt = nil
    }

    private func waitAndReload(delay: Duration, token: UInt64) async {
        await sleep(delay)
        guard !Task.isCancelled, token == generation else { return }
        let changeAt = pendingChangeAt
        pendingTask = nil
        pendingDeadline = nil
        pendingChangeAt = nil
        guard autoReload else { return }
        if let changeAt, let lastHMRAt, lastHMRAt >= changeAt {
            return
        }
        onReload?()
    }
}

// MARK: - X-HG-Mac-App request builder and transport

/// Builds local HTTP requests for MacApp-only Preview routes, attaching `X-HG-Mac-App` only when supplied in memory.
enum MacAppRequestBuilder {
    static let headerName = "X-HG-Mac-App"

    static func makeRequest(
        baseURL: String,
        bearerToken: String,
        macAppSecret: String?,
        method: String,
        path: String,
        body: Data? = nil,
        timeout: TimeInterval = 20
    ) throws -> URLRequest {
        guard path.hasPrefix("/api/"), !path.contains("\\"), !path.contains("#"),
              let base = URLComponents(string: baseURL), base.user == nil, base.password == nil,
              base.query == nil, base.fragment == nil, base.path.isEmpty || base.path == "/",
              let url = URL(string: baseURL + path),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host,
              ConnectionConfig.isLoopbackHost(host) else {
            throw APIError.invalidURL(path)
        }
        var request = URLRequest(
            url: url,
            cachePolicy: .reloadIgnoringLocalAndRemoteCacheData,
            timeoutInterval: timeout
        )
        request.httpMethod = method
        request.setValue("1", forHTTPHeaderField: "X-Hypergravity-Sure")
        request.setValue("application/json", forHTTPHeaderField: "Accept")
        if !bearerToken.isEmpty {
            request.setValue("Bearer \(bearerToken)", forHTTPHeaderField: "Authorization")
        }
        if let secret = macAppSecret?.trimmingCharacters(in: .whitespacesAndNewlines), !secret.isEmpty {
            request.setValue(secret, forHTTPHeaderField: headerName)
        }
        if let body {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
            request.httpBody = body
        }
        return request
    }
}

protocol PreviewMacAppTransport: AnyObject, Sendable {
    func submitBrowserResult(sessionID: String, _ request: BrowserResultRequest) async throws -> PreviewAckResponse
    func updateSignIn(_ request: PreviewSignInRequest) async throws -> PreviewSignInResponse
    func captureProof(sessionID: String, _ request: ProofCaptureRequest) async throws -> ProofSummary
}

final class LivePreviewMacAppClient: PreviewMacAppTransport, @unchecked Sendable {
    private let apiClient: APIClient
    private let macAppSecret: String?
    private let session: URLSession
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()

    init(apiClient: APIClient, macAppSecret: String?) {
        self.apiClient = apiClient
        self.macAppSecret = macAppSecret
        let config = URLSessionConfiguration.ephemeral
        config.timeoutIntervalForRequest = 30
        config.timeoutIntervalForResource = 60
        config.connectionProxyDictionary = [:]
        self.session = URLSession(configuration: config, delegate: StrictRedirectDelegate(), delegateQueue: nil)
    }

    deinit {
        session.invalidateAndCancel()
    }

    func submitBrowserResult(sessionID: String, _ request: BrowserResultRequest) async throws -> PreviewAckResponse {
        let path = try PreviewPath.browserResult(sessionID: sessionID)
        return try await sendMacApp(method: "POST", path: path, body: request, timeout: 20)
    }

    func updateSignIn(_ request: PreviewSignInRequest) async throws -> PreviewSignInResponse {
        guard let origin = PreviewOrigin.normalized(request.origin) else {
            throw APIError.invalidURL(request.origin)
        }
        let normalized = PreviewSignInRequest(
            project: request.project,
            sessionID: request.sessionID,
            origin: origin,
            active: request.active
        )
        return try await sendMacApp(method: "POST", path: "/api/preview/sign-in", body: normalized, timeout: 20)
    }

    func captureProof(sessionID: String, _ request: ProofCaptureRequest) async throws -> ProofSummary {
        let path = try PreviewPath.proof(sessionID: sessionID)
        return try await sendMacApp(method: "POST", path: path, body: request, timeout: 60)
    }

    private func sendMacApp<Body: Encodable, Response: Decodable>(
        method: String,
        path: String,
        body: Body,
        timeout: TimeInterval
    ) async throws -> Response {
        let config = await apiClient.currentConfig()
        let bodyData = try encoder.encode(body)
        let request = try MacAppRequestBuilder.makeRequest(
            baseURL: config.normalizedLANURL,
            bearerToken: config.token,
            macAppSecret: macAppSecret,
            method: method,
            path: path,
            body: bodyData,
            timeout: timeout
        )
        let (data, response) = try await session.data(for: request)
        guard let http = response as? HTTPURLResponse else {
            throw APIError.networkError("Invalid response from server.")
        }
        guard (200...299).contains(http.statusCode) else {
            throw APIClient.statusError(http.statusCode, data)
        }
        do {
            return try decoder.decode(Response.self, from: data)
        } catch {
            throw APIError.decodingError(error.localizedDescription)
        }
    }
}

// MARK: - 60 s / 20 MB MP4 viewport recorder

enum PreviewRecordingLimits {
    static let maxDurationSeconds: TimeInterval = 60
    static let maxBytes: Int = 20 * 1024 * 1024
    static let framesPerSecond: Int32 = 8

    static func evenDimension(_ value: CGFloat) -> Int {
        let rounded = max(2, Int(value.rounded()))
        return rounded % 2 == 0 ? rounded : rounded - 1
    }

    static func shouldStop(elapsed: TimeInterval, byteCount: Int) -> String? {
        if byteCount >= maxBytes { return Copy.Preview.recordingTooLarge }
        if elapsed >= maxDurationSeconds { return Copy.Preview.recordingLimit }
        return nil
    }
}

@MainActor
final class PreviewViewportRecorder {
    struct FinishedClip: Sendable {
        let data: Data
        let limitNote: String?
    }

    enum RecorderError: LocalizedError {
        case writerFailed
        case emptyClip

        var errorDescription: String? {
            switch self {
            case .writerFailed, .emptyClip: return Copy.Preview.recordingFailed
            }
        }
    }

    private var writer: AVAssetWriter?
    private var input: AVAssetWriterInput?
    private var adaptor: AVAssetWriterInputPixelBufferAdaptor?
    private var directoryURL: URL?
    private var outputURL: URL?
    private var width: Int = 0
    private var height: Int = 0
    private var startedAt: Date?
    private var frameCount: Int64 = 0
    private(set) var isRecording = false

    func start(size: CGSize) throws {
        cancel()
        let scale = min(1, 1280 / max(size.width, size.height))
        let w = PreviewRecordingLimits.evenDimension(size.width * scale)
        let h = PreviewRecordingLimits.evenDimension(size.height * scale)
        let dir = FileManager.default.temporaryDirectory
            .appendingPathComponent("hg-rec-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(
            at: dir,
            withIntermediateDirectories: true,
            attributes: [.posixPermissions: NSNumber(value: 0o700)]
        )
        let url = dir.appendingPathComponent("preview.mp4")

        let writer = try AVAssetWriter(outputURL: url, fileType: .mp4)
        let settings: [String: Any] = [
            AVVideoCodecKey: AVVideoCodecType.h264,
            AVVideoWidthKey: w,
            AVVideoHeightKey: h,
            AVVideoCompressionPropertiesKey: [
                AVVideoAverageBitRateKey: 1_500_000,
                AVVideoMaxKeyFrameIntervalKey: Int(PreviewRecordingLimits.framesPerSecond * 2),
            ],
        ]
        let input = AVAssetWriterInput(mediaType: .video, outputSettings: settings)
        input.expectsMediaDataInRealTime = true
        let attributes: [String: Any] = [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32ARGB,
            kCVPixelBufferWidthKey as String: w,
            kCVPixelBufferHeightKey as String: h,
            kCVPixelBufferCGImageCompatibilityKey as String: true,
            kCVPixelBufferCGBitmapContextCompatibilityKey as String: true,
        ]
        let adaptor = AVAssetWriterInputPixelBufferAdaptor(
            assetWriterInput: input,
            sourcePixelBufferAttributes: attributes
        )
        guard writer.canAdd(input) else {
            try? FileManager.default.removeItem(at: dir)
            throw RecorderError.writerFailed
        }
        writer.add(input)
        guard writer.startWriting() else {
            try? FileManager.default.removeItem(at: dir)
            throw RecorderError.writerFailed
        }
        chmod(url.path, 0o600)
        writer.startSession(atSourceTime: .zero)

        self.writer = writer
        self.input = input
        self.adaptor = adaptor
        self.directoryURL = dir
        self.outputURL = url
        self.width = w
        self.height = h
        self.startedAt = Date()
        self.frameCount = 0
        self.isRecording = true
    }

    /// Appends one snapshot frame; returns a stop reason if the 60 s or 20 MB limit is reached.
    func append(image: NSImage) -> String? {
        guard isRecording,
              let input,
              let adaptor,
              let pool = adaptor.pixelBufferPool,
              let startedAt else {
            return nil
        }
        let elapsed = Date().timeIntervalSince(startedAt)
        let currentSize = (outputURL.flatMap {
            try? FileManager.default.attributesOfItem(atPath: $0.path)[.size] as? NSNumber
        })?.intValue ?? 0
        if let reason = PreviewRecordingLimits.shouldStop(elapsed: elapsed, byteCount: currentSize) {
            return reason
        }
        guard input.isReadyForMoreMediaData,
              let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
            return nil
        }
        var bufferRef: CVPixelBuffer?
        guard CVPixelBufferPoolCreatePixelBuffer(kCFAllocatorDefault, pool, &bufferRef) == kCVReturnSuccess,
              let buffer = bufferRef else {
            return nil
        }
        CVPixelBufferLockBaseAddress(buffer, [])
        defer { CVPixelBufferUnlockBaseAddress(buffer, []) }
        guard let base = CVPixelBufferGetBaseAddress(buffer) else { return nil }
        let bytesPerRow = CVPixelBufferGetBytesPerRow(buffer)
        let info = CGImageAlphaInfo.noneSkipFirst.rawValue | CGBitmapInfo.byteOrder32Big.rawValue
        guard let ctx = CGContext(
            data: base,
            width: width,
            height: height,
            bitsPerComponent: 8,
            bytesPerRow: bytesPerRow,
            space: CGColorSpaceCreateDeviceRGB(),
            bitmapInfo: info
        ) else {
            return nil
        }
        let scale = min(Double(width) / Double(cgImage.width), Double(height) / Double(cgImage.height))
        let w = Double(cgImage.width) * scale, h = Double(cgImage.height) * scale
        ctx.setFillColor(CGColor(gray: 0, alpha: 1))
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        ctx.draw(cgImage, in: CGRect(x: (Double(width) - w) / 2, y: (Double(height) - h) / 2, width: w, height: h))
        let time = CMTime(seconds: frameCount == 0 ? 0 : elapsed, preferredTimescale: 600)
        if adaptor.append(buffer, withPresentationTime: time) {
            frameCount += 1
        }
        return nil
    }

    func finish(limitNote: String? = nil) async throws -> FinishedClip {
        guard isRecording, let writer, let input, let outputURL else {
            throw RecorderError.emptyClip
        }
        isRecording = false
        let dir = directoryURL
        defer {
            clearState()
            if let dir { try? FileManager.default.removeItem(at: dir) }
        }
        guard frameCount > 0 else {
            writer.cancelWriting()
            throw RecorderError.emptyClip
        }
        input.markAsFinished()
        await withCheckedContinuation { continuation in
            writer.finishWriting {
                continuation.resume()
            }
        }
        guard writer.status == .completed else {
            throw RecorderError.writerFailed
        }
        chmod(outputURL.path, 0o600)
        let data = try Data(contentsOf: outputURL)
        guard data.count >= 12, data[4..<8].elementsEqual("ftyp".utf8) else {
            throw RecorderError.writerFailed
        }
        if data.count > PreviewRecordingLimits.maxBytes {
            throw RecorderError.writerFailed
        }
        return FinishedClip(data: data, limitNote: limitNote)
    }

    func cancel() {
        isRecording = false
        writer?.cancelWriting()
        let dir = directoryURL
        clearState()
        if let dir { try? FileManager.default.removeItem(at: dir) }
    }

    private func clearState() {
        writer = nil
        input = nil
        adaptor = nil
        directoryURL = nil
        outputURL = nil
        startedAt = nil
        frameCount = 0
        width = 0
        height = 0
    }
}

// MARK: - Web view bridge seam

@MainActor
protocol PreviewWebViewBridge: AnyObject {
    var boundsSize: CGSize { get }
    func load(url: URL)
    func reload()
    func goBack()
    func goForward()
    func applyZoom(_ zoom: PreviewZoom)
    func setPointing(_ isOn: Bool)
    func setOptionHeld(_ isOn: Bool)
    func find(_ query: String, backwards: Bool, completion: @escaping @MainActor (Bool) -> Void)
    func clearFind()
    func evaluateJavaScript(_ script: String) async throws -> Any?
    func takeSnapshot(rect: CGRect?, maxWidth: CGFloat?) async -> NSImage?
    func applyContentRules(json: String, identifier: String)
}

// MARK: - Controller

@MainActor
@Observable
final class PreviewController {
    enum Mode: String, CaseIterable, Identifiable, Sendable {
        case app
        case simulator

        var id: String { rawValue }
        var label: String { self == .app ? Copy.Preview.app : Copy.Preview.simulator }
    }

    static let macSizes: [PreviewSize] = [.window, .tablet, .phone]
    static let maxPinCropEdge = 256

    let sessionID: String
    let projectPath: String

    var mode: Mode = .app {
        didSet { if mode != oldValue { simulatorImage = nil } }
    }
    var simulatorImage: NSImage?
    var simulatorDeviceID: String?
    private var singleVisit: String?
    private var pageIdentity = UUID()

    func pinSimulator(_ point: CGPoint) {
        guard (externalPinCountProvider?() ?? draftPins.count) < PreviewPin.maxPerMessage else {
            pinProblem = Copy.Preview.pinLimit
            return
        }
        guard (0...1).contains(point.x), (0...1).contains(point.y), let image = simulatorImage else { return }
        pinProblem = nil
        let x = (image.size.width * point.x).rounded()
        let y = (image.size.height * point.y).rounded()
        let rect = CGRect(x: x - 60, y: y - 60, width: 120, height: 120)
            .intersection(CGRect(origin: .zero, size: image.size))
        var crop: String?
        if !proofHadSignIn, let pixels = image.cgImage(forProposedRect: nil, context: nil, hints: nil) {
            let area = rect.applying(.init(scaleX: CGFloat(pixels.width) / image.size.width,
                                           y: CGFloat(pixels.height) / image.size.height))
            if let part = pixels.cropping(to: area), let jpeg = Self.jpegData(from: NSImage(cgImage: part, size: .zero), quality: 0.7) {
                crop = "data:image/jpeg;base64," + jpeg.base64EncodedString()
            }
        }
        let pin = PreviewPin(id: "pin_" + UUID().uuidString.lowercased(), kind: .simulator,
                             label: "\(Copy.Preview.simulator) (\(Int(x)), \(Int(y)))",
                             rect: [rect.minX, rect.minY, rect.width, rect.height], imageDataURL: crop)
        if let onAddPin { onAddPin(pin) } else { draftPins.append(pin) }
    }

    private func snapshot() async -> NSImage? {
        if mode == .simulator { return simulatorImage }
        guard currentURL != nil, !isLoading else { return nil }
        return await bridge?.takeSnapshot(rect: nil, maxWidth: 1280)
    }

    var size: PreviewSize = .window
    var zoom: PreviewZoom = .p100 {
        didSet { bridge?.applyZoom(zoom) }
    }
    var addressText = ""
    var currentURL: String?
    var canGoBack = false
    var canGoForward = false

    var isFindOpen = false
    var findQuery = ""
    var findHasNoMatches = false

    var autoReload = true {
        didSet { reloadScheduler.autoReload = autoReload }
    }
    var isPointing = false {
        didSet { bridge?.setPointing(isPointing) }
    }
    var isOptionHeld = false {
        didSet { bridge?.setOptionHeld(isOptionHeld) }
    }
    var showsInspector = false
    var inspectorTab: InspectorTab = .console

    enum InspectorTab: String, CaseIterable, Identifiable, Sendable {
        case console
        case network
        var id: String { rawValue }
        var label: String { self == .console ? Copy.Preview.consoleTitle : Copy.Preview.networkTitle }
    }

    private(set) var isLoading = false
    private(set) var isLookingForApp = false
    private(set) var isPreviewUnsupported = false
    private(set) var isProofUnsupported = false
    private(set) var previewInfo: PreviewInfo?
    private(set) var proof: ProofSummary?
    private(set) var showsProof = false
    private(set) var isCapturingProof = false
    private(set) var proofProblem: String?

    private(set) var isRecording = false
    private(set) var recordingStartedAt: Date?
    private(set) var recordingNotice: String?

    private(set) var problem: String?
    private(set) var reloadNote: String?
    private(set) var pinProblem: String?
    private(set) var signInProblem: String?
    private(set) var isSignInSheetOpen = false
    private(set) var isMutatingSignIn = false
    private(set) var lastFrameImage: NSImage?

    private(set) var confirmedSignInOrigins: Set<String> = []
    private(set) var localCookieOrigins: Set<String> = []
    private(set) var signInAllowedOrigins: Set<String> = []
    private(set) var manualLoopbackPorts: Set<Int> = []
    private(set) var pageSawSignIn = false
    private(set) var draftPins: [PreviewPin] = []

    var consoleBuffer = PreviewEntryBuffer<PreviewConsoleEntry>()
    var networkBuffer = PreviewEntryBuffer<PreviewNetworkEntry>()

    private(set) var helperPort: Int? = PreviewNavigationPolicy.defaultHelperPort
    private(set) var lmStudioPort: Int? = PreviewNavigationPolicy.defaultLMStudioPort
    private(set) var permissionBridgePorts: Set<Int> = []
    private(set) var currentTree: String = ""

    @ObservationIgnored let dataStore: any PreviewDataStoreManaging
    @ObservationIgnored let reloadScheduler: PreviewReloadScheduler
    @ObservationIgnored private let previewHelper: any PreviewHelper
    @ObservationIgnored private let macAppClient: any PreviewMacAppTransport
    @ObservationIgnored private let recorder = PreviewViewportRecorder()
    @ObservationIgnored private weak var bridge: (any PreviewWebViewBridge)?
    @ObservationIgnored private weak var socket: SessionSocket?
    @ObservationIgnored private var recordingTask: Task<Void, Never>?
    @ObservationIgnored private var isAttached = false
    @ObservationIgnored private var externalPinCountProvider: (() -> Int)?
    @ObservationIgnored private var onAddPin: ((PreviewPin) -> Void)?
    @ObservationIgnored private var accentHex: String = PreviewPointerScript.accentHex(from: ColorStore.shared.palette.accent)
    @ObservationIgnored private var lastAppliedRuleJSON: String?

    init(
        sessionID: String,
        projectPath: String,
        previewHelper: any PreviewHelper,
        macAppClient: any PreviewMacAppTransport,
        dataStore: (any PreviewDataStoreManaging)? = nil,
        reloadScheduler: PreviewReloadScheduler? = nil,
        helperPort: Int? = PreviewNavigationPolicy.defaultHelperPort,
        lmStudioPort: Int? = PreviewNavigationPolicy.defaultLMStudioPort,
        permissionBridgePorts: Set<Int> = []
    ) {
        self.sessionID = sessionID
        self.projectPath = projectPath
        self.previewHelper = previewHelper
        self.macAppClient = macAppClient
        self.dataStore = dataStore ?? WebKitPreviewDataStore(projectPath: projectPath)
        self.reloadScheduler = reloadScheduler ?? PreviewReloadScheduler()
        self.helperPort = helperPort
        self.lmStudioPort = lmStudioPort
        self.permissionBridgePorts = permissionBridgePorts
        self.reloadScheduler.onReload = { [weak self] in
            self?.reload(fromAutoReload: true)
        }
    }

    // MARK: - Derived state

    var activeProjectPorts: Set<Int> {
        var ports = Set(previewInfo?.projectPorts ?? [])
        if let port = previewInfo?.port { ports.insert(port) }
        if isPreviewUnsupported {
            ports.formUnion(manualLoopbackPorts)
        }
        return ports.subtracting(navigationPolicy.blockedPorts)
    }

    var navigationPolicy: PreviewNavigationPolicy {
        var ports = Set(previewInfo?.projectPorts ?? [])
        if let port = previewInfo?.port { ports.insert(port) }
        if isPreviewUnsupported {
            ports.formUnion(manualLoopbackPorts)
        }
        return PreviewNavigationPolicy(
            projectPorts: ports,
            allowedOrigins: Set(previewInfo?.allowedOrigins ?? []).union([singleVisit].compactMap { $0 }),
            signInAllowedOrigins: signInAllowedOrigins,
            helperPort: helperPort,
            lmStudioPort: lmStudioPort,
            permissionBridgePorts: permissionBridgePorts,
            isHelperUnsupported: isPreviewUnsupported
        )
    }

    var activeSignInOrigins: [String] {
        confirmedSignInOrigins.union(localCookieOrigins).sorted()
    }

    var hasActiveSignIn: Bool {
        !confirmedSignInOrigins.isEmpty || !localCookieOrigins.isEmpty
    }

    var proofHadSignIn: Bool {
        hasActiveSignIn || pageSawSignIn
    }

    var isPointerHighlightActive: Bool {
        isPointing || isOptionHeld
    }

    var consoleErrorCount: Int {
        consoleBuffer.recent(limit: PreviewEntryBuffer<PreviewConsoleEntry>.defaultCap).filter(\.isError).count
    }

    var failedRequestCount: Int {
        networkBuffer.recent(limit: PreviewEntryBuffer<PreviewNetworkEntry>.defaultCap).filter(\.isFailure).count
    }

    var runningPort: Int? {
        if let port = previewInfo?.port, !navigationPolicy.blockedPorts.contains(port) {
            return port
        }
        if let currentURL,
           let parts = URLComponents(string: currentURL),
           let host = parts.host,
           ConnectionConfig.isLoopbackHost(host),
           let port = parts.port,
           activeProjectPorts.contains(port) {
            return port
        }
        return nil
    }

    // MARK: - Wiring

    func bindBridge(_ bridge: any PreviewWebViewBridge) {
        self.bridge = bridge
        bridge.applyZoom(zoom)
        bridge.setPointing(isPointing)
        bridge.setOptionHeld(isOptionHeld)
        refreshContentRules(force: true)
        if let currentURL,
           let url = URL(string: currentURL),
           navigationPolicy.allows(url: url, isMainFrame: true) {
            bridge.load(url: url)
        }
    }

    func unbindBridge(_ bridge: any PreviewWebViewBridge) {
        if self.bridge === bridge {
            self.bridge = nil
        }
    }

    func configurePins(onAddPin: ((PreviewPin) -> Void)?, countProvider: (() -> Int)?) {
        self.onAddPin = onAddPin
        self.externalPinCountProvider = countProvider
    }

    func updateBlockedPorts(
        helperPort: Int? = nil,
        lmStudioPort: Int? = nil,
        permissionBridgePorts: Set<Int>? = nil
    ) {
        if let helperPort { self.helperPort = helperPort }
        if let lmStudioPort { self.lmStudioPort = lmStudioPort }
        if let permissionBridgePorts { self.permissionBridgePorts = permissionBridgePorts }
        refreshContentRules()
    }

    func updateCurrentTree(_ tree: String?) {
        currentTree = tree ?? ""
    }

    func updateAccentHex(_ hex: String) {
        accentHex = hex
    }

    func scriptSource() -> String {
        PreviewPointerScript.source(accentHex: accentHex)
    }

    // MARK: - Lifecycle and startup cookie sync

    /// Syncs cookie origins (origins only, never values) for a project on app startup.
    @discardableResult
    static func syncOnStartup(
        projectPath: String,
        sessionID: String,
        projectPorts: Set<Int> = [],
        dataStore: any PreviewDataStoreManaging,
        macAppClient: any PreviewMacAppTransport
    ) async -> Set<String> {
        let origins = await dataStore.cookieOrigins(projectPorts: projectPorts, knownOrigins: [])
        for origin in origins.sorted() {
            let req = PreviewSignInRequest(
                project: projectPath,
                sessionID: sessionID,
                origin: origin,
                active: true
            )
            _ = try? await macAppClient.updateSignIn(req)
        }
        return origins
    }

    func attach(socket: SessionSocket) async {
        guard !isAttached || self.socket !== socket else {
            await syncCookieOrigins()
            return
        }
        if let old = self.socket, old !== socket {
            old.onBrowserCommand = nil
            await old.sendPreviewDetached()
        }
        isAttached = true
        self.socket = socket
        socket.onBrowserCommand = { [weak self] command in
            Task { @MainActor in
                guard let self, self.isAttached else { return }
                await self.handleBrowserCommand(command)
            }
        }
        await loadPreviewAndProof()
        await syncCookieOrigins()
        guard isAttached, self.socket === socket, !Task.isCancelled else { return }
        await socket.sendPreviewAttached()
    }

    func detach() async {
        guard isAttached else { return }
        isAttached = false
        reloadScheduler.cancel()
        cancelRecording()
        let activeSocket = socket
        socket = nil
        activeSocket?.onBrowserCommand = nil
        await activeSocket?.sendPreviewDetached()
    }

    func acceptStatus(_ info: PreviewInfo?) {
        previewInfo = info
        if let currentURL, !navigationPolicy.allowsNavigation(to: currentURL) {
            self.currentURL = nil
            lastFrameImage = nil
            addressText = ""
            cancelRecording()
            noteNavigationBlocked()
        }
        refreshContentRules()
    }

    func loadPreviewAndProof() async {
        isLookingForApp = true
        defer { isLookingForApp = false }
        do {
            let infoResult = try await previewHelper.fetchPreviewStatus(sessionID: sessionID)
            if infoResult.isSupported {
                isPreviewUnsupported = false
                acceptStatus(infoResult.value)
                if currentURL == nil, let url = infoResult.value?.url {
                    navigate(to: url)
                }
            } else {
                isPreviewUnsupported = true
                mode = .app
            }
        } catch {
            if !error.isCancellation {
                problem = error.localizedDescription
            }
        }

        await refreshProof()
    }

    func refreshProof() async {
        do {
            let proofResult = try await previewHelper.fetchProofStatus(sessionID: sessionID)
            if proofResult.isSupported {
                isProofUnsupported = false
                proof = proofResult.value
                proofProblem = nil
            } else {
                isProofUnsupported = true
            }
        } catch {
            if !error.isCancellation {
                proofProblem = error.localizedDescription
            }
        }
    }

    // MARK: - Navigation and address bar

    func submitAddress() {
        navigate(to: addressText)
    }

    func navigate(to raw: String) {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let candidate = trimmed.contains("://") ? trimmed : "http://\(trimmed)"
        guard let url = URL(string: candidate) else {
            problem = Copy.Preview.portRefused
            return
        }

        if isPreviewUnsupported,
           let parts = URLComponents(url: url, resolvingAgainstBaseURL: true),
           parts.scheme?.lowercased() == "http",
           let host = parts.host,
           ConnectionConfig.isLoopbackHost(host) {
            let port = parts.port ?? 80
            if navigationPolicy.blockedPorts.contains(port) {
                problem = Copy.Preview.portRefused
                return
            }
            manualLoopbackPorts.insert(port)
            refreshContentRules()
        }

        guard navigationPolicy.allows(url: url, isMainFrame: true) else {
            problem = Copy.Preview.portRefused
            return
        }
        problem = nil
        reloadNote = nil
        addressText = url.absoluteString
        currentURL = url.absoluteString
        if hasActiveSignIn { pageSawSignIn = true }
        bridge?.load(url: url)
    }

    func reload(fromAutoReload: Bool = false) {
        guard let bridge else { return }
        reloadNote = nil
        if fromAutoReload {
            bridge.reload()
            return
        }
        problem = nil
        if hasActiveSignIn { pageSawSignIn = true }
        if currentURL != nil {
            bridge.reload()
        } else if !addressText.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            submitAddress()
        }
    }

    func goBack() { bridge?.goBack() }
    func goForward() { bridge?.goForward() }

    func noteNavigationStarted() {
        pageIdentity = UUID()
        isLoading = true
        reloadNote = nil
    }

    func noteNavigationState(url: URL?, canGoBack: Bool, canGoForward: Bool, isLoading: Bool) {
        self.canGoBack = canGoBack
        self.canGoForward = canGoForward
        self.isLoading = isLoading
        if let url, url.absoluteString != "about:blank" {
            currentURL = url.absoluteString
            addressText = url.absoluteString
        }
    }

    func noteNavigationFinished(url: URL?, canGoBack: Bool, canGoForward: Bool) {
        noteNavigationState(url: url, canGoBack: canGoBack, canGoForward: canGoForward, isLoading: false)
        problem = nil
        if hasActiveSignIn {
            pageSawSignIn = true
        }
        Task {
            await syncCookieOrigins()
            if !hasActiveSignIn {
                pageSawSignIn = false
            }
        }
        Task { await captureLastFrame() }
    }

    func dismissProblem() {
        problem = nil
    }

    func noteNavigationBlocked() {
        isLoading = false
        problem = Copy.Preview.portRefused
    }

    func noteNavigationFailed(_ error: Error, wasAutoReload: Bool = false) {
        isLoading = false
        let nsError = error as NSError
        if nsError.domain == NSURLErrorDomain && nsError.code == NSURLErrorCancelled {
            return
        }
        if wasAutoReload {
            reloadNote = Copy.Preview.reloadFailed
        } else if nsError.domain == NSURLErrorDomain &&
            (nsError.code == NSURLErrorCannotConnectToHost || nsError.code == NSURLErrorNetworkConnectionLost) {
            problem = Copy.Preview.connectionRefused
        } else {
            problem = error.localizedDescription
        }
    }

    func noteFileChanged(source: PreviewReloadScheduler.ChangeSource) {
        reloadScheduler.noteFileChanged(source: source)
    }

    func noteHMRUpdate() {
        reloadScheduler.noteHMRUpdate()
    }

    private func refreshContentRules(force: Bool = false) {
        let json = navigationPolicy.contentRuleListJSON()
        if !force && json == lastAppliedRuleJSON { return }
        lastAppliedRuleJSON = json
        bridge?.applyContentRules(json: json, identifier: "hg-preview-\(dataStore.identifier.uuidString)")
    }

    // MARK: - Find on page

    func openFind() {
        isFindOpen = true
        findHasNoMatches = false
    }

    func closeFind() {
        isFindOpen = false
        findQuery = ""
        findHasNoMatches = false
        bridge?.clearFind()
    }

    func find(backwards: Bool = false) {
        let query = findQuery
        guard !query.isEmpty else {
            findHasNoMatches = false
            bridge?.clearFind()
            return
        }
        bridge?.find(query, backwards: backwards) { [weak self] found in
            self?.findHasNoMatches = !found
        }
    }

    // MARK: - Pointing, console, network, and script messages

    func handleScriptMessage(_ raw: Any, isMainFrame: Bool, sourceURL: URL?) async {
        guard isMainFrame, let sourceURL, navigationPolicy.allows(url: sourceURL),
              let message = PreviewPointerScript.parseMessage(raw) else { return }
        switch message {
        case let .pin(payload):
            guard isMainFrame else { return }
            await appendPin(from: payload)
        case let .console(payload):
            guard !proofHadSignIn else { return }
            consoleBuffer.append(PreviewConsoleEntry(level: payload.level, text: payload.text, timestamp: payload.timestamp))
        case let .network(payload):
            guard !proofHadSignIn else { return }
            networkBuffer.append(PreviewNetworkEntry(
                method: payload.method,
                url: payload.url,
                status: payload.status,
                ok: payload.ok,
                durationMs: payload.durationMs,
                error: payload.error,
                headers: payload.headers,
                timestamp: payload.timestamp
            ))
        case .hmr:
            guard isMainFrame else { return }
            noteHMRUpdate()
        }
    }

    func appendPin(from payload: PreviewScriptMessage.PinPayload) async {
        let currentCount = externalPinCountProvider?() ?? draftPins.count
        guard currentCount < PreviewPin.maxPerMessage else {
            pinProblem = Copy.Preview.pinLimit
            return
        }
        pinProblem = nil

        let source = currentURL
        if isAttached { await syncCookieOrigins() }
        var cropDataURL: String?
        if payload.sourceFile == nil && !payload.isSensitive && !proofHadSignIn,
           let bridge,
           let rect = PreviewPointerScript.cropRect(
               for: payload.rect,
               in: CGRect(origin: .zero, size: bridge.boundsSize)
           ),
           let image = await bridge.takeSnapshot(rect: rect, maxWidth: CGFloat(Self.maxPinCropEdge)),
           let jpeg = Self.jpegData(from: image, quality: 0.72) {
            cropDataURL = ImageEncodingHelper.encodeJPEGDataURL(
                from: jpeg,
                maxPixelSize: Self.maxPinCropEdge,
                quality: 0.72
            )
        }

        guard source == currentURL, !Task.isCancelled else { return }
        guard (externalPinCountProvider?() ?? draftPins.count) < PreviewPin.maxPerMessage else {
            pinProblem = Copy.Preview.pinLimit
            return
        }
        let pin = PreviewPointerScript.makePin(from: payload, imageDataURL: proofHadSignIn ? nil : cropDataURL)
        if let onAddPin {
            onAddPin(pin)
        } else {
            draftPins.append(pin)
        }
    }

    func removeDraftPin(_ pin: PreviewPin) {
        draftPins.removeAll { $0.id == pin.id }
        if draftPins.count < PreviewPin.maxPerMessage {
            pinProblem = nil
        }
    }

    func dismissPinProblem() {
        pinProblem = nil
    }

    func clearConsole() {
        consoleBuffer.clear()
    }

    func clearNetwork() {
        networkBuffer.clear()
    }

    // MARK: - Sign-in isolation (origins only, clear helper flag only after WebKit deletion)

    func openSignInSheet() {
        signInProblem = nil
        isSignInSheetOpen = true
    }

    func closeSignInSheet() {
        isSignInSheetOpen = false
    }

    func syncCookieOrigins() async {
        let known = confirmedSignInOrigins.union(signInAllowedOrigins).union(navigationPolicy.allowedOrigins)
        let origins = await dataStore.cookieOrigins(projectPorts: activeProjectPorts, knownOrigins: known)
        localCookieOrigins = origins
        if !origins.isEmpty {
            pageSawSignIn = true
            consoleBuffer = .init()
            networkBuffer = .init()
        }

        let newlyActive = origins.subtracting(confirmedSignInOrigins).sorted()
        for origin in newlyActive {
            do {
                let response = try await macAppClient.updateSignIn(PreviewSignInRequest(
                    project: projectPath,
                    sessionID: sessionID,
                    origin: origin,
                    active: true
                ))
                confirmedSignInOrigins.insert(origin)
                confirmedSignInOrigins.formUnion(response.origins.compactMap(PreviewOrigin.normalized))
            } catch {
                // Keep `localCookieOrigins` intact so proofs stay marked signed in even on error.
                if let apiError = error as? APIError, apiError.statusCode == 403 {
                    signInProblem = Copy.Preview.signInMacAppMissing
                }
            }
        }
    }

    @discardableResult
    func beginSignIn(rawOrigin: String) async -> Bool {
        let trimmed = rawOrigin.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let origin = PreviewOrigin.normalized(trimmed) else {
            signInProblem = Copy.Preview.signInInvalidOrigin
            return false
        }
        if let parts = URLComponents(string: origin),
           parts.scheme?.lowercased() == "http",
           let host = parts.host,
           ConnectionConfig.isLoopbackHost(host) {
            let port = parts.port ?? 80
            guard !navigationPolicy.blockedPorts.contains(port),
                  activeProjectPorts.contains(port) || isPreviewUnsupported else {
                signInProblem = Copy.Preview.signInInvalidOrigin
                return false
            }
            if isPreviewUnsupported {
                manualLoopbackPorts.insert(port)
            }
        }

        isMutatingSignIn = true
        defer { isMutatingSignIn = false }
        signInProblem = nil
        do {
            let response = try await macAppClient.updateSignIn(PreviewSignInRequest(
                project: projectPath,
                sessionID: sessionID,
                origin: origin,
                active: true
            ))
            confirmedSignInOrigins.insert(origin)
            confirmedSignInOrigins.formUnion(response.origins.compactMap(PreviewOrigin.normalized))
            signInAllowedOrigins.insert(origin)
            pageSawSignIn = true
            refreshContentRules()
            isSignInSheetOpen = false
            navigate(to: origin)
            return true
        } catch {
            if let apiError = error as? APIError, apiError.statusCode == 403 {
                signInProblem = Copy.Preview.signInMacAppMissing
            } else {
                signInProblem = error.localizedDescription
            }
            return false
        }
    }

    @discardableResult
    func clearSignIn(origin rawOrigin: String) async -> Bool {
        guard let origin = PreviewOrigin.normalized(rawOrigin) else {
            signInProblem = Copy.Preview.signInInvalidOrigin
            return false
        }
        isMutatingSignIn = true
        defer { isMutatingSignIn = false }
        signInProblem = nil

        // Delete WebKit cookies and storage FIRST; never clear the helper flag if deletion fails.
        do {
            try await dataStore.deleteData(forOrigin: origin)
        } catch {
            signInProblem = error.localizedDescription
            return false
        }

        do {
            let response = try await macAppClient.updateSignIn(PreviewSignInRequest(
                project: projectPath,
                sessionID: sessionID,
                origin: origin,
                active: false
            ))
            let remaining = Set(response.origins.compactMap(PreviewOrigin.normalized))
            confirmedSignInOrigins = remaining
            confirmedSignInOrigins.remove(origin)
            localCookieOrigins.remove(origin)
            signInAllowedOrigins.remove(origin)
            refreshContentRules()
            return true
        } catch {
            // Keep local origin guard active when the helper flag could not be cleared.
            if let apiError = error as? APIError, apiError.statusCode == 403 {
                signInProblem = Copy.Preview.signInMacAppMissing
            } else {
                signInProblem = error.localizedDescription
            }
            return false
        }
    }

    // MARK: - Proof view and capture

    func openProof() async {
        showsProof = true
        await refreshProof()
    }

    func closeProof() {
        showsProof = false
    }

    func captureProof(kind: ProofCaptureRequest.Kind) async {
        guard kind == .before || kind == .after else { return }
        guard !isRecording, !isCapturingProof else { return }
        let source = mode
        let tree = currentTree
        isCapturingProof = true
        defer { isCapturingProof = false }
        proofProblem = nil
        guard let image = await snapshot(), mode == source, currentTree == tree,
              let jpeg = Self.jpegData(from: image, quality: 0.80),
              let dataURL = ImageEncodingHelper.encodeJPEGDataURL(from: jpeg, maxPixelSize: 1280, quality: 0.80) else {
            proofProblem = Copy.Preview.captureFailed
            return
        }
        await uploadProof(kind: kind, dataURL: dataURL, source: source, tree: tree)
    }

    private func uploadProof(kind: ProofCaptureRequest.Kind, dataURL: String, source: Mode, tree: String) async {
        await syncCookieOrigins()
        let hadSignIn = proofHadSignIn
        do {
            let updated = try await macAppClient.captureProof(
                sessionID: sessionID,
                ProofCaptureRequest(
                    kind: kind,
                    tree: tree,
                    dataURL: dataURL,
                    source: source == .simulator ? "simulator" : "preview",
                    hadSignIn: hadSignIn
                )
            )
            proof = updated
            isProofUnsupported = false
            proofProblem = nil
        } catch let error as APIError where error.isPreviewRouteUnsupported {
            isProofUnsupported = true
            proofProblem = Copy.Preview.updateMac
        } catch {
            if let apiError = error as? APIError, apiError.statusCode == 403 {
                proofProblem = Copy.Preview.signInMacAppMissing
            } else {
                proofProblem = error.localizedDescription
            }
        }
    }

    private func captureLastFrame() async {
        guard let bridge, currentURL != nil else { return }
        if let image = await bridge.takeSnapshot(rect: nil, maxWidth: 960) {
            lastFrameImage = image
        }
    }

    // MARK: - 60 s MP4 recording

    func toggleRecording() async {
        if isRecording {
            await stopRecording()
        } else {
            startRecording()
        }
    }

    private var recordingTree = ""

    func startRecording() {
        guard !isRecording, !isCapturingProof else { return }
        guard mode == .simulator || (currentURL != nil && !isLoading) else {
            problem = Copy.Preview.openPreviewForProof
            return
        }
        let targetSize = mode == .simulator ? simulatorImage?.size ?? .zero : bridge?.boundsSize ?? .zero
        recordingTree = currentTree
        guard targetSize.width > 2, targetSize.height > 2 else {
            problem = Copy.Preview.recordingFailed
            return
        }
        do {
            try recorder.start(size: targetSize)
        } catch {
            problem = error.localizedDescription
            return
        }
        problem = nil
        recordingNotice = nil
        isRecording = true
        recordingStartedAt = Date()
        let interval = Duration.milliseconds(Int(1000 / PreviewRecordingLimits.framesPerSecond))
        recordingTask = Task { [weak self] in
            while !Task.isCancelled {
                guard let self, self.isRecording else { return }
                if Date().timeIntervalSince(self.recordingStartedAt ?? .distantPast) >= 60 {
                    await self.stopRecording(limitNote: Copy.Preview.recordingLimit)
                    return
                }
                if let image = await self.snapshot(), !Task.isCancelled {
                    if let limitNote = self.recorder.append(image: image) {
                        await self.stopRecording(limitNote: limitNote)
                        return
                    }
                }
                try? await Task.sleep(for: interval)
            }
        }
    }

    func stopRecording(limitNote: String? = nil) async {
        guard isRecording else { return }
        // The timer can finish its own clip. Cancelling it would also cancel the upload.
        if limitNote == nil { recordingTask?.cancel() }
        recordingTask = nil
        isRecording = false
        let source = mode
        let tree = recordingTree
        isCapturingProof = true
        defer { isCapturingProof = false }
        recordingStartedAt = nil
        do {
            let clip = try await recorder.finish(limitNote: limitNote)
            recordingNotice = clip.limitNote
            let dataURL = "data:video/mp4;base64,\(clip.data.base64EncodedString())"
            await uploadProof(kind: .recording, dataURL: dataURL, source: source, tree: tree)
        } catch {
            problem = error.localizedDescription
        }
    }

    func cancelRecording() {
        recordingTask?.cancel()
        recordingTask = nil
        isRecording = false
        recordingStartedAt = nil
        recorder.cancel()
    }

    // MARK: - browserCommand RPC handler

    func handleBrowserCommand(_ command: BrowserCommand) async {
        let result = await executeBrowserCommand(command)
        _ = try? await macAppClient.submitBrowserResult(
            sessionID: sessionID,
            BrowserResultRequest(requestID: command.requestID, ok: result.ok, payload: result.payload)
        )
    }

    func executeBrowserCommand(_ command: BrowserCommand) async -> (ok: Bool, payload: JSONValue) {
        let refused: (Bool, JSONValue) = (false, .object(["error": .string(Copy.Preview.portRefused)]))
        if isAttached {
            let known = confirmedSignInOrigins
            await syncCookieOrigins()
            guard known == confirmedSignInOrigins, localCookieOrigins.isSubset(of: confirmedSignInOrigins),
                  isAttached, !Task.isCancelled else { return refused }
        }
        if command.tool == "preview_context" {
            return (true, .object([
                "mode": .string(mode == .app ? "app" : "simulator"),
                "origin": Self.origin(of: currentURL).map(JSONValue.string) ?? .null,
                "udid": simulatorDeviceID.map(JSONValue.string) ?? .null,
                "page": currentURL.map { _ in JSONValue.string(pageIdentity.uuidString) } ?? .null
            ]))
        }
        if command.tool == "simulator_look" || command.tool == "simulator_screenshot" {
            guard mode == .simulator, let device = simulatorDeviceID,
                  command.args["udid"]?.stringValue == device,
                  let frame = simulatorImage?.cgImage(forProposedRect: nil, context: nil, hints: nil) else { return refused }
            let lines = await Task.detached {
                let request = VNRecognizeTextRequest()
                request.recognitionLevel = .fast
                try? VNImageRequestHandler(cgImage: frame).perform([request])
                return request.results?.compactMap { $0.topCandidates(1).first?.string }.joined(separator: "\n") ?? ""
            }.value
            guard isAttached, mode == .simulator, simulatorDeviceID == device else { return refused }
            return (true, .object(["text": .string(String(lines.prefix(8000))),
                                   "width": .int(frame.width), "height": .int(frame.height)]))
        }
        guard mode == .app else { return refused }
        if let page = command.args["page"]?.stringValue, page != pageIdentity.uuidString { return refused }
        if isAttached && ["browser_console", "browser_network"].contains(command.tool) {
            guard let origin = command.origin, origin == Self.origin(of: currentURL) else { return refused }
        }
        switch command.tool {
        case "browser_console":
            if proofHadSignIn { return refused }
            let entries = consoleBuffer.recent(limit: PreviewEntryBuffer<PreviewConsoleEntry>.defaultCap)
            return (true, .object(["entries": .array(entries.map(\.jsonValue))]))

        case "browser_network":
            if proofHadSignIn { return refused }
            let entries = networkBuffer.recent(limit: PreviewEntryBuffer<PreviewNetworkEntry>.defaultCap)
            let stripped = entries.map(\.jsonValue).map(PreviewHeaderScrubber.stripJSONValue)
            return (true, .object(["entries": .array(stripped)]))

        case "browser_look":
            defer {
                if singleVisit != nil { singleVisit = nil; refreshContentRules() }
            }
            guard let bridge else {
                return (false, .object(["error": .string(Copy.Preview.openMacView)]))
            }
            if let rawSize = command.args["size"]?.stringValue,
               let preset = PreviewSize(rawValue: rawSize),
               Self.macSizes.contains(preset) {
                size = preset
            }
            if let rawURL = command.args["url"]?.stringValue, !rawURL.isEmpty {
                if isAttached, let expected = command.origin, expected.hasPrefix("https://"),
                   Self.origin(of: rawURL) == expected, command.args["approvedVisit"] == .bool(true) {
                    singleVisit = expected
                    refreshContentRules()
                }
                guard navigationPolicy.allowsNavigation(to: rawURL) else {
                    return (false, .object(["error": .string(Copy.Preview.portRefused)]))
                }
                guard let expected = command.origin, Self.origin(of: rawURL) == expected else { return refused }
                isLoading = true
                navigate(to: rawURL)
                for _ in 0..<90 {
                    if !isLoading || Task.isCancelled { break }
                    try? await Task.sleep(for: .milliseconds(100))
                }
            }
            guard !isLoading, problem == nil, !Task.isCancelled else { return refused }
            return await evaluateBridgeTool(command, on: bridge)

        case "browser_click", "browser_type":
            guard let bridge else {
                return (false, .object(["error": .string(Copy.Preview.openMacView)]))
            }
            return await evaluateBridgeTool(command, on: bridge)

        case "browser_screenshot":
            guard let origin = command.origin, Self.origin(of: currentURL) == origin, !isLoading,
                  let bridge else {
                return (false, .object(["error": .string(Copy.Preview.openMacView)]))
            }
            let image = await bridge.takeSnapshot(rect: nil, maxWidth: 1280)
            let label = command.args["label"]?.stringValue ?? ""
            var obj: [String: JSONValue] = [
                "url": currentURL.map(JSONValue.string) ?? .null,
                "label": .string(label),
                "captured": .bool(image != nil),
            ]
            if let image {
                obj["width"] = .int(Int(image.size.width.rounded()))
                obj["height"] = .int(Int(image.size.height.rounded()))
            }
            return (image != nil, .object(obj))

        default:
            return (false, .object(["error": .string("Unsupported browser command: \(command.tool)")]))
        }
    }

    static func origin(of url: String?) -> String? {
        guard let url, var parts = URLComponents(string: url),
              parts.user == nil, parts.password == nil else { return nil }
        parts.path = ""
        parts.query = nil
        parts.fragment = nil
        return parts.string.flatMap(PreviewOrigin.normalized)
    }

    private func evaluateBridgeTool(_ command: BrowserCommand, on bridge: any PreviewWebViewBridge) async -> (ok: Bool, payload: JSONValue) {
        guard let origin = command.origin, Self.origin(of: currentURL) == origin, !isLoading,
              !Task.isCancelled, isAttached else {
            return (false, .object(["error": .string(Copy.Preview.portRefused)]))
        }
        let originLiteral = PreviewPointerScript.jsStringLiteral(origin)
        let toolLiteral = PreviewPointerScript.jsStringLiteral(command.tool)
        let argsLiteral = PreviewPointerScript.jsJSONLiteral(.object(command.args))
        let script = "(function(){ return location.origin === \(originLiteral) && window.__hgPreview ? window.__hgPreview.execute(\(toolLiteral), \(argsLiteral)) : { ok: false, payload: { error: 'Preview script not ready.' } }; })()"
        do {
            let raw = try await bridge.evaluateJavaScript(script)
            let json = PreviewPointerScript.convertJSON(raw)
            if case let .object(dict) = json {
                let ok = dict["ok"]?.boolValue ?? true
                let payload = PreviewHeaderScrubber.stripJSONValue(dict["payload"] ?? json)
                return (ok, payload)
            }
            return (true, PreviewHeaderScrubber.stripJSONValue(json))
        } catch {
            return (false, .object(["error": .string(error.localizedDescription)]))
        }
    }

    // MARK: - Image helper

    static func jpegData(from image: NSImage, quality: CGFloat) -> Data? {
        guard let cgImage = image.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
            return nil
        }
        let mutable = NSMutableData()
        guard let dest = CGImageDestinationCreateWithData(
            mutable,
            UTType.jpeg.identifier as CFString,
            1,
            nil
        ) else {
            return nil
        }
        let props: [CFString: Any] = [kCGImageDestinationLossyCompressionQuality: quality]
        CGImageDestinationAddImage(dest, cgImage, props as CFDictionary)
        guard CGImageDestinationFinalize(dest) else { return nil }
        return mutable as Data
    }
}

extension ProofMediaLoader {
    static func mac(client: APIClient, sessionID: String) -> Self {
        Self { path in
            let prefix = try PreviewPath.proof(sessionID: sessionID) + "/"
            guard path.hasPrefix(prefix), ProofMedia.isValidArtifactPath(path) else {
                throw ProofMedia.MediaError.invalidFormat
            }
            let url = try await client.downloadFile(path: path, maxBytes: Int64(ProofMedia.maxMediaBytes))
            defer { PreviewTempFile.remove(url) }
            return try Data(contentsOf: url)
        }
    }
}
