import CommandRunner
import Darwin
import DeckelModel
import Foundation

/// A program with everything it started, as one entry: `npm run dev` with the server below it.
public struct RunningProgram: Sendable, Identifiable {
    public var id: ProcessKey { top.key }
    /// The one that all the others come from. Ending it ends the rest.
    public let top: ProcessRow
    /// Those below it that are known, `top` not among them.
    public let others: [ProcessRow]
    /// One of the folders that were asked about.
    public let folder: String

    public var all: [ProcessRow] { [top] + others }
    /// The one that serves a port says more than what started it.
    public var name: String { (all.first { !$0.ports.isEmpty } ?? top).toolLabel }
    public var ports: [UInt16] { Set(all.flatMap(\.ports).map(\.port)).sorted() }
    public var cpuPercent: Double { all.reduce(0) { $0 + $1.cpuPercent } }
    public var rssBytes: UInt64 { all.reduce(0) { $0 + $1.rssBytes } }
    public var isAgent: Bool { top.flags.contains(.agent) }
    public var isLeftBehind: Bool { top.flags.contains(.orphan) }
    public var isHeavy: Bool { cpuPercent >= 150 || rssBytes >= 2 * 1024 * 1024 * 1024 }
}

public struct StopOutcome: Sendable {
    public struct Port: Sendable {
        public let port: UInt16
        /// Whoever uses it now. Nil when it is free.
        public let holder: String?
    }

    /// The ones that are still running.
    public let left: [ProcessRow]
    public let ports: [Port]
}

extension ProcessDeckService {
    /// What runs in these folders and can be ended, without the agents and checks that this program or the one that
    /// started it have running, because those are shown elsewhere.
    public func programs(in folders: [String]) async throws -> [RunningProgram] {
        let names = Dictionary(folders.map { (Self.realPath($0), $0) }, uniquingKeysWith: { first, _ in first })
        let workspaces = names.keys.sorted().map { root in
            Workspace(
                id: root, name: root, watchedRootPath: root, commonGitDir: root,
                worktrees: [Worktree(id: root, repoID: root, name: root, rootPath: root, gitDir: root, commonDir: root)]
            )
        }
        guard !workspaces.isEmpty else { return [] }
        let sample = await sample(workspaces: workspaces, patience: 15)
        guard sample.isComplete else { throw DeckelError.commandTimedOut(executable: "ps", timeoutSeconds: 15) }
        let rows = sample.rows.filter { $0.workspaceID != nil && !$0.isProtected }
        let known = Dictionary(rows.map { ($0.key.pid, $0) }, uniquingKeysWith: { first, _ in first })
        let (own, starter) = (getpid(), getppid())

        var tops: [ProcessKey: ProcessRow] = [:], below: [ProcessKey: [ProcessRow]] = [:]
        for row in rows {
            let isAgent = row.flags.contains(.agent)
            var top = row, isOurs = false, isBelowAgent = false
            for above in Self.ancestors(of: row.key.pid) {
                isOurs = isOurs || above == own || (above == starter && isAgent)
                // What an agent has started can live on without it, so it is an entry of its own.
                if let found = known[above], found.workspaceID == row.workspaceID, !isBelowAgent, found.flags.contains(.agent) == isAgent { top = found }
                isBelowAgent = isBelowAgent || (!isAgent && known[above]?.flags.contains(.agent) == true)
            }
            guard !isOurs else { continue }
            tops[top.key] = top
            if top.key != row.key { below[top.key, default: []].append(row) }
        }
        return tops.values.map { top in
            RunningProgram(top: top, others: below[top.key] ?? [], folder: names[top.workspaceID ?? ""] ?? "")
        }.sorted { ($0.ports.isEmpty ? 1 : 0, $0.ports.first ?? 0, $0.top.key.pid) < ($1.ports.isEmpty ? 1 : 0, $1.ports.first ?? 0, $1.top.key.pid) }
    }

    /// Ends a program with everything that it started. Nothing else is touched, also when a number belongs to someone
    /// else by now. `force` does not wait for programs that do not listen.
    public func stop(_ program: RunningProgram, force: Bool = false, patience: Duration = .seconds(4)) async throws -> StopOutcome {
        var family = [program.top]
        for pid in await descendants(of: program.top.key.pid) {
            guard let key = Self.readLiveProcessKey(pid: pid), let path = Self.readExecutablePath(pid: pid) else { continue }
            let name = (path as NSString).lastPathComponent
            family.append(ProcessRow(
                key: key, ppid: 0, pgid: 0, executablePath: path, name: name, commandLine: path, cwd: nil, cpuPercent: 0, rssBytes: 0,
                elapsedSeconds: 0, toolLabel: name
            ))
        }
        // From the top, since many programs start again what is ended below them.
        try await gracefulStop(row: program.top)
        for row in family.dropFirst() { try? await gracefulStop(row: row) }
        var left = await stillThere(family, after: patience)
        if force, !left.isEmpty {
            for row in left { try? await forceKill(row: row) }
            left = await stillThere(left, after: .seconds(2))
        }
        let listeners = program.ports.isEmpty ? [] : await self.listeners()
        return StopOutcome(left: left, ports: program.ports.map { port in
            StopOutcome.Port(port: port, holder: listeners.first { $0.port == port }?.processName)
        })
    }

    private func stillThere(_ rows: [ProcessRow], after patience: Duration) async -> [ProcessRow] {
        let end = ContinuousClock.now + patience
        while true {
            let left = rows.filter { Self.readLiveProcessKey(pid: $0.key.pid) == $0.key }
            if left.isEmpty || ContinuousClock.now >= end || Task.isCancelled { return left }
            try? await Task.sleep(for: .milliseconds(50))
        }
    }

    private static func ancestors(of pid: Int32) -> [Int32] {
        var found: [Int32] = [], current = pid
        while found.count < 64, let above = readParentPID(pid: current), above > 1, above != current {
            found.append(above)
            current = above
        }
        return found
    }

    private static func realPath(_ path: String) -> String {
        guard let resolved = realpath(path, nil) else { return path }
        defer { free(resolved) }
        return String(cString: resolved)
    }
}
