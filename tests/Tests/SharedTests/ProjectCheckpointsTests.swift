import Foundation
import Testing
@testable import Shared

@MainActor
struct ProjectPieceWordsTests {
    private static let now = TimestampFormatter.parse("2026-12-25T15:00:00Z")!

    @Test func buildsCommitsMissingLinesFactsAndIncompleteNote() {
        let summary = ProjectPiece(
            id: "worktree:/Users/sam/harbor-api-wt",
            kind: .folder,
            title: "Billing webhook",
            note: "6 lines missing",
            stage: .lost,
            liesAround: true,
            session: "s1",
            branch: "billing",
            folder: "/Users/sam/harbor-api-wt",
            mainClash: ["old.py"],
            openFiles: 1,
            lostLines: 6,
            isComplete: false
        )
        let piece = WorkPiece(
            id: summary.id,
            state: .lost,
            branch: "billing",
            folder: "/Users/sam/harbor-api-wt",
            commits: [WorkPiece.Commit(id: "abc1234567", title: "Add webhook", author: "Sam", at: "2026-12-25T12:00:00Z", added: 18, removed: 4)],
            lost: [WorkPiece.Lost(path: "webhook.py", lines: ["verify(sig)"], line: 12, more: 2)],
            clash: ["router.py", "webhook.py"],
            files: 2,
            added: 18,
            removed: 4,
            openFiles: 2,
            behind: 3,
            isComplete: false
        )

        let words = ProjectPieceWords(summary: summary, piece: piece, targetBranch: "main", session: nil, now: Self.now)
        #expect(words.title == "Billing webhook")
        #expect(words.mark == .failed)
        #expect(words.stageLabel == Copy.Project.pieceStageLost)
        #expect(words.lost.count == 1)
        #expect(!words.showsLostUnknown)
        #expect(words.commits.count == 1)
        #expect(words.incompleteNote == Copy.Project.incompleteNote)
        #expect(words.behindNote == nil)
        #expect(words.changeTotals?.added == 18)
        #expect(words.changeTotals?.removed == 4)
        #expect(words.clashSections.count == 1)
        #expect(words.clashSections[0].isMain)
        #expect(words.clashSections[0].files == ["router.py", "webhook.py"])
        #expect(words.clashSections[0].heading == Copy.Project.clashesWith("main", "2 files"))
        #expect(words.facts.contains(.init(title: Copy.Project.branch, value: "billing")))
        #expect(words.facts.contains(.init(title: Copy.Project.folder, value: "~/harbor-api-wt")))
        #expect(words.facts.contains(.init(title: Copy.Project.uncommitted, value: "2 files")))
        #expect(words.folderPath == "/Users/sam/harbor-api-wt")
        #expect(!words.canMerge)
        #expect(!words.canRemoveCopy)
        #expect(words.canOpenSession)
        #expect(words.sessionID == "s1")
    }

    @Test func clashPrecedenceDistinguishesNilUncheckedFromEmptyCheckedAndPeerClash() {
        let summary = ProjectPiece(
            id: "branch:rate-limits",
            title: "Rate limits",
            stage: .committed,
            clash: .init(piece: "branch:router", title: "Router cleanup", files: ["router.py"]),
            mainClash: ["main_file.py"]
        )

        let unchecked = ProjectPieceWords(summary: summary, piece: WorkPiece(id: summary.id, state: .open, clash: nil), targetBranch: "main")
        #expect(unchecked.clashSections.map(\.id) == ["main", "peer:branch:router"])
        #expect(unchecked.clashSections[0].isMain)
        #expect(unchecked.clashSections[0].heading == Copy.Project.clashesWith("main", "main_file.py"))
        #expect(!unchecked.clashSections[1].isMain)
        #expect(unchecked.clashSections[1].heading == Copy.Project.clashesWith("Router cleanup", "router.py"))

        let checkedClean = ProjectPieceWords(summary: summary, piece: WorkPiece(id: summary.id, state: .open, clash: []), targetBranch: "main")
        #expect(checkedClean.clashSections.map(\.id) == ["peer:branch:router"])

        let peerWithoutFiles = ProjectPiece(
            id: "branch:rate-limits",
            title: "Rate limits",
            stage: .committed,
            clash: .init(piece: "main", title: "Router cleanup", files: []),
            mainClash: ["main_file.py"]
        )
        let collisionWords = ProjectPieceWords(summary: peerWithoutFiles, piece: nil, targetBranch: "main")
        #expect(collisionWords.clashSections.map(\.id) == ["main", "peer:main"])
        #expect(collisionWords.clashSections[1].heading == Copy.Project.clashesWithTitle("Router cleanup"))
    }

    @Test func lostPieceWithEmptyLinesShowsUnknownAndLandedSessionCopyAllowsRemove() throws {
        let lostSummary = ProjectPiece(id: "dropped:abc", kind: .dropped, title: "Dropped fix", stage: .lost)
        let lostWords = ProjectPieceWords(summary: lostSummary, piece: WorkPiece(id: "dropped:abc", state: .lost, lost: []), targetBranch: "main")
        #expect(lostWords.showsLostUnknown)

        let landedSummary = ProjectPiece(
            id: "worktree:/tmp/wt",
            kind: .folder,
            title: "Retry backoff",
            stage: .landed,
            liesAround: true,
            session: "s2",
            landedAt: "2026-12-25T11:20:00Z"
        )
        let landedWords = ProjectPieceWords(summary: landedSummary, piece: nil, targetBranch: "main", now: Self.now)
        #expect(landedWords.canRemoveCopy)
        #expect(landedWords.stageLabel == Copy.Project.inBranch("main"))
        #expect(landedWords.facts.contains(.init(title: Copy.Main.leftOver, value: Copy.Main.copyLeft)))
        #expect(landedWords.behindNote == nil)

        let external = ProjectPiece(id: "worktree:/tmp/ext", kind: .folder, title: "External", stage: .landed, liesAround: true, session: nil)
        #expect(!ProjectPieceWords(summary: external, piece: nil).canRemoveCopy)

        let cleaned = ProjectPiece(id: "worktree:/tmp/done", kind: .folder, title: "Cleaned", stage: .landed, liesAround: false, session: "s2")
        #expect(!ProjectPieceWords(summary: cleaned, piece: nil).canRemoveCopy)

        let landedBranch = ProjectPiece(id: "branch:rate-limits", kind: .branch, title: "Rate limits", stage: .landed, liesAround: true, session: "s2", folder: nil)
        let landedBranchWords = ProjectPieceWords(summary: landedBranch, piece: nil)
        #expect(!landedBranchWords.canRemoveCopy)
        #expect(!landedBranchWords.facts.contains { $0.title == Copy.Main.leftOver })

        let directSession = try Made.session("s2", work: nil, with: ["workspace_path": "/tmp/repo"])
        let folderWithDirectSession = ProjectPiece(id: "worktree:/tmp/wt", kind: .folder, title: "Direct", stage: .landed, liesAround: true, session: "s2")
        #expect(!ProjectPieceWords(summary: folderWithDirectSession, piece: nil, session: directSession).canRemoveCopy)
    }

    @Test func externalPieceIgnoresUnrelatedPassedSessionAndHalfChangeCountsShow() throws {
        let external = ProjectPiece(id: "branch:external", kind: .branch, title: "External", stage: .committed, session: nil)
        let staleSession = try Made.session("s1", work: try Made.work("ready", "checked", "34 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]))
        let words = ProjectPieceWords(summary: external, piece: nil, targetBranch: "main", session: staleSession)
        #expect(words.sessionID == nil)
        #expect(!words.canOpenSession)
        #expect(!words.canMerge)

        let addedOnly = ProjectPieceWords(
            summary: nil,
            piece: WorkPiece(id: "branch:a", state: .open, added: 12, removed: nil),
            targetBranch: "main"
        )
        #expect(addedOnly.changeTotals?.added == 12)
        #expect(addedOnly.changeTotals?.removed == 0)
        #expect(!addedOnly.isEmptyPiece)

        let removedOnly = ProjectPieceWords(
            summary: nil,
            piece: WorkPiece(id: "branch:b", state: .open, added: nil, removed: 5),
            targetBranch: "main"
        )
        #expect(removedOnly.changeTotals?.added == 0)
        #expect(removedOnly.changeTotals?.removed == 5)

        let zeroOnly = ProjectPieceWords(
            summary: nil,
            piece: WorkPiece(id: "branch:c", state: .open, added: 0, removed: nil),
            targetBranch: "main"
        )
        #expect(zeroOnly.changeTotals == nil)
    }

    @Test func mergeActionRequiresStrictReadyAndLandNextStep() throws {
        let summary = ProjectPiece(id: "branch:rate-limits", title: "Rate limits", stage: .committed, session: "s1")
        let ready = try Made.session("s1", work: try Made.work("ready", "checked", "34 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]))
        let readyCheck = try Made.session("s1", work: try Made.work("ready", "unchecked", "1 file changed", [
            "next": ["do": "check", "title": "Run checks"],
            "also": [["do": "land", "title": "Merge into main"]],
        ]))
        let needsYou = try Made.session("s1", work: try Made.work("needs_you", "clash", "Clash", [
            "next": ["do": "land", "title": "Merge into main"],
        ]))

        #expect(ProjectPieceWords(summary: summary, piece: nil, targetBranch: "trunk", session: ready).canMerge)
        #expect(ProjectPieceWords(summary: summary, piece: nil, targetBranch: "trunk", session: ready).mergeTitle == "Merge into trunk")
        #expect(!ProjectPieceWords(summary: summary, piece: nil, targetBranch: "trunk", session: readyCheck).canMerge)
        #expect(!ProjectPieceWords(summary: summary, piece: nil, targetBranch: "trunk", session: needsYou).canMerge)
        #expect(!ProjectPieceWords(summary: summary, piece: nil, targetBranch: "trunk", session: nil).canMerge)

        let otherSession = try Made.session("s99", work: try Made.work("ready", "checked", "34 passed", [
            "next": ["do": "land", "title": "Merge into main"],
        ]))
        let mismatched = ProjectPieceWords(summary: summary, piece: nil, targetBranch: "trunk", session: otherSession)
        #expect(!mismatched.canMerge)
        #expect(mismatched.sessionID == "s1")
    }

    @Test func loadedPieceStateOverridesStaleSummaryForStageAndRemoveCopy() {
        let staleLanded = ProjectPiece(
            id: "worktree:/tmp/wt",
            kind: .folder,
            title: "Retry backoff",
            stage: .landed,
            liesAround: true,
            session: "s2"
        )
        let nowLost = WorkPiece(
            id: staleLanded.id,
            state: .lost,
            lost: [WorkPiece.Lost(path: "retry.py", lines: ["backoff()"], line: 10)],
            behind: 3
        )
        let lostWords = ProjectPieceWords(summary: staleLanded, piece: nowLost, targetBranch: "main", now: Self.now)
        #expect(lostWords.mark == .failed)
        #expect(lostWords.stageLabel == Copy.Project.pieceStageLost)
        #expect(!lostWords.canRemoveCopy)
        #expect(!lostWords.facts.contains { $0.title == Copy.Main.leftOver })
        #expect(lostWords.behindNote == nil)

        let nowOpen = WorkPiece(id: staleLanded.id, state: .open, behind: 2)
        let openWords = ProjectPieceWords(summary: staleLanded, piece: nowOpen, targetBranch: "main", now: Self.now)
        #expect(openWords.mark == .ready)
        #expect(openWords.stageLabel == Copy.Project.pieceStageCommitted)
        #expect(!openWords.canRemoveCopy)
        #expect(!openWords.facts.contains { $0.title == Copy.Main.leftOver })
        #expect(openWords.behindNote == Copy.Main.behindNote(2, "main"))

        let arrivedWithLost = WorkPiece(
            id: staleLanded.id,
            state: .arrived,
            lost: [WorkPiece.Lost(path: "retry.py", lines: ["backoff()"], line: 10)]
        )
        let arrivedLostWords = ProjectPieceWords(summary: staleLanded, piece: arrivedWithLost, targetBranch: "main", now: Self.now)
        #expect(arrivedLostWords.mark == .failed)
        #expect(arrivedLostWords.stageLabel == Copy.Project.pieceStageLost)
        #expect(!arrivedLostWords.canRemoveCopy)
        #expect(!arrivedLostWords.facts.contains { $0.title == Copy.Main.leftOver })

        let staleCommitted = ProjectPiece(
            id: "worktree:/tmp/wt",
            kind: .folder,
            title: "Retry backoff",
            stage: .committed,
            liesAround: true,
            session: "s2"
        )
        let nowArrived = WorkPiece(id: staleCommitted.id, state: .arrived, behind: 2)
        let arrivedWords = ProjectPieceWords(summary: staleCommitted, piece: nowArrived, targetBranch: "main", now: Self.now)
        #expect(arrivedWords.mark == .arrived)
        #expect(arrivedWords.stageLabel == Copy.Project.inBranch("main"))
        #expect(arrivedWords.canRemoveCopy)
        #expect(arrivedWords.behindNote == nil)

        let workingSummary = ProjectPiece(id: "worktree:/tmp/wt", kind: .folder, title: "WIP", stage: .working)
        let workingOpen = ProjectPieceWords(summary: workingSummary, piece: WorkPiece(id: workingSummary.id, state: .open), targetBranch: "main")
        #expect(workingOpen.mark == .working)
        #expect(workingOpen.stageLabel == Copy.Project.pieceStageWorking)
    }

    @Test func behindNoteShowsOnlyForOpenCopyPieces() throws {
        let openFolder = ProjectPiece(id: "worktree:/tmp/wt", kind: .folder, title: "Copy work", stage: .committed)
        let openFolderWords = ProjectPieceWords(summary: openFolder, piece: WorkPiece(id: openFolder.id, state: .open, behind: 3), targetBranch: "main")
        #expect(openFolderWords.behindNote == Copy.Main.behindNote(3, "main"))

        let copySession = try Made.session("s1", work: nil, with: ["workspace_path": "/tmp/copy", "copy_of": "/tmp/repo"])
        let branchWithCopy = ProjectPiece(id: "branch:feat", kind: .branch, title: "Feature", stage: .committed, session: "s1")
        let branchWithCopyWords = ProjectPieceWords(summary: branchWithCopy, piece: WorkPiece(id: branchWithCopy.id, state: .open, behind: 3), targetBranch: "main", session: copySession)
        #expect(branchWithCopyWords.behindNote == Copy.Main.behindNote(3, "main"))

        let directSession = try Made.session("s2", work: nil, with: ["workspace_path": "/tmp/repo"])
        let directFolder = ProjectPiece(id: "worktree:/tmp/repo", kind: .folder, title: "Direct", stage: .committed, session: "s2")
        let directFolderWords = ProjectPieceWords(summary: directFolder, piece: WorkPiece(id: directFolder.id, state: .open, behind: 3), targetBranch: "main", session: directSession)
        #expect(directFolderWords.behindNote == nil)

        for kind in [ProjectPiece.Kind.stash, .saved, .dropped, .branch, .direct] {
            let summary = ProjectPiece(id: "id-\(kind.rawValue)", kind: kind, title: "Item", stage: .committed)
            let words = ProjectPieceWords(summary: summary, piece: WorkPiece(id: summary.id, state: .open, behind: 3), targetBranch: "main")
            #expect(words.behindNote == nil)
        }

        let unclear = ProjectPieceWords(summary: openFolder, piece: WorkPiece(id: openFolder.id, state: .unclear, behind: 3), targetBranch: "main")
        #expect(unclear.behindNote == nil)

        let stashWithCopy = ProjectPiece(id: "stash:0", kind: .stash, title: "Stash", stage: .working, session: "s1")
        let stashWithCopyWords = ProjectPieceWords(summary: stashWithCopy, piece: WorkPiece(id: stashWithCopy.id, state: .open, behind: 3), targetBranch: "main", session: copySession)
        #expect(stashWithCopyWords.behindNote == nil)
    }

    @Test func emptyPieceShowsNoCommitsYetEvenWithBranchAndFolderFacts() {
        let summary = ProjectPiece(
            id: "branch:empty",
            kind: .branch,
            title: "Empty branch",
            stage: .working,
            branch: "empty",
            folder: "/Users/sam/app"
        )
        let piece = WorkPiece(
            id: "branch:empty",
            state: .open,
            branch: "empty",
            folder: "/Users/sam/app",
            commits: [],
            lost: [],
            clash: []
        )
        let words = ProjectPieceWords(summary: summary, piece: piece, targetBranch: "main")
        #expect(!words.facts.isEmpty)
        #expect(words.isEmptyPiece)
    }
}

@MainActor
struct ProjectCheckpointsWordsTests {
    private static let now = TimestampFormatter.parse("2026-12-25T15:00:00Z")!
    private static let checkpoint = ProjectCheckpoint(
        id: "cp-1",
        title: "Before refactor",
        kind: .byHand,
        at: "2026-12-25T13:15:00Z",
        branch: "main",
        files: 2
    )

    @Test func disablesRestoreWhenZeroFilesSelectedAndCountsSelection() {
        let preview = ProjectCheckpointPreview(
            changes: [
                .init(path: "router.py", kind: .changed),
                .init(path: "draft.txt", kind: .removed),
            ],
            branchMoved: true
        )

        let noneSelected = ProjectCheckpointsWords(
            checkpoint: Self.checkpoint,
            phase: .ready(preview),
            preview: preview,
            selectedFiles: [],
            now: Self.now
        )
        #expect(noneSelected.showsRestoreButton)
        #expect(!noneSelected.isRestoreEnabled)
        #expect(noneSelected.restoreButtonTitle == "Restore files")
        #expect(noneSelected.showsToggleAll)
        #expect(noneSelected.toggleAllTitle == "Select all")
        #expect(noneSelected.branchMovedNote == Copy.Project.branchMovedNote)

        let oneSelected = ProjectCheckpointsWords(
            checkpoint: Self.checkpoint,
            phase: .ready(preview),
            preview: preview,
            selectedFiles: ["router.py"],
            now: Self.now
        )
        #expect(oneSelected.isRestoreEnabled)
        #expect(oneSelected.restoreButtonTitle == "Restore 1 file")
        #expect(!oneSelected.isAllSelected)

        let allSelected = ProjectCheckpointsWords(
            checkpoint: Self.checkpoint,
            phase: .ready(preview),
            preview: preview,
            selectedFiles: ["router.py", "draft.txt"],
            now: Self.now
        )
        #expect(allSelected.isRestoreEnabled)
        #expect(allSelected.restoreButtonTitle == "Restore 2 files")
        #expect(allSelected.isAllSelected)
        #expect(allSelected.toggleAllTitle == "Select none")
    }

    @Test func emptyPreviewAndRestoringStatesDisableRestore() {
        let empty = ProjectCheckpointPreview(changes: [], branchMoved: true)
        let emptyWords = ProjectCheckpointsWords(checkpoint: Self.checkpoint, phase: .ready(empty), preview: empty, now: Self.now)
        #expect(emptyWords.title == Copy.Restore.nothing)
        #expect(emptyWords.note == Copy.Project.checkpointNoChanges)
        #expect(emptyWords.branchMovedNote == nil)
        #expect(!emptyWords.showsRestoreButton)

        let previewing = ProjectCheckpointsWords(checkpoint: Self.checkpoint, phase: .previewing, now: Self.now)
        #expect(!previewing.isRestoreEnabled)
        #expect(!previewing.showsRestoreButton)

        let restoring = ProjectCheckpointsWords(checkpoint: Self.checkpoint, phase: .restoring, now: Self.now)
        #expect(restoring.isRestoring)
        #expect(restoring.title == Copy.Restore.working)
        #expect(!restoring.isRestoreEnabled)
        #expect(restoring.restoreButtonTitle == Copy.Restore.working)
    }

    @Test func restoredStateShowsMovedAsideNoteAndScopedUndo() {
        let before = ProjectCheckpoint(id: "cp-before", title: "Before restore", kind: .before, files: 2)
        let withMoved = ProjectCheckpointRestore(
            files: ["router.py"],
            movedAside: ["draft.txt", "notes.md"],
            movedTo: "/Users/sam/.hypergravity/Quarantine/txn-1",
            before: before
        )
        let words = ProjectCheckpointsWords(
            checkpoint: Self.checkpoint,
            phase: .restored(withMoved),
            lastRestore: withMoved,
            now: Self.now
        )
        #expect(words.title == Copy.Restore.done)
        #expect(words.note == Copy.Project.restoredNote)
        #expect(words.movedAsideNote == "Moved 2 new files to ~/.hypergravity/Quarantine/txn-1.")
        #expect(words.movedAsideFiles == ["draft.txt", "notes.md"])
        #expect(words.restoredFiles == ["router.py"])
        #expect(words.canUndo)
        #expect(words.undoPaths == ["router.py", "draft.txt", "notes.md"])

        let oneMovedFallback = ProjectCheckpointRestore(files: [], movedAside: ["extra.txt"], movedTo: nil, before: before)
        let oneWords = ProjectCheckpointsWords(checkpoint: Self.checkpoint, phase: .restored(oneMovedFallback), lastRestore: oneMovedFallback, now: Self.now)
        #expect(oneWords.movedAsideNote == "Moved 1 new file to Quarantine.")
        #expect(oneWords.canUndo)
        #expect(oneWords.undoPaths == ["extra.txt"])

        let noMovedNoBefore = ProjectCheckpointRestore(files: ["router.py"], movedAside: [], before: nil)
        let noUndoWords = ProjectCheckpointsWords(checkpoint: Self.checkpoint, phase: .restored(noMovedNoBefore), lastRestore: noMovedNoBefore, now: Self.now)
        #expect(noUndoWords.movedAsideNote == nil)
        #expect(!noUndoWords.canUndo)

        let beforeMeta = ProjectCheckpointsWords(
            checkpoint: before,
            phase: .previewing,
            now: Self.now
        )
        #expect(beforeMeta.checkpointMeta == "Before restore")

        let untitledByHand = ProjectCheckpoint(id: "cp-empty", title: "", kind: .byHand, branch: "main")
        let untitledWords = ProjectCheckpointsWords(checkpoint: untitledByHand, phase: .previewing, now: Self.now)
        #expect(untitledWords.checkpointMeta == "Saved by you, main")
    }

    @Test func displayModeHandlesUnavailableAndOtherRestoreWithoutSpinning() {
        #expect(ProjectCheckpointsWords.displayMode(
            isCurrent: false,
            capabilitiesCheckpoints: false,
            projectPhase: .idle,
            wasBlockedByRestore: false
        ) == .unavailable)

        #expect(ProjectCheckpointsWords.displayMode(
            isCurrent: false,
            capabilitiesCheckpoints: true,
            projectPhase: .restoring,
            wasBlockedByRestore: false
        ) == .blockedByOtherRestore)

        #expect(ProjectCheckpointsWords.displayMode(
            isCurrent: false,
            capabilitiesCheckpoints: true,
            projectPhase: .restored(ProjectCheckpointRestore()),
            wasBlockedByRestore: true
        ) == .blockedByOtherRestore)

        #expect(ProjectCheckpointsWords.displayMode(
            isCurrent: true,
            capabilitiesCheckpoints: true,
            projectPhase: .restoring,
            wasBlockedByRestore: false
        ) == .checkpoint(.restoring))

        #expect(!ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: false, capabilitiesCheckpoints: false, projectPhase: .idle))
        #expect(!ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: true, capabilitiesCheckpoints: true, projectPhase: .previewing))
        #expect(!ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: true, capabilitiesCheckpoints: true, projectPhase: .restoring))
        #expect(!ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: true, capabilitiesCheckpoints: true, projectPhase: .restored(ProjectCheckpointRestore())))
        #expect(ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: true, capabilitiesCheckpoints: true, projectPhase: .idle))
        #expect(ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: true, capabilitiesCheckpoints: true, projectPhase: .ready(ProjectCheckpointPreview())))
        #expect(ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: true, capabilitiesCheckpoints: true, projectPhase: .undone))
        #expect(ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: true, capabilitiesCheckpoints: true, projectPhase: .failed("Busy")))
        #expect(ProjectCheckpointsWords.shouldOpenOnAppear(isCurrent: false, capabilitiesCheckpoints: true, projectPhase: .restored(ProjectCheckpointRestore())))
    }

    @Test func failedAndUndoneStatesPickRightTitlesAndKeepUndoAfterFailedUndo() {
        let before = ProjectCheckpoint(id: "cp-before", title: "Before restore", kind: .before, files: 1)
        let restored = ProjectCheckpointRestore(files: ["a.py"], movedAside: ["b.py"], before: before)
        let preview = ProjectCheckpointPreview(changes: [.init(path: "a.py", kind: .changed)])

        let lookFailed = ProjectCheckpointsWords(checkpoint: Self.checkpoint, phase: .failed("Not found"), preview: nil, now: Self.now)
        #expect(lookFailed.title == Copy.Restore.couldNotLook)
        #expect(lookFailed.failureMessage == "Not found")
        #expect(!lookFailed.canUndo)

        let undoFailed = ProjectCheckpointsWords(
            checkpoint: Self.checkpoint,
            phase: .failed("Busy"),
            preview: preview,
            lastRestore: restored,
            now: Self.now
        )
        #expect(undoFailed.title == Copy.Restore.couldNotUndo)
        #expect(undoFailed.restoredFiles == ["a.py"])
        #expect(undoFailed.movedAsideFiles == ["b.py"])
        #expect(undoFailed.movedAsideNote == "Moved 1 new file to Quarantine.")
        #expect(undoFailed.retryAction == .undo)
        #expect(undoFailed.canUndo)
        #expect(undoFailed.undoPaths == ["a.py", "b.py"])

        let restoreFailed = ProjectCheckpointsWords(
            checkpoint: Self.checkpoint,
            phase: .failed("Busy"),
            preview: preview,
            lastRestore: nil,
            now: Self.now
        )
        #expect(restoreFailed.title == Copy.Restore.couldNotRestore)
        #expect(restoreFailed.retryAction == .restore)
        #expect(!restoreFailed.canUndo)

        let keptRetryFailed = ProjectCheckpointsWords(
            checkpoint: Self.checkpoint,
            phase: .failed("Offline"),
            preview: nil,
            lastRestore: nil,
            hasPreservedSelection: true,
            now: Self.now
        )
        #expect(keptRetryFailed.title == Copy.Restore.couldNotRestore)
        #expect(keptRetryFailed.retryAction == .restore)

        let undone = ProjectCheckpointsWords(checkpoint: Self.checkpoint, phase: .undone, now: Self.now)
        #expect(undone.title == Copy.Restore.undone)
        #expect(undone.note == Copy.Restore.undoneNote)
        #expect(!undone.canUndo)
    }

    @Test func labelsAndNewDraftCopyStayPlain() {
        #expect(ProjectCheckpointsWords.changeLabel(.changed) == "Restores saved version")
        #expect(ProjectCheckpointsWords.changeLabel(.created) == "Restores deleted file")
        #expect(ProjectCheckpointsWords.changeLabel(.removed) == "Moves new file aside")
        #expect(ProjectCheckpointsWords.kindLabel(.byHand) == "Saved by you")
        #expect(ProjectCheckpointsWords.kindLabel(.byItself) == "Automatic")
        #expect(ProjectCheckpointsWords.kindLabel(.before) == "Before restore")

        let drafts = [
            Copy.Project.loadingDetails, Copy.Project.openTerminal, Copy.Project.missingLines,
            Copy.Project.branch, Copy.Project.folder, Copy.Project.uncommitted, Copy.Project.changes,
            Copy.Project.incompleteNote, Copy.Project.noCommitsYet,
            Copy.Project.pieceStageLost, Copy.Project.pieceStageCommitted, Copy.Project.pieceStageWorking,
            Copy.Project.pieceStageUnclear, Copy.Project.inBranch("main"),
            Copy.Project.checkingFiles, Copy.Project.checkpointNoChanges, Copy.Project.selectNone,
            Copy.Project.changeModified, Copy.Project.changeCreated, Copy.Project.changeRemoved,
            Copy.Project.checkpointByHand, Copy.Project.checkpointByItself, Copy.Project.checkpointBefore,
            Copy.Project.restoredFilesHeading, Copy.Project.movedAsideHeading,
            Copy.Project.checkpointsUnavailableTitle, Copy.Project.checkpointsUnavailable,
            Copy.Project.restoreBusyTitle, Copy.Project.anotherRestoreRunning,
        ]
        for text in drafts {
            #expect(!text.contains("\u{2014}"))
            #expect(!text.contains("!"))
        }
    }
}

@MainActor
struct ProjectCheckpointsFlowTests {
    private static let root = "/Users/sam/Developer/harbor-api"

    @Test func restoreFlowSendsCombinedFilesAndIsUndoTrueAndRetriesAfterFailedUndo() async {
        let checkpoint = ProjectCheckpoint(id: "cp-1", title: "Before refactor", kind: .byHand, branch: "main", files: 2)
        let before = ProjectCheckpoint(id: "cp-before", title: "Before restore", kind: .before, branch: "main", files: 2)
        let preview = ProjectCheckpointPreview(changes: [
            .init(path: "router.py", kind: .changed),
            .init(path: "draft.txt", kind: .removed),
        ])
        let restored = ProjectCheckpointRestore(
            files: ["router.py"],
            movedAside: ["draft.txt", "router.py"],
            movedTo: "/Users/sam/.hypergravity/Quarantine/q1",
            before: before
        )

        let helper = FakeCheckpointHelper()
        await helper.setPreview(preview)
        await helper.setRestoreResult(restored)
        let project = ProjectWork(path: Self.root, client: helper)

        await project.openCheckpoint(checkpoint)
        project.setAllCheckpointFilesSelected(false)
        let emptyWords = ProjectCheckpointsWords(
            checkpoint: checkpoint,
            phase: project.checkpointPhase,
            preview: project.checkpointPreview,
            selectedFiles: project.selectedCheckpointFiles
        )
        #expect(!emptyWords.isRestoreEnabled)
        await project.restoreSelectedCheckpoint()
        let emptyCalls = await helper.restoreCalls
        #expect(emptyCalls.isEmpty)

        project.toggleCheckpointFile("router.py")
        await project.restoreSelectedCheckpoint()
        let restoredWords = ProjectCheckpointsWords(
            checkpoint: checkpoint,
            phase: project.checkpointPhase,
            preview: project.checkpointPreview,
            selectedFiles: project.selectedCheckpointFiles,
            lastRestore: project.lastRestore
        )
        #expect(restoredWords.movedAsideNote == "Moved 2 new files to ~/.hypergravity/Quarantine/q1.")
        #expect(restoredWords.canUndo)

        await helper.setRestoreError(APIError.serverError(statusCode: 409, message: "An agent is working in this folder. Stop it first."))
        await project.undoLastRestore()
        let failedWords = ProjectCheckpointsWords(
            checkpoint: checkpoint,
            phase: project.checkpointPhase,
            preview: project.checkpointPreview,
            selectedFiles: project.selectedCheckpointFiles,
            lastRestore: project.lastRestore
        )
        #expect(failedWords.title == Copy.Restore.couldNotUndo)
        #expect(failedWords.movedAsideNote == "Moved 2 new files to ~/.hypergravity/Quarantine/q1.")
        #expect(failedWords.restoredFiles == ["router.py"])
        #expect(failedWords.retryAction == .undo)
        #expect(failedWords.canUndo)

        await helper.setRestoreError(nil)
        await helper.setRestoreResult(ProjectCheckpointRestore(files: ["router.py", "draft.txt"], before: nil))
        await ProjectCheckpointsWords.retry(failedWords.retryAction!, project: project, checkpoint: checkpoint)

        let calls = await helper.restoreCalls
        #expect(calls == [
            .init(id: "cp-1", files: ["router.py"], isUndo: false),
            .init(id: "cp-before", files: ["router.py", "draft.txt"], isUndo: true),
            .init(id: "cp-before", files: ["router.py", "draft.txt"], isUndo: true),
        ])
        #expect(project.checkpointPhase == .undone)
    }

    @Test func retryingFailedSelectiveRestorePreservesSelectionEvenAcrossPreviewFailure() async {
        let checkpoint = ProjectCheckpoint(id: "cp-1", title: "Before refactor", kind: .byHand, branch: "main", files: 3)
        let preview = ProjectCheckpointPreview(changes: [
            .init(path: "a.py", kind: .changed),
            .init(path: "b.py", kind: .changed),
            .init(path: "c.py", kind: .removed),
        ])

        let helper = FakeCheckpointHelper()
        await helper.setPreview(preview)
        let project = ProjectWork(path: Self.root, client: helper)

        await project.openCheckpoint(checkpoint)
        project.setAllCheckpointFilesSelected(false)
        project.toggleCheckpointFile("a.py")

        await helper.setRestoreError(APIError.serverError(statusCode: 409, message: "Busy"))
        await project.restoreSelectedCheckpoint()

        let failedWords = ProjectCheckpointsWords(
            checkpoint: checkpoint,
            phase: project.checkpointPhase,
            preview: project.checkpointPreview,
            selectedFiles: project.selectedCheckpointFiles,
            lastRestore: project.lastRestore
        )
        #expect(failedWords.title == Copy.Restore.couldNotRestore)
        #expect(failedWords.retryAction == .restore)

        await helper.setPreviewError(APIError.networkError("offline"))
        let kept = await ProjectCheckpointsWords.retry(
            failedWords.retryAction!,
            project: project,
            checkpoint: checkpoint
        )
        #expect(kept == ["a.py"])

        await helper.setPreviewError(nil)
        await helper.setRestoreError(nil)
        let stillKept = await ProjectCheckpointsWords.retry(
            .restore,
            project: project,
            checkpoint: checkpoint,
            preservedSelection: kept
        )
        #expect(stillKept == nil)
        #expect(project.selectedCheckpointFiles == ["a.py"])
        let readyWords = ProjectCheckpointsWords(
            checkpoint: checkpoint,
            phase: project.checkpointPhase,
            preview: project.checkpointPreview,
            selectedFiles: project.selectedCheckpointFiles
        )
        #expect(readyWords.restoreButtonTitle == "Restore 1 file")
    }

    @Test func concurrentRetryRestoreWhilePreviewingKeepsSelectionAndSendsOnePreview() async {
        let checkpoint = ProjectCheckpoint(id: "cp-1", title: "Before refactor", kind: .byHand, branch: "main", files: 2)
        let preview = ProjectCheckpointPreview(changes: [
            .init(path: "a.py", kind: .changed),
            .init(path: "b.py", kind: .changed),
        ])

        let helper = FakeCheckpointHelper()
        await helper.setPreview(preview)
        let project = ProjectWork(path: Self.root, client: helper)

        await project.openCheckpoint(checkpoint)
        project.setAllCheckpointFilesSelected(false)
        project.toggleCheckpointFile("a.py")

        await helper.setRestoreError(APIError.serverError(statusCode: 409, message: "Busy"))
        await project.restoreSelectedCheckpoint()

        let failedWords = ProjectCheckpointsWords(
            checkpoint: checkpoint,
            phase: project.checkpointPhase,
            preview: project.checkpointPreview,
            selectedFiles: project.selectedCheckpointFiles,
            lastRestore: project.lastRestore
        )
        #expect(failedWords.retryAction == .restore)

        await helper.suspendNextPreview()
        let firstRetry = Task {
            await ProjectCheckpointsWords.retry(.restore, project: project, checkpoint: checkpoint)
        }
        await helper.waitUntilPreviewStarted()

        let secondResult = await ProjectCheckpointsWords.retry(.restore, project: project, checkpoint: checkpoint)
        #expect(secondResult == nil)

        await helper.resumePreview(with: .success(preview))
        _ = await firstRetry.value

        let previewCount = await helper.previewCallCount
        #expect(previewCount == 2)
        #expect(project.selectedCheckpointFiles == ["a.py"])
    }
}

private actor FakeCheckpointHelper: ProjectHelper {
    struct RestoreCall: Equatable, Sendable {
        let id: String
        let files: [String]?
        let isUndo: Bool
    }

    private var preview = ProjectCheckpointPreview()
    private var previewError: Error?
    private var restoreResult = ProjectCheckpointRestore()
    private var restoreError: Error?
    private(set) var restoreCalls: [RestoreCall] = []
    private(set) var previewCallCount = 0

    private var shouldSuspendPreview = false
    private var previewStartedWaiter: CheckedContinuation<Void, Never>?
    private var previewContinuation: CheckedContinuation<ProjectCheckpointPreview, Error>?
    private var previewDidStart = false

    func setPreview(_ value: ProjectCheckpointPreview) { preview = value }
    func setPreviewError(_ error: Error?) { previewError = error }
    func setRestoreResult(_ value: ProjectCheckpointRestore) { restoreResult = value }
    func setRestoreError(_ error: Error?) { restoreError = error }

    func suspendNextPreview() {
        shouldSuspendPreview = true
        previewDidStart = false
    }

    func waitUntilPreviewStarted() async {
        if previewDidStart { return }
        await withCheckedContinuation { continuation in
            previewStartedWaiter = continuation
        }
    }

    func resumePreview(with result: Result<ProjectCheckpointPreview, Error>) {
        guard let continuation = previewContinuation else { return }
        previewContinuation = nil
        continuation.resume(with: result)
    }

    func fetchProjects() async throws -> [ProjectRow] { [] }
    func fetchProject(path: String) async throws -> ProjectPicture { ProjectPicture(path: path, hasGit: true, target: "main") }
    func changeProject(_ change: ProjectChange, path: String) async throws -> ProjectPicture { ProjectPicture(path: path, hasGit: true, target: "main") }
    func fetchPiece(_ id: String, project path: String) async throws -> WorkPiece { WorkPiece(id: id, state: .open) }
    func setChecksByItself(_ isOn: Bool, project path: String) async throws {}
    func initProjectGit(path: String) async throws -> ProjectPicture { ProjectPicture(path: path, hasGit: true, target: "main") }
    func fetchRunning() async throws -> [ProjectProgram] { [] }
    func stopProgram(pid: Int, startedAt: String, force: Bool) async throws -> StoppedProgram { StoppedProgram(hasEnded: true) }
    func fetchCheckpoints(path: String) async throws -> [ProjectCheckpoint] { [] }
    func saveCheckpoint(label: String?, path: String) async throws -> ProjectCheckpoint { ProjectCheckpoint(id: "saved", title: label ?? "") }
    func previewCheckpoint(id: String, files: [String]?, path: String) async throws -> ProjectCheckpointPreview {
        previewCallCount += 1
        if shouldSuspendPreview {
            shouldSuspendPreview = false
            previewDidStart = true
            let waiter = previewStartedWaiter
            previewStartedWaiter = nil
            return try await withCheckedThrowingContinuation { continuation in
                previewContinuation = continuation
                waiter?.resume()
            }
        }
        if let previewError { throw previewError }
        return preview
    }
    func restoreCheckpoint(id: String, files: [String]?, isUndo: Bool, path: String) async throws -> ProjectCheckpointRestore {
        restoreCalls.append(RestoreCall(id: id, files: files, isUndo: isUndo))
        if let restoreError { throw restoreError }
        return restoreResult
    }
    func carryOut(_ step: Work.Action, sessionID: String, shown work: Work?, message: String?) async throws -> Work? { nil }
    func cleanUpSession(id: String) async throws -> Work? { nil }
}

struct CheckpointSelectionTests {
    @Test func separateChoicesForCopiesAndCheckpoints() throws {
        let decoder = JSONDecoder()
        let older = try decoder.decode(ProjectPicture.self, from: Data(#"{"path":"p"}"#.utf8))
        #expect(older.copyFolders == nil)
        let data = Data(#"{"path":"p","checkpoint_ignored":["a"],"copy_folders":["cache"]}"#.utf8)
        let picture = try decoder.decode(ProjectPicture.self, from: data)
        #expect(picture.copyFolders == ["cache"])
        #expect(picture.checkpointIgnored == ["a"])
        var change = ProjectChange()
        change.copyFolders = []
        let json = try decoder.decode([String: [String]].self, from: JSONEncoder().encode(change))
        #expect(json == ["copy_folders": []])
    }

    @Test func ignoredFilesAndOlderHelpers() throws {
        #expect(CheckpointSelection("abc\n\n a file \nabc").names == ["abc", "a file"])
        let decoder = JSONDecoder()
        let older = try decoder.decode(ProjectPicture.self, from: Data(#"{"path":"p"}"#.utf8))
        #expect(older.checkpointIgnored == nil)
        let new = try decoder.decode(ProjectPicture.self, from: Data(#"{"path":"p","checkpoint_ignored":["abc"]}"#.utf8))
        #expect(new.checkpointIgnored == ["abc"])
        let preview = try decoder.decode(ProjectCheckpointPreview.self, from: Data(#"{"cannot_restore":["abc"]}"#.utf8))
        #expect(preview.cannotRestore == ["abc"])
    }
}
