import DeckelCore
import Foundation

struct RunningAnswer: Encodable, Sendable {
    struct Program: Encodable, Sendable {
        var pid: Int32
        /// Together with `pid` the name of exactly this program, since numbers are given again.
        var startedAt: String
        var seconds: Int
        var name: String
        var command: String
        /// The one of the folders asked about that it belongs to.
        var folder: String
        var ports: [UInt16]
        /// In percent of one core, and in bytes. Both with everything that it started.
        var cpu: Double
        var memory: UInt64
        var isAgent: Bool
        /// Whatever started it is gone.
        var isLeftOver: Bool
        var runsAway: Bool
    }

    var programs: [Program]
}

struct StopAnswer: Encodable, Sendable {
    struct Left: Encodable, Sendable {
        var pid: Int32
        var name: String
    }

    struct Port: Encodable, Sendable {
        var port: UInt16
        var isFree: Bool
        var heldBy: String?
    }

    var name: String
    var hasEnded: Bool
    var left: [Left]
    var ports: [Port]
}

extension RunningAnswer.Program {
    init(_ program: RunningProgram) {
        self.init(
            pid: program.top.key.pid, startedAt: program.top.key.startedAt, seconds: program.top.elapsedSeconds, name: program.name,
            command: Self.short(program.top.commandLine, in: program.folder), folder: program.folder, ports: program.ports,
            cpu: (program.cpuPercent * 10).rounded() / 10, memory: program.rssBytes, isAgent: program.isAgent, isLeftOver: program.isLeftBehind,
            runsAway: program.isHeavy
        )
    }

    /// `/opt/homebrew/bin/node /work/shop/server.js` in the folder /work/shop is `node server.js`.
    static func short(_ command: String, in folder: String) -> String {
        var words = command.split(separator: " ", omittingEmptySubsequences: false).map(String.init)
        guard let program = words.first else { return command }
        if program.hasPrefix("/") { words[0] = (program as NSString).lastPathComponent }
        // The same folder can have two names, for example /tmp and /private/tmp.
        let folders = Set([folder, realPath(folder)]).map { $0 + "/" }
        for index in words.indices.dropFirst() {
            if let start = folders.first(where: words[index].hasPrefix) { words[index] = String(words[index].dropFirst(start.count)) }
        }
        return words.joined(separator: " ")
    }
}

extension ProcessKey {
    var startedAt: String {
        let second = Date(timeIntervalSince1970: Double(startSec)).formatted(.iso8601)
        return "\(second.dropLast()).\(String(startUsec + 1_000_000).dropFirst())Z"
    }
}

extension Engine {
    func running(_ question: Question) async throws -> Answer {
        RunningAnswer(programs: try await core.processes.programs(in: question.paths ?? []).map(RunningAnswer.Program.init))
    }

    func stop(_ question: Question) async throws -> Answer {
        guard let pid = question.pid, let startedAt = question.startedAt else { throw Trouble("This question needs a program.") }
        let found = try await core.processes.programs(in: question.paths ?? []).first { $0.top.key.pid == pid && $0.top.key.startedAt == startedAt }
        guard let found else { throw Trouble("It is not running any more.", .notRunning) }
        let force = question.force == true
        let outcome = try await core.processes.stop(found, force: force, patience: .seconds(force ? 1 : 4))
        return StopAnswer(
            name: found.name, hasEnded: outcome.left.isEmpty, left: outcome.left.map { StopAnswer.Left(pid: $0.key.pid, name: $0.name) },
            ports: outcome.ports.map { StopAnswer.Port(port: $0.port, isFree: $0.holder == nil, heldBy: $0.holder) }
        )
    }
}
