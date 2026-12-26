import SwiftUI

/// Finds a project or session by its title or folder and goes there. Arrows choose, Return opens.
struct SearchPanel: View {
    private enum SearchHit: Identifiable {
        case project(ProjectRow)
        case session(SessionSummary)

        var id: String {
            switch self {
            case let .project(project): return "project:\(project.path)"
            case let .session(session): return "session:\(session.id)"
            }
        }
    }

    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    @State private var search = ""
    @State private var chosenID: SearchHit.ID?
    @FocusState private var isTyping: Bool

    private var matchingProjects: [ProjectRow] {
        guard app.supportsProjects else { return [] }
        let matched = app.projects.filter { Self.matches($0, search) }
        let isEmptyQuery = search.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return isEmptyQuery ? Array(matched.prefix(Sidebar.fewProjects)) : matched
    }

    private var matchingSessions: [SessionSummary] {
        app.groups.all.filter { SessionWords.matches($0, search) }
    }

    var body: some View {
        let projects = matchingProjects
        let sessions = matchingSessions
        let hits = projects.map(SearchHit.project) + sessions.map(SearchHit.session)
        let hitIDs = hits.map(\.id)
        let activeID = Self.resolvedSelection(chosenID: chosenID, in: hitIDs)
        let prompt = app.supportsProjects ? Copy.Project.searchPlaceholder : "Search sessions"
        ZStack(alignment: .top) {
            Color.black.opacity(0.5)
                .ignoresSafeArea()
                .onTapGesture { window.isSearching = false }
                .accessibilityHidden(true)
            VStack(spacing: 0) {
                TextField("", text: $search, prompt: Text(prompt).foregroundStyle(HG.dim))
                    .textFieldStyle(.plain)
                    .type(.lead)
                    .foregroundStyle(HG.ink)
                    .focused($isTyping)
                    .padding(.horizontal, 20)
                    .frame(height: 54)
                    .accessibilityLabel(prompt)
                    .onSubmit { open(hits, selectedID: activeID) }
                    .onKeyPress(.downArrow) { move(1, activeID: activeID, in: hitIDs) }
                    .onKeyPress(.upArrow) { move(-1, activeID: activeID, in: hitIDs) }
                Rule()
                if hits.isEmpty {
                    let emptyText = app.sessions.isEmpty && app.projects.isEmpty
                        ? "No sessions yet."
                        : (app.supportsProjects ? Copy.Project.searchNoMatch : "No matching session titles or folders.")
                    Text(emptyText)
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(20)
                } else {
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
                                            go(hit)
                                        }
                                        .id(hit.id)
                                    }
                                }
                                if !sessions.isEmpty {
                                    if !projects.isEmpty {
                                        MacLabel("Sessions")
                                            .padding(.horizontal, 10)
                                            .padding(.top, 10)
                                            .padding(.bottom, 4)
                                    }
                                    ForEach(sessions) { session in
                                        let hit = SearchHit.session(session)
                                        SessionRow(session: session, isOpen: hit.id == activeID) {
                                            go(hit)
                                        }
                                        .id(hit.id)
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
            }
            .frame(width: 560)
            .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.background) }
            .overlay { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.dim, lineWidth: 1) }
            .clipShape(RoundedRectangle(cornerRadius: Space.cardRadius))
            .padding(.top, 90)
        }
        .onAppear { isTyping = true }
        .onChange(of: search) { _, _ in chosenID = nil }
        .onChange(of: hitIDs) { _, ids in
            chosenID = Self.resolvedSelection(chosenID: chosenID, in: ids)
        }
        .onExitCommand { window.isSearching = false }
        .accessibilityAddTraits(.isModal)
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

    private func open(_ hits: [SearchHit], selectedID: SearchHit.ID?) {
        guard let selectedID, let hit = hits.first(where: { $0.id == selectedID }) else { return }
        go(hit)
    }

    private func go(_ hit: SearchHit) {
        switch hit {
        case let .project(project):
            if window.isSingle {
                window.isSearching = false
                Desk.shared.showProject(project.path)
            } else {
                window.showProject(project.path)
            }
        case let .session(session):
            if window.isSingle {
                window.isSearching = false
                Desk.shared.show(session.id)
            } else {
                window.show(session.id)
            }
        }
    }
}
