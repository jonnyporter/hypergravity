import CoreServices
import DeckelModel
import Foundation

/// Tells which worktrees changed on disk, so the cockpit follows what agents write without polling.
/// Folders that only hold downloaded or built files are skipped, as are Git's own object writes.
public final class WorktreeWatcher: @unchecked Sendable {
    private final class Context: Sendable {
        /// Longest path first, so a nested worktree wins over the one around it.
        let roots: [(path: String, worktreeID: String, isGitDir: Bool)]
        let onChange: @Sendable (Set<String>) -> Void

        init(worktrees: [Worktree], onChange: @escaping @Sendable (Set<String>) -> Void) {
            roots = worktrees.flatMap { worktree in
                [
                    (path: Self.realPath(worktree.rootPath), worktreeID: worktree.id, isGitDir: false),
                    (path: Self.realPath(worktree.gitDir), worktreeID: worktree.id, isGitDir: true),
                ]
            }.sorted { $0.path.utf8.count > $1.path.utf8.count }
            self.onChange = onChange
        }

        static func realPath(_ path: String) -> String {
            guard let resolved = realpath(path, nil) else { return path }
            defer { free(resolved) }
            return String(cString: resolved)
        }

        func report(_ paths: [String], _ flags: UnsafePointer<FSEventStreamEventFlags>) {
            var changed: Set<String> = []
            for (index, rawPath) in paths.enumerated() where flags[index] & UInt32(kFSEventStreamEventFlagHistoryDone) == 0 {
                let path = rawPath.count > 1 && rawPath.hasSuffix("/") ? String(rawPath.dropLast()) : rawPath
                if flags[index] & UInt32(kFSEventStreamEventFlagMustScanSubDirs) != 0 {
                    // Too much happened at once to list it. Everything below or around that folder counts.
                    for root in roots where root.path.hasPrefix(path) || path.hasPrefix(root.path) { changed.insert(root.worktreeID) }
                } else if let id = worktreeID(for: path) {
                    changed.insert(id)
                }
            }
            if !changed.isEmpty { onChange(changed) }
        }

        private func worktreeID(for path: String) -> String? {
            guard let root = roots.first(where: { path == $0.path || path.hasPrefix($0.path + "/") }) else { return nil }
            let relative = path.dropFirst(root.path.count).drop { $0 == "/" }
            let parts = relative.split(separator: "/")
            if root.isGitDir {
                let isBranch = parts.starts(with: ["refs", "heads"]) && !relative.hasSuffix(".lock")
                return isBranch || ["HEAD", "index", "MERGE_HEAD", "packed-refs"].contains(relative) ? root.worktreeID : nil
            }
            let skipped: Set<Substring> = [".git", "node_modules", ".build", "DerivedData"]
            return parts.contains(where: skipped.contains) ? nil : root.worktreeID
        }
    }

    private let stream: FSEventStreamRef
    /// Where this one began.
    private let start: FSEventStreamEventId
    private let queue = DispatchQueue(label: "net.oovra.deckel.watcher", qos: .utility)

    /// `before` is the one that this one takes over from. What that one was not told yet, this one is told:
    /// on a busy Mac the system may be many seconds behind with what it tells.
    public init?(
        worktrees: [Worktree], latency: Double = 1, after before: WorktreeWatcher? = nil,
        onChange: @escaping @Sendable (Set<String>) -> Void
    ) {
        guard !worktrees.isEmpty else { return nil }
        let context = Context(worktrees: worktrees, onChange: onChange)
        var info = FSEventStreamContext(
            version: 0,
            info: Unmanaged.passUnretained(context).toOpaque(),
            retain: { info in info.map { UnsafeRawPointer(Unmanaged<AnyObject>.fromOpaque($0).retain().toOpaque()) } },
            release: { info in info.map { Unmanaged<AnyObject>.fromOpaque($0).release() } },
            copyDescription: nil
        )
        let start = before?.told ?? FSEventsGetCurrentEventId()
        let created = FSEventStreamCreate(
            nil,
            { _, info, count, paths, flags, _ in
                guard let info, let list = Unmanaged<CFArray>.fromOpaque(paths).takeUnretainedValue() as? [String], list.count == count else { return }
                Unmanaged<Context>.fromOpaque(info).takeUnretainedValue().report(list, flags)
            },
            &info,
            Array(Set(context.roots.map(\.path))) as CFArray,
            start,
            latency,
            FSEventStreamCreateFlags(kFSEventStreamCreateFlagFileEvents | kFSEventStreamCreateFlagUseCFTypes)
        )
        guard let created else { return nil }
        stream = created
        self.start = start
        FSEventStreamSetDispatchQueue(stream, queue)
        FSEventStreamStart(stream)
    }

    /// The last that this one was told.
    private var told: FSEventStreamEventId {
        let last = FSEventStreamGetLatestEventId(stream)
        return last == FSEventStreamEventId(kFSEventStreamEventIdSinceNow) ? start : max(start, last)
    }

    deinit {
        FSEventStreamStop(stream)
        FSEventStreamInvalidate(stream)
        FSEventStreamRelease(stream)
    }
}
