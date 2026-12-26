import SwiftUI

/// What becomes of the changes: commit them, push them, ask others to look at them.
struct CommitScreen: View {
    @ObservedObject var chat: ChatModel
    /// Someone wants a pull request, so whatever is missing for it comes first.
    private let isForRequest: Bool
    @ObservedObject private var git: GitWork
    @ObservedObject private var multi: MultiRepoSessionModel

    @EnvironmentObject private var appState: AppState
    @EnvironmentObject private var tipJar: TipJarManager
    @EnvironmentObject private var navigator: Navigator

    /// The files that would go in, once they are known.
    @State private var files: [ChangedFileItem]?
    @State private var pushes = true
    @State private var isNaming = false
    @State private var branch = ""
    @State private var heading = ""
    @State private var words = ""
    @State private var isDraft = false
    @State private var showsExistingRequest: Bool
    @State private var supportsDraft = true
    @State private var isDrafting = false
    @State private var draftProblem: String?
    @State private var usedDraftFor: TextDraft.Kind?
    @State private var autoCommitMessage = ""
    @State private var autoHeading = ""

    init(chat: ChatModel, isForRequest: Bool = false) {
        self.chat = chat
        self.isForRequest = isForRequest
        git = chat.git
        multi = MultiRepoSessionModel.shared(for: chat)
        _showsExistingRequest = State(initialValue: isForRequest && chat.work?.request != nil)
    }

    private var showsMultiRepo: Bool {
        multi.showsMultiRepoChanges
    }

    private var existingRequest: Work.Request? {
        chat.work?.request
    }

    private var showsRequestView: Bool {
        showsExistingRequest && (existingRequest != nil || git.state?.pullRequest != nil)
    }

    var body: some View {
        VStack(spacing: 0) {
            if showsMultiRepo {
                ScreenHead(title: chat.session.title, isQuiet: true)
                MultiRepoCommitContent(chat: chat, model: multi)
            } else if showsRequestView {
                ScreenHead(
                    title: (existingRequest?.number ?? git.state?.pullRequest?.number).map(Copy.PullRequest.tab) ?? Copy.PullRequest.heading,
                    isQuiet: true
                ) {
                    Button(Copy.PullRequest.gitOptions) { showsExistingRequest = false }
                        .buttonStyle(.quiet(HG.muted, .label, alignment: .trailing))
                        .fixedSize()
                }
                RequestScreenContent(
                    chat: chat,
                    fallbackRequest: existingRequest,
                    projectPath: ProjectWork.projectPath(of: chat.session),
                    onOpenFile: { path, line in navigator.open(.chatFile(chat, path: path, line: line)) },
                    onOpenMessage: { sessionID, messageID in navigator.openSession(id: sessionID, messageID: messageID, in: appState, tipJar: tipJar) },
                    onOpenCommit: { showsExistingRequest = false }
                )
            } else {
                ScreenHead(title: chat.session.title, isQuiet: true)
                if let notice = chat.socket.notice {
                    NoticeLine(text: notice.text, isProblem: notice.isProblem) { chat.socket.putAwayNotice() }
                        .padding(.horizontal, Space.side)
                        .frame(maxWidth: ScreenWidth.column)
                }
                ScreenPage {
                    VStack(alignment: .leading, spacing: 0) {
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
                            .padding(.top, 12)
                        }
                        if chat.work?.singleUndo != nil {
                            SingleUndoButton(main: chat.main, work: chat.work, sessionID: chat.session.id) { updated in
                                chat.socket.take(updated)
                                Task {
                                    _ = await chat.refreshChanges()
                                    await git.look()
                                }
                            }
                            .disabled(git.isBusy)
                        }
                        if let state = git.state {
                            page(state)
                        } else {
                            HStack(spacing: 12) {
                                StatusMark(kind: .working)
                                Text(Copy.Screen.labelCheckingGit).type(.small).foregroundStyle(HG.muted)
                            }
                            .padding(.top, 20)
                        }
                        if let draftProblem { ProblemText(draftProblem).padding(.top, 14) }
                        if let problem = git.problem { ProblemText(problem).padding(.top, 18) }
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.horizontal, Space.side)
                } bottom: {
                    if let state = git.state { button(state) }
                }
                .pullForNews { await look() }
            }
        }
        .screen()
        .task {
            if chat.work?.isMultiRepo == true {
                await multi.loadChanges()
                if multi.showsMultiRepoChanges { return }
            }
            if git.message.isEmpty {
                let first = GitWork.firstMessage(from: chat.session.title)
                git.message = first
                autoCommitMessage = first
            }
            await look()
            if isForRequest, existingRequest != nil || git.state?.pullRequest != nil {
                showsExistingRequest = true
            } else if let state = git.state {
                await requestDraftIfNeeded(for: next(state), automatic: true)
            }
        }
    }

    private var hasChanges: Bool { files?.isEmpty != true }

    private func need(_ state: GitState) -> GitState.RequestNeed? {
        isForRequest && files != nil ? state.requestNeed(hasChanges: hasChanges) : nil
    }

    private func next(_ state: GitState) -> GitState.Next {
        state.next(hasChanges: hasChanges, isForRequest: isForRequest && files != nil)
    }

    @ViewBuilder
    private func page(_ state: GitState) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title(state)).type(.headline).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            Text(note(state)).type(.small).foregroundStyle(HG.muted)
        }
        .fixedSize(horizontal: false, vertical: true)
        .padding(.top, 12)
        .padding(.bottom, 20)

        switch next(state) {
        case .branch:
            WordField(label: Copy.Screen.labelNewBranchName, text: $branch)
            draftControls(for: .branch).padding(.top, 8)
        case .commit:
            if let files { CommittedFiles(files: files).padding(.bottom, 20) }
            WordField(label: Copy.Screen.labelCommitMessage, text: $git.message, lines: 2...8)
            draftControls(for: .commit).padding(.top, 8)
            if let remote = state.remote {
                Toggle(isOn: $pushes) { RowText(title: Copy.Screen.labelPushAfterCommit, note: remote) }
                    .toggleStyle(SwitchStyle())
                    .padding(.top, 18)
            }
            newBranch.padding(.top, 18)
        case .pullRequest:
            WordField(label: Copy.Screen.labelPullRequestTitle, text: $heading)
            WordField(label: Copy.Screen.labelDescription, text: $words, lines: 3...10).padding(.top, 18)
            draftControls(for: .pullRequest).padding(.top, 8)
            Toggle(isOn: $isDraft) { RowText(title: Copy.Screen.labelOpenAsDraft, note: Copy.Screen.labelOthersCanViewItButItCan) }
                .toggleStyle(SwitchStyle())
                .padding(.top, 18)
                .onAppear {
                    if heading.isEmpty {
                        let initial = state.aheadOfMain == 1 ? state.lastCommit ?? chat.session.title : chat.session.title
                        heading = initial
                        autoHeading = initial
                    }
                }
        case .push, .bringBack, .nothing:
            EmptyView()
        }
        otherWays(state)
        if let made = state.pullRequest {
            Button { showsExistingRequest = true } label: { LinkRowLabel(title: Copy.Screen.labelPullRequest("\(made.number)"), note: made.title) }
                .buttonStyle(.row)
                .padding(.top, 14)
        } else if let made = existingRequest {
            Button { showsExistingRequest = true } label: { LinkRowLabel(title: Copy.PullRequest.tab(made.number)) }
                .buttonStyle(.row)
                .padding(.top, 14)
        }
    }

    @ViewBuilder
    private func draftControls(for kind: TextDraft.Kind) -> some View {
        if supportsDraft {
            HStack(spacing: 14) {
                if usedDraftFor == kind {
                    Text(Copy.PullRequest.draftLabel)
                        .type(.label)
                        .foregroundStyle(HG.muted)
                        .frame(maxWidth: .infinity, alignment: .leading)
                }
                Button(isDrafting ? Copy.PullRequest.drafting : Copy.PullRequest.draftText) {
                    Task { await fetchDraft(kind: kind, automatic: false) }
                }
                .plainButton(HG.accentText, isStrong: true)
                .disabled(isDrafting || git.isBusy || !chat.isInReach)
                .fixedSize()
            }
        }
    }

    private func requestDraftIfNeeded(for step: GitState.Next, automatic: Bool) async {
        switch step {
        case .branch: await fetchDraft(kind: .branch, automatic: automatic)
        case .commit: await fetchDraft(kind: .commit, automatic: automatic)
        case .pullRequest: await fetchDraft(kind: .pullRequest, automatic: automatic)
        case .push, .bringBack, .nothing: break
        }
    }

    private func fetchDraft(kind: TextDraft.Kind, automatic: Bool) async {
        guard supportsDraft, !isDrafting else { return }
        isDrafting = true
        defer { isDrafting = false }
        do {
            let draft = try await chat.client.draftGitText(sessionID: chat.session.id, kind: kind)
            draftProblem = nil
            switch kind {
            case .branch:
                let candidate = draft.title.trimmingCharacters(in: .whitespacesAndNewlines)
                if !candidate.isEmpty && (!automatic || branch.isEmpty) {
                    branch = candidate
                    usedDraftFor = .branch
                }
            case .commit:
                let parts = [draft.title, draft.body]
                    .map { $0.trimmingCharacters(in: .whitespacesAndNewlines) }
                    .filter { !$0.isEmpty }
                let candidate = parts.joined(separator: "\n\n")
                if !candidate.isEmpty && (!automatic || git.message.isEmpty || git.message == autoCommitMessage) {
                    git.message = candidate
                    usedDraftFor = .commit
                }
            case .pullRequest:
                let title = draft.title.trimmingCharacters(in: .whitespacesAndNewlines)
                let body = draft.body.trimmingCharacters(in: .whitespacesAndNewlines)
                var applied = false
                if !title.isEmpty && (!automatic || heading.isEmpty || heading == autoHeading) {
                    heading = title
                    applied = true
                }
                if !body.isEmpty && (!automatic || words.isEmpty) {
                    words = body
                    applied = true
                }
                if applied { usedDraftFor = .pullRequest }
            }
        } catch {
            if error.isCancellation { return }
            if let code = (error as? APIError)?.statusCode, code == 404 || code == 405 {
                supportsDraft = false
                draftProblem = nil
                return
            }
            if !automatic { draftProblem = error.localizedDescription }
        }
    }

    /// What else could be done with the commits, apart from the pull request above.
    @ViewBuilder
    private func otherWays(_ state: GitState) -> some View {
        let step = next(state)
        let branch = [.push, .pullRequest].contains(step) ? state.bringsBackInto : nil
        let pushes = step == .pullRequest && state.unpushedWords != nil
        if branch != nil || pushes {
            VStack(alignment: .leading, spacing: 8) {
                if step == .pullRequest { SectionLabel(Copy.Screen.labelOtherOptions) }
                VStack(spacing: 0) {
                    if let branch {
                        Button { Task { await git.bringBack() } } label: {
                            LinkRowLabel(
                                title: git.step == .bringBack ? Copy.Screen.labelMerging : Copy.Screen.labelMergeInto("\(branch)"),
                                note: Copy.Screen.labelIntoTheOriginalProjectFolder, titleColor: HG.accentText, hasArrow: false
                            )
                        }
                    }
                    if pushes {
                        Button { Task { await git.push() } } label: {
                            LinkRowLabel(
                                title: git.step == .push ? Copy.Screen.labelPushing : Copy.Screen.labelPushOnly, note: state.unpushedWords,
                                titleColor: HG.accentText, hasArrow: false
                            )
                        }
                    }
                }
                .buttonStyle(.row)
                .disabled(git.isBusy)
            }
            // Below the fields of the pull request, or right below the words at the top.
            .padding(.top, step == .pullRequest ? 26 : 0)
        }
    }

    @ViewBuilder
    private var newBranch: some View {
        if isNaming {
            VStack(alignment: .leading, spacing: 14) {
                WordField(label: Copy.Screen.labelNewBranchName, text: $branch)
                Button(git.step == .branch ? Copy.Screen.labelCreating : Copy.Screen.labelCreateBranch) {
                    Task { if await git.makeBranch(branch) { isNaming = false } }
                }
                .buttonStyle(.pill(.outlined, height: 48))
                .disabled(branch.isEmpty || git.isBusy)
            }
        } else {
            Button { isNaming = true } label: { LinkRowLabel(title: Copy.Screen.labelCreateANewBranch) }
                .buttonStyle(.row)
        }
    }

    @ViewBuilder
    private func button(_ state: GitState) -> some View {
        let kind: PillButtonStyle.Kind = chat.need?.approval?.isHook == true ? .outlined : .filled
        switch next(state) {
        case .branch:
            Button(git.step == .branch ? Copy.Screen.labelCreating : Copy.Screen.labelCreateBranch) { Task { await git.makeBranch(branch) } }
                .buttonStyle(.pill(kind))
                .disabled(branch.isEmpty || git.isBusy)
        case .commit:
            let push = pushes && state.remote != nil
            Button(git.step == .commit ? Copy.Screen.labelCommitting : push ? Copy.Screen.labelCommitAndPush : Copy.Screen.labelCommit) {
                Task {
                    await git.commit(thenPush: push)
                    await look()
                }
            }
            .buttonStyle(.pill(kind))
            .disabled(git.isBusy || git.message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        case .push:
            Button(git.step == .push ? Copy.Screen.labelPushing : Copy.Screen.labelPush) { Task { await git.push() } }
                .buttonStyle(.pill(kind))
                .disabled(git.isBusy)
        case .pullRequest:
            Button(git.step == .pullRequest ? Copy.Screen.labelOpening : state.unpushedWords == nil ? Copy.Screen.labelOpenPullRequest : Copy.Screen.labelPushAndOpen) {
                Task { await git.openPullRequest(title: heading, body: words, isDraft: isDraft) }
            }
            .buttonStyle(.pill(kind))
            .disabled(git.isBusy || heading.isEmpty)
        case let .bringBack(into: branch):
            Button(git.step == .bringBack ? Copy.Screen.labelMerging : Copy.Screen.labelMergeInto("\(branch)")) { Task { await git.bringBack() } }
                .buttonStyle(.pill(kind))
                .disabled(git.isBusy)
        case .nothing:
            Button(Copy.Screen.labelDone) { navigator.back(to: { $0 == .chat(chat) }) }.buttonStyle(.pill(kind))
        }
    }

    private func title(_ state: GitState) -> String {
        switch next(state) {
        case .branch: return Copy.Screen.labelOpenPullRequest
        case .commit: return files.map { Copy.Screen.labelCommit2("\(CountWords.files($0.count))") } ?? Copy.Screen.labelCommitChanges
        case .push: return Copy.Screen.labelPushCommits
        case .pullRequest: return Copy.Screen.labelOpenPullRequest
        case .bringBack: return Copy.Screen.labelMergeCommits
        case .nothing: return Copy.Screen.labelUpToDate
        }
    }

    private func note(_ state: GitState) -> String {
        let place = GitWork.place(state)
        let rest: String?
        switch next(state) {
        case .branch: rest = nil
        case .commit: rest = files == nil ? nil : Copy.Screen.labelAllChangesInThisFolderAreIncluded
        case .push, .pullRequest: rest = state.unpushedWords
        case .bringBack: rest = Copy.Screen.labelCommittedChangesMergeIntoTheOriginalProject
        case .nothing: rest = nil
        }
        return SentenceWords.joined([git.news, need(state)?.words ?? place, rest])
    }

    private func look() async {
        if let answer = try? await chat.client.fetchSessionChanges(sessionID: chat.session.id) { files = answer.files }
        await git.look()
        await chat.refreshChanges()
    }
}

/// What a commit takes in, before it does.
private struct CommittedFiles: View {
    let files: [ChangedFileItem]
    private let most = 6

    var body: some View {
        VStack(alignment: .leading, spacing: 9) {
            // One more than fits is shown rather than counted.
            let shown = files.count == most + 1 ? files : Array(files.prefix(most))
            ForEach(shown) { file in
                let diff = FileDiff.cached(file.diff)
                HStack(spacing: 14) {
                    Text(verbatim: file.path).type(.monoSmall).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.head)
                    Spacer(minLength: 0)
                    ChangeCounts(added: diff.added, removed: diff.removed)
                }
                .accessibilityElement(children: .combine)
            }
            if files.count > shown.count {
                Text(CountWords.more(files.count - shown.count)).type(.label).foregroundStyle(HG.muted)
            }
        }
        .padding(.vertical, 16)
        .overlay(alignment: .top) { Rule() }
        .overlay(alignment: .bottom) { Rule() }
    }
}

/// A field with its name above it.
struct WordField: View {
    let label: String
    @Binding var text: String
    var lines: ClosedRange<Int> = 1...1

    @FocusState private var isTyping: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            SectionLabel(label)
            TextField("", text: $text, axis: lines.upperBound > 1 ? .vertical : .horizontal)
                .lineLimit(lines)
                .type(.body)
                .foregroundStyle(HG.ink)
                .focused($isTyping)
                .padding(.horizontal, 14)
                .padding(.vertical, 13)
                .overlay { RoundedRectangle(cornerRadius: 12).strokeBorder(isTyping ? HG.accent : HG.dim, lineWidth: 1) }
                .contentShape(Rectangle())
                .onTapGesture { isTyping = true }
                .accessibilityLabel(label)
        }
    }
}

// MARK: - Putting files back

/// Which message to go back to.
struct RestoreScreen: View {
    let chat: ChatModel
    @ObservedObject private var socket: SessionSocket
    @State private var asked: ChatMessage?

    init(chat: ChatModel) {
        self.chat = chat
        socket = chat.socket
    }

    var body: some View {
        let messages = RestoreWork.messages(socket.messages)
        VStack(spacing: 0) {
            ScreenHead(title: Copy.Restore.name)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    Text(messages.isEmpty
                        ? Copy.Screen.labelNoMessagesYetSoThereIsNothing
                        : Copy.Screen.labelChooseAMessageToPreviewRestoringFiles)
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 12)
                        .padding(.bottom, 16)
                    ForEach(messages) { message in
                        Button { asked = message } label: {
                            LinkRowLabel(
                                title: message.content.isEmpty ? Copy.Restore.image : message.content,
                                note: TimestampFormatter.short(message.createdAt)
                            )
                            .lineLimit(2)
                        }
                        .buttonStyle(.row)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, Space.side)
            }
        }
        .screen()
        .sheet(item: $asked) { RestoreSheet(chat: chat, message: $0) }
    }
}

/// What going back changes, doing it, and the way back from there.
struct RestoreSheet: View {
    let chat: ChatModel
    let message: ChatMessage
    @StateObject private var work: RestoreWork
    @Environment(\.dismiss) private var dismiss

    init(chat: ChatModel, message: ChatMessage) {
        self.chat = chat
        self.message = message
        _work = StateObject(wrappedValue: RestoreWork(sessionID: chat.session.id, messageID: message.id, client: chat.client))
    }

    var body: some View {
        let words = RestoreWords(work.phase)
        BottomSheet(title: words.title) {
            SheetText(words.note)
            if case let .ready(restore) = work.phase {
                Text(message.content.isEmpty ? Copy.Restore.image : message.content)
                    .type(.body)
                    .foregroundStyle(HG.ink)
                    .lineLimit(3)
                    .padding(.top, 8)
                if !restore.files.isEmpty { changes(restore) }
            }
            if let close = words.close {
                VStack(spacing: 12) {
                    action
                    Button(close) { dismiss() }.buttonStyle(.pill(.outlined))
                }
                .padding(.top, 26)
            }
        }
        .task { await work.look() }
    }

    @ViewBuilder
    private var action: some View {
        switch work.phase {
        case let .ready(restore) where !restore.files.isEmpty:
            Button(restore.action) { change { await work.goBack() } }
                .buttonStyle(.pill(restore.removesFiles ? .removing : .filled))
        case .done: Button(Copy.Screen.labelUndo) { change { await work.undo() } }.buttonStyle(.pill(.outlined))
        // Otherwise the way back would be gone with this sheet.
        case .failed(.undoing, _): Button(Copy.Screen.labelTryAgain) { change { await work.undo() } }.buttonStyle(.pill(.outlined))
        default: EmptyView()
        }
    }

    @ViewBuilder
    private func changes(_ restore: Restore) -> some View {
        SheetText(restore.words)
        VStack(alignment: .leading, spacing: 6) {
            ForEach(restore.files.prefix(6)) { file in
                HStack(spacing: 12) {
                    Text(verbatim: file.path).type(.monoSmall).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.head)
                    Spacer(minLength: 0)
                    Text(file.isRemoved ? Copy.Screen.labelWillBeRemoved : Copy.Screen.labelWillBeRestored).type(.label).foregroundStyle(file.isRemoved ? HG.bad : HG.muted)
                }
            }
            if restore.files.count > 6 {
                Text(CountWords.more(restore.files.count - 6)).type(.label).foregroundStyle(HG.muted)
            }
        }
        .padding(.top, 12)
        SheetText(Copy.Screen.labelCommitsAndConversationStayUnchangedYouCan)
    }

    private func change(_ action: @escaping () async -> Void) {
        Task {
            await action()
            await chat.refreshChanges()
        }
    }
}
