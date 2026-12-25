import SwiftUI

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

    @State private var branch = ""
    @State private var heading = ""
    @State private var words = ""
    @State private var isDraft = false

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
                if form == .pullRequest, heading.isEmpty { heading = state.aheadOfMain == 1 && !hasChanges ? state.lastCommit ?? title : title }
            }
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
            GitField(label: "What has changed", text: $git.message, lines: 1...5)
            sentence(state)
            HStack(spacing: 10) {
                Button(git.step == .commit ? "Committing" : "Commit") { Task { await commit(thenPush: false) } }
                    .buttonStyle(pill(isFilled: state.remote == nil))
                if state.remote != nil {
                    Button("Commit and push") { Task { await commit(thenPush: true) } }.buttonStyle(pill())
                }
                Spacer(minLength: 0)
                Button("New branch") {
                    branch = ""
                    form = .branch
                }
                .buttonStyle(.macQuiet())
            }
            .disabled(git.isBusy || git.message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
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
                Button(git.step == .push ? "Pushing" : "Push") { Task { await git.push() } }
                    .buttonStyle(pill())
            }
            if let made = state.pullRequest, let page = URL(string: made.url) {
                Button("Pull request \(made.number)") { Outside.open(page) }.buttonStyle(.macPill(isFilled: false))
            } else if canOpen {
                Button("Open a pull request") { form = .pullRequest }
                    .buttonStyle(pill(isFilled: state.unpushedWords == nil))
            }
            if !hasChanges, let branch = state.bringsBackInto {
                Button(git.step == .bringBack ? "Merging" : "Merge into \(branch)") { Task { await git.bringBack() } }
                    .buttonStyle(pill(isFilled: state.unpushedWords == nil && !canOpen))
                    .help("Brings what was committed here into the folder this copy was made from")
            }
        }
    }

    /// What the buttons below it are about.
    private func sentence(_ state: GitState) -> some View {
        let all = hasChanges ? "Every change in this folder goes in\(state.branch.map { ", to the branch \($0)" } ?? "")." : nil
        return Text([git.news, all ?? state.unpushedWords ?? "\(GitWork.place(state))."].compactMap { $0 }.joined(separator: " "))
            .type(.macNote)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
    }

    private func commit(thenPush push: Bool) async {
        if await git.commit(thenPush: push) { onDone() }
    }

    // MARK: - The other two

    @ViewBuilder
    private var newBranch: some View {
        GitField(label: "Name of the new branch", text: $branch)
        buttons(git.step == .branch ? "Making it" : "Make the branch", isReady: !branch.isEmpty) {
            if await git.makeBranch(branch) { form = .commit }
        }
    }

    /// Whatever is still missing for it comes first, in the same place.
    @ViewBuilder
    private func pullRequest(_ state: GitState) -> some View {
        if let made = state.pullRequest, let page = URL(string: made.url) {
            HStack(spacing: 10) {
                Button("Pull request \(made.number)") { Outside.open(page) }.buttonStyle(pill())
                notNow
            }
        } else if let need = state.requestNeed(hasChanges: hasChanges) {
            note(need.words)
            switch need {
            case .branch:
                GitField(label: "Name of the new branch", text: $branch)
                buttons(git.step == .branch ? "Making it" : "Make the branch", isReady: !branch.isEmpty) { await git.makeBranch(branch) }
            case .commit:
                GitField(label: "What has changed", text: $git.message, lines: 1...5)
                buttons(git.step == .commit ? "Committing" : "Commit", isReady: !git.message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty) {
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

    private var notNow: some View { Button(Copy.Git.notNow) { form = .commit }.buttonStyle(.macQuiet()) }

    @ViewBuilder
    private var pullRequestForm: some View {
        GitField(label: "Title of the pull request", text: $heading)
        GitField(label: "What others should know", text: $words, lines: 2...6)
        Toggle(isOn: $isDraft) { MacRowText(title: "Still a draft", note: "Others can look, but it cannot be merged yet.") }
            .toggleStyle(MacSwitchStyle())
        buttons(git.step == .pullRequest ? "Opening it" : "Open it on GitHub", isReady: !heading.isEmpty) {
            if await git.openPullRequest(title: heading, body: words, isDraft: isDraft) != nil {
                (heading, words) = ("", "")
                form = .commit
            }
        }
    }

    private func buttons(_ yes: String, isReady: Bool, _ action: @escaping () async -> Void) -> some View {
        HStack(spacing: 10) {
            Button(yes) { Task { await action() } }.buttonStyle(pill()).disabled(!isReady || git.isBusy)
            Button("Cancel") {
                git.problem = nil
                form = .commit
            }
            .buttonStyle(.macPill(isFilled: false))
            .disabled(git.isBusy)
        }
    }
}

private struct GitField: View {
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
        AskText(title: "Put the files back", text: messages.isEmpty
            ? "Nothing has been said here yet, so there is nothing to go back to."
            : "Choose a message, and see what putting the files back to before it would change. The latest is on top.")
        ScrollView {
            VStack(spacing: 0) {
                ForEach(messages) { message in
                    Button { messageID = message.id } label: {
                        HStack(spacing: 12) {
                            MacRowText(title: message.content.isEmpty ? "A picture" : message.content, note: TimestampFormatter.short(message.createdAt))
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
            Button("Cancel") { dismiss() }.buttonStyle(.macPill(isFilled: false)).keyboardShortcut(.cancelAction)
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
        VStack(alignment: .leading, spacing: 0) {
            switch work.phase {
            case .looking:
                AskText(title: "Put the files back?", text: "Looking at what has changed since then.")
                buttons { EmptyView() }
            case let .ready(restore):
                AskText(title: "Put the files back?", text: "To how they were before this message:")
                Text(message).type(.macBody).foregroundStyle(HG.ink).lineLimit(3).padding(.top, 10)
                Text(restore.words).type(.macBody).foregroundStyle(HG.muted).fixedSize(horizontal: false, vertical: true).padding(.top, 14)
                RestoredFiles(files: restore.files)
                if !restore.files.isEmpty {
                    Text("Commits and the conversation stay as they are. You can undo it right afterwards, here.")
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 14)
                }
                buttons {
                    if !restore.files.isEmpty {
                        Button(restore.action) {
                            Task {
                                await work.goBack()
                                onChanged()
                            }
                        }
                        .buttonStyle(.macPill(removes: restore.removesFiles))
                    }
                }
            case .working:
                AskText(title: "Putting them back", text: "This takes a moment.")
            case .done:
                AskText(title: "The files are back", text: "They are as they were before that message.")
                buttons("Done") {
                    Button("Undo") {
                        Task {
                            await work.undo()
                            onChanged()
                        }
                    }
                    .buttonStyle(.macPill(isFilled: false))
                }
            case .undone:
                AskText(title: "Undone", text: "The files are as they were a moment ago.")
                buttons("Done") { EmptyView() }
            case let .failed(problem):
                AskText(title: "The files stay as they are", text: problem)
                buttons("Close") { EmptyView() }
            }
        }
        .task { await work.look() }
    }

    private func buttons(_ close: String = "Cancel", @ViewBuilder _ more: () -> some View) -> some View {
        HStack(spacing: 10) {
            Spacer()
            Button(close) { dismiss() }.buttonStyle(.macPill(isFilled: false)).keyboardShortcut(.cancelAction)
            more()
        }
        .padding(.top, 22)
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
                        Text(file.isRemoved ? "Goes away" : "As before").type(.macNote).foregroundStyle(file.isRemoved ? HG.bad : HG.muted)
                    }
                }
                if files.count > 7 {
                    Text("and \(files.count - 7) more").type(.macNote).foregroundStyle(HG.muted)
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
