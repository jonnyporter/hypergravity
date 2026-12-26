import Foundation
import SwiftUI

/// Pure presentation rules for the Mac pull request tab, named to avoid colliding with `RequestView`.
enum PullRequestPanelPolicy {
    static func hostName(for detail: PullRequestDetail?) -> String {
        detail?.request?.host?.displayName ?? Copy.Screen.labelGithub
    }

    static func stateSummary(for detail: PullRequestDetail) -> String {
        guard let request = detail.request else { return Copy.PullRequest.noPullRequest }
        let host = hostName(for: detail)
        let normalizedState = request.state.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        switch normalizedState {
        case "merged":
            return Copy.Screen.labelMergedOn("\(host)") // words: draft
        case "closed":
            return Copy.Screen.labelClosedOn("\(host)") // words: draft
        default:
            return Copy.Screen.labelOpenOn("\(host)", "\(request.statusSummary.lowercased())") // words: draft
        }
    }

    static func baseLine(for detail: PullRequestDetail) -> String {
        let branch = detail.base.flatMap { $0.isEmpty ? nil : $0 } ?? "main"
        let mergePart = (detail.autoMerge ? Copy.PullRequest.autoMergeOn : Copy.PullRequest.autoMergeOff).lowercased()
        return "\(Copy.PullRequest.intoBranch(branch)), \(mergePart)"
    }

    static func checkMark(for check: PullRequestCheck) -> StatusMark.Kind {
        if check.isFailed { return .failed }
        if check.isPassed { return .arrived }
        return .working
    }

    static func checkSummary(for check: PullRequestCheck) -> String {
        let state = (check.conclusion?.isEmpty == false ? check.conclusion : nil) ?? check.state
        if let workflow = check.workflowName, !workflow.isEmpty {
            return state.isEmpty ? workflow : "\(workflow), \(state)"
        }
        return state
    }

    static func threadHeader(_ thread: PullRequestThread) -> String {
        let time = thread.at.map { TimestampFormatter.short($0) }
        let who = [thread.author.isEmpty ? nil : thread.author, (time?.isEmpty == false) ? time : nil,
                   thread.outdated ? Copy.PullRequest.outdated : nil]
            .compactMap { $0 }
            .joined(separator: ", ")
        guard let path = thread.path, !path.isEmpty else { return who }
        let place = thread.line.map { "\(path):\($0)" } ?? path
        return who.isEmpty ? place : "\(who): \(place)"
    }

    static func normalizedTargetBranch(_ targetBranch: String) -> String {
        let trimmed = targetBranch.trimmingCharacters(in: .whitespacesAndNewlines)
        return trimmed.isEmpty ? "main" : trimmed
    }

    static func availableActions(for detail: PullRequestDetail, targetBranch: String = "main") -> [PullRequestAction] {
        guard let request = detail.request else { return [] }
        let normalized = request.state.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if normalized == "closed" { return [.reopen] }
        if normalized == "merged" { return [] }
        var actions: [PullRequestAction] = request.isDraft
            ? [.ready, .close]
            : [.merge, .squash, .autoMerge, .close]
        let target = normalizedTargetBranch(targetBranch)
        if let base = detail.base, !base.isEmpty, base != target {
            actions.append(.updateBase)
        }
        return actions
    }

    static func actionTitle(_ action: PullRequestAction, autoMerge: Bool, targetBranch: String = "main") -> String {
        switch action {
        case .merge: return Copy.PullRequest.merge
        case .squash: return Copy.PullRequest.squash
        case .autoMerge: return autoMerge ? Copy.PullRequest.disableAutoMerge : Copy.PullRequest.enableAutoMerge
        case .ready: return Copy.PullRequest.markReady
        case .close: return Copy.PullRequest.close
        case .reopen: return Copy.PullRequest.reopen
        case .updateBase: return Copy.PullRequest.retargetTo(targetBranch)
        case .reply: return Copy.PullRequest.postReply
        case .reviewers, .watch: return action.rawValue
        }
    }

    static func isPrimaryAction(_ action: PullRequestAction) -> Bool {
        action == .merge || action == .ready
    }

    static func hasValidHeadSHA(_ detail: PullRequestDetail?) -> Bool {
        let trimmed = detail?.headSHA?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        return !trimmed.isEmpty
    }

    static func showsFallbackOnly(isUnsupported: Bool, fallbackURL: URL?) -> Bool {
        isUnsupported && fallbackURL != nil
    }

    static func shouldOfferPushUpdate(detail: PullRequestDetail, hasUnpushed: Bool) -> Bool {
        hasUnpushed || detail.watchRounds >= 3
    }

    struct ConfirmPrompt: Equatable, Sendable {
        let title: String
        let note: String
        let button: String
    }

    static func requiresConfirmation(_ action: PullRequestAction) -> Bool {
        switch action {
        case .merge, .squash, .close: return true
        case .ready, .reopen, .autoMerge, .updateBase, .reply, .reviewers, .watch: return false
        }
    }

    static func confirmPrompt(for action: PullRequestAction, number: Int, headSHA: String?) -> ConfirmPrompt? {
        let trimmedSHA = headSHA?.trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let shortSHA = trimmedSHA.isEmpty ? nil : String(trimmedSHA.prefix(7))
        switch action {
        case .merge:
            return ConfirmPrompt(
                title: Copy.PullRequest.confirmMerge(number, sha: shortSHA),
                note: Copy.PullRequest.confirmNote,
                button: Copy.PullRequest.merge
            )
        case .squash:
            return ConfirmPrompt(
                title: Copy.PullRequest.confirmSquash(number, sha: shortSHA),
                note: Copy.PullRequest.confirmNote,
                button: Copy.PullRequest.squash
            )
        case .close:
            return ConfirmPrompt(
                title: Copy.PullRequest.confirmClose(number),
                note: Copy.PullRequest.confirmNote,
                button: Copy.PullRequest.close
            )
        case .ready, .reopen, .autoMerge, .updateBase, .reply, .reviewers, .watch:
            return nil
        }
    }
}

/// Pull request tab rendered inside `SidePanel` for a session.
struct PullRequestPanelView: View {
    private struct ConfirmingAction: Identifiable, Equatable {
        let id = UUID()
        let action: PullRequestAction
        let number: Int
        let headSHA: String
    }

    @Environment(\.dynamicTypeSize) private var typeSize

    let sessionID: String
    let work: Work?
    @ObservedObject var git: GitWork
    var targetBranch: String = "main"
    let isQuiet: Bool
    let isConnected: Bool
    let onOpenChanges: (String, Int?) -> Void
    let onOpenURL: (URL) -> Void

    @StateObject private var prWork: PullRequestWork
    @State private var confirmingAction: ConfirmingAction?

    init(
        sessionID: String,
        client: any PullRequestHelper,
        work: Work?,
        git: GitWork,
        targetBranch: String = "main",
        isQuiet: Bool,
        isConnected: Bool,
        onOpenChanges: @escaping (String, Int?) -> Void,
        onOpenURL: @escaping (URL) -> Void
    ) {
        self.sessionID = sessionID
        self.work = work
        self.git = git
        self.targetBranch = targetBranch
        self.isQuiet = isQuiet
        self.isConnected = isConnected
        self.onOpenChanges = onOpenChanges
        self.onOpenURL = onOpenURL
        _prWork = StateObject(wrappedValue: PullRequestWork(sessionID: sessionID, client: client))
    }

    private var resolvedTargetBranch: String {
        PullRequestPanelPolicy.normalizedTargetBranch(targetBranch)
    }

    private var fallbackURL: URL? {
        prWork.detail?.request?.safeURL
            ?? WorkSteps.safeRequestURL(in: work)
            ?? WorkSteps.safeHTTPSURL(git.state?.pullRequest?.url)
    }

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                content
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
        .task(id: sessionID) {
            async let loadPR: Void = prWork.load()
            if git.state == nil {
                await git.look()
            }
            await loadPR
        }
        .onChange(of: sessionID) { _, _ in
            confirmingAction = nil
        }
        .sheet(item: $confirmingAction) { confirm in
            if let prompt = PullRequestPanelPolicy.confirmPrompt(for: confirm.action, number: confirm.number, headSHA: confirm.headSHA) {
                PullRequestConfirmSheet(prompt: prompt, isDestructive: confirm.action == .close) {
                    confirmingAction = nil
                    Task { await prWork.perform(confirm.action, headSHA: confirm.headSHA) }
                }
            }
        }
    }

    @ViewBuilder
    private var content: some View {
        if prWork.isLoading && prWork.detail == nil {
            HStack(spacing: 10) {
                TurningArc(size: 14, lineWidth: 1.5)
                Text(Copy.PullRequest.loading)
                    .type(.macRow)
                    .foregroundStyle(HG.muted)
            }
        } else if PullRequestPanelPolicy.showsFallbackOnly(isUnsupported: prWork.isUnsupported, fallbackURL: fallbackURL),
                  let fallbackURL {
            fallbackOnly(url: fallbackURL, host: PullRequestPanelPolicy.hostName(for: prWork.detail))
        } else if let detail = prWork.detail, let request = detail.request {
            detailContent(detail, request: request)
        } else if let problem = prWork.problem {
            VStack(alignment: .leading, spacing: 10) {
                WorkProblem(text: problem)
                Flow(spacing: 12, lineSpacing: 6) {
                    Button(Copy.Changes.tryAgain) { Task { await prWork.load() } }
                        .buttonStyle(.macPill(isFilled: false, height: 28))
                    if let fallbackURL {
                        Button(Copy.PullRequest.openOn(PullRequestPanelPolicy.hostName(for: prWork.detail))) {
                            onOpenURL(fallbackURL)
                        }
                        .buttonStyle(.macQuiet(HG.accentText))
                    }
                }
            }
        } else if let fallbackURL {
            fallbackOnly(url: fallbackURL, host: PullRequestPanelPolicy.hostName(for: prWork.detail))
        } else {
            Text(Copy.PullRequest.noPullRequest)
                .type(.macRow)
                .foregroundStyle(HG.muted)
        }
    }

    private func fallbackOnly(url: URL, host: String) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            if let number = work?.request?.number ?? git.state?.pullRequest?.number {
                Text(Copy.PullRequest.tab(number))
                    .type(.macTitle)
                    .foregroundStyle(HG.ink)
                    .accessibilityAddTraits(.isHeader)
            }
            Button(Copy.PullRequest.openOn(host)) { onOpenURL(url) }
                .buttonStyle(.macPill(isFilled: !isQuiet))
        }
    }

    @ViewBuilder
    private func detailContent(_ detail: PullRequestDetail, request: PullRequestSummary) -> some View {
        VStack(alignment: .leading, spacing: 20) {
            header(detail, request: request)
            if let problem = prWork.problem {
                ProblemLine(text: problem) { prWork.problem = nil }
            }
            if let gitProblem = git.problem {
                ProblemLine(text: gitProblem) { git.problem = nil }
            }
            if work?.outsideRead.isEmpty == false {
                Text(Copy.Issues.taintedNote)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
            }
            checksSection(detail.checks)
            commentsSection(detail.threads)
            wakeSection(detail)
            actionsSection(detail)
        }
    }

    private func header(_ detail: PullRequestDetail, request: PullRequestSummary) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(verbatim: request.title.isEmpty ? Copy.PullRequest.tab(request.number) : request.title)
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .accessibilityAddTraits(.isHeader)
            Text(PullRequestPanelPolicy.stateSummary(for: detail))
                .type(.macRow)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            Text(PullRequestPanelPolicy.baseLine(for: detail))
                .type(.macNote)
                .foregroundStyle(HG.dim)
                .lineLimit(1)
                .truncationMode(.middle)
            if let url = request.safeURL {
                Button(Copy.PullRequest.openOn(PullRequestPanelPolicy.hostName(for: detail))) {
                    onOpenURL(url)
                }
                .buttonStyle(.macQuiet(HG.accentText))
            }
        }
    }

    private func checksSection(_ checks: [PullRequestCheck]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            MacLabel(Copy.PullRequest.checksHeading).padding(.bottom, 6)
            if checks.isEmpty {
                Text(Copy.PullRequest.noChecks)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
            } else {
                ForEach(Array(checks.enumerated()), id: \.element.id) { index, check in
                    let label = HStack(alignment: .firstTextBaseline, spacing: 10) {
                        StatusMark(kind: PullRequestPanelPolicy.checkMark(for: check), size: 12)
                            .alignmentGuide(.firstTextBaseline) { $0[.bottom] - 1.5 }
                        VStack(alignment: .leading, spacing: 1) {
                            Text(verbatim: check.name)
                                .type(.macRow)
                                .foregroundStyle(HG.ink)
                            let summary = PullRequestPanelPolicy.checkSummary(for: check)
                            if !summary.isEmpty {
                                Text(verbatim: summary)
                                    .type(.macNote)
                                    .foregroundStyle(check.isFailed ? HG.bad : HG.muted)
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    .padding(.vertical, 7)

                    Group {
                        if let url = check.safeURL {
                            Button { onOpenURL(url) } label: { label }
                                .buttonStyle(.row)
                        } else {
                            label
                        }
                    }
                    .overlay(alignment: .top) { if index > 0 { Rule() } }
                }
            }
            Rule()
        }
    }

    private func commentsSection(_ threads: [PullRequestThread]) -> some View {
        let unresolvedCount = threads.filter { !$0.resolved }.count
        let heading = unresolvedCount > 0
            ? Copy.PullRequest.commentsUnresolved(unresolvedCount)
            : Copy.PullRequest.commentsHeading
        return VStack(alignment: .leading, spacing: 0) {
            MacLabel(heading).padding(.bottom, 6)
            if threads.isEmpty {
                Text(Copy.PullRequest.noComments)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
                    .padding(.vertical, 8)
                    .overlay(alignment: .top) { Rule() }
            } else {
                ForEach(Array(threads.enumerated()), id: \.element.id) { index, thread in
                    threadRow(thread, hasRule: index > 0)
                }
            }
            Rule()
        }
    }

    private func threadRow(_ thread: PullRequestThread, hasRule: Bool) -> some View {
        let draftBinding = Binding<String>(
            get: { prWork.replyDrafts[thread.id] ?? "" },
            set: { prWork.replyDrafts[thread.id] = $0 }
        )
        let trimmed = (prWork.replyDrafts[thread.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        return VStack(alignment: .leading, spacing: 8) {
            let header = PullRequestPanelPolicy.threadHeader(thread)
            if let path = thread.path, !path.isEmpty {
                Button { onOpenChanges(path, thread.currentLine) } label: {
                    Text(verbatim: header)
                        .type(.macMonoSmall)
                        .foregroundStyle(HG.muted)
                        .lineLimit(1)
                        .truncationMode(.head)
                        .help(path)
                }
                .buttonStyle(.row)
            } else if !header.isEmpty {
                Text(verbatim: header)
                    .type(.macNote)
                    .foregroundStyle(HG.muted)
            }
            Text(verbatim: thread.body)
                .type(.macRow)
                .foregroundStyle(thread.resolved ? HG.muted : HG.ink)
                .fixedSize(horizontal: false, vertical: true)

            if !thread.resolved {
                TextField("", text: draftBinding, prompt: Text(Copy.PullRequest.replyPlaceholder).foregroundStyle(HG.dim), axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...5)
                    .type(.macRow)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 10)
                    .padding(.vertical, 7)
                    .overlay { RoundedRectangle(cornerRadius: 8).strokeBorder(HG.dim, lineWidth: 1) }
                    .disabled(prWork.isSending)
                    .accessibilityLabel(Copy.PullRequest.replyPlaceholder)
                Button(Copy.PullRequest.postReply) {
                    Task { await prWork.postReply(threadID: thread.id) }
                }
                .buttonStyle(.macQuiet(HG.accentText))
                .disabled(!isConnected || prWork.isSending || trimmed.isEmpty)
            }
        }
        .padding(.vertical, 10)
        .opacity(isConnected ? 1 : 0.6)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func wakeSection(_ detail: PullRequestDetail) -> some View {
        let note = detail.watchRounds >= 3
            ? "\(Copy.PullRequest.wakeNote) \(Copy.PullRequest.watchLimit)"
            : "\(Copy.PullRequest.wakeNote) \(Copy.PullRequest.localEditsOnly)"
        return VStack(alignment: .leading, spacing: 6) {
            SwitchRow(
                title: Copy.PullRequest.wakeToggle,
                note: note,
                hasRule: true,
                isOn: Binding(
                    get: { detail.watchAutoFix },
                    set: { enabled in Task { await prWork.setWatch(enabled) } }
                )
            )
            .disabled(!isConnected || prWork.isSending)

            if PullRequestPanelPolicy.shouldOfferPushUpdate(detail: detail, hasUnpushed: git.state?.unpushedWords != nil) {
                Button(git.step == .push ? Copy.Screen.labelPushing : Copy.PullRequest.pushUpdate) {
                    Task { await git.push() }
                }
                .buttonStyle(.macQuiet(HG.accentText))
                .disabled(!isConnected || git.isBusy || prWork.isSending)
            }
            Rule()
        }
    }

    private func actionsSection(_ detail: PullRequestDetail) -> some View {
        let target = resolvedTargetBranch
        let actions = PullRequestPanelPolicy.availableActions(for: detail, targetBranch: target)
        let hasHead = PullRequestPanelPolicy.hasValidHeadSHA(detail)
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 8))
            : AnyLayout(Flow(spacing: 10, lineSpacing: 8))
        return layout {
            ForEach(actions, id: \.self) { action in
                let isPrimary = PullRequestPanelPolicy.isPrimaryAction(action) && !isQuiet
                Button(PullRequestPanelPolicy.actionTitle(action, autoMerge: detail.autoMerge, targetBranch: target)) {
                    if PullRequestPanelPolicy.requiresConfirmation(action) {
                        let sha = (detail.headSHA ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
                        guard !sha.isEmpty else {
                            prWork.problem = Copy.Row.changedMeanwhile
                            return
                        }
                        confirmingAction = ConfirmingAction(
                            action: action,
                            number: detail.request?.number ?? work?.request?.number ?? 0,
                            headSHA: sha
                        )
                        return
                    }
                    Task {
                        if action == .autoMerge {
                            await prWork.setAutoMerge(!detail.autoMerge)
                        } else if action == .updateBase {
                            await prWork.perform(.updateBase, base: target)
                        } else {
                            await prWork.perform(action)
                        }
                    }
                }
                .buttonStyle(.macPill(isFilled: isPrimary, height: 30))
                .disabled(!isConnected || prWork.isSending || !hasHead)
            }
        }
    }
}

private struct PullRequestConfirmSheet: View {
    @Environment(\.dismiss) private var dismiss

    let prompt: PullRequestPanelPolicy.ConfirmPrompt
    let isDestructive: Bool
    let onConfirm: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 0) {
            AskText(title: prompt.title, text: prompt.note)
            HStack(spacing: 10) {
                Spacer()
                Button(Copy.Git.notNow) { dismiss() }
                    .buttonStyle(.macPill(isFilled: false))
                    .keyboardShortcut(.cancelAction)
                Button(prompt.button, action: onConfirm)
                    .buttonStyle(.macPill(removes: isDestructive))
                    .keyboardShortcut(.defaultAction)
            }
            .padding(.top, 22)
        }
        .padding(26)
        .frame(width: 420, alignment: .leading)
        .background(HG.raised)
        .preferredColorScheme(.dark)
        .tint(HG.accent)
    }
}
