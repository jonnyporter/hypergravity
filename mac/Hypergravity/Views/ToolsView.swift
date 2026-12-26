import AppKit
import Observation
import SwiftUI

// MARK: - Selection and form helpers

/// Tracks keyboard selection across the visible server and skill rows.
enum ToolsListSelection {
    enum Item: Equatable, Hashable, Sendable {
        case server(String)
        case skill(String)
    }

    static func items(in overview: ToolsOverview) -> [Item] {
        overview.servers.items.map { .server($0.id) } + overview.skills.items.map { .skill($0.id) }
    }

    static func move(_ current: Item?, delta: Int, in items: [Item]) -> Item? {
        guard !items.isEmpty else { return nil }
        guard let current, let index = items.firstIndex(of: current) else {
            return delta >= 0 ? items.first : items.last
        }
        let next = min(max(index + delta, 0), items.count - 1)
        return items[next]
    }
}

/// Pure validation and payload construction for the Web provider and domain sheet.
struct ToolsWebFormState: Equatable, Sendable {
    let initial: ToolsWeb
    var provider: ToolsWeb.Provider
    var customURL: String
    var allowedDomainsText: String
    var blockedDomainsText: String

    init(_ web: ToolsWeb) {
        initial = web
        provider = web.provider == .custom ? .custom : .duckDuckGo
        customURL = web.customURL ?? ""
        allowedDomainsText = web.allowedDomains.joined(separator: "\n")
        blockedDomainsText = web.blockedDomains.joined(separator: "\n")
    }

    var effectiveCustomURL: String? {
        guard provider == .custom else { return nil }
        let trimmed = customURL.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? nil : trimmed
    }

    var showsOriginChangeWarning: Bool {
        guard initial.hasSecret else { return false }
        return ToolsWeb.originChanged(from: initial.customURL, to: effectiveCustomURL)
    }

    static func parseList(_ raw: String) -> [String] {
        var seen: Set<String> = []
        var items: [String] = []
        let parts = raw.split { $0 == "\n" || $0 == "," || $0 == "\r" }
        for part in parts {
            let trimmed = part.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed.lowercased()).inserted else { continue }
            items.append(trimmed)
        }
        return items
    }

    func validate() -> String? {
        if provider == .custom {
            guard let url = effectiveCustomURL,
                  ToolsCapabilities.isAllowedServerURL(url, on: .mac) else {
                return Copy.Tools.invalidURL
            }
        }
        return nil
    }

    func makeUpdate() -> ToolsWebUpdate {
        let shouldClearURL = provider != .custom && initial.customURL != nil
        return ToolsWebUpdate(
            provider: provider,
            customURL: effectiveCustomURL,
            clearCustomURL: shouldClearURL,
            allowedDomains: Self.parseList(allowedDomainsText),
            blockedDomains: Self.parseList(blockedDomainsText)
        )
    }
}

/// Pure validation and payload construction for adding or editing an MCP server on Mac.
struct ToolServerFormState: Equatable, Sendable {
    var name: String = ""
    var transport: ToolServer.Transport = .http
    var url: String = ""
    var command: String = ""
    var argsText: String = ""
    var envKeysText: String = ""
    var authKind: ToolServer.AuthKind = .none
    var headerName: String = ""
    var scope: ToolScope = .global
    var projectPath: String = ""
    /// Additional project folders beyond the primary editable path so updates never drop them.
    var extraProjects: [String] = []
    var timeoutText: String = "30"

    init() {}

    init(server: ToolServer) {
        name = server.name
        transport = server.transport == .stdio ? .stdio : .http
        url = server.url ?? ""
        command = server.command ?? ""
        argsText = Self.formatArgs(server.args)
        envKeysText = server.envKeys.joined(separator: "\n")
        authKind = server.authKind == .unknown ? .none : server.authKind
        headerName = server.headerName ?? ""
        scope = server.scope == .project ? .project : .global
        projectPath = server.projects.first ?? ""
        extraProjects = Array(server.projects.dropFirst())
        timeoutText = String(server.timeoutSeconds)
    }

    /// Quotes and escapes arguments so `tokenizeArgs(formatArgs(args)) == args` for all strings.
    static func formatArgs(_ args: [String]) -> String {
        args.map { arg in
            if arg.isEmpty { return "\"\"" }
            let needsQuotes = arg.contains { $0.isWhitespace || $0 == "\"" || $0 == "'" || $0 == "\\" }
            guard needsQuotes else { return arg }
            var escaped = ""
            escaped.reserveCapacity(arg.count + 2)
            for ch in arg {
                if ch == "\\" || ch == "\"" {
                    escaped.append("\\")
                }
                escaped.append(ch)
            }
            return "\"\(escaped)\""
        }
        .joined(separator: " ")
    }

    var resolvedProjects: [String] {
        guard scope == .project else { return [] }
        var seen: Set<String> = []
        var result: [String] = []
        let primary = projectPath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !primary.isEmpty, seen.insert(primary).inserted {
            result.append(primary)
        }
        for path in extraProjects {
            let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty, seen.insert(trimmed).inserted {
                result.append(trimmed)
            }
        }
        return result
    }

    static func tokenizeArgs(_ raw: String) -> [String] {
        var result: [String] = []
        var current = ""
        var quote: Character?
        var escaping = false
        var hasToken = false

        for ch in raw {
            if escaping {
                current.append(ch)
                escaping = false
                hasToken = true
                continue
            }
            if ch == "\\" && quote != "'" {
                escaping = true
                hasToken = true
                continue
            }
            if let open = quote {
                if ch == open {
                    quote = nil
                } else {
                    current.append(ch)
                }
                hasToken = true
                continue
            }
            if ch == "\"" || ch == "'" {
                quote = ch
                hasToken = true
                continue
            }
            if ch.isWhitespace {
                if hasToken {
                    result.append(current)
                    current = ""
                    hasToken = false
                }
                continue
            }
            current.append(ch)
            hasToken = true
        }
        if hasToken {
            result.append(current)
        }
        return result
    }

    static func parseEnvKeys(_ raw: String) -> [String] {
        var seen: Set<String> = []
        var keys: [String] = []
        let parts = raw.split { $0 == "\n" || $0 == "," || $0 == "\r" }
        for part in parts {
            let trimmed = part.trimmingCharacters(in: .whitespacesAndNewlines)
            guard !trimmed.isEmpty, seen.insert(trimmed).inserted else { continue }
            keys.append(trimmed)
        }
        return keys
    }

    func parsedTimeout() -> Int? {
        let trimmed = timeoutText.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let value = Int(trimmed), (5...120).contains(value) else { return nil }
        return value
    }

    func validate() -> String? {
        if name.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
            return Copy.Tools.nameRequired
        }
        if transport == .http {
            let trimmedURL = url.trimmingCharacters(in: .whitespacesAndNewlines)
            guard ToolsCapabilities.isAllowedServerURL(trimmedURL, on: .mac) else {
                return Copy.Tools.invalidURL
            }
            if authKind == .header && headerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return Copy.Tools.headerNameRequired
            }
        } else {
            if command.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                return Copy.Tools.commandRequired
            }
        }
        if scope == .project && resolvedProjects.isEmpty {
            return Copy.Tools.projectRequired
        }
        if parsedTimeout() == nil {
            return Copy.Tools.invalidTimeout
        }
        return nil
    }

    func makeCreate() -> ToolServerCreate? {
        guard validate() == nil, let timeout = parsedTimeout() else { return nil }
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let projects = resolvedProjects
        if transport == .http {
            let trimmedHeader = headerName.trimmingCharacters(in: .whitespacesAndNewlines)
            return ToolServerCreate(
                name: trimmedName,
                transport: .http,
                url: url.trimmingCharacters(in: .whitespacesAndNewlines),
                headerName: authKind == .header ? trimmedHeader : nil,
                authKind: authKind,
                scope: scope,
                projects: projects,
                timeoutSeconds: timeout
            )
        }
        let args = Self.tokenizeArgs(argsText)
        let envKeys = Self.parseEnvKeys(envKeysText)
        return ToolServerCreate(
            name: trimmedName,
            transport: .stdio,
            command: command.trimmingCharacters(in: .whitespacesAndNewlines),
            args: args,
            envKeys: envKeys,
            authKind: envKeys.isEmpty ? ToolServer.AuthKind.none : .env,
            scope: scope,
            projects: projects,
            timeoutSeconds: timeout
        )
    }

    /// Encodes only fields that differ from `original` so unrelated edits never reset secrets or trust.
    func makeUpdate(against original: ToolServer) -> ToolServerUpdate? {
        guard validate() == nil, let timeout = parsedTimeout() else { return nil }
        let trimmedName = name.trimmingCharacters(in: .whitespacesAndNewlines)
        let nextName: String? = trimmedName != original.name ? trimmedName : nil
        let normalizedOriginalScope: ToolScope = original.scope == .project ? .project : .global
        let nextScope: ToolScope? = scope != normalizedOriginalScope ? scope : nil
        let projects = resolvedProjects
        let nextProjects: [String]? = projects != original.projects ? projects : nil
        let nextTimeout: Int? = timeout != original.timeoutSeconds ? timeout : nil
        let normalizedOriginalAuth: ToolServer.AuthKind = original.authKind == .unknown ? .none : original.authKind

        if transport == .http {
            let trimmedURL = url.trimmingCharacters(in: .whitespacesAndNewlines)
            let nextURL: String? = trimmedURL != (original.url ?? "") ? trimmedURL : nil
            let trimmedHeader = headerName.trimmingCharacters(in: .whitespacesAndNewlines)
            let wantedHeader: String? = authKind == .header ? trimmedHeader : nil
            let headerChanged = wantedHeader != original.headerName
            let nextHeader: String? = headerChanged ? wantedHeader : nil
            let clearsHeader = headerChanged && wantedHeader == nil && original.headerName != nil
            let nextAuth: ToolServer.AuthKind? = authKind != normalizedOriginalAuth ? authKind : nil
            guard nextName != nil || nextURL != nil || nextHeader != nil || clearsHeader
                    || nextAuth != nil || nextScope != nil || nextProjects != nil || nextTimeout != nil else {
                return nil
            }
            return ToolServerUpdate(
                name: nextName,
                url: nextURL,
                headerName: nextHeader,
                clearHeaderName: clearsHeader,
                authKind: nextAuth,
                scope: nextScope,
                projects: nextProjects,
                timeoutSeconds: nextTimeout
            )
        }
        let trimmedCommand = command.trimmingCharacters(in: .whitespacesAndNewlines)
        let nextCommand: String? = trimmedCommand != (original.command ?? "") ? trimmedCommand : nil
        let parsedArgs = Self.tokenizeArgs(argsText)
        let nextArgs: [String]? = parsedArgs != original.args ? parsedArgs : nil
        let parsedEnvKeys = Self.parseEnvKeys(envKeysText)
        let nextEnvKeys: [String]? = parsedEnvKeys != original.envKeys ? parsedEnvKeys : nil
        let wantedAuth: ToolServer.AuthKind = parsedEnvKeys.isEmpty ? .none : .env
        let nextAuth: ToolServer.AuthKind? = (nextEnvKeys != nil && wantedAuth != normalizedOriginalAuth) ? wantedAuth : nil
        guard nextName != nil || nextCommand != nil || nextArgs != nil || nextEnvKeys != nil
                || nextAuth != nil || nextScope != nil || nextProjects != nil || nextTimeout != nil else {
            return nil
        }
        return ToolServerUpdate(
            name: nextName,
            command: nextCommand,
            args: nextArgs,
            envKeys: nextEnvKeys,
            authKind: nextAuth,
            scope: nextScope,
            projects: nextProjects,
            timeoutSeconds: nextTimeout
        )
    }

    /// Merges server-added env key names into both form and baseline so saving unrelated edits
    /// never drops a newly stored secret, without restoring keys the user removed from `form`.
    static func mergingNewEnvKeys(
        into form: inout ToolServerFormState,
        synced: inout ToolServerFormState,
        serverKeys: [String]
    ) {
        let known = Set(parseEnvKeys(synced.envKeysText))
        let added = serverKeys.filter { !$0.isEmpty && !known.contains($0) }
        guard !added.isEmpty else { return }

        var syncedKeys = parseEnvKeys(synced.envKeysText)
        for key in added where !syncedKeys.contains(key) {
            syncedKeys.append(key)
        }
        synced.envKeysText = syncedKeys.joined(separator: "\n")

        var formKeys = parseEnvKeys(form.envKeysText)
        for key in added where !formKeys.contains(key) {
            formKeys.append(key)
        }
        form.envKeysText = formKeys.joined(separator: "\n")
    }
}

/// Validates a secret header or environment variable name before clearing the pasted value.
enum ToolServerSecretValidation {
    static func validate(transport: ToolServer.Transport, name: String, value: String) -> String? {
        guard !value.isEmpty else { return nil }
        let trimmed = name.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else {
            return transport == .stdio ? Copy.Tools.envKeyRequired : Copy.Tools.headerNameRequired
        }
        return nil
    }
}

/// Preserves extra project paths when editing a skill's scope and emits only changed fields.
struct SkillScopeDraft: Equatable, Sendable {
    var scope: ToolScope
    var projectPath: String
    var extraProjects: [String]

    init(skill: ToolSkill) {
        scope = skill.scope == .project ? .project : .global
        projectPath = skill.projects.first ?? ""
        extraProjects = Array(skill.projects.dropFirst())
    }

    var resolvedProjects: [String] {
        guard scope == .project else { return [] }
        var seen: Set<String> = []
        var result: [String] = []
        let primary = projectPath.trimmingCharacters(in: .whitespacesAndNewlines)
        if !primary.isEmpty, seen.insert(primary).inserted {
            result.append(primary)
        }
        for path in extraProjects {
            let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
            if !trimmed.isEmpty, seen.insert(trimmed).inserted {
                result.append(trimmed)
            }
        }
        return result
    }

    var canSave: Bool {
        scope != .project || !resolvedProjects.isEmpty
    }

    func makeUpdate(against original: ToolSkill) -> ToolSkillUpdate? {
        guard canSave else { return nil }
        let normalizedOriginalScope: ToolScope = original.scope == .project ? .project : .global
        let nextScope: ToolScope? = scope != normalizedOriginalScope ? scope : nil
        let projects = resolvedProjects
        let nextProjects: [String]? = projects != original.projects ? projects : nil
        guard nextScope != nil || nextProjects != nil else { return nil }
        return ToolSkillUpdate(scope: nextScope, projects: nextProjects)
    }
}

/// Formats tainted approval lines so truncated code spans never leave unmatched backticks.
enum ApprovalTaintText {
    static func line(source: String, action: String) -> String {
        let raw = ToolsText.taintedApprovalLine(source: source, action: action)
        let tickCount = raw.reduce(0) { $0 + ($1 == "`" ? 1 : 0) }
        guard tickCount % 2 == 1, let last = raw.lastIndex(of: "`") else { return raw }
        var balanced = raw
        balanced.remove(at: last)
        return balanced
    }
}

/// Carries out `POST /api/sessions/{id}/reset-care` while keeping older helpers safe.
enum ResetCareRunner {
    enum Outcome: Equatable, Sendable {
        case cleared(Work?)
        case unsupported(String)
        case failed(String)
    }

    static func run(sessionID: String, helper: any ToolsHelper) async -> Outcome {
        do {
            let work = try await helper.resetCare(sessionID: sessionID)
            return .cleared(work)
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            return .unsupported(Copy.Tools.updateMac)
        } catch {
            if error.isCancellation { return .failed("") }
            return .failed(MacToolsStore.errorMessage(error))
        }
    }
}

// MARK: - Observable store

/// Holds Tools snapshot, detail caches, polling, and mutations over `ToolsHelper`.
@MainActor
@Observable
final class MacToolsStore {
    private enum TimeoutFailure: Error { case timedOut }

    private(set) var snapshot: ToolsSnapshot?
    private(set) var hasLoaded = false
    private(set) var isSupported = true
    private(set) var isLoading = false
    private(set) var isReachable = true
    private(set) var problem: String?

    private(set) var serverDetails: [String: ToolServer] = [:]
    private(set) var loadedServerDetails: Set<String> = []
    private(set) var serverProblems: [String: String] = [:]
    private(set) var serverMissing: Set<String> = []
    private(set) var isSavingServer: Set<String> = []
    private(set) var isCreatingServer = false

    private(set) var skillDetails: [String: ToolSkill] = [:]
    private(set) var loadedSkillDetails: Set<String> = []
    private(set) var skillProblems: [String: String] = [:]
    private(set) var skillMissing: Set<String> = []
    private(set) var isSavingSkill: Set<String> = []

    private(set) var isSavingWeb = false
    private(set) var isAddingFolder = false
    private(set) var removingFolders: Set<String> = []

    var query = ""
    var serversExpanded = false
    var skillsExpanded = false
    var selectedItem: ToolsListSelection.Item?

    @ObservationIgnored private var helper: (any ToolsHelper)?
    @ObservationIgnored private var helperID: ObjectIdentifier?
    @ObservationIgnored private var lastConnectionGeneration: Int?
    @ObservationIgnored private var storeEpoch: UInt64 = 0
    @ObservationIgnored private var loadGeneration: UInt64 = 0
    @ObservationIgnored private var serverDetailGeneration: [String: UInt64] = [:]
    @ObservationIgnored private var skillDetailGeneration: [String: UInt64] = [:]
    @ObservationIgnored private var pollGeneration: UInt64 = 0
    @ObservationIgnored private var pollTask: Task<Void, Never>?
    @ObservationIgnored private var watcherCount = 0
    @ObservationIgnored private let pollInterval: Duration
    @ObservationIgnored var openSignInURL: (URL) -> Void = { Outside.open($0) }

    init(
        helper: (any ToolsHelper)? = nil,
        isReachable: Bool = true,
        pollInterval: Duration = .seconds(2)
    ) {
        self.helper = helper
        self.helperID = helper.map { ObjectIdentifier($0) }
        self.isReachable = isReachable
        self.pollInterval = pollInterval
    }

    /// True only once `GET /api/tools` succeeded, hiding the `This Mac` row on older helpers.
    var showsOverviewRow: Bool { isSupported && snapshot != nil }

    func overview(isAccessibilitySize: Bool = false) -> ToolsOverview {
        ToolsOverview.make(
            snapshot: snapshot ?? ToolsSnapshot(),
            query: query,
            serversExpanded: serversExpanded,
            skillsExpanded: skillsExpanded,
            hasLoaded: hasLoaded,
            isReachable: isReachable,
            problem: problem,
            device: .mac,
            isAccessibilitySize: isAccessibilitySize
        )
    }

    func dismissProblem() { problem = nil }
    func dismissServerProblem(id: String) { serverProblems.removeValue(forKey: id) }
    func dismissSkillProblem(id: String) { skillProblems.removeValue(forKey: id) }

    func server(id: String) -> ToolServer? {
        serverDetails[id] ?? snapshot?.servers.first { $0.id == id }
    }

    func skill(id: String) -> ToolSkill? {
        skillDetails[id] ?? snapshot?.skills.first { $0.id == id }
    }

    func attach(helper: (any ToolsHelper)?, isConnected: Bool, connectionGeneration: Int? = nil) {
        let nextID = helper.map { ObjectIdentifier($0) }
        let generationChanged = connectionGeneration != nil && connectionGeneration != lastConnectionGeneration
        if nextID != helperID || generationChanged {
            self.helper = helper
            helperID = nextID
            lastConnectionGeneration = connectionGeneration
            resetForReconnect()
        }
        isReachable = isConnected && helper != nil
        if !isReachable { stopPolling() }
    }

    func syncAndLoad(helper: (any ToolsHelper)?, isConnected: Bool, connectionGeneration: Int? = nil) async {
        attach(helper: helper, isConnected: isConnected, connectionGeneration: connectionGeneration)
        guard isReachable else { return }
        await loadSnapshot()
    }

    func resetForReconnect() {
        storeEpoch &+= 1
        loadGeneration &+= 1
        serverDetailGeneration = [:]
        skillDetailGeneration = [:]
        stopPolling()
        snapshot = nil
        hasLoaded = false
        isSupported = true
        isLoading = false
        problem = nil
        serverDetails = [:]
        loadedServerDetails = []
        serverProblems = [:]
        serverMissing = []
        isSavingServer = []
        isCreatingServer = false
        skillDetails = [:]
        loadedSkillDetails = []
        skillProblems = [:]
        skillMissing = []
        isSavingSkill = []
        isSavingWeb = false
        isAddingFolder = false
        removingFolders = []
    }

    func startWatching() {
        watcherCount += 1
        updatePolling()
    }

    func stopWatching() {
        watcherCount = max(0, watcherCount - 1)
        if watcherCount == 0 {
            stopPolling()
        }
    }

    // MARK: - Loading

    func loadSnapshot(project: String? = nil) async {
        guard let helper, isReachable else { return }
        let epoch = storeEpoch
        loadGeneration &+= 1
        let generation = loadGeneration
        isLoading = true
        defer {
            if storeEpoch == epoch && generation == loadGeneration { isLoading = false }
        }
        do {
            let result = try await helper.fetchToolsStatus(project: project)
            guard storeEpoch == epoch, generation == loadGeneration, !Task.isCancelled else { return }
            if !result.isSupported {
                isSupported = false
                snapshot = nil
                hasLoaded = true
                problem = nil
                stopPolling()
                return
            }
            guard let fresh = result.snapshot else { return }
            isSupported = true
            isReachable = true
            snapshot = fresh
            hasLoaded = true
            problem = nil
            mergeSkillSummariesIntoDetails(fresh.skills)
            let refreshServerIDs = mergeServerSummariesIntoDetails(fresh.servers)
            updatePolling()
            if storeEpoch == epoch && generation == loadGeneration { isLoading = false }
            for serverID in refreshServerIDs {
                guard storeEpoch == epoch, !Task.isCancelled else { break }
                await loadServerDetail(id: serverID)
            }
        } catch let error as APIError where error.statusCode == 405 {
            guard storeEpoch == epoch, generation == loadGeneration else { return }
            isSupported = false
            snapshot = nil
            hasLoaded = true
            problem = nil
            stopPolling()
        } catch {
            guard storeEpoch == epoch, generation == loadGeneration, !error.isCancellation else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            } else {
                problem = Self.errorMessage(error)
            }
        }
    }

    func loadServerDetail(id: String) async {
        guard let helper, isReachable, isSupported else { return }
        let epoch = storeEpoch
        let generation = bumpServerDetailGeneration(for: id)
        serverMissing.remove(id)
        serverProblems.removeValue(forKey: id)
        do {
            let detail = try await helper.fetchToolServer(id: id)
            guard storeEpoch == epoch, serverDetailGeneration[id] == generation, !Task.isCancelled else { return }
            applyServer(detail, isFullDetail: true)
        } catch let error as APIError where error.statusCode == 404 {
            guard storeEpoch == epoch, serverDetailGeneration[id] == generation, !Task.isCancelled else { return }
            if snapshot == nil && error.isMissingRoute {
                isSupported = false
                hasLoaded = true
            } else {
                serverMissing.insert(id)
            }
        } catch let error as APIError where error.statusCode == 405 {
            guard storeEpoch == epoch, serverDetailGeneration[id] == generation, !Task.isCancelled else { return }
            isSupported = false
            hasLoaded = true
        } catch {
            guard storeEpoch == epoch, serverDetailGeneration[id] == generation, !error.isCancellation else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            serverProblems[id] = Self.errorMessage(error)
        }
    }

    func loadSkillDetail(id: String) async {
        guard let helper, isReachable, isSupported else { return }
        let epoch = storeEpoch
        let generation = bumpSkillDetailGeneration(for: id)
        skillMissing.remove(id)
        skillProblems.removeValue(forKey: id)
        do {
            let detail = try await helper.fetchToolSkill(id: id)
            guard storeEpoch == epoch, skillDetailGeneration[id] == generation, !Task.isCancelled else { return }
            applySkill(detail, isFullDetail: true)
        } catch let error as APIError where error.statusCode == 404 {
            guard storeEpoch == epoch, skillDetailGeneration[id] == generation, !Task.isCancelled else { return }
            if snapshot == nil && error.isMissingRoute {
                isSupported = false
                hasLoaded = true
            } else {
                skillMissing.insert(id)
            }
        } catch let error as APIError where error.statusCode == 405 {
            guard storeEpoch == epoch, skillDetailGeneration[id] == generation, !Task.isCancelled else { return }
            isSupported = false
            hasLoaded = true
        } catch {
            guard storeEpoch == epoch, skillDetailGeneration[id] == generation, !error.isCancellation else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            skillProblems[id] = Self.errorMessage(error)
        }
    }

    // MARK: - Web

    func toggleWeb(_ enabled: Bool, timeout: Duration = .seconds(5)) async {
        guard let helper, isReachable, isSupported, !isSavingWeb, var current = snapshot else { return }
        let epoch = storeEpoch
        let previous = current.web.enabled
        current.web.enabled = enabled
        snapshot = current
        isSavingWeb = true
        problem = nil
        defer {
            if storeEpoch == epoch { isSavingWeb = false }
        }
        do {
            let updated = try await Self.runWithTimeout(timeout) {
                try await helper.updateWeb(ToolsWebUpdate(enabled: enabled))
            }
            guard storeEpoch == epoch else { return }
            if var latest = snapshot {
                latest.web = updated
                snapshot = latest
            }
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            guard storeEpoch == epoch else { return }
            revertWebEnabled(to: previous)
            problem = Copy.Tools.updateMac
        } catch {
            guard storeEpoch == epoch else { return }
            revertWebEnabled(to: previous)
            if !error.isCancellation {
                if Self.isUnreachableError(error) {
                    isReachable = false
                    stopPolling()
                }
                problem = Self.errorMessage(error)
            }
        }
    }

    func updateWebConfig(_ update: ToolsWebUpdate) async -> String? {
        guard let helper, isReachable, isSupported else { return Copy.Tools.updateMac }
        guard !isSavingWeb else { return Copy.Tools.webSaving }
        let epoch = storeEpoch
        isSavingWeb = true
        defer {
            if storeEpoch == epoch { isSavingWeb = false }
        }
        do {
            let updated = try await helper.updateWeb(update)
            guard storeEpoch == epoch else { return nil }
            if var latest = snapshot {
                latest.web = updated
                snapshot = latest
            }
            problem = nil
            return nil
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            guard storeEpoch == epoch else { return nil }
            return Copy.Tools.updateMac
        } catch {
            guard storeEpoch == epoch else { return nil }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            return Self.errorMessage(error)
        }
    }

    func saveWebSecret(_ key: String) async -> String? {
        guard let helper, isReachable, isSupported else { return Copy.Tools.updateMac }
        let trimmed = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        let epoch = storeEpoch
        do {
            let answer = try await helper.updateWebSecret(.save(trimmed))
            guard storeEpoch == epoch else { return nil }
            if var latest = snapshot {
                latest.web.hasSecret = answer.hasSecret
                snapshot = latest
            }
            return nil
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            guard storeEpoch == epoch else { return nil }
            return Copy.Tools.updateMac
        } catch {
            guard storeEpoch == epoch else { return nil }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            return Self.errorMessage(error, redacting: trimmed)
        }
    }

    func clearWebSecret() async -> String? {
        guard let helper, isReachable, isSupported else { return Copy.Tools.updateMac }
        let epoch = storeEpoch
        do {
            let answer = try await helper.updateWebSecret(.clear)
            guard storeEpoch == epoch else { return nil }
            if var latest = snapshot {
                latest.web.hasSecret = answer.hasSecret
                snapshot = latest
            }
            return nil
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            guard storeEpoch == epoch else { return nil }
            return Copy.Tools.updateMac
        } catch {
            guard storeEpoch == epoch else { return nil }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            return Self.errorMessage(error)
        }
    }

    // MARK: - MCP servers

    func createServer(_ request: ToolServerCreate) async -> (ToolServer?, String?) {
        guard let helper, isReachable, isSupported else { return (nil, Copy.Tools.updateMac) }
        guard !isCreatingServer else { return (nil, nil) }
        let epoch = storeEpoch
        isCreatingServer = true
        defer {
            if storeEpoch == epoch { isCreatingServer = false }
        }
        do {
            let created = try await helper.createToolServer(request)
            guard storeEpoch == epoch else { return (nil, nil) }
            applyServer(created, isFullDetail: true)
            problem = nil
            updatePolling()
            return (created, nil)
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            guard storeEpoch == epoch else { return (nil, nil) }
            return (nil, Copy.Tools.updateMac)
        } catch {
            guard storeEpoch == epoch else { return (nil, nil) }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            return (nil, Self.errorMessage(error))
        }
    }

    @discardableResult
    func updateServer(id: String, _ update: ToolServerUpdate) async -> String? {
        guard let helper, isReachable, isSupported else { return Copy.Tools.updateMac }
        guard isSavingServer.insert(id).inserted else { return nil }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        let previousDetail = serverDetails[id]
        let previousSummary = snapshot?.servers.first { $0.id == id }
        applyOptimisticServerUpdate(id: id, update)
        defer {
            if storeEpoch == epoch { isSavingServer.remove(id) }
        }
        do {
            let updated = try await helper.updateToolServer(id: id, update)
            guard storeEpoch == epoch else { return nil }
            applyServer(updated, isFullDetail: true)
            serverProblems.removeValue(forKey: id)
            updatePolling()
            return nil
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            guard storeEpoch == epoch else { return nil }
            revertServer(id: id, detail: previousDetail, summary: previousSummary)
            let message = Copy.Tools.updateMac
            serverProblems[id] = message
            return message
        } catch {
            guard storeEpoch == epoch else { return nil }
            revertServer(id: id, detail: previousDetail, summary: previousSummary)
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            let message = Self.errorMessage(error)
            serverProblems[id] = message
            return message
        }
    }

    func setToolTrust(serverID: String, toolName: String, mode: ToolTrust) async {
        await updateServer(id: serverID, ToolServerUpdate(toolPolicies: [toolName: ToolPolicyUpdate(mode: mode)]))
    }

    func stopServer(id: String) async {
        guard let helper, isReachable, isSupported else { return }
        guard isSavingServer.insert(id).inserted else { return }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        defer {
            if storeEpoch == epoch { isSavingServer.remove(id) }
        }
        do {
            let updated = try await helper.stopToolServer(id: id)
            guard storeEpoch == epoch else { return }
            applyServer(updated, isFullDetail: true)
            serverProblems.removeValue(forKey: id)
            updatePolling()
        } catch {
            guard storeEpoch == epoch else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            serverProblems[id] = Self.errorMessage(error)
        }
    }

    func retryServer(id: String) async {
        guard let helper, isReachable, isSupported else { return }
        guard isSavingServer.insert(id).inserted else { return }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        defer {
            if storeEpoch == epoch { isSavingServer.remove(id) }
        }
        do {
            let updated = try await helper.retryToolServer(id: id)
            guard storeEpoch == epoch else { return }
            applyServer(updated, isFullDetail: true)
            serverProblems.removeValue(forKey: id)
            updatePolling()
        } catch {
            guard storeEpoch == epoch else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            serverProblems[id] = Self.errorMessage(error)
        }
    }

    func removeServer(id: String) async -> Bool {
        guard let helper, isReachable, isSupported else { return false }
        guard isSavingServer.insert(id).inserted else { return false }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        defer {
            if storeEpoch == epoch { isSavingServer.remove(id) }
        }
        do {
            let answer = try await helper.deleteToolServer(id: id)
            guard storeEpoch == epoch else { return false }
            guard answer.deleted else {
                serverProblems[id] = Copy.Screen.labelCouldnTRemoveServer // words: draft
                return false
            }
            if var latest = snapshot {
                latest.servers.removeAll { $0.id == id }
                snapshot = latest
            }
            serverDetails.removeValue(forKey: id)
            loadedServerDetails.remove(id)
            serverProblems.removeValue(forKey: id)
            serverMissing.remove(id)
            if selectedItem == .server(id) { selectedItem = nil }
            updatePolling()
            return true
        } catch {
            guard storeEpoch == epoch else { return false }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            serverProblems[id] = Self.errorMessage(error)
            return false
        }
    }

    func saveServerHeaderSecret(id: String, header: String, value: String) async -> String? {
        guard let helper, isReachable, isSupported else { return Copy.Tools.updateMac }
        let trimmedHeader = header.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedHeader.isEmpty else { return Copy.Tools.headerNameRequired }
        guard !value.isEmpty else { return nil }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        do {
            let answer = try await helper.saveToolServerSecret(id: id, .header(trimmedHeader, value: value))
            guard storeEpoch == epoch else { return nil }
            applyServerSecret(id: id, hasSecret: answer.hasSecret, secretNames: answer.secretNames)
            serverProblems.removeValue(forKey: id)
            await loadServerDetail(id: id)
            return nil
        } catch {
            guard storeEpoch == epoch else { return nil }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            let message = Self.errorMessage(error, redacting: value)
            serverProblems[id] = message
            return message
        }
    }

    func saveServerEnvSecret(id: String, key: String, value: String) async -> String? {
        guard let helper, isReachable, isSupported else { return Copy.Tools.updateMac }
        let trimmedKey = key.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedKey.isEmpty else { return Copy.Tools.envKeyRequired }
        guard !value.isEmpty else { return nil }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        do {
            let answer = try await helper.saveToolServerSecret(id: id, .env([trimmedKey: value]))
            guard storeEpoch == epoch else { return nil }
            applyServerSecret(id: id, hasSecret: answer.hasSecret, secretNames: answer.secretNames, addedEnvKey: trimmedKey)
            serverProblems.removeValue(forKey: id)
            await loadServerDetail(id: id)
            return nil
        } catch {
            guard storeEpoch == epoch else { return nil }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            let message = Self.errorMessage(error, redacting: value)
            serverProblems[id] = message
            return message
        }
    }

    func signInServer(id: String) async {
        guard let helper, isReachable, isSupported else { return }
        guard isSavingServer.insert(id).inserted else { return }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        defer {
            if storeEpoch == epoch { isSavingServer.remove(id) }
        }
        do {
            let answer = try await helper.signInToolServer(id: id)
            guard storeEpoch == epoch else { return }
            if let server = answer.server {
                applyServer(server, isFullDetail: !server.tools.isEmpty)
            } else if let signIn = answer.signIn {
                applyServerSignIn(id: id, signIn: signIn, state: signIn.hasFailed ? .signInNeeded : .signingIn)
            }
            if let url = Self.shouldAutoOpenSignIn(answer.signIn) {
                openSignInURL(url)
            }
            serverProblems.removeValue(forKey: id)
            updatePolling()
        } catch {
            guard storeEpoch == epoch else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            serverProblems[id] = Self.errorMessage(error)
        }
    }

    func cancelSignInServer(id: String) async {
        guard let helper, isReachable, isSupported else { return }
        guard isSavingServer.insert(id).inserted else { return }
        let epoch = storeEpoch
        bumpServerDetailGeneration(for: id)
        defer {
            if storeEpoch == epoch { isSavingServer.remove(id) }
        }
        do {
            let updated = try await helper.cancelToolServerSignIn(id: id)
            guard storeEpoch == epoch else { return }
            applyServer(updated, isFullDetail: true)
            serverProblems.removeValue(forKey: id)
            updatePolling()
        } catch {
            guard storeEpoch == epoch else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            serverProblems[id] = Self.errorMessage(error)
        }
    }

    // MARK: - Skills

    func updateSkill(id: String, _ update: ToolSkillUpdate) async {
        guard let helper, isReachable, isSupported else { return }
        guard isSavingSkill.insert(id).inserted else { return }
        let epoch = storeEpoch
        bumpSkillDetailGeneration(for: id)
        let previousDetail = skillDetails[id]
        let previousSummary = snapshot?.skills.first { $0.id == id }
        applyOptimisticSkillUpdate(id: id, update)
        defer {
            if storeEpoch == epoch { isSavingSkill.remove(id) }
        }
        do {
            let updated = try await helper.updateToolSkill(id: id, update)
            guard storeEpoch == epoch else { return }
            let isFull = updated.body != nil || !updated.scripts.isEmpty || updated.fileCount != nil || updated.sizeBytes != nil
            applySkill(updated, isFullDetail: isFull)
            skillProblems.removeValue(forKey: id)
        } catch let error as APIError where error.isMissingRoute || error.statusCode == 405 {
            guard storeEpoch == epoch else { return }
            revertSkill(id: id, detail: previousDetail, summary: previousSummary)
            skillProblems[id] = Copy.Tools.updateMac
        } catch {
            guard storeEpoch == epoch else { return }
            revertSkill(id: id, detail: previousDetail, summary: previousSummary)
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            skillProblems[id] = Self.errorMessage(error)
        }
    }

    func addSkillFolder(path: String) async {
        guard let helper, isReachable, isSupported, !isAddingFolder else { return }
        let trimmed = path.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        let epoch = storeEpoch
        isAddingFolder = true
        defer {
            if storeEpoch == epoch { isAddingFolder = false }
        }
        do {
            _ = try await helper.addSkillFolder(path: trimmed)
            guard storeEpoch == epoch else { return }
            problem = nil
            await loadSnapshot()
        } catch {
            guard storeEpoch == epoch else { return }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            problem = Self.errorMessage(error)
        }
    }

    func removeSkillFolder(path: String) async -> Bool {
        guard let helper, isReachable, isSupported else { return false }
        guard removingFolders.insert(path).inserted else { return false }
        let epoch = storeEpoch
        defer {
            if storeEpoch == epoch { removingFolders.remove(path) }
        }
        do {
            _ = try await helper.removeSkillFolder(path: path)
            guard storeEpoch == epoch else { return false }
            problem = nil
            await loadSnapshot()
            return true
        } catch {
            guard storeEpoch == epoch else { return false }
            if Self.isUnreachableError(error) {
                isReachable = false
                stopPolling()
            }
            problem = Self.errorMessage(error)
            return false
        }
    }

    func revealSkill(id: String) async {
        guard let helper, isReachable, isSupported else { return }
        let epoch = storeEpoch
        do {
            try await helper.revealToolSkill(id: id)
        } catch {
            guard storeEpoch == epoch else { return }
            if let path = skill(id: id)?.path, !path.isEmpty {
                Outside.showInFinder(path)
            } else {
                skillProblems[id] = Self.errorMessage(error)
            }
        }
    }

    // MARK: - Helpers

    /// On Mac the helper already opened the sign-in page, so only auto-open non-Mac links.
    static func shouldAutoOpenSignIn(_ signIn: AgentInfo.SignIn?) -> URL? {
        guard let signIn, signIn.on != "mac", let link = signIn.link else { return nil }
        return allowedSignInURL(link)
    }

    static func needsDetailRefresh(previous: ToolServer, summary: ToolServer) -> Bool {
        if previous.state.isPolling && !summary.state.isPolling {
            return true
        }
        if summary.toolCount != previous.toolCount {
            return true
        }
        if summary.schemaChangedCount != previous.schemaChangedCount {
            return true
        }
        if summary.tooManyTools != previous.tooManyTools {
            return true
        }
        return false
    }

    @discardableResult
    private func bumpServerDetailGeneration(for id: String) -> UInt64 {
        let next = serverDetailGeneration[id, default: 0] &+ 1
        serverDetailGeneration[id] = next
        return next
    }

    @discardableResult
    private func bumpSkillDetailGeneration(for id: String) -> UInt64 {
        let next = skillDetailGeneration[id, default: 0] &+ 1
        skillDetailGeneration[id] = next
        return next
    }

    static func allowedSignInURL(_ raw: String) -> URL? {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let url = URL(string: trimmed),
              let scheme = url.scheme?.lowercased(),
              let host = url.host?.lowercased(),
              !host.isEmpty else {
            return nil
        }
        if scheme == "https" { return url }
        if scheme == "http" {
            let clean = host.trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
            if clean == "127.0.0.1" || clean == "localhost" || clean == "::1" {
                return url
            }
        }
        return nil
    }

    nonisolated static func errorMessage(_ error: Error, redacting secret: String? = nil) -> String {
        let raw: String
        if error is TimeoutFailure {
            raw = Copy.Tools.requestTimedOut
        } else if case let APIError.serverError(_, message)? = error as? APIError, !message.isEmpty {
            raw = message
        } else {
            raw = error.localizedDescription
        }
        if let secret, !secret.isEmpty, raw.contains(secret) {
            return raw.replacingOccurrences(of: secret, with: "[redacted]")
        }
        return raw
    }

    private static func isUnreachableError(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        switch apiError {
        case .notConfigured, .networkError, .relay, .unauthorized, .untrustedServer:
            return true
        case .invalidURL, .forbidden, .serverError, .sourceFileMissing, .refused, .decodingError:
            return false
        }
    }

    private nonisolated static func runWithTimeout<T: Sendable>(
        _ duration: Duration,
        operation: @escaping @Sendable () async throws -> T
    ) async throws -> T {
        try await withThrowingTaskGroup(of: T.self) { group in
            group.addTask { try await operation() }
            group.addTask {
                try await Task.sleep(for: duration)
                throw TimeoutFailure.timedOut
            }
            guard let result = try await group.next() else {
                throw TimeoutFailure.timedOut
            }
            group.cancelAll()
            return result
        }
    }

    private func revertWebEnabled(to previous: Bool) {
        if var latest = snapshot {
            latest.web.enabled = previous
            snapshot = latest
        }
    }

    private func applyOptimisticServerUpdate(id: String, _ update: ToolServerUpdate) {
        func patch(_ server: inout ToolServer) {
            if let name = update.name { server.name = name }
            if let enabled = update.enabled { server.enabled = enabled }
            if let scope = update.scope { server.scope = scope }
            if let projects = update.projects { server.projects = projects }
            if let timeout = update.timeoutSeconds { server.timeoutSeconds = timeout }
            if let policies = update.toolPolicies {
                for index in server.tools.indices {
                    if let policy = policies[server.tools[index].name] {
                        server.tools[index].mode = policy.mode
                    }
                }
            }
        }
        if var detail = serverDetails[id] {
            patch(&detail)
            serverDetails[id] = detail
        }
        if var latest = snapshot, let index = latest.servers.firstIndex(where: { $0.id == id }) {
            patch(&latest.servers[index])
            snapshot = latest
        }
    }

    private func revertServer(id: String, detail: ToolServer?, summary: ToolServer?) {
        serverDetails[id] = detail
        if var latest = snapshot, let index = latest.servers.firstIndex(where: { $0.id == id }), let summary {
            latest.servers[index] = summary
            snapshot = latest
        }
    }

    private func applyServer(_ updated: ToolServer, isFullDetail: Bool) {
        if isFullDetail {
            serverDetails[updated.id] = updated
            loadedServerDetails.insert(updated.id)
        } else if var existing = serverDetails[updated.id] {
            let keptArgs = existing.args
            let keptEnvKeys = existing.envKeys
            let keptHeaderName = existing.headerName
            let keptTools = existing.tools
            existing = updated
            existing.args = keptArgs
            existing.envKeys = keptEnvKeys
            existing.headerName = keptHeaderName
            existing.tools = keptTools
            serverDetails[updated.id] = existing
        }
        if var latest = snapshot {
            if let index = latest.servers.firstIndex(where: { $0.id == updated.id }) {
                latest.servers[index] = updated
            } else {
                latest.servers.append(updated)
            }
            snapshot = latest
        }
    }

    private func applyServerSecret(
        id: String,
        hasSecret: Bool,
        secretNames: [String],
        addedEnvKey: String? = nil
    ) {
        func patch(_ server: inout ToolServer) {
            server.hasSecret = hasSecret
            if server.transport == .stdio {
                var keys = server.envKeys
                for name in secretNames where !name.isEmpty && !keys.contains(name) {
                    keys.append(name)
                }
                if let addedEnvKey, !addedEnvKey.isEmpty && !keys.contains(addedEnvKey) {
                    keys.append(addedEnvKey)
                }
                server.envKeys = keys
            }
        }
        if var detail = serverDetails[id] {
            patch(&detail)
            serverDetails[id] = detail
        }
        if var latest = snapshot, let index = latest.servers.firstIndex(where: { $0.id == id }) {
            patch(&latest.servers[index])
            snapshot = latest
        }
    }

    private func applyServerSignIn(id: String, signIn: AgentInfo.SignIn, state: ToolServer.State) {
        func patch(_ server: inout ToolServer) {
            server.signIn = signIn
            server.state = state
        }
        if var detail = serverDetails[id] {
            patch(&detail)
            serverDetails[id] = detail
        }
        if var latest = snapshot, let index = latest.servers.firstIndex(where: { $0.id == id }) {
            patch(&latest.servers[index])
            snapshot = latest
        }
    }

    private func mergeServerSummariesIntoDetails(_ summaries: [ToolServer]) -> [String] {
        var needsRefresh: [String] = []
        for summary in summaries {
            guard let existing = serverDetails[summary.id] else { continue }
            if Self.needsDetailRefresh(previous: existing, summary: summary) {
                needsRefresh.append(summary.id)
            }
            var merged = summary
            merged.args = existing.args
            merged.envKeys = existing.envKeys
            merged.headerName = existing.headerName
            merged.tools = existing.tools
            serverDetails[summary.id] = merged
        }
        return needsRefresh
    }

    private func applyOptimisticSkillUpdate(id: String, _ update: ToolSkillUpdate) {
        func patch(_ skill: inout ToolSkill) {
            if let enabled = update.enabled { skill.enabled = enabled }
            if let isHidden = update.isHidden { skill.isHidden = isHidden }
            if let scope = update.scope { skill.scope = scope }
            if let projects = update.projects { skill.projects = projects }
        }
        if var detail = skillDetails[id] {
            patch(&detail)
            skillDetails[id] = detail
        }
        if var latest = snapshot, let index = latest.skills.firstIndex(where: { $0.id == id }) {
            patch(&latest.skills[index])
            snapshot = latest
        }
    }

    private func revertSkill(id: String, detail: ToolSkill?, summary: ToolSkill?) {
        skillDetails[id] = detail
        if var latest = snapshot, let index = latest.skills.firstIndex(where: { $0.id == id }), let summary {
            latest.skills[index] = summary
            snapshot = latest
        }
    }

    private func applySkill(_ updated: ToolSkill, isFullDetail: Bool) {
        if isFullDetail {
            skillDetails[updated.id] = updated
            loadedSkillDetails.insert(updated.id)
        } else if var existing = skillDetails[updated.id] {
            let keptBody = existing.body
            let keptScripts = existing.scripts
            let keptAllowed = existing.allowedTools
            let keptFileCount = existing.fileCount
            let keptSizeBytes = existing.sizeBytes
            existing = updated
            existing.body = keptBody
            existing.scripts = keptScripts
            existing.allowedTools = keptAllowed
            existing.fileCount = keptFileCount
            existing.sizeBytes = keptSizeBytes
            skillDetails[updated.id] = existing
        }
        if var latest = snapshot {
            if let index = latest.skills.firstIndex(where: { $0.id == updated.id }) {
                latest.skills[index] = updated
            } else {
                latest.skills.append(updated)
            }
            snapshot = latest
        }
    }

    private func mergeSkillSummariesIntoDetails(_ summaries: [ToolSkill]) {
        for summary in summaries {
            guard let existing = skillDetails[summary.id] else { continue }
            var merged = summary
            merged.body = existing.body
            merged.scripts = existing.scripts
            merged.allowedTools = existing.allowedTools
            merged.fileCount = existing.fileCount
            merged.sizeBytes = existing.sizeBytes
            skillDetails[summary.id] = merged
        }
    }

    private func updatePolling() {
        let shouldPoll = watcherCount > 0 && isSupported && isReachable && (snapshot?.needsPolling == true)
        if shouldPoll {
            guard pollTask == nil else { return }
            pollGeneration &+= 1
            let pollID = pollGeneration
            let epoch = storeEpoch
            let interval = pollInterval
            pollTask = Task { [weak self] in
                while !Task.isCancelled {
                    try? await Task.sleep(for: interval)
                    guard !Task.isCancelled, let self else { return }
                    guard self.watcherCount > 0,
                          self.isSupported,
                          self.isReachable,
                          self.snapshot?.needsPolling == true,
                          self.storeEpoch == epoch,
                          self.pollGeneration == pollID else {
                        break
                    }
                    await self.loadSnapshot()
                }
                if let self, self.pollGeneration == pollID {
                    self.pollTask = nil
                }
            }
        } else {
            stopPolling()
        }
    }

    private func stopPolling() {
        pollGeneration &+= 1
        pollTask?.cancel()
        pollTask = nil
    }
}

private struct WebSheetItem: Identifiable {
    let id = UUID()
    let web: ToolsWeb
}

// MARK: - Overview view

/// Manages web access, shared MCP tool servers, and discovered SKILL.md skills under This Mac.
struct ToolsView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dynamicTypeSize) private var typeSize

    let store: MacToolsStore

    @FocusState private var isSearchFocused: Bool
    @FocusState private var isListFocused: Bool
    @State private var webSheetItem: WebSheetItem?
    @State private var showsAddServerSheet = false
    @State private var folderToForget: SkillFolder?

    var body: some View {
        let overview = store.overview(isAccessibilitySize: typeSize.isAccessibilitySize)
        VStack(spacing: 0) {
            topBar(overview)
            if !store.isSupported {
                unsupportedBody
            } else if !overview.isReachable && store.snapshot == nil {
                unreachableBody
            } else {
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        if let notice = HelperNotice(app.supervisor.state) {
                            NoticeView(notice: notice)
                                .padding(.bottom, 20)
                        }
                        if overview.isLooking {
                            lookingBanner
                                .padding(.bottom, 16)
                        }
                        if let problem = overview.topProblem {
                            ProblemLine(text: problem) { store.dismissProblem() }
                                .padding(.bottom, 16)
                        }
                        if overview.showsSearch {
                            searchField
                                .padding(.bottom, 24)
                        }
                        webSection(overview)
                            .padding(.bottom, 28)
                        serversSection(overview)
                            .padding(.bottom, 28)
                        skillsSection(overview)
                    }
                    .frame(maxWidth: 640, alignment: .leading)
                    .padding(.horizontal, 24)
                    .padding(.top, 8)
                    .padding(.bottom, 40)
                    .frame(maxWidth: .infinity)
                }
                .scrollBounceBehavior(.basedOnSize)
                .focusable()
                .focused($isListFocused)
                .focusEffectDisabled()
                .onKeyPress(.downArrow) { moveSelection(by: 1, in: overview) }
                .onKeyPress(.upArrow) { moveSelection(by: -1, in: overview) }
                .onKeyPress(.return) { openSelected() }
                .onKeyPress(.space) { toggleSelected(overview) }
                .onKeyPress(characters: CharacterSet(charactersIn: "fF")) { press in
                    guard press.modifiers.intersection([.command, .control, .option, .shift]) == .command else {
                        return .ignored
                    }
                    isSearchFocused = true
                    return .handled
                }
                .onExitCommand {
                    if isSearchFocused {
                        isSearchFocused = false
                        isListFocused = true
                    }
                }
            }
        }
        .onAppear {
            store.startWatching()
            isListFocused = true
        }
        .onDisappear {
            store.stopWatching()
        }
        .task(id: app.isConnected) {
            store.attach(helper: app.client, isConnected: app.isConnected, connectionGeneration: app.connectionGeneration)
            if app.isConnected {
                await store.loadSnapshot()
            }
        }
        .sheet(item: $webSheetItem) { item in
            ToolsWebSettingsSheet(store: store, web: item.web)
        }
        .sheet(isPresented: $showsAddServerSheet) {
            AddToolServerSheet(store: store) { created in
                window.macPage = .toolServer(created.id)
            }
        }
        .sheet(item: $folderToForget) { folder in
            ForgetSkillFolderSheet(folder: folder) {
                Task { _ = await store.removeSkillFolder(path: folder.path) }
            }
        }
    }

    private func topBar(_ overview: ToolsOverview) -> some View {
        TopBar(hasRule: true) {
            BackBarButton(title: Copy.Tools.back) { window.macPage = .overview }
            Text(Copy.Tools.title)
                .type(.macBar)
                .foregroundStyle(HG.ink)
                .lineLimit(1)
            Spacer(minLength: 8)
            if store.isSupported {
                switch overview.primaryAction {
                case .tryAgain:
                    Button(Copy.Tools.tryAgain) {
                        Task {
                            store.attach(helper: app.client, isConnected: app.isConnected, connectionGeneration: app.connectionGeneration)
                            await store.loadSnapshot()
                        }
                    }
                    .buttonStyle(.macPill(isFilled: true))
                case let .addServer(isFilled, _):
                    Button(Copy.Tools.addServer) { showsAddServerSheet = true }
                        .buttonStyle(.macPill(isFilled: isFilled))
                        .lineLimit(overview.addServerLineLimit)
                        .keyboardShortcut("n", modifiers: .command)
                }
            }
        }
    }

    private var unsupportedBody: some View {
        VStack(spacing: 12) {
            Text(Copy.Tools.updateMac)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .multilineTextAlignment(.center)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(40)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var unreachableBody: some View {
        VStack(spacing: 16) {
            if let notice = HelperNotice(app.supervisor.state) {
                NoticeView(notice: notice)
                    .frame(maxWidth: 460)
            } else {
                Text(Copy.Screen.labelYourMacIsnTResponding) // words: draft
                    .type(.macBody)
                    .foregroundStyle(HG.muted)
                    .multilineTextAlignment(.center)
            }
        }
        .padding(40)
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    private var lookingBanner: some View {
        HStack(spacing: 10) {
            TurningArc(size: 14, lineWidth: 1.5)
            Text(Copy.Tools.looking)
                .type(.macNote)
                .foregroundStyle(HG.muted)
        }
        .accessibilityElement(children: .combine)
    }

    private var searchField: some View {
        HStack(spacing: 10) {
            TextField(
                "",
                text: Binding(get: { store.query }, set: { store.query = $0 }),
                prompt: Text(Copy.Tools.searchPlaceholder).foregroundStyle(HG.dim)
            )
            .textFieldStyle(.plain)
            .type(.macRow)
            .foregroundStyle(HG.ink)
            .focused($isSearchFocused)
            .accessibilityLabel(Copy.Tools.searchLabel)

            if !store.query.isEmpty {
                Button(Copy.Tools.clear) {
                    store.query = ""
                    isSearchFocused = true
                }
                .buttonStyle(.macQuiet(HG.muted, .macNote, height: 28))
                .fixedSize()
            }
        }
        .padding(.vertical, 8)
        .overlay(alignment: .bottom) { Rule() }
    }

    // MARK: - Web

    @ViewBuilder
    private func webSection(_ overview: ToolsOverview) -> some View {
        let web = store.snapshot?.web ?? ToolsWeb()
        let webReady = overview.capabilities.canToggleWeb && store.snapshot != nil
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.Tools.webHeading)
                .padding(.bottom, 6)

            SwitchRow(
                title: Copy.Tools.webTitle,
                note: Copy.Tools.webNote,
                hasRule: true,
                isOn: Binding(
                    get: { web.enabled },
                    set: { enabled in Task { await store.toggleWeb(enabled) } }
                )
            )
            .disabled(!webReady || store.isSavingWeb)

            settingsRow(
                title: Copy.Tools.provider,
                value: web.providerLabel,
                actionTitle: Copy.Tools.providerChange,
                isDisabled: !webReady || store.isSavingWeb
            ) {
                if let current = store.snapshot?.web {
                    webSheetItem = WebSheetItem(web: current)
                }
            }

            settingsRow(
                title: Copy.Tools.allowedDomains,
                value: web.domainsSummary,
                actionTitle: Copy.Tools.allowedDomainsEdit,
                isDisabled: !webReady || store.isSavingWeb
            ) {
                if let current = store.snapshot?.web {
                    webSheetItem = WebSheetItem(web: current)
                }
            }
            Rule()
        }
        .opacity(overview.cachedRowsDimmed ? 0.55 : 1)
    }

    @ViewBuilder
    private func settingsRow(
        title: String,
        value: String,
        actionTitle: String,
        isDisabled: Bool,
        action: @escaping () -> Void
    ) -> some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 4) {
                    Text(title).type(.macRow).foregroundStyle(HG.ink)
                    HStack(spacing: 12) {
                        Text(value).type(.macNote).foregroundStyle(HG.muted)
                        Button(actionTitle, action: action)
                            .buttonStyle(.macQuiet(HG.accentText, .macRow))
                            .disabled(isDisabled)
                            .fixedSize()
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    Text(title)
                        .type(.macRow)
                        .foregroundStyle(HG.ink)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Text(value)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.tail)
                    Button(actionTitle, action: action)
                        .buttonStyle(.macQuiet(HG.accentText, .macRow))
                        .disabled(isDisabled)
                        .fixedSize()
                }
            }
        }
        .padding(.vertical, 8)
        .frame(minHeight: 42)
        .overlay(alignment: .top) { Rule() }
    }

    // MARK: - MCP servers

    @ViewBuilder
    private func serversSection(_ overview: ToolsOverview) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.Tools.serversHeading, trailing: overview.serversTrailing)
                .padding(.bottom, 6)

            switch overview.serversState {
            case .unreachable:
                emptyNote(Copy.Screen.labelYourMacIsnTResponding) // words: draft
            case .looking:
                emptyNote(Copy.Tools.looking)
            case .empty:
                emptyNote(overview.serversEmptyLine)
            case .noMatch:
                emptyNote(Copy.Tools.noMatch)
            case .list:
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(overview.servers.items) { server in
                        serverRow(server, overview: overview)
                    }
                }
                Rule()
                if overview.servers.showsToggle, let title = overview.servers.toggleTitle {
                    Button(title) { store.serversExpanded.toggle() }
                        .buttonStyle(.macQuiet(HG.accentText, .macRow))
                        .padding(.top, 6)
                }
            }
        }
        .opacity(overview.cachedRowsDimmed ? 0.55 : 1)
    }

    private func serverRow(_ server: ToolServer, overview: ToolsOverview) -> some View {
        let isSelected = store.selectedItem == .server(server.id)
        return VStack(alignment: .leading, spacing: 4) {
            HStack(spacing: 12) {
                Button {
                    store.selectedItem = .server(server.id)
                    window.macPage = .toolServer(server.id)
                } label: {
                    HStack(spacing: 12) {
                        Group {
                            if let mark = server.mark {
                                StatusMark(kind: mark, size: 12)
                            } else {
                                Color.clear.frame(width: 12, height: 12)
                            }
                        }
                        .accessibilityHidden(server.mark == nil)

                        VStack(alignment: .leading, spacing: 1) {
                            Text(verbatim: server.name)
                                .type(.macRow)
                                .foregroundStyle(HG.ink)
                                .lineLimit(overview.overviewTitleLineLimit)
                                .truncationMode(.tail)
                            Text(verbatim: server.displayLine)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(overview.stacksControls ? nil : 1)
                                .truncationMode(.tail)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)

                        Chevron(direction: .forward, width: 5, lineWidth: 1.5)
                            .foregroundStyle(HG.dim)
                    }
                    .padding(.vertical, 8)
                    .frame(minHeight: 48)
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)

                if server.offersRetry, overview.isReachable {
                    Button(Copy.Tools.retry) {
                        Task { await store.retryServer(id: server.id) }
                    }
                    .buttonStyle(.macQuiet(HG.accentText, .macRow))
                    .disabled(store.isSavingServer.contains(server.id))
                    .fixedSize()
                }
            }

            if let rowProblem = server.rowProblem {
                Text(verbatim: rowProblem)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.leading, 24)
                    .padding(.bottom, 8)
            }
        }
        .padding(.horizontal, 4)
        .background {
            if isSelected {
                RoundedRectangle(cornerRadius: 8).fill(HG.accentSoft)
            }
        }
        .overlay(alignment: .top) { Rule() }
    }

    // MARK: - Skills

    @ViewBuilder
    private func skillsSection(_ overview: ToolsOverview) -> some View {
        let folders = store.snapshot?.skillFolders ?? []
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.Tools.skillsHeading, trailing: overview.skillsTrailing)
                .padding(.bottom, 6)

            switch overview.skillsState {
            case .unreachable:
                emptyNote(Copy.Screen.labelYourMacIsnTResponding) // words: draft
            case .looking:
                emptyNote(Copy.Tools.looking)
            case .empty:
                emptyNote(overview.skillsEmptyLine)
            case .noMatch:
                emptyNote(Copy.Tools.noMatch)
            case .list:
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(overview.skills.items) { skill in
                        skillRow(skill, overview: overview)
                    }
                }
                Rule()
                if overview.skills.showsToggle, let title = overview.skills.toggleTitle {
                    Button(title) { store.skillsExpanded.toggle() }
                        .buttonStyle(.macQuiet(HG.accentText, .macRow))
                        .padding(.top, 6)
                }
            }

            if overview.skillFoldersLine != nil || overview.showsAddFolder {
                skillFoldersFooter(folders, overview: overview)
                    .padding(.top, 14)
            }
        }
        .opacity(overview.cachedRowsDimmed ? 0.55 : 1)
    }

    private func skillRow(_ skill: ToolSkill, overview: ToolsOverview) -> some View {
        let isSelected = store.selectedItem == .skill(skill.id)
        return Button {
            store.selectedItem = .skill(skill.id)
            window.macPage = .skill(skill.id)
        } label: {
            HStack(spacing: 12) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: skill.name)
                        .type(.macRow)
                        .foregroundStyle(skill.isMuted ? HG.muted : HG.ink)
                        .lineLimit(overview.overviewTitleLineLimit)
                        .truncationMode(.tail)
                    Text(verbatim: skill.rowNote)
                        .type(.macNote)
                        .foregroundStyle(skill.isMuted ? HG.dim : HG.muted)
                        .lineLimit(overview.stacksControls ? nil : 1)
                        .truncationMode(.tail)
                }
                .frame(maxWidth: .infinity, alignment: .leading)

                Chevron(direction: .forward, width: 5, lineWidth: 1.5)
                    .foregroundStyle(HG.dim)
            }
            .padding(.vertical, 8)
            .padding(.horizontal, 4)
            .frame(minHeight: 48)
            .background {
                if isSelected {
                    RoundedRectangle(cornerRadius: 8).fill(HG.accentSoft)
                }
            }
            .overlay(alignment: .top) { Rule() }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
    }

    @ViewBuilder
    private func skillFoldersFooter(_ folders: [SkillFolder], overview: ToolsOverview) -> some View {
        let added = folders.filter { $0.kind == .added }
        VStack(alignment: .leading, spacing: 8) {
            Group {
                if overview.stacksControls {
                    VStack(alignment: .leading, spacing: 4) {
                        if let line = overview.skillFoldersLine {
                            Text(line)
                                .type(.macNote)
                                .foregroundStyle(HG.dim)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        if overview.showsAddFolder {
                            addFolderButton
                        }
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        if let line = overview.skillFoldersLine {
                            Text(line)
                                .type(.macNote)
                                .foregroundStyle(HG.dim)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        } else {
                            Spacer(minLength: 0)
                        }
                        if overview.showsAddFolder {
                            addFolderButton
                        }
                    }
                }
            }

            if !added.isEmpty && overview.isReachable {
                ForEach(added) { folder in
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        Text(verbatim: PathWords.short(folder.path))
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.dim)
                            .lineLimit(1)
                            .truncationMode(.middle)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        Button(Copy.Tools.forgetFolder) {
                            folderToForget = folder
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: 28))
                        .disabled(store.removingFolders.contains(folder.path))
                        .fixedSize()
                    }
                }
            }
        }
    }

    private var addFolderButton: some View {
        Button(Copy.Tools.addFolder) {
            let panel = NSOpenPanel()
            panel.canChooseFiles = false
            panel.canChooseDirectories = true
            panel.canCreateDirectories = false
            panel.prompt = Copy.Tools.addFolder
            guard panel.runModal() == .OK, let url = panel.url else { return }
            Task { await store.addSkillFolder(path: url.path) }
        }
        .buttonStyle(.macQuiet(HG.accentText))
        .disabled(store.isAddingFolder)
        .fixedSize()
    }

    private func emptyNote(_ text: String) -> some View {
        Text(text)
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
    }

    // MARK: - Keyboard

    private func moveSelection(by delta: Int, in overview: ToolsOverview) -> KeyPress.Result {
        guard !isSearchFocused else { return .ignored }
        let items = ToolsListSelection.items(in: overview)
        guard !items.isEmpty else { return .ignored }
        store.selectedItem = ToolsListSelection.move(store.selectedItem, delta: delta, in: items)
        return .handled
    }

    private func openSelected() -> KeyPress.Result {
        guard !isSearchFocused, let selected = store.selectedItem else { return .ignored }
        switch selected {
        case let .server(id): window.macPage = .toolServer(id)
        case let .skill(id): window.macPage = .skill(id)
        }
        return .handled
    }

    private func toggleSelected(_ overview: ToolsOverview) -> KeyPress.Result {
        guard !isSearchFocused, overview.isReachable, let selected = store.selectedItem else { return .ignored }
        switch selected {
        case let .server(id):
            guard let server = store.server(id: id) else { return .ignored }
            Task { await store.updateServer(id: id, ToolServerUpdate(enabled: !server.enabled)) }
            return .handled
        case let .skill(id):
            guard let skill = store.skill(id: id) else { return .ignored }
            Task { await store.updateSkill(id: id, ToolSkillUpdate(enabled: !skill.enabled)) }
            return .handled
        }
    }
}

// MARK: - Sheets

private struct ToolsWebSettingsSheet: View {
    @Environment(\.dismiss) private var dismiss

    let store: MacToolsStore
    @State private var form: ToolsWebFormState
    @State private var apiKey = ""
    @State private var error: String?
    @State private var isSaving = false

    init(store: MacToolsStore, web: ToolsWeb) {
        self.store = store
        _form = State(initialValue: ToolsWebFormState(web))
    }

    private var hasSecret: Bool {
        store.snapshot?.web.hasSecret ?? form.initial.hasSecret
    }

    private var showsOriginWarning: Bool {
        guard hasSecret else { return false }
        return ToolsWeb.originChanged(from: form.initial.customURL, to: form.effectiveCustomURL)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Tools.webTitle)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, 16)

            VStack(alignment: .leading, spacing: 14) {
                VStack(alignment: .leading, spacing: 6) {
                    Text(Copy.Tools.provider).type(.macNote).foregroundStyle(HG.dim)
                    SegmentRow(
                        label: Copy.Tools.provider,
                        options: [ToolsWeb.Provider.duckDuckGo, .custom],
                        selection: $form.provider,
                        minHeight: 30
                    ) { option in
                        option == .custom ? Copy.Tools.providerCustom : Copy.Tools.providerDuckDuckGo
                    }
                }

                if form.provider == .custom {
                    VStack(alignment: .leading, spacing: 4) {
                        Text(Copy.Tools.customURL).type(.macNote).foregroundStyle(HG.dim)
                        TextField(
                            "",
                            text: $form.customURL,
                            prompt: Text(Copy.Tools.customURLPlaceholder).foregroundStyle(HG.dim)
                        )
                        .textFieldStyle(.plain)
                        .type(.macMono)
                        .foregroundStyle(HG.ink)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .codeSurface()
                        .accessibilityLabel(Copy.Tools.customURL)
                    }
                }

                if showsOriginWarning {
                    NoteBox(text: Copy.Tools.originChangeWarning)
                }

                if form.provider == .custom || hasSecret {
                    VStack(alignment: .leading, spacing: 4) {
                        HStack(alignment: .firstTextBaseline) {
                            Text(Copy.Tools.webKeyLabel).type(.macNote).foregroundStyle(HG.dim)
                            Spacer()
                            Text(hasSecret ? Copy.Tools.secretSaved : Copy.Tools.secretNotSet)
                                .type(.macNote)
                                .foregroundStyle(HG.muted)
                            if hasSecret {
                                Button(Copy.Tools.clearKey) {
                                    Task {
                                        isSaving = true
                                        error = await store.clearWebSecret()
                                        isSaving = false
                                    }
                                }
                                .buttonStyle(.macQuiet(HG.bad, .macRow))
                                .disabled(isSaving || store.isSavingWeb)
                            }
                        }
                        SecureField(
                            "",
                            text: $apiKey,
                            prompt: Text(Copy.Tools.webKeyPlaceholder).foregroundStyle(HG.dim)
                        )
                        .textFieldStyle(.plain)
                        .type(.macMono)
                        .foregroundStyle(HG.ink)
                        .padding(.horizontal, 12)
                        .padding(.vertical, 8)
                        .codeSurface()
                        .accessibilityLabel(Copy.Tools.webKeyLabel)
                    }
                }

                VStack(alignment: .leading, spacing: 4) {
                    Text(Copy.Tools.allowedDomains).type(.macNote).foregroundStyle(HG.dim)
                    TextField(
                        "",
                        text: $form.allowedDomainsText,
                        prompt: Text(Copy.Tools.allowedDomainsPlaceholder).foregroundStyle(HG.dim),
                        axis: .vertical
                    )
                    .textFieldStyle(.plain)
                    .lineLimit(2...4)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .codeSurface()
                    .accessibilityLabel(Copy.Tools.allowedDomains)
                }

                VStack(alignment: .leading, spacing: 4) {
                    Text(Copy.Tools.blockedDomains).type(.macNote).foregroundStyle(HG.dim)
                    TextField(
                        "",
                        text: $form.blockedDomainsText,
                        prompt: Text(Copy.Tools.blockedDomainsPlaceholder).foregroundStyle(HG.dim),
                        axis: .vertical
                    )
                    .textFieldStyle(.plain)
                    .lineLimit(2...4)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 12)
                    .padding(.vertical, 8)
                    .codeSurface()
                    .accessibilityLabel(Copy.Tools.blockedDomains)
                }

                if let error, !error.isEmpty {
                    Text(error)
                        .type(.macNote)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Tools.cancel) {
                    apiKey = ""
                    dismiss()
                }
                .buttonStyle(.macPill(isFilled: false))
                .keyboardShortcut(.cancelAction)
                Button(Copy.Tools.save) {
                    Task { await save() }
                }
                .buttonStyle(.macPill(isFilled: true))
                .keyboardShortcut(.defaultAction)
                .disabled(isSaving || store.isSavingWeb)
            }
            .padding(.top, 20)
        }
        .padding(26)
        .frame(width: 480, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onDisappear { apiKey = "" }
    }

    private func save() async {
        guard !isSaving else { return }
        guard !store.isSavingWeb else {
            error = Copy.Tools.webSaving
            return
        }
        if let validationError = form.validate() {
            error = validationError
            return
        }
        isSaving = true
        defer { isSaving = false }
        if let problem = await store.updateWebConfig(form.makeUpdate()) {
            error = problem
            return
        }
        let pendingKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        apiKey = ""
        if !pendingKey.isEmpty {
            if let keyError = await store.saveWebSecret(pendingKey) {
                error = keyError
                return
            }
        }
        dismiss()
    }
}

private struct AddToolServerSheet: View {
    @Environment(\.dismiss) private var dismiss

    let store: MacToolsStore
    let onAdded: (ToolServer) -> Void

    @State private var form = ToolServerFormState()
    @State private var error: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Tools.addServer)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
                .padding(.bottom, 16)

            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    field(Copy.Tools.serverName, text: $form.name, placeholder: Copy.Tools.serverNamePlaceholder, mono: false)

                    VStack(alignment: .leading, spacing: 6) {
                        Text(Copy.Tools.transport).type(.macNote).foregroundStyle(HG.dim)
                        SegmentRow(
                            label: Copy.Tools.transport,
                            options: [ToolServer.Transport.http, .stdio],
                            selection: $form.transport,
                            minHeight: 30
                        ) { option in
                            option == .stdio ? Copy.Tools.transportStdio : Copy.Tools.transportHTTP
                        }
                    }

                    if form.transport == .http {
                        field(Copy.Tools.serverURL, text: $form.url, placeholder: Copy.Tools.serverURLPlaceholder, mono: true)

                        VStack(alignment: .leading, spacing: 6) {
                            Text(Copy.Tools.serverAuth).type(.macNote).foregroundStyle(HG.dim)
                            SegmentRow(
                                label: Copy.Tools.serverAuth,
                                options: [ToolServer.AuthKind.none, .oauth, .header],
                                selection: $form.authKind,
                                minHeight: 30
                            ) { option in
                                switch option {
                                case .oauth: return Copy.Tools.authOAuth
                                case .header: return Copy.Tools.authHeader
                                default: return Copy.Tools.authNone
                                }
                            }
                        }

                        if form.authKind == .header {
                            field(Copy.Tools.serverHeaderName, text: $form.headerName, placeholder: Copy.Tools.serverHeaderPlaceholder, mono: true)
                        }
                    } else {
                        NoteBox(text: Copy.Tools.stdioWarning)
                        field(Copy.Tools.serverCommand, text: $form.command, placeholder: Copy.Tools.serverCommandPlaceholder, mono: true)
                        field(Copy.Tools.serverArgs, text: $form.argsText, placeholder: Copy.Tools.serverArgsPlaceholder, mono: true)
                        VStack(alignment: .leading, spacing: 4) {
                            Text(Copy.Tools.serverEnvKeys).type(.macNote).foregroundStyle(HG.dim)
                            TextField(
                                "",
                                text: $form.envKeysText,
                                prompt: Text(Copy.Tools.serverEnvKeysPlaceholder).foregroundStyle(HG.dim),
                                axis: .vertical
                            )
                            .textFieldStyle(.plain)
                            .lineLimit(2...4)
                            .type(.macMonoSmall)
                            .foregroundStyle(HG.ink)
                            .padding(.horizontal, 12)
                            .padding(.vertical, 8)
                            .codeSurface()
                            .accessibilityLabel(Copy.Tools.serverEnvKeys)
                        }
                    }

                    VStack(alignment: .leading, spacing: 6) {
                        Text(Copy.Tools.serverScope).type(.macNote).foregroundStyle(HG.dim)
                        SegmentRow(
                            label: Copy.Tools.serverScope,
                            options: [ToolScope.global, .project],
                            selection: $form.scope,
                            minHeight: 30
                        ) { option in
                            option == .project ? Copy.Tools.scopeProject : Copy.Tools.scopeGlobal
                        }
                    }

                    if form.scope == .project {
                        HStack(spacing: 10) {
                            field(Copy.Tools.serverProject, text: $form.projectPath, placeholder: Copy.Tools.serverProjectPlaceholder, mono: true)
                            Button(Copy.Tools.chooseFolder) { chooseProjectFolder() }
                                .buttonStyle(.macPill(isFilled: false, height: 28))
                                .padding(.top, 18)
                        }
                    }

                    field(Copy.Tools.serverTimeout, text: $form.timeoutText, placeholder: "30", mono: true)

                    if let error, !error.isEmpty {
                        Text(error)
                            .type(.macNote)
                            .foregroundStyle(HG.bad)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }
            .frame(maxHeight: 420)
            .scrollBounceBehavior(.basedOnSize)

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Tools.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(Copy.Tools.add) {
                    Task { await add() }
                }
                .buttonStyle(.macPill(isFilled: true))
                .keyboardShortcut(.defaultAction)
                .disabled(store.isCreatingServer)
            }
            .padding(.top, 20)
        }
        .padding(26)
        .frame(width: 500, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    private func field(_ label: String, text: Binding<String>, placeholder: String, mono: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).type(.macNote).foregroundStyle(HG.dim)
            TextField("", text: text, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(mono ? .macMono : .macRow)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .padding(.vertical, 8)
                .codeSurface()
                .accessibilityLabel(label)
        }
    }

    private func chooseProjectFolder() {
        let panel = NSOpenPanel()
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        panel.canCreateDirectories = false
        panel.prompt = Copy.Tools.chooseFolder
        guard panel.runModal() == .OK, let url = panel.url else { return }
        form.projectPath = url.path
    }

    private func add() async {
        if let validationError = form.validate() {
            error = validationError
            return
        }
        guard let create = form.makeCreate() else { return }
        let (created, problem) = await store.createServer(create)
        if let problem {
            error = problem
            return
        }
        if let created {
            dismiss()
            onAdded(created)
        }
    }
}

private struct ForgetSkillFolderSheet: View {
    @Environment(\.dismiss) private var dismiss

    let folder: SkillFolder
    let onConfirm: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.Tools.forgetFolderTitle)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.Tools.forgetFolderNote)
                .type(.macBody)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)
            Text(verbatim: PathWords.short(folder.path))
                .type(.macMonoSmall)
                .foregroundStyle(HG.dim)
                .lineLimit(1)
                .truncationMode(.middle)
                .padding(.top, 10)
            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Tools.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(Copy.Tools.forgetFolder) {
                    onConfirm()
                    dismiss()
                }
                .buttonStyle(.macPill(removes: true))
                .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 440, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}
