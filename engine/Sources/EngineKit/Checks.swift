import DeckelCore
import Foundation
import os

/// Something that can be run to see whether the work is fine.
struct CheckAnswer: Encodable, Sendable {
    var id: String
    var name: String
    var command: String
    /// Below the root of the repository, empty for the root.
    var folder: String
    /// A person wrote it. The others were found in the project.
    var isOurs: Bool

    init(_ spec: GateSpec, isOurs: Bool) {
        (id, name, command) = (spec.id.uuidString.lowercased(), spec.name, spec.commandSummary)
        (folder, self.isOurs) = (spec.relativeCWD == "." ? "" : spec.relativeCWD, isOurs)
    }
}

struct ChecksAnswer: Encodable, Sendable {
    struct Check: Encodable, Sendable {
        var check: CheckAnswer
        /// The newest result, one for exactly the files as they are before any other.
        var last: ResultAnswer?
        var isCurrent: Bool?

        enum CodingKeys: CodingKey { case last, isCurrent }

        func encode(to encoder: any Encoder) throws {
            try check.encode(to: encoder)
            var container = encoder.container(keyedBy: CodingKeys.self)
            try container.encodeIfPresent(last, forKey: .last)
            try container.encodeIfPresent(isCurrent, forKey: .isCurrent)
        }
    }

    var checks: [Check]
}

struct ResultAnswer: Encodable, Sendable {
    enum State: String, Encodable {
        case passed, failed, stopped
        /// It could not start.
        case blocked
        /// It ran in the folder itself, and files changed meanwhile. So it is the result of nothing in particular.
        case old
    }

    var id: String
    var check: String
    var name: String
    var state: State
    /// `time`, `no_folder` or `no_program`.
    var reason: String?
    /// Whether the tool said how many tests there were. Without it the three numbers are 0.
    var isCounted: Bool
    var passed: Int
    var failed: Int
    var skipped: Int
    var seconds: Double
    var startedAt: Date
    var endedAt: Date?
    var firstFailure: String?
    var failures: [String]?
    var `where`: String
    /// The mark of the content that it ran on, as in `facts`.
    var tree: String
    var output: String?

    init(_ run: GateRun, withOutput: Bool) {
        (id, check, name) = (run.id.uuidString.lowercased(), run.gateID.uuidString.lowercased(), run.gateName)
        state = switch run.status {
        case .passed: .passed
        case .failed, .timedOut: .failed
        case .blocked: .blocked
        case .stale: .old
        // One that still runs is asked about by whoever started it. Here it is one that nobody could finish.
        case .cancelled, .queued, .running: .stopped
        }
        reason = run.status == .timedOut ? "time" : run.obstacle?.rawValue
        let results = run.results ?? TestResults()
        (isCounted, passed, failed, skipped) = (results.isCounted, results.passed, results.failed, results.skipped)
        (seconds, startedAt, endedAt) = ((run.durationSeconds * 10).rounded() / 10, run.startedAt, run.finishedAt)
        (firstFailure, failures) = (results.firstFailure, results.failures)
        (`where`, tree) = (run.ranInFolder == true ? "folder" : "copy", run.pinnedTreeOID)
        output = withOutput ? run.logExcerpt : nil
    }
}

extension Engine {
    func checks(_ question: Question) async throws -> Answer {
        let path = try question.place()
        let folder: FolderReading
        do {
            folder = try await core.git.folder(at: path)
        } catch DeckelError.notAGitRepository {
            return ChecksAnswer(checks: []) // A result belongs to a content, and only Git can say which one it is.
        }
        let near = below(path, folder.worktree)
        async let tree = core.checkpoints.currentWorktreeTreeOID(worktree: folder.worktree, withoutHeaps: true)
        let found = await core.gates.suggestedGates(for: folder.worktree, near: near), ours = await core.gates.savedGateIDs(for: folder.worktree)
        let current = try await core.gates.results(in: folder.worktree, for: tree)
        let runs = try await core.gates.listGateRuns(worktreeID: folder.worktree.id)
        return ChecksAnswer(checks: found.map { spec in
            let isCurrent = current.first { $0.gateID == spec.id }
            let last = isCurrent ?? runs.first { $0.gateID == spec.id }
            return .init(
                check: CheckAnswer(spec, isOurs: ours.contains(spec.id)), last: last.map { ResultAnswer($0, withOutput: true) },
                isCurrent: last == nil ? nil : isCurrent != nil
            )
        })
    }

    func runCheck(_ question: Question, id: Int) async throws -> Answer {
        let path = try question.place()
        let folder = try await core.git.folder(at: path).worktree
        let known = await core.gates.suggestedGates(for: folder)
        let asked = question.check.flatMap(UUID.init(uuidString:))
        let spec: GateSpec
        if let found = known.first(where: { $0.id == asked }) {
            spec = found
        } else if let command = question.command {
            // One that was chosen once and is not found any more, for example because its script is gone. It has to say so.
            var written = GateRunnerService.written(command, name: question.name, folder: question.folder ?? "", for: folder)
            if let asked { written = written.with(id: asked) }
            spec = written
        } else {
            throw Trouble("This check is not there any more.", .noCheck)
        }

        let pace = Pace { self.tell(id, "output", text: $0) }
        defer { pace.finish() }
        let conditions = GateRunnerService.Conditions(
            sandbox: question.sandbox, onWait: { self.tell(id, "waiting") }, onStart: { self.tell(id, "started") }
        )
        let run = try await core.gates.runCheck(spec, in: folder, conditions: conditions) { pace.take($0) }
        return ResultAnswer(run, withOutput: true)
    }

    func saveCheck(_ question: Question) async throws -> Answer {
        let folder = try await core.git.folder(at: question.place()).worktree
        let command = try question.needed(question.command?.trimmingCharacters(in: .whitespacesAndNewlines), "a command")
        let place = question.folder ?? ""
        guard !place.hasPrefix("/"), !place.split(separator: "/").contains("..") else {
            throw Trouble("This folder is outside of the project.", .outside)
        }
        let known = await core.gates.suggestedGates(for: folder)
        // One that the project brings along stays what it is.
        if let found = known.first(where: { $0.commandSummary == command && CheckAnswer($0, isOurs: false).folder == place }) {
            return CheckAnswer(found, isOurs: await core.gates.savedGateIDs(for: folder).contains(found.id))
        }
        let spec = GateRunnerService.written(command, name: question.name, folder: place, for: folder)
        try await core.gates.saveGateSpec(spec)
        return CheckAnswer(spec, isOurs: true)
    }

    func forgetCheck(_ question: Question) async throws -> Answer {
        let folder = try await core.git.folder(at: question.place()).worktree
        guard let id = UUID(uuidString: try question.needed(question.check, "a check")), await core.gates.savedGateIDs(for: folder).contains(id) else {
            throw Trouble("Only a check that somebody wrote can be taken away.", .notOurs)
        }
        try await core.gates.deleteGateSpec(id: id)
        return Nothing()
    }

    /// Where a folder is in its repository, empty for the root.
    private func below(_ path: String, _ folder: Worktree) -> String {
        let path = realPath(path), root = realPath(folder.rootPath)
        return path.hasPrefix(root + "/") ? String(path.dropFirst(root.count + 1)) : ""
    }
}

private extension GateSpec {
    func with(id: UUID) -> GateSpec {
        GateSpec(
            id: id, workspacePath: workspacePath, name: name, executable: executable, arguments: arguments, relativeCWD: relativeCWD,
            timeoutSeconds: timeoutSeconds, preset: preset, isTrusted: isTrusted
        )
    }
}

/// Passes on what a check writes a few times a second, and only the end when it is a lot. The answer has the end as well.
private final class Pace: Sendable {
    private static let most = 8000
    private let waiting = OSAllocatedUnfairLock(initialState: "")
    private let send: @Sendable (String) -> Void

    init(_ send: @escaping @Sendable (String) -> Void) { self.send = send }

    func take(_ text: String) {
        let isFirst = waiting.withLock { waiting in
            let isFirst = waiting.isEmpty
            waiting += text
            if waiting.utf8.count > 2 * Self.most { waiting = String(waiting.suffix(Self.most)) }
            return isFirst
        }
        if isFirst { DispatchQueue.global().asyncAfter(deadline: .now() + 0.2) { self.finish() } }
    }

    func finish() {
        waiting.withLock { waiting in
            // Sent under the lock, so that nothing gets ahead of what came before it.
            if !waiting.isEmpty { send(String(waiting.suffix(Self.most))) }
            waiting = ""
        }
    }
}
