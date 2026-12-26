import SwiftUI

/// One panel at the right: an approval, or a page about the work of the session.
struct SidePanel: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let conversation: Conversation
    @ObservedObject var socket: SessionSocket
    @ObservedObject var steps: WorkSteps
    let session: SessionSummary
    /// It stands where the conversation was.
    let covers: Bool
    let width: CGFloat
    let widest: CGFloat
    let onWidth: (CGFloat) -> Void

    private var approval: ApprovalRequest? {
        guard let id = window.openApproval else { return nil }
        return socket.pendingApprovals.first { $0.id == id } ?? app.approvals.first { $0.id == id }
    }

    var body: some View {
        let now = Standing(session, socket, window, app)
        VStack(spacing: 0) {
            if let approval {
                bar { Text(Copy.List.needsYou).type(.macRow).foregroundStyle(HG.muted).lineLimit(1) }
                ScrollView {
                    ApprovalView(approval: approval, reason: Transcript.reason(for: approval, in: socket.messages), folder: session.workspacePath)
                        .padding(.vertical, 20)
                }
                .id(approval.id)
                foot(approval, now)
            } else {
                bar { tabs(now) }
                page(now)
            }
        }
        .frame(maxHeight: .infinity, alignment: .top)
        .background(HG.background)
        .accessibilityElement(children: .contain)
        .accessibilityLabel("Side panel")
    }

    private func tabs(_ now: Standing) -> some View {
        let open = window.side ?? .changes
        let shown = WindowModel.Side.tabs(open: open, hasPlan: !Standing.plan(session, socket).isEmpty, hasChecks: now.work?.checks != nil)
        return HStack(spacing: 18) {
            ForEach(shown, id: \.self) { side in
                Button { window.open(side) } label: {
                    // A branch can have a very long name.
                    Text(side.title(now.work?.main?.branch)).lineLimit(1).truncationMode(.middle)
                }
                .buttonStyle(.macQuiet(open == side ? HG.ink : HG.muted, .macRow))
                .accessibilityAddTraits(open == side ? .isSelected : [])
            }
        }
    }

    @ViewBuilder
    private func page(_ now: Standing) -> some View {
        // The window has one filled button. Where the panel covers the conversation, nobody sees
        // the one above the message box.
        let isQuiet = !covers && now.row?.filled != nil
        let elsewhere = covers ? [] : now.row?.actions ?? []
        let take: (Work.Step) -> Void = { window.take($0, now, in: conversation, app) }
        switch window.side ?? .changes {
        case .changes:
            ChangesPage(
                conversation: conversation, git: conversation.git, session: session, leftOut: now.work?.changes?.leftOut,
                isQuiet: isQuiet, width: width, widest: widest, onWidth: onWidth
            )
        case .checks:
            ChecksView(
                checks: conversation.checks, work: now.work, project: session.workspaceName, path: session.copyOf ?? session.workspacePath,
                isQuiet: isQuiet, elsewhere: elsewhere, running: steps.running, onStep: take
            )
        case .clash:
            ClashView(
                clash: conversation.clash, work: now.work, ourName: "\(session.title), \(app.name(session.worker))",
                isQuiet: isQuiet, elsewhere: elsewhere, running: steps.running, onStep: take
            )
        case .main:
            if let work = now.work {
                MainView(
                    main: conversation.main, work: work, path: session.copyOf ?? session.workspacePath, isOwnCopy: session.isInCopy,
                    isQuiet: isQuiet, elsewhere: elsewhere, running: steps.running, onStep: take
                )
            }
        case .plan: PlanPage(steps: Standing.plan(session, socket), isWorking: socket.agentState.isActive)
        case .files: FilesPage(session: session)
        case .env: EnvSide(session: session)
        }
    }

    /// Yes and no stand above the message box. Here they only stand where that is covered.
    @ViewBuilder
    private func foot(_ approval: ApprovalRequest, _ now: Standing) -> some View {
        let allChanges = { if window.hasSeen(approval) { Task { await app.decide(approval, .approveSession) } } }
        let isSending = socket.submittingApprovalIDs.contains(approval.id)
        if covers {
            ApprovalFoot(approval: approval, work: now.work, isSending: isSending) { action in
                guard let decision = action.decision else { return }
                Task { await app.decide(approval, decision) }
            } onAllChanges: { allChanges() }
                .frame(maxWidth: 420)
                .padding(.horizontal, 20)
                .padding(.vertical, 14)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .top) { Rule() }
        } else if approval.isFileChange {
            Button(Copy.Approval.allChanges) { allChanges() }
                .buttonStyle(.macQuiet())
                .disabled(isSending)
                .padding(.vertical, 6)
                .frame(maxWidth: .infinity)
                .overlay(alignment: .top) { Rule() }
        }
    }

    private func bar(@ViewBuilder _ content: () -> some View) -> some View {
        TopBar(isLeading: covers) {
            content()
            Spacer(minLength: 0)
            CloseButton(label: covers ? "Back to conversation" : "Close panel") { window.closeSide() }
        }
    }
}

/// The name of the changes with how many lines there are, in the head of a conversation that has
/// no facts of its own.
struct ChangesName: View {
    let totals: (added: Int, removed: Int)?

    var body: some View {
        HStack(spacing: 7) {
            Text(WindowModel.Side.changes.title())
            if let totals { ChangeCounts(added: totals.added, removed: totals.removed, style: .macMono) }
        }
    }
}

// MARK: - Changes

/// What differs from the last commit, file by file.
struct ChangesPage: View {
    @Environment(AppModel.self) private var app
    @Environment(WindowModel.self) private var window

    let conversation: Conversation
    @ObservedObject var git: GitWork
    let session: SessionSummary
    let leftOut: Work.Changes.LeftOut?
    /// The filled button of the window stands somewhere else.
    let isQuiet: Bool
    let width: CGFloat
    /// How wide it could be, and how it asks for that.
    let widest: CGFloat
    let onWidth: (CGFloat) -> Void

    @AppStorage("SideBySide") private var isSplit = true
    @State private var open: String?

    /// Below this there is no room for two halves.
    static let splitWidth: CGFloat = 760

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if let changes = conversation.changes {
                    head(changes).padding(.horizontal, 20).padding(.top, 20).padding(.bottom, 18)
                    ForEach(changes.files) { file in
                        ChangedFile(
                            file: file,
                            folder: session.workspacePath,
                            isOpen: open == file.path,
                            isSplit: isSplit && width >= Self.splitWidth,
                            onToggle: { open = open == file.path ? nil : file.path },
                            onWhole: { window.door.open(FileSpot(path: file.path, line: FileDiff.cached(file.diff).firstLine), FileDoor.isAlone) }
                        )
                    }
                    if !changes.files.isEmpty { Rule() }
                } else if let problem = conversation.changesProblem {
                    Text(problem).type(.macRow).foregroundStyle(HG.bad).padding(20)
                } else {
                    Text("Loading changes").type(.macRow).foregroundStyle(HG.muted).padding(20)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.bottom, 20)
        }
        .safeAreaInset(edge: .bottom, spacing: 0) {
            @Bindable var window = window
            GitBox(
                git: git, title: session.title, hasChanges: conversation.changes?.files.isEmpty == false,
                isQuiet: isQuiet, form: $window.gitForm
            ) {
                Task { await conversation.loadChanges() }
            }
        }
        .task { await conversation.loadChanges() }
        // Whatever changed the files may have committed them too.
        .task(id: conversation.changes) { await git.look() }
        .onChange(of: conversation.changes, initial: true) { _, changes in
            if open == nil { open = window.file ?? changes?.files.first?.path }
        }
    }

    @ViewBuilder
    private func head(_ changes: WorkspaceChangesResponse) -> some View {
        let count = changes.files.count
        VStack(alignment: .leading, spacing: 8) {
            Text(title(changes))
                .type(.macTitle)
                .foregroundStyle(HG.ink)
                .accessibilityAddTraits(.isHeader)
            Group {
                Text(note(changes))
                if let leftOut, leftOut.files > 0 { Text(Copy.Changes.leftOut(leftOut.files, leftOut.places ?? [])) }
            }
            .type(.macRow)
            .foregroundStyle(HG.muted)
            .fixedSize(horizontal: false, vertical: true)
            if changes.isGitRepo {
                HStack(spacing: 18) {
                    if count > 0 {
                        Button("Ask about changes") { ask() }
                        Button("Copy changes") { Clipboard.copy(changes.files.map(\.diff).joined(separator: "\n")) }
                    }
                    Button("Restore") { window.ask = .restore(session.id, before: nil) }
                        .help("Restore files to how they were before a message")
                    if count > 0, widest >= Self.splitWidth {
                        let shows = isSplit && width >= Self.splitWidth
                        Button(shows ? "Single column" : "Side by side") {
                            isSplit = !shows
                            if !shows, width < Self.splitWidth { onWidth(Self.splitWidth) }
                        }
                    }
                }
                .buttonStyle(.macQuiet())
                .padding(.top, 2)
            }
        }
    }

    private func title(_ changes: WorkspaceChangesResponse) -> String {
        guard changes.isGitRepo else { return "No Git here" }
        guard changes.files.isEmpty else { return "\(CountWords.files(changes.files.count)) changed" }
        return ahead == nil ? "No changes" : "All changes committed"
    }

    /// Commits that are here and nowhere further.
    private var ahead: (count: Int, of: String)? {
        guard let state = git.state else { return nil }
        if let into = state.bringsBackInto, let count = state.aheadOfOriginal { return (count, into) }
        guard !state.isOnMain, state.aheadOfMain > 0, let main = state.mainBranch else { return nil }
        return (state.aheadOfMain, main)
    }

    private func note(_ changes: WorkspaceChangesResponse) -> String {
        guard changes.isGitRepo else {
            return "This folder isn’t tracked by Git, so changes can’t be compared here. Every change is in the conversation."
        }
        let branch = changes.branch.map { " on \($0)" } ?? ""
        if changes.files.isEmpty, let ahead {
            return "\(CountWords.commits(ahead.count))\(branch) \(ahead.count == 1 ? "is" : "are") not in \(ahead.of) yet."
        }
        guard let totals = conversation.changeTotals else { return "All changes\(branch) are committed." }
        return "Uncommitted changes\(branch). \(CountWords.changes(added: totals.added, removed: totals.removed))."
    }

    private func ask() {
        if conversation.draft.isEmpty { conversation.draft = "Review the changes in this folder and explain each one. Do not edit files." }
        if width >= 0, window.hasSide { window.focus() }
    }
}

private struct ChangedFile: View {
    let file: ChangedFileItem
    let folder: String
    let isOpen: Bool
    let isSplit: Bool
    let onToggle: () -> Void
    let onWhole: () -> Void

    var body: some View {
        let diff = FileDiff.cached(file.diff)
        VStack(alignment: .leading, spacing: 0) {
            Button(action: onToggle) {
                HStack(spacing: 12) {
                    Chevron(direction: isOpen ? .down : .forward, width: isOpen ? 9 : 4.5, lineWidth: 1.4)
                        .foregroundStyle(HG.dim)
                        .frame(width: 9)
                    VStack(alignment: .leading, spacing: 1) {
                        Text(verbatim: file.path).type(.monoSmall).foregroundStyle(HG.ink).lineLimit(1).truncationMode(.head)
                        Text(note(diff)).type(.macNote).foregroundStyle(HG.muted)
                    }
                    Spacer(minLength: 0)
                    ChangeCounts(added: diff.added, removed: diff.removed)
                }
                .padding(.horizontal, 20)
                .frame(minHeight: 54)
                .overlay(alignment: .top) { Rule() }
            }
            .buttonStyle(.row)
            .accessibilityElement(children: .combine)
            .accessibilityHint(isOpen ? "Hides changes" : "Shows changes")
            .contextMenu { actions(diff) }

            if isOpen {
                if diff.isEmpty {
                    Text("No line changes to show for this file.")
                        .type(.macNote)
                        .foregroundStyle(HG.muted)
                        .padding(.horizontal, 20)
                        .padding(.bottom, 12)
                } else {
                    Group {
                        if isSplit, !diff.isNewFile { SplitDiffLines(places: diff.places, language: .of(path: file.path)) } else { DiffLines(places: diff.places, language: .of(path: file.path)) }
                    }
                    .padding(.vertical, 8)
                    .background(HG.code)
                    .overlay(alignment: .top) { Rule() }
                    .overlay(alignment: .bottom) { Rule() }
                }
                HStack(spacing: 18) { actions(diff) }
                    .buttonStyle(.macQuiet())
                    .padding(.horizontal, 20)
                    .padding(.vertical, 6)
            }
        }
    }

    @ViewBuilder
    private func actions(_ diff: FileDiff) -> some View {
        let path = (folder as NSString).appendingPathComponent(file.path)
        if !isDeleted {
            Button("Open", action: onWhole)
            Button(Copy.Files.openOutside) { Outside.openInEditor(path) }
            Button("Show in Finder") { Outside.showInFinder(path) }
        }
        if !diff.isEmpty { Button("Copy changes") { Clipboard.copy(file.diff) } }
    }

    private var isDeleted: Bool { file.status.contains("D") }

    private func note(_ diff: FileDiff) -> String {
        let how = isDeleted ? "Deleted" : diff.isNewFile ? "New" : diff.places.count > 1 ? "Changed in \(CountWords.number(diff.places.count)) places" : "Changed"
        return file.isOwn == false ? Copy.Changes.byOthers(how) : how
    }
}

// MARK: - Plan

private struct PlanPage: View {
    let steps: [PlanStep]
    let isWorking: Bool

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 0) {
                if let progress = PlanProgress(steps: steps, isWorking: isWorking) {
                    Text(progress.title)
                        .type(.macTitle)
                        .foregroundStyle(HG.ink)
                        .fixedSize(horizontal: false, vertical: true)
                        .accessibilityAddTraits(.isHeader)
                    if let count = progress.count {
                        Text("Step \(count)").type(.macRow).foregroundStyle(HG.muted).padding(.top, 6)
                    }
                    VStack(alignment: .leading, spacing: 2) {
                        ForEach(Array(steps.enumerated()), id: \.offset) { _, step in PlanRow(step: step, isWorking: isWorking) }
                    }
                    .padding(.top, 16)
                } else {
                    Text("No plan yet").type(.macTitle).foregroundStyle(HG.ink)
                    Text("The agent writes a plan for longer work, or when you choose Plan.")
                        .type(.macRow)
                        .foregroundStyle(HG.muted)
                        .padding(.top, 6)
                }
            }
            .padding(20)
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}
