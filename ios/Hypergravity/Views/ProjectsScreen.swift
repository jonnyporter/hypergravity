import SwiftUI

struct MissingPhoneProject: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    let project: ProjectRow

    var body: some View {
        MissingProjectMenu(project: project, find: { navigator.open(.findProject) },
                           check: { await appState.refreshProjects() },
                           move: { await appState.organize(project, $0) })
            .frame(minHeight: 44)
    }
}

/// List of projects with sessions on the paired Mac.
struct ProjectsScreen: View {
    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var navigator: Navigator
    @EnvironmentObject private var first: FirstMessages
    @Environment(\.scenePhase) private var scenePhase

    @State private var showsArchived = false
    @State private var dismissedOfflineKey: String?

    private var isOnTop: Bool { navigator.path.last == .projects }
    private var offlineIssue: ConnectionIssue? { appState.isConnected ? nil : appState.connectionIssue }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Project.name)
            if let issue = offlineIssue, appState.projects.isEmpty {
                OutOfReach(issue: issue)
            } else {
                content
            }
        }
        .screen()
        .safeAreaInset(edge: .bottom) {
            if let entry = appState.listUndo.current {
                HStack {
                    Text(entry.summary)
                    Button(Copy.List.undo, .undo) { Task { await appState.undoLastListAction() } }
                        .keyboardShortcut("z", modifiers: .command)
                        .disabled(appState.listUndo.isUndoing)
                }.padding(12)
            } else if let message = appState.listUndo.completed {
                MoveReceipt(message: message)
            }
        }
        .task(id: scenePhase == .active && isOnTop) {
            guard scenePhase == .active, isOnTop else { return }
            if appState.isConnected {
                await appState.refreshProjects()
            } else {
                await appState.refreshLiveSilently()
            }
            while !Task.isCancelled {
                try? await Task.sleep(for: .milliseconds(3500))
                guard !Task.isCancelled else { return }
                await appState.refreshLiveSilently()
            }
        }
        .onChange(of: appState.isConnected) { _, isConnected in
            if isConnected { dismissedOfflineKey = nil }
        }
    }

    @ViewBuilder
    private func row(_ project: ProjectRow) -> some View {
        if project.missing {
            VStack(alignment: .leading, spacing: 0) {
                Text(verbatim: project.name).type(Sized.row)
                MissingPhoneProject(project: project)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.top, 10)
            .overlay(alignment: .top) { Rule() }
        } else {
            listed(project)
        }
    }

    private func listed(_ project: ProjectRow) -> some View {
        ProjectListRow(project: project, hasRule: true) {
            navigator.open(.project(project.path))
        }
        .projectMenu(path: project.missing ? nil : project.path, name: project.name, client: appState.apiClient) {
            ProjectMoveMenu(project: project) { await appState.organize(project, $0) }
        }
    }

    private var content: some View {
        VStack(spacing: 0) {
            if let issue = offlineIssue {
                OfflineProjectBanner(
                    issue: issue,
                    lastUpdated: appState.lastHeardAt,
                    isRetrying: appState.isRefreshing,
                    dismissedKey: $dismissedOfflineKey,
                    onRetry: {
                        dismissedOfflineKey = nil
                        Task { await appState.refreshAll() }
                    }
                )
            }
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if !appState.supportsProjects {
                        WorkHead(title: Copy.Project.updateMac)
                    } else if appState.projects.isEmpty {
                        VStack(alignment: .leading, spacing: 8) {
                            Text(Copy.Screen.labelNoProjectsYet) // words: draft
                                .type(Sized.row)
                                .foregroundStyle(HG.ink)
                            Text(Copy.Screen.howAProjectGetsHere)
                                .type(.small)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                            Button(Copy.Screen.labelNewSession, .new) { navigator.open(.newSession(first.open)) }
                                .buttonStyle(.pill(.filled, height: 48, fillsWidth: false))
                                .padding(.top, 8)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(.horizontal, Space.side)
                        .padding(.top, Sized.top)
                    } else {
                        VStack(alignment: .leading, spacing: 0) {
                            ForEach(appState.projects.filter { !$0.archived }) { project in row(project) }
                            let archived = appState.projects.filter { $0.archived }
                            if !archived.isEmpty {
                                DisclosureGroup(Copy.List.archivedProjects, isExpanded: $showsArchived) {
                                    ForEach(archived) { project in row(project) }
                                }
                                .padding(.vertical, 12)
                            }
                            Rule()
                        }
                        .padding(.horizontal, Space.side)
                        .padding(.top, 8)
                    }
                }
            }
            .pullForNews {
                dismissedOfflineKey = nil
                await appState.refreshAll()
            }
        }
    }
}

private struct ProjectListRow: View {
    @EnvironmentObject private var appState: AppState
    let project: ProjectRow
    let hasRule: Bool
    let onOpen: () -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        let note = Self.summary(for: project)
        let time = project.updatedAt.isEmpty ? "" : TimestampFormatter.short(project.updatedAt)

        Button(action: onOpen) {
            HStack(spacing: 14) {
                ProjectIcon(path: project.path, name: project.name, client: appState.apiClient)
                VStack(alignment: .leading, spacing: 2) {
                    RowText(title: project.name, note: note, isStrong: true)
                    if typeSize.isAccessibilitySize, !time.isEmpty {
                        Text(time)
                            .type(.monoSmall)
                            .foregroundStyle(HG.dim)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                if !typeSize.isAccessibilitySize, !time.isEmpty {
                    Text(time)
                        .type(.monoSmall)
                        .foregroundStyle(HG.dim)
                        .fixedSize()
                }
                Chevron().foregroundStyle(HG.dim)
            }
            .padding(.vertical, 8)
            .frame(minHeight: 62)
            .overlay(alignment: .top) { if hasRule { Rule() } }
            .contentShape(Rectangle())
        }
        .buttonStyle(.row)
        .accessibilityElement(children: .combine)
        .accessibilityAddTraits(.isButton)
    }

    private static func summary(for project: ProjectRow) -> String {
        var parts: [String] = []
        if project.needsYou > 0 { parts.append("\(Copy.List.needsYou): \(CountWords.number(project.needsYou))") }
        if project.ready > 0 { parts.append("\(Copy.List.ready): \(CountWords.number(project.ready))") }
        if project.working > 0 { parts.append("\(Copy.List.working): \(CountWords.number(project.working))") }
        if project.done > 0 { parts.append("\(Copy.List.done): \(CountWords.number(project.done))") }
        return parts.isEmpty ? PathWords.short(project.path) : parts.joined(separator: ", ")
    }
}
