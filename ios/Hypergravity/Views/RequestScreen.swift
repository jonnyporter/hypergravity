import SwiftUI

/// Full screen for one session's pull request, wrapping `RequestScreenContent`.
struct RequestScreen: View {
    @ObservedObject var chat: ChatModel
    var onOpenCommit: (() -> Void)?

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator

    var body: some View {
        let number = chat.work?.request?.number
        VStack(spacing: 0) {
            ScreenHead(title: number.map(Copy.PullRequest.tab) ?? Copy.PullRequest.heading, isQuiet: true)
            RequestScreenContent(
                chat: chat,
                fallbackRequest: chat.work?.request,
                projectPath: ProjectWork.projectPath(of: chat.session),
                onOpenFile: { path, line in navigator.open(.chatFile(chat, path: path, line: line)) },
                onOpenMessage: { sessionID, messageID in navigator.openSession(id: sessionID, messageID: messageID, in: appState, tipJar: tipJar) },
                onOpenCommit: onOpenCommit
            )
        }
        .screen()
    }
}

/// Reusable PR detail body mounted in `RequestScreen`, `WorkScreen`, and `CommitScreen`.
struct RequestScreenContent: View {
    @ObservedObject var chat: ChatModel
    let fallbackRequest: Work.Request?
    let projectPath: String
    var isQuiet = false
    var showsSocketNotice = true
    var onOpenFile: ((String, Int?) -> Void)?
    var onOpenMessage: ((String, String) -> Void)?
    var onOpenCommit: (() -> Void)?

    @StateObject private var pr: PullRequestWork
    @Environment(\.openURL) private var openURL
    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var showsResolved = false
    @State private var showsPage = false

    init(
        chat: ChatModel,
        fallbackRequest: Work.Request?,
        projectPath: String,
        isQuiet: Bool = false,
        showsSocketNotice: Bool = true,
        onOpenFile: ((String, Int?) -> Void)? = nil,
        onOpenMessage: ((String, String) -> Void)? = nil,
        onOpenCommit: (() -> Void)? = nil
    ) {
        self.chat = chat
        self.fallbackRequest = fallbackRequest
        self.projectPath = projectPath
        self.isQuiet = isQuiet
        self.showsSocketNotice = showsSocketNotice
        self.onOpenFile = onOpenFile
        self.onOpenMessage = onOpenMessage
        self.onOpenCommit = onOpenCommit
        _pr = StateObject(wrappedValue: PullRequestWork(sessionID: chat.session.id, client: chat.client))
    }

    private var hostName: String {
        pr.detail?.request?.host?.displayName ?? HostKind.github.displayName
    }

    private var trimmedHeadSHA: String? {
        guard let sha = pr.detail?.headSHA?.trimmingCharacters(in: .whitespacesAndNewlines), !sha.isEmpty else {
            return nil
        }
        return sha
    }

    private var hasHeadSHA: Bool { trimmedHeadSHA != nil }
    private var targetBranch: String { chat.work?.main?.branch ?? "main" }

    var body: some View {
        WorkPage {
            VStack(alignment: .leading, spacing: 0) {
                if showsSocketNotice, let notice = chat.socket.notice {
                    NoticeLine(text: notice.text, isProblem: notice.isProblem) { chat.socket.putAwayNotice() }
                        .padding(.horizontal, Sized.side)
                        .padding(.top, Sized.top)
                }

                if !chat.isInReach {
                    Text(Copy.Project.offlineNote)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.horizontal, Sized.side)
                        .padding(.top, Sized.top)
                }

                if let approval = chat.need?.approval, approval.isHook {
                    HookApprovalRow(
                        approval: approval,
                        work: chat.work,
                        isSending: chat.running != nil,
                        isInReach: chat.isInReach,
                        onStep: { action in
                            Task { await chat.steps.run(action, work: chat.work, approval: approval) }
                        }
                    )
                    .padding(.horizontal, Sized.side)
                    .padding(.top, Sized.top)
                }

                if pr.isUnsupported {
                    unsupportedState
                } else if let detail = pr.detail, detail.request == nil {
                    unsupportedState
                } else if let detail = pr.detail {
                    loadedState(detail)
                } else if pr.isLoading {
                    loadingState
                } else if let problem = pr.problem {
                    errorState(problem)
                } else {
                    loadingState
                }
            }
        } foot: {
            footer
        }
        .pullForNews { await pr.load() }
        .task { await pr.load() }
        .fullScreenCover(isPresented: $showsPage) {
            RequestPageScreen(sessionID: chat.session.id, title: pageTitle, client: chat.client)
        }
    }

    private var pageTitle: String {
        let title = pr.detail?.displayRequest?.title ?? ""
        return title.isEmpty ? chat.session.title : title
    }

    private func beginConfirm(_ kind: PullRequestAction) {
        guard let sha = trimmedHeadSHA else {
            pr.problem = Copy.Row.changedMeanwhile
            return
        }
        Task { await pr.perform(kind, headSHA: sha) }
    }

    private var loadingState: some View {
        HStack(spacing: 12) {
            TurningArc(size: 16, lineWidth: 1.8)
            Text(Copy.PullRequest.checking)
                .type(Sized.row)
                .foregroundStyle(HG.muted)
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, Sized.top)
        .accessibilityElement(children: .combine)
    }

    private var unsupportedState: some View {
        VStack(alignment: .leading, spacing: 12) {
            let number = fallbackRequest?.number
            WorkHead(
                title: number.map(Copy.PullRequest.tab) ?? Copy.PullRequest.heading,
                note: Copy.PullRequest.noDetails
            )
            if let url = WorkSteps.safeHTTPSURL(fallbackRequest?.url) {
                Button(Copy.PullRequest.openOn(hostName), .outside) { openURL(url) }
                    .plainButton(HG.accentText, isStrong: true)
                    .padding(.horizontal, Sized.side)
            }
        }
    }

    private func errorState(_ problem: String) -> some View {
        VStack(alignment: .leading, spacing: 12) {
            WorkHead(title: fallbackRequest.map { Copy.PullRequest.tab($0.number) } ?? Copy.PullRequest.heading)
            WorkProblem(text: problem)
                .padding(.horizontal, Sized.side)
            HStack(spacing: 16) {
                Button(Copy.Files.tryAgain) { Task { await pr.load() } }
                    .mainButton(isFilled: false, size: .small)
                if let url = WorkSteps.safeHTTPSURL(fallbackRequest?.url) {
                    Button(Copy.PullRequest.openOn(hostName), .outside) { openURL(url) }
                        .plainButton(HG.accentText, isStrong: true)
                }
            }
            .padding(.horizontal, Sized.side)
        }
    }

    private func loadedState(_ detail: PullRequestDetail) -> some View {
        let req = detail.displayRequest
        let number = req?.number ?? fallbackRequest?.number ?? 0
        let heading = (req?.title.isEmpty == false ? req?.title : nil) ?? Copy.PullRequest.tab(number)
        let summaryParts = [
            req?.statusSummary,
            detail.base.map { Copy.Screen.labelInto("\($0)") },
            detail.autoMerge ? Copy.PullRequest.autoMergeOn : Copy.PullRequest.autoMergeOff,
        ].compactMap { $0 }.filter { !$0.isEmpty }
        let failedCount = req?.failed ?? detail.checks.filter(\.isFailed).count
        let unresolvedCount = req?.unresolvedComments ?? detail.unresolvedThreads.count

        return VStack(alignment: .leading, spacing: 0) {
            WorkHead(title: heading, note: summaryParts.joined(separator: ", "))

            Button(Copy.PullRequest.openPage, .changes) { showsPage = true }
                .mainButton(isFilled: false, size: .small)
                .padding(.horizontal, Sized.side)
                .padding(.top, 12)

            if failedCount > 0 || unresolvedCount > 0 {
                VStack(alignment: .leading, spacing: 4) {
                    if failedCount > 0 {
                        Text(Copy.PullRequest.checksFailed(failedCount, number: number))
                            .foregroundStyle(HG.bad)
                    }
                    if unresolvedCount > 0 {
                        Text(Copy.PullRequest.unresolvedComments(unresolvedCount, number: number))
                            .foregroundStyle(HG.muted)
                    }
                }
                .type(Sized.note)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.horizontal, Sized.side)
                .padding(.top, 8)
            }

            if let problem = pr.problem {
                WorkProblem(text: problem)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 12)
            }

            if !detail.checks.isEmpty {
                checksSection(detail.checks)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 24)
            }

            if !detail.threads.isEmpty {
                threadsSection(detail.threads)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 24)
            }

            if !detail.reviewers.isEmpty {
                reviewersSection(detail.reviewers)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 24)
            }

            if detail.isOpen {
                wakeSection(detail)
                    .padding(.horizontal, Sized.side)
                    .padding(.top, 24)
            }
        }
    }

    private func checksSection(_ checks: [PullRequestCheck]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.Checks.name)
                .padding(.bottom, 6)
            ForEach(Array(checks.enumerated()), id: \.element.id) { index, check in
                let mark: StatusMark.Kind = check.isFailed ? .failed : (check.isPassed ? .arrived : .working)
                let note = [check.workflowName, check.conclusion ?? check.state]
                    .compactMap { $0 }
                    .filter { !$0.isEmpty }
                    .joined(separator: ", ")
                let row = WorkLine(
                    mark: mark,
                    title: check.name,
                    note: note.isEmpty ? nil : note,
                    hasRule: index > 0
                )
                if let url = check.safeURL {
                    Button { openURL(url) } label: { row }
                        .buttonStyle(.row)
                } else {
                    row
                }
            }
            Rule()
        }
    }

    private func threadsSection(_ threads: [PullRequestThread]) -> some View {
        let unresolved = threads.filter { !$0.resolved }
        let resolved = threads.filter(\.resolved)
        return VStack(alignment: .leading, spacing: 0) {
            SectionLabel(Copy.PullRequest.commentsHeading(unresolved.count))
                .padding(.bottom, 6)
            ForEach(Array(unresolved.enumerated()), id: \.element.id) { index, thread in
                threadRow(thread, hasRule: index > 0, isResolved: false)
            }
            if !resolved.isEmpty {
                if showsResolved {
                    ForEach(Array(resolved.enumerated()), id: \.element.id) { index, thread in
                        threadRow(thread, hasRule: !unresolved.isEmpty || index > 0, isResolved: true)
                    }
                }
                Button(showsResolved ? Copy.List.fewer : Copy.List.all(threads.count)) {
                    showsResolved.toggle()
                }
                .plainButton()
                .frame(maxWidth: .infinity, minHeight: 44, alignment: .leading)
                .overlay(alignment: .top) { if !unresolved.isEmpty || showsResolved { Rule() } }
            }
            Rule()
        }
    }

    private func threadRow(_ thread: PullRequestThread, hasRule: Bool, isResolved: Bool) -> some View {
        let time = thread.at.flatMap { raw -> String? in
            let text = TimestampFormatter.short(raw)
            return text.isEmpty ? nil : text
        }
        let meta = [thread.author, time, isResolved ? Copy.PullRequest.resolved : nil,
                    thread.outdated ? Copy.PullRequest.outdated : nil]
            .compactMap { $0 }
            .filter { !$0.isEmpty }
            .joined(separator: ", ")
        let draftBinding = Binding<String>(
            get: { pr.replyDrafts[thread.id] ?? "" },
            set: { pr.replyDrafts[thread.id] = $0 }
        )
        let hasDraft = !(pr.replyDrafts[thread.id] ?? "").trimmingCharacters(in: .whitespacesAndNewlines).isEmpty

        return VStack(alignment: .leading, spacing: 8) {
            if !meta.isEmpty {
                Text(verbatim: meta)
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
            }
            if let path = thread.path, !path.isEmpty {
                let place = Copy.Main.place(path, line: thread.line)
                let label = Text(verbatim: place)
                    .type(.monoSmall)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .accessibilityLabel(place)
                Group {
                    if let onOpenFile {
                        Button { onOpenFile(path, thread.currentLine) } label: { label }
                            .buttonStyle(.row)
                    } else {
                        label
                    }
                }
                .whyLineLongPress(
                    path: projectPath,
                    file: path,
                    line: thread.currentLine ?? 0,
                    sessionID: chat.session.id,
                    client: chat.client,
                    isEnabled: (thread.currentLine ?? 0) > 0,
                    onOpenMessage: onOpenMessage
                )
            }
            Text(verbatim: thread.body)
                .type(Sized.row)
                .foregroundStyle(isResolved ? HG.muted : HG.ink)
                .fixedSize(horizontal: false, vertical: true)
            if !isResolved {
                TextField(Copy.PullRequest.replyPlaceholder, text: draftBinding, axis: .vertical)
                    .textFieldStyle(.plain)
                    .lineLimit(1...5)
                    .type(Sized.row)
                    .foregroundStyle(HG.ink)
                    .padding(.horizontal, 12)
                    .padding(.vertical, Sized.fieldPadding)
                    .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(HG.dim, lineWidth: 1) }
                    .disabled(!chat.isInReach || pr.isSending)
                    .accessibilityLabel(Copy.PullRequest.replyPlaceholder)
                Button(pr.isSending ? Copy.PullRequest.posting : Copy.PullRequest.postReply) {
                    Task { await pr.postReply(threadID: thread.id) }
                }
                .plainButton(HG.accentText, isStrong: true)
                .disabled(!chat.isInReach || pr.isSending || !hasDraft)
            }
        }
        .padding(.vertical, 12)
        .frame(maxWidth: .infinity, alignment: .leading)
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }

    private func reviewersSection(_ reviewers: [String]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            SectionLabel(Copy.PullRequest.reviewers)
            Text(verbatim: reviewers.joined(separator: ", "))
                .type(Sized.row)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
        }
    }

    private func wakeSection(_ detail: PullRequestDetail) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Rule()
            Toggle(isOn: Binding(
                get: { detail.watchAutoFix },
                set: { enabled in Task { await pr.setWatch(enabled) } }
            )) {
                RowText(title: Copy.PullRequest.wakeToggle, note: Copy.PullRequest.wakeNote)
            }
            .toggleStyle(SwitchStyle())
            .disabled(!chat.isInReach || pr.isSending)
            .padding(.vertical, 8)
            Text(detail.watchStopped ? Copy.PullRequest.watchStopped : Copy.PullRequest.localEditsOnly)
                .type(Sized.note)
                .foregroundStyle(HG.muted)
                .fixedSize(horizontal: false, vertical: true)
            if detail.watchStopped {
                Button(Copy.Row.goOn) { Task { await pr.setWatch(true) } }
                    .plainButton(HG.accentText, isStrong: true)
                    .disabled(!chat.isInReach || pr.isSending)
            }
        }
    }

    @ViewBuilder
    private var footer: some View {
        let showsHook = chat.need?.approval?.isHook == true
        if let detail = pr.detail, detail.request != nil, !pr.isUnsupported {
            let state = detail.request?.state.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() ?? "open"
            let isClosed = state == "closed"
            let isDraft = detail.request?.isDraft == true
            let canMutateHead = chat.isInReach && !pr.isSending && hasHeadSHA
            let needsRetarget = detail.base.map { !$0.isEmpty && $0 != targetBranch } ?? false

            VStack(alignment: .leading, spacing: 10) {
                if isClosed || detail.isOpen {
                    WorkButtons {
                        secondaryActions(
                            detail: detail,
                            isClosed: isClosed,
                            isDraft: isDraft,
                            needsRetarget: needsRetarget,
                            canMutateHead: canMutateHead
                        )
                    } main: {
                        if isClosed {
                            Button(Copy.PullRequest.reopen) {
                                let sha = trimmedHeadSHA
                                Task { await pr.perform(.reopen, headSHA: sha) }
                            }
                            .mainButton(isFilled: !isQuiet && !showsHook)
                            .disabled(!canMutateHead)
                        } else if isDraft {
                            Button(Copy.PullRequest.markReady) {
                                let sha = trimmedHeadSHA
                                Task { await pr.perform(.ready, headSHA: sha) }
                            }
                            .mainButton(isFilled: !isQuiet && !showsHook)
                            .disabled(!canMutateHead)
                        } else {
                            Button(Copy.PullRequest.merge) { beginConfirm(.merge) }
                                .mainButton(isFilled: !isQuiet && !showsHook && detail.recommendsMerge)
                                .disabled(!canMutateHead)
                        }
                    }
                }
                if let url = detail.request?.safeURL ?? WorkSteps.safeHTTPSURL(fallbackRequest?.url) {
                    Button(Copy.PullRequest.openOn(hostName), .outside) { openURL(url) }
                        .plainButton(HG.accentText, isStrong: true)
                }
            }
        }
    }

    @ViewBuilder
    private func secondaryActions(
        detail: PullRequestDetail,
        isClosed: Bool,
        isDraft: Bool,
        needsRetarget: Bool,
        canMutateHead: Bool
    ) -> some View {
        let layout = typeSize.isAccessibilitySize
            ? AnyLayout(VStackLayout(alignment: .leading, spacing: 0))
            : AnyLayout(Flow(spacing: 16, lineSpacing: 0))
        layout {
            if !isClosed && !isDraft {
                Button(Copy.PullRequest.squash) { beginConfirm(.squash) }
                    .disabled(!canMutateHead)
                Button(detail.autoMerge ? Copy.PullRequest.disableAutoMerge : Copy.PullRequest.enableAutoMerge) {
                    let sha = trimmedHeadSHA
                    let nextEnabled = !detail.autoMerge
                    Task { await pr.perform(.autoMerge, headSHA: sha, enabled: nextEnabled) }
                }
                .disabled(!canMutateHead)
            }
            if !isClosed && needsRetarget {
                Button(Copy.PullRequest.retargetTo(targetBranch)) {
                    let sha = trimmedHeadSHA
                    let branch = targetBranch
                    Task { await pr.perform(.updateBase, headSHA: sha, base: branch) }
                }
                .disabled(!canMutateHead)
            }
            if let onOpenCommit {
                Button(Copy.PullRequest.pushUpdate, action: onOpenCommit)
            }
            if !isClosed {
                Button { beginConfirm(.close) } label: {
                    Text(Copy.PullRequest.close).foregroundStyle(HG.bad)
                }
                .disabled(!canMutateHead)
            }
        }
    }
}

/// Project pull requests list ready to mount in `ProjectScreen` (pending p2-6).
struct ProjectPullRequestsSection: View {
    @ObservedObject var model: ProjectMergeModel
    let isConnected: Bool
    @State private var requestFilter = ""
    let onOpenRequest: (Int) -> Void

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        if model.supportsRequests {
            VStack(alignment: .leading, spacing: 0) {
                SectionLabel(Copy.PullRequest.heading)
                    .padding(.bottom, 8)

                SegmentRow(
                    label: Copy.PullRequest.heading,
                    options: RequestView.allCases,
                    selection: Binding(
                        get: { model.requestsView },
                        set: { next in Task { await model.selectRequestsView(next) } }
                    )
                ) { $0.title }
                .padding(.bottom, 8)
                .disabled(!isConnected)

                if let saved = model.snapshot?.savedViews {
                    SavedViews(saved: saved, scope: model.requestsView, query: $requestFilter, select: { scope in
                        Task { await model.selectRequestsView(scope) }
                    }, edit: { change in
                        Task { await model.editView(change) }
                    })
                    .disabled(!isConnected || model.isSavingRules)
                }
                if let host = model.snapshot?.host, !host.signedIn, let kind = host.kind {
                    Text.marked(
                        host.signInNote(kind),
                        code: Sized.mono,
                        HG.muted
                    )
                    .type(Sized.note)
                    .foregroundStyle(HG.muted)
                    .fixedSize(horizontal: false, vertical: true)
                    .padding(.vertical, 8)
                    Button(Copy.Files.tryAgain) { Task { await model.loadRequests(reset: true) } }
                        .plainButton(HG.accentText, isStrong: true)
                        .disabled(!isConnected)
                } else if model.isLoadingRequests && model.requests.isEmpty {
                    HStack(spacing: 10) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(Copy.PullRequest.checking)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    .padding(.vertical, 10)
                    .accessibilityElement(children: .combine)
                } else if let problem = model.requestsProblem {
                    WorkProblem(text: problem)
                        .padding(.vertical, 8)
                    Button(Copy.Files.tryAgain) { Task { await model.loadRequests(reset: true) } }
                        .plainButton(HG.accentText, isStrong: true)
                        .disabled(!isConnected)
                } else if model.requests.isEmpty {
                    Text(Copy.PullRequest.empty)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 10)
                } else {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(model.requests.filter { SavedView.matches($0, requestFilter) }.enumerated()), id: \.element.id) { index, request in
                            Button { onOpenRequest(request.number) } label: {
                                LinkRowLabel(
                                    title: Copy.Phrase.requestTitle("\(Copy.PullRequest.tab(request.number))", "\(request.title)"),
                                    note: request.statusSummary,
                                    hasRule: index > 0
                                )
                                .lineLimit(typeSize.isAccessibilitySize ? nil : 2)
                            }
                            .buttonStyle(.row)
                            .disabled(!isConnected)
                        }
                    }
                    if model.requestsHasMore {
                        Button(model.isLoadingRequests ? Copy.PullRequest.checking : Copy.PullRequest.showMore) {
                            Task { await model.loadRequests(reset: false) }
                        }
                        .plainButton()
                        .disabled(!isConnected || model.isLoadingRequests)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
                Rule()
            }
        }
    }
}

/// Project issues list ready to mount in `ProjectScreen` (pending p2-6).
struct ProjectIssuesSection: View {
    @ObservedObject var model: ProjectMergeModel
    let isConnected: Bool
    /// Creates a draft session linked to the issue without sending any prompt automatically.
    var onStartIssue: ((ProjectIssue) -> Void)? = nil

    @Environment(\.dynamicTypeSize) private var typeSize

    var body: some View {
        if model.supportsIssues {
            VStack(alignment: .leading, spacing: 0) {
                SectionLabel(Copy.Issues.heading)
                    .padding(.bottom, 8)

                if let saved = model.snapshot?.savedViews {
                    SavedViews(saved: saved, scope: nil, query: $model.issueQuery, edit: { change in
                        Task { await model.editView(change) }
                    })
                    .disabled(!isConnected || model.isSavingRules)
                }
                TextField(Copy.Issues.searchPrompt, text: $model.issueQuery)
                    .textFieldStyle(.plain)
                    .type(Sized.row)
                    .foregroundStyle(HG.ink)
                    .autocorrectionDisabled()
                    .textInputAutocapitalization(.never)
                    .submitLabel(.search)
                    .padding(.horizontal, 12)
                    .padding(.vertical, Sized.fieldPadding)
                    .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(HG.dim, lineWidth: 1) }
                    .padding(.bottom, 8)
                    .disabled(!isConnected)
                    .accessibilityLabel(Copy.Issues.searchPrompt)

                if model.isLoadingIssues && model.issues.isEmpty {
                    HStack(spacing: 10) {
                        TurningArc(size: 14, lineWidth: 1.8)
                        Text(Copy.Issues.checking)
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                    }
                    .padding(.vertical, 10)
                    .accessibilityElement(children: .combine)
                } else if let problem = model.issuesProblem {
                    WorkProblem(text: problem)
                        .padding(.vertical, 8)
                    Button(Copy.Files.tryAgain) { Task { await model.loadIssues(reset: true) } }
                        .plainButton(HG.accentText, isStrong: true)
                        .disabled(!isConnected)
                } else if model.issues.isEmpty {
                    Text(Copy.Issues.empty)
                        .type(Sized.note)
                        .foregroundStyle(HG.muted)
                        .padding(.vertical, 10)
                } else {
                    LazyVStack(alignment: .leading, spacing: 0) {
                        ForEach(Array(model.issues.enumerated()), id: \.element.id) { index, issue in
                            issueRow(issue, hasRule: index > 0)
                        }
                    }
                    if model.issuesHasMore {
                        Button(model.isLoadingIssues ? Copy.Issues.checking : Copy.PullRequest.showMore) {
                            Task { await model.loadIssues(reset: false) }
                        }
                        .plainButton()
                        .disabled(!isConnected || model.isLoadingIssues || model.issueQuery != model.loadedIssueQuery)
                        .overlay(alignment: .top) { Rule() }
                    }
                }
                Rule()
            }
            .task(id: model.issueQuery) {
                let query = model.issueQuery
                if query != model.loadedIssueQuery {
                    try? await Task.sleep(for: .milliseconds(250))
                    guard !Task.isCancelled else { return }
                    await model.loadIssues(reset: true)
                }
            }
        }
    }

    private func issueRow(_ issue: ProjectIssue, hasRule: Bool) -> some View {
        let labelText = issue.labels.isEmpty ? nil : issue.labels.joined(separator: ", ")
        let noteParts = [labelText, issue.bodyExcerpt.isEmpty ? nil : issue.bodyExcerpt].compactMap { $0 }
        let startButton = Button(Copy.Issues.startSession) { onStartIssue?(issue) }
            .plainButton(HG.accentText, isStrong: true)
            .disabled(!isConnected)
            .fixedSize()

        return VStack(alignment: .leading, spacing: 2) {
            if typeSize.isAccessibilitySize {
                VStack(alignment: .leading, spacing: 0) {
                    WorkLine(title: "#\(issue.number) \(issue.title)", note: noteParts.isEmpty ? nil : noteParts.joined(separator: ", "), hasRule: false)
                    if onStartIssue != nil { startButton }
                }
            } else {
                HStack(alignment: .center, spacing: 12) {
                    WorkLine(title: "#\(issue.number) \(issue.title)", note: noteParts.isEmpty ? nil : noteParts.joined(separator: ", "), hasRule: false)
                    if onStartIssue != nil { startButton }
                }
            }
            Text(Copy.Issues.taintedNote)
                .type(Sized.note)
                .foregroundStyle(HG.dim)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 8)
        }
        .overlay(alignment: .top) { if hasRule { Rule() } }
    }
}
