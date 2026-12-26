import SwiftUI

/// Routes pushed inside the Tools flow until `.tools`, `.toolServer`, and `.skill` move onto `Route` in `HypergravityApp.swift`.
enum ToolsRoute: Hashable {
    case toolServer(String)
    case skill(String)
}

/// Hosts `ToolsScreen` and its detail screens until `HypergravityApp.swift` handles those cases on `Route`.
struct ToolsFlowView: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @Environment(\.dismiss) private var dismiss

    @State private var path: [ToolsRoute] = []

    var body: some View {
        NavigationStack(path: $path) {
            ToolsScreen(
                isOnTop: path.isEmpty,
                onBack: { dismiss() },
                onOpenServer: { path.append(.toolServer($0)) },
                onOpenSkill: { path.append(.skill($0)) }
            )
            .background(SwipeBack().frame(width: 0, height: 0).accessibilityHidden(true))
            .navigationDestination(for: ToolsRoute.self) { route in
                switch route {
                case let .toolServer(id):
                    ToolServerDetailScreen(
                        serverID: id,
                        isOnTop: path.last == .toolServer(id),
                        onBack: pop
                    )
                case let .skill(id):
                    ToolSkillDetailScreen(
                        skillID: id,
                        isOnTop: path.last == .skill(id),
                        onBack: pop
                    )
                }
            }
        }
        .preferredColorScheme(.dark)
        .tint(HG.accent)
        .onChange(of: appState.pairingGeneration) { _, _ in
            path = []
            dismiss()
        }
        .onChange(of: navigator.path) { _, newPath in
            if newPath.last != .mac {
                path = []
                dismiss()
            }
        }
    }

    private func pop() {
        if !path.isEmpty { path.removeLast() }
    }
}

/// Web search, shared MCP servers, and shared skills on the paired Mac.
struct ToolsScreen: View {
    var isOnTop = true
    var onBack: (() -> Void)?
    var onOpenServer: ((String) -> Void)?
    var onOpenSkill: ((String) -> Void)?

    @EnvironmentObject private var appState: AppState
    @Environment(\.scenePhase) private var scenePhase
    @Environment(\.dynamicTypeSize) private var typeSize

    @State private var snapshot = ToolsSnapshot()
    @State private var hasLoaded = false
    @State private var isSupported = true
    @State private var problem: String?
    @State private var query = ""
    @State private var serversExpanded = false
    @State private var skillsExpanded = false
    @State private var isSavingWeb = false
    @State private var retryingServerIDs: Set<String> = []
    @State private var showsAddServer = false
    @State private var showsWebSheet = false
    @State private var requestGate = ToolsRequestGate()

    private var isActive: Bool { scenePhase == .active && isOnTop }
    private var isReachable: Bool { appState.isConnected || appState.connectionIssue == nil }

    private var overview: ToolsOverview {
        ToolsOverview.make(
            snapshot: snapshot,
            query: query,
            serversExpanded: serversExpanded,
            skillsExpanded: skillsExpanded,
            hasLoaded: hasLoaded,
            isReachable: isReachable,
            problem: problem,
            device: .phone,
            isAccessibilitySize: typeSize.isAccessibilitySize
        )
    }

    var body: some View {
        let current = overview
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Tools.title, onBack: onBack)
            if !isSupported {
                ScreenPage {
                    NoteBox(text: Copy.Tools.updateMac)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                }
            } else if let issue = appState.connectionIssue, !appState.isConnected, !hasLoaded {
                OutOfReach(issue: issue)
            } else {
                page(current)
            }
        }
        .screen()
        .task(id: "\(isActive)-\(appState.pairingGeneration)") {
            guard isActive else { return }
            await refresh()
        }
        .task(id: "\(isActive)-\(isSupported)-\(hasLoaded)-\(snapshot.needsPolling)-\(appState.pairingGeneration)") {
            guard isActive, isSupported, hasLoaded, snapshot.needsPolling else { return }
            while !Task.isCancelled, isActive, isSupported {
                try? await Task.sleep(for: .seconds(2))
                guard !Task.isCancelled, isActive, isSupported else { return }
                await refresh(silent: true)
            }
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            requestGate.invalidate()
            snapshot = ToolsSnapshot()
            hasLoaded = false
            isSupported = true
            problem = nil
            query = ""
            serversExpanded = false
            skillsExpanded = false
            retryingServerIDs = []
        }
        .sheet(isPresented: $showsAddServer) {
            AddToolServerSheet(projects: appState.projects) { created in
                requestGate.invalidate()
                upsertServer(created)
            }
            .environmentObject(appState)
        }
        .sheet(isPresented: $showsWebSheet) {
            ToolsWebSheet(web: snapshot.web) { updated in
                requestGate.invalidate()
                snapshot.web = updated
            }
            .environmentObject(appState)
        }
    }

    private func page(_ current: ToolsOverview) -> some View {
        ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                if let topProblem = current.topProblem {
                    NoticeLine(text: topProblem, isProblem: true) { problem = nil }
                        .padding(.bottom, 12)
                }
                if current.showsSearch {
                    TextField("", text: $query, prompt: Text(Copy.Tools.searchPlaceholder).foregroundStyle(HG.dim))
                        .type(.body)
                        .foregroundStyle(HG.ink)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .submitLabel(.done)
                        .frame(minHeight: 44)
                        .overlay(alignment: .bottom) { Rule() }
                        .accessibilityLabel(Copy.Tools.searchLabel)
                        .padding(.bottom, 16)
                }
                if current.isLooking, let line = current.lookingLine {
                    HStack(spacing: 10) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(line).type(.small).foregroundStyle(HG.muted)
                    }
                    .padding(.bottom, 14)
                }

                Group {
                    webSection(current)
                    serversSection(current)
                        .padding(.top, 26)
                    skillsSection(current)
                        .padding(.top, 26)
                }
                .opacity(current.cachedRowsDimmed ? 0.6 : 1)
                .disabled(current.isReadOnly)
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 8)
        } bottom: {
            switch current.primaryAction {
            case let .addServer(isFilled, _):
                Button(Copy.Tools.addServer) { showsAddServer = true }
                    .buttonStyle(.pill(isFilled ? .filled : .outlined))
                    .disabled(current.isReadOnly)
            case .tryAgain:
                Button(Copy.Tools.tryAgain) {
                    Task {
                        await appState.refreshAll()
                        await refresh()
                    }
                }
                .buttonStyle(.pill(.filled))
            }
        }
        .pullForNews { await refresh() }
    }

    private func webSection(_ current: ToolsOverview) -> some View {
        let enabledBinding = Binding(
            get: { snapshot.web.enabled },
            set: { newValue in
                Task { await toggleWeb(newValue) }
            }
        )
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Tools.webHeading)
                .padding(.bottom, 8)
            Toggle(isOn: enabledBinding) {
                RowText(title: Copy.Tools.webTitle, note: Copy.Tools.webNotePhone)
            }
            .toggleStyle(SwitchStyle())
            .disabled(!current.capabilities.canToggleWeb || isSavingWeb)
            .padding(.vertical, 8)
            .overlay(alignment: .top) { Rule() }

            Button { showsWebSheet = true } label: {
                LinkRowLabel(
                    title: Copy.Tools.provider,
                    note: Copy.Phrase.webProvider("\(snapshot.web.providerLabel)", "\(Copy.Tools.providerChange)")
                )
            }
            .buttonStyle(.row)
            .disabled(!current.capabilities.canToggleWeb)

            Button { showsWebSheet = true } label: {
                LinkRowLabel(
                    title: Copy.Tools.allowedDomains,
                    note: Copy.Phrase.webDomains("\(snapshot.web.domainsSummary)", "\(Copy.Tools.allowedDomainsEdit)")
                )
            }
            .buttonStyle(.row)
            .disabled(!current.capabilities.canToggleWeb)
            .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func serversSection(_ current: ToolsOverview) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Tools.serversHeading, trailing: current.serversTrailing)
                .padding(.bottom, 8)
            switch current.serversState {
            case .list:
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(current.servers.items.enumerated()), id: \.element.id) { index, server in
                        ToolServerRow(
                            server: server,
                            titleLineLimit: current.overviewTitleLineLimit,
                            hasRule: index > 0,
                            isRetrying: retryingServerIDs.contains(server.id),
                            canRetry: !current.isReadOnly && server.offersRetry,
                            onOpen: { onOpenServer?(server.id) },
                            onRetry: { Task { await retryServer(server.id) } }
                        )
                    }
                    Rule()
                }
                if current.servers.showsToggle, let title = current.servers.toggleTitle {
                    Button(title) { serversExpanded.toggle() }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
            case .empty:
                noticeRow(current.serversEmptyLine)
            case .noMatch:
                noticeRow(Copy.Tools.noMatch)
            case .looking:
                Rule()
            case .unreachable:
                EmptyView()
            }
        }
    }

    private func skillsSection(_ current: ToolsOverview) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Tools.skillsHeading, trailing: current.skillsTrailing)
                .padding(.bottom, 8)
            switch current.skillsState {
            case .list:
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(current.skills.items.enumerated()), id: \.element.id) { index, skill in
                        ToolSkillRow(
                            skill: skill,
                            titleLineLimit: current.overviewTitleLineLimit,
                            hasRule: index > 0,
                            onOpen: { onOpenSkill?(skill.id) }
                        )
                    }
                    Rule()
                }
                if current.skills.showsToggle, let title = current.skills.toggleTitle {
                    Button(title) { skillsExpanded.toggle() }
                        .buttonStyle(.quiet(HG.muted, .small, alignment: .leading))
                }
            case .empty:
                noticeRow(current.skillsEmptyLine)
            case .noMatch:
                noticeRow(Copy.Tools.noMatch)
            case .looking:
                Rule()
            case .unreachable:
                EmptyView()
            }
            if let foldersLine = current.skillFoldersLine {
                Text(foldersLine)
                    .type(.label)
                    .foregroundStyle(HG.dim)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.top, 14)
            }
        }
    }

    private func noticeRow(_ text: String) -> some View {
        Text(text)
            .type(.small)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .overlay(alignment: .top) { Rule() }
            .overlay(alignment: .bottom) { Rule() }
    }

    private func refresh(silent: Bool = false) async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        do {
            let result = try await client.fetchToolsStatus()
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isSupported = result.isSupported
            if let fetched = result.snapshot {
                snapshot = fetched
                hasLoaded = true
                if !silent { problem = nil }
            }
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            if !silent {
                problem = appState.message(for: error) ?? error.localizedDescription
            }
        }
    }

    private func toggleWeb(_ enabled: Bool) async {
        guard !isSavingWeb, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        let previous = snapshot.web.enabled
        snapshot.web.enabled = enabled
        isSavingWeb = true
        problem = nil
        defer { isSavingWeb = false }
        do {
            let updated = try await client.updateWeb(ToolsWebUpdate(enabled: enabled))
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            snapshot.web = updated
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            snapshot.web.enabled = previous
            isSupported = false
        } catch {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            snapshot.web.enabled = previous
            guard !error.isCancellation else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func retryServer(_ serverID: String) async {
        guard !retryingServerIDs.contains(serverID), let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        retryingServerIDs.insert(serverID)
        defer { retryingServerIDs.remove(serverID) }
        do {
            let updated = try await client.retryToolServer(id: serverID)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            upsertServer(updated)
            problem = nil
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isSupported = false
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func upsertServer(_ server: ToolServer) {
        if let index = snapshot.servers.firstIndex(where: { $0.id == server.id }) {
            snapshot.servers[index] = server
        } else {
            snapshot.servers.append(server)
        }
    }
}

private struct ToolServerRow: View {
    let server: ToolServer
    let titleLineLimit: Int
    let hasRule: Bool
    let isRetrying: Bool
    let canRetry: Bool
    let onOpen: () -> Void
    let onRetry: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onOpen) {
                HStack(spacing: 14) {
                    if let mark = server.mark {
                        StatusMark(kind: mark, size: 14)
                    } else {
                        Color.clear.frame(width: 14, height: 14).accessibilityHidden(true)
                    }
                    VStack(alignment: .leading, spacing: 1) {
                        Text(server.name)
                            .type(.row)
                            .foregroundStyle(HG.ink)
                            .lineLimit(titleLineLimit)
                            .truncationMode(.tail)
                        Text(server.displayLine)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                            .lineLimit(2)
                    }
                    .multilineTextAlignment(.leading)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    Chevron().foregroundStyle(HG.dim)
                }
                .padding(.vertical, 8)
                .frame(minHeight: 62)
                .contentShape(Rectangle())
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityAddTraits(.isButton)

            if let rowError = server.rowProblem {
                VStack(alignment: .leading, spacing: 2) {
                    Text(rowError)
                        .type(.label)
                        .foregroundStyle(HG.bad)
                        .fixedSize(horizontal: false, vertical: true)
                    if canRetry {
                        Button(Copy.Tools.retry, action: onRetry)
                            .buttonStyle(.quiet(HG.accentText, .label, alignment: .leading))
                            .disabled(isRetrying)
                    }
                }
                .padding(.leading, 28)
                .padding(.bottom, 8)
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }
}

private struct ToolSkillRow: View {
    let skill: ToolSkill
    let titleLineLimit: Int
    let hasRule: Bool
    let onOpen: () -> Void

    var body: some View {
        Button(action: onOpen) {
            HStack(spacing: 14) {
                VStack(alignment: .leading, spacing: 1) {
                    Text(skill.name)
                        .type(.row)
                        .foregroundStyle(skill.isMuted ? HG.muted : HG.ink)
                        .lineLimit(titleLineLimit)
                        .truncationMode(.tail)
                    Text(skill.rowNote)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .lineLimit(2)
                }
                .multilineTextAlignment(.leading)
                .frame(maxWidth: .infinity, alignment: .leading)
                Chevron().foregroundStyle(HG.dim)
            }
            .padding(.vertical, 8)
            .frame(minHeight: 62)
            .opacity(skill.isMuted ? 0.65 : 1)
            .overlay(alignment: .top) { if hasRule { Rule() } }
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }
}

// MARK: - Server detail

/// Settings, auth status, process state, and per-tool trust for one MCP server.
struct ToolServerDetailScreen: View {
    let serverID: String
    var isOnTop = true
    var onBack: (() -> Void)?

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss
    @Environment(\.scenePhase) private var scenePhase

    @State private var server: ToolServer?
    @State private var hasLoaded = false
    @State private var isUnsupported = false
    @State private var problem: String?
    @State private var isBusy = false
    @State private var confirmsRemove = false

    @State private var editedURL = ""
    @State private var editedScope: ToolScope = .global
    @State private var editedProjects: [String] = []
    @State private var pendingProject = ""
    @State private var editedTimeout = 30
    @State private var headerName = "Authorization"
    @State private var headerSecret = ""
    @State private var secretNotice: String?
    @State private var requestGate = ToolsRequestGate()

    private var isActive: Bool { scenePhase == .active && isOnTop }
    private var isReachable: Bool { appState.isConnected || appState.connectionIssue == nil }
    private var capabilities: ToolsCapabilities { .forDevice(.phone, isReachable: isReachable) }

    private var currentEdit: ToolServerEdit {
        ToolServerEdit(
            url: editedURL,
            scope: editedScope,
            projects: editedProjects,
            pendingProject: pendingProject,
            timeoutSeconds: editedTimeout
        )
    }

    private var hasEdits: Bool {
        guard let server else { return false }
        return currentEdit.hasEdits(from: server, capabilities: capabilities)
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Tools.title, isQuiet: true, onBack: onBack)
            if isUnsupported {
                ScreenPage {
                    NoteBox(text: Copy.Tools.updateMac)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                }
            } else if let issue = appState.connectionIssue, !appState.isConnected, server == nil {
                OutOfReach(issue: issue)
            } else if let server {
                detailPage(server)
            } else if let problem {
                ScreenPage {
                    ProblemText(problem)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                } bottom: {
                    Button(Copy.Tools.tryAgain) { Task { await load() } }
                        .buttonStyle(.pill(.filled))
                }
            } else {
                ScreenPage {
                    HStack(spacing: 10) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(Copy.Tools.looking).type(.small).foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                }
            }
        }
        .screen()
        .task(id: "\(isActive)-\(appState.pairingGeneration)") {
            guard isActive else { return }
            await load()
        }
        .task(id: "\(isActive)-\(!isUnsupported)-\(server?.state.isPolling == true)-\(appState.pairingGeneration)") {
            guard isActive, !isUnsupported, server?.state.isPolling == true else { return }
            while !Task.isCancelled, isActive, !isUnsupported {
                try? await Task.sleep(for: .seconds(2))
                guard !Task.isCancelled, isActive, !isUnsupported else { return }
                await load(silent: true)
            }
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            requestGate.invalidate()
            server = nil
            hasLoaded = false
            isUnsupported = false
            problem = nil
            editedProjects = []
            pendingProject = ""
            headerSecret = ""
            secretNotice = nil
        }
        .onDisappear {
            headerSecret = ""
        }
        .confirmationDialog(
            Copy.Tools.removeServerTitle(server?.name ?? serverID),
            isPresented: $confirmsRemove,
            titleVisibility: .visible
        ) {
            Button(Copy.Tools.remove, role: .destructive) {
                Task { await removeServer() }
            }
            Button(Copy.Tools.cancel, role: .cancel) {}
        } message: {
            Text(Copy.Tools.removeServerNote)
        }
    }

    private func detailPage(_ server: ToolServer) -> some View {
        let canEdit = capabilities.canEdit(server)
        return ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                if let problem {
                    NoticeLine(text: problem, isProblem: true) { self.problem = nil }
                        .padding(.bottom, 12)
                }
                Text(server.name)
                    .type(.headline)
                    .foregroundStyle(HG.ink)
                    .lineLimit(3)
                    .truncationMode(.tail)
                    .accessibilityAddTraits(.isHeader)

                HStack(spacing: 10) {
                    if let mark = server.mark { StatusMark(kind: mark, size: 14) }
                    Text(server.displayLine)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                .padding(.top, 8)

                if let rowError = server.rowProblem {
                    ProblemText(rowError).padding(.top, 8)
                }
                if server.isMacOnly {
                    NoteBox(text: Copy.Tools.finishOnMac).padding(.top, 14)
                }
                if server.tooManyTools {
                    NoteBox(text: Copy.Tools.tooManyTools(server.toolCount)).padding(.top, 14)
                }
                if let coverage = server.agentSupport?.coverageLine {
                    Text(coverage)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                        .padding(.top, 10)
                }

                if let address = server.url ?? server.command, !address.isEmpty {
                    Text(address)
                        .type(.monoSmall)
                        .foregroundStyle(HG.muted)
                        .lineLimit(2)
                        .truncationMode(.middle)
                        .padding(.top, 8)
                }

                if let process = server.process {
                    processSection(server, process: process)
                        .padding(.top, 22)
                }

                authSection(server)
                    .padding(.top, 22)

                settingsSection(server, canEdit: canEdit)
                    .padding(.top, 22)

                toolsSection(server, canEdit: canEdit)
                    .padding(.top, 24)

                Button(Copy.Tools.remove) { confirmsRemove = true }
                    .buttonStyle(.quiet(HG.bad, .body, alignment: .leading))
                    .disabled(isBusy || !isReachable)
                    .padding(.top, 18)
                    .overlay(alignment: .top) { Rule() }
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 12)
            .opacity(!isReachable ? 0.6 : 1)
            .disabled(!isReachable)
        } bottom: {
            bottomAction(server, canEdit: canEdit)
        }
        .pullForNews { await load() }
    }

    @ViewBuilder
    private func bottomAction(_ server: ToolServer, canEdit: Bool) -> some View {
        if server.offersRetry, isReachable {
            VStack(spacing: 10) {
                if hasEdits, canEdit {
                    Button(Copy.Tools.save) { Task { await saveSettings() } }
                        .buttonStyle(.pill(.outlined))
                        .disabled(isBusy)
                }
                Button(Copy.Tools.retry) { Task { await retryServer() } }
                    .buttonStyle(.pill(.filled))
                    .disabled(isBusy)
            }
        } else if hasEdits, canEdit {
            Button(Copy.Tools.save) { Task { await saveSettings() } }
                .buttonStyle(.pill(.filled))
                .disabled(isBusy)
        } else if server.transport == .stdio, server.enabled, server.state != .stopped, server.state != .off, isReachable {
            Button(Copy.Tools.stop) { Task { await stopServer() } }
                .buttonStyle(.pill(.outlined))
                .disabled(isBusy)
        }
    }

    private func processSection(_ server: ToolServer, process: ToolServer.ServerProcess) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionLabel(Copy.Screen.labelProcess) // words: draft
                .padding(.bottom, 4)
            if let pid = process.pid {
                infoRow(Copy.Screen.labelPid, value: String(pid), isMono: true) // words: draft
            }
            if let rss = process.rss {
                infoRow(Copy.Screen.labelMemory, value: AppLanguage.bytes(rss, style: .memory), isMono: true) // words: draft
            }
            if let startedAt = process.startedAt {
                infoRow(Copy.Screen.labelStarted, value: TimestampFormatter.short(startedAt), isMono: false) // words: draft
            }
        }
    }

    private func authSection(_ server: ToolServer) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            SectionLabel(Copy.Screen.labelAuthentication) // words: draft
            if server.authKind == .oauth {
                Text(server.hasSecret ? Copy.Screen.labelSaved : Copy.Tools.stateSignInNeeded) // words: draft
                    .type(.small)
                    .foregroundStyle(HG.muted)
                NoteBox(text: Copy.Tools.finishOnMac)
            } else if capabilities.canSaveSecret(for: server) {
                Text(server.hasSecret ? Copy.Screen.labelKeySaved : Copy.Screen.labelNoKeySaved) // words: draft
                    .type(.small)
                    .foregroundStyle(HG.muted)
                TextField("", text: $headerName, prompt: Text(Copy.Screen.labelHeaderName).foregroundStyle(HG.dim)) // words: draft
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .frame(minHeight: 44)
                    .overlay(alignment: .bottom) { Rule() }
                SecureField("", text: $headerSecret, prompt: Text(Copy.Screen.labelSecretValue).foregroundStyle(HG.dim)) // words: draft
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .frame(minHeight: 44)
                    .overlay(alignment: .bottom) { Rule() }
                if let secretNotice {
                    Text(secretNotice).type(.label).foregroundStyle(HG.muted)
                }
                Button(Copy.Screen.labelSaveKey) { Task { await saveHeaderSecret() } } // words: draft
                    .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                    .disabled(
                        isBusy
                            || headerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                            || headerSecret.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                    )
            } else {
                Text(server.hasSecret ? Copy.Screen.labelSavedOnYourMac : Copy.Screen.labelNoKeySaved) // words: draft
                    .type(.small)
                    .foregroundStyle(HG.muted)
                NoteBox(text: Copy.Tools.finishOnMac)
            }
        }
    }

    private func settingsSection(_ server: ToolServer, canEdit: Bool) -> some View {
        let enabledBinding = Binding(
            get: { server.enabled },
            set: { newValue in Task { await toggleEnabled(newValue) } }
        )
        return VStack(alignment: .leading, spacing: 12) {
            SectionLabel(Copy.Screen.labelSettings) // words: draft
            Toggle(isOn: enabledBinding) {
                RowText(title: Copy.Tools.enable)
            }
            .toggleStyle(SwitchStyle())
            .disabled(isBusy || !canEdit)
            .overlay(alignment: .top) { Rule() }

            if server.transport == .http {
                VStack(alignment: .leading, spacing: 4) {
                    Text(Copy.Screen.labelServerUrl).type(.label).foregroundStyle(HG.dim) // words: draft
                    TextField("", text: $editedURL, prompt: Text("https://").foregroundStyle(HG.dim))
                        .type(.monoSmall)
                        .foregroundStyle(HG.ink)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                        .keyboardType(.URL)
                        .frame(minHeight: 44)
                        .overlay(alignment: .bottom) { Rule() }
                        .disabled(!canEdit)
                    if currentEdit.showsOriginWarning(from: server) {
                        Text(Copy.Tools.originChangeWarning)
                            .type(.label)
                            .foregroundStyle(HG.bad)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
            }

            if server.scope != .unknown {
                VStack(alignment: .leading, spacing: 6) {
                    Text(Copy.Screen.labelScope).type(.label).foregroundStyle(HG.dim) // words: draft
                    SegmentRow(
                        label: Copy.Screen.labelScope, // words: draft
                        options: [ToolScope.global, .project],
                        selection: $editedScope
                    ) { $0 == .global ? Copy.Screen.labelGlobal : Copy.Screen.labelProject } // words: draft
                    .disabled(!canEdit)
                }
                if editedScope == .project {
                    VStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(editedProjects.enumerated()), id: \.element) { index, path in
                            HStack(spacing: 12) {
                                Text(path)
                                    .type(.monoSmall)
                                    .foregroundStyle(HG.ink)
                                    .lineLimit(1)
                                    .truncationMode(.middle)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                                if canEdit {
                                    Button(Copy.Tools.remove) {
                                        editedProjects.removeAll { $0 == path }
                                    }
                                    .buttonStyle(.quiet(HG.bad, .label, alignment: .trailing))
                                }
                            }
                            .frame(minHeight: 44)
                            .overlay(alignment: .top) { if index > 0 { Rule() } }
                        }
                        HStack(spacing: 12) {
                            TextField(
                                "",
                                text: $pendingProject,
                                prompt: Text(editedProjects.isEmpty ? Copy.Screen.labelProjectPath : Copy.Screen.labelAddProjectPath).foregroundStyle(HG.dim) // words: draft
                            )
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .frame(minHeight: 44)
                            .disabled(!canEdit)
                            if canEdit, !pendingProject.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                                Button(Copy.Tools.add) { addProjectPath() }
                                    .buttonStyle(.quiet(HG.accentText, .label, alignment: .trailing))
                            }
                        }
                        .overlay(alignment: .top) { if !editedProjects.isEmpty { Rule() } }
                        .overlay(alignment: .bottom) { Rule() }
                    }
                }
            }

            VStack(alignment: .leading, spacing: 4) {
                Stepper(value: $editedTimeout, in: 5...120, step: 5) {
                    Text(Copy.Screen.labelTimeoutS("\(CountWords.number(editedTimeout))")) // words: draft
                        .type(.small)
                        .foregroundStyle(HG.ink)
                }
                .disabled(!canEdit)
            }
        }
    }

    private func toolsSection(_ server: ToolServer, canEdit: Bool) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Screen.labelTools, trailing: CountWords.number(server.tools.count)) // words: draft
                .padding(.bottom, 8)
            if server.tools.isEmpty {
                Text(Copy.Screen.labelNoToolsListedYet) // words: draft
                    .type(.small)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 12)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .overlay(alignment: .top) { Rule() }
            } else {
                LazyVStack(alignment: .leading, spacing: 0) {
                    ForEach(Array(server.tools.enumerated()), id: \.element.id) { index, tool in
                        toolRow(tool, hasRule: index > 0, canEdit: canEdit)
                    }
                    Rule()
                }
            }
        }
    }

    private func toolRow(_ tool: ToolServer.Tool, hasRule: Bool, canEdit: Bool) -> some View {
        let trustBinding = Binding(
            get: { tool.mode },
            set: { newMode in
                Task { await updateToolTrust(toolName: tool.name, mode: newMode) }
            }
        )
        return VStack(alignment: .leading, spacing: 8) {
            VStack(alignment: .leading, spacing: 2) {
                Text(tool.name)
                    .type(.monoSmall)
                    .foregroundStyle(HG.ink)
                if !tool.description.isEmpty {
                    Text(tool.description)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                }
                if tool.isReadOnlyClaimed {
                    Text(Copy.Tools.claimsReadOnly)
                        .type(.label)
                        .foregroundStyle(HG.dim)
                }
            }
            if tool.schemaChanged {
                NoteBox(text: Copy.Tools.schemaChanged)
            }
            SegmentRow(
                label: tool.name,
                options: ToolTrust.allCases,
                selection: trustBinding
            ) { trust in
                switch trust {
                case .ask: return Copy.Tools.trustAsk
                case .allow: return Copy.Tools.trustAllow
                case .blocked: return Copy.Tools.trustBlocked
                }
            }
            .disabled(isBusy || !canEdit)
        }
        .padding(.vertical, 12)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func infoRow(_ title: String, value: String, isMono: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(title).type(.small).foregroundStyle(HG.muted)
            Spacer(minLength: 8)
            Text(value)
                .type(isMono ? .monoSmall : .small)
                .foregroundStyle(HG.ink)
                .truncationMode(.middle)
        }
        .padding(.vertical, 4)
        .overlay(alignment: .top) { Rule() }
    }

    private func addProjectPath() {
        let trimmed = pendingProject.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return }
        if !editedProjects.contains(trimmed) {
            editedProjects.append(trimmed)
        }
        pendingProject = ""
    }

    private func apply(_ fetched: ToolServer, syncDraft: Bool) {
        server = fetched
        hasLoaded = true
        if syncDraft {
            editedURL = fetched.url ?? ""
            editedScope = fetched.scope == .unknown ? .global : fetched.scope
            editedProjects = fetched.projects
            pendingProject = ""
            editedTimeout = min(max(fetched.timeoutSeconds, 5), 120)
            if let existingHeader = fetched.headerName, !existingHeader.isEmpty {
                headerName = existingHeader
            }
        }
    }

    private func load(silent: Bool = false) async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        do {
            let fetched = try await client.fetchToolServer(id: serverID)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            apply(fetched, syncDraft: !hasLoaded || !hasEdits)
            if !silent { problem = nil }
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isUnsupported = true
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            if !silent {
                problem = appState.message(for: error) ?? error.localizedDescription
            }
        }
    }

    private func toggleEnabled(_ enabled: Bool) async {
        guard var current = server, !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        let previous = current.enabled
        current.enabled = enabled
        server = current
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let updated = try await client.updateToolServer(id: serverID, ToolServerUpdate(enabled: enabled))
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            apply(updated, syncDraft: false)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            server?.enabled = previous
            isUnsupported = true
        } catch {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            server?.enabled = previous
            guard !error.isCancellation else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func saveSettings() async {
        guard let current = server, !isBusy, let client = appState.apiClient else { return }
        let edit = currentEdit
        if let validationError = edit.validate(from: current, on: .phone) {
            problem = validationError.message
            return
        }
        let update = edit.makeUpdate(from: current)
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let updated = try await client.updateToolServer(id: serverID, update)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            apply(updated, syncDraft: true)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isUnsupported = true
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func saveHeaderSecret() async {
        guard !isBusy, let client = appState.apiClient else { return }
        let cleanHeader = headerName.trimmingCharacters(in: .whitespacesAndNewlines)
        let cleanValue = headerSecret.trimmingCharacters(in: .whitespacesAndNewlines)
        // Clear the field before sending so secrets do not linger in view state.
        headerSecret = ""
        guard !cleanHeader.isEmpty, !cleanValue.isEmpty else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        isBusy = true
        problem = nil
        secretNotice = nil
        defer { isBusy = false }
        do {
            let answer = try await client.saveToolServerSecret(id: serverID, .header(cleanHeader, value: cleanValue))
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            server?.hasSecret = answer.hasSecret
            server?.headerName = cleanHeader
            secretNotice = answer.hasSecret ? Copy.Screen.labelSaved2 : nil // words: draft
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isUnsupported = true
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func updateToolTrust(toolName: String, mode: ToolTrust) async {
        guard let index = server?.tools.firstIndex(where: { $0.name == toolName }),
              !isBusy,
              let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        let previous = server?.tools[index].mode ?? .ask
        server?.tools[index].mode = mode
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let updated = try await client.updateToolServer(
                id: serverID,
                ToolServerUpdate(toolPolicies: [toolName: ToolPolicyUpdate(mode: mode)])
            )
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            apply(updated, syncDraft: false)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            if let revertIndex = server?.tools.firstIndex(where: { $0.name == toolName }) {
                server?.tools[revertIndex].mode = previous
            }
            isUnsupported = true
        } catch {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            if let revertIndex = server?.tools.firstIndex(where: { $0.name == toolName }) {
                server?.tools[revertIndex].mode = previous
            }
            guard !error.isCancellation else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func stopServer() async {
        guard !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let updated = try await client.stopToolServer(id: serverID)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            apply(updated, syncDraft: false)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isUnsupported = true
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func retryServer() async {
        guard !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let updated = try await client.retryToolServer(id: serverID)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            apply(updated, syncDraft: false)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isUnsupported = true
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func removeServer() async {
        guard !isBusy, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        isBusy = true
        problem = nil
        defer { isBusy = false }
        do {
            let answer = try await client.deleteToolServer(id: serverID)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            if answer.deleted {
                if let onBack { onBack() } else { dismiss() }
            } else {
                problem = Copy.Screen.labelCouldnTRemoveThisServer // words: draft
            }
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isUnsupported = true
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }
}

// MARK: - Skill detail

/// Read-only preview, toggles, cues, and metadata for one discovered `SKILL.md` skill.
struct ToolSkillDetailScreen: View {
    let skillID: String
    var isOnTop = true
    var onBack: (() -> Void)?

    @EnvironmentObject private var appState: AppState
    @Environment(\.scenePhase) private var scenePhase

    @State private var skill: ToolSkill?
    @State private var isUnsupported = false
    @State private var problem: String?
    @State private var isSaving = false
    @State private var requestGate = ToolsRequestGate()

    private var isActive: Bool { scenePhase == .active && isOnTop }
    private var isReachable: Bool { appState.isConnected || appState.connectionIssue == nil }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Tools.title, isQuiet: true, onBack: onBack)
            if isUnsupported {
                ScreenPage {
                    NoteBox(text: Copy.Tools.updateMac)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                }
            } else if let issue = appState.connectionIssue, !appState.isConnected, skill == nil {
                OutOfReach(issue: issue)
            } else if let skill {
                detailPage(skill)
            } else if let problem {
                ScreenPage {
                    ProblemText(problem)
                        .padding(.horizontal, Space.side)
                        .padding(.top, 16)
                } bottom: {
                    Button(Copy.Tools.tryAgain) { Task { await load() } }
                        .buttonStyle(.pill(.filled))
                }
            } else {
                ScreenPage {
                    HStack(spacing: 10) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(Copy.Tools.looking).type(.small).foregroundStyle(HG.muted)
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Space.side)
                    .padding(.top, 16)
                }
            }
        }
        .screen()
        .task(id: "\(isActive)-\(appState.pairingGeneration)") {
            guard isActive else { return }
            await load()
        }
        .onChange(of: appState.pairingGeneration) { _, _ in
            requestGate.invalidate()
            skill = nil
            isUnsupported = false
            problem = nil
        }
    }

    private func detailPage(_ skill: ToolSkill) -> some View {
        let enabledBinding = Binding(
            get: { skill.enabled },
            set: { value in Task { await patch(ToolSkillUpdate(enabled: value)) } }
        )
        let hiddenBinding = Binding(
            get: { skill.isHidden },
            set: { value in Task { await patch(ToolSkillUpdate(isHidden: value)) } }
        )
        return ScreenPage {
            VStack(alignment: .leading, spacing: 0) {
                if let problem {
                    NoticeLine(text: problem, isProblem: true) { self.problem = nil }
                        .padding(.bottom, 12)
                }
                Text(skill.name)
                    .type(.headline)
                    .foregroundStyle(HG.ink)
                    .lineLimit(3)
                    .truncationMode(.tail)
                    .accessibilityAddTraits(.isHeader)
                if !skill.description.isEmpty {
                    Text(skill.description)
                        .type(.body)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 8)
                }

                if skill.hasUnseen {
                    NoteBox(text: Copy.Tools.skillUnseenWarning).padding(.top, 14)
                }
                if skill.isShadowed {
                    NoteBox(text: Copy.Tools.skillShadowed).padding(.top, 10)
                }

                VStack(spacing: 0) {
                    Toggle(isOn: enabledBinding) { RowText(title: Copy.Tools.enable) }
                        .toggleStyle(SwitchStyle())
                        .disabled(isSaving || !isReachable)
                        .padding(.vertical, 8)
                        .overlay(alignment: .top) { Rule() }
                    Toggle(isOn: hiddenBinding) { RowText(title: Copy.Tools.hide) }
                        .toggleStyle(SwitchStyle())
                        .disabled(isSaving || !isReachable)
                        .padding(.vertical, 8)
                        .overlay(alignment: .top) { Rule() }
                        .overlay(alignment: .bottom) { Rule() }
                }
                .padding(.top, 18)

                VStack(alignment: .leading, spacing: 6) {
                    detailLine(Copy.Screen.labelSource, value: skill.source.label, isMono: false) // words: draft
                    detailLine(Copy.Screen.labelScope, value: skill.scope == .project ? Copy.Screen.labelProject : (skill.scope == .global ? Copy.Screen.labelGlobal : Copy.Screen.labelOther), isMono: false) // words: draft
                    if !skill.path.isEmpty {
                        detailLine(Copy.Screen.labelPath, value: PathWords.short(skill.path), isMono: true) // words: draft
                    }
                    NoteBox(text: Copy.Tools.finishOnMac).padding(.top, 6)
                }
                .padding(.top, 18)

                if !skill.cues.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(Copy.Screen.labelCues) // words: draft
                        ForEach(skill.cues, id: \.self) { cue in
                            Text(cue.label).type(.small).foregroundStyle(HG.muted)
                        }
                    }
                    .padding(.top, 20)
                }

                if !skill.allowedTools.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(Copy.Screen.labelAllowedTools) // words: draft
                        Text(skill.allowedTools.joined(separator: ", "))
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                    .padding(.top, 20)
                }

                if !skill.scripts.isEmpty {
                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(Copy.Screen.labelScripts, trailing: CountWords.number(skill.scripts.count)) // words: draft
                        ForEach(skill.scripts, id: \.self) { script in
                            Text(script).type(.monoSmall).foregroundStyle(HG.ink)
                        }
                    }
                    .padding(.top, 20)
                }

                if let body = skill.body, !body.isEmpty {
                    VStack(alignment: .leading, spacing: 8) {
                        SectionLabel(Copy.Screen.labelSkillMd) // words: draft
                        if skill.bodyTruncated {
                            Text(Copy.Screen.labelOnlyTheFirstPartOfThisFile).type(.small).foregroundStyle(HG.muted) // words: draft
                        }
                        Text(body)
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                            .frame(maxWidth: .infinity, alignment: .leading)
                            .padding(.horizontal, 14)
                            .padding(.vertical, 12)
                            .codeSurface()
                            .accessibilityLabel(Copy.Screen.labelSkillMdPreview) // words: draft
                    }
                    .padding(.top, 20)
                }
            }
            .padding(.horizontal, Space.side)
            .padding(.top, 12)
            .opacity(!isReachable ? 0.6 : 1)
            .disabled(!isReachable)
        }
        .pullForNews { await load() }
    }

    private func detailLine(_ title: String, value: String, isMono: Bool) -> some View {
        HStack(alignment: .firstTextBaseline, spacing: 12) {
            Text(title).type(.small).foregroundStyle(HG.muted)
            Spacer(minLength: 8)
            Text(value)
                .type(isMono ? .monoSmall : .small)
                .foregroundStyle(HG.ink)
                .lineLimit(1)
                .truncationMode(.middle)
        }
        .padding(.vertical, 4)
        .overlay(alignment: .top) { Rule() }
    }

    private func load() async {
        guard let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        do {
            let fetched = try await client.fetchToolSkill(id: skillID)
            guard !Task.isCancelled,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            skill = fetched
            problem = nil
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            isUnsupported = true
        } catch {
            guard !Task.isCancelled,
                  !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func patch(_ update: ToolSkillUpdate) async {
        guard let previous = skill, !isSaving, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let token = requestGate.begin()
        if let enabled = update.enabled { skill?.enabled = enabled }
        if let isHidden = update.isHidden { skill?.isHidden = isHidden }
        isSaving = true
        problem = nil
        defer { isSaving = false }
        do {
            let updated = try await client.updateToolSkill(id: skillID, update)
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            skill = updated
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            skill = previous
            isUnsupported = true
        } catch {
            guard appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client,
                  requestGate.isCurrent(token) else { return }
            skill = previous
            guard !error.isCancellation else { return }
            problem = appState.message(for: error) ?? error.localizedDescription
        }
    }
}

// MARK: - Sheets

private struct AddToolServerSheet: View {
    let projects: [ProjectRow]
    let onCreated: (ToolServer) -> Void

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var name = ""
    @State private var url = ""
    @State private var scope: ToolScope = .global
    @State private var projectPath = ""
    @State private var authKind: ToolServer.AuthKind = .none
    @State private var headerName = "Authorization"
    @State private var isSaving = false
    @State private var errorText: String?

    private var cleanName: String { name.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var cleanURL: String { url.trimmingCharacters(in: .whitespacesAndNewlines) }
    private var isURLAllowed: Bool { ToolsCapabilities.isAllowedServerURL(cleanURL, on: .phone) }
    private var canSubmit: Bool {
        !isSaving && !cleanName.isEmpty && isURLAllowed
            && (scope != .project || !projectPath.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
            && (authKind != .header || !headerName.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Tools.addServer, onBack: { dismiss() })
            ScreenPage {
                VStack(alignment: .leading, spacing: 16) {
                    NoteBox(text: Copy.Tools.finishOnMac)

                    if let errorText { ProblemText(errorText) }

                    labeledField(Copy.Screen.labelName, text: $name, prompt: Copy.Screen.labelLinear, isMono: false) // words: draft
                    VStack(alignment: .leading, spacing: 4) {
                        labeledField(Copy.Screen.labelServerUrl, text: $url, prompt: "https://mcp.example.com/mcp", isMono: true) // words: draft
                            .keyboardType(.URL)
                        if !cleanURL.isEmpty, !isURLAllowed {
                            Text(Copy.Screen.labelOnlyRemoteHttpsAddressesCanBeAdded) // words: draft
                                .type(.label)
                                .foregroundStyle(HG.bad)
                                .fixedSize(horizontal: false, vertical: true)
                        }
                    }

                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(Copy.Screen.labelScope) // words: draft
                        SegmentRow(
                            label: Copy.Screen.labelScope, // words: draft
                            options: [ToolScope.global, .project],
                            selection: $scope
                        ) { $0 == .global ? Copy.Screen.labelGlobal : Copy.Screen.labelProject } // words: draft
                    }

                    if scope == .project {
                        if !projects.isEmpty {
                            VStack(alignment: .leading, spacing: 0) {
                                ForEach(Array(projects.enumerated()), id: \.element.id) { index, project in
                                    ChoiceRow(
                                        title: project.name,
                                        note: PathWords.short(project.path),
                                        isOn: projectPath == project.path,
                                        hasRule: index > 0
                                    ) { projectPath = project.path }
                                }
                            }
                        } else {
                            labeledField(Copy.Screen.labelProjectPath, text: $projectPath, prompt: "/path/to/project", isMono: true) // words: draft
                        }
                    }

                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(Copy.Screen.labelAuthentication) // words: draft
                        SegmentRow(
                            label: Copy.Screen.labelAuthentication, // words: draft
                            options: [ToolServer.AuthKind.none, .header, .oauth],
                            selection: $authKind
                        ) { kind in
                            switch kind {
                            case .none: return Copy.Screen.labelNone // words: draft
                            case .header: return Copy.Screen.labelHeaderKey // words: draft
                            case .oauth: return Copy.Screen.labelOauth // words: draft
                            case .env, .unknown: return Copy.Screen.labelOther // words: draft
                            }
                        }
                    }

                    if authKind == .header {
                        labeledField(Copy.Screen.labelHeaderName, text: $headerName, prompt: "Authorization", isMono: true) // words: draft
                    } else if authKind == .oauth {
                        Text(Copy.Tools.finishOnMac)
                            .type(.label)
                            .foregroundStyle(HG.muted)
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 12)
            } bottom: {
                Button(Copy.Tools.add) { Task { await submit() } }
                    .buttonStyle(.pill(.filled))
                    .disabled(!canSubmit)
            }
        }
        .screen()
    }

    private func labeledField(_ title: String, text: Binding<String>, prompt: String, isMono: Bool) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            SectionLabel(title)
            TextField("", text: text, prompt: Text(prompt).foregroundStyle(HG.dim))
                .type(isMono ? .monoSmall : .body)
                .foregroundStyle(HG.ink)
                .textInputAutocapitalization(.never)
                .autocorrectionDisabled()
                .frame(minHeight: 44)
                .overlay(alignment: .bottom) { Rule() }
        }
    }

    private func submit() async {
        guard canSubmit, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let chosenProjects: [String]? = scope == .project
            ? [projectPath.trimmingCharacters(in: .whitespacesAndNewlines)]
            : []
        let request = ToolServerCreate(
            name: cleanName,
            transport: .http,
            url: cleanURL,
            headerName: authKind == .header ? headerName.trimmingCharacters(in: .whitespacesAndNewlines) : nil,
            authKind: authKind,
            scope: scope,
            projects: chosenProjects
        )
        isSaving = true
        errorText = nil
        defer { isSaving = false }
        do {
            let created = try await client.createToolServer(request)
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            onCreated(created)
            dismiss()
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            errorText = Copy.Tools.updateMac
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            errorText = appState.message(for: error) ?? error.localizedDescription
        }
    }
}

private struct ToolsWebSheet: View {
    let web: ToolsWeb
    let onUpdated: (ToolsWeb) -> Void

    @EnvironmentObject private var appState: AppState
    @Environment(\.dismiss) private var dismiss

    @State private var provider: ToolsWeb.Provider
    @State private var customURL: String
    @State private var allowedText: String
    @State private var blockedText: String
    @State private var apiKey = ""
    @State private var hasSecret: Bool
    @State private var isSaving = false
    @State private var errorText: String?

    init(web: ToolsWeb, onUpdated: @escaping (ToolsWeb) -> Void) {
        self.web = web
        self.onUpdated = onUpdated
        _provider = State(initialValue: web.provider == .custom ? .custom : .duckDuckGo)
        _customURL = State(initialValue: web.customURL ?? "")
        _allowedText = State(initialValue: web.allowedDomains.joined(separator: ", "))
        _blockedText = State(initialValue: web.blockedDomains.joined(separator: ", "))
        _hasSecret = State(initialValue: web.hasSecret)
    }

    private var currentEdit: ToolsWebEdit {
        ToolsWebEdit(
            provider: provider,
            customURL: customURL,
            allowedDomains: parseDomains(allowedText),
            blockedDomains: parseDomains(blockedText)
        )
    }

    private var showsOriginWarning: Bool {
        currentEdit.showsOriginWarning(from: web, hasSecret: hasSecret)
    }

    private var isCustomURLValid: Bool {
        currentEdit.isCustomURLValid(from: web, on: .phone)
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Tools.webHeading, onBack: { dismiss() })
            ScreenPage {
                VStack(alignment: .leading, spacing: 16) {
                    if let errorText { ProblemText(errorText) }

                    VStack(alignment: .leading, spacing: 6) {
                        SectionLabel(Copy.Tools.provider)
                        SegmentRow(
                            label: Copy.Tools.provider,
                            options: [ToolsWeb.Provider.duckDuckGo, .custom],
                            selection: $provider
                        ) { $0 == .custom ? Copy.Tools.providerCustom : Copy.Tools.providerDuckDuckGo }
                    }

                    if provider == .custom {
                        VStack(alignment: .leading, spacing: 6) {
                            SectionLabel(Copy.Screen.labelCustomUrl) // words: draft
                            TextField("", text: $customURL, prompt: Text("https://search.example.com").foregroundStyle(HG.dim))
                                .type(.monoSmall)
                                .foregroundStyle(HG.ink)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .keyboardType(.URL)
                                .frame(minHeight: 44)
                                .overlay(alignment: .bottom) { Rule() }
                            if showsOriginWarning {
                                Text(Copy.Tools.originChangeWarning)
                                    .type(.label)
                                    .foregroundStyle(HG.bad)
                                    .fixedSize(horizontal: false, vertical: true)
                            }
                            if !isCustomURLValid {
                                Text(Copy.Screen.labelOnlyRemoteHttpsAddressesCanBeSet) // words: draft
                                    .type(.label)
                                    .foregroundStyle(HG.bad)
                                    .fixedSize(horizontal: false, vertical: true)
                            }

                            SectionLabel(Copy.Screen.labelApiKey) // words: draft
                                .padding(.top, 8)
                            Text(hasSecret ? Copy.Screen.labelKeySaved : Copy.Screen.labelNoKeySaved) // words: draft
                                .type(.label)
                                .foregroundStyle(HG.muted)
                            SecureField("", text: $apiKey, prompt: Text(Copy.Screen.labelSecretKey).foregroundStyle(HG.dim)) // words: draft
                                .type(.monoSmall)
                                .foregroundStyle(HG.ink)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .frame(minHeight: 44)
                                .overlay(alignment: .bottom) { Rule() }
                            HStack(spacing: 16) {
                                Button(Copy.Screen.labelSaveKey) { Task { await saveKey() } } // words: draft
                                    .buttonStyle(.quiet(HG.accentText, .small, alignment: .leading))
                                    .disabled(isSaving || apiKey.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                                if hasSecret {
                                    Button(Copy.Screen.labelClearKey) { Task { await clearKey() } } // words: draft
                                        .buttonStyle(.quiet(HG.bad, .small, alignment: .leading))
                                        .disabled(isSaving)
                                }
                            }
                        }
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        SectionLabel(Copy.Tools.allowedDomains)
                        TextField("", text: $allowedText, prompt: Text("docs.rs, swift.org").foregroundStyle(HG.dim))
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .frame(minHeight: 44)
                            .overlay(alignment: .bottom) { Rule() }
                    }

                    VStack(alignment: .leading, spacing: 4) {
                        SectionLabel(Copy.Tools.blockedDomains)
                        TextField("", text: $blockedText, prompt: Text("example.com").foregroundStyle(HG.dim))
                            .type(.monoSmall)
                            .foregroundStyle(HG.ink)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .frame(minHeight: 44)
                            .overlay(alignment: .bottom) { Rule() }
                    }
                }
                .padding(.horizontal, Space.side)
                .padding(.top, 12)
            } bottom: {
                Button(Copy.Tools.save) { Task { await save() } }
                    .buttonStyle(.pill(.filled))
                    .disabled(isSaving || !isCustomURLValid)
            }
        }
        .screen()
        .onDisappear { apiKey = "" }
    }

    private func parseDomains(_ raw: String) -> [String] {
        raw.split(whereSeparator: { $0 == "," || $0.isNewline || $0.isWhitespace })
            .map { String($0).trimmingCharacters(in: .whitespacesAndNewlines) }
            .filter { !$0.isEmpty }
    }

    private func save() async {
        let edit = currentEdit
        guard !isSaving, edit.isCustomURLValid(from: web, on: .phone), let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        let update = edit.makeUpdate(from: web)
        isSaving = true
        errorText = nil
        defer { isSaving = false }
        do {
            let updated = try await client.updateWeb(update)
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            onUpdated(updated)
            dismiss()
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            errorText = Copy.Tools.updateMac
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            errorText = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func saveKey() async {
        guard !isSaving, let client = appState.apiClient else { return }
        let cleanKey = apiKey.trimmingCharacters(in: .whitespacesAndNewlines)
        apiKey = ""
        guard !cleanKey.isEmpty else { return }
        let expectedGeneration = appState.pairingGeneration
        isSaving = true
        errorText = nil
        defer { isSaving = false }
        do {
            let answer = try await client.updateWebSecret(.save(cleanKey))
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            hasSecret = answer.hasSecret
            var copy = web
            copy.hasSecret = answer.hasSecret
            onUpdated(copy)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            errorText = Copy.Tools.updateMac
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            errorText = appState.message(for: error) ?? error.localizedDescription
        }
    }

    private func clearKey() async {
        guard !isSaving, let client = appState.apiClient else { return }
        let expectedGeneration = appState.pairingGeneration
        isSaving = true
        errorText = nil
        defer { isSaving = false }
        do {
            let answer = try await client.updateWebSecret(.clear)
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            hasSecret = answer.hasSecret
            var copy = web
            copy.hasSecret = answer.hasSecret
            onUpdated(copy)
        } catch let error as APIError where error.isMissingRoute {
            guard appState.pairingGeneration == expectedGeneration, appState.apiClient === client else { return }
            errorText = Copy.Tools.updateMac
        } catch {
            guard !error.isCancellation,
                  appState.pairingGeneration == expectedGeneration,
                  appState.apiClient === client else { return }
            errorText = appState.message(for: error) ?? error.localizedDescription
        }
    }
}
