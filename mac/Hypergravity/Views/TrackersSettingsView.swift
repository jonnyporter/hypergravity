import AppKit
import Foundation
import Observation
import SwiftUI

/// Reads `host_*` and `tracker_*` fields from `GET /api/project`.
/// Kept beside `MovingInHelper` because `ProjectPicture` does not carry tracker bindings yet.
protocol TrackerBindingReading: AnyObject, Sendable {
    func fetchTrackerBinding(path: String) async throws -> TrackerBinding
}

extension APIClient: TrackerBindingReading {
    func fetchTrackerBinding(path: String) async throws -> TrackerBinding {
        try await send(
            method: "GET",
            path: "/api/project",
            queryItems: [URLQueryItem(name: "path", value: path)],
            timeout: 20
        )
    }
}

typealias TrackersSettingsClient = MovingInHelper & TrackerBindingReading

// MARK: - View-independent validation and drafts

enum TrackerValidationError: Error, Equatable, Sendable {
    case emptyKey
    case invalidURL
    case emptyIssueKey
    case invalidIssueKey
    case invalidPRURL

    var message: String {
        switch self {
        case .emptyKey: return Copy.MovingIn.trackersKeyRequired
        case .invalidURL: return Copy.MovingIn.trackersURLError
        case .emptyIssueKey: return Copy.MovingIn.trackersChooseIssueError
        case .invalidIssueKey: return Copy.Screen.labelEnterAValidIssueKeyWithoutSlashes // words: draft
        case .invalidPRURL: return Copy.MovingIn.trackersPRURLError
        }
    }
}

/// Canonical URL validation and comparison helpers for tracker settings.
enum TrackerURLValidator {
    /// Requires an explicit `https://` scheme and rejects credentials, queries, and fragments.
    static func validate(_ raw: String) -> Result<String, TrackerValidationError> {
        let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty,
              let schemeRange = trimmed.range(of: "://"),
              trimmed[..<schemeRange.lowerBound].lowercased() == "https" else {
            return .failure(.invalidURL)
        }
        switch EndpointURLValidator.validate(trimmed) {
        case let .success(normalized):
            return .success(normalize(normalized) ?? normalized)
        case .failure:
            return .failure(.invalidURL)
        }
    }

    /// Strips credentials, query, fragment, and trailing slashes for equality checks.
    static func normalize(_ raw: String?) -> String? {
        guard let sanitized = TrackerAdapter.sanitizeURL(raw),
              var components = URLComponents(string: sanitized) else {
            return nil
        }
        while components.path.count > 1 && components.path.hasSuffix("/") {
            components.path.removeLast()
        }
        if components.path == "/" {
            components.path = ""
        }
        return components.url?.absoluteString ?? sanitized
    }

    /// Returns true only when clearing an existing URL or switching to a valid URL with a different origin.
    static func originChanged(from old: String?, to new: String?) -> Bool {
        let oldTrimmed = old?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let newTrimmed = new?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        guard !oldTrimmed.isEmpty else { return false }
        guard !newTrimmed.isEmpty else { return true }
        guard case let .success(normalizedNew) = validate(newTrimmed),
              let oldOrigin = ToolsWeb.origin(of: oldTrimmed),
              let newOrigin = ToolsWeb.origin(of: normalizedNew) else {
            return false
        }
        return oldOrigin != newOrigin
    }
}

/// Write-only draft for saving a scoped tracker key. Never exposes the key in logs or mirrors.
struct TrackerTokenDraft: Equatable, Sendable {
    var token: String
    var account: String
    var url: String

    init(token: String = "", account: String = "", url: String = "") {
        self.token = token
        self.account = account
        self.url = url
    }

    static func validate(token: String, url: String) -> Result<(token: String, url: String?), TrackerValidationError> {
        let trimmedToken = token.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedToken.isEmpty else {
            return .failure(.emptyKey)
        }
        let trimmedURL = url.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmedURL.isEmpty {
            return .success((token: trimmedToken, url: nil))
        }
        switch TrackerURLValidator.validate(trimmedURL) {
        case let .success(normalized):
            return .success((token: trimmedToken, url: normalized))
        case .failure:
            return .failure(.invalidURL)
        }
    }

    static func showsOriginWarning(for adapter: TrackerAdapter, url: String) -> Bool {
        let trimmed = url.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        guard adapter.hasToken || adapter.isConnected else { return false }
        return TrackerURLValidator.originChanged(from: adapter.url, to: trimmed)
    }
}

extension TrackerTokenDraft: CustomStringConvertible, CustomDebugStringConvertible, CustomReflectable {
    var description: String {
        let keyState = token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "empty" : "redacted"
        let safeURL = TrackerAdapter.sanitizeURL(url) ?? "none"
        return "TrackerTokenDraft(key: \(keyState), account: \(account), url: \(safeURL))"
    }

    var debugDescription: String { description }

    var customMirror: Mirror {
        let keyState = token.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty ? "empty" : "redacted"
        let safeURL = TrackerAdapter.sanitizeURL(url) ?? "none"
        return Mirror(self, children: [
            (label: "key", value: keyState),
            (label: "account", value: account),
            (label: "url", value: safeURL),
        ])
    }
}

/// Editable draft for a project's `tracker_*` binding, leaving `host_*` fields untouched.
struct TrackerBindingDraft: Equatable, Sendable {
    var trackerKind: String?
    var trackerProject: String
    var trackerURL: String
    var trackerAccount: String

    init(
        trackerKind: String? = nil,
        trackerProject: String = "",
        trackerURL: String = "",
        trackerAccount: String = ""
    ) {
        self.trackerKind = Self.nonEmpty(trackerKind)
        self.trackerProject = trackerProject
        self.trackerURL = trackerURL
        self.trackerAccount = trackerAccount
    }

    init(binding: TrackerBinding) {
        self.init(
            trackerKind: binding.trackerKind,
            trackerProject: binding.trackerProject ?? "",
            trackerURL: binding.trackerURL ?? "",
            trackerAccount: binding.trackerAccount ?? ""
        )
    }

    func showsOriginWarning(from binding: TrackerBinding, adapter: TrackerAdapter?) -> Bool {
        guard let oldURL = binding.trackerURL, !oldURL.isEmpty else { return false }
        let hasCredentials = binding.trackerAccount != nil
            || adapter?.hasToken == true
            || adapter?.isConnected == true
        guard hasCredentials else { return false }
        let trimmedNew = trackerURL.trimmingCharacters(in: .whitespacesAndNewlines)
        return TrackerURLValidator.originChanged(from: oldURL, to: trimmedNew)
    }

    func makeUpdate(from binding: TrackerBinding) -> Result<TrackerBindingUpdate?, TrackerValidationError> {
        let nextKind = Self.nonEmpty(trackerKind)
        let nextProject = Self.nonEmpty(trackerProject)
        let nextAccount = Self.nonEmpty(trackerAccount)
        let rawURL = trackerURL.trimmingCharacters(in: .whitespacesAndNewlines)

        let nextURL: String?
        if rawURL.isEmpty {
            nextURL = nil
        } else {
            switch TrackerURLValidator.validate(rawURL) {
            case let .success(normalized):
                nextURL = normalized
            case .failure:
                return .failure(.invalidURL)
            }
        }

        let currentURL = TrackerURLValidator.normalize(binding.trackerURL)

        var update = TrackerBindingUpdate()
        var changed = false

        if nextKind != binding.trackerKind {
            if let nextKind {
                update.trackerKind = nextKind
            } else {
                update.clearTrackerKind = true
            }
            changed = true
        }
        if nextProject != binding.trackerProject {
            if let nextProject {
                update.trackerProject = nextProject
            } else {
                update.clearTrackerProject = true
            }
            changed = true
        }
        if nextURL != currentURL {
            if let nextURL {
                update.trackerURL = nextURL
            } else {
                update.clearTrackerURL = true
            }
            changed = true
        }
        if nextAccount != binding.trackerAccount {
            if let nextAccount {
                update.trackerAccount = nextAccount
            } else {
                update.clearTrackerAccount = true
            }
            changed = true
        }

        return .success(changed ? update : nil)
    }

    private static func nonEmpty(_ raw: String?) -> String? {
        guard let trimmed = raw?.trimmingCharacters(in: .whitespacesAndNewlines), !trimmed.isEmpty else {
            return nil
        }
        return trimmed
    }
}

enum TrackerLinkPRValidator {
    static func validate(issueKey: String, prURL: String) -> Result<(issueKey: String, prURL: String), TrackerValidationError> {
        let trimmedKey = issueKey.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedKey.isEmpty else {
            return .failure(.emptyIssueKey)
        }
        guard (try? MovingInPath.issueLinkPR(number: trimmedKey)) != nil else {
            return .failure(.invalidIssueKey)
        }

        let trimmedURL = prURL.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmedURL.isEmpty,
              let components = URLComponents(string: trimmedURL),
              components.scheme?.lowercased() == "https",
              let host = components.host, !host.isEmpty,
              components.user == nil,
              components.password == nil,
              let sanitized = TrackerAdapter.sanitizeURL(trimmedURL),
              WorkSteps.safeHTTPSURL(sanitized) != nil else {
            return .failure(.invalidPRURL)
        }
        return .success((issueKey: trimmedKey, prURL: sanitized))
    }
}

// MARK: - View-independent state and actions

@MainActor
@Observable
final class TrackersSettingsModel {
    private(set) var list = TrackerListModel()
    private(set) var isLoadingHosts = false
    private(set) var hasLoadedHosts = false
    private(set) var hostsUnsupported = false
    var hostsProblem: String?
    private(set) var busyAdapterIDs: Set<String> = []
    private(set) var adapterProblems: [String: String] = [:]

    private(set) var selectedProjectPath: String?
    private(set) var binding: TrackerBinding?
    var bindingDraft = TrackerBindingDraft()
    private(set) var isLoadingBinding = false
    private(set) var isSavingBinding = false
    private(set) var bindingUnsupported = false
    var bindingProblem: String?
    var bindingNotice: String?

    private(set) var issues: [TrackerIssue] = []
    private(set) var issuesTracker: String?
    private(set) var issuesEnabled: Bool?
    private(set) var issuesHasMore = false
    private(set) var issuesPage = 1
    var issueQuery = ""
    private(set) var loadedIssuesQuery = ""
    private(set) var isLoadingIssues = false
    private(set) var issuesUnsupported = false
    private(set) var issuesTrackerIgnored = false
    var issuesProblem: String?
    private(set) var hasLoadedIssues = false

    private(set) var linkPRUnsupported = false
    private(set) var isLinkingPR = false
    var linkPRProblem: String?
    var linkPRNotice: String?

    @ObservationIgnored private var client: (any TrackersSettingsClient)?
    @ObservationIgnored private var clientID: ObjectIdentifier?
    @ObservationIgnored private var connectionGeneration = -1
    @ObservationIgnored private var modelGeneration: UInt64 = 0
    @ObservationIgnored private var hostsReadGeneration: UInt64 = 0
    @ObservationIgnored private var hostsMutationEpoch: UInt64 = 0
    @ObservationIgnored private var nextMutationToken: UInt64 = 0
    @ObservationIgnored private var adapterMutationTokens: [String: UInt64] = [:]
    @ObservationIgnored private var bindingReadGeneration: UInt64 = 0
    @ObservationIgnored private var bindingSelectionGeneration: UInt64 = 0
    @ObservationIgnored private var bindingMutationEpoch: UInt64 = 0
    @ObservationIgnored private var activeBindingSaveToken: UInt64?
    @ObservationIgnored private var activeLinkPRToken: UInt64?
    @ObservationIgnored private var issuesGeneration: UInt64 = 0

    init(client: (any TrackersSettingsClient)? = nil) {
        self.client = client
        self.clientID = client.map { ObjectIdentifier($0) }
    }

    var groups: [TrackerListModel.Group] { list.groups }
    var adapters: [TrackerAdapter] { list.groupedDisplayAdapters }
    var issueCapableAdapters: [TrackerAdapter] {
        list.adapters
            .filter(\.supportsIssues)
            .sorted { lhs, rhs in
                if lhs.priority != rhs.priority { return lhs.priority < rhs.priority }
                return lhs.name.localizedCaseInsensitiveCompare(rhs.name) == .orderedAscending
            }
    }

    var effectiveIssueTracker: String? { binding?.effectiveIssueTracker }

    var hasWaitingSignIn: Bool {
        list.adapters.contains { adapter in
            adapter.authState == .waiting
                || adapter.signIn?.state == "waiting"
                || adapter.signIn?.state == "starting"
        }
    }

    var bindingHasChanges: Bool {
        guard let binding else { return false }
        switch bindingDraft.makeUpdate(from: binding) {
        case let .success(update): return update != nil
        case .failure: return true
        }
    }

    var bindingShowsOriginWarning: Bool {
        guard let binding else { return false }
        let currentAdapter = binding.effectiveIssueTracker.flatMap { adapter(id: $0) }
        return bindingDraft.showsOriginWarning(from: binding, adapter: currentAdapter)
    }

    func adapter(id: String) -> TrackerAdapter? {
        list.adapters.first { $0.id == id }
    }

    func bind(client: (any TrackersSettingsClient)?, connectionGeneration: Int) {
        let nextID = client.map { ObjectIdentifier($0) }
        guard nextID != clientID || connectionGeneration != self.connectionGeneration else {
            return
        }
        self.client = client
        self.clientID = nextID
        self.connectionGeneration = connectionGeneration
        modelGeneration &+= 1
        hostsReadGeneration &+= 1
        hostsMutationEpoch &+= 1
        adapterMutationTokens = [:]
        bindingReadGeneration &+= 1
        bindingSelectionGeneration &+= 1
        bindingMutationEpoch &+= 1
        activeBindingSaveToken = nil
        activeLinkPRToken = nil
        issuesGeneration &+= 1
        list = TrackerListModel()
        isLoadingHosts = false
        hasLoadedHosts = false
        hostsUnsupported = false
        hostsProblem = nil
        busyAdapterIDs = []
        adapterProblems = [:]
        binding = nil
        bindingDraft = TrackerBindingDraft()
        isLoadingBinding = false
        isSavingBinding = false
        bindingUnsupported = false
        bindingProblem = nil
        bindingNotice = nil
        issueQuery = ""
        resetIssues()
        linkPRUnsupported = false
        isLinkingPR = false
        linkPRProblem = nil
        linkPRNotice = nil
    }

    // MARK: - Adapters and auth

    func loadHosts(silent: Bool = false) async {
        guard let client else { return }
        hostsReadGeneration &+= 1
        let readGen = hostsReadGeneration
        let modelGen = modelGeneration
        let mutationEpoch = hostsMutationEpoch
        if !silent && !hasLoadedHosts {
            isLoadingHosts = true
        }
        defer {
            if modelGen == modelGeneration && readGen == hostsReadGeneration {
                isLoadingHosts = false
            }
        }
        do {
            let result = try await client.fetchHostsStatus()
            guard modelGen == modelGeneration,
                  readGen == hostsReadGeneration,
                  mutationEpoch == hostsMutationEpoch else { return }
            if !result.isSupported {
                hostsUnsupported = true
                list.adapters = []
                hostsProblem = nil
                hasLoadedHosts = true
                return
            }
            hostsUnsupported = false
            list.adapters = result.snapshot?.hosts ?? []
            hostsProblem = nil
            hasLoadedHosts = true
        } catch {
            guard modelGen == modelGeneration,
                  readGen == hostsReadGeneration,
                  mutationEpoch == hostsMutationEpoch,
                  !error.isCancellation else { return }
            if !silent {
                hostsProblem = Self.errorMessage(for: error)
            }
        }
    }

    func pollWaitingHosts(interval: Duration = .seconds(2)) async {
        while !Task.isCancelled && hasWaitingSignIn && !hostsUnsupported && client != nil {
            try? await Task.sleep(for: interval)
            guard !Task.isCancelled, hasWaitingSignIn else { return }
            await loadHosts(silent: true)
        }
    }

    func signIn(adapterID: String) async {
        guard let client, let claim = beginAdapterMutation(adapterID) else { return }
        defer { endAdapterMutation(adapterID, modelGen: claim.modelGen, token: claim.token) }
        do {
            let response = try await client.signInHost(id: adapterID)
            guard claim.modelGen == modelGeneration else { return }
            hostsMutationEpoch &+= 1
            if let updated = response.adapter {
                upsertAdapter(updated)
                if updated.signIn?.hasFailed == true, let line = updated.signIn?.line {
                    adapterProblems[adapterID] = line
                }
            } else if let signIn = response.signIn {
                applySignIn(signIn, to: adapterID)
            }
        } catch {
            guard claim.modelGen == modelGeneration, !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isOlderHelperRoute {
                hostsMutationEpoch &+= 1
                hostsUnsupported = true
            } else {
                adapterProblems[adapterID] = Self.errorMessage(for: error)
            }
        }
    }

    func cancelSignIn(adapterID: String) async {
        guard let client, let claim = beginAdapterMutation(adapterID) else { return }
        defer { endAdapterMutation(adapterID, modelGen: claim.modelGen, token: claim.token) }
        do {
            let updated = try await client.cancelHostSignIn(id: adapterID)
            guard claim.modelGen == modelGeneration else { return }
            hostsMutationEpoch &+= 1
            upsertAdapter(updated)
        } catch {
            guard claim.modelGen == modelGeneration, !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isOlderHelperRoute {
                hostsMutationEpoch &+= 1
                hostsUnsupported = true
            } else {
                adapterProblems[adapterID] = Self.errorMessage(for: error)
            }
        }
    }

    func saveToken(adapterID: String, token: String, account: String, url: String) async -> String? {
        await saveToken(adapterID: adapterID, draft: TrackerTokenDraft(token: token, account: account, url: url))
    }

    func saveToken(adapterID: String, draft: TrackerTokenDraft) async -> String? {
        guard let client else { return Copy.Agents.notConnected }
        let valid: (token: String, url: String?)
        switch TrackerTokenDraft.validate(token: draft.token, url: draft.url) {
        case let .success(result):
            valid = result
        case let .failure(validation):
            return validation.message
        }
        guard let claim = beginAdapterMutation(adapterID) else {
            return Copy.Screen.labelWaitForTheCurrentChangeToFinish // words: draft
        }
        defer { endAdapterMutation(adapterID, modelGen: claim.modelGen, token: claim.token) }
        do {
            let response = try await client.saveHostToken(
                id: adapterID,
                TrackerTokenRequest.save(valid.token, account: draft.account, url: valid.url)
            )
            guard claim.modelGen == modelGeneration else { return Copy.Agents.notConnected }
            hostsMutationEpoch &+= 1
            applyTokenResponse(response, to: adapterID, savedURL: valid.url)
            return nil
        } catch {
            guard claim.modelGen == modelGeneration else { return Copy.Agents.notConnected }
            if error.isCancellation {
                return Copy.Screen.labelCanceledBeforeSaving // words: draft
            }
            if let apiError = error as? APIError, apiError.isOlderHelperRoute {
                hostsMutationEpoch &+= 1
                hostsUnsupported = true
                return Copy.MovingIn.trackersUpdateMac
            }
            let message = Self.errorMessage(for: error)
            adapterProblems[adapterID] = message
            return message
        }
    }

    func removeToken(adapterID: String) async {
        guard let client, let claim = beginAdapterMutation(adapterID) else { return }
        defer { endAdapterMutation(adapterID, modelGen: claim.modelGen, token: claim.token) }
        do {
            let response = try await client.saveHostToken(id: adapterID, .clear)
            guard claim.modelGen == modelGeneration else { return }
            hostsMutationEpoch &+= 1
            applyTokenResponse(response, to: adapterID, savedURL: nil, cleared: true)
        } catch {
            guard claim.modelGen == modelGeneration, !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isOlderHelperRoute {
                hostsMutationEpoch &+= 1
                hostsUnsupported = true
            } else {
                adapterProblems[adapterID] = Self.errorMessage(for: error)
            }
        }
    }

    func dismissAdapterProblem(id: String) {
        adapterProblems.removeValue(forKey: id)
        if let index = list.adapters.firstIndex(where: { $0.id == id }),
           list.adapters[index].signIn?.hasFailed == true {
            list.adapters[index].signIn = nil
        }
    }

    // MARK: - Project binding

    func syncProjects(_ projects: [ProjectRow]) async {
        guard !hostsUnsupported else { return }
        if let current = selectedProjectPath, projects.contains(where: { $0.path == current }) {
            if binding == nil && !isLoadingBinding && !bindingUnsupported && client != nil {
                await loadBinding()
            }
            return
        }
        await selectProject(projects.first?.path)
    }

    func selectProject(_ path: String?) async {
        let normalized = path?.trimmingCharacters(in: .whitespacesAndNewlines)
        let target = (normalized?.isEmpty == false) ? normalized : nil
        guard target != selectedProjectPath || (target != nil && binding == nil) else { return }
        selectedProjectPath = target
        bindingSelectionGeneration &+= 1
        bindingReadGeneration &+= 1
        bindingMutationEpoch &+= 1
        activeBindingSaveToken = nil
        activeLinkPRToken = nil
        isLoadingBinding = false
        isSavingBinding = false
        isLinkingPR = false
        binding = nil
        bindingDraft = TrackerBindingDraft()
        bindingUnsupported = false
        bindingProblem = nil
        bindingNotice = nil
        issueQuery = ""
        resetIssues()
        linkPRProblem = nil
        linkPRNotice = nil
        if target != nil {
            await loadBinding()
        }
    }

    func loadBinding() async {
        guard let client, let path = selectedProjectPath else { return }
        bindingReadGeneration &+= 1
        let readGen = bindingReadGeneration
        let modelGen = modelGeneration
        let mutationEpoch = bindingMutationEpoch
        isLoadingBinding = true
        bindingProblem = nil
        defer {
            if modelGen == modelGeneration && readGen == bindingReadGeneration {
                isLoadingBinding = false
            }
        }
        do {
            let fetched = try await client.fetchTrackerBinding(path: path)
            guard modelGen == modelGeneration,
                  readGen == bindingReadGeneration,
                  mutationEpoch == bindingMutationEpoch else { return }
            binding = fetched
            bindingDraft = TrackerBindingDraft(binding: fetched)
            bindingUnsupported = false
            bindingProblem = nil
        } catch {
            guard modelGen == modelGeneration,
                  readGen == bindingReadGeneration,
                  mutationEpoch == bindingMutationEpoch,
                  !error.isCancellation else { return }
            if let apiError = error as? APIError, apiError.isOlderHelperRoute {
                bindingUnsupported = true
                binding = nil
                bindingProblem = nil
            } else {
                bindingUnsupported = false
                bindingProblem = Self.errorMessage(for: error)
            }
        }
    }

    @discardableResult
    func validateBindingDraft() -> Bool {
        guard let binding else { return false }
        switch bindingDraft.makeUpdate(from: binding) {
        case .success:
            bindingProblem = nil
            return true
        case let .failure(validation):
            bindingProblem = validation.message
            return false
        }
    }

    @discardableResult
    func saveBinding() async -> Bool {
        guard let client, let path = selectedProjectPath, let current = binding else { return false }
        guard !isSavingBinding else { return false }
        let update: TrackerBindingUpdate
        switch bindingDraft.makeUpdate(from: current) {
        case let .success(maybeUpdate):
            guard let maybeUpdate else { return true }
            update = maybeUpdate
        case let .failure(validation):
            bindingProblem = validation.message
            return false
        }
        let didChangeOrigin = bindingDraft.showsOriginWarning(
            from: current,
            adapter: current.effectiveIssueTracker.flatMap { adapter(id: $0) }
        )
        let modelGen = modelGeneration
        let selectionGen = bindingSelectionGeneration
        nextMutationToken &+= 1
        let saveToken = nextMutationToken
        activeBindingSaveToken = saveToken
        isSavingBinding = true
        bindingProblem = nil
        bindingNotice = nil
        defer {
            if modelGen == modelGeneration && activeBindingSaveToken == saveToken {
                activeBindingSaveToken = nil
                isSavingBinding = false
            }
        }
        do {
            let updated = try await client.updateTrackerBinding(update, path: path)
            if modelGen == modelGeneration && activeBindingSaveToken == saveToken {
                activeBindingSaveToken = nil
                isSavingBinding = false
            }
            guard modelGen == modelGeneration, selectionGen == bindingSelectionGeneration else { return false }
            if Self.helperIgnoredTrackerUpdate(update, returned: updated) {
                bindingProblem = Copy.MovingIn.trackersUpdateMac
                return false
            }
            bindingMutationEpoch &+= 1
            let targetChanged = updated.effectiveIssueTracker != current.effectiveIssueTracker
                || updated.trackerProject != current.trackerProject
                || TrackerURLValidator.normalize(updated.trackerURL) != TrackerURLValidator.normalize(current.trackerURL)
            binding = updated
            bindingDraft = TrackerBindingDraft(binding: updated)
            bindingNotice = (update.clearTrackerKind && updated.trackerKind == nil)
                ? Copy.MovingIn.trackersBindingCleared
                : Copy.MovingIn.trackersBindingSaved
            if targetChanged {
                resetIssues()
            }
            if didChangeOrigin {
                await loadHosts(silent: true)
            }
            return true
        } catch {
            guard modelGen == modelGeneration,
                  selectionGen == bindingSelectionGeneration,
                  !error.isCancellation else { return false }
            if let apiError = error as? APIError, apiError.isOlderHelperRoute {
                bindingMutationEpoch &+= 1
                bindingUnsupported = true
                bindingProblem = Copy.MovingIn.trackersUpdateMac
            } else {
                bindingProblem = Self.errorMessage(for: error)
            }
            return false
        }
    }

    func resetBindingDraft() {
        guard let binding else { return }
        bindingDraft = TrackerBindingDraft(binding: binding)
        bindingProblem = nil
        bindingNotice = nil
    }

    // MARK: - Issues and explicit PR link-back

    func loadIssues(page: Int = 1, append: Bool = false, query: String? = nil) async {
        guard let client, let path = selectedProjectPath else { return }
        let requestedTracker = binding?.effectiveIssueTracker
        guard requestedTracker != nil else { return }
        let effectiveQuery = append
            ? loadedIssuesQuery
            : (query ?? issueQuery).trimmingCharacters(in: .whitespacesAndNewlines)
        issuesGeneration &+= 1
        let generation = issuesGeneration
        let modelGen = modelGeneration
        let selectionGen = bindingSelectionGeneration
        isLoadingIssues = true
        if !append {
            issuesProblem = nil
        }
        defer {
            if modelGen == modelGeneration && generation == issuesGeneration {
                isLoadingIssues = false
            }
        }
        do {
            let result = try await client.fetchTrackerIssuesStatus(
                path: path,
                tracker: requestedTracker,
                query: effectiveQuery,
                state: "open",
                page: max(1, page)
            )
            guard modelGen == modelGeneration,
                  selectionGen == bindingSelectionGeneration,
                  generation == issuesGeneration else { return }
            if !result.isSupported {
                issuesUnsupported = true
                issuesTrackerIgnored = false
                issues = []
                loadedIssuesQuery = ""
                hasLoadedIssues = true
                return
            }
            if result.trackerIgnored {
                issuesUnsupported = false
                issuesTrackerIgnored = true
                issues = []
                issuesHasMore = false
                loadedIssuesQuery = ""
                issuesProblem = Copy.MovingIn.trackersUpdateMac
                hasLoadedIssues = true
                return
            }
            guard let response = result.response else { return }
            issuesUnsupported = false
            issuesTrackerIgnored = false
            issuesTracker = response.tracker ?? requestedTracker
            issuesEnabled = response.issuesEnabled
            issuesHasMore = response.hasMore
            issuesPage = response.page
            hasLoadedIssues = true
            if append {
                var seen = Set(issues.map(\.key))
                for issue in response.issues where seen.insert(issue.key).inserted {
                    issues.append(issue)
                }
            } else {
                loadedIssuesQuery = effectiveQuery
                issues = response.issues
            }
            issuesProblem = nil
        } catch {
            guard modelGen == modelGeneration,
                  selectionGen == bindingSelectionGeneration,
                  generation == issuesGeneration,
                  !error.isCancellation else { return }
            issuesProblem = Self.errorMessage(for: error)
        }
    }

    func linkPullRequest(issueKey: String, prURL: String) async -> String? {
        guard let client else { return Copy.Agents.notConnected }
        guard let path = selectedProjectPath else { return Copy.MovingIn.trackersIssuesUnavailable }
        let valid: (issueKey: String, prURL: String)
        switch TrackerLinkPRValidator.validate(issueKey: issueKey, prURL: prURL) {
        case let .success(result):
            valid = result
        case let .failure(validation):
            return validation.message
        }
        guard !isLinkingPR else {
            return Copy.Screen.labelWaitForTheCurrentChangeToFinish // words: draft
        }
        let tracker = issuesTracker ?? binding?.effectiveIssueTracker
        let request = LinkPullRequestRequest(path: path, prURL: valid.prURL, tracker: tracker)
        let modelGen = modelGeneration
        let selectionGen = bindingSelectionGeneration
        nextMutationToken &+= 1
        let linkToken = nextMutationToken
        activeLinkPRToken = linkToken
        isLinkingPR = true
        linkPRProblem = nil
        linkPRNotice = nil
        defer {
            if modelGen == modelGeneration && activeLinkPRToken == linkToken {
                activeLinkPRToken = nil
                isLinkingPR = false
            }
        }
        do {
            let result = try await client.linkPullRequestStatus(issueNumber: valid.issueKey, request)
            guard modelGen == modelGeneration, selectionGen == bindingSelectionGeneration else {
                return Copy.Agents.notConnected
            }
            if !result.isSupported {
                linkPRUnsupported = true
                linkPRProblem = Copy.MovingIn.trackersUpdateMac
                return Copy.MovingIn.trackersUpdateMac
            }
            guard let response = result.response, response.linked else {
                let message = Copy.MovingIn.trackersLinkPRFailed
                linkPRProblem = message
                return message
            }
            let linkedURL = TrackerAdapter.sanitizeURL(response.url)
                .flatMap { WorkSteps.safeHTTPSURL($0)?.absoluteString } ?? valid.prURL
            if let index = issues.firstIndex(where: {
                $0.key == valid.issueKey && ($0.tracker == nil || tracker == nil || $0.tracker == tracker)
            }) {
                issues[index].linkedPRURL = linkedURL
            }
            linkPRNotice = Copy.MovingIn.trackersLinkPRDone(valid.issueKey)
            return nil
        } catch {
            guard modelGen == modelGeneration, selectionGen == bindingSelectionGeneration else {
                return Copy.Agents.notConnected
            }
            if error.isCancellation {
                return Copy.Screen.labelCanceledBeforeLinking // words: draft
            }
            let message = Self.errorMessage(for: error)
            linkPRProblem = message
            return message
        }
    }

    // MARK: - Helpers

    private func beginAdapterMutation(_ adapterID: String) -> (modelGen: UInt64, token: UInt64)? {
        guard !busyAdapterIDs.contains(adapterID) else { return nil }
        nextMutationToken &+= 1
        let token = nextMutationToken
        adapterMutationTokens[adapterID] = token
        busyAdapterIDs.insert(adapterID)
        adapterProblems.removeValue(forKey: adapterID)
        return (modelGeneration, token)
    }

    private func endAdapterMutation(_ adapterID: String, modelGen: UInt64, token: UInt64) {
        guard modelGen == modelGeneration, adapterMutationTokens[adapterID] == token else { return }
        adapterMutationTokens.removeValue(forKey: adapterID)
        busyAdapterIDs.remove(adapterID)
    }

    private func resetIssues() {
        issuesGeneration &+= 1
        issues = []
        issuesTracker = nil
        issuesEnabled = nil
        issuesHasMore = false
        issuesPage = 1
        loadedIssuesQuery = ""
        isLoadingIssues = false
        issuesUnsupported = false
        issuesTrackerIgnored = false
        issuesProblem = nil
        hasLoadedIssues = false
    }

    private func upsertAdapter(_ updated: TrackerAdapter) {
        if let index = list.adapters.firstIndex(where: { $0.id == updated.id }) {
            list.adapters[index] = updated
        } else {
            list.adapters.append(updated)
        }
    }

    private func applySignIn(_ signIn: AgentInfo.SignIn, to id: String) {
        guard let index = list.adapters.firstIndex(where: { $0.id == id }) else { return }
        let state = signIn.state.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if signIn.hasFailed {
            list.adapters[index].signIn = signIn
            list.adapters[index].authState = .error
            list.adapters[index].signedIn = false
            if let line = signIn.line {
                adapterProblems[id] = line
            }
        } else if state == "waiting" || state == "starting" {
            list.adapters[index].signIn = signIn
            list.adapters[index].authState = .waiting
        } else if state == "signed_in" || state == "connected" || state == "done" {
            list.adapters[index].signIn = nil
            list.adapters[index].authState = .signedIn
            list.adapters[index].signedIn = true
            list.adapters[index].detail = nil
            adapterProblems.removeValue(forKey: id)
        } else {
            list.adapters[index].signIn = nil
            list.adapters[index].authState = .signedOut
            list.adapters[index].signedIn = false
            if let line = signIn.line {
                adapterProblems[id] = line
            }
        }
    }

    private func applyTokenResponse(
        _ response: TrackerTokenResponse,
        to id: String,
        savedURL: String?,
        cleared: Bool = false
    ) {
        guard let index = list.adapters.firstIndex(where: { $0.id == id }) else { return }
        let hadOriginChange = savedURL != nil
            && TrackerURLValidator.originChanged(from: list.adapters[index].url, to: savedURL)
        list.adapters[index].hasToken = response.hasToken
        list.adapters[index].signedIn = response.signedIn
        list.adapters[index].authState = response.signedIn ? .signedIn : .signedOut
        if cleared {
            list.adapters[index].account = response.account
        } else if let account = response.account {
            list.adapters[index].account = account
        } else if hadOriginChange {
            list.adapters[index].account = nil
        }
        if let savedURL {
            list.adapters[index].url = savedURL
        }
        list.adapters[index].detail = nil
        list.adapters[index].signIn = nil
    }

    private static func helperIgnoredTrackerUpdate(_ update: TrackerBindingUpdate, returned: TrackerBinding) -> Bool {
        if let kind = update.trackerKind, returned.trackerKind != kind { return true }
        if update.clearTrackerKind && returned.trackerKind != nil { return true }
        if let project = update.trackerProject, returned.trackerProject != project { return true }
        if update.clearTrackerProject && returned.trackerProject != nil { return true }
        if let url = update.trackerURL,
           TrackerURLValidator.normalize(returned.trackerURL) != TrackerURLValidator.normalize(url) { return true }
        if update.clearTrackerURL && returned.trackerURL != nil { return true }
        if let account = update.trackerAccount, returned.trackerAccount != account { return true }
        if update.clearTrackerAccount && returned.trackerAccount != nil { return true }
        return false
    }

    static func errorMessage(for error: Error) -> String {
        if let apiError = error as? APIError, apiError.isOlderHelperRoute {
            return Copy.MovingIn.trackersUpdateMac
        }
        return AgentManagementSupport.errorMessage(for: error)
    }
}

// MARK: - Views

struct TrackersSettingsView: View {
    private struct LinkPRSheetTarget: Identifiable {
        let id = UUID()
        let issueKey: String
    }

    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize
    @Environment(\.openURL) private var openURL

    @State private var model = TrackersSettingsModel()
    @State private var tokenSheetAdapter: TrackerAdapter?
    @State private var pendingRemoveKeyAdapter: TrackerAdapter?
    @State private var pendingSignOutAdapter: TrackerAdapter?
    @State private var confirmsOriginChangeSave = false
    @State private var linkPRTarget: LinkPRSheetTarget?
    @State private var copiedCommandAdapterID: String?
    @State private var copiedCodeAdapterID: String?

    var body: some View {
        PageScroll {
            if let notice = HelperNotice(app.supervisor.state) {
                NoticeView(notice: notice)
                    .padding(.bottom, 16)
            }

            headerSection

            if app.isOldHelper || model.hostsUnsupported {
                emptyRow(Copy.MovingIn.trackersUpdateMac)
                Rule()
            } else if !app.isConnected {
                disconnectedSection
            } else {
                adaptersSection
                projectBindingSection
            }
        }
        .onAppear {
            syncAndPrepare()
        }
        .task(id: "\(app.connectionGeneration)|\(app.isConnected)|\(app.isOldHelper)") {
            syncAndPrepare()
            guard app.isConnected, !app.isOldHelper else { return }
            async let hosts: Void = model.loadHosts()
            async let projects: Void = app.loadProjects()
            _ = await (hosts, projects)
            guard !model.hostsUnsupported else { return }
            await model.syncProjects(app.projects)
        }
        .onChange(of: app.projects) { _, projects in
            guard app.isConnected, !app.isOldHelper, !model.hostsUnsupported else { return }
            Task { await model.syncProjects(projects) }
        }
        .task(id: "\(app.connectionGeneration)|\(model.hasWaitingSignIn)|\(app.isConnected)") {
            guard app.isConnected, !app.isOldHelper, model.hasWaitingSignIn else { return }
            await model.pollWaitingHosts()
        }
        .sheet(item: $tokenSheetAdapter) { adapter in
            TrackerTokenSheet(adapter: adapter, model: model)
        }
        .sheet(item: $linkPRTarget) { target in
            LinkPullRequestSheet(
                issueKey: target.issueKey,
                trackerName: trackerDisplayName(for: model.issuesTracker ?? model.effectiveIssueTracker),
                model: model
            )
        }
        .confirmationDialog(
            removeKeyTitle(pendingRemoveKeyAdapter),
            isPresented: Binding(
                get: { pendingRemoveKeyAdapter != nil },
                set: { if !$0 { pendingRemoveKeyAdapter = nil } }
            ),
            titleVisibility: .visible,
            presenting: pendingRemoveKeyAdapter
        ) { adapter in
            Button(Copy.MovingIn.trackersRemoveKey, role: .destructive) {
                Task { await model.removeToken(adapterID: adapter.id) }
            }
            Button(Copy.Agents.cancel, role: .cancel) {}
        } message: { _ in
            Text(Copy.MovingIn.trackersRemoveKeyNote)
        }
        .confirmationDialog(
            signOutTitle(pendingSignOutAdapter),
            isPresented: Binding(
                get: { pendingSignOutAdapter != nil },
                set: { if !$0 { pendingSignOutAdapter = nil } }
            ),
            titleVisibility: .visible,
            presenting: pendingSignOutAdapter
        ) { adapter in
            Button(Copy.MovingIn.trackersSignOut, role: .destructive) {
                Task { await model.cancelSignIn(adapterID: adapter.id) }
            }
            Button(Copy.Agents.cancel, role: .cancel) {}
        } message: { _ in
            Text(Copy.MovingIn.trackersSignOutNote)
        }
        .confirmationDialog(
            Copy.MovingIn.trackersChangeOriginTitle,
            isPresented: $confirmsOriginChangeSave,
            titleVisibility: .visible
        ) {
            Button(Copy.MovingIn.trackersChangeOriginConfirm, role: .destructive) {
                Task { await model.saveBinding() }
            }
            Button(Copy.Agents.cancel, role: .cancel) {}
        } message: {
            Text(Copy.MovingIn.trackersOriginChangeWarning)
        }
    }

    private func syncAndPrepare() {
        model.bind(client: app.client, connectionGeneration: app.connectionGeneration)
    }

    private var headerSection: some View {
        VStack(alignment: .leading, spacing: 6) {
            MacLabel(Copy.MovingIn.trackersTitle)
            Text(Copy.MovingIn.trackersAuthNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
        }
        .padding(.bottom, 12)
    }

    private var disconnectedSection: some View {
        VStack(alignment: .leading, spacing: 10) {
            Text(Copy.Agents.notConnected)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            Button(Copy.MovingIn.tryAgain) {
                app.refresh(all: true)
            }
            .buttonStyle(.macPill(isFilled: false, height: 28))
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
    }

    // MARK: - Adapters

    @ViewBuilder
    private var adaptersSection: some View {
        if let problem = model.hostsProblem {
            VStack(alignment: .leading, spacing: 8) {
                ProblemLine(text: problem) { model.hostsProblem = nil }
                Button(Copy.MovingIn.tryAgain) {
                    Task { await model.loadHosts() }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
            }
            .padding(.bottom, 14)
        }

        if model.isLoadingHosts && model.adapters.isEmpty {
            HStack(spacing: 10) {
                TurningArc(size: 14, lineWidth: 1.5)
                Text(Copy.MovingIn.trackersChecking)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
            }
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
        } else if model.adapters.isEmpty {
            emptyRow(Copy.MovingIn.trackersEmpty)
            Rule()
        } else {
            ForEach(Array(model.groups.enumerated()), id: \.element.id) { index, group in
                MacLabel(groupTitle(group.kind))
                    .padding(.top, index == 0 ? 4 : 20)
                    .padding(.bottom, 6)
                ForEach(group.adapters) { adapter in
                    adapterRow(adapter)
                }
                Rule()
            }
        }
    }

    private func groupTitle(_ kind: TrackerListModel.GroupKind) -> String {
        switch kind {
        case .connected: return Copy.MovingIn.trackersConnectedHeading
        case .available: return Copy.MovingIn.trackersAvailableHeading
        }
    }

    private func adapterRow(_ adapter: TrackerAdapter) -> some View {
        let isBusy = model.busyAdapterIDs.contains(adapter.id)
        let problem = model.adapterProblems[adapter.id]
        let signIn = adapter.signIn
        let isSignInHere = signIn?.on == nil || signIn?.on == AgentInfo.Device.mac.rawValue

        return VStack(alignment: .leading, spacing: 8) {
            adapterHeader(adapter)

            if !adapter.capabilityLabel.isEmpty {
                Text(adapter.capabilityLabel)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let url = adapter.url {
                Text(verbatim: url)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.dim)
                    .lineLimit(1)
                    .truncationMode(.middle)
                    .help(url)
            }

            if let signIn, !signIn.hasFailed {
                activeSignInBlock(adapter: adapter, signIn: signIn, isHere: isSignInHere, isBusy: isBusy)
            } else {
                if let problem {
                    ProblemLine(text: problem) { model.dismissAdapterProblem(id: adapter.id) }
                } else if let line = signIn?.line, signIn?.hasFailed == true {
                    ProblemLine(text: line) { model.dismissAdapterProblem(id: adapter.id) }
                }
                adapterActions(adapter, isBusy: isBusy)
                if adapter.authKind == .cli,
                   !adapter.isConnected,
                   adapter.authState == .unavailable,
                   let command = adapter.signInCommand {
                    Text(verbatim: command)
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.dim)
                        .textSelection(.enabled)
                        .fixedSize(horizontal: false, vertical: true)
                }
            }
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    @ViewBuilder
    private func adapterHeader(_ adapter: TrackerAdapter) -> some View {
        let statusColor = adapter.needsAttention ? HG.bad : HG.muted
        if typeSize.isAccessibilitySize {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: adapter.name)
                    .type(.macRowStrong)
                    .foregroundStyle(HG.ink)
                    .help(adapter.name)
                    .accessibilityAddTraits(.isHeader)
                Text(adapter.statusLabel)
                    .type(.macNote)
                    .foregroundStyle(statusColor)
                    .fixedSize(horizontal: false, vertical: true)
            }
        } else {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(verbatim: adapter.name)
                    .type(.macRowStrong)
                    .foregroundStyle(HG.ink)
                    .lineLimit(2)
                    .help(adapter.name)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                Text(adapter.statusLabel)
                    .type(.macNote)
                    .foregroundStyle(statusColor)
                    .multilineTextAlignment(.trailing)
                    .fixedSize(horizontal: false, vertical: true)
            }
        }
    }

    @ViewBuilder
    private func activeSignInBlock(
        adapter: TrackerAdapter,
        signIn: AgentInfo.SignIn,
        isHere: Bool,
        isBusy: Bool
    ) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            if let line = signIn.line {
                Text.marked(line, code: Sized.mono, HG.muted)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if isHere, let code = signIn.code {
                Text(verbatim: code)
                    .type(Sized.code)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .accessibilityLabel(Copy.Agents.code)
                    .accessibilityValue(code.map(String.init).joined(separator: " "))
            }
            ViewThatFits(in: .horizontal) {
                HStack(spacing: 12) { signInButtons(adapter: adapter, signIn: signIn, isHere: isHere, isBusy: isBusy) }
                VStack(alignment: .leading, spacing: 6) { signInButtons(adapter: adapter, signIn: signIn, isHere: isHere, isBusy: isBusy) }
            }
        }
    }

    @ViewBuilder
    private func signInButtons(
        adapter: TrackerAdapter,
        signIn: AgentInfo.SignIn,
        isHere: Bool,
        isBusy: Bool
    ) -> some View {
        if isHere, let link = WorkSteps.safeHTTPSURL(signIn.link) {
            Button(Copy.MovingIn.trackersOpenSignInPage) { openURL(link) }
                .buttonStyle(.macPill(isFilled: false, height: 28))
        }
        if isHere, let code = signIn.code {
            Button(copiedCodeAdapterID == adapter.id ? Copy.Agents.copied : Copy.Agents.copyCode) {
                copyCode(code, for: adapter.id)
            }
            .buttonStyle(.macQuiet(HG.ink))
        }
        Button(Copy.Agents.cancel) {
            Task { await model.cancelSignIn(adapterID: adapter.id) }
        }
        .buttonStyle(.macQuiet(HG.muted))
        .disabled(isBusy)
    }

    @ViewBuilder
    private func adapterActions(_ adapter: TrackerAdapter, isBusy: Bool) -> some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 12) { adapterActionButtons(adapter, isBusy: isBusy) }
            VStack(alignment: .leading, spacing: 6) { adapterActionButtons(adapter, isBusy: isBusy) }
        }
    }

    @ViewBuilder
    private func adapterActionButtons(_ adapter: TrackerAdapter, isBusy: Bool) -> some View {
        switch adapter.authKind {
        case .cli:
            if adapter.isConnected {
                Button(Copy.MovingIn.trackersSignOut) {
                    pendingSignOutAdapter = adapter
                }
                .buttonStyle(.macQuiet(HG.muted))
                .disabled(isBusy)
            } else {
                if adapter.authState != .unavailable {
                    Button(Copy.MovingIn.trackersSignIn) {
                        Task { await model.signIn(adapterID: adapter.id) }
                    }
                    .buttonStyle(.macPill(isFilled: false, height: 28))
                    .disabled(isBusy)
                }
                if let command = adapter.signInCommand {
                    Button(copiedCommandAdapterID == adapter.id ? Copy.Agents.copied : Copy.MovingIn.trackersCopyCommand) {
                        copyCommand(command, for: adapter.id)
                    }
                    .buttonStyle(.macQuiet(HG.accentText))
                }
            }
        case .oauth:
            if adapter.isConnected {
                Button(Copy.MovingIn.trackersSignOut) {
                    pendingSignOutAdapter = adapter
                }
                .buttonStyle(.macQuiet(HG.muted))
                .disabled(isBusy)
            } else if adapter.authState != .unavailable {
                Button(Copy.MovingIn.trackersSignIn) {
                    Task { await model.signIn(adapterID: adapter.id) }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .disabled(isBusy)
            }
        case .token:
            Button(Copy.MovingIn.trackersSaveKey) {
                tokenSheetAdapter = adapter
            }
            .buttonStyle(.macPill(isFilled: false, height: 28))
            .disabled(isBusy)
            if adapter.hasToken {
                Button(Copy.MovingIn.trackersRemoveKey) {
                    pendingRemoveKeyAdapter = adapter
                }
                .buttonStyle(.macQuiet(HG.bad))
                .disabled(isBusy)
            }
        case .none, .unknown:
            EmptyView()
        }
    }

    // MARK: - Project binding

    @ViewBuilder
    private var projectBindingSection: some View {
        MacLabel(Copy.MovingIn.trackersProjectBindingHeading)
            .padding(.top, 28)
            .padding(.bottom, 6)

        if app.projects.isEmpty {
            emptyRow(Copy.MovingIn.trackersNoProjects)
            Rule()
        } else {
            projectPickerRow
            if model.bindingUnsupported {
                emptyRow(Copy.MovingIn.trackersUpdateMac)
                Rule()
            } else if model.isLoadingBinding && model.binding == nil {
                emptyRow(Copy.MovingIn.trackersChecking)
                Rule()
            } else if let binding = model.binding {
                bindingForm(binding)
                issuesAndLinkPRSection(binding)
            } else if let problem = model.bindingProblem {
                ProblemLine(text: problem) { model.bindingProblem = nil }
                    .padding(.vertical, 10)
                Rule()
            }
        }
    }

    private var projectPickerRow: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(app.projects) { project in
                MacChoiceRow(
                    title: project.name,
                    note: PathWords.short(project.path),
                    isOn: model.selectedProjectPath == project.path,
                    hasRule: project.id != app.projects.first?.id
                ) {
                    Task { await model.selectProject(project.path) }
                }
            }
            Rule()
        }
    }

    private func bindingForm(_ binding: TrackerBinding) -> some View {
        @Bindable var model = model
        let hostName = binding.hostKind.map { trackerDisplayName(for: $0) } ?? Copy.MovingIn.trackersGitHostNone
        let hostNote = [binding.hostAccount, binding.hostURL].compactMap { $0 }.joined(separator: ", ")

        return VStack(alignment: .leading, spacing: 12) {
            Group {
                if typeSize.isAccessibilitySize {
                    VStack(alignment: .leading, spacing: 2) {
                        MacRowText(
                            title: Copy.MovingIn.trackersGitHostLabel,
                            note: hostNote.isEmpty ? nil : hostNote
                        )
                        Text(verbatim: hostName)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                    }
                } else {
                    HStack(alignment: .firstTextBaseline, spacing: 12) {
                        MacRowText(
                            title: Copy.MovingIn.trackersGitHostLabel,
                            note: hostNote.isEmpty ? nil : hostNote
                        )
                        Text(verbatim: hostName)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize()
                    }
                }
            }
            .padding(.top, 10)

            VStack(alignment: .leading, spacing: 0) {
                MacLabel(Copy.MovingIn.trackersIssueTrackerLabel)
                    .padding(.bottom, 6)
                MacChoiceRow(
                    title: Copy.MovingIn.trackersSameAsGitHost,
                    isOn: model.bindingDraft.trackerKind == nil,
                    hasRule: false
                ) {
                    model.bindingDraft.trackerKind = nil
                }
                ForEach(model.issueCapableAdapters) { adapter in
                    MacChoiceRow(
                        title: adapter.name,
                        note: adapter.isPureTracker ? Copy.MovingIn.trackersCapIssuesOnly : nil,
                        isOn: model.bindingDraft.trackerKind == adapter.id
                    ) {
                        model.bindingDraft.trackerKind = adapter.id
                    }
                }
                Rule()
            }

            TrackerSheetField(
                label: Copy.MovingIn.trackersProjectKeyField,
                placeholder: Copy.MovingIn.trackersProjectKeyPlaceholder,
                text: $model.bindingDraft.trackerProject,
                isMono: true
            )

            TrackerSheetField(
                label: Copy.MovingIn.trackersAccountField,
                placeholder: "",
                text: $model.bindingDraft.trackerAccount
            )

            TrackerSheetField(
                label: Copy.MovingIn.trackersServerURLField,
                placeholder: Copy.MovingIn.trackersServerURLPlaceholder,
                text: $model.bindingDraft.trackerURL,
                isMono: true
            )

            if model.bindingShowsOriginWarning {
                Text(Copy.MovingIn.trackersOriginChangeWarning)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
            }

            if let problem = model.bindingProblem {
                ProblemLine(text: problem) { model.bindingProblem = nil }
            } else if let notice = model.bindingNotice {
                ProblemLine(text: notice, isProblem: false) { model.bindingNotice = nil }
            }

            HStack(spacing: 12) {
                Button(model.isSavingBinding ? Copy.Agents.saving : Copy.Project.save) {
                    guard model.validateBindingDraft() else { return }
                    if model.bindingShowsOriginWarning {
                        confirmsOriginChangeSave = true
                    } else {
                        Task { await model.saveBinding() }
                    }
                }
                .buttonStyle(.macPill(isFilled: false, height: 28))
                .disabled(model.isSavingBinding || !model.bindingHasChanges)

                if model.bindingHasChanges {
                    Button(Copy.MovingIn.keyboardReset) {
                        model.resetBindingDraft()
                    }
                    .buttonStyle(.macQuiet(HG.muted))
                    .disabled(model.isSavingBinding)
                }
            }
            .padding(.bottom, 8)
            Rule()
        }
    }

    // MARK: - Issues and explicit PR link-back

    @ViewBuilder
    private func issuesAndLinkPRSection(_ binding: TrackerBinding) -> some View {
        @Bindable var model = model
        let effective = binding.effectiveIssueTracker

        VStack(alignment: .leading, spacing: 10) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    MacLabel(Copy.Issues.heading, trailing: effective.map { trackerDisplayName(for: $0) })
                    if effective != nil, !model.issuesUnsupported {
                        loadIssuesButton
                    }
                }
                VStack(alignment: .leading, spacing: 4) {
                    MacLabel(Copy.Issues.heading, trailing: effective.map { trackerDisplayName(for: $0) })
                    if effective != nil, !model.issuesUnsupported {
                        loadIssuesButton
                    }
                }
            }
            .padding(.top, 20)

            if effective == nil {
                Text(Copy.Screen.labelChooseATrackerOrGitHostTo) // words: draft
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
            } else if model.issuesUnsupported || model.issuesTrackerIgnored {
                Text(Copy.MovingIn.trackersUpdateMac)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
            } else {
                HStack(spacing: 10) {
                    TextField(
                        "",
                        text: $model.issueQuery,
                        prompt: Text(Copy.Issues.searchPrompt).foregroundStyle(HG.dim)
                    )
                    .textFieldStyle(.plain)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 12)
                    .frame(height: 32)
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.dim, lineWidth: 1) }
                    .accessibilityLabel(Copy.Issues.searchPrompt)
                    .onSubmit {
                        Task { await model.loadIssues(page: 1, append: false, query: model.issueQuery) }
                    }
                }

                if model.issuesEnabled == false {
                    let message = (model.issuesTracker ?? effective) == "bitbucket"
                        ? Copy.MovingIn.trackersBitbucketNoIssues
                        : Copy.MovingIn.trackersIssuesUnavailable
                    Text(message)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }

                if let problem = model.issuesProblem {
                    ProblemLine(text: problem) { model.issuesProblem = nil }
                }
                if let problem = model.linkPRProblem {
                    ProblemLine(text: problem) { model.linkPRProblem = nil }
                } else if let notice = model.linkPRNotice {
                    ProblemLine(text: notice, isProblem: false) { model.linkPRNotice = nil }
                }

                if model.isLoadingIssues && model.issues.isEmpty {
                    HStack(spacing: 10) {
                        TurningArc(size: 14, lineWidth: 1.5)
                        Text(Copy.Issues.checking)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                    }
                } else if model.hasLoadedIssues && model.issues.isEmpty && model.issuesEnabled != false {
                    Text(Copy.Issues.empty)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                } else if !model.issues.isEmpty {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(model.issues) { issue in
                            issueRow(issue)
                        }
                    }
                    Rule()
                    if model.issuesHasMore {
                        Button(Copy.MovingIn.importShowMore) {
                            Task {
                                await model.loadIssues(
                                    page: model.issuesPage + 1,
                                    append: true
                                )
                            }
                        }
                        .buttonStyle(.macQuiet(HG.accentText))
                        .disabled(model.isLoadingIssues)
                    }
                }
            }
        }
    }

    private var loadIssuesButton: some View {
        Button(model.isLoadingIssues ? Copy.Issues.checking : Copy.Screen.labelLoadIssues) { // words: draft
            Task { await model.loadIssues(page: 1, append: false, query: model.issueQuery) }
        }
        .buttonStyle(.macQuiet(HG.accentText))
        .disabled(model.isLoadingIssues)
        .fixedSize()
    }

    private func issueRow(_ issue: TrackerIssue) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            ViewThatFits(in: .horizontal) {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    issueHeading(issue)
                    Spacer(minLength: 8)
                    if !model.linkPRUnsupported {
                        linkPRButton(issue)
                    }
                }
                VStack(alignment: .leading, spacing: 4) {
                    issueHeading(issue)
                    if !model.linkPRUnsupported {
                        linkPRButton(issue)
                    }
                }
            }
            if issue.tainted {
                Text(Copy.Issues.taintedNote)
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if let prURL = issue.safeLinkedPRURL {
                Button {
                    openURL(prURL)
                } label: {
                    Text(verbatim: prURL.absoluteString)
                        .lineLimit(1)
                        .truncationMode(.middle)
                }
                .buttonStyle(.macQuiet(HG.accentText, .macMonoSmall, height: 22))
                .help(prURL.absoluteString)
            }
        }
        .padding(.vertical, 10)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
    }

    private func issueHeading(_ issue: TrackerIssue) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 8) {
            Text(verbatim: issue.key)
                .type(.macMonoSmall)
                .foregroundStyle(HG.dim)
                .fixedSize()
            Text(verbatim: issue.title)
                .type(.macRow)
                .foregroundStyle(HG.ink)
                .lineLimit(2)
                .help(issue.title)
        }
    }

    private func linkPRButton(_ issue: TrackerIssue) -> some View {
        Button(Copy.MovingIn.trackersLinkPR) {
            linkPRTarget = LinkPRSheetTarget(issueKey: issue.key)
        }
        .buttonStyle(.macPill(isFilled: false, height: 28))
        .disabled(model.isLinkingPR)
    }

    // MARK: - Helpers

    private func emptyRow(_ text: String) -> some View {
        Text(text)
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.vertical, 12)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
    }

    private func trackerDisplayName(for id: String?) -> String {
        guard let id else { return "" }
        return model.adapter(id: id)?.name ?? TrackerAdapter.displayName(for: id)
    }

    private func removeKeyTitle(_ adapter: TrackerAdapter?) -> String {
        guard let adapter else { return "" }
        return Copy.MovingIn.trackersRemoveKeyTitle(adapter.name)
    }

    private func signOutTitle(_ adapter: TrackerAdapter?) -> String {
        guard let adapter else { return "" }
        return Copy.MovingIn.trackersSignOutTitle(adapter.name)
    }

    private func copyCommand(_ command: String, for id: String) {
        Clipboard.copy(command)
        copiedCommandAdapterID = id
        Task {
            try? await Task.sleep(for: .seconds(2))
            if copiedCommandAdapterID == id { copiedCommandAdapterID = nil }
        }
    }

    private func copyCode(_ code: String, for id: String) {
        Clipboard.copy(code)
        copiedCodeAdapterID = id
        Task {
            try? await Task.sleep(for: .seconds(2))
            if copiedCodeAdapterID == id { copiedCodeAdapterID = nil }
        }
    }
}

// MARK: - Sheets

private struct TrackerTokenSheet: View {
    @Environment(\.dismiss) private var dismiss

    let adapter: TrackerAdapter
    let model: TrackersSettingsModel

    @State private var draft: TrackerTokenDraft
    @State private var problem: String?
    @State private var isSaving = false

    init(adapter: TrackerAdapter, model: TrackersSettingsModel) {
        self.adapter = adapter
        self.model = model
        _draft = State(initialValue: TrackerTokenDraft(
            token: "",
            account: adapter.account ?? "",
            url: adapter.url ?? ""
        ))
    }

    private var showsOriginWarning: Bool {
        TrackerTokenDraft.showsOriginWarning(for: adapter, url: draft.url)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(adapter.name)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.MovingIn.trackersAuthNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)

            VStack(alignment: .leading, spacing: 6) {
                MacLabel(Copy.MovingIn.trackersKeyField)
                SecureField(
                    "",
                    text: $draft.token,
                    prompt: Text(adapter.hasToken ? Copy.Screen.labelEnterNewKeyToReplace : Copy.MovingIn.trackersKeyPlaceholder).foregroundStyle(HG.dim) // words: draft
                )
                .textFieldStyle(.plain)
                .type(.macMono)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .frame(height: 36)
                .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.dim, lineWidth: 1) }
                .accessibilityLabel(Copy.MovingIn.trackersKeyField)
            }
            .padding(.top, 16)

            TrackerSheetField(
                label: Copy.MovingIn.trackersAccountField,
                placeholder: "",
                text: $draft.account
            )
            .padding(.top, 12)

            TrackerSheetField(
                label: Copy.MovingIn.trackersServerURLField,
                placeholder: Copy.MovingIn.trackersServerURLPlaceholder,
                text: $draft.url,
                isMono: true
            )
            .padding(.top, 12)

            if showsOriginWarning {
                Text(Copy.MovingIn.trackersOriginChangeWarning)
                    .type(.macNote)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, 10)
            }

            if let problem {
                ProblemLine(text: problem) { self.problem = nil }
                    .padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agents.cancel) {
                    draft.token = ""
                    dismiss()
                }
                .buttonStyle(.macPill(isFilled: false))
                .keyboardShortcut(.cancelAction)
                Button(isSaving ? Copy.Agents.saving : Copy.MovingIn.trackersSaveKey) {
                    save()
                }
                .buttonStyle(.macPill(isFilled: true))
                .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .disabled(isSaving)
        .padding(26)
        .frame(width: 460, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onDisappear { draft.token = "" }
    }

    private func save() {
        problem = nil
        isSaving = true
        let submission = draft
        Task {
            let error = await model.saveToken(adapterID: adapter.id, draft: submission)
            isSaving = false
            if let error {
                problem = error
            } else {
                draft.token = ""
                dismiss()
            }
        }
    }
}

private struct LinkPullRequestSheet: View {
    @Environment(\.dismiss) private var dismiss

    let issueKey: String
    let trackerName: String
    let model: TrackersSettingsModel

    @State private var prURL = ""
    @State private var problem: String?
    @State private var isSubmitting = false

    private var previewURL: String? {
        if case let .success(valid) = TrackerLinkPRValidator.validate(issueKey: issueKey, prURL: prURL) {
            return valid.prURL
        }
        return nil
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(Copy.MovingIn.trackersLinkPRConfirmTitle(issueKey, tracker: trackerName))
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Text(Copy.Screen.labelNothingIsSentUntilYouConfirm) // words: draft
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.top, 8)

            TrackerSheetField(
                label: Copy.MovingIn.trackersPRURLField,
                placeholder: Copy.MovingIn.trackersPRURLPlaceholder,
                text: $prURL,
                isMono: true
            )
            .padding(.top, 16)

            if let previewURL {
                Text(verbatim: previewURL)
                    .type(.macMonoSmall)
                    .foregroundStyle(HG.dim)
                    .lineLimit(2)
                    .truncationMode(.middle)
                    .padding(.top, 8)
            }

            if let problem {
                ProblemLine(text: problem) { self.problem = nil }
                    .padding(.top, 12)
            }

            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Agents.cancel) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(isSubmitting ? Copy.Agents.saving : Copy.MovingIn.trackersLinkPRConfirmButton) {
                    submit()
                }
                .buttonStyle(.macPill(isFilled: true))
                .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .disabled(isSubmitting)
        .padding(26)
        .frame(width: 480, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }

    private func submit() {
        problem = nil
        isSubmitting = true
        Task {
            let error = await model.linkPullRequest(issueKey: issueKey, prURL: prURL)
            isSubmitting = false
            if let error {
                problem = error
            } else {
                dismiss()
            }
        }
    }
}

private struct TrackerSheetField: View {
    let label: String
    let placeholder: String
    @Binding var text: String
    var isMono = false

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            MacLabel(label)
            TextField("", text: $text, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(isMono ? .macMono : .macBody)
                .foregroundStyle(HG.ink)
                .padding(.horizontal, 12)
                .frame(height: 36)
                .overlay { RoundedRectangle(cornerRadius: 9).strokeBorder(HG.dim, lineWidth: 1) }
                .accessibilityLabel(label)
        }
    }
}
