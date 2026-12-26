import SwiftUI

/// View-independent labels and button visibility for one row in `ProjectActionsSection`.
struct ProjectActionRowWords: Equatable, Sendable {
    let title: String
    let command: String
    let detail: String?
    let showsOpenButton: Bool
    let primaryButtonTitle: String
    let isPrimaryDestructive: Bool
    let isPrimaryBusy: Bool

    init(
        action: ProjectAction,
        hasOpenURLHandler: Bool,
        isStarting: Bool = false,
        isStopping: Bool = false,
        needsForceStop: Bool = false
    ) {
        title = action.name
        command = action.command
        showsOpenButton = action.isRunning && action.safePreviewURL != nil && hasOpenURLHandler

        var parts: [String] = []
        if let previewURL = action.safePreviewURL {
            parts.append(previewURL.absoluteString)
        }
        if let running = action.running {
            if action.safePreviewURL == nil, !running.ports.isEmpty {
                let portList = running.ports.map(String.init).joined(separator: ", ")
                parts.append(running.ports.count == 1 ? Copy.Project.port(running.ports[0]) : Copy.Project.ports(portList))
            }
            if running.seconds > 0 {
                parts.append(Copy.Actions.running(DurationFormatter.short(seconds: Double(running.seconds))))
            }
        }
        if action.runOnCreate {
            parts.append(Copy.Actions.runsOnNewCopy)
        }
        if !action.isRunning, action.requiresTrustConfirmation() {
            parts.append(Copy.Actions.needsApproval)
        }
        detail = parts.isEmpty ? nil : parts.joined(separator: ", ")

        if action.isRunning {
            isPrimaryBusy = isStopping
            isPrimaryDestructive = needsForceStop
            primaryButtonTitle = isStopping
                ? Copy.Actions.stopping
                : (needsForceStop ? Copy.Project.forceStop : Copy.Actions.stop)
        } else {
            isPrimaryBusy = isStarting
            isPrimaryDestructive = false
            primaryButtonTitle = isStarting ? Copy.Actions.starting : Copy.Actions.run
        }
    }

    static func sourceTrailing(for response: ProjectActionsResponse) -> String? {
        if response.actions.isEmpty, response.source != .t3JSON {
            return nil
        }
        return response.sourceLabel
    }
}

/// Shared `Actions` section for `ProjectView` (Mac) and `ProjectScreen` (iPhone).
struct ProjectActionsSection: View {
    let response: ProjectActionsResponse
    var isReadOnly = false
    var startingIDs: Set<String> = []
    var stoppingIDs: Set<String> = []
    var forceStopIDs: Set<String> = []
    var actionNotices: [String: String] = [:]
    var problem: String?
    let onRun: (ProjectAction) -> Void
    let onStop: (ProjectAction, Bool) -> Void
    /// Supplied on Mac to open validated preview URLs; omitted on iPhone.
    var onOpenURL: ((URL) -> Void)?
    /// Supplied on Mac to open the action creation form; omitted on iPhone.
    var onAdd: (() -> Void)?
    var onRetry: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var query = ""

    private var filteredActions: [ProjectAction] {
        response.showsSearch ? response.filtered(query: query) : response.actions
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            sectionHeader
                .padding(.bottom, 6)

            if let problem, !problem.isEmpty {
                VStack(alignment: .leading, spacing: 6) {
                    WorkProblem(text: problem)
                    if let onRetry {
                        Button(Copy.Files.tryAgain, action: onRetry)
                            .plainButton()
                            .fixedSize()
                    }
                }
                .padding(.vertical, 6)
            }

            if !response.warnings.isEmpty {
                VStack(alignment: .leading, spacing: 4) {
                    ForEach(Array(response.warnings.enumerated()), id: \.offset) { _, warning in
                        Text(verbatim: warning)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(.bottom, 8)
            }

            if response.actions.isEmpty {
                emptyState
            } else {
                if response.showsSearch {
                    searchField
                        .padding(.bottom, 10)
                }
                if filteredActions.isEmpty {
                    Text(Copy.Actions.noMatches)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 8)
                } else {
                    ForEach(Array(filteredActions.enumerated()), id: \.element.id) { index, action in
                        actionRow(action, hasRule: index > 0)
                    }
                }
            }
            Rule()
        }
    }

    @ViewBuilder
    private var sectionHeader: some View {
        let trailing = ProjectActionRowWords.sourceTrailing(for: response)
        if let onAdd {
            let addButton = Button(Copy.Actions.add, action: onAdd)
                .plainButton()
                .disabled(isReadOnly)
                .fixedSize()

            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 0) {
                    SectionLabel(Copy.Actions.title, trailing: trailing)
                    addButton
                }
            } else {
                HStack(alignment: .firstTextBaseline, spacing: 12) {
                    SectionLabel(Copy.Actions.title, trailing: trailing)
                    addButton
                }
            }
        } else {
            SectionLabel(Copy.Actions.title, trailing: trailing)
        }
    }

    private var emptyState: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(Copy.Actions.empty)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            if let onAdd {
                Button(Copy.Actions.addTitle, action: onAdd)
                    .plainButton()
                    .disabled(isReadOnly)
                    .fixedSize()
            }
        }
        .padding(.vertical, 8)
    }

    private var searchField: some View {
        TextField(Copy.Actions.searchPlaceholder, text: $query)
            .textFieldStyle(.plain)
            .type(Sized.row)
            .foregroundStyle(HG.ink)
            .autocorrectionDisabled()
            #if os(iOS)
            .textInputAutocapitalization(.never)
            #endif
            .padding(.horizontal, 12)
            .padding(.vertical, Sized.fieldPadding)
            .codeSurface()
    }

    private func actionRow(_ action: ProjectAction, hasRule: Bool) -> some View {
        let isStarting = startingIDs.contains(action.id)
        let isStopping = stoppingIDs.contains(action.id)
        let needsForceStop = forceStopIDs.contains(action.id)
        let words = ProjectActionRowWords(
            action: action,
            hasOpenURLHandler: onOpenURL != nil,
            isStarting: isStarting,
            isStopping: isStopping,
            needsForceStop: needsForceStop
        )
        let notice = actionNotices[action.id]
        let buttons = actionButtons(action, words: words, needsForceStop: needsForceStop)

        return VStack(alignment: .leading, spacing: 0) {
            if typeSize.isAccessibilitySize {
                actionText(words)
                buttons
                    .padding(.bottom, notice == nil ? 8 : 2)
            } else {
                HStack(alignment: .center, spacing: 12) {
                    actionText(words)
                    buttons
                }
            }
            if let notice, !notice.isEmpty {
                Text(verbatim: notice)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.bottom, 8)
            }
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func actionText(_ words: ProjectActionRowWords) -> some View {
        let commandText = Text(verbatim: words.command)
            .type(Sized.mono)
            .foregroundStyle(HG.muted)
            .lineLimit(typeSize.isAccessibilitySize ? nil : 1)
            .truncationMode(.middle)
        let block = VStack(alignment: .leading, spacing: 2) {
            Text(verbatim: words.title)
                .type(Sized.strong)
                .foregroundStyle(HG.ink)
                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                .fixedSize(horizontal: false, vertical: true)
            if let detail = words.detail {
                Text(verbatim: detail)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                    .fixedSize(horizontal: false, vertical: true)
            }
            if !words.command.isEmpty {
                #if os(macOS)
                commandText.help(words.command)
                #else
                commandText
                #endif
            }
        }
        .multilineTextAlignment(.leading)
        .padding(.vertical, 8)
        .frame(maxWidth: .infinity, minHeight: Sized.lineHeight, alignment: .leading)
        .accessibilityElement(children: .combine)
        return block
    }

    @ViewBuilder
    private func actionButtons(
        _ action: ProjectAction,
        words: ProjectActionRowWords,
        needsForceStop: Bool
    ) -> some View {
        Flow(spacing: 12, lineSpacing: 0) {
            if words.showsOpenButton, let url = action.safePreviewURL, let onOpenURL {
                Button(Copy.Actions.open) {
                    onOpenURL(url)
                }
                .plainButton()
                .fixedSize()
            }
            Button(words.primaryButtonTitle) {
                if action.isRunning {
                    onStop(action, needsForceStop)
                } else {
                    onRun(action)
                }
            }
            .plainButton(words.isPrimaryDestructive ? HG.bad : HG.muted)
            .disabled(words.isPrimaryBusy || isReadOnly)
            .fixedSize()
        }
    }
}
