import SwiftUI

/// What becomes of the changes: commit them, push them, ask others to look at them.
struct CommitScreen: View {
    @ObservedObject var chat: ChatModel
    /// Someone wants a pull request, so whatever is missing for it comes first.
    private let isForRequest: Bool
    @ObservedObject private var git: GitWork

    @EnvironmentObject private var navigator: Navigator
    @Environment(\.openURL) private var openURL

    /// The files that would go in, once they are known.
    @State private var files: [ChangedFileItem]?
    @State private var pushes = true
    @State private var isNaming = false
    @State private var branch = ""
    @State private var heading = ""
    @State private var words = ""
    @State private var isDraft = false

    init(chat: ChatModel, isForRequest: Bool = false) {
        self.chat = chat
        self.isForRequest = isForRequest
        git = chat.git
    }

    var body: some View {
        VStack(spacing: 0) {
            ScreenHead(title: chat.session.title, isQuiet: true)
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    if let state = git.state {
                        page(state)
                    } else {
                        HStack(spacing: 12) {
                            StatusMark(kind: .working)
                            Text("Asking Git").type(.small).foregroundStyle(HG.muted)
                        }
                        .padding(.top, 20)
                    }
                    if let problem = git.problem { ProblemText(problem).padding(.top, 18) }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.horizontal, Space.side)
            } bottom: {
                if let state = git.state { button(state) }
            }
            .pullForNews { await look() }
        }
        .screen()
        .task {
            if git.message.isEmpty { git.message = GitWork.firstMessage(from: chat.session.title) }
            await look()
        }
    }

    private enum Next { case branch, commit, push, pullRequest, bringBack, nothing }

    private var hasChanges: Bool { files?.isEmpty != true }

    private func need(_ state: GitState) -> GitState.RequestNeed? {
        isForRequest && files != nil ? state.requestNeed(hasChanges: hasChanges) : nil
    }

    private func next(_ state: GitState) -> Next {
        if case .branch = need(state) { return .branch }
        if hasChanges { return .commit }
        if state.canOpenPullRequest, state.pullRequest == nil, state.aheadOfMain > 0 { return .pullRequest }
        if state.unpushedWords != nil { return .push }
        return state.bringsBackInto == nil ? .nothing : .bringBack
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
            WordField(label: "Name of the new branch", text: $branch)
        case .commit:
            if let files { CommittedFiles(files: files).padding(.bottom, 20) }
            WordField(label: "What has changed", text: $git.message, lines: 2...8)
            if let remote = state.remote {
                Toggle(isOn: $pushes) { RowText(title: "Push it as well", note: remote) }
                    .toggleStyle(SwitchStyle())
                    .padding(.top, 18)
            }
            newBranch.padding(.top, 18)
        case .pullRequest:
            WordField(label: "Title of the pull request", text: $heading)
            WordField(label: "What others should know", text: $words, lines: 3...10).padding(.top, 18)
            Toggle(isOn: $isDraft) { RowText(title: "Still a draft", note: "Others can look, but it cannot be merged yet.") }
                .toggleStyle(SwitchStyle())
                .padding(.top, 18)
                .onAppear {
                    if heading.isEmpty { heading = state.aheadOfMain == 1 ? state.lastCommit ?? chat.session.title : chat.session.title }
                }
        case .push, .bringBack, .nothing:
            EmptyView()
        }
        otherWays(state)
        if let made = state.pullRequest, let page = URL(string: made.url) {
            Button { openURL(page) } label: { LinkRowLabel(title: "Pull request \(made.number)", note: made.title) }
                .buttonStyle(.row)
                .padding(.top, 14)
        }
    }

    /// What else could be done with the commits, apart from the pull request above.
    @ViewBuilder
    private func otherWays(_ state: GitState) -> some View {
        let step = next(state)
        let branch = [.branch, .commit, .bringBack].contains(step) ? nil : state.bringsBackInto
        let pushes = step == .pullRequest && state.unpushedWords != nil
        if branch != nil || pushes {
            VStack(alignment: .leading, spacing: 8) {
                if step == .pullRequest { SectionLabel("Or instead") }
                VStack(spacing: 0) {
                    if let branch {
                        Button { Task { await git.bringBack() } } label: {
                            LinkRowLabel(
                                title: git.step == .bringBack ? "Merging" : "Merge into \(branch)",
                                note: "Into the folder this copy was made from", titleColor: HG.accentText, hasArrow: false
                            )
                        }
                    }
                    if pushes {
                        Button { Task { await git.push() } } label: {
                            LinkRowLabel(
                                title: git.step == .push ? "Pushing" : "Only push", note: state.unpushedWords,
                                titleColor: HG.accentText, hasArrow: false
                            )
                        }
                    }
                }
                .buttonStyle(.row)
                .disabled(git.isBusy)
            }
            .padding(.top, 26)
        }
    }

    @ViewBuilder
    private var newBranch: some View {
        if isNaming {
            VStack(alignment: .leading, spacing: 14) {
                WordField(label: "Name of the new branch", text: $branch)
                Button(git.step == .branch ? "Making it" : "Make the branch") {
                    Task { if await git.makeBranch(branch) { isNaming = false } }
                }
                .buttonStyle(.pill(.outlined, height: 48))
                .disabled(branch.isEmpty || git.isBusy)
            }
        } else {
            Button { isNaming = true } label: { LinkRowLabel(title: "Put it on a new branch") }
                .buttonStyle(.row)
        }
    }

    @ViewBuilder
    private func button(_ state: GitState) -> some View {
        switch next(state) {
        case .branch:
            Button(git.step == .branch ? "Making it" : "Make the branch") { Task { await git.makeBranch(branch) } }
                .buttonStyle(.pill())
                .disabled(branch.isEmpty || git.isBusy)
        case .commit:
            let push = pushes && state.remote != nil
            Button(git.step == .commit ? "Committing" : push ? "Commit and push" : "Commit") {
                Task {
                    await git.commit(thenPush: push)
                    await look()
                }
            }
            .buttonStyle(.pill())
            .disabled(git.isBusy || git.message.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
        case .push:
            Button(git.step == .push ? "Pushing" : "Push") { Task { await git.push() } }
                .buttonStyle(.pill())
                .disabled(git.isBusy)
        case .pullRequest:
            Button(git.step == .pullRequest ? "Opening it" : state.unpushedWords == nil ? "Open the pull request" : "Push and open it") {
                Task { await git.openPullRequest(title: heading, body: words, isDraft: isDraft) }
            }
            .buttonStyle(.pill())
            .disabled(git.isBusy || heading.isEmpty)
        case .bringBack:
            Button(git.step == .bringBack ? "Merging" : "Merge into \(state.bringsBackInto ?? "it")") { Task { await git.bringBack() } }
                .buttonStyle(.pill())
                .disabled(git.isBusy)
        case .nothing:
            Button("Done") { navigator.back(to: { $0 == .chat(chat) }) }.buttonStyle(.pill())
        }
    }

    private func title(_ state: GitState) -> String {
        switch next(state) {
        case .branch: return "Open a pull request"
        case .commit: return files.map { "Commit \(CountWords.files($0.count))" } ?? "Commit the changes"
        case .push: return "Push the commits"
        case .pullRequest: return "Open a pull request"
        case .bringBack: return "Bring it back"
        case .nothing: return "Everything is in"
        }
    }

    private func note(_ state: GitState) -> String {
        let place = GitWork.place(state) + "."
        let rest: String?
        switch next(state) {
        case .branch: rest = nil
        case .commit: rest = files == nil ? nil : "Every change in this folder goes in."
        case .push, .pullRequest: rest = state.unpushedWords
        case .bringBack: rest = "What was committed goes into the folder this copy was made from."
        case .nothing: rest = nil
        }
        return [git.news, need(state)?.words ?? place, rest].compactMap { $0 }.joined(separator: " ")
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
                Text("and \(files.count - shown.count) more").type(.label).foregroundStyle(HG.muted)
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
            ScreenHead(title: "Put the files back")
            ScreenPage {
                VStack(alignment: .leading, spacing: 0) {
                    Text(messages.isEmpty
                        ? "Nothing has been said here yet, so there is nothing to go back to."
                        : "Choose a message, and see what putting the files back to before it would change. The latest is on top.")
                        .type(.small)
                        .foregroundStyle(HG.muted)
                        .fixedSize(horizontal: false, vertical: true)
                        .padding(.top, 12)
                        .padding(.bottom, 16)
                    ForEach(messages) { message in
                        Button { asked = message } label: {
                            LinkRowLabel(
                                title: message.content.isEmpty ? "A picture" : message.content,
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
        BottomSheet(title: title) {
            switch work.phase {
            case .looking: SheetText("Looking at what has changed since then.")
            case let .ready(restore): ready(restore)
            case .working: SheetText("This takes a moment.")
            case .done:
                SheetText("They are as they were before that message.")
                buttons("Done") { Button("Undo") { change { await work.undo() } }.buttonStyle(.pill(.outlined)) }
            case .undone:
                SheetText("The files are as they were a moment ago.")
                buttons("Done") { EmptyView() }
            case let .failed(problem):
                SheetText(problem)
                buttons("Close") { EmptyView() }
            }
        }
        .task { await work.look() }
    }

    private var title: String {
        switch work.phase {
        case .looking, .ready: return "Put the files back?"
        case .working: return "Putting them back"
        case .done: return "The files are back"
        case .undone: return "Undone"
        case .failed: return "The files stay as they are"
        }
    }

    @ViewBuilder
    private func ready(_ restore: Restore) -> some View {
        SheetText("To how they were before this message:")
        Text(message.content.isEmpty ? "A picture" : message.content)
            .type(.body)
            .foregroundStyle(HG.ink)
            .lineLimit(3)
            .padding(.top, 8)
        SheetText(restore.words)
        VStack(alignment: .leading, spacing: 6) {
            ForEach(restore.files.prefix(6)) { file in
                HStack(spacing: 12) {
                    Text(verbatim: file.path).type(.monoSmall).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.head)
                    Spacer(minLength: 0)
                    Text(file.isRemoved ? "Goes away" : "As before").type(.label).foregroundStyle(file.isRemoved ? HG.bad : HG.muted)
                }
            }
            if restore.files.count > 6 {
                Text("and \(restore.files.count - 6) more").type(.label).foregroundStyle(HG.muted)
            }
        }
        .padding(.top, 12)
        if !restore.files.isEmpty {
            SheetText("Commits and the conversation stay as they are. You can undo it right afterwards, here.")
        }
        buttons("Cancel") {
            if !restore.files.isEmpty {
                Button(restore.action) { change { await work.goBack() } }
                    .buttonStyle(.pill(restore.removesFiles ? .removing : .filled))
            }
        }
    }

    private func change(_ action: @escaping () async -> Void) {
        Task {
            await action()
            await chat.refreshChanges()
        }
    }

    private func buttons(_ close: String, @ViewBuilder _ more: () -> some View) -> some View {
        VStack(spacing: 12) {
            more()
            Button(close) { dismiss() }.buttonStyle(.pill(.outlined))
        }
        .padding(.top, 26)
    }
}
