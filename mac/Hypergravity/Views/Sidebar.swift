import AppKit
import Observation
import SwiftUI

/// The name, this Mac with its black hole, list order toggle, and all sessions.
struct Sidebar: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.dynamicTypeSize) private var typeSize

    @FocusState private var focusedSession: String?
    @State private var freeze = MacListFreeze()
    @State private var workOverrides = MacWorkOverrides()
    @State private var expandedGroups: Set<String> = []
    @State private var expandedPlanGroups: Set<String> = []
    @State private var collapsedProjects: Set<String> = []
    @State private var showsLater = false
    @State private var showsArchived = false
    @State private var lastScrollOffset: CGFloat?
    @State private var undoingSessionID: String?
    @State private var rowProblems: [String: String] = [:]
    @State private var menuObservers: [NSObjectProtocol] = []
    @State private var showsArchivedProjects = false
    @State private var showsAllProjects = false

    static let fewProjects = 4

    var body: some View {
        let displayed = freeze.hasDisplayed ? freeze.groups : app.groups.groups
        let showsOrderToggle = app.launchList?.rows.isEmpty == false || !displayed.isEmpty || !app.groups.later.isEmpty || (app.archivedCount ?? 0) > 0
        let showsFooterDisclosures = app.supportsOrganization && (!app.groups.later.isEmpty || (app.archivedCount ?? 0) > 0)

        VStack(alignment: .leading, spacing: 0) {
            HStack {
                Spacer()
                SidebarButton(isOpen: true) { window.showsSidebar = false }
            }
            .padding(.trailing, 13)
            .frame(height: 52)
            .background { WindowDragArea() }

            HStack {
                Text(Copy.Screen.labelHypergravity)
                    .type(.brand)
                    .lineLimit(1)
                    .minimumScaleFactor(0.6)
                    .foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
                Spacer(minLength: 8)
                RoundButton(.new, Copy.Screen.labelNewSession, keys: AppCommand.newSession.keys, isFilled: false) { window.startNew() }
            }
            .padding(.horizontal, 20)

            mac.padding(.horizontal, 20).padding(.top, 14)
            WaitingList(serverID: app.supervisor.running?.serverID ?? app.status?.serverID) { window.show($0) }
                .padding(.horizontal, 20)

            if showsOrderToggle {
                orderToggle.disabled(app.launchList != nil)
                    .padding(.horizontal, 20)
                    .padding(.top, 14)
            }

            pendingBar
            if app.isConnected, !app.externalRequests.isEmpty, let client = app.client {
                ExternalRequests(requests: app.externalRequests, client: client) { app.refresh() }
                    .padding(.horizontal, 20).padding(.vertical, 8)
            }

            ScrollViewReader { proxy in
                ScrollView {
                    VStack(alignment: .leading, spacing: 0) {
                        scrollProbe
                        if let summary = app.rulesSummary, rulesOnTop(summary) {
                            Button { window.showRules() } label: {
                                HStack {
                                    Text(Copy.Rules.title)
                                    Spacer()
                                    Text(summary).type(.macNote).foregroundStyle(HG.muted)
                                }
                            }
                            .buttonStyle(.macQuiet(HG.ink, .macRowStrong))
                            .padding(.horizontal, 20)
                            .padding(.bottom, 12)
                        }
                        if app.groups.waiting.count >= 2 {
                            Button(Copy.Decisions.summary(app.groups.waiting.count, seconds: app.groups.waiting.count * 20)) {
                                window.showDecisions()
                            }
                            .buttonStyle(.macQuiet(HG.accentText, .macRowStrong))
                            .padding(.horizontal, 20)
                        }
                        if let list = app.launchList {
                            savedRows(list)
                        } else {
                            lists(displayed, proxy: proxy)
                        }
                        // By project, the projects without a session still have their place.
                        if app.preferences.listOrder == .project, app.supportsProjects, !quietProjects.isEmpty {
                            projects
                                .padding(.top, 18)
                        }
                        if showsFooterDisclosures {
                            footerDisclosures
                                .padding(.top, displayed.isEmpty ? 0 : 18)
                        }
                    }
                    .padding(.bottom, app.listUndo.current != nil ? 64 : 16)
                }
                .coordinateSpace(name: "sidebarScroll")
                .onPreferenceChange(SidebarScrollOffsetKey.self) { offset in
                    if let previous = lastScrollOffset, abs(offset - previous) > 0.5 {
                        freeze.beganScrolling()
                    }
                    lastScrollOffset = offset
                }
                .scrollBounceBehavior(.basedOnSize)
                .overlay(alignment: .bottom) {
                    if let entry = app.listUndo.current {
                        undoStrip(entry)
                    } else if let receipt = app.listUndo.completed {
                        MoveReceipt(message: receipt)
                    }
                }
            }

            UpdateLine(updates: MacUpdates.shared)
            foot
        }
        .accessibilityElement(children: .contain)
        .accessibilityLabel(Copy.Screen.labelSessions)
        .onHover { hovering in
            if hovering {
                freeze.begin(.hover)
            } else {
                freeze.end(.hover)
            }
        }
        .onAppear {
            freeze.sync(app.groups, reduceMotion: reduceMotion)
            installMenuObservers()
        }
        .onDisappear {
            freeze.stop()
            removeMenuObservers()
        }
        .onChange(of: reduceMotion) { _, newValue in
            freeze.setReduceMotion(newValue)
        }
        .onChange(of: app.groups) { _, newGroups in
            freeze.sync(newGroups, reduceMotion: reduceMotion)
            workOverrides.reconcile(with: newGroups.all)
            let validIDs = Set(newGroups.all.map(\.id))
            rowProblems = rowProblems.filter { validIDs.contains($0.key) }
        }
        .onChange(of: app.listUndo.current?.token) { _, _ in
            if let entry = app.listUndo.current {
                freeze.applyUserChange(app.groups, sessionID: entry.sessionID)
            }
        }
        .onChange(of: app.listUndo.isUndoing) { _, isUndoing in
            if isUndoing {
                undoingSessionID = app.listUndo.current?.sessionID
            } else if app.listUndo.current != nil {
                // Failed undo keeps `current` in place and drops `isUndoing`; clear so expiry never jumps the row.
                undoingSessionID = nil
            }
        }
        .onChange(of: app.listUndo.current) { old, next in
            guard next == nil, let old else {
                if !app.listUndo.isUndoing {
                    undoingSessionID = nil
                }
                return
            }
            if let sessionID = undoingSessionID, sessionID == old.sessionID {
                undoingSessionID = nil
                freeze.applyUserChange(app.groups, sessionID: sessionID)
            } else if !app.listUndo.isUndoing, Date() < old.expiresAt {
                if case .delete = old.action { return }
                // Early dismissal before expiry comes from a failed organization PATCH in AppModel.
                freeze.applyUserChange(app.groups, sessionID: old.sessionID)
            }
        }
        .onChange(of: app.groups.later.isEmpty) { _, isEmpty in
            if isEmpty { showsLater = false }
        }
        .onChange(of: app.archivedCount ?? 0) { _, count in
            if count == 0 { showsArchived = false }
        }
        .onChange(of: window.sessionID) { _, id in
            guard let id, let groupID = app.session(id)?.work?.group?.id else { return }
            expandedPlanGroups.insert(groupID)
        }
        .modifier(CloudList(client: app.client))
        .task(id: app.groups.planRoofs.isEmpty ? "" : "\(app.isConnected)|\(app.connectionGeneration)") {
            guard app.isConnected, !app.groups.planRoofs.isEmpty else { return }
            await app.loadGroups()
        }
    }

    // MARK: - Fixed header

    private func savedRows(_ list: LaunchList) -> some View {
        LazyVStack(alignment: .leading, spacing: 0) {
            ForEach(list.rows) { row in
                if row.startsGroup {
                    MacLabel(" ").hidden()
                        .overlay { Rule().padding(.horizontal, 20) }
                        .padding(.top, row.id == list.rows.first?.id ? 4 : 18)
                        .padding(.bottom, 4)
                }
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: row.title).type(.macRow).foregroundStyle(HG.ink)
                    if let folder = row.folder {
                        Text(verbatim: folder).type(.macNote).foregroundStyle(HG.muted)
                    }
                }
                .lineLimit(1)
                .padding(.leading, 44).padding(.trailing, 20)
                .padding(.vertical, 6)
                .frame(maxWidth: .infinity, minHeight: 48, alignment: .leading)
            }
        }
    }

    private var mac: some View {
        Button { window.showMac() } label: {
            HStack(spacing: 13) {
                HoleOfThisMac(size: 62)
                if app.firstStartLayout == .loading {
                    Text(Copy.Places.thisMac).type(.macBar).foregroundStyle(HG.ink)
                } else {
                    MacLines()
                }
            }
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityHint(Copy.Screen.labelShowsModelsAndMemory)
        .help(Copy.Screen.labelModelsAndMemory)
    }

    // MARK: - Projects

    /// Projects that have no heading above, because no session of theirs is listed.
    private var quietProjects: [ProjectRow] {
        let listed = Set((freeze.hasDisplayed ? freeze.groups : app.groups.groups).compactMap(projectPath))
        return app.projects.filter { !listed.contains(WindowModel.normalizedProjectPath($0.path)) }
    }

    private func projectPath(of group: SessionGroups.Group) -> String? {
        guard case let .project(path) = group.kind, !WithoutProject.covers(path) else { return nil }
        return WindowModel.normalizedProjectPath(path)
    }

    private var projects: some View {
        let archived = quietProjects.filter { $0.archived }
        let all = quietProjects.filter { !$0.archived }
        let shown = showsAllProjects || all.count <= Self.fewProjects ? all : Array(all.prefix(Self.fewProjects))
        return VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.Project.name).padding(.horizontal, 20).padding(.bottom, 4)
            ForEach(shown) { project in
                SidebarProjectRow(
                    project: project,
                    isOpen: window.projectPath == WindowModel.normalizedProjectPath(project.path)
                ) {
                    window.showProject(project.path)
                }
                .projectMenu(path: project.missing ? nil : project.path, name: project.name, client: app.client) {
                    ProjectMoveMenu(project: project) { await app.organize(project, $0) }
                }
                .padding(.horizontal, 10)
            }
            if !archived.isEmpty {
                DisclosureGroup(Copy.List.archivedProjects, isExpanded: $showsArchivedProjects) {
                    ForEach(archived) { project in
                        SidebarProjectRow(project: project, isOpen: window.projectPath == project.path) {
                            window.showProject(project.path)
                        }
                        .projectMenu(path: project.missing ? nil : project.path, name: project.name, client: app.client) {
                            ProjectMoveMenu(project: project) { await app.organize(project, $0) }
                        }
                    }
                }
                .padding(.horizontal, 20)
            }
            if all.count > Self.fewProjects {
                Button(showsAllProjects ? Copy.List.fewer : Copy.List.all(all.count)) {
                    showsAllProjects.toggle()
                }
                .buttonStyle(.macQuiet())
                .padding(.leading, 20)
            }
        }
    }

    private var orderToggle: some View {
        SegmentRow(
            label: Copy.Screen.labelSessionOrder, // words: draft
            options: ListOrder.allCases,
            selection: Binding(
                get: { app.preferences.listOrder },
                set: { app.setListOrder($0) }
            ),
            minHeight: typeSize.isAccessibilitySize ? 38 : 28
        ) { $0.title }
    }

    /// Reserves a fixed height above the scroll area so pending updates never push rows down.
    private var pendingBar: some View {
        Group {
            if freeze.pendingCount > 0 {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(Copy.List.updatesPending(freeze.pendingCount))
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                    Spacer(minLength: 8)
                    Button(Copy.List.reorder) { freeze.reorder(app.groups, reduceMotion: reduceMotion) }
                        .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 22))
                        .fixedSize()
                }
                .padding(.horizontal, 20)
                .frame(maxHeight: .infinity)
                .overlay(alignment: .bottom) { Rule() }
            } else {
                Color.clear
            }
        }
        .frame(height: 26)
        .accessibilityElement(children: .contain)
    }

    private var scrollProbe: some View {
        Color.clear
            .frame(height: 0)
            .background {
                GeometryReader { geo in
                    Color.clear.preference(
                        key: SidebarScrollOffsetKey.self,
                        value: geo.frame(in: .named("sidebarScroll")).minY
                    )
                }
            }
            .accessibilityHidden(true)
    }

    // MARK: - Sessions

    private func entries(in group: SessionGroups.Group) -> [SessionGroups.Entry] {
        return freeze.hasDisplayed
            ? FoldedPlanEntries.resolve(
                in: group,
                from: freeze.foldedPlans,
                openID: window.sessionID,
                expanded: expandedGroups.contains(group.id)
            )
            : FoldedPlanEntries.resolve(
                in: group,
                from: app.groups,
                openID: window.sessionID,
                expanded: expandedGroups.contains(group.id)
            )
    }

    private func move(from id: String, by offset: Int, proxy: ScrollViewProxy) {
        let groups = freeze.hasDisplayed ? freeze.groups : app.groups.groups
        let visible = groups.filter { !collapsedProjects.contains($0.id) }.flatMap { entries(in: $0) }
        guard let next = Self.neighbor(of: id, by: offset, in: visible, expanded: expandedPlanGroups) else { return }
        freeze.touch()
        proxy.scrollTo(next)
        focusedSession = next
    }

    static func neighbor(
        of id: String, by offset: Int, in entries: [SessionGroups.Entry], expanded: Set<String>
    ) -> String? {
        let ids = entries.flatMap { entry -> [String] in
            switch entry {
            case let .session(session): return [session.id]
            case let .plan(roof): return expanded.contains(roof.id) ? roof.sessions.map(\.id) : []
            }
        }
        guard let index = ids.firstIndex(of: id), ids.indices.contains(index + offset) else { return nil }
        return ids[index + offset]
    }

    private func cloudRows(folder: String? = nil, excluding: [String] = []) -> some View {
        CloudRows(client: app.client, folder: folder, excluding: excluding) { session in
            app.cacheSession(session)
            app.refresh()
            window.show(session.id)
        }
        .padding(.horizontal, 20)
    }

    private func lists(_ displayed: [SessionGroups.Group], proxy: ScrollViewProxy) -> some View {
        VStack(alignment: .leading, spacing: 18) {
            cloudRows(excluding: displayed.compactMap(projectPath))
            ForEach(displayed) { group in
                let isProject: Bool = {
                    if case .project = group.kind { return true }
                    return false
                }()
                let isCollapsed = isProject && collapsedProjects.contains(group.id)
                let entries = entries(in: group)
                if !entries.isEmpty {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        groupHeading(group, isProject: isProject, isCollapsed: isCollapsed)
                            .padding(.horizontal, 20)
                            .padding(.bottom, isCollapsed ? 0 : 4)
                        if !isCollapsed {
                            if let path = projectPath(of: group) { cloudRows(folder: path) }
                            ForEach(entries) { entry in
                                switch entry {
                                case let .session(session):
                                    sidebarSessionRow(session, indent: 0, showsFolder: !isProject, proxy: proxy)
                                case let .plan(roof):
                                    let isPlanOpen = expandedPlanGroups.contains(roof.id)
                                    let liveLine = app.group(id: roof.id)?.line
                                    let summary = (liveLine?.isEmpty == false ? liveLine! : roof.summary)
                                    PlanGroupRow(
                                        roof: roof,
                                        summary: summary,
                                        isExpanded: isPlanOpen
                                    ) {
                                        freeze.touch()
                                        if isPlanOpen {
                                            expandedPlanGroups.remove(roof.id)
                                        } else {
                                            expandedPlanGroups.insert(roof.id)
                                        }
                                    }
                                    .padding(.horizontal, 10)
                                    if isPlanOpen {
                                        ForEach(roof.sessions) { child in
                                            sidebarSessionRow(child, indent: 18, showsFolder: !isProject, proxy: proxy)
                                        }
                                    }
                                }
                            }
                            let hidesSome = freeze.hasDisplayed
                                ? FoldedPlanEntries.hidesSome(in: group, from: freeze.foldedPlans, openID: window.sessionID)
                                : FoldedPlanEntries.hidesSome(in: group, from: app.groups, openID: window.sessionID)
                            if hidesSome {
                                let isExpanded = expandedGroups.contains(group.id)
                                Button(isExpanded ? Copy.List.fewer : Copy.List.all(group.sessions.count)) {
                                    freeze.touch()
                                    if isExpanded {
                                        expandedGroups.remove(group.id)
                                    } else {
                                        expandedGroups.insert(group.id)
                                    }
                                }
                                .buttonStyle(.macQuiet())
                                .padding(.leading, 46)
                            }
                        }
                    }
                }
            }
            if app.hasSessions, displayed.isEmpty, !app.supportsOrganization || (app.groups.later.isEmpty && (app.archivedCount ?? 0) == 0) {
                Text(Copy.List.searchEmpty)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .padding(.horizontal, 20)
            }
        }
        .padding(.top, 4)
    }

    private func sidebarSessionRow(_ session: SessionSummary, indent: CGFloat, showsFolder: Bool, proxy: ScrollViewProxy) -> some View {
        let effective = workOverrides.effective(session)
        let isDone = effective.work.map { $0.state == .done } ?? (!effective.isActive && !effective.isWaiting)
        return SessionRow(
            session: effective,
            liveWork: session.work,
            isOpen: window.sessionID == session.id,
            lines: isDone ? 1 : 3,
            showsActions: true,
            showsFolder: showsFolder,
            isFirstFilled: false,
            rowProblem: rowProblems[session.id],
            onProblem: { rowProblems[session.id] = $0 },
            onWork: { updated, basedOn in
                workOverrides.apply(updated, for: session.id, basedOn: basedOn)
            },
            onInteract: { freeze.touch() },
            onEditingChange: { freeze.setEditing(session.id, isEditing: $0) },
            onOpenApproval: { approval in
                window.show(session.id)
                window.look(at: approval)
            },
            onOpenQuestion: {
                window.show(session.id)
                window.askForAnswer()
            },
            onOpenPlace: { place in
                window.show(session.id)
                window.open(WindowModel.Side(place))
            },
            onOpenRestore: {
                window.show(session.id)
                window.ask = .restore(session.id, before: nil)
            },
            onOpenPullRequest: { step in
                window.show(session.id)
                window.showPullRequest(for: step)
            },
            onOpenRace: {
                window.show(session.id)
                window.open(.race)
            },
            onOpenPlan: {
                window.show(session.id)
                window.open(.plan)
            },
            onUserChange: { sessionID in
                freeze.applyUserChange(app.groups, sessionID: sessionID)
            },
            rowFocus: $focusedSession,
            moveRow: { move(from: session.id, by: $0, proxy: proxy) },
            onOpen: {
                freeze.touch()
                window.show(session.id)
            }
        )
        .id(session.id)
        .padding(.leading, indent)
        .padding(.horizontal, 10)
    }

    @ViewBuilder
    private func groupHeading(_ group: SessionGroups.Group, isProject: Bool, isCollapsed: Bool) -> some View {
        if isProject {
            HStack(alignment: .center, spacing: 6) {
                Button {
                    freeze.touch()
                    if isCollapsed {
                        collapsedProjects.remove(group.id)
                    } else {
                        collapsedProjects.insert(group.id)
                    }
                } label: {
                    Chevron(direction: isCollapsed ? .forward : .down, width: 5, lineWidth: 1.3)
                        .foregroundStyle(HG.dim)
                        .frame(width: 14, height: 18)
                        .contentShape(Rectangle())
                }
                .buttonStyle(.row)
                .accessibilityLabel(group.title)
                .accessibilityValue([Copy.Rules.sessionsCount(group.count), isCollapsed ? Copy.Files.isClosed : Copy.Files.isOpen].joined(separator: ", "))
                .accessibilityHint(isCollapsed ? Copy.Screen.labelShowsSessions : Copy.Screen.labelHidesSessions) // words: draft
                Button {
                    if app.supportsProjects, let path = projectPath(of: group) { window.showProject(path) }
                } label: {
                    HStack(spacing: 6) {
                        if let path = projectPath(of: group) {
                            ProjectIcon(path: path, name: group.title, client: app.client)
                        }
                        MacLabel(group.title, trailing: CountWords.number(group.count))
                    }
                }
                .buttonStyle(.row)
                .disabled(!app.supportsProjects)
                .accessibilityLabel(group.title)
                .accessibilityHint(Copy.Project.openProject)
                .help(Copy.Project.openProject)
                .projectMenu(path: projectPath(of: group), name: group.title, client: app.client) {
                    if let path = projectPath(of: group), let project = app.projects.first(where: { $0.path == path }) {
                        ProjectMoveMenu(project: project) { await app.organize(project, $0) }
                    }
                }
            }
            if let path = projectPath(of: group), let project = app.projects.first(where: { $0.path == path && $0.missing }) {
                MissingMacProject(project: project)
            }
        } else {
            MacLabel(group.title)
        }
    }

    // MARK: - Later and Archived

    private var footerDisclosures: some View {
        let laterCount = app.groups.later.count
        let archivedCount = app.archivedCount ?? 0
        let activeIDs = Set(app.sessions.map(\.id))
        let visibleArchived = app.archivedSessions.filter { !activeIDs.contains($0.id) }
        return VStack(alignment: .leading, spacing: 10) {
            FlowRow(spacing: 16, lineSpacing: 4) {
                if laterCount > 0 {
                    Button(Copy.List.laterCount(laterCount)) {
                        freeze.touch()
                        showsLater.toggle()
                    }
                    .buttonStyle(.macQuiet(showsLater ? HG.ink : HG.muted, .macNote, height: 24))
                    .accessibilityAddTraits(showsLater ? .isSelected : [])
                }
                if archivedCount > 0 {
                    Button(Copy.List.archivedCount(archivedCount)) {
                        freeze.touch()
                        showsArchived.toggle()
                        if showsArchived {
                            Task { await app.loadArchivedSessions(reset: true) }
                        }
                    }
                    .buttonStyle(.macQuiet(showsArchived ? HG.ink : HG.muted, .macNote, height: 24))
                    .accessibilityAddTraits(showsArchived ? .isSelected : [])
                }
            }
            .padding(.horizontal, 20)

            if showsLater && laterCount > 0 {
                LazyVStack(alignment: .leading, spacing: 0) {
                    MacLabel(Copy.List.later)
                        .padding(.horizontal, 20)
                        .padding(.bottom, 4)
                    ForEach(app.groups.later) { session in
                        LaterRow(
                            session: session,
                            isOpen: window.sessionID == session.id,
                            onBringBack: {
                                freeze.touch()
                                app.setLater(session.id, "off")
                                freeze.applyUserChange(app.groups, sessionID: session.id)
                            },
                            onUserChange: { freeze.applyUserChange(app.groups, sessionID: $0) },
                            onOpen: {
                                freeze.touch()
                                window.show(session.id)
                            }
                        )
                        .padding(.horizontal, 10)
                    }
                }
            }

            if showsArchived && archivedCount > 0 {
                LazyVStack(alignment: .leading, spacing: 0) {
                    MacLabel(Copy.List.archived)
                        .padding(.horizontal, 20)
                        .padding(.bottom, 4)
                    if let error = app.archivedError {
                        VStack(alignment: .leading, spacing: 4) {
                            ProblemLine(text: error) { app.archivedError = nil }
                            Button(Copy.Screen.labelTryAgain) { // words: draft
                                Task { await app.loadArchivedSessions(reset: app.archivedSessions.isEmpty) }
                            }
                            .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 22))
                        }
                        .padding(.horizontal, 20)
                    }
                    if app.isLoadingArchived && app.archivedSessions.isEmpty {
                        Text(Copy.Screen.labelLoading2) // words: draft
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .padding(.horizontal, 20)
                            .padding(.vertical, 6)
                    }
                    ForEach(visibleArchived) { session in
                        ArchivedRow(
                            session: session,
                            isOpen: window.sessionID == session.id,
                            onUnarchive: {
                                freeze.touch()
                                app.setArchived(session.id, false)
                                freeze.applyUserChange(app.groups, sessionID: session.id)
                            },
                            onUserChange: { freeze.applyUserChange(app.groups, sessionID: $0) },
                            onOpen: {
                                freeze.touch()
                                app.cacheSession(session)
                                window.show(session.id)
                            }
                        )
                        .padding(.horizontal, 10)
                    }
                    if app.archivedHasMore {
                        Button(Copy.Screen.labelShowMore) { // words: draft
                            Task { await app.loadArchivedSessions(reset: false) }
                        }
                        .buttonStyle(.macQuiet())
                        .disabled(app.isLoadingArchived)
                        .padding(.leading, 46)
                    }
                }
            }
        }
    }

    // MARK: - Undo overlay

    private func undoStrip(_ entry: ListUndo.Entry) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(entry.summary)
                .type(.macNote)
                .foregroundStyle(HG.ink)
                .lineLimit(2)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(app.listUndo.isUndoing ? Copy.List.undoing : Copy.List.undo, .undo) {
                let sessionID = entry.sessionID
                Task {
                    await app.undoLastListAction()
                    freeze.applyUserChange(app.groups, sessionID: sessionID)
                }
            }
            .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 24))
            .keyboardShortcut("z", modifiers: .command)
            .disabled(app.listUndo.isUndoing)
            .fixedSize()
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 8)
        .background { RoundedRectangle(cornerRadius: 10).fill(HG.raised) }
        .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(HG.rule, lineWidth: 1) }
        .padding(.horizontal, 10)
        .padding(.bottom, 8)
        .accessibilityElement(children: .contain)
    }

    /// With no rule on and none waiting, Rules is a way to a page like the two beside it.
    private func rulesOnTop(_ summary: String) -> Bool { summary != Copy.Rules.summary(0, 0) }

    private var foot: some View {
        HStack {
            IconButton(.search, Copy.Screen.labelSearchAndOpenASession, keys: AppCommand.search.keys) { window.isSearching = true }
                .atEdge(.leading)
            Spacer(minLength: 8)
            if let summary = app.rulesSummary, !rulesOnTop(summary) {
                Button { window.showRules() } label: {
                    HStack(spacing: 6) {
                        IconView(.clock, size: Sized.iconSmall, color: HG.dim)
                        Text(Copy.Rules.title)
                    }
                }
                Spacer(minLength: 8)
            }
            if app.preferences.hasSlingshot {
                IconButton(.sling, Copy.Slingshot.name, keys: app.preferences.slingshotKey.text) { Desk.shared.onSlingshot() }
            }
            IconButton(.phone, Copy.Screen.labelPairAPhone) { Desk.shared.openPairing() }
            IconButton(.settings, Copy.Screen.labelSettings) { Desk.shared.openSettings() }
                .atEdge(.trailing)
        }
        .buttonStyle(.macQuiet())
        .padding(.horizontal, 20)
        .frame(height: 44)
        .overlay(alignment: .top) { Rule() }
    }

    private func installMenuObservers() {
        guard menuObservers.isEmpty else { return }
        let controller = freeze
        let begin = NotificationCenter.default.addObserver(
            forName: NSMenu.didBeginTrackingNotification,
            object: nil,
            queue: .main
        ) { _ in
            Task { @MainActor in controller.menuDidBegin() }
        }
        let end = NotificationCenter.default.addObserver(
            forName: NSMenu.didEndTrackingNotification,
            object: nil,
            queue: .main
        ) { _ in
            Task { @MainActor in controller.menuDidEnd() }
        }
        menuObservers = [begin, end]
    }

    private func removeMenuObservers() {
        menuObservers.forEach { NotificationCenter.default.removeObserver($0) }
        menuObservers = []
    }
}

private struct SidebarScrollOffsetKey: PreferenceKey {
    static var defaultValue: CGFloat = 0
    static func reduce(value: inout CGFloat, nextValue: () -> CGFloat) {
        value = nextValue()
    }
}

/// Owns `ListFreeze` timing and cooldown wakeups for a Mac session list view.
@MainActor
@Observable
final class MacListFreeze {
    private var freeze = ListFreeze()
    private(set) var groups: [SessionGroups.Group] = []
    private(set) var foldedPlans = FoldedPlanEntries.FrozenPlans()
    private(set) var pendingCount = 0
    private(set) var hasDisplayed = false
    @ObservationIgnored private var latestLive = SessionGroups([])
    @ObservationIgnored private var reduceMotion = false
    @ObservationIgnored private var thawTask: Task<Void, Never>?
    @ObservationIgnored private var scrollEndTask: Task<Void, Never>?
    @ObservationIgnored private var editingRows: Set<String> = []

    func setReduceMotion(_ value: Bool) {
        reduceMotion = value
    }

    func sync(_ live: SessionGroups, reduceMotion: Bool? = nil, animatedOnThaw: Bool = false) {
        if let reduceMotion {
            self.reduceMotion = reduceMotion
        }
        latestLive = live
        let previousPending = pendingCount
        let next = freeze.display(live)
        let nextPending = freeze.pendingCount
        hasDisplayed = true
        if animatedOnThaw && !self.reduceMotion && previousPending > 0 && nextPending == 0 {
            withAnimation(.snappy(duration: 0.2)) {
                groups = next
            }
        } else if groups != next {
            groups = next
        }
        foldedPlans.update(displayed: next, live: live, isFrozen: next != live.groups)
        if pendingCount != nextPending {
            pendingCount = nextPending
        }
        scheduleThawIfNeeded()
    }

    func begin(_ reason: ListFreeze.Reason) {
        thawTask?.cancel()
        thawTask = nil
        freeze.begin(reason)
    }

    func end(_ reason: ListFreeze.Reason, withCooldown: Bool = true) {
        freeze.end(reason, withCooldown: withCooldown)
        sync(latestLive)
    }

    func setEditing(_ rowID: String, isEditing: Bool) {
        if isEditing {
            if editingRows.insert(rowID).inserted {
                begin(.editing)
            }
        } else if editingRows.remove(rowID) != nil, editingRows.isEmpty {
            end(.editing)
        }
    }

    func beganScrolling() {
        scrollEndTask?.cancel()
        thawTask?.cancel()
        thawTask = nil
        freeze.begin(.scrolling)
        scrollEndTask = Task { [weak self] in
            try? await Task.sleep(for: .milliseconds(180))
            guard !Task.isCancelled else { return }
            self?.end(.scrolling)
        }
    }

    func touch() {
        freeze.touch()
        scheduleThawIfNeeded()
    }

    func reorder(_ live: SessionGroups, reduceMotion: Bool? = nil) {
        if let reduceMotion {
            self.reduceMotion = reduceMotion
        }
        latestLive = live
        freeze.reorder(with: live)
        let next = freeze.display(live)
        hasDisplayed = true
        if self.reduceMotion {
            groups = next
        } else {
            withAnimation(.snappy(duration: 0.2)) {
                groups = next
            }
        }
        foldedPlans.update(displayed: next, live: live, isFrozen: false)
        pendingCount = freeze.pendingCount
        scheduleThawIfNeeded()
    }

    func applyUserChange(_ live: SessionGroups, sessionID: String) {
        let affectedGroupIDs = Set(
            groups.flatMap(\.sessions).filter { $0.id == sessionID }.compactMap { $0.work?.group?.id }
            + live.all.filter { $0.id == sessionID }.compactMap { $0.work?.group?.id }
        )
        latestLive = live
        freeze.applyUserChange(live, sessionID: sessionID)
        let next = freeze.display(live)
        hasDisplayed = true
        if groups != next {
            groups = next
        }
        foldedPlans.update(
            displayed: next,
            live: live,
            isFrozen: next != live.groups,
            resetGroupIDs: affectedGroupIDs
        )
        pendingCount = freeze.pendingCount
        scheduleThawIfNeeded()
    }

    func menuDidBegin() {
        if freeze.reasons.contains(.hover) {
            begin(.menu)
        }
    }

    func menuDidEnd() {
        if freeze.reasons.contains(.menu) {
            end(.menu)
        }
    }

    func stop() {
        thawTask?.cancel()
        thawTask = nil
        scrollEndTask?.cancel()
        scrollEndTask = nil
    }

    private func scheduleThawIfNeeded() {
        thawTask?.cancel()
        thawTask = nil
        guard freeze.reasons.isEmpty, let until = freeze.cooldownUntil else { return }
        let wait = max(0, until.timeIntervalSinceNow)
        thawTask = Task { [weak self] in
            try? await Task.sleep(for: .seconds(wait))
            guard !Task.isCancelled, let self else { return }
            self.sync(self.latestLive, animatedOnThaw: true)
        }
    }
}

/// Holds newer `Work` replies from `/do` until the next `AppModel` poll moves past `basedOn`.
@MainActor
@Observable
final class MacWorkOverrides {
    private struct Entry: Equatable {
        let work: Work
        let basedOn: Work?
    }

    private var entries: [String: Entry] = [:]

    func apply(_ work: Work, for sessionID: String, basedOn: Work?) {
        entries[sessionID] = Entry(work: work, basedOn: basedOn)
    }

    func effective(_ session: SessionSummary) -> SessionSummary {
        guard let entry = entries[session.id] else { return session }
        var copy = session
        copy.work = entry.work
        return copy
    }

    func reconcile(with sessions: [SessionSummary]) {
        guard !entries.isEmpty else { return }
        let liveByID = Dictionary(sessions.map { ($0.id, $0.work) }, uniquingKeysWith: { first, _ in first })
        entries = entries.filter { id, entry in
            guard let liveWork = liveByID[id] else { return false }
            return liveWork == entry.basedOn && liveWork != entry.work
        }
    }
}

/// Runs inline `/do` steps and `Stop` consistently for `Sidebar` and `MenuBarPanel`.
enum MacStepRunner {
    @MainActor
    static func run(
        _ action: Work.Action,
        model: String? = nil,
        session: SessionSummary,
        liveWork: Work?,
        app: AppModel,
        onWork: (Work, Work?) -> Void,
        onProblem: (String?) -> Void
    ) async {
        guard let client = app.client else { return }
        if action == .cleanSwitch && !app.workersSupported { return }
        let shown = action == .stop ? nil : session.work
        do {
            let updated: Work?
            if action == .switch || action == .cleanSwitch {
                let agent = shown?.offers(action)?.agentID ?? shown?.next?.agentID
                updated = try await client.carryOutStep(
                    action,
                    sessionID: session.id,
                    shown: shown,
                    agent: agent,
                    model: model,
                    clean: action == .cleanSwitch
                )
            } else {
                updated = try await client.carryOut(action, sessionID: session.id, shown: shown)
            }
            if let updated {
                onWork(updated, liveWork)
            }
            app.refresh()
        } catch APIError.refused(_, let updated) {
            onWork(updated, liveWork)
            onProblem(Copy.Row.changedMeanwhile)
            app.refresh()
        } catch {
            let message = error.localizedDescription
            let fallback = action == .stop
                ? Copy.Screen.labelCouldnTStopSessionTryAgain // words: draft
                : Copy.Screen.labelCouldnTRunThatStepTryAgain // words: draft
            onProblem(message.isEmpty ? fallback : message)
            app.refresh()
        }
    }
}

/// Wraps inline buttons across lines so narrow sidebars never clip controls.
struct FlowRow: Layout {
    var spacing: CGFloat = 8
    var lineSpacing: CGFloat = 6

    func sizeThatFits(proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) -> CGSize {
        let limit = proposal.width ?? .infinity
        var x: CGFloat = 0
        var y: CGFloat = 0
        var rowHeight: CGFloat = 0
        var maxWidth: CGFloat = 0

        for subview in subviews {
            let size = subview.sizeThatFits(ProposedViewSize(width: limit.isFinite ? limit : nil, height: nil))
            if x > 0, x + size.width > limit + 0.5 {
                maxWidth = max(maxWidth, x - spacing)
                x = 0
                y += rowHeight + lineSpacing
                rowHeight = 0
            }
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
        if x > 0 {
            maxWidth = max(maxWidth, x - spacing)
        }
        let finalWidth = proposal.width.flatMap { $0.isFinite ? $0 : nil } ?? maxWidth
        return CGSize(width: finalWidth, height: y + rowHeight)
    }

    func placeSubviews(in bounds: CGRect, proposal: ProposedViewSize, subviews: Subviews, cache: inout ()) {
        var x = bounds.minX
        var y = bounds.minY
        var rowHeight: CGFloat = 0
        var row: [(LayoutSubview, CGSize)] = []

        func flush() {
            guard !row.isEmpty else { return }
            var cursor = bounds.minX
            for (view, size) in row {
                let midY = y + (rowHeight - size.height) / 2
                view.place(at: CGPoint(x: cursor, y: midY), proposal: ProposedViewSize(size))
                cursor += size.width + spacing
            }
            y += rowHeight + lineSpacing
            rowHeight = 0
            row.removeAll(keepingCapacity: true)
        }

        for subview in subviews {
            let size = subview.sizeThatFits(ProposedViewSize(width: bounds.width, height: nil))
            if x > bounds.minX, x + size.width > bounds.maxX + 0.5 {
                flush()
                x = bounds.minX
            }
            row.append((subview, size))
            x += size.width + spacing
            rowHeight = max(rowHeight, size.height)
        }
        flush()
    }
}

/// The black hole with the ring of this Mac's memory, or what stands in for it.
struct HoleOfThisMac: View {
    @Environment(AppModel.self) private var app

    let size: CGFloat
    var touch: BlackHoleTouch = .none

    var body: some View {
        if app.isConnected || app.status != nil {
            if app.isConnected, let loading = app.loading {
                ModelLoadingHole(progress: loading.progress, size: size, touch: touch)
            } else {
                let now = app.modelsWork != nil ? app.modelsWork?.now : app.status?.model
                MemoryHole(share: app.memory, state: state, size: size, lineWidth: size > 200 ? 5 : 3, touch: touch)
                    .modelFlow(app.isConnected ? now : nil)
            }
        } else {
            QuietHole(size: size)
        }
    }

    private var state: BlackHoleState {
        guard app.isConnected else { return .idle }
        if !app.groups[.working].isEmpty { return .running }
        return app.groups.waiting.isEmpty ? .idle : .waiting
    }
}

/// This Mac, its model and its memory in a few short lines.
struct MacLines: View {
    @Environment(AppModel.self) private var app
    /// The names of the other computers, when there are any.
    @State private var others = ""

    var body: some View {
        let words = MacSentence.sidebar(app)
        VStack(alignment: .leading, spacing: 2) {
            Text(Copy.Places.thisMac).type(.macBar).foregroundStyle(HG.ink).lineLimit(1)
            Group {
                Text(words.title).lineLimit(2)
                if !words.short.isEmpty { Text(words.short) }
                if !others.isEmpty { Text(others).lineLimit(1).truncationMode(.tail) }
            }
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .task(id: app.isConnected) {
            guard app.isConnected, let client = app.client else { return }
            let places = (try? await client.fetchPlaces()) ?? []
            others = places.filter { !$0.isLocal }.map(\.name).joined(separator: ", ")
        }
    }
}

// MARK: - One session

struct SessionRow: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    let session: SessionSummary
    var liveWork: Work?
    let isOpen: Bool
    /// The reason is whole as long as someone may have to do something.
    var lines = 1
    var showsActions = false
    /// Not under a heading that says the folder already.
    var showsFolder = true
    var isFirstFilled = false
    var rowProblem: String?
    var onProblem: (String?) -> Void = { _ in }
    var onWork: (Work, Work?) -> Void = { _, _ in }
    var onInteract: () -> Void = {}
    var onEditingChange: (Bool) -> Void = { _ in }
    var onOpenApproval: ((ApprovalRequest) -> Void)?
    var onOpenQuestion: (() -> Void)?
    var onOpenPlace: ((WorkPlace) -> Void)?
    var onOpenRestore: (() -> Void)?
    var onOpenPullRequest: ((Work.Step) -> Void)?
    var onOpenRace: (() -> Void)?
    var onOpenPlan: (() -> Void)?
    var onUserChange: ((String) -> Void)?
    var rowFocus: FocusState<String?>.Binding?
    var moveRow: ((Int) -> Void)?
    let onOpen: () -> Void

    @FocusState private var localFocus: String?
    @FocusState private var hasFocus: Bool

    @State private var isOver = false
    @State private var isStopping = false

    var body: some View {
        let approval = app.approval(for: session.id)
        let question = app.question(for: session.id)
        let line: SessionLine = {
            var line = SessionLine(session, approval: approval, question: question)
            if !showsFolder, line.folder == session.projectName { line.folder = nil }
            return line
        }()
        let actions: ListRowActions = showsActions
            ? ListRowActions.resolve(
                for: session,
                approval: approval,
                question: question,
                sameInProject: approval.map { app.sameCommands(for: $0.id) } ?? [],
                lineReason: line.reason
            )
            : .none
        let trailingStop = showsActions && Self.hasOnlyStop(actions) && !typeSize.isAccessibilitySize
        let approvalDetails: ListRowActions.ApprovalPlan? = {
            if case let .approval(plan) = actions { return plan }
            return nil
        }()
        let workNote: String? = {
            if case let .work(plan) = actions { return plan.note }
            return nil
        }()
        // The quietest gray is hard to read on the ground of the open one.
        let quiet = isOpen ? HG.muted : HG.dim
        let spokenTitle = "\(session.title), \(session.pinned ? "\(Copy.List.pinned), " : "")\(session.mark.spoken)"
        let appName = app.appName(for: session.id, beside: line.plain)
        let extraValues = [appName, approvalDetails?.exactCommand, approvalDetails?.sameCommandNote, workNote]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
        let spokenValue = ((MessageDrafts.shared.keys.contains(session.id) ? [Copy.Screen.labelDraft] : []) + [line.plain] + extraValues).joined(separator: ". ")
        let helpText = Self.helpText(title: session.title, line: line.plain, extras: extraValues)

        VStack(alignment: .leading, spacing: 4) {
            HStack(alignment: .firstTextBaseline, spacing: 11) {
                Button(action: onOpen) {
                    HStack(alignment: .firstTextBaseline, spacing: 11) {
                        StatusMark(kind: session.mark, size: 13)
                            .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                        VStack(alignment: .leading, spacing: 1) {
                            HStack(alignment: .firstTextBaseline, spacing: 8) {
                                Text(session.title)
                                    .type(.macRow)
                                    .foregroundStyle(HG.ink)
                                    .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                if MessageDrafts.shared.keys.contains(session.id) {
                                    Text(Copy.Screen.labelDraft).type(.label).foregroundStyle(HG.dim).lineLimit(1)
                                }
                                // Room for the time, which lies over this line.
                                SessionTime(session: session, color: quiet)
                                    .hidden()
                                    .accessibilityHidden(true)
                            }
                            if let appName {
                                Text(verbatim: appName).type(.macNote).foregroundStyle(HG.ink)
                            }
                            SessionReason(
                                line: line,
                                code: .macMonoSmall,
                                lines: typeSize.isAccessibilitySize || approvalDetails?.canApproveInline == true ? nil : lines,
                                folder: quiet
                            )
                            .type(.macNote)
                            .multilineTextAlignment(.leading)
                            if let command = approvalDetails?.exactCommand {
                                Text(verbatim: command)
                                    .type(.macMonoSmall)
                                    .foregroundStyle(HG.ink)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if let sameNote = approvalDetails?.sameCommandNote {
                                Text(sameNote)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if let workNote {
                                Text(workNote)
                                    .type(.macNote)
                                    .foregroundStyle(HG.muted)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .buttonStyle(.row)
                .focused(rowFocus ?? $localFocus, equals: session.id)
                .onKeyPress(keys: [.upArrow, .downArrow]) { key in
                    guard key.modifiers.intersection([.command, .control, .option, .shift]).isEmpty,
                          let moveRow else { return .ignored }
                    moveRow(key.key == .upArrow ? -1 : 1)
                    return .handled
                }
                .help(helpText)
                .accessibilityElement(children: .ignore)
                .accessibilityLabel(spokenTitle)
                .accessibilityValue(spokenValue)
                .accessibilityAddTraits(isOpen ? [.isButton, .isSelected] : .isButton)
            }
            .overlay(alignment: .topTrailing) {
                if isStopping {
                    Text(Copy.List.stopping).type(.macNote).foregroundStyle(HG.muted)
                } else if trailingStop && (isOver || hasFocus) {
                    IconButton(.stop, Copy.Row.stopSpoken, size: Sized.iconSmall) { stopSession() }
                        .offset(x: 6, y: -5)
                } else {
                    SessionTime(session: session, color: quiet)
                        .allowsHitTesting(false)
                }

            }

            if showsActions && !trailingStop && Self.hasControls(actions, problem: rowProblem, isOpen: isOpen) {
                SessionActionControls(
                    session: session,
                    liveWork: liveWork,
                    approval: approval,
                    question: question,
                    actions: actions,
                    indent: 24,
                    isFirstFilled: isFirstFilled,
                    isHovered: isOver || hasFocus,
                    showsDiffCounts: true,
                    pillHeight: typeSize.isAccessibilitySize ? 44 : 26,
                    problem: rowProblem,
                    onProblem: onProblem,
                    onWork: onWork,
                    onInteract: onInteract,
                    onEditingChange: onEditingChange,
                    onOpen: onOpen,
                    onOpenApproval: { approval in
                        if let onOpenApproval { onOpenApproval(approval) } else { onOpen() }
                    },
                    onOpenQuestion: {
                        if let onOpenQuestion { onOpenQuestion() } else { onOpen() }
                    },
                    onOpenPlace: { place in
                        if let onOpenPlace { onOpenPlace(place) } else { onOpen() }
                    },
                    onOpenRestore: {
                        if let onOpenRestore { onOpenRestore() } else { onOpen() }
                    },
                    onOpenPullRequest: { step in
                        if let onOpenPullRequest { onOpenPullRequest(step) } else { onOpen() }
                    },
                    onOpenRace: {
                        if let onOpenRace { onOpenRace() } else { onOpen() }
                    },
                    onOpenPlan: {
                        if let onOpenPlan { onOpenPlan() } else { onOpen() }
                    }
                )
            } else if showsActions, let rowProblem {
                ProblemLine(text: rowProblem) { onProblem(nil) }
                    .padding(.leading, 24)
            }
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .frame(minHeight: 48)
        .background { RoundedRectangle(cornerRadius: 9).fill(isOpen ? HG.accentSoft : isOver ? HG.raised : .clear) }
        .contentShape(Rectangle())
        .focused($hasFocus)
        .onHover { isOver = $0 }
        .contextMenu { SessionMenu(session: session, onUserChange: onUserChange) }
        .accessibilityElement(children: .contain)
        .accessibilityActions {
            if trailingStop && !isStopping {
                Button(Copy.Row.stopSpoken) { stopSession() }
            }
        }
    }

    static func hasOnlyStop(_ actions: ListRowActions) -> Bool {
        guard case let .work(plan) = actions, plan.showsStop else { return false }
        let hasPrimary = plan.next.map { $0.action != .stop } ?? false
        let hasOther = plan.also.contains { $0.action != .stop }
        return !hasPrimary && !hasOther
    }

    static func hasControls(_ actions: ListRowActions, problem: String?, isOpen: Bool = false) -> Bool {
        if problem != nil { return true }
        // The open conversation already offers this action above the draft.
        if isOpen, case let .work(plan) = actions, plan.next?.action == .fixChecks,
           plan.also.isEmpty, !plan.showsStop { return false }
        switch actions {
        case .approval, .question, .work:
            return true
        case .secret, .none:
            return false
        }
    }

    static func helpText(title: String, line: String, extras: [String]) -> String {
        ([title, line] + extras)
            .reduce(into: [String]()) { result, part in
                if !part.isEmpty, !result.contains(part) { result.append(part) }
            }
            .joined(separator: "\n")
    }

    private func stopSession() {
        guard !isStopping, app.client != nil else { return }
        isStopping = true
        onProblem(nil)
        onInteract()
        let baseWork = liveWork
        Task {
            defer { isStopping = false }
            await MacStepRunner.run(
                .stop,
                session: session,
                liveWork: baseWork,
                app: app,
                onWork: onWork,
                onProblem: onProblem
            )
        }
    }
}

/// Shared inline controls for `Sidebar` and `MenuBarPanel`, enforcing `RowActionGuard`.
struct SessionActionControls: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dynamicTypeSize) private var typeSize

    let session: SessionSummary
    var liveWork: Work?
    let approval: ApprovalRequest?
    let question: UserQuestion?
    let actions: ListRowActions
    let indent: CGFloat
    let isFirstFilled: Bool
    let isHovered: Bool
    var showsDiffCounts = false
    var pillHeight: CGFloat = 26
    var problem: String?
    let onProblem: (String?) -> Void
    var onWork: (Work, Work?) -> Void = { _, _ in }
    let onInteract: () -> Void
    let onEditingChange: (Bool) -> Void
    let onOpen: () -> Void
    let onOpenApproval: (ApprovalRequest) -> Void
    let onOpenQuestion: () -> Void
    let onOpenPlace: (WorkPlace) -> Void
    let onOpenRestore: () -> Void
    let onOpenPullRequest: (Work.Step) -> Void
    var onOpenRace: (() -> Void)? = nil
    var onOpenPlan: (() -> Void)? = nil

    @State private var guardState = RowActionGuard()
    @State private var busyLabel: String?
    @State private var showsOther = false
    @State private var customAnswer = ""
    @FocusState private var isEditingCustom: Bool

    private var guardKeys: [RowActionGuard.Key] {
        switch actions {
        case let .approval(plan):
            var keys = [ListRowActions.guardKey(for: session, action: .refuse, approval: plan.approval)]
            if plan.canApproveInline {
                keys.append(ListRowActions.guardKey(
                    for: session,
                    action: .allow,
                    approval: plan.approval,
                    alsoAsks: plan.alsoAsks
                ))
                if plan.alwaysTitle != nil {
                    keys.append(ListRowActions.guardKey(for: session, action: .alwaysAllow, approval: plan.approval))
                }
            }
            return keys
        case let .question(plan):
            return [ListRowActions.guardKey(for: session, action: .answer, question: plan.question)]
        case let .work(plan):
            return FoldedPlanEntries.visibleSteps(([plan.next].compactMap { $0 } + plan.also), workersSupported: app.workersSupported)
                .compactMap(\.action)
                .filter { $0 != .stop }
                .map { ListRowActions.guardKey(for: session, action: $0) }
        case .secret, .none:
            return []
        }
    }

    var body: some View {
        let isBusy = busyLabel != nil
        VStack(alignment: .leading, spacing: 6) {
            switch actions {
            case let .approval(plan):
                approvalControls(plan, isBusy: isBusy)
            case let .question(plan):
                questionControls(plan, isBusy: isBusy)
            case let .work(plan):
                workControls(plan, isBusy: isBusy)
            case .secret, .none:
                EmptyView()
            }
            if let problem {
                ProblemLine(text: problem) { onProblem(nil) }
            }
        }
        .padding(.leading, indent)
        .task(id: guardKeys) {
            let now = ContinuousClock.now
            let activeSlots = Set(guardKeys.map { "\($0.sessionID)|\($0.action)" })
            if activeSlots.isEmpty {
                guardState.clear(sessionID: session.id)
            } else {
                for key in guardKeys {
                    guardState.update(key, now: now)
                }
                for action in Work.Action.allCases where !activeSlots.contains("\(session.id)|\(action.rawValue)") {
                    guardState.clear(sessionID: session.id, action: action)
                }
            }
        }
        .onChange(of: isEditingCustom) { _, focused in
            onEditingChange(focused)
        }
        .onChange(of: question?.id) { _, nextID in
            showsOther = false
            customAnswer = ""
            if nextID == nil || isEditingCustom {
                isEditingCustom = false
                onEditingChange(false)
            }
        }
        .onDisappear {
            if isEditingCustom {
                onEditingChange(false)
            }
        }
    }

    @ViewBuilder
    private func approvalControls(_ plan: ListRowActions.ApprovalPlan, isBusy: Bool) -> some View {
        let allowKey = ListRowActions.guardKey(
            for: session,
            action: .allow,
            approval: plan.approval,
            alsoAsks: plan.alsoAsks
        )
        let refuseKey = ListRowActions.guardKey(for: session, action: .refuse, approval: plan.approval)
        let alwaysKey = ListRowActions.guardKey(for: session, action: .alwaysAllow, approval: plan.approval)
        let diff = showsDiffCounts ? ApprovalText(plan.approval).diff : nil

        HStack(alignment: .center, spacing: 8) {
            FlowRow(spacing: 8, lineSpacing: 6) {
                if plan.canApproveInline {
                    Button(busyLabel == Copy.List.allowing ? Copy.List.allowing : plan.allowTitle) {
                        guard guardState.allows(.allow, for: allowKey, at: .now) else { return }
                        decide(plan.approval, .approve, alsoAsks: plan.alsoAsks, label: Copy.List.allowing)
                    }
                    .buttonStyle(.macPill(isFilled: isFirstFilled, height: pillHeight))
                    .disabled(isBusy)

                    Button(plan.refuseTitle) {
                        guard guardState.allows(.refuse, for: refuseKey, at: .now) else { return }
                        decide(plan.approval, .reject, alsoAsks: [], label: Copy.List.sending)
                    }
                    .buttonStyle(.macQuiet(HG.muted, .macNote, height: pillHeight))
                    .disabled(isBusy)

                    if let alwaysTitle = plan.alwaysTitle {
                        Button(alwaysTitle) {
                            guard guardState.allows(.alwaysAllow, for: alwaysKey, at: .now) else { return }
                            decide(plan.approval, .approveAlways, alsoAsks: [], label: Copy.List.allowing)
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: pillHeight))
                        .help(Copy.Row.alwaysNote)
                        .disabled(isBusy)
                    }
                } else {
                    Button(plan.allowTitle) {
                        onInteract()
                        onOpenApproval(plan.approval)
                    }
                    .buttonStyle(.macPill(isFilled: isFirstFilled, height: pillHeight))
                    .disabled(isBusy)

                    Button(plan.refuseTitle) {
                        guard guardState.allows(.refuse, for: refuseKey, at: .now) else { return }
                        decide(plan.approval, .reject, alsoAsks: [], label: Copy.List.sending)
                    }
                    .buttonStyle(.macQuiet(HG.muted, .macNote, height: pillHeight))
                    .disabled(isBusy)
                }
            }
            if let diff {
                Spacer(minLength: 4)
                ChangeCounts(added: diff.added, removed: diff.removed, style: .macMono)
                    .fixedSize()
            }
        }
    }

    @ViewBuilder
    private func questionControls(_ plan: ListRowActions.QuestionPlan, isBusy: Bool) -> some View {
        let answerKey = ListRowActions.guardKey(for: session, action: .answer, question: plan.question)
        VStack(alignment: .leading, spacing: 6) {
            switch plan.layout {
            case let .pills(options, offersOther):
                FlowRow(spacing: 8, lineSpacing: 6) {
                    ForEach(options, id: \.self) { option in
                        Button(option) {
                            guard guardState.allows(.answer, for: answerKey, at: .now) else { return }
                            sendAnswer(option, questionID: plan.question.id)
                        }
                        .buttonStyle(.macPill(isFilled: false, height: pillHeight))
                        .disabled(isBusy)
                    }
                    if offersOther {
                        Button(Copy.List.otherOption) {
                            onInteract()
                            showsOther = true
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: pillHeight))
                        .disabled(isBusy)
                    }
                    if isBusy, let busyLabel {
                        Text(busyLabel).type(.macNote).foregroundStyle(HG.dim)
                    }
                }
                if offersOther && showsOther {
                    inlineQuestionField(plan.question.id, answerKey: answerKey, isBusy: isBusy)
                }

            case let .stacked(options, offersOther):
                VStack(alignment: .leading, spacing: 6) {
                    ForEach(options, id: \.self) { option in
                        Button {
                            guard guardState.allows(.answer, for: answerKey, at: .now) else { return }
                            sendAnswer(option, questionID: plan.question.id)
                        } label: {
                            Text(option)
                                .type(.macRow)
                                .foregroundStyle(HG.ink)
                                .multilineTextAlignment(.leading)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, minHeight: max(pillHeight, 28), alignment: .leading)
                                .padding(.horizontal, 12)
                                .padding(.vertical, 5)
                                .background { RoundedRectangle(cornerRadius: 14).strokeBorder(HG.dim, lineWidth: 1) }
                        }
                        .buttonStyle(.row)
                        .disabled(isBusy)
                        .opacity(isBusy ? 0.5 : 1)
                    }
                    if offersOther {
                        Button(Copy.List.otherOption) {
                            onInteract()
                            showsOther = true
                        }
                        .buttonStyle(.macQuiet(HG.muted, .macNote, height: pillHeight))
                        .disabled(isBusy)
                        if showsOther {
                            inlineQuestionField(plan.question.id, answerKey: answerKey, isBusy: isBusy)
                        }
                    }
                    if isBusy, let busyLabel {
                        Text(busyLabel).type(.macNote).foregroundStyle(HG.dim)
                    }
                }

            case .inlineField:
                inlineQuestionField(plan.question.id, answerKey: answerKey, isBusy: isBusy)

            case let .openForm(title):
                Button(title) {
                    onInteract()
                    onOpenQuestion()
                }
                .buttonStyle(.macPill(isFilled: isFirstFilled, height: pillHeight))
                .disabled(isBusy)
            }
        }
    }

    private func inlineQuestionField(_ questionID: String, answerKey: RowActionGuard.Key, isBusy: Bool) -> some View {
        let canSend = !isBusy && !customAnswer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return HStack(spacing: 8) {
            TextField("", text: $customAnswer, prompt: Text(Copy.List.typeAnswer).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.macNote)
                .foregroundStyle(HG.ink)
                .focused($isEditingCustom)
                .padding(.horizontal, 10)
                .frame(minHeight: max(pillHeight, 28))
                .background { RoundedRectangle(cornerRadius: 8).fill(HG.code) }
                .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(isEditingCustom ? HG.accent : HG.dim, lineWidth: 1) }
                .disabled(isBusy)
                .onAppear {
                    if showsOther {
                        isEditingCustom = true
                    }
                }
                .onSubmit {
                    guard canSend, guardState.allows(.answer, for: answerKey, at: .now) else { return }
                    sendAnswer(customAnswer, questionID: questionID)
                }
            RoundButton(.send, isBusy ? Copy.List.sending : Copy.List.sendAnswer, size: Sized.roundSmall, isFilled: false) {
                guard canSend, guardState.allows(.answer, for: answerKey, at: .now) else { return }
                sendAnswer(customAnswer, questionID: questionID)
            }
            .disabled(!canSend)
        }
    }

    @ViewBuilder
    private func workControls(_ plan: ListRowActions.WorkPlan, isBusy: Bool) -> some View {
        let visibleNext = plan.next.flatMap { FoldedPlanEntries.visibleSteps([$0], workersSupported: app.workersSupported).first }
        let visibleAlso = FoldedPlanEntries.visibleSteps(plan.also, workersSupported: app.workersSupported)
        let nextIsStop = visibleNext?.action == .stop
        let alsoHasStop = visibleAlso.contains { $0.action == .stop }
        let showsExtraStop = plan.showsStop && !nextIsStop && !alsoHasStop && (isHovered || busyLabel == Copy.List.stopping || typeSize.isAccessibilitySize)
        if visibleNext != nil || !visibleAlso.isEmpty || showsExtraStop {
            if typeSize.isAccessibilitySize || visibleNext == nil {
                FlowRow(spacing: 8, lineSpacing: 6) {
                    workButtons(visibleNext, visibleAlso, stop: showsExtraStop, isBusy: isBusy)
                }
            } else {
                // The others stay in the right click and in the session.
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 8) { workButtons(visibleNext, visibleAlso, stop: showsExtraStop, isBusy: isBusy) }.fixedSize()
                    HStack(spacing: 8) { workButtons(visibleNext, [], stop: showsExtraStop, isBusy: isBusy) }.fixedSize()
                    HStack(spacing: 8) { workButtons(visibleNext, [], stop: false, isBusy: isBusy) }
                }
            }
        }
    }

    @ViewBuilder
    private func workButtons(_ next: Work.Step?, _ also: [Work.Step], stop: Bool, isBusy: Bool) -> some View {
        if let next {
            stepButton(next, isPrimary: true, isBusy: isBusy)
        }
        ForEach(also) { step in
            stepButton(step, isPrimary: false, isBusy: isBusy)
        }
        if stop {
            stopButton(isBusy: isBusy)
        }
    }

    @ViewBuilder
    private func stepButton(_ step: Work.Step, isPrimary: Bool, isBusy: Bool) -> some View {
        if step.action == .stop {
            stopButton(isBusy: isBusy)
        } else if isPrimary && !step.isQuiet {
            HandoverButton(step: step, agents: app.agents) { runStep($0) }
            .buttonStyle(.macPill(isFilled: isFirstFilled, height: pillHeight))
            .disabled(isBusy)
        } else {
            HandoverButton(step: step, agents: app.agents) { runStep($0) }
            .buttonStyle(.macQuiet(HG.muted, .macNote, height: pillHeight))
            .disabled(isBusy)
        }
    }

    private func stopButton(isBusy: Bool) -> some View {
        IconButton(.stop, busyLabel == Copy.List.stopping ? Copy.List.stopping : Copy.Row.stopSpoken, size: Sized.iconSmall) { runStop() }
            .disabled(isBusy)
    }

    private func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision, alsoAsks: [String], label: String) {
        guard busyLabel == nil else { return }
        let previousRowProblem = problem
        let previousAppProblem = app.problem
        busyLabel = label
        onProblem(nil)
        onInteract()
        Task {
            defer { busyLabel = nil }
            guard app.client != nil else {
                onProblem(Copy.Screen.labelCouldnTSendDecisionTryAgain) // words: draft
                return
            }
            let ok = await app.decide(approval, decision, alsoAsks: alsoAsks)
            if !ok {
                // Only surface `app.problem` when `decide` wrote a new error; never leak another session's warning.
                if let current = app.problem, current != previousAppProblem || current == previousRowProblem {
                    onProblem(current)
                } else {
                    onProblem(Copy.Screen.labelCouldnTSendDecisionTryAgain) // words: draft
                }
            }
        }
    }

    private func sendAnswer(_ text: String, questionID: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, busyLabel == nil, let client = app.client else { return }
        busyLabel = Copy.List.sending
        onProblem(nil)
        onInteract()
        Task {
            defer { busyLabel = nil }
            do {
                _ = try await client.submitQuestionAnswer(questionID: questionID, answer: trimmed)
                customAnswer = ""
                showsOther = false
                isEditingCustom = false
                onEditingChange(false)
                app.refresh()
            } catch let error as APIError where error.statusCode == 409 {
                onProblem(Copy.Row.changedMeanwhile)
                app.refresh()
            } catch {
                onProblem(Copy.Screen.labelCouldnTSendAnswerTryAgain) // words: draft
            }
        }
    }

    private func runStep(_ step: Work.Step) {
        if let place = WorkSteps.place(of: step, in: session.work) {
            onInteract()
            switch place {
            case .answer: onOpenQuestion()
            case let .work(target): onOpenPlace(target)
            case .goBack: onOpenRestore()
            case .pullRequest: onOpenPullRequest(step)
            case let .web(url): Outside.open(url)
            }
            return
        }
        guard let action = step.action else { return }
        if action == .keepRace || action == .removeLoser {
            onInteract()
            if let onOpenRace { onOpenRace() } else { onOpen() }
            return
        }
        if action == .splitPlan || action == .startGroup || action == .landGroup {
            onInteract()
            if let onOpenPlan { onOpenPlan() } else { onOpen() }
            return
        }
        if action == .cleanSwitch && !app.workersSupported { return }
        if action != .stop {
            let key = ListRowActions.guardKey(for: session, action: action)
            guard guardState.allows(action, for: key, at: .now) else { return }
        }
        guard busyLabel == nil, app.client != nil else { return }
        busyLabel = action == .stop ? Copy.List.stopping : step.title
        onProblem(nil)
        onInteract()
        let baseWork = liveWork
        Task {
            defer { busyLabel = nil }
            await MacStepRunner.run(
                action,
                model: step.modelID,
                session: session,
                liveWork: baseWork,
                app: app,
                onWork: onWork,
                onProblem: onProblem
            )
        }
    }

    private func runStop() {
        guard busyLabel == nil, app.client != nil else { return }
        busyLabel = Copy.List.stopping
        onProblem(nil)
        onInteract()
        let baseWork = liveWork
        Task {
            defer { busyLabel = nil }
            await MacStepRunner.run(
                .stop,
                session: session,
                liveWork: baseWork,
                app: app,
                onWork: onWork,
                onProblem: onProblem
            )
        }
    }
}

private struct LaterRow: View {
    let session: SessionSummary
    let isOpen: Bool
    let onBringBack: () -> Void
    let onUserChange: (String) -> Void
    let onOpen: () -> Void

    @State private var isOver = false

    private var wakeText: String? {
        guard let raw = session.laterUntil, !raw.isEmpty else { return nil }
        if raw == "needs_you" { return Copy.List.untilNeedsYou }
        let formatted = TimestampFormatter.short(raw)
        return formatted.isEmpty ? Copy.List.untilNeedsYou : Copy.List.untilTime(formatted)
    }

    var body: some View {
        let quiet = isOpen ? HG.muted : HG.dim
        VStack(alignment: .leading, spacing: 2) {
            Button(action: onOpen) {
                HStack(alignment: .firstTextBaseline, spacing: 11) {
                    StatusMark(kind: session.mark, size: 13)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                    VStack(alignment: .leading, spacing: 1) {
                        Text(session.title).type(.macRow).foregroundStyle(HG.ink).lineLimit(1)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        if let wakeText {
                            Text(wakeText).type(.macNote).foregroundStyle(quiet)
                        }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .buttonStyle(.row)

            Button(Copy.List.bringBack, action: onBringBack)
                .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 22))
                .padding(.leading, 24)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background { RoundedRectangle(cornerRadius: 9).fill(isOpen ? HG.accentSoft : isOver ? HG.raised : .clear) }
        .onHover { isOver = $0 }
        .contextMenu { SessionMenu(session: session, onUserChange: onUserChange) }
        .accessibilityElement(children: .contain)
    }
}

private struct ArchivedRow: View {
    let session: SessionSummary
    let isOpen: Bool
    let onUnarchive: () -> Void
    let onUserChange: (String) -> Void
    let onOpen: () -> Void

    @State private var isOver = false

    var body: some View {
        let quiet = isOpen ? HG.muted : HG.dim
        let line = SessionLine(session)
        VStack(alignment: .leading, spacing: 2) {
            Button(action: onOpen) {
                HStack(alignment: .firstTextBaseline, spacing: 11) {
                    StatusMark(kind: session.mark, size: 13)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                    VStack(alignment: .leading, spacing: 1) {
                        HStack(alignment: .firstTextBaseline, spacing: 8) {
                            Text(session.title).type(.macRow).foregroundStyle(HG.ink).lineLimit(1)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            SessionTime(session: session, color: quiet)
                        }
                        SessionReason(line: line, code: .macMonoSmall, lines: 1, folder: quiet)
                            .type(.macNote)
                            .multilineTextAlignment(.leading)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
            }
            .buttonStyle(.row)

            Button(Copy.List.unarchive, action: onUnarchive)
                .buttonStyle(.macQuiet(HG.accentText, .macNote, height: 22))
                .padding(.leading, 24)
        }
        .padding(.horizontal, 10)
        .padding(.vertical, 6)
        .background { RoundedRectangle(cornerRadius: 9).fill(isOpen ? HG.accentSoft : isOver ? HG.raised : .clear) }
        .onHover { isOver = $0 }
        .contextMenu { SessionMenu(session: session, onUserChange: onUserChange) }
        .accessibilityElement(children: .contain)
    }
}

/// A running clock while something is under way, the time of the last change otherwise.
struct SessionTime: View {
    let session: SessionSummary
    var color = HG.dim

    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        Group {
            if let start = session.runsSince {
                TimelineView(TickingSchedule(start: start, isPaused: scenePhase == .background)) { context in
                    Text(DurationFormatter.clock(since: start, now: context.date))
                }
            } else {
                Text(TimestampFormatter.short(session.updatedAt))
            }
        }
        .type(.macMono)
        .foregroundStyle(color)
        .fixedSize()
    }
}

/// A quiet project entry reused by the sidebar and search panel.
private struct MissingMacProject: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window
    let project: ProjectRow

    var body: some View {
        MissingProjectMenu(project: project, find: {
            FolderPanel.choose(from: project.path) { window.showProject($0) }
        }, check: { await app.loadProjects() }, move: { await app.organize(project, $0) })
        .menuStyle(.borderlessButton)
        .fixedSize()
    }
}

struct SidebarProjectRow: View {
    @Environment(AppModel.self) private var app
    let project: ProjectRow
    let isOpen: Bool
    var showsPath = false
    let onOpen: () -> Void

    @State private var isOver = false

    var body: some View {
        if project.missing {
            VStack(alignment: .leading, spacing: 2) {
                Text(verbatim: project.name).type(.macRow).lineLimit(1).truncationMode(.middle)
                MissingMacProject(project: project)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 10)
        } else {
            available
        }
    }

    private var available: some View {
        Button(action: onOpen) {
            HStack(alignment: .center, spacing: 8) {
                if isOpen && !showsPath {
                    Chevron(direction: .forward, width: 4.5, lineWidth: 1.4)
                        .foregroundStyle(HG.muted)
                        .frame(width: 6)
                }
                ProjectIcon(path: project.path, name: project.name, client: app.client)
                VStack(alignment: .leading, spacing: 1) {
                    Text(verbatim: project.name)
                        .type(isOpen && !showsPath ? .macRowStrong : .macRow)
                        .foregroundStyle(isOpen || isOver || showsPath ? HG.ink : HG.muted)
                        .lineLimit(1)
                        .truncationMode(.middle)
                    if showsPath {
                        Text(verbatim: PathWords.short(project.path))
                            .type(.macNote)
                            .foregroundStyle(HG.muted)
                            .lineLimit(1)
                            .truncationMode(.middle)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.horizontal, 10)
            .padding(.vertical, showsPath ? 6 : 4)
            .frame(minHeight: showsPath ? 48 : 30)
            .background { RoundedRectangle(cornerRadius: 9).fill(isOpen ? HG.accentSoft : isOver ? HG.raised : .clear) }
        }
        .buttonStyle(.row)
        .onHover { isOver = $0 }
        .help(PathWords.short(project.path))
        .accessibilityElement(children: .ignore)
        .accessibilityLabel(project.name)
        .accessibilityValue(PathWords.short(project.path))
        .accessibilityAddTraits(isOpen ? [.isButton, .isSelected] : .isButton)
    }
}

/// What can be done with a session, for the right mouse button.
struct SessionMenu: View {
    @AppStorage(ConversationDisplay.quietKey) private var quietSteps = false
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let session: SessionSummary
    var onUserChange: ((String) -> Void)?

    var body: some View {
        Button(Copy.Screen.labelOpenInSeparateWindow, sign: .outside) { Desk.shared.openAlone(session.id) }
        if window.sessionID == session.id {
            Button(Copy.Agreed.label, sign: .plan) { window.toggleAgreed() }
        }
        if app.supportsProjects, !session.hasNoProject {
            Button(Copy.Project.openProject, sign: .home) {
                let path = session.effectiveProjectPath
                if window.isSingle { Desk.shared.showProject(path) } else { window.showProject(path) }
            }
        }

        if app.supportsOrganization {
            Divider()
            if !session.isArchived {
                Button(session.pinned ? Copy.List.unpin : Copy.List.pin, sign: .pin) {
                    app.setPinned(session.id, !session.pinned)
                    onUserChange?(session.id)
                }
                Menu {
                    if session.isLater {
                        Button(Copy.List.bringBack) {
                            app.setLater(session.id, "off")
                            onUserChange?(session.id)
                        }
                        Divider()
                    }
                    ForEach(LaterPreset.options(), id: \.self) { preset in
                        Button(preset.title) {
                            app.setLater(session.id, preset.value())
                            onUserChange?(session.id)
                        }
                    }
                } label: {
                    MenuLine(title: Copy.List.later, icon: .clock)
                }
            }
            Button(session.isArchived ? Copy.List.unarchive : Copy.List.archive, sign: .archive) {
                app.setArchived(session.id, !session.isArchived)
                onUserChange?(session.id)
            }
            .disabled(!session.isArchived && !ListRowActions.canArchive(session))
        }
        Divider()
        Button(Copy.Screen.labelShowFolderInFinder, sign: .folder) { Outside.showInFinder(session.workspacePath) }
        Button(Copy.Screen.labelOpenTerminalInFolder, sign: .terminal) { Outside.openTerminal(in: session.workspacePath) }
        Divider()
        Toggle(isOn: $quietSteps) { MenuLine(title: Copy.Screen.quietSteps, icon: .eye) }
        Button(Copy.Screen.retitle, sign: .refresh) {
            guard let client = app.client else { return }
            Task {
                do {
                    let next = try await client.askSide(sessionID: session.id, question: "Title", retitle: true)
                    guard app.client === client, app.session(session.id)?.title == session.title else { return }
                    app.choose(session.id, SessionChanges(title: next))
                } catch { app.problem = error.localizedDescription }
            }
        }
        Button(Copy.Screen.labelRename, sign: .edit) { window.ask = .rename(session.id) }
        Button(Copy.Screen.labelDelete3, sign: .trash, role: .destructive) { Task { await app.delete(session.id) } }
    }
}
