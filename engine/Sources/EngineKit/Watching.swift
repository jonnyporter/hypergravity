import DeckelCore
import Foundation

struct WatchAnswer: Encodable, Sendable {
    /// The ones that are there and can be watched.
    var paths: [String]
}

extension Engine {
    /// Says from now on when files or branches there change. A new list takes the place of the one before.
    func watch(_ question: Question) async throws -> Answer {
        var watched: [String] = []
        var folders: [Worktree] = []
        var names: [String: [String]] = [:]
        for path in Set(question.paths ?? []).sorted() {
            guard (try? Question.existing(path)) != nil else { continue }
            // Without Git the files alone count, and that somebody starts using Git.
            let places = (try? await core.git.places(of: path)) ?? (root: path, gitDir: "\(path)/.git", commonDir: "\(path)/.git")
            watched.append(path)
            names[places.root, default: []].append(path)
            guard names[places.root]?.count == 1 else { continue }
            folders.append(Worktree(
                id: places.root, repoID: places.commonDir, name: places.root, rootPath: places.root, gitDir: places.gitDir, commonDir: places.commonDir,
                isMain: places.gitDir == places.commonDir
            ))
        }
        try Task.checkCancellation()
        let before = watcher
        watcher = WorktreeWatcher(worktrees: folders, latency: 0.5) { [names, weak self] roots in
            for path in roots.flatMap({ names[$0] ?? [] }).sorted() { self?.tell(nil, "changed", path: path) }
        }
        // What happened in the last moments is still on its way, and the new one does not know about it.
        if let before { Task { try? await Task.sleep(for: .seconds(5)); withExtendedLifetime(before) {} } }
        return WatchAnswer(paths: watched)
    }
}
