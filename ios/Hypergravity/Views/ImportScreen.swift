import SwiftUI

private struct PhoneContinueImportOptions: Encodable, Sendable {
    let ownCopy: Bool
    let useSummary: Bool

    enum CodingKeys: String, CodingKey {
        case ownCopy = "own_copy"
        case useSummary = "use_summary"
    }
}

private extension ImportedProjectGroup {
    /// Separates an empty project path from a named project with the same display name.
    var listKey: String {
        project.isEmpty ? "name:\(name)" : "path:\(project)"
    }
}

/// Cached redacted past conversations from other tools over relay; scan and clear stay on the Mac.
struct ImportScreen: View {
    private static let pageSize = 50
    private static let searchDelay: Duration = .milliseconds(250)

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var page = MovingInPhoneEntry.ImportPageState(pageSize: Self.pageSize)
    @State private var isContinuing = false
    @State private var fileMissingForID: String?
    @State private var problem: String?
    @State private var dismissedOfflineKey: String?
    @State private var dismissedSourceErrors: Set<String> = []
    @State private var loadedGeneration: Int?
    @State private var searchTask: Task<Void, Never>?
    @State private var searchGeneration: UInt64 = 0
    @State private var continueGeneration: UInt64 = 0
    @FocusState private var searchHasFocus: Bool

    private var isOnTop: Bool { navigator.path.last == .imports }

    private var offlineIssue: ConnectionIssue? {
        guard MovingInPhoneEntry.isOfflineReadOnly(
            isConnected: appState.isConnected,
            hasConnectionIssue: appState.connectionIssue != nil
        ) else {
            return nil
        }
        return appState.connectionIssue
    }

    private var isOffline: Bool { offlineIssue != nil }
    private var capabilities: ImportListModel.Capabilities {
        ImportListModel.Capabilities.forDevice(.phone, isReachable: !isOffline)
    }

    private var mode: MovingInPhoneEntry.ImportScreenMode {
        page.mode(
            isSupported: appState.importsSupport.isSupported,
            hasChecked: appState.importsSupport.hasChecked,
            isOffline: isOffline
        )
    }

    private var searchPrompt: String {
        page.displayTotal > 0
            ? Copy.MovingIn.importSearchPlaceholder(page.displayTotal)
            : Copy.MovingIn.importSearchPlaceholder
    }

    private var searchTextBinding: Binding<String> {
        Binding(
            get: { page.searchText },
            set: { newValue in
                guard page.searchText != newValue else { return }
                if page.updateSearch(newValue) {
                    fileMissingForID = nil
                }
                scheduleServerSearch(immediate: false)
            }
        )
    }

    private var sourceFilterBinding: Binding<ImportSource?> {
        Binding(
            get: { page.sourceFilter },
            set: { next in
                guard page.sourceFilter != next else { return }
                fileMissingForID = nil
                _ = page.updateSource(next)
                scheduleServerSearch(immediate: true)
            }
        )
    }

    private var visibleSourceErrors: [ImportSourceStatus] {
        page.list.sourceErrors.filter { !dismissedSourceErrors.contains($0.id) }
    }

    private var showsSearchBar: Bool {
        switch mode {
        case .ready, .noMatch, .scanning: return true
        case .loading: return !page.list.items.isEmpty
        case .unsupported, .outOfReach, .failed, .empty: return false
        }
    }

    private var showsShowMore: Bool {
        page.showsShowMore(isOffline: isOffline)
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.MovingIn.importHeading)
            if let issue = offlineIssue, mode == .outOfReach {
                OutOfReach(issue: issue)
            } else {
                if let issue = offlineIssue {
                    OfflineProjectBanner(
                        issue: issue,
                        lastUpdated: appState.lastHeardAt,
                        isRetrying: appState.isRefreshing,
                        dismissedKey: $dismissedOfflineKey,
                        onRetry: {
                            dismissedOfflineKey = nil
                            // Reconnection triggers `.onChange(of: appState.isConnected)` for the single reload.
                            Task { await appState.refreshAll() }
                        }
                    )
                }
                ScreenPage {
                    pageContent
                } bottom: {
                    footerContent
                }
                .pullForNews {
                    let wasOffline = isOffline
                    if wasOffline {
                        dismissedOfflineKey = nil
                        await appState.refreshAll()
                        return
                    }
                    await loadPage(query: page.trimmedSearch, source: page.sourceFilter, offset: 0, replacing: true)
                }
            }
        }
        .screen()
        .task(id: "\(isOnTop)-\(appState.pairingGeneration)") {
            await synchronizeWithPairingAndLoad()
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            guard isConnected else { return }
            dismissedOfflineKey = nil
            guard isOnTop, !isContinuing else { return }
            Task {
                await loadPage(query: page.trimmedSearch, source: page.sourceFilter, offset: 0, replacing: true)
            }
        }
        .onChange(of: appState.pairingGeneration) { _, generation in
            if loadedGeneration != generation {
                resetForNewPairing()
            }
        }
        .onDisappear {
            searchTask?.cancel()
            searchTask = nil
            if appState.supportsImports && appState.isConnected {
                Task { await appState.refreshImports() }
            }
        }
    }

    // MARK: - Content

    @ViewBuilder
    private var pageContent: some View {
        VStack(alignment: .leading, spacing: 0) {
            if mode == .unsupported {
                unsupportedContent
            } else {
                if let problem {
                    NoticeLine(text: problem, isProblem: true) {
                        self.problem = nil
                    }
                    .padding(.bottom, 8)
                }
                if showsSearchBar {
                    searchBar
                }
                Text(Copy.MovingIn.importNotePhone)
                    .type(.label)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.top, showsSearchBar ? 12 : 4)
                    .padding(.bottom, isOffline ? 6 : 12)
                if isOffline {
                    Text(Copy.MovingIn.importOfflineCached)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.bottom, 12)
                }
                ForEach(visibleSourceErrors) { sourceError in
                    NoticeLine(
                        text: sourceError.error ?? Copy.MovingIn.importSourceError(sourceError.displayName),
                        isProblem: true
                    ) {
                        dismissedSourceErrors.insert(sourceError.id)
                    }
                    .padding(.bottom, 6)
                }
                stateBody
                    .opacity(isOffline ? 0.6 : 1)
                if mode != .empty && mode != .loading && mode != .failed {
                    macOnlyScanClearRow
                }
            }
        }
        .padding(.horizontal, Space.side)
    }

    private var unsupportedContent: some View {
        VStack(alignment: .leading, spacing: 14) {
            NoteBox(text: Copy.MovingIn.importUpdateMac)
            Button(Copy.MovingIn.tryAgain) {
                Task {
                    await loadPage(query: page.trimmedSearch, source: page.sourceFilter, offset: 0, replacing: true)
                }
            }
            .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
        }
        .padding(.top, 12)
    }

    private var searchBar: some View {
        VStack(spacing: 0) {
            HStack(spacing: 8) {
                TextField(
                    "",
                    text: searchTextBinding,
                    prompt: Text(searchPrompt).foregroundStyle(HG.dim)
                )
                .type(.body)
                .foregroundStyle(HG.ink)
                .tint(HG.accent)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .focused($searchHasFocus)
                .submitLabel(.search)
                .frame(minHeight: 44)
                .accessibilityLabel(Copy.MovingIn.importSearchPlaceholder)
                .onSubmit {
                    scheduleServerSearch(immediate: true)
                }

                if !page.searchText.isEmpty {
                    Button {
                        searchTextBinding.wrappedValue = ""
                        searchHasFocus = false
                    } label: {
                        CrossMark()
                            .stroke(HG.muted, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                            .frame(width: 11, height: 11)
                            .frame(width: 44, height: 44)
                            .contentShape(Rectangle())
                    }
                    .buttonStyle(.row)
                    .accessibilityLabel(Copy.Rules.clearSearch)
                }
            }
            Rule()
            HStack(spacing: 8) {
                Menu {
                    Picker(Copy.MovingIn.importAllSources, selection: sourceFilterBinding) {
                        Text(Copy.MovingIn.importAllSources).tag(Optional<ImportSource>.none)
                        ForEach(ImportSource.knownCases, id: \.self) { source in
                            Text(source.displayName).tag(Optional(source))
                        }
                    }
                } label: {
                    HStack(spacing: 6) {
                        Text(page.sourceFilter?.displayName ?? Copy.MovingIn.importAllSources)
                        Chevron(direction: .down, width: 7, lineWidth: 1.5)
                    }
                    .type(.label)
                    .foregroundStyle(page.sourceFilter == nil ? HG.muted : HG.accentText)
                    .frame(minHeight: 44, alignment: .leading)
                    .contentShape(Rectangle())
                }
                .accessibilityLabel(page.sourceFilter?.displayName ?? Copy.MovingIn.importAllSources)
                Spacer(minLength: 0)
            }
            Rule()
        }
    }

    @ViewBuilder
    private var stateBody: some View {
        switch mode {
        case .loading:
            HStack(spacing: 12) {
                OrbitRing(size: 18)
                Text(Copy.MovingIn.importLoading)
                    .type(.body)
                    .foregroundStyle(HG.muted)
            }
            .padding(.vertical, 24)
        case .scanning:
            VStack(alignment: .leading, spacing: 10) {
                HStack(spacing: 12) {
                    TurningArc(size: 16, lineWidth: 2)
                    Text(Copy.MovingIn.importScanning)
                        .type(.body)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if page.displayTotal > 0 {
                    Text(Copy.MovingIn.importRowCount(page.displayTotal))
                        .type(.label)
                        .foregroundStyle(HG.dim)
                }
            }
            .padding(.vertical, 20)
        case .failed:
            VStack(alignment: .leading, spacing: 14) {
                Text(Copy.MovingIn.importLoadFailed)
                    .type(.small)
                    .foregroundStyle(HG.bad)
                    .fixedSize(horizontal: false, vertical: true)
                Button(Copy.MovingIn.tryAgain) {
                    Task {
                        await loadPage(query: page.trimmedSearch, source: page.sourceFilter, offset: 0, replacing: true)
                    }
                }
                .buttonStyle(.pill(.outlined, height: 44, fillsWidth: false))
            }
            .padding(.vertical, 16)
        case .empty:
            VStack(alignment: .leading, spacing: 8) {
                Text(Copy.MovingIn.importEmpty)
                    .type(.body)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                Text(capabilities.macOnlyNote ?? Copy.MovingIn.macOnly)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
            }
            .padding(.vertical, 16)
            .overlay(alignment: .top) { Rule() }
        case .noMatch:
            Text(Copy.MovingIn.importNoMatch)
                .type(.body)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.vertical, 20)
                .overlay(alignment: .top) { Rule() }
        case .ready:
            groupedList
        case .unsupported, .outOfReach:
            EmptyView()
        }
    }

    private var groupedList: some View {
        LazyVStack(alignment: .leading, spacing: 0) {
            ForEach(Array(page.list.visibleGroups.enumerated()), id: \.element.listKey) { groupIndex, group in
                let heading = group.name.isEmpty ? group.project : group.name
                SectionLabel(heading, trailing: Copy.MovingIn.importItemCount(group.displayCount))
                    .padding(.top, groupIndex == 0 ? 6 : 20)
                    .padding(.bottom, 8)
                ForEach(group.items) { item in
                    importRow(item)
                }
                Rule()
            }
            if showsShowMore {
                Button {
                    Task { await loadMore() }
                } label: {
                    HStack(spacing: 10) {
                        if page.isLoadingMore {
                            TurningArc(size: 14, lineWidth: 1.8)
                        }
                        Text(Copy.MovingIn.importShowMore)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                .disabled(page.isLoadingMore)
                .padding(.top, 8)
            }
        }
    }

    private func importRow(_ item: ImportedConversation) -> some View {
        let isSelected = page.list.selectedID == item.id
        let subtitle = MovingInPhoneEntry.importRowSubtitle(item)
        return Button {
            selectItem(item.id)
        } label: {
            HStack(alignment: .firstTextBaseline, spacing: 14) {
                ChoiceMark(isOn: isSelected)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                VStack(alignment: .leading, spacing: 2) {
                    Text(item.title)
                        .type(isSelected ? .rowStrong : .row)
                        .foregroundStyle(HG.ink)
                        .lineLimit(typeSize.isAccessibilitySize ? 3 : 1)
                        .truncationMode(.tail)
                    Text(subtitle)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 10)
            .frame(minHeight: 58)
            .overlay(alignment: .top) { Rule() }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
    }

    private var macOnlyScanClearRow: some View {
        RowText(
            title: Copy.MovingIn.importScanClearTitle,
            note: capabilities.macOnlyNote ?? Copy.MovingIn.macOnly,
            titleColor: HG.muted,
            noteColor: HG.dim
        )
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { Rule() }
        .padding(.top, 18)
    }

    @ViewBuilder
    private var footerContent: some View {
        if mode == .ready, let selected = page.list.selectedItem {
            let note = MovingInPhoneEntry.importFooterNote(for: selected, fileMissingID: fileMissingForID)
            let actionTitle = MovingInPhoneEntry.importFooterActionTitle(for: selected, fileMissingID: fileMissingForID)
            let isMissingWithoutSummary = fileMissingForID == selected.id && selected.summary.isEmpty
            VStack(alignment: .leading, spacing: 8) {
                Text(selected.selectedLine())
                    .type(.smallStrong)
                    .foregroundStyle(HG.ink)
                    .lineLimit(3)
                    .fixedSize(horizontal: false, vertical: true)
                if let note, !note.isEmpty {
                    Text(note)
                        .type(.label)
                        .foregroundStyle(isMissingWithoutSummary ? HG.bad : HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                Button(actionTitle) {
                    Task { await continueSelected() }
                }
                .buttonStyle(.pill(.filled))
                .disabled(!capabilities.canContinue || isContinuing || isMissingWithoutSummary)
                .padding(.top, 4)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    // MARK: - Actions

    private func selectItem(_ id: String) {
        let previous = page.list.selectedID
        page.list.select(id)
        if page.list.selectedID != previous {
            fileMissingForID = nil
            problem = nil
        }
    }

    private func resetForNewPairing() {
        searchTask?.cancel()
        searchTask = nil
        searchGeneration &+= 1
        continueGeneration &+= 1
        page.reset()
        isContinuing = false
        fileMissingForID = nil
        problem = nil
        dismissedOfflineKey = nil
        dismissedSourceErrors = []
        loadedGeneration = nil
    }

    private func synchronizeWithPairingAndLoad() async {
        let generation = appState.pairingGeneration
        if loadedGeneration != generation {
            resetForNewPairing()
            loadedGeneration = generation
            if let cached = appState.importsSnapshot {
                page.seed(cached)
            }
        }
        guard isOnTop, !isOffline else { return }
        await loadPage(query: page.trimmedSearch, source: page.sourceFilter, offset: 0, replacing: true)
    }

    private func scheduleServerSearch(immediate: Bool) {
        searchGeneration &+= 1
        let token = searchGeneration
        searchTask?.cancel()
        searchTask = nil
        guard !isOffline, page.needsServerSearch else { return }
        let query = page.trimmedSearch
        let source = page.sourceFilter
        searchTask = Task {
            if !immediate {
                try? await Task.sleep(for: Self.searchDelay)
            }
            guard !Task.isCancelled, token == searchGeneration, !isOffline else { return }
            await loadPage(query: query, source: source, offset: 0, replacing: true)
        }
    }

    private func loadPage(
        query: String,
        source: ImportSource?,
        offset: Int,
        replacing: Bool
    ) async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = page.beginLoad(replacing: replacing)
        defer { page.finishLoad(token: token) }
        do {
            let result = try await client.fetchImportsStatus(
                query: query,
                source: source,
                offset: offset,
                limit: Self.pageSize
            )
            guard !Task.isCancelled,
                  page.loadGeneration == token,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  page.trimmedSearch == query,
                  page.sourceFilter == source else {
                return
            }
            guard result.isSupported else {
                appState.markImportsUnsupported()
                page.hasLoaded = true
                return
            }
            problem = nil
            if let snapshot = result.snapshot {
                page.applyPage(
                    snapshot,
                    replacing: replacing,
                    query: query,
                    source: source,
                    offset: offset
                )
                if replacing && query.isEmpty && source == nil && offset == 0 {
                    appState.takeImportsSnapshot(snapshot)
                }
            } else {
                page.hasLoaded = true
                page.loadFailed = false
            }
        } catch {
            guard !error.isCancellation,
                  page.loadGeneration == token,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else {
                return
            }
            page.recordLoadFailure(replacing: replacing)
            problem = appState.message(for: error) ?? Copy.MovingIn.importLoadFailed
        }
    }

    private func loadMore() async {
        guard !page.isLoadingMore else { return }
        if page.list.hasMoreLocal {
            page.list.showMore()
            return
        }
        guard !isOffline, page.showsShowMore(isOffline: false) else { return }
        await loadPage(
            query: page.serverQuery,
            source: page.serverSource,
            offset: page.list.items.count,
            replacing: false
        )
    }

    private func continueSelected() async {
        guard capabilities.canContinue, !isContinuing, let selected = page.list.selectedItem else { return }
        guard let client = appState.apiClient else { return }
        problem = nil
        let expectedGeneration = appState.pairingGeneration
        continueGeneration &+= 1
        let token = continueGeneration
        isContinuing = true
        defer {
            if continueGeneration == token {
                isContinuing = false
            }
        }
        do {
            if selected.isAlreadyImported, let existingID = selected.existingSessionID, fileMissingForID != selected.id {
                try await openFetchedOrCachedSession(
                    id: existingID,
                    preloaded: nil,
                    client: client,
                    token: token,
                    expectedGeneration: expectedGeneration
                )
                return
            }
            let useSummary = MovingInPhoneEntry.canStartWithSummary(item: selected, fileMissingID: fileMissingForID)
            let result: ImportContinueResult
            if useSummary {
                result = try await continueWithSummary(id: selected.id, using: client)
            } else {
                result = try await client.continueImportStatus(id: selected.id)
            }
            guard !Task.isCancelled,
                  continueGeneration == token,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else {
                return
            }
            guard result.isSupported else {
                appState.markImportsUnsupported()
                problem = Copy.MovingIn.importUpdateMac
                return
            }
            if result.fileMissing {
                fileMissingForID = selected.id
                problem = MovingInPhoneEntry.importFileMissingBanner(for: selected, fileMissingID: selected.id)
                return
            }
            fileMissingForID = nil
            guard let response = result.response,
                  let sessionID = response.sessionID ?? response.session?.id else {
                problem = Copy.MovingIn.importContinueFailed
                return
            }
            let opened = try await openFetchedOrCachedSession(
                id: sessionID,
                preloaded: response.session,
                client: client,
                token: token,
                expectedGeneration: expectedGeneration
            )
            if opened {
                page.markContinued(importID: selected.id, sessionID: sessionID)
            }
        } catch {
            guard !error.isCancellation,
                  continueGeneration == token,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else {
                return
            }
            problem = appState.message(for: error) ?? Copy.MovingIn.importContinueFailed
        }
    }

    @discardableResult
    private func openFetchedOrCachedSession(
        id sessionID: String,
        preloaded: SessionSummary?,
        client: APIClient,
        token: UInt64,
        expectedGeneration: Int
    ) async throws -> Bool {
        if let preloaded {
            appState.upsertLocalSession(preloaded)
        } else if !appState.sessions.contains(where: { $0.id == sessionID }) {
            let detail = try await client.fetchSessionDetail(id: sessionID)
            guard !Task.isCancelled,
                  continueGeneration == token,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else {
                return false
            }
            appState.upsertLocalSession(detail.session)
        }
        navigator.openSession(id: sessionID, in: appState, tipJar: tipJar)
        return true
    }

    private func continueWithSummary(id: String, using client: APIClient) async throws -> ImportContinueResult {
        do {
            let response: ImportContinueResponse = try await client.send(
                method: "POST",
                path: try MovingInPath.importContinue(id: id),
                queryItems: [],
                body: PhoneContinueImportOptions(ownCopy: false, useSummary: true),
                timeout: 30
            )
            return ImportContinueResult(response: response, isSupported: true, fileMissing: false)
        } catch let error as APIError where error.isOlderHelperRoute {
            return ImportContinueResult(response: nil, isSupported: false, fileMissing: false)
        } catch let error as APIError {
            if case let .serverError(statusCode, message) = error,
               statusCode == 404,
               MovingInPhoneEntry.isSourceFileMissing(message) {
                return ImportContinueResult(response: nil, isSupported: true, fileMissing: true)
            }
            throw error
        }
    }
}
