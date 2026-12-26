import Foundation

/// Result of loading `GET /api/tools`, distinguishing an older helper (404) from an empty setup.
struct ToolsSnapshotResult: Equatable, Sendable {
    var snapshot: ToolsSnapshot?
    var isSupported: Bool
}

/// Fields sent to `PATCH /api/tools/web`. Only non-nil properties are encoded.
struct ToolsWebUpdate: Encodable, Equatable, Sendable {
    var enabled: Bool?
    var provider: ToolsWeb.Provider?
    var customURL: String?
    /// Sends `"custom_url": null` to clear the saved address explicitly.
    var clearCustomURL: Bool
    var allowedDomains: [String]?
    var blockedDomains: [String]?

    enum CodingKeys: String, CodingKey {
        case enabled, provider
        case customURL = "custom_url"
        case allowedDomains = "allowed_domains"
        case blockedDomains = "blocked_domains"
    }

    init(
        enabled: Bool? = nil,
        provider: ToolsWeb.Provider? = nil,
        customURL: String? = nil,
        clearCustomURL: Bool = false,
        allowedDomains: [String]? = nil,
        blockedDomains: [String]? = nil
    ) {
        self.enabled = enabled
        self.provider = provider
        self.customURL = customURL
        self.clearCustomURL = clearCustomURL
        self.allowedDomains = allowedDomains
        self.blockedDomains = blockedDomains
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(enabled, forKey: .enabled)
        if let provider, provider != .unknown {
            try c.encode(provider, forKey: .provider)
        }
        if clearCustomURL {
            try c.encodeNil(forKey: .customURL)
        } else {
            try c.encodeIfPresent(customURL, forKey: .customURL)
        }
        try c.encodeIfPresent(allowedDomains, forKey: .allowedDomains)
        try c.encodeIfPresent(blockedDomains, forKey: .blockedDomains)
    }
}

/// Body sent to `POST /api/tools/web/secret` to store or clear the custom web search key.
struct WebSecretRequest: Encodable, Equatable, Sendable {
    var key: String?
    var clear: Bool?

    static func save(_ key: String) -> WebSecretRequest {
        WebSecretRequest(key: key, clear: nil)
    }

    static let clear = WebSecretRequest(key: nil, clear: true)
}

extension WebSecretRequest: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String {
        var parts: [String] = []
        if let clear { parts.append("clear: \(clear)") }
        if key != nil { parts.append("key: redacted") }
        return parts.isEmpty ? "WebSecretRequest(empty)" : "WebSecretRequest(\(parts.joined(separator: ", ")))"
    }

    var debugDescription: String { description }

    var customMirror: Mirror {
        var children: [Mirror.Child] = []
        if let clear { children.append((label: "clear", value: clear)) }
        if key != nil { children.append((label: "key", value: "redacted")) }
        return Mirror(self, children: children)
    }
}

/// Answer from `POST /api/tools/web/secret`.
struct WebSecretResponse: Decodable, Equatable, Sendable {
    var hasSecret: Bool

    enum CodingKeys: String, CodingKey {
        case hasSecret = "has_secret"
    }

    init(hasSecret: Bool = false) {
        self.hasSecret = hasSecret
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hasSecret = c.kindly(.hasSecret) ?? false
    }
}

/// Body sent to `POST /api/tools/servers`. Only non-nil optional properties are encoded.
struct ToolServerCreate: Encodable, Equatable, Sendable {
    var name: String
    var transport: ToolServer.Transport
    var command: String?
    var args: [String]?
    var envKeys: [String]?
    var url: String?
    var headerName: String?
    var authKind: ToolServer.AuthKind?
    var scope: ToolScope?
    var projects: [String]?
    var timeoutSeconds: Int?

    enum CodingKeys: String, CodingKey {
        case name, transport, command, args, url, scope, projects
        case envKeys = "env_keys"
        case headerName = "header_name"
        case authKind = "auth_kind"
        case timeoutSeconds = "timeout_seconds"
    }

    init(
        name: String,
        transport: ToolServer.Transport,
        command: String? = nil,
        args: [String]? = nil,
        envKeys: [String]? = nil,
        url: String? = nil,
        headerName: String? = nil,
        authKind: ToolServer.AuthKind? = nil,
        scope: ToolScope? = nil,
        projects: [String]? = nil,
        timeoutSeconds: Int? = nil
    ) {
        self.name = name
        self.transport = transport
        self.command = command
        self.args = args
        self.envKeys = envKeys
        self.url = url
        self.headerName = headerName
        self.authKind = authKind
        self.scope = scope
        self.projects = projects
        self.timeoutSeconds = timeoutSeconds
    }

    func encode(to encoder: Encoder) throws {
        guard transport != .unknown else {
            throw EncodingError.invalidValue(
                transport,
                EncodingError.Context(
                    codingPath: encoder.codingPath + [CodingKeys.transport],
                    debugDescription: "Cannot create a server with an unknown transport."
                )
            )
        }
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encode(name, forKey: .name)
        try c.encode(transport, forKey: .transport)
        try c.encodeIfPresent(command, forKey: .command)
        try c.encodeIfPresent(args, forKey: .args)
        try c.encodeIfPresent(envKeys, forKey: .envKeys)
        try c.encodeIfPresent(url, forKey: .url)
        try c.encodeIfPresent(headerName, forKey: .headerName)
        if let authKind, authKind != .unknown {
            try c.encode(authKind, forKey: .authKind)
        }
        if let scope, scope != .unknown {
            try c.encode(scope, forKey: .scope)
        }
        try c.encodeIfPresent(projects, forKey: .projects)
        try c.encodeIfPresent(timeoutSeconds, forKey: .timeoutSeconds)
    }
}

/// Per-tool trust update inside `PATCH /api/tools/servers/{id}`.
struct ToolPolicyUpdate: Encodable, Equatable, Sendable {
    var mode: ToolTrust

    init(mode: ToolTrust) {
        self.mode = mode
    }
}

/// Fields sent to `PATCH /api/tools/servers/{id}`. Only non-nil properties are encoded.
struct ToolServerUpdate: Encodable, Equatable, Sendable {
    var name: String?
    var enabled: Bool?
    var command: String?
    var args: [String]?
    var envKeys: [String]?
    var url: String?
    var headerName: String?
    /// Sends `"header_name": null` to clear the header name explicitly.
    var clearHeaderName: Bool
    var authKind: ToolServer.AuthKind?
    var scope: ToolScope?
    var projects: [String]?
    var timeoutSeconds: Int?
    var toolPolicies: [String: ToolPolicyUpdate]?

    enum CodingKeys: String, CodingKey {
        case name, enabled, command, args, url, scope, projects
        case envKeys = "env_keys"
        case headerName = "header_name"
        case authKind = "auth_kind"
        case timeoutSeconds = "timeout_seconds"
        case toolPolicies = "tool_policies"
    }

    init(
        name: String? = nil,
        enabled: Bool? = nil,
        command: String? = nil,
        args: [String]? = nil,
        envKeys: [String]? = nil,
        url: String? = nil,
        headerName: String? = nil,
        clearHeaderName: Bool = false,
        authKind: ToolServer.AuthKind? = nil,
        scope: ToolScope? = nil,
        projects: [String]? = nil,
        timeoutSeconds: Int? = nil,
        toolPolicies: [String: ToolPolicyUpdate]? = nil
    ) {
        self.name = name
        self.enabled = enabled
        self.command = command
        self.args = args
        self.envKeys = envKeys
        self.url = url
        self.headerName = headerName
        self.clearHeaderName = clearHeaderName
        self.authKind = authKind
        self.scope = scope
        self.projects = projects
        self.timeoutSeconds = timeoutSeconds
        self.toolPolicies = toolPolicies
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(name, forKey: .name)
        try c.encodeIfPresent(enabled, forKey: .enabled)
        try c.encodeIfPresent(command, forKey: .command)
        try c.encodeIfPresent(args, forKey: .args)
        try c.encodeIfPresent(envKeys, forKey: .envKeys)
        try c.encodeIfPresent(url, forKey: .url)
        if clearHeaderName {
            try c.encodeNil(forKey: .headerName)
        } else {
            try c.encodeIfPresent(headerName, forKey: .headerName)
        }
        if let authKind, authKind != .unknown {
            try c.encode(authKind, forKey: .authKind)
        }
        if let scope, scope != .unknown {
            try c.encode(scope, forKey: .scope)
        }
        try c.encodeIfPresent(projects, forKey: .projects)
        try c.encodeIfPresent(timeoutSeconds, forKey: .timeoutSeconds)
        try c.encodeIfPresent(toolPolicies, forKey: .toolPolicies)
    }
}

/// Answer from `DELETE /api/tools/servers/{id}`.
struct DeleteToolServerResponse: Decodable, Equatable, Sendable {
    var deleted: Bool

    enum CodingKeys: String, CodingKey { case deleted }

    init(deleted: Bool = false) {
        self.deleted = deleted
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        deleted = c.kindly(.deleted) ?? false
    }
}

/// Body sent to `POST /api/tools/servers/{id}/secret` for a header value or Mac-only env map.
struct ToolServerSecretRequest: Encodable, Equatable, Sendable {
    var header: String?
    var value: String?
    var env: [String: String]?

    static func header(_ name: String, value: String) -> ToolServerSecretRequest {
        ToolServerSecretRequest(header: name, value: value, env: nil)
    }

    static func env(_ values: [String: String]) -> ToolServerSecretRequest {
        ToolServerSecretRequest(header: nil, value: nil, env: values)
    }
}

extension ToolServerSecretRequest: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String {
        var parts: [String] = []
        if let header { parts.append("header: \(header)") }
        if value != nil { parts.append("value: redacted") }
        if let env { parts.append("env: \(env.keys.sorted())") }
        return parts.isEmpty ? "ToolServerSecretRequest(empty)" : "ToolServerSecretRequest(\(parts.joined(separator: ", ")))"
    }

    var debugDescription: String { description }

    var customMirror: Mirror {
        var children: [Mirror.Child] = []
        if let header { children.append((label: "header", value: header)) }
        if value != nil { children.append((label: "value", value: "redacted")) }
        if let env { children.append((label: "envKeys", value: env.keys.sorted())) }
        return Mirror(self, children: children)
    }
}

/// Answer from `POST /api/tools/servers/{id}/secret`.
struct ToolServerSecretResponse: Decodable, Equatable, Sendable {
    var hasSecret: Bool
    var secretNames: [String]

    enum CodingKeys: String, CodingKey {
        case hasSecret = "has_secret"
        case secretNames = "secret_names"
    }

    init(hasSecret: Bool = false, secretNames: [String] = []) {
        self.hasSecret = hasSecret
        self.secretNames = secretNames
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        hasSecret = c.kindly(.hasSecret) ?? false
        secretNames = c.kindly(all: .secretNames)
    }
}

private struct KindlySignIn: Decodable {
    let value: AgentInfo.SignIn

    enum CodingKeys: String, CodingKey {
        case state, on, link, code, line
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        let state = try c.decode(String.self, forKey: .state)
        guard !state.isEmpty else {
            throw DecodingError.dataCorruptedError(forKey: .state, in: c, debugDescription: "Sign-in state is empty.")
        }
        value = AgentInfo.SignIn(
            state: state,
            on: c.kindly(.on),
            link: c.kindly(.link),
            code: c.kindly(.code),
            line: c.kindly(.line)
        )
    }
}

/// Answer from `POST /api/tools/servers/{id}/sign-in`.
/// Accepts a full server record, a wrapped `sign_in` object, or a bare `sign_in` status object.
struct ToolServerSignInResponse: Decodable, Equatable, Sendable {
    var server: ToolServer?
    var signIn: AgentInfo.SignIn?

    private enum CodingKeys: String, CodingKey {
        case signIn = "sign_in"
    }

    init(server: ToolServer? = nil, signIn: AgentInfo.SignIn? = nil) {
        self.server = server
        self.signIn = signIn ?? server?.signIn
    }

    init(from decoder: Decoder) throws {
        let nestedSignIn: AgentInfo.SignIn? = {
            guard let c = try? decoder.container(keyedBy: CodingKeys.self),
                  let wrapper: KindlySignIn = c.kindly(.signIn) else {
                return nil
            }
            return wrapper.value
        }()

        // Check ToolServer first because AgentInfo.SignIn only requires `state`.
        if var server = try? ToolServer(from: decoder) {
            if server.signIn == nil { server.signIn = nestedSignIn }
            self.server = server
            self.signIn = server.signIn
            return
        }
        if let nestedSignIn {
            self.server = nil
            self.signIn = nestedSignIn
            return
        }
        if let bare = try? KindlySignIn(from: decoder) {
            self.server = nil
            self.signIn = bare.value
            return
        }
        throw DecodingError.dataCorrupted(
            DecodingError.Context(
                codingPath: decoder.codingPath,
                debugDescription: "Expected a tool server or sign-in status object."
            )
        )
    }
}

/// Fields sent to `PATCH /api/tools/skills/{id}`. Only non-nil properties are encoded.
struct ToolSkillUpdate: Encodable, Equatable, Sendable {
    var enabled: Bool?
    var isHidden: Bool?
    var scope: ToolScope?
    var projects: [String]?

    enum CodingKeys: String, CodingKey {
        case enabled, scope, projects
        case isHidden = "is_hidden"
    }

    init(
        enabled: Bool? = nil,
        isHidden: Bool? = nil,
        scope: ToolScope? = nil,
        projects: [String]? = nil
    ) {
        self.enabled = enabled
        self.isHidden = isHidden
        self.scope = scope
        self.projects = projects
    }

    func encode(to encoder: Encoder) throws {
        var c = encoder.container(keyedBy: CodingKeys.self)
        try c.encodeIfPresent(enabled, forKey: .enabled)
        try c.encodeIfPresent(isHidden, forKey: .isHidden)
        if let scope, scope != .unknown {
            try c.encode(scope, forKey: .scope)
        }
        try c.encodeIfPresent(projects, forKey: .projects)
    }
}

/// Answer from `POST` or `DELETE /api/tools/skill-folders`.
struct SkillFolderResponse: Decodable, Equatable, Sendable {
    var looking: Bool

    enum CodingKeys: String, CodingKey { case looking }

    init(looking: Bool = false) {
        self.looking = looking
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        looking = c.kindly(.looking) ?? false
    }
}

/// Validates and builds single-segment paths without pre-encoding, because `APIClient.transfer`
/// assigns `path` to `URLComponents.path` and encodes it once.
enum ToolsPath {
    static func server(_ id: String) throws -> String {
        "/api/tools/servers/\(try ProjectPath.segment(id))"
    }

    static func serverStop(_ id: String) throws -> String {
        "\(try server(id))/stop"
    }

    static func serverRetry(_ id: String) throws -> String {
        "\(try server(id))/retry"
    }

    static func serverSecret(_ id: String) throws -> String {
        "\(try server(id))/secret"
    }

    static func serverSignIn(_ id: String) throws -> String {
        "\(try server(id))/sign-in"
    }

    static func skill(_ id: String) throws -> String {
        "/api/tools/skills/\(try ProjectPath.segment(id))"
    }

    static func skillReveal(_ id: String) throws -> String {
        "\(try skill(id))/reveal"
    }

    static func resetCare(sessionID: String) throws -> String {
        "/api/sessions/\(try ProjectPath.segment(sessionID))/reset-care"
    }
}

/// Web, MCP server, and skill routes on the Mac helper, as docs/plan/tools.md specifies.
/// Tests supply a fake helper conforming to this protocol.
protocol ToolsHelper: AnyObject, Sendable {
    func fetchTools(project: String?) async throws -> ToolsSnapshot
    func updateWeb(_ update: ToolsWebUpdate) async throws -> ToolsWeb
    func updateWebSecret(_ request: WebSecretRequest) async throws -> WebSecretResponse
    func fetchToolServer(id: String) async throws -> ToolServer
    func createToolServer(_ server: ToolServerCreate) async throws -> ToolServer
    func updateToolServer(id: String, _ update: ToolServerUpdate) async throws -> ToolServer
    func deleteToolServer(id: String) async throws -> DeleteToolServerResponse
    func stopToolServer(id: String) async throws -> ToolServer
    func retryToolServer(id: String) async throws -> ToolServer
    func saveToolServerSecret(id: String, _ request: ToolServerSecretRequest) async throws -> ToolServerSecretResponse
    func signInToolServer(id: String) async throws -> ToolServerSignInResponse
    func cancelToolServerSignIn(id: String) async throws -> ToolServer
    func fetchToolSkill(id: String) async throws -> ToolSkill
    func updateToolSkill(id: String, _ update: ToolSkillUpdate) async throws -> ToolSkill
    func addSkillFolder(path: String) async throws -> SkillFolderResponse
    func removeSkillFolder(path: String) async throws -> SkillFolderResponse
    func revealToolSkill(id: String) async throws
    func resetCare(sessionID: String) async throws -> Work?
}

/// Transport seam shared by `APIClient` and offline tests for Tools routes.
protocol ToolsSender: AnyObject, Sendable {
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

extension ToolsHelper {
    func fetchTools() async throws -> ToolsSnapshot {
        try await fetchTools(project: nil)
    }

    /// Treats a missing-route 404 from `/api/tools` as an older helper, rethrowing resource 404s.
    func fetchToolsStatus(project: String? = nil) async throws -> ToolsSnapshotResult {
        do {
            return ToolsSnapshotResult(snapshot: try await fetchTools(project: project), isSupported: true)
        } catch let error as APIError where error.isMissingRoute {
            return ToolsSnapshotResult(snapshot: nil, isSupported: false)
        }
    }
}

private struct SkillFolderBody: Encodable {
    let path: String
}

private struct EmptyToolsAnswer: Decodable {}

extension ToolsHelper where Self: ToolsSender {
    func fetchTools(project: String?) async throws -> ToolsSnapshot {
        var queryItems: [URLQueryItem] = []
        if let project, !project.isEmpty {
            queryItems.append(URLQueryItem(name: "project", value: project))
        }
        return try await send(method: "GET", path: "/api/tools", queryItems: queryItems, timeout: 20)
    }

    func updateWeb(_ update: ToolsWebUpdate) async throws -> ToolsWeb {
        try await send(method: "PATCH", path: "/api/tools/web", queryItems: [], body: update, timeout: 20)
    }

    func updateWebSecret(_ request: WebSecretRequest) async throws -> WebSecretResponse {
        try await send(method: "POST", path: "/api/tools/web/secret", queryItems: [], body: request, timeout: 20)
    }

    func fetchToolServer(id: String) async throws -> ToolServer {
        try await send(method: "GET", path: try ToolsPath.server(id), queryItems: [], timeout: 20)
    }

    func createToolServer(_ server: ToolServerCreate) async throws -> ToolServer {
        try await send(method: "POST", path: "/api/tools/servers", queryItems: [], body: server, timeout: 30)
    }

    func updateToolServer(id: String, _ update: ToolServerUpdate) async throws -> ToolServer {
        try await send(method: "PATCH", path: try ToolsPath.server(id), queryItems: [], body: update, timeout: 30)
    }

    func deleteToolServer(id: String) async throws -> DeleteToolServerResponse {
        try await send(method: "DELETE", path: try ToolsPath.server(id), queryItems: [], timeout: 30)
    }

    func stopToolServer(id: String) async throws -> ToolServer {
        try await send(method: "POST", path: try ToolsPath.serverStop(id), queryItems: [], timeout: 20)
    }

    func retryToolServer(id: String) async throws -> ToolServer {
        try await send(method: "POST", path: try ToolsPath.serverRetry(id), queryItems: [], timeout: 30)
    }

    func saveToolServerSecret(id: String, _ request: ToolServerSecretRequest) async throws -> ToolServerSecretResponse {
        try await send(method: "POST", path: try ToolsPath.serverSecret(id), queryItems: [], body: request, timeout: 20)
    }

    func signInToolServer(id: String) async throws -> ToolServerSignInResponse {
        try await send(method: "POST", path: try ToolsPath.serverSignIn(id), queryItems: [], timeout: 40)
    }

    func cancelToolServerSignIn(id: String) async throws -> ToolServer {
        try await send(method: "DELETE", path: try ToolsPath.serverSignIn(id), queryItems: [], timeout: 20)
    }

    func fetchToolSkill(id: String) async throws -> ToolSkill {
        try await send(method: "GET", path: try ToolsPath.skill(id), queryItems: [], timeout: 20)
    }

    func updateToolSkill(id: String, _ update: ToolSkillUpdate) async throws -> ToolSkill {
        try await send(method: "PATCH", path: try ToolsPath.skill(id), queryItems: [], body: update, timeout: 20)
    }

    func addSkillFolder(path: String) async throws -> SkillFolderResponse {
        try await send(method: "POST", path: "/api/tools/skill-folders", queryItems: [], body: SkillFolderBody(path: path), timeout: 20)
    }

    func removeSkillFolder(path: String) async throws -> SkillFolderResponse {
        try await send(method: "DELETE", path: "/api/tools/skill-folders", queryItems: [], body: SkillFolderBody(path: path), timeout: 20)
    }

    func revealToolSkill(id: String) async throws {
        let _: EmptyToolsAnswer = try await send(method: "POST", path: try ToolsPath.skillReveal(id), queryItems: [], timeout: 15)
    }

    func resetCare(sessionID: String) async throws -> Work? {
        let answer: WorkAnswer = try await send(
            method: "POST",
            path: try ToolsPath.resetCare(sessionID: sessionID),
            queryItems: [],
            timeout: 20
        )
        return answer.work
    }
}

extension APIClient: ToolsSender, ToolsHelper {}
