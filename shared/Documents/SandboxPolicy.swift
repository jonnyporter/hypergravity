import Foundation

enum SandboxContentKind: String, Equatable, Hashable, Sendable {
    case htmlPreview = "html-preview"
    case svg
    case mcpApp = "mcp-app"
}

enum BridgeRequestID: Equatable, Hashable, Sendable {
    case string(String)
    case int(Int)

    var jsonValue: Any {
        switch self {
        case let .string(value): return value
        case let .int(value): return value
        }
    }
}

enum SandboxRejection: Error, Equatable, Sendable {
    case payloadTooLarge
    case bridgeDisabled
    case invalidPayload
    case unsupportedMethod
    case missingUserGesture
    case cooldownActive(remaining: TimeInterval)
    case rateLimited(remaining: TimeInterval)
    case insecureURL
    case emptyDraft
    case invalidServer
    case toolNotAllowed
    case blockedInMode(AgentMode)

    var errorCode: Int {
        switch self {
        case .unsupportedMethod:
            return -32601
        case .invalidPayload, .insecureURL, .emptyDraft:
            return -32602
        case .payloadTooLarge, .bridgeDisabled, .missingUserGesture, .cooldownActive,
             .rateLimited, .invalidServer, .toolNotAllowed, .blockedInMode:
            return -32001
        }
    }

    var message: String {
        switch self {
        case .payloadTooLarge:
            return Copy.Bridge.previewExceedsTheKbLimit
        case .bridgeDisabled:
            return Copy.Bridge.bridgeIsDisabledForThisPreview
        case .invalidPayload:
            return Copy.Bridge.invalidRequest
        case .unsupportedMethod:
            return Copy.Bridge.unsupportedMethod
        case .missingUserGesture:
            return Copy.Bridge.thisActionRequiresAClickInside
        case .cooldownActive:
            return Copy.Bridge.waitAMomentBeforeTryingAgain
        case .rateLimited:
            return Copy.Bridge.tooManyToolRequestsWaitA
        case .insecureURL:
            return Copy.Bridge.onlyHttpsLinksCanBeOpened
        case .emptyDraft:
            return Copy.Bridge.messageTextIsEmpty
        case .invalidServer:
            return Copy.Bridge.toolServerDoesNotMatchThis
        case .toolNotAllowed:
            return Copy.Bridge.toolIsNotAllowedForThis
        case let .blockedInMode(mode):
            return Copy.Bridge.toolCallsAreBlockedInMode("\(mode.label)")
        }
    }
}

enum ActionGateResult: Equatable, Sendable {
    case allowed
    case missingUserGesture
    case cooldownActive(remaining: TimeInterval)
}

/// Requires a fresh native click or tap with a shared 1-second cooldown for interactive
/// actions, and rate-limits non-gesture `tools/call` requests per mounted view.
struct SandboxInteractionGate: Equatable, Sendable {
    static let cooldownSeconds: TimeInterval = 1.0
    static let gestureWindowSeconds: TimeInterval = 1.0
    static let maxToolCallsPerWindow = 5
    static let toolCallWindowSeconds: TimeInterval = 10.0

    private(set) var lastGestureAt: TimeInterval?
    private(set) var lastActionAt: TimeInterval?
    private(set) var recentToolCallTimes: [TimeInterval] = []

    mutating func recordUserGesture(at now: TimeInterval) {
        lastGestureAt = now
    }

    mutating func allowAction(at now: TimeInterval) -> ActionGateResult {
        guard let gestureAt = lastGestureAt else {
            return .missingUserGesture
        }
        let gestureAge = now - gestureAt
        guard gestureAge >= 0, gestureAge <= Self.gestureWindowSeconds else {
            lastGestureAt = nil
            return .missingUserGesture
        }
        if let lastActionAt {
            let elapsed = now - lastActionAt
            if elapsed < Self.cooldownSeconds {
                // Consume the gesture so JavaScript cannot retry later without a new click.
                lastGestureAt = nil
                let remaining = elapsed >= 0 ? (Self.cooldownSeconds - elapsed) : Self.cooldownSeconds
                return .cooldownActive(remaining: remaining)
            }
        }
        lastGestureAt = nil
        lastActionAt = now
        return .allowed
    }

    mutating func allowToolCall(at now: TimeInterval) -> ActionGateResult {
        recentToolCallTimes.removeAll { (now - $0) >= Self.toolCallWindowSeconds }
        if recentToolCallTimes.count >= Self.maxToolCallsPerWindow {
            let oldest = recentToolCallTimes.first ?? now
            let elapsed = now - oldest
            let remaining = elapsed >= 0 ? max(0, Self.toolCallWindowSeconds - elapsed) : Self.toolCallWindowSeconds
            return .cooldownActive(remaining: remaining)
        }
        recentToolCallTimes.append(now)
        return .allowed
    }
}

enum SandboxQueueOutcome: Equatable, Sendable {
    case sendNow(String)
    case buffered
    case full
}

/// Buffers outgoing host messages in FIFO order until the entry document finishes loading.
struct SandboxOutgoingQueue: Equatable, Sendable {
    static let defaultLimit = 32

    let limit: Int
    private(set) var isReady = false
    private(set) var pending: [String] = []

    init(limit: Int = defaultLimit) {
        self.limit = max(1, limit)
    }

    mutating func enqueue(_ payload: String) -> SandboxQueueOutcome {
        if isReady {
            return .sendNow(payload)
        }
        guard pending.count < limit else {
            return .full
        }
        pending.append(payload)
        return .buffered
    }

    mutating func markLoading() {
        isReady = false
    }

    mutating func markReady() -> [String] {
        isReady = true
        let queued = pending
        pending.removeAll()
        return queued
    }

    mutating func clear() {
        isReady = false
        pending.removeAll()
    }
}

struct SandboxSchemeResponse: Equatable, Sendable {
    let statusCode: Int
    let headers: [String: String]
    let body: Data

    var isAllowed: Bool { statusCode == 200 }
}

struct SandboxToolRequest: Equatable, Hashable, Sendable {
    let requestID: BridgeRequestID?
    let serverID: String
    let toolName: String
    let argumentsJSON: String
    let taintsOutput: Bool
    let taintSource: String
}

enum SandboxBridgeDecision: Equatable, Sendable {
    case initialize(requestID: BridgeRequestID?)
    case openLink(url: URL, host: String)
    case draftMessage(text: String)
    case requiresApproval(SandboxToolRequest)
    case rejected(requestID: BridgeRequestID?, reason: SandboxRejection)
}

enum SandboxDraftAction: String, Equatable, Sendable {
    case replace
    case append
    case cancel
}

enum SandboxDraftOutcome: Equatable, Sendable {
    case placeImmediately(String)
    case needsConfirmation(existing: String, incoming: String)
    case unchanged(String)
}

enum SandboxHostEvent: Equatable, Sendable {
    case openLink(url: URL, host: String)
    case draftMessage(text: String)
    case toolCall(SandboxToolRequest)
    case documentRejected(SandboxRejection)
}

/// Bounds mounted `WKWebView` instances using least-recently-used eviction.
struct SandboxMountBudget: Equatable, Sendable {
    let limit: Int
    private(set) var mountedIDs: [String] = []

    init(limit: Int = WebSandboxPolicy.maxLiveViews) {
        self.limit = max(1, limit)
    }

    @discardableResult
    mutating func mount(_ id: String) -> [String] {
        mountedIDs.removeAll { $0 == id }
        mountedIDs.append(id)
        guard mountedIDs.count > limit else { return [] }
        let overflow = mountedIDs.count - limit
        let evicted = Array(mountedIDs.prefix(overflow))
        mountedIDs.removeFirst(overflow)
        return evicted
    }

    mutating func unmount(_ id: String) {
        mountedIDs.removeAll { $0 == id }
    }

    func isMounted(_ id: String) -> Bool {
        mountedIDs.contains(id)
    }
}

/// Policy for zero-network `WKWebView` previews and verified MCP Apps.
/// Named `WebSandboxPolicy` because `ProtocolModels.swift` already defines `SandboxPolicy`
/// for agent command execution.
struct WebSandboxPolicy: Equatable, Hashable, Sendable {
    enum MCPAppMethod {
        static let initialize = "ui/initialize"
        static let toolInput = "ui/notifications/tool-input"
        static let toolResult = "ui/notifications/tool-result"
        static let message = "ui/message"
        static let openLink = "ui/open-link"
        static let toolCall = "tools/call"

        static let allowedIncoming: Set<String> = [
            initialize, message, openLink, toolCall,
        ]
        static let allowedOutgoing: Set<String> = [
            toolInput, toolResult,
        ]
    }

    static let scheme = "hg-sandbox"
    static let host = "app"
    static let entryPath = "/index.html"
    static let entryURLString = "hg-sandbox://app/index.html"
    static let entryURL = URL(string: entryURLString)!

    static let maxHTMLBytes = 256 * 1024
    static let maxBridgeMessageBytes = 64 * 1024
    static let maxBridgeNestingDepth = 32
    static let maxExternalURLLength = 2048
    static let maxBlocksPerMessage = 6
    static let maxLiveViews = 4
    static let bridgeMessageHandlerName = "hgSandbox"

    static let defaultCSP =
        "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; " +
        "img-src data: blob:; font-src data:; base-uri 'none'; form-action 'none'"

    static let bridgeScript = """
        (function() {
          if (window.hgSandbox) { return; }
          var post = function(message) {
            if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.\(bridgeMessageHandlerName)) {
              window.webkit.messageHandlers.\(bridgeMessageHandlerName).postMessage(message);
            }
          };
          Object.defineProperty(window, 'hgSandbox', {
            value: Object.freeze({ postMessage: post }),
            writable: false,
            configurable: false
          });
        })();
        """

    private static let svgWrapperPrefix =
        "<!doctype html><html><head><meta charset=\"utf-8\">" +
        "<style>html,body{margin:0;padding:0;background:transparent;}" +
        "svg{display:block;max-width:100%;height:auto;}</style></head><body>\n"
    private static let svgWrapperSuffix = "\n</body></html>"

    private static let cspDirectives: [(name: String, allowed: Set<String>, defaults: [String])] = [
        ("default-src", ["'none'"], ["'none'"]),
        ("script-src", ["'none'", "'unsafe-inline'"], ["'unsafe-inline'"]),
        ("style-src", ["'none'", "'unsafe-inline'"], ["'unsafe-inline'"]),
        ("img-src", ["'none'", "data:", "blob:"], ["data:", "blob:"]),
        ("font-src", ["'none'", "data:"], ["data:"]),
        ("base-uri", ["'none'"], ["'none'"]),
        ("form-action", ["'none'"], ["'none'"]),
    ]
    private static let cspTokenOrder = ["'none'", "'unsafe-inline'", "data:", "blob:"]

    let kind: SandboxContentKind
    let serverID: String
    let allowedTools: [String]
    let csp: String

    private var descriptor: MCPAppDescriptor {
        MCPAppDescriptor(
            html: "",
            csp: csp,
            title: "",
            serverID: serverID,
            allowedTools: allowedTools
        )
    }

    var bridgeEnabled: Bool {
        kind == .mcpApp && !serverID.isEmpty
    }

    var viewIdentity: String {
        "\(bridgeEnabled):\(serverID):\(csp)"
    }

    var maxServedBytes: Int {
        if kind == .svg {
            return Self.maxHTMLBytes + Self.svgWrapperPrefix.utf8.count + Self.svgWrapperSuffix.utf8.count
        }
        return Self.maxHTMLBytes
    }

    init(
        kind: SandboxContentKind,
        serverID: String = "",
        allowedTools: [String] = [],
        requestedCSP: String? = nil
    ) {
        self.kind = kind
        if kind == .mcpApp {
            self.serverID = serverID.trimmingCharacters(in: .whitespacesAndNewlines)
            self.allowedTools = allowedTools
                .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                .filter { !$0.isEmpty }
        } else {
            // Code fences never bind to a server or enable tool calls.
            self.serverID = ""
            self.allowedTools = []
        }
        self.csp = Self.resolvedCSP(requested: requestedCSP)
    }

    static func forCodeFence(language: String) -> WebSandboxPolicy? {
        let normalized = language.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch normalized {
        case SandboxContentKind.htmlPreview.rawValue:
            return WebSandboxPolicy(kind: .htmlPreview)
        case SandboxContentKind.svg.rawValue:
            return WebSandboxPolicy(kind: .svg)
        default:
            return nil
        }
    }

    static func forMCPApp(_ descriptor: MCPAppDescriptor) -> WebSandboxPolicy {
        WebSandboxPolicy(
            kind: .mcpApp,
            serverID: descriptor.serverID,
            allowedTools: descriptor.allowedTools,
            requestedCSP: descriptor.csp
        )
    }

    /// Accepts only tightening directives from the server so the baseline policy can never widen.
    static func resolvedCSP(requested: String?) -> String {
        guard let raw = requested?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else {
            return defaultCSP
        }
        guard raw.utf8.count <= 2048,
              !raw.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }),
              !raw.contains(","), !raw.contains("\""), !raw.contains("<"), !raw.contains(">") else {
            return defaultCSP
        }

        var effective: [String: Set<String>] = [:]
        var allowedMap: [String: Set<String>] = [:]
        for entry in cspDirectives {
            effective[entry.name] = Set(entry.defaults)
            allowedMap[entry.name] = entry.allowed
        }

        for part in raw.split(separator: ";") {
            let tokens = part
                .split(whereSeparator: { $0.isWhitespace })
                .map { String($0).lowercased() }
            guard let directive = tokens.first,
                  let allowedTokens = allowedMap[directive],
                  let currentTokens = effective[directive] else {
                continue
            }
            let sources = Array(tokens.dropFirst())
            guard !sources.isEmpty else { continue }
            let sourceSet = Set(sources)
            if sourceSet.contains("'none'"), sourceSet.count > 1 {
                continue
            }
            guard sourceSet.isSubset(of: allowedTokens) else {
                continue
            }
            if sourceSet == ["'none'"] {
                effective[directive] = ["'none'"]
            } else if currentTokens == ["'none'"] {
                effective[directive] = ["'none'"]
            } else {
                let narrowed = currentTokens.intersection(sourceSet)
                effective[directive] = narrowed.isEmpty ? ["'none'"] : narrowed
            }
        }

        return cspDirectives.map { entry in
            let values = effective[entry.name] ?? Set(entry.defaults)
            let ordered = cspTokenOrder.filter { values.contains($0) }.joined(separator: " ")
            return "\(entry.name) \(ordered)"
        }.joined(separator: "; ")
    }

    func prepareDocument(_ content: String) -> Result<Data, SandboxRejection> {
        guard content.utf8.count <= Self.maxHTMLBytes else {
            return .failure(.payloadTooLarge)
        }
        if kind == .svg {
            let wrapped = Self.svgWrapperPrefix + content + Self.svgWrapperSuffix
            return .success(Data(wrapped.utf8))
        }
        return .success(Data(content.utf8))
    }

    func isAllowedEntryRequest(url: URL?, method: String?) -> Bool {
        guard method == "GET",
              let url,
              !url.absoluteString.contains("\\"),
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            return false
        }
        return components.scheme?.lowercased() == Self.scheme
            && components.percentEncodedHost?.lowercased() == Self.host
            && components.percentEncodedPath == Self.entryPath
            && components.port == nil
            && components.user == nil
            && components.password == nil
            && components.percentEncodedUser == nil
            && components.percentEncodedPassword == nil
            && components.percentEncodedQuery == nil
            && components.percentEncodedFragment == nil
    }

    func allowsNavigation(to url: URL?, isMainFrame: Bool, isFormSubmission: Bool = false) -> Bool {
        guard isMainFrame, !isFormSubmission,
              let url,
              !url.absoluteString.contains("\\"),
              let components = URLComponents(url: url, resolvingAgainstBaseURL: false) else {
            return false
        }
        return components.scheme?.lowercased() == Self.scheme
            && components.percentEncodedHost?.lowercased() == Self.host
            && components.percentEncodedPath == Self.entryPath
            && components.port == nil
            && components.user == nil
            && components.password == nil
            && components.percentEncodedUser == nil
            && components.percentEncodedPassword == nil
            && components.percentEncodedQuery == nil
    }

    func schemeResponse(for url: URL?, method: String?, documentData: Data?) -> SandboxSchemeResponse {
        guard isAllowedEntryRequest(url: url, method: method),
              let data = documentData,
              data.count <= maxServedBytes else {
            return Self.deniedResponse()
        }
        return SandboxSchemeResponse(
            statusCode: 200,
            headers: [
                "Content-Type": "text/html; charset=utf-8",
                "Content-Security-Policy": csp,
                "X-Content-Type-Options": "nosniff",
                "Referrer-Policy": "no-referrer",
                "Cache-Control": "no-store",
                "Content-Length": "\(data.count)",
            ],
            body: data
        )
    }

    static func deniedResponse() -> SandboxSchemeResponse {
        SandboxSchemeResponse(
            statusCode: 403,
            headers: [
                "Content-Type": "text/plain; charset=utf-8",
                "Content-Security-Policy": "default-src 'none'",
                "X-Content-Type-Options": "nosniff",
                "Cache-Control": "no-store",
                "Content-Length": "0",
            ],
            body: Data()
        )
    }

    // MARK: - Bridge evaluation

    func evaluateBridgeMessage(
        body: Any,
        agentMode: AgentMode,
        gate: inout SandboxInteractionGate,
        now: TimeInterval
    ) -> SandboxBridgeDecision {
        guard bridgeEnabled else {
            return .rejected(requestID: nil, reason: .bridgeDisabled)
        }
        if let string = body as? String {
            guard string.utf8.prefix(Self.maxBridgeMessageBytes + 1).count <= Self.maxBridgeMessageBytes else {
                return .rejected(requestID: nil, reason: .invalidPayload)
            }
            return evaluateBridgeMessage(
                data: Data(string.utf8),
                agentMode: agentMode,
                gate: &gate,
                now: now
            )
        }
        guard let dict = body as? [String: Any],
              Self.fitsJSONBudget(
                  dict,
                  maxBytes: Self.maxBridgeMessageBytes,
                  maxDepth: Self.maxBridgeNestingDepth
              ),
              JSONSerialization.isValidJSONObject(dict),
              let data = try? JSONSerialization.data(withJSONObject: dict) else {
            return .rejected(requestID: nil, reason: .invalidPayload)
        }
        return evaluateBridgeMessage(data: data, agentMode: agentMode, gate: &gate, now: now)
    }

    func evaluateBridgeMessage(
        data: Data,
        agentMode: AgentMode,
        gate: inout SandboxInteractionGate,
        now: TimeInterval
    ) -> SandboxBridgeDecision {
        guard bridgeEnabled else {
            return .rejected(requestID: nil, reason: .bridgeDisabled)
        }
        guard data.count <= Self.maxBridgeMessageBytes,
              let root = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              Self.fitsJSONBudget(
                  root,
                  maxBytes: Self.maxBridgeMessageBytes,
                  maxDepth: Self.maxBridgeNestingDepth
              ) else {
            return .rejected(requestID: nil, reason: .invalidPayload)
        }
        let requestID = Self.parseRequestID(root["id"])
        guard let method = root["method"] as? String, !method.isEmpty else {
            return .rejected(requestID: requestID, reason: .invalidPayload)
        }
        guard MCPAppMethod.allowedIncoming.contains(method) else {
            return .rejected(requestID: requestID, reason: .unsupportedMethod)
        }

        let params: [String: Any]
        if let rawParams = root["params"] {
            guard let dict = rawParams as? [String: Any] else {
                return .rejected(requestID: requestID, reason: .invalidPayload)
            }
            params = dict
        } else {
            params = [:]
        }

        switch method {
        case MCPAppMethod.initialize:
            return .initialize(requestID: requestID)

        case MCPAppMethod.openLink:
            switch gate.allowAction(at: now) {
            case .allowed:
                break
            case .missingUserGesture:
                return .rejected(requestID: requestID, reason: .missingUserGesture)
            case let .cooldownActive(remaining):
                return .rejected(requestID: requestID, reason: .cooldownActive(remaining: remaining))
            }
            guard let rawURL = params["url"] as? String,
                  let validated = Self.validatedExternalHTTPSURL(rawURL) else {
                return .rejected(requestID: requestID, reason: .insecureURL)
            }
            return .openLink(url: validated.url, host: validated.host)

        case MCPAppMethod.message:
            switch gate.allowAction(at: now) {
            case .allowed:
                break
            case .missingUserGesture:
                return .rejected(requestID: requestID, reason: .missingUserGesture)
            case let .cooldownActive(remaining):
                return .rejected(requestID: requestID, reason: .cooldownActive(remaining: remaining))
            }
            guard let rawText = Self.extractDraftText(from: params) else {
                return .rejected(requestID: requestID, reason: .emptyDraft)
            }
            let sanitized = Self.sanitizeDraftText(rawText)
            guard !sanitized.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return .rejected(requestID: requestID, reason: .emptyDraft)
            }
            return .draftMessage(text: sanitized)

        case MCPAppMethod.toolCall:
            return evaluateToolCall(
                requestID: requestID,
                params: params,
                agentMode: agentMode,
                gate: &gate,
                now: now
            )

        default:
            return .rejected(requestID: requestID, reason: .unsupportedMethod)
        }
    }

    private func evaluateToolCall(
        requestID: BridgeRequestID?,
        params: [String: Any],
        agentMode: AgentMode,
        gate: inout SandboxInteractionGate,
        now: TimeInterval
    ) -> SandboxBridgeDecision {
        guard let candidateServer = Self.resolveExactAlias(
            in: params,
            keys: ["server_id", "serverId"],
            defaultValue: serverID
        ) else {
            return .rejected(requestID: requestID, reason: .invalidServer)
        }
        guard candidateServer == serverID else {
            return .rejected(requestID: requestID, reason: .invalidServer)
        }
        guard let toolName = Self.resolveExactAlias(
            in: params,
            keys: ["name", "tool_name", "toolName"],
            defaultValue: nil
        ), descriptor.allows(serverID: candidateServer, toolName: toolName) else {
            return .rejected(requestID: requestID, reason: .toolNotAllowed)
        }

        let argumentsJSON: String
        if let rawArgs = params["arguments"] {
            guard let argsDict = rawArgs as? [String: Any],
                  JSONSerialization.isValidJSONObject(argsDict),
                  let argsData = try? JSONSerialization.data(withJSONObject: argsDict, options: [.sortedKeys]),
                  argsData.count <= Self.maxBridgeMessageBytes,
                  let encoded = String(data: argsData, encoding: .utf8) else {
                return .rejected(requestID: requestID, reason: .invalidPayload)
            }
            argumentsJSON = encoded
        } else {
            argumentsJSON = "{}"
        }

        if agentMode == .ask || agentMode == .plan {
            return .rejected(requestID: requestID, reason: .blockedInMode(agentMode))
        }

        if case let .cooldownActive(remaining) = gate.allowToolCall(at: now) {
            return .rejected(requestID: requestID, reason: .rateLimited(remaining: remaining))
        }

        return .requiresApproval(
            SandboxToolRequest(
                requestID: requestID,
                serverID: candidateServer,
                toolName: toolName,
                argumentsJSON: argumentsJSON,
                taintsOutput: true,
                taintSource: "mcp:\(candidateServer):\(toolName)"
            )
        )
    }

    func initializeResult(agentMode: AgentMode) -> [String: Any] {
        [
            "host": "Hypergravity",
            "bridge": SandboxContentKind.mcpApp.rawValue,
            "capabilities": [
                "openLink": true,
                "message": true,
                "tools": !allowedTools.isEmpty && agentMode != .ask && agentMode != .plan,
            ],
        ]
    }

    // MARK: - Link and draft helpers

    static func validatedExternalHTTPSURL(_ raw: String) -> (url: URL, host: String)? {
        guard !raw.isEmpty,
              raw.utf8.count <= maxExternalURLLength,
              raw.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !raw.unicodeScalars.contains(where: { CharacterSet.controlCharacters.contains($0) }),
              !raw.contains("\\"),
              let components = URLComponents(string: raw),
              components.scheme?.lowercased() == "https",
              components.user == nil,
              components.password == nil,
              components.percentEncodedUser == nil,
              components.percentEncodedPassword == nil,
              let encodedHost = components.percentEncodedHost,
              !encodedHost.isEmpty,
              !encodedHost.contains("%"),
              let rawHost = components.host,
              !rawHost.isEmpty else {
            return nil
        }
        if let port = components.port, !(1...65535).contains(port) {
            return nil
        }
        guard let url = components.url,
              rawHost.rangeOfCharacter(from: .whitespacesAndNewlines) == nil,
              !rawHost.unicodeScalars.contains(where: {
                  CharacterSet.controlCharacters.contains($0) || isHiddenFormattingScalar($0)
              }),
              !rawHost.contains("\\"), !rawHost.contains("/"), !rawHost.contains("@"),
              !rawHost.contains("?"), !rawHost.contains("#") else {
            return nil
        }
        let lowerHost = rawHost.lowercased()
        let bracketedHost = lowerHost.contains(":") && !lowerHost.hasPrefix("[")
            ? "[\(lowerHost)]"
            : lowerHost
        let displayHost: String
        if let port = components.port, port != 443 {
            displayHost = "\(bracketedHost):\(port)"
        } else {
            displayHost = bracketedHost
        }
        return (url, displayHost)
    }

    static func resolveDraft(existing: String, incoming: String) -> SandboxDraftOutcome {
        let cleanIncoming = sanitizeDraftText(incoming)
        guard !cleanIncoming.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            return .unchanged(existing)
        }
        if existing.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return .placeImmediately(cleanIncoming)
        }
        return .needsConfirmation(existing: existing, incoming: cleanIncoming)
    }

    static func applyDraft(existing: String, incoming: String, action: SandboxDraftAction) -> String {
        let cleanIncoming = sanitizeDraftText(incoming)
        switch action {
        case .cancel:
            return existing
        case .replace:
            guard !cleanIncoming.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return existing
            }
            return cleanIncoming
        case .append:
            guard !cleanIncoming.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return existing
            }
            guard !existing.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
                return cleanIncoming
            }
            let separator = existing.hasSuffix("\n") ? "\n" : "\n\n"
            return existing + separator + cleanIncoming
        }
    }

    static func sanitizeDraftText(_ raw: String) -> String {
        let filtered = raw.unicodeScalars.filter { !isHiddenFormattingScalar($0) }
        return MessageAttachment.clampedText(String(String.UnicodeScalarView(filtered)))
    }

    private static func isHiddenFormattingScalar(_ scalar: Unicode.Scalar) -> Bool {
        switch scalar.value {
        case 0x061C, 0x200B...0x200F, 0x202A...0x202E, 0x2060, 0x2066...0x2069, 0xFEFF:
            return true
        default:
            return false
        }
    }

    // MARK: - Outgoing JSON-RPC encoding

    static func encodeNotification(method: String, params: [String: Any]) -> String? {
        guard MCPAppMethod.allowedOutgoing.contains(method) else { return nil }
        let payload: [String: Any] = [
            "jsonrpc": "2.0",
            "method": method,
            "params": params,
        ]
        return encodeJSONObject(payload)
    }

    static func encodeResponse(id: BridgeRequestID, result: [String: Any]) -> String? {
        let payload: [String: Any] = [
            "jsonrpc": "2.0",
            "id": id.jsonValue,
            "result": result,
        ]
        return encodeJSONObject(payload)
    }

    static func encodeError(id: BridgeRequestID?, code: Int, message: String) -> String? {
        var payload: [String: Any] = [
            "jsonrpc": "2.0",
            "error": [
                "code": code,
                "message": message,
            ],
        ]
        if let id {
            payload["id"] = id.jsonValue
        } else {
            payload["id"] = NSNull()
        }
        return encodeJSONObject(payload)
    }

    static func dispatchScript(forJSONPayload json: String) -> String {
        let safe = json
            .replacingOccurrences(of: "\u{2028}", with: "\\u2028")
            .replacingOccurrences(of: "\u{2029}", with: "\\u2029")
        return "window.dispatchEvent(new MessageEvent('message',{data:\(safe),origin:'\(scheme)://\(host)'}));"
    }

    // MARK: - Private parsing helpers

    /// Bounds nesting depth and JSON-escaped byte cost before calling `JSONSerialization`.
    private static func fitsJSONBudget(_ root: Any, maxBytes: Int, maxDepth: Int) -> Bool {
        var remaining = maxBytes
        return consumeJSONValue(root, depth: 0, maxDepth: maxDepth, remaining: &remaining)
    }

    private static func consumeJSONValue(
        _ value: Any,
        depth: Int,
        maxDepth: Int,
        remaining: inout Int
    ) -> Bool {
        if let string = value as? String {
            return consumeJSONStringBytes(string, remaining: &remaining)
        }
        if value is NSNull {
            remaining -= 4
            return remaining >= 0
        }
        if let number = value as? NSNumber {
            if CFGetTypeID(number) == CFBooleanGetTypeID() {
                remaining -= 4
                return remaining >= 0
            }
            guard number.doubleValue.isFinite else { return false }
            remaining -= 1
            return remaining >= 0
        }
        if let array = value as? [Any] {
            guard depth < maxDepth else { return false }
            remaining -= 2
            if array.count > 1 {
                remaining -= (array.count - 1)
            }
            guard remaining >= 0 else { return false }
            for element in array {
                guard consumeJSONValue(element, depth: depth + 1, maxDepth: maxDepth, remaining: &remaining) else {
                    return false
                }
            }
            return true
        }
        if let dict = value as? [String: Any] {
            guard depth < maxDepth else { return false }
            remaining -= 2
            if dict.count > 1 {
                remaining -= (dict.count - 1)
            }
            guard remaining >= 0 else { return false }
            for (key, child) in dict {
                guard consumeJSONStringBytes(key, remaining: &remaining) else { return false }
                remaining -= 1
                guard remaining >= 0,
                      consumeJSONValue(child, depth: depth + 1, maxDepth: maxDepth, remaining: &remaining) else {
                    return false
                }
            }
            return true
        }
        return false
    }

    private static func consumeJSONStringBytes(_ string: String, remaining: inout Int) -> Bool {
        remaining -= 2
        guard remaining >= 0 else { return false }
        for byte in string.utf8 {
            let cost: Int
            switch byte {
            case 0x22, 0x5C, 0x08, 0x0C, 0x0A, 0x0D, 0x09:
                cost = 2
            case 0x00...0x1F:
                cost = 6
            default:
                cost = 1
            }
            remaining -= cost
            if remaining < 0 { return false }
        }
        return true
    }

    private static func encodeJSONObject(_ object: [String: Any]) -> String? {
        guard JSONSerialization.isValidJSONObject(object),
              let data = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]),
              let string = String(data: data, encoding: .utf8) else {
            return nil
        }
        return string
    }

    private static func parseRequestID(_ raw: Any?) -> BridgeRequestID? {
        if let string = raw as? String, !string.isEmpty {
            return .string(string)
        }
        if let number = raw as? NSNumber,
           CFGetTypeID(number) != CFBooleanGetTypeID(),
           !CFNumberIsFloatType(number) {
            return .int(number.intValue)
        }
        return nil
    }

    /// Rejects non-string values and disagreeing alias keys to avoid parameter smuggling.
    private static func resolveExactAlias(
        in dict: [String: Any],
        keys: [String],
        defaultValue: String?
    ) -> String? {
        var resolved: String?
        for key in keys where dict[key] != nil {
            guard let string = dict[key] as? String, !string.isEmpty else {
                return nil
            }
            if let existing = resolved, existing != string {
                return nil
            }
            resolved = string
        }
        return resolved ?? defaultValue
    }

    private static func extractDraftText(from params: [String: Any]) -> String? {
        if let text = params["text"] as? String {
            return text
        }
        if let content = params["content"] as? String {
            return content
        }
        if let blocks = params["content"] as? [[String: Any]] {
            let parts = blocks.compactMap { block -> String? in
                guard (block["type"] as? String) == "text" else { return nil }
                return block["text"] as? String
            }
            return parts.isEmpty ? nil : parts.joined(separator: "\n")
        }
        return nil
    }
}
