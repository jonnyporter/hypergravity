import Observation
import PhotosUI
import SwiftUI
import UIKit
import UniformTypeIdentifiers

/// The first screen of a paired phone: the Mac, what waits for you, what runs, what is done.
struct HomeScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase

    @Environment(\.dynamicTypeSize) private var titleSize
    @State private var showsSearch = false
    @State private var pendingSearchTarget: (session: SessionSummary, messageID: String?)?

    private var isOnTop: Bool { navigator.path.isEmpty && !showsSearch }
    private var hasLoadedHome: Bool { appState.serverStatus != nil && appState.hasLoadedSessions }
    private var hasNoSessionsAtAll: Bool {
        appState.sessions.isEmpty && (appState.archivedCount ?? 0) == 0 && appState.listUndo.current == nil
    }

    var body: some View {
        VStack(spacing: 0) {
            head
            WaitingList(serverID: appState.connectionConfig?.serverID) {
                navigator.openSession(id: $0, in: appState, tipJar: tipJar)
            }
            if let issue = appState.connectionIssue, !appState.isConnected {
                OfflineHome(issue: issue)
            } else if !hasLoadedHome {
                LoadingHome(isCovered: !isOnTop)
            } else if hasNoSessionsAtAll {
                EmptyHome(isActive: scenePhase == .active && isOnTop, isOnTop: isOnTop)
            } else {
                BusyHome(isCovered: !isOnTop)
            }
        }
        .screen()
        .task(id: scenePhase == .active && isOnTop) {
            guard scenePhase == .active, isOnTop else { return }
            if !hasLoadedHome {
                if !appState.isRefreshing { await appState.refreshAll() }
            } else {
                await appState.refreshLiveSilently()
            }
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                if !hasLoadedHome && !appState.isRefreshing {
                    await appState.refreshAll()
                } else {
                    await appState.refreshLiveSilently()
                }
            }
        }
        .fullScreenCover(isPresented: $showsSearch, onDismiss: {
            guard let target = pendingSearchTarget else { return }
            pendingSearchTarget = nil
            navigator.openSession(target.session, messageID: target.messageID, in: appState, tipJar: tipJar)
        }) {
            SessionSearchScreen { session, messageID in
                pendingSearchTarget = (session, messageID)
            }
            .environmentObject(appState)
            .environmentObject(tipJar)
            .environmentObject(navigator)
        }
    }

    private var head: some View {
        VStack(spacing: 0) {
            let layout = titleSize.isAccessibilitySize
                ? AnyLayout(VStackLayout(alignment: .leading, spacing: 4))
                : AnyLayout(HStackLayout(spacing: 12))
            layout {
                Text(Copy.Screen.labelHypergravity)
                    .type(.brand)
                    .foregroundStyle(HG.ink)
                    .lineLimit(1)
                    .minimumScaleFactor(0.7)
                    .accessibilityAddTraits(.isHeader)
                if !titleSize.isAccessibilitySize { Spacer(minLength: 0) }
                if hasLoadedHome, appState.isConnected || appState.connectionIssue == nil {
                    if hasNoSessionsAtAll {
                        Button(MacWords.kind(appState.connectionConfig?.macName ?? "")) { navigator.open(.mac) }
                            .buttonStyle(.quiet())
                    } else {
                        HStack(spacing: 12) {
                            Button(Copy.Screen.labelSearch) { showsSearch = true } // words: draft
                                .buttonStyle(.quiet(HG.muted, .small, alignment: .trailing))
                                .accessibilityLabel(Copy.Screen.labelSearchSessions) // words: draft
                            PlusButton(label: Copy.Screen.labelNewSession) { navigator.open(.newSession(NewSessionDraft())) }
                        }
                    }
                }
            }
            .frame(minHeight: 44)
            if appState.isConnected {
                MorningLink(active: scenePhase == .active && isOnTop, unreadOnly: true)
                    .id(appState.pairingGeneration)
            }
            if appState.isConnected, !appState.externalRequests.isEmpty, let client = appState.apiClient {
                ExternalRequests(requests: appState.externalRequests, client: client) {
                    Task { await appState.refreshLiveSilently() }
                }
                .padding(.vertical, 8)
            }
            if let banner = appState.deepLinkBanner {
                NoticeLine(text: banner) { appState.deepLinkBanner = nil }
            }
            if let error = appState.lastError {
                NoticeLine(text: error, isProblem: true) { appState.lastError = nil }
            } else if let news = appState.news {
                NoticeLine(text: news) { appState.news = nil }
            }
            if appState.isConnected, appState.phoneLocalViewState.copyBanner != .hidden {
                PhoneLocalCopyBanner(
                    banner: appState.phoneLocalViewState.copyBanner,
                    onCopy: { Task { await appState.copyPhoneLocalToMac() } },
                    onOpen: { navigator.open(.phoneLocal) },
                    onDismissError: { appState.dismissPhoneLocalCopyError() }
                )
                .padding(.top, 4)
            }
        }
        .padding(.horizontal, Space.side)
        .frame(maxWidth: ScreenWidth.column)
        .padding(.top, 3)
    }
}

/// Something that happened, in one line, until it is closed.
struct NoticeLine: View {
    let text: String
    var isProblem = false
    let onClose: () -> Void

    var body: some View {
        if !text.isEmpty {
            HStack(alignment: .center, spacing: 12) {
                Text(text)
                    .type(.small)
                    .foregroundStyle(isProblem ? HG.bad : HG.muted)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .fixedSize(horizontal: false, vertical: true)
                Button(action: onClose) {
                    CrossMark()
                        .stroke(HG.muted, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                        .frame(width: 11, height: 11)
                        .frame(width: 44, height: 32, alignment: .trailing)
                        .contentShape(Rectangle().inset(by: -6))
                }
                .buttonStyle(.plain)
                .accessibilityLabel(Copy.Screen.labelDismiss)
            }
            .accessibilityElement(children: .contain)
        }
    }
}

struct CrossMark: Shape {
    func path(in rect: CGRect) -> Path {
        var path = Path()
        path.move(to: rect.origin)
        path.addLine(to: CGPoint(x: rect.maxX, y: rect.maxY))
        path.move(to: CGPoint(x: rect.maxX, y: rect.minY))
        path.addLine(to: CGPoint(x: rect.minX, y: rect.maxY))
        return path
    }
}

// MARK: - With sessions

private struct BusyHome: View {
    let isCovered: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.accessibilityReduceMotion) private var reduceMotion
    @Environment(\.openURL) private var openURL
    @StateObject private var events = WorkersEventsController()
    @State private var freeze = IOSListFreeze()
    @State private var problems: [String: String] = [:]
    @State private var laterTarget: SessionSummary?
    @State private var expandedGroups: Set<String> = []
    @State private var collapsedProjects: Set<String> = []
    @State private var expandedPlanIDs: Set<String> = []
    @State private var showsLater = false
    @State private var showsArchived = false
    @State private var undoingSessionID: String?

    private var hasLinkedWork: Bool {
        appState.sessions.contains { $0.work?.group != nil || $0.work?.race != nil }
    }

    private var liveGroups: SessionGroups {
        appState.sessionGroups
    }

    private var presentedWorkersSheet: Binding<WorkersSheetTarget?> {
        Binding(
            get: { navigator.path.isEmpty ? navigator.workersSheet : nil },
            set: { next in
                if next == nil { navigator.closeWorkersSheet() }
            }
        )
    }

    var body: some View {
        let live = liveGroups
        let groups = freeze.hasDisplayed ? freeze.groups : live.groups
        let showsOrderToggle = !groups.isEmpty || !live.later.isEmpty || (appState.archivedCount ?? 0) > 0
        let showsFooterDisclosures = appState.supportsOrganization && (!live.later.isEmpty || (appState.archivedCount ?? 0) > 0)
        let firstActionableID = Self.firstActionableID(
            in: groups,
            from: live,
            expandedGroups: expandedGroups,
            collapsedProjects: collapsedProjects,
            expandedPlanIDs: expandedPlanIDs,
            appState: appState
        )

        let content = VStack(spacing: 0) {
            if freeze.pendingCount > 0 {
                pendingBar(live)
            }
            sessionList(
                live: live,
                groups: groups,
                showsOrderToggle: showsOrderToggle,
                showsFooterDisclosures: showsFooterDisclosures,
                firstActionableID: firstActionableID
            )
        }
        let observed = attachObservers(to: content, live: live)
        return attachDialogs(to: observed)
    }

    private func sessionList(
        live: SessionGroups,
        groups: [SessionGroups.Group],
        showsOrderToggle: Bool,
        showsFooterDisclosures: Bool,
        firstActionableID: String?
    ) -> some View {
        List {
            Group {
                listHeader(showsOrderToggle: showsOrderToggle)
                if live.waiting.count >= 2 {
                    Button(Copy.Decisions.summary(live.waiting.count, seconds: live.waiting.count * 20)) {
                        navigator.open(.decisions(nil))
                    }
                    .buttonStyle(.quiet(HG.accentText, .body, alignment: .leading))
                }
                ForEach(groups) { group in
                    groupSection(
                        group,
                        isFirstGroup: group.id == groups.first?.id,
                        live: live,
                        firstActionableID: firstActionableID
                    )
                }
                if showsFooterDisclosures {
                    footerDisclosures(live: live, hasGroups: !groups.isEmpty)
                }
            }
            .frame(maxWidth: ScreenWidth.column - 2 * Space.side)
            .frame(maxWidth: .infinity, alignment: .leading)
            .listRowInsets(EdgeInsets(top: 0, leading: Space.side, bottom: 0, trailing: Space.side))
            .listRowSeparator(.hidden)
            .listRowBackground(Color.clear)
        }
        .listStyle(.plain)
        .environment(\.defaultMinListRowHeight, 0)
        .scrollContentBackground(.hidden)
        .contentMargins(.bottom, 24, for: .scrollContent)
        .background {
            ListScrollWatcher(freeze: freeze)
                .accessibilityHidden(true)
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            if let entry = appState.listUndo.current {
                undoStrip(entry)
            } else if let receipt = appState.listUndo.completed {
                MoveReceipt(message: receipt)
            }
        }
        .pullForNews { await appState.refreshAll() }
    }

    @ViewBuilder
    private func listHeader(showsOrderToggle: Bool) -> some View {
        MacHero(isCovered: isCovered)
            .padding(.top, 8)
            .padding(.bottom, 4)

        if showsOrderToggle {
            SegmentRow(
                label: Copy.Screen.labelSessionOrder, // words: draft
                options: ListOrder.allCases,
                selection: Binding(
                    get: { appState.listOrder },
                    set: { order in
                        freeze.touch()
                        appState.setListOrder(order)
                        freeze.reorder(liveGroups, reduceMotion: reduceMotion)
                    }
                )
            ) { $0.title }
            .padding(.top, 12)
        }

        let showsProjects = !appState.projects.isEmpty || !appState.supportsProjects
        // Both on one line, so that what needs a person stays high up.
        if showsProjects && appState.supportsRules {
            pageLinks
        } else if showsProjects {
            projectsRow
        } else if appState.supportsRules {
            rulesRow
        }

        if MovingInPhoneEntry.showsImportsInHome(support: appState.importsSupport, isOffline: false) {
            importsRow
        }
    }

    @ViewBuilder
    private func groupSection(
        _ group: SessionGroups.Group,
        isFirstGroup: Bool,
        live: SessionGroups,
        firstActionableID: String?
    ) -> some View {
        let isProject = Self.isProjectGroup(group)
        let isCollapsed = isProject && collapsedProjects.contains(group.id)
        let isExpanded = expandedGroups.contains(group.id)
        let entries = Self.entries(in: group, from: live, showsAll: isExpanded)

        groupHeading(group, isProject: isProject, isCollapsed: isCollapsed)
            .padding(.top, isFirstGroup ? 14 : 22)
            .padding(.bottom, isCollapsed ? 0 : 8)

        if !isCollapsed {
            ForEach(Array(entries.enumerated()), id: \.element.id) { _, entry in
                entryRows(entry, firstActionableID: firstActionableID)
            }
            if live.hidesEntries(in: group) || (isExpanded && Self.hidesSomeWhenCollapsed(in: group, from: live)) {
                let total = WorkersGroupEntries.expandedEntryCount(in: group, from: live)
                Button(isExpanded ? Copy.List.fewer : Copy.List.all(total)) {
                    freeze.touch()
                    if isExpanded {
                        expandedGroups.remove(group.id)
                    } else {
                        expandedGroups.insert(group.id)
                    }
                }
                .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                .padding(.leading, SessionRow.indent)
            }
        }
    }

    @ViewBuilder
    private func entryRows(_ entry: SessionGroups.Entry, firstActionableID: String?) -> some View {
        switch entry {
        case let .session(session):
            row(session, isFirst: session.id == firstActionableID)
                .sessionActions(
                    session,
                    supportsOrganization: appState.supportsOrganization,
                    onPin: { togglePin(session) },
                    onLater: { laterTarget = session },
                    onArchive: { setArchived(session, archived: !session.isArchived) },
                    onDelete: { delete(session) }
                )
            if let race = session.work?.race {
                raceBadgeRow(race, sessionID: session.id)
            }
        case let .plan(roof):
            let isPlanExpanded = expandedPlanIDs.contains(roof.id)
            GroupRoofRow(
                roof: roof,
                liveGroup: events.groupsByID[roof.id],
                isExpanded: isPlanExpanded,
                onToggle: {
                    freeze.touch()
                    togglePlan(roof.id)
                },
                onOpenGroup: { navigator.openWorkersSheet(.group(id: roof.id, sessionID: nil)) }
            )
            if isPlanExpanded {
                ForEach(roof.sessions) { child in
                    row(child, isFirst: child.id == firstActionableID)
                        .padding(.leading, 20)
                        .sessionActions(
                            child,
                            supportsOrganization: appState.supportsOrganization,
                            onPin: { togglePin(child) },
                            onLater: { laterTarget = child },
                            onArchive: { setArchived(child, archived: !child.isArchived) },
                            onDelete: { delete(child) }
                        )
                }
            }
        }
    }

    @ViewBuilder
    private func footerDisclosures(live: SessionGroups, hasGroups: Bool) -> some View {
        let laterCount = live.later.count
        let archivedCount = appState.archivedCount ?? 0

        Flow(spacing: 18, lineSpacing: 4) {
            if laterCount > 0 {
                Button(Copy.List.laterCount(laterCount)) {
                    freeze.touch()
                    showsLater.toggle()
                }
                .buttonStyle(.quiet(showsLater ? HG.ink : HG.muted, .small, alignment: .leading))
                .accessibilityAddTraits(showsLater ? .isSelected : [])
            }
            if archivedCount > 0 {
                Button(Copy.List.archivedCount(archivedCount)) {
                    freeze.touch()
                    showsArchived.toggle()
                    if showsArchived {
                        Task { await appState.loadArchivedSessions(reset: true) }
                    }
                }
                .buttonStyle(.quiet(showsArchived ? HG.ink : HG.muted, .small, alignment: .leading))
                .accessibilityAddTraits(showsArchived ? .isSelected : [])
            }
        }
        .padding(.top, hasGroups ? 22 : 14)

        if showsLater && laterCount > 0 {
            laterSection(live.later)
        }

        if showsArchived && archivedCount > 0 {
            archivedSection
        }
    }

    @ViewBuilder
    private func laterSection(_ later: [SessionSummary]) -> some View {
        SectionLabel(Copy.List.later)
            .padding(.top, 14)
            .padding(.bottom, 4)
        ForEach(later) { session in
            LaterRow(
                session: session,
                onOpen: {
                    freeze.touch()
                    open(session, nil)
                },
                onBringBack: {
                    freeze.touch()
                    appState.setLater(session.id, "off")
                    freeze.applyUserChange(liveGroups, sessionID: session.id)
                }
            )
            .sessionActions(
                session,
                supportsOrganization: appState.supportsOrganization,
                onPin: { togglePin(session) },
                onLater: { laterTarget = session },
                onArchive: { setArchived(session, archived: true) },
                onDelete: { delete(session) }
            )
        }
    }

    @ViewBuilder
    private var archivedSection: some View {
        let activeIDs = Set(appState.sessions.map(\.id))
        let visibleArchived = appState.archivedSessions.filter {
            !activeIDs.contains($0.id) && !appState.deleting.contains($0.id)
        }

        SectionLabel(Copy.List.archived)
            .padding(.top, 14)
            .padding(.bottom, 4)
        if let error = appState.archivedError {
            VStack(alignment: .leading, spacing: 4) {
                ProblemText(error)
                Button(Copy.Screen.labelTryAgain) { // words: draft
                    Task { await appState.loadArchivedSessions(reset: appState.archivedSessions.isEmpty) }
                }
                .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
            }
        }
        if appState.isLoadingArchived && appState.archivedSessions.isEmpty {
            Text(Copy.Screen.labelLoading2) // words: draft
                .type(.small)
                .foregroundStyle(HG.muted)
                .padding(.vertical, 8)
        }
        ForEach(visibleArchived) { session in
            ArchivedRow(
                session: session,
                onOpen: {
                    freeze.touch()
                    appState.cacheSession(session)
                    open(session, nil)
                },
                onUnarchive: { setArchived(session, archived: false) }
            )
            .sessionActions(
                session,
                supportsOrganization: appState.supportsOrganization,
                onPin: {},
                onLater: {},
                onArchive: { setArchived(session, archived: false) },
                onDelete: { delete(session) }
            )
        }
        if appState.archivedHasMore {
            Button(Copy.Screen.labelShowMore) { // words: draft
                Task { await appState.loadArchivedSessions(reset: false) }
            }
            .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
            .disabled(appState.isLoadingArchived)
            .padding(.leading, SessionRow.indent)
        }
    }

    private func attachObservers<Content: View>(to content: Content, live: SessionGroups) -> some View {
        let eventsKey = "\(scenePhase == .active && !isCovered && hasLinkedWork)-\(appState.pairingGeneration)-\(appState.networkGeneration)"
        return content
            .onAppear {
                freeze.sync(live, reduceMotion: reduceMotion)
                appState.expireListUndo()
            }
            .onDisappear {
                events.stop()
                freeze.stop()
            }
            .onChange(of: reduceMotion) { _, newValue in
                freeze.setReduceMotion(newValue)
            }
            .onChange(of: scenePhase) { _, phase in
                if phase == .active { appState.expireListUndo() }
            }
            .onChange(of: live) { _, next in
                freeze.sync(next, reduceMotion: reduceMotion)
                let validIDs = Set(next.all.map(\.id))
                problems = problems.filter { validIDs.contains($0.key) }
            }
            .onChange(of: appState.listUndo.current?.token) { _, _ in
                if let entry = appState.listUndo.current {
                    freeze.applyUserChange(liveGroups, sessionID: entry.sessionID)
                }
            }
            .onChange(of: appState.listUndo.isUndoing) { _, isUndoing in
                if isUndoing {
                    undoingSessionID = appState.listUndo.current?.sessionID
                } else if appState.listUndo.current != nil {
                    undoingSessionID = nil
                }
            }
            .onChange(of: appState.listUndo.current) { old, next in
                undoCurrentChanged(from: old, to: next)
            }
            .onChange(of: live.later.isEmpty) { _, isEmpty in
                if isEmpty { showsLater = false }
            }
            .onChange(of: appState.archivedCount ?? 0) { _, count in
                if count == 0 { showsArchived = false }
            }
            .onChange(of: laterTarget != nil) { _, isOpen in
                if isOpen { freeze.begin(.menu) } else { freeze.end(.menu) }
            }
            .task(id: eventsKey) {
                events.attach(
                    client: appState.apiClient,
                    pairingGeneration: appState.pairingGeneration,
                    networkGeneration: appState.networkGeneration,
                    isActive: scenePhase == .active && !isCovered && hasLinkedWork
                )
            }
    }

    private func attachDialogs<Content: View>(to content: Content) -> some View {
        content
            .sheet(item: presentedWorkersSheet) { target in
                WorkersSheetHost(target: target)
                    .environmentObject(appState)
                    .environmentObject(tipJar)
                    .environmentObject(navigator)
            }
            .confirmationDialog(
                Copy.List.later,
                isPresented: Binding(get: { laterTarget != nil }, set: { if !$0 { laterTarget = nil } }),
                titleVisibility: .visible,
                presenting: laterTarget
            ) { session in
                if session.isLater {
                    Button(Copy.List.bringBack) {
                        freeze.touch()
                        appState.setLater(session.id, "off")
                        freeze.applyUserChange(liveGroups, sessionID: session.id)
                    }
                }
                ForEach(HomeLaterPreset.options(), id: \.self) { preset in
                    Button(preset.title) {
                        freeze.touch()
                        appState.setLater(session.id, preset.value())
                        freeze.applyUserChange(liveGroups, sessionID: session.id)
                    }
                }
                Button(Copy.Screen.labelCancel, role: .cancel) {}
            }
    }

    private func delete(_ session: SessionSummary) {
        freeze.touch()
        freeze.begin(.menu)
        Task {
            defer { freeze.end(.menu) }
            await appState.deleteSession(id: session.id)
            freeze.applyUserChange(liveGroups, sessionID: session.id)
        }
    }

    private func undoCurrentChanged(from old: ListUndo.Entry?, to next: ListUndo.Entry?) {
        guard next == nil, let old else {
            if !appState.listUndo.isUndoing {
                undoingSessionID = nil
            }
            return
        }
        if let sessionID = undoingSessionID, sessionID == old.sessionID {
            undoingSessionID = nil
            freeze.applyUserChange(liveGroups, sessionID: sessionID)
        } else if !appState.listUndo.isUndoing, Date() < old.expiresAt {
            if case .delete = old.action { return }
            freeze.applyUserChange(liveGroups, sessionID: old.sessionID)
        }
    }

    private static func isProjectGroup(_ group: SessionGroups.Group) -> Bool {
        if case .project = group.kind { return true }
        return false
    }

    @ViewBuilder
    private func groupHeading(_ group: SessionGroups.Group, isProject: Bool, isCollapsed: Bool) -> some View {
        if isProject {
            Button {
                freeze.touch()
                if isCollapsed {
                    collapsedProjects.remove(group.id)
                } else {
                    collapsedProjects.insert(group.id)
                }
            } label: {
                HStack(alignment: .center, spacing: 8) {
                    Chevron(direction: isCollapsed ? .forward : .down, width: 6, lineWidth: 1.4)
                        .foregroundStyle(HG.dim)
                    if case let .project(path) = group.kind {
                        ProjectIcon(path: path, name: group.title, client: appState.apiClient)
                    }
                    SectionLabel(group.title, trailing: CountWords.number(group.count))
                }
                .frame(minHeight: 44, alignment: .leading)
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityLabel(group.title)
            .accessibilityValue([Copy.Rules.sessionsCount(group.count), isCollapsed ? Copy.Files.isClosed : Copy.Files.isOpen].joined(separator: ", "))
            .accessibilityHint(isCollapsed ? Copy.Screen.labelShowsSessions : Copy.Screen.labelHidesSessions) // words: draft
        } else {
            SectionLabel(group.title)
        }
    }

    private func pendingBar(_ live: SessionGroups) -> some View {
        HStack(spacing: 12) {
            Text(Copy.List.updatesPending(freeze.pendingCount))
                .type(.small)
                .foregroundStyle(HG.ink)
                .lineLimit(1)
            Spacer(minLength: 8)
            Button(Copy.List.reorder) { freeze.reorder(live, reduceMotion: reduceMotion) }
                .buttonStyle(.quiet(HG.accentText, .small, alignment: .trailing))
                .fixedSize()
        }
        .padding(.leading, 16)
        .padding(.trailing, 14)
        .frame(minHeight: 44)
        .background { RoundedRectangle(cornerRadius: 12).fill(HG.raised) }
        .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(HG.rule, lineWidth: 1) }
        .padding(.horizontal, Space.side)
        .padding(.vertical, 6)
        .frame(maxWidth: ScreenWidth.column)
        .accessibilityElement(children: .contain)
    }

    private func undoStrip(_ entry: ListUndo.Entry) -> some View {
        HStack(spacing: 10) {
            Text(entry.summary)
                .type(.small)
                .foregroundStyle(HG.ink)
                .lineLimit(2)
                .frame(maxWidth: .infinity, alignment: .leading)
            Button(appState.listUndo.isUndoing ? Copy.List.undoing : Copy.List.undo) {
                let sessionID = entry.sessionID
                Task {
                    await appState.undoLastListAction()
                    freeze.applyUserChange(liveGroups, sessionID: sessionID)
                }
            }
            .buttonStyle(.quiet(HG.accentText, .small, alignment: .trailing))
            .keyboardShortcut("z", modifiers: .command)
            .disabled(appState.listUndo.isUndoing)
            .fixedSize()
            Button { appState.dismissListUndo() } label: {
                CrossMark()
                    .stroke(HG.muted, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                    .frame(width: 11, height: 11)
                    .frame(width: 44, height: 44)
                    .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityLabel(Copy.Screen.labelDismiss)
        }
        .padding(.leading, 16)
        .padding(.trailing, 4)
        .padding(.vertical, 4)
        .background { RoundedRectangle(cornerRadius: Space.cardRadius).fill(HG.raised) }
        .overlay { RoundedRectangle(cornerRadius: Space.cardRadius).strokeBorder(HG.rule, lineWidth: 1) }
        .padding(.horizontal, Space.side)
        .padding(.bottom, 10)
        .frame(maxWidth: ScreenWidth.column)
        .accessibilityElement(children: .contain)
    }

    private func togglePlan(_ id: String) {
        if expandedPlanIDs.contains(id) {
            expandedPlanIDs.remove(id)
        } else {
            expandedPlanIDs.insert(id)
        }
    }

    private func togglePin(_ session: SessionSummary) {
        freeze.touch()
        appState.setPinned(session.id, !session.pinned)
        freeze.applyUserChange(liveGroups, sessionID: session.id)
    }

    private func setArchived(_ session: SessionSummary, archived: Bool) {
        freeze.touch()
        appState.setArchived(session.id, archived)
        freeze.applyUserChange(liveGroups, sessionID: session.id)
    }

    private func raceBadgeRow(_ race: Work.Race, sessionID: String) -> some View {
        let badge = Copy.Workers.raceBadge(recommended: race.recommended, kept: race.kept)
        let label = badge.map { "\(Copy.Workers.raceHeading), \($0)" } ?? Copy.Workers.viewRace
        return Button {
            navigator.openWorkersSheet(.race(id: race.id, sessionID: sessionID))
        } label: {
            Text(label)
                .type(.label)
                .foregroundStyle(HG.accentText)
                .frame(maxWidth: .infinity, minHeight: 36, alignment: .leading)
                .padding(.leading, SessionRow.indent)
        }
        .buttonStyle(.row)
    }

    private var pageLinks: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 16) {
                pageLink(Copy.Project.name, action: openProjects)
                Spacer(minLength: 0)
                pageLink(rulesLinkTitle) { navigator.open(.rules) }
            }
            VStack(alignment: .leading, spacing: 0) {
                pageLink(Copy.Project.name, action: openProjects)
                pageLink(rulesLinkTitle) { navigator.open(.rules) }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.top, 8)
    }

    private var rulesLinkTitle: String {
        appState.rulesSummary.map { "\(Copy.Rules.title), \($0)" } ?? Copy.Rules.title
    }

    private func pageLink(_ title: String, action: @escaping () -> Void) -> some View {
        Button(action: action) {
            HStack(spacing: 8) {
                Text(title).type(.row).foregroundStyle(HG.ink).lineLimit(1)
                Chevron().foregroundStyle(HG.dim)
            }
            .frame(minHeight: 44)
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
    }

    private func openProjects() {
        switch ProjectEntryRoute(appState.projects) {
        case let .project(path): navigator.open(.project(path))
        case .projects: navigator.open(.projects)
        }
    }

    private var projectsRow: some View {
        Button(action: openProjects) {
            LinkRowLabel(
                title: Copy.Project.name,
                note: appState.supportsProjects && appState.projects.count == 1 ? appState.projects[0].name : nil,
                minHeight: 48
            )
        }
        .buttonStyle(.row)
        .padding(.top, 8)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }

    private var rulesRow: some View {
        HomeRulesRow(
            summary: appState.rulesSummary,
            hasTopPadding: appState.projects.isEmpty && appState.supportsProjects
        ) {
            navigator.open(.rules)
        }
    }

    private var importsRow: some View {
        HomeImportsRow(
            note: MovingInPhoneEntry.importsRowNote(snapshot: appState.importsSnapshot),
            hasTopPadding: appState.projects.isEmpty && appState.supportsProjects && !appState.supportsRules
        ) {
            navigator.open(.imports)
        }
    }

    private func row(_ session: SessionSummary, isFirst: Bool) -> some View {
        let need = session.isWaiting ? appState.needs[session.id] : nil
        let same = need?.approval.map { appState.sameCommands(for: $0.id) } ?? []
        return SessionRow(
            session: session,
            need: need,
            sameInProject: same,
            isFirst: isFirst,
            isSending: need?.approval.map { appState.submittingApprovalIDs.contains($0.id) } ?? false,
            problem: problems[session.id],
            onProblem: { problems[session.id] = $0 },
            onInteract: { freeze.touch() },
            onEditingChange: { freeze.setEditing(session.id, isEditing: $0) },
            onOpen: {
                freeze.touch()
                open(session, need)
            },
            onOpenApproval: { approval in
                freeze.touch()
                navigator.open(.approval(sessionID: session.id, approval: approval))
            },
            onOpenQuestion: { questionID in
                freeze.touch()
                guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
                navigator.path += [.chat(chat), .chatQuestion(chat, questionID: questionID)]
            },
            onOpenPlace: { place in
                freeze.touch()
                guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
                navigator.path += [.chat(chat), .page(place, of: chat)]
            },
            onOpenRestore: {
                freeze.touch()
                guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
                navigator.path += [.chat(chat), .chatRestore(chat)]
            },
            onOpenPullRequest: {
                freeze.touch()
                guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
                navigator.path += [.chat(chat), .chatCommit(chat, forRequest: true)]
            },
            onOpenWorkersSheet: { target in
                freeze.touch()
                navigator.openWorkersSheet(target)
            },
            onOpenURL: { url in
                freeze.touch()
                openURL(url)
            },
            onDecide: { approval, decision, alsoAsks in
                await appState.decide(approval, decision, alsoAsks: alsoAsks)
            },
            onAnswer: { questionID, answer in
                await appState.answerQuestionInline(questionID: questionID, answer: answer, sessionID: session.id)
            },
            onRunStep: { step in
                await appState.carryOutRowStep(step, session: session)
            }
        )
    }

    /// What waits for an answer opens at once; secret prompts open `.env`; everything else opens its chat.
    private func open(_ session: SessionSummary, _ need: SessionNeed?) {
        if case let .approval(approval) = need {
            return navigator.open(.approval(sessionID: session.id, approval: approval))
        }
        guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else { return }
        if case let .question(question) = need {
            navigator.path += [.chat(chat), .chatQuestion(chat, questionID: question.id)]
        } else if session.work?.reason == .secret {
            navigator.path += [.chat(chat), .chatEnv(chat)]
        } else {
            navigator.open(.chat(chat))
        }
    }

    private static func entries(
        in group: SessionGroups.Group,
        from live: SessionGroups,
        showsAll: Bool
    ) -> [SessionGroups.Entry] {
        let folded = WorkersGroupEntries.entries(in: group, from: live, showsAll: showsAll)
        if !folded.isEmpty || group.sessions.isEmpty {
            return folded
        }
        let fallback = showsAll ? group.sessions : group.few()
        return fallback.map(SessionGroups.Entry.session)
    }

    private static func hidesSomeWhenCollapsed(in group: SessionGroups.Group, from live: SessionGroups) -> Bool {
        live.hidesEntries(in: group) || group.hidesSome
    }

    @MainActor
    static func firstActionableID(
        in groups: [SessionGroups.Group],
        from live: SessionGroups,
        expandedGroups: Set<String>,
        collapsedProjects: Set<String>,
        expandedPlanIDs: Set<String>,
        appState: AppState
    ) -> String? {
        for group in groups {
            if case .project = group.kind, collapsedProjects.contains(group.id) { continue }
            let entries = Self.entries(in: group, from: live, showsAll: expandedGroups.contains(group.id))
            for entry in entries {
                switch entry {
                case let .session(session):
                    if isSessionEligibleForFill(session, appState: appState) {
                        return session.id
                    }
                case let .plan(roof):
                    guard expandedPlanIDs.contains(roof.id) else { continue }
                    for child in roof.sessions where isSessionEligibleForFill(child, appState: appState) {
                        return child.id
                    }
                }
            }
        }
        return nil
    }

    @MainActor
    private static func isSessionEligibleForFill(_ session: SessionSummary, appState: AppState) -> Bool {
        let need = session.isWaiting ? appState.needs[session.id] : nil
        let line = SessionLine(session, approval: need?.approval, question: need?.question)
        let actions = ListRowActions.resolve(
            for: session,
            approval: need?.approval,
            question: need?.question,
            sameInProject: need?.approval.map { appState.sameCommands(for: $0.id) } ?? [],
            lineReason: line.reason
        )
        return isEligibleForFill(actions)
    }

    static func isEligibleForFill(_ actions: ListRowActions) -> Bool {
        switch actions {
        case .approval:
            return true
        case let .question(plan):
            if case .openForm = plan.layout { return true }
            return false
        case let .work(plan):
            guard let next = plan.next, let action = next.action else { return false }
            return action != .stop && !next.isQuiet
        case .secret, .none:
            return false
        }
    }
}

private enum HomeLaterPreset: String, Equatable, Sendable {
    case oneHour
    case today
    case tomorrow
    case nextMonday
    case untilNeedsYou

    static func options(for now: Date = Date(), calendar: Calendar = .current) -> [HomeLaterPreset] {
        let dayOption: HomeLaterPreset = calendar.component(.hour, from: now) < 17 ? .today : .tomorrow
        return [.oneHour, dayOption, .nextMonday, .untilNeedsYou]
    }

    var title: String {
        switch self {
        case .oneHour: return Copy.List.laterOneHour
        case .today: return Copy.List.laterToday
        case .tomorrow: return Copy.List.laterTomorrow
        case .nextMonday: return Copy.List.laterMonday
        case .untilNeedsYou: return Copy.List.laterUntilNeedsYou
        }
    }

    func value(from now: Date = Date(), calendar: Calendar = .current) -> String {
        switch self {
        case .oneHour:
            return TimestampFormatter.iso(now.addingTimeInterval(3600))
        case .today:
            let target = calendar.date(bySettingHour: 18, minute: 0, second: 0, of: now) ?? now.addingTimeInterval(3600)
            return TimestampFormatter.iso(target)
        case .tomorrow:
            let start = calendar.startOfDay(for: now)
            let nextDay = calendar.date(byAdding: .day, value: 1, to: start) ?? now.addingTimeInterval(86_400)
            let target = calendar.date(bySettingHour: 9, minute: 0, second: 0, of: nextDay) ?? nextDay
            return TimestampFormatter.iso(target)
        case .nextMonday:
            let start = calendar.startOfDay(for: now)
            let weekday = calendar.component(.weekday, from: start)
            let daysUntilMonday = (9 - weekday) % 7
            let offset = daysUntilMonday == 0 ? 7 : daysUntilMonday
            let monday = calendar.date(byAdding: .day, value: offset, to: start) ?? now.addingTimeInterval(86_400 * 7)
            let target = calendar.date(bySettingHour: 9, minute: 0, second: 0, of: monday) ?? monday
            return TimestampFormatter.iso(target)
        case .untilNeedsYou:
            return "needs_you"
        }
    }
}

/// Owns `ListFreeze` timing and cooldown wakeups for the iPhone home list.
@MainActor
@Observable
final class IOSListFreeze {
    private var freeze = ListFreeze()
    private(set) var groups: [SessionGroups.Group] = []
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
            try? await Task.sleep(for: .milliseconds(200))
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
        pendingCount = freeze.pendingCount
        scheduleThawIfNeeded()
    }

    func applyUserChange(_ live: SessionGroups, sessionID: String) {
        latestLive = live
        freeze.applyUserChange(live, sessionID: sessionID)
        let next = freeze.display(live)
        hasDisplayed = true
        if groups != next {
            groups = next
        }
        pendingCount = freeze.pendingCount
        scheduleThawIfNeeded()
    }

    func stop() {
        thawTask?.cancel()
        thawTask = nil
        scrollEndTask?.cancel()
        scrollEndTask = nil
        editingRows.removeAll()
        for reason in [ListFreeze.Reason.hover, .scrolling, .interacting, .editing, .menu] {
            freeze.end(reason, withCooldown: false)
        }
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

/// Observes the enclosing `List`'s `UIScrollView` for touch-down, drag, and deceleration
/// without interfering with row taps, swipe actions, or context menus.
private struct ListScrollWatcher: UIViewRepresentable {
    let freeze: IOSListFreeze

    func makeUIView(context: Context) -> WatcherView {
        WatcherView(
            onTouch: { [weak freeze] active in
                if active { freeze?.begin(.interacting) } else { freeze?.end(.interacting) }
            },
            onScroll: { [weak freeze] active in
                if active { freeze?.beganScrolling() } else { freeze?.end(.scrolling) }
            }
        )
    }

    func updateUIView(_ uiView: WatcherView, context: Context) {}

    static func dismantleUIView(_ uiView: WatcherView, coordinator: ()) {
        uiView.detach()
    }

    final class WatcherView: UIView, UIGestureRecognizerDelegate {
        private let onTouch: @MainActor (Bool) -> Void
        private let onScroll: @MainActor (Bool) -> Void
        private weak var scrollView: UIScrollView?
        private var offsetObservation: NSKeyValueObservation?
        private var touchRecognizer: UILongPressGestureRecognizer?

        init(
            onTouch: @escaping @MainActor (Bool) -> Void,
            onScroll: @escaping @MainActor (Bool) -> Void
        ) {
            self.onTouch = onTouch
            self.onScroll = onScroll
            super.init(frame: .zero)
            isUserInteractionEnabled = false
        }

        required init?(coder: NSCoder) { nil }

        override func didMoveToWindow() {
            super.didMoveToWindow()
            guard window != nil else {
                detach()
                return
            }
            attachIfNeeded()
        }

        override func layoutSubviews() {
            super.layoutSubviews()
            guard window != nil, scrollView == nil else { return }
            attachIfNeeded()
        }

        private func attachIfNeeded() {
            guard let found = findListScrollView(), found !== scrollView else { return }
            detach()
            scrollView = found
            found.panGestureRecognizer.addTarget(self, action: #selector(panChanged(_:)))
            offsetObservation = found.observe(\.contentOffset) { [weak self] view, _ in
                MainActor.assumeIsolated {
                    guard let self, view.isTracking || view.isDragging || view.isDecelerating else { return }
                    self.onScroll(true)
                }
            }
            let touch = UILongPressGestureRecognizer(target: self, action: #selector(touchChanged(_:)))
            touch.minimumPressDuration = 0
            touch.cancelsTouchesInView = false
            touch.delaysTouchesBegan = false
            touch.delaysTouchesEnded = false
            touch.delegate = self
            found.addGestureRecognizer(touch)
            touchRecognizer = touch
        }

        private func findListScrollView() -> UIScrollView? {
            var ancestor = superview
            while let current = ancestor {
                if let scroll = current as? UIScrollView {
                    return scroll
                }
                if let match = Self.firstScrollView(in: current, preferList: true) {
                    return match
                }
                if let match = Self.firstScrollView(in: current, preferList: false) {
                    return match
                }
                if current is UIWindow {
                    break
                }
                ancestor = current.superview
            }
            return nil
        }

        private static func firstScrollView(in root: UIView, preferList: Bool) -> UIScrollView? {
            for child in root.subviews where !child.isHidden {
                if let scroll = child as? UIScrollView, scroll.window != nil {
                    if !preferList || scroll is UICollectionView || scroll is UITableView {
                        return scroll
                    }
                }
                if let nested = firstScrollView(in: child, preferList: preferList) {
                    return nested
                }
            }
            return nil
        }

        func detach() {
            let hadScrollView = scrollView != nil
            offsetObservation?.invalidate()
            offsetObservation = nil
            if let scrollView {
                scrollView.panGestureRecognizer.removeTarget(self, action: #selector(panChanged(_:)))
                if let touchRecognizer {
                    scrollView.removeGestureRecognizer(touchRecognizer)
                }
            }
            touchRecognizer = nil
            scrollView = nil
            if hadScrollView {
                onTouch(false)
                onScroll(false)
            }
        }

        @objc private func panChanged(_ recognizer: UIPanGestureRecognizer) {
            let onScroll = self.onScroll
            MainActor.assumeIsolated {
                guard let scrollView else { return }
                switch recognizer.state {
                case .began, .changed:
                    onScroll(true)
                case .ended, .cancelled, .failed:
                    if !scrollView.isDecelerating {
                        onScroll(false)
                    }
                default:
                    break
                }
            }
        }

        @objc private func touchChanged(_ recognizer: UILongPressGestureRecognizer) {
            let onTouch = self.onTouch
            MainActor.assumeIsolated {
                switch recognizer.state {
                case .began, .changed:
                    onTouch(true)
                case .ended, .cancelled, .failed:
                    onTouch(false)
                default:
                    break
                }
            }
        }

        func gestureRecognizer(
            _ gestureRecognizer: UIGestureRecognizer,
            shouldRecognizeSimultaneouslyWith otherGestureRecognizer: UIGestureRecognizer
        ) -> Bool {
            true
        }
    }
}

private extension View {
    func sessionActions(
        _ session: SessionSummary,
        supportsOrganization: Bool,
        onPin: @escaping () -> Void,
        onLater: @escaping () -> Void,
        onArchive: @escaping () -> Void,
        onDelete: @escaping () -> Void
    ) -> some View {
        let canArchive = session.isArchived || ListRowActions.canArchive(session)
        return swipeActions(edge: .leading, allowsFullSwipe: true) {
            if supportsOrganization && !session.isArchived {
                Button(session.pinned ? Copy.List.unpin : Copy.List.pin, action: onPin)
                    .tint(HG.accent)
            }
        }
        .swipeActions(edge: .trailing, allowsFullSwipe: false) {
            // Not a destructive role: the row would leave before the question is answered.
            Button(Copy.Screen.labelDelete2, action: onDelete).tint(HG.bad)
            if supportsOrganization {
                Button(session.isArchived ? Copy.List.unarchive : Copy.List.archive, action: onArchive)
                    .tint(HG.muted)
                    .disabled(!canArchive)
                if !session.isArchived {
                    Button(Copy.List.later, action: onLater)
                        .tint(HG.dim)
                }
            }
        }
        .contextMenu {
            if supportsOrganization {
                if !session.isArchived {
                    Button(session.pinned ? Copy.List.unpin : Copy.List.pin, action: onPin)
                    Button(Copy.List.later, action: onLater)
                }
                Button(session.isArchived ? Copy.List.unarchive : Copy.List.archive, action: onArchive)
                    .disabled(!canArchive)
                Divider()
            }
            Button(Copy.Screen.labelDelete2, role: .destructive, action: onDelete)
        }
    }
}

private struct LaterRow: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let session: SessionSummary
    let onOpen: () -> Void
    let onBringBack: () -> Void

    private var wakeText: String {
        guard let raw = session.laterUntil, !raw.isEmpty else { return Copy.List.untilNeedsYou }
        if raw == "needs_you" { return Copy.List.untilNeedsYou }
        let formatted = TimestampFormatter.short(raw)
        return formatted.isEmpty ? Copy.List.untilNeedsYou : Copy.List.untilTime(formatted)
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onOpen) {
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    StatusMark(kind: session.mark, size: 14)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                    VStack(alignment: .leading, spacing: 2) {
                        Text(session.title)
                            .type(.rowStrong)
                            .foregroundStyle(HG.ink)
                            .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                        Text(wakeText)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 52)
            }
            .buttonStyle(.row)

            Button(Copy.List.bringBack, action: onBringBack)
                .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                .padding(.leading, SessionRow.indent)
        }
        .overlay(alignment: .top) { Rule() }
    }
}

private func sessionHeading(_ size: DynamicTypeSize) -> AnyLayout {
    size.isAccessibilitySize
        ? AnyLayout(VStackLayout(alignment: .leading, spacing: 2))
        : AnyLayout(HStackLayout(alignment: .firstTextBaseline, spacing: 12))
}

private struct ArchivedRow: View {
    @Environment(\.dynamicTypeSize) private var typeSize
    let session: SessionSummary
    let onOpen: () -> Void
    let onUnarchive: () -> Void

    var body: some View {
        let line = SessionLine(session)
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onOpen) {
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    StatusMark(kind: session.mark, size: 14)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                    VStack(alignment: .leading, spacing: 2) {
                        let heading = sessionHeading(typeSize)
                        heading {
                            Text(session.title)
                                .type(.rowStrong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            Text(TimestampFormatter.short(session.updatedAt))
                                .type(.monoSmall)
                                .foregroundStyle(HG.dim)
                        }
                        SessionReason(line: line, code: .monoSmall, lines: typeSize.isAccessibilitySize ? nil : 1)
                            .type(.label)
                    }
                    .multilineTextAlignment(.leading)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 52)
            }
            .buttonStyle(.row)

            Button(Copy.List.unarchive, action: onUnarchive)
                .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                .padding(.leading, SessionRow.indent)
        }
        .overlay(alignment: .top) { Rule() }
    }
}

private struct GroupRoofRow: View {
    let roof: SessionGroups.PlanRoof
    let liveGroup: GroupSummary?
    let isExpanded: Bool
    let onToggle: () -> Void
    let onOpenGroup: () -> Void

    var body: some View {
        let subtitle = WorkersGroupEntries.planRowSubtitle(roof: roof, liveGroup: liveGroup)
        let title = Copy.Workers.planTitle(roof.title, parts: roof.totalParts)
        VStack(alignment: .leading, spacing: 0) {
            HStack(alignment: .center, spacing: 10) {
                Button(action: onToggle) {
                    HStack(alignment: .firstTextBaseline, spacing: 14) {
                        StatusMark(kind: mark(for: roof.state), size: 14)
                            .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                        VStack(alignment: .leading, spacing: 2) {
                            Text(title)
                                .type(.rowStrong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(2)
                                .truncationMode(.tail)
                            if !subtitle.isEmpty {
                                Text(subtitle)
                                    .type(.label)
                                    .foregroundStyle(HG.muted)
                                    .lineLimit(2)
                                    .truncationMode(.tail)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        Chevron(direction: isExpanded ? .up : .down, width: 8, lineWidth: 1.5)
                            .foregroundStyle(HG.dim)
                    }
                    .padding(.vertical, 10)
                    .frame(minHeight: 58)
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityValue(isExpanded ? Copy.Files.isOpen : Copy.Files.isClosed)
            }
            if isExpanded {
                Button(Copy.Workers.viewGroup, action: onOpenGroup)
                    .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                    .padding(.leading, SessionRow.indent)
                    .padding(.bottom, 6)
            }
        }
        .overlay(alignment: .top) { Rule() }
    }

    private func mark(for state: Work.State) -> StatusMark.Kind {
        switch state {
        case .needsYou: return .waiting
        case .ready: return .ready
        case .working: return .working
        case .done: return .done
        }
    }
}

extension SessionSummary {
    /// How it ended. `nil` while it works or waits, and before the first message.
    var ending: RunEnding? {
        if case let .ended(ending) = RunState(session: self) { return ending }
        return nil
    }

    /// Where it worked and how it ended.
    var doneNote: String { "\(workspaceName), \(ending?.short ?? "not started")" }

    var pastNote: String {
        if isWaiting { return Copy.Screen.labelWasWaitingForYou }
        guard isActive else { return doneNote }
        switch activeState {
        case .loadingModel: return Copy.Screen.labelWasLoadingAModel
        case .thinking: return Copy.Screen.labelWasThinking
        case .streaming: return Copy.Screen.labelWasWriting
        default: return Copy.Screen.labelWasWorkingIn("\(workspaceName)")
        }
    }
}

/// One session: how it stands, its name, and inline actions that stay safe on a narrow screen.
private struct SessionRow: View {
    let session: SessionSummary
    var need: SessionNeed?
    var sameInProject: [PendingWork.SameCommand] = []
    /// Only the first actionable row holds the screen's single filled accent button.
    var isFirst = false
    var isSending = false
    var problem: String?
    let onProblem: (String?) -> Void
    let onInteract: () -> Void
    let onEditingChange: (Bool) -> Void
    let onOpen: () -> Void
    let onOpenApproval: (ApprovalRequest) -> Void
    let onOpenQuestion: (String) -> Void
    let onOpenPlace: (WorkPlace) -> Void
    let onOpenRestore: () -> Void
    let onOpenPullRequest: () -> Void
    let onOpenWorkersSheet: (WorkersSheetTarget) -> Void
    let onOpenURL: (URL) -> Void
    let onDecide: (ApprovalRequest, ApprovalDecision, [String]) async -> String?
    let onAnswer: (String, String) async -> String?
    let onRunStep: (Work.Step) async -> String?

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var guardState = RowActionGuard()
    @State private var busyLabel: String?
    @State private var showsOther = false
    @State private var customAnswer = ""
    @FocusState private var isEditingCustom: Bool

    /// Where the words begin behind the mark.
    static let indent: CGFloat = 28

    private var currentActions: ListRowActions {
        let line = SessionLine(session, approval: need?.approval, question: need?.question)
        return ListRowActions.resolve(
            for: session,
            approval: need?.approval,
            question: need?.question,
            sameInProject: sameInProject,
            lineReason: line.reason
        )
    }

    private var guardKeys: [RowActionGuard.Key] {
        switch currentActions {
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
            return ([plan.next].compactMap { $0 } + plan.also)
                .compactMap(\.action)
                .filter { $0 != .stop }
                .map { ListRowActions.guardKey(for: session, action: $0) }
        case .secret, .none:
            return []
        }
    }

    var body: some View {
        let line = SessionLine(session, approval: need?.approval, question: need?.question)
        let actions = currentActions
        let approvalPlan: ListRowActions.ApprovalPlan? = {
            if case let .approval(plan) = actions { return plan }
            return nil
        }()
        let workNote: String? = {
            if case let .work(plan) = actions { return plan.note }
            return nil
        }()
        let isDone = session.work.map { $0.state == .done } ?? (!session.isActive && !session.isWaiting)
        let reasonLines: Int? = (typeSize.isAccessibilitySize || approvalPlan?.canApproveInline == true) ? nil : (isDone ? 1 : 3)
        let isBusy = isSending || busyLabel != nil
        let spokenTitle = "\(session.title), \(session.pinned ? "\(Copy.List.pinned), " : "")\(session.mark.spoken)"
        let extras = [approvalPlan?.exactCommand, approvalPlan?.sameCommandNote, workNote]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
        let spokenValue = ((MessageDrafts.shared.keys.contains(session.id) ? [Copy.Screen.labelDraft] : []) + [line.plain] + extras).joined(separator: ". ")

        VStack(alignment: .leading, spacing: 0) {
            Button(action: onOpen) {
                HStack(alignment: .firstTextBaseline, spacing: 14) {
                    StatusMark(kind: session.mark, size: 14)
                        .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                    VStack(alignment: .leading, spacing: 2) {
                        let heading = sessionHeading(typeSize)
                        heading {
                            Text(session.title)
                                .type(.rowStrong)
                                .foregroundStyle(HG.ink)
                                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            if MessageDrafts.shared.keys.contains(session.id) {
                                Text(Copy.Screen.labelDraft).type(.label).foregroundStyle(HG.dim).lineLimit(1)
                            }
                            time
                        }
                        SessionReason(line: line, code: .monoSmall, lines: reasonLines)
                            .type(.label)
                        // Whatever can be allowed here is shown whole.
                        if let command = approvalPlan?.exactCommand {
                            Text(verbatim: command)
                                .type(.monoSmall)
                                .foregroundStyle(HG.ink)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        if let sameNote = approvalPlan?.sameCommandNote {
                            Text(sameNote)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                        if let workNote {
                            Text(workNote)
                                .type(.label)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }
                    .multilineTextAlignment(.leading)
                }
                .padding(.vertical, 10)
                .frame(minHeight: 58)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .ignore)
            .accessibilityLabel(spokenTitle)
            .accessibilityValue(spokenValue)
            .accessibilityAddTraits(.isButton)

            if showsControls(actions) {
                inlineControls(actions, isBusy: isBusy)
                    .padding(.leading, Self.indent)
                    .padding(.top, 2)
                    .padding(.bottom, problem == nil ? 12 : 6)
            }

            if let problem {
                HStack(alignment: .firstTextBaseline, spacing: 10) {
                    ProblemText(problem)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Button(Copy.Screen.labelDismiss) { onProblem(nil) }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .trailing))
                        .fixedSize()
                }
                .padding(.leading, Self.indent)
                .padding(.bottom, 12)
            }
        }
        .overlay(alignment: .top) { Rule() }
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
        .onChange(of: need?.question?.id) { _, nextID in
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

    private func showsControls(_ actions: ListRowActions) -> Bool {
        switch actions {
        case .approval, .question, .work:
            return true
        case .secret, .none:
            return false
        }
    }

    @ViewBuilder
    private func inlineControls(_ actions: ListRowActions, isBusy: Bool) -> some View {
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
    }

    private func approvalControls(_ plan: ListRowActions.ApprovalPlan, isBusy: Bool) -> some View {
        let allowKey = ListRowActions.guardKey(for: session, action: .allow, approval: plan.approval, alsoAsks: plan.alsoAsks)
        let refuseKey = ListRowActions.guardKey(for: session, action: .refuse, approval: plan.approval)
        let alwaysKey = ListRowActions.guardKey(for: session, action: .alwaysAllow, approval: plan.approval)
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(Flow(spacing: 12, lineSpacing: 8))
        return layout {
            if plan.canApproveInline {
                Button(busyLabel == Copy.List.allowing ? Copy.List.allowing : plan.allowTitle) {
                    guard guardState.allows(.allow, for: allowKey, at: .now) else { return }
                    decide(plan.approval, .approve, alsoAsks: plan.alsoAsks, label: Copy.List.allowing)
                }
                .mainButton(isFilled: isFirst, size: .small)
                .disabled(isBusy)

                Button(plan.refuseTitle) {
                    guard guardState.allows(.refuse, for: refuseKey, at: .now) else { return }
                    decide(plan.approval, .reject, alsoAsks: [], label: Copy.List.sending)
                }
                .plainButton(isStrong: true)
                .disabled(isBusy)

                if let alwaysTitle = plan.alwaysTitle {
                    Button(alwaysTitle) {
                        guard guardState.allows(.alwaysAllow, for: alwaysKey, at: .now) else { return }
                        decide(plan.approval, .approveAlways, alsoAsks: [], label: Copy.List.allowing)
                    }
                    .plainButton()
                    .accessibilityHint(Copy.Row.alwaysNote)
                    .disabled(isBusy)
                }
            } else {
                Button(plan.allowTitle) {
                    onInteract()
                    onOpenApproval(plan.approval)
                }
                .mainButton(isFilled: isFirst, size: .small)
                .disabled(isBusy)

                Button(plan.refuseTitle) {
                    guard guardState.allows(.refuse, for: refuseKey, at: .now) else { return }
                    decide(plan.approval, .reject, alsoAsks: [], label: Copy.List.sending)
                }
                .plainButton(isStrong: true)
                .disabled(isBusy)
            }
        }
    }

    private func questionControls(_ plan: ListRowActions.QuestionPlan, isBusy: Bool) -> some View {
        let answerKey = ListRowActions.guardKey(for: session, action: .answer, question: plan.question)
        return VStack(alignment: .leading, spacing: 8) {
            switch plan.layout {
            case let .pills(options, offersOther):
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
                    : AnyLayout(Flow(spacing: 8, lineSpacing: 8))
                layout {
                    ForEach(options, id: \.self) { option in
                        Button(option) {
                            guard guardState.allows(.answer, for: answerKey, at: .now) else { return }
                            sendAnswer(option, questionID: plan.question.id)
                        }
                        .mainButton(isFilled: false, size: .small)
                        .disabled(isBusy)
                    }
                    if offersOther {
                        Button(Copy.List.otherOption) {
                            onInteract()
                            showsOther = true
                        }
                        .plainButton()
                        .disabled(isBusy)
                    }
                }
                if offersOther && showsOther {
                    inlineQuestionField(plan.question.id, answerKey: answerKey, isBusy: isBusy)
                }

            case let .stacked(options, offersOther):
                VStack(alignment: .leading, spacing: 8) {
                    ForEach(options, id: \.self) { option in
                        Button {
                            guard guardState.allows(.answer, for: answerKey, at: .now) else { return }
                            sendAnswer(option, questionID: plan.question.id)
                        } label: {
                            Text(option)
                                .type(.smallStrong)
                                .foregroundStyle(HG.ink)
                                .multilineTextAlignment(.leading)
                                .fixedSize(horizontal: false, vertical: true)
                                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                                .padding(.horizontal, 14)
                                .padding(.vertical, 8)
                                .background { RoundedRectangle(cornerRadius: 22).strokeBorder(HG.dim, lineWidth: 1) }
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
                        .plainButton()
                        .disabled(isBusy)
                        if showsOther {
                            inlineQuestionField(plan.question.id, answerKey: answerKey, isBusy: isBusy)
                        }
                    }
                }

            case .inlineField:
                inlineQuestionField(plan.question.id, answerKey: answerKey, isBusy: isBusy)

            case let .openForm(title):
                Button(title) {
                    onInteract()
                    onOpenQuestion(plan.question.id)
                }
                .mainButton(isFilled: isFirst, size: .small)
                .disabled(isBusy)
            }
        }
    }

    private func inlineQuestionField(_ questionID: String, answerKey: RowActionGuard.Key, isBusy: Bool) -> some View {
        let canSend = !isBusy && !customAnswer.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        return HStack(spacing: 8) {
            TextField("", text: $customAnswer, prompt: Text(Copy.List.typeAnswer).foregroundStyle(HG.dim))
                .textFieldStyle(.plain)
                .type(.small)
                .foregroundStyle(HG.ink)
                .tint(HG.accent)
                .focused($isEditingCustom)
                .padding(.horizontal, 12)
                .frame(minHeight: 44)
                .background { RoundedRectangle(cornerRadius: 10).fill(HG.code) }
                .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(isEditingCustom ? HG.accent : HG.dim, lineWidth: 1) }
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
            Button(busyLabel == Copy.List.sending ? Copy.List.sending : Copy.List.sendAnswer) {
                guard canSend, guardState.allows(.answer, for: answerKey, at: .now) else { return }
                sendAnswer(customAnswer, questionID: questionID)
            }
            .mainButton(isFilled: false, size: .small)
            .disabled(!canSend)
            .fixedSize()
        }
    }

    @ViewBuilder
    private func workControls(_ plan: ListRowActions.WorkPlan, isBusy: Bool) -> some View {
        let nextIsStop = plan.next?.action == .stop
        let alsoHasStop = plan.also.contains { $0.action == .stop }
        let showsExtraStop = plan.showsStop && !nextIsStop && !alsoHasStop
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 6))
            : AnyLayout(Flow(spacing: 12, lineSpacing: 8))
        layout {
            if let next = plan.next {
                stepButton(next, isPrimary: true, isBusy: isBusy)
            }
            ForEach(plan.also) { step in
                stepButton(step, isPrimary: false, isBusy: isBusy)
            }
            if showsExtraStop {
                stopButton(isBusy: isBusy)
            }
        }
    }

    @ViewBuilder
    private func stepButton(_ step: Work.Step, isPrimary: Bool, isBusy: Bool) -> some View {
        let isBlocked = WorkersNavAction.takePlan(for: step.action, work: session.work) == .blocked
        if step.action == .stop {
            stopButton(isBusy: isBusy)
        } else if isPrimary && !step.isQuiet {
            Button(step.title) {
                runStep(step)
            }
            .mainButton(isFilled: isFirst, size: .small)
            .disabled(isBusy || isBlocked)
        } else {
            Button(step.title) {
                runStep(step)
            }
            .plainButton()
            .disabled(isBusy || isBlocked)
        }
    }

    private func stopButton(isBusy: Bool) -> some View {
        Button(busyLabel == Copy.List.stopping ? Copy.List.stopping : Copy.Row.stop) {
            runStop()
        }
        .buttonStyle(.quiet(HG.bad, .small, alignment: .leading))
        .disabled(isBusy)
        .accessibilityLabel(Copy.Row.stopSpoken)
    }

    private func decide(_ approval: ApprovalRequest, _ decision: ApprovalDecision, alsoAsks: [String], label: String) {
        guard busyLabel == nil else { return }
        busyLabel = label
        onProblem(nil)
        onInteract()
        Task {
            defer { busyLabel = nil }
            onProblem(await onDecide(approval, decision, alsoAsks))
        }
    }

    private func sendAnswer(_ text: String, questionID: String) {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty, busyLabel == nil else { return }
        busyLabel = Copy.List.sending
        onProblem(nil)
        onInteract()
        Task {
            defer { busyLabel = nil }
            let error = await onAnswer(questionID, trimmed)
            if error == nil {
                customAnswer = ""
                showsOther = false
                isEditingCustom = false
                onEditingChange(false)
            }
            onProblem(error)
        }
    }

    private func runStep(_ step: Work.Step) {
        switch WorkersNavAction.takePlan(for: step.action, work: session.work) {
        case let .open(.race(id)):
            onInteract()
            onOpenWorkersSheet(.race(id: id, sessionID: session.id))
            return
        case let .open(.group(id)):
            onInteract()
            onOpenWorkersSheet(.group(id: id, sessionID: session.id))
            return
        case .open(.splitPlan):
            onInteract()
            onOpenWorkersSheet(.splitPlan(
                sessionID: session.id,
                project: session.copyOf ?? session.workspacePath,
                isGitRepo: GroupViewState.inferredIsGitRepo(
                    changesIsGitRepo: nil,
                    isInCopy: session.isInCopy,
                    hasMain: session.work?.main != nil
                )
            ))
            return
        case .blocked:
            return
        case .passthrough:
            break
        }
        if let place = WorkSteps.place(of: step, in: session.work) {
            onInteract()
            switch place {
            case .answer:
                if let question = need?.question {
                    onOpenQuestion(question.id)
                } else {
                    onOpen()
                }
            case let .work(target):
                onOpenPlace(target)
            case .goBack:
                onOpenRestore()
            case .pullRequest:
                onOpenPullRequest()
            case let .web(url):
                onOpenURL(url)
            }
            return
        }
        guard let action = step.action else { return }
        if action != .stop {
            let key = ListRowActions.guardKey(for: session, action: action)
            guard guardState.allows(action, for: key, at: .now) else { return }
        }
        guard busyLabel == nil else { return }
        busyLabel = action == .stop ? Copy.List.stopping : step.title
        onProblem(nil)
        onInteract()
        Task {
            defer { busyLabel = nil }
            onProblem(await onRunStep(step))
        }
    }

    private func runStop() {
        guard busyLabel == nil else { return }
        busyLabel = Copy.List.stopping
        onProblem(nil)
        onInteract()
        Task {
            defer { busyLabel = nil }
            onProblem(await onRunStep(Work.Step(.stop, Copy.Row.stop)))
        }
    }

    /// A running clock while something is under way, the time of the last change otherwise.
    @ViewBuilder
    private var time: some View {
        if let start = session.runsSince {
            RunningClock(since: start)
        } else {
            Text(TimestampFormatter.short(session.updatedAt))
                .type(.monoSmall)
                .foregroundStyle(HG.dim)
        }
    }
}

/// The Mac at a glance: its memory as a ring, its model and what is free in words.
private struct MacHero: View {
    let isCovered: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let words = MacSentence(appState)
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 12))
            : AnyLayout(HStackLayout(spacing: 16))
        let now = appState.modelsWork != nil ? appState.modelsWork?.now : appState.serverStatus?.model
        layout {
            MemoryHole(
                share: MemoryShare(status: appState.serverStatus, models: appState.models),
                state: appState.isConnected ? state : .idle,
                size: 88,
                touch: .turn,
                isCovered: isCovered,
                onTap: { navigator.open(.mac) }
            )
            .modelFlow(appState.isConnected ? now : nil)
            Button { navigator.open(.mac) } label: {
                VStack(alignment: .leading, spacing: 2) {
                    Text(Copy.List.yourMac(MacWords.kind(appState.connectionConfig?.macName ?? "")))
                        .type(.name)
                        .foregroundStyle(HG.ink)
                    Group {
                        Text(words.model)
                        if !words.memory.isEmpty { Text(words.memory) }
                    }
                    .type(.label)
                    .foregroundStyle(HG.muted)
                }
                .multilineTextAlignment(.leading)
                .fixedSize(horizontal: false, vertical: true)
                .frame(maxWidth: .infinity, alignment: .leading)
                .frame(minHeight: 44)
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)
            .accessibilityHint(Copy.Screen.labelShowsModelsAndMemory)
        }
    }

    /// The fastest thing that happens on the Mac sets the pace.
    private var state: BlackHoleState {
        let states = appState.sessions.filter(\.isActive).map(\.activeState)
        for state in [AgentState.streaming, .runningTool, .thinking, .loadingModel, .waitingApproval, .waitingAnswer]
        where states.contains(state) {
            return BlackHoleState(state)
        }
        return .idle
    }
}

/// What the Mac is ready for: the model in one line, its memory in the other.
struct MacSentence {
    let model: String
    let memory: String

    @MainActor
    init(_ appState: AppState) {
        guard let status = appState.serverStatus else {
            (model, memory) = (Copy.Screen.labelConnecting, "")
            return
        }
        let free = status.hasMemoryTelemetry
            ? Copy.Screen.labelOfMemoryFree("\(MemoryWords.number(status.memoryAvailableGB))", "\(MemoryWords.gigabytes(status.memoryTotalGB))")
            : ""
        if let load = appState.load, load.phase == .running {
            model = Copy.Screen.labelLoading("\(appState.displayName(for: load.modelID))")
            memory = Copy.Screen.labelThisCanTakeAMinute
        } else if appState.usesLMStudio, !status.lmStudioOnline {
            model = Copy.Screen.labelLmStudioIsnTOpen
            memory = Copy.List.opensLMStudio
        } else if let name = appState.loadedModelDisplayName {
            model = name
            let share = MemoryShare(status: status, models: appState.models)
            // In a line this short only the fact. The page says how much and why.
            memory = share?.isModelMostlyOnDisk == true ? Copy.Screen.labelLoadedMostlyMovedToDisk : free.isEmpty ? Copy.Screen.labelLoaded : free
        } else {
            model = Copy.Screen.labelNoModelLoaded
            memory = free.isEmpty ? Copy.List.loadsOne : free
        }
    }
}

// MARK: - Loading

/// Shown until the first status response lands so returning users never see the empty-Mac setup.
private struct LoadingHome: View {
    let isCovered: Bool
    @EnvironmentObject private var navigator: Navigator
    @State private var offersConnection = false

    var body: some View {
        VStack(spacing: 18) {
            QuietHole(size: 180)
            VStack(spacing: 6) {
                Text(Copy.Screen.labelConnectingToYourMac)
                    .type(.title)
                    .foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
                Text(Copy.Screen.labelThisTakesAMoment)
                    .type(.body)
                    .foregroundStyle(HG.muted)
            }
            .multilineTextAlignment(.center)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.horizontal, 28)
        }
        .frame(maxWidth: .infinity, maxHeight: .infinity)
        .accessibilityElement(children: .combine)
        .accessibilityHidden(isCovered)
        .safeAreaInset(edge: .bottom) {
            if offersConnection && !isCovered {
                Button(Copy.Screen.labelConnection) { navigator.open(.connection) }
                    .buttonStyle(.quiet()).frame(minHeight: 44)
            }
        }
        .task {
            try? await Task.sleep(for: .seconds(8))
            if !Task.isCancelled { offersConnection = true }
        }
    }
}

// MARK: - Without sessions

private struct EmptyHome: View {
    let isActive: Bool
    let isOnTop: Bool

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.openURL) private var openURL
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    @StateObject private var draft = NewSessionDraft()
    @State private var selectedDownloadID: String?
    @State private var queuedStart: QueuedStart?
    @State private var hasRefreshedDownloads = false

    @State private var suggestedFolders: [SuggestedFolder] = []
    @State private var isLoadingFolders = false
    @State private var starters: [FolderStarter] = []
    @State private var startersPath: String?
    @State private var isLoadingStarters = false
    @State private var startersTask: Task<Void, Never>?
    @State private var startersGeneration: UInt64 = 0

    private var text: String {
        get { draft.prompt }
        nonmutating set { draft.prompt = newValue }
    }
    private var pictures: [String] {
        get { draft.pictures }
        nonmutating set { draft.pictures = newValue }
    }
    @State private var isAddingPictures = false
    @State private var picksPictures = false
    @State private var picked: [PhotosPickerItem] = []
    @State private var addingTask: Task<Void, Never>?
    @State private var keys = KeyWatch()

    @State private var hasChosenMode = false
    @State private var hasConfirmedAuto = false
    @State private var showsReach = false
    @State private var pendingAutoAction: PendingAutoAction?
    @State private var isStarting = false
    @State private var problem: String?
    @FocusState private var isTyping: Bool

    private enum PendingAutoAction {
        case start
        case arm
    }

    private var work: ModelsWork? { appState.modelsWork }

    private var firstAction: FirstStartState.Primary {
        .choose(agents: appState.agents, hasWorker: activeReadyWorker != nil || selectedDownload != nil,
                hasFolder: draft.folder != nil)
    }

    private var localRows: [ModelInfo] {
        work?.rows ?? appState.models
    }

    private var eligibleModels: [ModelInfo] {
        localRows.filter(FirstStartState.isEligibleLocalModel)
    }

    private var activeModelRows: [ModelInfo] {
        localRows.filter { $0.state == .loading || $0.state == .downloading }
    }

    private var activeReadyWorker: Worker? {
        if let chosen = draft.worker, isUsable(chosen) {
            return chosen
        }
        return appState.suggestedWorker
    }

    private var selectedDownload: ModelDownload? {
        guard let id = selectedDownloadID, let work else { return nil }
        guard let dl = work.download(id: id), dl.helperOf == nil, !dl.state.isFinished, dl.state != .failed else {
            return nil
        }
        return dl
    }

    private var selectedWorkerForDisarm: Worker? {
        if let id = selectedDownloadID {
            return Worker(modelID: "download:\(id)")
        }
        return activeReadyWorker
    }

    private var isQueueMode: Bool {
        selectedDownload != nil || queuedStart?.shouldKeepWatchingModels == true
    }

    private var currentQueuedDraft: QueuedStart.Draft {
        QueuedStart.Draft(
            folder: draft.folder ?? "",
            mode: draft.mode,
            text: text,
            pictures: pictures,
            ownCopy: draft.ownCopy,
            repositories: draft.repositories,
            sandbox: draft.sandbox,
            effort: draft.effort,
            contextLength: draft.context,
            approvesAll: draft.approvesEverything
        )
    }

    private var isWatchingModels: Bool {
        scenePhase == .active && (isOnTop || queuedStart?.shouldKeepWatchingModels == true)
    }

    private var visibleFolders: [SuggestedFolder] {
        let top = FirstStartState.topFolders(suggestedFolders)
        guard let chosenPath = draft.folder, chosenPath != ConversationDisplay.questionFolder, !top.contains(where: { $0.path == chosenPath }) else {
            return top
        }
        let chosen = suggestedFolders.first(where: { $0.path == chosenPath })
            ?? SuggestedFolder(path: chosenPath, source: .recent)
        return Array(([chosen] + top).prefix(FirstStartState.visibleFolderCount))
    }

    private var canTapPrimary: Bool {
        guard !isStarting, !isAddingPictures, draft.folder != nil, currentQueuedDraft.hasContent else {
            return false
        }
        if isQueueMode {
            if let queued = queuedStart,
               queued.shouldKeepWatchingModels,
               !queued.shouldDisarm(draft: currentQueuedDraft, selectedWorker: selectedWorkerForDisarm) {
                return false
            }
            return selectedDownload != nil
        }
        return activeReadyWorker != nil && appState.isConnected
    }

    private var whoButtonTitle: String {
        if let queued = queuedStart, queued.shouldKeepWatchingModels {
            return queued.modelName
        }
        if let dl = selectedDownload {
            return dl.displayName
        }
        if let worker = activeReadyWorker {
            return worker.shortName(models: localRows, agents: appState.agents)
        }
        return Copy.FirstStart.noAgent
    }

    private var whoAccessibilityValue: String {
        if let queued = queuedStart, queued.shouldKeepWatchingModels {
            return queued.modelName
        }
        if let dl = selectedDownload {
            return dl.displayName
        }
        if let worker = activeReadyWorker {
            return worker.name(models: localRows, agents: appState.agents)
        }
        return Copy.FirstStart.noAgent
    }

    var body: some View {
        ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                if RulesPhoneEntry.showsInEmptyHome(isSupported: appState.supportsRules, overview: appState.rulesOverview) {
                    HomeRulesRow(summary: appState.rulesSummary, hasBottomRule: true) {
                        navigator.open(.rules)
                    }
                    .padding(.top, 4)
                    .padding(.bottom, 12)
                }
                if MovingInPhoneEntry.showsImportsInHome(support: appState.importsSupport, isOffline: false) {
                    HomeImportsRow(
                        note: MovingInPhoneEntry.importsRowNote(snapshot: appState.importsSnapshot),
                        hasBottomRule: true
                    ) {
                        navigator.open(.imports)
                    }
                    .padding(.top, 4)
                    .padding(.bottom, 12)
                }
                whoSection
                    .padding(.top, 12)
                whereSection
                    .padding(.top, 24)
                if !starters.isEmpty {
                    startersSection
                        .padding(.top, 24)
                }
            }
            .padding(.horizontal, Space.side)
        } bottom: {
            composerBox
        }
        .looksForKeys(in: text, keys)
        .background {
            if let work {
                ModelsWorkWatcher(work: work, isActive: isWatchingModels)
            }
        }
        .task(id: isActive) {
            guard isActive else { return }
            await appState.watchAgents()
        }
        .task(id: isActive) {
            guard isActive else { return }
            await loadFoldersIfNeeded()
        }
        .task(id: isActive) {
            guard isActive else { return }
            await loadModelsForFirstStart()
        }
        .onChange(of: work?.rows) { _, _ in
            appState.syncModelsFromWork()
            syncDownloadsAndQueuedStart()
        }
        .onChange(of: work?.downloads) { _, _ in
            syncDownloadsAndQueuedStart()
        }
        .onChange(of: work?.cancelledDownloadIDs) { _, _ in
            syncDownloadsAndQueuedStart()
        }
        .onChange(of: isOnTop) { _, nowOnTop in
            if nowOnTop {
                syncDownloadsAndQueuedStart()
            }
        }
        .onChange(of: currentQueuedDraft) { _, _ in
            disarmIfChanged()
        }
        .onChange(of: draft.folder) { oldPath, newPath in
            guard oldPath != newPath else { return }
            hasConfirmedAuto = false
            disarmIfChanged()
            if let path = newPath {
                if !suggestedFolders.contains(where: { $0.path == path }) {
                    suggestedFolders.insert(SuggestedFolder(path: path, source: .recent), at: 0)
                }
                loadStarters(for: path)
            }
        }
        .onChange(of: draft.sandbox) { oldPolicy, newPolicy in
            guard oldPolicy != newPolicy else { return }
            hasConfirmedAuto = false
        }
        .onChange(of: draft.worker) { _, newWorker in
            if newWorker != nil {
                selectedDownloadID = nil
            }
            disarmIfChanged()
        }
        .onDisappear {
            startersTask?.cancel()
            addingTask?.cancel()
        }
        .photosPicker(
            isPresented: $picksPictures,
            selection: $picked,
            maxSelectionCount: max(1, ChatModel.mostPictures - pictures.count),
            matching: .images
        )
        .onChange(of: picked) { _, items in
            guard !items.isEmpty else { return }
            picked = []
            addingTask?.cancel()
            addingTask = Task { await addPictures(items) }
        }
        .sheet(isPresented: $showsReach) {
            EmptyReachSheet(
                draft: draft,
                onChooseMode: { mode in
                    draft.mode = mode
                    hasChosenMode = true
                    if mode != .auto { hasConfirmedAuto = false }
                },
                onConfirmAuto: {
                    hasConfirmedAuto = true
                    hasChosenMode = true
                    draft.mode = .auto
                }
            )
            .environmentObject(navigator)
        }
        .sheet(isPresented: Binding(
            get: { pendingAutoAction != nil },
            set: { if !$0 { pendingAutoAction = nil } }
        )) {
            AutoSheet(sandbox: draft.sandbox, folder: draft.folder) {
                let action = pendingAutoAction
                pendingAutoAction = nil
                hasConfirmedAuto = true
                hasChosenMode = true
                draft.mode = .auto
                if action == .arm {
                    armSelectedDownload(autoConfirmed: true)
                } else if action == .start {
                    startReadyWorker(autoConfirmed: true)
                }
            } onCancel: {
                pendingAutoAction = nil
            }
        }
    }

    // MARK: - Who

    private var whoSection: some View {
        let listNotice = ModelListNotice.make(
            modelsCount: localRows.count,
            places: work?.listedPlaces ?? appState.modelPlaces,
            usesLMStudio: work?.usesLMStudio ?? appState.usesLMStudio,
            lmStudioOnline: appState.serverStatus?.lmStudioOnline ?? true,
            isLooking: work?.isLooking ?? appState.isLookingForModels,
            hasLoaded: work?.hasLoaded ?? appState.hasLoadedModels,
            device: .phone
        )

        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.FirstStart.whoHeading)
                .padding(.bottom, 8)

            if let workProblem = work?.problem {
                NoticeLine(text: workProblem, isProblem: true) {
                    work?.dismissProblem()
                }
                .padding(.bottom, 8)
            }

            ForEach(Array(appState.agents.enumerated()), id: \.element.id) { index, agent in
                agentRow(agent, hasRule: index > 0)
            }

            if listNotice.hasPlaceIssues {
                ModelPlacesNoticeView(notice: listNotice)
                    .padding(.vertical, 10)
                    .overlay(alignment: .top) { if !appState.agents.isEmpty { Rule() } }
            }

            localModelSection(hasPreviousRows: !appState.agents.isEmpty || listNotice.hasPlaceIssues)
        }
    }

    @ViewBuilder
    private func agentRow(_ agent: AgentInfo, hasRule: Bool) -> some View {
        if agent.state == .ready {
            let usageLines = agent.usage.map { $0.words() }
            let note = ([agent.standing].compactMap { $0 } + usageLines)
                .filter { !$0.isEmpty }
                .joined(separator: "\n")
            ChoiceRow(
                title: agent.name,
                note: note.isEmpty ? nil : note,
                isOn: selectedDownloadID == nil && (activeReadyWorker.map { !$0.isLocal && $0.agentID == agent.id } ?? false),
                hasRule: hasRule
            ) {
                selectWorker(agent.worker)
            }
        } else {
            HStack(alignment: .top, spacing: 14) {
                ChoiceMark(isOn: false)
                    .padding(.top, 2)
                VStack(alignment: .leading, spacing: 4) {
                    if agent.needsSetupHeading { Text(agent.name).type(.row).foregroundStyle(HG.ink) }
                    AgentSetup(
                        agent: agent,
                        client: appState.apiClient,
                        isFilled: firstAction == .agent(agent.id),
                        signIn: { await appState.signIn(to: agent.id) },
                        stop: { await appState.stopSigningIn(to: agent.id) },
                        lookAgain: { await appState.lookForAgents(again: true) }
                    )
                }
                .frame(maxWidth: .infinity, alignment: .leading)
            }
            .padding(.vertical, 10)
            .frame(minHeight: 58, alignment: .leading)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        }
    }

    @ViewBuilder
    private func localModelSection(hasPreviousRows: Bool) -> some View {
        let ready = eligibleModels
        let active = activeModelRows

        ForEach(Array(ready.enumerated()), id: \.element.id) { index, model in
            ChoiceRow(
                title: model.displayName,
                note: localModelNote(model),
                isOn: selectedDownloadID == nil && (activeReadyWorker.map { $0.isLocal && $0.modelID == model.id } ?? false),
                trailing: model.sizeText.isEmpty ? nil : model.sizeText,
                hasRule: hasPreviousRows || index > 0
            ) {
                selectWorker(Worker(modelID: model.id))
            }
        }

        ForEach(Array(active.enumerated()), id: \.element.id) { index, model in
            activeModelRow(model, hasRule: hasPreviousRows || !ready.isEmpty || index > 0)
        }

        ForEach(localRows.filter { $0.state == .tooLarge }) { model in
            RowText(title: model.displayName, note: Copy.Models.fitTooLarge)
                .padding(.vertical, 8)
        }
        if ready.isEmpty && active.isEmpty {
            suggestedModelRow(hasRule: hasPreviousRows)
        }
    }

    private func localModelNote(_ model: ModelInfo) -> String {
        if model.state == .loaded,
           MemoryShare(status: appState.serverStatus, models: localRows)?.isModelMostlyOnDisk == true {
            return Copy.Screen.labelLoadedMostlyMovedToDisk
        }
        return ModelRowWords.subtitle(for: model, download: nil)
    }

    private func activeModelRow(_ model: ModelInfo, hasRule: Bool) -> some View {
        let dlID = downloadID(for: model)
        let download = work?.download(for: model)
        let isSelectable = model.state == .downloading
            && dlID != nil
            && download?.helperOf == nil
            && download?.state.isFinished == false
            && download?.state != .failed
        let isSelected = isSelectable && selectedDownloadID == dlID
        let offers = work.map { phoneOffers($0.offers(for: model)) } ?? []
        let subtitle = ModelRowWords.subtitle(for: model, download: download)
        let progress = ModelRowWords.progress(for: model, download: download)
        let problem = work?.problem(for: model)
        let rowHeader = activeModelHeader(
            model: model,
            subtitle: subtitle,
            isSelected: isSelected,
            includesSize: !typeSize.isAccessibilitySize
        )

        return VStack(alignment: .leading, spacing: 0) {
            if isSelectable, let dlID {
                Button { selectDownload(id: dlID) } label: {
                    rowHeader
                }
                .buttonStyle(.row)
                .accessibilityElement(children: .combine)
                .accessibilityValue(model.sizeText)
                .accessibilityAddTraits(isSelected ? [.isButton, .isSelected] : .isButton)
            } else {
                rowHeader
                    .accessibilityElement(children: .combine)
                    .accessibilityValue(model.sizeText)
            }

            if !offers.isEmpty || (typeSize.isAccessibilitySize && !model.sizeText.isEmpty) {
                ViewThatFits(in: .horizontal) {
                    HStack(alignment: .center, spacing: 18) {
                        activeModelFooterItems(model: model, offers: offers)
                    }
                    VStack(alignment: .leading, spacing: 4) {
                        activeModelFooterItems(model: model, offers: offers)
                    }
                }
                .padding(.leading, typeSize.isAccessibilitySize ? 0 : 32)
                .padding(.bottom, 6)
            }

            if let problem, !problem.isEmpty {
                HStack(alignment: .firstTextBaseline, spacing: 8) {
                    Text(problem)
                        .type(Sized.note)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                        .frame(maxWidth: .infinity, alignment: .leading)
                    Button(Copy.Agents.dismiss) {
                        work?.dismissProblem(for: model.id)
                    }
                    .plainButton(HG.muted)
                }
                .padding(.leading, typeSize.isAccessibilitySize ? 0 : 32)
                .padding(.bottom, 10)
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
        .overlay(alignment: .bottom) {
            if let progress { ModelProgressLine(progress: progress) }
        }
        .accessibilityElement(children: .contain)
    }

    private func activeModelHeader(
        model: ModelInfo,
        subtitle: String,
        isSelected: Bool,
        includesSize: Bool
    ) -> some View {
        HStack(spacing: 14) {
            ChoiceMark(isOn: isSelected)
            VStack(alignment: .leading, spacing: 1) {
                Text(model.displayName)
                    .type(isSelected ? Sized.strong : Sized.row)
                    .foregroundStyle(HG.ink)
                if !subtitle.isEmpty {
                    Text(subtitle)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                }
            }
            .multilineTextAlignment(.leading)
            .fixedSize(horizontal: false, vertical: true)
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 8)
            .padding(.bottom, 4)
            .frame(minHeight: 48)

            if includesSize && !model.sizeText.isEmpty {
                Text(model.sizeText)
                    .type(Sized.mono)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: true, vertical: false)
                    .accessibilityHidden(true)
            }
        }
        .contentShape(Rectangle())
    }

    @ViewBuilder
    private func activeModelFooterItems(model: ModelInfo, offers: [ModelsWork.Offer]) -> some View {
        if typeSize.isAccessibilitySize && !model.sizeText.isEmpty {
            Text(model.sizeText)
                .type(Sized.mono)
                .foregroundStyle(HG.dim)
                .accessibilityHidden(true)
        }
        ForEach(offers, id: \.self) { offer in
            let title = ModelRowWords.offerTitle(offer)
            Button(title) { runModelOffer(offer) }
                .plainButton(HG.accentText)
                .frame(minHeight: 44)
                .contentShape(Rectangle())
                .disabled(!(work?.canRun(offer) ?? false))
                .fixedSize()
                .accessibilityLabel(Copy.Phrase.modelAction("\(title)", "\(model.displayName)"))
        }
    }

    @ViewBuilder
    private func suggestedModelRow(hasRule: Bool) -> some View {
        let hasLoadedCatalog = work?.hasLoaded ?? appState.hasLoadedModels
        let isLooking = work?.isLooking ?? appState.isLookingForModels
        if !hasLoadedCatalog || isLooking {
            HStack(spacing: 12) {
                StatusMark(kind: .working, size: 14)
                Text(Copy.Models.looking)
                    .type(.small)
                    .foregroundStyle(HG.muted)
            }
            .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        } else if let work, !work.supportsLocalModels {
            let line = work.usesLMStudio
                ? (appState.serverStatus?.lmStudioOnline == false
                    ? Copy.Models.lmStudioClosed(on: .phone)
                    : Copy.Models.noModels(on: .phone))
                : Copy.FirstStart.localModelsUnavailable(on: .phone)
            unavailableRow(line: line, showsMoreModels: false, hasRule: hasRule)
        } else if let work, work.isLoadingSuggested && work.suggested.isEmpty && work.suggestedLine == nil {
            HStack(spacing: 12) {
                StatusMark(kind: .working, size: 14)
                Text(Copy.Models.looking)
                    .type(.small)
                    .foregroundStyle(HG.muted)
            }
            .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
            .overlay(alignment: .top) { if hasRule { Rule() } }
        } else if let work {
            let resolved = SuggestedModelRow.make(
                offers: work.suggested,
                line: work.suggestedLine,
                device: .phone
            )
            switch resolved {
            case let .offer(_, displayName, subtitle, _, action):
                suggestedOfferView(
                    work: work,
                    displayName: displayName,
                    subtitle: subtitle,
                    action: action,
                    hasRule: hasRule
                )
            case let .unavailable(line):
                unavailableRow(line: line, showsMoreModels: true, hasRule: hasRule)
            }
        }
    }

    private func suggestedOfferView(
        work: ModelsWork,
        displayName: String,
        subtitle: String,
        action: OfferAction?,
        hasRule: Bool
    ) -> some View {
        let offerProblem: (text: String, repo: String, variant: String?)? = {
            if case let .get(repo, variant) = action,
               let text = work.problem(forOffer: repo, variant: variant) {
                return (text, repo, variant)
            }
            return nil
        }()
        let isStartingOffer: Bool = {
            if case let .get(repo, variant) = action {
                return work.startingOffers.contains(ModelsWork.offerKey(repo: repo, variant: variant))
            }
            return false
        }()

        return HStack(alignment: .top, spacing: 14) {
            ChoiceMark(isOn: false)
                .padding(.top, 2)
            VStack(alignment: .leading, spacing: 8) {
                RowText(title: displayName, note: subtitle)
                    .fixedSize(horizontal: false, vertical: true)
                ViewThatFits(in: .horizontal) {
                    HStack(spacing: 14) {
                        suggestedActions(action: action, displayName: displayName, isDisabled: isStartingOffer)
                    }
                    VStack(alignment: .leading, spacing: 6) {
                        suggestedActions(action: action, displayName: displayName, isDisabled: isStartingOffer)
                    }
                }
                if let offerProblem {
                    NoticeLine(text: offerProblem.text, isProblem: true) {
                        work.dismissOfferProblem(for: offerProblem.repo, variant: offerProblem.variant)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .padding(.vertical, 10)
        .frame(minHeight: 58, alignment: .leading)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    @ViewBuilder
    private func suggestedActions(action: OfferAction?, displayName: String, isDisabled: Bool) -> some View {
        if let action {
            Button(action.title) {
                handleOfferAction(action)
            }
            .buttonStyle(.pill(firstAction == .model ? .filled : .outlined, height: 44, fillsWidth: false))
            .fixedSize()
            .disabled(isDisabled)
            .accessibilityLabel(Copy.Phrase.modelAction("\(action.title)", "\(displayName)"))
        }
        Button(Copy.FirstStart.moreModels) {
            navigator.open(.getModel)
        }
        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
        .fixedSize()
    }

    private func unavailableRow(line: String, showsMoreModels: Bool, hasRule: Bool) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(line)
                .type(.small)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            if showsMoreModels {
                Button(Copy.FirstStart.moreModels) {
                    navigator.open(.getModel)
                }
                .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                .fixedSize()
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .padding(.vertical, 10)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    // MARK: - Where

    private var whereSection: some View {
        let folders = visibleFolders
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.FirstStart.whereHeading)
                .padding(.bottom, 8)

            if !isLoadingFolders && folders.isEmpty {
                Text(Copy.FirstStart.noRecentFolders).type(.small).foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true).padding(.vertical, 8)
            }
            if isLoadingFolders && folders.isEmpty {
                HStack(spacing: 12) {
                    StatusMark(kind: .working, size: 14)
                    Text(Copy.FirstStart.lookingForFolders)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                }
                .frame(maxWidth: .infinity, minHeight: 54, alignment: .leading)
            } else {
                ForEach(Array(folders.enumerated()), id: \.element.id) { index, folder in
                    ChoiceRow(
                        title: folder.name,
                        note: FirstStartState.folderSubtitle(for: folder, compact: true),
                        isOn: draft.folder == folder.path,
                        hasRule: index > 0
                    ) {
                        selectFolder(folder)
                    }
                }
            }

            let ask = {
                draft.folder = ConversationDisplay.questionFolder
                draft.mode = .ask
                draft.ownCopy = false
            }
            if firstAction == .folder {
                Button(Copy.Screen.withoutProject, action: ask).mainButton(isFilled: true, size: .small)
                Text(Copy.Screen.emptyFolder).type(.small).foregroundStyle(HG.muted)
            } else {
                ChoiceRow(title: Copy.Screen.withoutProject, note: Copy.Screen.emptyFolder,
                          isOn: draft.folder == ConversationDisplay.questionFolder, hasRule: !folders.isEmpty) { ask() }
            }
            Button { navigator.open(.folder(draft)) } label: {
                LinkRowLabel(
                    title: folders.isEmpty ? Copy.FirstStart.chooseFolder : Copy.Screen.labelChooseAnotherFolder,
                    minHeight: 50,
                    titleColor: HG.muted,
                    hasRule: !folders.isEmpty
                )
            }
            .buttonStyle(.row)
        }
    }

    // MARK: - Starters

    private var startersSection: some View {
        let isStale = isLoadingStarters || startersPath != draft.folder
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.FirstStart.startersHeading)
                .padding(.bottom, 4)

            VStack(alignment: .leading, spacing: 0) {
                ForEach(Array(starters.enumerated()), id: \.element.id) { index, starter in
                    Button { applyStarter(starter) } label: {
                        Text("“\(starter.label)”")
                            .multilineTextAlignment(.leading)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.vertical, 6)
                            .overlay(alignment: .top) { if index > 0 { Rule() } }
                    }
                    .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
            }
            .disabled(isStale)
            .opacity(isStale ? 0.5 : 1)
        }
    }

    // MARK: - Composer box

    private var composerBox: some View {
        VStack(alignment: .leading, spacing: 0) {
            if let problem {
                NoticeLine(text: problem, isProblem: true) {
                    self.problem = nil
                }
                .padding(.bottom, 8)
            }
            if let queued = queuedStart, queued.shouldKeepWatchingModels {
                queuedStartLine(queued)
                    .padding(.bottom, 8)
            }
            if let folder = draft.folder, let client = appState.apiClient {
                KeyNotice(
                    text: $draft.prompt,
                    keys: keys,
                    env: PhoneFiles.of(client).env(.project(folder))
                ) {
                    primaryTapped(autoConfirmed: hasConfirmedAuto)
                }
            }
            VStack(alignment: .leading, spacing: 0) {
                if !pictures.isEmpty || isAddingPictures {
                    picturesStrip
                }
                PasteFiles(draft: $draft.prompt)
                HStack(alignment: .top, spacing: 8) {
                    TextField(
                        "",
                        text: PastedDraft.field($draft.prompt),
                        prompt: Text(Copy.FirstStart.prompt).foregroundStyle(HG.dim),
                        axis: .vertical
                    )
                    .type(.body)
                    .foregroundStyle(HG.ink)
                    .tint(HG.accent)
                    .lineLimit(1...(typeSize.isAccessibilitySize ? 3 : 6))
                    .focused($isTyping)
                    .textFieldStyle(.plain)
                    .accessibilityLabel(Copy.Screen.labelMessage)

                    addPictureButton
                        .padding(.vertical, -11)
                        .padding(.trailing, -11)
                }
                boxFooter
                    .padding(.top, 8)
            }
            .padding(.horizontal, 16)
            .padding(.top, 14)
            .padding(.bottom, 12)
            .background { RoundedRectangle(cornerRadius: 18).fill(HG.raised) }
            .clipShape(RoundedRectangle(cornerRadius: 18))
        }
    }

    private func queuedStartLine(_ queued: QueuedStart) -> some View {
        let canResume = queued.isPaused && work?.download(id: queued.downloadID)?.state.canResume == true
        return ViewThatFits(in: .horizontal) {
            HStack(alignment: .firstTextBaseline, spacing: 12) {
                Text(queued.statusLine)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                queuedStartActions(queued, canResume: canResume)
            }
            VStack(alignment: .leading, spacing: 4) {
                Text(queued.statusLine)
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                HStack(spacing: 14) {
                    queuedStartActions(queued, canResume: canResume)
                }
            }
        }
    }

    @ViewBuilder
    private func queuedStartActions(_ queued: QueuedStart, canResume: Bool) -> some View {
        if canResume {
            Button(Copy.Models.resume) {
                let rowID = localRows.first(where: { downloadID(for: $0) == queued.downloadID })?.id
                    ?? "download:\(queued.downloadID)"
                runModelOffer(.resumeDownload(id: queued.downloadID, rowID: rowID))
            }
            .buttonStyle(.quiet(HG.accentText, .small))
            .fixedSize()
        }
        Button(Copy.Agents.cancel) {
            queuedStart = nil
        }
        .buttonStyle(.quiet(HG.muted, .small))
        .fixedSize()
    }

    private var picturesStrip: some View {
        ScrollView(.horizontal) {
            HStack(spacing: 10) {
                ForEach(pictures, id: \.self) { picture in
                    AttachedPicture(dataURL: picture, width: 72, height: 56)
                        .overlay(alignment: .topTrailing) {
                            Button { pictures.removeAll { $0 == picture } } label: {
                                CrossMark()
                                    .stroke(HG.ink, style: StrokeStyle(lineWidth: 1.6, lineCap: .round))
                                    .frame(width: 8, height: 8)
                                    .frame(width: 22, height: 22)
                                    .background { Circle().fill(HG.background) }
                                    .frame(width: 44, height: 44, alignment: .topTrailing)
                                    .padding(4)
                                    .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityLabel(Copy.Screen.labelRemoveImage)
                        }
                }
                if isAddingPictures {
                    StatusMark(kind: .working, size: 18)
                        .frame(width: 72, height: 56)
                        .accessibilityLabel(Copy.Box.addingPicture)
                }
            }
        }
        .scrollIndicators(.hidden)
        .padding(.bottom, 12)
    }

    private var addPictureButton: some View {
        let supportsImages = selectedDownload != nil || (activeReadyWorker?.seesPictures(models: localRows) ?? true)
        return Button { picksPictures = true } label: {
            EmptyPictureMark()
                .stroke(HG.muted, style: StrokeStyle(lineWidth: 1.5, lineCap: .round, lineJoin: .round))
                .frame(width: 20, height: 16)
                .frame(width: 44, height: 44)
                .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .disabled(!supportsImages || pictures.count >= ChatModel.mostPictures || isAddingPictures)
        .accessibilityLabel(Copy.Box.addPicture)
    }

    private var boxFooter: some View {
        ViewThatFits(in: .horizontal) {
            HStack(spacing: 8) {
                modeButton
                whoButton
                    .padding(.leading, 6)
                    .frame(idealWidth: 84, maxWidth: .infinity, alignment: .leading)
                primaryButton
            }
            VStack(alignment: .leading, spacing: 4) {
                HStack(spacing: 16) {
                    modeButton
                    whoButton
                }
                primaryButton
            }
        }
    }

    private var modeButton: some View {
        Button {
            isTyping = false
            showsReach = true
        } label: {
            HStack(spacing: 6) {
                Text(draft.mode.label)
                Chevron(direction: .down, width: 7, lineWidth: 1.5)
            }
            .fixedSize()
        }
        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
        .accessibilityLabel(Copy.Screen.labelAgentMode("\(draft.mode.label)"))
    }

    private var whoButton: some View {
        Button {
            isTyping = false
            if selectedDownloadID == nil {
                draft.worker = activeReadyWorker
            }
            navigator.open(.modelForNew(draft))
        } label: {
            HStack(spacing: 6) {
                Text(whoButtonTitle).lineLimit(1)
                Chevron(direction: .down, width: 7, lineWidth: 1.5)
            }
        }
        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
        .accessibilityLabel(Copy.Phrase.workerName("\(Copy.Box.worker)", "\(whoAccessibilityValue)"))
    }

    private var primaryButton: some View {
        let title = isStarting ? Copy.Screen.labelStarting : (isQueueMode ? Copy.FirstStart.startWhenReady : Copy.Screen.labelStart)
        return Button(title) {
            primaryTapped(autoConfirmed: hasConfirmedAuto)
        }
        .buttonStyle(.pill(firstAction == .start ? .filled : .outlined, height: 44, fillsWidth: false))
        .fixedSize()
        .disabled(!canTapPrimary)
    }

    // MARK: - Actions and state sync

    private func isUsable(_ worker: Worker) -> Bool {
        if worker.isLocal {
            return localRows.contains { $0.id == worker.modelID && FirstStartState.isEligibleLocalModel($0) }
        }
        return appState.agents.contains { $0.id == worker.agentID && $0.state == .ready }
    }

    private func downloadID(for model: ModelInfo) -> String? {
        if let id = model.downloadID, !id.isEmpty { return id }
        if model.id.hasPrefix("download:") {
            let suffix = String(model.id.dropFirst("download:".count))
            return suffix.isEmpty ? nil : suffix
        }
        return nil
    }

    private func selectWorker(_ worker: Worker) {
        draft.worker = worker
        selectedDownloadID = nil
        disarmIfChanged()
    }

    private func selectDownload(id: String) {
        guard let dl = work?.download(id: id), dl.helperOf == nil, !dl.state.isFinished, dl.state != .failed else {
            return
        }
        draft.worker = nil
        selectedDownloadID = id
        disarmIfChanged()
    }

    private func selectFolder(_ folder: SuggestedFolder) {
        guard draft.folder != folder.path else { return }
        draft.folder = folder.path
    }

    private func applyStarter(_ starter: FolderStarter) {
        text = starter.prompt
        if !hasChosenMode {
            draft.mode = starter.mode
        }
        disarmIfChanged()
        isTyping = true
    }

    private func disarmIfChanged() {
        guard let queued = queuedStart, queued.shouldKeepWatchingModels else { return }
        if queued.shouldDisarm(draft: currentQueuedDraft, selectedWorker: selectedWorkerForDisarm) {
            queuedStart = nil
        }
    }

    private func handleOfferAction(_ action: OfferAction) {
        switch action {
        case let .openPage(url):
            openURL(url)
        case let .get(repo, variant):
            Task {
                guard let started = await appState.downloadModel(repo: repo, variant: variant) else { return }
                if activeReadyWorker == nil {
                    selectedDownloadID = started.id
                }
            }
        }
    }

    private func runModelOffer(_ offer: ModelsWork.Offer) {
        Task {
            let outcome = await appState.performModelOffer(offer)
            if outcome == .succeeded {
                syncDownloadsAndQueuedStart()
            }
        }
    }

    private func primaryTapped(autoConfirmed: Bool) {
        guard canTapPrimary else { return }
        if isQueueMode {
            armSelectedDownload(autoConfirmed: autoConfirmed)
        } else {
            startReadyWorker(autoConfirmed: autoConfirmed)
        }
    }

    private func armSelectedDownload(autoConfirmed: Bool) {
        guard let dl = selectedDownload else {
            selectedDownloadID = nil
            return
        }
        switch QueuedStart.arm(
            download: dl,
            draft: currentQueuedDraft,
            keys: keys,
            autoConfirmed: autoConfirmed
        ) {
        case let .armed(armed):
            queuedStart = armed
            problem = nil
            isTyping = false
            syncDownloadsAndQueuedStart()
        case .needsKeyReview:
            break
        case .needsAutoConfirmation:
            pendingAutoAction = .arm
        case .emptyDraft:
            break
        case .unavailableDownload:
            selectedDownloadID = nil
        }
    }

    private func startReadyWorker(autoConfirmed: Bool) {
        guard let worker = activeReadyWorker, !isStarting else { return }
        let snapshot = currentQueuedDraft
        guard snapshot.hasContent, !snapshot.folder.isEmpty else { return }
        if snapshot.mode == .auto && !autoConfirmed {
            // Read without calling maySend so a key already allowed via Send anyway survives Auto confirmation.
            keys.read(snapshot.text)
            if keys.found != nil {
                _ = keys.maySend(snapshot.text)
                return
            }
            pendingAutoAction = .start
            return
        }
        guard keys.maySend(snapshot.text) else { return }
        isTyping = false
        startSession(worker: worker, draft: snapshot)
    }

    private func syncDownloadsAndQueuedStart() {
        guard let work else { return }
        let rows = work.rows
        if var queued = queuedStart {
            let status = queued.update(
                downloads: work.downloads,
                cancelledDownloadIDs: work.cancelledDownloadIDs,
                models: rows,
                hasLoadedDownloads: hasRefreshedDownloads,
                hasLoadedModels: work.hasLoaded
            )
            switch status {
            case .waiting, .paused:
                queuedStart = queued
            case let .cancelled(reason):
                queuedStart = nil
                selectedDownloadID = nil
                problem = reason
            case .readyToStart:
                guard isOnTop, let worker = queued.startWorker, !isStarting else {
                    queuedStart = queued
                    return
                }
                let snapshot = queued.draft
                queuedStart = nil
                selectedDownloadID = nil
                draft.worker = worker
                startSession(worker: worker, draft: snapshot)
            }
            return
        }

        guard let id = selectedDownloadID else { return }
        if work.cancelledDownloadIDs.contains(id) {
            selectedDownloadID = nil
            return
        }
        guard let dl = work.download(id: id) else {
            if hasRefreshedDownloads { selectedDownloadID = nil }
            return
        }
        if dl.state == .done,
           let arrivedID = dl.modelID?.trimmingCharacters(in: .whitespacesAndNewlines),
           FirstStartState.isEligibleModelID(arrivedID),
           rows.contains(where: { $0.id == arrivedID && FirstStartState.isEligibleLocalModel($0) }) {
            selectedDownloadID = nil
            draft.worker = Worker(modelID: arrivedID)
        } else if dl.state == .failed || dl.state == .cancelled {
            selectedDownloadID = nil
        }
    }

    private func startSession(worker: Worker, draft snapshot: QueuedStart.Draft) {
        guard !isStarting else { return }
        if worker.isLocal && !FirstStartState.isEligibleModelID(worker.modelID) {
            return
        }
        isStarting = true
        problem = nil
        Task {
            do {
                let session = try await appState.createSession(
                    workspacePath: snapshot.folder,
                    worker: worker,
                    ownCopy: snapshot.ownCopy,
                    repositories: snapshot.repositories,
                    reasoningEffort: snapshot.effort,
                    agentMode: snapshot.mode,
                    sandboxPolicy: snapshot.sandbox,
                    contextLength: snapshot.contextLength,
                    autoApprove: snapshot.approvesAll
                )
                guard let chat = ChatModel(session: session, appState: appState, tipJar: tipJar) else {
                    isStarting = false
                    return
                }
                // Open and push before sending so a socket send failure restores draft in ChatScreen.
                chat.draft = snapshot.text
                chat.pictures = snapshot.pictures
                chat.open()
                if navigator.path.isEmpty {
                    navigator.open(.chat(chat))
                } else {
                    navigator.path = [.chat(chat)]
                }
                chat.send()
                if text == snapshot.text && pictures == snapshot.pictures && draft.folder == snapshot.folder {
                    text = ""
                    pictures = []
                }
                queuedStart = nil
                selectedDownloadID = nil
                isStarting = false
            } catch {
                isStarting = false
                problem = appState.message(for: error)
            }
        }
    }

    // MARK: - Loading

    private func loadFoldersIfNeeded() async {
        if suggestedFolders.isEmpty {
            await loadFolders()
        } else if let path = draft.folder, startersPath != path {
            loadStarters(for: path)
        }
    }

    private func loadModelsForFirstStart() async {
        guard let work = appState.modelsWork else { return }
        if !work.hasLoaded {
            await appState.refreshModelsAndStatus()
        }
        guard !Task.isCancelled else { return }
        if work.supportsLocalModels || work.hasUnfinishedDownloads {
            await work.refreshDownloads()
            guard !Task.isCancelled else { return }
            hasRefreshedDownloads = true
            syncDownloadsAndQueuedStart()
        }
        if work.supportsLocalModels && work.needsSuggestedLoad {
            await work.loadSuggested()
        }
    }

    private func loadFolders() async {
        guard let client = appState.apiClient else { return }
        isLoadingFolders = true
        defer { isLoadingFolders = false }
        let recent = NewSessionDraft.recentFolders(appState.sessions)
        for attempt in 0..<6 {
            guard !Task.isCancelled else { return }
            if let result = try? await client.loadSuggestedFolders(fallbackPaths: recent, useQuickPaths: true) {
                guard !Task.isCancelled else { return }
                suggestedFolders = result.folders
                if draft.folder == nil, let first = result.folders.first {
                    draft.folder = first.path
                }
                guard result.looking, attempt < 5 else { return }
                try? await Task.sleep(for: .milliseconds(500))
            } else {
                guard !Task.isCancelled else { return }
                if suggestedFolders.isEmpty {
                    suggestedFolders = FirstStartState.fallbackFolders(from: recent)
                    if draft.folder == nil, let first = suggestedFolders.first {
                        draft.folder = first.path
                    }
                }
                return
            }
        }
    }

    private func loadStarters(for path: String) {
        startersTask?.cancel()
        if path == ConversationDisplay.questionFolder {
            startersPath = path
            starters = []
            isLoadingStarters = false
            return
        }
        startersGeneration &+= 1
        let generation = startersGeneration
        guard let client = appState.apiClient else { return }
        let folder = suggestedFolders.first(where: { $0.path == path })
        let kind = folder?.kind ?? .other
        let openFiles = folder?.openFiles
        isLoadingStarters = true
        startersTask = Task {
            defer {
                if startersGeneration == generation {
                    isLoadingStarters = false
                }
            }
            let response: FolderStartersResponse
            if let result = try? await client.loadFolderStarters(
                for: path,
                kind: kind,
                openFiles: openFiles,
                hasChecks: false
            ) {
                response = result.response
            } else {
                response = FirstStartState.fallbackStarters(
                    for: path,
                    kind: kind,
                    openFiles: openFiles,
                    hasChecks: false
                )
            }
            guard !Task.isCancelled, startersGeneration == generation else { return }
            starters = Array(response.starters.prefix(3))
            startersPath = path
        }
    }

    private func addPictures(_ items: [PhotosPickerItem]) async {
        isAddingPictures = true
        defer { isAddingPictures = false }
        var failed = 0
        var skipped = 0
        for item in items {
            if Task.isCancelled { return }
            var data = try? await item.loadTransferable(type: Data.self)
            if data == nil { data = try? await item.loadTransferable(type: EmptyPickedPicture.self)?.data }
            guard let data, let encoded = await ImageEncodingHelper.encodeJPEGDataURLOffMain(from: data) else {
                failed += 1
                continue
            }
            if Task.isCancelled { return }
            guard pictures.count < ChatModel.mostPictures else {
                skipped += 1
                continue
            }
            if !pictures.contains(encoded) { pictures.append(encoded) }
        }
        if failed > 0 {
            problem = failed == 1 ? Copy.Screen.labelCouldnTReadImage : Copy.Screen.labelCouldnTReadImages("\(failed)")
        } else if skipped > 0 {
            problem = Copy.Screen.labelAMessageCanIncludeAtMostImages("\(ChatModel.mostPictures)")
        }
    }
}

private struct EmptyReachSheet: View {
    @EnvironmentObject private var appState: AppState
    @ObservedObject var draft: NewSessionDraft
    let onChooseMode: (AgentMode) -> Void
    let onConfirmAuto: () -> Void

    @Environment(\.dismiss) private var dismiss
    @State private var asksForAuto = false

    var body: some View {
        if asksForAuto {
            AutoSheet(sandbox: draft.sandbox, folder: draft.folder) {
                onConfirmAuto()
            } onCancel: {
                asksForAuto = false
            }
        } else {
            BottomSheet(title: Copy.Screen.labelModeAndAccess) {
                ReachPicker(mode: draft.mode, asksForFiles: !draft.approvesEverything) { mode in
                    guard mode != draft.mode else { return }
                    if mode == .auto { asksForAuto = true } else { onChooseMode(mode) }
                }
                .padding(.top, 20)
                .disabled(draft.folder == ConversationDisplay.questionFolder)
                FreelyChoices(
                    mode: draft.mode,
                    approvesFiles: $draft.approvesEverything,
                    sandbox: $draft.sandbox
                )
                .padding(.top, 16)
                if draft.folder != ConversationDisplay.questionFolder {
                    SessionRepositoryMenu(client: appState.apiClient, path: draft.folder, selection: $draft.repositories)
                    Toggle(isOn: $draft.ownCopy) {
                        RowText(title: ChoiceWords.ownCopy, note: ChoiceWords.ownCopyNote)
                    }
                    .toggleStyle(SwitchStyle())
                    .padding(.vertical, 12)
                    .overlay(alignment: .top) { Rule() }
                }
                Button(Copy.Screen.labelDone) { dismiss() }
                    .buttonStyle(.pill(.outlined))
                    .padding(.top, 16)
            }
        }
    }
}

private struct EmptyPictureMark: Shape {
    func path(in rect: CGRect) -> Path {
        func point(_ x: CGFloat, _ y: CGFloat) -> CGPoint {
            CGPoint(x: rect.minX + x * rect.width / 20, y: rect.minY + y * rect.height / 16)
        }
        var path = Path(roundedRect: rect, cornerRadius: 3.5)
        path.addEllipse(in: CGRect(origin: point(4.4, 3.9), size: CGSize(width: 3, height: 3)))
        path.move(to: point(0.6, 12.6))
        path.addLines([point(0.6, 12.6), point(6.6, 8.4), point(10, 11), point(13.6, 7.4), point(19.4, 12)])
        return path
    }
}

private struct EmptyPickedPicture: Transferable {
    let data: Data

    static var transferRepresentation: some TransferRepresentation {
        DataRepresentation(importedContentType: .image) { EmptyPickedPicture(data: $0) }
    }
}

// MARK: - Out of reach

/// Nothing here is live, and nothing looks as if it were.
private struct OfflineHome: View {
    let issue: ConnectionIssue

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let heard = appState.lastHeardAt.map { TimestampFormatter.short($0) }
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                let layout = typeSize.isAccessibilitySize
                    ? AnyLayout(VStackLayout(alignment: .leading, spacing: 14))
                    : AnyLayout(HStackLayout(spacing: 18))
                layout {
                    QuietHole()
                    VStack(alignment: .leading, spacing: 5) {
                        Text(issue.title)
                            .type(.heading)
                            .foregroundStyle(HG.ink)
                            .accessibilityAddTraits(.isHeader)
                        Text([heard.map { Copy.Screen.labelLastConnected("\($0)") }, issue.message].compactMap { $0 }.joined(separator: " "))
                            .type(.small)
                            .foregroundStyle(HG.muted)
                    }
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                }
                ButtonPair {
                    if issue.isFixedByPairing {
                        Button(issue.pairingActionTitle) { navigator.open(.pairAgain) }
                            .buttonStyle(.pill(height: 48))
                    } else {
                        Button(appState.isRefreshing ? Copy.Screen.labelRetrying2 : Copy.Screen.labelTryAgain) {
                            Task { await appState.refreshAll() }
                        }
                        .buttonStyle(.pill(height: 48))
                        .disabled(appState.isRefreshing)
                    }
                    Button(Copy.Screen.labelConnection) { navigator.open(.connection) }
                        .buttonStyle(.pill(.outlined, height: 48))
                }
                .padding(.top, 22)
                Button(Copy.PhoneLocal.entry) { navigator.open(.phoneLocal) }
                    .buttonStyle(.pill(.outlined, height: 48))
                    .padding(.top, 10)

                if appState.sessions.contains(where: \.isActive) {
                    NoteBox(text: Copy.Screen.labelSessionsThatWereWorkingContinueOnYour)
                        .padding(.top, 20)
                }
                if RulesPhoneEntry.showsInOfflineHome(overview: appState.rulesOverview) {
                    HomeRulesRow(
                        summary: RulesPhoneEntry.homeSummary(isSupported: true, overview: appState.rulesOverview),
                        isReadOnly: true,
                        hasBottomRule: true
                    ) {
                        navigator.open(.rules)
                    }
                    .padding(.top, 20)
                }
                if MovingInPhoneEntry.showsImportsInHome(support: appState.importsSupport, isOffline: true) {
                    HomeImportsRow(
                        note: MovingInPhoneEntry.importsRowNote(snapshot: appState.importsSnapshot),
                        isReadOnly: true,
                        hasBottomRule: true
                    ) {
                        navigator.open(.imports)
                    }
                    .padding(.top, 20)
                }
                if !appState.sessions.filter({ !$0.isArchived }).isEmpty {
                    SectionLabel(heard.map { Copy.Screen.labelAsOf("\($0)") } ?? Copy.Screen.labelLastKnown)
                        .padding(.top, 28)
                        .padding(.bottom, 8)
                    ForEach(appState.sessions.filter { !$0.isArchived }.sorted { $0.updatedAt > $1.updatedAt }) { session in
                        PastRow(session: session)
                    }
                }
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 18)
            .padding(.bottom, 24)
            .frame(maxWidth: ScreenWidth.column)
            .frame(maxWidth: .infinity)
        }
        .pullForNews { await appState.refreshAll() }
    }
}

private struct PastRow: View {
    let session: SessionSummary

    var body: some View {
        HStack(spacing: 14) {
            StatusMark(kind: .done)
            RowText(title: session.title, note: session.pastNote, titleColor: HG.muted, noteColor: HG.dim)
            Text(TimestampFormatter.short(session.updatedAt))
                .type(.monoSmall)
                .foregroundStyle(HG.dim)
        }
        .padding(.vertical, 8)
        .frame(minHeight: 62)
        .overlay(alignment: .top) { Rule() }
        .accessibilityElement(children: .combine)
    }
}

private struct HomeRulesRow: View {
    let summary: String?
    var hasTopPadding = false
    var isReadOnly = false
    var hasBottomRule = false
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            LinkRowLabel(
                title: Copy.Rules.title,
                note: summary,
                minHeight: 48,
                titleColor: isReadOnly ? HG.muted : HG.ink
            )
        }
        .buttonStyle(.row)
        .overlay(alignment: .bottom) { if hasBottomRule { Rule() } }
        .padding(.top, hasTopPadding ? 8 : 0)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }
}

private struct HomeImportsRow: View {
    let note: String?
    var hasTopPadding = false
    var isReadOnly = false
    var hasBottomRule = false
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            LinkRowLabel(
                title: Copy.MovingIn.importLink,
                note: note,
                minHeight: 48,
                titleColor: isReadOnly ? HG.muted : HG.ink
            )
        }
        .buttonStyle(.row)
        .overlay(alignment: .bottom) { if hasBottomRule { Rule() } }
        .padding(.top, hasTopPadding ? 8 : 0)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }
}
