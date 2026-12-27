import SwiftUI

/// View-independent copy, selection state, and action rules for restoring a project checkpoint.
struct ProjectCheckpointsWords: Equatable, Sendable {
    enum RetryAction: Equatable, Sendable {
        case preview
        case restore
        case undo
    }

    enum DisplayMode: Equatable, Sendable {
        case unavailable
        case blockedByOtherRestore
        case checkpoint(ProjectWork.CheckpointPhase)
    }

    let title: String
    let note: String?
    let checkpointMeta: String?
    let branchMovedNote: String?
    let changes: [ProjectCheckpointPreview.Change]
    let showsToggleAll: Bool
    let toggleAllTitle: String
    let isAllSelected: Bool
    let showsRestoreButton: Bool
    let restoreButtonTitle: String
    let isRestoreEnabled: Bool
    let isRestoring: Bool
    let restoredFiles: [String]
    let movedAsideFiles: [String]
    let movedAsideNote: String?
    let canUndo: Bool
    let undoPaths: [String]
    let failureMessage: String?
    let retryAction: RetryAction?

    @MainActor
    init(
        checkpoint: ProjectCheckpoint,
        phase: ProjectWork.CheckpointPhase,
        preview: ProjectCheckpointPreview? = nil,
        selectedFiles: Set<String> = [],
        lastRestore: ProjectCheckpointRestore? = nil,
        hasPreservedSelection: Bool = false,
        now: Date = Date()
    ) {
        checkpointMeta = Self.metaLine(for: checkpoint, now: now)
        let pendingUndoPaths: [String]
        if let lastRestore, lastRestore.before != nil {
            pendingUndoPaths = ProjectWork.undoPaths(for: lastRestore)
        } else {
            pendingUndoPaths = []
        }

        switch phase {
        case .idle, .previewing:
            title = Copy.Restore.name
            note = nil
            branchMovedNote = nil
            changes = []
            showsToggleAll = false
            toggleAllTitle = Copy.Files.selectAll
            isAllSelected = false
            showsRestoreButton = false
            restoreButtonTitle = Copy.Project.restoreButton
            isRestoreEnabled = false
            isRestoring = false
            restoredFiles = []
            movedAsideFiles = []
            movedAsideNote = nil
            canUndo = false
            undoPaths = []
            failureMessage = nil
            retryAction = nil

        case let .ready(loadedPreview):
            let available = loadedPreview.changes
            let count = available.filter { selectedFiles.contains($0.path) }.count
            let allSelected = !available.isEmpty && count == available.count
            title = available.isEmpty ? Copy.Restore.nothing : Copy.Project.restoreTitle
            note = available.isEmpty ? Copy.Project.checkpointNoChanges : nil
            branchMovedNote = !available.isEmpty && loadedPreview.branchMoved ? Copy.Project.branchMovedNote : nil
            changes = available
            showsToggleAll = available.count > 1
            isAllSelected = allSelected
            toggleAllTitle = allSelected ? Copy.Project.selectNone : Copy.Files.selectAll
            showsRestoreButton = !available.isEmpty
            restoreButtonTitle = count > 0 ? Copy.Project.restoreSelected(count) : Copy.Project.restoreButton
            isRestoreEnabled = count > 0
            isRestoring = false
            restoredFiles = []
            movedAsideFiles = []
            movedAsideNote = nil
            canUndo = false
            undoPaths = []
            failureMessage = nil
            retryAction = nil

        case .restoring:
            title = Copy.Restore.working
            note = Copy.Restore.workingNote
            branchMovedNote = nil
            changes = []
            showsToggleAll = false
            toggleAllTitle = Copy.Files.selectAll
            isAllSelected = false
            showsRestoreButton = true
            restoreButtonTitle = Copy.Restore.working
            isRestoreEnabled = false
            isRestoring = true
            restoredFiles = []
            movedAsideFiles = []
            movedAsideNote = nil
            canUndo = false
            undoPaths = []
            failureMessage = nil
            retryAction = nil

        case let .restored(restored):
            title = Copy.Restore.done
            note = Copy.Project.restoredNote
            branchMovedNote = nil
            changes = []
            showsToggleAll = false
            toggleAllTitle = Copy.Files.selectAll
            isAllSelected = false
            showsRestoreButton = false
            restoreButtonTitle = Copy.Project.restoreButton
            isRestoreEnabled = false
            isRestoring = false
            restoredFiles = restored.files
            movedAsideFiles = restored.movedAside
            movedAsideNote = Self.movedAsideNote(for: restored)
            let paths = restored.before != nil ? ProjectWork.undoPaths(for: restored) : []
            undoPaths = paths
            canUndo = !paths.isEmpty
            failureMessage = nil
            retryAction = nil

        case .undone:
            title = Copy.Restore.undone
            note = Copy.Restore.undoneNote
            branchMovedNote = nil
            changes = []
            showsToggleAll = false
            toggleAllTitle = Copy.Files.selectAll
            isAllSelected = false
            showsRestoreButton = false
            restoreButtonTitle = Copy.Project.restoreButton
            isRestoreEnabled = false
            isRestoring = false
            restoredFiles = []
            movedAsideFiles = []
            movedAsideNote = nil
            canUndo = false
            undoPaths = []
            failureMessage = nil
            retryAction = nil

        case let .failed(message):
            let failedUndo = lastRestore != nil && lastRestore?.before != nil && !pendingUndoPaths.isEmpty
            let failedRestore = !failedUndo && (preview != nil || hasPreservedSelection)
            title = failedUndo
                ? Copy.Restore.couldNotUndo
                : (failedRestore ? Copy.Restore.couldNotRestore : Copy.Restore.couldNotLook)
            note = nil
            branchMovedNote = nil
            changes = []
            showsToggleAll = false
            toggleAllTitle = Copy.Files.selectAll
            isAllSelected = false
            showsRestoreButton = false
            restoreButtonTitle = Copy.Project.restoreButton
            isRestoreEnabled = false
            isRestoring = false
            if failedUndo, let lastRestore {
                restoredFiles = lastRestore.files
                movedAsideFiles = lastRestore.movedAside
                movedAsideNote = Self.movedAsideNote(for: lastRestore)
                undoPaths = pendingUndoPaths
                canUndo = true
                retryAction = .undo
            } else {
                restoredFiles = []
                movedAsideFiles = []
                movedAsideNote = nil
                undoPaths = []
                canUndo = false
                retryAction = failedRestore ? .restore : .preview
            }
            failureMessage = message
        }
    }

    static func displayMode(
        isCurrent: Bool,
        capabilitiesCheckpoints: Bool,
        projectPhase: ProjectWork.CheckpointPhase,
        wasBlockedByRestore: Bool
    ) -> DisplayMode {
        if !capabilitiesCheckpoints {
            return .unavailable
        }
        if !isCurrent && (projectPhase == .restoring || wasBlockedByRestore) {
            return .blockedByOtherRestore
        }
        return .checkpoint(isCurrent ? projectPhase : .previewing)
    }

    static func shouldOpenOnAppear(
        isCurrent: Bool,
        capabilitiesCheckpoints: Bool,
        projectPhase: ProjectWork.CheckpointPhase
    ) -> Bool {
        guard capabilitiesCheckpoints else { return false }
        if isCurrent {
            switch projectPhase {
            case .previewing, .restoring, .restored:
                return false
            case .idle, .ready, .undone, .failed:
                return true
            }
        }
        return true
    }

    /// Re-runs a failed preview or undo, or re-previews a failed restore while reapplying the prior file selection.
    /// Returns the preserved selection if a restore re-preview fails before returning to `.ready`.
    @MainActor
    @discardableResult
    static func retry(
        _ action: RetryAction,
        project: ProjectWork,
        checkpoint: ProjectCheckpoint,
        preservedSelection: Set<String>? = nil
    ) async -> Set<String>? {
        switch action {
        case .undo:
            guard project.checkpointPhase != .restoring else { return nil }
            await project.undoLastRestore()
            return nil
        case .restore:
            guard project.checkpointPhase != .previewing,
                  project.checkpointPhase != .restoring else {
                return preservedSelection
            }
            let priorSelection = preservedSelection ?? (project.activeCheckpoint?.id == checkpoint.id
                ? project.selectedCheckpointFiles
                : [])
            await project.openCheckpoint(checkpoint)
            guard project.capabilities.checkpoints else { return nil }
            guard project.activeCheckpoint?.id == checkpoint.id,
                  case .ready = project.checkpointPhase else {
                return priorSelection
            }
            project.setAllCheckpointFilesSelected(false)
            for file in priorSelection.sorted() {
                project.toggleCheckpointFile(file)
            }
            return nil
        case .preview:
            guard project.checkpointPhase != .previewing,
                  project.checkpointPhase != .restoring else {
                return nil
            }
            await project.openCheckpoint(checkpoint)
            return nil
        }
    }

    static func movedAsideNote(for restore: ProjectCheckpointRestore) -> String? {
        guard !restore.movedAside.isEmpty else { return nil }
        let trimmed = restore.movedTo?.trimmingCharacters(in: .whitespacesAndNewlines)
        let folder = (trimmed?.isEmpty == false ? trimmed.map(PathWords.short) : nil) ?? Copy.Screen.labelQuarantine
        return Copy.Project.movedAside(restore.movedAside.count, folder)
    }

    static func changeLabel(_ kind: ProjectCheckpointPreview.Kind) -> String {
        switch kind {
        case .changed: return Copy.Project.changeModified
        case .created: return Copy.Project.changeCreated
        case .removed: return Copy.Project.changeRemoved
        }
    }

    static func kindLabel(_ kind: ProjectCheckpoint.Kind) -> String {
        switch kind {
        case .byHand: return Copy.Project.checkpointByHand
        case .byItself: return Copy.Project.checkpointByItself
        case .before: return Copy.Project.checkpointBefore
        }
    }

    private static func metaLine(for checkpoint: ProjectCheckpoint, now: Date) -> String? {
        let time = checkpoint.at.isEmpty ? nil : TimestampFormatter.short(checkpoint.at, now: now)
        let kindText = (checkpoint.kind != .byHand || checkpoint.title.isEmpty) ? kindLabel(checkpoint.kind) : nil
        let head = checkpoint.title.isEmpty ? kindText : checkpoint.title
        let trailingKind = (!checkpoint.title.isEmpty && kindText != checkpoint.title) ? kindText : nil
        let parts = [
            head,
            checkpoint.branch.isEmpty ? nil : checkpoint.branch,
            trailingKind,
            time?.isEmpty == false ? time : nil,
        ].compactMap { $0 }
        return parts.isEmpty ? nil : parts.joined(separator: ", ")
    }
}

/// Preview, selective file restore, and scoped undo for one project checkpoint.
struct ProjectCheckpointsView: View {
    @ObservedObject var project: ProjectWork
    let checkpoint: ProjectCheckpoint
    /// Set when another filled button already stands on the same screen.
    var isQuiet = false
    var onClose: (() -> Void)?

    @Environment(\.dynamicTypeSize) private var typeSize
    @State private var wasBlockedByRestore = false
    @State private var keptSelection: Set<String>?
    @State private var isRetrying = false

    private var isCurrent: Bool { project.activeCheckpoint?.id == checkpoint.id }
    private var displayMode: ProjectCheckpointsWords.DisplayMode {
        ProjectCheckpointsWords.displayMode(
            isCurrent: isCurrent,
            capabilitiesCheckpoints: project.capabilities.checkpoints,
            projectPhase: project.checkpointPhase,
            wasBlockedByRestore: wasBlockedByRestore
        )
    }
    private var preview: ProjectCheckpointPreview? { isCurrent ? project.checkpointPreview : nil }
    private var selectedFiles: Set<String> { isCurrent ? project.selectedCheckpointFiles : [] }
    private var lastRestore: ProjectCheckpointRestore? { isCurrent ? project.lastRestore : nil }

    var body: some View {
        let mode = displayMode
        Group {
            switch mode {
            case .unavailable:
                WorkPage {
                    WorkHead(title: Copy.Project.checkpointsUnavailableTitle, note: Copy.Project.checkpointsUnavailable)
                } foot: {
                    if let onClose {
                        WorkButtons {} main: {
                            Button(Copy.Files.done) { onClose() }
                                .mainButton(isFilled: false)
                        }
                    }
                }
            case .blockedByOtherRestore:
                WorkPage {
                    WorkHead(title: Copy.Project.restoreBusyTitle, note: Copy.Project.anotherRestoreRunning)
                } foot: {
                    WorkButtons {
                        if onClose != nil {
                            Button(Copy.Files.cancel) { close() }
                        }
                    } main: {
                        Button(Copy.Files.tryAgain) {
                            Task { await prepareAndOpen() }
                        }
                        .mainButton(isFilled: false)
                        .disabled(project.checkpointPhase == .restoring)
                    }
                }
            case let .checkpoint(phase):
                let words = ProjectCheckpointsWords(
                    checkpoint: checkpoint,
                    phase: phase,
                    preview: preview,
                    selectedFiles: selectedFiles,
                    lastRestore: lastRestore,
                    hasPreservedSelection: keptSelection != nil
                )
                WorkPage {
                    VStack(alignment: .leading, spacing: 0) {
                        WorkHead(title: words.title, note: words.note ?? words.checkpointMeta)
                        if words.note != nil, let meta = words.checkpointMeta {
                            Text(verbatim: meta)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                                .padding(.horizontal, Sized.side)
                                .padding(.top, 8)
                        }
                        if case .previewing = phase {
                            statusRow(Copy.Project.checkingFiles)
                        } else if case .restoring = phase {
                            OrbitRing(size: 16, dotSize: 5)
                                .padding(.horizontal, Sized.side)
                                .padding(.top, 16)
                                .accessibilityHidden(true)
                        }
                        if let preview {
                            VStack(alignment: .leading, spacing: 4) {
                                Text(Copy.Project.checkpointLimit)
                                if !preview.cannotRestore.isEmpty {
                                    Text(Copy.Project.ignoredMissing)
                                    Text(verbatim: preview.cannotRestore.joined(separator: "\n"))
                                }
                            }
                            .type(Sized.note)
                            .foregroundStyle(HG.muted)
                            .padding(.horizontal, Sized.side)
                            .padding(.top, 10)
                        }
                        if let branchMovedNote = words.branchMovedNote {
                            Text(branchMovedNote)
                                .type(Sized.note)
                                .foregroundStyle(HG.muted)
                                .fixedSize(horizontal: false, vertical: true)
                                .padding(.horizontal, Sized.side)
                                .padding(.top, 10)
                        }
                        if !words.changes.isEmpty {
                            fileChoices(words)
                        }
                        if let movedAsideNote = words.movedAsideNote {
                            movedAsideSection(movedAsideNote, files: words.movedAsideFiles)
                        }
                        if !words.restoredFiles.isEmpty {
                            pathSection(Copy.Project.restoredFilesHeading, files: words.restoredFiles)
                        }
                    }
                } foot: {
                    footer(words, phase: phase)
                }
            }
        }
        .task(id: checkpoint.id) {
            await prepareAndOpen()
        }
    }

    private func prepareOpen() {
        keptSelection = nil
        wasBlockedByRestore = false
    }

    private func prepareAndOpen() async {
        guard project.capabilities.checkpoints else {
            prepareOpen()
            return
        }
        if !ProjectCheckpointsWords.shouldOpenOnAppear(
            isCurrent: isCurrent,
            capabilitiesCheckpoints: project.capabilities.checkpoints,
            projectPhase: project.checkpointPhase
        ) {
            wasBlockedByRestore = false
            return
        }
        keptSelection = nil
        if project.checkpointPhase == .restoring {
            if !isCurrent { wasBlockedByRestore = true }
            return
        }
        wasBlockedByRestore = false
        await project.openCheckpoint(checkpoint)
    }

    private func close() {
        keptSelection = nil
        wasBlockedByRestore = false
        if isCurrent { project.closeCheckpoint() }
        onClose?()
    }

    // MARK: - Sections

    private func statusRow(_ text: String) -> some View {
        HStack(spacing: 12) {
            OrbitRing(size: 16, dotSize: 5)
            Text(text).type(Sized.row).foregroundStyle(HG.muted)
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 20)
        .accessibilityElement(children: .combine)
    }

    private func fileChoices(_ words: ProjectCheckpointsWords) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            if words.showsToggleAll {
                let toggleAll = Button(words.toggleAllTitle) {
                    project.setAllCheckpointFilesSelected(!words.isAllSelected)
                }
                .plainButton()
                .fixedSize()

                Group {
                    if typeSize.isAccessibilitySize {
                        VStack(alignment: .leading, spacing: 0) {
                            SectionLabel(Copy.Project.restoreButton)
                            toggleAll
                        }
                    } else {
                        HStack(alignment: .firstTextBaseline, spacing: 12) {
                            SectionLabel(Copy.Project.restoreButton)
                            toggleAll
                        }
                    }
                }
                .padding(.bottom, 4)
            }
            ForEach(Array(words.changes.enumerated()), id: \.element.id) { index, change in
                ChoiceRow(
                    title: change.path,
                    note: ProjectCheckpointsWords.changeLabel(change.kind),
                    isOn: selectedFiles.contains(change.path),
                    minHeight: Sized.lineHeight,
                    hasRule: words.showsToggleAll || index > 0
                ) {
                    project.toggleCheckpointFile(change.path)
                }
            }
            Rule()
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 20)
    }

    private func movedAsideSection(_ note: String, files: [String]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            Text(verbatim: note)
                .type(Sized.row)
                .foregroundStyle(HG.ink)
                .fixedSize(horizontal: false, vertical: true)
                .padding(.bottom, 12)
            pathList(Copy.Project.movedAsideHeading, files: files)
        }
        .padding(.horizontal, Sized.side)
        .padding(.top, 20)
    }

    private func pathSection(_ heading: String, files: [String]) -> some View {
        pathList(heading, files: files)
            .padding(.horizontal, Sized.side)
            .padding(.top, 20)
    }

    private func pathList(_ heading: String, files: [String]) -> some View {
        VStack(alignment: .leading, spacing: 0) {
            SectionLabel(heading).padding(.bottom, 8)
            ForEach(files, id: \.self) { file in
                Text(verbatim: file)
                    .type(Sized.mono)
                    .foregroundStyle(HG.ink)
                    .textSelection(.enabled)
                    .fixedSize(horizontal: false, vertical: true)
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 8)
                    .frame(minHeight: Sized.lineHeight)
                    .overlay(alignment: .top) { Rule() }
            }
            Rule()
        }
    }

    // MARK: - Footer

    @ViewBuilder
    private func footer(_ words: ProjectCheckpointsWords, phase: ProjectWork.CheckpointPhase) -> some View {
        let currentProblem = isCurrent ? project.checkpointProblem : nil
        let extraProblem = currentProblem != nil && currentProblem != words.failureMessage
            ? currentProblem
            : nil
        VStack(alignment: .leading, spacing: 12) {
            if let failureMessage = words.failureMessage { WorkProblem(text: failureMessage) }
            if let extraProblem { WorkProblem(text: extraProblem) }
            buttons(words, phase: phase)
        }
    }

    @ViewBuilder
    private func buttons(_ words: ProjectCheckpointsWords, phase: ProjectWork.CheckpointPhase) -> some View {
        switch phase {
        case .idle, .previewing:
            if onClose != nil {
                WorkButtons {} main: {
                    Button(Copy.Files.cancel) { close() }
                        .mainButton(isFilled: false)
                }
            }
        case .ready:
            if words.showsRestoreButton {
                WorkButtons {
                    if onClose != nil {
                        Button(Copy.Files.cancel) { close() }
                    }
                } main: {
                    Button(words.restoreButtonTitle) {
                        Task { await project.restoreSelectedCheckpoint() }
                    }
                    .mainButton(isFilled: !isQuiet)
                    .disabled(!words.isRestoreEnabled)
                }
            } else if onClose != nil {
                WorkButtons {} main: {
                    Button(Copy.Files.done) { close() }
                        .mainButton(isFilled: false)
                }
            }
        case .restoring:
            WorkButtons {
                if let onClose {
                    Button(Copy.Files.cancel) { onClose() }
                        .disabled(true)
                }
            } main: {
                Button(words.restoreButtonTitle) {}
                    .mainButton(isFilled: !isQuiet)
                    .disabled(true)
            }
        case .restored:
            if words.canUndo {
                WorkButtons {
                    if onClose != nil {
                        Button(Copy.Files.done) { close() }
                    }
                } main: {
                    Button(Copy.Files.undo, .undo) {
                        Task { await project.undoLastRestore() }
                    }
                    .mainButton(isFilled: false)
                }
            } else if onClose != nil {
                WorkButtons {} main: {
                    Button(Copy.Files.done) { close() }
                        .mainButton(isFilled: false)
                }
            }
        case .undone:
            if onClose != nil {
                WorkButtons {} main: {
                    Button(Copy.Files.done) { close() }
                        .mainButton(isFilled: false)
                }
            }
        case .failed:
            let retryAction = words.retryAction ?? .preview
            WorkButtons {
                if onClose != nil {
                    Button(retryAction == .undo ? Copy.Files.done : Copy.Files.cancel) { close() }
                }
            } main: {
                let retriedID = checkpoint.id
                Button(Copy.Files.tryAgain) {
                    guard !isRetrying else { return }
                    isRetrying = true
                    Task {
                        defer { isRetrying = false }
                        let preserved = await ProjectCheckpointsWords.retry(
                            retryAction,
                            project: project,
                            checkpoint: checkpoint,
                            preservedSelection: keptSelection
                        )
                        if project.activeCheckpoint?.id == retriedID {
                            keptSelection = preserved
                        }
                    }
                }
                .mainButton(isFilled: false)
                .disabled(isRetrying)
            }
        }
    }
}
