import DeckelCore
import Foundation

struct SavedStateAnswer: Encodable, Sendable {
    enum Kind: String, Encodable {
        case byHand = "by_hand", byItself = "by_itself"
        /// Made before something was put back, so that this can be undone.
        case before
    }

    var id: String
    var title: String
    var kind: Kind
    var at: Date
    var branch: String
    /// The mark for its content, the same as in `facts`.
    var tree: String
    var files: Int
    var ignored: [String]

    init(_ state: Checkpoint) {
        (id, title, at, branch, tree, files) = (state.id.uuidString, state.label, state.createdAt, state.branchName, state.treeOID, state.changedFileCount)
        ignored = state.ignoredClones.filter { $0.wasDisplaced != true }.map(\.relativePath)
        kind = switch state.trigger {
        case .manual: .byHand
        case .preRestore, .preRevert, .preGate: .before
        case .hook, .quiet: .byItself
        }
    }
}

struct SavedStatesAnswer: Encodable, Sendable {
    /// The newest first.
    var states: [SavedStateAnswer]
}

struct LookBackAnswer: Encodable, Sendable {
    enum Kind: String, Encodable { case changed, created, removed }

    struct Change: Encodable, Sendable {
        var path: String
        var kind: Kind
    }

    var ignored: [String]
    var missing: [String]
    var changes: [Change]
    /// There are other commits now. They stay, only the files change.
    var branchMoved: Bool
    var tree: String?
}

struct GoBackAnswer: Encodable, Sendable {
    var files: [String]
    /// New files that were in the way, and where they are now.
    var movedAside: [String]
    var movedTo: String?
    /// How it was just before.
    var before: SavedStateAnswer
}

extension Engine {
    func saved(_ question: Question) async throws -> Answer {
        let folder = try await core.git.folder(at: question.place()).worktree
        return SavedStatesAnswer(states: try await core.checkpoints.listCheckpoints(for: folder.id).map(SavedStateAnswer.init))
    }

    func save(_ question: Question) async throws -> Answer {
        let folder = try await core.git.folder(at: question.place()).worktree
        return SavedStateAnswer(try await core.checkpoints.capture(worktree: folder, label: question.label, ignoredPatterns: question.ignored ?? []))
    }

    func lookBack(_ question: Question) async throws -> Answer {
        let (folder, state) = try await savedState(question)
        let preview = try await core.checkpoints.previewRestore(worktree: folder, target: state, paths: question.files)
        let chosen = state.ignoredClones.filter { $0.wasDisplaced != true }
        let available = chosen.filter { $0.wasAbsent == true || FileManager.default.fileExists(atPath: $0.vaultPath) }
        return LookBackAnswer(
            ignored: available.map(\.relativePath),
            missing: chosen.filter { !available.contains($0) }.map(\.relativePath),
            changes: preview.changes.map { change in
                let kind: LookBackAnswer.Kind = switch change.kind {
                case .modify: .changed
                case .create: .created
                case .quarantine: .removed
                }
                return LookBackAnswer.Change(path: change.path, kind: kind)
            },
            branchMoved: preview.headChangedSinceCheckpoint, tree: preview.liveTree
        )
    }

    func goBack(_ question: Question) async throws -> Answer {
        let (folder, state) = try await savedState(question)
        let result: RestoreResult
        do {
            result = try await core.checkpoints.restore(
                worktree: folder,
                target: state,
                paths: question.files,
                restoreIgnoredClones: true,
                isUndo: question.isUndo == true,
                expectedTree: question.tree
            )
        } catch is RestoreTreeChanged {
            throw Trouble("Files changed after review.", .treeChanged) // words: draft
        }
        return GoBackAnswer(
            files: result.restoredPaths, movedAside: result.quarantinedPaths, movedTo: result.quarantineDirectory,
            before: SavedStateAnswer(result.safetyCheckpoint)
        )
    }

    private func savedState(_ question: Question) async throws -> (Worktree, Checkpoint) {
        let folder = try await core.git.folder(at: question.place()).worktree
        let id = try question.needed(question.state, "a saved state")
        guard let state = try await core.checkpoints.listCheckpoints(for: folder.id, limit: .max).first(where: { $0.id.uuidString == id }) else {
            throw Trouble("There is no such saved state.", .noState)
        }
        return (folder, state)
    }
}
