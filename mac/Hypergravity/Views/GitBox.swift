import SwiftUI

/// Guards in-flight `GitBox` text drafts so stale replies never cross sessions or forms.
struct GitDraftToken: Equatable, Sendable {
    let generation: UInt64
    let sessionID: String
    let form: WindowModel.GitForm
}

enum GitDraftPolicy {
    static func shouldApply(
        replyToken: GitDraftToken,
        currentGeneration: UInt64,
        currentSessionID: String?,
        currentForm: WindowModel.GitForm
    ) -> Bool {
        replyToken.generation == currentGeneration
            && replyToken.sessionID == currentSessionID
            && replyToken.form == currentForm
    }

    static func isUnsupportedError(_ error: Error) -> Bool {
        guard let apiError = error as? APIError else { return false }
        return apiError.isMissingRoute || apiError.statusCode == 405
    }
}

/// Under the changes: commit them, push them, ask others to look at them.
struct GitBox: View {
    @ObservedObject var git: GitWork
    let title: String
    let hasChanges: Bool
    /// The filled button of the window stands somewhere else.
    let isQuiet: Bool
    /// The row above the message box can lead to the pull request.
    @Binding var form: WindowModel.GitForm
    /// Something was committed, so the list above is out of date.
    let onDone: () -> Void
    /// Opens the session's pull request tab instead of leaving the app.
    var onOpenRequest: (() -> Void)? = nil
    /// Optional helper client for read-only commit, branch, and pull request text drafting.
    var draftClient: (any PullRequestHelper)? = nil
    var sessionID: String? = nil

    @State private var branch = ""
    @State private var heading = ""
    @State private var words = ""
    @State private var isDraft = false
    @State private var isDrafting = false
    @State private var draftForm: WindowModel.GitForm?
    @State private var draftUnsupported = false
    @State private var draftGeneration: UInt64 = 0
    @State private var draftTask: Task<Void, Never>?

    private var canDraft: Bool { draftClient != nil && !(sessionID ?? "").isEmpty && !draftUnsupported }

    var body: some View {
        if let state = git.state, state.isRepo, isNeeded(state) {
            VStack(alignment: .leading, spacing: 12) {
                switch form {
                case .commit: commit(state)
                case .branch: newBranch
                case .pullRequest: pullRequest(state)
                }
                if let problem = git.problem {
                    ProblemLine(text: problem) { git.problem = nil }
                }
            }
            .padding(.horizontal, 20)
            .padding(.vertical, 14)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(HG.background)
            .overlay(alignment: .top) { Rule() }
            .onAppear { if git.message.isEmpty { git.message = GitWork.firstMessage(from: title) } }
            .onChange(of: form, initial: true) { _, form in
                if draftForm != form { draftForm = nil }
                if isDrafting { cancelDraft() }
                if form == .pullRequest, heading.isEmpty { heading = state.aheadOfMain == 1 && !hasChanges ? state.lastCommit ?? title : title }
            }
            .onChange(of: sessionID) { _, _ in
                cancelDraft()
                draftForm = nil
                draftUnsupported = false
            }
            .onDisappear { cancelDraft() }
            .onChange(of: hasChanges) { _, has in if has, git.message.isEmpty { git.message = GitWork.firstMessage(from: title) } }
        }
    }

    private func isNeeded(_ state: GitState) -> Bool {
        hasChanges || state.unpushedWords != nil || state.pullRequest != nil || git.problem != nil || git.news != nil
            || state.bringsBackInto != nil || (state.canOpenPullRequest && state.aheadOfMain > 0) || form == .pullRequest
    }

    private func pill(isFilled: Bool = true) -> MacPillStyle { .macPill(isFilled: isFilled && !isQuiet) }

    // MARK: - Commit and push

    @ViewBuilder
    private func commit(_ state: GitState) -> some View {
        if hasChanges {
            if draftForm == .commit {
                draftLabel
            }
            GitField(label: Copy.Screen.labelCommitMessage, text: $git.message, lines: 1...5)
            sentence(state)
            HStack(spacing: 10) {
                Group {
                    Button(git.step == .commit ? Copy.Screen.labelCommitting : Copy.Screen.labelCommit) { Task { await commit(thenPush: false) } }
                        .buttonStyle(pill(isFilled: state.remote == nil))
                    if state.remote != nil {
                        Button(Copy.Screen.labelCommitAndPush) { Task { await commit(thenPush: true) } }.buttonStyle(pill())
                    }
                }
                .disabled(isDrafting || git.message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                Spacer(minLength: 0)
                if canDraft {
                    draftButton(.commit)
                }
                Button(Copy.Screen.labelNewBranch) {
                    cancelDraft()
                    branch = ""
                    form = .branch
                }
                .buttonStyle(.macQuiet())
            }
            .disabled(git.isBusy)
        }
        if !hasChanges { sentence(state) }
        let canOpen = !hasChanges && state.canOpenPullRequest && state.aheadOfMain > 0
        if state.pullRequest != nil || canOpen || (!hasChanges && (state.unpushedWords != nil || state.bringsBackInto != nil)) {
            HStack(spacing: 10) { steps(state, canOpen: canOpen) }.disabled(git.isBusy)
        }
    }

    @ViewBuilder
    private func steps(_ state: GitState, canOpen: Bool) -> some View {
        Group {
            if !hasChanges, state.unpushedWords != nil {
                Button(git.step == .push ? Copy.Screen.labelPushing : Copy.Screen.labelPush) { Task { await git.push() } }
                    .buttonStyle(pill())
            }
            if let made = state.pullRequest {
                if let onOpenRequest {
                    Button(Copy.PullRequest.tab(made.number), action: onOpenRequest)
                        .buttonStyle(.macPill(isFilled: false))
                } else if let page = URL(string: made.url) {
                    Button(Copy.Screen.labelPullRequest("\(made.number)")) { Outside.open(page) }
                        .buttonStyle(.macPill(isFilled: false))
                }
            } else if canOpen {
                Button(Copy.Screen.labelOpenPullRequest) { form = .pullRequest }
                    .buttonStyle(pill(isFilled: state.unpushedWords == nil))
            }
            if !hasChanges, let branch = state.bringsBackInto {
                Button(git.step == .bringBack ? Copy.Screen.labelMerging : Copy.Screen.labelMergeInto("\(branch)")) { Task { await git.bringBack() } }
                    .buttonStyle(pill(isFilled: state.unpushedWords == nil && !canOpen))
                    .help(Copy.Screen.labelMergesCommitsFromThisCopyIntoThe)
            }
        }
    }

    /// What the buttons below it are about.
    private func sentence(_ state: GitState) -> some View {
        let all = hasChanges ? Copy.Screen.labelCommitsAllChangesInThisFolder("\(state.branch.map { " to \($0)" } ?? "")") : nil
        return Text(SentenceWords.joined([git.news, all ?? state.unpushedWords ?? GitWork.place(state)]))
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func commit(thenPush push: Bool) async {
        if await git.commit(thenPush: push) {
            draftForm = nil
            onDone()
        }
    }

    // MARK: - The other two

    @ViewBuilder
    private var newBranch: some View {
        if draftForm == .branch {
            draftLabel
        }
        GitField(label: Copy.Screen.labelNewBranchName, text: $branch)
        HStack(spacing: 10) {
            buttons(git.step == .branch ? Copy.Screen.labelCreating : Copy.Screen.labelCreateBranch, isReady: !branch.isEmpty) {
                if await git.makeBranch(branch) {
                    draftForm = nil
                    form = .commit
                }
            }
            if canDraft {
                Spacer(minLength: 0)
                draftButton(.branch)
            }
        }
    }

    /// Whatever is still missing for it comes first, in the same place.
    @ViewBuilder
    private func pullRequest(_ state: GitState) -> some View {
        if let made = state.pullRequest {
            HStack(spacing: 10) {
                if let onOpenRequest {
                    Button(Copy.PullRequest.tab(made.number), action: onOpenRequest).buttonStyle(pill())
                } else if let page = URL(string: made.url) {
                    Button(Copy.Screen.labelPullRequest("\(made.number)")) { Outside.open(page) }.buttonStyle(pill())
                }
                notNow
            }
        } else if let need = state.requestNeed(hasChanges: hasChanges) {
            note(need.words)
            switch need {
            case .branch:
                GitField(label: Copy.Screen.labelNewBranchName, text: $branch)
                buttons(git.step == .branch ? Copy.Screen.labelCreating : Copy.Screen.labelCreateBranch, isReady: !branch.isEmpty) { await git.makeBranch(branch) }
            case .commit:
                GitField(label: Copy.Screen.labelCommitMessage, text: $git.message, lines: 1...5)
                buttons(git.step == .commit ? Copy.Screen.labelCommitting : Copy.Screen.labelCommit, isReady: !git.message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) {
                    await commit(thenPush: false)
                }
            case .gitHub, .commits:
                notNow
            }
        } else {
            pullRequestForm
        }
    }

    private func note(_ text: String) -> some View {
        Text(text).type(.macRow).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
    }

    private var notNow: some View {
        Button(Copy.Git.notNow) {
            cancelDraft()
            form = .commit
        }
        .buttonStyle(.macQuiet())
    }

    @ViewBuilder
    private var pullRequestForm: some View {
        if draftForm == .pullRequest {
            draftLabel
        }
        GitField(label: Copy.Screen.labelPullRequestTitle, text: $heading)
        GitField(label: Copy.Screen.labelDescription, text: $words, lines: 2...6)
        Toggle(isOn: $isDraft) { MacRowText(title: Copy.Screen.labelOpenAsDraft, note: Copy.Screen.labelOthersCanViewItButItCan) }
            .toggleStyle(MacSwitchStyle())
        HStack(spacing: 10) {
            buttons(git.step == .pullRequest ? Copy.Screen.labelOpening : Copy.Screen.labelOpenPullRequest, isReady: !heading.isEmpty) {
                if await git.openPullRequest(title: heading, body: words, isDraft: isDraft) != nil {
                    (heading, words) = ("", "")
                    draftForm = nil
                    form = .commit
                }
            }
            if canDraft {
                Spacer(minLength: 0)
                draftButton(.pullRequest)
            }
        }
    }

    private var draftLabel: some View {
        Text(Copy.PullRequest.draftLabel)
            .type(.macNote)
            .foregroundStyle(HG.dim)
    }

    private func draftButton(_ kind: TextDraft.Kind) -> some View {
        Button(isDrafting ? Copy.PullRequest.drafting : Copy.PullRequest.draftText) {
            if isDrafting {
                cancelDraft()
            } else {
                startDraft(kind)
            }
        }
        .buttonStyle(.macQuiet(HG.accentText))
        .disabled(git.isBusy)
    }

    private func startDraft(_ kind: TextDraft.Kind) {
        guard let draftClient, let sessionID, !sessionID.isEmpty, !isDrafting else { return }
        draftGeneration &+= 1
        let token = GitDraftToken(generation: draftGeneration, sessionID: sessionID, form: form)
        isDrafting = true
        draftTask = Task { @MainActor in
            defer {
                if token.generation == draftGeneration {
                    isDrafting = false
                    draftTask = nil
                }
            }
            do {
                let drafted = try await draftClient.draftGitText(sessionID: token.sessionID, kind: kind)
                guard !Task.isCancelled,
                      GitDraftPolicy.shouldApply(
                        replyToken: token,
                        currentGeneration: draftGeneration,
                        currentSessionID: self.sessionID,
                        currentForm: self.form
                      ) else {
                    return
                }
                switch kind {
                case .commit:
                    let combined = drafted.body.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
                        ? drafted.title
                        : "\(drafted.title)\n\n\(drafted.body)"
                    if !combined.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        git.message = combined
                        draftForm = .commit
                    }
                case .branch:
                    let trimmed = drafted.title.trimmingCharacters(in: .whitespacesAndNewlines)
                    if !trimmed.isEmpty {
                        branch = trimmed
                        draftForm = .branch
                    }
                case .pullRequest:
                    if !drafted.title.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        heading = drafted.title
                    }
                    if !drafted.body.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                        words = drafted.body
                    }
                    draftForm = .pullRequest
                }
                git.problem = nil
            } catch {
                guard !error.isCancellation,
                      GitDraftPolicy.shouldApply(
                        replyToken: token,
                        currentGeneration: draftGeneration,
                        currentSessionID: self.sessionID,
                        currentForm: self.form
                      ) else {
                    return
                }
                if GitDraftPolicy.isUnsupportedError(error) {
                    draftUnsupported = true
                } else {
                    git.problem = error.localizedDescription
                }
            }
        }
    }

    private func cancelDraft() {
        draftGeneration &+= 1
        draftTask?.cancel()
        draftTask = nil
        isDrafting = false
    }

    private func buttons(_ yes: String, isReady: Bool, _ action: @escaping () async -> Void) -> some View {
        HStack(spacing: 10) {
            Button(yes) { Task { await action() } }.buttonStyle(pill()).disabled(!isReady || git.isBusy || isDrafting)
            Button(Copy.Screen.labelCancel) {
                cancelDraft()
                git.problem = nil
                draftForm = nil
                form = .commit
            }
            .buttonStyle(.macPill(isFilled: false))
            .disabled(git.isBusy)
        }
    }
}

struct GitField: View {
    let label: String
    @Binding var text: String
    var lines: ClosedRange<Int> = 1...1

    @FocusState private var isTyping: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            MacLabel(label)
            TextField("", text: $text, axis: lines.upperBound > 1 ? .vertical : .horizontal)
                .textFieldStyle(.plain)
                .lineLimit(lines)
                .type(.macBody)
                .foregroundStyle(HG.ink)
                .focused($isTyping)
                .padding(.horizontal, 12)
                .padding(.vertical, 9)
                .overlay { RoundedRectangle(cornerRadius: 10).strokeBorder(isTyping ? HG.accent : HG.dim, lineWidth: 1) }
                .accessibilityLabel(label)
        }
    }
}

// MARK: - Putting files back

/// Which message to go back to, what that changes, and then the way back from there.
struct RestoreView: View {
    @Environment(AppModel.self) private var app
    @Environment(\.dismiss) private var dismiss

    let sessionID: String
    @State var messageID: String?

    var body: some View {
        if let conversation = app.conversation(sessionID) {
            if let messageID, let client = app.client {
                RestoreSteps(
                    work: RestoreWork(sessionID: sessionID, messageID: messageID, client: client),
                    message: conversation.socket.messages.first { $0.id == messageID }?.content ?? "",
                    onChanged: { Task { await conversation.loadChanges() } }
                )
                .id(messageID)
            } else {
                list(RestoreWork.messages(conversation.socket.messages))
            }
        }
    }

    @ViewBuilder
    private func list(_ messages: [ChatMessage]) -> some View {
        AskText(title: Copy.Restore.name, text: messages.isEmpty
            ? Copy.Screen.labelNoMessagesYetSoThereIsNothing
            : Copy.Screen.labelChooseAMessageToPreviewRestoringFiles)
        ScrollView {
            VStack(spacing: 0) {
                ForEach(messages) { message in
                    Button { messageID = message.id } label: {
                        HStack(spacing: 12) {
                            MacRowText(title: message.content.isEmpty ? Copy.Restore.image : message.content, note: TimestampFormatter.short(message.createdAt))
                                .lineLimit(1)
                            Chevron(width: 7, lineWidth: 1.4).foregroundStyle(HG.dim)
                        }
                        .frame(minHeight: 48)
                        .overlay(alignment: .top) { Rule() }
                    }
                    .buttonStyle(.row)
                }
            }
        }
        .frame(maxHeight: 300)
        .fixedSize(horizontal: false, vertical: true)
        .padding(.top, 16)
        HStack {
            Spacer()
            Button(Copy.Screen.labelCancel) { dismiss() }.buttonStyle(.macPill(isFilled: false)).keyboardShortcut(.cancelAction)
        }
        .padding(.top, 18)
    }
}

private struct RestoreSteps: View {
    @Environment(\.dismiss) private var dismiss
    @StateObject private var work: RestoreWork
    let message: String
    let onChanged: () -> Void

    init(work: @autoclosure @escaping () -> RestoreWork, message: String, onChanged: @escaping () -> Void) {
        _work = StateObject(wrappedValue: work())
        self.message = message
        self.onChanged = onChanged
    }

    var body: some View {
        let words = RestoreWords(work.phase)
        VStack(alignment: .leading, spacing: 0) {
            AskText(title: words.title, text: words.note)
            if case let .ready(restore) = work.phase {
                Text(message.isEmpty ? Copy.Restore.image : message)
                    .type(.macBody)
                    .foregroundStyle(HG.ink)
                    .lineLimit(3)
                    .padding(.top, 10)
                if !restore.files.isEmpty { changes(restore) }
            }
            if let close = words.close {
                HStack(spacing: 10) {
                    Spacer()
                    Button(close) { dismiss() }.buttonStyle(.macPill(isFilled: false)).keyboardShortcut(.cancelAction)
                    action
                }
                .padding(.top, 22)
            }
        }
        .task { await work.look() }
    }

    @ViewBuilder
    private var action: some View {
        switch work.phase {
        case let .ready(restore) where !restore.files.isEmpty:
            Button(restore.action) { change { await work.goBack() } }.buttonStyle(.macPill(removes: restore.removesFiles))
        case .done: Button(Copy.Screen.labelUndo) { change { await work.undo() } }.buttonStyle(.macPill(isFilled: false))
        // Otherwise the way back would be gone with this question.
        case .failed(.undoing, _): Button(Copy.Screen.labelTryAgain) { change { await work.undo() } }.buttonStyle(.macPill(isFilled: false))
        default: EmptyView()
        }
    }

    @ViewBuilder
    private func changes(_ restore: Restore) -> some View {
        Text(restore.words).type(.macBody).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true).padding(.top, 14)
        RestoredFiles(files: restore.files)
        Text(Copy.Screen.labelCommitsAndConversationStayUnchangedYouCan)
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            .padding(.top, 14)
    }

    private func change(_ action: @escaping () async -> Void) {
        Task {
            await action()
            onChanged()
        }
    }
}

private struct RestoredFiles: View {
    let files: [Restore.File]

    var body: some View {
        if !files.isEmpty {
            VStack(alignment: .leading, spacing: 5) {
                ForEach(files.prefix(7)) { file in
                    HStack(spacing: 10) {
                        Text(verbatim: file.path).type(.macMono).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.head)
                        Spacer(minLength: 0)
                        Text(file.isRemoved ? Copy.Screen.labelWillBeRemoved : Copy.Screen.labelWillBeRestored).type(.macNote).foregroundStyle(file.isRemoved ? HG.bad : HG.muted)
                    }
                }
                if files.count > 7 {
                    Text(CountWords.more(files.count - 7)).type(.macNote).foregroundStyle(HG.muted)
                }
            }
            .padding(.top, 10)
        }
    }
}

struct AskText: View {
    let title: String
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(title).type(.macTitle).foregroundStyle(HG.ink).accessibilityAddTraits(.isHeader)
            Text(text).type(.macBody).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}
