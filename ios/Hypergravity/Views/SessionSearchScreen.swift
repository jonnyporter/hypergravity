import SwiftUI

/// Full-text search across active and archived sessions, branches, files, and messages.
/// Falls back to local title and folder filtering when offline or on an older helper.
struct SessionSearchScreen: View {
    struct Snippet: Equatable {
        let label: String?
        let text: String
        let highlightRange: Range<String.Index>?
        let isMono: Bool
    }

    let onSelect: (SessionSummary, String?) -> Void

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var query = ""
    @State private var search = SessionSearch()
    @State private var hasStarted = false
    @FocusState private var isTyping: Bool

    private var sourceSessions: [SessionSummary] { appState.allKnownSessions }

    private var hasQuery: Bool {
        !query.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var activeHelper: (any SessionSearchHelper)? {
        appState.isConnected ? appState.apiClient : nil
    }

    private var hasUnloadedArchived: Bool {
        let loadedArchivedCount = Set(
            appState.archivedSessions.map(\.id)
                + appState.cachedSessions.values.filter(\.isArchived).map(\.id)
        ).count
        return (appState.archivedCount ?? 0) > loadedArchivedCount
    }

    private var hits: [SessionSearchHit] {
        hasStarted ? search.results : SessionSearch.localHits(in: sourceSessions, query: query)
    }

    private var placeholder: String {
        if !appState.isConnected || search.isLocalOnly {
            return Copy.Screen.labelSearchSessions // words: draft
        }
        return Copy.List.searchPlaceholder
    }

    var body: some View {
        VStack(spacing: 0) {
            searchBar
            Rule()
            statusBanner
            resultsBody
        }
        .screen()
        .onAppear {
            isTyping = true
            hasStarted = true
            search.setHelper(activeHelper)
            search.search(query, in: sourceSessions)
            loadArchivedIfNeeded(onlyForEmpty: true)
        }
        .onDisappear {
            search.cancel()
        }
        .onChange(of: query) { _, newQuery in
            search.search(newQuery, in: sourceSessions)
        }
        .onChange(of: sourceSessions) { _, updated in
            search.updateSessions(updated)
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            reconnectSearch()
        }
        .onChange(of: appState.networkGeneration) { _, _ in
            reconnectSearch()
        }
        .onChange(of: appState.isConnected) { _, _ in
            reconnectSearch()
        }
        .onChange(of: search.isLocalOnly) { _, isLocalOnly in
            if isLocalOnly {
                loadArchivedIfNeeded()
            }
        }
    }

    private var searchBar: some View {
        let layout = typeSize.isAccessibilitySize ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4)) : AnyLayout(HStackLayout(spacing: 10))
        return layout {
            TextField("", text: $query, prompt: Text(placeholder).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.body)
                .foregroundStyle(HG.ink)
                .tint(HG.accent)
                .autocorrectionDisabled()
                .textInputAutocapitalization(.never)
                .submitLabel(.search)
                .focused($isTyping)
                .frame(minHeight: 44)
                .accessibilityLabel(placeholder)
                .onSubmit {
                    guard let first = hits.first else { return }
                    choose(first)
                }

            if !query.isEmpty {
                Button { query = "" } label: {
                    CrossMark()
                        .stroke(HG.muted, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                        .frame(width: 11, height: 11)
                        .frame(width: 44, height: 44)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                .accessibilityLabel(Copy.Screen.labelClearSearch) // words: draft
            }

            if search.showsSearching {
                Text(Copy.Screen.labelSearching) // words: draft
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
            }

            Button(Copy.Screen.labelCancel) { dismiss() } // words: draft
                .buttonStyle(.quiet(HG.muted, .small, alignment: .trailing))
                .fixedSize()
        }
        .padding(.leading, Space.side)
        .padding(.trailing, Space.side)
        .padding(.top, 4)
        .frame(minHeight: 52)
        .frame(maxWidth: ScreenWidth.column)
        .frame(maxWidth: .infinity)
    }

    @ViewBuilder
    private var statusBanner: some View {
        if !appState.isConnected, let issue = appState.connectionIssue {
            bannerText(issue.title, color: HG.muted)
        } else if hasQuery, let error = search.error {
            bannerText(error, color: HG.bad)
        } else if hasQuery, let notice = search.notice {
            bannerText(notice, color: HG.muted)
        }
    }

    private func bannerText(_ text: String, color: Color) -> some View {
        VStack(spacing: 0) {
            Text(text)
                .type(.small)
                .foregroundStyle(color)
                .frame(maxWidth: ScreenWidth.column - 2 * Space.side, alignment: .leading)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, Space.side)
                .padding(.vertical, 10)
            Rule()
        }
    }

    private var showsArchivedFallbackFooter: Bool {
        appState.isConnected
            && appState.supportsOrganization
            && (search.isLocalOnly || (!hasQuery && hasUnloadedArchived))
            && (appState.archivedError != nil || appState.isLoadingArchived || appState.archivedHasMore)
    }

    @ViewBuilder
    private var archivedFallbackFooter: some View {
        VStack(alignment: .leading, spacing: 8) {
            if let error = appState.archivedError {
                ProblemText(error)
                Button(Copy.Screen.labelTryAgain) { // words: draft
                    Task { await appState.loadArchivedSessions(reset: appState.archivedSessions.isEmpty) }
                }
                .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
            }
            if appState.isLoadingArchived {
                Text(Copy.Screen.labelLoadingArchivedSessions) // words: draft
                    .type(.label)
                    .foregroundStyle(HG.dim)
            } else if appState.archivedHasMore {
                Button(Copy.Screen.labelShowMoreArchivedSessions) { // words: draft
                    Task { await appState.loadArchivedSessions(reset: false) }
                }
                .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            }
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    @ViewBuilder
    private var resultsBody: some View {
        let items = hits
        let hasNoItemsAtAll = sourceSessions.isEmpty && (appState.archivedCount ?? 0) == 0
        if items.isEmpty {
            VStack(alignment: .leading, spacing: 0) {
                if let empty = Self.emptyText(
                    hasQuery: hasQuery,
                    hasNoItemsAtAll: hasNoItemsAtAll,
                    isSearching: search.isSearching,
                    hasError: hasQuery && search.error != nil,
                    hasUnloadedArchived: hasUnloadedArchived,
                    isConnected: appState.isConnected,
                    isLoadingArchived: appState.isLoadingArchived,
                    hasArchivedError: appState.archivedError != nil,
                    hasLoadedArchived: appState.hasLoadedArchived
                ) {
                    Text(empty)
                        .type(.body)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: ScreenWidth.column - 2 * Space.side, alignment: .leading)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.top, 24)
                }
                if showsArchivedFallbackFooter {
                    archivedFallbackFooter
                }
            }
            .padding(.horizontal, Space.side)
            .frame(maxWidth: ScreenWidth.column, alignment: .leading)
            .frame(maxWidth: .infinity, alignment: .leading)
            Spacer(minLength: 0)
        } else {
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(items.enumerated()), id: \.element.id) { index, hit in
                        SearchHitRow(hit: hit, hasRule: index > 0, isAccessibilitySize: typeSize.isAccessibilitySize) {
                            choose(hit)
                        }
                    }
                    if search.hasMore {
                        Text(Copy.Screen.labelMoreMatchesAvailableTypeMoreToNarrow) // words: draft
                            .type(.label)
                            .foregroundStyle(HG.dim)
                            .padding(.vertical, 12)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .overlay(alignment: .top) { Rule() }
                    }
                    if showsArchivedFallbackFooter {
                        archivedFallbackFooter
                            .overlay(alignment: .top) { Rule() }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.bottom, 24)
                .frame(maxWidth: ScreenWidth.column)
                .frame(maxWidth: .infinity)
            }
            .scrollDismissesKeyboard(.interactively)
        }
    }

    private func loadArchivedIfNeeded(onlyForEmpty: Bool = false) {
        guard appState.isConnected,
              appState.supportsOrganization,
              !appState.hasLoadedArchived,
              !appState.isLoadingArchived else {
            return
        }
        if onlyForEmpty {
            guard !hasQuery && hasUnloadedArchived && sourceSessions.isEmpty else { return }
        } else {
            guard search.isLocalOnly || (!hasQuery && hasUnloadedArchived && sourceSessions.isEmpty) else { return }
        }
        Task { await appState.loadArchivedSessions(reset: true) }
    }

    private func reconnectSearch() {
        search.setHelper(activeHelper)
        search.resetFallback()
        search.search(query, in: sourceSessions)
        loadArchivedIfNeeded()
    }

    private func choose(_ hit: SessionSearchHit) {
        isTyping = false
        if hit.isArchived {
            appState.cacheSession(hit.session)
        }
        onSelect(hit.session, hit.messageID)
        dismiss()
    }

    static func emptyText(
        hasQuery: Bool,
        hasNoItemsAtAll: Bool,
        isSearching: Bool,
        hasError: Bool,
        hasUnloadedArchived: Bool,
        isConnected: Bool = true,
        isLoadingArchived: Bool = false,
        hasArchivedError: Bool = false,
        hasLoadedArchived: Bool = false
    ) -> String? {
        if hasNoItemsAtAll && !isSearching {
            return Copy.List.searchEmpty
        }
        if isSearching || hasError {
            return nil
        }
        if !hasQuery && hasUnloadedArchived {
            if !isConnected {
                return Copy.Screen.labelArchivedSessionsArenTLoadedOffline // words: draft
            }
            if isLoadingArchived {
                return Copy.Screen.labelLoadingArchivedSessions // words: draft
            }
            if hasArchivedError {
                return nil
            }
            return hasLoadedArchived ? Copy.List.searchNoMatch : Copy.Screen.labelLoadingArchivedSessions // words: draft
        }
        return Copy.List.searchNoMatch
    }

    static func snippet(for hit: SessionSearchHit) -> Snippet? {
        guard let match = hit.match else { return nil }
        let trimmed = match.text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if match.field == .title && trimmed == hit.session.title {
            return nil
        }
        // Keep `match.text` intact so UTF-16 `at` offsets remain aligned with `stringRange`.
        let range = match.stringRange
        switch match.field {
        case .title, .message, .other:
            return Snippet(label: nil, text: match.text, highlightRange: range, isMono: false)
        case .branch:
            return Snippet(label: Copy.Screen.labelBranch, text: match.text, highlightRange: range, isMono: true) // words: draft
        case .file:
            return Snippet(label: Copy.Screen.labelFile, text: match.text, highlightRange: range, isMono: true) // words: draft
        case .pr:
            return Snippet(label: Copy.Screen.labelPullRequest2, text: match.text, highlightRange: range, isMono: true) // words: draft
        case .project:
            return Snippet(label: Copy.Screen.labelProject, text: match.text, highlightRange: range, isMono: false) // words: draft
        }
    }

    static func highlightedSnippet(_ snippet: Snippet) -> AttributedString {
        var attributed = AttributedString(snippet.text)
        if let range = snippet.highlightRange,
           let lower = AttributedString.Index(range.lowerBound, within: attributed),
           let upper = AttributedString.Index(range.upperBound, within: attributed),
           lower < upper {
            attributed[lower..<upper].foregroundColor = HG.ink
            attributed[lower..<upper].backgroundColor = HG.ink.opacity(0.14)
        }
        return attributed
    }
}

private struct SearchHitRow: View {
    let hit: SessionSearchHit
    let hasRule: Bool
    let isAccessibilitySize: Bool
    let onOpen: () -> Void

    var body: some View {
        let session = hit.session
        let archivedLabel = hit.archivedLabel
        let snippet = SessionSearchScreen.snippet(for: hit)
        let fallbackLine = SessionLine(session)
        let spokenTitle = archivedLabel.map { "\(session.title), \($0), \(session.mark.spoken)" }
            ?? "\(session.title), \(session.mark.spoken)"
        let spokenValue = snippet.map { item in
            item.label.map { "\($0), \(item.text)" } ?? item.text
        } ?? fallbackLine.plain

        Button(action: onOpen) {
            HStack(alignment: .firstTextBaseline, spacing: 14) {
                StatusMark(kind: session.mark, size: 14)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                VStack(alignment: .leading, spacing: 2) {
                    HStack(alignment: .firstTextBaseline, spacing: 10) {
                        Text(session.title)
                            .type(.rowStrong)
                            .foregroundStyle(HG.ink)
                            .lineLimit(isAccessibilitySize ? nil : 2)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if let archivedLabel {
                            Text(archivedLabel)
                                .type(.label)
                                .foregroundStyle(HG.dim)
                                .fixedSize()
                        }
                        Text(TimestampFormatter.short(session.updatedAt))
                            .type(.monoSmall)
                            .foregroundStyle(HG.dim)
                            .fixedSize()
                    }
                    if let snippet {
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            if let label = snippet.label {
                                Text(label)
                                    .type(.label)
                                    .foregroundStyle(HG.dim)
                                    .fixedSize()
                            }
                            Text(SessionSearchScreen.highlightedSnippet(snippet))
                                .type(snippet.isMono ? .monoSmall : .label)
                                .foregroundStyle(HG.muted)
                                .lineLimit(isAccessibilitySize ? nil : 2)
                                .truncationMode(.tail)
                                .multilineTextAlignment(.leading)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    } else {
                        SessionReason(line: fallbackLine, code: .monoSmall, lines: isAccessibilitySize ? nil : 1)
                            .type(.label)
                            .multilineTextAlignment(.leading)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 10)
            .frame(minHeight: 58)
            .overlay(alignment: .top) { if hasRule { Rule() } }
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spokenTitle)
        .accessibilityValue(spokenValue)
        .accessibilityAddTraits(.isButton)
    }
}
