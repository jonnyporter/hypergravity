import AppKit
import SwiftUI

/// Window routing surface used by `SearchPanel` so tests can exercise default resolution without creating `NSWindow`s.
@MainActor
protocol SearchWindowRouter: AnyObject {
    func show(_ id: String)
    func openAlone(_ id: String)
    func model(_ kind: Desk.Kind) -> WindowModel?
}

extension Desk: SearchWindowRouter {}

/// Finds a project or session by title, branch, file, or message and goes there.
/// Arrows choose, Return opens, and Command-Return opens a session in its own window.
struct SearchPanel: View {
    enum ReturnAction: Equatable {
        case main
        case alone
        case ignore
    }

    struct Snippet: Equatable {
        let label: String?
        let text: String
        let highlightRange: Range<String.Index>?
        let isMono: Bool
    }

    private enum SearchHit: Identifiable {
        case project(ProjectRow)
        case session(SessionSearchHit)

        var id: String {
            switch self {
            case let .project(project): return "project:\(project.path)"
            case let .session(hit): return "session:\(hit.id)"
            }
        }
    }

    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    @State private var search = ""
    @State private var sessionSearch = SessionSearch()
    @State private var hasStartedSearch = false
    @State private var chosenID: SearchHit.ID?
    @FocusState private var isTyping: Bool

    private var sourceSessions: [SessionSummary] {
        Self.sourceSessions(
            active: app.groups.all,
            later: app.groups.later,
            archived: app.archivedSessions,
            cached: Array(app.cachedSessions.values)
        )
    }

    private var hasUnloadedArchived: Bool {
        let loadedArchivedCount = Set(
            app.archivedSessions.map(\.id)
                + app.cachedSessions.values.filter(\.isArchived).map(\.id)
        ).count
        return (app.archivedCount ?? 0) > loadedArchivedCount
    }

    private var hasQuery: Bool {
        !search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
    }

    private var matchingProjects: [ProjectRow] {
        guard app.supportsProjects else { return [] }
        let matched = app.projects.filter { Self.matches($0, search) }
        return hasQuery ? matched : Array(matched.prefix(Sidebar.fewProjects))
    }

    private var matchingSessions: [SessionSearchHit] {
        hasStartedSearch ? sessionSearch.results : SessionSearch.localHits(in: sourceSessions, query: search)
    }

    var body: some View {
        let projects = matchingProjects
        let sessions = matchingSessions
        let hits = projects.map(SearchHit.project) + sessions.map(SearchHit.session)
        let hitIDs = hits.map(\.id)
        let activeID = Self.resolvedSelection(chosenID: chosenID, in: hitIDs)
        let prompt = Self.placeholder(isLocalOnly: sessionSearch.isLocalOnly, supportsProjects: app.supportsProjects)
        let notice = hasQuery ? sessionSearch.notice : nil
        let searchError = hasQuery ? sessionSearch.error : nil
        let showsEmpty = hits.isEmpty
        let hasNoItemsAtAll = app.sessions.isEmpty && app.projects.isEmpty && (app.archivedCount ?? 0) == 0

        ZStack(alignment: .top) {
            Color.black.opacity(0.5)
                .ignoresSafeArea()
                .onTapGesture { window.isSearching = false }
                .accessibilityHidden(true)
            VStack(spacing: 0) {
                searchField(prompt: prompt, hits: hits, hitIDs: hitIDs, activeID: activeID)
                Rule()
                statusBanner(error: searchError, notice: notice)
                if showsEmpty {
                    emptyView(
                        hasQuery: hasQuery,
                        hasNoItemsAtAll: hasNoItemsAtAll,
                        hasError: searchError != nil,
                        hasUnloadedArchived: hasUnloadedArchived
                    )
                } else {
                    resultsList(projects: projects, sessions: sessions, activeID: activeID)
                }
            }
            .frame(width: 560)
            .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.background) }
            .overlay { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.dim, lineWidth: 1) }
            .clipShape(RoundedRectangle(cornerRadius: Space.cardRadius))
            .padding(.top, 90)
        }
        .onAppear {
            isTyping = true
            hasStartedSearch = true
            sessionSearch.setHelper(app.client)
            sessionSearch.search(search, in: sourceSessions)
        }
        .onDisappear {
            sessionSearch.cancel()
        }
        .onChange(of: app.connectionGeneration) { _, _ in
            Self.handleReconnect(
                search: sessionSearch,
                client: app.client,
                query: search,
                sessions: sourceSessions
            )
        }
        .onChange(of: sessionSearch.isLocalOnly) { _, isLocalOnly in
            guard isLocalOnly, app.supportsOrganization, !app.hasLoadedArchived, !app.isLoadingArchived else { return }
            Task { await app.loadArchivedSessions(reset: true) }
        }
        .onChange(of: search) { _, newQuery in
            chosenID = nil
            sessionSearch.search(newQuery, in: sourceSessions)
        }
        .onChange(of: sourceSessions) { _, updated in
            sessionSearch.updateSessions(updated)
        }
        .onChange(of: hitIDs) { _, ids in
            chosenID = Self.resolvedSelection(chosenID: chosenID, in: ids)
        }
        .onExitCommand { window.isSearching = false }
        .accessibilityAddTraits(.isModal)
    }

    private func searchField(
        prompt: String,
        hits: [SearchHit],
        hitIDs: [SearchHit.ID],
        activeID: SearchHit.ID?
    ) -> some View {
        let promptText = Text(prompt).foregroundStyle(HG.dim)
        return HStack(spacing: 10) {
            TextField("", text: $search, prompt: promptText)
                .textFieldStyle(.plain)
                .type(.lead)
                .foregroundStyle(HG.ink)
                .focused($isTyping)
                .accessibilityLabel(prompt)
                .onSubmit {
                    let flags = NSApp?.currentEvent?.modifierFlags ?? []
                    guard Self.shouldHandleSubmit(eventModifiers: flags), !Self.hasMarkedTextInFieldEditor() else { return }
                    open(hits, selectedID: activeID, isAlone: false)
                }
                .onKeyPress(.downArrow) { move(1, activeID: activeID, in: hitIDs) }
                .onKeyPress(.upArrow) { move(-1, activeID: activeID, in: hitIDs) }
                .onKeyPress(.return, phases: .down) { (press: KeyPress) -> KeyPress.Result in
                    handleReturn(modifiers: press.modifiers, hits: hits, selectedID: activeID)
                }
            if sessionSearch.showsSearching {
                Text(Copy.Screen.labelSearching) // words: draft
                    .type(.macNote)
                    .foregroundStyle(HG.dim)
                    .fixedSize()
            }
        }
        .padding(.horizontal, 20)
        .frame(height: 54)
    }

    @ViewBuilder
    private func statusBanner(error: String?, notice: String?) -> some View {
        if let error {
            Text(error)
                .type(.macNote)
                .foregroundStyle(HG.bad)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 20)
                .padding(.vertical, 8)
            Rule()
        } else if let notice {
            Text(notice)
                .type(.macNote)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, 20)
                .padding(.vertical, 8)
            Rule()
        }
    }

    @ViewBuilder
    private func emptyView(
        hasQuery: Bool,
        hasNoItemsAtAll: Bool,
        hasError: Bool,
        hasUnloadedArchived: Bool
    ) -> some View {
        if let emptyText = Self.emptyText(
            hasQuery: hasQuery,
            hasNoItemsAtAll: hasNoItemsAtAll,
            isSearching: sessionSearch.isSearching,
            hasError: hasError,
            hasUnloadedArchived: hasUnloadedArchived
        ) {
            Text(emptyText)
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(20)
        }
    }

    private func resultsList(
        projects: [ProjectRow],
        sessions: [SessionSearchHit],
        activeID: SearchHit.ID?
    ) -> some View {
        ScrollViewReader { proxy in
            ScrollView {
                LazyVStack(alignment: .leading, spacing: 0) {
                    if !projects.isEmpty {
                        MacLabel(Copy.Project.name)
                            .padding(.horizontal, 10)
                            .padding(.top, 4)
                            .padding(.bottom, 4)
                        ForEach(projects) { project in
                            let hit = SearchHit.project(project)
                            SidebarProjectRow(project: project, isOpen: hit.id == activeID, showsPath: true) {
                                go(hit, isAlone: false)
                            }
                            .id(hit.id)
                        }
                    }
                    if !sessions.isEmpty {
                        if !projects.isEmpty {
                            MacLabel(Copy.Screen.labelSessions)
                                .padding(.horizontal, 10)
                                .padding(.top, 10)
                                .padding(.bottom, 4)
                        }
                        ForEach(sessions) { sessionHit in
                            let hit = SearchHit.session(sessionHit)
                            SearchSessionRow(hit: sessionHit, isOpen: hit.id == activeID) {
                                go(hit, isAlone: false)
                            }
                            .id(hit.id)
                        }
                        if sessionSearch.hasMore {
                            Text(Copy.Screen.labelMoreMatchesAvailableTypeMoreToNarrow) // words: draft
                                .type(.macNote)
                                .foregroundStyle(HG.dim)
                                .padding(.horizontal, 10)
                                .padding(.vertical, 8)
                        }
                    }
                }
                .padding(10)
            }
            .frame(maxHeight: 48 * 7 + 20)
            .fixedSize(horizontal: false, vertical: true)
            .onChange(of: activeID) { _, id in
                if let id { proxy.scrollTo(id) }
            }
        }
    }

    private func handleReturn(
        modifiers: EventModifiers,
        hits: [SearchHit],
        selectedID: SearchHit.ID?
    ) -> KeyPress.Result {
        switch Self.returnAction(modifiers: modifiers, hasMarkedText: Self.hasMarkedTextInFieldEditor()) {
        case .alone:
            open(hits, selectedID: selectedID, isAlone: true)
            return .handled
        case .main:
            open(hits, selectedID: selectedID, isAlone: false)
            return .handled
        case .ignore:
            return .ignored
        }
    }

    static func handleReconnect(
        search: SessionSearch,
        client: (any SessionSearchHelper)?,
        query: String,
        sessions: [SessionSummary]
    ) {
        search.setHelper(client)
        // AppModel reuses the same APIClient instance across reconnects, so setHelper alone can skip resetFallback().
        search.resetFallback()
        search.search(query, in: sessions)
    }

    static func placeholder(isLocalOnly: Bool, supportsProjects: Bool) -> String {
        if isLocalOnly {
            return supportsProjects ? Copy.Project.searchPlaceholder : Copy.Screen.labelSearchSessions
        }
        return Copy.List.searchPlaceholder
    }

    static func emptyText(
        hasQuery: Bool = true,
        hasNoItemsAtAll: Bool,
        isSearching: Bool,
        hasError: Bool,
        hasUnloadedArchived: Bool = false
    ) -> String? {
        if hasNoItemsAtAll && !isSearching {
            return Copy.List.searchEmpty
        }
        if isSearching || hasError {
            return nil
        }
        if !hasQuery && hasUnloadedArchived {
            return nil
        }
        return Copy.List.searchNoMatch
    }

    static func returnAction(modifiers: EventModifiers, hasMarkedText: Bool = false) -> ReturnAction {
        if modifiers.contains(.command) {
            return .alone
        }
        if hasMarkedText || !modifiers.intersection([.option, .control, .shift]).isEmpty {
            return .ignore
        }
        return .main
    }

    static func shouldHandleSubmit(eventModifiers: NSEvent.ModifierFlags) -> Bool {
        eventModifiers.intersection([.shift, .option, .control]).isEmpty
    }

    private static func hasMarkedTextInFieldEditor() -> Bool {
        guard let editor = NSApp?.keyWindow?.firstResponder as? NSTextView else {
            return false
        }
        return editor.hasMarkedText()
    }

    @discardableResult
    static func handleSessionReturn(
        modifiers: EventModifiers,
        hasMarkedText: Bool,
        session: SessionSummary,
        messageID: String?,
        from sourceWindow: WindowModel,
        app: AppModel,
        router: (any SearchWindowRouter)? = nil
    ) -> KeyPress.Result {
        switch returnAction(modifiers: modifiers, hasMarkedText: hasMarkedText) {
        case .alone:
            openSession(session, messageID: messageID, isAlone: true, from: sourceWindow, app: app, router: router)
            return .handled
        case .main:
            openSession(session, messageID: messageID, isAlone: false, from: sourceWindow, app: app, router: router)
            return .handled
        case .ignore:
            return .ignored
        }
    }

    static func sourceSessions(
        active: [SessionSummary],
        later: [SessionSummary],
        archived: [SessionSummary],
        cached: [SessionSummary] = []
    ) -> [SessionSummary] {
        let sortedCached = cached.sorted {
            (($0.archivedAt ?? $0.updatedAt), $0.id) > (($1.archivedAt ?? $1.updatedAt), $1.id)
        }
        var seen = Set<String>()
        var combined: [SessionSummary] = []
        for session in active + later + archived + sortedCached where seen.insert(session.id).inserted {
            combined.append(session)
        }
        return combined
    }

    static func archivedLabel(for hit: SessionSearchHit) -> String? {
        hit.isArchived ? Copy.List.archived : nil
    }

    static func snippet(for hit: SessionSearchHit) -> Snippet? {
        guard let match = hit.match else { return nil }
        let trimmed = match.text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return nil }
        if match.field == .title && trimmed == hit.session.title {
            return nil
        }
        // Keep `match.text` intact so UTF-16 `at` offsets stay aligned with `stringRange`.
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

    static func resolvedSelection(chosenID: String?, in hitIDs: [String]) -> String? {
        if let chosenID, hitIDs.contains(chosenID) {
            return chosenID
        }
        return hitIDs.first
    }

    static func movedSelection(from currentID: String?, step: Int, in hitIDs: [String]) -> String? {
        guard !hitIDs.isEmpty else { return nil }
        let resolved = resolvedSelection(chosenID: currentID, in: hitIDs)
        let currentIndex = resolved.flatMap { hitIDs.firstIndex(of: $0) } ?? 0
        let nextIndex = min(max(currentIndex + step, 0), hitIDs.count - 1)
        return hitIDs[nextIndex]
    }

    static func openSession(
        _ session: SessionSummary,
        messageID: String?,
        isAlone: Bool,
        from sourceWindow: WindowModel,
        app: AppModel,
        router: (any SearchWindowRouter)? = nil
    ) {
        let target = router ?? Desk.shared
        sourceWindow.isSearching = false
        if session.isArchived || !app.sessions.contains(where: { $0.id == session.id }) {
            app.cacheSession(session)
        }
        if isAlone {
            target.openAlone(session.id)
        } else {
            target.show(session.id)
        }
        let resolved: WindowModel?
        if isAlone {
            resolved = target.model(.session(session.id))
        } else {
            resolved = target.model(.session(session.id)) ?? target.model(.main)
        }
        resolved?.setTargetMessage(messageID)
    }

    private static func matches(_ project: ProjectRow, _ search: String) -> Bool {
        let words = search.split(whereSeparator: \.isWhitespace)
        guard !words.isEmpty else { return true }
        let text = [project.name, PathWords.short(project.path), project.path].joined(separator: " ")
        return words.allSatisfy { text.localizedStandardContains($0) }
    }

    private func move(_ step: Int, activeID: SearchHit.ID?, in hitIDs: [SearchHit.ID]) -> KeyPress.Result {
        chosenID = Self.movedSelection(from: activeID, step: step, in: hitIDs)
        return .handled
    }

    private func open(_ hits: [SearchHit], selectedID: SearchHit.ID?, isAlone: Bool) {
        guard let selectedID, let hit = hits.first(where: { $0.id == selectedID }) else { return }
        go(hit, isAlone: isAlone)
    }

    private func go(_ hit: SearchHit, isAlone: Bool) {
        switch hit {
        case let .project(project):
            window.isSearching = false
            if window.isSingle {
                Desk.shared.showProject(project.path)
            } else {
                window.showProject(project.path)
            }
        case let .session(sessionHit):
            Self.openSession(
                sessionHit.session,
                messageID: sessionHit.messageID,
                isAlone: isAlone,
                from: window,
                app: app
            )
        }
    }
}

private struct SearchSessionRow: View {
    let hit: SessionSearchHit
    let isOpen: Bool
    let onOpen: () -> Void

    @State private var isOver = false

    var body: some View {
        let session = hit.session
        let quiet = isOpen ? HG.muted : HG.dim
        let archivedLabel = SearchPanel.archivedLabel(for: hit)
        let snippet = SearchPanel.snippet(for: hit)
        let fallbackLine = SessionLine(session)
        let spokenTitle = archivedLabel.map { "\(session.title), \($0), \(session.mark.spoken)" }
            ?? "\(session.title), \(session.mark.spoken)"
        let spokenValue = snippet.map { snippet in
            snippet.label.map { "\($0), \(snippet.text)" } ?? snippet.text
        } ?? fallbackLine.plain

        Button(action: onOpen) {
            HStack(alignment: .firstTextBaseline, spacing: 11) {
                StatusMark(kind: session.mark, size: 13)
                    .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                VStack(alignment: .leading, spacing: 1) {
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(session.title)
                            .type(.macRow)
                            .foregroundStyle(HG.ink)
                            .lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if let archivedLabel {
                            Text(archivedLabel)
                                .type(.macNote)
                                .foregroundStyle(quiet)
                                .fixedSize()
                        }
                        SessionTime(session: session, color: quiet)
                            .allowsHitTesting(false)
                    }
                    if let snippet {
                        HStack(alignment: .firstTextBaseline, spacing: 6) {
                            if let label = snippet.label {
                                Text(label)
                                    .type(.macNote)
                                    .foregroundStyle(quiet)
                                    .fixedSize()
                            }
                            Text(SearchPanel.highlightedSnippet(snippet))
                                .type(snippet.isMono ? .macMonoSmall : .macNote)
                                .foregroundStyle(HG.muted)
                                .lineLimit(2)
                                .truncationMode(.tail)
                                .multilineTextAlignment(.leading)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    } else {
                        SessionReason(line: fallbackLine, code: .macMonoSmall, lines: 1, folder: quiet)
                            .type(.macNote)
                            .multilineTextAlignment(.leading)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, 6)
            .frame(minHeight: 48)
            .background { RoundedRectangle(cornerRadius: 9).fill(isOpen ? HG.accentSoft : isOver ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .onHover { isOver = $0 }
        .help(spokenValue.isEmpty ? session.title : "\(session.title)\n\(spokenValue)")
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(spokenTitle)
        .accessibilityValue(spokenValue)
        .accessibilityAddTraits(isOpen ? [.isButton, .isSelected] : .isButton)
    }
}
