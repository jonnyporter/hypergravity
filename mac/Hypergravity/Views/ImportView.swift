import AppKit
import Observation
import SwiftUI

/// Lightweight probe behind the `StartView` entry link so older helpers (404/405) hide it.
@MainActor
@Observable
final class ImportEntryModel {
    private(set) var isSupported = false
    private(set) var total = 0
    @ObservationIgnored private var probeGeneration: UInt64 = 0
    @ObservationIgnored private var lastConnectionGeneration: Int?

    var showsLink: Bool { isSupported }
    var countText: String? { total > 0 ? CountWords.number(total) : nil }

    func reset() {
        probeGeneration &+= 1
        lastConnectionGeneration = nil
        isSupported = false
        total = 0
    }

    func probe(
        helper: (any MovingInHelper)?,
        isConnected: Bool,
        isOldHelper: Bool,
        connectionGeneration: Int? = nil
    ) async {
        guard isConnected, !isOldHelper, let helper else {
            reset()
            return
        }
        if let connectionGeneration, lastConnectionGeneration != connectionGeneration {
            isSupported = false
            total = 0
            lastConnectionGeneration = connectionGeneration
        }
        probeGeneration &+= 1
        let token = probeGeneration
        do {
            let result = try await helper.fetchImportsStatus(query: "", source: nil, offset: 0, limit: 1)
            guard token == probeGeneration, !Task.isCancelled else { return }
            isSupported = result.isSupported
            total = result.isSupported ? max(0, result.snapshot?.total ?? 0) : 0
        } catch {
            guard token == probeGeneration, !error.isCancellation else { return }
            // Keep the last known link state across transient failures on the same helper.
        }
    }
}

/// Shared draft formatting when continuing from a cached summary after the original file was removed.
enum ImportSheetModel {
    static func summaryDraft(for item: ImportedConversation) -> String {
        let heading = item.title.trimmingCharacters(in: .whitespacesAndNewlines)
        let summary = item.summary.trimmingCharacters(in: .whitespacesAndNewlines)
        if !summary.isEmpty && !heading.isEmpty {
            return "\(heading)\n\n\(summary)"
        }
        return summary.isEmpty ? heading : summary
    }
}

/// Optional body for `POST /api/imports/{id}/continue` when starting a copy or summary fallback.
struct ContinueImportOptions: Encodable, Equatable, Sendable {
    let ownCopy: Bool
    let useSummary: Bool

    enum CodingKeys: String, CodingKey {
        case ownCopy = "own_copy"
        case useSummary = "use_summary"
    }
}

/// Transport seam for the Mac imports sheet and its unit tests.
protocol ImportClient: AnyObject, Sendable {
    func fetchImportsStatus(
        query: String,
        source: ImportSource?,
        offset: Int,
        limit: Int
    ) async throws -> ImportsSnapshotResult
    func scanImports() async throws -> ImportsSnapshot
    func continueImportStatus(
        id: String,
        ownCopy: Bool,
        useSummary: Bool
    ) async throws -> ImportContinueResult
    func clearImportIndex() async throws -> ImportClearResponse
    func fetchImportedSession(id: String) async throws -> SessionSummary
}

private func callMovingInContinue<H: MovingInHelper>(_ helper: H, id: String) async throws -> ImportContinueResult {
    try await helper.continueImportStatus(id: id)
}

extension APIClient: ImportClient {
    func continueImportStatus(
        id: String,
        ownCopy: Bool,
        useSummary: Bool
    ) async throws -> ImportContinueResult {
        if !ownCopy && !useSummary {
            return try await callMovingInContinue(self, id: id)
        }
        do {
            let response: ImportContinueResponse = try await send(
                method: "POST",
                path: try MovingInPath.importContinue(id: id),
                queryItems: [],
                body: ContinueImportOptions(ownCopy: ownCopy, useSummary: useSummary),
                timeout: 30
            )
            return ImportContinueResult(response: response, isSupported: true, fileMissing: false)
        } catch let error as APIError where error.isOlderHelperRoute {
            return ImportContinueResult(response: nil, isSupported: false, fileMissing: false)
        } catch let error as APIError {
            if case let .serverError(statusCode, message) = error,
               statusCode == 404,
               ImportModel.isSourceFileMissing(message) {
                return ImportContinueResult(response: nil, isSupported: true, fileMissing: true)
            }
            throw error
        }
    }

    func fetchImportedSession(id: String) async throws -> SessionSummary {
        try await fetchSessionDetail(id: id).session
    }
}

/// View-independent state and async actions for importing past conversations on Mac.
@MainActor
@Observable
final class ImportModel {
    enum DisplayState: Equatable, Sendable {
        case loading
        case unreachable
        case failed
        case scanning
        case empty
        case noMatch
        case ready
    }

    nonisolated static let defaultPageSize = 50
    nonisolated static let defaultSearchDelay: Duration = .milliseconds(180)
    nonisolated static let defaultPollInterval: Duration = .milliseconds(350)
    nonisolated static let maxPollFailures = 4

    // words: draft
    static let unreachableMessage = "Couldn’t reach Hypergravity on this Mac. Original tool files stayed unchanged."
    // words: draft
    static let loadFailedMessage = "Couldn’t load imported conversations. Original tool files stayed unchanged."
    // words: draft
    static let scanFailedMessage = "Couldn’t finish scanning external tools. Original tool files stayed unchanged."
    // words: draft
    static let continueFailedMessage = "Couldn’t continue this conversation. Try again."
    // words: draft
    static let copyModeUnavailableMessage = "Couldn’t open a separate copy on this Mac. Update Hypergravity and try again."
    // words: draft
    static let clearFailedMessage = "Couldn’t clear the imported conversation list. Original tool files stayed unchanged."
    // words: draft
    static let missingFileNoSummary = "The original file was removed and no summary is cached. Original tool files stayed unchanged."

    private(set) var list: ImportListModel
    var searchText = ""
    private(set) var sourceFilter: ImportSource?
    var openInCopy = false
    private(set) var serverQuery = ""
    private(set) var serverSource: ImportSource?
    private(set) var serverTotal = 0
    private(set) var serverHasMore = false
    private(set) var isSupported = true
    private(set) var isUnreachable = false
    private(set) var loadFailed = false
    private(set) var hasLoaded = false
    private(set) var isLoading = false
    private(set) var isSearching = false
    private(set) var isLoadingMore = false
    private(set) var isScanning = false
    private(set) var isClearing = false
    private(set) var isContinuing = false
    private(set) var problem: String?
    private(set) var fileMissingForID: String?
    private(set) var dismissedSourceErrors: Set<String> = []
    var showsClearConfirm = false

    let pageSize: Int

    @ObservationIgnored private let client: any ImportClient
    @ObservationIgnored private let hasLoadedSession: (String) -> Bool
    @ObservationIgnored private let onOpenSession: (String, SessionSummary?) -> Void
    @ObservationIgnored private let searchDelay: Duration
    @ObservationIgnored private let pollInterval: Duration
    @ObservationIgnored private var loadGeneration: UInt64 = 0
    @ObservationIgnored private var searchGeneration: UInt64 = 0
    @ObservationIgnored private var scanGeneration: UInt64 = 0
    @ObservationIgnored private var continueGeneration: UInt64 = 0
    @ObservationIgnored private var searchTask: Task<Void, Never>?
    @ObservationIgnored private var scanTask: Task<Void, Never>?
    @ObservationIgnored private var scanPollTask: Task<Void, Never>?
    @ObservationIgnored private var continueTask: Task<Void, Never>?
    @ObservationIgnored private var waitingOnExistingScan = false

    init(
        client: any ImportClient,
        hasLoadedSession: @escaping (String) -> Bool = { _ in false },
        onOpenSession: @escaping (String, SessionSummary?) -> Void = { _, _ in },
        pageSize: Int = ImportModel.defaultPageSize,
        searchDelay: Duration = ImportModel.defaultSearchDelay,
        pollInterval: Duration = ImportModel.defaultPollInterval
    ) {
        let clampedPageSize = max(1, pageSize)
        self.client = client
        self.hasLoadedSession = hasLoadedSession
        self.onOpenSession = onOpenSession
        self.pageSize = clampedPageSize
        self.searchDelay = searchDelay
        self.pollInterval = pollInterval
        self.list = ImportListModel(snapshot: ImportsSnapshot(), pageSize: clampedPageSize)
    }

    var trimmedSearch: String {
        searchText.trimmingCharacters(in: .whitespacesAndNewlines)
    }

    var hasBeenScanned: Bool {
        list.scannedAt != nil || serverTotal > 0 || !list.items.isEmpty
    }

    var displayTotal: Int {
        max(serverTotal, list.total, list.items.count)
    }

    var canClearIndex: Bool {
        hasBeenScanned && !isScanning && !isClearing && !isContinuing && isSupported
    }

    var hasMore: Bool {
        list.hasMoreLocal || (serverHasMore && serverQuery == trimmedSearch && serverSource == sourceFilter)
    }

    var selectedItem: ImportedConversation? {
        list.selectedItem
    }

    var isSelectedFileMissing: Bool {
        guard let selected = selectedItem else { return false }
        return fileMissingForID == selected.id
    }

    var showsCopyToggle: Bool {
        guard let selected = selectedItem else { return false }
        return !selected.isAlreadyImported
            && !isSelectedFileMissing
            && selected.source == .claude
            && selected.canNativeResume
    }

    var useCopyForRequest: Bool {
        showsCopyToggle && openInCopy
    }

    var visibleSourceErrors: [ImportSourceStatus] {
        list.sourceErrors.filter { !dismissedSourceErrors.contains($0.id) }
    }

    var displayState: DisplayState {
        if isUnreachable && list.items.isEmpty && !isScanning { return .unreachable }
        if isScanning && list.items.isEmpty { return .scanning }
        if !hasLoaded && isLoading && list.items.isEmpty { return .loading }
        if !hasLoaded && loadFailed && list.items.isEmpty { return .failed }
        if list.items.isEmpty {
            if isSearching { return .loading }
            if !serverQuery.isEmpty || serverSource != nil { return .noMatch }
            return .empty
        }
        if list.filteredItems.isEmpty { return .noMatch }
        return .ready
    }

    func canStartWithSummary(_ item: ImportedConversation?) -> Bool {
        guard let item else { return false }
        return !item.summary.isEmpty
    }

    func footerNoteText() -> String? {
        guard let selected = selectedItem else { return nil }
        if fileMissingForID == selected.id {
            return canStartWithSummary(selected)
                ? Copy.MovingIn.importFooterSummary
                : Self.missingFileNoSummary
        }
        return selected.footerNote(inCopy: useCopyForRequest)
    }

    func primaryActionTitle() -> String {
        guard let selected = selectedItem else { return Copy.MovingIn.importContinue }
        if fileMissingForID == selected.id && canStartWithSummary(selected) {
            return Copy.MovingIn.importStartWithSummary
        }
        return selected.actionTitle
    }

    func dismissProblem() {
        problem = nil
    }

    func dismissSourceError(id: String) {
        dismissedSourceErrors.insert(id)
    }

    func select(_ id: String?) {
        let before = list.selectedID
        list.select(id)
        if list.selectedID != before {
            openInCopy = false
            fileMissingForID = nil
        }
    }

    func moveSelection(offset: Int) {
        let before = list.selectedID
        list.moveSelection(offset: offset)
        if list.selectedID != before {
            openInCopy = false
            fileMissingForID = nil
        }
    }

    func requestClearIndex() {
        guard canClearIndex else { return }
        showsClearConfirm = true
    }

    func stopTasks() {
        searchGeneration &+= 1
        searchTask?.cancel()
        searchTask = nil
        loadGeneration &+= 1
        isLoading = false
        isSearching = false
        scanGeneration &+= 1
        scanTask?.cancel()
        scanTask = nil
        scanPollTask?.cancel()
        scanPollTask = nil
        waitingOnExistingScan = false
        isScanning = false
        continueGeneration &+= 1
        continueTask?.cancel()
        continueTask = nil
        isContinuing = false
    }

    func loadInitial() async {
        guard !isScanning else { return }
        loadGeneration &+= 1
        let token = loadGeneration
        let searchToken = searchGeneration
        let query = trimmedSearch
        let source = sourceFilter
        isLoading = true
        isUnreachable = false
        loadFailed = false
        problem = nil
        defer {
            if loadGeneration == token {
                isLoading = false
            }
        }
        do {
            let result = try await client.fetchImportsStatus(
                query: query,
                source: source,
                offset: 0,
                limit: pageSize
            )
            guard loadGeneration == token,
                  searchToken == searchGeneration,
                  trimmedSearch == query,
                  sourceFilter == source,
                  !Task.isCancelled else { return }
            guard result.isSupported else {
                isSupported = false
                loadFailed = false
                hasLoaded = true
                return
            }
            isSupported = true
            loadFailed = false
            hasLoaded = true
            if let snapshot = result.snapshot {
                applySnapshot(snapshot, replacing: true, query: query, source: source, offset: 0)
                if snapshot.isScanning {
                    watchExistingScan()
                }
            }
        } catch {
            guard loadGeneration == token,
                  searchToken == searchGeneration,
                  trimmedSearch == query,
                  sourceFilter == source,
                  !error.isCancellation else { return }
            handleLoadError(error)
        }
    }

    func updateSearch(_ value: String) {
        searchText = value
        searchDidChange(value)
    }

    func searchDidChange(_ value: String) {
        searchGeneration &+= 1
        let searchToken = searchGeneration
        searchTask?.cancel()
        searchTask = nil
        let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
        if trimmed == serverQuery && sourceFilter == serverSource && hasLoaded {
            isSearching = false
            return
        }
        isSearching = true
        let delay = searchDelay
        searchTask = Task { [weak self] in
            if delay > .zero {
                try? await Task.sleep(for: delay)
            }
            guard !Task.isCancelled else { return }
            await self?.runScheduledReload(searchToken: searchToken)
        }
    }

    func setSourceFilter(_ source: ImportSource?) {
        guard sourceFilter != source else { return }
        sourceFilter = source
        searchGeneration &+= 1
        let searchToken = searchGeneration
        searchTask?.cancel()
        isSearching = true
        searchTask = Task { [weak self] in
            guard !Task.isCancelled else { return }
            await self?.runScheduledReload(searchToken: searchToken)
        }
    }

    func reloadNow() async {
        await performReload(cancelPendingSearch: true)
    }

    private func runScheduledReload(searchToken: UInt64) async {
        guard searchToken == searchGeneration, !Task.isCancelled else { return }
        defer {
            if searchToken == searchGeneration {
                searchTask = nil
            }
        }
        await performReload(cancelPendingSearch: false)
    }

    private func performReload(cancelPendingSearch: Bool) async {
        if cancelPendingSearch {
            searchGeneration &+= 1
            searchTask?.cancel()
            searchTask = nil
        }
        let searchToken = searchGeneration
        loadGeneration &+= 1
        let token = loadGeneration
        let query = trimmedSearch
        let source = sourceFilter
        isSearching = true
        isUnreachable = false
        loadFailed = false
        problem = nil
        defer {
            if loadGeneration == token {
                if searchToken == searchGeneration {
                    isSearching = false
                }
                isLoading = false
            }
        }
        do {
            let result = try await client.fetchImportsStatus(
                query: query,
                source: source,
                offset: 0,
                limit: pageSize
            )
            guard loadGeneration == token,
                  searchToken == searchGeneration,
                  trimmedSearch == query,
                  sourceFilter == source,
                  !Task.isCancelled else { return }
            guard result.isSupported else {
                isSupported = false
                loadFailed = false
                hasLoaded = true
                return
            }
            isSupported = true
            loadFailed = false
            hasLoaded = true
            if let snapshot = result.snapshot {
                applySnapshot(snapshot, replacing: true, query: query, source: source, offset: 0)
            }
        } catch {
            guard loadGeneration == token,
                  searchToken == searchGeneration,
                  trimmedSearch == query,
                  sourceFilter == source,
                  !error.isCancellation else { return }
            handleLoadError(error)
        }
    }

    func loadMore() async {
        guard !isLoadingMore, !isClearing else { return }
        if list.hasMoreLocal {
            list.showMore()
            return
        }
        guard serverHasMore, serverQuery == trimmedSearch, serverSource == sourceFilter else { return }
        let token = loadGeneration
        let offset = list.items.count
        let query = serverQuery
        let source = serverSource
        isLoadingMore = true
        defer { isLoadingMore = false }
        do {
            let result = try await client.fetchImportsStatus(
                query: query,
                source: source,
                offset: offset,
                limit: pageSize
            )
            guard loadGeneration == token, !Task.isCancelled else { return }
            guard result.isSupported else {
                isSupported = false
                return
            }
            if let snapshot = result.snapshot {
                applySnapshot(snapshot, replacing: false, query: query, source: source, offset: offset)
            }
        } catch {
            guard loadGeneration == token, !error.isCancellation else { return }
            problem = Self.errorMessage(for: error, fallback: Self.loadFailedMessage)
        }
    }

    func startScan() {
        guard !isScanning, !isClearing, isSupported else { return }
        scanTask?.cancel()
        scanTask = Task { [weak self] in
            await self?.scan()
        }
    }

    func scan() async {
        guard !isScanning, !isClearing, isSupported else { return }
        searchGeneration &+= 1
        searchTask?.cancel()
        searchTask = nil
        isSearching = false
        dismissedSourceErrors.removeAll()
        problem = nil
        isUnreachable = false
        loadFailed = false
        fileMissingForID = nil
        waitingOnExistingScan = false
        isScanning = true
        scanGeneration &+= 1
        let token = scanGeneration

        scanPollTask?.cancel()
        scanPollTask = Task { [weak self] in
            await self?.pollScanProgress(token: token)
        }

        await performScan(token: token)
        if token == scanGeneration, waitingOnExistingScan, let poll = scanPollTask {
            await poll.value
        }
        if token == scanGeneration {
            scanTask = nil
        }
    }

    func cancelScan() {
        guard isScanning else { return }
        scanGeneration &+= 1
        scanTask?.cancel()
        scanTask = nil
        scanPollTask?.cancel()
        scanPollTask = nil
        waitingOnExistingScan = false
        isScanning = false
    }

    func startContinue(useSummary: Bool = false) {
        guard !isContinuing, !isClearing, isSupported, selectedItem != nil else { return }
        continueTask?.cancel()
        continueTask = Task { [weak self] in
            await self?.continueSelected(useSummary: useSummary)
        }
    }

    func continueSelected(useSummary: Bool = false) async {
        guard let selected = selectedItem, !isContinuing, !isClearing, isSupported else { return }
        problem = nil
        if !useSummary, selected.isAlreadyImported, let existingID = selected.existingSessionID, hasLoadedSession(existingID) {
            onOpenSession(existingID, nil)
            return
        }
        continueGeneration &+= 1
        let token = continueGeneration
        isContinuing = true
        defer {
            if continueGeneration == token {
                isContinuing = false
                continueTask = nil
            }
        }
        let requestedCopy = useCopyForRequest
        do {
            let result = try await client.continueImportStatus(
                id: selected.id,
                ownCopy: requestedCopy,
                useSummary: useSummary
            )
            guard continueGeneration == token, !Task.isCancelled else { return }
            guard result.isSupported else {
                isSupported = false
                problem = Copy.MovingIn.importUpdateMac
                return
            }
            if result.fileMissing {
                fileMissingForID = selected.id
                problem = canStartWithSummary(selected)
                    ? Copy.MovingIn.importFileMissing
                    : Self.missingFileNoSummary
                return
            }
            fileMissingForID = nil
            guard let response = result.response,
                  let sessionID = response.sessionID ?? response.session?.id else {
                problem = Self.continueFailedMessage
                return
            }
            if requestedCopy, !response.alreadyExisted, response.resumeKind == .native {
                problem = Self.copyModeUnavailableMessage
                return
            }
            if let session = response.session {
                list.markContinued(importID: selected.id, sessionID: sessionID)
                onOpenSession(sessionID, session)
            } else if hasLoadedSession(sessionID) {
                list.markContinued(importID: selected.id, sessionID: sessionID)
                onOpenSession(sessionID, nil)
            } else {
                let fetched = try await client.fetchImportedSession(id: sessionID)
                guard continueGeneration == token, !Task.isCancelled else { return }
                list.markContinued(importID: selected.id, sessionID: sessionID)
                onOpenSession(sessionID, fetched)
            }
        } catch {
            guard continueGeneration == token, !error.isCancellation else { return }
            if let api = error as? APIError, api.statusCode == 403 {
                problem = Copy.MovingIn.macOnly
            } else {
                problem = Self.errorMessage(for: error, fallback: Self.continueFailedMessage)
            }
        }
    }

    func clearIndex() async {
        guard !isScanning, !isClearing, !isContinuing, isSupported else { return }
        showsClearConfirm = false
        searchGeneration &+= 1
        searchTask?.cancel()
        searchTask = nil
        isSearching = false
        scanGeneration &+= 1
        stopScanPoll()
        isClearing = true
        problem = nil
        defer { isClearing = false }
        do {
            _ = try await client.clearImportIndex()
            loadGeneration &+= 1
            list.clearIndex()
            searchText = ""
            sourceFilter = nil
            serverQuery = ""
            serverSource = nil
            serverTotal = 0
            serverHasMore = false
            openInCopy = false
            fileMissingForID = nil
            dismissedSourceErrors.removeAll()
            loadFailed = false
            isUnreachable = false
            hasLoaded = true
        } catch {
            guard !error.isCancellation else { return }
            if let api = error as? APIError {
                if api.isOlderHelperRoute {
                    isSupported = false
                    problem = Copy.MovingIn.importUpdateMac
                } else if api.statusCode == 403 {
                    problem = Copy.MovingIn.macOnly
                } else {
                    problem = Self.errorMessage(for: api, fallback: Self.clearFailedMessage)
                }
            } else {
                problem = Self.errorMessage(for: error, fallback: Self.clearFailedMessage)
            }
        }
    }

    nonisolated static func sourceErrorText(_ status: ImportSourceStatus) -> String {
        if let error = status.error, !error.isEmpty {
            return error
        }
        if status.kind == .t3code {
            return Copy.MovingIn.importT3CodeError
        }
        return Copy.MovingIn.importSourceError(status.displayName)
    }

    nonisolated static func isSourceFileMissing(_ message: String) -> Bool {
        let lowered = message.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        return lowered == "source_file_missing"
            || lowered.contains("source file")
            || lowered.contains("original file")
            || lowered.contains("original conversation file")
            || lowered.contains("file removed")
            || lowered.contains("file missing")
            || lowered.contains("no longer on this mac")
    }

    private func watchExistingScan() {
        scanGeneration &+= 1
        let token = scanGeneration
        waitingOnExistingScan = true
        isScanning = true
        scanPollTask?.cancel()
        scanPollTask = Task { [weak self] in
            await self?.pollScanProgress(token: token)
        }
    }

    private func performScan(token: UInt64) async {
        do {
            let summary = try await client.scanImports()
            guard token == scanGeneration, !Task.isCancelled else { return }
            scanPollTask?.cancel()
            scanPollTask = nil
            if !summary.sources.isEmpty {
                list.sources = summary.sources
            }
            if let scannedAt = summary.scannedAt {
                list.scannedAt = scannedAt
            }
            serverTotal = max(serverTotal, summary.total)
            await finishScanRefresh(
                token: token,
                fallbackSources: summary.sources,
                fallbackScannedAt: summary.scannedAt,
                fallbackTotal: summary.total
            )
        } catch let error as APIError where error.isOlderHelperRoute {
            guard token == scanGeneration else { return }
            stopScanPoll()
            isScanning = false
            isSupported = false
        } catch let error as APIError where error.statusCode == 409 {
            guard token == scanGeneration, !Task.isCancelled else { return }
            waitingOnExistingScan = true
            if scanPollTask == nil {
                scanPollTask = Task { [weak self] in
                    await self?.pollScanProgress(token: token)
                }
            }
        } catch {
            guard token == scanGeneration, !Task.isCancelled, !error.isCancellation else { return }
            stopScanPoll()
            isScanning = false
            handleScanError(error)
        }
    }

    private func finishScanRefresh(
        token: UInt64,
        fallbackSources: [ImportSourceStatus],
        fallbackScannedAt: String?,
        fallbackTotal: Int
    ) async {
        loadGeneration &+= 1
        let loadToken = loadGeneration
        let query = trimmedSearch
        let source = sourceFilter
        defer {
            if token == scanGeneration {
                waitingOnExistingScan = false
                isScanning = false
            }
        }
        do {
            let result = try await client.fetchImportsStatus(
                query: query,
                source: source,
                offset: 0,
                limit: pageSize
            )
            guard token == scanGeneration, loadToken == loadGeneration, !Task.isCancelled else { return }
            guard result.isSupported else {
                isSupported = false
                return
            }
            loadFailed = false
            hasLoaded = true
            if let snapshot = result.snapshot {
                applySnapshot(snapshot, replacing: true, query: query, source: source, offset: 0)
                if list.sources.isEmpty && !fallbackSources.isEmpty {
                    list.sources = fallbackSources
                }
                if list.scannedAt == nil {
                    list.scannedAt = fallbackScannedAt
                }
            }
        } catch {
            guard token == scanGeneration, loadToken == loadGeneration, !Task.isCancelled, !error.isCancellation else { return }
            if !fallbackSources.isEmpty {
                list.sources = fallbackSources
            }
            if let fallbackScannedAt {
                list.scannedAt = fallbackScannedAt
            }
            serverTotal = max(serverTotal, fallbackTotal)
            problem = Self.errorMessage(for: error, fallback: Self.scanFailedMessage)
        }
    }

    private func pollScanProgress(token: UInt64) async {
        var consecutiveFailures = 0
        var delay = pollInterval
        while !Task.isCancelled, token == scanGeneration {
            try? await Task.sleep(for: delay)
            guard !Task.isCancelled, token == scanGeneration else { return }
            let loadToken = loadGeneration
            let query = trimmedSearch
            let source = sourceFilter
            do {
                let result = try await client.fetchImportsStatus(
                    query: query,
                    source: source,
                    offset: 0,
                    limit: pageSize
                )
                guard !Task.isCancelled, token == scanGeneration else { return }
                consecutiveFailures = 0
                delay = pollInterval
                guard result.isSupported else {
                    scanPollTask = nil
                    if waitingOnExistingScan {
                        waitingOnExistingScan = false
                        isScanning = false
                    }
                    isSupported = false
                    return
                }
                guard loadToken == loadGeneration else { continue }
                if let snapshot = result.snapshot {
                    applySnapshot(snapshot, replacing: true, query: query, source: source, offset: 0)
                    loadFailed = false
                    hasLoaded = true
                    if !snapshot.isScanning && waitingOnExistingScan {
                        waitingOnExistingScan = false
                        isScanning = false
                        scanPollTask = nil
                        return
                    }
                }
            } catch {
                guard !error.isCancellation, token == scanGeneration else { return }
                consecutiveFailures += 1
                if Self.isTerminalPollError(error) || consecutiveFailures >= Self.maxPollFailures {
                    scanPollTask = nil
                    if waitingOnExistingScan {
                        waitingOnExistingScan = false
                        isScanning = false
                        handleScanError(error)
                    }
                    return
                }
                delay = min(delay * 2, .seconds(5))
            }
        }
    }

    private nonisolated static func isTerminalPollError(_ error: Error) -> Bool {
        guard let api = error as? APIError else { return false }
        switch api {
        case .unauthorized, .forbidden, .untrustedServer, .decodingError, .notConfigured, .invalidURL:
            return true
        case let .serverError(statusCode, _):
            return (400..<500).contains(statusCode) && statusCode != 408 && statusCode != 429
        case .networkError, .relay, .refused:
            return false
        }
    }

    private func stopScanPoll() {
        scanPollTask?.cancel()
        scanPollTask = nil
        waitingOnExistingScan = false
    }

    private func applySnapshot(
        _ snapshot: ImportsSnapshot,
        replacing: Bool,
        query: String,
        source: ImportSource?,
        offset: Int
    ) {
        let previousSelected = list.selectedID
        let previousCount = list.items.count
        if replacing {
            // Pass empty filter values so server FTS5 hits from `excerpt` stay visible.
            var next = ImportListModel(
                snapshot: snapshot,
                query: "",
                sourceFilter: nil,
                selectedID: previousSelected,
                pageSize: pageSize
            )
            if next.selectedID == nil, let first = next.visibleItems.first {
                next.select(first.id)
                openInCopy = false
                fileMissingForID = nil
            }
            list = next
            serverQuery = query
            serverSource = source
            serverTotal = max(snapshot.total, next.items.count)
            if snapshot.items.isEmpty {
                serverHasMore = false
            } else if let explicit = snapshot.explicitHasMore {
                serverHasMore = explicit
            } else {
                serverHasMore = snapshot.items.count >= pageSize && (offset + snapshot.items.count < snapshot.total)
            }
        } else {
            list.mergePage(snapshot, replacing: false, query: "", sourceFilter: .some(nil))
            if !snapshot.items.isEmpty {
                list.showMore()
            }
            serverTotal = max(snapshot.total, list.items.count)
            let added = list.items.count - previousCount
            if snapshot.items.isEmpty || added <= 0 {
                serverHasMore = false
            } else if let explicit = snapshot.explicitHasMore {
                serverHasMore = explicit
            } else {
                serverHasMore = snapshot.items.count >= pageSize && (offset + snapshot.items.count < snapshot.total)
            }
        }
        if list.selectedID != previousSelected {
            openInCopy = false
            fileMissingForID = nil
        }
    }

    private func handleLoadError(_ error: Error) {
        if let api = error as? APIError {
            if api.isOlderHelperRoute {
                isSupported = false
                loadFailed = false
                return
            }
            switch api {
            case .networkError, .relay(.macNotThere):
                isUnreachable = true
                loadFailed = false
                problem = list.items.isEmpty ? nil : Self.unreachableMessage
            case .forbidden:
                loadFailed = !hasLoaded
                problem = Copy.MovingIn.macOnly
            case .unauthorized, .decodingError, .untrustedServer:
                loadFailed = !hasLoaded
                problem = api.errorDescription ?? Self.loadFailedMessage
            case let .serverError(_, message) where !message.isEmpty:
                loadFailed = !hasLoaded
                problem = message
            default:
                loadFailed = !hasLoaded
                problem = Self.loadFailedMessage
            }
            return
        }
        loadFailed = !hasLoaded
        problem = Self.loadFailedMessage
    }

    private func handleScanError(_ error: Error) {
        if let api = error as? APIError {
            if api.isOlderHelperRoute {
                isSupported = false
                return
            }
            switch api {
            case .networkError, .relay(.macNotThere):
                isUnreachable = true
                problem = Self.unreachableMessage
            case .forbidden:
                problem = Copy.MovingIn.macOnly
            case .unauthorized, .decodingError, .untrustedServer:
                problem = api.errorDescription ?? Self.scanFailedMessage
            case let .serverError(_, message) where !message.isEmpty:
                problem = message
            default:
                problem = Self.scanFailedMessage
            }
            return
        }
        problem = Self.scanFailedMessage
    }

    private static func errorMessage(for error: Error, fallback: String) -> String {
        if let api = error as? APIError {
            switch api {
            case .forbidden:
                return Copy.MovingIn.macOnly
            case .networkError, .relay(.macNotThere):
                return unreachableMessage
            case .unauthorized, .decodingError, .untrustedServer:
                return api.errorDescription ?? fallback
            case let .serverError(_, message) where !message.isEmpty:
                return message
            default:
                return fallback
            }
        }
        return fallback
    }
}

/// Sheet for scanning, searching, filtering, and continuing conversations from other tools.
struct ImportView: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.dismiss) private var dismiss

    @State private var model: ImportModel?
    @State private var boundGeneration: Int?

    var body: some View {
        let notice = HelperNotice(app.supervisor.state)
        Group {
            if let model {
                ImportSheetBody(model: model, notice: notice)
            } else {
                VStack(spacing: 0) {
                    sheetBar
                    if let notice {
                        NoticeView(notice: notice)
                            .padding(24)
                        Spacer(minLength: 0)
                    } else {
                        Spacer(minLength: 0)
                        TurningArc(size: 18, lineWidth: 1.5)
                        Spacer(minLength: 0)
                    }
                }
            }
        }
        .frame(minWidth: 640, idealWidth: 760, maxWidth: 830, minHeight: 480, idealHeight: 580)
        .background(HG.background)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onAppear { bindModel() }
        .onChange(of: app.connectionGeneration) { _, _ in bindModel() }
        .onDisappear { model?.stopTasks() }
    }

    private var sheetBar: some View {
        HStack(spacing: 14) {
            BackBarButton(title: "Back") { dismiss() } // words: draft
                .keyboardShortcut(.cancelAction)
            Text(Copy.MovingIn.importHeading)
                .type(.macBar)
                .foregroundStyle(HG.ink)
                .lineLimit(1)
                .truncationMode(.tail)
            Spacer(minLength: 0)
        }
        .padding(.horizontal, 20)
        .frame(minHeight: 52)
        .overlay(alignment: .bottom) { Rule() }
    }

    private func bindModel() {
        guard let client = app.client else {
            model?.stopTasks()
            model = nil
            boundGeneration = nil
            return
        }
        guard model == nil || boundGeneration != app.connectionGeneration else { return }
        model?.stopTasks()
        let next = ImportModel(
            client: client,
            hasLoadedSession: { app.session($0) != nil },
            onOpenSession: { sessionID, session in
                if let session {
                    if !app.applySessionSaveReply(session, without: nil, deleteGeneration: 0),
                       app.session(sessionID) == nil {
                        app.cacheSession(session)
                    }
                }
                app.refresh()
                window.isImporting = false
                window.show(sessionID)
            }
        )
        model = next
        boundGeneration = app.connectionGeneration
        Task { await next.loadInitial() }
    }
}

private struct ImportSheetBody: View {
    @Bindable var model: ImportModel
    let notice: HelperNotice?

    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize
    @FocusState private var isSearchFocused: Bool

    var body: some View {
        VStack(spacing: 0) {
            header
            searchBar
            Rule()
            content
            Rule()
            footer
        }
        .onKeyPress(.downArrow) {
            model.moveSelection(offset: 1)
            return .handled
        }
        .onKeyPress(.upArrow) {
            model.moveSelection(offset: -1)
            return .handled
        }
        .confirmationDialog(
            Copy.MovingIn.importClearTitle,
            isPresented: $model.showsClearConfirm,
            titleVisibility: .visible
        ) {
            Button(Copy.MovingIn.importClearIndex, role: .destructive) {
                Task { await model.clearIndex() }
            }
            Button(Copy.MovingIn.importCancel, role: .cancel) {}
        } message: {
            Text(Copy.MovingIn.importClearNote)
        }
    }

    // MARK: - Header

    private var header: some View {
        Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    HStack(spacing: 12) {
                        backButton
                        Spacer(minLength: 0)
                        headerAction
                    }
                    Text(Copy.MovingIn.importHeading)
                        .type(.macBar)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.vertical, 10)
            } else {
                HStack(spacing: 14) {
                    backButton
                    Text(Copy.MovingIn.importHeading)
                        .type(.macBar)
                        .foregroundStyle(HG.ink)
                        .lineLimit(1)
                        .truncationMode(.tail)
                        .accessibilityAddTraits(.isHeader)
                    Spacer(minLength: 8)
                    headerAction
                }
                .frame(minHeight: 52)
            }
        }
        .padding(.horizontal, 20)
        .overlay(alignment: .bottom) { Rule() }
    }

    private var backButton: some View {
        BackBarButton(title: "Back") { dismiss() } // words: draft
            .keyboardShortcut(.cancelAction)
    }

    @ViewBuilder
    private var headerAction: some View {
        if model.isScanning {
            Button(Copy.MovingIn.importCancel) { model.cancelScan() }
                .buttonStyle(.macQuiet(HG.muted, .macRow))
                .fixedSize()
        } else if model.isSupported && model.hasBeenScanned && notice == nil {
            Button(Copy.MovingIn.importScanAgain) { model.startScan() }
                .buttonStyle(.macQuiet(HG.muted, .macRow))
                .disabled(model.isClearing || model.isContinuing)
                .fixedSize()
        }
    }

    // MARK: - Search and source filter

    private var searchBar: some View {
        let placeholder = model.displayTotal > 0
            ? Copy.MovingIn.importSearchPlaceholder(model.displayTotal)
            : Copy.MovingIn.importSearchPlaceholder
        return Group {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    searchField(placeholder: placeholder)
                    sourceMenu
                }
            } else {
                HStack(spacing: 12) {
                    searchField(placeholder: placeholder)
                    sourceMenu
                }
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 10)
        .disabled(!model.isSupported || notice != nil)
    }

    private func searchField(placeholder: String) -> some View {
        HStack(spacing: 8) {
            TextField("", text: $model.searchText, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.macBody)
                .foregroundStyle(HG.ink)
                .focused($isSearchFocused)
                .accessibilityLabel(placeholder)
                .onChange(of: model.searchText) { _, next in
                    model.searchDidChange(next)
                }
                .onSubmit {
                    Task { await model.reloadNow() }
                }
                .onKeyPress(.downArrow) {
                    model.moveSelection(offset: 1)
                    return .handled
                }
                .onKeyPress(.upArrow) {
                    model.moveSelection(offset: -1)
                    return .handled
                }
            if model.isSearching {
                Text("Searching") // words: draft
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
            }
            if !model.searchText.isEmpty {
                Button(Copy.Review.clear) {
                    model.updateSearch("")
                }
                .buttonStyle(.macQuiet(HG.dim, .macNote, height: 22))
                .fixedSize()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private var sourceMenu: some View {
        let title = model.sourceFilter?.displayName ?? Copy.MovingIn.importAllSources
        return Menu {
            Button(Copy.MovingIn.importAllSources) { model.setSourceFilter(nil) }
            Divider()
            ForEach(ImportSource.knownCases, id: \.self) { source in
                Button(source.displayName) { model.setSourceFilter(source) }
            }
        } label: {
            HStack(spacing: 6) {
                Text(title)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .lineLimit(1)
                Chevron(direction: .down, width: 7, lineWidth: 1.4)
                    .foregroundStyle(HG.dim)
            }
        }
        .menuStyle(.borderlessButton)
        .menuIndicator(.hidden)
        .fixedSize()
        .accessibilityLabel(title)
    }

    // MARK: - Body

    private var content: some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    privacyAndStatus
                        .padding(.horizontal, 20)
                        .padding(.top, 12)
                        .padding(.bottom, 10)

                    if let notice {
                        NoticeView(notice: notice)
                            .padding(.horizontal, 20)
                            .padding(.bottom, 16)
                    } else if !model.isSupported {
                        Text(Copy.MovingIn.importUpdateMac)
                            .type(.macRow)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(.horizontal, 20)
                            .padding(.vertical, 28)
                    } else {
                        stateContent
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .scrollBounceBehavior(.basedOnSize)
            .onChange(of: model.list.selectedID) { _, id in
                if let id { proxy.scrollTo(id) }
            }
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
    }

    @ViewBuilder
    private var privacyAndStatus: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(Copy.MovingIn.importNote)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)

            if model.isScanning {
                HStack(spacing: 10) {
                    TurningArc(size: 14, lineWidth: 1.5)
                    Text(Copy.MovingIn.importScanning)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                    if model.displayTotal > 0 {
                        Text(CountWords.number(model.displayTotal))
                            .type(.macMono)
                            .foregroundStyle(HG.dim)
                            .fixedSize()
                    }
                    Spacer(minLength: 0)
                }
                .padding(.top, 2)
            }

            if let problem = model.problem, model.displayState != .failed {
                ProblemLine(text: problem) { model.dismissProblem() }
            }

            ForEach(model.visibleSourceErrors) { status in
                ProblemLine(text: ImportModel.sourceErrorText(status)) {
                    model.dismissSourceError(id: status.id)
                }
            }
        }
    }

    @ViewBuilder
    private var stateContent: some View {
        switch model.displayState {
        case .loading:
            HStack(spacing: 10) {
                TurningArc(size: 14, lineWidth: 1.5)
                Text("Searching") // words: draft
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 28)

        case .unreachable:
            VStack(alignment: .leading, spacing: 14) {
                Text(ImportModel.unreachableMessage)
                    .type(.macRow)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                Button(Copy.MovingIn.tryAgain) {
                    Task { await model.loadInitial() }
                }
                .buttonStyle(.macPill(isFilled: true))
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 28)

        case .failed:
            VStack(alignment: .leading, spacing: 14) {
                Text(model.problem ?? ImportModel.loadFailedMessage)
                    .type(.macRow)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                Button(Copy.MovingIn.tryAgain) {
                    Task { await model.loadInitial() }
                }
                .buttonStyle(.macPill(isFilled: true))
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 28)

        case .scanning:
            Spacer(minLength: 40)

        case .empty:
            VStack(alignment: .leading, spacing: 14) {
                Text(model.hasBeenScanned ? Copy.MovingIn.importNoMatch : Copy.MovingIn.importEmpty)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                Button(model.hasBeenScanned ? Copy.MovingIn.importScanAgain : Copy.MovingIn.importScan) {
                    model.startScan()
                }
                .buttonStyle(.macPill(isFilled: true))
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 28)

        case .noMatch:
            Text(Copy.MovingIn.importNoMatch)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, 20)
                .padding(.vertical, 28)

        case .ready:
            groupedList
        }
    }

    private var groupedList: some View {
        VStack(alignment: .leading, spacing: 0) {
            ForEach(model.list.visibleGroups, id: \.groupKey) { group in
                VStack(alignment: .leading, spacing: 0) {
                    groupHeader(group)
                    ForEach(group.items) { item in
                        row(item)
                            .id(item.id)
                    }
                    Rule()
                }
                .padding(.top, 10)
            }
            if model.hasMore {
                Button(Copy.MovingIn.importShowMore) {
                    Task { await model.loadMore() }
                }
                .buttonStyle(.macQuiet(HG.accentText, .macRow))
                .disabled(model.isLoadingMore)
                .padding(.horizontal, 20)
                .padding(.vertical, 10)
            }
        }
        .padding(.bottom, 12)
    }

    private func groupHeader(_ group: ImportedProjectGroup) -> some View {
        let label = group.name.isEmpty ? Copy.MovingIn.importSourceOther : group.name
        return HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(verbatim: label)
                .type(.macNote)
                .foregroundStyle(HG.dim)
                .lineLimit(1)
                .truncationMode(.middle)
                .help(group.project)
                .accessibilityAddTraits(.isHeader)
            Spacer(minLength: 8)
            Text(Copy.MovingIn.importItemCount(group.displayCount))
                .type(.macNote)
                .foregroundStyle(HG.dim)
                .fixedSize()
        }
        .padding(.horizontal, 20)
        .padding(.bottom, 6)
    }

    private func row(_ item: ImportedConversation) -> some View {
        let isSelected = model.list.selectedID == item.id
        let dateText = item.updatedAt.map { TimestampFormatter.short($0) } ?? ""
        let countText = Copy.MovingIn.importMessageCount(item.messageCount)
        let subtitle = "\(item.sourceDisplayName), \(item.resumeLabel)"
        return Button {
            model.select(item.id)
        } label: {
            HStack(alignment: .top, spacing: 12) {
                ChoiceMark(isOn: isSelected, size: 14)
                    .padding(.top, 3)
                VStack(alignment: .leading, spacing: 2) {
                    if typeSize.isAccessibilitySize {
                        Text(verbatim: item.title)
                            .type(isSelected ? .macRowStrong : .macRow)
                            .foregroundStyle(HG.ink)
                            .lineLimit(2)
                            .truncationMode(.tail)
                            .help(item.title)
                        Text(verbatim: subtitle)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                        rowMeta(dateText: dateText, countText: countText)
                    } else {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            Text(verbatim: item.title)
                                .type(isSelected ? .macRowStrong : .macRow)
                                .foregroundStyle(HG.ink)
                                .lineLimit(1)
                                .truncationMode(.tail)
                                .help(item.title)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            rowMeta(dateText: dateText, countText: countText)
                        }
                        Text(verbatim: subtitle)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.tail)
                    }
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 9)
            .frame(minHeight: 48)
            .overlay(alignment: .top) { Rule() }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
    }

    private func rowMeta(dateText: String, countText: String) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            if !dateText.isEmpty {
                Text(verbatim: dateText)
                    .type(.macMono)
                    .foregroundStyle(HG.dim)
            }
            Text(verbatim: countText)
                .type(.macMono)
                .foregroundStyle(HG.dim)
        }
        .fixedSize()
    }

    // MARK: - Footer

    private var footer: some View {
        VStack(alignment: .leading, spacing: 10) {
            if let selected = model.selectedItem, notice == nil, model.isSupported {
                Text(verbatim: selected.selectedLine())
                    .type(.macRowStrong)
                    .foregroundStyle(HG.ink)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                if let note = model.footerNoteText() {
                    Text(verbatim: note)
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if model.showsCopyToggle {
                    Toggle(isOn: $model.openInCopy) {
                        Text(ChoiceWords.ownCopy)
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .toggleStyle(MacSwitchStyle())
                }
            }

            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 8) {
                    clearButton
                    continueButton
                }
            } else {
                HStack(spacing: 12) {
                    clearButton
                    Spacer(minLength: 8)
                    continueButton
                }
            }
        }
        .padding(.horizontal, 20)
        .padding(.vertical, 14)
    }

    private var clearButton: some View {
        Button(Copy.MovingIn.importClearIndex) {
            model.requestClearIndex()
        }
        .buttonStyle(.macQuiet(HG.muted, .macRow))
        .disabled(!model.canClearIndex || notice != nil)
    }

    @ViewBuilder
    private var continueButton: some View {
        if let selected = model.selectedItem, notice == nil, model.isSupported {
            let shouldUseSummary = model.fileMissingForID == selected.id
                && model.canStartWithSummary(selected)
            Button(model.primaryActionTitle()) {
                model.startContinue(useSummary: shouldUseSummary)
            }
            .buttonStyle(.macPill(isFilled: true))
            .disabled(model.isContinuing || model.isClearing)
        }
    }
}

private extension ImportedProjectGroup {
    var groupKey: String {
        "\(project)\u{1F}\(name)"
    }
}
