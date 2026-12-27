import Darwin
import Foundation

/// Scope where an MCP server or skill applies.
enum ToolScope: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case global
    case project
    case unknown
}

/// Approval policy for one tool on an MCP server. Unknown values fall back to `.ask`.
enum ToolTrust: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
    case ask
    case allow
    case blocked
}

/// Web search and reading configuration from `GET /api/tools` and `PATCH /api/tools/web`.
struct ToolsWeb: Codable, Equatable, Sendable {
    enum Provider: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case duckDuckGo = "duckduckgo"
        case custom
        case unknown
    }

    var enabled: Bool
    var provider: Provider
    var customURL: String?
    var hasSecret: Bool
    var allowedDomains: [String]
    var blockedDomains: [String]

    enum CodingKeys: String, CodingKey {
        case enabled, provider
        case customURL = "custom_url"
        case hasSecret = "has_secret"
        case allowedDomains = "allowed_domains"
        case blockedDomains = "blocked_domains"
    }

    init(
        enabled: Bool = false,
        provider: Provider = .duckDuckGo,
        customURL: String? = nil,
        hasSecret: Bool = false,
        allowedDomains: [String] = [],
        blockedDomains: [String] = []
    ) {
        self.enabled = enabled
        self.provider = provider
        self.customURL = customURL
        self.hasSecret = hasSecret
        self.allowedDomains = allowedDomains
        self.blockedDomains = blockedDomains
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        enabled = c.kindly(.enabled) ?? false
        if let raw: String = c.kindly(.provider) {
            provider = Provider(rawValue: raw) ?? .unknown
        } else {
            provider = .duckDuckGo
        }
        customURL = c.kindly(.customURL)
        hasSecret = c.kindly(.hasSecret) ?? false
        allowedDomains = (c.kindly(all: .allowedDomains) as [String])
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
        blockedDomains = (c.kindly(all: .blockedDomains) as [String])
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    var providerLabel: String {
        switch provider {
        case .duckDuckGo: return "DuckDuckGo" // words: draft
        case .custom: return Copy.Screen.labelCustom // words: draft
        case .unknown: return Copy.Screen.labelOther // words: draft
        }
    }

    var domainsSummary: String {
        switch allowedDomains.count {
        case 0: return Copy.Screen.labelNoneYet // words: draft
        case 1: return allowedDomains[0]
        default: return Copy.Screen.labelAndMore2("\(allowedDomains[0])", "\(CountWords.number(allowedDomains.count - 1))") // words: draft
        }
    }

    /// Scheme, host, and effective port for checking whether changing an address clears saved keys.
    static func origin(of raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host?.lowercased(),
              !host.isEmpty else {
            return nil
        }
        let port = url.port ?? (scheme == "https" ? 443 : 80)
        return "\(scheme)://\(host):\(port)"
    }

    static func originChanged(from old: String?, to new: String?) -> Bool {
        let oldTrimmed = old?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let newTrimmed = new?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !oldTrimmed.isEmpty else { return false }
        guard !newTrimmed.isEmpty else { return true }
        if let oldOrigin = origin(of: oldTrimmed), let newOrigin = origin(of: newTrimmed) {
            return oldOrigin != newOrigin
        }
        return oldTrimmed != newTrimmed
    }
}

/// An MCP server returned by `GET /api/tools` or `GET /api/tools/servers/{id}`.
struct ToolServer: Codable, Equatable, Identifiable, Sendable {
    enum Transport: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case http
        case stdio
        case unknown
    }

    enum AuthKind: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case none
        case oauth
        case header
        case env
        case unknown
    }

    enum State: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case ready
        case connecting
        case signingIn = "signing_in"
        case signInNeeded = "sign_in_needed"
        case off
        case stopped
        case failed
        case tooManyTools = "too_many_tools"
        case unknown

        var label: String {
            switch self {
            case .ready: return Copy.Screen.labelReady // words: draft
            case .connecting: return Copy.Screen.labelConnecting // words: draft
            case .signingIn: return Copy.Screen.labelWaitingForSignIn // words: draft
            case .signInNeeded: return Copy.Screen.labelSignInNeeded // words: draft
            case .off: return Copy.Screen.labelOff // words: draft
            case .stopped: return Copy.Screen.labelStopped // words: draft
            case .failed: return Copy.Screen.labelFailed // words: draft
            case .tooManyTools: return Copy.Screen.labelTooManyTools // words: draft
            case .unknown: return Copy.Screen.labelUnknown // words: draft
            }
        }

        var mark: StatusMark.Kind? {
            switch self {
            case .ready: return .ready
            case .connecting, .signingIn: return .working
            case .failed, .signInNeeded, .tooManyTools: return .failed
            case .off, .stopped, .unknown: return nil
            }
        }

        var isPolling: Bool { self == .connecting || self == .signingIn }
    }

    struct ServerProcess: Codable, Equatable, Hashable, Sendable {
        var pid: Int?
        var rss: Int64?
        var startedAt: String?

        enum CodingKeys: String, CodingKey {
            case pid, rss
            case startedAt = "started_at"
        }

        init(pid: Int? = nil, rss: Int64? = nil, startedAt: String? = nil) {
            self.pid = pid
            self.rss = rss
            self.startedAt = startedAt
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            pid = c.kindly(.pid)
            rss = c.kindly(.rss)
            startedAt = c.kindly(.startedAt)
        }
    }

    struct AgentSupport: Codable, Equatable, Hashable, Sendable {
        var local: Bool
        var claude: Bool
        var codex: Bool
        var antigravity: Bool

        enum CodingKeys: String, CodingKey {
            case local, claude, codex, antigravity
        }

        init(local: Bool = false, claude: Bool = false, codex: Bool = false, antigravity: Bool = false) {
            self.local = local
            self.claude = claude
            self.codex = codex
            self.antigravity = antigravity
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            local = c.kindly(.local) ?? false
            claude = c.kindly(.claude) ?? false
            codex = c.kindly(.codex) ?? false
            antigravity = c.kindly(.antigravity) ?? false
        }

        var supportedCount: Int {
            [local, claude, codex, antigravity].filter { $0 }.count
        }

        var totalCount: Int { 4 }

        var coverageLine: String {
            Copy.Screen.labelUsedByOfAgents("\(CountWords.number(supportedCount))", "\(CountWords.number(totalCount))") // words: draft
        }
    }

    struct Tool: Codable, Equatable, Identifiable, Sendable {
        struct Annotations: Codable, Equatable, Hashable, Sendable {
            var readOnlyHint: Bool

            enum CodingKeys: String, CodingKey {
                case readOnlyHint = "read_only_hint"
            }

            init(readOnlyHint: Bool = false) {
                self.readOnlyHint = readOnlyHint
            }

            init(from decoder: Decoder) throws {
                let c = try decoder.container(keyedBy: CodingKeys.self)
                readOnlyHint = c.kindly(.readOnlyHint) ?? false
            }
        }

        let name: String
        var description: String
        var mode: ToolTrust
        var schemaHash: String?
        var schemaChanged: Bool
        var enabled: Bool
        var annotations: Annotations?

        var id: String { name }
        var isReadOnlyClaimed: Bool { annotations?.readOnlyHint == true }

        enum CodingKeys: String, CodingKey {
            case name, description, mode, enabled, annotations
            case schemaHash = "schema_hash"
            case schemaChanged = "schema_changed"
        }

        init(
            name: String,
            description: String = "",
            mode: ToolTrust = .ask,
            schemaHash: String? = nil,
            schemaChanged: Bool = false,
            enabled: Bool = true,
            annotations: Annotations? = nil
        ) {
            self.name = name
            self.description = description
            self.mode = mode
            self.schemaHash = schemaHash
            self.schemaChanged = schemaChanged
            self.enabled = enabled
            self.annotations = annotations
        }

        init(from decoder: Decoder) throws {
            let c = try decoder.container(keyedBy: CodingKeys.self)
            name = try c.decode(String.self, forKey: .name)
            description = c.kindly(.description) ?? ""
            // Unknown trust values stay at ask so newer helpers never widen permissions silently.
            mode = c.kindly(.mode) ?? .ask
            schemaHash = c.kindly(.schemaHash)
            schemaChanged = c.kindly(.schemaChanged) ?? false
            enabled = c.kindly(.enabled) ?? true
            annotations = c.kindly(.annotations)
        }
    }

    let id: String
    var name: String
    var transport: Transport
    var enabled: Bool
    var state: State
    var line: String
    var lastError: String?
    var url: String?
    var command: String?
    var args: [String]
    var envKeys: [String]
    var headerName: String?
    var authKind: AuthKind
    var hasSecret: Bool
    var signInOn: [String]
    var signIn: AgentInfo.SignIn?
    var scope: ToolScope
    var projects: [String]
    var timeoutSeconds: Int
    var listedToolCount: Int?
    var toolLimitNotice: String {
        guard let listedToolCount, listedToolCount > 64 else { return Copy.Tools.tooManyToolsCapped }
        return Copy.Tools.loadedLimit(listedToolCount)
    }
    var toolCount: Int
    var tooManyTools: Bool
    var schemaChangedCount: Int
    var process: ServerProcess?
    var agentSupport: AgentSupport?
    var tools: [Tool]

    enum CodingKeys: String, CodingKey {
        case id, name, transport, enabled, state, line, url, command, args, scope, projects, process, tools
        case lastError = "last_error"
        case envKeys = "env_keys"
        case headerName = "header_name"
        case authKind = "auth_kind"
        case hasSecret = "has_secret"
        case signInOn = "sign_in_on"
        case signIn = "sign_in"
        case timeoutSeconds = "timeout_seconds"
        case listedToolCount = "listed_tool_count"
        case toolCount = "tool_count"
        case tooManyTools = "too_many_tools"
        case schemaChangedCount = "schema_changed_count"
        case agentSupport = "agent_support"
    }

    init(
        id: String,
        name: String? = nil,
        transport: Transport = .http,
        enabled: Bool = true,
        state: State = .ready,
        line: String = "",
        lastError: String? = nil,
        url: String? = nil,
        command: String? = nil,
        args: [String] = [],
        envKeys: [String] = [],
        headerName: String? = nil,
        authKind: AuthKind = .none,
        hasSecret: Bool = false,
        signInOn: [String] = [],
        signIn: AgentInfo.SignIn? = nil,
        scope: ToolScope = .global,
        projects: [String] = [],
        timeoutSeconds: Int = 30,
        toolCount: Int? = nil,
        tooManyTools: Bool = false,
        schemaChangedCount: Int? = nil,
        process: ServerProcess? = nil,
        agentSupport: AgentSupport? = nil,
        tools: [Tool] = []
    ) {
        self.id = id
        self.name = name ?? id
        self.transport = transport
        self.enabled = enabled
        self.state = state
        self.line = line
        self.lastError = lastError
        self.url = url
        self.command = command
        self.args = args
        self.envKeys = envKeys
        self.headerName = headerName
        self.authKind = authKind
        self.hasSecret = hasSecret
        self.signInOn = signInOn
        self.signIn = signIn
        self.scope = scope
        self.projects = projects
        self.timeoutSeconds = timeoutSeconds
        self.toolCount = toolCount ?? tools.count
        self.tooManyTools = tooManyTools
        self.schemaChangedCount = schemaChangedCount ?? tools.filter(\.schemaChanged).count
        self.process = process
        self.agentSupport = agentSupport
        self.tools = tools
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        let rawName = (c.kindly(.name) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        name = rawName.isEmpty ? id : rawName
        if let raw: String = c.kindly(.transport) {
            transport = Transport(rawValue: raw) ?? .unknown
        } else {
            transport = .unknown
        }
        enabled = c.kindly(.enabled) ?? true
        if let raw: String = c.kindly(.state) {
            state = State(rawValue: raw) ?? .unknown
        } else {
            state = enabled ? .unknown : .off
        }
        line = c.kindly(.line) ?? ""
        lastError = c.kindly(.lastError)
        url = c.kindly(.url)
        command = c.kindly(.command)
        args = c.kindly(all: .args)
        envKeys = (c.kindly(all: .envKeys) as [String]).filter { !$0.isEmpty }
        headerName = c.kindly(.headerName)
        if let raw: String = c.kindly(.authKind) {
            authKind = AuthKind(rawValue: raw) ?? .unknown
        } else {
            authKind = .none
        }
        hasSecret = c.kindly(.hasSecret) ?? false
        signInOn = (c.kindly(all: .signInOn) as [String]).filter { !$0.isEmpty }
        signIn = c.kindly(.signIn)
        if let raw: String = c.kindly(.scope) {
            scope = ToolScope(rawValue: raw) ?? .unknown
        } else {
            scope = .global
        }
        projects = (c.kindly(all: .projects) as [String]).filter { !$0.isEmpty }
        if let rawTimeout: Int = c.kindly(.timeoutSeconds), rawTimeout > 0 {
            timeoutSeconds = rawTimeout
        } else {
            timeoutSeconds = 30
        }
        tools = c.kindly(all: .tools)
        listedToolCount = c.kindly(.listedToolCount)
        toolCount = c.kindly(.toolCount) ?? tools.count
        tooManyTools = c.kindly(.tooManyTools) ?? false
        schemaChangedCount = c.kindly(.schemaChangedCount) ?? tools.filter(\.schemaChanged).count
        process = c.kindly(.process)
        agentSupport = c.kindly(.agentSupport)
    }

    var mark: StatusMark.Kind? { state.mark }
    // Unknown transports fail closed on phones until this app recognizes them.
    var isMacOnly: Bool { transport != .http }

    var isNeedsAttention: Bool {
        switch state {
        case .failed, .signInNeeded, .tooManyTools:
            return true
        case .ready:
            return tooManyTools || schemaChangedCount > 0
        case .connecting, .signingIn, .off, .stopped, .unknown:
            return false
        }
    }

    var rowProblem: String? {
        guard let trimmed = lastError?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }

    var offersRetry: Bool {
        state == .failed || state == .stopped
    }

    var displayLine: String {
        let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
        if !trimmed.isEmpty { return trimmed }
        var parts = [state.label]
        if state == .off || state == .stopped, transport == .stdio {
            parts.append(Copy.Screen.labelLocalCommand) // words: draft
        } else if toolCount > 0 || state == .ready {
            parts.append(trPlural("CountWords.tool", toolCount, "{1} tool", "{1} tools", CountWords.number(toolCount))) // words: draft
        }
        if scope == .global {
            parts.append(Copy.Summary.global) // words: draft
        } else if let first = projects.first {
            parts.append(PathWords.name(first))
        }
        return parts.joined(separator: ", ")
    }
}

/// A discovered `SKILL.md` skill returned by `GET /api/tools` or `GET /api/tools/skills/{id}`.
struct ToolSkill: Codable, Equatable, Identifiable, Sendable {
    enum Source: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case project
        case claude
        case codex
        case antigravity
        case hypergravity
        case agents
        case added
        case unknown

        var label: String {
            switch self {
            case .project: return Copy.Screen.labelProject // words: draft
            case .claude: return Copy.Screen.labelClaudeCode // words: draft
            case .codex: return Copy.Screen.labelCodex // words: draft
            case .antigravity: return Copy.Screen.labelAntigravity // words: draft
            case .hypergravity: return Copy.Screen.labelHypergravity // words: draft
            case .agents: return Copy.Screen.labelAgents // words: draft
            case .added: return Copy.Screen.labelAddedFolder // words: draft
            case .unknown: return Copy.Screen.labelOther // words: draft
            }
        }
    }

    enum Cue: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case commands
        case network
        case outsideFiles = "outside_files"

        var label: String {
            switch self {
            case .commands: return Copy.Screen.labelMentionsCommands // words: draft
            case .network: return Copy.Screen.labelMentionsNetwork // words: draft
            case .outsideFiles: return Copy.Screen.labelMentionsOutsideFiles // words: draft
            }
        }

        var rowPhrase: String {
            switch self {
            case .commands: return Copy.Screen.labelMentionsCommands2 // words: draft
            case .network: return Copy.Screen.labelMentionsNetwork2 // words: draft
            case .outsideFiles: return Copy.Screen.labelMentionsOutsideFiles2 // words: draft
            }
        }
    }

    let id: String
    var name: String
    var description: String
    var source: Source
    var path: String
    var enabled: Bool
    var isHidden: Bool
    var shadowedBy: String?
    var scope: ToolScope
    var projects: [String]
    var scriptCount: Int
    var cues: [Cue]
    var hasUnseen: Bool
    var allowedTools: [String]
    var scripts: [String]
    var body: String?
    var bodyTruncated = false
    var fileCount: Int?
    var sizeBytes: Int64?

    enum CodingKeys: String, CodingKey {
        case id, name, description, source, path, enabled, scope, projects, cues, scripts, body
        case isHidden = "is_hidden"
        case shadowedBy = "shadowed_by"
        case scriptCount = "script_count"
        case hasUnseen = "has_unseen"
        case allowedTools = "allowed_tools"
        case fileCount = "file_count"
        case sizeBytes = "size_bytes"
        case bodyTruncated = "body_truncated"
    }

    init(
        id: String,
        name: String? = nil,
        description: String = "",
        source: Source = .project,
        path: String = "",
        enabled: Bool = true,
        isHidden: Bool = false,
        shadowedBy: String? = nil,
        scope: ToolScope? = nil,
        projects: [String] = [],
        scriptCount: Int? = nil,
        cues: [Cue] = [],
        hasUnseen: Bool = false,
        allowedTools: [String] = [],
        scripts: [String] = [],
        body: String? = nil,
        fileCount: Int? = nil,
        sizeBytes: Int64? = nil
    ) {
        self.id = id
        self.name = name ?? id
        self.description = description
        self.source = source
        self.path = path
        self.enabled = enabled
        self.isHidden = isHidden
        self.shadowedBy = shadowedBy
        self.scope = scope ?? (source == .project ? .project : .global)
        self.projects = projects
        self.scriptCount = scriptCount ?? scripts.count
        self.cues = cues
        self.hasUnseen = hasUnseen
        self.allowedTools = allowedTools
        self.scripts = scripts
        self.body = body
        self.fileCount = fileCount
        self.sizeBytes = sizeBytes
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        id = try c.decode(String.self, forKey: .id)
        let rawName = (c.kindly(.name) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        name = rawName.isEmpty ? id : rawName
        description = c.kindly(.description) ?? ""
        if let raw: String = c.kindly(.source) {
            source = Source(rawValue: raw) ?? .unknown
        } else {
            source = .unknown
        }
        path = c.kindly(.path) ?? ""
        enabled = c.kindly(.enabled) ?? true
        isHidden = c.kindly(.isHidden) ?? false
        shadowedBy = c.kindly(.shadowedBy)
        if let raw: String = c.kindly(.scope) {
            scope = ToolScope(rawValue: raw) ?? .unknown
        } else {
            scope = source == .project ? .project : .global
        }
        projects = (c.kindly(all: .projects) as [String]).filter { !$0.isEmpty }
        scripts = (c.kindly(all: .scripts) as [String]).filter { !$0.isEmpty }
        scriptCount = c.kindly(.scriptCount) ?? scripts.count
        cues = c.kindly(all: .cues)
        hasUnseen = c.kindly(.hasUnseen) ?? false
        allowedTools = (c.kindly(all: .allowedTools) as [String]).filter { !$0.isEmpty }
        body = c.kindly(.body)
        bodyTruncated = c.kindly(.bodyTruncated) ?? false
        fileCount = c.kindly(.fileCount)
        sizeBytes = c.kindly(.sizeBytes)
    }

    var isShadowed: Bool {
        !(shadowedBy?.trimmingCharacters(in: .whitespacesAndNewlines) ?? "").isEmpty
    }

    var isMuted: Bool { !enabled || isHidden || isShadowed }
    var isActive: Bool { !isMuted }

    var rowNote: String {
        var parts = [trPlural("CountWords.script", scriptCount, "{1} script", "{1} scripts", CountWords.number(scriptCount))] // words: draft
        if isHidden {
            parts.append(Copy.Summary.hidden) // words: draft
        } else if isShadowed {
            parts.append(Copy.Summary.shadowed) // words: draft
        } else if !enabled {
            parts.append(Copy.Summary.off) // words: draft
        } else {
            for cue in cues {
                parts.append(cue.rowPhrase)
            }
            parts.append(source.label)
        }
        return parts.joined(separator: ", ")
    }
}

/// A folder searched for `SKILL.md` files.
struct SkillFolder: Codable, Equatable, Identifiable, Sendable {
    enum Kind: String, Codable, Equatable, Hashable, CaseIterable, Sendable {
        case agent
        case project
        case own
        case added
        case unknown
    }

    var id: String { path }
    let path: String
    var name: String
    var kind: Kind
    var skillCount: Int

    enum CodingKeys: String, CodingKey {
        case path, name, kind
        case skillCount = "skill_count"
    }

    init(path: String, name: String? = nil, kind: Kind = .added, skillCount: Int = 0) {
        let trimmed = name?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        self.path = path
        self.name = trimmed.isEmpty ? PathWords.short(path) : trimmed
        self.kind = kind
        self.skillCount = skillCount
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        path = try c.decode(String.self, forKey: .path)
        let rawName = (c.kindly(.name) as String?)?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        name = rawName.isEmpty ? PathWords.short(path) : rawName
        if let raw: String = c.kindly(.kind) {
            kind = Kind(rawValue: raw) ?? .unknown
        } else {
            kind = .added
        }
        skillCount = c.kindly(.skillCount) ?? 0
    }
}

/// Response payload of `GET /api/tools`.
struct ToolsSnapshot: Codable, Equatable, Sendable {
    var isLooking: Bool
    var web: ToolsWeb
    var servers: [ToolServer]
    var skills: [ToolSkill]
    var skillFolders: [SkillFolder]

    enum CodingKeys: String, CodingKey {
        case web, servers, skills
        case isLooking = "is_looking"
        case skillFolders = "skill_folders"
    }

    init(
        isLooking: Bool = false,
        web: ToolsWeb = ToolsWeb(),
        servers: [ToolServer] = [],
        skills: [ToolSkill] = [],
        skillFolders: [SkillFolder] = []
    ) {
        self.isLooking = isLooking
        self.web = web
        self.servers = servers
        self.skills = skills
        self.skillFolders = skillFolders
    }

    init(from decoder: Decoder) throws {
        let c = try decoder.container(keyedBy: CodingKeys.self)
        isLooking = c.kindly(.isLooking) ?? false
        web = c.kindly(.web) ?? ToolsWeb()
        servers = c.kindly(all: .servers)
        skills = c.kindly(all: .skills)
        skillFolders = c.kindly(all: .skillFolders)
    }

    var needsPolling: Bool {
        isLooking || servers.contains { $0.state.isPolling }
    }

    var summaryLine: String {
        let webPart = web.enabled ? Copy.Screen.labelWebOn : Copy.Screen.labelWebOff // words: draft
        let serverPart = servers.isEmpty ? nil : trPlural("CountWords.server", servers.count, "{1} server", "{1} servers", CountWords.number(servers.count)) // words: draft
        let skillPart = skills.isEmpty ? nil : trPlural("CountWords.skill", skills.count, "{1} skill", "{1} skills", CountWords.number(skills.count)) // words: draft
        return [webPart, serverPart, skillPart].compactMap { $0 }.joined(separator: ", ")
    }
}

/// Actions allowed on the current device and connection state.
struct ToolsCapabilities: Equatable, Sendable {
    let canToggleWeb: Bool
    let canEditRemoteHTTPSServer: Bool
    let canSaveHeaderSecret: Bool
    let canAddStdioServer: Bool
    let canEditStdioServer: Bool
    let canSaveEnvSecret: Bool
    let canSignInOAuth: Bool
    let canManageSkillFolders: Bool
    let canRevealSkillInFinder: Bool
    let macOnlyNote: String?

    static func forDevice(_ device: AgentInfo.Device, isReachable: Bool = true) -> ToolsCapabilities {
        guard isReachable else {
            return ToolsCapabilities(
                canToggleWeb: false,
                canEditRemoteHTTPSServer: false,
                canSaveHeaderSecret: false,
                canAddStdioServer: false,
                canEditStdioServer: false,
                canSaveEnvSecret: false,
                canSignInOAuth: false,
                canManageSkillFolders: false,
                canRevealSkillInFinder: false,
                macOnlyNote: nil
            )
        }
        let isMac = device == .mac
        return ToolsCapabilities(
            canToggleWeb: true,
            canEditRemoteHTTPSServer: true,
            canSaveHeaderSecret: true,
            canAddStdioServer: isMac,
            canEditStdioServer: isMac,
            canSaveEnvSecret: isMac,
            canSignInOAuth: isMac,
            canManageSkillFolders: isMac,
            canRevealSkillInFinder: isMac,
            macOnlyNote: isMac ? nil : Copy.Screen.labelFinishOnYourMac // words: draft
        )
    }

    func canSignIn(_ server: ToolServer, on device: AgentInfo.Device) -> Bool {
        canSignInOAuth && server.authKind == .oauth && server.signInOn.contains(device.rawValue)
    }

    func canSaveSecret(for server: ToolServer) -> Bool {
        switch server.transport {
        case .http: return canSaveHeaderSecret
        case .stdio: return canSaveEnvSecret
        case .unknown: return false
        }
    }

    func canEdit(_ server: ToolServer) -> Bool {
        switch server.transport {
        case .http: return canEditRemoteHTTPSServer
        case .stdio: return canEditStdioServer
        case .unknown: return false
        }
    }

    /// Phones can only add remote HTTPS servers; the Mac also accepts loopback HTTP dev servers.
    static func isAllowedServerURL(_ raw: String, on device: AgentInfo.Device) -> Bool {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              let rawHost = url.host?.lowercased(),
              !rawHost.isEmpty else {
            return false
        }
        var host = rawHost.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        while host.hasSuffix(".") {
            host.removeLast()
        }
        guard !host.isEmpty else { return false }
        if scheme == "https" {
            return !isDisallowedRemoteHost(host)
        }
        guard device == .mac, scheme == "http" else { return false }
        return host == "127.0.0.1" || host == "localhost" || host == "::1"
    }

    private static func isDisallowedRemoteHost(_ host: String) -> Bool {
        if host == "localhost" || host.hasSuffix(".localhost") || host == "local" || host.hasSuffix(".local") {
            return true
        }
        let cleanHost = host.firstIndex(of: "%").map { String(host[..<$0]) } ?? host
        var addr4 = in_addr()
        if inet_aton(cleanHost, &addr4) == 1 {
            let ip = UInt32(bigEndian: addr4.s_addr)
            return isDisallowedIPv4(
                UInt8((ip >> 24) & 0xFF),
                UInt8((ip >> 16) & 0xFF),
                UInt8((ip >> 8) & 0xFF),
                UInt8(ip & 0xFF)
            )
        }
        var addr6 = in6_addr()
        if inet_pton(AF_INET6, cleanHost, &addr6) == 1 {
            return withUnsafeBytes(of: &addr6) { bytes in
                if bytes.prefix(15).allSatisfy({ $0 == 0 }) && (bytes[15] == 0 || bytes[15] == 1) {
                    return true
                }
                if bytes.prefix(10).allSatisfy({ $0 == 0 }) && bytes[10] == 0xFF && bytes[11] == 0xFF {
                    return isDisallowedIPv4(bytes[12], bytes[13], bytes[14], bytes[15])
                }
                if (bytes[0] & 0xFE) == 0xFC { return true }
                if bytes[0] == 0xFE && (bytes[1] & 0xC0) == 0x80 { return true }
                if bytes[0] == 0xFF { return true }
                return false
            }
        }
        return false
    }

    private static func isDisallowedIPv4(_ b0: UInt8, _ b1: UInt8, _ b2: UInt8, _ b3: UInt8) -> Bool {
        if b0 == 0 || b0 == 10 || b0 == 127 { return true }
        if b0 == 169 && b1 == 254 { return true }
        if b0 == 172 && (b1 & 0xF0) == 16 { return true }
        if b0 == 192 && b1 == 168 { return true }
        if b0 >= 224 { return true }
        return false
    }
}

/// Pure sorting, filtering, slicing, and count rules for Tools lists.
enum ToolsList {
    static let rowCap = 8
    static let searchThreshold = 6

    struct Slice<Item: Equatable & Sendable>: Equatable, Sendable {
        let items: [Item]
        let total: Int
        let hiddenCount: Int
        let showsToggle: Bool
        let toggleTitle: String?
    }

    static func showsSearch(in snapshot: ToolsSnapshot, on device: AgentInfo.Device) -> Bool {
        device == .mac || (snapshot.servers.count + snapshot.skills.count) > searchThreshold
    }

    static func sortServers(_ servers: [ToolServer]) -> [ToolServer] {
        servers.sorted { lhs, rhs in
            let leftRank = serverRank(lhs)
            let rightRank = serverRank(rhs)
            if leftRank != rightRank { return leftRank < rightRank }
            let order = lhs.name.localizedCaseInsensitiveCompare(rhs.name)
            if order != .orderedSame { return order == .orderedAscending }
            return lhs.id < rhs.id
        }
    }

    private static func serverRank(_ server: ToolServer) -> Int {
        switch server.state {
        case .failed, .signInNeeded, .tooManyTools:
            return 0
        case .connecting, .signingIn:
            return 1
        case .ready:
            return (server.tooManyTools || server.schemaChangedCount > 0) ? 0 : 2
        case .off, .stopped, .unknown:
            return 3
        }
    }

    static func sortSkills(_ skills: [ToolSkill]) -> [ToolSkill] {
        skills.sorted { lhs, rhs in
            if lhs.isMuted != rhs.isMuted { return !lhs.isMuted }
            let leftProject = lhs.scope == .project ? 0 : 1
            let rightProject = rhs.scope == .project ? 0 : 1
            if leftProject != rightProject { return leftProject < rightProject }
            let order = lhs.name.localizedCaseInsensitiveCompare(rhs.name)
            if order != .orderedSame { return order == .orderedAscending }
            return lhs.id < rhs.id
        }
    }

    static func filterServers(_ servers: [ToolServer], query: String) -> [ToolServer] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let sorted = sortServers(servers)
        guard !needle.isEmpty else { return sorted }
        return sorted.filter { server in
            [server.name, server.id, server.url ?? "", server.command ?? ""]
                .contains { $0.localizedStandardContains(needle) }
                || server.projects.contains { PathWords.name($0).localizedStandardContains(needle) }
        }
    }

    static func filterSkills(_ skills: [ToolSkill], query: String) -> [ToolSkill] {
        let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
        let sorted = sortSkills(skills)
        guard !needle.isEmpty else { return sorted }
        return sorted.filter { skill in
            [skill.name, skill.description, skill.source.label, skill.path]
                .contains { $0.localizedStandardContains(needle) }
        }
    }

    static func slice<Item: Equatable & Sendable>(
        _ items: [Item],
        isSearching: Bool,
        isExpanded: Bool,
        cap: Int = rowCap
    ) -> Slice<Item> {
        let total = items.count
        guard !isSearching, total > cap else {
            return Slice(items: items, total: total, hiddenCount: 0, showsToggle: false, toggleTitle: nil)
        }
        if isExpanded {
            return Slice(
                items: items,
                total: total,
                hiddenCount: 0,
                showsToggle: true,
                toggleTitle: Copy.Screen.labelShowFewer // words: draft
            )
        }
        return Slice(
            items: Array(items.prefix(cap)),
            total: total,
            hiddenCount: total - cap,
            showsToggle: true,
            toggleTitle: Copy.Screen.labelShowAll2("\(CountWords.number(total))") // words: draft
        )
    }

    static func serversTrailing(_ servers: [ToolServer]) -> String? {
        guard !servers.isEmpty else { return nil }
        var active = 0
        var attention = 0
        var signIn = 0
        var failed = 0
        var connecting = 0
        var signingIn = 0
        var unknown = 0
        var off = 0

        for server in servers {
            switch server.state {
            case .ready:
                if server.tooManyTools || server.schemaChangedCount > 0 {
                    attention += 1
                } else {
                    active += 1
                }
            case .tooManyTools:
                attention += 1
            case .signInNeeded:
                signIn += 1
            case .failed:
                failed += 1
            case .connecting:
                connecting += 1
            case .signingIn:
                signingIn += 1
            case .unknown:
                unknown += 1
            case .off, .stopped:
                off += 1
            }
        }

        var parts: [String] = []
        if active > 0 { parts.append(Copy.Screen.labelActive("\(CountWords.number(active))")) } // words: draft
        if attention > 0 {
            parts.append(Copy.Screen.labelAttention(attention, "\(CountWords.number(attention))")) // words: draft
        }
        if signIn > 0 {
            parts.append(Copy.Screen.labelSignIn(signIn, "\(CountWords.number(signIn))")) // words: draft
        }
        if failed > 0 { parts.append(Copy.Screen.labelFailed2("\(CountWords.number(failed))")) } // words: draft
        if connecting > 0 { parts.append(Copy.Screen.labelConnecting2("\(CountWords.number(connecting))")) } // words: draft
        if signingIn > 0 { parts.append(Copy.Screen.labelWaitingForSignIn2("\(CountWords.number(signingIn))")) } // words: draft
        if unknown > 0 { parts.append(Copy.Screen.labelUnknown2("\(CountWords.number(unknown))")) } // words: draft
        if parts.isEmpty, off > 0 { parts.append(Copy.Screen.labelOff2("\(CountWords.number(off))")) } // words: draft
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }

    static func skillsTrailing(_ skills: [ToolSkill]) -> String? {
        guard !skills.isEmpty else { return nil }
        let on = skills.filter(\.isActive).count
        let hidden = skills.filter(\.isHidden).count
        var parts = [Copy.Screen.labelOn2("\(CountWords.number(on))")] // words: draft
        if hidden > 0 { parts.append(Copy.Screen.labelHidden("\(CountWords.number(hidden))")) } // words: draft
        return parts.joined(separator: ", ")
    }

    static func skillFoldersSummary(_ folders: [SkillFolder]) -> String? {
        let names = folders.map { folder in
            let trimmed = folder.name.trimmingCharacters(in: .whitespacesAndNewlines)
            return trimmed.isEmpty ? PathWords.short(folder.path) : trimmed
        }.filter { !$0.isEmpty }
        switch names.count {
        case 0: return nil
        case 1: return Copy.Screen.labelLookedIn("\(names[0])") // words: draft
        case 2: return Copy.Screen.labelLookedInAnd("\(names[0])", "\(names[1])") // words: draft
        default: return Copy.Screen.labelLookedInAndMore("\(names[0])", "\(names[1])", "\(CountWords.number(names.count - 2))") // words: draft
        }
    }
}

/// Complete view-free state for the Tools overview across all nine states in the contract.
struct ToolsOverview: Equatable, Sendable {
    enum PrimaryAction: Equatable, Sendable {
        case addServer(isFilled: Bool, isRemoteOnly: Bool)
        case tryAgain
    }

    enum SectionState: Equatable, Sendable {
        case unreachable
        case looking
        case empty
        case noMatch
        case list
    }

    let isReachable: Bool
    let isLooking: Bool
    let lookingLine: String?
    let cachedRowsDimmed: Bool
    let isReadOnly: Bool
    let topProblem: String?
    let showsSearch: Bool
    let servers: ToolsList.Slice<ToolServer>
    let skills: ToolsList.Slice<ToolSkill>
    let serversState: SectionState
    let skillsState: SectionState
    let serversTrailing: String?
    let skillsTrailing: String?
    let serversEmptyLine: String
    let skillsEmptyLine: String
    let skillFoldersLine: String?
    let primaryAction: PrimaryAction
    let showsAddFolder: Bool
    let capabilities: ToolsCapabilities
    let overviewTitleLineLimit: Int
    let detailTitleLineLimit: Int
    let stacksControls: Bool
    let addServerLineLimit: Int

    static func make(
        snapshot: ToolsSnapshot,
        query: String = "",
        serversExpanded: Bool = false,
        skillsExpanded: Bool = false,
        hasLoaded: Bool = true,
        isReachable: Bool = true,
        problem: String? = nil,
        device: AgentInfo.Device = .this,
        isAccessibilitySize: Bool = false
    ) -> ToolsOverview {
        let isSearching = !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        let isLooking = isReachable && (!hasLoaded || snapshot.isLooking)
        let hasCachedRows = !snapshot.servers.isEmpty || !snapshot.skills.isEmpty
        let filteredServers = ToolsList.filterServers(snapshot.servers, query: query)
        let filteredSkills = ToolsList.filterSkills(snapshot.skills, query: query)
        let serverSlice = ToolsList.slice(filteredServers, isSearching: isSearching, isExpanded: serversExpanded)
        let skillSlice = ToolsList.slice(filteredSkills, isSearching: isSearching, isExpanded: skillsExpanded)
        let trimmedProblem = problem?.trimmingCharacters(in: .whitespacesAndNewlines)

        let serversState = sectionState(
            allCount: snapshot.servers.count,
            filteredCount: filteredServers.count,
            isReachable: isReachable,
            isLooking: isLooking,
            isSearching: isSearching
        )
        let skillsState = sectionState(
            allCount: snapshot.skills.count,
            filteredCount: filteredSkills.count,
            isReachable: isReachable,
            isLooking: isLooking,
            isSearching: isSearching
        )

        let primaryAction: PrimaryAction = isReachable
            ? .addServer(isFilled: hasLoaded, isRemoteOnly: device == .phone)
            : .tryAgain

        return ToolsOverview(
            isReachable: isReachable,
            isLooking: isLooking,
            lookingLine: isLooking ? Copy.Screen.labelCheckingServersAndSkills : nil, // words: draft
            cachedRowsDimmed: !isReachable && hasCachedRows,
            isReadOnly: !isReachable,
            topProblem: (trimmedProblem?.isEmpty == false) ? trimmedProblem : nil,
            showsSearch: ToolsList.showsSearch(in: snapshot, on: device),
            servers: serverSlice,
            skills: skillSlice,
            serversState: serversState,
            skillsState: skillsState,
            serversTrailing: ToolsList.serversTrailing(snapshot.servers),
            skillsTrailing: ToolsList.skillsTrailing(snapshot.skills),
            serversEmptyLine: Copy.Screen.labelNoMcpServersAddedYet, // words: draft
            skillsEmptyLine: Copy.Screen.labelNoSkillsFoundAddAFolderOr, // words: draft
            skillFoldersLine: ToolsList.skillFoldersSummary(snapshot.skillFolders),
            primaryAction: primaryAction,
            showsAddFolder: isReachable && device == .mac,
            capabilities: .forDevice(device, isReachable: isReachable),
            overviewTitleLineLimit: 1,
            detailTitleLineLimit: 3,
            stacksControls: isAccessibilitySize,
            addServerLineLimit: 3
        )
    }

    private static func sectionState(
        allCount: Int,
        filteredCount: Int,
        isReachable: Bool,
        isLooking: Bool,
        isSearching: Bool
    ) -> SectionState {
        if filteredCount > 0 { return .list }
        if allCount > 0, isSearching { return .noMatch }
        if !isReachable { return .unreachable }
        if isLooking { return .looking }
        return .empty
    }
}

/// Formatting helpers for taint notices and long approval lines.
enum ToolsText {
    /// Draft caveat shown only for external agents whose in-flight commands cannot be revoked.
    static var outsideReadExternalNote: String { Copy.Screen.labelCommandsAlreadyStartedByThisAgentMay } // words: draft

    /// Extracts the host for URLs so taint notices stay short and keep the origin first.
    static func hostOf(_ source: String) -> String {
        let trimmed = source.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              scheme == "http" || scheme == "https",
              let host = url.host,
              !host.isEmpty else {
            return trimmed
        }
        return host.lowercased()
    }

    /// Cuts `text` to fit strictly within `limit` characters, ending at a word boundary when useful.
    static func cutFitting(_ text: String, to limit: Int) -> String {
        guard limit > 0 else { return "" }
        guard text.count > limit else { return text }
        guard limit > 1 else { return "…" }
        let candidate = text.cut(to: limit - 1)
        if candidate.count <= limit { return candidate }
        return String(text.prefix(limit - 1)) + "…"
    }

    /// Cuts the middle of `text` so the start and registrable domain tail stay visible.
    static func cutMiddle(_ text: String, to limit: Int) -> String {
        guard limit > 0 else { return "" }
        guard text.count > limit else { return text }
        guard limit > 1 else { return "…" }
        let remaining = limit - 1
        let headCount = remaining / 3
        let tailCount = remaining - headCount
        if headCount == 0 {
            return "…" + String(text.suffix(tailCount))
        }
        return String(text.prefix(headCount)) + "…" + String(text.suffix(tailCount))
    }

    private static func lowercasedAction(_ action: String) -> String {
        guard let first = action.first, first.isUppercase else { return action }
        let firstWord = action.prefix { !$0.isWhitespace }
        guard !firstWord.dropFirst().contains(where: \.isUppercase) else { return action }
        return first.lowercased() + String(action.dropFirst())
    }

    /// Cuts tainted approval lines to 60 chars while keeping the domain tail and action visible.
    static func taintedApprovalLine(source: String, action: String, limit: Int = 60) -> String {
        guard limit > 0 else { return "" }
        let cleanAction = action.trimmingCharacters(in: .whitespacesAndNewlines)
        let host = hostOf(source)
        guard !host.isEmpty else { return cutFitting(cleanAction, to: limit) }

        let head = Copy.Screen.labelAfterReading // words: draft
        guard !cleanAction.isEmpty else {
            let hostBudget = limit - head.count
            guard hostBudget > 0 else { return cutFitting(head + host, to: limit) }
            return head + cutMiddle(host, to: hostBudget)
        }

        let lowerAction = lowercasedAction(cleanAction)
        let sep = ": "
        let contentBudget = limit - head.count - sep.count
        guard contentBudget >= 2 else {
            return cutFitting(head + host + sep + lowerAction, to: limit)
        }

        let minAction = min(lowerAction.count, max(1, contentBudget / 2))
        let maxHost = max(1, contentBudget - minAction)
        let shortHost = cutMiddle(host, to: maxHost)
        let prefix = "\(head)\(shortHost)\(sep)"
        let actionBudget = max(0, limit - prefix.count)
        let result = actionBudget > 0 ? prefix + cutFitting(lowerAction, to: actionBudget) : String(prefix.prefix(limit))
        return result.count <= limit ? result : String(result.prefix(limit))
    }

    /// Banner sentence shown when `work.outsideRead` is non-empty (shared with `s4`).
    static func outsideReadNotice(for work: Work) -> String? {
        let sources = work.outsideRead.map(hostOf).filter { !$0.isEmpty }
        guard let first = sources.first else { return nil }
        let shortFirst = cutFitting(first, to: 40)
        let uniqueRest = Set(sources.dropFirst()).subtracting([first]).count
        if uniqueRest == 0 {
            return Copy.Screen.labelReadOutsideTextFromCommandsAndSends("\(shortFirst)") // words: draft
        }
        return Copy.Screen.labelReadOutsideTextFromAndMoreCommands("\(shortFirst)", "\(CountWords.number(uniqueRest))") // words: draft
    }
}
